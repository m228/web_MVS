"""Два микрофона двух печей (voice_service/kilns.py): подтверждение, фильтр «это печь соседа», окно времени, отказ микрофона, одна камера."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SVC = ROOT / "voice_service"
sys.path.append(str(SVC))

import audio  # noqa: E402
import kilns  # noqa: E402
import listener  # noqa: E402

IOP, IOP2 = "rtsp_2", "rtsp_4"
DROP, LOAD, NEI, NOISE = "1_pervyj", "2_vtoroj", "3_sosed", "4_shum"


def CFG():
    """Завод с двумя печами: ИОП — печь 1, ИОП 2 — печь 2 и слышит печь 1 (в программе это выбирается в панели «КЗ»)."""
    return kilns.Config(kilns.EXAMPLE_CAMERAS)


def ev(cam, ts, cls=DROP, abs_db=50.0, dur=3.0):
    return {"camera": cam, "camera_name": cam, "ts": ts, "cls": cls, "conf": 0.9, "probs": {cls: 0.9}, "peak_db": 40.0, "dur_s": dur, "abs_db": abs_db,
            "model": "m"}


def run(j, items):
    """Подать [(время прихода, событие)] по порядку; вернуть всё записанное (после финального «решить про всё»)."""
    written = []
    for now, e in items:
        written += j.add(e, now).write
    written += j.flush(0, everything=True).write
    return written


def classes(written, cam):
    return [(round(e["ts"]), e["cls"]) for e in sorted(written, key=lambda e: e["ts"]) if e["camera"] == cam]


def test_nothing_is_mapped_until_chosen_in_panel():
    cfg = kilns.Config()
    assert cfg.cameras == {} and kilns.load_config(None).cameras == {}
    j = kilns.Joiner(cfg)
    e = ev(IOP2, 100.0)
    assert j.add(e, 101.0).write == [e], "печи не выбраны — камеры работают как раньше"


def test_example_config_maps_cameras_to_kilns():
    cfg = CFG()
    assert cfg.main_camera(1) == IOP and cfg.main_camera(2) == IOP2 and cfg.cameras[IOP2]["hears"] == 1 and cfg.cameras[IOP]["hears"] is None
    assert cfg.dead_s == 600.0 and cfg.window_s == 4.0


def test_config_file_overrides_and_broken_file_falls_back(tmp_path):
    f = tmp_path / "kilns.json"
    f.write_text(json.dumps({"cameras": {"a": {"kiln": 1}, "b": {"kiln": 2, "hears": 1}}, "dead_s": 300, "diff_db": 12}), encoding="utf-8")
    cfg = kilns.load_config(f)
    assert cfg.main_camera(2) == "b" and cfg.dead_s == 300 and cfg.diff_db == 12 and IOP not in cfg.cameras
    f.write_text("{не json", encoding="utf-8")
    assert kilns.load_config(f).cameras == {}
    assert kilns.load_config(tmp_path / "нет.json").cameras == {}


def test_kiln1_event_written_at_once_without_confirmation():
    j = kilns.Joiner(CFG())
    r = j.add(ev(IOP, 100.0), now=101.0)
    assert [e["cls"] for e in r.write] == [DROP] and not r.write[0]["info"].get("confirmed"), "ИОП 2 не услышал — это не беда"


@pytest.mark.parametrize("neighbor_first", [True, False])
def test_confirmation_from_second_mic_either_order(neighbor_first):
    j = kilns.Joiner(CFG())
    a, b = ev(IOP, 100.0), ev(IOP2, 101.5, NEI)
    if neighbor_first:
        j.add(b, 102.0)
        r = j.add(a, 103.0)
        assert r.write == [a] and a["info"]["confirmed"] is True
    else:
        r = j.add(a, 103.0)
        a["row"] = 7                                             # сервис записал и запомнил номер строки
        r2 = j.add(b, 104.0)
        assert r2.update == [(a, {"confirmed": True})] and a["info"]["confirmed"] is True and r2.write == [b]


def test_confirmation_needs_the_window():
    j = kilns.Joiner(CFG())
    a = ev(IOP, 100.0)
    j.add(ev(IOP2, 105.0, NEI), 105.0)
    j.add(a, 106.0)
    assert not a["info"].get("confirmed"), "5 с — за окном ±4 с"


def test_own_event_of_second_mic_waits_then_is_written_as_is():
    j = kilns.Joiner(CFG())
    e = ev(IOP2, 100.0, abs_db=55.0)
    assert j.add(e, now=101.0).write == [], "ждёт ИОП"
    assert j.flush(105.0).write == [] and j.flush(106.1).write == [e] and e["cls"] == DROP and "was" not in e["info"]


def test_neighbor_filter_renames_when_kiln1_is_louder_on_iop():
    j = kilns.Joiner(CFG())
    own = ev(IOP, 100.0, DROP, abs_db=70.0)
    echo = ev(IOP2, 101.0, DROP, abs_db=55.0)                    # на ИОП громче на 15 дБ
    out = run(j, [(103.0, own), (104.0, echo)])
    assert classes(out, IOP2) == [(101, NEI)] and echo["info"]["was"] == DROP and "источник 1" in echo["info"]["reason"]
    assert classes(out, IOP) == [(100, DROP)] and own["info"]["confirmed"] is True, "пересортированный звук подтверждает печь 1"


def test_neighbor_filter_works_when_iop_event_comes_later_than_iop2():
    j = kilns.Joiner(CFG())
    echo, own = ev(IOP2, 200.0, LOAD, abs_db=53.0), ev(IOP, 202.0, LOAD, abs_db=68.0)
    out = run(j, [(201.0, echo), (204.0, own)])                  # ИОП успел в пределах ожидания (HOLD_S = 5 с)
    assert classes(out, IOP2) == [(200, NEI)]


def test_own_sound_of_kiln2_stays_when_iop_is_not_louder_by_enough():
    j = kilns.Joiner(CFG())
    out = run(j, [(103.0, ev(IOP, 100.0, abs_db=60.0)), (104.0, ev(IOP2, 101.0, abs_db=55.0))])        # +5 дБ < 10: не уверены — оставляем печи 2
    assert classes(out, IOP2) == [(101, DROP)]
    out = run(kilns.Joiner(CFG()), [(104.0, ev(IOP2, 101.0, abs_db=70.0)), (103.0, ev(IOP, 100.0, abs_db=60.0))])      # ИОП 2 громче — печь 2
    assert classes(out, IOP2) == [(101, DROP)]


def test_time_window_is_plus_minus_4_seconds():
    for gap, renamed in ((3.9, True), (-3.9, True), (4.5, False), (-4.5, False)):
        out = run(kilns.Joiner(CFG()), [(110.0, ev(IOP, 100.0, abs_db=80.0)), (111.0, ev(IOP2, 100.0 + gap, abs_db=50.0))])
        assert classes(out, IOP2)[0][1] == (NEI if renamed else DROP), gap


def test_only_own_classes_of_iop_count_as_kiln1_sound():
    out = run(kilns.Joiner(CFG()), [(103.0, ev(IOP, 100.0, NEI, abs_db=80.0)), (104.0, ev(IOP2, 101.0, abs_db=50.0))])
    assert classes(out, IOP2) == [(101, DROP)], "«сосед» на ИОП — не печь 1"
    out = run(kilns.Joiner(CFG()), [(103.0, ev(IOP, 100.0, "6_vtoroj_dovesok", abs_db=80.0)), (104.0, ev(IOP2, 101.0, "5_pervyj_dovesok", abs_db=50.0))])
    assert classes(out, IOP2) == [(101, NEI)]


def test_iop2_neighbor_and_noise_pass_straight_through():
    j = kilns.Joiner(CFG())
    for cls in (NEI, NOISE):
        assert [e["cls"] for e in j.add(ev(IOP2, 100.0, cls), 101.0).write] == [cls]


def test_unknown_cameras_pass_through_unchanged():
    """Завод с одной камерой, которой нет в настройках печей: никаких задержек и переименований."""
    j = kilns.Joiner(CFG())
    e = ev("cam9", 100.0)
    assert j.add(e, 101.0).write == [e] and e["cls"] == DROP and j.status()["mic_fail"] == {}
    solo = kilns.Joiner(kilns.Config({"cam9": {"kiln": 1}}))
    assert solo.add(ev("cam9", 100.0), 101.0).write, "одна камера: пишется сразу"


def test_single_iop2_only_has_no_filtering_nor_waiting():
    """У печи 1 нет главного микрофона (камера ИОП не слушается / не задана): события ИОП 2 пишутся сразу и как есть."""
    j = kilns.Joiner(kilns.Config({IOP2: {"kiln": 2, "hears": 1}}))
    e = ev(IOP2, 100.0)
    assert j.add(e, 101.0).write == [e] and e["cls"] == DROP


def states(ok_iop=True, ok_iop2=True, silent=0.0):
    return [{"id": IOP, "ok": ok_iop, "silent_s": silent}, {"id": IOP2, "ok": ok_iop2, "silent_s": 0.0}]


def test_mic_failure_after_dead_time_and_recovery():
    j = kilns.Joiner(CFG())
    j.tick(states(), 0.0)
    j.tick(states(ok_iop=False), 10.0)
    j.tick(states(ok_iop=False), 10.0 + 599)
    assert j.status()["kilns"]["1"]["mic_ok"] is True, "10 минут ещё не прошло"
    j.tick(states(ok_iop=False), 10.0 + 601)
    st = j.status()
    assert st["kilns"]["1"]["mic_ok"] is False and "не принимается" in st["kilns"]["1"]["mic_fail"] and st["kilns"]["2"]["mic_ok"] is True
    j.tick(states(), 700.0)
    assert j.status()["kilns"]["1"]["mic_ok"] is True and j.status()["mic_fail"] == {}


def test_mic_failure_on_digital_silence():
    j = kilns.Joiner(CFG())
    j.tick(states(), 0.0)
    j.tick(states(silent=601.0), 5.0)
    assert "тишина" in j.status()["kilns"]["1"]["mic_fail"]


def test_mic_failure_when_partner_hears_kiln_but_iop_hears_nothing():
    j = kilns.Joiner(CFG())
    j.tick(states(), 0.0)
    for t in (100.0, 340.0, 580.0):
        j.add(ev(IOP2, t, NEI), t)                              # печь 1 работает: ИОП 2 слышит её цикл
    j.tick(states(), 590.0)
    assert j.status()["kilns"]["1"]["mic_ok"] is True
    j.tick(states(), 605.0)                                     # ИОП 10 минут без единого звука при слышимой печи
    assert j.status()["kilns"]["1"]["mic_ok"] is False and "второй микрофон" in j.status()["kilns"]["1"]["mic_fail"]


def test_quiet_iop_while_kiln_stopped_is_not_a_failure():
    j = kilns.Joiner(CFG())
    j.tick(states(), 0.0)
    j.tick(states(), 700.0)
    assert j.status()["mic_fail"] == {}, "печь стоит: и ИОП, и ИОП 2 молчат — не отказ"


def test_dead_iop_gives_no_kiln1_events_from_iop2_and_iop2_events_not_held():
    j = kilns.Joiner(CFG())
    j.tick(states(), 0.0)
    j.tick(states(ok_iop=False), 5.0)
    j.tick(states(ok_iop=False), 700.0)
    assert j.status()["kilns"]["1"]["mic_ok"] is False
    n, e = ev(IOP2, 800.0, NEI), ev(IOP2, 900.0, DROP)
    assert j.add(n, 801.0).write == [n] and n["cls"] == NEI, "«сосед» с ИОП 2 печью 1 не становится"
    assert j.add(e, 901.0).write == [e] and e["cls"] == DROP, "ИОП молчит — ждать нечего"
    assert not any(x["camera"] == IOP for x in j.flush(1000.0, everything=True).write)


def test_camera_never_seen_is_not_reported_as_failed():
    """На заводе только камера ИОП: ИОП 2 в списке слушателей нет и не было — отказа нет."""
    j = kilns.Joiner(CFG())
    j.tick([{"id": IOP, "ok": True, "silent_s": 0.0}], 0.0)
    j.tick([{"id": IOP, "ok": True, "silent_s": 0.0}], 5000.0)
    assert j.status()["mic_fail"] == {}


# --- кусок service: звук, детектор, ffmpeg, сервис ----------------------------------------------------------------------------


def test_ffmpeg_cuts_to_16khz_for_every_camera_and_returns_to_detector_rate():
    cmd = listener.build_cmd("ffmpeg", "rtsp://x/1")
    af = cmd[cmd.index("-af") + 1]
    assert af == "aresample=async=1:first_pts=0,aresample=16000" and cmd[cmd.index("-ar") + 1] == str(audio.SR)
    assert "aresample=16000" in listener.build_cmd("ffmpeg", "file.mka")[listener.build_cmd("ffmpeg", "file.mka").index("-af") + 1]


def test_detector_gives_absolute_peak_and_reports_digital_silence():
    rng = np.random.default_rng(3)
    det = audio.Detector(30)
    quiet = lambda s: (rng.standard_normal(int(s * audio.SR)) * 0.001).astype(np.float32)
    loud = (rng.standard_normal(int(3 * audio.SR)) * 0.2).astype(np.float32)
    x = np.concatenate((quiet(40), loud, quiet(15)))
    events = []
    for i in range(0, len(x), audio.SR // 10):
        events += det.feed(x[i:i + audio.SR // 10])
    assert len(events) == 1 and abs(events[0]["abs_db"] - (events[0]["peak_db"] + det.bg)) < 0.2
    det2 = audio.Detector(30)
    for _ in range(100):
        det2.feed(np.zeros(audio.SR // 10, np.float32))
    assert det2.silent_s > 5.0
    det2.feed((rng.standard_normal(audio.SR) * 0.1).astype(np.float32))
    assert det2.silent_s < 1.0


def _server(tmp_path, kiln_cfg=True):
    for lib in ("PIL", "matplotlib", "httpx"):
        pytest.importorskip(lib)
    spec = importlib.util.spec_from_file_location("voice_server_k", SVC / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "best.pt").write_bytes(b"PT" + b"0" * 2000)

    class Fake:
        def __init__(self, path):
            pass

        def info(self):
            return {"name": "best.pt", "classes": [DROP, NEI], "imgsz": 320, "device": "cpu"}

        def predict(self, image):
            return {DROP: 0.9, NEI: 0.1}

    (tmp_path / "data").mkdir(exist_ok=True)
    if kiln_cfg:
        CFG().save(tmp_path / "data" / "kilns.json")
    return server.create_app(model_dir=tmp_path / "model", data_dir=tmp_path / "data", model_factory=Fake, listen=False)


def test_service_two_microphones_end_to_end(tmp_path):
    from fastapi.testclient import TestClient
    app = _server(tmp_path)
    rng = np.random.default_rng(5)
    clip = (rng.standard_normal(int(audio.WINDOW_S * audio.SR)) * 0.01).astype(np.float32)
    base = {"peak_db": 40.0, "dur_s": 3.0, "clip": clip}
    with TestClient(app) as c:
        app.state.classify({**base, "camera": IOP2, "camera_name": "ИОП 2", "ts": 1001.0, "abs_db": 55.0})
        assert c.get("/events?camera=" + IOP2).json()["events"] == [], "ждёт ИОП"
        app.state.classify({**base, "camera": IOP, "camera_name": "ИОП", "ts": 1000.0, "abs_db": 70.0})
        assert [e["cls"] for e in c.get("/events?camera=" + IOP).json()["events"]] == [DROP], "печь 1 пишется сразу"
        app.state.flush()
        e2 = c.get("/events?camera=" + IOP2).json()["events"][0]
        assert e2["cls"] == NEI and e2["info"]["was"] == DROP and "reason" in e2["info"]
        assert c.get("/events?camera=" + IOP).json()["events"][0]["info"]["confirmed"] is True
        h = c.get("/health").json()
        assert h["kilns"]["1"]["camera"] == IOP and h["kilns"]["2"]["mic_ok"] is True and h["mic_fail"] == {}
        k = c.get("/kilns").json()
        assert k["config"]["cameras"][IOP2] == {"kiln": 2, "hears": 1} and k["kilns"]["1"]["confirm_camera"] == IOP2
        assert "kilns" in c.get("/state").json()


def test_service_camera_without_kiln_settings_works_as_before(tmp_path):
    from fastapi.testclient import TestClient
    app = _server(tmp_path, kiln_cfg=False)
    clip = np.zeros(int(audio.WINDOW_S * audio.SR), np.float32)
    with TestClient(app) as c:
        app.state.classify({"peak_db": 40.0, "dur_s": 3.0, "clip": clip, "camera": "solo", "camera_name": "Одна", "ts": 5.0})
        ev1 = c.get("/events?camera=solo").json()["events"]
        assert len(ev1) == 1 and ev1[0]["cls"] == DROP and ev1[0]["info"] == {}


def test_kilns_chosen_in_panel_are_saved_and_applied(tmp_path):
    from fastapi.testclient import TestClient
    app = _server(tmp_path, kiln_cfg=False)
    with TestClient(app) as c:
        assert c.get("/kilns").json()["config"]["cameras"] == {}
        r = c.post("/kilns/config", json={"cameras": {"a": {"kiln": 1, "hears": None}, "b": {"kiln": 2, "hears": 1}, "c": {"kiln": None, "hears": None}}})
        assert r.status_code == 200 and set(r.json()["config"]["cameras"]) == {"a", "b"} and r.json()["kilns"]["1"]["camera"] == "a"
        assert c.post("/kilns/config", json={"x": 1}).status_code == 400
    assert kilns.load_config(tmp_path / "data" / "kilns.json").main_camera(2) == "b", "после перезапуска выбор помнится"
