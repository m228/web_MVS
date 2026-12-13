"""Voice_Service — сервис звука (сайдкар): слушает звук камер, на громкий звук спрашивает PT-модель «что это» и записывает ответ.
Порт по умолчанию 18775 (VOICE_PORT). Отдельный процесс рядом с web_MVS, со своим venv (torch + ultralytics, см. README).

Эндпоинты:
  GET  /health                   — жив ли, какая модель, версия.
  GET  /state                    — камеры, что сейчас слышно, последнее распознанное по каждой.
  GET  /events?limit=&camera=    — последние распознанные звуки.
  GET  /history?camera=&window=  — распознанное камерой за период (до 7 суток) для тренда; guessed — «ожидаемые» свои звуки,
                                   закрытые звуком соседа (по ритму, см. rhythm.py).
  GET  /events.csv               — все распознанные звуки файлом.
  GET  /report?camera=&back=&stall_min= — отчёт за смену (back=0 идущая, 1 прошлая …); /report.csv — он же для Excel.
  GET  /models                   — файлы в model/ и какой из них загружен.
  POST /model/upload?name=x.pt   — залить .pt (сырые байты), сохранить в model/ и сразу загрузить.
  POST /model/load  {"path":…}   — загрузить модель с диска (относительный путь — от папки сервиса).

Без модели сервис слушает, но ничего не записывает.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

import audio
import kilns
import overlap
import rhythm
import shift
from cls_model import MODEL_EXTS
from listener import Hub, motion_cameras
from store import Store

MV_DATA_LAYOUT_VERSION = 2
BASE_DIR = Path(__file__).resolve().parent
log = logging.getLogger("voice")


def _read_version() -> str:
    """Версия сервиса = номер релиза, с которым собран архив (файл VERSION). Из исходников файла нет — «dev»."""
    try:
        return (BASE_DIR / "VERSION").read_text(encoding="utf-8").strip() or "dev"
    except Exception:
        return "dev"


def default_factory(path: str):
    from cls_model import ClsModel
    return ClsModel(path, device=os.environ.get("VOICE_DEVICE") or None)


def create_app(model_dir: Optional[Path] = None, data_dir: Optional[Path] = None, model_factory: Callable = default_factory,
               cameras: Optional[Callable[[], list]] = None, listen: bool = True) -> FastAPI:
    """Приложение. model_factory(path) → объект с .info() и .predict(картинка) — в тестах подменяется заглушкой без torch."""
    if not data_dir and (BASE_DIR.parent / ".maxvision-transfer.json").exists():
        raise RuntimeError("Незавершённое обслуживание данных MaxVision")
    default_data = (BASE_DIR.parent / "data" / "voice" if (BASE_DIR.parent / ".maxvision-data-v2").is_file()
                    else BASE_DIR / "data")
    mdir = Path(model_dir or (BASE_DIR / "model"))
    mdir.mkdir(parents=True, exist_ok=True)
    store = Store(Path(data_dir or default_data) / "voice.db")
    kilns_file = Path(data_dir or default_data) / "kilns.json"
    joiner = kilns.Joiner(kilns.load_config(kilns_file))
    join_lock = threading.RLock()                # события приходят из потока модели, отметки микрофонов — из потока присмотра
    last_file = mdir / "last_model.json"
    motion_url = os.environ.get("MOTION_URL", "").strip() or "http://127.0.0.1:8768"
    version = _read_version()
    started = time.time()
    state = {"model": None, "error": ""}
    run = threading.Lock()                       # модель считает по одной картинке; под ним же и замена модели

    def resolve(p: str) -> str:
        return p if os.path.isabs(p) else str(BASE_DIR / p)

    def load(path: str) -> dict:
        """Загрузить модель и подменить текущую. Бросает при ошибке — старая модель остаётся."""
        m = model_factory(resolve(path))
        with run:
            state["model"], state["error"] = m, ""
        try:
            last_file.write_text(json.dumps({"path": path}, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            log.warning("не удалось запомнить модель: %s", e)
        return m.info()

    def boot():
        """Старт: последняя загруженная модель; не было — model\\best.pt, если лежит."""
        try:
            saved = (json.loads(last_file.read_text(encoding="utf-8")) or {}).get("path")
        except Exception:
            saved = None
        for cand in (saved, str(mdir / "best.pt")):
            if not cand or not os.path.isfile(resolve(cand)):
                continue
            try:
                load(cand)
                return
            except Exception as e:
                state["error"] = "модель %s не загрузилась: %s" % (cand, e)
                log.warning(state["error"])

    def classify(event: dict):
        """Звук → картинка → модель → запись в базу."""
        image = audio.picture(event["clip"])
        with run:
            m = state["model"]
            if m is None:
                return
            probs = m.predict(image)
            name = m.info()["name"]
            cls = max(probs, key=probs.get)
            extra = overlap.refine(event, cls, lambda clip: m.predict(audio.picture(clip)))      # звук соседа мог накрыть свой
        base = {"camera": event["camera"], "camera_name": event["camera_name"], "model": name}
        put({**base, "ts": event["ts"], "cls": cls, "conf": probs[cls], "probs": probs, "peak_db": event["peak_db"], "dur_s": event["dur_s"],
             "abs_db": event.get("abs_db")})
        for x in extra:
            put({**base, "ts": x["ts"], "cls": x["cls"], "conf": x["conf"], "probs": x["probs"], "peak_db": x["peak_db"], "dur_s": x["dur_s"],
                 "abs_db": x.get("abs_db"), "under_neighbor": True})

    def apply(res: kilns.Result):
        """Что решил kilns.Joiner: записать события (класс мог смениться на «сосед») и дописать подтверждения уже записанным."""
        for ev in res.write:
            ev["row"] = store.add(ev["ts"], ev["camera"], ev["camera_name"], ev["cls"], ev["conf"], ev["probs"], ev["peak_db"], ev["dur_s"], ev["model"], ev["info"])
            if ev["info"].get("was"):
                log.info("[%s] %s — это печь соседа, записано «сосед»: %s", ev["camera"], ev["info"]["was"], ev["info"]["reason"])
            log.info("[%s] %s %.0f%% (+%.0f дБ, %.1f с)%s%s", ev["camera"], ev["cls"], ev["conf"] * 100, ev["peak_db"], ev["dur_s"],
                     " под звуком соседа" if ev.get("under_neighbor") else "", " · подтверждён вторым микрофоном" if ev["info"].get("confirmed") else "")
        for ev, patch in res.update:
            if ev.get("row"):
                store.add_info(ev["row"], patch)

    def put(ev: dict):
        with join_lock:
            apply(joiner.add(ev, time.time()))

    def idle_all():
        with join_lock:
            apply(joiner.flush(time.time(), everything=True))

    def idle():
        with join_lock:
            apply(joiner.flush(time.time()))

    def beat(states: list):
        with join_lock:
            joiner.tick(states, time.time())
        if state["model"] is None:
            return
        for c in states:
            if c.get("ok"):
                store.beat(c["id"], time.time())

    hub = Hub(cameras or (lambda: motion_cameras(motion_url)), classify, beat=beat, idle=idle)

    @asynccontextmanager
    async def lifespan(_app):
        if listen:
            hub.start()
        try:
            yield
        finally:
            hub.shutdown()
            idle_all()
            store.close()

    boot()
    app = FastAPI(title="web_MVS voice service", version=version, lifespan=lifespan)
    app.state.hub, app.state.classify, app.state.store, app.state.beat, app.state.joiner = hub, classify, store, beat, joiner
    app.state.flush = idle_all                   # для проверок: решить про все ждущие события немедленно

    def info() -> Optional[dict]:
        m = state["model"]
        return m.info() if m else None

    @app.get("/health")
    def health():
        return {"ok": True, "service": "voice", "version": version, "uptime_s": round(time.time() - started, 1),
                "model": info(), "load_error": state["error"], **joiner.status()}

    @app.get("/kilns")
    def get_kilns():
        """Печи и их микрофоны: какая камера главная, кто подтверждает, не молчит ли микрофон (mic_fail — причина, пусто — слышит)."""
        return {**joiner.status(), "config": joiner.cfg.as_dict()}

    @app.post("/kilns/config")
    async def set_kilns(request: Request):
        """Выбор печей в панели: {"cameras": {"<камера>": {"kiln": 1|2|null, "hears": 1|2|null}}}. Камера без печи — как раньше (насквозь)."""
        body = (await request.json()) or {}
        cams = body.get("cameras")
        if not isinstance(cams, dict):
            return JSONResponse({"error": "нужно поле cameras"}, status_code=400)
        old = joiner.cfg
        cfg = kilns.Config({c: v for c, v in cams.items() if isinstance(v, dict) and (v.get("kiln") or v.get("hears"))},
                           old.window_s, old.diff_db, old.hold_s, old.dead_s)
        cfg.save(kilns_file)
        with join_lock:
            apply(joiner.set_config(cfg))
        return {"status": "ok", **joiner.status(), "config": cfg.as_dict()}

    @app.get("/state")
    def get_state():
        cams = hub.states()
        for c in cams:
            c["last"] = next(iter(store.last(1, c["id"])), None)
            c["kiln"] = (joiner.cfg.cameras.get(c["id"]) or {}).get("kiln")
            c["hears"] = (joiner.cfg.cameras.get(c["id"]) or {}).get("hears")
            c["mic_fail"] = joiner.status()["mic_fail"].get(c["id"], "")
        return {"model": info(), "load_error": state["error"], "error": hub.error, "cameras": cams, **joiner.status()}

    @app.get("/events")
    def events(limit: int = 50, camera: str = ""):
        return {"events": store.last(limit, camera or None)}

    @app.get("/history")
    def history(camera: str, window: float = 3600.0):
        """Распознанное камерой за последние window секунд (до 7 суток) — для тренда в панели."""
        window = max(60.0, min(float(window), 7 * 86400.0))
        now = time.time()
        events = store.history(camera, now - window)
        return {"now": now, "window": window, "events": events, "guessed": rhythm.guess(events)}

    def shift_report(camera: str, back: int, stall_min: float) -> dict:
        now = time.time()
        start, end = shift.bounds(now, back)
        since = start - shift.LOOK_S
        beats, first = store.beats(camera, since, min(end, now))
        return shift.report(store.between(camera, since, min(end, now)), beats, first, start, end, now, max(0.0, min(float(stall_min), 240.0)) * 60)

    @app.get("/report")
    def report(camera: str, back: int = 0, stall_min: float = 6.0):
        return shift_report(camera, back, stall_min)

    @app.get("/report.csv")
    def report_csv(camera: str, back: int = 0, stall_min: float = 6.0, name: str = ""):
        r = shift_report(camera, back, stall_min)
        fn = "smena_%s.csv" % time.strftime("%Y%m%d_%H", time.localtime(r["start"]))
        return Response(("\ufeff" + shift.csv_text(r, name or camera)).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="%s"' % fn})

    @app.get("/events.csv")
    def events_csv():
        return Response(("﻿" + store.csv_text()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="voice_events.csv"'})

    @app.get("/models")
    def models():
        m = info()
        files = sorted(p.name for p in mdir.iterdir() if p.is_file() and p.suffix.lower() in MODEL_EXTS)
        return {"files": files, "current": m["name"] if m else None}

    @app.post("/model/load")
    async def model_load(request: Request):
        path = ((await request.json()) or {}).get("path")
        if not path:
            return JSONResponse({"error": "не указан путь к модели"}, status_code=400)
        try:
            return {"status": "ok", "model": await run_in_threadpool(load, path)}
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @app.post("/model/upload")
    async def model_upload(request: Request, name: str = "model.pt"):
        raw = await request.body()
        if not raw or len(raw) < 1000:
            return JSONResponse({"error": "файл пустой или слишком маленький"}, status_code=400)
        safe = "".join(c for c in os.path.basename(name) if c.isalnum() or c in "-_.").lstrip(".") or "model.pt"
        if not safe.lower().endswith(MODEL_EXTS):
            safe += ".pt"
        dst, part = mdir / safe, mdir / (safe + ".part.pt")

        def save_and_load():
            part.write_bytes(raw)
            try:
                model_factory(str(part))                 # битый файл не должен затереть рабочий с тем же именем
                part.replace(dst)
            finally:
                part.unlink(missing_ok=True)
            return load(str(Path("model") / safe) if mdir == BASE_DIR / "model" else str(dst))

        try:
            return {"status": "ok", "saved": str(dst), "size": len(raw), "model": await run_in_threadpool(save_and_load)}
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    return app


def main():
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    port = int(os.environ.get("VOICE_PORT", "18775"))
    host = os.environ.get("VOICE_HOST", "127.0.0.1")
    root = BASE_DIR.parent
    if (root / "data_layout.py").is_file():
        sys.path.insert(0, str(root))
        from data_layout import installation_lock
        with installation_lock(root, False):
            uvicorn.run(create_app(), host=host, port=port, log_level="warning")
    else:
        uvicorn.run(create_app(), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
