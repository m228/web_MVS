"""Режимы «Опер» / «КИП»: вход, пауза после неверных вводов (+ сообщение в мониторинг), таймаут по действиям, настройки,
список разрешённого и middleware (off / log / enforce). Пароль в тестах свой: настоящий хэш в репозитории, слова нет нигде."""
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

import auth as A

TEST_PASSWORD = "test-pass"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def test_hash(monkeypatch):
    monkeypatch.setattr(A, "PASSWORD_SHA256", A._hash(TEST_PASSWORD))


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def reports():
    return []


def alerts(reports):
    """Только то, что уходит в Telegram (подбор пароля)."""
    return [r for r in reports if r[0] == "alert"]


@pytest.fixture
def au(tmp_path, clock, reports):
    return A.Auth(settings_path=tmp_path / "auth_settings.json", clock=clock,
                  report_fn=lambda *a: reports.append(a), log_fn=lambda *a: None)


# ---------- вход, пауза, сообщение ----------

def test_login_ok_and_wrong(au):
    assert au.role("t1") == "oper"
    assert au.login("t1", "bad", "10.0.0.1") == (False, "wrong", 0)
    assert au.role("t1") == "oper"
    assert au.login("t1", TEST_PASSWORD, "10.0.0.1") == (True, None, 0)
    assert au.role("t1") == "kip"
    assert au.role("t2") == "oper"          # другой браузер остаётся оператором


def test_pause_and_alert_after_five_fails(au, clock, reports):
    for _ in range(4):
        assert au.login("t", "x", "10.0.0.7")[:2] == (False, "wrong")
    assert alerts(reports) == []
    ok, err, left = au.login("t", "x", "10.0.0.7")        # пятый
    assert (ok, err, left) == (False, "locked", 60)
    assert len(alerts(reports)) == 1
    kind, level, text, data = alerts(reports)[0]
    assert kind == "alert" and level == "high" and "10.0.0.7" in text and data["fails"] == 5
    # в паузу даже верный пароль не принимается, и новых сообщений нет
    assert au.login("t", TEST_PASSWORD, "10.0.0.7")[:2] == (False, "locked")
    assert len(alerts(reports)) == 1
    # чужой адрес не заблокирован
    assert au.login("t2", TEST_PASSWORD, "10.0.0.8")[0] is True
    clock.t += 61
    assert au.login("t", TEST_PASSWORD, "10.0.0.7")[0] is True


def test_second_alert_after_next_five(au, clock, reports):
    for _ in range(5):
        au.login("t", "x", "ip")
    clock.t += 61
    for _ in range(5):
        au.login("t", "x", "ip")
    assert len(alerts(reports)) == 2


def test_success_resets_fail_counter(au, reports):
    for _ in range(4):
        au.login("t", "x", "ip")
    au.login("t", TEST_PASSWORD, "ip")
    for _ in range(4):
        au.login("t", "x", "ip")
    assert alerts(reports) == []


def test_login_logout_timeout_go_to_monitor_as_medium(au, clock, reports):
    """Вход, выход и автовыход КИП идут на сервер мониторинга событием auth/medium: панель и журнал, без Telegram."""
    au.login("t", TEST_PASSWORD, "10.0.0.5")
    au.logout("t")
    au.logout("t")                                  # повторный выход события не даёт
    au.login("t2", TEST_PASSWORD, "10.0.0.6")
    clock.t += 6 * 60
    au.role("t2")                                   # автовыход
    au.role("t2")                                   # повторный опрос события не даёт
    ev = [(r[0], r[1], r[2]) for r in reports]
    assert [e[0] for e in ev] == ["auth"] * 4 and {e[1] for e in ev} == {"medium"}
    assert "Вход КИП с 10.0.0.5" in ev[0][2] and ev[1][2] == "Выход КИП"
    assert "Вход КИП с 10.0.0.6" in ev[2][2] and "Автовыход КИП" in ev[3][2]
    assert alerts(reports) == []                    # уровня и вида для Telegram здесь нет


def test_denied_journal_survives_restart(tmp_path, clock):
    path = tmp_path / "s.json"
    a = A.Auth(settings_path=path, clock=clock, log_fn=lambda *x: None)
    a.note_denied("GET", "/api/micro/move")
    a.note_denied("GET", "/api/micro/move")
    a.note_denied("PUT", "/api/cv/changes/17")
    b = A.Auth(settings_path=path, clock=clock, log_fn=lambda *x: None)
    calls = {d["call"]: d["count"] for d in b.denied()}
    assert calls["PUT /api/cv/changes/{n}"] == 1 and calls["GET /api/micro/move"] >= 1     # счётчики пишутся не чаще раза в 30 с


def test_denied_journal_capped(tmp_path, clock):
    a = A.Auth(settings_path=tmp_path / "s.json", clock=clock, log_fn=lambda *x: None)
    for i in range(A._DENIED_MAX + 50):
        a.note_denied("GET", "/api/x%d" % i)
    assert len(a.denied()) == A._DENIED_MAX


def test_broken_denied_file_is_ignored(tmp_path, clock):
    (tmp_path / "auth_denied.json").write_text("мусор", encoding="utf-8")
    assert A.Auth(settings_path=tmp_path / "s.json", clock=clock, log_fn=lambda *x: None).denied() == []


def test_report_failure_does_not_break_login(tmp_path, clock):
    def boom(*a):
        raise RuntimeError("нет мониторинга")
    a = A.Auth(settings_path=tmp_path / "s.json", clock=clock, report_fn=boom, log_fn=lambda *x: None)
    for _ in range(5):
        res = a.login("t", "x", "ip")
    assert res[:2] == (False, "locked")


# ---------- таймаут ----------

def test_timeout_only_by_activity(au, clock):
    au.login("t", TEST_PASSWORD, "ip")
    clock.t += 4 * 60
    assert au.role("t") == "kip" and au.left_s("t") == 60
    assert au.touch("t") is True                 # клик продлил
    clock.t += 4 * 60
    assert au.role("t") == "kip"
    clock.t += 2 * 60
    assert au.role("t") == "oper"                # 6 минут без действий
    assert au.touch("t") is False


def test_status_polling_does_not_extend(au, clock):
    au.login("t", TEST_PASSWORD, "ip")
    for _ in range(10):
        clock.t += 40
        au.role("t")
        au.left_s("t")                           # то, что делает /api/auth/status
    assert au.role("t") == "oper"


def test_never_logout_flag(au, clock):
    au.login("t", TEST_PASSWORD, "ip")
    au.save_settings({"never": True})
    clock.t += 10 * 3600
    assert au.role("t") == "kip" and au.left_s("t") is None


def test_new_instance_is_oper_after_restart(tmp_path, clock):
    a = A.Auth(settings_path=tmp_path / "s.json", clock=clock, log_fn=lambda *x: None)
    a.login("t", TEST_PASSWORD, "ip")
    b = A.Auth(settings_path=tmp_path / "s.json", clock=clock, log_fn=lambda *x: None)
    assert b.role("t") == "oper"


# ---------- настройки ----------

def test_settings_clamped_and_persisted(tmp_path, clock):
    path = tmp_path / "s.json"
    a = A.Auth(settings_path=path, clock=clock, log_fn=lambda *x: None)
    assert a.settings() == A.DEFAULTS and a.mode() == "log"
    cfg = a.save_settings({"timeout_min": 9999, "max_fails": 1, "lock_s": "30", "mode": "enforce", "never": 1})
    assert cfg == {"timeout_min": 720, "never": True, "max_fails": 3, "lock_s": 30, "mode": "enforce"}
    assert A.Auth(settings_path=path, clock=clock, log_fn=lambda *x: None).settings() == cfg
    assert a.save_settings({"mode": "хак"})["mode"] == "log"            # неизвестный режим → по умолчанию
    assert a.save_settings({"timeout_min": "abc"})["timeout_min"] == 5


def test_broken_settings_file_falls_back(tmp_path, clock):
    path = tmp_path / "s.json"
    path.write_text("{не json", encoding="utf-8")
    assert A.Auth(settings_path=path, clock=clock, log_fn=lambda *x: None).settings() == A.DEFAULTS


# ---------- список разрешённого ----------

@pytest.mark.parametrize("method,path,query,ok", [
    ("GET", "/", "", True),
    ("GET", "/multi", "", True),
    ("GET", "/static/js/x.js", "", True),
    ("GET", "/нет-такой-страницы", "", True),               # пусть отвечает обычным 404
    ("GET", "/camera", "", False), ("GET", "/rtsp", "", False), ("GET", "/network", "", False), ("GET", "/scan", "", False),
    ("GET", "/api/cv/trend", "", True),
    ("GET", "/api/cv/trend", "boil=3", True),
    ("GET", "/api/auth/status", "", True), ("POST", "/api/auth/login", "", True),
    ("POST", "/api/cv/settings", "", False),
    ("GET", "/api/micro/move", "axis=1", False),            # GET, который двигает мотор
    ("GET", "/api/micro/estop", "", False),
    ("GET", "/api/micro/confirm_auto", "", True), ("GET", "/api/micro/decline_auto", "", True),     # подтвердить / отклонить переход в Автомат
    ("GET", "/api/micro/confirm_auto", "x=1", False), ("GET", "/api/micro/take_sample", "", False), ("GET", "/api/micro/manual", "", False),
    ("GET", "/api/micro/settings", "", True),
    ("GET", "/api/micro/settings", "dwell_sec=5", False),   # GET с параметрами МЕНЯЕТ настройки
    ("GET", "/api/force_ip", "", False), ("GET", "/api/update/apply", "", False), ("GET", "/api/change_ip", "", False),
    ("POST", "/api/motion/autocal/apply", "", False),
    ("PUT", "/api/ui/layout", "", True), ("DELETE", "/api/ui/layout", "", False),      # раскладка главной — удобство оператора
    ("GET", "/api/multi/layout", "layout=4&tiles=[]", True), ("GET", "/api/multi/autostart", "on=1", True),
    ("GET", "/api/multi/config", "", True), ("GET", "/api/multi/config", "x=1", False),
    ("GET", "/api/multi/config_export", "", False), ("POST", "/api/multi/config_import", "", False),
    ("GET", "/api/camera/stream", "serial_number=1", True),
    ("GET", "/api/camera/stream", "serial_number=1&width=640&fps=5&exposure_time=1000&_=abc", True),
    ("GET", "/api/camera/stream", "serial_number=1&save=0", True),
    ("GET", "/api/camera/stream", "serial_number=1&save=1", False),                    # «сохранить параметры камеры» только КИП
    ("GET", "/api/camera/stream", "save=1&serial_number=1", False), ("GET", "/api/camera/stream", "save=true", False),
    ("GET", "/api/camera/stream_state", "serial_number=1", True), ("GET", "/api/camera/metrics", "serial_number=1", True),
    ("GET", "/api/camera/status_video_photo", "serial_number=1", True),
    ("GET", "/api/camera/close_stream_force", "serial_number=1", True),
    ("GET", "/api/camera/color", "serial_number=1", False), ("GET", "/api/camera/on_save_photo", "", False),
    ("GET", "/api/cv/export_frame", "", False),
    ("GET", "/api/update/auto_cancel", "", False),
    ("GET", "/api/rtsp/saved", "", True), ("GET", "/api/rtsp/close_stream", "", True),
    ("GET", "/api/trainer/status", "", True), ("POST", "/api/trainer/anything", "", True),
    ("PUT", "/api/trainer/motion/config", "", True), ("PUT", "/api/trainer/other", "", False),
    ("GET", "/api/rtsp/zoom", "", False),
    ("GET", "/api/rtsp/stream", "serial=1", True),
    ("POST", "/api/cv/trend", "", False),                   # метод не тот
    ("GET", "/api/cams/detailed", "", True), ("GET", "/api/count_cams", "", True),     # что просят главная и мультипросмотр при загрузке
    ("GET", "/api/motion/config", "", True), ("PUT", "/api/motion/config", "", False),     # КЗ в мультипросмотре читает конфиг; писать нельзя
    ("GET", "/api/rtsp/display_stream", "", True), ("PUT", "/api/rtsp/display_stream", "", False),
])
def test_oper_allowed(method, path, query, ok):
    assert A.oper_allowed(method, path, query) is ok


# ---------- рамки зон КЗ в мультипросмотре: оператору только чтение ----------

APP_PY = Path(__file__).resolve().parent.parent / "app.py"
_ROUTE = re.compile(r'@app\.(get|post|put|delete|patch)\("(/api/motion/[^"]*)"')


def test_oper_cannot_write_motion_zones():
    """Любая ручка /api/motion/ с записью (POST/PUT/DELETE/PATCH) для Опер закрыта; чтение конфига зон открыто."""
    routes = _ROUTE.findall(APP_PY.read_text(encoding="utf-8"))
    writes = [(m.upper(), p) for m, p in routes if m != "get"]
    assert ("PUT", "/api/motion/config") in writes and ("POST", "/api/motion/vision") in writes
    for method, path in writes:
        assert A.oper_allowed(method, path, "") is False, (method, path)
    assert A.oper_allowed("GET", "/api/motion/config", "") is True
    assert A.oper_allowed("GET", "/api/motion/state", "") is True


def test_enforce_oper_motion_zones_403_kip_ok(au):
    """В enforce оператор получает 403 на запись зон и разметку; КИП проходит."""
    au.save_settings({"mode": "enforce"})
    app = make_app(au)

    @app.put("/api/motion/config")
    def put_cfg():
        return {"ok": 1}

    @app.post("/api/motion/vision")
    def vision():
        return {"ok": 1}

    @app.get("/api/motion/config")
    def get_cfg():
        return {"cameras": []}

    c = TestClient(app)
    c.get("/")
    assert c.get("/api/motion/config").status_code == 200
    for r in (c.put("/api/motion/config", json={}), c.post("/api/motion/vision", json={})):
        assert r.status_code == 403 and r.headers["x-need-role"] == "kip"
    au.login(tok_of(c), TEST_PASSWORD, "ip")
    assert c.put("/api/motion/config", json={}).status_code == 200
    assert c.post("/api/motion/vision", json={}).status_code == 200


# ---------- /multi: клиент знает роль и не даёт править зоны ----------

MULTI_JS = Path(__file__).resolve().parent.parent / "page" / "static" / "js" / "multi"
MULTI_HTML = Path(__file__).resolve().parent.parent / "page" / "multi.html"


def test_multi_client_guards_zone_editing_for_oper():
    """Страж роли стоит на всех входах правки: перетаскивание на кадре, коммит, правка, разметка, включение КЗ."""
    motion = (MULTI_JS / "10-motion.js").read_text(encoding="utf-8")
    dock = (MULTI_JS / "11-motion-dock.js").read_text(encoding="utf-8") + (MULTI_JS / "28-mark.js").read_text(encoding="utf-8")      # окно разметки вынесено в 28-mark.js
    assert "dataset.role !== 'kip'" in motion
    assert "!window.TRAINER &&" in motion                    # в тренажёре учебная разметка не блокируется ролью
    assert motion.count("mvReadOnly()") >= 5                # радиус вала, кружок: мышь, перенос, переименование
    for sig in ("function mdCommit() {", "function mdEdit(mutate, rerender) {", "function openMarkModal(kind, opts) {",
                "async function mdSetEnabled(serial, want, onFail) {"):
        i = dock.index(sig)
        assert "mvReadOnly()" in dock[i:i + 400], sig
    assert "addEventListener('mvs-role'" in dock            # смена режима без перезагрузки
    html = MULTI_HTML.read_text(encoding="utf-8")
    for tag in ('id="mdMark"', 'id="mdRec"', 'id="mdLead"', 'data-md-tab="plc"', 'data-md-tab="config"'):
        i = html.index(tag)
        assert "data-kip" in html[html.rfind("<", 0, i):i], tag


# ---------- middleware на мини-приложении ----------

def make_app(au):
    app = FastAPI()
    app.add_middleware(A.AuthMiddleware, auth_obj=au)

    @app.get("/")
    def home():
        return HTMLResponse("<html><body>home</body></html>")

    @app.get("/network")
    def network():
        return HTMLResponse("network page")

    @app.get("/api/micro/move")
    def move():
        return {"moved": True}

    @app.get("/api/cv/trend")
    def trend():
        return {"trend": 1}

    return app


def tok_of(client):
    return client.cookies.get(A.COOKIE)


def test_off_mode_passes_everything(au):
    au.save_settings({"mode": "off"})
    c = TestClient(make_app(au))
    c.get("/")
    assert c.get("/api/micro/move").status_code == 200
    assert c.get("/network").status_code == 200
    assert au.denied() == []


def test_log_mode_passes_but_records(au):
    c = TestClient(make_app(au))
    assert c.get("/").status_code == 200 and tok_of(c)
    assert c.get("/api/micro/move").status_code == 200
    assert c.get("/api/cv/trend").status_code == 200
    calls = {d["call"]: d["count"] for d in au.denied()}
    assert calls == {"GET /api/micro/move": 1}


def test_enforce_oper_blocked_kip_allowed(au):
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au))
    assert c.get("/").status_code == 200
    assert c.get("/api/cv/trend").status_code == 200
    r = c.get("/api/micro/move")
    assert r.status_code == 403 and r.headers["x-need-role"] == "kip" and "КИП" in r.json()["detail"]
    # закрытая страница по прямой ссылке: заглушка
    r = c.get("/network")
    assert r.status_code == 403 and "Нужен КИП" in r.text
    # вход КИП → всё проходит
    au.login(tok_of(c), TEST_PASSWORD, "ip")
    assert c.get("/api/micro/move").status_code == 200
    assert c.get("/network").status_code == 200


def test_enforce_first_visit_to_closed_page_is_stub(au):
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au))
    r = c.get("/network")                          # cookie ещё нет
    assert r.status_code == 403 and "Нужен КИП" in r.text
    assert tok_of(c)                               # cookie выдана: на заглушке можно войти


LOCAL = ("127.0.0.1", 50000)


def test_enforce_service_on_localhost_without_cookie_not_restricted(au):
    """Служба: петля и без заголовков браузера (crash_guard, update.ps1, UpdateDiag, самопроверка)."""
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au), client=LOCAL)
    assert c.get("/api/micro/move").status_code == 200
    assert tok_of(c) is None
    c6 = TestClient(make_app(au), client=("::1", 50000))
    assert c6.get("/api/micro/move").status_code == 200
    assert au.denied() == []


def test_enforce_other_host_without_cookie_is_operator(au):
    """Дыра закрыта: curl / чужой ПК без cookie больше не «служба»."""
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au), client=("192.168.1.50", 50000))
    r = c.get("/api/micro/move")
    assert r.status_code == 403 and r.headers["x-need-role"] == "kip"
    assert c.get("/api/cv/trend").status_code == 200           # разрешённое проходит
    assert {d["call"] for d in au.denied()} == {"GET /api/micro/move"}


@pytest.mark.parametrize("headers", [
    {"Origin": "http://x"}, {"Referer": "http://x/"}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Mode": "cors"},
])
def test_enforce_localhost_with_browser_headers_is_operator(au, headers):
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au), client=LOCAL)
    assert c.get("/api/micro/move", headers=headers).status_code == 403


def test_enforce_forwarded_for_does_not_make_service(au):
    """Адрес берём из сокета: X-Forwarded-For: 127.0.0.1 с чужого адреса службой не делает."""
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au), client=("10.0.0.7", 50000))
    assert c.get("/api/micro/move", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403


def test_log_mode_other_host_records_but_passes(au):
    c = TestClient(make_app(au), client=("192.168.1.50", 50000))
    assert c.get("/api/micro/move").status_code == 200
    assert {d["call"] for d in au.denied()} == {"GET /api/micro/move"}


def test_service_probe_paths_are_allowed_or_service(au):
    """/api/alive, /api/version, /api/debug/info: и как оператору (разрешено), и как службе с localhost; неизвестный адрес службе — 404."""
    for p in ("/api/alive", "/api/version", "/api/debug/info"):
        assert A.oper_allowed("GET", p, "") is True, p
    au.save_settings({"mode": "enforce"})
    app = make_app(au)

    @app.get("/api/version")
    def ver():
        return {"app": "x"}

    c = TestClient(app, client=LOCAL)
    assert c.get("/api/version").status_code == 200
    assert c.get("/api/selfcheck/nope").status_code == 404      # самопроверка ждёт именно 404


def test_kip_expires_back_to_blocked(au, clock):
    au.save_settings({"mode": "enforce"})
    c = TestClient(make_app(au))
    c.get("/")
    au.login(tok_of(c), TEST_PASSWORD, "ip")
    assert c.get("/api/micro/move").status_code == 200
    clock.t += 6 * 60
    assert c.get("/api/micro/move").status_code == 403


def test_restart_does_not_leave_old_cookie_unrestricted(tmp_path, clock):
    """После перезапуска в браузере cookie старая, на сервере сессии нет: это оператор, а не «служба»."""
    a = A.Auth(settings_path=tmp_path / "s.json", clock=clock, log_fn=lambda *x: None)
    a.save_settings({"mode": "enforce"})
    c = TestClient(make_app(a))
    c.cookies.set(A.COOKIE, "token-from-before-restart")
    assert c.get("/api/micro/move").status_code == 403


def test_page_gets_role_in_html():
    """_page выдаёт роль в <html> и подключает auth.js; неизвестная роль → скрыто."""
    pytest.importorskip("harvesters", reason="app.py тянет драйвер камер; на ПК без него страница не импортируется")
    import app as web
    html = web._page("index.html").body.decode("utf-8")
    assert '<html data-role="oper"' in html and "/static/js/auth.js" in html and "[data-kip]" in html


def test_micro_auto_confirm_asks_before_request():
    """Оператору разрешён confirm_auto, поэтому интерфейс обязан спросить подтверждение до запроса."""
    src = (MULTI_JS.parent / "microscope" / "01-core.js").read_text(encoding="utf-8")
    i = src.index("const answer = async (yes) =>")
    assert "Вы точно готовы сменить режим на микроскопе?" in src[i:i + 400]
    assert src.index("window.confirm", i) < src.index('api("/api/micro/" + (yes', i)
