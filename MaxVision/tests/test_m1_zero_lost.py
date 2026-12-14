"""После ребута платы энкодер М1 удвоен, расчётная = 0 (09.12: энкодер 913 ед. -> 9130 мкм -> ложная «ушёл за 9000»):
ноль потерян, пока энкодер и расчётная не сойдутся; защита от убегания энкодер в это время не берёт."""
import copy

import pytest

import microscope_plc
import plate_config
import sysmon
from microscope_fsm import MicroscopeFSM
from test_fsm import FakePlate


@pytest.fixture
def fsm(monkeypatch):
    sent = []
    monkeypatch.setattr(sysmon, "report", lambda kind, level, text, data=None: sent.append((kind, level)) or True)
    f = MicroscopeFSM(FakePlate(), copy.deepcopy(plate_config.DEFAULTS))
    f.sent = sent
    return f


def _tick(f, calc, enc, ai, n=1):
    f.plate.telemetry.update({"pos1": calc, "pos1_enc": enc, "pos1_ai": ai / f._sensor_scale})
    for _ in range(n):
        f.tick()


def test_reboot_then_move_is_not_overtravel(fsm):
    fsm.plate.restart_count = 1
    _tick(fsm, 0, 6130, 2990)                         # плата вернулась: энкодер удвоен, расчётная 0
    assert fsm._zero_lost and fsm.sent == [("m1_zero_lost", "high")]
    _tick(fsm, 3000, 9120, 5949, n=5)                 # 09.12 12:44:00 — раньше тут была Авария
    assert fsm.mode_state() != "fault" and fsm.plate.stop_calls == []


def test_calc_still_guarded_while_zero_lost(fsm):
    fsm.plate.restart_count = 1
    _tick(fsm, 0, 6130, 2990)
    _tick(fsm, 9500, 15000, 3000, n=2)
    assert fsm.mode_state() == "fault"


def test_zero_restored_when_enc_matches_calc(fsm):
    fsm.plate.restart_count = 1
    _tick(fsm, 0, 6130, 2990, n=3)
    assert fsm._zero_lost
    _tick(fsm, 0, 0, 10)                              # «Поиск 0» отработал
    assert not fsm._zero_lost
    _tick(fsm, 9500, 9500, 3000, n=2)                 # защита по энкодеру снова работает
    assert fsm.mode_state() == "fault"


def test_no_reboot_no_flag(fsm):
    _tick(fsm, 0, 6130, 2990, n=3)
    assert not fsm._zero_lost and fsm.sent == []


def _plc(prev):
    p = microscope_plc.PlateClient(plate_config.DEFAULTS)
    p.restart_count, p._uptime_prev = 0, prev
    p._restore_after_restart = lambda: None
    return p


def test_plc_counts_real_restart_not_uptime_wrap():
    p = _plc(27251)
    p._check_restart({"uptime_s": 2})
    assert p.restart_count == 1
    p = _plc(65530)                                   # раз в 18 ч аптайм переходит через 65536
    p._check_restart({"uptime_s": 3})
    assert p.restart_count == 0
