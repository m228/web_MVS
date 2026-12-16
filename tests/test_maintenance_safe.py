import json
import os
import sqlite3
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import maintenance_ops as ops
import config_vault as vault
import data_maintenance as dm
from data_layout import location, MARKER, PENDING, installation_lock


@pytest.fixture
def plant(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "stopped", lambda root: None)
    monkeypatch.setattr(dm, "active_processes", lambda root: [])
    root = tmp_path / "MVS"
    root.mkdir()
    dm.atom(root/vault.SETTINGS, {"configs":str(tmp_path/"versions")})
    for key in ("plate_config.json","plate_config.last_good.json","config_backups/plate_config_old.json",
                "data/config_backups/multi.json","monitor.json","data/ui_layout.json"):
        (root/key).parent.mkdir(exist_ok=True,parents=True)
        dm.atom(root/key, {"revision":1})
    for key in ("Videos/micro/one.avi","cv_results/a/photo.jpg","cv_service/model/best.pt","dataset/photo","logs/one","event_shots/photo.jpg"):
        (root/key).parent.mkdir(exist_ok=True,parents=True)
        (root/key).write_bytes(b"original")
    add_sample(root)
    return root


def add_sample(root):
    con=sqlite3.connect(location(root,"mvs.db"))
    con.execute("create table if not exists samples(id integer primary key)")
    con.execute("insert into samples default values")
    con.commit()
    con.close()


def switch(root, **kwargs):
    return ops.switch(root, dm.TransferReport(), **kwargs)


def test_return_keeps_new_data_and_config_only(plant):
    switch(plant,target=True)
    add_sample(plant)
    dm.atom(location(plant,"plate_config.json"), {"revision":2})
    switch(plant,target=False)
    assert not ops.modern(plant)
    assert dm.inspect(plant,False,dm.inventory(plant,False))[0]["mvs.db"]["samples"]==2
    assert json.loads((plant/"plate_config.json").read_text())["revision"]==2
    versions=list(vault.vault(plant).glob("*.json"))
    assert len(versions)==2
    db=(plant/"mvs.db").read_bytes()
    switch(plant,config=b'{"revision":1}')
    assert (plant/"mvs.db").read_bytes()==db
    assert (plant/"plate_config.json").read_bytes()==b'{"revision":1}'
    assert len(list(vault.vault(plant).glob("*.json")))>=2


def test_partial_restore_and_restore_previous(plant):
    backup=ops.save(plant, ["Videos","cv_results"])
    (plant/"Videos/micro/one.avi").write_bytes(b"keep")
    (plant/"cv_results/a/photo.jpg").write_bytes(b"new")
    dm.atom(plant/"config_backups/plate_config_today.json", {"revision":2})
    add_sample(plant)
    switch(plant,backup=backup)
    assert (plant/"Videos/micro/one.avi").read_bytes()==b"keep"
    assert (plant/"config_backups/plate_config_today.json").exists()
    assert (plant/"cv_results/a/photo.jpg").read_bytes()==b"new"
    assert dm.inspect(plant,False,dm.inventory(plant,False))[0]["mvs.db"]["samples"]==1
    safety=next(ops.store(plant).glob("Safety-*"))
    switch(plant,backup=safety)
    assert dm.inspect(plant,False,dm.inventory(plant,False))[0]["mvs.db"]["samples"]==2


def test_videos_denied_rollback(plant,monkeypatch):
    # Fail after earlier renames, not before staging.
    before=dm.inventory(plant,False)
    orig=Path.rename
    def fail(p,target):
        if p==plant/"Videos":
            raise PermissionError("Videos")
        return orig(p,target)
    monkeypatch.setattr(Path,"rename",fail)
    with pytest.raises(PermissionError):
        switch(plant,target=True)
    assert dm.inventory(plant,False)==before
    assert not (plant/PENDING).exists()


def test_no_space_and_cancel(plant,monkeypatch):
    before=dm.inventory(plant,False)
    switch(plant,target=True,confirm=lambda:False)
    assert not (plant/MARKER).exists()
    with monkeypatch.context() as m:
        m.setattr(ops.shutil,"disk_usage",lambda _:type("D",(),{"free":0}))
        with pytest.raises(OSError):
            switch(plant,target=True)
    assert dm.inventory(plant,False)==before
    assert not (plant/PENDING).exists()


@pytest.mark.parametrize("undo", [False,True])
def test_actual_process_loss_and_reopen(plant,undo):
    before=dm.inventory(plant,False)
    script="""
import sys,os
from pathlib import Path
import maintenance_ops as ops, data_maintenance as dm
from data_layout import PENDING, installation_lock
root=Path(sys.argv[1])
dm.stopped=lambda root:None
orig=dm.atom
def crash(p,value):
    if p.name==PENDING and value.get("cursor")==4:
        os._exit(73)
    orig(p,value)
dm.atom=crash
with installation_lock(root,True):
    ops.switch(root,dm.TransferReport(),target=True)
"""
    r=subprocess.run([sys.executable,"-B","-c",script,str(plant)],cwd=Path(dm.__file__).parent,timeout=60)
    assert r.returncode==73
    assert (plant/PENDING).is_file()
    if os.name=="nt":
        with pytest.raises(SystemExit),installation_lock(plant,False):
            pass
    with installation_lock(plant,True):
        ops.recover(plant,dm.TransferReport(),undo)
    assert not (plant/PENDING).exists()
    assert ops.modern(plant)==(not undo)
    assert not (plant/"reports/maintenance").exists()
    assert len(list(plant.glob(".maxvision-switch-*/plan.json"))) == 1
    assert dm.inventory(plant,not undo)==ops.translate(before,False,not undo)


def test_only_new_completed_plans_are_archived(plant):
    old = plant / (ops.PREFIX + "0"*32)
    old.mkdir()
    (old/"plan.json").write_bytes(b"old")
    backup = ops.save(plant)
    archive = plant/"reports/maintenance"
    with installation_lock(plant, True):
        switch(plant, target=True)
        add_sample(plant)
        switch(plant, target=False)
        switch(plant, backup=backup)
        switch(plant, target=False)
    assert list(plant.glob(ops.PREFIX+"*")) == [old]
    assert (old/"plan.json").read_bytes() == b"old"
    plans = list(archive.glob("*/plan.json"))
    assert len(plans) == 3
    for path in plans:
        plan = json.loads(path.read_bytes())
        assert any(ops.PREFIX + path.parent.name in part for pair in plan["moves"] for part in pair)
        assert Path(plan["safety"]).is_dir()
    assert not (plant/PENDING).exists()
    assert dm.inspect(plant,False,dm.inventory(plant,False))[0]["mvs.db"]["samples"] == 1


@pytest.mark.parametrize("problem", [
    "collision", "empty", "denied", "unexpected", "directory", "tamper",
    "hardlink", "junction", "update", "pending", "previous",
])
def test_archive_is_optional_and_conservative(plant, monkeypatch, problem):
    original = ops.archive_plan
    archive = plant/"reports/maintenance"
    if problem == "junction":
        outside = plant.parent/"outside"
        outside.mkdir()
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(plant/"reports"), str(outside)], check=True)
        else:
            (plant/"reports").symlink_to(outside, target_is_directory=True)

    def inject(root, bucket, *args):
        folder = root/bucket
        plan = folder/"plan.json"
        dest = archive/bucket.removeprefix(ops.PREFIX)
        if problem in ("collision", "empty"):
            dest.mkdir(parents=True)
            if problem == "collision":
                (dest/"plan.json").write_bytes(b"existing")
        elif problem == "denied":
            def deny(*args):
                raise PermissionError()
            monkeypatch.setattr(Path, "rename", deny)
        elif problem == "unexpected":
            (folder/"new/only.bin").write_bytes(b"keep")
        elif problem == "directory":
            (folder/"new/unexpected").mkdir()
        elif problem == "tamper":
            plan.write_bytes(b"changed")
        elif problem == "hardlink":
            (root/"linked").hardlink_to(plan)
        elif problem == "update":
            dm_path = root/".maxvision-update-rollback"
            dm_path.mkdir()
            (dm_path/"pending.json").touch()
        elif problem == "pending":
            (root/PENDING).touch()
        elif problem == "previous":
            (folder/"previous").mkdir()
        original(root, bucket, *args)

    monkeypatch.setattr(ops, "archive_plan", inject)
    switch(plant, target=True)
    assert ops.modern(plant)
    folder, = plant.glob(ops.PREFIX+"*")
    assert (folder/"plan.json").is_file()
    if problem == "unexpected":
        assert (folder/"new/only.bin").read_bytes() == b"keep"
    if problem == "junction":
        assert not list(outside.iterdir())
    assert [p.read_bytes() for p in archive.glob("*/plan.json")] == (
        [b"existing"] if problem == "collision" else [])


def test_archive_tamper(plant):
    selected=ops.save(plant)
    (selected/"files/plate_config.json").write_text("{}")
    with pytest.raises(ValueError):
        switch(plant,backup=selected)
    assert json.loads((plant/"plate_config.json").read_text())=={"revision":1}


def test_backup_stays_outside(plant):
    with pytest.raises(ValueError):
        vault.external(plant,plant/"backups")
    snapshot=ops.save(plant, protected=True)
    with pytest.raises(ValueError):
        ops.discard_copy(plant,snapshot)
    assert snapshot.is_dir()

def test_corrupt_live_db_recover_from_verified(plant):
    copy=ops.save(plant)
    (plant/"mvs.db").write_bytes(b"broken database")
    switch(plant,backup=copy)
    assert dm.inspect(plant,False,dm.inventory(plant,False))[0]["mvs.db"]["samples"]==1
    assert next(ops.store(plant).glob("Quarantine-*/files/mvs.db")).read_bytes()==b"broken database"


def test_exclusions_not_touched_or_staged(plant):
    backup=ops.save(plant,["Videos"])
    assert dm.verify(backup)[0]["format"]==2
    add_sample(plant)
    switch(plant,backup=backup)
    assert not list(plant.glob(".maxvision-switch-*/new/Videos"))
    assert not list(plant.glob(".maxvision-switch-*/previous/Videos"))
    assert (plant/"Videos/micro/one.avi").read_bytes()==b"original"


def test_config_archive_automatic_and_separate(plant,monkeypatch):
    import plate_config
    monkeypatch.setattr(plate_config,"CONFIG_PATH",plant/"plate_config.json")
    monkeypatch.setattr(plate_config,"SNAP_DIR",plant/"config_backups")
    plate_config._atomic_write(plant/"plate_config.json",'{"revision":7}')
    assert {json.loads(f.read_bytes())["revision"] for f in vault.vault(plant).glob("*.json")}=={1,7}
    common=plant.parent/"storage"
    assert vault.namespace(plant,common)!=vault.namespace(plant.parent/"other",common)


def test_wrong_copy_without_db_refused(plant):
    path=plant/"mvs.db"
    db=path.read_bytes()
    path.unlink()
    backup=ops.save(plant)
    path.write_bytes(db)
    with pytest.raises(ValueError,match="mvs.db"):
        switch(plant,backup=backup)
    assert path.read_bytes()==db


def test_restore_cross_layout(plant):
    backup=ops.save(plant)
    switch(plant,target=True)
    add_sample(plant)
    switch(plant,backup=backup)
    assert ops.modern(plant)
    assert dm.inspect(plant,True,dm.inventory(plant,True))[0]["data/core/mvs.db"]["samples"]==1


def test_delete_last_copy_and_pending(plant):
    old=ops.save(plant)
    newer=ops.save(plant)
    (plant/PENDING).touch()
    with pytest.raises(ValueError):
        ops.discard_copy(plant,old)
    (plant/PENDING).unlink()
    ops.discard_copy(plant,old)
    with pytest.raises(ValueError):
        ops.discard_copy(plant,newer)
    assert newer.exists()


def test_windows_locked_directory(plant):
    if os.name!="nt":
        pytest.skip("Windows")
    import ctypes
    from ctypes import wintypes
    api=ctypes.WinDLL("kernel32",use_last_error=True)
    create=api.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    old=dm.inventory(plant,False)
    handle=create(str(plant/"Videos"),0x80000000,3,None,3,0x02000000,None)
    assert handle!=ctypes.c_void_p(-1).value
    try:
        with pytest.raises(PermissionError):
            switch(plant,target=True)
    finally:
        api.CloseHandle(wintypes.HANDLE(handle))
    assert not (plant/PENDING).exists()
    assert not ops.modern(plant)
    assert dm.inventory(plant,False)==old


def test_menu_storage_and_select_config(plant,monkeypatch):
    def choose(*answers):
        it=iter(answers)
        monkeypatch.setattr("builtins.input",lambda _:next(it))
        assert dm.menu(plant)==0
    choose("5","2",str(plant.parent/"external"),"да")
    assert vault.vault(plant).is_relative_to(plant.parent/"external")
    choose("1","2","")
    assert dm.verify(next(ops.store(plant).glob("MaxVision-*")))[0]["skip"]
    choose("7","1","1")
    choose("6","")
    choose("8","")
    choose("5","3")
    dm.atom(plant/"plate_config.json",{"revision":3})
    choose("5","1","2","да")
    assert json.loads((plant/"plate_config.json").read_text())["revision"]==1


def test_previous_changed_after_crash_is_retained(plant,monkeypatch):
    original=dm.atom
    with monkeypatch.context() as m:
        def stop(path,job):
            original(path,job)
            if path.name==PENDING and job.get("cursor")==2:
                raise SystemExit(73)
        m.setattr(dm,"atom",stop)
        with pytest.raises(SystemExit):
            switch(plant,target=True)
    job=json.loads((plant/PENDING).read_text())
    previous=plant/job["bucket"]/"previous"
    previous.mkdir(exist_ok=True)
    (previous/"new-user-file").write_bytes(b"keep")
    ops.recover(plant,dm.TransferReport())
    assert (previous/"new-user-file").read_bytes()==b"keep"


def test_empty_motion_folder_cannot_replace_motion_db(plant):
    folder=plant/"motion_service/data"
    folder.mkdir(parents=True)
    backup=ops.save(plant)
    (folder/"motion.db").write_bytes((plant/"mvs.db").read_bytes())
    with pytest.raises(ValueError,match="motion.db"):
        switch(plant,backup=backup)
    assert (folder/"motion.db").is_file()

def test_legacy_recovery_skip_only_identical_videos(plant,monkeypatch):
    folder=ops.save(plant)
    backup=plant/".maxvision-restore-old/new"
    shutil.copytree(folder/"files",backup)
    meta,result=dm.verify(folder)
    job={"moves":[["Videos",".maxvision-restore-old/previous/Videos"],
                  [".maxvision-restore-old/new/Videos","Videos"]],
         "files":meta["files"],"result":result,"modern":False,"extras":True}
    dm.atom(plant/PENDING,job)
    orig=Path.rename
    def deny(p,b):
        if p==plant/"Videos":
            raise PermissionError("locked")
        return orig(p,b)
    monkeypatch.setattr(Path,"rename",deny)
    src=plant/"Videos/micro/one.avi"
    src.write_bytes(b"changed")
    with pytest.raises(PermissionError):
        ops.recover(plant,dm.TransferReport())
    assert len(json.loads((plant/PENDING).read_text())["moves"])==2
    src.write_bytes(b"original")
    ops.recover(plant,dm.TransferReport())
    assert not (plant/PENDING).exists()
    assert src.read_bytes()==b"original"


def test_recovery_after_marker_and_interrupted_undo(plant,monkeypatch):
    original=Path.unlink
    before=dm.inventory(plant,False)
    with monkeypatch.context() as m:
        def die(p,*a,**kw):
            if p==plant/PENDING:
                raise SystemExit(73)
            return original(p,*a,**kw)
        m.setattr(Path,"unlink",die)
        with pytest.raises(SystemExit):
            switch(plant,target=True)
    assert (plant/MARKER).exists() and (plant/PENDING).exists()
    atom=dm.atom
    with monkeypatch.context() as m:
        history=[]
        def stop(path,job):
            if path.name==PENDING and job.get("undo"):
                history.append(1)
                if len(history)==2:
                    raise SystemExit(74)
            atom(path,job)
        m.setattr(dm,"atom",stop)
        with pytest.raises(SystemExit):
            ops.recover(plant,dm.TransferReport(),True)
    ops.recover(plant,dm.TransferReport())
    assert not (plant/MARKER).exists() and not (plant/PENDING).exists()
    assert dm.inventory(plant,False)==before


def test_repair_uses_only_selected_service(plant,monkeypatch):
    import maintenance_menu as ui
    (plant/"update.ps1").write_text("test")
    answers=iter(["6","cv","да"])
    monkeypatch.setattr("builtins.input",lambda _:next(answers))
    def run(cmd,**kwargs):
        assert cmd[-4:]==["-Components","cv","-NoRestart","-Force"]
        assert kwargs["cwd"]==plant and kwargs["check"]
        assert next(ops.store(plant).glob("Safety-*"))
        (plant/"cv_service/server.py").touch()
        (plant/"cv_service/.venv/Scripts").mkdir(parents=True)
        (plant/"cv_service/.venv/Scripts/python.exe").touch()
    monkeypatch.setattr(subprocess,"run",run)
    monkeypatch.setattr(ui,"service_status",lambda root:["cv: тест"])
    assert dm.menu(plant)==0
    assert (plant/"cv_service/model/best.pt").read_bytes()==b"original"


def test_interrupted_binary_update_blocks_start(plant,monkeypatch):
    import run
    rollback = plant / ".maxvision-update-rollback"
    rollback.mkdir()
    (rollback / "pending.json").write_text("{}")
    monkeypatch.setattr(run,"DATA_DIR",plant)
    monkeypatch.setattr(run,"_run",lambda: "started")
    monkeypatch.delenv("MV_UPDATE_TRIAL", raising=False)
    assert dm.menu(plant)==1
    with pytest.raises(SystemExit,match="update.bat"):
        run.main()
    monkeypatch.setenv("MV_UPDATE_TRIAL",str(plant))
    run.main()


def test_first_start_archives_legacy_config(plant,monkeypatch):
    import run, crash_guard
    monkeypatch.setattr(run,"DATA_DIR",plant)
    monkeypatch.setattr(run.sys,"frozen",True,raising=False)
    monkeypatch.setattr(run.sys,"argv",["MaxVision.exe"])
    monkeypatch.delenv("WEB_MVS_DIAG", raising=False)
    monkeypatch.setattr(crash_guard,"should_supervise",lambda *a:False)
    class StopBeforeApp(Exception):
        pass
    def before_app():
        raise StopBeforeApp()
    monkeypatch.setattr(crash_guard,"init_child",before_app)
    with pytest.raises(StopBeforeApp):
        run.main()
    assert any(p.read_bytes()==(plant/"plate_config.json").read_bytes()
               for p in vault.vault(plant).glob("plate_config*.json"))
    assert not (plant/MARKER).exists()

def test_json_441_before_large_hash(plant,monkeypatch):
    cfg = plant/"motion_service/data/motion_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_bytes(b'{\n'+b'\n'*439+b'never-export: 3}')
    monkeypatch.setattr(dm,"digest",lambda *a: pytest.fail("late validation"))
    answers=iter(["1","1",""])
    monkeypatch.setattr("builtins.input",lambda _:next(answers))
    assert dm.menu(plant)==1
    text=next((plant/"reports").glob("*.txt")).read_text("utf-8-sig")
    assert "motion_service/data/motion_config.json" in text
    assert "строка 441, столбец 1" in text and "never-export" not in text
    assert not (plant/PENDING).exists()


def test_broken_shot_log_kept_exactly(plant,monkeypatch):
    sub="shots/20261216/125530/log.json"
    f=plant/"motion_service/data"/sub
    f.parent.mkdir(parents=True)
    f.write_bytes(b'{"time":0,\n}')
    for answers in (["1","1",""],["3","да"],["4","да"]):
        it=iter(answers)
        monkeypatch.setattr("builtins.input",lambda _:next(it))
        assert dm.menu(plant)==0
        assert (location(plant,"motion_service/data")/sub).read_bytes()==b'{"time":0,\n}'
    for report in (plant/"reports").glob("*.txt"):
        text=report.read_text("utf-8-sig")
        assert "С ПРЕДУПРЕЖДЕНИЕМ" in text and sub in text


def test_reject_unexpected_json_name_in_shots(plant):
    f=plant/"motion_service/data/shots/20261216/125530/motion_config.json"
    f.parent.mkdir(parents=True)
    f.write_bytes(b'{"a":1,}')
    with pytest.raises(dm.InvalidJSON,match="motion_config.json"):
        switch(plant,target=True)
    assert not (plant/PENDING).exists()


@pytest.mark.parametrize("base", ["motion_service/data", "data/motion"])
@pytest.mark.parametrize("name", ["motion_config.json", "motion_config--.json", "motion_config_20261128_115352.json"])
@pytest.mark.parametrize("data", [b'{"token":"never-export",\n}', b'\xff', b'[]'])
def test_old_motion_config_is_warning_only(plant, base, name, data):
    rel = f"{base}/old/{name}"
    f = plant / rel
    f.parent.mkdir(parents=True)
    f.write_bytes(data)
    report = dm.TransferReport()
    assert not dm.check_json(plant, rel, report)
    assert report.warning and rel in report.lines[-1]
    assert "never-export" not in report.lines[-1]
    assert f.read_bytes() == data


@pytest.mark.parametrize("rel", [
    "motion_service/data/motion_config.json", "data/motion/motion_config.json",
    "motion_service/data/old/other.json", "data/motion/old/plate_config.json",
    "data/motion/old/tmp/motion_config.json", "data/motion/older/motion_config.json",
    "data/motion/old/motion_config_live.json", "data/motion/old/motion_config.json.json",
    "voice_service/data/old/motion_config.json", "archive/data/motion/old/motion_config.json",
    "data/motion/archive/old/motion_config.json", "old/motion_config.json",
])
def test_old_motion_exception_is_path_specific(plant, rel):
    f = plant / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b'{"broken":')
    with pytest.raises(dm.InvalidJSON):
        dm.check_json(plant, rel, dm.TransferReport())


def test_motion_old_snapshot_round_trip_and_tamper(plant, monkeypatch):
    import hashlib

    folder = plant / "motion_service/data"
    (folder / "old").mkdir(parents=True)
    rel = "motion_service/data/old/motion_config.json"
    cfg = folder / "motion_config.json"
    cfg.write_bytes(b'{"cameras":[{"id":"test"}]}')
    live = cfg.read_bytes()
    broken = b'{"a":1,' + b"\r\n"*440
    (plant / rel).write_bytes(broken)

    def perform(*args):
        answers = iter(args)
        monkeypatch.setattr("builtins.input", lambda _: next(answers))
        assert dm.menu(plant) == 0
        base = location(plant, "motion_service/data")
        assert (base / "old/motion_config.json").read_bytes() == broken
        assert (base / "motion_config.json").read_bytes() == live
        text = sorted((plant / "reports").glob("*.txt"))[-1].read_text("utf-8-sig")
        assert "С ПРЕДУПРЕЖДЕНИЕМ" in text and "old/motion_config.json" in text

    perform("1", "1", "")
    backup = next(ops.store(plant).glob("MaxVision-*"))
    meta, _ = dm.verify(backup)
    assert meta["files"][rel] == hashlib.sha256(broken).hexdigest()
    perform("7", "1", "1")
    perform("2", "p", str(backup), "")
    perform("3", "да")
    assert ops.modern(plant)
    perform("4", "да")
    assert not ops.modern(plant)
    (plant / rel).unlink()
    perform("2", "p", str(backup), "да", "да")
    damaged = backup / "files" / rel
    damaged.write_bytes(broken[:-1]+b"!")
    answers = iter(["2", "p", str(backup)])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert dm.menu(plant) == 1
    text = sorted((plant / "reports").glob("*.txt"))[-1].read_text("utf-8-sig")
    assert "контрольные суммы копии не совпадают" in text
    with pytest.raises(ValueError, match="контрольные суммы"):
        switch(plant, backup=backup)
    assert (plant / rel).read_bytes() == broken and cfg.read_bytes() == live
    assert not (plant / PENDING).exists()
