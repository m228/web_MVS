"""Переезд на MaxVision.exe: задача автозапуска, команды, откат имени. schtasks и PowerShell подменены."""
from pathlib import Path

import pytest

import autostart


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    """Собранная программа в tmp_path: рядом оба exe, запущены под прежним именем; tasks — задачи «планировщика»."""
    for name in ("MaxVision.exe", "web_MVS.exe"):
        (tmp_path / name).write_bytes(b"MZ")
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(autostart.sys, "executable", str(tmp_path / "web_MVS.exe"))
    state = {"tasks": {}, "calls": [], "ps": [], "dir": tmp_path}

    def run(args, timeout=20):
        state["calls"].append(args)
        if args[0] == "powershell":
            state["ps"].append(args[-1])
            return 0, "ok", ""
        action, name = args[1], args[args.index("/TN") + 1]
        if action == "/Create" and "/XML" in args:
            xml = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
            state["xml"] = xml
            state["tasks"][name] = xml.split("<Command>")[1].split("</Command>")[0] + " --no-browser"
            return 0, "", ""
        if action == "/Create":
            state["tasks"][name] = args[args.index("/TR") + 1]
            return 0, "", ""
        if name not in state["tasks"]:
            return 1, "", "не найден"
        if action == "/Delete":
            del state["tasks"][name]
        if "/XML" in args:
            command = state["tasks"][name].split('"')[1]
            return 0, "<Command>%s</Command><Arguments>--no-browser</Arguments>" % command, ""
        return 0, "", ""

    monkeypatch.setattr(autostart, "_run", run)
    return state


def test_command_prefers_new_exe(frozen):
    assert autostart.app_command() == '"%s" --no-browser' % (frozen["dir"] / "MaxVision.exe")
    (frozen["dir"] / "MaxVision.exe").unlink()
    assert autostart.app_command() == '"%s" --no-browser' % (frozen["dir"] / "web_MVS.exe")


def test_old_task_is_reported_enabled_and_not_stale(frozen):
    frozen["tasks"]["web_MVS"] = '"%s" --no-browser' % (frozen["dir"] / "web_MVS.exe")
    st = autostart.status()
    assert st["enabled"] and st["task"] == "web_MVS" and "stale_path" not in st, st


def test_task_from_other_folder_is_stale(frozen):
    frozen["tasks"]["MaxVision"] = '"C:\\old place\\MaxVision.exe" --no-browser'
    assert autostart.status()["stale_path"]


def test_enable_replaces_old_task(frozen):
    frozen["tasks"]["web_MVS"] = '"x" --no-browser'
    assert autostart.enable()["ok"]
    assert list(frozen["tasks"]) == ["MaxVision"], "двух задач быть не должно — иначе два запуска при входе"


def test_disable_removes_both(frozen):
    frozen["tasks"].update({"web_MVS": '"a"', "MaxVision": '"b"'})
    assert autostart.disable()["ok"] and not frozen["tasks"]


def test_migrate_moves_task_and_copies_firewall(frozen):
    old, new = frozen["dir"] / "web_MVS.exe", frozen["dir"] / "MaxVision.exe"
    frozen["tasks"]["web_MVS"] = '"%s" --no-browser' % old
    assert autostart.migrate() == {"firewall": "ok", "task": "moved"}
    assert list(frozen["tasks"]) == ["MaxVision"] and str(new) in frozen["tasks"]["MaxVision"]
    assert str(new) in frozen["ps"][0] and str(old) in frozen["ps"][0]
    assert autostart.migrate(("task",)) == {"task": "none"}, "повторный перенос ничего не меняет"


def test_foreign_task_is_left_alone(frozen):
    frozen["tasks"]["web_MVS"] = '"C:\\other\\web_MVS.exe" --no-browser'
    assert autostart.migrate(("task",)) == {"task": "foreign"} and list(frozen["tasks"]) == ["web_MVS"]


def test_migrate_needs_new_exe_and_frozen_build(frozen, monkeypatch):
    (frozen["dir"] / "MaxVision.exe").unlink()
    assert autostart.migrate() is None and not frozen["ps"]
    monkeypatch.setattr(autostart.sys, "frozen", False)
    assert autostart.migrate_later() is None


@pytest.mark.skipif(autostart.sys.platform != "win32", reason="разбор скриптов — только Windows PowerShell")
def test_firewall_script_parses(tmp_path):
    import subprocess
    f = tmp_path / "s.ps1"
    f.write_text(autostart._FIREWALL_PS.format(old_exe=r"C:\a b\web_MVS.exe", new_exe=r"C:\a b\MaxVision.exe"), encoding="utf-8-sig")
    check = ("$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e);"
             "if($e.Count){$e|%%{$_.Message};exit 1}" % f)
    r = subprocess.run(["powershell", "-NoProfile", "-Command", check], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(autostart.sys.platform != "win32", reason="Планировщик задач — только Windows")
def test_move_task_in_real_scheduler(tmp_path):
    """Настоящий планировщик, временные задачи со своими именами (прав админа не нужно: задача без повышения)."""
    import re
    import uuid
    mark = uuid.uuid4().hex[:8]
    old_name, new_name = "mvtest_%s_old" % mark, "mvtest_%s_new" % mark
    folder = tmp_path / "каталог & программы"
    old_exe, new_exe = folder / "web_MVS.exe", folder / "MaxVision.exe"
    try:
        code, out, err = autostart._run(["schtasks", "/Create", "/TN", old_name, "/TR", '"%s" --no-browser' % old_exe,
                                         "/SC", "ONCE", "/ST", "00:00", "/F"])
        if code != 0:
            pytest.skip("планировщик не даёт создать задачу: %s" % (err or out))
        assert autostart.move_task(old_exe, new_exe, old_name, new_name) == "moved"
        assert not autostart._exists(old_name)
        xml = autostart._run(["schtasks", "/Query", "/TN", new_name, "/XML"])[1]
        assert re.search(r"<Command>(.*?)</Command>", xml).group(1).replace("&amp;", "&").replace("&quot;", '"') == '"%s"' % new_exe, xml
        assert "<Arguments>--no-browser</Arguments>" in xml
    finally:
        for name in (old_name, new_name):
            autostart._run(["schtasks", "/Delete", "/TN", name, "/F"])


# ---------- апдейтер из самого приложения: сгенерированный скрипт выполняется по-настоящему ----------

def _apply(tmp_path, monkeypatch, staged_names, break_copy=False):
    """Запустить скрипт apply_update в песочнице. «Exe» — копии where.exe: запускаются и сразу выходят."""
    import os
    import shutil
    import subprocess

    import updater

    dummy = Path(os.environ["SystemRoot"]) / "System32" / "where.exe"
    app, staging = tmp_path / "каталог программы", tmp_path / ".update"
    staged = staging / "staged"
    (app / "_internal").mkdir(parents=True)
    (app / "_internal" / "VERSION").write_text("old", encoding="utf-8")
    shutil.copy(dummy, app / "web_MVS.exe")
    (staged / "_internal").mkdir(parents=True)
    (staged / "_internal" / "VERSION").write_text("new", encoding="utf-8")
    for name in staged_names:
        shutil.copy(dummy, staged / name)
    if break_copy:                                   # на месте файла из архива — папка: копирование падает, нужен откат
        (staged / "clash").write_text("x", encoding="utf-8")
        (app / "clash" / "inner").mkdir(parents=True)
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "_app_dir", lambda: app)
    monkeypatch.setattr(updater, "STAGING", staging)
    monkeypatch.setattr(updater, "STAGED", staged)
    monkeypatch.setattr(updater, "BACKUP", tmp_path / ".update_backup")
    monkeypatch.setattr(updater.crash_guard, "guard_pid", lambda: None)
    monkeypatch.setattr(updater.os, "getpid", lambda: 999999)
    started = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    assert updater.apply_update()["ok"]
    monkeypatch.undo()
    r = subprocess.run(started[0], capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return app, (app / "update.log").read_text(encoding="utf-8-sig")


@pytest.mark.skipif(autostart.sys.platform != "win32", reason="апдейтер — только Windows PowerShell")
def test_apply_installs_both_and_starts_new_exe(tmp_path, monkeypatch):
    app, log = _apply(tmp_path, monkeypatch, ("MaxVision.exe", "web_MVS.exe"))
    assert (app / "MaxVision.exe").is_file() and (app / "web_MVS.exe").is_file()
    assert (app / "_internal" / "VERSION").read_text(encoding="utf-8") == "new"
    assert "перезапуск" in log and "MaxVision.exe" in log, log


@pytest.mark.skipif(autostart.sys.platform != "win32", reason="апдейтер — только Windows PowerShell")
def test_apply_rollback_restores_old_exe(tmp_path, monkeypatch):
    app, log = _apply(tmp_path, monkeypatch, ("web_MVS.exe", "MaxVision.exe"), break_copy=True)
    assert "выполнен откат" in log, log
    assert (app / "web_MVS.exe").is_file() and (app / "_internal" / "VERSION").read_text(encoding="utf-8") == "old"
