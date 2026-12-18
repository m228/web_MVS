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
