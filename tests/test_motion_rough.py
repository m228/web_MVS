"""«Сок есть / пусто» по неоднородности в кружке стакана (зона clarity, поля rough_*).

Кадры синтетические. Пустой стакан — видно сухое дно: крупнозернистый осадок и тень; стакан с соком — ровная заливка + шум сжатия, на нём блик и край
стенки. Пороги подобраны на роликах пустых стаканов (22.11, 04.12) и полных (19.11, 05.12), см. tasks/todo_juice-rough.md.
"""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

MS = Path(__file__).resolve().parent.parent / "motion_service"
sys.path.insert(0, str(MS))

import motion_engine as me  # noqa: E402

W, H = 640, 360
CENTERS = [(120 + 120 * i, 180) for i in range(4)]
BASE = (60, 110, 150)           # BGR: светлый жёлто-бурый — осадок или мутный сок


def cfg_for(**over):
    zs = [{"id": "g%d" % (i + 1), "name": "Стакан %d" % (i + 1), "type": "clarity", "center": list(c), "radius": 30, "smooth_s": 0, "hold_s": 0, "scale": 2,
           "rough_on": True, "out": {"kind": "holding", "address": 70 + i}, **over.get("zone", {})} for i, c in enumerate(CENTERS)]
    c = {"id": "juice", "url": "x", "frame_size": [W, H], "proc_fps": 2, "zones": zs, "clarity_refs": "own"}
    return me.normalize_camera(c)


class Scene:
    """Кадры: круги цвета BASE и шум сжатия; dry — номера кругов, где видно шершавое дно; glare — где блик и край стенки на ровном соке."""

    def __init__(self, dry=(), glare=(), noise=2, seed=3):
        self.dry, self.glare, self.noise = set(dry), set(glare), noise
        self.rng = np.random.default_rng(seed)
        tex = cv2.GaussianBlur(self.rng.normal(0, 1, (H, W)).astype(np.float32), (0, 0), 1.2)
        self.tex = tex / tex.std() * 30.0

    def frame(self):
        img = np.full((H, W, 3), (20, 22, 24), np.float32)
        for i, (cx, cy) in enumerate(CENTERS):
            cv2.circle(img, (cx, cy), 30, BASE, -1)
            if i in self.dry:
                sq = (slice(cy - 30, cy + 31), slice(cx - 30, cx + 31))
                img[sq] += self.tex[sq][:, :, None]
            if i in self.glare:
                cv2.circle(img, (cx + 8, cy - 8), 4, (255, 255, 255), -1)
                cv2.ellipse(img, (cx, cy), (19, 19), 0, 20, 110, (10, 10, 10), 3)
        img += self.rng.normal(0, self.noise, img.shape)
        return np.clip(img, 0, 255).astype(np.uint8)


def feed(eng, scene, seconds, t0=0.0, dt=0.5):
    st = None
    t = t0
    for _ in range(int(seconds / dt)):
        img = scene.frame()
        st = eng.process(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), t, img) or st
        t += dt
    return st, t


def z(st, zid):
    return next(q for q in st["zones"] if q["id"] == zid)


def test_defaults_and_validation():
    c = cfg_for(zone={"rough_on": False})["zones"][0]
    assert c["rough_on"] is False and (c["rough_hi"], c["rough_lo"]) == (me.CLARITY_ROUGH_HI, me.CLARITY_ROUGH_LO) == (10.0, 7.0)
    assert (c["rough_smooth_s"], c["rough_hold_s"]) == (me.CLARITY_ROUGH_SMOOTH_S, me.CLARITY_ROUGH_HOLD_S)
    with pytest.raises(ValueError):
        cfg_for(zone={"rough_hi": 7.0, "rough_lo": 7.0})


def test_old_motion_settings_turn_into_roughness_with_new_thresholds():
    """Конфиг с прежним «пусто по движению»: включённость переносим, пороги движения (другая шкала) и окна отбрасываем."""
    raw = {"id": "j", "name": "j", "type": "clarity", "center": [100, 100], "radius": 30, "scale": 2,
           "mv_on": True, "mv_hi": 16.95, "mv_lo": 14.06, "mv_win_s": 10, "mv_hold_s": 99}
    c = me.normalize_camera({"id": "c", "url": "x", "zones": [raw]})["zones"][0]
    assert c["rough_on"] is True and (c["rough_hi"], c["rough_lo"], c["rough_hold_s"]) == (10.0, 7.0, 30.0)
    assert not any(k.startswith("mv_") for k in c)
    off = me.normalize_camera({"id": "c", "url": "x", "zones": [dict(raw, rough_on=False)]})["zones"][0]
    assert off["rough_on"] is False                     # новое поле главнее старого


def test_dry_bottom_is_empty_and_smooth_juice_is_not():
    eng = me.CameraEngine(cfg_for())
    st, _ = feed(eng, Scene(dry=(0, 2)), 40)
    assert [z(st, "g%d" % i)["juice"] for i in (1, 2, 3, 4)] == [0, 1, 0, 1]
    assert z(st, "g1")["empty"] and not z(st, "g2")["empty"]
    assert z(st, "g2")["rough"] < me.CLARITY_ROUGH_LO < me.CLARITY_ROUGH_HI < z(st, "g1")["rough"]


def test_glare_and_wall_edge_do_not_make_juice_empty():
    """Блик и край стенки занимают мало точек круга: медиана перепадов их не замечает (сумма или разброс заметили бы)."""
    eng = me.CameraEngine(cfg_for())
    st, _ = feed(eng, Scene(glare=(1,)), 40)
    a = z(st, "g2")
    assert a["juice"] == 1 and a["rough"] < me.CLARITY_ROUGH_LO


def test_empty_gates_turbidity_and_plc_writes_zero():
    eng = me.CameraEngine(cfg_for())
    st, _ = feed(eng, Scene(dry=(0,)), 40)
    a = z(st, "g1")
    assert a["empty"] and a["turb"] == 0.0 and a["flow"] == 0.0 and a["valid"] is False and a["bit"] == 0 and a["level_name"] == "empty"
    w = dict((addr, v) for _, addr, v in eng.compute_writes(st))
    assert w[70] == 0                                   # пустой стакан: 0 (решение Макса), а не 65535 «нет данных»
    assert a["diff"] == a["rough"] > me.CLARITY_ROUGH_HI   # в историю (diff) уходит неоднородность


def test_off_by_default_keeps_old_behaviour():
    eng = me.CameraEngine(cfg_for(zone={"rough_on": False}))
    st, _ = feed(eng, Scene(dry=(0,)), 40)
    a = z(st, "g1")
    assert a["juice"] is None and a["empty"] is False and a["rough"] == 0.0
    assert dict((addr, v) for _, addr, v in eng.compute_writes(st))[70] == me.CLARITY_NO_DATA     # нет эталонов — по-прежнему 65535


def test_hold_delays_change_both_ways():
    eng = me.CameraEngine(cfg_for(zone={"rough_hold_s": 30}))
    st, t = feed(eng, Scene(dry=(1,)), 30)                  # пусто: первое значение берём сразу
    assert z(st, "g2")["empty"]
    st, t = feed(eng, Scene(), 30, t0=t)                    # сок вернулся, но выдержка ещё не прошла (медиана 20 с + 30 с)
    assert z(st, "g2")["empty"]
    st, t = feed(eng, Scene(), 30, t0=t)
    assert z(st, "g2")["juice"] == 1
    st, t = feed(eng, Scene(dry=(1,)), 25, t0=t)
    assert z(st, "g2")["juice"] == 1
    st, t = feed(eng, Scene(dry=(1,)), 35, t0=t)
    assert z(st, "g2")["empty"]


def test_between_thresholds_state_does_not_change():
    eng = me.CameraEngine(cfg_for(zone={"rough_hold_s": 0, "rough_smooth_s": 0}))
    st, t = feed(eng, Scene(dry=(1,)), 5)
    r = z(st, "g2")["rough"]
    eng.clarity["g2"].cfg.update(rough_hi=r + 20.0, rough_lo=r - 5.0)       # значение оказалось между порогами
    st, _ = feed(eng, Scene(dry=(1,)), 5, t0=t)
    assert z(st, "g2")["empty"] and not z(st, "g1")["empty"]


def test_reset_forgets_state():
    eng = me.CameraEngine(cfg_for())
    feed(eng, Scene(dry=(0,)), 40)
    eng.reset()
    st, _ = feed(eng, Scene(dry=(0,)), 4, t0=500.0)
    assert z(st, "g1")["juice"] is None and z(st, "g1")["rough"] == 0.0     # после потери кадра состояние снова неизвестно


def test_unknown_state_is_no_data_not_turbidity_of_sediment():
    """Пока неоднородность не набрана (старт сервиса), мутность по цвету осадка не выдаём и в ПЛК не пишем: 65535 «нет данных», а не число."""
    eng = me.CameraEngine(cfg_for())
    st, _ = feed(eng, Scene(dry=(0,)), 6)
    a = z(st, "g1")
    assert a["juice"] is None and a["valid"] is False and not a["empty"] and "есть ли сок" in a["reason"]
    assert dict((addr, v) for _, addr, v in eng.compute_writes(st))[70] == me.CLARITY_NO_DATA


def test_clarity_sample_returns_color_only():
    eng = me.CameraEngine(cfg_for())
    feed(eng, Scene(), 30)
    r = eng.clarity_sample([], 20)["g1"]
    assert r["n"] >= 3 and "move" not in r


def test_juice_base_rows_mark_empty():
    import juice_base as jb
    eng = me.CameraEngine(cfg_for())
    st, _ = feed(eng, Scene(dry=(0,)), 40)
    rows = {r[0]: r for r in jb.rows_for(st, eng.cfg["zones"])}
    assert rows["g1"][6] == "empty" and rows["g1"][5] == "" and rows["g2"][6] != "empty"
