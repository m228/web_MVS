"""Тренажёр в основном приложении: страницы, учебный набор роликов и прокладка к учебному движку сервиса КЗ.

Защита в два слоя. В браузере page/static/js/trainer/sandbox.js не выпускает запросы мимо /api/trainer/.
Здесь TrainerGuard отвечает 403 на любой другой /api/, пришедший со страницы тренажёра (в том числе картинкой).
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Callable
import urllib.parse
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

import auth as mvs_auth
import motion_client
import trainer_micro
import trainer_pack

CAMERA_ID = "rtsp_train"
# какие ролики нужны уроку (те же имена, что в motion_service/motion_trainer.py)
PACK = {"zone": ("kiln_still.mp4", "kiln_move.mp4"), "juice": ("juice.mp4",), "gauge": ("gauge.mp4",), "shafts": ("shafts_down.mp4", "shafts_up.mp4"), "shafts2": ("shafts_down.mp4", "shafts_up.mp4"),
        "kiln": ("kiln_still.mp4", "kiln_empty.mp4"), "belt": ("belt_empty.mp4", "belt_still.mp4", "belt_move.mp4"), "plc": ("belt_empty.mp4", "belt_still.mp4", "belt_move.mp4"),
        "examkz": ("shaft_empty.mp4", "shaft_still.mp4", "shafts_down.mp4", "shafts_up.mp4"),
        "shapes": ("kiln_still.mp4", "kiln_empty.mp4"), "forms": ("kiln_still.mp4", "kiln_empty.mp4"),
        "pulp": ("shaft_full.mp4", "shaft_empty.mp4", "shaft_still.mp4"), "micro": ("micro_a.zip",), "exam": ("micro_c.zip",)}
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
                page = urlsplit(ref).path
                if page == "/trainer" and (
                    (scope["method"] == "GET" and path == "/api/auth/status")
                    or (scope["method"] == "POST" and path in {"/api/auth/login", "/api/auth/logout", "/api/auth/ping"})
                ):
                    return await self.app(scope, receive, send)
                if page == "/trainer/microscope":       # урок «Микроскоп»: часть адресов страницы отвечает учебная варка
                    cookie = next((v for k, v in scope.get("headers", []) if k == b"cookie"), b"").decode("latin-1")
                    new = trainer_micro.remap(path, scope.get("query_string", b"").decode("latin-1"), cookie) if scope.get("method") == "GET" else None
                    if new:
                        scope = dict(scope, path=new[0], raw_path=new[0].encode(), query_string=new[1].encode("latin-1"))
                        await self.app(scope, receive, send)
                        return
                if page.startswith("/trainer"):
                    await JSONResponse({"error": "тренажёр: это действие выключено"}, status_code=403)(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def missing_files(pack_dir: Path, manifest: dict | None = None) -> list:
    """Что не годится из набора: нет файла или он не совпал с манифестом (размер и sha256)."""
    return [n for n, s in trainer_pack.check(pack_dir, manifest or {}, PACK_FILES).items() if s != "ok"]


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


LESSON_SCRIPTS = ("lessons", "lesson-juice", "lesson-gauge", "lesson-shafts", "lesson-shafts2", "lesson-kiln", "lesson-pulp", "lesson-belt", "lesson-plc", "lesson-shapes", "lesson-forms", "lesson-micro", "lesson-examkz", "lesson-tour", "overlay")


def inject(html: str, version: str, oper: bool = False) -> str:
    """Настоящая страница (/multi, /microscope) в режиме тренажёра: заслон — самым первым скриптом, оверлей — последним.
    oper: показать страницу как оператору (без блоков data-kip), как это делает app._page."""
    q = "?v=" + version
    head = ('<head>\n  <script src="/static/js/trainer/sandbox.js%s"></script>\n'
            '  <link rel="stylesheet" href="/static/trainer.css%s" />' % (q, q))
    tail = "".join('  <script src="/static/js/trainer/%s.js%s"></script>\n' % (n, q) for n in LESSON_SCRIPTS) + "</body>"
    if "<head>" not in html or "</body>" not in html:
        raise ValueError("multi.html: не нашёл <head> или </body>")
    html = html.replace("<head>", head, 1).replace("</body>", tail, 1)
    if oper:
        html = html.replace("</head>", '<style>html:not([data-role="kip"]) [data-kip]{display:none!important}</style></head>', 1)
        html = html.replace("<html", '<html data-role="oper"', 1)
    return html


def router(page_dir: Path, pack_dir: Path, motion_url: Callable[[], str], version: str) -> APIRouter:
    r = APIRouter()
    no_store = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}
    manifest = trainer_pack.load_manifest(page_dir / "static" / "trainer-pack.json")
    loader = trainer_pack.Downloader(pack_dir, manifest, os.environ.get("MVS_TRAINER_PACK_URL", ""))

    q = lambda v: urllib.parse.quote(str(v), safe="")      # noqa: E731

    def call(path: str, body=None, method=None, timeout: float = 5.0):
        res = motion_client._call(motion_url(), "/trainer/" + path, body, method, timeout)
        failed = isinstance(res, dict) and set(res) == {"error"}        # у состояния камеры тоже есть поле error — пустое
        return JSONResponse(res, status_code=409) if failed else res

    def frame(w: int, camera: str = ""):
        url = motion_client._base(motion_url()) + "/trainer/snapshot?w=%d&camera=%s" % (w, urllib.parse.quote(camera, safe=""))
        try:
            with motion_client._opener.open(url, timeout=3.0) as resp:
                return resp.read(), resp.headers.get("X-Frame-W") or "0", resp.headers.get("X-Frame-H") or "0"
        except Exception:
            return None

    @r.get("/api/trainer/version")
    def trainer_version():
        return {"app": version}

    def training_page(html: str):
        watch = '<script src="/static/js/crash-watch.js"></script>'
        html = html.replace("</body>", watch + "</body>")
        html = re.sub(r'((?:src|href)="/static/[^"?]+\.(?:js|css))"', lambda m: m[1] + "?v=" + version + '"', html)
        return HTMLResponse(html, headers=no_store)

    @r.get("/trainer")
    def menu_page():
        return training_page((page_dir / "trainer.html").read_text(encoding="utf-8"))

    @r.get("/trainer/multi")
    def lesson_page():
        return training_page(inject((page_dir / "multi.html").read_text(encoding="utf-8"), version))

    @r.get("/trainer/microscope")
    def micro_page():
        return training_page(inject((page_dir / "microscope.html").read_text(encoding="utf-8"), version, oper=True))

    @r.get("/api/trainer/cv/{rest:path}")
    def micro_cv(rest: str, request: Request):
        return trainer_micro.answer(pack_dir, "cv/" + rest, dict(request.query_params))

    @r.get("/api/trainer/micro/{rest:path}")
    def micro_any(rest: str, request: Request):
        return trainer_micro.answer(pack_dir, "micro/" + rest, dict(request.query_params))

    @r.get("/api/trainer/status")
    def status():
        res = motion_client._call(motion_url(), "/trainer/status", timeout=2.0)
        online = "error" not in res
        files = trainer_pack.check(pack_dir, manifest, PACK_FILES)
        sizes = {n: int(v["size"]) for n, v in manifest["files"].items()}
        lessons = {lesson: {"ready": all(files[n] == "ok" for n in names), "files": list(names),
                            "need": sum(sizes.get(n, 0) for n in names if files[n] != "ok")} for lesson, names in PACK.items()}
        return {"online": online, "error": "" if online else res["error"], "active": bool(online and res.get("active")), "run": res.get("run") if online else None,
                "missing": [n for n, s in files.items() if s != "ok"], "pack_dir": str(pack_dir),
                "ready": {lesson: v["ready"] for lesson, v in lessons.items()},
                "files": files, "sizes": sizes, "lessons": lessons, "can_download": bool(manifest["files"]), "download": loader.status()}

    @r.post("/api/trainer/pack/download")
    def pack_download(lesson: str = "all"):
        """Докачать недостающее и битое: весь набор (lesson=all) или один раздел. Уже годные файлы не качаются."""
        names = PACK_FILES if lesson == "all" else PACK.get(lesson)
        if not names:
            return JSONResponse({"error": "нет такого раздела: %s" % lesson}, status_code=404)
        try:
            return loader.start(list(names))
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=409)

    @r.get("/api/trainer/pack/progress")
    def pack_progress():
        return loader.status()

    @r.post("/api/trainer/pack")
    async def pack(request: Request):
        if mvs_auth.auth.role(request.cookies.get(mvs_auth.COOKIE)) != "kip":
            return JSONResponse({"error": mvs_auth.NEED_KIP}, status_code=403, headers={"X-Need-Role": "kip"})
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > PACK_MAX:
                return JSONResponse({"error": "архив слишком большой"}, status_code=413)
        try:
            names = await run_in_threadpool(unpack, bytes(buf), pack_dir)
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return {"ok": True, "files": names, "missing": missing_files(pack_dir, manifest)}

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

    @r.get("/api/trainer/motion/plc")
    def plc_state():
        return call("plc")

    @r.get("/api/trainer/motion/state")
    def state():
        return call("state")

    @r.get("/api/trainer/motion/camera_state")
    def camera_state(camera: str = ""):
        return call("camera_state?camera=" + q(camera))

    @r.post("/api/trainer/motion/clarity_sample")
    def clarity_sample(req: dict = Body(...)):
        return call("clarity_sample", {"zones": req.get("zones") or [], "seconds": req.get("seconds") or 30})

    @r.post("/api/trainer/motion/window_sample")
    def window_sample(req: dict = Body(...)):
        return call("window_sample", {k: req.get(k) for k in ("points", "frame_size", "what", "color", "empty")})

    @r.get("/api/trainer/motion/history")
    def history(n: int = 300, window: float = 0, points: int = 600, camera: str = ""):
        return call("history?n=%d&window=%f&points=%d&camera=%s" % (n, window, points, q(camera)))

    @r.get("/api/trainer/motion/stats")
    def stats(window: float = 10800.0, camera: str = ""):
        return call("stats?window=%f&camera=%s" % (window, q(camera)))

    @r.get("/api/trainer/motion/visibility")
    def visibility(window: float = 86400.0, camera: str = ""):
        return call("visibility?window=%f&camera=%s" % (window, q(camera)))

    # валы: расчёты пар, подгонка, превью цвета палки; всё на учебном движке
    @r.get("/api/trainer/motion/shafts_live")
    def shafts_live():
        return call("shafts/live", timeout=2.0)

    @r.get("/api/trainer/motion/shafts_history")
    def shafts_history(pair: str, window: float = 3600.0, points: int = 600):
        return call("shafts/history?pair=%s&window=%s&points=%d" % (q(pair), float(window), int(points)))

    @r.get("/api/trainer/motion/shafts_stats")
    def shafts_stats(pair: str, window: float = 3600.0):
        return call("shafts/stats?pair=%s&window=%s" % (q(pair), float(window)))

    @r.post("/api/trainer/motion/shafts_calibrate")
    def shafts_calibrate(req: dict = Body(...)):
        body = {"pair": str(req.get("pair") or "")}
        if req.get("window") is not None:
            body["window"] = float(req["window"])
        return call("shafts/calibrate", body, timeout=10.0)

    @r.get("/api/trainer/motion/autocal")
    def autocal_status(camera: str):
        return call("autocal?camera=" + q(camera), timeout=10.0)

    @r.post("/api/trainer/motion/autocal")
    def autocal_start(req: dict = Body(...)):
        return call("autocal", {"camera": str(req.get("camera") or ""), "seconds": float(req.get("seconds") or 150)}, timeout=10.0)

    @r.post("/api/trainer/motion/autocal/cancel")
    def autocal_cancel(req: dict = Body(...)):
        return call("autocal/cancel", {"camera": str(req.get("camera") or "")}, timeout=10.0)

    @r.post("/api/trainer/motion/autocal/apply")
    def autocal_apply(req: dict = Body(...)):
        return call("autocal/apply", {"camera": str(req.get("camera") or "")}, timeout=20.0)

    @r.get("/api/trainer/motion/rod_pick")
    def rod_pick(camera: str, zone: str, u: float, v: float):
        return call("rod_pick?camera=%s&zone=%s&u=%s&v=%s" % (q(camera), q(zone), float(u), float(v)), timeout=8.0)

    @r.get("/api/trainer/motion/rod_mask")
    def rod_mask(request: Request):
        url = motion_client._base(motion_url()) + "/trainer/rod_mask?" + request.url.query
        try:
            with motion_client._opener.open(url, timeout=8.0) as resp:
                return Response(content=resp.read(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except Exception:
            return Response(status_code=404)

    @r.get("/api/trainer/motion/snapshot")
    def snapshot(w: int = 0, camera: str = ""):
        got = frame(w, camera)
        if got is None:
            return Response(status_code=404)
        return Response(content=got[0], media_type="image/jpeg", headers={"X-Frame-W": got[1], "X-Frame-H": got[2], "Cache-Control": "no-store"})

    @r.get("/api/trainer/stream")
    async def stream(request: Request, cam: str = ""):
        camera = cam if cam.startswith(CAMERA_ID) else ""       # cam=1 из старых страниц — основная камера

        async def gen():
            misses = 0
            while misses < 60 and not await request.is_disconnected():     # ~15 с без кадра — движок погашен
                got = await run_in_threadpool(frame, 960, camera)
                if got is None:
                    misses += 1
                else:
                    misses = 0
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + got[0] + b"\r\n"
                await asyncio.sleep(0.25)
        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame", headers={"Cache-Control": "no-store"})

    return r
