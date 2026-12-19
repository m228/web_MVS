"""Surface colour and empty-tray reference, without cameras."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))
import motion_engine as engine


def config(**settings):
    return engine._norm_zone(dict(id="s1", motion=False, fill_metric="empty",
                                  points=[[0, 0], [99, 0], [99, 59], [0, 59]],
                                  empty=dict(g=[135] * 1024), sugar=settings), "tray")


def measure(image, **settings):
    zone = engine.ZoneRT(config(**settings), (100, 60), (100, 60))
    zone.step_color(image, 0)
    return zone.sugar


def test_empty_white_and_local_clump():
    frame = np.full((60, 100, 3), 135, np.uint8)
    empty = measure(frame)
    assert empty["fill"] == 0 and empty["score"] is None and empty["yellow"] is None
    frame[:20, :20] = (120, 166, 178)
    local = measure(frame)
    assert local["score"] is None and local["spots"] == 1
    assert local["cells"] == "2" + "0" * 14
    frame[:] = (211, 214, 215)
    white = measure(frame)
    assert white["score"] < 15 and white["fill"] == 100 and not white["spots"]
    assert measure(None) is None


def test_threshold_does_not_change_fill_or_colour():
    frame = np.full((60, 100, 3), (150, 167, 174), np.uint8)
    a, b = measure(frame), measure(frame, yellow=40)
    assert a["spots"] == 15 and b["spots"] == 0
    assert a["b"] == b["b"] and a["fill"] == b["fill"] == 100
    assert measure(frame, cols=10, rows=4)["cells"] == "2" * 40


def test_reference_and_limits():
    z = config()
    assert engine._norm_zone(z, "tray")["sugar"] == z["sugar"]
    del z["empty"]
    assert "empty" not in engine._norm_zone(z, "tray")
    with pytest.raises(ValueError):
        config(cols=100)


def test_colour_without_tray_and_spatial_calibration():
    import motion_color
    frame = np.full((60, 100, 3), (190, 210, 218), np.uint8)
    frame[:, :50] = (180, 182, 180)
    white = motion_color.sugar_white(frame, np.ones(frame.shape[:2], bool))
    z = config(white=white)
    del z['empty']
    zone = engine.ZoneRT(engine._norm_zone(z, 'tray'), (100, 60), (100, 60))
    zone.step_color(frame, 0)
    assert zone.sugar['fill'] is None and zone.sugar['spots'] == 0
    assert zone.sugar['score'] < 10
    frame[:20, :20] = (90, 160, 185)
    zone.step_color(frame, 0)
    assert zone.sugar['spots'] >= 1
    assert measure(np.full_like(frame, 210), white=white)['fill'] == 100
    with pytest.raises(ValueError):
        config(white={'b': [1]})


def test_trace_never_hides_new_clump_or_full_tray():
    frame = np.full((60, 100, 3), 135, np.uint8)
    z = engine.ZoneRT(config(cols=10, rows=10), (100, 60), (100, 60))
    for t in range(7):
        z.step_color(frame, 0, t)
    frame[:6, :10] = (100, 190, 220)
    z.step_color(frame, 0, 7)
    assert z.sugar['spots'] == 1
    frame[:, :18] = 210
    for t in range(8, 15):
        z.step_color(frame, 0, t)
    assert 15 < z.sugar['raw_fill'] < 21 and z.sugar['fill'] == 0
    assert z.sugar['zero'] and z.sugar['yellow'] is None
    frame[:6, -10:] = (100, 190, 220)
    z.step_color(frame, 0, 15)
    assert z.sugar['spots'] == 1
    frame[:] = 210
    z.step_color(frame, 0, 16)
    assert z.sugar['fill'] == 100 and not z.sugar['zero']


def test_sugar_archive(tmp_path):
    import juice_base
    image = np.full((60, 100, 3), 210, np.uint8)
    rows = juice_base.sugar_rows({'zones': [{'id': 's1', 'sugar': measure(image)}]})
    shot = juice_base.save(tmp_path, 'cam', 1700000000, image, [], rows)
    assert shot.exists()
    csv = (shot.parent / 'sugar.csv').read_text(encoding='utf-8-sig')
    assert 'raw_fill,fill,zero' in csv and shot.name in csv and '100.0' in csv


def test_presence_uses_grid_not_brightness_and_resets():
    cfg = config(auto_zero=False)
    assert (cfg["fill_on"], cfg["fill_off"]) == (30, 15)
    cfg.update(fill_frames=2, fill_on=35, fill_off=10)
    z = engine.ZoneRT(engine._norm_zone(cfg, "tray"), (100, 60), (100, 60))
    assert z.fill_hys.on == 35
    frame = np.full((60, 100, 3), 135, np.uint8)

    def sample(width):
        frame[:] = 135
        frame[:, :width] = 220
        gray = frame[:, :, 0]
        return z.step_color(frame, z.step(gray, gray, .3))

    assert [sample(25) for _ in range(3)] == [0, 0, 0]
    assert [sample(40), sample(40), sample(25)] == [0, 1, 1]
    assert [sample(5), sample(5)] == [1, 0]
    sample(60)
    z.step_color(None, 0)
    assert z.fill is None and sample(60) == 0
    del cfg["empty"]
    z = engine.ZoneRT(cfg, (100, 60), (100, 60))
    assert sample(100) == 0 and z.fill is None and z.sugar["fill"] is None


def test_sugar_history_skips_unknown():
    from motion_camera import CameraWorker
    from motion_fill_trend import FillTrend
    worker = CameraWorker.__new__(CameraWorker)
    worker._sugar = FillTrend()
    for ts, pct in enumerate([None, 0, 82, None]):
        worker._sugar_add(ts, [dict(id="s1", sugar=dict(fill=pct), fill=None if pct is None else int(pct > 30))], True)
    history = worker._sugar.history(60)["zones"]["s1"]
    assert history["tex"] == [None, 0, 82, None]
    assert history["fill"] == [None, 0, 1, None]


def test_sugar_export_and_retention(tmp_path):
    import time
    import sqlite3
    import zipfile
    import camera_pack
    from motion_store import MotionStore
    folder = tmp_path / "motion_service" / "data"
    folder.mkdir(parents=True)
    s = MotionStore(folder / "motion.db")
    t = time.time() - 60
    try:
        s.rec_start("cam", ["s1"], {"s1"}, t, {"s1": ["empty", "sugar"]})
        for i, pct in enumerate([None, 0, 82.1]):
            s.rec_add("cam", t + i + 1, 1, "ok", {"s1": dict(sugar=dict(fill=pct, score=12, b=2, spots=3))})
        s.rec_add("cam", t + 5, None, "lost", {})
        lines = s.export_run_csv(s.runs()[0]).decode("utf-8-sig").splitlines()
        idx = lines[0].split(";").index("s1_sugar_fill")
        assert [row.split(";")[idx] for row in lines[1:]] == ["", "0.0", "82.1", ""]
        assert len({len(row.split(";")) for row in lines}) == 1
        pack = camera_pack.CameraPack(tmp_path, "cam", lambda: "")
        pack.out_dir.mkdir(parents=True, exist_ok=True)
        pack._build(tmp_path / "out.zip", t, t + 6, ({"metrics"}, "cam", None))
        with zipfile.ZipFile(tmp_path / "out.zip") as archive:
            archive.extract("camera.sqlite", tmp_path)
        db = sqlite3.connect(tmp_path / "camera.sqlite")
        try:
            assert db.execute("SELECT fill,score,spots FROM rec_sugar ORDER BY ts").fetchall() == [
                (None, 12, 3), (0, 12, 3), (82.1, 12, 3)]
        finally:
            db.close()
        s.purge_raw(t + 100)
        assert not s._c.execute("SELECT * FROM rec_sugar").fetchall()
    finally:
        s.close()


@pytest.mark.parametrize("kind", ["sugar_empty", "sugar_white"])
def test_sugar_references_require_live_frame(kind):
    import threading
    from motion_camera import CameraWorker
    w = CameraWorker.__new__(CameraWorker)
    w._lock = threading.Lock()
    w._frame = np.full((60, 100, 3), 205, np.uint8)
    w._connected = True
    w._state = dict(alive=True)
    w._pub_mono = None
    def capture():
        return w.window_sample(config()["points"], [100, 60], kind)
    ref = capture()[kind.split("_")[1]]
    assert ref["thumb"] and ref["ts"]
    if kind == "sugar_white":
        assert config(white=ref)["sugar"]["white"] == ref
    w._state["corrupt"] = True
    with pytest.raises(ValueError):
        capture()
    w._state["corrupt"] = False
    w._connected = False
    with pytest.raises(ValueError):
        capture()
    w._connected = True
    w._stale = lambda: True
    with pytest.raises(ValueError):
        capture()
