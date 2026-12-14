"""Чёрный ящик М1: «Поиск 0» не даёт ложной тревоги, настоящий уход в ноль — даёт."""
import m1_blackbox as bb


def _raw(calc, enc=None):
    r = [0] * 16
    r[4] = calc
    r[15] = calc if enc is None else enc
    return r


def _box(tmp_path):
    events = []
    return bb.M1BlackBox(tmp_path / "m1.log", on_event=events.append), events


def _run(box, calc, pc, ticks):
    for _ in range(ticks):
        box.feed(_raw(calc), {}, pc)


def test_real_drop_to_glass_alarms(tmp_path):
    box, ev = _box(tmp_path)
    _run(box, 200, 200, 5)               # стоит на отводе
    _run(box, 0, 200, bb.GLASS_HOLD_TICKS + 2)   # ушла в ноль, цель 200
    assert len(ev) == 1 and "у стекла при цели ПК 200" in ev[0]


def test_short_touch_does_not_alarm(tmp_path):
    box, ev = _box(tmp_path)
    _run(box, 200, 200, 5)
    _run(box, 0, 200, bb.GLASS_HOLD_TICKS - 5)   # меньше 3 с
    assert ev == []


def test_find_zero_is_not_alarm_and_rearms(tmp_path):
    box, ev = _box(tmp_path)
    _run(box, 200, 200, 5)
    box.expect_glass()                   # ПК послал «Поиск 0»
    _run(box, 0, 200, bb.GLASS_HOLD_TICKS + 20)  # голова долго у стекла, в цели прежний отвод
    assert ev == []
    _run(box, 200, 200, 5)               # отвели -> перевзвод
    _run(box, 0, 200, bb.GLASS_HOLD_TICKS + 2)   # настоящий уход после этого — снова ловим
    assert len(ev) == 1


def test_board_zero_is_log_only(tmp_path):
    """«Плата 0, а в буфере ПК цель» — только в журнал, тревоги в мониторинг нет; настоящий уход всё ещё тревожит."""
    box, ev = _box(tmp_path)
    for _ in range(5):
        box.feed(_raw(40), {"m1_sp_board_raw": 0}, 200)      # голова на 400 мкм, плата помнит 0
    assert ev == []
    log = (tmp_path / "m1.log").read_text(encoding="utf-8")
    assert "только журнал" in log                           # но в m1_blackbox.log запись есть
    _run(box, 0, 200, bb.GLASS_HOLD_TICKS + 2)              # а вот реальный уход к стеклу — тревога
    assert len(ev) == 1 and "у стекла" in ev[0]


def test_event_dumps_pc_writes_and_uptime(tmp_path):
    """В журнале события: что ПК писал в плату (goto расшифрован, сбой помечен) и аптайм платы."""
    box, ev = _box(tmp_path)
    box.note_write(1248, 0x1006)
    box.note_write(1570, 0xAAAA, ok=False)
    for _ in range(5):
        box.feed(_raw(200), {"uptime_s": 1234, "uptime_laps": 2}, 200)
    _run(box, 0, 200, bb.GLASS_HOLD_TICKS + 2)
    assert len(ev) == 1
    box.note_write(1248, 0x1000)                    # уже после события: идёт дозапись -> строка сразу
    log = (tmp_path / "m1.log").read_text(encoding="utf-8")
    assert "cmd М1 goto\t1248\t0x1006" in log
    assert "КОМАНДА ПЛАТЕ 1570 НЕ ПРОШЛА" in log
    assert "cmd М1 find_zero" in log
    assert "uptime1523" in log
