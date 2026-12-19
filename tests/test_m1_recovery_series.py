"""Проверки на фиктивной плате. Все отсчёты и команды локальны."""
from types import SimpleNamespace
import copy
import time

import pytest

import plate_config
import sysmon
from microscope_fsm import MicroscopeFSM
from test_fsm import FakePlate


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(sysmon, "report", lambda *args: True)
    clock = [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    def create():
        plate = FakePlate()
        f = MicroscopeFSM(plate, copy.deepcopy(plate_config.DEFAULTS), zero_file=tmp_path / "lock")
        f._retract_pos = 3000
        f.set_stage(11)
        f.set_cyclic(True)
        f.set_autocal(enabled=False)
        f.clock = clock
        f.ops = []
        plate.motor_find_zero = lambda m: f.ops.append("search")
        plate.motor_steps = lambda m, n: f.ops.append("clear")
        plate.cmd1 = lambda v: f.ops.append("goto")
        return f
    return create


def tick(f, v, count=1):
    for _ in range(count):
        f.clock[0] += 0.1
        f.plate.telemetry.update(pos1=v[0], pos1_enc=v[1], pos1_ai=v[2] / f._sensor_scale,
                                 _sample_time=time.time())
        f.tick()


LOST = (0, 5950, 2990)
FAR = (3000, 3100, 3083)


def series(f, errors, far=FAR):
    f.plate.restart_count = 1
    tick(f, LOST)
    assert f._zero_lost and f._cal_active and not f.restart_window()[0]
    for _ in range(1500):
        n = f.ops.count("search")
        ph = f._cal_phase
        if ph in ("retract", "after", "find_zero") and n:
            value = far
        elif n:
            value = (0, 0, errors[min(n-1, len(errors)-1)])
        else:
            value = LOST
        tick(f, value)
        if not f._cal_active:
            return
    pytest.fail("серия не завершилась")


@pytest.mark.parametrize("errors,n,ok", [([100],1,True), ([101, 2],2,True), ([418],3,False)])
def test_reboot_series(make, errors, n, ok):
    f = make()
    series(f, errors)
    assert f.ops.count("search") == n, (f.ops, f._cal_last)
    assert f._zero_lost is not ok and f._cal_ok == ok
    assert f._zero_file.exists() is not ok
    if n > 1:
        assert "goto" in f.ops[1:f.ops.index("search",1)]
    if not ok:
        again = make()
        tick(again, FAR, 100)
        assert not again.ops and again._zero_lost


def test_bad_retract_never_allows_another_search(make):
    f = make()
    series(f, [418], (3000, 3000, 3180))
    assert f.ops.count("search") == 1 and f._zero_lost and f._cal_failed


def test_startup_persistence_and_stale_sample(make):
    f = make()
    f.set_stage(10)
    tick(f, LOST)
    for _ in range(30):
        f.tick()
    assert not f._zero_lost and f.start_sample()["status"] == "blocked"
    tick(f, LOST, 5)
    assert f._zero_lost and f._zero_file.exists()
    again = make()
    assert again._zero_lost and not again.restart_window()[0]
    again.manual = True
    tick(again, LOST, 100)
    assert not again.ops
    again.manual = False
    tick(again, LOST, 45)
    assert again.ops == ["search"]
    again.plate.status["connected"] = False
    tick(again, LOST)
    assert again._zero_lost and not again._cal_active and make()._zero_hold


def test_well_aligned_start(make):
    f = make()
    tick(f, FAR, 6)
    assert not f._zero_lost and f.restart_window()[0]


def test_missed_first_search_at_5000_no_extra_goto(make):
    f = make()
    f._retract_pos = 5000
    far = (5000, 5010, 5040)
    tick(f, far, 6)
    assert f.start_autocal()["status"] == "started"
    for _ in range(250):
        tick(f, far)
        if f.ops.count("search") == 2:
            break
    assert f.ops == ["search", "clear", "search"]
    for _ in range(300):
        tick(f, far if f._cal_phase in ("after", "retract") else (0, 0, 10))
        if not f._cal_active:
            break
    assert f._cal_ok and f.ops.count("goto") == 1


def test_disconnect_stops_on_reconnect_before_unflag(make):
    f = make()
    f.plate.restart_count = 1
    tick(f, LOST, 45)
    f.plate.status["connected"] = False
    tick(f, LOST, 15)
    assert f.ops == ["search"] and not f.plate.stop_calls
    f.plate.status["connected"] = True
    tick(f, LOST)
    assert f.plate.stop_calls == [1] and f.ops == ["search"]
    for i in range(30):
        tick(f, (100*i,100*i,100*i))
    assert f.ops == ["search"]
    tick(f, FAR, 20)
    assert f.ops == ["search", "clear"]


def test_no_manual_bypass(make):
    f = make()
    tick(f, FAR, 6)
    f.set_manual(True)
    tick(f, LOST)
    f.set_manual(False)
    assert f.skip_step()["status"] == f.start_sample()["status"] == "blocked"
    tick(f, LOST, 5)
    assert f._zero_lost and not f.ops


def test_abort_restores_manual_and_sends_stop(make):
    f = make()
    f.set_manual(True)
    assert f.start_autocal()["status"] == "started"
    tick(f, FAR, 45)
    f.clock[0] += 1
    f.tick()
    assert f.manual and f._zero_lost and f.plate.stop_calls == [1]


def test_interrupted_initial_retract_stays_locked(make):
    f = make()
    f.set_manual(True)
    assert f.start_autocal()["status"] == "started"
    for _ in range(80):
        tick(f, (0, 0, 8))
        if f._cal_phase == "retract":
            break
    assert f.ops == ["clear", "goto"]
    f.plate.status["connected"] = False
    tick(f, (0, 0, 8))
    assert f.manual and not f._position_ready and make()._zero_hold


def test_reboot_on_stage_10_waits_for_steam_even_if_schedule_off(make):
    f = make()
    f.set_stage(10)
    f.plate.restart_count = 1
    tick(f, LOST, 100)
    assert f._zero_lost and not f.ops
    f.set_stage(11)
    tick(f, LOST, 45)
    assert f.ops == ["search"]
    assert f._cal_active and not f.restart_window()[0]


def test_short_false_zero_does_not_clear_lock(make):
    f = make()
    f.plate.restart_count = 1
    tick(f, LOST, 45)
    for x in [418, 326, 210, 91, 2]:
        tick(f, (0, 0, x))
        assert f._zero_lost and f._zero_file.exists()
    assert f.ops == ["search"]


def test_overtravel_during_calibration_blocks_retry(make):
    f = make()
    f.plate.restart_count = 1
    tick(f, LOST, 45)
    tick(f, (9500, 9500, 9500), 5)
    assert f.plate.stop_calls and f._zero_lost and not f._cal_active
    assert f.ops.count("search") == 1


def test_retry_failed_stop_before_clearing_flag(make):
    f = make()
    f.plate.restart_count = 1
    tick(f, LOST, 45)
    f.clock[0] += 1
    f.tick()
    assert f.plate.stop_calls == [1]
    f._cal_receipts["stop"] = SimpleNamespace(ok=False)
    tick(f, LOST)
    assert f.plate.stop_calls == [1, 1]
    f._cal_receipts["stop"] = SimpleNamespace(ok=None)
    tick(f, LOST, 30)
    assert f.ops == ["search"]
    def delayed_clear(m, n):
        f.ops.append("clear")
        return SimpleNamespace(ok=None)
    f.plate.motor_steps = delayed_clear
    f._cal_receipts["stop"].ok = True
    tick(f, LOST, 20)
    assert f.ops == ["search", "clear"]
    tick(f, LOST)
    assert f.start_autocal()["status"] == "blocked"
    f._cal_receipts["steps"].ok = False
    tick(f, LOST)
    assert f._fault and f.start_autocal()["status"] == "blocked"


@pytest.mark.parametrize("enc,second_enc,searches,success", [
    (2800, 3000, 2, True), (2800, 2800, 2, False), (2600, 3000, 1, False),
])
def test_early_encoder_zero_only_allows_retry(make, enc, second_enc, searches, success):
    f = make()
    f.plate.restart_count = 1
    tick(f, LOST)
    for _ in range(900):
        n = f.ops.count("search")
        if f._cal_phase in ("retract", "after", "find_zero") and n:
            value = (3000, enc if n == 1 else second_enc, 3000)
        elif n:
            value = (200, 0, 200) if n == 1 else (0, 0, 0)
        else:
            value = LOST
        tick(f, value)
        if not f._cal_active:
            break
    assert not f._cal_active and f.ops.count("search") == searches
    assert f._cal_ok == success and f._zero_lost != success


def test_preliminary_retract_before_first_search(make):
    f = make()
    f.start_autocal()
    for _ in range(150):
        tick(f, FAR if f._cal_phase in ("retract", "after", "find_zero") else (0, 0, 5))
        if "search" in f.ops:
            break
    assert f.ops == ["clear", "goto", "search"]
