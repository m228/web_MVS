"""Мини-база сохранённых RTSP-камер (простой JSON-файл рядом с программой).

Хранит строки подключения добавленных вручную RTSP-камер, чтобы после
перезапуска их не вводить заново. Ключ записи — URL подключения.
"""
from data_layout import location
import json
import os
import re
import threading

from logger import log_event
from paths import DATA_DIR

# в каталоге пользовательских данных, чтобы база переживала обновление (см. paths.py)
STORE = location(DATA_DIR, "rtsp_cameras.json")

# сериализуем read-modify-write: фронт может дублировать save/remove параллельно,
# и без лока один запрос затрёт результат другого
_lock = threading.Lock()


def _read_strict():
    """Прочитать базу, ПРОБРАСЫВАЯ ошибку чтения/парсинга.

    Нужно для save/remove: там нельзя молча получить [] при сбое чтения —
    иначе read-modify-write затрёт всю базу одной записью (или очистит её).
    """
    if not STORE.is_file():
        return []
    data = json.loads(STORE.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def load():
    # мягкое чтение для отображения: при повреждении/сбое отдаём пустой список
    try:
        return _read_strict()
    except Exception as e:
        log_event("rtsp_store", "Не удалось прочитать базу RTSP", "warn", {"error": str(e)})
    return []


def _write(items):
    # атомарная запись: пишем во временный файл и подменяем — при сбое на середине
    # исходный JSON остаётся целым, а не превращается в обрезок (потеря всех камер)
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.parent / (STORE.name + ".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STORE)
        return True
    except Exception as e:
        log_event("rtsp_store", "Не удалось сохранить базу RTSP", "warn", {"error": str(e)})
        return False


# адрес камеры по IPv4; пароль в базе бывает и «сырым» (с @, #, /), поэтому не urlparse: берём последнюю «@» перед IP
_URL_RE = re.compile(r"^(?P<scheme>rtsps?)://(?:(?P<userinfo>.*)@)?(?P<host>\d{1,3}(?:\.\d{1,3}){3})"
                     r"(?::(?P<port>\d+))?(?P<tail>[/?#].*)?$", re.IGNORECASE)


def split_url(url):
    """{scheme, userinfo, host, port (int | None), tail} или None, если в адресе не IPv4."""
    m = _URL_RE.match((url or "").strip())
    if not m:
        return None
    return {"scheme": m["scheme"], "userinfo": m["userinfo"] or "", "host": m["host"],
            "port": int(m["port"]) if m["port"] else None, "tail": m["tail"] or ""}


def host_of(entry):
    """IP камеры записи базы: из адреса подключения, а если он не по IP — из поля ip."""
    parts = split_url((entry or {}).get("url"))
    return parts["host"] if parts else ((entry or {}).get("ip") or "").strip()


def find_by_host(ip):
    """Записи камер с этим IP. None — база не читается (добавлять вслепую нельзя)."""
    with _lock:
        try:
            return [i for i in _read_strict() if host_of(i) == ip]
        except Exception as e:
            log_event("rtsp_store", "Чтение базы перед добавлением не удалось — операция отменена",
                      "error", {"ip": ip, "error": str(e)})
    return None


def free_serial(items, busy=()):
    """Свободный ключ rtsp_N — как при обычном добавлении камеры на странице /multi.
    Заняты ключи из базы, ключи, которые страница раздаст старым записям без serial (и дублям), и busy."""
    reserved = {i.get("serial") for i in items if i.get("serial")}
    taken, n = set(), 0
    for item in items:                          # тот же порядок раздачи, что в loadSavedRtsp()
        key = item.get("serial")
        if not key or key in taken:
            n += 1
            while "rtsp_%d" % n in reserved | taken:
                n += 1
            key = "rtsp_%d" % n
        taken.add(key)
    taken |= reserved | set(busy)
    n = 1
    while "rtsp_%d" % n in taken:
        n += 1
    return "rtsp_%d" % n


def add_found(url, ip, busy=()):
    """Новая камера из сканера: свой свободный serial, чужие записи не меняются.
    None — не записали (база не читается/не пишется или камера с этим IP уже появилась)."""
    with _lock:
        try:
            existing = _read_strict()
        except Exception as e:
            log_event("rtsp_store", "Чтение базы перед добавлением не удалось — операция отменена",
                      "error", {"ip": ip, "error": str(e)})
            return None
        if any(host_of(i) == ip or i.get("url") == url for i in existing):
            return None
        entry = {"url": url, "label": ip, "ip": ip, "scale": 100, "fps": 0,
                 "serial": free_serial(existing, busy), "autostart": False}
        if not _write(existing + [entry]):
            return None
    log_event("rtsp_store", "RTSP-камера из сканера сохранена в базу", "info", {"ip": ip, "serial": entry["serial"]})
    return entry


def change_urls(changes):
    """Заменить адреса {старый: новый} (смена пароля): место в списке, ключ и настройки камер не меняются.
    -> [(serial записи, новый url)], None — не записали."""
    with _lock:
        try:
            existing = _read_strict()
        except Exception as e:
            log_event("rtsp_store", "Чтение базы перед сменой адреса не удалось — операция отменена",
                      "error", {"error": str(e)})
            return None
        done = []
        for item in existing:
            new = changes.get(item.get("url"))
            if new and all(i is item or i.get("url") != new for i in existing):
                item["url"] = new
                serial = (item.get("serial") or "").strip()
                done.append((serial or "RTSP-%s" % (item.get("ip") or "custom"), new))
        if not done or not _write(existing):
            return None
    log_event("rtsp_store", "Пароль RTSP-камеры обновлён", "info", {"serials": [s for s, _ in done]})
    return done


def save(entry, old_url=None):
    """Добавить или обновить камеру. old_url — прежний адрес, если его правят: это та же камера,
    поэтому её старая запись заменяется новой одним действием, а serial и autostart остаются за ней."""
    url = (entry or {}).get("url")
    if not url:
        return load()
    with _lock:
        # строгое чтение: если база не читается — НЕ пишем, иначе затрём остальные камеры
        try:
            existing = _read_strict()
        except Exception as e:
            log_event("rtsp_store", "Чтение базы перед сохранением не удалось — запись отменена",
                      "error", {"url": url, "error": str(e)})
            return load()
        by_url = {i.get("url"): i for i in existing}
        previous = by_url.get(old_url) or by_url.get(url) or {}
        # старую запись убираем ДО проверки serial, иначе камера «занимала» бы его сама у себя
        items = [i for i in existing if i.get("url") not in (url, old_url or url)]
        # serial — ключ воркера, КЗ, проекта и разметки: у двух разных камер он совпадать не может
        serial = entry.get("serial") or previous.get("serial") or ""
        taken = {i.get("serial") for i in items if i.get("serial")}
        if serial and serial in taken:
            n = 1
            while "rtsp_%d" % n in taken:
                n += 1
            log_event("rtsp_store", "Serial занят другой камерой — выдан новый", "warn",
                      {"old": serial, "new": "rtsp_%d" % n, "url": url})
            serial = "rtsp_%d" % n
        items.append({
            "url": url,
            "label": entry.get("label") or "",
            "ip": entry.get("ip") or "",
            "scale": entry.get("scale") or 100,
            "fps": entry.get("fps") or 0,
            # серийник (ключ воркера и настроек автосохранения) фиксируем в базе:
            # иначе после перезапуска камера получила бы новый ключ и потеряла проект
            "serial": serial,
            # поднимать камеру при старте приложения (галочка в списке источников)
            "autostart": bool(entry.get("autostart", previous.get("autostart", False))),
        })
        _write(items)
    log_event("rtsp_store", "RTSP-камера сохранена в базу", "info",
              {"url": url, **({"old_url": old_url} if old_url and old_url != url else {})})
    return items


def set_autostart(url, enabled):
    """Включить/выключить автоподключение камеры при старте приложения."""
    if not url:
        return load()
    with _lock:
        try:
            existing = _read_strict()
        except Exception as e:
            log_event("rtsp_store", "Чтение базы перед сменой автостарта не удалось — операция отменена",
                      "error", {"url": url, "error": str(e)})
            return load()
        found = False
        for item in existing:
            if item.get("url") == url:
                item["autostart"] = bool(enabled)
                found = True
        if not found:
            log_event("rtsp_store", "Камера не найдена в базе для смены автостарта", "warn", {"url": url})
            return existing
        _write(existing)
    log_event("rtsp_store", "Автостарт RTSP-камеры изменён", "info",
              {"url": url, "autostart": bool(enabled)})
    return existing


def remove(url):
    if not url:
        return load()
    with _lock:
        try:
            existing = _read_strict()
        except Exception as e:
            log_event("rtsp_store", "Чтение базы перед удалением не удалось — операция отменена",
                      "error", {"url": url, "error": str(e)})
            return load()
        items = [i for i in existing if i.get("url") != url]
        _write(items)
    log_event("rtsp_store", "RTSP-камера удалена из базы", "info", {"url": url})
    return items
