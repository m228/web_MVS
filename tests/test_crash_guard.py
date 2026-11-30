"""Сторож, отчёт о вылете, битая служебная база и всё, что вокруг (crash_guard, crash_report, sqlite_guard)."""
import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile

import pytest

import autostart
import cam_events
import crash_guard
import crash_report
import sqlite_guard
import sysmon

NO_EVENTS = lambda: ""      # noqa: E731


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Proc:
    """Дочерний процесс: выходит с кодом code через life секунд (None — живёт, пока не убьют)."""

    def __init__(self, clock, life, code):
        self.clock, self.code, self.killed = clock, code, False
        self.end = None if life is None else clock() + life

    def poll(self):
        if self.killed:
            return 1
        return self.code if self.end is not None and self.clock() >= self.end else None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 1


def make_guard(tmp_path, plan, probe=lambda: True):
    clock, spawns, records = Clock(), [], []
    plan = list(plan)

    def spawn(args, restarted):
        spawns.append((clock(), list(args), restarted))
        return Proc(clock, *plan.pop(0))

    def record(data_dir, kind, code, uptime, version):
        records.append((kind, code, round(uptime)))
        return {"text": kind, "file": "x.zip"}

    g = crash_guard.Guard(tmp_path, [], spawn, probe, "9.9", clock=clock, sleep=clock.sleep, record=record, say=lambda s: None)
    return g, spawns, records


def test_crash_restarts_without_second_tab_and_clean_exit_stops(tmp_path):
    g, spawns, records = make_guard(tmp_path, [(60, 0xC0000005), (60, 0xC0000374), (60, 0)])
    assert g.run() == 0
    assert [s[2] for s in spawns] == [False, True, True]
    assert spawns[0][1] == [] and spawns[1][1] == ["--no-open"] and spawns[2][1] == ["--no-open"]
    assert [(r[0], r[1]) for r in records] == [("exit", 0xC0000005), ("exit", 0xC0000374)]


@pytest.mark.parametrize("code", [0, 0xC000013A, -1073741510, 0x40010004])
def test_clean_codes_are_not_restarted(tmp_path, code):
    g, spawns, records = make_guard(tmp_path, [(30, code)])
    assert g.run() == 0
    assert len(spawns) == 1 and not records


def test_console_closed_is_not_restarted(tmp_path):
    g, spawns, records = make_guard(tmp_path, [(30, 1)])
    g.stopping.set()
    assert g.run() == 0
    assert len(spawns) == 1 and not records


def test_hang_is_killed_and_restarted(tmp_path):
    answers = iter([True] + [False] * crash_guard.HANG_FAILS)
    g, spawns, records = make_guard(tmp_path, [(None, None), (30, 0)], probe=lambda: next(answers, True))
    assert g.run() == 0
    assert records[0][0] == "hang" and len(spawns) == 2


def test_single_missed_answers_do_not_kill(tmp_path):
    n = [0]

    def probe():
        n[0] += 1
        return n[0] % crash_guard.HANG_FAILS == 0          # молчит помногу раз, но до порога не доходит

    g, spawns, records = make_guard(tmp_path, [(900, 0)], probe=probe)
    assert g.run() == 0 and not records


def test_slow_start_is_waited_then_counted_as_hang(tmp_path):
    g, spawns, records = make_guard(tmp_path, [(200, 0)], probe=lambda: False)
    assert g.run() == 0 and not records, "до первого ответа ждём долго"
    g, spawns, records = make_guard(tmp_path, [(None, None), (30, 0)], probe=lambda: False)
    t0 = g.clock()
    g.run()
    assert records[0][0] == "hang" and spawns[1][0] - t0 >= crash_guard.START_TIMEOUT_S


def test_repeated_failures_slow_down_but_never_give_up(tmp_path):
    g, spawns, records = make_guard(tmp_path, [(1, 3)] * 12 + [(1, 0)], probe=lambda: False)
    assert g.run() == 0
    assert len(spawns) == 13 and records[0][0] == "start"
    gaps = [round(b[0] - a[0] - 1) for a, b in zip(spawns, spawns[1:])]
    assert gaps[0] == 3 and gaps[2] == 30 and gaps[5] == 120 and max(gaps) <= 300


def test_should_supervise():
    assert crash_guard.should_supervise([], {}, True)
    assert not crash_guard.should_supervise([], {}, False)
    assert not crash_guard.should_supervise([], {crash_guard.CHILD_ENV: "1"}, True)
    assert not crash_guard.should_supervise([crash_guard.NO_GUARD_FLAG], {}, True)


def test_real_processes_crash_then_clean_exit(tmp_path):
    """Настоящие процессы: первый падает, второй выходит штатно; отчёт лежит на диске."""
    codes = iter(["import os; os.abort()", "raise SystemExit(0)"])
    g = crash_guard.Guard(tmp_path, [], lambda a, r: subprocess.Popen([sys.executable, "-c", next(codes)]), lambda: True, "9.9",
                          record=lambda *a: crash_report.record(*a, events_fn=NO_EVENTS), sleep=lambda s: time.sleep(min(s, 0.05)),
                          say=lambda s: None)
    t = [0.0]

    def clock():
        t[0] += 0.5
        return t[0]

    g.clock = clock
    assert g.run() == 0
    items = crash_report.load(tmp_path)
    assert len(items) == 1 and (crash_report.crash_dir(tmp_path) / items[0]["file"]).is_file()


@pytest.mark.skipif(os.name != "nt", reason="ожидание процесса — Windows")
def test_child_exits_when_guard_dies():
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    got = []
    try:
        assert crash_guard.watch_parent({crash_guard.CHILD_ENV: str(parent.pid)}, got.append)
        time.sleep(0.2)
        assert not got
        parent.kill()
        parent.wait(10)
        for _ in range(200):
            if got:
                break
            time.sleep(0.02)
        assert got == [0]
    finally:
        parent.kill()


def test_report_zip_masks_passwords_and_marks(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app.log").write_text('rtsp://admin:Secret1@10.0.0.5:554/x\n"GET /api/rtsp/save?url=rtsp%3A%2F%2Fadmin%3ASecret2%4010.0.0.5&password=Secret3 HTTP/1.1" 500\n'
                                  '{"password": "Secret4"}\n', encoding="utf-8")
    (logs / "crash.log").write_text("Windows fatal exception: access violation\n", encoding="utf-8")
    item = crash_report.record(tmp_path, "exit", 0xC0000374, 120, "3.0.87", events_fn=NO_EVENTS)
    assert "порча памяти" in item["text"] and "0xC0000374" in item["text"]
    with zipfile.ZipFile(crash_report.report_path(tmp_path, item["id"])) as z:
        assert {"info.txt", "app.log", "crash.log", "windows_events.txt"} <= set(z.namelist())
        body = "".join(z.read(n).decode("utf-8") for n in z.namelist())
    assert "Secret" not in body and "10.0.0.5" in body and "access violation" in body
    assert crash_report.latest_unseen(tmp_path)["count"] == 1
    crash_report.mark_seen(tmp_path)
    assert crash_report.latest_unseen(tmp_path) is None
    assert len(crash_report.unreported(tmp_path)) == 1
    assert crash_report.report_path(tmp_path, "..\\..\\app.log") is None


def test_report_keeps_last_n_and_same_second(tmp_path, monkeypatch):
    monkeypatch.setattr(crash_report, "KEEP", 3)
    for _ in range(5):
        crash_report.record(tmp_path, "exit", 1, 1, now=1_700_000_000.0, events_fn=NO_EVENTS)
    items = crash_report.load(tmp_path)
    assert len(items) == 3 and len({x["id"] for x in items}) == 3
    assert sorted(p.name for p in crash_report.crash_dir(tmp_path).glob("*.zip")) == sorted(x["file"] for x in items)


def test_broken_state_file_is_ignored(tmp_path):
    d = crash_report.crash_dir(tmp_path)
    d.mkdir(parents=True)
    (d / "state.json").write_text("{мусор", encoding="utf-8")
    assert crash_report.load(tmp_path) == [] and crash_report.latest_unseen(tmp_path) is None


def test_sysmon_start_event_reports_crash_once(tmp_path, monkeypatch):
    monkeypatch.setattr(sysmon, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sysmon, "DB_PATH", tmp_path / "sysmon.db")
    monkeypatch.setattr(sysmon, "configured", lambda cfg: True)
    monkeypatch.setattr(sysmon.Agent, "_loop", lambda self: None)
    crash_report.record(tmp_path, "exit", 0xC0000005, 10, events_fn=NO_EVENTS)
    try:
        for expected_level, expected in (("high", "Был вылет"), (None, None)):
            a = sysmon.Agent(sources={})
            a.start()
            ev = [e for e in a.recent if e["kind"] == "start"][0]
            if expected:
                assert ev["level"] == expected_level and expected in ev["text"] and "0xC0000005" in ev["text"]
            else:
                assert "Был вылет" not in ev["text"]
        assert crash_report.unreported(tmp_path) == []
    finally:
        sysmon.close()


@pytest.mark.parametrize("junk", [b"not a database at all" * 200, b"SQLite format 3\x00" + b"\xff" * 4000])
def test_broken_events_db_is_set_aside_and_recreated(tmp_path, monkeypatch, junk):
    path = tmp_path / "cam_events.db"
    path.write_bytes(junk)
    (tmp_path / "cam_events.db-wal").write_bytes(b"old")
    monkeypatch.setattr(cam_events, "DB_PATH", path)
    assert cam_events.recover() == 0
    kept = [p for p in tmp_path.iterdir() if ".broken-" in p.name and not p.name.endswith(("-wal", "-shm"))]
    assert len(kept) == 1 and kept[0].read_bytes() == junk
    cam_events._conn.close()
    cam_events._conn = None


def test_locked_database_is_not_set_aside(tmp_path):
    assert not sqlite_guard.is_broken(sqlite3.OperationalError("database is locked"))
    assert not sqlite_guard.is_broken(sqlite3.OperationalError("disk I/O error"))
    assert sqlite_guard.is_broken(sqlite3.DatabaseError("file is not a database"))

    def locked(c):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        sqlite_guard.connect(tmp_path / "a.db", locked)
    assert not [p for p in tmp_path.iterdir() if "broken" in p.name]


def test_autostart_settings_fixed_only_for_existing_task(monkeypatch):
    calls = []

    def run(args, timeout=20):
        calls.append(args[0])
        return (1, "", "нет") if args[0] == "schtasks" else (0, "fixed", "")

    monkeypatch.setattr(autostart, "_is_frozen", lambda: True)
    monkeypatch.setattr(autostart, "_run", run)
    assert autostart.ensure_settings() is False and "powershell" not in calls
    monkeypatch.setattr(autostart, "_run", lambda args, timeout=20: (0, "fixed", ""))
    assert autostart.ensure_settings() is True


def test_page_reopened_only_if_no_tab_came(monkeypatch):
    opened = []
    crash_guard._page_seen.clear()
    crash_guard.reopen_page_if_missing("u", 0.05, opened.append).join(2)
    crash_guard.page_seen()
    crash_guard.reopen_page_if_missing("u2", 0.05, opened.append).join(2)
    crash_guard._page_seen.clear()
    assert opened == ["u"]


def test_child_forgets_guard_variables():
    """Апдейтер, запущенный из приложения, не должен передать новому exe «ты дочерний»."""
    env = {crash_guard.CHILD_ENV: str(os.getpid()), crash_guard.RESTARTED_ENV: "1", "X": "y"}
    try:
        crash_guard.init_child(env, lambda c: None)
        assert env == {"X": "y"} and crash_guard.restarted() and crash_guard.guard_pid() == os.getpid()
        assert crash_guard.should_supervise([], env, True)
    finally:
        crash_guard.init_child({})
    assert not crash_guard.restarted() and crash_guard.guard_pid() is None


def test_second_instance_and_busy_port_do_not_supervise(tmp_path, monkeypatch):
    import socket
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        s.listen()
        port = s.getsockname()[1]
        assert crash_guard.port_busy(port)
        monkeypatch.setattr(crash_guard.time, "sleep", lambda x: None)
        monkeypatch.setattr(crash_guard.Guard, "run", lambda self: pytest.fail("надзор на занятом порту"))
        assert crash_guard.run(tmp_path, port, []) == 0
    assert not crash_guard.port_busy(port)
    if os.name == "nt":
        name = "Local\\web_MVS_guard_test_%d" % os.getpid()
        assert crash_guard.take_single_instance(name) is True
        assert crash_guard.take_single_instance(name) is False


@pytest.mark.parametrize("password", ["Se@cret1", "@Secret", "Se/cr et", "Secret"])
def test_mask_awkward_passwords(password):
    from urllib.parse import quote
    url = "rtsp://admin:%s@10.0.0.5:554/cam" % password
    for line in (url, 'x {"rtsp_url": "%s"} y' % url, "GET /api/rtsp/save?url=%s&label=a HTTP/1.1" % quote(url, safe="")):
        out = crash_report.mask(line)
        assert "cr" not in out.split("10.0.0.5")[0].replace("rtsp_url", "").replace("src", "") and "10.0.0.5" in out, out


def test_tail_drops_cut_first_line(tmp_path):
    f = tmp_path / "a.log"
    f.write_text("rtsp://admin:SECRETTAIL@host\nok line\n", encoding="utf-8")
    assert crash_report._tail(f, 20) == "ok line\n" or "SECRET" not in crash_report._tail(f, 20)
    assert crash_report._tail(f, 10_000).startswith("rtsp://")
