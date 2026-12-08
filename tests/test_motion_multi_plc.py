"""Несколько ПЛК: номер контроллера у выхода, запись в каждый отдельно, молчащий не мешает остальным."""
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

import pytest

MS = Path(__file__).resolve().parents[1] / "motion_service"
sys.path.insert(0, str(MS))

me = pytest.importorskip("motion_engine")
mm = pytest.importorskip("motion_modbus")


def zone(i, plc=None, addr=100):
    out = {"kind": "holding", "address": addr}
    if plc:
        out["plc"] = plc
    return {"id": "z%d" % i, "name": "окно %d" % i, "type": "motion", "points": [[0, 0], [20, 0], [20, 20]], "out": out}


def config(**over):
    cfg = {"modbus": {"enable": True, "host": "a", "port": 502, "device_id": 1, "write_period_s": 0.1},
           "plcs": [{"id": 2, "enable": True, "host": "b", "write_period_s": 0.1, "name": " Диффузия "}],
           "cameras": [{"id": "c", "url": "x", "zones": [zone(0), zone(1, plc=2)], "status_out": {"kind": "holding", "address": 101, "plc": 2}}],
           "scenarios": [{"id": "s1", "name": "один", "rule": "or", "sources": [{"camera": "c", "zone": "z0"}],
                          "out": {"kind": "holding", "address": 200, "plc": 2}}],
           "shafts": {"shafts": {"nl": {"out_rpm": {"kind": "holding", "address": 600, "plc": 2}},
                                 "np": {"out_rpm": {"kind": "holding", "address": 601}}}}}
    cfg.update(over)
    return cfg


def test_old_config_gets_no_new_keys():
    cfg = me.normalize_config({"modbus": {"host": "a"}, "cameras": [{"id": "c", "zones": [zone(0)]}]})
    assert "plcs" not in cfg and "name" not in cfg["modbus"] and cfg["cameras"][0]["zones"][0]["out"] == {"kind": "holding", "address": 100, "value": "bit"}
    assert me.to_disk(cfg) == cfg


def test_normalize_keeps_numbers_and_rejects_bad_ones():
    cfg = me.normalize_config(config())
    assert cfg["plcs"][0]["id"] == 2 and cfg["plcs"][0]["name"] == "Диффузия" and cfg["plcs"][0]["port"] == 502
    assert cfg["cameras"][0]["zones"][1]["out"]["plc"] == 2
    assert me.normalize_config(cfg) == cfg
    with pytest.raises(ValueError):
        me.normalize_config(config(plcs=[{"id": 2}, {"id": 2}]))
    with pytest.raises(ValueError):
        me.normalize_config(config(plcs=[{"id": 1}]))
    me.check_plc_refs(cfg)
    broken = me.normalize_config(config(plcs=[]))           # читается, но сохранить нельзя
    with pytest.raises(ValueError, match="ПЛК 2"):
        me.check_plc_refs(broken)


def test_same_address_on_two_plcs_is_not_a_conflict_but_on_one_is():
    sc = {"id": "e", "name": "по окнам", "rule": "each", "sources": [{"camera": "c", "zone": "z0"}, {"camera": "c", "zone": "z1"}],
          "out": {"kind": "holding", "address": 100, "plc": 3}}
    third = [{"id": 2, "enable": True, "host": "b"}, {"id": 3, "enable": True, "host": "d"}]
    me.check_each_outputs(me.normalize_config(config(plcs=third, scenarios=[sc])))
    sc["out"]["plc"] = 2
    with pytest.raises(ValueError, match="уже пишет"):
        me.check_each_outputs(me.normalize_config(config(plcs=third, scenarios=[sc])))


def test_disk_format_hides_numbered_outputs_from_older_versions():
    cfg = me.normalize_config(config())
    disk = json.loads(json.dumps(me.to_disk(cfg)))
    cam = disk["cameras"][0]
    # прежняя версия видит только выходы первого контроллера: чужие у неё пустые и никуда не пишутся
    assert cam["zones"][0]["out"]["address"] == 100 and cam["zones"][1]["out"] is None and cam["status_out"] is None
    assert disk["scenarios"][0]["out"] is None and disk["shafts"]["shafts"]["nl"]["out_rpm"] is None
    assert disk["shafts"]["shafts"]["np"]["out_rpm"]["address"] == 601
    assert me.normalize_config(me.from_disk(disk)) == cfg
    assert cfg["cameras"][0]["zones"][1]["out"]["plc"] == 2          # to_disk не трогает исходный


class Recorder:
    """Общий журнал записей по контроллерам; хост из dead молчит delay секунд и не пишется."""

    def __init__(self, dead=(), delay=0.0):
        self.dead, self.delay, self.log = set(dead), delay, []

    def get(self, host, port, unit):
        rec = self

        class Link:
            last_error = "нет связи"

            def write(self, items, multi=False):
                if host in rec.dead:
                    time.sleep(rec.delay)
                    return False
                rec.log.append((host, [(a, v) for _k, a, v in items]))
                return True

        return Link()


def test_scenarios_dead_plc_does_not_delay_the_live_one():
    ms = pytest.importorskip("motion_scenarios")
    links = Recorder(dead={"b"}, delay=2.0)
    cfg = me.normalize_config(config(scenarios=[
        {"id": "s1", "name": "a", "rule": "or", "sources": [], "out": {"kind": "holding", "address": 1}},
        {"id": "s2", "name": "b", "rule": "or", "sources": [], "out": {"kind": "holding", "address": 2, "plc": 2}}]))

    class Mgr:
        workers: dict = {}

    Mgr.cfg, Mgr.links = cfg, links
    r = ms.ScenarioRunner(Mgr())
    t = time.monotonic()
    r.tick(10.0)
    r.tick(11.0)
    assert time.monotonic() - t < 1.8                           # два расчёта, а мёртвый контроллер молчит по 2 с
    assert links.log == [("a", [(1, 0)])] * 2                    # живой пишется каждый период
    time.sleep(1.7)
    assert r.status["s2"]["ok"] is False and r.status["s1"]["ok"] is True


def test_scenario_with_missing_plc_writes_nowhere():
    ms = pytest.importorskip("motion_scenarios")
    links = Recorder()
    cfg = me.normalize_config(config(plcs=[], scenarios=[
        {"id": "s", "name": "a", "rule": "or", "sources": [], "out": {"kind": "holding", "address": 2, "plc": 5}}]))

    class Mgr:
        workers: dict = {}

    Mgr.cfg, Mgr.links = cfg, links
    r = ms.ScenarioRunner(Mgr())
    r.tick(10.0)
    assert links.log == [] and r.status["s"]["ok"] is False and "ПЛК 5" in r.status["s"]["error"]


def test_shafts_split_outputs_between_plcs():
    msh = pytest.importorskip("motion_shafts")
    links = Recorder()

    class Mgr:
        workers: dict = {}

    Mgr.cfg, Mgr.links = me.normalize_config(config()), links
    r = msh.ShaftRunner(Mgr())
    r.tick(100.0)
    time.sleep(0.2)
    assert sorted(links.log) == [("a", [(601, 0)]), ("b", [(600, 0)])]
    assert r.snap["plc"]["enable"] and r.snap["plc"]["outputs"] == 2


def test_manager_camera_writes_each_plc_and_applies_plc_settings_live(tmp_path):
    spec = importlib.util.spec_from_file_location("motion_server_mplc", MS / "server.py")
    srv = importlib.util.module_from_spec(spec)
    sys.modules["motion_server_mplc"] = srv
    spec.loader.exec_module(srv)
    log, lock = [], threading.Lock()

    class Res:
        def isError(self):
            return False

    class Client:
        connected = True

        def __init__(self, host):
            self.host = host

        def connect(self):
            return True

        def close(self):
            pass

        def write_register(self, address, value, device_id=1):
            with lock:
                log.append((self.host, address))
            return Res()

    class DeadCap:
        def isOpened(self):
            return False

        def release(self):
            pass

        def set(self, *_):
            return True

    def wait_for(want):
        with lock:
            log.clear()
        end = time.time() + 5
        while time.time() < end:
            with lock:
                if want <= set(log):
                    return True
            time.sleep(0.05)
        return False

    m = srv.Manager(tmp_path, capture_factory=lambda *a: DeadCap(), client_factory=lambda h, p: Client(h), keep_days=0)
    try:
        m.apply(config(scenarios=[], shafts={}))
        assert wait_for({("a", 100), ("b", 100), ("b", 101)}), log
        assert ("a", 101) not in log
        w = m.workers["c"]
        moved = config(scenarios=[], shafts={})
        moved["plcs"][0].update(host="e", name="другая")
        m.apply(moved)                                           # правка добавленного ПЛК — без перезапуска камеры
        assert m.workers["c"] is w
        time.sleep(0.3)
        assert wait_for({("e", 100), ("e", 101)}), log
        assert not [x for x in log if x[0] == "b"]
        thread = m.workers["c"]
        added = json.loads(json.dumps(moved))                    # значение перенесли на третий контроллер — поток камеры тот же
        added["plcs"].append({"id": 3, "enable": True, "host": "f", "write_period_s": 0.1})
        added["cameras"][0]["zones"][1]["out"] = {"kind": "holding", "address": 300, "plc": 3}
        m.apply(added)
        time.sleep(0.3)
        assert m.workers["c"] is thread and wait_for({("f", 300), ("e", 101)}), log
        assert ("e", 100) not in log
        off = config(scenarios=[], shafts={})
        off["plcs"][0].update(host="e", enable=False)
        m.apply(off)
        time.sleep(0.3)
        assert wait_for({("a", 100)}), log
        time.sleep(0.3)
        assert not [x for x in log if x[0] == "e"], "выключенный контроллер не пишется"
        assert m.workers["c"].state()["plc"]["by"]["2"]["enabled"] is False
        with pytest.raises(ValueError, match="ПЛК 2"):
            m.apply(config(plcs=[], scenarios=[], shafts={}))
        saved = json.loads((tmp_path / "motion_config.json").read_text(encoding="utf-8"))
        assert saved["cameras"][0]["zones"][1]["out"] is None and saved["cameras"][0]["zones"][1]["out@plc"]["plc"] == 2
    finally:
        m.shutdown()
    again = srv.Manager(tmp_path, capture_factory=lambda *a: DeadCap(), client_factory=lambda h, p: Client(h), keep_days=0)
    again.load()
    assert again.cfg["cameras"][0]["zones"][1]["out"]["plc"] == 2


# ───────────────────────────── несколько получателей у сценария («+») ─────────────────────────────
def _sc(**over):
    sc = {"id": "s1", "name": "уровень", "rule": "or", "sources": [], "out": {"kind": "holding", "address": 1}}
    sc.update(over)
    return sc


def _runner(cfg, links):
    ms = pytest.importorskip("motion_scenarios")

    class Mgr:
        workers: dict = {}

    Mgr.cfg, Mgr.links = cfg, links
    return ms.ScenarioRunner(Mgr())


def test_scenario_without_extra_outs_is_unchanged():
    cfg = me.normalize_config(config(scenarios=[_sc()]))
    assert "outs_extra" not in cfg["scenarios"][0]
    assert me.normalize_config(cfg) == cfg and me.to_disk(cfg)["scenarios"] == cfg["scenarios"]
    cfg = me.normalize_config(config(scenarios=[_sc(outs_extra=[])]))
    assert "outs_extra" not in cfg["scenarios"][0]


def test_extra_outs_normalize_and_are_checked():
    extra = [{"kind": "holding", "address": 5, "plc": 2},
             {"kind": "holding", "address": 7, "modbus": {"host": " c ", "port": "1502", "device_id": ""}}, {"kind": ""}]
    cfg = me.normalize_config(config(scenarios=[_sc(outs_extra=extra)]))
    got = cfg["scenarios"][0]["outs_extra"]
    assert got == [{"kind": "holding", "address": 5, "plc": 2}, {"kind": "holding", "address": 7, "modbus": {"host": "c", "port": 1502}}]
    assert me.normalize_config(cfg) == cfg                       # повторная нормализация ничего не меняет
    me.check_plc_refs(cfg)
    with pytest.raises(ValueError, match="только в регистр"):    # уровнемер / номер уровня — только регистр, и у каждого получателя
        me.normalize_config(config(scenarios=[_sc(rule="level", outs_extra=[{"kind": "coil", "address": 3}])]))
    bad = me.normalize_config(config(scenarios=[_sc(outs_extra=[{"kind": "holding", "address": 5, "plc": 9}])]))
    with pytest.raises(ValueError, match="ПЛК 9"):
        me.check_plc_refs(bad)
    with pytest.raises(ValueError):
        me.normalize_config(config(scenarios=[_sc(outs_extra=[{"kind": "holding", "address": 5, "modbus": {"port": 0}}])]))


def test_extra_outs_write_each_plc_with_own_status():
    links = Recorder()
    cfg = me.normalize_config(config(scenarios=[_sc(outs_extra=[
        {"kind": "holding", "address": 5, "plc": 2},
        {"kind": "holding", "address": 7, "modbus": {"host": "c", "port": 1502}}])]))
    r = _runner(cfg, links)
    r.tick(10.0)
    assert sorted(links.log) == [("a", [(1, 0)]), ("b", [(5, 0)]), ("c", [(7, 0)])]
    st = r.status["s1"]
    assert st["ok"] is True and [o["ok"] for o in st["outs"]] == [True, True, True]
    assert st["outs"][2]["target"] == "c:1502 · 1"
    r.tick(10.01)                                               # значение то же и период не вышел — не пишем заново
    assert len(links.log) == 3


def test_dead_extra_plc_does_not_delay_the_others():
    links = Recorder(dead={"c"}, delay=2.0)
    cfg = me.normalize_config(config(scenarios=[_sc(outs_extra=[{"kind": "holding", "address": 7, "modbus": {"host": "c"}}])]))
    r = _runner(cfg, links)
    t = time.monotonic()
    r.tick(10.0)
    r.tick(11.0)
    assert time.monotonic() - t < 1.8
    assert links.log == [("a", [(1, 0)])] * 2                    # живой получатель тех же значений пишется каждый период
    time.sleep(1.7)
    st = r.status["s1"]
    assert [o["ok"] for o in st["outs"]] == [True, False] and st["ok"] is False and st["error"] == "нет связи"


def test_each_range_of_extra_out_must_not_overlap():
    cams = [{"id": "c", "url": "x", "zones": [zone(0), zone(1)]}]
    each = _sc(id="e", rule="each", sources=[{"camera": "c", "zone": "z0"}, {"camera": "c", "zone": "z1"}],
               out={"kind": "holding", "address": 300}, outs_extra=[{"kind": "holding", "address": 100}])
    cfg = me.normalize_config(config(cameras=cams, scenarios=[each]))
    with pytest.raises(ValueError, match="уже пишет"):          # 100–101 занято окном z0 (адрес 100) на общем ПЛК
        me.check_each_outputs(cfg)
    each["outs_extra"] = [{"kind": "holding", "address": 100, "plc": 2}]
    me.check_each_outputs(me.normalize_config(config(cameras=cams, scenarios=[each])))
