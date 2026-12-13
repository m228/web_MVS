"""Расположение блоков на главной странице — одно на весь ПК, из любого браузера.

Отдельный файл data/ui_layout.json, а не plate_config.json: перестановка блоков не должна плодить снимки и записи
журнала настроек микроскопа.
"""
from data_layout import location
import json
import os
import threading

from logger import log_event
from paths import DATA_DIR

STORE = location(DATA_DIR, "data/ui_layout.json")
GROUPS = ("nav", "grid")
_MAX_ITEMS, _MAX_NAME = 40, 32

_lock = threading.Lock()


def clean(data) -> dict:
    """Только известные группы со списками коротких имён без повторов — всё прочее отбрасывается."""
    out = {}
    for group in GROUPS:
        items = data.get(group) if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        names = [x for x in items[:_MAX_ITEMS] if isinstance(x, str) and 0 < len(x) <= _MAX_NAME]
        if names:
            out[group] = list(dict.fromkeys(names))
    return out


def load() -> dict:
    if not STORE.is_file():
        return {}
    try:
        return clean(json.loads(STORE.read_text(encoding="utf-8")))
    except Exception as error:
        log_event("ui_store", "Не удалось прочитать расположение блоков — показываю по умолчанию", "warn", {"error": str(error)})
        return {}


def save(data) -> bool:
    """Записать расположение (пустое — вернуть стандартное). False — файл записать не вышло."""
    layout = clean(data)
    with _lock:
        try:
            STORE.parent.mkdir(parents=True, exist_ok=True)
            tmp = STORE.with_name(STORE.name + ".tmp")
            tmp.write_text(json.dumps(layout, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, STORE)
            return True
        except OSError as error:
            log_event("ui_store", "Не удалось сохранить расположение блоков", "warn", {"error": str(error)})
            return False
