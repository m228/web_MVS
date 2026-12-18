"""Automatic grid gauge and window membership changes."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))
import motion_engine as me
from motion_glass import LevelTransition, WindowGauge


def test_drop_and_return_while_level_moves():
    t = LevelTransition()
    assert t.update([58, 83, 78], 0) == 73
    assert t.update([None, 83, 78], .2) == 73
    assert t.update([71, 83, 78], .4) == pytest.approx(73.9375)
    assert t.update([61, 73, 68], 1.2) == pytest.approx(66.1041666667)
    assert t.update([61, 73, 68], 2.0) == pytest.approx(202/3)
    assert t.update([None, 70, 65], 2.2) == pytest.approx(202/3-3)
    assert t.update([None, 70, 65], 4) == 67.5


def test_no_stale_level_or_false_zero():
    t = LevelTransition()
    assert t.update([None, 0, None], 0) == 0
    assert t.update([None, None, 80], .2) == 80
    assert t.update([None]*3, .4) is None
    assert t.update([20, 40, None], .6) == 30
    assert t.update([None, 50, 70], .8) == 40


def grid():
    mask = np.ones((10, 10), bool)
    mask[:, [2,3,6,7]] = False
    return mask


def frame():
    f = np.full((240, 200, 3), (24, 26, 33), np.uint8)
    for i, bgr in enumerate([(30, 54, 95), (28, 79, 125), (29, 65, 110)]):
        f[60+5*i:, i*80:i*80+40] = bgr
    return f


def test_palette_and_gap():
    g = WindowGauge(grid())
    for i in range(606):
        r = g.update(frame(), i/5)
    assert r['elapsed'] == 120 and not g.samples
    assert len({c[0] for c in r['colors']}) == 3
    assert 70 <= r['juice'] <= 80
    assert r['juice'] == pytest.approx(sum(r['windows'])/3, abs=.1)
    json.dumps(r, allow_nan=False)
    assert g.update(frame(), 125)['juice'] is None


def test_mask_and_missing_boundaries():
    mask = grid()
    mask[2:6,:2] = False
    g = WindowGauge(mask)
    for i in range(40):
        r = g.update(frame(), i/5)
    assert r['windows'][0] is None
    assert r['juice'] == pytest.approx(sum(r['windows'][1:])/2, abs=.1)
    for shade in (0, 100, 255):
        for i in range(10):
            r = g.update(np.full_like(frame(), shade), 10+shade+i/5)
        assert r['juice'] is None
    assert WindowGauge(np.zeros_like(mask)).update(frame(), 0)['juice'] is None


@pytest.mark.parametrize('auto', [True, False])
def test_engine_auto_and_manual(auto):
    z = dict(id='b', type='belt', points=[[0,0],[199,0],[199,239],[0,239]],
             cols=10, rows=10, off_cells=np.flatnonzero(~grid()).tolist(),
             glass_colors=['#72431c','#b3a493','#211a18'], glass_auto=auto)
    cfg = me.normalize_camera(dict(id='cam', url='x', zones=[z]))
    eng = me.CameraEngine(cfg)
    f = frame()
    gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    for i in range(12):
        state = eng.process(gray, i/5, f)
    zone = state['zones'][0]
    assert zone['value'] == zone['glass']['juice']
    assert 60 < zone['value'] < 90
    if auto:
        assert len(zone['glass']['windows']) == 3
        cfg['zones'][0]['off_cells'] = []
        assert eng.process(gray, 2.4, f)['zones'][0]['glass']['juice'] is None
    else:
        assert 'windows' not in zone['glass']




def test_repeated_loss_does_not_accumulate_bias():
    t = LevelTransition()
    burst = [[20,50,None],[None,50,80],[None,50,20],[20,50,None]]
    for k, windows in enumerate(burst*50):
        assert t.update(windows, k/5) == pytest.approx(35)
    assert t.update([30,60,None], 42) == 45


def test_slow_camera_and_late_juice():
    g = WindowGauge(grid(), interval=5)
    for i in range(26):
        r = g.update(np.zeros_like(frame()), 5*i)
        assert r['juice'] is None
    for i in range(26, 34):
        r = g.update(frame(), 5*i)
    assert r['elapsed'] == 120
    assert 70 <= r['juice'] <= 80


def test_partial_row_ignores_only_masked_pixels():
    mask = grid()
    mask[2,0] = False
    g = WindowGauge(mask)
    f = frame()
    f[48:72,:20] = 255
    for i in range(8):
        result = g.update(f, i/5)
    assert result['windows'][0] is not None
    assert np.isfinite(g.strips(f)).all()


def test_shared_change_and_dropout():
    t = LevelTransition()
    assert t.update([58, 83, 78], 0) == 73
    assert t.update([None, 83, 78], .2) == pytest.approx(73)
    assert t.update([None, 70, 65], .4) == pytest.approx(60.9375)
    assert t.update([None, 70, 65], 1.8) == pytest.approx(67.5)


@pytest.mark.parametrize("level,text", [(None,"grid1 --"), (0.0,"grid1 0.0%"), (73.6,"grid1 73.6%")])
def test_shot_uses_actual_juice(monkeypatch, level, text):
    import threading
    from types import SimpleNamespace
    from motion_camera import CameraWorker

    z = dict(id="grid1", type="belt", points=[[0,0],[199,0],[199,239],[0,239]],
             glass_colors=["#72431c","#b3a493","#211a18"])
    state = dict(alive=True, zones=[dict(id="grid1", type="belt", flow=1., diff=93., bit=1,
                                         glass=dict(juice=level))])
    worker = SimpleNamespace(_current=lambda: (state, [], False), _lock=threading.Lock(),
                             _frame=frame(), _stamps=[], _connected=True, _error=None, _decoder="test",
                             cfg={"name":"sample", "zones":[z]}, id="cam")
    labels = []
    monkeypatch.setattr(cv2, "putText", lambda image, label, *a, **kw: labels.append(label))
    photo = CameraWorker.shot(worker)
    assert photo["jpeg"] and text in labels
    assert photo["info"]["zones"]["grid1"]["juice"] == level


@pytest.mark.parametrize("height", [10, 15, 20, 25, 30, 40, 50, 60, 70, 75, 80, 85, 90, 95])
def test_known_liquid_height(height):
    g = WindowGauge(grid())
    f = np.full((240, 200, 3), (24, 26, 33), np.uint8)
    for i, bgr in enumerate([(30, 54, 95), (28, 79, 125), (29, 65, 110)]):
        f[round(240-height*2.4):, i*80:i*80+40] = bgr
    for k in range(24):
        r = g.update(f, k/3)
    assert r["juice"] == pytest.approx(height, abs=1.3)
    if height in (25, 50, 75):
        assert r["windows"] == [height]*3
