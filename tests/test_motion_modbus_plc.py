"""Объединённая запись (функция 16) против поддельного ПЛК на localhost настоящим клиентом pymodbus.

Без фикстур pytest: тот же файл запускается и в venv без pytest — `python tests/test_motion_modbus_plc.py`
(так проверяется pymodbus из motion_service\\.venv, он отличается от закреплённого в приложении).
"""
import random
import socket
import socketserver
import struct
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

MS = Path(__file__).resolve().parent.parent / "motion_service"
sys.path.insert(0, str(MS))

import motion_modbus as mm  # noqa: E402


# ───────────────────────────── поддельный ПЛК ─────────────────────────────
class Plc(socketserver.ThreadingTCPServer):
    """Modbus TCP: функции 03, 05, 06, 16. rule(unit, fc, address, values) решает, что делать с запросом:
    None — выполнить; "silent" — не отвечать; "close" — оборвать соединение; ("exc", код) — исключение Modbus;
    ("late", секунды) — выполнить и ответить с опозданием."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.rule = lambda unit, fc, address, values: None
        self.seen: list = []          # все дошедшие запросы: (unit, fc, address, [значения])
        self.done: list = []          # выполненные записи в порядке выполнения
        self.regs: dict = {}          # (unit, address) → значение
        self.coils: dict = {}
        self.socks: list = []
        self.guard = threading.Lock()
        self.connections = 0

    def kick(self):
        """Перезагрузка контроллера: все открытые соединения обрываются."""
        with self.guard:
            socks, self.socks = self.socks, []
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def handle_error(self, request, client_address):
        pass

    def fcs(self) -> list:
        return [r[1] for r in self.seen]


class _Handler(socketserver.BaseRequestHandler):
    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.request.recv(n - len(buf))
            if not chunk:
                raise ConnectionError
            buf += chunk
        return buf

    def handle(self):
        s: Plc = self.server
        with s.guard:
            s.socks.append(self.request)
            s.connections += 1
        try:
            while True:
                tid, _proto, length, unit = struct.unpack(">HHHB", self._read(7))
                pdu = self._read(length - 1)
                fc, address = pdu[0], struct.unpack(">H", pdu[1:3])[0]
                if fc == 16:
                    count = struct.unpack(">H", pdu[3:5])[0]
                    values = list(struct.unpack(">%dH" % count, pdu[6:6 + 2 * count]))
                else:
                    values = [struct.unpack(">H", pdu[3:5])[0]]
                with s.guard:
                    s.seen.append((unit, fc, address, values))
                act = s.rule(unit, fc, address, values)
                if act == "silent":
                    continue
                if act == "close":
                    return
                if act and act[0] == "exc":
                    out = struct.pack(">BB", fc | 0x80, act[1])
                else:
                    if act and act[0] == "late":
                        time.sleep(act[1])
                    with s.guard:
                        if fc == 5:
                            s.coils[(unit, address)] = values[0] == 0xFF00
                        elif fc in (6, 16):
                            for i, v in enumerate(values):
                                s.regs[(unit, address + i)] = v
                        if fc != 3:
                            s.done.append((unit, fc, address, values))
                    if fc == 16:
                        out = struct.pack(">BHH", fc, address, len(values))
                    elif fc == 3:
                        out = struct.pack(">BBH", fc, 2, s.regs.get((unit, address), 0))
                    else:
                        out = pdu[:5]
                self.request.sendall(struct.pack(">HHHB", tid, 0, len(out) + 1, unit) + out)
        except (OSError, ConnectionError, struct.error):
            pass


@contextmanager
def plc():
    s = Plc()
    t = threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield s
    finally:
        s.shutdown()
        s.kick()
        s.server_close()


class Link(mm.ModbusLink):
    """Канал, у писателя которого галочка объединённой записи включена или нет."""

    def __init__(self, port, unit=1, multi=True):
        super().__init__("127.0.0.1", port, unit)
        self.box = multi

    def write(self, items):
        return super().write(items, multi=self.box)


@contextmanager
def link(server, unit=1, multi=True):
    l = Link(server.server_address[1], unit, multi)
    try:
        yield l
    finally:
        l.close()


@contextmanager
def patched(name, value):
    old = getattr(mm, name)
    setattr(mm, name, value)
    try:
        yield
    finally:
        setattr(mm, name, old)


def timed(fn):
    t = time.monotonic()
    res = fn()
    return res, time.monotonic() - t


SEVEN = [("holding", 100 + i, 10 + i) for i in range(7)]


def stored(server, items, unit=1) -> bool:
    return all(server.regs.get((unit, a)) == v & 0xFFFF for _k, a, v in items)


def silent16(unit, fc, address, values):
    return "silent" if fc == 16 else None


def hung(unit, fc, address, values):
    return "silent"


# ───────────────────────────── обычная работа ─────────────────────────────
def test_seven_registers_in_one_request():
    with plc() as s, link(s) as l:
        assert l.write(SEVEN) is True
        assert s.fcs() == [16] and stored(s, SEVEN) and l.requests == 1


def test_switched_off_writes_one_by_one_in_list_order_like_before():
    items = [("holding", 102, 1), ("coil", 3, 1), ("holding", 101, 2), ("holding", 100, 3), ("holding", 100, 4)]
    with plc() as s, link(s, multi=False) as l:
        assert l.write(items) is True
        assert [(r[1], r[2]) for r in s.seen] == [(6, 102), (5, 3), (6, 101), (6, 100), (6, 100)]
        assert s.regs[(1, 100)] == 4


def test_without_the_checkbox_nothing_is_grouped():
    with plc() as s:
        l = mm.ModbusLink("127.0.0.1", s.server_address[1], 1)
        try:
            assert l.write(SEVEN) and s.fcs() == [6] * 7
        finally:
            l.close()


def test_writers_with_and_without_the_checkbox_share_a_link():
    """Один писатель с галочкой, другой без: после пропущенного ответа у писателя без галочки объединённая запись не тормозит."""
    with plc() as s, link(s) as l:
        assert l.write(SEVEN)
        s.rule = hung
        assert mm.ModbusLink.write(l, SEVEN, multi=False) is False
        s.rule = lambda *a: None
        for _ in range(3):
            s.seen.clear()
            ok, dt = timed(lambda: l.write(SEVEN))
            assert ok and s.fcs() == [16] and dt < 0.5, (ok, s.fcs(), dt, l.last_error)
        s.seen.clear()
        assert mm.ModbusLink.write(l, SEVEN, multi=False) and s.fcs() == [6] * 7


def test_signed_values_arrive_as_twos_complement_by_both_paths():
    items = [("holding", 10, -1), ("holding", 11, -32768), ("holding", 12, -50), ("holding", 13, 32767), ("holding", 14, 65535)]
    want = [65535, 32768, 65486, 32767, 65535]
    with plc() as s, link(s) as l:
        assert l.write(items) and s.fcs() == [16]
        assert [s.regs[(1, 10 + i)] for i in range(5)] == want
    with plc() as s, link(s) as l:
        s.rule = silent16
        assert l.write(items)
        assert [s.regs[(1, 10 + i)] for i in range(5)] == want


# ───────────────────────────── контроллер молчит на функцию 16 ─────────────────────────────
def test_one_lost_reply_delivers_values_at_once_and_keeps_function_16():
    with plc() as s, link(s) as l:
        assert l.write(SEVEN)                                          # канал уже открыт
        lost = [True]
        s.rule = lambda u, fc, a, v: "silent" if fc == 16 and lost and lost.pop() else None
        s.seen.clear(); s.regs.clear()
        ok, dt = timed(lambda: l.write(SEVEN))
        assert ok is True and stored(s, SEVEN), l.last_error          # те же значения — в этом же вызове, по одному
        assert s.fcs() == [16] + [6] * 7 and dt < 1.9, (s.fcs(), dt)
        assert l.multi is True
        s.seen.clear()
        assert l.write(SEVEN) and s.fcs() == [16]                      # следующий цикл — снова одним запросом


def test_silent_function_16_never_blocks_values_and_pauses_after_several_timeouts():
    with plc() as s, link(s) as l:
        s.rule = silent16
        for n in range(mm.MULTI_FAILS):
            s.regs.clear()
            ok, dt = timed(lambda: l.write([("holding", a, v + n) for _k, a, v in SEVEN]))
            assert ok is True and s.regs[(1, 106)] == 16 + n and dt < 1.9, (n, ok, dt, l.last_error)
        assert s.fcs().count(16) == mm.MULTI_FAILS and l.multi is True
        s.seen.clear()
        for _ in range(5):
            ok, dt = timed(lambda: l.write(SEVEN))
            assert ok and dt < 0.5
        assert s.fcs() == [6] * 35                                     # пауза: функцию 16 не пробуем


def test_after_the_pause_function_16_is_tried_again_once_and_returns_when_it_works():
    with patched("MULTI_PAUSE_S", 0.6), plc() as s, link(s) as l:
        s.rule = silent16
        for _ in range(mm.MULTI_FAILS):
            assert l.write(SEVEN)
        time.sleep(0.7)
        s.seen.clear()
        assert l.write(SEVEN) and s.fcs() == [16] + [6] * 7            # одна проба после паузы
        s.seen.clear()
        assert l.write(SEVEN) and s.fcs() == [6] * 7                   # не вышло — сразу новая пауза, а не ещё три пробы
        time.sleep(0.7)
        s.rule = lambda *a: None
        s.seen.clear()
        assert l.write(SEVEN) and l.write(SEVEN) and s.fcs() == [16, 16]
        s.rule = silent16                                              # счётчик обнулился: до новой паузы снова нужно MULTI_FAILS молчаний
        s.seen.clear()
        for _ in range(mm.MULTI_FAILS):
            assert l.write(SEVEN)
        assert s.fcs().count(16) == mm.MULTI_FAILS


def test_successful_function_16_between_losses_resets_the_counter():
    with plc() as s, link(s) as l:
        for _ in range(mm.MULTI_FAILS + 1):
            lost = [True]
            s.rule = lambda u, fc, a, v: "silent" if fc == 16 and lost and lost.pop() else None
            assert l.write(SEVEN)                                      # потеря
            assert l.write(SEVEN)                                      # успех
        s.seen.clear()
        assert l.write(SEVEN) and s.fcs() == [16]


def test_connection_closed_on_function_16_is_rewritten_one_by_one_at_once():
    with plc() as s, link(s) as l:
        s.rule = lambda u, fc, a, v: "close" if fc == 16 else None
        for _ in range(mm.MULTI_FAILS + 2):
            s.regs.clear()
            ok, dt = timed(lambda: l.write(SEVEN))
            assert ok and stored(s, SEVEN) and dt < 1.9, (ok, dt, l.last_error)
        assert s.fcs().count(16) == mm.MULTI_FAILS and l.multi is True


def test_late_reply_does_not_confuse_the_following_requests():
    with plc() as s, link(s) as l:
        s.rule = lambda u, fc, a, v: ("late", 1.4) if fc == 16 else None
        assert l.write(SEVEN) is True and stored(s, SEVEN)
        s.rule = lambda *a: None
        time.sleep(0.8)                                                # опоздавший ответ уже ушёл в старое соединение
        for n in range(3):
            items = [("holding", 100 + i, 500 + n) for i in range(7)]
            assert l.write(items) and stored(s, items), l.last_error


def test_client_settings_are_restored_after_the_short_attempt():
    with plc() as s, link(s) as l:
        assert l.write(SEVEN)
        c = l._client
        assert c.comm_params.timeout_connect == 2 and c.transaction.retries == 3
        s.rule = silent16
        assert l.write(SEVEN)
        c = l._client
        assert c.comm_params.timeout_connect == 2 and c.transaction.retries == 3
        tp = getattr(c.transaction, "comm_params", None)
        assert tp is None or tp.timeout_connect == 2


# ───────────────────────────── исключения Modbus ─────────────────────────────
def test_illegal_function_switches_function_16_off_for_this_link():
    with plc() as s, link(s) as l:
        s.rule = lambda u, fc, a, v: ("exc", 1) if fc == 16 else None
        assert l.write(SEVEN) and stored(s, SEVEN)
        assert l.multi is False and s.fcs() == [16] + [6] * 7
        s.rule = lambda *a: None
        s.seen.clear()
        l.close()                                                      # переподключение решения не отменяет
        assert l.write(SEVEN) and s.fcs() == [6] * 7


def test_illegal_function_for_everything_is_not_taken_as_missing_function_16():
    with plc() as s, link(s) as l:
        s.rule = lambda *a: ("exc", 1)                                 # контроллер сейчас не принимает ничего
        assert l.write(SEVEN) is False and l.multi is True and "ошибка записи" in l.last_error
        s.rule = lambda *a: None
        s.seen.clear()
        assert l.write(SEVEN) and s.fcs() == [16]


def test_old_illegal_function_answer_is_not_confirmed_by_a_later_write():
    """Контроллер отвечал «недопустимая функция» на всё; позже прошла чужая одиночная запись — это не повод отключать функцию 16."""
    items = [("holding", 10, 1)] + SEVEN                               # одиночный регистр стоит раньше серии
    with plc() as s, link(s) as l:
        s.rule = lambda *a: ("exc", 1)
        assert l.write(SEVEN) is False
        s.rule = lambda *a: None
        assert mm.ModbusLink.write(l, [("holding", 10, 1)])            # писатель без галочки
        assert l.multi is True
    with plc() as s, link(s) as l:
        s.rule = lambda *a: ("exc", 1)
        assert l.write(SEVEN) is False
        s.rule = lambda *a: None
        s.seen.clear()
        assert l.write(items) and l.multi is True and s.fcs() == [6, 16], s.fcs()


def test_other_exceptions_write_this_run_one_by_one_and_try_again_next_time():
    for code in (2, 3, 4, 6, 10, 11):
        with plc() as s, link(s) as l:
            s.rule = lambda u, fc, a, v: ("exc", code) if fc == 16 and a == 100 else None
            items = SEVEN + [("holding", 200, 1), ("holding", 201, 2)]
            assert l.write(items) and stored(s, items), (code, l.last_error)
            assert s.fcs() == [16] + [6] * 7 + [16], (code, s.fcs())   # соседняя серия по-прежнему одним запросом
            assert l.multi is True
            s.seen.clear()
            assert l.write(items) and s.fcs()[0] == 16
            assert s.connections == 1                                  # исключение — не обрыв: соединение то же


def test_bad_register_between_a_series_does_not_stop_the_registers_listed_before_it():
    items = [("holding", 100, 1), ("holding", 5000, 2), ("holding", 101, 3), ("holding", 300, 1)]
    for multi in (False, True):
        with plc() as s, link(s, multi=multi) as l:
            s.rule = lambda u, fc, a, v: ("exc", 2) if a == 5000 else None
            assert l.write(items) is False and "holding@5000" in l.last_error
            assert s.regs == {(1, 100): 1}, (multi, s.regs)            # как раньше: до плохого — записано, после — нет


# ───────────────────────────── порядок записи ─────────────────────────────
def test_status_register_next_to_data_is_not_written_before_the_rest():
    # status (последний в списке) соседствует с первым значением: серия 100..101 не должна обогнать 200 и coil
    items = [("holding", 101, 7), ("holding", 200, 8), ("coil", 9, 1), ("holding", 100, 1)]
    with plc() as s, link(s) as l:
        assert l.write(items)
        assert [(r[1], r[2]) for r in s.done] == [(6, 200), (5, 9), (16, 100)], s.done


def test_fallback_after_silence_keeps_the_list_order_so_status_stays_last():
    items = [("holding", 105, 1), ("holding", 104, 2), ("holding", 300, 3), ("holding", 301, 4), ("holding", 103, 1)]
    with plc() as s, link(s) as l:
        s.rule = silent16
        assert l.write(items)
        assert [r[2] for r in s.done] == [105, 104, 300, 301, 103], s.done


def test_status_is_not_written_when_a_value_failed():
    items = [("holding", 101, 7), ("holding", 5000, 8), ("holding", 100, 1)]
    with plc() as s, link(s) as l:
        s.rule = lambda u, fc, a, v: ("exc", 2) if a == 5000 else None
        assert l.write(items) is False
        assert (1, 100) not in s.regs, s.regs


# ───────────────────────────── ПЛК недоступен ─────────────────────────────
def _cost(multi, rule, calls=3):
    with plc() as s, link(s, multi=multi) as l:
        assert l.write(SEVEN)
        s.rule = rule
        out = []
        for _ in range(calls):
            ok, dt = timed(lambda: l.write(SEVEN))
            assert ok is False
            out.append(dt)
        return out, s.fcs()[1 if multi else 7:]


def test_hung_controller_does_not_hold_writers_longer_than_before():
    before, _ = _cost(False, hung)
    after, fcs = _cost(True, hung)
    print("   зависший ПЛК, с на вызов: по одному %s, объединённая %s" % (["%.1f" % x for x in before], ["%.1f" % x for x in after]))
    assert after[0] <= before[0] + 0.3, (before, after)
    for a, b in zip(after[1:], before[1:]):
        assert a <= b + 0.3, (before, after)
    assert fcs.count(16) == 1                                          # пока ПЛК молчит весь, функцию 16 повторно не пробуем


def test_outage_is_not_counted_as_missing_function_16():
    with plc() as s, link(s) as l:
        assert l.write(SEVEN)
        s.rule = hung
        for _ in range(mm.MULTI_FAILS + 1):
            assert l.write(SEVEN) is False
        s.rule = lambda *a: None
        assert l.write(SEVEN)                                          # первый после восстановления — по одному
        s.seen.clear()
        assert l.write(SEVEN) and s.fcs() == [16]


def test_hang_that_function_16_itself_provokes_still_ends_in_a_pause():
    """Контроллер, получив функцию 16, на время глохнет весь: тот же вызов не проходит, следующий — по одному проходит."""
    with plc() as s, link(s) as l:
        deaf = [0.0]

        def rule(u, fc, a, v):
            if fc == 16:
                deaf[0] = time.monotonic() + 1.2
            return "silent" if time.monotonic() < deaf[0] else None

        s.rule = rule
        results = [l.write(SEVEN) for _ in range(12)]
        assert s.fcs().count(16) == mm.MULTI_FAILS, (results, s.fcs())
        assert all(results[-4:]) and stored(s, SEVEN)


def test_nothing_listening_costs_the_same_as_before():
    free = socket.socket(); free.bind(("127.0.0.1", 0)); port = free.getsockname()[1]; free.close()
    cost = {}
    for multi in (False, True):
        l = Link(port, 1, multi)
        ok, cost[multi] = timed(lambda: l.write(SEVEN))
        assert ok is False and not l.ok
        l.close()
    assert cost[True] <= cost[False] + 0.3, cost


def test_controller_gone_after_connect_costs_no_more_than_before():
    """Соединение было, ПЛК пропал целиком (порт не отвечает): первый вызов после пропажи и следующие."""
    cost = {}
    for multi in (False, True):
        with plc() as s, link(s, multi=multi) as l:
            assert l.write(SEVEN)
            s.shutdown(); s.server_close(); s.kick()
            cost[multi] = [timed(lambda: l.write(SEVEN)) for _ in range(3)]
            assert all(ok is False for ok, _ in cost[multi])
    print("   ПЛК выключен, с на вызов: по одному %s, объединённая %s" % tuple(["%.1f" % dt for _o, dt in cost[m]] for m in (False, True)))
    assert sum(d for _o, d in cost[True]) <= sum(d for _o, d in cost[False]) + 1.3, cost


def test_reboot_between_cycles_recovers_in_the_same_or_next_call():
    with plc() as s, link(s) as l:
        assert l.write(SEVEN)
        for _ in range(mm.MULTI_FAILS + 2):                            # перезагрузок много, но между ними функция 16 проходит
            s.kick()
            s.regs.clear()
            assert l.write(SEVEN) and stored(s, SEVEN), l.last_error
            s.seen.clear()
            assert l.write(SEVEN) and s.fcs() == [16]


# ───────────────────────────── несколько адресатов ─────────────────────────────
def test_unit_ids_on_one_controller_are_independent():
    with plc() as s:
        s.rule = lambda u, fc, a, v: ("exc", 1) if fc == 16 and u == 2 else None
        reg = mm.LinkRegistry()
        try:
            a, b = reg.get("127.0.0.1", s.server_address[1], 1), reg.get("127.0.0.1", s.server_address[1], 2)
            assert a is not b and a is reg.get("127.0.0.1", s.server_address[1], 1)
            assert a.write(SEVEN, multi=True) and b.write(SEVEN, multi=True) and a.write(SEVEN, multi=True)
            assert a.multi is True and b.multi is False
            assert stored(s, SEVEN, 1) and stored(s, SEVEN, 2)
            assert [r[1] for r in s.seen if r[0] == 1] == [16, 16]
        finally:
            reg.close_all()


def test_many_threads_on_one_link():
    with plc() as s, link(s) as l:
        bad: list = []

        def job(base):
            for n in range(40):
                if not l.write([("holding", base + i, n) for i in range(5)]):
                    bad.append(l.last_error)

        ts = [threading.Thread(target=job, args=(b,)) for b in (100, 105, 110, 115)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        assert not bad and not any(t.is_alive() for t in ts)
        assert all(s.regs[(1, a)] == 39 for a in range(100, 120)) and s.fcs() == [16] * 160


# ───────────────────────────── сверка с записью по одному на случайных пачках ─────────────────────────────
def test_random_batches_end_like_one_by_one_writing():
    """Случайные пачки (дыры, повторы, coils, плохие адреса, любой ответ на функцию 16): всё, что записала бы запись по одному,
    записано и тем же значением; успех/неуспех совпадает; последний в списке (status) не записан, если пачка не прошла."""
    rnd = random.Random(7)
    with plc() as a, plc() as b:
        for case in range(400):
            items = [(("coil" if rnd.random() < 0.15 else "holding"), rnd.randint(0, 12), rnd.randint(-5, 5)) for _ in range(rnd.randint(1, 9))]
            items.append(("holding", rnd.randint(0, 12), 1000 + case))                    # «status»
            bad = set(rnd.sample(range(13), rnd.choice((0, 0, 1, 2))))
            bad.discard(items[-1][1])
            code16 = rnd.choice((None, None, None, 1, 2, 4, "close"))      # "close" — функция 16 без ответа (обрыв)

            def rule(u, fc, addr, vals, extra=None):
                if fc == 16 and extra:
                    return extra if extra == "close" else ("exc", extra)
                if fc != 5 and any(x in bad for x in range(addr, addr + len(vals))):
                    return ("exc", 2)
                return None

            a.rule, b.rule = rule, (lambda u, fc, ad, v: rule(u, fc, ad, v, code16))
            for p in (a, b):
                p.regs.clear(); p.coils.clear(); p.done.clear()
            with link(a, multi=False) as one, link(b) as many:
                r1, r2 = one.write(items), many.write(items)
            assert r1 == r2, (case, items, bad, code16)
            if r1:
                assert a.regs == b.regs and a.coils == b.coils, (case, items, code16, a.regs, b.regs)
                continue
            # то же значение — или (два выхода на один адрес) значение элемента, стоящего в списке позже: серия отложена, и он успел раньше
            for (u, address), v in a.regs.items():
                later = [x & 0xFFFF for k, ad, x in items if k != "coil" and ad == address]
                assert b.regs.get((u, address)) in later[later.index(v):], (case, items, bad, code16, a.regs, b.regs)
            for (u, address), v in a.coils.items():
                later = [bool(x) for k, ad, x in items if k == "coil" and ad == address]
                assert b.coils.get((u, address)) in later[later.index(v):], (case, items, bad, code16)
            status = (1, items[-1][1])
            assert b.regs.get(status) != (1000 + case) & 0xFFFF, (case, items, bad, code16, b.done)


if __name__ == "__main__":
    import logging

    import pymodbus
    logging.disable(logging.CRITICAL)
    names = [n for n in sys.argv[1:]] or [n for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    print("pymodbus", pymodbus.__version__, "· python", sys.version.split()[0])
    for n in names:
        t0 = time.monotonic()
        try:
            globals()[n]()
            print("ok     %-90s %5.1f с" % (n, time.monotonic() - t0))
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("FAILED %s: %s: %s" % (n, e.__class__.__name__, str(e)[:400]))
    print("прошло %d из %d" % (len(names) - failed, len(names)))
    sys.exit(1 if failed else 0)
