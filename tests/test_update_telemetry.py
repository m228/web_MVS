"""Этапы установки из локального пакета без запуска системного установщика."""
import pytest
import updater
import sysmon
import auto_update
from test_auto_update import Env
from test_update_sources import sources  # noqa: F401


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "_fallback_main", None)
    monkeypatch.setattr(auto_update, "STATE_FILE", tmp_path / "auto_update.json")


@pytest.mark.parametrize("staged,components,ok,state", [
    (True,"main",True,"restarting"),(True,"main,cv",False,"launch_err"),
    (True,"",True,"restarting"), (False,"main",True,None),(True,"motion",False,None)])
def test_launch_step(monkeypatch, staged, components, ok, state):
    monkeypatch.setattr(updater, "_meta_cache", None)
    reports=[]
    monkeypatch.setattr(updater, "staged_version", lambda: "1.0.1")
    monkeypatch.setattr(updater, "_run_update_script", lambda *args: {"ok":ok})
    monkeypatch.setattr(sysmon, "report", lambda *args: reports.append(args))
    assert updater.run_update_script(staged=staged,components=components)=={"ok":ok}
    assert [r[3]["state"] for r in reports]==([state] if state else [])


def test_monitor_unavailable(monkeypatch):
    def broken(*args):
        raise OSError("unavailable")
    monkeypatch.setattr(updater, "staged_version", lambda: "1.0.1")
    monkeypatch.setattr(updater, "_run_update_script", lambda *args: {"ok":True})
    monkeypatch.setattr(sysmon, "report", broken)
    assert updater.run_update_script(staged=True)["ok"]


@pytest.mark.parametrize("started,expected", [("1.0.0", "failed"), ("1.0.1", "ok")])
def test_manual_restart_result_once(monkeypatch, started, expected):
    path = auto_update.STATE_FILE
    monkeypatch.setattr(auto_update, "read_version", lambda: "1.0.0")
    monkeypatch.setattr(updater, "read_version", lambda: "1.0.0")
    monkeypatch.setattr(updater, "staged_version", lambda: "1.0.1")
    monkeypatch.setattr(updater, "_run_update_script", lambda *args: {"ok": True})
    events = []
    def report(kind, level, text, data):
        events.append((kind, data["state"], data["from"], data["to"]))
        return True
    monkeypatch.setattr(sysmon, "report", report)
    assert updater.run_update_script(staged=True, components="main")["ok"]
    monkeypatch.setattr(auto_update, "read_version", lambda: started)
    monkeypatch.setattr(auto_update.update_health, "evaluate", lambda *a: {"done": True, "ok": [], "bad": []})
    agent = auto_update.AutoUpdater(state_file=path, frozen_fn=lambda: True, report_fn=report,
                                    health_src={}, clock=lambda: 0, start_reason_fn=lambda: "app_restart")
    agent.resume()
    agent._health_step(auto_update.HEALTH_FIRST_S + 1)
    agent.resume()
    assert events == [("update_step", "restarting", "1.0.0", "1.0.1"),
                      ("update", expected, "1.0.0", "1.0.1")]
    assert "pending" not in auto_update._read_state(path)


def test_auto_steps_and_cancel(monkeypatch, tmp_path):
    env = Env(monkeypatch, tmp_path)
    env.cfg["auto_restart"] = False
    env.first_check()
    env.tick(5)
    env.cfg["auto_restart"] = True
    env.window = (False, "занято")
    env.tick(5)
    env.tick(5)
    env.window = (True, "")
    env.tick(1)
    env.tick(auto_update.HOLD_S)
    env.ag.cancel()
    env.tick(60)
    steps = [d for kind, _, _, d in env.reports if kind == "update_step"]
    assert [d["state"] for d in steps] == ["manual", "waiting", "countdown", "cancelled"]
    assert all((d["from"], d["to"]) == ("2.0.49", "2.0.50") for d in steps)
    assert not env.runs


def test_auto_launch_error_clears_pending(monkeypatch, tmp_path):
    env = Env(monkeypatch, tmp_path)
    def failed(*args, **kwargs):
        raise OSError("no process")
    monkeypatch.setattr(updater, "run_update_script", failed)
    env.first_check()
    env.tick(auto_update.HOLD_S + 1)
    env.tick(11)
    assert "pending" not in auto_update._read_state(env.state_file)
    assert "no process" in env.ag.state()["auto"]["waiting_for"]


@pytest.mark.parametrize("corrupt", [False, True])
def test_local_download_events(monkeypatch, sources, corrupt):
    events = []
    monkeypatch.setattr(sysmon, "report", lambda *args: events.append(args))
    updater.check_latest()
    del sources.routes["/gitea/assets/v1.0.1/web_MVS_v1.0.1.zip"]
    if corrupt:
        sources.routes["/github/assets/v1.0.1/web_MVS_v1.0.1.zip"] = b"x" * len(sources.archive)
    result = updater.download_latest(extract=False)
    assert result["ok"] == (not corrupt)
    assert [e[3]["state"] for e in events] == ["downloading", "download_err" if corrupt else "staged"]
    assert all(e[0] == "update_step" and e[3]["to"] == "1.0.1" for e in events)
    if not corrupt:
        assert events[-1][3]["source"] == "GitHub"


def test_full_download_fallback_uses_recent_main_version(monkeypatch, sources):
    events = []
    monkeypatch.setattr(sysmon, "report", lambda *args: events.append(args))
    monkeypatch.setattr(auto_update, "read_version", lambda: "1.0.0")
    monkeypatch.setattr(updater, "_run_update_script", lambda *args: {"ok": True})
    assert updater.check_latest()["latest"] == "1.0.1"
    updater._github_probe.result(5)
    calls = sources.calls.copy()
    assert updater.run_update_script(components="main,motion", staged=False)["ok"]
    assert sources.calls == calls
    assert events[-1][3]["state"] == "restarting"
    assert auto_update._read_state(auto_update.STATE_FILE)["pending"]["to"] == "1.0.1"
    monkeypatch.setattr(updater, "_meta_cache", (0, updater._meta_cache[1]))
    assert updater.run_update_script(components="main", staged=False)["ok"]
    assert len(events) == 1
    monkeypatch.setattr(auto_update, "read_version", lambda: "1.0.2")
    agent = auto_update.AutoUpdater(state_file=auto_update.STATE_FILE, frozen_fn=lambda: True,
                                    start_reason_fn=lambda: "app_update")
    agent.resume()
    assert agent._health["to"] == "1.0.2"


def test_slow_delta_failure_keeps_target_for_powershell(monkeypatch, sources):
    events = []
    monkeypatch.setattr(sysmon, "report", lambda *args: events.append(args))
    monkeypatch.setattr(auto_update, "read_version", lambda: "1.0.0")
    monkeypatch.setattr(updater, "_run_update_script", lambda *args: {"ok": True})
    def slow_failure(*args):
        monkeypatch.setattr(updater, "_meta_cache", (0, updater._meta_cache[1]))
        raise OSError("timeout")
    monkeypatch.setattr(updater, "_fetch_package", slow_failure)
    assert updater.download_latest(extract=False, delta_only=True)["delta_failed"]
    assert updater.run_update_script(components="main", staged=False)["ok"]
    assert [e[3]["state"] for e in events] == ["downloading", "download_err", "restarting"]
    assert auto_update._read_state(auto_update.STATE_FILE)["pending"]["to"] == "1.0.1"
