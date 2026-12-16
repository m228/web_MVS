"""Этапы установки из локального пакета без запуска системного установщика."""
import pytest
import updater
import sysmon


@pytest.mark.parametrize("staged,components,ok,state", [
    (True,"main",True,"restarting"),(True,"main,cv",False,"launch_err"),
    (True,"",True,"restarting"), (False,"main",True,None),(True,"motion",False,None)])
def test_launch_step(monkeypatch, staged, components, ok, state):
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
