"""Веб-слой (app) через ASGI без сети и без lifespan: ключевые GET-эндпоинты отвечают,
несуществующий путь даёт 404, схема RTSP-URL валидируется (SSRF-guard)."""
import asyncio

import pytest


async def _asgi_get(app, path, query=""):
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
             "headers": [(b"host", b"test")], "client": ("127.0.0.1", 1), "server": ("test", 80), "root_path": ""}
    out = {"status": None, "body": bytearray()}
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            await asyncio.sleep(3600)
        sent["done"] = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await asyncio.wait_for(app(scope, receive, send), timeout=30)
    return out["status"], bytes(out["body"])


def get(path, query=""):
    import app as web
    return asyncio.run(_asgi_get(web.app, path, query))


@pytest.mark.parametrize("path", [
    "/api/version", "/api/debug/logs", "/api/micro/enabled",
    "/api/cv/settings", "/api/rtsp/saved", "/api/autostart/status",
    "/api/cv/boils", "/api/cv/trend",
])
def test_endpoints_200_with_json_body(data_dir, path):
    # в проекте ошибки отдаются со статусом 200 и {"error":...}, поэтому проверяем и тело:
    # валидный JSON и без ключа error
    import json
    status, body = get(path)
    assert status == 200, "%s → HTTP %s" % (path, status)
    data = json.loads(body)
    assert "error" not in data, "%s вернул ошибку: %r" % (path, data)


def test_pages_render(data_dir):
    for p in ("/", "/camera", "/rtsp", "/multi"):
        status, body = get(p)
        assert status == 200 and b"<" in body


def test_unknown_route_404(data_dir):
    status, _ = get("/api/nope/not-here")
    assert status == 404


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://169.254.169.254/latest"])
def test_rtsp_save_rejects_non_rtsp_scheme(data_dir, url):
    # SSRF-guard: file:// / http:// в базу не попадают (иначе cv2.VideoCapture открыл бы их)
    import json
    import urllib.parse
    status, body = get("/api/rtsp/save", "url=" + urllib.parse.quote(url))
    assert status == 200
    assert json.loads(body).get("error") == "invalid_rtsp_scheme"


def test_rtsp_save_accepts_rtsp_scheme(data_dir):
    # позитивный контроль: валидный rtsp:// проходит (иначе guard, режущий всё, был бы «зелёным»)
    import json
    import urllib.parse
    status, body = get("/api/rtsp/save", "url=" + urllib.parse.quote("rtsp://127.0.0.1:554/live"))
    assert status == 200
    data = json.loads(body)
    assert "error" not in data and any(i["url"] == "rtsp://127.0.0.1:554/live" for i in data.get("items", []))


def test_rtsp_save_with_old_url_moves_camera(data_dir):
    # так /multi сохраняет правку адреса: один запрос с old_url, serial и автостарт остаются за камерой
    import json
    import urllib.parse
    old, new = "rtsp://127.0.0.1:554/a", "rtsp://127.0.0.1:554/b"
    get("/api/rtsp/save", urllib.parse.urlencode({"url": old, "serial": "rtsp_3", "autostart": 1}))
    status, body = get("/api/rtsp/save", urllib.parse.urlencode({"url": new, "serial": "rtsp_3", "old_url": old}))
    assert status == 200
    items = json.loads(body)["items"]
    assert [(i["url"], i["serial"], i["autostart"]) for i in items] == [(new, "rtsp_3", True)]


def test_version_payload(data_dir):
    import json
    status, body = get("/api/version")
    assert status == 200 and "app" in json.loads(body)


def test_multi_autostart_excludes_cycle_autostart(data_dir):
    # при запуске открывается что-то одно: включение одного автостарта гасит другой
    import plate_config
    get("/api/micro/cycle_autostart", "on=1")
    assert plate_config.load()["cycle_autostart"] is True
    get("/api/multi/autostart", "on=1")
    cfg = plate_config.load()
    assert cfg["multi_autostart"] is True and cfg["cycle_autostart"] is False
    get("/api/micro/cycle_autostart", "on=1")
    cfg = plate_config.load()
    assert cfg["cycle_autostart"] is True and cfg["multi_autostart"] is False
    get("/api/multi/autostart", "on=0")
    assert plate_config.load()["cycle_autostart"] is True, "выключение мульти не трогает микроскоп"


def test_multi_layout_roundtrip_and_validation(data_dir):
    import json
    import urllib.parse
    q = "layout=4&tiles=" + urllib.parse.quote(json.dumps(["rtsp_1", None, "A1", ""]))
    assert json.loads(get("/api/multi/layout", q)[1])["status"] == "ok"
    saved = json.loads(get("/api/multi/config")[1])
    assert saved["layout"] == {"layout": 4, "tiles": ["rtsp_1", None, "A1", None]}
    assert saved["autostart"] is False
    assert "error" in json.loads(get("/api/multi/layout", "layout=2&tiles=oops")[1])
    assert "error" in json.loads(get("/api/multi/layout", "layout=0&tiles=[]")[1])


def test_multi_config_export_and_preview_routes(data_dir):
    import json
    status, body = get("/api/multi/config_export")
    data = json.loads(body)
    assert status == 200 and data["kind"] == "maxvision-multi" and {"layout", "show", "cameras", "save"} <= set(data["sections"])
    assert get("/api/rtsp/preview", "serial_number=nope")[0] == 204


def test_alive_and_crash_report_endpoints(data_dir, monkeypatch):
    # /api/alive опрашивают сторож и каждая страница; отчёт отдаётся только по id из списка вылетов
    import io
    import json
    import zipfile

    import app as web
    import crash_report
    monkeypatch.setattr(web, "DATA_DIR", data_dir)
    status, body = get("/api/alive")
    first = json.loads(body)
    assert first["app"] == web.BOOT_VERSION
    assert status == 200 and first["boot"] == web.BOOT_ID and first["crash"] is None
    item = crash_report.record(data_dir, "exit", 0xC0000005, 5, events_fn=lambda: "")
    assert json.loads(get("/api/alive", "page=1")[1])["crash"]["id"] == item["id"]
    status, body = get("/api/crash/download", "id=" + item["id"])
    assert status == 200 and "info.txt" in zipfile.ZipFile(io.BytesIO(body)).namelist()
    assert get("/api/crash/download", "id=../state")[0] == 404
    get("/api/crash/seen")
    assert json.loads(get("/api/alive")[1])["crash"] is None


def test_every_page_gets_crash_watch(data_dir):
    for p in ("/", "/camera", "/rtsp", "/multi", "/network", "/monitor", "/scan", "/trainer", "/trainer/multi", "/trainer/microscope"):
        assert b"/static/js/crash-watch.js?v=" in get(p)[1], p
