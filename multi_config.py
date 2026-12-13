"""Настройки мультипросмотра одним файлом: выгрузить, посмотреть, загрузить обратно (вкладка «Конфиг» панели КЗ).

Разделы: раскладка и автостарт; режим показа; список RTSP-камер; настройки фото/видео по камерам; настройки КЗ (зоны, сценарии,
выводы в ПЛК). Пароли в выгрузке по умолчанию заменены на «***»; при загрузке такие места берутся из действующих настроек, а где
взять неоткуда — раздел не применяется целиком. Перед загрузкой действующие настройки сохраняются копией в data\\config_backups.
Загрузка камеры не удаляет: чего нет в файле, остаётся как было.
"""
from data_layout import location
import json
import re
import time
from copy import deepcopy
from typing import Callable, NamedTuple

import plate_config
import rtsp_store
import save_settings
from logger import log_event
from paths import DATA_DIR, read_version

KIND = "maxvision-multi"
HIDDEN = "***"
SECTIONS = ("layout", "show", "cameras", "save", "motion")
TITLES = {"layout": "раскладка и автостарт", "show": "режим показа", "cameras": "камеры", "save": "фото и видео", "motion": "КЗ"}
BACKUP_DIR = location(DATA_DIR, "data/config_backups")
KEEP_BACKUPS = 20
# пароль бывает «сырым» (с @ и #): берём всё от «логин:» до последней «@» перед адресом
_URL_PASS = re.compile(r"^(?P<head>rtsps?://[^:/@]+:)(?P<secret>.+)(?P<tail>@[^@]+)$", re.IGNORECASE)


class Deps(NamedTuple):
    motion_get: Callable
    motion_put: Callable
    analysis_only: Callable


def hide(value, key: str = ""):
    """Копия без паролей."""
    if isinstance(value, dict):
        return {k: hide(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [hide(v, key) for v in value]
    if isinstance(value, str) and value:
        if "password" in key.lower():
            return HIDDEN
        return _URL_PASS.sub(lambda m: m["head"] + HIDDEN + m["tail"], value)
    return value


def _same(items, wanted):
    """Запись списка, соответствующая wanted: по id, затем по serial."""
    if isinstance(wanted, dict):
        for mark in ("id", "serial"):
            if wanted.get(mark) is not None:
                return next((i for i in items if isinstance(i, dict) and i.get(mark) == wanted[mark]), None)
    return None


def reveal(value, current, key: str = ""):
    """Вернуть пароли на место из действующих настроек. ValueError — взять неоткуда."""
    if isinstance(value, dict):
        base = current if isinstance(current, dict) else {}
        return {k: reveal(v, base.get(k), str(k)) for k, v in value.items()}
    if isinstance(value, list):
        base = current if isinstance(current, list) else []
        out = []
        for i, item in enumerate(value):
            twin = _same(base, item)
            if twin is None and not isinstance(item, dict) and i < len(base):
                twin = base[i]
            out.append(reveal(item, twin, key))
        return out
    if value == HIDDEN and "password" in key.lower():
        if not current or current == HIDDEN:
            raise ValueError("нет пароля для «%s»" % key)
        return current
    if isinstance(value, str):
        found = _URL_PASS.match(value)
        if found and found["secret"] == HIDDEN:
            old = _URL_PASS.match(current) if isinstance(current, str) else None
            if not old or old["secret"] == HIDDEN:
                raise ValueError("нет пароля для адреса %s" % found["tail"].lstrip("@").split("/")[0])
            return found["head"] + old["secret"] + found["tail"]
    return value


def export(deps: Deps, passwords: bool = False) -> dict:
    cfg = plate_config.load()
    rtsp = cfg.get("rtsp") or {}
    cameras = rtsp_store.load()
    serials = {c.get("serial") for c in cameras if c.get("serial")}
    sections = {
        "layout": {"multi_layout": cfg.get("multi_layout") or {}, "multi_autostart": bool(cfg.get("multi_autostart"))},
        "show": {"substream": bool(rtsp.get("substream")), "analysis_only": bool(rtsp.get("analysis_only"))},
        "cameras": cameras,
        "save": {k: v for k, v in save_settings.load().items() if k in serials},
    }
    motion = deps.motion_get()
    if isinstance(motion, dict) and "error" not in motion:
        sections["motion"] = motion
    out = {"kind": KIND, "app": read_version(), "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"), "passwords": bool(passwords),
           "sections": deepcopy(sections) if passwords else hide(sections)}
    return out


def _backup(deps: Deps) -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = BACKUP_DIR / ("multi_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
    n = 1
    while path.exists():
        n += 1
        path = path.with_name("multi_%s_%d.json" % (time.strftime("%Y%m%d_%H%M%S"), n))
    path.write_text(json.dumps(export(deps, passwords=True), ensure_ascii=False, indent=2), encoding="utf-8")
    for old in sorted(BACKUP_DIR.glob("multi_*.json"), key=lambda p: p.stat().st_mtime)[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return path.name


def _apply_layout(data, deps):
    patch = {}
    layout = data.get("multi_layout")
    if layout:
        count, tiles = layout.get("layout"), layout.get("tiles")
        if not isinstance(count, int) or not 1 <= count <= 16 or not isinstance(tiles, list):
            raise ValueError("неверная раскладка")
        patch["multi_layout"] = {"layout": count, "tiles": [str(s) if s else None for s in tiles[:64]]}
    if "multi_autostart" in data:
        patch["multi_autostart"] = bool(data["multi_autostart"])
        if patch["multi_autostart"]:
            patch["cycle_autostart"] = False                 # взаимоисключаются, как у галочки
    plate_config.save(patch)


def _apply_show(data, deps):
    rtsp = dict(plate_config.load().get("rtsp") or {})
    for key in ("substream", "analysis_only"):
        if key in data:
            rtsp[key] = bool(data[key])
    plate_config.save({"rtsp": rtsp})
    deps.analysis_only(bool(rtsp.get("analysis_only")))


def _apply_cameras(data, deps):
    if not isinstance(data, list) or not all(isinstance(c, dict) and str(c.get("url", "")).startswith("rtsp") for c in data):
        raise ValueError("неверный список камер")
    current = rtsp_store.load()
    ready = []
    for item in data:                                        # сначала проверяем весь список, потом пишем
        old = _same(current, {"serial": item.get("serial")}) or next((c for c in current if c.get("url") == item.get("url")), None)
        ready.append((reveal(item, old), (old or {}).get("url")))
    for item, old_url in ready:
        rtsp_store.save(item, old_url=old_url)


def _apply_save(data, deps):
    if not isinstance(data, dict):
        raise ValueError("неверные настройки фото и видео")
    for serial, fields in data.items():
        if isinstance(fields, dict):
            save_settings.update(serial, **fields)


def _apply_motion(data, deps):
    current = deps.motion_get()
    if not isinstance(current, dict) or "error" in current:
        raise ValueError("сервис КЗ не отвечает")
    if not isinstance(data, dict) or not isinstance(data.get("cameras"), list):
        raise ValueError("неверные настройки КЗ")
    result = deps.motion_put(reveal(data, current))
    if isinstance(result, dict) and "error" in result:
        raise ValueError(str(result["error"]))


_APPLY = {"layout": _apply_layout, "show": _apply_show, "cameras": _apply_cameras, "save": _apply_save, "motion": _apply_motion}


def apply(deps: Deps, config, sections) -> dict:
    """Применить выбранные разделы файла. Разделы независимы: ошибка в одном не отменяет остальные."""
    if not isinstance(config, dict) or config.get("kind") != KIND or not isinstance(config.get("sections"), dict):
        return {"ok": False, "applied": [], "errors": ["это не файл настроек мультипросмотра MaxVision"]}
    chosen = [s for s in SECTIONS if s in sections and s in config["sections"]]
    if not chosen:
        return {"ok": False, "applied": [], "errors": ["не выбрано ни одного раздела"]}
    try:
        backup = _backup(deps)
    except OSError as error:
        return {"ok": False, "applied": [], "errors": ["не удалось сохранить копию действующих настроек: %s" % error]}
    applied, errors = [], []
    for name in chosen:
        try:
            _APPLY[name](config["sections"][name], deps)
            applied.append(name)
        except Exception as error:
            errors.append("%s: %s" % (TITLES[name], error))
            log_event("multi_config", "Раздел настроек не загружен: " + TITLES[name], "warn", {"error": str(error)})
    log_event("multi_config", "Загружены настройки мультипросмотра", "info",
              {"applied": applied, "errors": errors, "backup": backup})
    return {"ok": not errors, "applied": applied, "errors": errors, "backup": backup}
