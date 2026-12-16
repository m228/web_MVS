"""Append-only copies outside the installation. Never prune them with snapshots."""
import hashlib
import json
import os
import socket
import uuid
from datetime import datetime
from pathlib import Path

from data_layout import location

SETTINGS = ".maxvision-maintenance.json"


def settings(root):
    p = root / SETTINGS
    return json.loads(p.read_text("utf-8")) if p.exists() else {}


def external(root, path):
    if not path.is_absolute():
        raise ValueError("Укажите полный путь к папке на диске.")
    path = path.resolve()
    if root.resolve() == path or root.resolve() in path.parents:
        raise ValueError("Выберите папку за пределами установки.")
    return path


def namespace(root, base):
    unique = hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()[:10]
    return external(root, base / socket.gethostname() / (root.name + "-" + unique) / "configs")


def vault(root):
    base = settings(root).get("configs")
    if not base:
        return namespace(root,root.parent / "MaxVision_Backups")
    return external(root, Path(base))


def preserve(folder, data, stamp=None):
    digest = hashlib.sha256(data).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    for p in folder.glob("plate_config_*_" + digest + ".json"):
        if not p.is_symlink() and p.read_bytes() == data:
            return p
    date = (stamp or datetime.now()).strftime("%Y%m%d_%H%M%S_%f")
    target = folder / f"plate_config_{date}_{digest}.json"
    tmp = folder / (uuid.uuid4().hex + ".partial")
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if tmp.read_bytes() != data:
        raise OSError("Не удалось проверить сохранённые настройки")
    tmp.rename(target)
    return target


def archive(root, folder=None):
    folder = folder or vault(root)
    folder.mkdir(parents=True, exist_ok=True)
    files = [location(root, key) for key in ("plate_config.json", "plate_config.last_good.json",
                                             "plate_config.backup.json", "plate_config.corrupt.json")]
    history = location(root, "config_backups")
    files.extend(history.glob("plate_config*.json"))
    for path in files:
        if path.is_file():
            if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
                raise ValueError("Недопустимая ссылка на настройки")
            preserve(folder, path.read_bytes(), datetime.fromtimestamp(path.stat().st_mtime))
    return folder
