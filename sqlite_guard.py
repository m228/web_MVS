"""Открытие служебной базы sqlite, которая не должна мешать запуску приложения.

28.11.2026 на объекте приложение не запустилось совсем: cam_events.db — «file is not a database», старт падал целиком.
Повреждённый файл откладываем рядом (<имя>.broken-<дата_время>, вместе с -wal/-shm) и создаём новый. Ничего не удаляем.
Только для вспомогательных баз (журнал камер, очередь мониторинга); базу микроскопа так не трогаем.
"""
import sqlite3
import time
from pathlib import Path
from typing import Callable

from logger import log_event

# тексты SQLite именно о повреждении файла. «database is locked», «disk is full» и т. п. — не повод откладывать базу
_BROKEN = ("file is not a database", "database disk image is malformed", "malformed database schema", "unsupported file format")


def is_broken(error: Exception) -> bool:
    return isinstance(error, sqlite3.DatabaseError) and any(s in str(error).lower() for s in _BROKEN)


def _open_once(path: Path, setup: Callable[[sqlite3.Connection], None]) -> sqlite3.Connection:
    c = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    try:
        c.row_factory = sqlite3.Row
        row = c.execute("PRAGMA quick_check(1)").fetchone()
        if row is not None and str(row[0]).lower() != "ok":
            raise sqlite3.DatabaseError("database disk image is malformed: %s" % row[0])
        setup(c)
        c.commit()
        return c
    except BaseException:
        c.close()                       # иначе Windows не даст переименовать файл
        raise


def quarantine(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = path.with_name("%s.broken-%s" % (path.name, stamp))
    n = 1
    while target.exists():
        n += 1
        target = path.with_name("%s.broken-%s-%d" % (path.name, stamp, n))
    path.replace(target)
    for suffix in ("-wal", "-shm"):      # хвосты старой базы к новой приклеивать нельзя
        side = path.with_name(path.name + suffix)
        if side.exists():
            side.replace(target.with_name(target.name + suffix))
    return target


def connect(path, setup: Callable[[sqlite3.Connection], None]) -> sqlite3.Connection:
    """Соединение с проверенной базой; setup создаёт таблицы. Битую базу откладываем и открываем новую."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _open_once(path, setup)
    except sqlite3.DatabaseError as e:
        if not is_broken(e) or not path.exists():
            raise
        kept = quarantine(path)
        log_event("sqlite_guard", "База %s повреждена — отложена, создана новая" % path.name, "error",
                  {"error": str(e), "kept": kept.name})
        return _open_once(path, setup)
