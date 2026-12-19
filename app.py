from data_layout import location
import warnings
# websockets не используем (стрим через MJPEG/HTTP); гасим DeprecationWarning от uvicorn+websockets 14+
warnings.filterwarnings("ignore", message=r".*websockets\.legacy is deprecated.*")
warnings.filterwarnings("ignore", message=r".*WebSocketServerProtocol is deprecated.*")

import asyncio
import json
import re
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Query, Body, Request
from fastapi.responses import FileResponse, StreamingResponse, Response, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from logger import get_events, log_event

from camera_core import manager, build_rtsp_url, replace_host_in_url
from camera_core.mjpeg import MjpegResponse
import crash_guard
import crash_report
import host_load
import plate_config
import camera_params
import rtsp_store
import scan_service
import save_settings
import net_tools
import updater
import auto_update
from microscope_service import micro
import microscope_fsm
import plc_source
import opcua_client
import cv_client
import video_client
import motion_client
import trainer_api
import level_client
import voice_client
import data_pack
import camera_pack
from fastapi import HTTPException
import auth as mvs_auth
from perf_stats import PERF
import cam_events
import cam_monitor
import day_capture
import cam_report
import services
import sysmon
import substages
import fracture_lab
import cv_store
import db
import autostart
import ui_store
import preview_cache
import multi_config as multi_file          # имя multi_config занято маршрутом /api/multi/config
from paths import read_version, BUNDLE_DIR, DATA_DIR


def api_log(source: str, message: str, level: str = "info", payload: dict | None = None):
    log_event(source, message, level, payload)


def _is_rtsp_scheme(url: str) -> bool:
    # только rtsp(s): иначе cv2.VideoCapture открыл бы file://, http:// и пр.
    # (чтение локальных файлов / запросы во внутреннюю сеть — SSRF)
    return urlparse(url or "").scheme.lower() in ("rtsp", "rtsps")


def _rtsp_workers_snapshot() -> dict:
    # копия реестра под его замком: воркеры создаются из запросов, итерация по живому словарю могла бы упасть
    with manager._registry_lock:
        return dict(manager.rtsp_workers)


monitor = cam_monitor.Monitor(_rtsp_workers_snapshot, lambda: _motion_url(), motion_client.state,
                              shot_fn=motion_client.snapshot, cfg_fn=lambda: plate_config.load().get("cam_snapshots"))


def _day_capture_cams() -> list:
    return [{**e, "serial": manager._saved_rtsp_serial(e)} for e in rtsp_store.load() if e.get("url")]


def _motion_load_state() -> dict:
    return motion_client.state(_motion_url(), timeout=1.5)


# замер нагрузки ПК для панели на /multi; считает только по запросу страницы, фоновых потоков нет
_load_meter = host_load.LoadMeter(workers_fn=_rtsp_workers_snapshot, cameras_fn=rtsp_store.load,
                                  motion_cfg_fn=lambda: motion_client.get_config(_motion_url()),
                                  motion_state_fn=_motion_load_state, motion_url_fn=lambda: _motion_url())


# новая RTSP-камера: сутки кадров раз в 20 минут (data\day_shots), см. day_capture.py
day_cap = day_capture.DayCapture(_day_capture_cams, lambda c: manager.grab_rtsp_frame(c["serial"], c["url"]),
                                 location(DATA_DIR, "day_capture.json"), location(DATA_DIR, "day_shots"))


def _reopen_page_after_crash() -> None:
    """Поднялись после вылета: открытая вкладка перезагрузится сама; если её нет, а автостарт включён — откроем."""
    cfg = plate_config.load()
    page = "microscope" if cfg.get("cycle_autostart") else "multi" if cfg.get("multi_autostart") else ""
    if page:
        crash_guard.reopen_page_if_missing("http://localhost:%d/%s" % (crash_guard.APP_PORT, page))


@asynccontextmanager
async def lifespan(app: FastAPI):
    api_log("app", "Запуск приложения")
    # удалённый мониторинг: запись старта (перезагрузка ПК / перезапуск приложения) и «пульс» на сервер Макса; не должен мешать запуску
    try:
        sysmon.start()
    except Exception as e:
        api_log("app", "Мониторинг не запустился: %s" % e, "error")
    # автообновление: раз в 30 мин проверяет релиз, качает заранее, перезапускает после варки (окно — micro.restart_window),
    # а без микроскопа — днём, 08:00–20:00 (auto_update.hours_window)
    try:
        auto_update.start(window_fn=micro.restart_window, micro_fn=micro.active)
    except Exception as e:
        api_log("app", "Автообновление не запустилось: %s" % e, "error")
    # сайдкары (cv_service, video_service), если установлены рядом: поднимаем фоном сразу — CV-модель грузится долго
    services.start()
    # версии Python/genicam/harvesters + дата .cti — видно, не обновилась ли
    # библиотека (типовая причина "драйвер раньше работал, теперь нет")
    manager.log_environment()
    manager.load_driver()
    # даём продюсеру время на обнаружение камер, иначе первый опрос ловит ошибки
    await asyncio.sleep(2.0)
    manager.scan_cams()
    # плата микроскопа + автомат (пытается подключиться к плате; без неё — тихий реконнект).
    # Поднимаем ТОЛЬКО если микроскоп включён галочкой на главной (micro_enabled).
    if services.micro_enabled(plate_config.load()):
        micro.start()
    else:
        api_log("app", "Микроскоп выключен (галочка или нет CV-сервиса рядом) — плата/ПЛК не поднимаются")
    # RTSP-камеры с галочкой «автоподключение» поднимаем сами: захват фоновый,
    # поэтому съёмка/автосохранение идут без открытого браузера (см. camera_core)
    manager.resume_rtsp_autostart()
    # журнал событий камер (связь, серые кадры, КЗ, зоны) пишется в фоне — без открытой страницы
    try:
        monitor.start()
    except Exception as e:                          # журнал камер не должен мешать запуску всего приложения
        api_log("app", "Журнал событий камер не запустился: %s" % e, "error")
    day_cap.start()
    # задачу автозапуска, созданную прежними версиями, Windows завершала бы через 3 дня — поправляем фоном
    threading.Thread(target=autostart.ensure_settings, name="autostart-settings", daemon=True).start()
    autostart.migrate_later()                          # брандмауэр сразу, задача через 5 минут — на MaxVision.exe
    if crash_guard.restarted():
        _reopen_page_after_crash()
    yield
    scan_service.job.stop()                            # идущий скан не должен держать остановку приложения
    auto_update.stop()
    monitor.stop()
    day_cap.stop()
    micro.stop()
    api_log("app", "Остановка приложения")
    sysmon.stop()                                      # последним: отметка «штатная остановка» для следующего старта


# фронтенд лежит в бандле (под заморозкой — в _internal, см. paths.BUNDLE_DIR),
# поэтому пути строим от BUNDLE_DIR, а не относительно CWD запуска
PAGE_DIR = BUNDLE_DIR / "page"

app = FastAPI(lifespan=lifespan)
app.add_middleware(mvs_auth.AuthMiddleware)       # режимы «Оператор» / «КИП», см. auth.py
# Страницы и скрипты не кэшируем «вслепую»: после обновления приложения браузер обязан сверить файл (304, если не менялся) —
# иначе новая страница с СТАРЫМ скриптом из кэша ломает поля и кнопки (мелочь не ломалась бы, но сохранение/применение отваливалось).
_NOCACHE = {"Cache-Control": "no-cache"}


class _NoCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if path.endswith((".js", ".css", ".html")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", _NoCacheStatic(directory=str(PAGE_DIR / "static")), name="static")
# тренажёр: заслон от записей со своей страницы и свои маршруты (_motion_url объявлен ниже — берём через lambda)
app.add_middleware(trainer_api.TrainerGuard)
app.include_router(trainer_api.router(PAGE_DIR, DATA_DIR / "data" / "training_pack", lambda: _motion_url(), read_version()))


_STATIC_REF = re.compile(r'((?:src|href)="/static/[^"?]+\.(?:js|css))"')


def _page(name: str) -> HTMLResponse:
    """HTML-страница со скриптами/стилями вида /static/js/x.js?v=<версия>: после обновления адрес новый, и браузер
    физически не может взять старый файл из кэша (смесь нового HTML и старого JS ломала кнопки)."""
    html = (PAGE_DIR / name).read_text(encoding="utf-8")
    ver = BOOT_VERSION
    # на каждой странице: перезагрузиться после вылета и показать плашку с отчётом
    html = html.replace("</body>", '<script src="/static/js/crash-watch.js"></script>\n<script src="/static/js/auth.js"></script>\n</body>')
    # блоки с data-kip скрыты, пока не КИП; роль известна уже в HTML, поэтому без мигания при загрузке
    html = html.replace("</head>", '<style>html:not([data-role="kip"]) [data-kip]{display:none!important}</style>\n</head>', 1)
    html = html.replace("<html", '<html data-role="%s"' % mvs_auth.VIEW.get(), 1)
    return HTMLResponse(_STATIC_REF.sub(lambda m: m.group(1) + "?v=" + ver + '"', html), headers=_NOCACHE)


# ---------- Режимы «Оператор» / «КИП» (см. auth.py) ----------

def _auth_token(request: Request, response: Response) -> str:
    """Токен браузера из cookie; нет — выдаём."""
    tok = request.cookies.get(mvs_auth.COOKIE)
    if not tok:
        tok = mvs_auth.new_token()
        response.set_cookie(mvs_auth.COOKIE, tok, httponly=True, samesite="lax", max_age=31536000)
    return tok


def _auth_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _need_kip():
    return Response(json.dumps({"detail": mvs_auth.NEED_KIP, "need": "kip"}, ensure_ascii=False), status_code=403,
                    media_type="application/json", headers={"X-Need-Role": "kip"})


@app.get("/api/auth/status")
def auth_status(request: Request, response: Response):
    a = mvs_auth.auth
    tok = _auth_token(request, response)
    cfg = a.settings()
    response.headers["Cache-Control"] = "no-store"
    return {"role": a.role(tok), "view": a.view(tok), "left_s": a.left_s(tok), "never": cfg["never"], "mode": cfg["mode"],
            "lock_s": a.lock_left(_auth_ip(request)), "closed_pages": list(mvs_auth.CLOSED_PAGES)}


@app.post("/api/auth/login")
def auth_login(request: Request, response: Response, body: dict = Body(default={})):
    tok = _auth_token(request, response)
    ok, err, lock_s = mvs_auth.auth.login(tok, str((body or {}).get("password") or ""), _auth_ip(request))
    return {"ok": ok, "error": err, "lock_s": lock_s}


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    mvs_auth.auth.logout(request.cookies.get(mvs_auth.COOKIE))
    return {"ok": True}


@app.post("/api/auth/ping")
def auth_ping(request: Request):
    """Реальное действие пользователя (клик, ввод) — продлевает КИП. Фоновые запросы страницы этого не делают."""
    return {"kip": mvs_auth.auth.touch(request.cookies.get(mvs_auth.COOKIE))}


@app.get("/api/auth/settings")
def auth_settings_get(request: Request):
    if mvs_auth.auth.role(request.cookies.get(mvs_auth.COOKIE)) != "kip":
        return _need_kip()
    return mvs_auth.auth.settings()


@app.post("/api/auth/settings")
def auth_settings_set(request: Request, body: dict = Body(default={})):
    if mvs_auth.auth.role(request.cookies.get(mvs_auth.COOKIE)) != "kip":
        return _need_kip()
    return mvs_auth.auth.save_settings(body)


@app.get("/api/auth/denied")
def auth_denied(request: Request):
    """Что вызывал оператор из закрытого (журнал режима log): по нему собирается список разрешённого."""
    if mvs_auth.auth.role(request.cookies.get(mvs_auth.COOKIE)) != "kip":
        return _need_kip()
    return {"mode": mvs_auth.auth.mode(), "calls": mvs_auth.auth.denied()}


@app.get("/")
def home():
    return _page("index.html")


@app.get("/camera")
def camera():
    return _page("camera.html")


@app.get("/rtsp")
def rtsp_page():
    return _page("rtsp.html")


@app.get("/multi")
def multi_page():
    return _page("multi.html")


@app.get("/network")
def network_page():
    return _page("network.html")


@app.get("/scan")
def scan_page():
    return _page("scan.html")


@app.get("/monitor")
def monitor_page():
    return _page("monitor.html")


# ---------- Удалённый мониторинг (sysmon): «пульс» ПК на сервер Макса ----------

@app.get("/api/sysmon/state")
def sysmon_state():
    """Всё для страницы «Мониторинг»: снимок «как дела», тревоги, состояние отправки, настройки (без токена), последние старты."""
    ag = sysmon.agent()
    if ag is None:
        return {"error": "мониторинг не запущен"}
    return ag.state()


@app.get("/api/sysmon/starts")
def sysmon_starts(limit: int = 50):
    """Журнал запусков приложения: перезагрузка ПК / перезапуск / обновление, сколько не работало."""
    return {"items": sysmon.starts(max(1, min(limit, 500)))}


@app.get("/api/sysmon/config")
def sysmon_config():
    return sysmon.public_config()


@app.post("/api/sysmon/config")
def sysmon_config_save(payload: dict = Body(...)):
    """Сохранить настройки отправки (адрес, токен, имя завода, интервал, галочка). POST, а не GET: токен не должен попадать в адрес запроса."""
    try:
        cfg = sysmon.save_config(payload)
    except ValueError as e:
        return {"status": "error", "error": str(e)}
    return {"status": "ok", "config": sysmon.public_config(cfg)}


@app.post("/api/sysmon/enroll_now")
def sysmon_enroll_now():
    """Кнопка «Отправить заявку на сервер»: заявка на регистрацию сразу, не ждём минуту. POST — меняет состояние."""
    ag = sysmon.agent()
    if ag is None:
        return {"ok": False, "state": "off", "error": "мониторинг не запущен"}
    res = ag.enroll_now()
    api_log("api.sysmon.enroll_now", "Заявка на регистрацию по кнопке: %s" % res.get("state"), "info" if res.get("ok") else "warn")
    return res


@app.get("/api/sysmon/send_test")
def sysmon_send_test():
    """Отправить пульс прямо сейчас и вернуть ответ сервера («Проверить связь»)."""
    ag = sysmon.agent()
    if ag is None:
        return {"ok": False, "error": "мониторинг не запущен"}
    res = ag.send(force=True)
    api_log("api.sysmon.send_test", "Проверка связи с сервером мониторинга: " + ("ок" if res.get("ok") else res.get("error", "ошибка")),
            "info" if res.get("ok") else "warn")
    return res


@app.get("/microscope")
def microscope_page():
    # если микроскоп выключен галочкой на главной — заглушка вместо страницы
    if not services.micro_enabled(plate_config.load()):
        return HTMLResponse(
            "<!doctype html><html lang=ru><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Микроскоп выключен</title>"
            "<style>body{margin:0;min-height:100vh;display:flex;align-items:center;"
            "justify-content:center;background:#0f1117;color:#e6e8ee;"
            "font-family:system-ui,Segoe UI,Arial,sans-serif}.b{text-align:center;"
            "padding:32px}.b h1{font-size:1.5rem;margin:0 0 10px}.b p{color:#9aa0ad;"
            "margin:0 0 22px}.b a{display:inline-block;padding:10px 20px;border-radius:10px;"
            "background:#3b5bdb;color:#fff;text-decoration:none;font-weight:600}</style>"
            "</head><body><div class=b><h1>Микроскоп выключен</h1>"
            "<p>Включите его галочкой на главной странице.</p>"
            "<a href='/'>На главную</a></div></body></html>", headers=_NOCACHE)
    return _page("microscope.html")


@app.get("/api/micro/enabled")
def micro_enabled_get():
    return {"enabled": services.micro_enabled(plate_config.load())}


@app.post("/api/micro/enabled")
def micro_enabled_set(on: int):
    enabled = bool(on)
    plate_config.save({"micro_enabled": enabled})
    if enabled:
        micro.start()      # поднять плату/ПЛК/автомат на лету
    else:
        micro.stop()       # разорвать связь с платой/ПЛК немедленно
    api_log("api.micro.enabled", "Микроскоп включён/выключен галочкой", payload={"enabled": enabled})
    return {"enabled": enabled}


@app.get("/api/debug/logs")
def api_debug_logs(since_id: int = 0):
    return get_events(since_id)


# версия поставки + окружение (Python/genicam/harvesters + .cti) — удобно проверить
# на целевой машине, что обновление применилось и драйвер тот же
@app.get("/api/debug/info")
def api_debug_info():
    return {
        "version": read_version(),
        "data_dir": str(DATA_DIR),
        "bundle_dir": str(BUNDLE_DIR),
        **manager.log_environment(),
    }


# --- самообновление из релизов GitHub (см. updater.py) ---

@app.get("/api/update/check")
def api_update_check():
    api_log("api.update", "Проверка обновлений")
    return updater.check_latest()


@app.get("/api/update/state")
def api_update_state():
    """Состояние автообновления из кэша фонового потока (без сети и без записи в журнал): страницы опрашивают его каждые несколько секунд.
    staged — версия, уже скачанная и готовая к перезапуску; auto.restart_in_s — идёт отсчёт автоперезапуска (плашка «Отмена»)."""
    ag = auto_update.agent()
    if ag is None:
        return {**updater.source_state(), "current": read_version(), "latest": None, "staged": None, "downloading": False, "last_check": None, "error": "",
                "auto": {"enabled": False, "restart": False, "interval_min": None, "restart_in_s": None, "waiting_for": ""}}
    return {**ag.state(), **updater.source_state()}


@app.get("/api/update/sources")
def api_update_sources():
    return updater.refresh_sources()


@app.get("/api/update/sources/{source}")
def api_update_source(source: str):
    if source not in ("Gitea", "GitHub"):
        raise HTTPException(status_code=404, detail="Неизвестный источник")
    return updater.check_source(source)


@app.get("/api/update/auto_cancel")
def api_update_auto_cancel():
    """«Отмена» на плашке автоперезапуска: до следующей пропарки приложение само не перезапустится (кнопка «Перезапустить» остаётся)."""
    ag = auto_update.agent()
    return ag.cancel() if ag is not None else {"ok": False}


@app.get("/api/update/download")
def api_update_download(extract: int = 1, delta_only: int = 0):
    """Скачать обновление в фоне (работа не прерывается). extract=0 — без распаковки (для «перезапустить» на странице микроскопа)."""
    api_log("api.update", "Скачивание обновления")
    return updater.download_latest(extract=bool(extract), delta_only=bool(delta_only))


# ---------- вылеты: «жив ли» для сторожа и страниц, отчёты (crash_guard.py, crash_report.py) ----------
BOOT_VERSION = read_version()  # версия запущенного процесса, не промежуточного файла при замене
BOOT_ID = uuid.uuid4().hex                          # меняется с каждым запуском: по нему страница узнаёт о перезапуске


@app.get("/api/alive")
async def api_alive(page: int = 0):
    # async и без обращения к диску камер: отвечает, пока жив сам сервер, даже если все рабочие потоки заняты видео
    if page:
        crash_guard.page_seen()
    crash = crash_report.latest_unseen(DATA_DIR)
    return {"app": BOOT_VERSION, "boot": BOOT_ID, "after_crash": crash_guard.restarted(),
            "crash": {k: crash[k] for k in ("id", "t", "text", "count")} if crash else None}


@app.get("/api/crash/seen")
def api_crash_seen():
    crash_report.mark_seen(DATA_DIR)
    return {"status": "ok"}


@app.get("/api/crash/download")
def api_crash_download(id: str):
    path = crash_report.report_path(DATA_DIR, id)
    if path is None:
        return Response(status_code=404, content="отчёт не найден", media_type="text/plain; charset=utf-8")
    return FileResponse(path, media_type="application/zip", filename=path.name)


@app.get("/api/update/components")
def api_update_components():
    """Что обновляет update.ps1: основное приложение и дополнения (CV микроскопа, видео-ролик, CV RTSP / движение) с версиями и прошлым выбором."""
    return updater.components_info()


@app.get("/api/update/run")
def api_update_run(request: Request, staged: int = 0, components: str = "", yes: int = 0, no_browser: int = 0):
    """Кнопка «обновить» в шапке: запускает update.ps1 из папки установки (останавливает приложение, ставит последнюю версию, запускает снова).
    staged=1 — архив уже скачан в фоне (/api/update/download?extract=0): быстрая замена без скачивания."""
    api_log("api.update", "Запуск обновления (update.ps1)" + (", из скачанного архива" if staged else ""))
    return updater.run_update_script(request.url.port or 8000, staged=bool(staged), components=components, yes=bool(yes),
                                     no_browser=bool(no_browser))


@app.get("/api/update/log")
def api_update_log(since: float = 0.0):
    """Строки update.log с момента since (секунды Unix): страница мультипросмотра показывает по ним ход обновления и ловит ошибку апдейтера."""
    return {"lines": updater.update_log_tail(since)}


@app.get("/api/update/apply")
def api_update_apply():
    api_log("api.update", "Применение обновления (перезапуск)")
    return updater.apply_update()


# ---------- Микроскоп: плата micro (Modbus TCP) + автомат ----------
# По соглашению проекта эндпоинты GET, «сеттеры» тоже GET, с log_event.

@app.get("/api/micro/telemetry")
def micro_telemetry():
    # один опрос для страницы: связь с платой + телеметрия + автомат + источник СВ (ПЛК)
    return {"connection": micro.status(), "telemetry": micro.telemetry(),
            "fsm": micro.state(), "plc": micro.sv_status(), "ext": micro.ext()}


@app.get("/api/micro/status")
def micro_status():
    return micro.status()


# ---------- Источник данных аппарата (ПЛК): Modbus или OPC UA — ТОЛЬКО чтение (вкладка «ПЛК») ----------
# POST — в теле бывают логин/пароль OPC UA, им не место в адресе запроса. Пароль наружу не отдаётся.

def _plc_payload():
    return {"config": plc_source.public(), "live": micro.sv_status(), "running": micro.plc_running()}


@app.get("/api/plc/source")
def plc_source_get():
    return _plc_payload()


@app.post("/api/plc/source")
def plc_source_save(payload: dict = Body(...)):
    try:
        patch, secret = plc_source.normalize(payload)
        if secret is not None:
            opcua_client.save_secret(**secret)
        micro.set_plc_source(patch)
    except ValueError as e:
        return {"status": "error", "error": str(e)}
    api_log("api.plc.source", "Сохранён источник данных аппарата (%s)" % patch.get("protocol", "—"),
            payload={"patch": patch, "login_changed": secret is not None})
    return {"status": "ok", **_plc_payload()}


@app.post("/api/plc/modbus_test")
def plc_modbus_test(payload: dict = Body(...)):
    """«Проверить» на стороне Modbus: прочитать указанные регистры один раз (FC03), ничего не пишем."""
    try:
        values = plc_source.modbus_read_test(payload.get("host"), payload.get("port", 502), payload.get("unit", 255),
                                             payload.get("regs") or [])
    except Exception as e:
        return {"ok": False, "error": str(e) or e.__class__.__name__}
    return {"ok": True, "values": {str(k): v for k, v in values.items()}}


def _opcua_error(e):
    return {"ok": False, "error": opcua_client.explain(e)}


@app.post("/api/opcua/endpoints")
def opcua_endpoints(payload: dict = Body(...)):
    """Что предлагает сервер (политики, режимы, способы входа) — без входа."""
    try:
        return {"ok": True, "endpoints": opcua_client.get_endpoints(payload.get("endpoint"), float(payload.get("timeout_s") or 3))}
    except Exception as e:
        return _opcua_error(e)


@app.post("/api/opcua/browse")
def opcua_browse(payload: dict = Body(...)):
    """Дети узла (node пустой — Objects) с текущими значениями: «проводник» тегов."""
    try:
        conn, secret = plc_source.conn_from_body(payload)
        node = str(payload.get("node") or "").strip() or None
        find = str(payload.get("find") or "")
        return {"ok": True, **opcua_client.with_conn(conn, lambda c: c.browse_page(node, find), secret)}
    except Exception as e:
        return _opcua_error(e)


@app.post("/api/opcua/read")
def opcua_read(payload: dict = Body(...)):
    """«Проверить»: прочитать выбранные теги одним запросом (только чтение)."""
    try:
        conn, secret = plc_source.conn_from_body(payload)
        nodes = [str(n).strip() for n in (payload.get("nodes") or []) if str(n or "").strip()][:200]
        return {"ok": True, "values": opcua_client.with_conn(conn, lambda c: c.read_many(nodes), secret)}
    except Exception as e:
        return _opcua_error(e)


@app.post("/api/opcua/probe")
def opcua_probe(payload: dict = Body(...)):
    """«Проверить тег»: один NodeId → значение, тип, статус, время и причина, если значения нет (только чтение)."""
    try:
        conn, secret = plc_source.conn_from_body(payload)
        node = str(payload.get("node") or "")
        return {"ok": True, **opcua_client.with_conn(conn, lambda c: c.probe(node), secret)}
    except Exception as e:
        return _opcua_error(e)


@app.get("/api/opcua/subnets")
def opcua_subnets():
    return {"subnets": opcua_client.local_subnets()}


@app.get("/api/opcua/scan")
def opcua_scan(subnet: str, port: int = 4840):
    """Поиск серверов OPC UA в подсети: у кого открыт порт (по умолчанию 4840). Только попытка соединения."""
    try:
        found = opcua_client.scan(subnet, port)
    except Exception as e:
        return _opcua_error(e)
    api_log("api.opcua.scan", "Поиск серверов OPC UA в %s:%d — найдено %d" % (subnet, port, len(found)))
    return {"ok": True, "servers": found}


@app.get("/api/opcua/client_cert")
def opcua_client_cert():
    """Сертификат клиента web_MVS (DER) — его один раз «доверяют» на сервере OPC UA для шифрованного подключения."""
    cert, _ = opcua_client.ensure_client_cert()
    return FileResponse(str(cert), media_type="application/pkix-cert", filename="web_mvs_client.der")


@app.get("/api/micro/command")
def micro_command(cmd: int):
    micro.command(cmd)
    api_log("api.micro.command", "Команда микроскопу", payload={"cmd": cmd})
    return {"status": "ok", "cmd": cmd}


@app.get("/api/micro/led")
def micro_led(bright: int | None = None, freq: int | None = None, on: int | None = None):
    micro.led_native(bright, freq, None if on is None else bool(on))
    api_log("api.micro.led", "Подсветка микроскопа", payload={"bright": bright, "freq": freq, "on": on})
    return {"status": "ok"}


@app.get("/api/micro/sv")
def micro_sv(value: float):
    micro.set_sv(value)
    return {"status": "ok", "sv": value}


@app.get("/api/micro/stage")
def micro_stage(value: int):
    micro.set_stage(value)
    return {"status": "ok", "stage": value}


@app.get("/api/micro/camera_serial")
def micro_camera_serial(serial: str):
    # запомнить серийник камеры микроскопа для скринов/видео пробы (без перезапуска платы)
    return micro.set_camera_serial(serial)


@app.get("/api/micro/cycle_autostart")
def micro_cycle_autostart(on: int):
    # галочка «Автостарт цикла после перезапуска» (без перезапуска платы)
    return micro.set_cycle_autostart(bool(on))


@app.get("/api/multi/config")
def multi_config():
    # галочка «Автостарт мультипросмотра» и последняя раскладка ячеек (для быстрого восстановления страницы)
    cfg = plate_config.load()
    return {"autostart": bool(cfg.get("multi_autostart")), "layout": cfg.get("multi_layout") or {}}


@app.get("/api/rtsp/display_stream")
def rtsp_display_stream():
    # какой поток камеры идёт на показ в приложении: основной или дополнительный (subtype=1). КЗ от этого не зависит — у него свой выбор («Поток» в панели КЗ)
    return {"substream": bool((plate_config.load().get("rtsp") or {}).get("substream"))}


@app.put("/api/rtsp/display_stream")
def rtsp_display_stream_set(req: dict = Body(...)):
    on = bool(req.get("substream"))
    rcfg = dict(plate_config.load().get("rtsp") or {})
    rcfg["substream"] = on
    plate_config.save({"rtsp": rcfg})
    log_event("rtsp", "Поток для показа: " + ("дополнительный (subtype=1)" if on else "основной") + " — применится при следующем подключении камер", "info")
    return {"status": "ok", "substream": on}


@app.get("/api/rtsp/analysis_only")
def rtsp_analysis_only():
    return {"analysis_only": manager.analysis_only}


@app.put("/api/rtsp/analysis_only")
def rtsp_analysis_only_set(req: dict = Body(...)):
    on = bool(req.get("analysis_only"))
    rcfg = dict(plate_config.load().get("rtsp") or {})
    rcfg["analysis_only"] = on
    plate_config.save({"rtsp": rcfg})
    manager.set_analysis_only(on)
    log_event("rtsp", "Только анализ: " + ("вкл — приложение не держит камеры без зрителей и записи" if on else "выкл"), "info")
    return {"status": "ok", "analysis_only": on}


@app.get("/api/host/load")
def host_load_state():
    # сеть, процессор, видеоядро этого ПК и примерный запас (панель «Нагрузка» на /multi); заодно режим «Только анализ»,
    # чтобы все открытые страницы переключались вместе
    return {**_load_meter.read(), "analysis_only": manager.analysis_only}


@app.get("/api/multi/autostart")
def multi_autostart(on: int):
    # включение гасит «Автостарт цикла» микроскопа (и наоборот, см. set_cycle_autostart): открывается что-то одно
    on = bool(on)
    plate_config.save({"multi_autostart": on})
    if on:
        micro.set_cycle_autostart(False)
    api_log("api.multi", "Автостарт мультипросмотра: " + ("вкл" if on else "выкл"))
    return {"status": "ok", "autostart": on}


@app.get("/api/multi/layout")
def multi_layout(layout: int, tiles: str = "[]"):
    # запомнить, какая камера в какой ячейке; tiles — JSON-массив серийников (null — пустая ячейка).
    # layout — сколько ячеек на экране; камер может быть больше (общее окно с прокруткой)
    try:
        items = json.loads(tiles)
    except ValueError:
        return {"status": "error", "error": "tiles: ожидается JSON-массив"}
    if not isinstance(items, list) or not (1 <= layout <= 16):
        return {"status": "error", "error": "layout: 1..16, tiles: массив"}
    items = [str(s) if s else None for s in items[:64]]
    while len(items) > layout and items[-1] is None:
        items.pop()
    plate_config.save({"multi_layout": {"layout": layout, "tiles": items}})
    return {"status": "ok"}


@app.get("/api/cam/events")
def cam_events_list(cam: str = "", hours: float = 24, kinds: str = "", min_s: float = 0, limit: int = 500):
    # эпизоды камер за последние hours часов (до года — cam_events.RETENTION_DAYS), новые сверху; идущие имеют t1 = null
    now = time.time()
    hours = max(0.01, min(float(hours), cam_events.RETENTION_DAYS * 24))
    items = cam_events.episodes(cam or None, now - hours * 3600, now, [k for k in kinds.split(",") if k], min_s, limit, now)
    labels = {e.get("serial"): e.get("label") for e in rtsp_store.load() if e.get("serial")}
    for it in items:
        it["label"] = labels.get(it["cam"]) or it["cam"]
    return {"now": now, "events": items}


@app.get("/api/cam/day_capture")
def cam_day_capture(serial: str):
    # суточная съёмка RTSP-камеры (окно «Фото» на /multi): идёт ли, сколько кадров, сколько осталось
    st = day_cap.status(serial)
    return {"status": "ok", **st} if st else {"status": "absent"}


@app.post("/api/cam/day_capture/restart")
def cam_day_capture_restart(serial: str):
    # «Снять сутки заново»: камеру переставили — раз в 20 мин кадр, ещё сутки
    ok = day_cap.restart(serial)
    api_log("api.cam.day_capture", "Суточная съёмка заново", payload={"serial": serial, "ok": ok})
    return {"status": "ok"} if ok else {"status": "absent"}


@app.get("/api/cam/shot")
def cam_shot(id: int):
    # кадр, снятый в момент события (остановка зоны / зависание картинки)
    p = cam_events.shot_file(id)
    if p is None:
        return Response(status_code=404)
    return FileResponse(str(p), media_type="image/jpeg")


@app.get("/api/cam/report")
def cam_report_api(date: str = "", part: str = "", min_stop: float = cam_report.MIN_STOP_S):
    # отчёт камер за смену: date — дата начала смены ГГГГ-ММ-ДД, part — day (08–20) | night (20–08) | all (сутки 08–08);
    # без них — идущая смена. По каждой камере: связь, серые кадры, сбои КЗ, зоны крутится/стоит, записано фото и видео
    now = time.time()
    cur_date, cur_part = cam_report.current_shift(now)
    date, part = date or cur_date, part or cur_part
    try:
        t0, t1 = cam_report.shift_window(date, part)
    except ValueError as e:
        return {"error": str(e)}
    eps = cam_events.episodes(None, t0, t1, None, 0, 0, now)
    summary = cam_report.summarize(eps, t0, t1, now, max(0.0, float(min_stop)))
    labels = {e.get("serial"): e.get("label") for e in rtsp_store.load() if e.get("serial")}
    empty = {"link": {"lost_s": 0.0, "n": 0}, "gray": {"s": 0.0, "n": 0}, "cv": {"s": 0.0, "n": 0}, "zones": []}
    cams = []
    for cam in sorted(set(labels) | set(summary["cams"])):
        item = dict(summary["cams"].get(cam) or empty)
        item.update(cam=cam, label=labels.get(cam) or cam, files=cam_report.count_files(cam, t0, min(t1, now)))
        cams.append(item)
    return {"date": date, "part": part, "t0": t0, "t1": t1, "now": now, "window_s": summary["window_s"], "cameras": cams}


@app.get("/api/micro/arrive_sensor")
def micro_arrive_sensor(mode: str):
    # датчик прихода мотора для цикла: enc (энкодер 1285) / calc (расчётная 1274) / ai (аналог 1271)
    return micro.set_arrive_sensor(mode)


@app.get("/api/micro/trigger_mode")
def micro_trigger_mode(mode: str):
    # переключатель триггера пробы time/sv — применяется сразу (без перезапуска платы)
    return micro.set_trigger_mode(mode)


@app.get("/api/micro/photo_enabled")
def micro_photo_enabled(on: int):
    # тумблер «Сырые фото»: вкл — кадры пробы дополнительно пишутся в датасет (без перезапуска платы)
    return micro.set_photo_enabled(bool(on))


@app.get("/api/micro/ignore_stage")
def micro_ignore_stage(on: int):
    # галочка «Варить без стадии» — авто-цикл без гейта стадии 3..9 (ручная варка)
    return micro.set_ignore_stage(bool(on))


@app.get("/api/micro/ignore_focus")
def micro_ignore_focus(on: int):
    # галочка «Не использовать фокус» — М2 не двигается по таблице СВ (0 тоже валиден)
    return micro.set_ignore_focus(bool(on))


@app.get("/api/micro/clear_fault")
def micro_clear_fault():
    # сброс аварии автомата
    res = micro.clear_fault()
    api_log("api.micro.clear_fault", "Сброс аварии микроскопа", payload=res)
    return res


@app.get("/api/micro/fault_guard")
def micro_fault_guard(m1_timeouts: int):
    # Авария, если М1 столько раз подряд не доехал за таймаут шага цикла (0 — выкл.)
    res = micro.set_fault_guard(m1_timeouts)
    api_log("api.micro.fault_guard", "Порог аварии по таймаутам М1", payload=res)
    return res


@app.get("/api/micro/autocal")
def micro_autocal(enabled: int | None = None, every_n: int | None = None,
                  sensor_lo: int | None = None, sensor_hi: int | None = None,
                  timeout_sec: int | None = None):
    # автокалибровка нуля М1 (раз в N варок на пропарке — стадия 11)
    res = micro.set_autocal(
        None if enabled is None else bool(enabled),
        every_n, sensor_lo, sensor_hi, timeout_sec)
    api_log("api.micro.autocal", "Автокалибровка нуля", payload=res)
    return res


@app.get("/api/micro/autocal/start")
def micro_autocal_start():
    # ручной запуск автокалибровки
    res = micro.start_autocal()
    api_log("api.micro.autocal.start", "Автокалибровка: ручной старт", payload=res)
    return res


@app.get("/api/micro/autocal/clear_fail")
def micro_autocal_clear_fail():
    # сброс красной плашки автокалибровки
    res = micro.clear_autocal_fail()
    api_log("api.micro.autocal.clear_fail", "Автокалибровка: плашка ошибки сброшена", payload=res)
    return res


@app.get("/api/micro/autocal/reset")
def micro_autocal_reset():
    # сброс счётчика варок в 0
    res = micro.reset_varka_count()
    api_log("api.micro.autocal.reset", "Сброс счётчика варок", payload=res)
    return res


@app.get("/api/micro/sensor_filter")
def micro_sensor_filter(enabled: int | None = None, avg_sec: float | None = None):
    # фильтр аналогового датчика перемещения 1271 (сглаживание дрожания): вкл/выкл + окно, сек
    res = micro.set_sensor_filter(None if enabled is None else bool(enabled), avg_sec)
    api_log("api.micro.sensor_filter", "Фильтр датчика 1271", payload=res)
    return res


@app.get("/api/micro/sensor_display_scale")
def micro_sensor_display_scale(value: float):
    # множитель ТОЛЬКО показа датчика на странице (свести датчик с позицией)
    return micro.set_sensor_display_scale(value)


@app.get("/api/micro/m1_stop_sensor")
def micro_m1_stop_sensor(value: float):
    # порог аппаратной блокировки «Стоп М1 при положении аналог. датчика» (рег. 1234, мкм)
    res = micro.set_m1_stop_sensor(value)
    api_log("api.micro.m1_stop_sensor", "Стоп М1 по датчику (запись в прошивку)", payload=res)
    return res


@app.get("/api/micro/autofocus")
def micro_autofocus(start: int = 0, end: int = 80000, coarse: int = 500, fine: int = 100):
    # запустить автофокус М2 (двухпроходный поиск по резкости), только в ручном режиме
    res = micro.autofocus(start, end, coarse, fine)
    api_log("api.micro.autofocus", "Автофокус", payload={"start": start, "end": end,
            "coarse": coarse, "fine": fine, "res": res})
    return res


@app.get("/api/micro/autofocus/status")
def micro_autofocus_status():
    return micro.autofocus_status()


@app.get("/api/micro/autofocus/stop")
def micro_autofocus_stop():
    return micro.autofocus_stop()


@app.get("/api/micro/cyclic")
def micro_cyclic(on: int):
    micro.set_cyclic(bool(on))
    api_log("api.micro.cyclic", "Циклический режим микроскопа", payload={"on": bool(on)})
    return {"status": "ok", "cyclic": bool(on)}


@app.get("/api/micro/stop")
def micro_stop(on: int = 1):
    micro.stop_movement(bool(on))
    api_log("api.micro.stop", "Стоп движения микроскопа", "warn", {"on": bool(on)})
    return {"status": "ok", "inhibit": bool(on)}


@app.get("/api/micro/move")
def micro_move(m: int, pos: float):
    # идти мотором m (1/2) в позицию pos (мкм) нативной командой платы
    micro.move_motor(m, pos)
    api_log("api.micro.move", "Движение мотора в позицию", payload={"m": m, "pos": pos})
    return {"status": "ok", "m": m, "pos": pos}


@app.get("/api/micro/enable")
def micro_enable(m: int, on: int):
    micro.enable_motor(m, bool(on))
    api_log("api.micro.enable", "Разрешение мотора", payload={"m": m, "on": bool(on)})
    return {"status": "ok", "m": m, "on": bool(on)}


@app.get("/api/micro/estop")
def micro_estop():
    micro.estop()
    api_log("api.micro.estop", "АВАРИЙНЫЙ СТОП микроскопа", "warn", {})
    return {"status": "ok"}


# --- Ручной пульт платы (прямое управление, как родной конфигуратор) ---

@app.get("/api/micro/manual")
def micro_manual(on: int):
    data = micro.manual_mode(bool(on))
    api_log("api.micro.manual", "Ручной режим микроскопа", payload={"on": bool(on)})
    return {"status": "ok", **data}


@app.get("/api/micro/motor")
def micro_motor(m: int, op: str, value: float | None = None):
    # ручная команда мотору: goto/steps/shift/stop/find_zero/set_zero/home_start/home_end/
    # dir_fwd/dir_back/enable/disable — только в ручном режиме
    res = micro.motor_op(m, op, value)
    api_log("api.micro.motor", "Команда мотору (пульт)",
            "warn" if op in ("goto", "steps", "shift", "home_start", "home_end") else "info",
            {"m": m, "op": op, "value": value, "result": res})
    return res


@app.get("/api/micro/lock")
def micro_lock(bit: int, disabled: int):
    # блокировки прошивки (рег. 1535): disabled=1 → отключить блокировку, 0 → включить обратно
    res = micro.set_lock_bit(bit, bool(disabled))
    api_log("api.micro.lock", "Блокировка прошивки (пульт)", "warn",
            {"bit": bit, "disabled": bool(disabled), "result": res})
    return res


@app.get("/api/micro/dq")
def micro_dq(bit: int, on: int):
    res = micro.dq_bit(bit, bool(on))
    api_log("api.micro.dq", "Дискретный выход DQ (пульт)", payload={"bit": bit, "on": bool(on), "result": res})
    return res


@app.get("/api/micro/config")
def micro_config():
    return micro.config()


@app.get("/api/micro/reload")
def micro_reload():
    # применить правки plate_config.json (SP/SVSP/периоды/адреса) без перезапуска приложения
    data = micro.reload()
    api_log("api.micro.reload", "Перезагрузка конфига микроскопа", payload=data)
    return data


@app.get("/api/micro/take_sample")
def micro_take_sample():
    """Кнопка «Взять пробу»: запустить цикл пробы (отвод→промывка→подвод→выдержка→возврат)."""
    res = micro.take_sample()
    api_log("api.micro.take_sample", "Запуск цикла пробы «Взять пробу»", payload=res)
    return res


@app.get("/api/micro/cycle_reset")
def micro_cycle_reset():
    """Кнопка «Сброс»: прервать цикл — в Ожидание, закрыть клапаны."""
    res = micro.cycle_reset()
    api_log("api.micro.cycle_reset", "Сброс цикла пробы", payload=res)
    return res


@app.get("/api/micro/cycle_skip")
def micro_cycle_skip():
    """Кнопка «Вперёд»: перепрыгнуть на следующий шаг цикла."""
    res = micro.cycle_skip()
    api_log("api.micro.cycle_skip", "Перепрыг шага цикла", payload=res)
    return res


@app.get("/api/micro/config_dump")
def micro_config_dump():
    """Текущий полный конфиг платы (для просмотра/скачивания дампа)."""
    return plate_config.load()


@app.get("/api/version")
def api_version():
    """Версия программы (для шапки страницы микроскопа)."""
    return {"app": BOOT_VERSION}


@app.get("/api/stage_names")
def api_stage_names():
    """Названия стадий (M.mode) и подстадий (Submode) — одна таблица на приложение (substages.py); страницы берут отсюда."""
    return {"stages": substages.STAGE_NAMES, "substages": substages.NAMES}


@app.get("/api/micro/config_snapshots")
def micro_config_snapshots():
    """Автокопии настроек (с датой) для отката на вкладке «Дамп»."""
    return {"snapshots": plate_config.list_snapshots()}


@app.get("/api/micro/config_restore")
def micro_config_restore(name: str):
    """Откат настроек на автокопию: текущие сохраняются в plate_config.backup.json, автомат перезапускается."""
    try:
        plate_config.replace_all(plate_config.read_snapshot(name))
    except Exception as e:
        api_log("api.micro.config_restore", "Ошибка отката настроек", "warn", {"name": name, "error": str(e)})
        return {"status": "error", "error": str(e)}
    data = micro.reload()
    api_log("api.micro.config_restore", "Настройки восстановлены из автокопии", payload={"name": name})
    return {"status": "ok", "host": data.get("host") if data else None}


@app.post("/api/micro/config_import")
def micro_config_import(payload: dict = Body(...)):
    """Импорт дампа: перезаписать конфиг целиком (с backup «before-import») и перезапустить автомат."""
    try:
        plate_config.replace_all(payload)
    except Exception as e:
        api_log("api.micro.config_import", "Ошибка импорта дампа", "warn", {"error": str(e)})
        return {"status": "error", "error": str(e)}
    data = micro.reload()
    api_log("api.micro.config_import", "Импортирован дамп настроек", payload={"keys": list(payload.keys())})
    return {"status": "ok", "host": data.get("host") if data else None}


@app.get("/api/micro/confirm_auto")
def micro_confirm_auto():
    """Оператор подтвердил переход в Автомат при старте варки (варка вошла в стадию 3, был ручной)."""
    res = micro.confirm_auto()
    api_log("api.micro.confirm_auto", "Подтверждён переход в Автомат при старте варки", payload=res)
    return res


@app.get("/api/micro/decline_auto")
def micro_decline_auto():
    """Оператор отклонил переход — остаёмся в ручном режиме."""
    res = micro.decline_auto()
    api_log("api.micro.decline_auto", "Отклонён переход в Автомат — остаёмся в ручном", payload=res)
    return res


@app.get("/api/micro/settings")
def micro_settings(
    camera_serial: str | None = None,
    camera_ip: str | None = None,
    camera_mode: str | None = None,
    hourly_wash: int | None = None,
    retract_pos: int | None = None,
    pre_wash_sec: int | None = None,
    dwell_sec: int | None = None,
    shot_interval_sec: int | None = None,
    pause_sec: int | None = None,
    photo_format: str | None = None,
    trigger_mode: str | None = None,
    arrive_sensor: str | None = None,
    sv_from: float | None = None,
    sv_to: float | None = None,
    stage_from: int | None = None,
    stage_to: int | None = None,
    stage_extra: str | None = None,
    glass_settle_sec: int | None = None,
    arrive_tol_um: int | None = None,
    glass_wash_every: int | None = None,
    fast_enabled: int | None = None,
    fast_frames: int | None = None,
    fast_gap_sec: int | None = None,
    fast_pre_wash_sec: int | None = None,
    fast_post_wash_sec: int | None = None,
    host: str | None = None,
    port: int | None = None,
    unit: int | None = None,
):
    # правка IP камеры/платы прямо со страницы: сохраняем в plate_config.json и перезапускаем
    patch = {}
    if camera_serial is not None:
        patch["camera_serial"] = camera_serial
    if camera_ip is not None:
        patch["camera_ip"] = camera_ip
    if camera_mode is not None:
        patch["camera_mode"] = camera_mode   # "stream" | "auto" (режим съёмки; авто-цикл прочитает)
    if hourly_wash is not None:
        patch["hourly_wash"] = {"enabled": bool(hourly_wash)}   # ежечасная промывка вкл/выкл
    pc = {}
    if retract_pos is not None: pc["retract_pos"] = retract_pos
    if pre_wash_sec is not None: pc["pre_wash_sec"] = pre_wash_sec
    if dwell_sec is not None: pc["dwell_sec"] = dwell_sec
    if shot_interval_sec is not None: pc["shot_interval_sec"] = shot_interval_sec
    if pause_sec is not None: pc["pause_sec"] = pause_sec
    if photo_format is not None: pc["photo_format"] = photo_format
    if trigger_mode is not None: pc["trigger_mode"] = trigger_mode
    if arrive_sensor is not None: pc["arrive_sensor"] = arrive_sensor
    if sv_from is not None: pc["sv_from"] = sv_from
    if sv_to is not None: pc["sv_to"] = sv_to
    if stage_from is not None: pc["stage_from"] = stage_from
    if stage_to is not None: pc["stage_to"] = stage_to
    if stage_extra is not None: pc["stage_extra"] = list(microscope_fsm.parse_stage_list(stage_extra))     # «20, 21»; пустая строка — без «плюс»
    if glass_settle_sec is not None: pc["glass_settle_sec"] = max(0, min(60, glass_settle_sec))   # осадка у стекла после подвода, с
    if arrive_tol_um is not None: pc["arrive_tol_um"] = max(microscope_fsm.ARRIVE_TOL_MIN_UM, min(microscope_fsm.ARRIVE_TOL_MAX_UM, arrive_tol_um))   # допуск прихода подвода, мкм
    if glass_wash_every is not None: pc["glass_wash_every"] = max(0, min(99, glass_wash_every))   # стекло промывать раз в N проб (0 — никогда)
    fast = {}                                                  # быстрый цикл на подкачке (стадия 5)
    if fast_enabled is not None: fast["enabled"] = bool(fast_enabled)
    if fast_frames is not None: fast["frames"] = max(1, fast_frames)
    if fast_gap_sec is not None: fast["gap_sec"] = max(0, fast_gap_sec)
    if fast_pre_wash_sec is not None: fast["pre_wash_sec"] = max(0, fast_pre_wash_sec)
    if fast_post_wash_sec is not None: fast["post_wash_pause_sec"] = max(0, fast_post_wash_sec)
    if fast:
        pc["fast"] = fast
    if pc:
        patch["probe_cycle"] = pc            # параметры цикла пробы (вкладка «Цикл»)
    if host is not None:
        patch["host"] = host
    if port is not None:
        patch["port"] = port
    if unit is not None:
        patch["unit"] = unit
    data = micro.apply_settings(patch)
    api_log("api.micro.settings", "Изменены настройки микроскопа", payload={"patch": patch})
    return {"status": "ok", "applied": patch,
            "host": data.get("host"), "camera_serial": data.get("camera_serial")}


@app.get("/api/micro/recipe")
def micro_recipe(sp: str | None = None, svsp: str | None = None, focus: str | None = None):
    # сохранить таблицу подвода (кривая СВ->зазор->фокус): SP/SVSP/FOCUS приходят JSON-массивами.
    # Сохраняем в plate_config.json и горячо перезапускаем автомат (как «Перезагрузить конфиг»).
    patch = {}
    try:
        if sp is not None:
            patch["SP"] = [int(round(float(x))) for x in json.loads(sp)]
        if svsp is not None:
            patch["SVSP"] = [float(x) for x in json.loads(svsp)]
        if focus is not None:
            patch["FOCUS"] = [int(round(float(x))) for x in json.loads(focus)]
    except Exception as e:
        api_log("api.micro.recipe", "Ошибка разбора таблицы SP/SVSP/FOCUS", "warn", {"error": str(e)})
        return {"status": "error", "error": str(e)}
    micro.apply_settings(patch)
    api_log("api.micro.recipe", "Сохранена таблица подвода (SP/SVSP/FOCUS)",
            payload={"rows": len(patch.get("SVSP", []))})
    return {"status": "ok", "sp_len": len(patch.get("SP", [])), "svsp_len": len(patch.get("SVSP", []))}
# --- компьютерное зрение (CV): рассев кристаллов по скринам пробы (см. cv_service/) ---

def _cv_serial(serial: str | None) -> str:
    """Серийник камеры: из запроса или из конфига микроскопа (camera_serial)."""
    if serial:
        return serial
    return (micro.config() or {}).get("camera_serial", "") or ""


@app.get("/api/cv/health")
def cv_health():
    cv = micro.cv_config()
    url = cv.get("service_url", "http://127.0.0.1:8765")
    h = cv_client.health(url) if cv.get("enabled") else None
    return {"enabled": bool(cv.get("enabled")), "service_url": url,
            "online": h is not None, "service": h,
            "analysis": micro.cv_status()}   # статус последнего разбора (для строки статуса)


@app.get("/api/cv/settings")
def cv_settings_get():
    return micro.cv_config()


# Пересчёт журнала по кадрам (долгий) — в фоне, чтобы поля применялись мгновенно. Нужен, только когда меняется то, что влияет на
# геометрию муки/объёма: порог муки (сторона/объём, по подстадиям), режим, k. «Проб в среднем» и «Мука с СВ» применяются при показе.
_RECOMPUTE = {"running": False, "pending": False, "n": None, "error": None}
_RECOMPUTE_LOCK = threading.Lock()
_VOLUME_LIGHT_KEYS = ("avg_n", "fines_from_sv")


def _recompute_worker(serial):
    while True:
        try:
            _RECOMPUTE["n"], _RECOMPUTE["error"] = cv_store.recompute_journal(serial), None
        except Exception as e:
            _RECOMPUTE["error"] = str(e)
            api_log("api.cv.settings", "Не удалось пересчитать журнал по новым полям объёма", "warn", {"error": str(e)})
        with _RECOMPUTE_LOCK:
            if _RECOMPUTE["pending"]:                 # за время пересчёта поля снова менялись — ещё раз
                _RECOMPUTE["pending"] = False
                continue
            _RECOMPUTE["running"] = False
            return


def _start_recompute(serial):
    with _RECOMPUTE_LOCK:
        if _RECOMPUTE["running"]:
            _RECOMPUTE["pending"] = True
            return
        _RECOMPUTE["running"] = True
    threading.Thread(target=_recompute_worker, args=(serial,), daemon=True, name="cv-recompute").start()


@app.get("/api/cv/recompute_state")
def cv_recompute_state():
    return {"running": _RECOMPUTE["running"], "n": _RECOMPUTE["n"], "error": _RECOMPUTE["error"]}


@app.post("/api/cv/settings")
def cv_settings_set(patch: dict = Body(...)):
    data = micro.set_cv(patch or {})
    api_log("api.cv.settings", "Изменены настройки CV", payload={"patch": patch})
    out = {"status": "ok", "cv": data, "recompute": False}
    vol = (patch or {}).get("volume")
    if isinstance(vol, dict) and any(k not in _VOLUME_LIGHT_KEYS for k in vol):
        _start_recompute(_cv_serial(None))
        out["recompute"] = True
    return out


# --- разломы (Часть B) + автоподвод (Часть C) ---
@app.get("/api/cv/fracture/settings")
def cv_fracture_get():
    return micro.fracture_config()


@app.post("/api/cv/fracture/settings")
def cv_fracture_set(patch: dict = Body(...)):
    data = micro.set_fracture(patch or {})
    api_log("api.cv.fracture", "Изменены настройки разломов", payload={"patch": patch})
    return {"status": "ok", "fracture": data}


@app.get("/api/cv/model")
def cv_model_get():
    """Инфо о текущей модели сайдкара (имя/seg/устройство/классы)."""
    cv = micro.cv_config()
    url = cv.get("service_url", "http://127.0.0.1:8765")
    return cv_client.model_info(url) or {"error": "offline"}


@app.post("/api/cv/model/upload")
async def cv_model_upload(request: Request, name: str = "best.pt"):
    """Залить .pt из браузера → сайдкар сохранит и горячо загрузит (train локально → на Буи)."""
    cv = micro.cv_config()
    url = cv.get("service_url", "http://127.0.0.1:8765")
    raw = await request.body()
    res = await asyncio.to_thread(cv_client.model_upload, url, raw, name=name)
    api_log("api.cv.model.upload", "Загрузка модели в сайдкар",
            payload={"name": name, "size": len(raw) if raw else 0, "ok": bool(res)})
    return res or {"error": "upload_failed"}


@app.get("/api/cv/model/load")
def cv_model_load(path: str):
    """Загрузить модель на сайдкаре по пути на его диске (горячо)."""
    cv = micro.cv_config()
    url = cv.get("service_url", "http://127.0.0.1:8765")
    res = cv_client.model_load(url, path)
    api_log("api.cv.model.load", "Загрузка модели по пути", payload={"path": path, "ok": bool(res)})
    return res or {"error": "load_failed"}


@app.get("/api/cv/model_check")
def cv_model_check_get():
    """Проверка модели по эталону: есть ли эталон, последний результат, устарел ли он, идёт ли прогон."""
    return micro.model_check_status()


@app.post("/api/cv/model_check/run")
def cv_model_check_run():
    """Запустить проверку (~70 кадров). Идёт варка — отказ (reason=boil): проверка грузит видеокарту."""
    res = micro.model_check_run(by="manual")
    api_log("api.cv.model_check", "Проверка модели: запуск", payload=res)
    return res


@app.post("/api/cv/model_check/cancel")
def cv_model_check_cancel():
    import model_check
    model_check.cancel()
    return {"status": "ok"}


@app.get("/api/cv/approach/settings")
def cv_approach_get():
    return micro.approach_config()


@app.post("/api/cv/approach/settings")
def cv_approach_set(patch: dict = Body(...)):
    data = micro.set_approach(patch or {})
    api_log("api.cv.approach", "Изменены настройки советов по подводу", payload={"patch": patch})
    return {"status": "ok", "approach": data}


@app.get("/api/cv/approach/advice")
def cv_approach_advice(serial: str = ""):
    """Советы по подводу от разломов по строкам СВ-таблицы (расчёт; в таблицу пишет только галочка — /api/cv/approach/apply)."""
    return micro.approach_advice(_cv_serial(serial or None))


@app.post("/api/cv/approach/apply")
def cv_approach_apply(body: dict = Body(...)):
    """Галочка у совета: записать предложенный зазор в СВ-таблицу (on=true) или вернуть прежний (on=false)."""
    res = micro.approach_apply(body.get("row"), body.get("sp_from"), body.get("sp_to"), bool(body.get("on", True)))
    if res.get("status") != "ok":                      # успех пишет сам сервис; тут — отказы (таблица изменилась, потолок)
        api_log("api.cv.approach_apply", "Совет по подводу не применён: " + str(res.get("error")), "warn", payload={"body": body})
    return res


# --- калибровка разломов по своим кадрам (см. fracture_lab.py) ---
def _report_range(frm: str | None, to: str | None):
    """Период отчёта: даты YYYY-MM-DD (включительно) или epoch; пусто — последние 7 дней."""
    import time as _t

    def one(v, end):
        if v in (None, ""):
            return None
        try:
            return float(v)
        except ValueError:
            return _t.mktime(_t.strptime(str(v), "%Y-%m-%d")) + (86399 if end else 0)
    t1 = one(to, True) or _t.time()
    t0 = one(frm, False)
    return (t0 if t0 is not None else t1 - 7 * 86400), t1


@app.get("/api/cv/report")
def cv_report(serial: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None, fin_sv: float = 2.0):
    """Отчёт по варкам за период: по каждой варке, итоги, недели, подстадии (см. report.py)."""
    import report
    t0, t1 = _report_range(frm, to)
    rep = report.build(_cv_serial(serial), t0, t1, fin_sv=max(0.2, min(fin_sv, 20.0)), anomalies=True)
    import other_plants
    rep["others_available"] = other_plants.names()          # папка database/<завод>: нет её — в отчёте нет и галочки
    rep["hidden"] = db.hidden_boils(cv_store._serial_dir(_cv_serial(serial)).name, t0, t1)      # скрытые из отчёта варки периода (с пометкой) — под таблицей, «Вернуть»
    return rep


@app.post("/api/cv/boil/hide")
def cv_boil_hide(body: dict = Body(...), serial: str | None = None):
    """Скрыть варки из отчёта: {starts: [t_start, …], reason}. Пробы остаются в журнале; вернуть — /api/cv/boil/unhide."""
    starts = body.get("starts")
    if not isinstance(starts, list) or not starts:
        return {"ok": False, "error": "не выбрано ни одной варки"}
    res = cv_store.hide_boils(_cv_serial(serial), starts[:200], str(body.get("reason") or ""))
    if res["hidden"]:
        api_log("api.cv.boil_hide", "Скрыты варки из отчёта: %d" % len(res["hidden"]),
                payload={"hidden": res["hidden"], "reason": str(body.get("reason") or "")[:cv_store.HIDE_REASON_MAX]})
    return {"ok": bool(res["hidden"]), **res}


@app.post("/api/cv/boil/unhide")
def cv_boil_unhide(body: dict = Body(...), serial: str | None = None):
    """Вернуть скрытые варки в отчёт: {ids: [id, …]}."""
    ids = body.get("ids")
    if not isinstance(ids, list) or not ids:
        return {"ok": False, "error": "не выбрано ни одной варки"}
    tag = cv_store._serial_dir(_cv_serial(serial)).name
    done = [i for i in ids if isinstance(i, int) and db.unhide_boil(tag, i)]
    if done:
        api_log("api.cv.boil_hide", "Возвращены в отчёт скрытые варки: %d" % len(done), payload={"ids": done})
    return {"ok": bool(done), "unhidden": done}


@app.get("/api/cv/others/report")
def cv_others_report(frm: str | None = Query(None, alias="from"), to: str | None = None, fin_sv: float = 2.0):
    """Варки других заводов (database/<завод>/mvs.db, только чтение) за тот же период — для сравнения на графиках отчёта."""
    import other_plants
    t0, t1 = _report_range(frm, to)
    return {"plants": other_plants.report_all(t0, t1, max(0.2, min(fin_sv, 20.0)))}


@app.get("/api/cv/anomaly/live")
def cv_anomaly_live(serial: str | None = None):
    """Идущая варка против обычных (boil_anomaly.live): state idle / few / ok / anomaly + что именно не как обычно."""
    import boil_anomaly
    return boil_anomaly.live(_cv_serial(serial))


@app.get("/api/cv/report.csv")
def cv_report_csv(serial: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None, fin_sv: float = 2.0,
                  cols: str | None = None):
    import report, time as _t
    t0, t1 = _report_range(frm, to)
    rep = report.build(_cv_serial(serial), t0, t1, fin_sv=max(0.2, min(fin_sv, 20.0)))
    name = "cv_report_%s_%s.csv" % (_t.strftime("%Y%m%d", _t.localtime(t0)), _t.strftime("%Y%m%d", _t.localtime(t1)))
    sel = [c for c in (cols or "").split(",") if c] or None
    return Response(content=report.to_csv(rep, sel), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name})


@app.get("/api/cv/compare")
def cv_compare(serial: str | None = None, a_from: str | None = None, a_to: str | None = None, a_water: str | None = None,
               b_from: str | None = None, b_to: str | None = None, b_water: str | None = None, mode: str = "groups"):
    """Сравнение двух групп варок (опыт / контроль): период «YYYY-MM-DD[ HH:MM]» или epoch, вода 1/0 (пусто — любая); mode «change» —
    А после изменения, Б до (слова итога). См. boil_compare.py."""
    import boil_compare as bc
    water = {"1": True, "0": False}
    try:
        a = {"from": bc.parse_t(a_from), "to": bc.parse_t(a_to, True), "water": water.get(a_water or "")}
        b = {"from": bc.parse_t(b_from), "to": bc.parse_t(b_to, True), "water": water.get(b_water or "")}
    except ValueError:
        return {"ok": False, "error": "время группы: YYYY-MM-DD, YYYY-MM-DD HH:MM или epoch"}
    return bc.build(_cv_serial(serial), a, b, "change" if mode == "change" else "groups")


@app.get("/api/cv/compare/around")
def cv_compare_around(t: str, serial: str | None = None):
    """Группы «до / после» по умолчанию для изменения в момент t (epoch или «YYYY-MM-DD HH:MM»)."""
    import boil_compare as bc
    try:
        tt = bc.parse_t(t)
    except ValueError:
        return {"ok": False, "error": "время: YYYY-MM-DD HH:MM или epoch"}
    return {"ok": True, **bc.around(_cv_serial(serial), tt)}


@app.get("/api/cv/compare/boil")
def cv_compare_boil(boil: str, serial: str | None = None, ref_from: str | None = None, ref_to: str | None = None):
    """Одна варка (ts начала) против обычных: по умолчанию — 20 предыдущих типичных варок той же модели, или все типичные за период."""
    import boil_compare as bc
    try:
        f, t = bc.parse_t(ref_from), bc.parse_t(ref_to, True)
    except ValueError:
        return {"ok": False, "error": "период: YYYY-MM-DD, YYYY-MM-DD HH:MM или epoch"}
    return bc.one(_cv_serial(serial), boil, f, t)


@app.get("/api/cv/changes")
def cv_changes(serial: str | None = None):
    """Журнал изменений процесса (рецепт, подкачка, опыт): отметки на графиках отчёта, «до / после» в сравнении."""
    import report
    return {"changes": report.changes(_cv_serial(serial))}


@app.post("/api/cv/changes")
def cv_change_save(body: dict = Body(...), serial: str | None = None):
    """Добавить изменение {t, text} или поправить своё {id, t, text}; t — epoch или «YYYY-MM-DD HH:MM»."""
    import time as _t
    import boil_compare as bc
    import report
    text = str(body.get("text") or "").strip()[:200]
    try:
        t = bc.parse_t(body.get("t"))
    except ValueError:
        t = None
    if t is None or not text:
        return {"ok": False, "error": "нужны время и текст изменения"}
    tag = cv_store._serial_dir(_cv_serial(serial)).name
    cid = db.change_save(tag, t, text, _t.time(), int(body["id"]) if body.get("id") is not None else None)
    if cid is None:
        return {"ok": False, "error": "такого изменения нет"}
    api_log("api.cv.changes", "Журнал изменений: " + ("правка" if body.get("id") is not None else "добавлено"), payload={"id": cid, "t": t, "text": text})
    return {"ok": True, "id": cid, "changes": report.changes(_cv_serial(serial))}


@app.delete("/api/cv/changes/{cid}")
def cv_change_delete(cid: int, serial: str | None = None):
    import report
    ok = db.change_delete(cv_store._serial_dir(_cv_serial(serial)).name, cid)
    if ok:
        api_log("api.cv.changes", "Журнал изменений: удалено", payload={"id": cid})
    return {"ok": ok, "changes": report.changes(_cv_serial(serial))}


@app.get("/api/cv/boil-zips")
def cv_boil_zips():
    """Архивы варок (boil_archive): готовые ZIP (новые первыми), папка и настройки."""
    import boil_archive
    st = boil_archive.settings(micro.cv_config())
    dest = boil_archive.out_dir(st)
    return {"dir": str(dest), "settings": st, "files": boil_archive.listing(dest)}


@app.get("/api/cv/boil-zips/file")
def cv_boil_zip_file(name: str):
    """Скачать архив варки. Имя — только из списка готовых (без путей), чтобы из папки архивов не выйти."""
    import boil_archive
    dest = boil_archive.out_dir(boil_archive.settings(micro.cv_config()))
    if name not in {f["name"] for f in boil_archive.listing(dest)}:
        return Response(status_code=404)
    return FileResponse(str(dest / name), media_type="application/zip", filename=name)


# --- сервис движения (motion_service/): датчик вращения, шахта, лента по IP-камерам → Modbus. Интерфейс — страница «Движение» ---
def _motion_url() -> str:
    return (plate_config.load().get("motion") or {}).get("service_url") or motion_client.DEFAULT_URL


@app.get("/motion")
def motion_page():
    """Отдельной страницы больше нет: всё в мультипросмотре (кнопка «КЗ»). Старые закладки ведут туда."""
    return RedirectResponse("/multi")


@app.get("/api/motion/health")
def motion_health():
    url = _motion_url()
    h = motion_client.health(url)
    return {"service_url": url, "online": h is not None, "service": h}


@app.post("/api/motion/learn_flow")
def motion_learn_flow(camera: str, req: dict = Body(...)):
    return motion_client.learn_flow(_motion_url(), camera, req)


@app.get("/api/motion/config")
def motion_get_config():
    return motion_client.get_config(_motion_url())


@app.put("/api/motion/config")
def motion_put_config(cfg: dict = Body(...)):
    r = motion_client.put_config(_motion_url(), cfg)
    if "error" not in r:
        log_event("motion", "Настройки сервиса движения сохранены", "info", {"cameras": len(r.get("cameras") or [])})
    else:
        log_event("motion", "Настройки сервиса движения отклонены: " + str(r["error"]), "warn")
    return r


@app.get("/api/perf")
def api_perf():
    """Сколько времени уходит на обработку картинок везде: приложение (микроскоп, разломы) + сервис движения (валы, зоны, сок, уровень)."""
    mo = motion_client.perf(_motion_url())
    return {"app": PERF.snapshot(), "motion": mo if "error" not in mo else None, "motion_error": mo.get("error")}


@app.get("/api/motion/state")
def motion_state():
    return motion_client.state(_motion_url())


@app.get("/api/motion/snapshot")
def motion_snapshot(camera: str, w: int = 0):
    """Последний кадр камеры из сервиса (для просмотра и разметки зон). Размер оригинала — в заголовках X-Frame-W/H."""
    r = motion_client.snapshot(_motion_url(), camera, w)
    if r is None:
        return Response(status_code=404)
    data, fw, fh = r
    return Response(content=data, media_type="image/jpeg", headers={"X-Frame-W": str(fw), "X-Frame-H": str(fh), "Cache-Control": "no-store"})


@app.get("/api/motion/rod_mask")
def motion_rod_mask(camera: str, zone: str, red: str = "", blue: str = "", w: int = 640, raw: int = 0, red_more: str | None = None, blue_more: str | None = None,
                    red_not: str | None = None, blue_not: str | None = None, tip: str | None = None,
                    fill: str | None = None, empty: str | None = None, tol: float | None = None):
    """Превью детектора палки или уровнемера с пробными порогами цвета (красный/синий «H1,H2,S,V»; столбик — образцы fill/empty «L,a,b;…» и tol):
    что именно попадает в маску (светоотражатели — tip)."""
    data = motion_client.rod_mask(_motion_url(), camera, zone, red, blue, w, raw=bool(raw), red_more=red_more, blue_more=blue_more, red_not=red_not, blue_not=blue_not, tip=tip,
                                  fill=fill, empty=empty, tol=tol)
    if data is None:
        return Response(status_code=404)
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/motion/rod_pick")
def motion_rod_pick(camera: str, zone: str, u: float, v: float):
    # пипетка на вкладке «Валы»: цвет палки в точке превью (оттенок 0..179 — шкала OpenCV, как в порогах)
    return motion_client.rod_pick(_motion_url(), camera, zone, u, v)


@app.get("/api/motion/level_shot")
def motion_level_shot(camera: str, group: str, ts: float, dir: int = 0):     # noqa: A002 — имя параметра в адресе
    """Снимок для графика уровня (декантатор), ближайший к моменту ts (dir −1/1 — соседний раньше/позже). Время снимка — в заголовке X-Shot-Ts."""
    r = motion_client.level_shot(_motion_url(), camera, group, ts, dir)
    if r is None:
        return Response(status_code=404)
    data, t = r
    return Response(content=data, media_type="image/jpeg", headers={"X-Shot-Ts": str(t), "Cache-Control": "no-store"})


@app.get("/api/motion/level_shots")
def motion_level_shots(camera: str, group: str, since: float = 0.0):
    """Снимки уровня с разметкой кадра (лента слева в окне камеры): {"shots": [{ts, meta}]}."""
    return motion_client.level_shots(_motion_url(), camera, group, since)


@app.get("/api/motion/history")
def motion_history(camera: str, n: int = 300, window: float = 0, points: int = 600):
    return motion_client.history(_motion_url(), camera, n, window, points)


@app.get("/api/motion/stats")
def motion_stats(camera: str, window: float = 10800.0):
    # среднее / мин / макс flow и diff по зонам камеры за последние window секунд — для настройки порогов по реальной работе
    return motion_client.stats(_motion_url(), camera, window)


@app.get("/api/motion/visibility")
def motion_visibility(camera: str, window: float = 86400.0):
    # видимость палок валов: доля времени, когда палка найдена, окнами за период (до 7 суток)
    return motion_client.visibility(_motion_url(), camera, window)


@app.get("/api/motion/loss_map")
def motion_loss_map(camera: str, window: float = 7 * 86400.0):
    # карта потерь палки: где (сектор угла) и когда (час суток) палка пропадает, за период до 14 суток
    return motion_client.loss_map(_motion_url(), camera, window)


@app.post("/api/motion/autocal")
def motion_autocal_start(req: dict = Body(...)):
    # «Подогнать валы»: запись вращения палок и подбор цветов/оси/радиуса (сервис движения); результат применяется отдельной кнопкой
    return motion_client.autocal_start(_motion_url(), str(req.get("camera") or ""), [str(z) for z in (req.get("zones") or [])], float(req.get("seconds") or 150))


@app.get("/api/motion/autocal")
def motion_autocal_status(camera: str):
    return motion_client.autocal_status(_motion_url(), camera)


@app.get("/api/motion/autocal/report")
def motion_autocal_report(camera: str, days: int = 10, shots: int = 16):
    # HTML-отчёт «день / ночь» по видимости палок (открывается в новой вкладке из панели «Автоподгонка»)
    page, err = motion_client.autocal_report(_motion_url(), camera, days, shots)
    if page is None:
        return HTMLResponse("<meta charset=utf-8><body style='font:14px sans-serif;padding:24px'>Отчёт не собрался: %s</body>" % str(err or "ошибка").replace("&", "&amp;").replace("<", "&lt;"), status_code=502)
    return HTMLResponse(page)


@app.post("/api/motion/autocal/cancel")
def motion_autocal_cancel(req: dict = Body(...)):
    return motion_client.autocal_cancel(_motion_url(), str(req.get("camera") or ""))


@app.post("/api/motion/autocal/apply")
def motion_autocal_apply(req: dict = Body(...)):
    return motion_client.autocal_apply(_motion_url(), str(req.get("camera") or ""), [str(z) for z in (req.get("zones") or [])])


@app.post("/api/motion/mirror_table")
def motion_mirror_table(req: dict = Body(...)):
    # таблица поправки зеркальности двух валов по последним минутам (снимают, пока валы ровные); сохраняет интерфейс
    return motion_client.mirror_table(_motion_url(), str(req.get("camera") or ""), str(req.get("group") or ""))


@app.post("/api/motion/window_sample")
def motion_window_sample(req: dict = Body(...)):
    # замер по последнему кадру для окна разметки: цвет пипеткой, снимок пустого окна или предпросмотр; сохраняет интерфейс
    return motion_client.window_sample(_motion_url(), str(req.get("camera") or ""), req.get("points") or [], req.get("frame_size"), str(req.get("what") or ""),
                                       req.get("color"), req.get("empty"), req.get("photo"), req.get("photo_ts"))


@app.post("/api/motion/belt_sample")
def motion_belt_sample(req: dict = Body(...)):
    # клетки ленты за последние секунды: эталон «пустая лента»; сохраняет интерфейс
    return motion_client.belt_sample(_motion_url(), str(req.get("camera") or ""), str(req.get("zone") or ""), float(req.get("seconds") or 20))


@app.post("/api/motion/clarity_sample")
def motion_clarity_sample(req: dict = Body(...)):
    # цвет кругов прозрачности сока за последние секунды (медиана): эталон «чистый» / «грязный»; сохраняет интерфейс
    return motion_client.clarity_sample(_motion_url(), str(req.get("camera") or ""), [str(z) for z in (req.get("zones") or [])], float(req.get("seconds") or 30))


@app.get("/api/motion/camera_state")
def motion_camera_state(camera: str):
    # состояние одной камеры (зоны, палки) — лёгкий быстрый опрос для разметки на плитках
    return motion_client.camera_state(_motion_url(), camera)


@app.get("/api/motion/shafts_live")
def motion_shafts_live():
    # лёгкий снимок углов валов для плавающего виджета (опрос несколько раз в секунду)
    return motion_client.shafts_live(_motion_url())


@app.get("/api/motion/shafts_history")
def motion_shafts_history(pair: str, window: float = 3600.0, points: int = 600):
    # разности пары валов (угол и скорость) для графика в панели КЗ
    return motion_client.shafts_history(_motion_url(), pair, window, points)


@app.get("/api/motion/shafts_stats")
def motion_shafts_stats(pair: str, window: float = 3600.0):
    # среднее / мин / макс разностей пары валов за период (блок «Разности валов»)
    return motion_client.shafts_stats(_motion_url(), pair, window)


@app.post("/api/motion/shafts_calibrate")
def motion_shafts_calibrate(req: dict = Body(...)):
    # эталон разности углов пары валов: «ноль» = текущее положение валов, а с window — среднее за период
    return motion_client.shafts_calibrate(_motion_url(), str(req.get("pair") or ""), req.get("window"))


@app.post("/api/motion/record")
def motion_record(req: dict = Body(...)):
    return motion_client.record(_motion_url(), str(req.get("camera") or ""), bool(req.get("on")))


@app.post("/api/motion/record_all")
def motion_record_all(req: dict = Body(...)):
    """Запись метрик сразу по всем включённым камерам (по CSV на камеру) или остановка всех."""
    return motion_client.record_all(_motion_url(), bool(req.get("on")))


@app.get("/api/motion/records/progress")
def motion_records_progress(job: str):
    return motion_client.records_progress(_motion_url(), job)


@app.get("/api/motion/records.zip")
def motion_records_zip(days: float = 7.0):
    """Все CSV записи за последние дни + summary.txt (когда и на сколько камеры пропадали) — одним архивом для скачивания."""
    started = time.monotonic()
    log_event("motion", "Запрошен архив записей", "info", {"days": days})
    r, err, status = motion_client.open_records_zip(_motion_url(), days)
    if r is None:
        log_event("motion", "Не удалось получить архив записей", "warn",
                  {"status": status, "seconds": round(time.monotonic() - started, 2), "error": str(err)})
        return Response(content=str(err), status_code=status, media_type="text/plain")
    headers = {"Content-Disposition": 'attachment; filename="motion_records_%s.zip"' % time.strftime("%Y%m%d_%H%M")}
    if r.headers.get("Content-Length"):
        headers["Content-Length"] = r.headers["Content-Length"]
    if r.headers.get("X-Archive-Job"):
        headers["X-Archive-Job"] = r.headers["X-Archive-Job"]
    headers["Cache-Control"] = "no-store"

    def chunks():
        sent = 0
        try:
            with r:
                while block := r.read1(128 * 1024):
                    sent += len(block)
                    yield block
                if not sent or ("Content-Length" in headers and sent != int(headers["Content-Length"])):
                    raise EOFError("Неполный архив записей")
        except (Exception, GeneratorExit) as exc:
            log_event("motion", "Передача архива записей прервалась", "warn",
                      {"bytes": sent, "seconds": round(time.monotonic() - started, 2), "error": type(exc).__name__})
            raise
        log_event("motion", "Архив записей передан", "info",
                  {"bytes": sent, "seconds": round(time.monotonic() - started, 2)})

    return StreamingResponse(chunks(), media_type="application/zip", headers=headers)


@app.get("/api/motion/video_rec")
def motion_video_rec():
    """Запись видео со звуком на диск (материал для разметки звуков): настройки и ход по камерам."""
    return motion_client.video_rec(_motion_url())


@app.post("/api/motion/video_rec")
def motion_video_rec_set(req: dict = Body(...)):
    """{"camera", on?, stream?, area?, fps?, keep?, pre_s?, post_s?, sound_db?, full_h?} — запись одной камеры;
    {"limit_gb"} без камеры — общий лимит места."""
    cam = str(req.get("camera") or "")
    if not cam:
        return motion_client.video_rec_limit(_motion_url(), req.get("limit_gb"))
    patch = {k: req[k] for k in ("on", "stream", "area", "fps", "keep", "pre_s", "post_s", "sound_db", "full_h") if k in req}
    r = motion_client.video_rec_camera(_motion_url(), cam, patch)
    if "error" not in r and "on" in patch:
        log_event("motion", "Запись видео %s: %s" % ("включена" if patch["on"] else "выключена", cam), "info")
    return r


@app.post("/api/motion/modbus_ping")
def motion_modbus_ping(req: dict = Body(...)):
    """Проверка связи с ПЛК: сервис читает ОДИН регистр, ничего не пишет."""
    return motion_client.modbus_ping(_motion_url(), req)


@app.post("/api/motion/vision")
def motion_vision(req: dict = Body(...)):
    """«CV» в мультипросмотре: включить/выключить анализ движения для RTSP-камеры ячейки. Камера в сервисе движения живёт под
    тем же серийником (rtsp_N), адрес потока — из мини-базы RTSP (если камера там ещё не сохранена — тот, что прислала страница).
    Зоны и пороги правятся обычным PUT /api/motion/config; тут только заводим/гасим камеру. Ответ — весь конфиг или {"error"}."""
    serial = str(req.get("serial") or "")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", serial):
        return {"error": "недопустимый серийник камеры"}
    enabled = bool(req.get("enabled"))
    saved = next((i for i in rtsp_store.load() if i.get("serial") == serial), None)
    url = (saved or {}).get("url") or str(req.get("url") or "")
    if enabled and not _is_rtsp_scheme(url):
        return {"error": "анализ движения работает только с RTSP-камерами"}
    service = _motion_url()
    cfg = motion_client.get_config(service)
    if "error" in cfg:
        return cfg
    cam = next((c for c in cfg.get("cameras") or [] if c.get("id") == serial), None)
    if cam is None:
        if not enabled:
            return cfg
        cam = {"id": serial, "name": str(req.get("name") or serial), "url": url, "zones": [], "groups": []}
        cfg.setdefault("cameras", []).append(cam)
    cam["enabled"] = enabled
    if enabled and url:
        cam["url"] = url
        if req.get("name"):
            cam["name"] = str(req["name"])
    r = motion_client.put_config(service, cfg)
    if "error" not in r:
        log_event("motion", "CV (мультипросмотр): камера %s — анализ движения %s" % (serial, "включён" if enabled else "выключен"), "info")
    return r


@app.get("/api/motion/logs")
def motion_logs(n: int = 100):
    return motion_client.logs(_motion_url(), n)


@app.post("/api/motion/level_import")
def motion_level_import(req: dict = Body(...)):
    """Вкладка «Уровень»: перенос настроек LVLDec — на входе текст его config.ini, на выходе зоны/пороги/ПЛК для камеры."""
    return motion_client.level_import(_motion_url(), str(req.get("ini") or ""))


# --- сервис уровня (level_service/): YOLO-модель для вкладки «Уровень» панели «КЗ» (декантатор). Модель грузится из браузера ---
def _level_url() -> str:
    return (plate_config.load().get("level") or {}).get("service_url") or level_client.DEFAULT_URL


@app.get("/api/level/health")
def level_health():
    url = _level_url()
    h = level_client.health(url)
    return {"service_url": url, "online": h is not None, "service": h}


@app.get("/api/level/models")
def level_models():
    """Файлы моделей в level_service\\model и какая загружена сейчас."""
    return level_client.models(_level_url())


@app.post("/api/level/model/upload")
async def level_model_upload(request: Request, name: str = "model.pt"):
    """Залить .pt/.onnx из браузера → сервис сохранит и горячо загрузит."""
    raw = await request.body()
    res = await asyncio.to_thread(level_client.model_upload, _level_url(), raw, name=name)
    log_event("level", "Загрузка модели в сервис уровня: %s (%d байт) — %s" % (name, len(raw or b""), "ошибка: %s" % res["error"] if "error" in res else "ок"),
              "warn" if "error" in res else "info")
    return res


@app.post("/api/level/model/load")
def level_model_load(req: dict = Body(...)):
    """Загрузить другую уже лежащую в model\\ модель (по имени файла)."""
    name = os.path.basename(str(req.get("name") or ""))
    if not name:
        return {"error": "не указано имя модели"}
    return level_client.model_load(_level_url(), os.path.join("model", name))


# --- Voice_Service (voice_service/): PT-модель называет звуки камер. Модель грузится из браузера, колонка «Звук» панели «КЗ» ---
def _voice_url() -> str:
    return (plate_config.load().get("voice") or {}).get("service_url") or voice_client.DEFAULT_URL


@app.get("/api/voice/health")
def voice_health():
    url = _voice_url()
    h = voice_client.health(url)
    return {"service_url": url, "online": h is not None, "service": h}


@app.get("/api/voice/state")
def voice_state():
    """Загруженная модель, камеры, которые слушаются, и последнее распознанное; online=False — сервис не запущен."""
    r = voice_client.state(_voice_url())
    return {"online": "cameras" in r, **r}


@app.get("/api/voice/events")
def voice_events(limit: int = 50, camera: str = ""):
    return voice_client.events(_voice_url(), limit, camera)


@app.get("/api/voice/history")
def voice_history(camera: str, window: float = 3600.0):
    return voice_client.history(_voice_url(), camera, window)


@app.get("/api/voice/report")
def voice_report(camera: str, back: int = 0, stall_min: float = 6.0):
    """Отчёт за смену по звуку печи: загрузки, в среднем за час, простои."""
    return voice_client.report(_voice_url(), camera, back, stall_min)


@app.get("/api/voice/report.csv")
def voice_report_csv(camera: str, back: int = 0, stall_min: float = 6.0, name: str = ""):
    r = voice_client.report_csv(_voice_url(), camera, back, stall_min, name)
    if r is None:
        return Response("Voice_Service не отвечает или его надо обновить", status_code=502, media_type="text/plain; charset=utf-8")
    return Response(r[0], media_type="text/csv; charset=utf-8", headers={"Content-Disposition": r[1]})


@app.get("/api/voice/events.csv")
def voice_events_csv():
    data = voice_client.events_csv(_voice_url())
    if data is None:
        return Response("Voice_Service не отвечает", status_code=502, media_type="text/plain; charset=utf-8")
    return Response(data, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="voice_events.csv"'})


# --- «Сбор данных» (колонка «Звук»): всё для разбора распознавания одним ZIP (data_pack.py) ---
_datapack = data_pack.Collector(DATA_DIR, _motion_url, _voice_url, read_version)


_camera_packs = {}
_camera_packs_lock = threading.Lock()


def _camera_export(serial):
    cameras = _day_capture_cams()
    source = next((c for c in cameras if c["serial"] == serial), None)
    if source is None:
        raise HTTPException(status_code=404, detail="Камера не найдена")
    label = source.get("label") or serial
    folder = day_capture._safe(label)
    shared = sum(day_capture._safe(c.get("label") or c["serial"]).casefold() == folder.casefold() for c in cameras) > 1
    with _camera_packs_lock:
        if serial not in _camera_packs:
            _camera_packs[serial] = camera_pack.CameraPack(DATA_DIR, serial, _motion_url)
        pack = _camera_packs[serial]
    return pack, label, None if shared else location(DATA_DIR, "day_shots") / folder


@app.get("/api/camera-pack/{serial}")
def camera_export_status(serial: str):
    pack, _, _ = _camera_export(serial)
    return pack.status()


@app.post("/api/camera-pack/{serial}")
def camera_export_start(serial: str, req: dict = Body(...)):
    pack, label, daily = _camera_export(serial)
    return pack.collect(req.get("hours"), req.get("groups"), label, daily)


@app.post("/api/camera-pack/{serial}/estimate")
def camera_export_estimate(serial: str, req: dict = Body(...)):
    pack, label, daily = _camera_export(serial)
    return pack.collect(req.get("hours"), req.get("groups"), label, daily, preview=True)


@app.get("/api/camera-pack/{serial}/file")
def camera_export_file(serial: str, name: str):
    pack, _, _ = _camera_export(serial)
    path = pack.file(name)
    if path is None:
        raise HTTPException(status_code=404, detail="Архив не найден")
    return FileResponse(str(path), media_type="application/zip", filename=day_capture._safe(serial) + "_" + path.name)


@app.get("/api/datapack")
def datapack_status():
    return _datapack.status()


@app.post("/api/datapack")
def datapack_start(req: dict = Body(default={})):
    """{"days": 1|3|0, "video": bool, "model": bool} — начать сбор в фоне."""
    r = _datapack.start(req.get("days", data_pack.DEFAULT_DAYS), req.get("video"), req.get("model"))
    if "error" not in r or r.get("state") == "running":
        log_event("voice", "Сбор данных по звуку: запущен", "info")
    return r


@app.post("/api/datapack/cancel")
def datapack_cancel():
    return _datapack.cancel()


@app.get("/api/datapack/file")
def datapack_file(name: str):
    p = _datapack.file(name)
    if p is None:
        return Response("архива нет — соберите заново", status_code=404, media_type="text/plain; charset=utf-8")
    return FileResponse(str(p), media_type="application/zip", filename=p.name)


@app.get("/api/voice/models")
def voice_models():
    return voice_client.models(_voice_url())


@app.post("/api/voice/model/upload")
async def voice_model_upload(request: Request, name: str = "model.pt"):
    """Залить .pt из браузера → сервис сохранит и горячо загрузит."""
    raw = await request.body()
    res = await asyncio.to_thread(voice_client.model_upload, _voice_url(), raw, name=name)
    log_event("voice", "Загрузка модели в Voice_Service: %s (%d байт) — %s" % (name, len(raw or b""), "ошибка: %s" % res["error"] if "error" in res else "ок"),
              "warn" if "error" in res else "info")
    return res


@app.post("/api/voice/kilns")
def voice_kilns(req: dict = Body(...)):
    """Какая камера слушает какую печь (панель «КЗ» → звук). Пусто — камера работает как раньше."""
    res = voice_client.kilns_set(_voice_url(), req.get("cameras") or {})
    log_event("voice", "Печи по камерам звука: %s — %s" % (req.get("cameras"), "ошибка: %s" % res["error"] if "error" in res else "ок"),
              "warn" if "error" in res else "info")
    return res


@app.post("/api/voice/model/load")
def voice_model_load(req: dict = Body(...)):
    """Загрузить другую уже лежащую в model\\ модель (по имени файла)."""
    name = os.path.basename(str(req.get("name") or ""))
    if not name:
        return {"error": "не указано имя модели"}
    return voice_client.model_load(_voice_url(), os.path.join("model", name))


# --- видео-сервис (video_service/): ролик варки. Сервис отвечает — на странице микроскопа видна вкладка «Ролик» ---
def _video_url() -> str:
    return ((micro.config() or {}).get("video") or {}).get("service_url") or video_client.DEFAULT_URL


@app.get("/api/video/health")
def video_health():
    url = _video_url()
    h = video_client.health(url)
    return {"service_url": url, "online": h is not None, "service": h}


@app.get("/api/video/boils")
def video_boils(serial: str | None = None, limit: int = 10):
    """Варки для вкладки «Ролик» (новые первыми): сколько проб ещё с кадрами на диске — по стёртым ролик не собрать."""
    bl = cv_store.video_boils(_cv_serial(serial), limit=max(1, min(int(limit), 40)))
    return {"boils": [{k: v for k, v in b.items() if k not in ("dirs", "rows")} for b in bl]}


@app.get("/api/video/build")
def video_build(boil: str, serial: str | None = None):
    """Собрать ролик варки: пути к папкам её проб уходят в видео-сервис (он на том же компе) → {"id"} или {"error"}."""
    import boil_archive
    ser = _cv_serial(serial)
    b = next((x for x in cv_store.video_boils(ser, limit=40) if x["id"] == boil), None)
    if not b:
        return {"error": "варка не найдена"}
    if not b["dirs"]:
        return {"error": "кадры этой варки уже стёрты — ролик не собрать"}
    name = boil_archive.archive_name(ser, b["rows"]).rsplit(".", 1)[0] + ".mp4"
    r = video_client.build(_video_url(), b["dirs"], name)
    if "id" in r:
        log_event("video", "Ролик варки: сборка " + name, "info", {"probes": len(b["dirs"])})
    return r


@app.get("/api/video/job")
def video_job(id: str):
    return video_client.job(_video_url(), id)


@app.get("/api/video/files")
def video_files():
    return video_client.files(_video_url())


@app.get("/api/video/file")
def video_file(name: str):
    """Скачать ролик через web_MVS: браузер ходит только на порт приложения, сервис слушает localhost."""
    r = video_client.open_file(_video_url(), name)
    if r is None:
        return Response(status_code=404)
    headers = {k: r.headers[k] for k in ("Content-Length", "Content-Disposition") if r.headers.get(k)}

    def chunks():
        try:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                yield b
        finally:
            r.close()
    return StreamingResponse(chunks(), media_type="video/mp4", headers=headers)


@app.post("/api/cv/fracture/edit")
def cv_fracture_edit(body: dict = Body(...)):
    """Ручная правка разломов пробы: remove / promote — id зон, add — свои зоны [{poly}]. Кадр уходит в калибровку."""
    try:
        fr = cv_store.edit_fracture(_cv_serial(body.get("serial")), str(body.get("ts") or ""), int(body.get("idx") or 0),
                                    body.get("remove") or [], body.get("promote") or [], body.get("add") or [])
    except FileNotFoundError as e:
        return Response(content=str(e), status_code=404)
    api_log("api.cv.fracture", "Правка разломов пробы", payload={"ts": body.get("ts"), "remove": body.get("remove"),
                                                                   "promote": body.get("promote"), "add": len(body.get("add") or [])})
    return {"status": "ok", "fracture": fr}


@app.get("/api/cv/fracture/lab/snap")
def cv_lab_snap(label: str = "unknown"):
    res = micro.lab_snap(label)
    api_log("api.cv.fracture.lab", "Кадр калибровки разломов", payload={"label": label, "result": res})
    return res


@app.get("/api/cv/fracture/lab/list")
def cv_lab_list():
    return {"frames": fracture_lab.list_frames()}


@app.get("/api/cv/fracture/lab/image")
def cv_lab_image(name: str):
    try:
        return Response(content=fracture_lab.jpeg(name), media_type="image/jpeg")
    except Exception:
        return Response(status_code=404)


@app.get("/api/cv/fracture/lab/label")
def cv_lab_label(name: str, label: str):
    try:
        return {"status": "ok", **fracture_lab.set_label(name, label)}
    except Exception as e:
        return {"error": str(e)}


@app.get("/api/cv/fracture/lab/delete")
def cv_lab_delete(name: str):
    try:
        fracture_lab.delete(name)
        return {"status": "ok"}
    except Exception as e:
        return {"error": str(e)}


@app.get("/api/cv/fracture/lab/zones")
def cv_lab_zones(name: str, dark_thr: float = 30.0, min_area_frac: float = 0.0018):
    """Зоны-кандидаты на кадре (с контуром) при данных dark_thr / min_area_frac."""
    try:
        return {"zones": fracture_lab.zones(name, dark_thr, min_area_frac)}
    except Exception as e:
        return {"error": str(e), "zones": []}


@app.get("/api/cv/fracture/lab/all")
def cv_lab_all(dark_thr: float = 30.0, min_area_frac: float = 0.0018):
    """Зоны (только D/T/площадь) по всем размеченным кадрам — для оценки и подбора порогов."""
    return {"frames": fracture_lab.all_zones(dark_thr, min_area_frac)}


@app.get("/api/cv/last")
def cv_last(serial: str | None = None):
    return cv_store.get_last(_cv_serial(serial)) or {"empty": True}


@app.get("/api/cv/prev")
def cv_prev(serial: str | None = None):
    return cv_store.get_prev(_cv_serial(serial)) or {"empty": True}


@app.get("/api/cv/samples")
def cv_samples(serial: str | None = None, limit: int = 50, archive: int = 0):
    """Лента проб. archive=1 — все пробы архива (лёгкие записи; сколько их — настройка «Варок в архиве»), иначе последние limit."""
    if archive:
        return {"samples": cv_store.list_archive(_cv_serial(serial))}
    return {"samples": cv_store.list_samples(_cv_serial(serial), limit=limit)}


@app.get("/api/cv/result")
def cv_result(serial: str | None = None, ts: str = ""):
    """Проба по метке времени — лента проб показывает выбранную пробу в окне CV."""
    return cv_store.get_result(_cv_serial(serial), ts) or {"empty": True}


@app.get("/api/cv/probe_sieve")
def cv_probe_sieve(serial: str | None = None, ts: str = ""):
    """Рассев одной пробы из журнала (тренд, «по пробе»): работает и для старых проб, у которых кадры уже стёрты."""
    return cv_store.probe_sieve(_cv_serial(serial), ts) or {"empty": True}


@app.get("/api/cv/thumb")
def cv_thumb(serial: str | None = None, ts: str = ""):
    """Миниатюра пробы (кадр 0) для ленты проб."""
    p = cv_store.thumb_path(_cv_serial(serial), ts)
    if not p:
        return Response(status_code=404)
    return FileResponse(str(p), media_type="image/jpeg")


@app.get("/api/cv/trend")
def cv_trend(serial: str | None = None, series: str | None = None, limit: int = 200,
             t_from: float | None = Query(None, alias="from"), t_to: float | None = Query(None, alias="to")):
    """Тренд. С from/to (epoch, сек) — по реальному времени из журнала по дням (вся история);
    без них — последние limit проб (вкладка «Разломы»)."""
    ser = [s.strip() for s in series.split(",")] if series else None
    if t_from is not None and t_to is not None:
        res = cv_store.trend_range(_cv_serial(serial), t_from, t_to, series=ser,
                                   limit=max(10, min(limit, 5000)))
        res["modes"] = db.mode_window(t_from, t_to)         # полоса «Автомат / выключен / Ручной» под графиком (журнал режима автомата)
        return res
    return cv_store.trend(_cv_serial(serial), series=ser, limit=limit)


@app.get("/api/micro/mode_log")
def micro_mode_log(limit: int = 50):
    """Журнал режима автомата: запуск приложения, переключения «Автомат / выключен / Ручной / авария», правки настроек цикла (новые первыми)."""
    return {"events": db.mode_last(max(1, min(limit, 500))), "now": micro.fsm.mode_state() if micro.fsm else None}


@app.get("/api/cv/trend/days")
def cv_trend_days(serial: str | None = None):
    """Дни, за которые есть пробы (для выбора даты в тренде)."""
    return {"days": cv_store.history_days(_cv_serial(serial))}


@app.get("/api/cv/boils")
def cv_boils(serial: str | None = None, limit: int = 6, offset: int = 0):
    """Последние варки (новая первой) со сводкой мелочи/сростков/объёма: для «Объём и мелочь» с листалкой по варкам.
    Варка идёт, пока последняя проба свежая; мелочь считается по пробам варки с СВ ≥ порога (финиш)."""
    return {"boils": cv_store.boils(_cv_serial(serial), limit=max(1, min(int(limit), 20)), offset=max(0, int(offset)))}


@app.get("/api/cv/trend/export")
def cv_trend_export(serial: str | None = None,
                    t_from: float | None = Query(None, alias="from"), t_to: float | None = Query(None, alias="to")):
    """Журнал проб в CSV (для разбора и обучения): по строке на пробу — рассев, причины брака, режим варки
    из ПЛК (температура, уровень, ток, разрежение, время варки, время с заводки). Без from/to — вся история."""
    import csv
    import io
    import time as _time
    rows = cv_store.export_rows(_cv_serial(serial), t_from, t_to)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cv_store.EXPORT_COLUMNS)
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if v is None else v) for k, v in r.items()})
    name = "cv_probes_%s.csv" % _time.strftime("%Y%m%d_%H%M")
    # utf-8-sig: Excel открывает без «кракозябр»; pandas читает как обычный utf-8
    return Response(content=buf.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name})


@app.get("/api/cv/export_frame")
def cv_export_frame(serial: str | None = None, ts: str = "", idx: int = 0, all: int = 0):
    """Кадр пробы БЕЗ разметки → PNG в папку to_label рядом с приложением (оттуда файлы забирают на разметку).
    all=1 — все кадры пробы."""
    dest = DATA_DIR / "to_label"
    ser = _cv_serial(serial)
    res = cv_store.export_probe_pngs(ser, ts, dest) if all else [cv_store.export_png(ser, ts, idx, dest)]
    api_log("api.cv.export", "Кадры пробы сохранены для разметки", payload={"ts": ts, "n": sum(1 for r in res if r.get("ok"))})
    return {"dir": str(dest), "saved": res}


@app.get("/api/cv/objects")
def cv_objects(serial: str | None = None, ts: str = "", idx: int = 0):
    """Объекты кадра (кристаллы) для наведения: bbox/size_um/area_um2/group."""
    return {"objects": cv_store.get_objects(_cv_serial(serial), ts, idx)}


@app.get("/api/cv/overlay")
def cv_overlay(serial: str | None = None, ts: str = "", idx: int = 0):
    p = cv_store.overlay_path(_cv_serial(serial), ts, idx)
    if not p:
        return Response(status_code=404)
    return FileResponse(str(p), media_type="image/jpeg" if p.suffix == ".jpg" else "image/png")


@app.get("/api/cv/analyze")
def cv_analyze():
    res = micro.analyze_last_probe()
    api_log("api.cv.analyze", "Ручной запуск CV-анализа пробы", payload=res)
    return res


# --- расположение блоков главной страницы (ui_store.py) ---

@app.get("/api/ui/layout")
def api_ui_layout():
    return ui_store.load()


@app.put("/api/ui/layout")
def api_ui_layout_set(req: dict = Body(...)):
    return {"ok": ui_store.save(req)}


# --- автозапуск вместе с Windows (Планировщик задач, см. autostart.py) ---

@app.get("/api/autostart/status")
def api_autostart_status():
    return autostart.status()


@app.get("/api/autostart/enable")
def api_autostart_enable():
    data = autostart.enable()
    api_log("api.autostart", "Включение автозапуска с Windows", payload=data)
    return data


@app.get("/api/autostart/disable")
def api_autostart_disable():
    data = autostart.disable()
    api_log("api.autostart", "Выключение автозапуска с Windows", payload=data)
    return data


# ВАЖНО (frozen): перечисление/control GenTL-продюсера Hikrobot работает только в
# ГЛАВНОМ потоке (см. bug.txt / run._warmup). Синхронные (def) эндпоинты FastAPI
# гонит в потоках пула → там продюсер отдаёт 0 устройств. Поэтому все эндпоинты,
# трогающие продюсер (scan/list/ip/info/network/change_ip/force_ip), делаем async —
# они выполняются на event-loop uvicorn, а это и есть главный поток. Стрим остаётся
# синхронным: GigE идёт через MVS SDK (свой handle, кэш device_info), продюсер не нужен.
@app.get("/api/cams")
async def api_cams():
    return manager.scan_cams()


# детальный список с разбивкой по сетевым интерфейсам (как в MVS)
@app.get("/api/cams/detailed")
async def api_cams_detailed():
    manager.scan_cams()
    return manager.list_devices_grouped()


@app.get("/api/status")
async def api_status():
    try:
        return {"status": manager.check()}
    except Exception as error:
        api_log("api.status", "Ошибка получения статуса драйвера", "error", {"error": str(error)})
        return {"status": False, "error": str(error)}


@app.get("/api/ip")
async def get_ip(serial_number: str, interface_id: str = "", device_handle: str = ""):
    # interface/handle передаём разово, не мутируя общее состояние воркера:
    # параллельные запросы фронта иначе перетирали бы выбор друг друга
    return manager.get(serial_number).get_ip(interface_id or None, device_handle or None)


@app.get("/api/count_cams")
def count_cams():
    return manager.count_cams()


@app.get("/api/get_network_settings")
async def network_settings(serial_number: str, interface_id: str = "", device_handle: str = ""):
    worker = manager.get(serial_number)
    # interface/handle разово, без мутации общего состояния (см. /api/ip)
    ip, mask, gateway, dhcp = worker.get_network_settings(interface_id or None, device_handle or None)
    if ip is None:
        api_log(
            "api.get_network_settings",
            "Не удалось получить сетевые настройки",
            "warn",
            {"serial_number": serial_number},
        )
        return {"error": "Не удалось получить сетевые настройки"}

    data = {
        "ip": ip,
        "mask": mask,
        "gateway": gateway,
        "dhcp": dhcp,
    }
    api_log("api.get_network_settings", "Получены сетевые настройки", payload={"serial_number": serial_number, **data})
    return data


@app.get("/api/network_settings_advanced")
def network_settings_advanced(serial_number: str):
    # GET, меняющий состояние (advanced_settings=True) — это по соглашению проекта:
    # все эндпоинты GET-only (см. CLAUDE.md), поэтому и «сеттеры» тоже GET
    data = manager.get(serial_number).set_advanced()
    api_log("api.network_settings_advanced", "Включены расширенные сетевые настройки", payload=data)
    return data


# ForceIP — задать IP камере, недоступной из-за чужой подсети (control не открыть)
@app.get("/api/force_ip")
async def force_ip(serial_number: str, ip: str, mask: str = "", gateway: str = ""):
    api_log("api.force_ip", "Запрошен ForceIP",
            payload={"serial_number": serial_number, "ip": ip, "mask": mask, "gateway": gateway})
    data = manager.force_ip(serial_number, ip, mask or None, gateway or None)
    api_log("api.force_ip", "Ответ ForceIP", payload={"serial_number": serial_number, "result": data})
    return data


# ---------- Scan Camera: поиск RTSP-камер в подсети ----------
@app.post("/api/scan/start")
def scan_start(payload: dict = Body(...)):
    prefix = scan_service.parse_prefix(payload.get("prefix"))
    try:
        first, last = int(payload.get("first", 1)), int(payload.get("last", 254))
    except (TypeError, ValueError):
        return {"error": "bad_range"}
    if not prefix or not (0 <= first <= last <= 255):
        return {"error": "bad_range"}
    # только то, что ввёл человек: ни логина, ни паролей «по умолчанию»
    user = str(payload.get("user") or "").strip()
    password = str(payload.get("password") or "")
    if scan_service.bad_user(user):
        return {"error": "bad_login"}
    if not scan_service.job.start(prefix, first, last, user, password):
        return {"error": "already_running"}
    api_log("api.scan.start", "Запущено сканирование подсети", payload={"prefix": prefix, "first": first, "last": last})
    return {"ok": True}


@app.get("/api/scan/state")
def scan_state():
    st = scan_service.job.state()
    saved = {rtsp_store.host_of(e): e.get("label") or "" for e in rtsp_store.load()}
    for it in st["items"]:
        it["saved"] = it["ip"] in saved
        it["label"] = saved.get(it["ip"], "")
    return st


@app.post("/api/scan/stop")
def scan_stop():
    scan_service.job.stop()
    return {"ok": True}


@app.get("/api/scan/frame")
def scan_frame(ip: str):
    jpeg = scan_service.job.frame(ip)
    if not jpeg:
        return Response(status_code=404)
    return Response(jpeg, media_type="image/jpeg", headers=_NOCACHE)


@app.post("/api/scan/add")
def scan_add(payload: dict = Body(...)):
    """Добавить найденную камеру в сохранённые RTSP. Пароль не указан — берём тот, с которым снят кадр.
    Уже добавленной камере меняется только пароль (см. scan_service). Адреса с паролями на страницу не отдаются."""
    ip = str(payload.get("ip") or "")
    workers = _rtsp_workers_snapshot()
    res = scan_service.job.add(ip, str(payload.get("user") or "").strip(), str(payload.get("password") or ""),
                               busy_serials=list(workers))
    # идущий захват берёт новый пароль со следующего переподключения
    for serial, url in res.pop("changed", []):
        if serial in workers:
            workers[serial].rtsp_url = url
    api_log("api.scan.add", "Добавление камеры из сканера", "info" if res.get("ok") else "warn",
            payload={"ip": ip, **res})
    return res


# ---------- мини-база сохранённых RTSP-камер ----------
@app.get("/api/rtsp/saved")
def rtsp_saved():
    return {"items": rtsp_store.load()}


@app.get("/api/rtsp/save")
def rtsp_save(url: str, label: str = "", ip: str = "", scale: int = 100, fps: float = 0,
              serial: str = "", autostart: int | None = None, old_url: str = ""):
    # проверяем схему уже при сохранении, а не только при стриминге — иначе в базу
    # попадает мусор (напр. file://), который потом отклоняется при попытке смотреть
    if not _is_rtsp_scheme(url):
        api_log("api.rtsp.save", "Отклонён RTSP-URL с недопустимой схемой", "warn", {"url": url})
        return {"error": "invalid_rtsp_scheme"}
    entry = {"url": url, "label": label, "ip": ip, "scale": scale, "fps": fps, "serial": serial}
    # autostart передаём ТОЛЬКО если он указан явно: обычное перезаписывание камеры
    # (сменили масштаб/fps) не должно сбрасывать галочку автоподключения
    if autostart is not None:
        entry["autostart"] = bool(autostart)
    items = rtsp_store.save(entry, old_url=old_url or None)
    api_log("api.rtsp.save", "RTSP-камера сохранена в базу", payload={"url": url, "count": len(items)})
    return {"items": items}


@app.get("/api/rtsp/autostart")
def rtsp_autostart(url: str, enabled: int, serial_number: str = ""):
    items = rtsp_store.set_autostart(url, bool(enabled))
    # синхронизируем живой воркер: снятая галочка не должна держать захват,
    # поставленная — сразу поднимает камеру, не дожидаясь перезапуска
    if serial_number:
        worker = manager.get_rtsp(serial_number, url)
        if worker is not None:
            worker.autostart = bool(enabled)
            if enabled:
                worker.ensure_capture()
    api_log("api.rtsp.autostart", "Автоподключение RTSP-камеры изменено",
            payload={"url": url, "enabled": bool(enabled), "serial_number": serial_number})
    return {"items": items, "autostart": bool(enabled)}


@app.get("/api/rtsp/remove_saved")
def rtsp_remove_saved(url: str):
    gone = {manager._saved_rtsp_serial(e) for e in rtsp_store.load() if e.get("url") == url}
    items = rtsp_store.remove(url)
    # новая камера может получить освободившийся серийник — чужое приближение ей доставаться не должно
    for serial in gone - {manager._saved_rtsp_serial(e) for e in items}:
        if save_settings.get(serial).get("zoom"):
            save_settings.update(serial, zoom={"factor": 1.0, "pan_x": 0.5, "pan_y": 0.5})
    api_log("api.rtsp.remove_saved", "RTSP-камера удалена из базы", payload={"url": url, "count": len(items)})
    return {"items": items}


# ---------- сетевая оптимизация приёма GigE (замена утилит MVS) ----------
@app.get("/api/net/status")
def net_status():
    return net_tools.status()


@app.get("/api/net/enable_jumbo")
def net_enable_jumbo(adapter: str):
    data = net_tools.enable_jumbo(adapter)
    api_log("api.net.enable_jumbo", "Включение jumbo-кадров", payload={"adapter": adapter, "result": data})
    return data


@app.get("/api/net/enable_filter")
def net_enable_filter(adapter: str):
    data = net_tools.enable_filter(adapter)
    api_log("api.net.enable_filter", "Включение фильтр-драйвера GigE", payload={"adapter": adapter, "result": data})
    return data


@app.get("/api/net/disable_jumbo")
def net_disable_jumbo(adapter: str):
    data = net_tools.disable_jumbo(adapter)
    api_log("api.net.disable_jumbo", "Выключение jumbo-кадров", payload={"adapter": adapter, "result": data})
    return data


@app.get("/api/net/disable_filter")
def net_disable_filter(adapter: str):
    data = net_tools.disable_filter(adapter)
    api_log("api.net.disable_filter", "Выключение фильтр-драйвера GigE", payload={"adapter": adapter, "result": data})
    return data


@app.get("/api/change_ip")
async def change_ip(
    serial_number: str,
    ip: str,
    mask: str = "",
    gateway: str = "",
):
    payload = {
        "serial_number": serial_number,
        "ip": ip,
        "mask": mask,
        "gateway": gateway,
    }
    api_log("api.change_ip", "Запрошено изменение сетевых настроек", payload=payload)
    data = manager.get(serial_number).change_ip(ip, mask, gateway)
    api_log("api.change_ip", "Получен ответ изменения сетевых настроек", payload={**payload, "result": data})
    return data


@app.get("/api/camera/stream")
def camera_stream(
    serial_number: str,
    interface_id: str = "",
    device_handle: str = "",
    width: int | None = Query(None, gt=0),
    height: int | None = Query(None, gt=0),
    offset_x: int | None = Query(None, ge=0),
    offset_y: int | None = Query(None, ge=0),
    fps: float | None = Query(None, gt=0),
    exposure_auto: str | None = None,
    exposure_time: float | None = Query(None, gt=0),
    pixel_format: str | None = None,
    cid: str | None = Query(None, alias="_"),      # метка окна, открывшего поток (см. client_id в метриках)
    save: int = 0,                                 # 1 — кнопка «Применить»: сохранить то, что камера приняла (camera_params)
):
    worker = manager.get(serial_number)
    if interface_id:
        worker.interface_id = interface_id
    if device_handle:
        worker.device_handle = device_handle
    api_log(
        "api.camera.stream",
        "Запрошен видеопоток",
        payload={
            "serial_number": serial_number,
            "interface_id": worker.interface_id,
            "width": width,
            "height": height,
            "offset_x": offset_x,
            "offset_y": offset_y,
            "fps": fps,
            "exposure_auto": exposure_auto,
            "exposure_time": exposure_time,
            "pixel_format": pixel_format,
            "save": save,
        },
    )
    return StreamingResponse(
        worker.generate(
            width=width,
            height=height,
            offset_x=offset_x,
            offset_y=offset_y,
            fps=fps,
            exposure_auto=exposure_auto,
            exposure_time=exposure_time,
            pixel_format=pixel_format,
            client_id=cid,
            save=bool(save),
        ),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


# сохранённые параметры камеры микроскопа (кнопка «Применить») — ими заполняются поля вкладки «Камера»
@app.get("/api/camera/saved_params")
def camera_saved_params(serial_number: str):
    return camera_params.saved(serial_number) or {}


@app.get("/api/camera/close_stream")
def close_stream(serial_number: str):
    data = manager.get(serial_number).close()
    api_log("api.camera.close_stream", "Запрошена мягкая остановка потока", payload=data)
    return data


@app.get("/api/camera/close_stream_force")
def close_stream_force(serial_number: str):
    data = manager.get(serial_number).force_close()
    api_log("api.camera.close_stream_force", "Запрошена принудительная остановка потока", "warn", data)
    return data


@app.get("/api/camera/stream_state")
def stream_state(serial_number: str):
    return manager.get(serial_number).stream_state()


@app.get("/api/camera/metrics")
def metrics(serial_number: str):
    worker = manager.get(serial_number)
    return {**worker.metrics,
            "client_id": getattr(worker, "client_id", None),   # какое окно владеет потоком
            "running": worker.running,      # страница по нему и по счётчику кадров понимает, что поток умер/завис, и перезапускает
            "photo": worker.save_photo,
            "video": worker.save_video,
            "photo_count": worker.photo_saved_count,
            "video_elapsed": worker.video_elapsed()}


@app.get("/api/camera/data_limit")
def data_limit(serial_number: str):
    worker = manager.get(serial_number)
    # если ещё не читали (обычно так на старте) — читаем по SDK, без genicam (−1020)
    if not getattr(worker, "data_limit", None) and hasattr(worker, "sdk_read_data_limit"):
        worker.sdk_read_data_limit()
    return worker.data_limit


@app.get("/api/camera/info")
async def camera_info(serial_number: str, interface_id: str = "", device_handle: str = ""):
    worker = manager.get(serial_number)
    # interface/handle разово, без мутации общего состояния (см. /api/ip)
    data = worker.get_info(interface_id or None, device_handle or None)
    if not data:
        api_log("api.camera.info", "Не удалось получить информацию о камере", "warn", {"serial_number": serial_number})
        return {"error": "Не удалось получить информацию о камере"}
    api_log("api.camera.info", "Получена информация о камере",
            payload={"serial_number": serial_number, "count": len(data.get("items", []))})
    return data


@app.get("/api/camera/on_save_photo")
def on_save_photo(serial_number: str, interval: int, project: str = "", photo_format: str = ""):
    data = manager.get(serial_number).on_photo(interval, project, photo_format or None)
    api_log("api.camera.on_save_photo", "Включено сохранение фото",
            payload={"interval": interval, "project": project,
                     "photo_format": photo_format, "result": data})
    return data


@app.get("/api/camera/off_save_photo")
def off_save_photo(serial_number: str):
    data = manager.get(serial_number).off_photo()
    api_log("api.camera.off_save_photo", "Выключено сохранение фото", payload=data)
    return data


@app.get("/api/camera/snap")
def camera_snap(serial_number: str, project: str = ""):
    # одиночный снимок по триггеру (soft-trigger): сохранить следующий кадр как фото.
    # Это примитив, который авто-цикл микроскопа будет дёргать в нужный момент пробы.
    data = manager.get(serial_number).snap(project or None)
    api_log("api.camera.snap", "Снимок по триггеру", payload={"serial_number": serial_number, "result": data})
    return data


@app.get("/api/camera/on_save_video")
def on_save_video(serial_number: str, duration: int, project: str = ""):
    data = manager.get(serial_number).on_video(duration, project)
    api_log("api.camera.on_save_video", "Включена запись видео",
            payload={"duration": duration, "project": project, "result": data})
    return data


@app.get("/api/camera/off_save_video")
def off_save_video(serial_number: str):
    data = manager.get(serial_number).off_video()
    api_log("api.camera.off_save_video", "Выключена запись видео", payload=data)
    return data


@app.get("/api/camera/status_video_photo")
def status_video_photo(serial_number: str):
    worker = manager.get(serial_number)
    return {
        "video": worker.save_video,
        "photo": worker.save_photo,
        "photo_count": worker.photo_saved_count,
        "video_elapsed": worker.video_elapsed(),
    }


# хостовая цветокоррекция кадра (гибрид «как в MVS»): гамма/насыщ/оттенок/контраст/
# яркость/CCM/палитра — применяются к потоку ЖИВЬЁМ, без перезапуска (см. camera_core._apply_color).
@app.get("/api/camera/color")
def camera_color(
    serial_number: str,
    gamma: float | None = None,
    saturation: float | None = None,
    hue: float | None = None,
    contrast: float | None = None,
    brightness: float | None = None,
    sharpness: float | None = None,   # 0 — без резкости; 0..2 — сила unsharp mask
    clarity: float | None = None,     # 0 — выкл; локальный контраст (CLAHE)
    denoise: float | None = None,     # 0 — выкл; шумоподавление (bilateral)
    ccm: str | None = None,        # 9 чисел через запятую (BGR 3x3) или "" — снять CCM
    palette: str | None = None,    # имя палитры или "" — без псевдоцвета
    wb_auto: int | None = None,    # 1 — авто баланс белого (серый мир), 0 — снять
    wb_r: float | None = None,     # ручные гейны каналов (при wb_auto=0)
    wb_g: float | None = None,
    wb_b: float | None = None,
    reset: int | None = None,      # 1 — сбросить всю цветокоррекцию
):
    worker = manager.get(serial_number)
    if reset:
        worker.color = {}
        plate_config.save({"camera_color": {}})   # запомнить сброс (в конфиг, входит в «Дамп»)
        return {"color": worker.color}
    patch = {}
    if wb_auto is not None or wb_r is not None or wb_g is not None or wb_b is not None:
        if wb_auto:
            patch["wb"] = {"auto": 1}
        else:
            wb = {k: v for k, v in (("r", wb_r), ("g", wb_g), ("b", wb_b)) if v is not None}
            # добираем недостающие гейны из текущих, чтобы правка одного канала не сбросила прочие
            cur = worker.color.get("wb") or {}
            for k in ("r", "g", "b"):
                patch_k = wb.get(k, cur.get(k))
                if patch_k is not None:
                    wb[k] = patch_k
            patch["wb"] = wb or None
    if gamma is not None: patch["gamma"] = gamma
    if saturation is not None: patch["saturation"] = saturation
    if hue is not None: patch["hue"] = hue
    if contrast is not None: patch["contrast"] = contrast
    if brightness is not None: patch["brightness"] = brightness
    if sharpness is not None: patch["sharpness"] = sharpness
    if clarity is not None: patch["clarity"] = clarity
    if denoise is not None: patch["denoise"] = denoise
    if ccm is not None:
        s = ccm.strip()
        if s:
            try:
                patch["ccm"] = [float(x) for x in s.split(",")][:9]
            except ValueError:
                patch["ccm"] = None
        else:
            patch["ccm"] = None
    if palette is not None:
        patch["palette"] = palette.strip()
    worker.color.update(patch)
    plate_config.save({"camera_color": worker.color})   # persist в конфиг (входит в «Дамп»)
    return {"color": worker.color}


# текущий конфиг запуска камеры (фактические значения с камеры) — для значка «инфо»
@app.get("/api/camera/current_config")
def camera_current_config(serial_number: str):
    return manager.get(serial_number).current_config or {}


# сохранённые настройки автосохранения (имя проекта + интервал/длительность) для префилла
# модалок. Общий для GigE и RTSP — ключ по серийнику. Читает JSON-стор save_settings.
@app.get("/api/save_settings")
def get_save_settings(serial_number: str):
    return save_settings.get(serial_number)


# ---------- RTSP-камера (просмотр / запись / снимки) ----------


def _resolve_rtsp_url(url, ip, username, password, channel, subtype):
    if url:
        if not _is_rtsp_scheme(url):
            log_event("api.rtsp.stream", "Отклонён RTSP-URL с недопустимой схемой", "warn", {"url": url})
            return None
        return url
    if ip:
        return build_rtsp_url(ip, username, password, channel, subtype)
    return None


@app.get("/api/rtsp/attach")
def rtsp_attach(
    serial_number: str,
    url: str = None,
    ip: str = None,
    username: str = "admin",
    password: str = "",
    channel: int = 1,
    subtype: int = 0,
    scale: int = 100,
    fps: float = None,
):
    # ячейка со скрытой картинкой: камеру регистрируем без просмотра, чтобы работали фото, видео, свет и зум.
    # Захват поднимется только если его что-то держит (запись или автостарт вне «Только анализ»)
    worker = manager.get_rtsp(serial_number, _resolve_rtsp_url(url, ip, username, password, channel, subtype))
    if worker is None:
        return {"error": "rtsp_url_required"}
    worker.ensure_capture(scale=scale, target_fps=fps)
    return {"status": "ok", "capture": worker.stream_state()["capture_active"]}


@app.get("/api/rtsp/stream")
def rtsp_stream(
    serial_number: str,
    url: str = None,
    ip: str = None,
    username: str = "admin",
    password: str = "",
    channel: int = 1,
    subtype: int = 0,
    scale: int = 100,
    fps: float = None,
):
    rtsp_url = _resolve_rtsp_url(url, ip, username, password, channel, subtype)
    worker = manager.get_rtsp(serial_number, rtsp_url)
    if worker is None:
        api_log("api.rtsp.stream", "RTSP-камера не зарегистрирована", "warn", {"serial_number": serial_number})
        return {"error": "rtsp_url_required"}

    api_log("api.rtsp.stream", "Запрошен RTSP-видеопоток",
            payload={"serial_number": serial_number, "rtsp_url": worker.rtsp_url, "scale": scale, "fps": fps})
    # MjpegResponse закрывает генератор вместе с соединением — зритель сразу снимается со счёта и камера отпускается
    return MjpegResponse(worker.generate(scale=scale, target_fps=fps))


@app.get("/api/rtsp/snapshot")
def rtsp_snapshot(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        api_log("api.rtsp.snapshot", "RTSP-камера не подключена", "warn", {"serial_number": serial_number})
        return {"error": "rtsp_not_connected"}

    data = worker.snapshot()
    if not data:
        api_log("api.rtsp.snapshot", "Не удалось получить снимок", "warn", {"serial_number": serial_number})
        return {"error": "snapshot_failed"}

    api_log("api.rtsp.snapshot", "Снимок RTSP сохранён", payload={"serial_number": serial_number})
    return Response(content=data, media_type="image/jpeg")


# лёгкий показ: маленький кадр раз в несколько секунд (preview_cache). Не пишет фото и не ждёт камеру
def _preview_grab(url, width):
    got = scan_service.run_grab({"url": url, "width": width})
    return got[0] if got else None


def _preview_motion_shot(serial, width):
    return motion_client.snapshot(_motion_url(), serial, width, timeout=2.0)


previews = preview_cache.Previews(
    _rtsp_workers_snapshot, rtsp_store.load, lambda: motion_client.state(_motion_url(), timeout=1.5),
    _preview_motion_shot, _preview_grab)


@app.get("/api/rtsp/preview")
def rtsp_preview(serial_number: str, w: int = 640):
    jpeg, age, source = previews.get(serial_number, w)
    if jpeg is None:
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return Response(content=jpeg, media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Frame-Age": "%.1f" % age, "X-Frame-Source": source})


# настройки мультипросмотра одним файлом: сохранить, посмотреть, загрузить (multi_config)
def _multi_config_deps():
    return multi_file.Deps(motion_get=lambda: motion_client.get_config(_motion_url()),
                             motion_put=lambda cfg: motion_client.put_config(_motion_url(), cfg),
                             analysis_only=manager.set_analysis_only)


@app.get("/api/multi/config_export")
def multi_config_export(passwords: bool = False):
    return multi_file.export(_multi_config_deps(), passwords=passwords)


@app.post("/api/multi/config_import")
def multi_config_import(req: dict = Body(...)):
    result = multi_file.apply(_multi_config_deps(), req.get("config"), req.get("sections") or [])
    api_log("api.multi.config_import", "Загрузка настроек мультипросмотра", "warn" if result.get("errors") else "info", result)
    return result


@app.get("/api/rtsp/close_stream")
def rtsp_close_stream(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.close()
    api_log("api.rtsp.close_stream", "Запрошена мягкая остановка RTSP-потока", payload=data)
    return data


@app.get("/api/rtsp/close_stream_force")
def rtsp_close_stream_force(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.force_close()
    api_log("api.rtsp.close_stream_force", "Запрошена принудительная остановка RTSP-потока", "warn", data)
    return data


@app.get("/api/rtsp/stream_state")
def rtsp_stream_state(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"serial_number": serial_number, "running": False, "closed": True}
    return worker.stream_state()


@app.get("/api/rtsp/metrics")
def rtsp_metrics(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    return {**worker.metrics,
            "photo": worker.save_photo,
            "video": worker.save_video,
            "photo_count": worker.photo_saved_count,
            "video_elapsed": worker.video_elapsed(),
            "zoom_factor": worker.zoom_factor,
            "zoom_pan_x": worker.zoom_pan_x,
            "zoom_pan_y": worker.zoom_pan_y,
            # состояние фонового захвата и здоровья автосохранения (см. camera_core)
            "reconnecting": worker.reconnecting,
            "autostart": worker.autostart,
            "viewers": worker.viewer_count(),
            # качество кадров с запуска приложения: проверено выборок и из них «серая каша»
            "gray_samples": worker.gray_samples,
            "gray_frames": worker.gray_frames,
            **worker.photo_status()}


@app.get("/api/rtsp/on_save_photo")
def rtsp_on_save_photo(serial_number: str, interval: int, project: str = "", photo_format: str = ""):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.on_photo(interval, project, photo_format or None)
    worker.ensure_capture()          # плитка скрыта или «Только анализ» — захват поднимаем ради записи
    api_log("api.rtsp.on_save_photo", "Включено автосохранение фото (RTSP)",
            payload={"interval": interval, "project": project,
                     "photo_format": photo_format, "result": data})
    return data


@app.get("/api/rtsp/off_save_photo")
def rtsp_off_save_photo(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.off_photo()
    api_log("api.rtsp.off_save_photo", "Выключено автосохранение фото (RTSP)", payload=data)
    return data


@app.get("/api/rtsp/on_save_video")
def rtsp_on_save_video(serial_number: str, duration: int, project: str = ""):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.on_video(duration, project)
    worker.ensure_capture()
    api_log("api.rtsp.on_save_video", "Включена запись видео (RTSP)",
            payload={"duration": duration, "project": project, "result": data})
    return data


@app.get("/api/rtsp/off_save_video")
def rtsp_off_save_video(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.off_video()
    api_log("api.rtsp.off_save_video", "Выключена запись видео (RTSP)", payload=data)
    return data


@app.get("/api/rtsp/status_video_photo")
def rtsp_status_video_photo(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"video": 0, "photo": False}
    return {"video": worker.save_video,
            "photo": worker.save_photo,
            "photo_count": worker.photo_saved_count,
            "video_elapsed": worker.video_elapsed(),
            "reconnecting": worker.reconnecting,
            "autostart": worker.autostart,
            # «включено, но не пишется» + причина (см. BaseCameraWorker.photo_status)
            **worker.photo_status()}


@app.get("/api/rtsp/capabilities")
def rtsp_capabilities(serial_number: str, refresh: int = 0):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.get_capabilities(refresh=bool(refresh))
    api_log("api.rtsp.capabilities", "Опрос возможностей RTSP-камеры",
            payload={"serial_number": serial_number, "result": data})
    return data


@app.get("/api/rtsp/light")
def rtsp_light(serial_number: str, on: int, level: int = 100):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.set_light(bool(on), level)
    api_log("api.rtsp.light", "Управление белым прожектором (RTSP)",
            payload={"serial_number": serial_number, "on": bool(on), "level": level, "result": data})
    return data


@app.get("/api/rtsp/light_state")
def rtsp_light_state(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    return worker.get_light()


@app.get("/api/rtsp/zoom")
def rtsp_zoom(serial_number: str, factor: float | None = None,
              px: float | None = None, py: float | None = None):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.set_zoom(factor, px, py)
    api_log("api.rtsp.zoom", "Цифровой зум RTSP",
            payload={"serial_number": serial_number, "factor": factor,
                     "px": px, "py": py, "result": data})
    return data


@app.get("/api/rtsp/optical_zoom")
def rtsp_optical_zoom(serial_number: str, direction: str, speed: int = 1):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.optical_zoom(direction, speed)
    api_log("api.rtsp.optical_zoom", "Оптический зум RTSP",
            payload={"serial_number": serial_number, "direction": direction, "speed": speed, "result": data})
    return data


@app.get("/api/rtsp/lens_status")
def rtsp_lens_status(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    return worker.lens_status()


@app.get("/api/rtsp/focus")
def rtsp_focus(serial_number: str, direction: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.focus(direction)
    api_log("api.rtsp.focus", "Ручной фокус RTSP",
            payload={"serial_number": serial_number, "direction": direction, "result": data})
    return data


@app.get("/api/rtsp/focus_abs")
def rtsp_focus_abs(serial_number: str, value: float):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.set_focus_abs(value)
    api_log("api.rtsp.focus_abs", "Абсолютный фокус RTSP",
            payload={"serial_number": serial_number, "value": value, "result": data})
    return data


@app.get("/api/rtsp/autofocus")
def rtsp_autofocus(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.auto_focus()
    api_log("api.rtsp.autofocus", "Автофокус RTSP",
            payload={"serial_number": serial_number, "result": data})
    return data


# ---------- настройки изображения RTSP (экспозиция / баланс белого / день-ночь) ----------
@app.get("/api/rtsp/image")
def rtsp_image(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.get_image_settings()
    api_log("api.rtsp.image", "Опрос настроек изображения RTSP",
            payload={"serial_number": serial_number,
                     "reachable": data.get("reachable"), "error": data.get("error")})
    return data


@app.get("/api/rtsp/exposure")
def rtsp_exposure(serial_number: str, compensation: int | None = None,
                  gain_min: int | None = None, gain_max: int | None = None):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.set_exposure(compensation, gain_min, gain_max)
    api_log("api.rtsp.exposure", "Настройка экспозиции RTSP",
            payload={"serial_number": serial_number, "compensation": compensation,
                     "gain_min": gain_min, "gain_max": gain_max, "result": data})
    return data


@app.get("/api/rtsp/white_balance")
def rtsp_white_balance(serial_number: str, mode: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.set_white_balance(mode)
    api_log("api.rtsp.white_balance", "Настройка баланса белого RTSP",
            payload={"serial_number": serial_number, "mode": mode, "result": data})
    return data


@app.get("/api/rtsp/day_night")
def rtsp_day_night(serial_number: str, mode: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.set_day_night(mode)
    api_log("api.rtsp.day_night", "Настройка день/ночь RTSP",
            payload={"serial_number": serial_number, "mode": mode, "result": data})
    return data


# ---------- сеть RTSP-камеры (смена IP-адреса) ----------
def _update_rtsp_store_url(old_url, new_url, new_ip):
    """Перенести сохранённую запись камеры на новый url/ip после смены IP.

    Только если запись со старым url уже есть в базе — новую не создаём (иначе
    засоряли бы базу камерами, которые пользователь не сохранял).
    """
    if not old_url or old_url == new_url:
        return
    entry = next((i for i in rtsp_store.load() if i.get("url") == old_url), None)
    if entry is None:
        return
    rtsp_store.remove(old_url)
    rtsp_store.save({
        "url": new_url,
        "label": entry.get("label", ""),
        "ip": new_ip,
        "scale": entry.get("scale", 100),
        "fps": entry.get("fps", 0),
        # serial (ключ воркера и настроек автосохранения) и autostart переносим со старой записи:
        # иначе после смены IP камера теряет проект/серийник, а галочка автоподключения сбрасывается
        "serial": entry.get("serial", ""),
        "autostart": entry.get("autostart", False),
    })


@app.get("/api/rtsp/network")
def rtsp_network(serial_number: str):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}
    data = worker.get_network()
    api_log("api.rtsp.network", "Опрос сетевых настроек RTSP",
            payload={"serial_number": serial_number,
                     "reachable": data.get("reachable"), "ip": data.get("ip"),
                     "error": data.get("error")})
    return data


@app.get("/api/rtsp/set_network")
def rtsp_set_network(serial_number: str, ip: str = "", mask: str = "",
                     gateway: str = "", dhcp: int = 0):
    worker = manager.get_rtsp(serial_number)
    if worker is None:
        return {"error": "rtsp_not_connected"}

    old_url = worker.rtsp_url
    dhcp_on = bool(dhcp)
    api_log("api.rtsp.set_network", "Запрошена смена сетевых настроек RTSP", "warn",
            payload={"serial_number": serial_number, "ip": ip, "mask": mask,
                     "gateway": gateway, "dhcp": dhcp_on})

    result = worker.set_network(ip=ip, mask=mask, gateway=gateway, dhcp=dhcp_on)
    if not result.get("ok"):
        api_log("api.rtsp.set_network", "Смена сетевых настроек не удалась", "error",
                payload={"serial_number": serial_number, "result": result})
        return result

    # DHCP: новый IP заранее неизвестен (его выдаст сервер) — базу и воркер не трогаем
    if dhcp_on:
        result["dhcp"] = True
        api_log("api.rtsp.set_network", "Включён DHCP — новый IP выдаст сервер", "success",
                payload={"serial_number": serial_number})
        return result

    # статический адрес применён: новый url, обновление базы, сброс старого воркера
    new_ip = ip.strip()
    new_url = replace_host_in_url(old_url, new_ip)
    _update_rtsp_store_url(old_url, new_url, new_ip)
    manager.drop_rtsp(serial_number)

    result["new_ip"] = new_ip
    result["new_url"] = new_url
    api_log("api.rtsp.set_network", "Сетевые настройки применены, база обновлена", "success",
            payload={"serial_number": serial_number, "new_ip": new_ip, "new_url": new_url})
    return result
