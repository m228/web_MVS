"""Тренажёр в основном приложении: страницы, учебный набор роликов и прокладка к учебному движку сервиса КЗ.

Защита в два слоя. В браузере page/static/js/trainer/sandbox.js не выпускает запросы мимо /api/trainer/.
Здесь TrainerGuard отвечает 403 на любой другой /api/, пришедший со страницы тренажёра (в том числе картинкой).
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

import motion_client

CAMERA_ID = "rtsp_train"
# какие ролики нужны уроку (те же имена, что в motion_service/motion_trainer.py)
PACK = {"zone": ("kiln_still.mp4", "kiln_move.mp4"), "juice": ("juice.mp4",), "gauge": ("gauge.mp4",), "shafts": ("shafts.mp4",),
        "kiln": ("kiln_still.mp4", "kiln_empty.mp4"), "shapes": ("kiln_still.mp4", "kiln_empty.mp4"),
        "forms": ("kiln_still.mp4", "kiln_empty.mp4")}
PACK_FILES = tuple(dict.fromkeys(n for names in PACK.values() for n in names))     # из архива берутся только эти имена, остальное не распаковывается
PACK_MAX = 300 * 1024 * 1024


class TrainerGuard:
    """Чистый ASGI, а не @app.middleware: тот оборачивает ответы и мешает потокам камер замечать обрыв."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path.startswith("/api/") and not path.startswith("/api/trainer/"):
                ref = next((v for k, v in scope.get("headers", []) if k == b"referer"), b"").decode("latin-1")
                if urlsplit(ref).path.startswith("/trainer"):
                    await JSONResponse({"error": "тренажёр: это действие выключено"}, status_code=403)(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def missing_files(pack_dir: Path) -> list:
    return [n for n in PACK_FILES if not (pack_dir / n).is_file()]


def unpack(data: bytes, pack_dir: Path) -> list:
    """Распаковать учебный набор. Берутся только известные имена (папки внутри архива не важны)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("это не zip-архив")
    with z:
        found = {Path(i.filename).name: i for i in z.infolist() if Path(i.filename).name in PACK_FILES}
        if not found:
            raise ValueError("в архиве нет учебных роликов")
        if sum(i.file_size for i in found.values()) > PACK_MAX:
            raise ValueError("архив слишком большой")
        pack_dir.mkdir(parents=True, exist_ok=True)
        for name, info in found.items():
            (pack_dir / name).write_bytes(z.read(info))
    return sorted(found)


def inject(html: str, version: str) -> str:
    """Настоящая страница /multi в режиме тренажёра: заслон — самым первым скриптом, оверлей — последним."""
    q = "?v=" + version
    head = ('<head>\n  <script src="/static/js/trainer/sandbox.js%s"></script>\n'
            '  <link rel="stylesheet" href="/static/trainer.css%s" />' % (q, q))
    tail = "".join('  <script src="/static/js/trainer/%s.js%s"></script>\n' % (n, q) for n in ("lessons", "lesson-juice", "lesson-gauge", "lesson-shafts", "lesson-kiln", "lesson-shapes", "lesson-forms", "overlay")) + "</body>"
    if "<head>" not in html or "</body>" not in html:
        raise ValueError("multi.html: не нашёл <head> или </body>")
    return html.replace("<head>", head, 1).replace("</body>", tail, 1)


def router(page_dir: Path, pack_dir: Path, motion_url: Callable[[], str], version: str) -> APIRouter:
    r = APIRouter()
    no_store = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}

    def call(path: str, body=None, method=None, timeout: float = 5.0):
        res = motion_client._call(motion_url(), "/trainer/" + path, body, method, timeout)
        failed = isinstance(res, dict) and set(res) == {"error"}        # у состояния камеры тоже есть поле error — пустое
        return JSONResponse(res, status_code=409) if failed else res

    def frame(w: int):
        url = motion_client._base(motion_url()) + "/trainer/snapshot?w=%d" % w
        try:
            with motion_client._opener.open(url, timeout=3.0) as resp:
                return resp.read(), resp.headers.get("X-Frame-W") or "0", resp.headers.get("X-Frame-H") or "0"
        except Exception:
            return None

    @r.get("/trainer")
    def menu_page():
        return HTMLResponse((page_dir / "trainer.html").read_text(encoding="utf-8"), headers=no_store)

    @r.get("/trainer/multi")
    def lesson_page():
        return HTMLResponse(inject((page_dir / "multi.html").read_text(encoding="utf-8"), version), headers=no_store)

    @r.get("/api/trainer/status")
    def status():
        res = motion_client._call(motion_url(), "/trainer/status", timeout=2.0)
        online = "error" not in res
        return {"online": online, "error": "" if online else res["error"], "active": bool(online and res.get("active")), "run": res.get("run") if online else None,
                "missing": missing_files(pack_dir), "pack_dir": str(pack_dir),
                "ready": {lesson: all((pack_dir / n).is_file() for n in names) for lesson, names in PACK.items()}}

    @r.post("/api/trainer/pack")
    async def pack(request: Request):
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > PACK_MAX:
                return JSONResponse({"error": "архив слишком большой"}, status_code=413)
        try:
            names = await run_in_threadpool(unpack, bytes(buf), pack_dir)
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return {"ok": True, "files": names, "missing": missing_files(pack_dir)}

    @r.post("/api/trainer/start")
    def start(lesson: str = "zone"):
        return call("start", {"clips_dir": str(pack_dir), "lesson": lesson}, timeout=30.0)

    @r.post("/api/trainer/stop")
    def stop():
        return call("stop", {}, timeout=30.0)

    @r.post("/api/trainer/clip")
    def clip(name: str):
        return call("clip", {"clip": name}, timeout=30.0)

    @r.get("/api/trainer/motion/health")
    def health():
        h = motion_client.health(motion_url())
        return {"online": h is not None, "service": h}

    @r.get("/api/trainer/motion/config")
    def get_config():
        return call("config")

    @r.put("/api/trainer/motion/config")
    def put_config(cfg: dict = Body(...)):
        return call("config", cfg, "PUT", timeout=30.0)

    @r.get("/api/trainer/motion/state")
    def state():
        return call("state")

    @r.get("/api/trainer/motion/camera_state")
    def camera_state():
        return call("camera_state")

    @r.post("/api/trainer/motion/clarity_sample")
    def clarity_sample(req: dict = Body(...)):
        return call("clarity_sample", {"zones": req.get("zones") or [], "seconds": req.get("seconds") or 30})

    @r.post("/api/trainer/motion/window_sample")
    def window_sample(req: dict = Body(...)):
        return call("window_sample", {k: req.get(k) for k in ("points", "frame_size", "what", "color", "empty")})

    @r.get("/api/trainer/motion/history")
    def history(n: int = 300, window: float = 0, points: int = 600):
        return call("history?n=%d&window=%f&points=%d" % (n, window, points))

    @r.get("/api/trainer/motion/stats")
    def stats(window: float = 10800.0):
        return call("stats?window=%f" % window)

    @r.get("/api/trainer/motion/visibility")
    def visibility(window: float = 86400.0):
        return call("visibility?window=%f" % window)

    @r.get("/api/trainer/motion/snapshot")
    def snapshot(w: int = 0):
        got = frame(w)
        if got is None:
            return Response(status_code=404)
        return Response(content=got[0], media_type="image/jpeg", headers={"X-Frame-W": got[1], "X-Frame-H": got[2], "Cache-Control": "no-store"})

    @r.get("/api/trainer/stream")
    async def stream(request: Request):
        async def gen():
            misses = 0
            while misses < 60 and not await request.is_disconnected():     # ~15 с без кадра — движок погашен
                got = await run_in_threadpool(frame, 960)
                if got is None:
                    misses += 1
                else:
                    misses = 0
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + got[0] + b"\r\n"
                await asyncio.sleep(0.25)
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame", headers={"Cache-Control": "no-store"})

    return r
