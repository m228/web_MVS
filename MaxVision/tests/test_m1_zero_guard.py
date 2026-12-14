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
        self.recovery_calls = []
        self.m1_recovery_result = True

    def queue_m1_recovery(self, goal, glass_limit):
        self.recovery_calls.append(goal)
        return True

    def cancel_m1_recovery(self):
        pass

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


@pytest.fixture
def recover(fsm, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(microscope_fsm.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(microscope_fsm.time, "time", lambda: now[0])

    def tick(calc=2, enc=15, ai=40, n=1, fresh=True):
        fsm.plate.telemetry.update(pos1=calc, pos1_enc=enc, pos1_ai=ai)
        for _ in range(n):
            now[0] += 0.1
            if fresh:
                fsm.plate.telemetry["_sample_time"] = now[0]
            fsm.tick()

    fsm._sensor_scale = 1.0
    fsm._retract_pos = 3000
    fsm.set_stage(5)
    fsm.set_cyclic(True)
    fsm._pause_sec = 1000
    fsm._zg_last_t = now[0] - 25
    # Последнее падение из blackbox 12.12 13:46 (1274/1285 в единицах по 10 мкм).
    fsm.m1_sp = fsm.m1_sp_old = 700
    for calc, enc, ai in [(700, 830, 749), (520, 710, 551), (280, 490, 326),
                          (150, 240, 77), (10, 80, 0), (20, 90, 37)]:
        tick(calc, enc, ai)
    assert fsm.mode_state() == "fault"
    assert fsm.plate.stop_calls
    fsm.plate.cmd1_calls.clear()
    return fsm, tick, now


def test_recovery_requires_three_stable_positions(recover):
    fsm, tick, now = recover
    goal = fsm._retract_pos
    tick(n=15)
    assert fsm.plate.recovery_calls == [goal]
    tick(goal, goal, goal - 250, n=20)
    assert fsm.mode_state() == "fault"
    tick(goal, goal, goal, n=5)
    now[0] += 2  # один свежий отсчёт после паузы не завершает выдержку
    tick(goal, goal, goal)
    assert fsm.mode_state() == "fault"
    tick(goal, goal, goal, n=20)
    assert fsm.mode_state() == "auto" and not fsm.sw3
    assert fsm.plate.recovery_calls == [goal] and fsm.plate.cmd1_calls == []
    assert not fsm._cal_active


@pytest.mark.parametrize("failure", ["stop", "manual", "reset", "link", "stale", "encoder", "overshoot", "timeout", "rejected"])
def test_failed_recovery_keeps_fault_and_stops(failure, recover):
    fsm, tick, now = recover
    goal = fsm._retract_pos
    tick(n=15)
    assert fsm.plate.recovery_calls == [goal] and fsm.plate.cmd1_calls == []
    fsm.plate.stop_calls.clear()
    if failure == "stop":
        fsm.set_movement_inhibit(True)
    elif failure == "manual":
        fsm.set_manual(True)
    elif failure == "reset":
        fsm.reset_cycle()
    elif failure == "link":
        fsm.plate.status["connected"] = False
    elif failure == "stale":
        tick(n=6, fresh=False)
    elif failure == "encoder":
        tick(goal, None, goal)
    elif failure == "rejected":
        fsm.plate.m1_recovery_result = False
    elif failure == "overshoot":
        tick(goal + 200, goal, goal)
    else:
        now[0] += microscope_fsm.ZG_RECOVERY_TIMEOUT_S
    tick()
    fsm.plate.status["connected"] = True
    tick(goal, goal, goal, n=20)
    assert fsm.mode_state() == "fault" and not fsm.sw0
    assert fsm.plate.stop_calls and fsm.plate.recovery_calls == [goal]


def test_second_recovery_is_blocked_within_an_hour(recover):
    fsm, tick, _ = recover
    goal = fsm._retract_pos
    tick(n=15)
    tick(goal, goal, goal, n=20)
    assert fsm.mode_state() == "auto"
    fsm.m1_sp = fsm.m1_sp_old = 700
    tick(700, 700, 700, n=3)
    tick(20, 90, 37, n=20)
    assert fsm.mode_state() == "fault"
    assert fsm.plate.recovery_calls == [goal]
