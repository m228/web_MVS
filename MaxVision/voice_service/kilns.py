"""kilns — два микрофона двух печей: чьё это событие. Чистая логика: без ffmpeg, модели, базы и часов (время подаётся снаружи).

Как устроено на заводе с двумя известковыми печами (измерения 05.12):
    ИОП    (печь 1)  свою печь слышит хорошо, печь 2 почти нет — он ГЛАВНЫЙ по печи 1, событий печи 2 из него не берём;
    ИОП 2  (печь 2)  свою печь слышит хорошо, а печь 1 — как громкого «соседа» (громче, чем на ИОП свою печь 2 слышно).

Правила:
    1. Печь 1 = события ИОП своих классов (сброс, засыпка, довески). «Сосед» и «шум» с ИОП в печь не идут.
    2. Печь 2 = события ИОП 2 своих классов, КРОМЕ тех, что оказались печью 1: в окне ±WINDOW_S на ИОП есть свой звук и на ИОП он громче
       на DIFF_DB и больше (абсолютный уровень 2–8 кГц, не «над фоном»). Такое событие переименовывается в «сосед» (info.reason).
       Из-за этого события своих классов с ИОП 2 ждут HOLD_S: ИОП мог принести свой звук позже.
    3. Подтверждение необязательно: у события печи 1 в info.confirmed=True, если в окне ±WINDOW_S на ИОП 2 есть «сосед». Не услышал — не страшно
       (из 50 сбросов ИОП 2 назвал соседом 33), событие печи 1 остаётся как есть.
    4. Отказ микрофона (status): камера не слушается / тишина-нули / по ней нет ни одного события при том, что напарник слышит печь, — дольше DEAD_S.
       У печи ставится «микрофон не слышит»; событий этой печи из другого микрофона не придумывается (правило 1 и 2 такого не умеют).

Камеры без записи в настройках (завод с одной камерой, любые другие камеры) проходят насквозь, как было: поведение не меняется.
"""
from __future__ import annotations

import json
import logging
from bisect import bisect_left, bisect_right
from collections import deque
from pathlib import Path
from typing import Optional

log = logging.getLogger("voice")

OWN = ("1_pervyj", "2_vtoroj", "5_pervyj_dovesok", "6_vtoroj_dovesok")     # звуки печи: сброс, засыпка, их довески
NEIGHBOR = "3_sosed"

WINDOW_S = 4.0       # события двух камер не дальше этого — один и тот же звук (часы камер расходятся: от +2,4 до −0,2 с за день)
DIFF_DB = 10.0       # на главном микрофоне громче настолько дБ — это звук его печи, а не своей
HOLD_S = 5.0         # своё событие ИОП 2 ждёт ИОП: тот отдаёт событие после конца звука и разбора моделью
DEAD_S = 600.0       # 10 минут: цикл печи ≈ 4 мин, за это время хоть два звука должны быть; короче — ложные тревоги на остановках
KEEP_S = 120.0       # столько ts-времени держим события для сопоставления

# камера → {"kiln": печь, для которой микрофон главный; "hears": печь соседа, которую он слышит громко}. По умолчанию пусто: пока печи не выбраны
# в панели «КЗ» (колонка «Звук»), камеры работают как раньше. Пример для завода с двумя печами (ИОП и ИОП 2):
EXAMPLE_CAMERAS = {"rtsp_2": {"kiln": 1}, "rtsp_4": {"kiln": 2, "hears": 1}}


class Config:
    def __init__(self, cameras: Optional[dict] = None, window_s: float = WINDOW_S, diff_db: float = DIFF_DB, hold_s: float = HOLD_S,
                 dead_s: float = DEAD_S):
        src = cameras or {}
        self.cameras = {str(c): {"kiln": _int(v.get("kiln")), "hears": _int(v.get("hears"))} for c, v in src.items() if isinstance(v, dict)}
        self.window_s, self.diff_db, self.hold_s, self.dead_s = float(window_s), float(diff_db), float(hold_s), float(dead_s)

    def main_camera(self, kiln: int) -> Optional[str]:
        return next((c for c, v in self.cameras.items() if v["kiln"] == kiln), None)

    def kilns(self) -> list:
        return sorted({v["kiln"] for v in self.cameras.values() if v["kiln"] is not None} | {v["hears"] for v in self.cameras.values() if v["hears"] is not None})

    def save(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.as_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    def as_dict(self) -> dict:
        return {"cameras": self.cameras, "window_s": self.window_s, "diff_db": self.diff_db, "hold_s": self.hold_s, "dead_s": self.dead_s}


def _int(v) -> Optional[int]:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def load_config(path: Optional[Path]) -> Config:
    """data\\kilns.json: {"cameras": {"rtsp_2": {"kiln": 1}, "rtsp_4": {"kiln": 2, "hears": 1}}, "window_s": 4, "diff_db": 10, "hold_s": 5, "dead_s": 600}.
    Нет файла или он битый — печи не заданы, всё работает как раньше."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else {}
    except (OSError, ValueError) as e:
        log.warning("kilns.json не прочитан, беру настройки по умолчанию: %s", e)
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    keys = {k: raw[k] for k in ("window_s", "diff_db", "hold_s", "dead_s") if isinstance(raw.get(k), (int, float))}
    cams = raw.get("cameras")
    return Config(cams if isinstance(cams, dict) else None, **keys)


class Result:
    """write — события, которые пора записать (уже с итоговым классом); update — [(событие, что дописать в info)] для уже записанных."""

    def __init__(self):
        self.write: list = []
        self.update: list = []

    def extend(self, other: "Result"):
        self.write += other.write
        self.update += other.update

    def __bool__(self):
        return bool(self.write or self.update)


def _near(sorted_ts: list, t: float, r: float) -> list:
    i, j = bisect_left(sorted_ts, t - r), bisect_right(sorted_ts, t + r)
    return list(range(i, j))


class Joiner:
    """Событие {camera, ts, cls, abs_db, …} → Result. Время «сейчас» (now) передаёт вызывающий: в сервисе time.time(), в проверке на записи — своё."""

    def __init__(self, cfg: Optional[Config] = None):
        self.cfg = cfg or Config()
        self._own: dict = {}              # печь → события её главного микрофона своих классов (по возрастанию ts)
        self._near: dict = {}             # печь → «соседи», названные напарником (ts по возрастанию, для подтверждения)
        self._held: list = []             # события напарника своих классов, ждущие главный микрофон
        self._seen: dict = {}             # камера → ts последнего события любого класса
        self._up: dict = {}               # камера → с какого времени звук идёт без перерыва
        self._down: dict = {}             # камера → с какого времени звука нет
        self._ever: set = set()           # камеры, которые вообще слушались: остальных не проверяем (на заводе их может не быть)
        self._fail: dict = {}             # камера → причина отказа

    def set_config(self, cfg: "Config"):
        """Печи выбраны заново (из панели): ждущие события решаются по старой привязке, дальше — по новой."""
        out = self.flush(0, everything=True)
        self.cfg = cfg
        self._own, self._near, self._fail = {}, {}, {}
        return out

    # --- события ---------------------------------------------------------------------------------------------------------------

    def add(self, ev: dict, now: float) -> Result:
        out = Result()
        cam = self.cfg.cameras.get(ev["camera"])
        ev.setdefault("info", {})
        if cam is None:
            out.write.append(ev)
            return out
        self._seen[ev["camera"]] = max(self._seen.get(ev["camera"], 0.0), ev["ts"])
        out.extend(self.flush(now))
        cls, hears = ev["cls"], cam["hears"]
        if hears is not None and cls == NEIGHBOR:
            self._neighbor_heard(ev, hears, out)
        elif hears is not None and cls in OWN and self._can_filter(hears):
            ev["_due"] = now + self.cfg.hold_s
            self._held.append(ev)
            return out
        if cam["kiln"] is not None and cls in OWN and hears is None:
            self._main_own(ev, cam["kiln"])
        out.write.append(ev)
        return out

    def flush(self, now: float, everything: bool = False) -> Result:
        """Решает про события, которые дождались ИОП: свой звук печи 2 или звук печи 1."""
        out = Result()
        rest = []
        for ev in self._held:
            if everything or ev["_due"] <= now:
                self._decide(ev, out)
            else:
                rest.append(ev)
        self._held = rest
        return out

    def _can_filter(self, kiln: int) -> bool:
        """Есть ли с кем сверять: у печи есть главный микрофон и он сейчас слышит."""
        main = self.cfg.main_camera(kiln)
        return main is not None and main not in self._fail

    def _main_own(self, ev: dict, kiln: int):
        lst = self._own.setdefault(kiln, [])
        lst.append(ev)
        near = self._near.get(kiln) or []
        if near and near[bisect_left(near, ev["ts"] - self.cfg.window_s):bisect_right(near, ev["ts"] + self.cfg.window_s)]:
            ev["info"]["confirmed"] = True
        self._trim(lst, ev["ts"])

    def _neighbor_heard(self, ev: dict, kiln: int, out: Result):
        near = self._near.setdefault(kiln, [])
        near.insert(bisect_right(near, ev["ts"]), ev["ts"])
        while near and near[0] < ev["ts"] - max(KEEP_S, self.cfg.dead_s + 60.0):       # «соседи» ещё и свидетельство, что печь работает
            near.pop(0)
        for m in self._own.get(kiln) or []:
            if abs(m["ts"] - ev["ts"]) <= self.cfg.window_s and not m["info"].get("confirmed"):
                m["info"]["confirmed"] = True
                out.update.append((m, {"confirmed": True}))

    def _decide(self, ev: dict, out: Result):
        kiln = self.cfg.cameras[ev["camera"]]["hears"]
        w, best = self.cfg.window_s, None
        if ev.get("abs_db") is not None:
            for m in self._own.get(kiln) or []:
                if abs(m["ts"] - ev["ts"]) <= w and m.get("abs_db") is not None and m["abs_db"] - ev["abs_db"] >= self.cfg.diff_db:
                    if best is None or m["abs_db"] > best["abs_db"]:
                        best = m
        if best is not None:
            ev["info"].update({"was": ev["cls"], "reason": "источник %d громче на %s (+%.0f дБ)" % (kiln, best["camera"], best["abs_db"] - ev["abs_db"])})
            ev["cls"] = NEIGHBOR
            self._neighbor_heard(ev, kiln, out)
        out.write.append(ev)

    @staticmethod
    def _trim(lst: list, ts: float):
        while lst and lst[0]["ts"] < ts - KEEP_S:
            lst.pop(0)

    # --- микрофоны -------------------------------------------------------------------------------------------------------------

    def tick(self, states: list, now: float):
        """states — Hub.states(): [{id, ok, silent_s}]. Раз в несколько секунд."""
        cfg = self.cfg
        live = {s["id"]: s for s in states}
        for cid in cfg.cameras:
            s = live.get(cid)
            if s is not None:
                self._ever.add(cid)
            ok = bool(s and s.get("ok"))
            if ok:
                self._down.pop(cid, None)
                self._up.setdefault(cid, now)
            else:
                self._up.pop(cid, None)
                self._down.setdefault(cid, now)
        for cid in cfg.cameras:
            why = ""
            s = live.get(cid)
            if cid not in self._ever:
                pass
            elif cid in self._down and now - self._down[cid] >= cfg.dead_s:
                why = "звук камеры не принимается %d мин" % ((now - self._down[cid]) // 60)
            elif s and (s.get("silent_s") or 0) >= cfg.dead_s:
                why = "на камере тишина (нули) %d мин" % (s["silent_s"] // 60)
            elif cid in self._up and now - self._up[cid] >= cfg.dead_s and self._mute_while_partner_hears(cid, now):
                why = "за %d мин ни одного звука, хотя второй микрофон регистрирует звук" % (cfg.dead_s // 60)
            if why and cid not in self._fail:
                log.warning("[%s] микрофон не слышит: %s", cid, why)
            elif not why and cid in self._fail:
                log.info("[%s] микрофон снова слышит", cid)
            if why:
                self._fail[cid] = why
            else:
                self._fail.pop(cid, None)

    def _mute_while_partner_hears(self, cid: str, now: float) -> bool:
        kiln = self.cfg.cameras[cid]["kiln"]
        if kiln is None or self.cfg.cameras[cid]["hears"] is not None:
            return False                # напарника, который слышал бы печь этого микрофона, нет (ИОП 2 печь 1 слышит, ИОП печь 2 — почти нет)
        heard = [t for t in self._near.get(kiln) or [] if t >= now - self.cfg.dead_s]
        return len(heard) >= 3 and self._seen.get(cid, 0.0) < now - self.cfg.dead_s

    def status(self) -> dict:
        """Для /health и /state: по печам — какой микрофон главный, слышит ли он."""
        cfg = self.cfg
        kilns = {}
        for k in cfg.kilns():
            main = cfg.main_camera(k)
            confirm = next((c for c, v in cfg.cameras.items() if v["hears"] == k), None)
            kilns[str(k)] = {"camera": main, "confirm_camera": confirm, "mic_ok": main is not None and main not in self._fail,
                             "mic_fail": self._fail.get(main, "") if main else "микрофон источника не задан"}
        return {"kilns": kilns, "mic_fail": dict(self._fail)}
