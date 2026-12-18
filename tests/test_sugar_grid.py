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
    with pytest.raises(ValueError):
        engine._norm_zone(z, "tray")
    with pytest.raises(ValueError):
        config(cols=100)
