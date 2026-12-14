"""Запись подряд идущих holding-регистров одним Modbus-запросом (функция 16): что именно уходит клиенту. Галочка включена.
Запасной путь с настоящим клиентом pymodbus и поддельным ПЛК — test_motion_modbus_plc.py."""
import importlib.util
import sys
import time
from pathlib import Path

import pytest

MS = Path(__file__).resolve().parent.parent / "motion_service"
sys.path.insert(0, str(MS))

import motion_modbus as mm  # noqa: E402


class Res:
    def __init__(self, code=None):
        if code is not None:
            self.exception_code = code

    def isError(self):
        return hasattr(self, "exception_code")

    def __repr__(self):
        return "ExceptionResponse(%s)" % self.exception_code if self.isError() else "ok"


class Client:
    connected = True

    def __init__(self, multi_ok=True, single_ok=True, raise_multi=False):
        self.log = []
        self.multi_ok, self.single_ok, self.raise_multi = multi_ok, single_ok, raise_multi

    def connect(self):
        self.connected = True
        return True

    def close(self):
        self.connected = False

    def write_register(self, address, value, device_id=1):
        self.log.append(("06", address, value))
        return Res(None if self.single_ok else 1)

    def write_registers(self, address, values, device_id=1):
        if self.raise_multi:
            raise OSError("обрыв")
        self.log.append(("16", address, list(values)))
        return Res(None if self.multi_ok else 1)

    def write_coil(self, address, value, device_id=1):
        self.log.append(("05", address, bool(value)))
        return Res()


class Link(mm.ModbusLink):
    def write(self, items):
        return super().write(items, multi=True)


def link(client):
    return Link("plc", 502, 1, lambda h, p: client)


def test_seven_consecutive_registers_go_in_one_request():
    c = Client()
    l = link(c)
    items = [("holding", 100 + i, 10 * i) for i in range(7)]
    assert l.write(items) is True
    assert c.log == [("16", 100, [0, 10, 20, 30, 40, 50, 60])]
    assert l.requests == 1


def test_order_in_the_list_does_not_matter_and_negative_values_are_masked():
    c = Client()
    l = link(c)
    assert l.write([("holding", 6, -1), ("holding", 5, 65535), ("holding", 4, 7)])
    assert c.log == [("16", 4, [7, 65535, 65535])]


def test_gaps_split_into_runs_and_single_registers_use_function_6():
    c = Client()
    l = link(c)
    items = [("holding", 10, 1), ("holding", 11, 2), ("holding", 13, 3), ("holding", 14, 4), ("holding", 20, 5), ("coil", 3, 1)]
    assert l.write(items)
    assert c.log == [("16", 10, [1, 2]), ("16", 13, [3, 4]), ("06", 20, 5), ("05", 3, True)]      # в порядке списка
    assert l.requests == 4


def test_duplicate_address_ends_with_the_last_value():
    c = Client()
    l = link(c)
    assert l.write([("holding", 7, 1), ("holding", 7, 2)])
    assert c.log == [("06", 7, 1), ("06", 7, 2)]                        # вне серии — как при записи по одному
    c.log.clear()
    assert l.write([("holding", 7, 1), ("holding", 8, 5), ("holding", 7, 2)])
    assert c.log == [("16", 7, [2, 5])]


def test_long_run_is_split_by_protocol_limit():
    c = Client()
    l = link(c)
    assert l.write([("holding", i, i) for i in range(250)])
    assert [(x[0], x[1], len(x[2])) for x in c.log] == [("16", 0, 100), ("16", 100, 100), ("16", 200, 50)]


def test_controller_without_function_16_falls_back_once_and_stays_on_single_writes():
    c = Client(multi_ok=False)
    l = link(c)
    items = [("holding", 100 + i, i) for i in range(3)]
    assert l.write(items) is True                                  # запись всё равно дошла
    assert c.log == [("16", 100, [0, 1, 2]), ("06", 100, 0), ("06", 101, 1), ("06", 102, 2)]
    assert l.multi is False
    c.log.clear()
    assert l.write(items) is True
    assert c.log == [("06", 100, 0), ("06", 101, 1), ("06", 102, 2)]     # функцию 16 больше не пробуем


def test_real_write_error_is_not_mistaken_for_missing_function_16():
    c = Client(multi_ok=False, single_ok=False)
    l = link(c)
    assert l.write([("holding", 1, 1), ("holding", 2, 2)]) is False
    assert l.multi is True and not l.ok and "ошибка записи" in l.last_error


def test_connection_error_in_multi_write_still_delivers_and_keeps_function_16():
    c = Client(raise_multi=True)
    l = link(c)
    assert l.write([("holding", 1, 1), ("holding", 2, 2)]) is True
    assert c.log == [("06", 1, 1), ("06", 2, 2)] and l.multi is True


# ───────────────────────────── галочка в настройках ПЛК ─────────────────────────────
def test_checkbox_is_off_by_default_and_leaves_the_config_untouched():
    me = pytest.importorskip("motion_engine")
    old_keys = {"enable", "host", "port", "device_id", "write_period_s"}
    assert set(me.default_config()["modbus"]) == old_keys
    assert set(me.normalize_config({})["modbus"]) == old_keys
    for junk in (False, None, 0, 1, "true", "false"):                   # включает только настоящее true
        assert set(me.normalize_modbus({"multi_write": junk})) == old_keys, junk
    cfg = me.normalize_config({"modbus": {"multi_write": True},
                               "cameras": [{"id": "a", "modbus": {"multi_write": True}}, {"id": "b", "modbus": {"host": "h"}}],
                               "scenarios": [{"id": "s", "modbus": {"multi_write": True}}]})
    assert cfg["modbus"]["multi_write"] is True and cfg["scenarios"][0]["modbus"]["multi_write"] is True
    assert cfg["cameras"][0]["modbus"]["multi_write"] is True and "multi_write" not in cfg["cameras"][1]["modbus"]     # своя настройка камеры
    assert me.normalize_config(cfg) == cfg                              # сохранённый конфиг читается так же


def test_scenarios_pass_their_own_checkbox_and_off_means_one_call_as_before():
    ms = pytest.importorskip("motion_scenarios")
    calls = []

    class Writer:
        last_error = ""

        def write(self, items, multi=False):
            calls.append((multi, [a for _k, a, _v in items]))
            return True

    class Links:
        def get(self, host, port, unit):
            assert (host, port, unit) == ("p", 502, 1)
            return Writer()

    base = {"enable": True, "host": "p", "port": 502, "device_id": 1, "write_period_s": 1}

    def sc(i, mb=None):
        return {"id": "s%d" % i, "name": "s", "rule": "or", "sources": [], "out": {"kind": "holding", "address": i}, "modbus": mb}

    class Mgr:
        links, workers = Links(), {}
        cfg = {"modbus": base, "scenarios": [sc(1), sc(2), sc(3)]}

    ms.ScenarioRunner(Mgr()).tick(10.0)
    assert calls == [(False, [1, 2, 3])]
    calls.clear()
    Mgr.cfg = {"modbus": dict(base, multi_write=True), "scenarios": [sc(1), sc(2, dict(base)), sc(3)]}
    ms.ScenarioRunner(Mgr()).tick(10.0)
    assert calls == [(True, [1, 3]), (False, [2])]                      # у сценария со своим ПЛК — своя галочка


def test_checkbox_switches_on_the_fly_without_restarting_cameras(tmp_path):
    """Настоящий Manager: камера пишет status и два окна в соседние регистры; галочку включают и выключают на ходу."""
    pytest.importorskip("motion_engine")
    spec = importlib.util.spec_from_file_location("motion_server_multi", MS / "server.py")
    srv = importlib.util.module_from_spec(spec)
    sys.modules["motion_server_multi"] = srv
    spec.loader.exec_module(srv)
    log = []

    class Recording(Client):
        def write_registers(self, address, values, device_id=1):
            log.append(("16", address, len(values)))
            return Res()

        def write_register(self, address, value, device_id=1):
            log.append(("06", address, 1))
            return Res()

    class DeadCap:
        def isOpened(self):
            return False

        def release(self):
            pass

        def set(self, *_):
            return True

    def zone(i):
        return {"id": "z%d" % i, "name": "z", "type": "motion", "points": [[0, 0], [20, 0], [20, 20]], "out": {"kind": "holding", "address": 100 + i}}

    def config(general=False, own=None, second_own=True):
        cam = {"id": "a", "url": "x", "zones": [zone(0), zone(1)], "status_out": {"kind": "holding", "address": 102}}
        other = {"id": "b", "url": "x", "zones": [zone(0)]}
        if second_own:
            other["modbus"] = {"enable": False, "host": "q", "port": 502, "device_id": 2, "multi_write": own}
        return {"modbus": {"enable": True, "host": "p", "port": 502, "device_id": 1, "write_period_s": 0.1, "multi_write": general},
                "cameras": [cam, other]}

    def wait_for(what):
        log.clear()
        end = time.time() + 5
        while time.time() < end:
            if what in log:
                return True
            time.sleep(0.05)
        return False

    m = srv.Manager(tmp_path, capture_factory=lambda *a: DeadCap(), client_factory=lambda h, p: Recording(), keep_days=0)
    try:
        m.apply(config())
        workers = dict(m.workers)
        assert wait_for(("06", 102, 1)) and not any(x[0] == "16" for x in log)
        m.apply(config(general=True))
        assert m.workers == workers, "камеры не перезапускались"
        assert wait_for(("16", 100, 3)), log
        m.apply(config(general=True, own=True))                           # своя настройка второй камеры — тоже без перезапуска
        assert m.workers == workers and m.workers["b"].mb["multi_write"] is True
        m.apply(config())
        assert m.workers == workers and "multi_write" not in m.workers["a"].mb
        assert wait_for(("06", 102, 1))
        time.sleep(0.3)
        assert ("16", 100, 3) not in log[-3:]
        changed = config()
        changed["modbus"]["host"] = "other"                              # прочие настройки ПЛК по-прежнему перезапускают камеры
        m.apply(changed)
        assert m.workers["a"] is not workers["a"]
    finally:
        m.shutdown()
