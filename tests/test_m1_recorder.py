"""Проверка регистратора с виртуальными часами и без реальной платы."""
import json
import time
from unittest.mock import Mock

import pytest

import m1_recorder as rec
import plate_config
from microscope_fsm import MicroscopeFSM
from microscope_plc import PlateClient


def rows(root):
    path, = root.glob("*/trace.jsonl")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def feed(archive, t, kind="sample", **values):
    archive.add(t, 1800000000 + t, kind, "test", values)


def test_five_minutes_both_sides_with_extension_and_exact_boundaries(tmp_path):
    a = rec.Archive(tmp_path)
    for i in range(401):
        feed(a, i, calc_um=600)
    assert not list(tmp_path.iterdir())
    feed(a, 401, calc_um=9680)
    assert rows(tmp_path)[0]["mono"] == 101
    feed(a, 402, calc_um=9800)
    feed(a, 690, calc_um=0, target_um=600)
    feed(a, 990, calc_um=600)
    feed(a, 991, calc_um=600)
    data = rows(tmp_path)
    assert [r["mono"] for r in data if "reason" in r] == [401, 690]
    assert data[-1]["mono"] == 990
    assert len(data) == 304
    assert a.trace is None
    assert "завершена" in next(tmp_path.glob("*/events.txt")).read_text(encoding="utf-8")
    feed(a, 992, "queue", reg=1248, value=0x1000)
    a.expire(1293)
    assert len(list(tmp_path.iterdir())) == 2


@pytest.mark.parametrize("event", [
    {"enc_um": 9010}, {"sensor_um": 9550}, {"calc_um": 0, "target_um": 300},
    {"kind": "camera", "streaming": True, "black_s": 120},
    {"kind": "queue", "reg": 1570, "value": 0xAAAA},
    {"kind": "queue", "reg": 1248, "value": 0x1008},
])
def test_trigger_and_no_retrigger_for_constant_level(tmp_path, event):
    a = rec.Archive(tmp_path)
    feed(a, 1, **event)
    if event.get("kind") != "queue":
        feed(a, 100, **event)
    a.expire(302)
    assert a.trace is None
    assert rows(tmp_path)[0]["reason"]


def plate(recorder=None):
    p = PlateClient(plate_config.DEFAULTS)
    p.recorder = recorder
    p._blackbox = None
    p._client = Mock()
    p._client.write_register.return_value.isError.return_value = False
    p._connected = True
    p._out_sock = p._client.socket
    return p


def commands(p):
    p.write_m1_sp(600)
    for _ in range(3):
        p.cmd1(0x1006)
    p.motor_find_zero(1)
    p.motor_stop(1)
    p.motor_steps(1, 0)
    p.cmd2(0x2006)
    p._write_changed_out()
    p._flush_pending()
    return p._client.method_calls


def test_all_writes_including_repeats_same_as_without_recorder(tmp_path):
    recorder = rec.Recorder(tmp_path)
    recorder.start()
    p = plate(recorder)
    try:
        assert commands(p) == commands(plate())
    finally:
        recorder.close()
    data = rows(tmp_path)
    for kind in ("send", "result"):
        assert [(d["reg"], d["value"]) for d in data if d["kind"] == kind] == [
            c.args for c in p._client.write_register.call_args_list]
    assert [d["ticket"] for d in data if d["kind"] == "queue"] == list(range(1, 9))
    assert [d["ticket"] for d in data if d["kind"] == "send" and "ticket" in d] == list(range(1, 9))
    assert any("Поиск 0" in d.get("reason", "") and "commands" in d["source"] for d in data)


def test_failures_and_recovery(tmp_path):
    recorder = rec.Recorder(tmp_path)
    recorder.start()
    p = plate(recorder)
    try:
        p.motor_find_zero(1)
        p._client.connect.return_value = False
        p._flush_pending()
        p._client.connect.return_value = True
        p._client.write_register.return_value.isError.return_value = True
        p.motor_stop(1)
        p._flush_pending()
        p.write_m1_sp(600)
        p._write_changed_out()
        p._client.read_holding_registers.return_value.isError.return_value = False
        p._client.read_holding_registers.return_value.registers = [300]
        p._client.write_register.return_value.isError.return_value = False
        p._telemetry = dict(_sample_time=time.time(), pos1=0, pos1_enc=0, pos1_ai=50)
        assert p.queue_m1_recovery(3000, 200)
        p._flush_m1_recovery()
        assert p.m1_recovery_result is True
    finally:
        recorder.close()
    results = [r for r in rows(tmp_path) if r["kind"] == "result"]
    assert [(r["channel"], r["ok"]) for r in results] == [
        ("queue", False), ("queue", False), ("out", False), ("recovery", True)]
    assert not results[0]["attempted"] and results[1]["attempted"]


def test_real_poll_loop_records_raw_and_no_extra_modbus_reads(tmp_path):
    recorder = rec.Recorder(tmp_path)
    recorder.start()
    p = plate(recorder)
    p._ensure_connected = lambda: True
    raw = [0] * 16
    raw[1], raw[4], raw[10], raw[15] = 9574, 968, 3872, 944

    def read(*args, **kwargs):
        p._running = False
        response = Mock(registers=raw)
        response.isError.return_value = False
        return response

    p._client.read_holding_registers.side_effect = read
    p._running = True
    try:
        p._loop()
    finally:
        recorder.close()
    p._client.read_holding_registers.assert_called_once()
    p._client.write_register.assert_not_called()
    row = rows(tmp_path)[0]
    assert row["raw"] == raw
    assert (row["calc_um"], row["enc_um"], row["sensor_um"]) == (9680, 9440, 9574)


def test_disk_failure_does_not_change_commands(tmp_path, monkeypatch):
    blocked = tmp_path / "not_a_folder"
    blocked.write_text("unchanged")
    recorder = rec.Recorder(blocked)
    warn = Mock()
    monkeypatch.setattr(rec, "log_event", warn)
    recorder.start()
    try:
        assert commands(plate(recorder)) == commands(plate())
    finally:
        recorder.close()
    assert blocked.read_text() == "unchanged"
    assert warn.call_count == 1


def test_prune_only_recorder_files(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "KEEP", 2)
    a = rec.Archive(tmp_path)
    arbitrary = tmp_path / "photos"
    arbitrary.mkdir()
    for i in range(4):
        feed(a, i * 601, "fault", reason="Тест")
        a.expire(i * 601 + 301)
    assert len(list(tmp_path.glob("*/trace.jsonl"))) == 2
    assert arbitrary.exists()
    assert not a.trace


def test_zero_even_if_goal_disappears(tmp_path):
    a = rec.Archive(tmp_path)
    feed(a, 0, calc_um=0, target_um=0)
    feed(a, 1, calc_um=600, target_um=600)
    feed(a, 2, calc_um=120, target_um=0)
    assert not list(tmp_path.iterdir())
    feed(a, 3, calc_um=0, target_um=0)
    a.expire(304)
    assert rows(tmp_path)[-1]["reason"] == "М1 вернулся к нулю"


def test_io_retry_same_folder_and_incomplete_marker(tmp_path, monkeypatch):
    a = rec.Archive(tmp_path)
    original = type(tmp_path).open

    def fail_trace(path, *args, **kwargs):
        if path.name == "trace.jsonl":
            raise OSError("no space")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(tmp_path), "open", fail_trace)
        with pytest.raises(OSError):
            feed(a, 0, calc_um=9300)
        for i in range(1, 5):
            feed(a, i, calc_um=9400)
        with pytest.raises(OSError):
            feed(a, 5, calc_um=9400)
    feed(a, 10, calc_um=600)
    a.expire(301)
    assert len(list(tmp_path.iterdir())) == 1
    assert rows(tmp_path)[0]["calc_um"] == 9300
    notes = next(tmp_path.glob("*/events.txt")).read_text(encoding="utf-8")
    assert "неполная" in notes and "завершена" not in notes
    assert "9000" in notes


def test_partial_disk_write_reopens_in_separate_file(tmp_path):
    a = rec.Archive(tmp_path)
    feed(a, 0, calc_um=9350)
    a.trace.close()
    a.trace = Mock()
    a.trace.write.side_effect = OSError("no space")
    with pytest.raises(OSError):
        feed(a, 2, calc_um=0, target_um=600)
    feed(a, 8, calc_um=500)
    a.expire(303)
    continued, = tmp_path.glob("*/trace_001.jsonl")
    assert [json.loads(s)["seq"] for s in continued.read_text(encoding="utf-8").splitlines()] == [1, 2, 3]
    assert "у нуля" in (continued.parent / "events.txt").read_text(encoding="utf-8")


def test_restart_keeps_history_and_manual_source(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "DATA_DIR", tmp_path)
    p = plate()
    recorder = rec.attach(p, None)
    try:
        rec.record(p, "fsm", mode=22)
        new = plate()
        assert rec.attach(new, recorder) is recorder
        new.motor_find_zero(1)
    finally:
        recorder.close()
    data = rows(tmp_path / "logs" / "m1_incidents")
    assert [r["kind"] for r in data] == ["start", "fsm", "start", "queue"]
    assert data[-1]["command"] == "find_zero"


@pytest.mark.parametrize("positions,alarm", [
    ([640] * 5 + [460, 190, 0, 0, 0], "zero_guard"),
    ([3000, 9680, 9680, 9680], "overtravel"),
])
def test_fsm_trip_same_modbus_output_with_or_without_recording(tmp_path, monkeypatch, positions, alarm):
    import sysmon
    monkeypatch.setattr(sysmon, "report", lambda *args: True)

    def run(recorder):
        p = plate(recorder)
        fsm = MicroscopeFSM(p, plate_config.DEFAULTS)
        fsm.m1_sp = fsm.m1_sp_old = 600
        for value in positions:
            p._telemetry = dict(pos1=value, pos1_enc=value, pos1_ai=value * 10, pos2=0)
            fsm.tick()
            p._write_changed_out()
            p._flush_pending()
        return p._client.method_calls, fsm.mode, fsm.mode_state()

    expected = run(None)
    recorder = rec.Recorder(tmp_path)
    recorder.start()
    try:
        assert run(recorder) == expected
    finally:
        recorder.close()
    data = rows(tmp_path)
    assert any(r["kind"] == alarm for r in data)
    assert any(r["kind"] == "send" and r.get("command") == "stop" for r in data)


def test_fsm_records_repeated_goto_inside_tolerance(tmp_path):
    recorder = rec.Recorder(tmp_path)
    recorder.start()
    p = plate(recorder)
    try:
        f = MicroscopeFSM(p, plate_config.DEFAULTS)
        f.set_stage(7)
        f.set_sv(82)
        f.sw0 = True
        f.mode = 22
        f.SP = [800] * len(f.SP)
        f.m1_sp = f.m1_sp_old = 800
        p._telemetry = dict(pos1=800, pos1_enc=800, pos1_ai=8000, pos2=0)
        for _ in range(20):
            f.tick()
        rec.record(p, "fault", reason="Тест")
    finally:
        recorder.close()
    data = rows(tmp_path)
    assert [r["in_range"] for r in data if r.get("cause") == "redrive"] == [7, 14]
    assert len([r for r in data if r.get("command") == "goto" and r["reg"] == 1248]) == 2


def test_black_saves_six_frames_only_on_edge(tmp_path):
    a = rec.Archive(tmp_path)
    for i in range(27):
        feed(a, i * 5, "camera", streaming=True, black_s=i * 5, _jpeg=bytes([i]))
    a.finish("end")
    assert [f.read_bytes()[0] for f in sorted(tmp_path.glob("*/*.jpg"))] == list(range(19, 25))
    assert all("_jpeg" not in row for row in rows(tmp_path))


def test_camera_to_incident_jpeg(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import cv2
    import numpy as np
    from camera_core import manager
    from camera_core.gige_worker import CameraWorker
    from microscope_service import MicroscopeService

    w = CameraWorker("test", manager)
    w.running = True
    monkeypatch.setitem(manager.workers, "test", w)
    monkeypatch.setattr(plate_config, "load", lambda: {"camera_serial": "test"})
    a = rec.Archive(tmp_path)
    svc = MicroscopeService()
    svc.plate = SimpleNamespace(recorder=SimpleNamespace(emit=lambda k, **kw: feed(a, 200, k, **kw)))
    w._black_feed(np.full((32, 48, 3), 4, np.uint8))
    w.black.since -= 121
    svc._guard_camera()
    a.finish("end")
    jpg, = tmp_path.glob("*/*.jpg")
    image = cv2.imdecode(np.frombuffer(jpg.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    assert image.shape == (32, 48, 3) and image.mean() == 4


def test_before_dark_and_prune_own_jpegs(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "KEEP", 1)
    a = rec.Archive(tmp_path)
    feed(a, 0, "camera", streaming=True, live=True, black_s=0, _jpeg=b"bright")
    for t in range(5, 121, 5):
        feed(a, t, "camera", streaming=True, black_s=t, _jpeg=b"dark")
    a.finish("end")
    assert len(rows(tmp_path)[-1]["images"]) == 7
    assert b"bright" in [f.read_bytes() for f in tmp_path.glob("*/*.jpg")]
    feed(a, 600, "fault", reason="next")
    a.finish("end")
    assert not list(tmp_path.glob("*/*.jpg"))


def test_m1_stop_receipt_and_failed_steps_value():
    p = plate()
    stop = p.motor_stop(1)
    assert stop.ok is None
    p._client.write_register.return_value.isError.return_value = True
    p._flush_pending()
    assert stop.ok is False
    steps = p.motor_steps(1, 0)
    p._flush_pending()
    assert steps.ok is False
    assert p._client.write_register.call_count == 2  # стоп и число шагов, без команды движения
    p._client.write_register.return_value.isError.return_value = False
    stop = p.motor_stop(1)
    p._flush_pending()
    assert stop.ok is True


def test_two_stop_receipts_do_not_overwrite_each_other():
    p = plate()
    first = p.motor_stop(1)
    second = p.motor_stop(1)
    p._client.write_register.return_value.isError.side_effect = [True, False]
    p._flush_pending()
    assert first.ok is False and second.ok is True and not p._m1_receipts
