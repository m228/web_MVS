"""Сценарии записи в ПЛК: «зоны разных камер → правило (ИЛИ / И / сумма) → один регистр или coil».

Живут на верхнем уровне конфига (cfg["scenarios"]), считаются отдельным потоком по состояниям камер и пишут в ПЛК
через общий LinkRegistry (тот же канал, что и у камер). Мёртвая камера (нет кадров, фриз, битый поток) даёт 0.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from motion_engine import plc_table, scenario_targets
from motion_modbus import FanOut

log = logging.getLogger("motion.scenarios")

RULES = ("or", "and", "sum", "value", "level", "each")
SIGNALS = ("move", "pulp", "state")      # move — бит «движется» зоны, pulp — «есть» (вид окна; без включённого вида окна — 0),
#                                 state — состояние окна 0 пусто / 1 стоит / 2 движется.
#                                 У зоны без движения (motion=False) бит зоны и есть «есть»: move и pulp дают одно и то же
NO_DATA = -1                    # value (уровнемер): значения нет — не 0, потому что 0 — это настоящие «0 %». В регистре −1 = 65535: в ПЛК читать как INT
GONE_VALUE = 0                  # level / each: окно или камеру удалили (источник с gone) — место в списке остаётся, значение вот это


def evaluate(rule: str, bits: list) -> int:
    """Значения источников → значение сценария: or — хоть одно > 0, and — все > 0, sum — сумма значений (бит зоны 0/1, у группы — её значение),
    level — уровень снизу вверх: номер самого верхнего активного источника (источники идут снизу вверх; всё ниже него считается заполненным),
    each — для показа сумма (в ПЛК каждый источник пишется отдельно, см. writes_for),
    value — значение единственного источника как есть (уровнемер: % × 10 или целые %, нет данных — −1)."""
    if rule == "value":
        return int(bits[0]) if bits else NO_DATA
    if rule == "and":
        return 1 if bits and all(bits) else 0
    if rule == "sum" or rule == "each":
        return int(sum(bits))
    if rule == "level":
        return max((i for i, b in enumerate(bits, 1) if b), default=0)
    return 1 if any(bits) else 0


def writes_for(sc: dict, bits: list, value: int, out: Optional[dict] = None) -> list:
    """Что писать в ПЛК: [(kind, адрес, значение)]. Обычно одно значение; правило each — по регистру на источник: адрес, адрес+1, …
    out — получатель (по умолчанию первый, sc["out"]): значение у всех одно, адрес свой."""
    out = out or sc["out"]
    if sc["rule"] == "each":
        return [(out["kind"], out["address"] + i, int(b)) for i, b in enumerate(bits) if out["address"] + i <= 65535]
    return [(out["kind"], out["address"], value)]


def source_bits(sources: list, states: dict, signal: str = "move", analog: bool = False, scale: int = 10, now: Optional[float] = None) -> list:
    """[{camera, zone | group}] + {id камеры: state()} → значения; камеры/зоны/группы нет или она не жива → 0. Зона: signal move —
    бит движения, pulp — «жом есть» (z["fill"] == 1; у зоны без вида окна или без порогов решения нет → 0), state — состояние окна
    0 пусто / 1 жом стоит / 2 движется (без порогов вида окна — бит движения). Группа: её значение.
    analog (правило value, уровнемер): проценты зоны × scale (10 — 54,3 % → 543, 1 — 54), половина округляется вверх. Камера может быть и не
    жива: пока не вышло «держать», уровнемер отдаёт последнее значение (valid). Значения нет, нет камеры или состояние устарело (now позже
    until: поток камеры завис и состояние не обновляется) → −1 при любом scale.
    Источник с gone (удалённое окно в level / each) → GONE_VALUE, даже если позже появилась зона с тем же id."""
    out = []
    for s in sources:
        if s.get("gone"):
            out.append(GONE_VALUE)
            continue
        res = (states.get(s["camera"]) or {}).get("result") or {}
        bit = NO_DATA if analog else 0
        if analog:
            z = next((q for q in res.get("zones") or [] if q["id"] == s.get("zone")), None)
            if z and z.get("valid") and not (now is not None and z.get("until") is not None and now > z["until"]):
                bit = int(z["pct"] * scale + 0.5)     # не round(): тот даёт 54,5 → 54
        elif s.get("group") is not None:
            for g in res.get("groups") or []:
                # self_alive — значение считается без картинки (этапы по звуку): мёртвое видео его не обнуляет
                if g["id"] == s["group"] and (res.get("alive") or g.get("self_alive")):
                    bit = int(g["value"])
        elif res.get("alive"):
            for z in res.get("zones") or []:
                if z["id"] == s["zone"]:
                    if signal == "pulp":
                        bit = int(z.get("fill") == 1)
                    elif signal == "state" and z.get("state") is not None:
                        bit = int(z["state"])
                    else:
                        bit = int(z["bit"])
        out.append(bit)
    return out


class ScenarioRunner(threading.Thread):
    """Раз в секунду считает сценарии; пишет при изменении значения и не реже write_period_s."""

    def __init__(self, mgr):
        super().__init__(daemon=True, name="scenarios")
        self.mgr = mgr
        self._halt = threading.Event()
        self._sent: dict = {}
        self._fan = FanOut()
        self.status: dict = {}

    def stop(self):
        self._halt.set()

    def snapshot(self) -> list:
        return [dict(v, id=k) for k, v in self.status.items()]

    def tick(self, now: Optional[float] = None):
        now = time.time() if now is None else now
        cfg = self.mgr.cfg
        states = {cid: w.state() for cid, w in list(self.mgr.workers.items())}
        by_link: dict = {}
        on_link: dict = {}          # канал → все его сценарии, и те, что сейчас писать не надо
        live_ids = set()
        table = plc_table(cfg)
        for sc in cfg.get("scenarios", []):
            live_ids.add(sc["id"])
            scale = sc.get("scale", 10)
            bits = source_bits(sc["sources"], states, sc.get("signal", "move"), sc["rule"] == "value", scale, now)
            value = evaluate(sc["rule"], bits)
            targets = scenario_targets(table, sc)
            mb0 = targets[0][1]
            st = self.status.setdefault(sc["id"], {"ok": None, "error": ""})
            prev_outs = st.get("outs") or []
            # статус записи по каждому получателю: первый (out) и остальные (outs_extra) по порядку
            outs = [dict(prev_outs[k]) if k < len(prev_outs) else {"ok": None, "error": ""} for k in range(len(targets))]
            # scale — в статусе рядом с value: интерфейс переводит число в проценты тем форматом, которым оно посчитано
            st.update(name=sc["name"], value=value, bits=bits, plc=bool(mb0 and mb0.get("enable")), out=sc["out"], signal=sc.get("signal", "move"),
                      scale=scale, outs=outs)
            for k, (o, mb) in enumerate(targets):
                e = outs[k]
                e["target"] = "%s:%s · %s" % (mb["host"], mb["port"], mb["device_id"]) if mb else ""
                if o is None:
                    e.update(ok=None, error="")
                    continue
                if mb is None:
                    e.update(ok=False, error="ПЛК %s не найден" % o.get("plc"))
                    continue
                if not mb.get("enable"):
                    e.update(ok=None, error="")
                    continue
                key = (mb["host"], mb["port"], mb["device_id"], bool(mb.get("multi_write")))   # канал + объединять ли запись
                writes = writes_for(sc, bits, value, o)
                rid = (sc["id"], k)
                on_link.setdefault(key[:3], []).append(rid)
                prev = self._sent.get(rid)
                if prev and prev[0] == writes and now - prev[1] < mb["write_period_s"]:
                    continue
                by_link.setdefault(key, []).append((sc, k, writes))
            self._summarize(st)
        jobs = {key: self._job(key, items, on_link[key[:3]], now) for key, items in by_link.items()}
        self._fan.run(jobs, alone=len(on_link) <= 1)
        for sid in list(self.status):
            if sid not in live_ids:
                self.status.pop(sid, None)
        for rid in list(self._sent):
            if rid[0] not in live_ids:
                self._sent.pop(rid, None)

    @staticmethod
    def _summarize(st: dict):
        """Общий статус сценария из статусов получателей: хоть один не записался — False (с текстом первой ошибки), все записались — True."""
        oks = [e["ok"] for e in st["outs"]]
        if False in oks:
            st.update(ok=False, error=next(e["error"] for e in st["outs"] if e["ok"] is False))
        else:
            st.update(ok=True if True in oks else None, error="")

    def _job(self, key: tuple, items: list, same_plc: list, now: float):
        def write():
            link = self.mgr.links.get(*key[:3])
            ok = link.write([w for _, _, ws in items for w in ws], multi=key[3])
            for sc, k, ws in items:
                if ok:
                    self._sent[(sc["id"], k)] = (ws, now)
                st = self.status.get(sc["id"])
                if st and k < len(st["outs"]):
                    st["outs"][k].update(ok=ok, error="" if ok else link.last_error)
                    self._summarize(st)
            if not ok:              # в этом ПЛК теперь неизвестно что — в следующий раз переписываем все его записи
                for rid in same_plc:
                    self._sent.pop(rid, None)
        return write

    def run(self):
        while not self._halt.wait(1.0):
            try:
                self.tick()
            except Exception:
                log.exception("сценарии: сбой расчёта")
