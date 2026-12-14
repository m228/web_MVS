"""Scan Camera: ключи действующих камер, попытки входа, кадр отдельным процессом, повторное добавление, пароли.
Сеть — только 127.0.0.x с поддельной RTSP-камерой (tests/fake_rtsp.py), настоящие камеры не трогаются."""
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import logger
import rtsp_store
import scan_service as ss
from fake_rtsp import FakeCamera, closed_port

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "p@ss:w/rd#?%20 x"          # спецсимволы: адрес должен кодироваться так, как его понимает FFmpeg


def test_parse_prefix():
    assert ss.parse_prefix("10.32.2") == "10.32.2"
    assert ss.parse_prefix(" 10.32.2.0 ") == "10.32.2"
    assert ss.parse_prefix("10.32") is None
    assert ss.parse_prefix("10.32.2.x") is None
    assert ss.parse_prefix("300.1.1") is None


@pytest.fixture
def web(data_dir, monkeypatch):
    import app
    job = ss.ScanJob()
    monkeypatch.setattr(ss, "job", job)
    yield app
    job.stop()
    _wait(job)


def _wait(job, timeout=60):
    end = time.time() + timeout
    while job.running:
        assert time.time() < end, "скан не завершился"
        time.sleep(0.05)


def _scan(monkeypatch, cams, user="", password="", first=1, last=1):
    monkeypatch.setattr(ss, "PORTS", tuple(sorted({c.port for c in cams})))
    assert ss.job.start("127.0.0", first, last, user, password, port_timeout=0.3)
    _wait(ss.job)
    return {i["ip"]: i["status"] for i in ss.job.state()["items"]}


def _store():
    return rtsp_store.STORE.read_bytes() if rtsp_store.STORE.is_file() else b""


def _saved(url, label="Печь", serial="rtsp_1", autostart=True, ip="127.0.0.1"):
    return {"url": url, "label": label, "ip": ip, "scale": 50, "fps": 5, "serial": serial, "autostart": autostart}


# ---------- 1. ключи действующих камер ----------

def _page_keys(tmp_path):
    """Прогнать настоящий loadSavedRtsp() страницы /multi по базе -> ({url: serial}, следующий ключ, пересохранённое)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("нет node")
    js = ROOT / "page" / "static" / "js" / "multi"
    script = tmp_path / "keys.js"
    script.write_text("""
const fs = require('fs'), vm = require('vm');
const [core, sources, store] = process.argv.slice(2);
const resaved = [];
const ctx = { window: {}, document: { getElementById: () => null }, console,
  RtspApi: { listSaved: async () => ({ items: JSON.parse(fs.readFileSync(store, 'utf8')) }), saveCam: (e) => resaved.push(e) } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(core, 'utf8') + fs.readFileSync(sources, 'utf8')
  + '\\nrenderDrawer = () => {}; refreshTileSelects = () => {}; this.run = async () => { await loadSavedRtsp();'
  + ' const added = nextRtspSerial(); return { keys: state.cameras.map((c) => [c.connection.url, c.serial]), added }; };', ctx);
ctx.run().then((r) => process.stdout.write(JSON.stringify({ ...r, resaved })));
""", encoding="utf-8")
    out = subprocess.run([node, str(script), str(js / "01-core.js"), str(js / "02-sources.js"), str(rtsp_store.STORE)],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    return dict(res["keys"]), res["added"], res["resaved"]


def test_added_camera_gets_free_serial_and_keeps_others(web, monkeypatch, tmp_path):
    old = "rtsp://admin:a@10.0.0.9:554/x"
    rtsp_store.save(_saved(old, ip="10.0.0.9"))
    with FakeCamera(password=PASSWORD) as cam:
        assert _scan(monkeypatch, [cam], "admin", PASSWORD) == {"127.0.0.1": "frame"}
        res = web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": ""})
    assert res == {"ok": True, "result": "added", "serial": "rtsp_2", "label": "127.0.0.1"}
    # «Печь» пересохранили (сменили fps) — она уезжает в конец списка, новая камера оказывается раньше
    rtsp_store.save(_saved(old, ip="10.0.0.9"))
    assert [i["serial"] for i in rtsp_store.load()] == ["rtsp_2", "rtsp_1"]
    keys, added, resaved = _page_keys(tmp_path)
    assert keys[old] == "rtsp_1" and set(keys.values()) == {"rtsp_1", "rtsp_2"} and not resaved
    assert added == "rtsp_3"


def test_page_never_gives_saved_serial_to_record_without_one(data_dir, tmp_path):
    # запись без serial стоит раньше действующей камеры: раньше она забирала rtsp_1, а «Печь» переписывалась в rtsp_2
    rtsp_store.STORE.write_text(json.dumps([
        {"url": "rtsp://10.0.0.5/new", "label": "новая", "ip": "10.0.0.5", "serial": ""},
        {"url": "rtsp://10.0.0.9/x", "label": "Печь", "ip": "10.0.0.9", "serial": "rtsp_1"}]), encoding="utf-8")
    keys, added, resaved = _page_keys(tmp_path)
    assert keys == {"rtsp://10.0.0.5/new": "rtsp_2", "rtsp://10.0.0.9/x": "rtsp_1"}
    assert added == "rtsp_3" and not resaved


def test_free_serial():
    items = [{"serial": "rtsp_1"}, {"serial": "rtsp_3"}]
    assert rtsp_store.free_serial([]) == "rtsp_1"
    assert rtsp_store.free_serial(items) == "rtsp_2"                       # как nextRtspSerial: первый свободный
    assert rtsp_store.free_serial(items, busy=["rtsp_2"]) == "rtsp_4"      # занят работающим захватом
    # записи без serial и дубль получат на странице rtsp_2 и rtsp_4 — новой камере их не даём
    assert rtsp_store.free_serial([{"serial": ""}, *items, {"serial": "rtsp_1"}]) == "rtsp_5"


def test_add_skips_serial_of_live_worker(web, monkeypatch):
    web.manager.get_rtsp("rtsp_1", "rtsp://10.9.9.9/x")
    try:
        with FakeCamera(auth=None) as cam:
            _scan(monkeypatch, [cam])
            assert web.scan_add({"ip": "127.0.0.1"})["serial"] == "rtsp_2"
    finally:
        web.manager.rtsp_workers.pop("rtsp_1", None)


# ---------- 2. попытки входа ----------

def test_no_login_means_no_auth_at_all(web, monkeypatch):
    with FakeCamera() as cam:
        assert _scan(monkeypatch, [cam], "", "secret") == {"127.0.0.1": "auth"}      # пароль без логина не используется
        assert web.scan_add({"ip": "127.0.0.1"}) == {"error": "need_password"}
        assert web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": ""}) == {"error": "need_password"}
        assert web.scan_add({"ip": "127.0.0.1", "password": "x"}) == {"error": "need_login"}
        assert (cam.failed, cam.accepted, cam.tried) == (0, 0, [])
    assert not _store()


@pytest.mark.parametrize("auth", ["digest", "basic"])
def test_wrong_password_costs_one_attempt(web, monkeypatch, auth):
    with FakeCamera(auth=auth) as cam:
        assert _scan(monkeypatch, [cam], "admin", "bad") == {"127.0.0.1": "denied"}
        assert (cam.failed, cam.tried) == (1, ["admin"])
        # повторное «Сканировать» и «Добавить» с той же парой камере ничего не шлют
        _scan(monkeypatch, [cam], "admin", "bad")
        assert web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": "bad"}) == {"error": "rejected"}
        assert web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": ""}) == {"error": "need_password"}
        assert cam.failed == 1 and not _store()
        # другой пароль, введённый человеком, — ещё ровно одна попытка
        assert web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": "bad2"}) == {"error": "rejected"}
        assert cam.failed == 2 and not _store()
        res = web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": "secret"})
        assert res["result"] == "added" and cam.failed == 2


def test_start_takes_only_what_was_typed(web, monkeypatch):
    seen = {}
    monkeypatch.setattr(ss.job, "start", lambda *a: seen.update(args=a) or True)
    web.scan_start({"prefix": "127.0.0", "passwords": ["12345", "admin"]})
    assert seen["args"] == ("127.0.0", 1, 254, "", "")                       # ни паролей, ни логина «по умолчанию»
    assert web.scan_start({"prefix": "127.0.0", "user": "a\r\nX: 1"}) == {"error": "bad_login"}
    assert web.scan_start({"prefix": "bad"}) == {"error": "bad_range"}


def test_silent_after_password_stops(monkeypatch):
    sent = []

    def fake(ip, port, path, authorization=None, timeout=3.0):
        sent.append(authorization)
        return (0, []) if authorization else (401, ['Digest realm="r", nonce="n"'])

    monkeypatch.setattr(ss, "describe", fake)
    assert ss.check("10.0.0.1", 554, "admin", "x", ss.Rejected())[0] == "silent"
    assert len([a for a in sent if a]) == 1


def test_unsupported_auth_sends_nothing():
    assert ss.auth_header(['Digest realm="r", nonce="n", algorithm=SHA-256'], "DESCRIBE", "u", "a", "b") is None
    assert ss.auth_header(['Digest realm="r", nonce="n", algorithm=SHA-256', 'Digest realm="r", nonce="n", algorithm=MD5'],
                          "DESCRIBE", "u", "a", "b").startswith("Digest ")
    assert ss.auth_header(["Negotiate"], "DESCRIBE", "u", "a", "b") is None


def test_rejected_expires():
    now = [0.0]
    r = ss.Rejected(ttl=10, clock=lambda: now[0])
    r.add("h", 1, "u", "p")
    assert r.has("h", 1, "u", "p") and not r.has("h", 1, "u", "q")
    now[0] = 11
    assert not r.has("h", 1, "u", "p")


@pytest.mark.parametrize("before_auth", [False, True])
def test_other_vendor_path(web, monkeypatch, before_auth):
    with FakeCamera(password=PASSWORD, paths=["/stream1"], path_before_auth=before_auth) as cam:
        assert _scan(monkeypatch, [cam], "admin", PASSWORD) == {"127.0.0.1": "frame"}
        assert cam.failed == 0                                              # ни проверка, ни FFmpeg с паролем не ошиблись
        assert ss.job.frame("127.0.0.1")[:2] == b"\xff\xd8"
        assert web.scan_add({"ip": "127.0.0.1"})["result"] == "added"
        assert rtsp_store.load()[0]["url"].endswith("/stream1")
    rtsp_store.STORE.unlink()
    with FakeCamera(paths=["/stream1"], path_before_auth=before_auth) as cam:
        _scan(monkeypatch, [cam], "admin", "bad")
        assert cam.failed <= 1


def test_open_camera(web, monkeypatch):
    with FakeCamera(auth=None) as cam:
        assert _scan(monkeypatch, [cam], "admin", "secret") == {"127.0.0.1": "frame"}
        assert web.scan_add({"ip": "127.0.0.1", "user": "admin"})["result"] == "added"
        assert rtsp_store.load()[0]["url"] == cam.url(ss.PATHS[0])          # пароль открытой камере не приписываем
        assert cam.tried == []


def test_saved_camera_is_not_probed(web, monkeypatch):
    with FakeCamera() as cam:
        rtsp_store.save(_saved(cam.url(user="admin", password="secret")))
        assert _scan(monkeypatch, [cam], "admin", "wrong") == {"127.0.0.1": "saved"}
        assert (cam.failed, cam.accepted, cam.tried) == (0, 0, [])
        assert web.scan_state()["items"][0]["label"] == "Печь"


# ---------- 3. отдельный процесс ----------

@pytest.fixture
def spawned(monkeypatch):
    procs = []
    real = subprocess.Popen

    class Recorded(real):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            procs.append(self)

    monkeypatch.setattr(ss.subprocess, "Popen", Recorded)
    return procs


def test_hung_grabs_do_not_delay_own_opens(spawned, monkeypatch):
    cv2 = pytest.importorskip("cv2")
    monkeypatch.setenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")     # как в приложении (gentl_env)
    with FakeCamera(auth=None, hang="SETUP") as hung, FakeCamera(auth=None, paths=["/stream1"]) as good:
        stop = threading.Event()
        threads = [threading.Thread(target=ss.grab, args=(hung.url(), stop)) for _ in range(ss.GRAB_PARALLEL)]
        for t in threads:
            t.start()
        try:
            end = time.time() + 15
            while sum(m == "SETUP" for m in hung.setups) < len(threads):      # все открытия висят
                assert time.time() < end
                time.sleep(0.05)
            started = time.time()
            # мгновенный отказ — ответ 404 (закрытый порт не годится: на Windows cv2 ждёт на нём все 30 с и без сканера)
            assert not cv2.VideoCapture(good.url("/nope"), cv2.CAP_FFMPEG).isOpened()
            refused = time.time() - started
            cap = cv2.VideoCapture(good.url(), cv2.CAP_FFMPEG)              # так открывает поток рабочая камера
            ok = cap.read()[0]
            cap.release()
            spent = time.time() - started
            assert all(t.is_alive() for t in threads), "съёмка не висела — замер ничего не доказывает"
        finally:
            stop.set()
            for t in threads:
                t.join(10)
    print("\nрядом с %d висящими съёмками: отказ %.2f с, отказ + рабочая камера с кадром %.2f с" % (len(threads), refused, spent))
    assert ok and spent < 8
    assert len(spawned) == len(threads) and all(p.poll() is not None for p in spawned), "остались процессы"


def _no_connections(cam, timeout=5):
    """Соединения с камерой закрылись — значит, процесс, который их держал, действительно умер
    (из venv python.exe — только запускалка, настоящий интерпретатор идёт её потомком)."""
    end = time.time() + timeout
    while cam.active:
        assert time.time() < end, "осталось соединений: %d" % cam.active
        time.sleep(0.05)
    return True


def test_grab_timeout_kills_process(spawned):
    with FakeCamera(auth=None, hang="SETUP") as hung:
        started = time.time()
        assert ss.run_grab({"url": hung.url()}, timeout=4) is None
        assert time.time() - started < 8 and spawned[0].poll() is not None
        assert hung.setups and _no_connections(hung)


def test_child_ends_itself_if_parent_is_gone():
    with FakeCamera(auth=None, hang="SETUP") as hung:
        proc = subprocess.Popen(ss.grab_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        proc.stdin.write((json.dumps({"url": hung.url(), "limit": 3}) + "\n").encode())
        proc.stdin.close()
        try:
            assert proc.wait(15) == 2
        finally:
            proc.kill()
            proc.stdout.close()


def test_password_not_in_process_arguments(spawned):
    with FakeCamera(password=PASSWORD) as cam:
        assert ss.grab(ss.build_url("127.0.0.1", cam.port, "/stream1", "admin", PASSWORD))
    assert spawned[0].args == ss.grab_command()


def test_frozen_command(monkeypatch):
    monkeypatch.setattr(ss.sys, "frozen", True, raising=False)
    monkeypatch.setattr(ss.sys, "executable", r"C:\web_MVS\web_MVS.exe")
    assert ss.grab_command() == [r"C:\web_MVS\web_MVS.exe", "--scan-grab"]


def test_run_py_serves_grab_before_anything_else():
    proc = subprocess.run([sys.executable, str(ROOT / "run.py"), "--scan-grab"], input=b'{"selftest": true}\n',
                          capture_output=True, timeout=60)
    assert proc.returncode == 0 and proc.stdout.startswith(b"SCANGRAB 640 360 ")


# ---------- 4. повторное добавление ----------

def test_add_again_changes_nothing(web, monkeypatch):
    with FakeCamera() as cam:
        # у камеры сохранён другой путь (второй поток), чем находит сканер
        rtsp_store.save(_saved(cam.url("/cam/realmonitor?channel=1&subtype=1", "admin", "secret")))
        _scan(monkeypatch, [cam], "admin", "secret")
        before = _store()
        for payload in ({}, {"user": "admin"}, {"user": "admin", "password": "secret"}):
            res = web.scan_add({"ip": "127.0.0.1", **payload})
            assert res == {"ok": True, "result": "exists", "label": "Печь", "serial": "rtsp_1"}
        assert web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": "bad"}) == {"error": "rejected"}
        assert _store() == before and cam.failed == 1


def test_new_password_keeps_settings(web, monkeypatch):
    with FakeCamera(password=PASSWORD) as cam:
        first = cam.url("/cam/realmonitor?channel=1&subtype=1", "admin", "old@#")     # пароль в базе «сырой»
        second = cam.url("/cam/realmonitor?channel=2&subtype=0", "admin", "old@#")
        rtsp_store.save(_saved(first))
        rtsp_store.save(_saved(second, label="Печь 2", serial="rtsp_7", autostart=False))
        rtsp_store.save(_saved("rtsp://u:p@10.0.0.9/x", label="чужая", serial="rtsp_3", ip="10.0.0.9"))
        worker = web.manager.get_rtsp("rtsp_1", first)
        try:
            assert _scan(monkeypatch, [cam], "admin", PASSWORD) == {"127.0.0.1": "saved"}
            before = rtsp_store.load()
            res = web.scan_add({"ip": "127.0.0.1", "user": "admin", "password": PASSWORD})
            assert res == {"ok": True, "result": "password_updated", "label": "Печь"}      # адресов с паролем в ответе нет
            after = rtsp_store.load()
            assert len(after) == 3 and after[2] == before[2]
            for old, new in zip(before[:2], after[:2]):
                assert {k: v for k, v in new.items() if k != "url"} == {k: v for k, v in old.items() if k != "url"}
                assert new["url"].endswith(old["url"].split("@127.0.0.1")[1])
            assert worker.rtsp_url == after[0]["url"]
            assert ss.grab(after[0]["url"]) and cam.failed == 0
        finally:
            web.manager.rtsp_workers.pop("rtsp_1", None)


def test_host_of():
    assert rtsp_store.host_of({"url": "rtsp://admin:a@b#c/d@10.0.0.5:554/x?y=1"}) == "10.0.0.5"
    assert rtsp_store.host_of({"url": "rtsp://10.0.0.5", "ip": "1.1.1.1"}) == "10.0.0.5"
    assert rtsp_store.host_of({"url": "rtsp://cam.local/x", "ip": "10.0.0.6"}) == "10.0.0.6"


def test_double_add_makes_one_record(web, monkeypatch):
    with FakeCamera() as cam:
        _scan(monkeypatch, [cam], "admin", "secret")
        results = []
        threads = [threading.Thread(target=lambda: results.append(web.scan_add({"ip": "127.0.0.1"}))) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
    assert sorted(r["result"] for r in results) == ["added"] + ["exists"] * 4 and len(rtsp_store.load()) == 1


def test_broken_store_is_not_overwritten(web, monkeypatch):
    with FakeCamera(auth=None) as cam:
        _scan(monkeypatch, [cam])
        rtsp_store.STORE.write_text("{обрыв", encoding="utf-8")
        before = _store()
        assert web.scan_add({"ip": "127.0.0.1"}) == {"error": "save_failed"}
    assert _store() == before
    assert web.scan_add({"ip": "1.2.3.4"}) == {"error": "not_found"}


# ---------- 5. вид ----------

def test_scan_css_uses_defined_variables():
    css = (ROOT / "page" / "static" / "style.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[\w-]+)\s*:", css))
    rules = [ln for ln in css.splitlines() if ln.lstrip().startswith(".scan-")]
    used = set(re.findall(r"var\((--[\w-]+)", "\n".join(rules)))
    assert used and not used - defined, used - defined


# ---------- большая подсеть, отмена, одновременные сканы, пароль ----------

def test_full_subnet_with_several_cameras(web, monkeypatch):
    port = closed_port()
    cams = [FakeCamera(host="127.0.0.%d" % n, port=port, password=PASSWORD) for n in (1, 7, 200)]
    try:
        started = time.time()
        res = _scan(monkeypatch, cams, "admin", PASSWORD, first=0, last=255)
        spent = time.time() - started
    finally:
        for c in cams:
            c.close()
    print("\n256 адресов, 3 камеры: %.1f с" % spent)
    assert res == {"127.0.0.1": "frame", "127.0.0.7": "frame", "127.0.0.200": "frame"} and spent < 60
    assert [c.failed for c in cams] == [0, 0, 0]


def test_stop_while_grabbing(web, monkeypatch, spawned):
    port = closed_port()
    cams = [FakeCamera(host="127.0.0.%d" % n, port=port, auth=None, hang="SETUP") for n in range(1, 9)]
    try:
        monkeypatch.setattr(ss, "PORTS", (port,))
        assert ss.job.start("127.0.0", 1, 8, "", "", port_timeout=0.3)
        assert web.scan_start({"prefix": "127.0.0"}) == {"error": "already_running"}
        end = time.time() + 20
        while len(spawned) < ss.GRAB_PARALLEL:
            assert time.time() < end
            time.sleep(0.05)
        time.sleep(0.5)
        assert len(spawned) == ss.GRAB_PARALLEL                              # больше GRAB_PARALLEL разом не запускается
        started = time.time()
        web.scan_stop()
        _wait(ss.job, 10)
        assert time.time() - started < 5
    finally:
        for c in cams:
            c.close()
    st = ss.job.state()
    assert st["stopped"] and {i["status"] for i in st["items"]} == {"skipped"}
    assert len(spawned) == ss.GRAB_PARALLEL and all(p.poll() is not None for p in spawned)


def test_second_scan_after_first(web, monkeypatch):
    with FakeCamera(auth=None) as cam:
        _scan(monkeypatch, [cam])
        first = ss.job.state()["scan_id"]
        _scan(monkeypatch, [cam])
        assert ss.job.state()["scan_id"] == first + 1


def test_password_not_in_log_state_or_answers(web, monkeypatch, capfd):
    secret = "Zq7-secret@pw"
    since = logger.get_events()["last_id"]
    with FakeCamera(password=secret) as cam:
        monkeypatch.setattr(ss, "PORTS", (cam.port,))
        assert web.scan_start({"prefix": "127.0.0", "first": 1, "last": 1, "user": "admin", "password": secret}) == {"ok": True}
        _wait(ss.job)
        answers = [web.scan_state(), web.scan_add({"ip": "127.0.0.1"}), web.scan_add({"ip": "127.0.0.1"})]
    assert answers[0]["items"][0]["status"] == "frame" and answers[1]["result"] == "added"
    events = logger.get_events(since)["items"]
    out = capfd.readouterr()
    text = json.dumps([answers, events], ensure_ascii=False) + out.out + out.err
    assert events and secret not in text and "Zq7-secret%40pw" not in text
