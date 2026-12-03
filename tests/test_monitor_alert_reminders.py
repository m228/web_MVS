"""Напоминания о неснятых красных тревогах (приёмник мониторинга): раз в N минут, не больше ALERT_REPEAT_MAX, молчат при сбросе / снятии / тишине."""
import sys
from pathlib import Path

import pytest

MS = Path(__file__).resolve().parent.parent / "monitor_server"
sys.path.insert(0, str(MS))

import monitor_store as ms  # noqa: E402
import monitor_telegram as mt  # noqa: E402

EVERY = 1800


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path):
    clk = Clock()
    store = ms.Store(tmp_path / "monitor.db", clock=clk, notify={"fresh_s": 900})
    pid, _ = store.create_plant("Усп")
    yield store, clk, pid
    store.close()


def _pulse(clk, alerts):
    ev = [{"eid": "o-%s" % a["code"], "t": clk.t - 5, "kind": "alert", "level": a["level"], "text": a["text"],
           "data": {"code": a["code"], "state": "open"}} for a in alerts]
    return {"schema": 1, "sent_t": 0, "snapshot": {"plant": "Усп", "app_version": "3.0.99", "interval_s": 300, "text": "x", "alerts": alerts}, "events": ev}


def _send_all(store, clk):
    ids = [r["id"] for r in store.notify_pending(clk.t + 10**6)]
    store.notify_mark(ids, "sent", clk.t)
    return len(ids)


def _open_fault(env):
    store, clk, pid = env
    fault = {"code": "fault", "level": "high", "text": "Авария автомата: М1 ушёл за 9000 мкм", "since": clk.t - 5}
    store.ingest(pid, _pulse(clk, [fault]))
    assert _send_all(store, clk) == 1, "об открытии написали"
    return fault


def _repeat_rows(store):
    return [r for r in store.notify_pending(10**12) if r["kind"] == "alert_repeat"]


def test_reminder_comes_after_interval_and_names_the_age(env):
    store, clk, pid = env
    _open_fault(env)
    clk.t += EVERY - 60
    assert store.notify_alert_reminders(clk.t, EVERY) == 0, "рано"
    clk.t += 120
    assert store.notify_alert_reminders(clk.t, EVERY) == 1
    r = _repeat_rows(store)[0]
    assert r["level"] == "high" and r["code"] == "fault" and r["plant_name"] == "Усп"
    assert r["text"].startswith("Всё ещё не снято (31 мин)") and "Авария автомата" in r["text"]
    assert store.notify_alert_reminders(clk.t, EVERY) == 0, "пока прошлое не ушло — второе не кладём"


def test_reminders_repeat_but_stop_at_the_cap(env):
    store, clk, pid = env
    _open_fault(env)
    total = 0
    for _ in range(ms.ALERT_REPEAT_MAX + 5):
        clk.t += EVERY + 1
        total += store.notify_alert_reminders(clk.t, EVERY)
        _send_all(store, clk)
    assert total == ms.ALERT_REPEAT_MAX


def test_ack_clear_mute_and_off_stop_reminders(env):
    store, clk, pid = env
    _open_fault(env)
    clk.t += EVERY + 1
    assert store.notify_alert_reminders(clk.t, 0) == 0, "0 — не напоминать"
    store.set_mute(pid, 60)
    assert store.notify_alert_reminders(clk.t, EVERY) == 0, "«Не беспокоить» молчит"
    store.set_mute(pid, None)
    assert store.ack_alerts(pid, "fault") == 1
    assert store.notify_alert_reminders(clk.t, EVERY) == 0, "сброшено в панели"


def test_closed_alert_and_yellow_and_unannounced_get_no_reminders(env):
    store, clk, pid = env
    fault = _open_fault(env)
    yellow = {"code": "cv_cpu", "level": "medium", "text": "CV на CPU", "since": clk.t - 5}
    store.ingest(pid, _pulse(clk, [fault, yellow]))
    _send_all(store, clk)
    clk.t += EVERY + 1
    assert store.notify_alert_reminders(clk.t, EVERY) == 1, "только красная"
    assert _repeat_rows(store)[0]["code"] == "fault"
    _send_all(store, clk)
    store.ingest(pid, {"schema": 1, "sent_t": 0, "snapshot": {"plant": "Усп", "app_version": "3.0.99", "interval_s": 300, "text": "x", "alerts": []}, "events": []})
    clk.t += EVERY + 1
    assert store.notify_alert_reminders(clk.t, EVERY) == 0, "тревога снята"


def test_config_alert_repeat_min(tmp_path):
    import json
    p = tmp_path / "server.json"
    p.write_text(json.dumps({"telegram": {"token": "1234567890:AAFAKE-test_token_for_unit_tests_only", "chat_ids": [1]}}), encoding="utf-8")
    assert mt.load_config(tmp_path)["alert_repeat_s"] == 1800
    p.write_text(json.dumps({"telegram": {"token": "1234567890:AAFAKE-test_token_for_unit_tests_only", "chat_ids": [1], "alert_repeat_min": 10}}), encoding="utf-8")
    assert mt.load_config(tmp_path)["alert_repeat_s"] == 600
    p.write_text(json.dumps({"telegram": {"token": "1234567890:AAFAKE-test_token_for_unit_tests_only", "chat_ids": [1], "alert_repeat_min": 0}}), encoding="utf-8")
    assert mt.load_config(tmp_path)["alert_repeat_s"] == 0
