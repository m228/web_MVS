"""Новое окно разметки: цвет в окне, признаки «неоднородность» и «сравнить с пустым», клетки внутри произвольного контура."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))

import motion_camera as mc  # noqa: E402
import motion_color  # noqa: E402
import motion_engine as me  # noqa: E402
import motion_fill_trend as ft  # noqa: E402

W, H = 320, 240
BOX = [[60, 60], [260, 60], [260, 180], [60, 180]]
RED = (30, 30, 200)          # BGR
GREY = (90, 90, 90)


def lab_of(bgr):
    return [round(float(v), 2) for v in motion_color.lab_pixels(np.array([[bgr]], np.uint8))[0]]


def zone(**kw):
    return {"id": "z1", "points": BOX, "smooth": 1, "frames_to_on": 1, "frames_to_off": 1, "metric": "diff", **kw}


def cam(*zones, **kw):
    return me.normalize_camera({"id": "c1", "url": "x", "proc_fps": 3, "zones": list(zones), **kw})


def paint(bgr=GREY, share=0.0):
    """Кадр: серое окно, левая доля share окна залита цветом bgr."""
    f = np.full((H, W, 3), GREY, np.uint8)
    if share:
        f[60:181, 60:60 + int(round(200 * share))] = bgr
    return f


def run(cfg, frame, n=6, eng=None):
    eng = eng or me.CameraEngine(cfg)
    st = None
    for i in range(n):
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        st = eng.process(g, i / 3, frame) or st
    return eng, st


def color(**kw):
    return {"samples": [lab_of(RED)], "tol": 12, "on": 20, "off": 16, **kw}


def test_old_zone_gets_no_new_keys():
    z = cam(zone())["zones"][0]
    assert not {"color", "color_out", "shape", "empty"} & set(z)


def test_color_only_zone():
    cfg = cam(zone(motion=False, color=color(), shape="rect", color_out={"kind": "holding", "address": 7}, out={"kind": "coil", "address": 1}))
    z = cfg["zones"][0]
    assert z["shape"] == "rect" and z["color"]["samples"]
    eng, st = run(cfg, paint(RED, 0.5))
    s = st["zones"][0]
    assert s["color_pct"] == pytest.approx(50, abs=2) and s["color_bit"] == 1 and s["bit"] == 1
    assert s["flow"] == s["diff"] == pytest.approx(s["color_pct"], abs=0.1)         # цвет идёт в тренды
    w = {(x[0], x[1]): x[2] for x in eng.compute_writes(st)}
    assert w[("holding", 7)] == pytest.approx(50, abs=2) and w[("coil", 1)] == 1
    _, st = run(cfg, paint(RED, 0.05))
    assert st["zones"][0]["bit"] == 0


def test_zone_without_anything_is_rejected():
    with pytest.raises(ValueError):
        cam(zone(motion=False))


def test_color_counts_only_when_present():
    cfg = cam(zone(motion=False, fill_metric="lum", fill_on=150, fill_off=140, fill_smooth=1, fill_frames=1, color=color()))
    _, st = run(cfg, paint(RED, 1.0))            # красное, но темнее порога «есть»
    s = st["zones"][0]
    assert s["fill"] == 0 and s["color_pct"] == 0 and s["color_bit"] == 0


def test_color_address_collision_is_seen():
    cfg = me.normalize_config({"modbus": {"enable": True}, "cameras": [
        {"id": "c1", "url": "x", "enabled": True, "zones": [zone(motion=False, color=color(), color_out={"kind": "holding", "address": 5})]}]})
    assert any("цвет" in str(w[4]) for w in me._plc_writers(cfg))


def test_rough_sign():
    cfg = cam(zone(motion=False, fill_metric="rough", fill_on=20, fill_off=10, fill_smooth=1, fill_frames=1))
    _, st = run(cfg, paint())
    assert st["zones"][0]["rough"] < 1 and st["zones"][0]["bit"] == 0
    noisy = np.dstack([np.random.default_rng(1).integers(0, 256, (H, W)).astype(np.uint8)] * 3)
    _, st = run(cfg, noisy)
    assert st["zones"][0]["rough"] > 20 and st["zones"][0]["bit"] == 1


def test_empty_sample_and_compare():
    worker = mc.CameraWorker.__new__(mc.CameraWorker)
    import threading
    worker._lock, worker._frame = threading.Lock(), paint()
    got = worker.window_sample(BOX, [W, H], "empty")
    assert len(got["empty"]["g"]) == motion_color.EMPTY_N ** 2
    cfg = cam(zone(motion=False, fill_metric="empty", fill_on=got["fill_on"], fill_off=got["fill_off"], fill_smooth=1, fill_frames=1, empty=got["empty"]))
    eng, st = run(cfg, paint())
    assert st["zones"][0]["empty"] < 2 and st["zones"][0]["bit"] == 0
    _, st = run(cfg, paint((230, 230, 230), 0.6))
    assert st["zones"][0]["empty"] > 20 and st["zones"][0]["bit"] == 1
    _, st = run(cfg, np.clip(paint().astype(int) + 40, 0, 255).astype(np.uint8))     # общий свет вырос — это не предмет
    assert st["zones"][0]["bit"] == 0
    worker._frame = paint(RED, 1.0)
    assert worker.window_sample(BOX, [W, H], "color")["lab"] == pytest.approx(lab_of(RED), abs=0.5)


def test_empty_without_snapshot_makes_no_decision():
    cfg = cam(zone(motion=False, fill_metric="empty", fill_on=12, fill_off=9))
    _, st = run(cfg, paint((230, 230, 230), 1.0))
    assert st["zones"][0]["fill"] is None and st["zones"][0]["bit"] == 0


def test_belt_outline_switches_off_outer_cells():
    tri = [[60, 180], [160, 60], [260, 180]]
    cfg = cam({"id": "b", "type": "belt", "points": BOX, "outline": tri, "cols": 8, "rows": 6, "color": color()})
    eng, st = run(cfg, paint(RED, 1.0))
    s = st["zones"][0]
    assert s["cells"][0] == "x" and s["cells"][7] == "x" and s["cells"][8 * 5 + 3] != "x"
    assert 0 < s["cells"].count("x") < 48
    assert "color_pct" in s


def _worker(frame):
    import threading
    w = mc.CameraWorker.__new__(mc.CameraWorker)
    w._lock, w._frame = threading.Lock(), frame
    return w


def test_preview_shows_share_mask_and_difference():
    w = _worker(paint())
    snap = w.window_sample(BOX, [W, H], "empty")["empty"]
    assert snap["ts"] > 0 and snap["thumb"] and snap["ir"] is True          # серый кадр — как ч/б камера
    w._frame = paint(RED, 0.5)
    r = w.window_sample([[p[0] * 2, p[1] * 2] for p in BOX], [W * 2, H * 2], "preview", color={"samples": [lab_of(RED)], "tol": 12}, empty=snap)
    assert r["color_pct"] == pytest.approx(50, abs=2) and r["mask"] and r["ir"] is False
    assert r["empty"] > 3 and {"tex", "lum", "rel", "rough"} <= set(r)        # красное по серой яркости близко к фону: разница мала
    assert r["box"] == pytest.approx([120, 120, 402, 242], abs=3)           # в точках кадра разметки
    bare = w.window_sample(BOX, [W, H], "preview")
    assert "color_pct" not in bare and "empty" not in bare


def test_snapshot_notes_survive_config():
    snap = _worker(paint()).window_sample(BOX, [W, H], "empty")["empty"]
    z = cam(zone(motion=False, fill_metric="empty", empty=snap))["zones"][0]
    assert z["empty"]["ts"] == snap["ts"] and z["empty"]["ir"] is True and z["empty"]["thumb"] == snap["thumb"]
    old = {"g": snap["g"], "ring": snap["ring"]}                             # снимок прежней версии — без приписок
    assert set(cam(zone(motion=False, fill_metric="empty", empty=old))["zones"][0]["empty"]) == {"g", "ring"}
    bad = dict(snap, thumb="<img onerror=1>")
    assert "thumb" not in cam(zone(motion=False, fill_metric="empty", empty=bad))["zones"][0]["empty"]
    assert me.preview_args({"empty": snap, "color": color()})["color"]["tol"] == 12
    with pytest.raises(ValueError):
        me.preview_args({"color": color(tol=999)})


def _watch(seconds, w=None, t0=0.0, empty=None, diff=1.0, fill=0, ring=100.0, ir=False):
    w = w or motion_color.EmptyWatch()
    e = empty or {"ring": 100.0, "ir": False}
    for i in range(int(seconds) + 1):
        w.step(t0 + i, e, diff, fill, 9.0, ring, ir)
    return w


def test_empty_watch_reasons():
    assert _watch(3600).warn == ""
    assert "налёт" in _watch(700, diff=8.0).warn                             # пустое окно уползло к порогу
    assert _watch(300, diff=8.0).warn == ""                                  # мало наблюдали — молчим
    assert _watch(3600, diff=40.0, fill=1).warn == ""                        # материал лежит час — это не старый снимок
    assert "без перерыва" in _watch(motion_color.WATCH_STUCK_S + 10, diff=40.0, fill=1).warn
    assert "режиме" in _watch(70, ir=True).warn and _watch(30, ir=True).warn == ""
    assert "свет" in _watch(70, ring=30.0).warn
    w = _watch(70, ir=True)
    assert _watch(5, w=w, t0=100.0).warn == ""                               # камера вернулась в тот же режим


def test_empty_warn_reaches_state(monkeypatch):
    monkeypatch.setattr(motion_color, "WATCH_HOLD_S", 1.0)
    snap = _worker(paint()).window_sample(BOX, [W, H], "empty")["empty"]     # снимок ч/б
    cfg = cam(zone(motion=False, fill_metric="empty", fill_on=12, fill_off=9, fill_smooth=1, fill_frames=1, empty=snap))
    coloured = paint((200, 60, 60), 1.0)
    _, st = run(cfg, coloured, n=12)
    assert "режиме" in st["zones"][0]["empty_warn"]


def test_color_trend_and_record_columns(tmp_path):
    import time
    import motion_store as ms
    cfg = cam(zone(motion=False, fill_metric="empty", color=color()))
    _, st = run(cfg, paint(RED, 0.5))
    zs = mc.CameraWorker._color_zones(st["zones"])
    assert zs["z1"][0] == pytest.approx(0, abs=0.1) or zs["z1"][0] == pytest.approx(50, abs=2)
    t = ft.FillTrend()
    t.add(1000.0, {"z1": (42.0, 0.0, 0.0, 1)}, True)
    assert t.stats(600, now=1000.0)["z1"]["tex"]["max"] == 42.0
    s = ms.MotionStore(tmp_path / "motion.db")
    try:
        t0 = time.time() - 100.0
        rid = s.rec_start("c1", ["z1", "z2"], {"z1"}, t0, {"z1": ["empty", "color"]})
        s.rec_add("c1", t0 + 1, 1, "ok", {"z1": {"flow": 0, "diff": 0, "bit": 1, "tex": 1.0, "lum": 2.0, "rel": 0.0, "fill": 1, "alt": 33.5, "col": 42.0, "cbit": 1},
                                          "z2": {"flow": 1, "diff": 2, "bit": 0}})
        s.rec_add("c1", t0 + 2, None, "событие", {})
        run_ = next(r for r in s.runs() if r["id"] == rid)
        lines = s.export_run_csv(run_).decode("utf-8-sig").splitlines()
        assert lines[0] == "time;z1_flow;z1_diff;z1_bit;z1_tex;z1_lum;z1_rel;z1_fill;z1_empty;z1_color;z1_color_bit;z2_flow;z2_diff;z2_bit;alive;status"
        assert lines[1].split(";")[8:11] == ["33.5", "42.0", "1"]
        assert len(lines[2].split(";")) == len(lines[0].split(";"))
        s.purge_raw(t0 + 10_000)
        assert s._c.execute("SELECT COUNT(*) FROM rec_x").fetchone()[0] == 0
    finally:
        s.close()


def test_fill_trend_keeps_new_sign():
    t = ft.FillTrend()
    t.add(1000.0, {"z": (1.0, 2.0, 0.0, 1, 33.0)}, True)
    t.add(1002.0, {"z": (1.0, 2.0, 0.0, 1, 35.0)}, True)
    assert t.history(60)["zones"]["z"]["empty"] == [33.0, 35.0]
    assert t.stats(600, now=1002.0)["z"]["rough"]["max"] == 35.0
