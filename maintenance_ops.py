"""Offline, recoverable operations for DataMaintenance. Requires the installation lock."""
import hashlib
import json
import os
import sqlite3
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import config_vault as vault
import data_maintenance as dm
from data_layout import MARKER, MOVED, PENDING, location

GROUPS = {"Снимки событий": ("event_shots", "day_shots"),
          "Пробы CV": ("cv_results",), "Видеозаписи": ("Videos", "video_service/video"),
          "Датасеты": ("dataset",), "Архив варок": ("boil_archive",)}
OPTIONAL = {key for group in GROUPS.values() for key in group}
CONFIG = ("plate_config.json", "plate_config.last_good.json")
HISTORY = ("config_backups", "data/config_backups")
PREFIX = ".maxvision-switch-"


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def store(root):
    value = vault.settings(root).get("snapshots")
    return vault.external(root, Path(value)) if value else dm.checked(root, "backups/snapshots")


def modern(root):
    return (root / MARKER).is_file()


def key_for(key, mode):
    return MOVED.get(key, key) if mode else key


def excluded(keys, mode):
    if not set(keys) <= OPTIONAL:
        raise ValueError("Недопустимый состав копии")
    return {key_for(k, mode) for k in keys}


def save(root, skip=(), protected=False, dest=None, report=None):
    if (root / PENDING).exists():
        raise ValueError("Сначала завершите начатую операцию.")
    vault.archive(root)
    target = dest or store(root) / (("Safety-" if protected else "MaxVision-") + stamp())
    print("Копия:", target)
    dm.snapshot(root, target, skip=skip, protected=protected, report=report)
    return target


def size(root, files):
    return sum(dm.checked(root, rel).stat().st_size for rel, h in files.items() if h is not None)


def space(folder, needed):
    while not folder.exists():
        folder = folder.parent
    free = shutil.disk_usage(folder).free
    print(f"Требуется {dm.volume(needed)}, свободно {dm.volume(free)} на {folder.anchor}")
    if free < needed + 1024**2:
        raise OSError("Недостаточно места для безопасной операции")


def family(files, name):
    return {k: v for k, v in files.items() if k == name or k.startswith(name + "/")}


def translate(files, source, target):
    if source == target:
        return files.copy()
    mapping = MOVED if target else {v: k for k, v in MOVED.items()}
    result = {}
    for rel, h in files.items():
        name = rel
        for a, b in mapping.items():
            if rel == a or rel.startswith(a + "/") or rel in (a+"-wal", a+"-journal"):
                name = b + rel[len(a):]
                break
        if name in result:
            raise ValueError("Совпали назначения файлов")
        result[name] = h
    return result


def discard_copy(root, folder):
    """Delete only the verified selected snapshot, never arbitrary contents of its parent."""
    base = store(root).resolve()
    dm.safe(folder)
    if folder.resolve().parent != base or not folder.name.startswith(("MaxVision-", "Safety-")) or (root / PENDING).exists():
        raise ValueError("Удаление запрещено")
    meta, _ = dm.verify(folder)
    # Only retire a safety copy if a newer full safety copy was verified.
    candidates = sorted((p for p in base.iterdir() if p != folder and p.is_dir()
                         and p.name.startswith(("MaxVision-", "Safety-")) and not p.name.endswith(".partial")),
                        key=lambda p:p.stat().st_mtime,reverse=True)
    for other in candidates:
        if meta.get("protected") and (not other.name.startswith("Safety-") or other.stat().st_mtime <= folder.stat().st_mtime):
            continue
        try:
            if not dm.verify(other)[0].get("skip"):
                break
        except (ValueError, KeyError, OSError, sqlite3.Error):
            continue
    else:
        raise ValueError("Нельзя удалить последнюю полную или защищённую копию.")
    allowed = {"files", dm.META} | {"files/"+key for key in meta["files"]}
    for item in dm.walk(folder):
        if item == folder:
            continue
        rel = item.relative_to(folder).as_posix()
        if rel not in allowed and not (item.is_dir() and any(k.startswith(rel+"/") for k in allowed)):
            raise ValueError("В папке есть посторонние файлы")
    for item in reversed(list(dm.walk(folder))):
        if item.is_dir():
            item.rmdir()
        else:
            item.unlink()


def collect(root, mode, extras, config_only=False, skip=()):
    if not config_only:
        if skip:
            return dm.inventory(root, mode, extras, omit=excluded(skip, mode))
        return dm.inventory(root, mode, extras)
    result = {}
    for key in CONFIG:
        rel = key_for(key, mode)
        p = dm.checked(root, rel)
        if p.exists():
            result[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result


def perform(root, job, report, undo=False):
    """Persist direction and cursor before each rename. Replay handles either side of a crash."""
    journal = root / PENDING
    bucket = dm.checked(root, job["bucket"])
    if not bucket.name.startswith(PREFIX) or bucket.parent != root:
        raise ValueError("Некорректный каталог операции")
    data = dm.checked(bucket, "plan.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != job["sha256"]:
        raise ValueError("Повреждён план переключения. Исходные данные не изменяйте.")
    plan = json.loads(data)
    moves = plan["moves"]
    if undo and not job["undo"]:
        # cursor points at the first unconfirmed move. It may have finished already.
        i = job["cursor"]
        if i < len(moves):
            a, b = (dm.checked(root, k) for k in moves[i])
            if not a.exists() and b.exists():
                i += 1
        job.update(undo=True, cursor=i)
        dm.atom(journal, job)
    reverse = job["undo"]
    target = plan["before" if reverse else "after"]
    report.operation = "Отмена операции" if reverse else plan["title"]
    report.stage = "Возврат исходных данных" if reverse else "Переключение данных"
    while job["cursor"] != (0 if reverse else len(moves)):
        i = job["cursor"] - int(reverse)
        src, dst = moves[i][::-1] if reverse else moves[i]
        a, b = dm.checked(root, src), dm.checked(root, dst)
        print(f"Перенос {i+1}/{len(moves)} — {src}", flush=True)
        report.stage = f"Переключение {src} -> {dst}"
        if a.exists():
            if b.exists():
                raise FileExistsError(f"Конфликт: {dst}")
            b.parent.mkdir(parents=True, exist_ok=True)
            a.rename(b)
        elif not b.exists():
            raise FileNotFoundError(f"Нет источника и назначения: {src}")
        job["cursor"] += -1 if reverse else 1
        dm.atom(journal, job)
    report.step("Состав файлов и контрольные суммы SHA-256 по журналу")
    print("Проверка после переноса...", flush=True)
    actual = collect(root, target["modern"], plan["extras"], plan["config_only"], plan["skip"])
    if actual != target["files"]:
        raise ValueError("После переноса не совпали состав или контрольные суммы.")
    report.step("Проверка данных после переноса")
    report.lines.append("\nПосле переноса\nФайлов сверено — " + str(sum(v is not None for v in actual.values())))
    result = ({},0,0) if reverse and (plan["config_only"] or plan["damaged"]) else dm.inspect(root, target["modern"], actual, report)
    if "event_shots" in plan["skip"]:
        # Photo files were deliberately left in place. Count links against the live set.
        target["result"][1:] = result[1:]
    if json.loads(json.dumps(result)) != target["result"]:
        raise ValueError("Изменились таблицы или ссылки на фотографии.")
    if result[2]:
        report.lines.append(f"До операции уже не хватало фотографий — {result[2]}.")
    report.stage = "Завершение операции и закрытие журнала"
    if target["modern"]:
        dm.initialize(root)
    else:
        (root / MARKER).unlink(missing_ok=True)
    journal.unlink()
    print("Проверено. Страховочная копия:", plan["safety"])
    if reverse:
        remove_stage(bucket / "new", plan["after"]["files"])
    elif not plan["damaged"] and plan["safety"]:
        # Drop only duplicates that are byte-for-byte present in the protected copy.
        try:
            safety = Path(plan["safety"])
            if plan["config_only"]:
                hashes = {hashlib.sha256(p.read_bytes()).hexdigest() for p in safety.glob("plate_config_*.json")}
                covered = set(plan["before"]["files"].values()) <= hashes
            else:
                meta, _ = dm.verify(safety)
                covered = all(meta["files"].get(k, False) == v for k,v in plan["before"]["files"].items())
            if covered:
                remove_stage(bucket / "previous", plan["before"]["files"])
        except Exception as e:
            print("Сохранён дополнительный экземпляр исходных данных:", bucket, type(e).__name__)
    return result


def recover(root, report, undo=False):
    job = dm.parse_json(dm.checked(root, PENDING), PENDING)
    if job.get("schema") == 2:
        report.lines.append("Продолжение переноса или восстановления")
        return perform(root, job, report, undo)
    if undo:
        raise ValueError("Для старого журнала доступно только продолжение.")
    report.operation = "Продолжение переноса"
    if job.get("extras") and job["moves"]:
        # Prior versions could be blocked trying to rename an identical Videos directory.
        src, dst = job["moves"][0]
        if src in ("Videos", "data/media/Videos") and "/previous/" in dst:
            bucket = dst.split("/previous/")[0]
            other = [bucket+"/new/"+src, src]
            if (other in job["moves"] and not dm.checked(root,dst).exists()
                    and dm.checked(root,src).is_dir() and dm.checked(root,other[0]).is_dir()):
                new = dm.checked(root,bucket+"/new")
                wanted = family(job["files"],src)
                def contents(base):
                    path = dm.checked(base,src)
                    return {p.relative_to(base).as_posix(): None if p.is_dir() else
                            dm.digest(p,dm.Progress("Сравнение видео")) for p in dm.walk(path)}
                if wanted and contents(root) == wanted == contents(new):
                    print("Видеозаписи совпадают по SHA-256. Оставляю папку на месте.")
                    job["moves"] = [pair for pair in job["moves"][1:] if pair != other]
                    dm.atom(root/PENDING,job)
    return dm.resume(root, report)


def remove_stage(path, expected=None):
    # Only disposable directories of a known transaction. Never follow redirections.
    if path.name not in ("new","previous") or not path.parent.name.startswith(PREFIX):
        return
    try:
        if path.exists():
            dm.safe(path.parent)
            entries = list(dm.walk(path))
            if expected is not None:
                progress = dm.Progress("Сверяю временные файлы перед очисткой...",len(entries),sum(p.stat().st_size for p in entries if p.is_file()))
                for p in entries[1:]:
                    rel = p.relative_to(path).as_posix()
                    if p.is_dir() and (rel in expected or any(k.startswith(rel+"/") for k in expected)):
                        continue
                    if p.is_file() and rel in expected and dm.digest(p, progress) == expected[rel]:
                        continue
                    print("Дополнительные или изменённые данные оставлены в", path)
                    return
            # rmdir fails closed if a file appeared after verification.
            for item in reversed(entries):
                if item.is_dir():
                    item.rmdir()
                else:
                    item.unlink()
    except (OSError, ValueError):
        print("Временная папка оставлена на диске:", path)


def quarantine(root, mode, files):
    dest = store(root)/("Quarantine-"+stamp())
    space(dest, size(root, files))
    dest.mkdir(parents=True)
    dm.copy_files(root, dest/"files", files)
    if dm.inventory(dest/"files", mode) != files:
        raise ValueError("Контрольные суммы карантина не совпадают.")
    dm.atom(dest/"quarantine.json", dict(modern=mode, files=files))
    return dest


def archive_plan(root, bucket, digest, target, changed):
    """Only the current verified switch, still under the installation lock."""
    try:
        for name in (PENDING, ".maxvision-update-rollback/pending.json"):
            try:
                dm.checked(root, name).lstat()
            except FileNotFoundError:
                continue
            return
        if modern(root) != target:
            return
        folder = dm.checked(root, bucket)
        plan = folder / "plan.json"
        # Staging can leave empty parents from either layout. Never move a tree
        # containing previous, unexpected directories, links or other files.
        stage = folder / "new"
        allowed = {stage}
        for name in changed:
            allowed.update(stage / parent for parent in Path(name).parents)
        inspected = []
        for item in dm.walk(folder):
            if item == folder or item == plan:
                continue
            if item not in allowed or not item.is_dir():
                return
            inspected.append(item)
        if not plan.is_file() or plan.lstat().st_nlink != 1:
            return
        if hashlib.sha256(plan.read_bytes()).hexdigest() != digest:
            return
        archive = dm.checked(root, "reports/maintenance")
        archive.mkdir(parents=True, exist_ok=True)
        dm.safe(archive)
        dest = archive / bucket.removeprefix(PREFIX)
        # Reserve a fresh directory, even an empty existing one is a conflict.
        dest.mkdir()
        plan.rename(dest / "plan.json")
        for item in reversed(inspected):
            item.rmdir()
        folder.rmdir()
    except Exception:
        # The switch has already committed. Never enter rollback for housekeeping.
        return


def switch(root, report, *, target=None, backup=None, config=None, confirm=None):
    if (root / PENDING).exists():
        raise ValueError("Сначала завершите начатую операцию.")
    current = modern(root)
    target = current if target is None else target
    only = config is not None
    extras = backup is not None or only
    if current or target:
        dm.check_components(root)
    if not current or not target:
        dm.check_legacy_motion(root)
    report.stage = "Проверка до операции"
    vault.archive(root)
    skip = []
    if backup is not None:
        meta, _ = dm.verify(backup)
        skip = meta.get("skip", [])
    before = (collect(root, current, extras, only, skip) if extras else
              dm.inventory(root, current, False, preflight=True, report=report))
    if target != current or extras:
        report.lines.append("До переноса")
    damaged = False
    old_result = ({},0,0)
    if not only:
        try:
            old_result = dm.inspect(root, current, before, report)
        except (ValueError, sqlite3.Error) as exc:
            if backup is None:
                raise
            print("Текущие данные повреждены. Будет создан защищённый карантин.", exc)
            report.lines.append("Текущие файлы повреждены. Сохранены отдельно с проверкой SHA-256.")
            damaged = True
    if target == current and not extras:
        report.operation = "Повторная проверка без переноса"
        return old_result
    source = root
    incoming = before.copy()
    source_mode = current
    if backup is not None:
        source = backup / "files"
        source_mode = meta["modern"]
        incoming = meta["files"].copy()
    expected = translate(incoming, source_mode, target)
    preserve = {}
    if backup is not None:
        for key in HISTORY:
            name = key_for(key, current)
            for rel, h in family(before, name).items():
                if rel in expected and expected[rel] != h:
                    raise ValueError(f"Конфликт версий истории: {rel}")
                if rel not in expected:
                    preserve[rel] = h
        expected.update(preserve)
        for key in ("plate_config.json","mvs.db","sysmon.db","cam_events.db","motion_service/data","voice_service/data"):
            name = key_for(key, current)
            if name in before and name not in expected:
                raise ValueError("Копия не содержит действующие данные: "+name)
        for name in before:
            if name.lower().endswith(".db") and name not in expected:
                raise ValueError(f"В копии отсутствует рабочая база: {name}")
        removed = [n for n in before if n not in expected and before[n] is not None]
        if removed:
            print("Останутся только в страховочной копии:", len(removed))
            for n in removed[:12]:
                print("  ",n)
    if target != current:
        for name in dm.paths(target, False):
            if dm.checked(root, name).exists():
                raise ValueError(f"Уже существует назначение: {name}")
    if only:
        parsed = json.loads(config.decode("utf-8-sig"))
        if not isinstance(parsed, dict) or not parsed:
            raise ValueError("Настройки пусты или повреждены")
        for key in CONFIG:
            expected[key_for(key,current)] = hashlib.sha256(config).hexdigest()
    old = set(dm.paths(current, extras, root))
    new = set(dm.paths(target, extras, source))
    changed = set()
    for name in old | new:
        if name.endswith("-shm"):
            base = name[:-4]
            if any(before.get(k)!=expected.get(k) for k in (base,base+"-wal")):
                changed.add(name)
        elif family(before,name) != family(expected,name):
            changed.add(name)
    if not changed and current == target:
        print("Данные уже совпадают. Замена не нужна.")
        return old_result
    for name in old | new:
        if name.endswith(".db") and any(name+s in changed for s in ("","-wal","-journal")):
            changed.update(name+s for s in ("","-wal","-journal","-shm"))
    # Stage only changed groups. Excluded and identical Videos are never renamed.
    needed = {k:v for name in changed for k,v in family(expected,name).items()}
    reverse = translate(needed, target, source_mode)
    copied = {k:v for k,v in incoming.items() if k in reverse} if not only else {}
    extra = {k:v for k,v in preserve.items() if k in needed}
    report.stage = "Проверка места и страховочная копия"
    required = size(source,copied) + size(root,extra) + (2*len(config) if only else 0)
    space(root, required)
    if only:
        safety = vault.vault(root)
    elif damaged:
        safety = quarantine(root,current,before)
    else:
        safety = save(root, skip, protected=True, report=report) if before else None
    if safety:
        report.lines.append("Страховочная копия: " + safety.name)
    space(root, required)
    bucket = PREFIX + uuid.uuid4().hex
    stage = root / bucket / "new"
    stage.mkdir(parents=True)
    try:
        report.stage = "Подготовка отдельной копии"
        if copied:
            dm.copy_files(source, stage, copied)
        if source_mode != target:
            for key in dm.paths(source_mode, False):
                path = stage / key
                if path.exists():
                    dest = stage / next(iter(translate({key: None}, source_mode, target)))
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    path.rename(dest)
        if extra:
            dm.copy_files(root, stage, extra)
        if only:
            for name in needed:
                p = stage / name
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("xb") as f:
                    f.write(config)
                    f.flush()
                    os.fsync(f.fileno())
        report.stage = "Проверка подготовленной копии"
        actual = collect(stage, target, extras, only)
        if actual != needed:
            raise ValueError("Не совпадают контрольные суммы подготовленной копии")
        if backup is not None:
            checked_result = dm.inspect(source, source_mode, incoming)
            new_result = (translate(checked_result[0],source_mode,target), *checked_result[1:])
        else:
            new_result = dm.inspect(stage, target, needed)
        if target != current and (translate(old_result[0], current, target), *old_result[1:]) != new_result:
            raise ValueError("Изменились таблицы или ссылки на фотографии.")
        for key in CONFIG:
            staged = stage / key_for(key, target)
            if staged.is_file():
                vault.preserve(vault.vault(root), staged.read_bytes(), datetime.fromtimestamp(staged.stat().st_mtime))
        print("Проверено баз:",len(new_result[0]),"  Фотографии:",new_result[1:])
        if confirm and not confirm():
            print("Отменено. Исходные данные на месте.")
            return None
        dm.stopped(root)
        if collect(root, current, extras, only, skip) != before:
            raise ValueError("Исходные данные изменились. Переключение отменено.")
        moves = []
        for name in sorted(changed):
            a, b = dm.checked(root,name), dm.checked(stage,name)
            if a.exists():
                if name not in old:
                    raise FileExistsError(f"Конфликт: {name}")
                moves.append([name,bucket+"/previous/"+name])
            if b.exists() and name in new:
                moves.append([bucket+"/new/"+name,name])
        plan = dict(title=report.operation, moves=moves, extras=extras, config_only=only,
                    safety=str(safety) if safety else "", skip=skip, damaged=damaged,
                    before=dict(modern=current, files=before, result=old_result),
                    after=dict(modern=target, files=expected, result=new_result))
        path = root / bucket / "plan.json"
        dm.atom(path,plan)
        job = dict(schema=2, bucket=bucket, cursor=0, undo=False,
                   sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        dm.atom(root/PENDING,job)
    finally:
        if not (root/PENDING).exists():
            remove_stage(stage)
    try:
        result = perform(root,job,report)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        if (root / PENDING).exists():
            print("Ошибка переключения. Возвращаю исходные данные...",error)
            recover(root,dm.TransferReport(),undo=True)
            report.lines.append("Исходное состояние восстановлено и проверено.")
            print("Откат завершён. Исходные данные проверены. Переключение отменено.", flush=True)
        raise
    if safety and not damaged:
        archive_plan(root, bucket, job["sha256"], target, changed)
    return result
