"""Offline maintenance of a stopped MaxVision installation (standard library only)."""
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import time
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
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".writing")
    with tmp.open("x", encoding="utf-8") as f:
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


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes // 60:02}:{minutes % 60:02}:{seconds:02}"


def volume(size):
    if size >= 1024 ** 3:
        return f"{size / 1024**3:.2f} ГБ"
    return f"{size / 1024**2:.2f} МБ"


class Progress:
    """Report actual work, including long reads within one file."""
    def __init__(self, title, count=0, size=0):
        self.count, self.size = count, size
        self.done = self.bytes = 0
        self.start = self.last = time.monotonic()
        print(title, flush=True)

    def update(self, amount=0, *, complete=False, final=False):
        self.bytes += amount
        self.done += int(complete)
        now = time.monotonic()
        if not final and now - self.last < (1 if sys.stdout.isatty() else 5):
            return
        self.last = now
        elapsed = now - self.start
        if not self.count:
            print(f"  Найдено файлов {self.done} | {volume(self.bytes)} | {duration(elapsed)}", flush=True)
            return
        fraction = self.bytes / self.size if self.size else self.done / self.count
        percent = 100 if final else min(99, int(100 * fraction))
        bar = ("#" * (percent // 5)).ljust(20, "-")
        line = f"  [{bar}] {percent:3}% | файлов {self.done}/{self.count}"
        line += f" | {volume(self.bytes)} / {volume(self.size)}"
        speed = self.bytes / elapsed if elapsed else 0
        timing = f"  Прошло {duration(elapsed)}"
        if speed and elapsed >= 1:
            timing += f" | {speed / 1024**2:.2f} МБ/с"
            if not final and self.size > self.bytes:
                timing += f" | осталось ~{duration((self.size - self.bytes) / speed)}"
        print(line + "\n" + timing, flush=True)


def digest(p, progress):
    with p.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
            progress.update(len(block))
        progress.update(complete=True)
        return h.hexdigest()


def walk(p):
    safe(p)
    yield p
    if p.is_dir():
        for child in sorted(p.iterdir()):
            yield from walk(child)


class InvalidJSON(ValueError):
    """Report location, never the contents of a settings file."""


def parse_json(path, rel):
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except json.JSONDecodeError as exc:
        hint = " (ожидается имя поля в двойных кавычках)" if exc.msg.startswith("Expecting property name") else ""
        raise InvalidJSON(f"Некорректный JSON: {rel}, строка {exc.lineno}, столбец {exc.colno}{hint}") from exc
    except UnicodeDecodeError as exc:
        raise InvalidJSON(f"Некорректный UTF-8: {rel}, байт {exc.start}") from exc


def check_json(root, rel, report=None):
    if not rel.lower().endswith(".json") or "backup" in rel.lower() or "corrupt" in rel.lower():
        return False
    # Only known archive basenames directly under Motion's old/ directory.
    # This changes JSON validation only: inventory, copying and SHA-256 stay mandatory.
    archived = re.fullmatch(
        r"(?:motion_service/data|data/motion)/old/motion_config(?:--|_[0-9]{8}_[0-9]{6})?\.json",
        rel, re.IGNORECASE | re.ASCII,
    )
    try:
        value = parse_json(root / rel, rel)
        configs = ("motion_config.json", "plate_config.json", "monitor.json", "save_settings.json")
        if (archived or Path(rel).name in configs) and not isinstance(value, dict):
            raise InvalidJSON(f"Неверный формат настроек: {rel}")
    except InvalidJSON as exc:
        if archived:
            kind = "Архивная конфигурация Motion сохранена"
        elif re.fullmatch(r"(?:motion_service/data|data/motion)/shots/[0-9]{8}/[0-9]{6}/log\.json", rel):
            kind = "Журнал снимка сохранён"
        else:
            raise
        warning = f"[ВНИМАНИЕ] {exc}. {kind} без изменений."
        print(warning, flush=True)
        if report is not None and warning not in report.lines:
            report.lines.append(warning)
            report.warning = True
        return False
    return True



def inventory(root, modern, extras=True, *, omit=(), preflight=False, report=None):
    files = {}
    scan = Progress("Анализ файлов и объёма данных...")
    for key in ("cam_events.db", "sysmon.db", "mvs.db"):
        db = checked(root, MOVED[key] if modern else key)
        if any(db.parent.glob(db.name + "*.download")):
            raise ValueError(f"Неполная загрузка SQLite: {db.name}")
    for name in paths(modern, extras, root):
        if name in omit:
            continue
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
                files[rel] = None if item.is_dir() else item.stat().st_size
                if files[rel] is not None:
                    scan.update(files[rel], complete=True)
    scan.update(final=True)
    if preflight:
        print("Проверяю JSON до расчёта SHA-256...", flush=True)
        for rel, size in files.items():
            if size is not None:
                check_json(root, rel, report)
    if scan.done:
        progress = Progress("Расчёт SHA-256...", scan.done, scan.bytes)
        for rel, size in files.items():
            if size is not None:
                files[rel] = digest(checked(root, rel), progress)
        progress.update(final=True)
    return files


def copy_files(source, dest, files):
    scan = Progress("Подготовка копирования...")
    for rel, checksum in files.items():
        if checksum is not None:
            scan.update(checked(source, rel).stat().st_size, complete=True)
    progress = Progress("Копирование файлов...", scan.done, scan.bytes)
    for rel, checksum in files.items():
        target = checked(dest, rel)
        if checksum is None:
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        src = checked(source, rel)
        with src.open("rb") as reader, target.open("xb") as writer:
            for block in iter(lambda: reader.read(1024 * 1024), b""):
                writer.write(block)
                progress.update(len(block))
            writer.flush()
            os.fsync(writer.fileno())
        shutil.copystat(src, target)
        progress.update(complete=True)
    progress.update(final=True)


class TransferReport:
    """Keep only check results. Paths and exception messages can contain credentials."""
    def __init__(self):
        self.started = datetime.now().astimezone()
        self.operation = "Перенос данных"
        self.stage = "Проверка остановки приложения и сервисов"
        self.lines = []
        self.missing = 0
        self.warning = False

    def step(self, stage):
        self.lines.append("[OK] " + self.stage)
        self.stage = stage

    def save(self, root, error=None):
        try:
            pc = os.environ.get("COMPUTERNAME") or socket.gethostname()
            pc = "".join(c if c.isalnum() or c in ".-_" else "_" for c in pc)[:63]
            end = datetime.now().astimezone()
            status = "НЕ ЗАВЕРШЕНО" if error else "ЗАВЕРШЕНО"
            if (self.missing or self.warning) and not error:
                status += " С ПРЕДУПРЕЖДЕНИЕМ"
            lines = [
                "MaxVision  |  DataMaintenance",
                f"Компьютер    {pc}",
                f"Начало       {self.started:%d.%m.%Y %H:%M:%S %z}",
                f"Окончание    {end:%d.%m.%Y %H:%M:%S %z}",
                f"Операция     {self.operation}",
                f"Результат    {status}", "",
                *self.lines,
            ]
            if error:
                lines.append(f"[ОШИБКА] {self.stage} ({type(error).__name__})")
                if isinstance(error, InvalidJSON):
                    lines.append(str(error))
                elif isinstance(error, json.JSONDecodeError):
                    lines.append(f"Некорректный JSON, строка {error.lineno}, столбец {error.colno}.")
                elif isinstance(error, (ValueError, OSError, RuntimeError)):
                    # Keep known diagnostics, omit the path or setting after the colon.
                    reason = str(error).partition(":")[0]
                    if reason in ("Повреждена база", "Пустая база", "Неверный формат настроек",
                                  "Неполная загрузка SQLite", "Неполная загрузка", "Уже существует назначение",
                                  "База требует завершения отката SQLite", "Файл журнала без базы",
                                  "Конфликт", "Нет источника и назначения",
                                  "Комплект файлов или контрольные суммы копии не совпадают",
                                  "После переноса не совпали состав или контрольные суммы.",
                                  "Изменились таблицы или ссылки на фотографии.",
                                  "Закройте приложение и сервисы этой установки перед обслуживанием."):
                        lines.append(reason)
                    elif reason.startswith("Windows не удалось проверить запущенные сервисы"):
                        lines.append("Windows не удалось проверить процессы через WMI.")
                    elif reason.startswith("Данные Motion вынесены через MOTION_DATA"):
                        lines.append("Задан внешний каталог MOTION_DATA.")
                    elif reason.startswith("Сначала обновите "):
                        lines.append("Требуется обновить Motion или Voice.")
                if isinstance(error, OSError) and getattr(error, "winerror", None):
                    lines.append(f"Код Windows {error.winerror}")
                lines.append("Остальные проверки не завершены.")
                if (root / PENDING).exists():
                    lines.append("Перенос прерван. Повторите пункт 3 до запуска MaxVision.")
            else:
                lines.append("[OK] " + self.stage)
                lines.append("Пути данных    " + ("новые" if (root / MARKER).is_file() else "прежние"))
            folder = checked(root, "reports")
            folder.mkdir(exist_ok=True)
            path = folder / f"DataMaintenance_{pc}_{end:%Y%m%d_%H%M%S_%f}.txt"
            # Do not expose a truncated success report if the drive fills up.
            with path.with_suffix(".partial").open("x", encoding="utf-8-sig") as out:
                out.write("\n".join(lines) + "\n")
            path.with_suffix(".partial").rename(path)
            print("Отчёт сохранён:", path)
        except (OSError, ValueError) as exc:
            print("Не удалось сохранить отчёт:", exc, file=sys.stderr)


def inspect(root, modern, files, report=None):
    print("Проверка JSON, баз SQLite и ссылок на фотографии...", flush=True)
    def where(key):
        return root / (MOVED[key] if modern else key)
    rows = {}
    missing = found = 0
    json_count = 0
    shots_checked = False
    started = last = time.monotonic()

    def show_checks():
        nonlocal last
        now = time.monotonic()
        if now - last >= 3:
            print(f"  Проверка {duration(now - started)} | баз {len(rows)} | JSON {json_count} | ссылок на фото {found + missing}", flush=True)
            last = now
        return 0

    for rel, checksum in files.items():
        show_checks()
        if checksum is None:
            continue
        p = root / rel
        if check_json(root, rel, report):
            json_count += 1
        if p.suffix.lower() != ".db":
            continue
        print("Проверяю SQLite:", rel, flush=True)
        if report:
            name = p.name if p.name in MOVED or p.name in ("motion.db", "voice.db") else f"база №{len(rows) + 1}"
            report.stage = f"Целостность SQLite и подсчёт строк, {name}"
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
            db.set_progress_handler(show_checks, 100000)
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError(f"Повреждена база: {rel}")
            tables = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            counts = {}
            for table in tables:
                escaped = table.replace('"', '""')
                counts[table] = db.execute(f'SELECT count(*) FROM "{escaped}"').fetchone()[0]
            rows[rel] = counts
            if report:
                report.lines.append(f"[OK] SQLite  {name}  |  таблиц {len(counts)}  |  строк {sum(counts.values())}")
            if p == where("cam_events.db") and "shot" in [r[1] for r in db.execute("PRAGMA table_info(episodes)")]:
                shots_checked = True
                if report:
                    report.stage = "Проверка ссылок на фото событий"
                base = where("event_shots")
                for shot, in db.execute("SELECT DISTINCT shot FROM episodes WHERE shot <> ''"):
                    show_checks()
                    if checked(base, shot).is_file():
                        found += 1
                    else:
                        missing += 1
    if report:
        report.lines.append(f"Проверено баз SQLite — {len(rows)}, файлов JSON — {json_count}")
        if shots_checked:
            report.missing = missing
            report.lines.append(f"Ссылки на фото    доступны {found}  |  отсутствуют {missing}")
        else:
            report.lines.append("Ссылки на фото не проверялись (нет episodes.shot).")
    return rows, found, missing


def snapshot(root, dest, *, skip=(), protected=False, report=None):
    from maintenance_ops import excluded, size, space
    modern = (root / MARKER).is_file()
    if (root / PENDING).exists():
        raise ValueError("Сначала завершите начатый перенос или восстановление.")
    cfg = root / (MOVED["plate_config.json"] if modern else "plate_config.json")
    if cfg.is_file():
        rel = cfg.relative_to(root).as_posix()
        settings = parse_json(cfg, rel)
        try:
            archive = ((settings.get("cv") or {}).get("boil_zip") or {}).get("dir")
        except AttributeError as exc:
            raise InvalidJSON(f"Неверный формат настроек: {rel}") from exc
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
    temp.mkdir(parents=True)
    print("Создана временная папка:", temp, flush=True)
    print("[1/3] Подготовка резервной копии", flush=True)
    files = inventory(root, modern, omit=excluded(skip, modern), preflight=True, report=report)
    space(temp, size(root, files))
    if not any(x is not None for x in files.values()):
        raise ValueError("Нет данных для копирования")
    print("[2/3] Запись резервной копии", flush=True)
    copy_files(root, temp / "files", files)
    atom(temp / META, {"format": 2 if skip else 1, "modern": modern, "files": files, "skip": sorted(skip), "protected": protected})
    print("[3/3] Проверка резервной копии", flush=True)
    verify(temp)
    temp.rename(dest)
    return dest


def verify(folder, report=None):
    safe(folder)
    meta = parse_json(checked(folder, META), META)
    if meta["format"] != (2 if meta.get("skip") else 1) or type(meta["modern"]) != bool:
        raise ValueError("Неизвестный формат копии")
    content = checked(folder, "files")
    safe(content)
    from maintenance_ops import excluded
    omitted = excluded(meta.get("skip", []), meta["modern"])
    files = inventory(content, meta["modern"])
    if any(n in files for n in omitted):
        raise ValueError("Ошибка состава выборочной копии")
    if not files or files != meta["files"]:
        raise ValueError("Комплект файлов или контрольные суммы копии не совпадают")
    return meta, inspect(content, meta["modern"], files, report)


def renamed(rel):
    for old, new in MOVED.items():
        if rel == old or rel.startswith(old + "/") or rel in [old + s for s in ("-wal", "-shm", "-journal")]:
            return new + rel[len(old):]
    return rel


def resume(root, report=None):
    journal = root / PENDING
    job = parse_json(journal, PENDING)
    if report:
        if job["extras"]:
            report.operation = "Продолжение восстановления из копии"
        report.step("Совместимость сервисов и перенос по журналу")
    if job["modern"]:
        check_components(root)
    total = len(job["moves"])
    for index, (src, dst) in enumerate(job["moves"], 1):
        print(f"Перенос {index}/{total} — {src}", flush=True)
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
    if report:
        report.step("Состав файлов и контрольные суммы SHA-256 по журналу")
    print("Проверка после переноса...", flush=True)
    actual = inventory(root, modern, job["extras"])
    if actual != job["files"]:
        raise ValueError("После переноса не совпали состав или контрольные суммы.")
    if report:
        report.step("Проверка данных после переноса")
        report.lines.append("\nПосле переноса")
        report.lines.append(f"Файлов сверено — {sum(v is not None for v in actual.values())}")
    result = inspect(root, modern, actual, report)
    if report:
        report.stage = "Сравнение таблиц, числа строк и счётчиков ссылок на фото"
    if json.loads(json.dumps(result)) != job["result"]:
        raise ValueError("Изменились таблицы или ссылки на фотографии.")
    if report:
        report.step("Завершение операции и закрытие журнала")
        if result[2]:
            report.lines.append(f"До операции уже не хватало фотографий — {result[2]}.")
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
    configured = root / "motion_service" / (os.environ.get("MOTION_DATA") or "data")
    if configured.resolve() != expected.resolve():
        raise ValueError(f"Данные Motion вынесены через MOTION_DATA в {configured}. Сохраните их отдельно.")


def migrate(root, report=None):
    if (root / PENDING).exists():
        if report:
            report.operation = "Продолжение переноса"
            report.step("Чтение журнала прерванной операции")
        return resume(root, report)
    if report:
        report.step("Совместимость сервисов и пути данных")
    check_components(root)
    modern = (root / MARKER).is_file()
    if report and modern:
        report.operation = "Повторная проверка новых путей без переноса"
    if not modern:
        check_legacy_motion(root)
    if report:
        report.step("Состав файлов и расчёт SHA-256")
    print("Проверка новых путей..." if modern else "Проверка перед переносом...", flush=True)
    files = inventory(root, modern, False)
    if report:
        report.step("Проверка данных" if modern else "Проверка данных до переноса")
        report.lines.append("\nТекущие данные" if modern else "\nДо переноса")
        report.lines.append(f"Файлов учтено — {sum(v is not None for v in files.values())}")
    result = inspect(root, modern, files, report)
    if report:
        report.stage = "Проверка данных" if modern else "Проверка назначений и создание журнала"
    if modern:
        return result
    for name in paths(True, False):
        if checked(root, name).exists():
            raise ValueError(f"Уже существует назначение: {name}")
    moves = [(name, renamed(name)) for name in paths(False, False) if (root / name).exists()]
    atom(root / PENDING, {"moves": moves, "modern": True, "extras": False,
                          "files": {renamed(k): v for k, v in files.items()},
                          "result": [{renamed(k): v for k, v in result[0].items()}, *result[1:]]})
    return resume(root, report)


def restore(root, folder):
    print("Проверка выбранной резервной копии...", flush=True)
    meta, result = verify(folder)
    if meta.get("skip"):
        raise ValueError("Используйте выборочное восстановление в меню DataMaintenance")
    if meta["modern"]:
        check_components(root)
    else:
        check_legacy_motion(root)
    bucket = ".maxvision-restore-" + uuid.uuid4().hex
    stage = root / bucket / "new"
    stage.mkdir(parents=True)
    # Copy only the allowlisted, verified inventory.
    copy_files(folder / "files", stage, meta["files"])
    print("Проверка подготовленных данных перед восстановлением...", flush=True)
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


def _powershell(command, **env):
    # Use the system executable even when an installation contains its own tools.
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command",
                             "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);\n" + command],
                            env={**os.environ, **env}, capture_output=True, timeout=35)
    if result.returncode:
        raise RuntimeError("Не удалось проверить или остановить процессы. Проверьте права администратора и доступ к WMI.")
    return result.stdout.decode("utf-8-sig").strip()


def _owned(root, rows):
    """Match the actual launchers from services.py, never arbitrary command-line substrings."""
    apps = {root / "MaxVision.exe", root / "web_MVS.exe"}
    services = {root / (name + "_service") / ".venv" / "Scripts" / exe: name
                for name in ("motion", "voice", "video", "level", "cv")
                for exe in ("python.exe", "pythonw.exe")}
    found = []
    launchers = {}
    for row in rows:
        path = Path(row["path"])
        if path in apps:
            found.append((row, "MaxVision"))
        elif path in services and row["server"]:
            launchers[row["pid"]] = (row, services[path])
    # Windows venv starts a second python.exe from the base installation.
    for row in rows:
        parent = launchers.get(row["parent"])
        if parent and row["server"] and row["born"] >= parent[0]["born"]:
            found.append((row, parent[1]))
    return found + list(launchers.values())


def active_processes(root):
    data = _powershell(r"""
$rows = @(Get-CimInstance Win32_Process -Filter "Name='MaxVision.exe' OR Name='web_MVS.exe' OR Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.ExecutablePath } | ForEach-Object {
        [pscustomobject]@{
            pid=$_.ProcessId; parent=$_.ParentProcessId; path=$_.ExecutablePath
            born=$_.CreationDate.ToFileTimeUtc()
            server=($_.CommandLine -match '^\s*(?:"[^"]+"|\S+)\s+"?(?:\.\\)?server\.py"?(\s|$)')
        }
    })
ConvertTo-Json -InputObject $rows -Compress
""")
    return _owned(root, json.loads(data))


def close_processes(processes):
    # Keep a process handle open while checking creation time and image, to avoid PID reuse.
    _powershell(r"""
foreach ($row in (ConvertFrom-Json -InputObject $env:MV_CONFIRMED)) {
    $p = Get-Process -Id $row.pid -ErrorAction SilentlyContinue
    if (!$p) { continue }
    try {
        $null = $p.Handle
        if ($p.Path -ine $row.path -or [math]::Abs($p.StartTime.ToFileTimeUtc() - [long]$row.born) -ge 10) { continue }
        if (!$p.CloseMainWindow() -or !$p.WaitForExit(3000)) { $p.Kill() }
        if (!$p.WaitForExit(10000)) { throw 'Timeout' }
    } catch {
        if (!$p.HasExited) { throw }
    } finally { $p.Dispose() }
}
# A venv launcher may already have exited with its child.
exit 0
""", MV_CONFIRMED=json.dumps([row for row, _ in processes]))


def describe(processes):
    for row, label in processes:
        print(f"  {label}  PID {row['pid']}  {row['path']}", flush=True)


def prepare(root):
    print("Проверяю процессы MaxVision в папке", root, flush=True)
    processes = active_processes(root)
    if not processes:
        return True
    print("Для обслуживания нужно закрыть процессы этой установки.")
    describe(processes)
    print("Запись с камер и обработка данных прервутся.")
    if input("Закрыть эти процессы и продолжить? [Да / Нет, Enter — нет] ").strip().casefold() not in ("да", "д", "yes", "y"):
        print("Отменено. Процессы не закрывались.")
        return False
    print("Останавливаю приложение и сервисы...", flush=True)
    close_processes(processes)
    stopped(root)
    print("Процессы остановлены.", flush=True)
    return True


def stopped(root):
    print("Проверяю, что MaxVision и сервисы остановлены...", flush=True)
    processes = active_processes(root)
    if processes:
        describe(processes)
        raise RuntimeError("Остались или запустились новые процессы. Повторите запуск DataMaintenance.")


def menu(root):
    if (root / ".maxvision-update-rollback/pending.json").exists():
        print("Обновление прервано. Запустите update.bat для возврата программы.")
        return 1
    import maintenance_menu as ui
    try:
        health = ui.service_status(root) if not (root/PENDING).exists() else []
        if not prepare(root):
            return 1
        pending = ui.header(root)
        choice = ui.ask("Выберите действие")
        if choice in ("0", ""):
            return 0
        if choice == "8":
            ui.logs(root)
            return 0
        if choice not in (("3","4") if pending else tuple("1234567")):
            return 1
        if pending and choice == "4" and not ui.yes("Вернуться к состоянию до прерванной операции?"):
            return 1
        with installation_lock(root, True):
            if (root / PENDING).exists() != pending:
                raise RuntimeError("Состояние изменилось. Повторите запуск.")
            report = TransferReport()
            report.health = health
            try:
                stopped(root)
                result = ui.dispatch(root, choice, report)
                if result is None and choice in ("2","3","4"):
                    report.operation += " (без переключения)"
            except (Exception, KeyboardInterrupt) as exc:
                report.save(root, exc)
                raise
            report.save(root)
            if result is not None:
                print(f"Проверено баз: {len(result[0])}. Доступных ссылок на фото: {result[1]}. Ранее отсутствовали: {result[2]}.")
                print("Готово. Можно запускать MaxVision. Пути данных:",
                      "новые" if (root / MARKER).is_file() else "прежние")
            return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, subprocess.SubprocessError) as e:
        print("Операция не завершена:", e, file=sys.stderr)
        return 1



if __name__ == "__main__":
    sys.modules["data_maintenance"] = sys.modules[__name__]
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):
            stream.reconfigure(errors="replace")
    base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    if sys.argv[1:] == ["--archive-configs"]:
        import config_vault
        if (base/PENDING).exists():
            sys.exit("Обслуживание не завершено. Обновление отложено.")
        config_vault.archive(base)
        sys.exit(0)
    import console_guard
    console_guard.disable_quick_edit()
    sys.exit(menu(base))
