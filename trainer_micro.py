"""Урок «Микроскоп»: ответы страницы микроскопа из учебной варки (zip из scripts/make_micro_pack.py).

Только чтение. Настоящие микроскоп, база и камера не трогаются. Страница урока спрашивает те же адреса, что и обычная
(/api/cv/..., /api/micro/telemetry); заслон sandbox.js переводит их сюда и дописывает к каждому pack=a|c (какая варка) и k=N
(номер пробы на ползунке: что позже N, «ещё не снято» и в ответах не появляется).
"""
from __future__ import annotations

import json
import re
import threading
import zipfile
from pathlib import Path

from fastapi.responses import JSONResponse, Response

PACKS = {"a": "micro_a.zip", "c": "micro_c.zip"}
TS_RE = re.compile(r"[0-9_-]+")
_lock = threading.Lock()
_open: dict = {}


# что страница урока микроскопа может спросить у обычных адресов: сервер сам переводит это сюда (в том числе картинки и потоки)
ALLOWED = re.compile(r"^/api/(cv/(last|prev|samples|result|probe_sieve|thumb|overlay|objects|trend|trend/days|boils|report|others/report|health|settings"
                     r"|fracture/settings|recompute_state|model|model_check|anomaly/live)|micro/telemetry|camera/stream)$")


def remap(path: str, query: str, cookie: str):
    """(новый путь, новый запрос) для запроса страницы урока; None — этот адрес в уроке закрыт.
    Какая варка и какая проба на ползунке, страница кладёт в cookie trmk=<a|c>:<номер>."""
    if not ALLOWED.match(path):
        return None
    pack, k = "a", "0"
    for part in (cookie or "").split(";"):
        name, _, val = part.strip().partition("=")
        if name == "trmk":
            m = re.fullmatch(r"([ac]):(\d{1,4})", val)
            if m:
                pack, k = m.group(1), m.group(2)
    tail = "micro/frame" if path == "/api/camera/stream" else path[len("/api/"):]
    extra = "pack=%s&k=%s" % (pack, k)
    return "/api/trainer/" + tail, (query + "&" if query else "") + extra


class Boil:
    def __init__(self, path: Path):
        self.z = zipfile.ZipFile(path)
        self.cache: dict = {}
        self.lock = threading.Lock()
        self.meta = self.json("meta.json")
        self.probes = self.meta["probes"]

    def json(self, name: str):
        with self.lock:
            if name not in self.cache:
                self.cache[name] = json.loads(self.z.read(name).decode("utf-8"))
            return self.cache[name]

    def raw(self, name: str):
        with self.lock:
            try:
                return self.z.read(name)
            except KeyError:
                return None

    def index(self, k) -> int:
        try:
            k = int(k)
        except (TypeError, ValueError):
            k = len(self.probes) - 1
        return max(0, min(k, len(self.probes) - 1))

    def has(self, ts: str, k: int) -> bool:
        return bool(TS_RE.fullmatch(ts or "")) and ts in self.probes[:k + 1]


def boil(pack_dir: Path, key: str):
    name = PACKS.get(key)
    path = pack_dir / name if name else None
    if not path or not path.is_file():
        return None
    with _lock:
        b = _open.get(key)
        if b is None or Path(b.z.filename) != path:
            b = _open[key] = Boil(path)
    return b


def meta(b: Boil) -> dict:
    """Что нужно ползунку: по пробам время, СВ, стадия."""
    tr = b.json("trend.json")
    sv = []
    for ts in b.probes:
        r = b.json("probes/%s/result.json" % ts)
        sv.append(r.get("sv"))
    return {"n": len(b.probes), "probes": b.probes, "t": tr["t"], "sv": sv, "stage": tr["stage"], "boil": tr["boil"], "outlier": outlier(tr["series"]["mean"]),
            "bad_focus": (b.meta.get("exam") or {}).get("bad_focus", [])}


def outlier(vals: list) -> int:
    """Проба, которая сильнее всего не похожа на соседей по среднему размеру (по 4 слева и справа): её урок просит найти."""
    best, at = 0.0, 0
    for i, v in enumerate(vals):
        near = sorted(x for j, x in enumerate(vals[max(0, i - 4):i + 5], start=max(0, i - 4)) if j != i and x)
        if v and near:
            med = near[len(near) // 2]
            dev = abs(v - med) / med
            if dev > best:
                best, at = dev, i
    return at


def telemetry(b: Boil, k: int) -> dict:
    r = b.json("probes/%s/result.json" % b.probes[k])
    plc = r.get("plc") or {}
    sv = r.get("sv")
    values = {"sv": sv, "stage": r.get("stage"), "substage": plc.get("substage"), "temp_app": plc.get("temp_app"), "level": plc.get("level"),
              "current": plc.get("current"), "press_top": plc.get("press_top"), "v_syrup": plc.get("v_syrup"), "v_water": plc.get("v_water")}
    fsm = {"sv": sv, "stage": r.get("stage"), "step": "проба", "label": "учебная варка", "mode": 0, "cyclic": True, "stage_ok": True,
           "manual": False, "fault": False, "hw_idle": True, "valve_tube": False, "valve_glass": False}
    return {"connection": {"connected": True}, "telemetry": {}, "fsm": fsm, "plc": {"enabled": True, "connected": True, "protocol": "modbus", "values": values}, "ext": {}}


def _defaults() -> dict:
    import plate_config
    cv = json.loads(json.dumps(plate_config.DEFAULTS["cv"]))
    cv["enabled"] = True
    return cv


def _nofrac(obj):
    """В уроке разломы выключены: размеры и рассев остаются, красных контуров и пометок «разлом» нет."""
    if isinstance(obj, dict):
        return {k: ({} if k == "fracture" else _nofrac(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_nofrac(v) for v in obj]
    return obj


def answer(pack_dir: Path, name: str, q: dict):
    """name — путь после /api/trainer/ (cv/result, micro/telemetry, ...). q — параметры запроса."""
    b = boil(pack_dir, q.get("pack") or "a")
    if b is None:
        return JSONResponse({"error": "учебная варка не скачана"}, status_code=409)
    k = b.index(q.get("k"))
    ts = q.get("ts") or ""
    last = k == len(b.probes) - 1

    def res(ts_):
        return _nofrac(b.json("probes/%s/result.json" % ts_))

    if name == "micro/meta":
        return meta(b)
    if name == "micro/telemetry":
        return telemetry(b, k)
    if name == "micro/frame":
        return _image(b, b.probes[k], q.get("idx"), "frame")
    if name == "cv/last":
        return res(b.probes[k])
    if name == "cv/prev":
        return res(b.probes[k - 1]) if k > 0 else {"empty": True}
    if name == "cv/samples":
        return {"samples": _nofrac([s for s in b.json("archive.json")["samples"] if s["ts"] in b.probes[:k + 1]])}
    if name == "cv/result":
        return res(ts) if b.has(ts, k) else {"empty": True}
    if name == "cv/probe_sieve":
        return b.json("probes/%s/sieve.json" % ts) if b.has(ts, k) else {"empty": True}
    if name == "cv/thumb":
        return _image(b, ts, 0, "thumb") if b.has(ts, k) else Response(status_code=404)
    if name == "cv/overlay":
        return _image(b, ts, q.get("idx"), "frame") if b.has(ts, k) else Response(status_code=404)
    if name == "cv/objects":
        if not b.has(ts, k):
            return {"objects": []}
        try:
            return {"objects": json.loads((b.raw("probes/%s/objects_%d.json" % (ts, int(q.get("idx") or 0))) or b"[]").decode("utf-8"))}
        except ValueError:
            return {"objects": []}
    if name == "cv/trend":
        tr = b.json("trend.json")
        n = k + 1
        want = [x for x in (q.get("series") or "").split(",") if x] or ["small", "medium", "large", "reject", "mean", "median"]
        out = {key: (v[:n] if isinstance(v, list) else {s: v[s][:n] for s in want if s in v} if key == "series" else v) for key, v in tr.items()}
        out["modes"] = []
        return out
    if name == "cv/trend/days":
        return b.json("days.json")
    if name == "cv/boils":
        if int(q.get("offset") or 0) > 0:
            return {"boils": []}
        return {"boils": b.json("boils_final.json") if last else b.json("boils_open.json").get(b.probes[k], [])}
    if name == "cv/report":
        return b.json("report_full.json" if last else "report_empty.json")
    if name == "cv/others/report":
        return {"plants": []}
    if name == "cv/health":
        return {"enabled": True, "service_url": "training://cv", "online": True, "service": {"version": "учебный", "detector": {"name": "учебная модель", "device": "cpu"}},
                "analysis": {"state": "idle", "message": "учебная варка"}}
    if name == "cv/settings":
        return _defaults()
    if name == "cv/fracture/settings":
        return dict(_defaults().get("fracture") or {}, enabled=False)
    if name == "cv/recompute_state":
        return {"running": False, "n": None, "error": None}
    if name == "cv/model":
        return {"name": "учебная модель", "device": "cpu", "names": {}}
    if name == "cv/model_check":
        return {"ref": {"present": True, "dir": ""}, "online": True, "state": {"running": False}, "stale": False, "current_tag": "учебная",
                "last": {"t": b.meta["t1"], "ok": True, "tag": "учебная", "zone": {"fines_rel": 0.4, "size_rel": -1.2, "found": 97}, "verdict": {"reasons": []}}}
    if name == "cv/anomaly/live":
        return {"state": "idle", "items": []}
    return JSONResponse({"error": "учебная варка: такого ответа нет"}, status_code=404)


def _image(b: Boil, ts: str, idx, kind: str):
    if not TS_RE.fullmatch(ts or ""):
        return Response(status_code=404)
    if kind == "thumb":
        data = b.raw("probes/%s/thumb.jpg" % ts)
    else:
        try:
            i = int(idx or 0)
        except (TypeError, ValueError):
            i = 0
        data = b.raw("probes/%s/frame_%d.jpg" % (ts, i))
    if data is None:
        return Response(status_code=404)
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})
