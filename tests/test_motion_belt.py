"""Лента по клеткам (motion_service/motion_belt.py, зона type=belt): настройки, клетки, движение, выходы в ПЛК, эталон пустой ленты."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))

import motion_belt as mb  # noqa: E402
import motion_engine as me  # noqa: E402
import motion_scenarios as ms  # noqa: E402
import server  # noqa: E402

W, H = 640, 840
QUAD = [[20, 20], [620, 20], [620, 820], [20, 820]]          # 600×800 — выпрямление без искажений
BELT_GREY = 60


def belt(**kw):
    return {"id": "b", "type": "belt", "points": QUAD, "cols": 6, "rows": 8, "smooth": 1, "frames_to_on": 2, "frames_to_off": 2,
            "stop_s": 2, "white_mode": "never", **kw}


def cam(zones=None, groups=()):
    return me.normalize_camera({"id": "c1", "url": "x", "proc_fps": 3, "zones": zones or [belt()], "groups": list(groups)})


def texture(seed=1):
    """Волокнистый жом: плавные случайные пятна в несколько точек — перепады яркости есть почти в каждой точке, поток считается."""
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 256, (H + 160, W + 160)).astype(np.float32)
    soft = cv2.GaussianBlur(noise, (0, 0), 2.0)
    return np.clip((soft - soft.mean()) / soft.std() * 35 + 140, 0, 255).astype(np.uint8)


TEX = texture()


def frame(rows_with_pulp=0, shift=0):
    """Кадр: нижние `rows_with_pulp` рядов клеток (из 8) с жомом, сдвинутым вниз на shift точек; остальное — ровная лента."""
    f = np.full((H, W), BELT_GREY, np.uint8)
    if rows_with_pulp:
        y = 820 - 100 * rows_with_pulp
        f[y:820, 20:620] = TEX[y + 100 - shift:920 - shift, 20:620]
    return f


def feed(eng, rows, step, n=6, t0=0.0, bgr=False):
    """n кадров; step — сдвиг жома за кадр (0 — стоит). → (состояние, время последнего кадра)."""
    st, t = None, t0
    for i in range(n):
        g = frame(rows, (i % 8) * step)
        st = eng.process(g, t, np.dstack([g, g, g]) if bgr else None) or st
        t += 1 / 3
    return st, t - 1 / 3


# ── настройки ──
def test_config_defaults():
    z = cam([{"id": "b", "type": "belt", "points": QUAD}])["zones"][0]
    assert (z["cols"], z["rows"], z["fill_on_pct"], z["move_on_pct"], z["white_mode"]) == (12, 16, 10, 5, "auto")
    assert z["out"] is None and z["base"] == {}


@pytest.mark.parametrize("bad", [
    {"points": QUAD[:3]},
    {"points": [[0, 0], [100, 0], [50, 0], [0, 100]]},
    {"cols": 1},
    {"rows": 41},
    {"white_mode": "x"},
    {"off_cells": list(range(48))},
    {"out": {"kind": "holding", "address": 1, "value": "angle"}},
])
def test_config_errors(bad):
    with pytest.raises(ValueError):
        cam([belt(**bad)])


def test_base_of_other_grid_dropped():
    z = cam([belt(base={"color": {"lum": [1] * 4, "grain": [1] * 4}})])["zones"][0]
    assert z["base"] == {}


def test_corners_any_order():
    shuffled = [QUAD[2], QUAD[0], QUAD[3], QUAD[1]]
    assert mb.order_corners(shuffled).tolist() == [[float(x), float(y)] for x, y in QUAD]


def test_rect_size():
    assert mb.rect_size(mb.order_corners(QUAD), 12, 16) == (600, 800)
    wide = mb.order_corners([[0, 0], [1600, 0], [1600, 600], [0, 600]])
    assert mb.rect_size(wide, 16, 12) == (800, 600)


# ── клетки ──
def test_empty_belt():
    st, _ = feed(me.CameraEngine(cam()), 0, 6)
    z = st["zones"][0]
    assert (z["state"], z["bit"], z["fill"], z["fill_pct"]) == (0, 0, 0, 0)
    assert z["cells"] == "0" * 48


def test_standing_pulp():
    st, _ = feed(me.CameraEngine(cam()), 4, 0)
    z = st["zones"][0]
    assert (z["state"], z["bit"], z["fill"]) == (1, 0, 1)
    assert z["fill_pct"] == pytest.approx(50, abs=1) and z["move_pct"] == 0
    assert z["cells"] == "0" * 24 + "1" * 24


def test_moving_pulp():
    st, _ = feed(me.CameraEngine(cam()), 4, 6)
    z = st["zones"][0]
    assert (z["state"], z["bit"], z["fill"], z["stop"]) == (2, 1, 1, 0)
    assert z["move_pct"] > 30 and z["flow"] > 0.3
    assert z["cells"][:24] == "0" * 24 and z["cells"][24:].count("2") > 15


def test_fill_threshold_is_a_setting():
    st, _ = feed(me.CameraEngine(cam([belt(fill_on_pct=20)])), 1, 6)       # занят один ряд из восьми — 12,5 %
    z = st["zones"][0]
    assert z["fill_pct"] == pytest.approx(12.5, abs=0.5)
    assert (z["fill"], z["state"], z["bit"]) == (0, 0, 0), "ниже порога — «нет»"
    st, _ = feed(me.CameraEngine(cam([belt(fill_on_pct=10)])), 1, 6)
    assert st["zones"][0]["fill"] == 1


def test_off_cells_not_counted():
    off = list(range(24))                                    # верхняя половина выключена
    st, _ = feed(me.CameraEngine(cam([belt(off_cells=off)])), 4, 0)
    z = st["zones"][0]
    assert z["fill_pct"] == pytest.approx(100, abs=1) and z["cells"] == "x" * 24 + "1" * 24


def test_stop_after_delay_and_not_when_dead():
    eng = me.CameraEngine(cam())
    st, t = feed(eng, 4, 0, n=4)
    assert st["zones"][0]["stop"] == 0, "2 с ещё не прошли"
    st, t = feed(eng, 4, 0, n=12, t0=t + 1 / 3)
    assert st["zones"][0]["stop"] == 1
    z = eng.dead_state(t + 1, "нет кадров")["zones"][0]
    assert (z["stop"], z["bit"], z["fill"], z["state"], z["fill_pct"], z["cells"]) == (0, 0, 0, 0, 0, "")


def test_dead_before_first_frame():
    z = me.CameraEngine(cam()).dead_state(0.0, "нет связи")["zones"][0]
    assert (z["type"], z["bit"], z["state"], z["cols"], z["rows"]) == ("belt", 0, 0, 6, 8)


def test_reset_forgets_cells():
    eng = me.CameraEngine(cam())
    feed(eng, 4, 6)
    eng.reset()
    b = eng.belts["b"]
    assert not b.pulp.state.any() and b.bit == 0 and b.fill_pct == 0


# ── яркость ──
def white_frame():
    f = frame(0)
    f[420:820, 20:620] = 200                                  # ровное белое пятно без зерна
    return f


@pytest.mark.parametrize("mode,expected", [("never", 0), ("always", 1)])
def test_white_in_bw(mode, expected):
    eng = me.CameraEngine(cam([belt(white_mode=mode)]))
    g = white_frame()
    for i in range(4):
        st = eng.process(g, i / 3, np.dstack([g, g, g]))
    z = st["zones"][0]
    assert z["mode"] == "ir" and z["fill"] == expected


def test_white_auto_bw_yes_bright_color_no():
    g = white_frame()
    eng = me.CameraEngine(cam([belt(white_mode="auto", dark_level=10)]))
    colour = np.dstack([g, g, np.clip(g.astype(int) + 20, 0, 255).astype(np.uint8)])      # цветной кадр, светло
    for i in range(4):
        st = eng.process(g, i / 3, colour)
    assert st["zones"][0]["mode"] == "color" and st["zones"][0]["fill"] == 0, "днём ровный блик — не жом"
    eng = me.CameraEngine(cam([belt(white_mode="auto", dark_level=10)]))
    for i in range(4):
        st = eng.process(g, i / 3, np.dstack([g, g, g]))
    assert st["zones"][0]["fill"] == 1


# ── эталон пустой ленты ──
def test_sample_and_base():
    eng = me.CameraEngine(cam())
    feed(eng, 4, 0)
    s = eng.belt_sample("b", 30)
    assert s["mode"] == "color" and len(s["lum"]) == 48 == len(s["grain"]) and s["frames"] >= 4
    assert eng.belt_sample("нет", 30) is None
    # эталон, снятый с этим же «рисунком», говорит: это и есть пустая лента
    cfg = cam([belt(base={"color": s})])
    st, _ = feed(me.CameraEngine(cfg), 4, 0)
    assert st["zones"][0]["fill_pct"] == 0 and st["zones"][0]["base"] is True


def test_hot_update_keeps_stream():
    old = cam()
    new = cam([belt(fill_on_pct=30, off_cells=[0], out={"kind": "holding", "address": 5, "value": "fill"})])

    class Worker:
        cfg = old

    eng = me.CameraEngine(old)
    feed(eng, 4, 0)
    assert server._hot_update(Worker(), new) is True
    st, _ = feed(eng, 4, 0, n=2, t0=10)
    assert st["zones"][0]["cells"][0] == "x"
    assert tuple(eng.compute_writes(st)[0][:2]) == ("holding", 5), "выход в ПЛК тоже переносится на ходу"
    assert eng.belts["b"].cfg["fill_on_pct"] == 30
    assert server._hot_update(Worker(), cam([belt(cols=8)])) is False, "новая сетка — перезапуск камеры"


# ── выходы ──
@pytest.mark.parametrize("value,moving,standing", [("bit", 1, 0), ("state", 2, 1), ("fill", 50, 50), ("present", 1, 1), ("stop", 0, 1)])
def test_plc_value_choice(value, moving, standing):
    cfg = cam([belt(out={"kind": "holding", "address": 7, "value": value})])
    for step, expected in ((6, moving), (0, standing)):
        eng = me.CameraEngine(cfg)
        st, _ = feed(eng, 4, step, n=14)
        kind, address, val = eng.compute_writes(st)[0][:3]
        assert (kind, address) == ("holding", 7)
        assert val == pytest.approx(expected, abs=1) if value == "fill" else val == expected
    dead = me.CameraEngine(cfg)
    assert dead.compute_writes(dead.dead_state(0.0))[0][2] == 0


def test_seconds_in_minute():
    cfg = cam(groups=[{"id": "g1", "type": "worktimer", "zones": ["b"], "window_s": 60, "scale": 60}])
    eng = me.CameraEngine(cfg)
    st, t = feed(eng, 4, 6, n=90)                               # 30 с идёт
    st, t = feed(eng, 4, 0, n=90, t0=t + 1 / 3)                 # 30 с стоит
    assert 27 <= st["groups"][0]["value"] <= 33
    st, _ = feed(eng, 0, 0, n=120, t0=t + 1 / 3)                # дальше пусто — прежние секунды уходят из окна
    assert st["groups"][0]["value"] <= 3


def test_fill_timer_weighs_seconds_by_load():
    t = me.WorkTimer(60, "fill")
    for i in range(61 * 10 + 1):                               # 61 с по 10 кадров, лента занята наполовину
        v = t.update(100 + i / 10, 0.5)
    assert v == pytest.approx(30)
    for i in range(1, 60 * 10 + 11):                           # минута пустой — всё уходит из окна
        v = t.update(161 + i / 10, 0.0)
    assert v == pytest.approx(0)


def test_fill_timer_alternating_gaps():
    t = me.WorkTimer(60, "fill")
    for i in range(70 * 10):                                   # в каждой секунде 3 кадра из 10 с жомом
        v = t.update(100 + i / 10, 1.0 if i % 10 < 3 else 0.0)
    assert v == pytest.approx(18)


def test_seconds_by_fill():
    group = {"id": "g1", "type": "worktimer", "zones": ["b"], "window_s": 60, "scale": 60, "agg": "fill"}
    eng = me.CameraEngine(cam(groups=[group]))
    st, t = feed(eng, 4, 6, n=240)                             # 80 с идёт, жом на половине ленты
    half = st["zones"][0]["fill_pct"]
    assert st["groups"][0]["value"] == pytest.approx(60 * half / 100, abs=3)
    st, _ = feed(eng, 4, 0, n=210, t0=t + 1 / 3)               # встала: жом на ленте есть, но секунды не копятся
    assert st["zones"][0]["fill_pct"] > 0 and st["groups"][0]["value"] <= 2


def test_fill_only_for_belt_zones():
    zones = [{"id": "m", "type": "motion", "points": [[0, 0], [10, 0], [10, 10]]}]
    with pytest.raises(ValueError, match="лентам"):
        me.normalize_camera({"id": "c", "zones": zones, "groups": [{"id": "g", "type": "worktimer", "zones": ["m"], "agg": "fill"}]})


def test_scenario_signals():
    eng = me.CameraEngine(cam())
    st, _ = feed(eng, 4, 0)
    states = {"c1": {"result": st}}
    src = [{"camera": "c1", "zone": "b"}]
    assert ms.source_bits(src, states, "pulp") == [1]
    assert ms.source_bits(src, states, "state") == [1]
    assert ms.source_bits(src, states, "move") == [0]

@pytest.mark.parametrize("layer,expected", [(0, 62.5), (1, 37.5), (-1, None)])
def test_glass_two_openings(layer, expected):
    labels = np.zeros((8, 6), int)
    labels[:3] = 2
    labels[3:5] = layer
    mask = np.ones_like(labels, bool)
    mask[:, 2:4] = False
    result = mb.glass_reading(labels, mask, labels != 2)
    assert result["surface"] == 62.5
    assert result["juice"] == expected
    mask[:, 4:] = False
    assert mb.glass_reading(labels, mask, labels != 2)["surface"] is None

def test_grid_history_per_camera_and_zone(tmp_path):
    import copy
    from motion_camera import CameraWorker
    from motion_modbus import LinkRegistry

    colors = ["#805311", "#b3a493", "#231a19"]
    cfg = cam([belt(id=z, glass_colors=colors) for z in ("left", "right")])
    def worker(cid, config=cfg):
        return CameraWorker(dict(copy.deepcopy(config), id=cid), {"enable": False}, LinkRegistry(), tmp_path)
    a, b = worker("c1"), worker("c2")
    def add(w, ts, left, right, alive=True):
        w._glass_add(ts, [{"id": z, "glass": {"juice": v}, "fill_pct": 99}
                          for z, v in zip(("left", "right"), (left, right))], alive)
    def series(w):
        return w.history(window_s=60)["glass"]["zones"]
    add(a, 100, 0, 40)
    add(a, 100.2, None, 60)
    add(a, 101, 10, None)
    add(a, 102, None, None)
    add(a, 103, 90, 90, False)
    add(b, 100, 82, 77)
    assert series(a) == {"left": [0, 10, None, None], "right": [50, None, None, None]}
    assert series(b) == {"left": [82], "right": [77]}
    assert "glass" not in a.history()
    edited = copy.deepcopy(a.cfg)
    edited["zones"][0]["off_cells"] = [0]
    assert server._hot_update(a, edited)
    assert series(a) == {"right": [50, None, None, None]}
    assert series(b) == {"left": [82], "right": [77]}
    assert series(worker("c1", edited)) == series(a)
    assert "glass" not in worker("c1", dict(edited, url="another")).history(window_s=60)
    for w in (a, b):
        w.stop()
