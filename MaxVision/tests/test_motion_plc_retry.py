"""После неудачной записи в ПЛК значения переписываются сразу, а не ждут write_period_s.

Что в регистрах после сбоя, неизвестно (часть записи прошла, ПЛК перезапустился), поэтому ничего отправленным не считаем."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))

PERIOD = 3600.0     # периодическая перезапись в эти тесты не вмешивается


class Link:
    last_error = "нет связи"

    def __init__(self):
        self.up, self.calls = True, []

    def write(self, items, multi=False):
        self.calls.append([(a, v) for _k, a, v in items])
        return self.up


class Links:
    def __init__(self):
        self.by_host: dict = {}

    def get(self, host, port, unit):
        return self.by_host.setdefault(host, Link())


def mb(host):
    return {"enable": True, "host": host, "port": 502, "device_id": 1, "write_period_s": PERIOD}


def test_scenarios_rewrite_everything_on_the_failed_plc_only():
    ms = pytest.importorskip("motion_scenarios")
    bits = {"w1": 0, "w2": 0, "w3": 0}

    def sc(i, own=None):
        return {"id": "s%d" % i, "name": "s", "rule": "or", "sources": [{"camera": "a", "zone": "w%d" % i}],
                "out": {"kind": "holding", "address": i}, "modbus": own}

    class Cam:
        def state(self):
            return {"result": {"alive": True, "zones": [{"id": k, "bit": v} for k, v in bits.items()]}}

    class Mgr:
        links, workers = Links(), {"a": Cam()}
        cfg = {"modbus": mb("p"), "scenarios": [sc(1), sc(2), sc(3, mb("q"))]}

    r = ms.ScenarioRunner(Mgr())
    r.tick(10.0)
    p, q = Mgr.links.by_host["p"], Mgr.links.by_host["q"]
    assert p.calls == [[(1, 0), (2, 0)]] and q.calls == [[(3, 0)]]

    bits["w1"], p.up = 1, False
    r.tick(11.0)                                   # меняется только первый — запись не прошла
    assert p.calls[-1] == [(1, 1)]
    bits["w1"] = 0                                 # значение вернулось к «отправленному» до восстановления связи
    p.up = True
    r.tick(12.0)
    assert p.calls[-1] == [(1, 0), (2, 0)]         # переписаны оба сценария этого ПЛК, не дожидаясь периода
    assert len(q.calls) == 1                       # другой ПЛК не трогали

    n = len(p.calls)
    r.tick(13.0)
    assert len(p.calls) == n                       # всё дошло — дальше снова только по изменению и по периоду


def test_shafts_rewrite_unchanged_outputs_after_failure():
    ms = pytest.importorskip("motion_shafts")
    me = pytest.importorskip("motion_engine")
    cfg = me.normalize_config({"modbus": mb("p"), "shafts": {
        "shafts": {"nl": {"out_rpm": {"kind": "holding", "address": 600}}, "np": {"out_rpm": {"kind": "holding", "address": 601}}}}})
    link = Link()

    class Mgr:
        links = type("L", (), {"get": lambda self, *a: link})()
        workers: dict = {}

    Mgr.cfg = cfg
    r = ms.ShaftRunner(Mgr())
    r.tick(100.0)
    assert link.calls == [[(600, 0), (601, 0)]]
    r.tick(101.0)
    assert len(link.calls) == 1
    link.up = False
    r._sent.pop("s:nl")                            # один выход пора писать (как при смене значения) — и тут сбой
    r.tick(102.0)
    assert link.calls[-1] == [(600, 0)]
    link.up = True
    r.tick(103.0)
    assert link.calls[-1] == [(600, 0), (601, 0)]


def _camera_loop(link, values, period=PERIOD):
    """Настоящий CameraWorker._plc_loop без камеры: значения берутся из values."""
    mc = pytest.importorskip("motion_camera")
    w = mc.CameraWorker.__new__(mc.CameraWorker)
    w.id, w.plc, w._plc_by = "a", {}, {}
    w.mb = dict(mb("p"), write_period_s=period)
    w.links = type("L", (), {"get": lambda self, *a: link})()
    w._halt, w._writes_evt = threading.Event(), threading.Event()
    w._current = lambda: (None, [("holding", 1, values[0])], False)
    t = threading.Thread(target=w._plc_loop, daemon=True)
    t.start()

    def stop():
        w._halt.set()
        w._writes_evt.set()
        t.join(5)

    def wake():
        w._writes_evt.set()
        time.sleep(0.05)

    return wake, stop


def test_camera_rewrites_after_failure_even_if_value_returned():
    link, values = Link(), [0]
    wake, stop = _camera_loop(link, values)
    try:
        wake()
        assert link.calls == [[(1, 0)]]
        values[0], link.up = 1, False
        wake()
        values[0], link.up = 0, True
        wake()
        assert link.calls == [[(1, 0)], [(1, 1)], [(1, 0)]]
        wake()
        assert len(link.calls) == 3
    finally:
        stop()


def test_camera_does_not_hammer_dead_plc_with_the_same_values_every_frame():
    link, values = Link(), [5]
    link.up = False
    wake, stop = _camera_loop(link, values)
    try:
        for _ in range(8):                          # восемь «кадров» меньше чем за секунду
            wake()
        assert len(link.calls) == 1
        end = time.time() + 3
        while len(link.calls) < 2 and time.time() < end:
            wake()
        assert len(link.calls) == 2                 # повтор — через секунду, а не через write_period_s
    finally:
        stop()
