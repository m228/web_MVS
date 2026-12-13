"""Offline maintenance of a stopped MaxVision installation (standard library only)."""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from data_layout import MARKER, MOVED, PENDING, installation_lock

# Season data whose runtime paths are intentionally unchanged.
KEEP = ("auto_update.json", "update_choice.json", "cv_results", "cv_history", "ref_set",
        "boil_archive", "fracture_lab", "database", "voice_service/model",
        "cv_service/model", "level_service/model", "export", "data/opcua_pki", "logs", "video_service/video")
META = "snapshot.json"


def atom(path, value):
    tmp = path.with_suffix(".writing")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def initialize(root):
    for name in ("data/core", "data/media"):
        (root / name).mkdir(parents=True, exist_ok=True)
    atom(root / MARKER, 2)


def safe(path):
    attributes = getattr(path.lstat(), "st_file_attributes", 0)
    if path.is_symlink() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Ссылка или точка подключения: {path}")


def checked(root, rel):
    p = Path(rel)
    if p.is_absolute() or p.drive or not p.parts or ".." in p.parts or ":" in str(p):
        raise ValueError("Недопустимый путь")
    current = root
    for part in p.parts:
        current /= part
        if current.exists() or current.is_symlink():
            safe(current)
    return current


def paths(modern, extras=True, root=None):
    names = list(MOVED.values() if modern else MOVED)
    for name in list(names):
        if name.endswith(".db"):
            names += [name + "-wal", name + "-shm", name + "-journal"]
    if extras:
        names.extend(KEEP)
        if root:
            names.extend(p.name for p in root.glob("*.csv") if p.is_file())
    return names


def digest(p):
    with p.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()


def walk(p):
    safe(p)
    yield p
    if p.is_dir():
        for child in sorted(p.iterdir()):
            yield from walk(child)


def inventory(root, modern, extras=True):
    files = {}
    for key in ("cam_events.db", "sysmon.db", "mvs.db"):
        db = checked(root, MOVED[key] if modern else key)
        if any(db.parent.glob(db.name + "*.download")):
            raise ValueError(f"Неполная загрузка SQLite: {db.name}")
    for name in paths(modern, extras, root):
        p = checked(root, name)
        if p.exists():
            for item in walk(p):
                if item.name.endswith(".download"):
                    raise ValueError(f"Неполная загрузка: {item}")
                if item.name.endswith(("-wal", "-journal", "-shm")) and not item.with_name(item.name.rsplit("-", 1)[0]).is_file():
                    raise ValueError(f"Файл журнала без базы: {item}")
                if item.name.endswith("-shm"):
                    continue  # SQLite rebuilds its shared memory index
                rel = item.relative_to(root).as_posix()
                files[rel] = None if item.is_dir() else digest(item)
    return files


def inspect(root, modern, files):
    def where(key):
        return root / (MOVED[key] if modern else key)
    rows = {}
    missing = found = 0
    for rel, checksum in files.items():
        if checksum is None:
            continue
        p = root / rel
        if p.suffix.lower() == ".json" and not ("backup" in rel.lower() or "corrupt" in rel.lower()):
            parsed = json.loads(p.read_text("utf-8-sig"))
            if p.name in ("motion_config.json", "plate_config.json", "monitor.json", "save_settings.json") and not isinstance(parsed, dict):
                raise ValueError(f"Неверный формат настроек: {rel}")
        if p.suffix.lower() != ".db":
            continue
        print("Проверяю SQLite:", rel, flush=True)
        if p.stat().st_size == 0:
            raise ValueError(f"Пустая база: {rel}")
        # SQLite can create an empty WAL even on a read-only connection.
        # Immutable mode is safe only when no WAL frames need to be replayed.
        rollback = p.with_name(p.name + "-journal")
        if rollback.is_file():
            with rollback.open("rb") as f:
                if any(f.read(8)):
                    raise ValueError(f"База требует завершения отката SQLite: {rel}")
        wal = p.with_name(p.name + "-wal")
        query = "?mode=ro" if wal.is_file() and wal.stat().st_size else "?mode=ro&immutable=1"
        with closing(sqlite3.connect(p.as_uri() + query, uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError(f"Повреждена база: {rel}")
            tables = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            counts = {}
            for table in tables:
                escaped = table.replace('"', '""')
                counts[table] = db.execute(f'SELECT count(*) FROM "{escaped}"').fetchone()[0]
            rows[rel] = counts
            if p == where("cam_events.db") and "shot" in [r[1] for r in db.execute("PRAGMA table_info(episodes)")]:
                base = where("event_shots")
                for shot, in db.execute("SELECT DISTINCT shot FROM episodes WHERE shot <> ''"):
                    if checked(base, shot).is_file():
                        found += 1
                    else:
                        missing += 1
    return rows, found, missing


def snapshot(root, dest):
    modern = (root / MARKER).is_file()
    if (root / PENDING).exists():
        raise ValueError("Сначала завершите начатый перенос или восстановление.")
    cfg = root / (MOVED["plate_config.json"] if modern else "plate_config.json")
    if cfg.is_file():
        section = json.loads(cfg.read_text("utf-8-sig"))
        key_path = cfg.name
        for field in ("cv", "boil_zip", "dir"):
            if not isinstance(section, dict):
                raise ValueError(f"{key_path}: ожидается объект JSON")
            section = section.get(field)
            key_path += "." + field
            if section is None:
                break
        archive = section
        if archive is not None and not isinstance(archive, str):
            raise ValueError(f"{key_path}: ожидается строка пути")
        if archive and Path(archive).resolve() != (root / "boil_archive").resolve():
            print("Отдельно сохраните настроенную папку архивов варок:", archive)
    if not modern:
        check_legacy_motion(root)
    dest = dest.resolve()
    # A backup inside the installation may only live under backups/snapshots.
    if dest == root or (root in dest.parents and root / "backups" / "snapshots" not in dest.parents):
        raise ValueError("Выберите отдельный каталог для копии.")
    temp = dest.with_name(dest.name + ".partial")
    if dest.exists():
        raise FileExistsError(dest)
    files = inventory(root, modern)
    if not any(x is not None for x in files.values()):
        raise ValueError("Нет данных для копирования")
    try:
        temp.mkdir(parents=True)
    except FileExistsError as exc:
        raise FileExistsError(f"Уже существует незавершённая копия {temp}. Повторите попытку позднее или выберите другую папку.") from exc
    for rel, checksum in files.items():
        p = temp / "files" / rel
        if checksum is None:
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / rel, p)
    atom(temp / META, {"format": 1, "modern": modern, "files": files})
    verify(temp)
    temp.rename(dest)
    return dest


def verify(folder):
    safe(folder)
    meta = json.loads(checked(folder, META).read_text("utf-8"))
    if meta["format"] != 1 or type(meta["modern"]) != bool:
        raise ValueError("Неизвестный формат копии")
    content = checked(folder, "files")
    files = inventory(content, meta["modern"])
    if not files or files != meta["files"]:
        raise ValueError("Комплект файлов или контрольные суммы копии не совпадают")
    return meta, inspect(content, meta["modern"], files)


def renamed(rel):
    for old, new in MOVED.items():
        if rel == old or rel.startswith(old + "/") or rel in [old + s for s in ("-wal", "-shm", "-journal")]:
            return new + rel[len(old):]
    return rel


def resume(root):
    journal = root / PENDING
    job = json.loads(journal.read_text("utf-8"))
    if job["modern"]:
        check_components(root)
    for src, dst in job["moves"]:
        a, b = checked(root, src), checked(root, dst)
        if a.exists():
            if b.exists():
                raise FileExistsError(f"Конфликт: {b}")
            b.parent.mkdir(parents=True, exist_ok=True)
            a.rename(b)
        elif not b.exists():
            raise FileNotFoundError(f"Нет источника и назначения: {src}")
        # Persist remaining moves before a later step can reuse the old path.
        job["moves"] = job["moves"][1:]
        atom(journal, job)
    modern = job["modern"]
    actual = inventory(root, modern, job["extras"])
    if actual != job["files"]:
        raise ValueError("После переноса не совпали состав или контрольные суммы.")
    result = inspect(root, modern, actual)
    if json.loads(json.dumps(result)) != job["result"]:
        raise ValueError("Изменились таблицы или ссылки на фотографии.")
    if modern:
        initialize(root)
    else:
        (root / MARKER).unlink(missing_ok=True)
    journal.unlink()
    return result


def check_components(root):
    for component in ("motion_service", "voice_service"):
        server = root / component / "server.py"
        if server.is_file() and "MV_DATA_LAYOUT_VERSION = 2" not in server.read_text("utf-8-sig"):
            raise ValueError(f"Сначала обновите {component} без запуска.")


def check_legacy_motion(root):
    expected = root / "motion_service/data"
    override = os.environ.get("MOTION_DATA")
    if override and not Path(override).is_absolute():
        raise ValueError("Для обслуживания укажите абсолютный MOTION_DATA с учётом рабочего каталога службы.")
    configured = Path(override) if override else expected
    if configured.resolve() != expected.resolve():
        raise ValueError(f"Данные Motion вынесены через MOTION_DATA в {configured}. Сохраните их отдельно.")


def migrate(root):
    if (root / PENDING).exists():
        return resume(root)
    check_components(root)
    modern = (root / MARKER).is_file()
    if not modern:
        check_legacy_motion(root)
    files = inventory(root, modern, False)
    result = inspect(root, modern, files)
    if modern:
        return result
    for name in paths(True, False):
        if checked(root, name).exists():
            raise ValueError(f"Уже существует назначение: {name}")
    moves = [(name, renamed(name)) for name in paths(False, False) if (root / name).exists()]
    atom(root / PENDING, {"moves": moves, "modern": True, "extras": False,
                          "files": {renamed(k): v for k, v in files.items()},
                          "result": [{renamed(k): v for k, v in result[0].items()}, *result[1:]]})
    return resume(root)


def restore(root, folder):
    meta, result = verify(folder)
    if meta["modern"]:
        check_components(root)
    else:
        check_legacy_motion(root)
    bucket = ".maxvision-restore-" + uuid.uuid4().hex
    stage = root / bucket / "new"
    stage.mkdir(parents=True)
    # Copy only the allowlisted, verified inventory.
    for rel, checksum in meta["files"].items():
        target = checked(stage, rel)
        if checksum is None:
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(checked(folder / "files", rel), target)
    if inventory(stage, meta["modern"]) != meta["files"]:
        raise ValueError("Ошибка проверки копии перед восстановлением")
    moves = []
    for name in dict.fromkeys(paths(True, root=root) + paths(False, root=root)):
        if checked(root, name).exists():
            moves.append((name, bucket + "/previous/" + name))
    for name in paths(meta["modern"], root=stage):
        if (stage / name).exists():
            moves.append((bucket + "/new/" + name, name))
    if (root / PENDING).exists():
        shutil.copy2(root / PENDING, root / bucket / "interrupted-transfer.json")
    atom(root / PENDING, {"moves": moves, "modern": meta["modern"], "extras": True,
                          "files": meta["files"], "result": result})
    restored = resume(root)
    print("Состояние до восстановления сохранено в", root / bucket / "previous")
    return restored


def stopped(root):
    # Old versions and standalone service venvs do not hold our installation lock.
    env = dict(os.environ, MV_OFFLINE_ROOT=str(root) + os.sep, MV_OFFLINE_PID=str(os.getpid()))
    command = """
$ErrorActionPreference='Stop'
Get-CimInstance Win32_Process | Where-Object {
  $_.ProcessId -ne [int]$env:MV_OFFLINE_PID -and
  ($_.Name -in 'MaxVision.exe','web_MVS.exe','python.exe','pythonw.exe') -and
  (($_.ExecutablePath -and $_.ExecutablePath.StartsWith($env:MV_OFFLINE_ROOT,[StringComparison]::OrdinalIgnoreCase)) -or
   ($_.CommandLine -and $_.CommandLine.IndexOf($env:MV_OFFLINE_ROOT,[StringComparison]::OrdinalIgnoreCase) -ge 0))
} | ForEach-Object { $_.ProcessId }
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], env=env,
                            capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Windows не удалось проверить запущенные сервисы. Проверьте доступ к WMI и права на просмотр процессов.")
    if result.stdout.strip():
        raise RuntimeError("Закройте приложение и сервисы этой установки перед обслуживанием.")


def menu(root):
    try:
        with installation_lock(root, True):
            if (root / PENDING).exists():
                print("Перенос или восстановление прерваны. Для продолжения выберите 3.")
            else:
                print("Пути данных:", "новые" if (root / MARKER).is_file() else "прежние")
            print("1. Создать резервную копию\n2. Восстановить из копии\n3. Перенести данные или завершить прерванную операцию")
            choice = input("Выберите действие: ").strip()
            if choice == "1":
                target = input("Папка для резервных копий (Enter — backups/snapshots): ").strip().strip('"')
                dest = (Path(target) if target else root / "backups/snapshots") / datetime.now().strftime("MaxVision-%Y%m%d-%H%M%S")
                stopped(root)
                print("Копия создана и проверена:", snapshot(root, dest))
                return 0
            if choice == "2":
                folder = Path(input("Папка копии с snapshot.json: ").strip().strip('"')).resolve()
                if input("Заменить текущие данные данными копии? Введите ДА: ").strip().upper() != "ДА":
                    return 1
                stopped(root)
                result = restore(root, folder)
            elif choice == "3":
                stopped(root)
                result = migrate(root)
            else:
                return 1
            print(f"Проверено баз: {len(result[0])}. Доступных ссылок на фото: {result[1]}. Ранее отсутствовали: {result[2]}.")
            print("Готово. Можно запускать MaxVision. Пути данных:",
                  "новые" if (root / MARKER).is_file() else "прежние")
            return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, subprocess.SubprocessError) as e:
        print("Операция не завершена:", e, file=sys.stderr)
        return 1

if __name__ == "__main__":
    base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    sys.exit(menu(base))
