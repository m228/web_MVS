"""Простой «печь не грузит» (motion_service/voice_stages.py) и отчёт за смену (voice_service/shift.py)."""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motion_service"))
sys.path.append(str(ROOT / "voice_service"))

import motion_engine  # noqa: E402
import motion_sound as snd  # noqa: E402
import shift  # noqa: E402
import voice_stages as vs  # noqa: E402

GROUP = {"id": "snd", "name": "Звук", "threshold_db": 20, "stall_min": 6, "codes": {"wait": 0, "drop": 1, "load": 2, "stall": 3}}


class Voice:
    """Подмена Voice_Service с /state."""
    def __init__(self, heard=0.0):
        self.events, self.down, self.model, self.cam_ok, self.heard = [], False, {"name": "m"}, True, heard

    def add(self, ts, cls, peak=50.0, dur=4.0):
        self.events.append([len(self.events) + 1, ts, cls, dur, peak])

    def __call__(self, url):
        if self.down:
            raise OSError("refused")
        if "/events" in url:
            last = sorted(self.events, key=lambda e: -e[1])[:30]
            return {"events": [{"id": e[0], "ts": e[1], "cls": e[2], "dur_s": e[3], "peak_db": e[4], "conf": 1.0} for e in last]}
        if "/state" in url:
            return {"model": self.model, "cameras": [{"id": "c1", "ok": self.cam_ok, "heard_since": self.heard if self.cam_ok else None}]}
        return {"events": [[e[1], e[2], 1.0, e[4], e[3]] for e in sorted(self.events, key=lambda e: e[1])]}


class Quiet:
    cid = "c1"

    def snapshot(self, now):
        return {"stage": "wait", "stage_name": "ожидание", "since_s": 1, "level": 1.0, "series": [1], "drops": 0, "loads": 0, "drop_ago_s": None, "error": ""}


def run(v, t, stall=360):
    return v.state("c1", t, stall)


def test_stall_after_six_minutes_without_load_and_ends_with_load():
    fake = Voice(heard=100.0)
    fake.add(1000.0, "2_vtoroj")
    v = vs.VoiceStages(url="http://v", fetch=fake)
    assert run(v, 1100.0)["stage"] == "wait" and run(v, 1359.0)["stage"] == "wait"
    s = run(v, 1362.0)
    assert (s["stage"], s["since"]) == ("stall", 1000.0)
    fake.add(1400.0, "1_pervyj")                               # сброс во время простоя: этап «сброс», потом снова простой
    assert run(v, 1405.0)["stage"] == "drop" and run(v, 1420.0)["stage"] == "stall"
    fake.add(1440.0, "2_vtoroj")
    assert run(v, 1445.0)["stage"] == "load" and run(v, 1470.0)["stage"] == "wait"
    assert run(v, 1470.0, stall=0)["stage"] == "wait" and run(v, 9000.0, stall=0)["stage"] == "wait"


@pytest.mark.parametrize("breakage", ["down", "no_model", "deaf"])
def test_no_data_is_not_a_stall_and_count_starts_again(breakage):
    fake = Voice(heard=100.0)
    fake.add(1000.0, "2_vtoroj")
    v = vs.VoiceStages(url="http://v", fetch=fake)
    run(v, 1010.0)
    if breakage == "down":
        fake.down = True
    elif breakage == "no_model":
        fake.model = None
    else:
        fake.cam_ok = False
    s = run(v, 1500.0)
    assert (s["stage"], s["ok"]) == ("novoice", False)
    fake.down, fake.model, fake.cam_ok, fake.heard = False, {"name": "m"}, True, 2000.0
    assert run(v, 2100.0)["stage"] == "wait", "слушаем 100 с — ещё не простой, хотя засыпки не было давно"
    assert run(v, 2362.0)["stage"] == "stall"


def test_old_voice_without_heard_since_counts_from_first_answer():
    fake = Voice(heard=None)
    fake.add(10.0, "2_vtoroj")
    v = vs.VoiceStages(url="http://v", fetch=fake)
    assert run(v, 5000.0)["stage"] == "wait"
    t = 5000.0
    while t < 5400.0:
        t += 5.0
        s = run(v, t)
    assert s["stage"] == "stall" and s["since"] == 5000.0


def test_double_drop_counted_once_and_weak_drop_ignored():
    fake = Voice(heard=0.0)
    v = vs.VoiceStages(url="http://v", fetch=fake)
    run(v, 100.0)
    fake.add(101.0, "1_pervyj", 43.0)
    run(v, 106.0)
    fake.add(111.0, "1_pervyj", 50.0)                           # второй всплеск того же сброса
    s = run(v, 116.0)
    assert (s["drops"], s["stage"]) == (1, "drop")
    fake.add(300.0, "1_pervyj", 31.0)                           # слабый — не сброс и этапа не даёт
    s = run(v, 306.0)
    assert (s["drops"], s["stage"]) == (1, "wait")


def test_plc_code_and_group_settings():
    fake = Voice(heard=0.0)
    fake.add(1000.0, "2_vtoroj")
    v = vs.VoiceStages(url="http://v", fetch=fake)
    g = snd.group_state(GROUP, Quiet(), 1600.0, "", v, "c1")
    assert (g["stage"], g["value"], g["stage_name"], g["bits"], g["since_s"]) == ("stall", 3, "печь не грузит", [0, 0], 600)
    old = {**GROUP, "codes": {"wait": 0, "drop": 1, "load": 2}}
    assert snd.group_state(old, Quiet(), 1601.0, "", v, "c1")["value"] == 3, "старая настройка без кода простоя"
    fake.cam_ok = False
    g = snd.group_state(GROUP, Quiet(), 1700.0, "", v, "c1")
    assert (g["value"], g["stage_name"], g["error"]) == (0, "нет данных Voice", "Voice не слышит камеру")
    n = motion_engine._norm_group({"id": "g1", "type": "kiln_sound"}, "c1", [])
    assert n["stall_min"] == 6 and n["codes"]["stall"] == 3
    assert motion_engine._norm_group({"id": "g1", "type": "kiln_sound", "stall_min": 0, "codes": {"stall": 9}}, "c1", [])["codes"]["stall"] == 9


def test_history_strip_marks_stall():
    events = [(1000.0, 10.0, "load"), (1900.0, 4.0, "drop")]
    rows = [(t, 1.0, 0) for t in (1005, 1305, 1405, 1905, 2005)]
    assert vs.stage_codes(events, rows, 10, 360) == [2, 0, 4, 1, 4]
    assert vs.stage_codes(events, rows, 10) == [2, 0, 0, 1, 0]


# ---------- отчёт за смену ----------
def at(h, m=0, day=2):
    return time.mktime((2026, 12, day, h, m, 0, 0, 0, -1))


def test_shift_bounds():
    assert shift.bounds(at(9)) == (at(8), at(20))
    assert shift.bounds(at(21)) == (at(20), at(8, day=3))
    assert shift.bounds(at(3, day=3)) == (at(20), at(8, day=3))
    assert shift.bounds(at(9), 1) == (at(20, day=1), at(8))
    assert shift.title(at(8)) == "02.12, день 08–20" and shift.title(at(20)) == "02.12, ночь 20–08"


def day_events(skip=()):
    out, t = [], at(7, 40)
    while t < at(20):
        if not any(a <= t < b for a, b in skip):
            out += [[t, "1_pervyj", 1.0, 50.0, 4.0], [t + 36, "2_vtoroj", 1.0, 59.0, 10.0]]
        t += 230
    return out


def beats(a, b, holes=()):
    return {m for m in range(int(a // 60), int(b // 60)) if not any(x // 60 <= m < y // 60 for x, y in holes)}


def test_report_counts_loads_stalls_and_ignores_double_and_weak():
    ev = day_events(skip=[(at(10), at(10, 30))])
    ev += [[at(12) + 3, "1_pervyj", 1.0, 31.0, 1.0]]
    d = next(e for e in ev if e[0] > at(9) and e[1] == "1_pervyj")
    ev += [[d[0] + 10, "1_pervyj", 1.0, 52.0, 6.0]]
    ev.sort()
    r = shift.report(ev, beats(at(6), at(20)), int(at(6) // 60), at(8), at(20), at(21))
    loads = [e for e in ev if e[1] == "2_vtoroj" and at(8) <= e[0] < at(20)]
    assert r["loads"] == len(loads) and r["cycle_s"] == 230 and r["no_data_minutes"] == 0 and r["unknown_minutes"] == 0
    assert r["drops"] == sum(e[1] == "1_pervyj" and at(8) <= e[0] and e[3] >= 35 for e in ev) - 1
    assert r["stall_count"] == 1 and 30 <= r["stall_minutes"] <= 38 and r["stalls"][0]["kind"] == "простой" and not r["stalls"][0]["open"]
    assert r["per_hour"] == round(len(loads) / 12, 1)


def test_report_gap_without_reception_is_no_data_and_open_stall():
    hole = (at(13), at(14))
    ev = day_events(skip=[hole, (at(18), at(20))])
    ev = [e for e in ev if e[0] < at(19)]
    r = shift.report(ev, beats(at(6), at(19), [hole]), int(at(6) // 60), at(8), at(20), at(19))
    kinds = [(s["kind"], s["open"]) for s in r["stalls"]]
    assert kinds == [("нет данных", False), ("простой", True)] and r["no_data_minutes"] == 60 and r["minutes"] == 660
    assert 55 <= r["stall_minutes"] <= 66


def test_report_for_old_records_without_beats_and_empty_base():
    r = shift.report(day_events(), set(), None, at(8), at(20), at(21))
    assert r["stall_count"] == 0 and r["unknown_minutes"] == 720
    e = shift.report([], set(), None, at(8), at(20), at(21))
    assert (e["loads"], e["stalls"], e["has_events"]) == (0, [], False)
    text = shift.csv_text(shift.report(day_events(skip=[(at(10), at(10, 20))]), set(), None, at(8), at(20), at(21)), "ИОП 2")
    assert text.startswith("Отчёт за смену;02.12, день 08–20") and "простой" in text and "ИОП 2" in text


def test_voice_service_report_endpoint_and_beats(tmp_path):
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("fastapi")
    import importlib.util
    import socket
    import threading
    import voice_client
    spec = importlib.util.spec_from_file_location("voice_server_for_shift", ROOT / "voice_service" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)

    class M:
        def info(self):
            return {"name": "m", "classes": []}
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "best.pt").write_bytes(b"x" * 2000)
    app = server.create_app(tmp_path / "model", tmp_path / "data", model_factory=lambda p: M(), cameras=lambda: [], listen=False)
    now = time.time()
    app.state.store.add(now - 5, "c1", "ИОП 2", "2_vtoroj", 1.0, {}, 59.0, 10.0, "m")
    app.state.beat([{"id": "c1", "ok": True}, {"id": "c2", "ok": False}])
    assert len(app.state.store.beats("c1", now - 120, now + 120)[0]) == 1 and app.state.store.beats("c2", now - 120, now + 120)[1] is None
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d" % port
    try:
        end = time.time() + 10
        while not srv.started and time.time() < end:
            time.sleep(0.05)
        r = voice_client.report(url, "c1", 0, 6)
        assert r["loads"] in (0, 1) and r["stall_min"] == 6 and "title" in r
        data, disposition = voice_client.report_csv(url, "c1", 1, 6, "ИОП 2")
        assert data.startswith(b"\xef\xbb\xbf") and "attachment" in disposition and "ИОП 2" in data.decode("utf-8-sig")
    finally:
        srv.should_exit = True
        thread.join(30)


def test_long_silence_in_old_records_is_no_data_not_stall():
    ev = [e for e in day_events() if e[0] < at(14)]                 # после 14:00 ни одного звука, отметок о приёме нет
    r = shift.report(ev, set(), None, at(8), at(20), at(17))
    assert [(s["kind"], s["open"]) for s in r["stalls"]] == [("нет данных", True)] and r["stall_count"] == 0
    ev += [[at(14) + 240 * k, "3_sosed", 1.0, 40.0, 4.0] for k in range(1, 45)]        # соседа слышно — значит, приём был: это простой
    r = shift.report(sorted(ev), set(), None, at(8), at(20), at(17))
    assert [s["kind"] for s in r["stalls"]] == ["простой"]


def test_double_drop_means_full_kiln_until_next_single_drop():
    fake = Voice(heard=0.0)
    v = vs.VoiceStages(url="http://v", fetch=fake)
    run(v, 100.0)
    fake.add(101.0, "1_pervyj", 43.0)
    assert run(v, 106.0)["full_at"] is None
    fake.add(111.0, "1_pervyj", 50.0)
    assert run(v, 116.0)["full_at"] == 111.0
    fake.add(137.0, "2_vtoroj")
    assert run(v, 142.0)["full_at"] == 111.0, "засыпка пометку не снимает"
    fake.add(300.0, "1_pervyj", 31.0)                           # слабый — не сброс
    assert run(v, 306.0)["full_at"] == 111.0
    fake.add(340.0, "1_pervyj", 50.0)
    assert run(v, 346.0)["full_at"] is None and run(v, 346.0)["drops"] == 2
    fake.add(200.0, "1_pervyj", 50.0)                           # поздний ответ по старому звуку — не повтор
    s = run(v, 352.0)
    assert s["full_at"] is None and s["drops"] == 3


def test_full_kiln_known_after_restart_and_hidden_without_voice():
    fake = Voice(heard=0.0)
    fake.add(101.0, "1_pervyj", 43.0)
    fake.add(111.0, "1_pervyj", 50.0)
    v = vs.VoiceStages(url="http://v", fetch=fake)
    assert run(v, 200.0)["full_at"] == 111.0
    g = snd.group_state(GROUP, Quiet(), 211.0, "", v, "c1")
    assert g["full_ago_s"] == 100 and g["value"] == 0, "код в ПЛК пометка не меняет"
    fake.down = True
    assert run(v, 220.0)["full_at"] is None


def test_report_lists_full_kiln_times():
    ev = day_events()
    firsts = [e for e in ev if e[0] > at(9) and e[1] == "1_pervyj"][:2]
    ev += [[firsts[0][0] + 10, "1_pervyj", 1.0, 52.0, 6.0], [firsts[0][0] + 20, "1_pervyj", 1.0, 52.0, 6.0],
           [firsts[1][0] + 12, "1_pervyj", 1.0, 31.0, 1.0]]                       # тройной — один раз, слабый повтор не считается
    ev.sort()
    r = shift.report(ev, beats(at(6), at(20)), int(at(6) // 60), at(8), at(20), at(21))
    assert r["full"] == [round(firsts[0][0], 1)]
    text = shift.csv_text(r, "ИОП 2")
    assert "вероятно, полная (двойной сброс), раз;1" in text and time.strftime("%H:%M:%S", time.localtime(firsts[0][0])) in text


@pytest.mark.parametrize("conf,dur", [(0.60, 1.3), (1.0, 1.3), (0.60, 5.0)])
def test_tail_named_drop_is_not_full_kiln(conf, dur):
    """04.12 07:37: довесок через 4 с назван вторым сбросом — это не «печь полная»."""
    fake = Voice(heard=0.0)
    v = vs.VoiceStages(url="http://v", fetch=lambda url: _with_conf(fake, url, {2: conf}))
    run(v, 100.0)
    fake.add(101.0, "1_pervyj", 51.0, 3.5)
    run(v, 104.0)
    fake.add(105.0, "1_pervyj", 42.0, dur)
    s = run(v, 110.0)
    assert s["full_at"] is None and s["drops"] == 1
    ev = [[101.0, "1_pervyj", 1.0, 51.0, 3.5], [105.0, "1_pervyj", conf, 42.0, dur]]
    r = shift.report(ev, set(), None, 0.0, 3600.0, 3600.0)
    assert r["full"] == [] and r["drops"] == 1


def _with_conf(fake, url, conf):
    out = fake(url)
    if "/events" in url:
        for e in out["events"]:
            e["conf"] = conf.get(e["id"], 1.0)
    return out


def test_full_kiln_survives_tail_and_late_answer_judged_by_later_sound():
    fake = Voice(heard=0.0)
    v = vs.VoiceStages(url="http://v", fetch=fake)
    run(v, 100.0)
    fake.add(101.0, "1_pervyj", 43.0)
    fake.add(111.0, "1_pervyj", 50.0)
    fake.add(115.0, "1_pervyj", 42.0, 1.3)                      # довесок после настоящего двойного пометку не снимает
    assert run(v, 120.0)["full_at"] == 111.0
    fake.add(405.0, "1_pervyj", 42.0, 1.3)
    run(v, 410.0)
    fake.add(401.0, "1_pervyj", 51.0)                           # ответ по раннему звуку пришёл позже: повтор — короткий, пометки нет
    assert run(v, 415.0)["full_at"] is None
