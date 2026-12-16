import sqlite3
from pathlib import Path

import pytest

import data_maintenance as maintenance
from data_layout import MARKER, PENDING, installation_lock, location


def plant(root):
    db = root / "cam_events.db"
    with sqlite3.connect(db) as con:
        con.execute("create table episodes(id integer, shot text)")
        con.executemany("insert into episodes values(?,?)", [(1, "cam/a.jpg"), (2, "gone.jpg")])
    con.close()
    for name in ("event_shots/cam/a.jpg", "data/opcua_pki/client.der", "smena_test.csv"):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"example")
    (root / "monitor.json").write_text("{}")


def test_season_restore_and_migration(tmp_path):
    plant(tmp_path)
    dest = tmp_path / "backups/snapshots/season"
    maintenance.snapshot(tmp_path, dest)
    rows, found, missing = maintenance.migrate(tmp_path)
    assert rows["data/core/cam_events.db"]["episodes"] == 2
    assert (found, missing) == (1, 1)
    assert (location(tmp_path, "event_shots") / "cam/a.jpg").is_file()
    assert maintenance.migrate(tmp_path) == (rows, found, missing)
    (tmp_path / "smena_test.csv").write_bytes(b"new")
    (tmp_path / "data/opcua_pki/client.der").unlink()
    maintenance.restore(tmp_path, dest)
    assert not (tmp_path / MARKER).exists()
    assert (tmp_path / "smena_test.csv").read_bytes() == b"example"
    assert (tmp_path / "data/opcua_pki/client.der").read_bytes() == b"example"
    (dest / "files/monitor.json").write_text("null")
    with pytest.raises(ValueError):
        maintenance.restore(tmp_path, dest)
    assert (tmp_path / "monitor.json").read_text() == "{}"


def test_resume_after_rename(tmp_path, monkeypatch):
    plant(tmp_path)
    original = maintenance.atom
    calls = 0

    def power_loss(path, data):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("interrupted after rename")
        original(path, data)

    monkeypatch.setattr(maintenance, "atom", power_loss)
    with pytest.raises(OSError):
        maintenance.migrate(tmp_path)
    assert (tmp_path / PENDING).exists()
    assert not (tmp_path / MARKER).exists()
    monkeypatch.setattr(maintenance, "atom", original)
    assert maintenance.migrate(tmp_path)[1:] == (1, 1)


def test_partial_download_and_conflict(tmp_path):
    plant(tmp_path)
    partial = tmp_path / "motion_service/data/motion.db-wal.download"
    partial.parent.mkdir(parents=True)
    partial.touch()
    with pytest.raises(ValueError, match="загрузка"):
        maintenance.migrate(tmp_path)
    partial.unlink()
    dst = tmp_path / "data/core/cam_events.db"
    dst.parent.mkdir(parents=True)
    dst.touch()
    with pytest.raises(ValueError, match="назначение"):
        maintenance.migrate(tmp_path)
    assert not (tmp_path / PENDING).exists()


@pytest.mark.skipif(maintenance.os.name != "nt", reason="Windows handle sharing")
def test_maintenance_and_runtime_exclude_each_other(tmp_path):
    with installation_lock(tmp_path, False), installation_lock(tmp_path, False):
        with pytest.raises(OSError), installation_lock(tmp_path, True):
            pass
    with installation_lock(tmp_path, True):
        with pytest.raises(OSError), installation_lock(tmp_path, False):
            pass

def test_native_motion_history(tmp_path):
    from motion_service.motion_store import MotionStore
    db = MotionStore(tmp_path / "motion_service/data/motion.db")
    db.add_sound("cam", 123, 1.5, 1)
    db.close()
    maintenance.migrate(tmp_path)
    db = MotionStore(location(tmp_path, "motion_service/data") / "motion.db")
    try:
        assert db.sound_history("cam", 120, 130, 1)
        db.add_sound("cam", 124, 2.0, 2)
        db.flush()
        assert len(db.sound_history("cam", 120, 130, 1)) == 2
    finally:
        db.close()


def test_restore_refuses_old_service_before_writing(tmp_path):
    plant(tmp_path)
    maintenance.migrate(tmp_path)
    dest = tmp_path / "backups/snapshots/season"
    maintenance.snapshot(tmp_path, dest)
    server = tmp_path / "voice_service/server.py"
    server.parent.mkdir(exist_ok=True)
    server.write_text("# old version")
    with pytest.raises(ValueError, match="voice_service"):
        maintenance.restore(tmp_path, dest)
    assert not (tmp_path / PENDING).exists()


@pytest.mark.parametrize("existing", [False, True])
def test_upgraded_exe_keeps_legacy_paths_until_manual_transfer(tmp_path, monkeypatch, existing):
    import run
    from data_layout import MOVED

    if existing:
        plant(tmp_path)
    monkeypatch.setattr(run, "DATA_DIR", tmp_path)
    monkeypatch.setattr(run.sys, "frozen", True, raising=False)
    monkeypatch.setattr(run.sys, "argv", ["MaxVision.exe", "--diag"])
    calls = []
    monkeypatch.setattr(run, "run_diag", lambda: calls.append(True))

    def start(modern):
        run.main()
        for old, new in MOVED.items():
            assert location(tmp_path, old) == tmp_path / (new if modern else old)
        assert (tmp_path / MARKER).is_file() == modern

    start(False)
    if not existing:
        plant(tmp_path)
    backup = tmp_path / "backups/snapshots/before"
    maintenance.snapshot(tmp_path, backup)
    start(False)
    maintenance.migrate(tmp_path)
    start(True)
    maintenance.restore(tmp_path, backup)
    start(False)
    (tmp_path / PENDING).touch()
    with pytest.raises(SystemExit, match="DataMaintenance"):
        run.main()
    assert len(calls) == 4


def test_motion_override_is_legacy_only(tmp_path, monkeypatch):
    monkeypatch.setenv("MOTION_DATA", "../external")
    assert location(tmp_path, "motion_service/data").resolve() == tmp_path / "external"
    with pytest.raises(ValueError, match="MOTION_DATA"):
        maintenance.migrate(tmp_path)
    monkeypatch.setenv("MOTION_DATA", "data")
    maintenance.migrate(tmp_path)
    monkeypatch.setenv("MOTION_DATA", "../external")
    assert location(tmp_path, "motion_service/data") == tmp_path / "data/motion"

def test_reference_set_stays_available_after_transfer_and_restore(tmp_path, monkeypatch):
    import model_check
    import paths

    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    ref = tmp_path / "ref_set" / "frame.jpg"
    ref.parent.mkdir()
    ref.write_bytes(b"reference")
    backup = tmp_path / "backups/snapshots/legacy"
    maintenance.snapshot(tmp_path, backup)
    maintenance.migrate(tmp_path)
    assert model_check.ref_dir({}) == ref.parent
    ref.unlink()
    maintenance.restore(tmp_path, backup)
    assert (model_check.ref_dir({}) / ref.name).read_bytes() == b"reference"


@pytest.fixture
def transfer_menu(tmp_path, monkeypatch):
    plant(tmp_path)
    monkeypatch.setattr(maintenance, "active_processes", lambda root: [])
    monkeypatch.setenv("COMPUTERNAME", "ЗАВОД-01")
    monkeypatch.setattr("builtins.input", lambda prompt: "3" if "Выберите действие" in prompt else "да")
    monkeypatch.setattr(maintenance, "stopped", lambda root: None)

    def run_menu(expected=0):
        folder = tmp_path / "reports"
        before = set(folder.glob("*.txt"))
        assert maintenance.menu(tmp_path) == expected
        path, = set(folder.glob("*.txt")) - before
        assert path.name.startswith("DataMaintenance_ЗАВОД-01_")
        text = path.read_text("utf-8-sig")
        assert "ЗАВОД-01" in text and maintenance.datetime.now().strftime("%d.%m.%Y") in text
        return text

    return run_menu


def test_transfer_report_and_repeat(tmp_path, transfer_menu):
    (tmp_path / "monitor.json").write_text('{"token":"never-export"}')
    text = transfer_menu()
    assert "Результат    ЗАВЕРШЕНО" in text and "SHA-256" in text
    assert "never-export" not in text and str(tmp_path) not in text
    assert text.count("cam_events.db  |  таблиц 1  |  строк 2") == 2
    assert text.count("файлов JSON — 1") == 2
    assert "доступны 1  |  отсутствуют 1" in text and "До операции" in text
    repeat = transfer_menu()
    assert "без переноса" in repeat and "До переноса" not in repeat
    assert "по журналу" not in repeat and "До операции" not in repeat


def test_report_on_failure_and_resume(tmp_path, transfer_menu, monkeypatch):
    original = maintenance.atom
    with monkeypatch.context() as patch:
        def interrupt(path, data):
            if path.name == PENDING and path.exists():
                raise OSError("private-password")
            original(path, data)
        patch.setattr(maintenance, "atom", interrupt)
        text = transfer_menu(1)
        assert "НЕ ЗАВЕРШЕНО" in text and "Повторите пункт 3" in text
        assert "private-password" not in text and "закрытие журнала" not in text
    text = transfer_menu()
    assert "Продолжение переноса" in text and "После переноса" in text
    assert not (tmp_path / PENDING).exists()


def test_report_bad_json(tmp_path, transfer_menu):
    (tmp_path / "monitor.json").write_text('{"token":"never-export"')
    text = transfer_menu(1)
    assert "Некорректный JSON" in text and "never-export" not in text
    assert "После переноса" not in text and not (tmp_path / MARKER).exists()


def test_report_checksum_mismatch(tmp_path, transfer_menu, monkeypatch):
    original = maintenance.inventory

    def tamper(root, modern, extras=True, **kwargs):
        if modern and root == tmp_path:
            (root / "data/core/monitor.json").write_text('{"token":"never-export"}')
        return original(root, modern, extras, **kwargs)

    monkeypatch.setattr(maintenance, "inventory", tamper)
    text = transfer_menu(1)
    assert "не совпали состав или контрольные суммы" in text
    assert "never-export" not in text and "После переноса\nФайлов сверено" not in text
    assert not (tmp_path / PENDING).exists()
    assert "Исходное состояние восстановлено" in text


def test_report_omits_custom_db_name(tmp_path, transfer_menu):
    folder = tmp_path / "motion_service/data"
    folder.mkdir(parents=True)
    (folder / "never-export.db").write_bytes((tmp_path / "cam_events.db").read_bytes())
    text = transfer_menu()
    assert "never-export" not in text and "база №2" in text
    assert "С ПРЕДУПРЕЖДЕНИЕМ" in text


def test_report_on_move_conflict(tmp_path, transfer_menu, monkeypatch):
    import maintenance_ops as ops
    original = ops.perform

    def conflict(root, job, report, undo=False):
        if undo:
            return original(root,job,report,undo)
        target = root / "data/core/cam_events.db"
        target.parent.mkdir(parents=True)
        target.touch()
        return original(root, job, report)

    monkeypatch.setattr(ops, "perform", conflict)
    text = transfer_menu(1)
    assert "Конфликт" in text and "FileExistsError" in text and str(tmp_path) not in text


def test_progress_full_cycle(tmp_path, capsys, monkeypatch):
    plant(tmp_path)
    dest = tmp_path / "backups/snapshots/plant"
    original = maintenance.digest

    def first_read(path, progress):
        assert dest.with_suffix(".partial").is_dir() and not dest.exists()
        return original(path, progress)

    with monkeypatch.context() as patch:
        patch.setattr(maintenance, "digest", first_read)
        maintenance.snapshot(tmp_path, dest)
    out = capsys.readouterr().out
    assert out.index(".partial") < out.index("SHA-256") < out.index("Копирование файлов")
    assert out.count("100%") == 3 and "[3/3]" in out
    maintenance.migrate(tmp_path)
    maintenance.restore(tmp_path, dest)
    out = capsys.readouterr().out
    assert "Перенос 1/" in out and "Проверка после переноса" in out
    assert "перед восстановлением" in out and "Копирование файлов" in out


def test_progress_inside_file(tmp_path, capsys, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "large").write_bytes(b"x" * (2 * 1024**2))
    clock = iter(range(0, 1000, 6))
    monkeypatch.setattr(maintenance.time, "monotonic", lambda: next(clock))
    maintenance.copy_files(source, tmp_path / "dest", {"large": "hash"})
    out = capsys.readouterr().out
    assert "50%" in out and "100%" in out and "МБ/с" in out and "осталось" in out
    assert (tmp_path / "dest/large").read_bytes() == (source / "large").read_bytes()


def test_report_error_is_not_transfer_error(tmp_path, transfer_menu, capsys):
    (tmp_path / "reports").write_text("keep")
    assert maintenance.menu(tmp_path) == 0
    assert (tmp_path / MARKER).exists() and (tmp_path / "reports").read_text() == "keep"
    assert "Не удалось сохранить отчёт" in capsys.readouterr().err


def test_resume_restore_is_not_migration(tmp_path, transfer_menu, monkeypatch):
    backup = tmp_path / "backups/snapshots/legacy"
    maintenance.snapshot(tmp_path, backup)
    maintenance.migrate(tmp_path)
    with monkeypatch.context() as patch:
        def interrupt(root):
            raise OSError
        patch.setattr(maintenance, "resume", interrupt)
        with pytest.raises(OSError):
            maintenance.restore(tmp_path, backup)
    text = transfer_menu()
    assert "Продолжение восстановления" in text and "прежние" in text


def test_process_scope(tmp_path):
    root = tmp_path / "MVS"
    def proc(pid, path, parent=0, server=False, born=10):
        return dict(path=str(path), pid=pid, parent=parent, server=server, born=born)

    py = root / "motion_service/.venv/Scripts/python.exe"
    rows = [proc(1, root / "MaxVision.exe"), proc(2, root / "web_MVS.exe"),
            proc(3, py, server=True), proc(4, "python.exe", 3, True),
            proc(5, tmp_path / "MVS2/MaxVision.exe"), proc(6, py),
            proc(7, "python.exe", 3, True, born=5), proc(8, "python.exe", 3),
            proc(9, root / ".venv/Scripts/python.exe", server=True)]
    assert [r["pid"] for r, _ in maintenance._owned(root, rows)] == [1, 2, 4, 3]


@pytest.mark.parametrize("answer", ["", "Нет", "n"])
def test_decline_keeps_processes(tmp_path, monkeypatch, answer):
    monkeypatch.setattr(maintenance, "active_processes", lambda root: [({"pid": 42, "path": "MaxVision.exe"}, "MaxVision")])
    monkeypatch.setattr(maintenance, "close_processes", lambda rows: pytest.fail("unexpected close"))
    monkeypatch.setattr("builtins.input", lambda _: answer)
    assert maintenance.menu(tmp_path) == 1
    assert not list(tmp_path.iterdir())


def test_stop_rechecks_before_menu(tmp_path, monkeypatch):
    process = ({"pid": 42, "path": "MaxVision.exe"}, "MaxVision")
    closed = []
    monkeypatch.setattr(maintenance, "active_processes", lambda root: [process])
    monkeypatch.setattr(maintenance, "close_processes", closed.extend)
    monkeypatch.setattr("builtins.input", lambda _: "Да")
    assert maintenance.menu(tmp_path) == 1
    assert closed == [process] and not list(tmp_path.iterdir())


def test_confirm_then_backup(tmp_path, monkeypatch):
    plant(tmp_path)
    process = ({"pid": 42, "path": "MaxVision.exe"}, "MaxVision")
    closed = []
    monkeypatch.setattr(maintenance, "active_processes", lambda root: [] if closed else [process])
    monkeypatch.setattr(maintenance, "close_processes", closed.extend)
    answers = iter(["да", "1", "1", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert maintenance.menu(tmp_path) == 0
    assert closed == [process] and list(tmp_path.glob("backups/snapshots/*/snapshot.json"))
