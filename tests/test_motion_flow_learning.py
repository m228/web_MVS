"""Обучение по фону на тех же парах кадров, что и зоны движения."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))
import motion_engine as me


def setup_learning():
    zones = [{"id": name, "smooth": n, "points": [[x, 0], [x+29, 0], [x+29, 60], [x, 60]]}
             for name, x, n in [("left", 0, 3), ("right", 90, 5)]]
    engine = me.CameraEngine(me.normalize_camera({"id": "test", "zones": zones, "frame_size": [120, 64]}))
    engine.process(np.zeros((64, 120), np.uint8), 0)
    return engine, {"action": "start", "duration": 30, "token": "test-token", "zones": ["left", "right"],
                    "size": [120, 64], "points": [[40, 4], [76, 4], [76, 60], [40, 60]]}


@pytest.mark.parametrize("loop", [False, True])
def test_background_pairing(monkeypatch, loop):
    engine, req = setup_learning()
    now = [0]
    monkeypatch.setattr(me.time, "monotonic", lambda: now[0])
    engine.learn_flow(req)
    # Одинаковая метрика везде выявит разное сглаживание фона и рабочих зон.
    monkeypatch.setattr(me, "flow_metric", lambda *args: float(now[0]))
    for i in range(1, 30):
        if loop and i == 16:
            engine.reset(file_loop=True)
        now[0] = i
        engine.process(np.zeros((64, 120), np.uint8), i, fresh=i != 12)
    now[0] = 30
    samples = engine.learn_flow(dict(req, action="status"))["samples"]
    assert [len(s["bg"]) for s in samples] == ([23, 19] if loop else [26, 24])
    assert all(s["bg"] == s["move"] for s in samples)
    assert len(engine.cfg["zones"]) == len(engine.zones) == 2
    engine.learn_flow(dict(req, action="cancel"))
    assert engine.flow_learning is None


def test_background_checks():
    engine, req = setup_learning()
    for change in ({"zones": []}, {"duration": 0}, {"size": [1, 1]}, {"points": [[0, 0]]*3},
                   {"zones": ["left"], "points": [[90, 0], [118, 0], [118, 60], [90, 60]]}):
        with pytest.raises(ValueError):
            engine.learn_flow(dict(req, **change))
    engine.learn_flow(req)
    with pytest.raises(ValueError):
        engine.learn_flow(dict(req, token="another-session"))
    with pytest.raises(ValueError):
        engine.learn_flow(dict(req, action="cancel", token="another-session"))
    engine.flow_learning.start -= 31
    with pytest.raises(ValueError):
        engine.learn_flow(dict(req, action="status"))
    engine.reset()
    assert engine.flow_learning is None
