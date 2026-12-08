"""Защита от ухода М1 в ноль: голова к стеклу при цели выше 300 мкм -> «Стоп М1», срыв пробы, тревога; повтор за час — Авария."""
import copy

import pytest

import microscope_fsm
import plate_config
import sysmon
from microscope_fsm import MicroscopeFSM
from test_fsm import FakePlate


class Plate(FakePlate):
    def __init__(self):
        super().__init__()
        self.steps_calls = []

    def motor_steps(self, m, n):
        self.steps_calls.append((m, n))


@pytest.fixture
def fsm(monkeypatch):
    sent = []
    monkeypatch.setattr(sysmon, "report", lambda kind, level, text, data=None: sent.append((kind, level, text, data)) or True)
    f = MicroscopeFSM(Plate(), copy.deepcopy(plate_config.DEFAULTS))
    f.sent = sent
    f.m1_sp = 600                      # цель М1 600 мкм, как в событии 07.12 23:14
    return f


def _tick(f, calc, enc=None, n=1):
    f.plate.telemetry.update({"pos1": calc, "pos1_enc": calc if enc is None else enc, "pos1_ai": 0})
    for _ in range(n):
        f.tick()


# расчётная в мкм по журналу 07.12 23:14:18–19 (шаг 0,1 с): стоим на 600, потом за 0,3 с к нулю
DROP = [640, 640, 640, 640, 460, 190, 0, 0, 0]


def _drop(f, enc_tail=5):
    for v in DROP:
        _tick(f, v, v if v else enc_tail)


def test_defaults_on():
    assert plate_config.DEFAULTS["m1_zero_guard"] is True


def test_standing_at_target_is_quiet(fsm):
    _tick(fsm, 600, 590, n=50)
    assert fsm.sent == [] and fsm.plate.stop_calls == []


def test_drop_to_glass_stops_and_alerts_without_zero_search(fsm):
    _drop(fsm)
    assert fsm.plate.stop_calls[0] == 1 and fsm.plate.steps_calls == [(1, 0)]
    assert len(fsm.sent) == 1
    kind, level, text, data = fsm.sent[0]
    assert (kind, level) == ("m1_zero", "high") and "600" in text and data["drop_um"] >= 200
    assert not fsm._cal_active and fsm.mode_state() != "fault"  # «Поиск 0» не запускаем, автомат не в аварии


def test_probe_in_progress_is_aborted(fsm):
    fsm.mode = 23
    fsm.cw0 = True
    _drop(fsm)
    assert fsm.mode == 0 and fsm.cw0 is False and fsm._photo_request is False


def test_second_drop_within_hour_is_fault(fsm):
    _drop(fsm)
    _tick(fsm, 3000, n=3)                                       # отошёл от стекла -> защита снова взведена
    fsm.m1_sp = 600
    _drop(fsm)
    assert len(fsm.sent) == 2 and fsm.mode_state() == "fault" and "повторный" in fsm.sent[1][2]


def test_second_drop_after_hour_is_not_fault(fsm, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(microscope_fsm.time, "monotonic", lambda: t[0])
    _drop(fsm)
    _tick(fsm, 3000, n=3)
    t[0] += microscope_fsm.ZG_REPEAT_SEC + 1
    fsm.m1_sp = 600
    _drop(fsm)
    assert len(fsm.sent) == 2 and fsm.mode_state() != "fault"


def test_no_retrigger_while_staying_at_glass(fsm):
    _drop(fsm)
    _tick(fsm, 0, 5, n=60)
    assert len(fsm.sent) == 1


def test_manual_mode_is_quiet(fsm):
    fsm.set_manual(True)
    _drop(fsm)
    assert fsm.sent == []


def test_expected_glass_after_find_zero_is_quiet(fsm):
    fsm.plate.glass_expected_until = microscope_fsm.time.monotonic() + 60
    _drop(fsm)
    assert fsm.sent == []


def test_target_near_glass_is_quiet(fsm):
    fsm.m1_sp = 100
    _drop(fsm)
    assert fsm.sent == []


def test_hold_at_glass_in_probe_triggers_without_drop(fsm):
    fsm.mode = 23
    fsm._cv_dwell = False
    fsm._dwell_left = 10_000                     # выдержка пробы идёт
    _tick(fsm, 0, 0, n=microscope_fsm.ZG_HOLD_TICKS + 1)
    assert len(fsm.sent) == 1


def test_hold_at_glass_outside_probe_is_quiet(fsm):
    fsm.mode = 0
    _tick(fsm, 0, 0, n=60)
    assert fsm.sent == []


def test_no_link_goes_to_fault(fsm):
    fsm.plate.status["connected"] = False
    _drop(fsm)
    assert fsm.mode_state() == "fault"


def test_disabled_by_config(fsm):
    fsm._zg_on = False
    _drop(fsm)
    assert fsm.sent == []


def test_missing_values_do_not_crash(fsm):
    fsm.plate.telemetry.update({"pos1": None, "pos1_enc": None, "pos1_ai": None})
    fsm.tick()
    assert fsm.sent == []
