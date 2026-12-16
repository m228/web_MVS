"""Самообновление собранного приложения из релизов Gitea с резервом на GitHub.

Поток из трёх шагов:
  1. check    — узнать последнюю версию в релизах и сравнить с текущей;
  2. download — скачать zip последнего релиза и распаковать во временную папку;
  3. apply    — запустить ОТДЕЛЁННЫЙ (detached) скрипт, который дождётся выхода
               приложения, заменит файлы и перезапустит его.

Шаг apply работает только в собранном бандле (frozen): запущенный exe не может
перезаписать сам себя, поэтому замену делает внешний PowerShell-скрипт уже после
выхода приложения. Из исходников доступен только check.

Зависимостей нет — только стандартная библиотека (urllib, zipfile, shutil).
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import delta_update
import update_http
import crash_guard
from logger import log_event
from paths import DATA_DIR, read_version

REPO = "m228/web_MVS"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
GITEA_LATEST = update_http.GATEWAY + "/releases/latest"
GITHUB_ASSETS = f"https://github.com/{REPO}/releases/download"
HASH_LIST_FIRST_RELEASE = (3, 0, 104)
# The last GitHub-only build was mirrored byte-for-byte, before SHA256SUMS existed.
LEGACY_105 = {
    "components.json": "sha256:917492ca541ea938fb25608949a8926ef93dc10525277deadbecee14dd4abf41",
    "web_MVS_v3.0.176.zip": "sha256:23e59608b13478d11d442498c59f0a34e9843cfe3f6e5cde3319f84ebda4e475",
}
_PROBE_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="release-fallback")
_meta_lock = threading.Lock()
_sources_lock = threading.Lock()
_sources = {"Gitea": "unknown", "GitHub": "unknown"}
_selected_source = None
_source_epoch = {"Gitea": 0, "GitHub": 0}
_manual_requests = {}
_github_probe = None
_github_probe_at = 0.0
PROBE_TTL = 300
_last_home_probe = -PROBE_TTL


def source_state():
    with _sources_lock:
        preferred = next((name for name in ("Gitea","GitHub") if _sources[name] == "up"), None)
        active = _selected_source if _DL_LOCK.locked() else None
        return {"sources": dict(_sources), "source": active or preferred, "active_source": active,
                "source_epoch": dict(_source_epoch)}


def refresh_sources():
    """Opening the home page starts one shared check per TTL, including after errors."""
    global _last_home_probe
    with _sources_lock:
        if time.monotonic() - _last_home_probe >= PROBE_TTL:
            _last_home_probe = time.monotonic()
            threading.Thread(target=_refresh_home, daemon=True, name="release-sources").start()
    return source_state()


def _refresh_home():
    try:
        _fetch_latest_meta(max_age=PROBE_TTL)
    except Exception:
        pass  # _fetch_latest_meta has already published both source states


def _status(source, status, transfer=False, epoch=None):
    global _selected_source
    with _sources_lock:
        if epoch is not None and _source_epoch[source] != epoch:
            return
        _source_epoch[source] += 1
        _sources[source] = status
        if transfer:
            _selected_source = source if status == "up" else None
        return _source_epoch[source]


def _failure_state(exc):
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, TimeoutError) or getattr(reason, "winerror", None) == 10060:
        return "timeout"
    return "down"


def check_source(source):
    """Manual, uncached check of one provider. The caller cannot pick the install source."""
    if source not in ("Gitea", "GitHub"):
        raise ValueError("Неизвестный источник")
    now = time.monotonic()
    with _sources_lock:
        busy, since = _manual_requests.get(source, (False, -2))
        start = not busy and now - since >= 1
        if start:
            _manual_requests[source] = (True, now)
    if start:
        epoch = _status(source, "pending")
        try:
            _source_release(source)
            _status(source, "up", epoch=epoch)
        except Exception as exc:
            _status(source, _failure_state(exc), epoch=epoch)
        finally:
            with _sources_lock:
                _manual_requests[source] = (False, time.monotonic())
    return source_state()


def _json_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": "web_MVS-update", "Accept": "application/json"})
    with update_http.urlopen(req, timeout=8) as resp:
        raw = resp.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Слишком большой ответ API")
        return json.loads(raw.decode("utf-8-sig"))


def _source_release(source, tag=None):
    base = GITEA_LATEST if source == "Gitea" else API_LATEST
    if tag is not None and not re.fullmatch(r"v?\d+(?:\.\d+){1,3}", tag):
        raise ValueError("Недопустимый тег релиза")
    data = _json_url(base if tag is None else base.rsplit("/", 1)[0] + "/tags/" + tag)
    if (not re.fullmatch(r"v?\d+(?:\.\d+){1,3}", str(data.get("tag_name", "")))
            or (tag and data["tag_name"] != tag) or data.get("draft") or data.get("prerelease")
            or not isinstance(data.get("assets"), list)):
        raise ValueError("Неверные метаданные релиза")
    rows = {item["name"]: item for item in data["assets"]}
    if len(rows) != len(data["assets"]):
        raise ValueError("Повторяющиеся имена файлов релиза")
    for asset in rows.values():
        name = asset["name"]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or name in (".", ".."):
            raise ValueError("Недопустимое имя файла релиза")
        base = GITEA_LATEST.rsplit("/releases/", 1)[0] + "/assets" if source == "Gitea" else GITHUB_ASSETS
        asset["browser_download_url"] = f"{base}/{data['tag_name']}/{name}"
        asset["_source"] = source
        asset["_tag"] = data["tag_name"]
        if data["tag_name"] == "v3.0.105" and name in LEGACY_105:
            if asset.get("digest") and asset["digest"] != LEGACY_105[name]:
                raise ValueError("Изменился SHA-256 исходного релиза " + name)
            asset["digest"] = LEGACY_105[name]
        if (_version_tuple(data["tag_name"]) >= HASH_LIST_FIRST_RELEASE
                and (name.endswith(".zip") or name == MANIFEST_ASSET) and not re.fullmatch(r"sha256:[a-f0-9]{64}", str(asset.get("digest")))):
            raise ValueError("Отсутствует контрольная сумма " + name)
        if asset["name"].startswith(ASSET_PREFIX) and asset["name"].endswith(".zip"):
            asset["_files"] = rows.get(asset["name"] + ".files.sha256")
    return data


def _probe_github(epoch):
    try:
        release = _source_release("GitHub")
    except Exception as exc:
        _status("GitHub", _failure_state(exc), epoch=epoch)
        raise
    _status("GitHub", "up", epoch=epoch)
    return release
# основной exe и копия под прежним именем: она есть в каждом архиве (старые обновлялки знают только её)
EXE_NAME, OLD_EXE_NAME = "MaxVision.exe", "web_MVS.exe"
ASSET_PREFIX = "web_MVS_"
MANIFEST_ASSET = "components.json"      # версии компонентов релиза (build.bat → scripts/make_manifest.py)
URGENT_MARK = "[urgent]"                 # метка в тексте релиза: ставить сразу, без выдержки
_latest_extra = {"published_at": "", "manifest": None}   # дополнение к ответу _fetch_latest_meta: дата выхода релиза и его манифест

STAGING = DATA_DIR / ".update"      # сюда качаем и распаковываем обновление
STAGED = STAGING / "staged"          # распакованное содержимое архива
# бэкап прежних _internal\ + exe (для отката). ВНЕ STAGING: apply в конце сносит
# STAGING целиком, а бэкап должен пережить сбой и остаться для восстановления.
BACKUP = DATA_DIR / ".update_backup"

# скачивание идёт в фоне, пока приложение работает (камера, пробы, цикл не прерываются); одновременно — только одно
_DL_LOCK = threading.Lock()


def staged_zip():
    """Скачанный и проверенный архив обновления (STAGING/web_MVS_*.zip) или None. Недокачанный лежит как *.part и не считается."""
    try:
        zs = sorted(STAGING.glob(ASSET_PREFIX + "*.zip")) if STAGING.is_dir() else []
    except OSError:
        return None
    return zs[-1] if zs else None


def staged_version() -> str:
    """Версия скачанного обновления (из _internal/VERSION внутри архива) или пустая строка."""
    z = staged_zip()
    return _zip_version(z) if z is not None else ""


def _zip_version(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if name.replace("\\", "/") == "_internal/VERSION":
                    return _norm(zf.read(name).decode("utf-8", "replace").strip())
    except Exception:
        pass
    return ""


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Распаковать zip, отклоняя записи с путём за пределы dest (zip-slip).

    Python 3.11 не поддерживает extractall(filter='data') (появился в 3.12),
    поэтому проверяем цель каждой записи вручную. Архив приходит из сети —
    а распаковывается в каталог приложения, работающего от админа.
    """
    dest = dest.resolve()
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        if target != dest and dest not in target.parents:
            raise ValueError(f"Небезопасный путь в архиве: {member.filename!r}")
    zf.extractall(dest)


def _app_dir() -> Path:
    """Папка, где лежат MaxVision.exe и _internal\\ (рядом с exe)."""
    return Path(sys.executable).resolve().parent


def _norm(version: str) -> str:
    return (version or "").strip().lstrip("vV")


def _version_tuple(version: str):
    """Числовые компоненты версии для сравнения ('1.10.0' > '1.9.9')."""
    nums = re.findall(r"\d+", _norm(version))
    return tuple(int(n) for n in nums) if nums else (0,)


_meta_cache = None  # (ts, (tag, asset, notes)) — чтобы download не дёргал API повторно


def _fetch_latest_meta(max_age: float = 0.0):
    """Проверить оба источника. Успешная Gitea не ждёт ответа GitHub."""
    global _meta_cache, _github_probe, _github_probe_at
    with _meta_lock:
        if max_age > 0 and _meta_cache and time.time() - _meta_cache[0] < max_age:
            return _meta_cache[1]
        _meta_cache = None
        primary_epoch = _status("Gitea", "pending")
        if _github_probe is None or (_github_probe.done() and time.monotonic() - _github_probe_at >= PROBE_TTL):
            github_epoch = _status("GitHub", "pending")
            _github_probe = _PROBE_POOL.submit(_probe_github, github_epoch)
            _github_probe_at = time.monotonic()
        tag = None
        errors = []
        for source in ("Gitea", "GitHub"):
            epoch = primary_epoch if source == "Gitea" else source_state()["source_epoch"]["GitHub"]
            try:
                if source == "Gitea":
                    data = _source_release(source)
                elif tag:
                    data = _source_release(source, tag)
                else:
                    data = _github_probe.result()
                    # Completion of the reserve probe increments its own state revision.
                    epoch = source_state()["source_epoch"]["GitHub"]
                tag = data["tag_name"]
                meta = _release_meta(data)
                _status(source, "up", epoch=epoch)
                _meta_cache = (time.time(), meta)
                return meta
            except Exception as exc:
                _status(source, _failure_state(exc), epoch=epoch)
                errors.append(f"{source}: {exc}")
        raise OSError("; ".join(errors))


def _release_meta(data):
    asset, manifest_asset = None, None
    for item in data.get("assets", []):
        name = str(item.get("name", ""))
        if name.startswith(ASSET_PREFIX) and name.endswith(".zip") and asset is None:
            asset = item
        elif name == MANIFEST_ASSET:
            manifest_asset = item
    manifest = None
    if manifest_asset is None and (asset is None or _version_tuple(data["tag_name"]) >= (3, 0, 0)):
        raise ValueError("В релизе отсутствует манифест компонентов")
    if manifest_asset is not None:
        manifest = parse_manifest(json.loads(_asset_bytes(manifest_asset).decode("utf-8-sig")))
        if not manifest or manifest["release"] != _norm(data["tag_name"]):
            raise ValueError("Манифест не соответствует тегу релиза")
    asset = _main_asset(manifest, asset)
    if asset:
        asset["_version"] = (manifest or {}).get("components", {}).get("main") or _norm(data["tag_name"])
    _latest_extra.update(published_at=str(data.get("published_at") or ""), manifest=manifest)
    body = data.get("body") or ""
    if _latest_extra.get("main_notes"):                      # приложение выходило раньше последнего (частичного) релиза: его заметки и [urgent] тоже считаются
        body = (body + "\n\n" + _latest_extra["main_notes"]).strip()
    meta = (data.get("tag_name") or "", asset, body)
    return meta


def _asset_bytes(asset):
    req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "web_MVS-update"})
    with update_http.urlopen(req, timeout=12) as resp:
        raw = resp.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Слишком большой файл метаданных")
    expected = asset.get("digest")
    if expected and expected != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError("Не совпала контрольная сумма метаданных")
    return raw


def _file_hashes(asset):
    if asset.get("_tag") == "v3.0.105":
        raise delta_update.FullDownloadNeeded("v3.0.105 проверяется по SHA-256 полного архива")
    sidecar = asset.get("_files")
    if sidecar is None:
        if _version_tuple(asset.get("_tag", "")) >= HASH_LIST_FIRST_RELEASE:
            raise ValueError("Для дельты этого релиза требуется список SHA-256 файлов")
        return None
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(sidecar.get("digest"))):
        raise ValueError("Отсутствует контрольная сумма списка файлов ZIP")
    result = {}
    for line in _asset_bytes(sidecar).decode("utf-8").split("\n"):
        if not line:
            continue
        sha, sep, name = line.partition("  ")
        if not sep or not re.fullmatch(r"[a-f0-9]{64}", sha) or not name or "\r" in name or name in result:
            raise ValueError("Некорректный список файлов ZIP")
        result[name] = sha
    if not result:
        raise ValueError("Список файлов ZIP пуст")
    return result


_VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")


def parse_manifest(data):
    """components.json релиза → {"release": "3.0.0", "components": {"main": "3.0.0", "cv": "3.0.1", ...}} или None, если формат не тот.
    Версии компонентов ходят независимо друг от друга (у релиза свой номер — тег)."""
    if not isinstance(data, dict) or not isinstance(data.get("components"), dict):
        return None
    comps = {}
    for key, val in data["components"].items():
        ver = _norm(str(val.get("version") if isinstance(val, dict) else val))
        if _VERSION_RE.match(ver):
            comps[str(key)] = ver
    if "main" not in comps:
        return None
    out = {"release": _norm(str(data.get("release") or "")), "components": comps}
    where = {}                                                # частичные релизы: в каком релизе (tag) лежит актуальный архив (asset) компонента
    for key, val in data["components"].items():
        if key in comps and isinstance(val, dict) and val.get("tag") and val.get("asset"):
            where[str(key)] = {"tag": str(val["tag"]), "asset": str(val["asset"])}
    if where:
        out["assets"] = where
    return out


_tag_cache = {}                 # tag -> (время, ответ GitHub или None): проверка раз в 30 мин не должна по 15 с стучаться в один и тот же релиз
TAG_CACHE_OK_S, TAG_CACHE_FAIL_S = 600, 120


def _release_by_tag(tag: str, source=None):
    """Ответ GitHub API releases/tags/<tag> (с короткой памятью, в том числе о неудаче) или None, если релиз не открылся."""
    now = time.time()
    if source is None:
        return _release_by_tag(tag, "Gitea") or _release_by_tag(tag, "GitHub")
    hit = _tag_cache.get((source, tag))
    if hit and now - hit[0] < (TAG_CACHE_OK_S if hit[1] is not None else TAG_CACHE_FAIL_S):
        return hit[1]
    data = None
    try:
        data = _source_release(source, tag)
    except Exception as exc:
        log_event("updater.check", "Релиз %s не открылся" % tag, "warn", {"error": str(exc)})
    _tag_cache[source, tag] = (now, data)
    return data


def release_asset(tag: str, name: str):
    """Архив name из релиза tag или None: для компонентов, чей архив остался в одном из прошлых релизов."""
    for source in ("Gitea", "GitHub"):
        data = _release_by_tag(tag, source) or {}
        for item in data.get("assets", []):
            if item.get("name") == name:
                return item
    log_event("updater.check", "В релизе %s нет архива %s" % (tag, name), "warn")
    return None


def _main_asset(manifest, asset):
    """Архив основного приложения по манифесту: в частичном релизе его может не быть среди файлов последнего релиза — тогда он в том, что
    указан в манифесте. Лишний запрос — только когда приложение в манифесте новее установленного (иначе обновлять нечего).
    Текст того релиза (там может быть [urgent] для приложения) кладём в _latest_extra["main_notes"]."""
    _latest_extra["main_notes"] = ""
    ent = ((manifest or {}).get("assets") or {}).get("main")
    if not ent or (asset is not None and asset.get("name") == ent["asset"]):
        return asset
    if _version_tuple(manifest["components"]["main"]) <= _version_tuple(read_version()):
        return asset
    found = release_asset(ent["tag"], ent["asset"])
    if found is not None:
        _latest_extra["main_notes"] = str((_release_by_tag(ent["tag"]) or {}).get("body") or "")
    return found


def _component_version(key: str, tag: str) -> str:
    """Какая версия компонента в последнем релизе: из манифеста; релиз без манифеста — все компоненты той же версии, что и тег."""
    m = _latest_extra.get("manifest")
    ver = ((m or {}).get("components") or {}).get(key)
    return ver or _norm(tag)


def addon_installed_version(addon: dict) -> str:
    try:
        return (DATA_DIR / addon["dir"] / "VERSION").read_text(encoding="utf-8").strip().lstrip("vV")
    except OSError:
        return ""


def addons_due(tag: str) -> list:
    """Установленные дополнения, версия которых в релизе новее: [{"key", "current", "latest"}]. Не установленные не трогаем."""
    out = []
    for a in ADDONS:
        if not (DATA_DIR / a["dir"] / a["marker"]).is_file():
            continue
        cur, latest = addon_installed_version(a), _component_version(a["key"], tag)
        if _version_tuple(latest) > _version_tuple(cur):
            out.append({"key": a["key"], "current": cur, "latest": latest})
    return out


_last_check_logged = None   # (current, latest, available) последней записи в журнал: тихая проверка пишет только при смене


def check_latest(quiet: bool = False):
    """Сравнить текущую версию с последним релизом. Безопасно из исходников.
    quiet — фоновая проверка (auto_update): в журнал только при смене результата, а не при каждом вызове."""
    global _last_check_logged
    current = read_version()
    try:
        tag, asset, notes = _fetch_latest_meta()
    except Exception as exc:
        if not quiet:
            log_event("updater.check", "Не удалось проверить обновления", "warn", {"error": str(exc)})
        return {"current": current, "latest": None, "update_available": False, **source_state(),
                "error": "Источники обновлений недоступны: " + str(exc)}

    latest = _component_version("main", tag)         # версия основного приложения (без манифеста — тег)
    # апдейт доступен только если релиз строго новее текущей — не предлагаем даунгрейд
    available = asset is not None and _version_tuple(latest) > _version_tuple(current)
    downloading = _DL_LOCK.locked()
    staged = "" if downloading else staged_version()
    if staged and _version_tuple(staged) <= _version_tuple(current) and STAGING.exists():
        shutil.rmtree(STAGING, ignore_errors=True)         # архив уже установлен — лишние ~80 МБ не держим
        staged = ""
    due = addons_due(tag)
    key = (current, latest, available, tuple((d["key"], d["latest"]) for d in due))
    if not quiet or key != _last_check_logged:
        log_event("updater.check", "Проверка обновлений", "info",
                  {"current": current, "latest": latest, "available": available, "addons_due": due})
    _last_check_logged = key
    return {
        **source_state(),
        "published_at": _latest_extra.get("published_at") or None,   # когда вышел релиз (для выдержки автообновления)
        "urgent": URGENT_MARK in (notes or "").lower(),               # [urgent] в тексте релиза — выдержку не ждём
        "addons_due": due,                                            # сервисы, которым нужно обновление (приложение при этом не трогаем)
        "manifest": _latest_extra.get("manifest") is not None,
        "current": current,
        "latest": latest or None,
        "update_available": available,
        "has_asset": asset is not None,
        "asset_missing": asset is None and _version_tuple(latest) > _version_tuple(current),   # по манифесту приложение новее, но архив не нашёлся (нет связи с релизом?)
        "notes": notes,
        "staged": staged or None,              # версия, уже скачанная и готовая к перезапуску
        "downloading": downloading,            # скачивание идёт прямо сейчас (страницу могли перезагрузить)
    }


def _verify_download(zip_path: Path, asset: dict) -> None:
    """Сверить скачанный zip с метаданными релиза; бросить ValueError при расхождении.

    GitHub отдаёт для ассета поле digest вида 'sha256:<hex>' (не для всех старых
    релизов) — если оно есть, проверяем криптографически. Иначе — хотя бы сверяем
    размер (защита от обрыва скачивания) и пишем предупреждение в лог.
    Полная защита от подмены требует, чтобы релиз всегда содержал sha256 (build.bat).
    """
    expected_size = asset.get("size")
    actual_size = zip_path.stat().st_size
    if isinstance(expected_size, int) and expected_size > 0 and actual_size != expected_size:
        raise ValueError(f"размер архива {actual_size} != ожидаемого {expected_size}")

    digest = str(asset.get("digest") or "")
    if digest.startswith("sha256:"):
        expected = digest.split(":", 1)[1].strip().lower()
        h = hashlib.sha256()
        with open(zip_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        actual = h.hexdigest().lower()
        if actual != expected:
            raise ValueError(f"sha256 не совпал: {actual} != {expected}")
        log_event("updater.download", "Контрольная сумма подтверждена", "info", {"sha256": actual})
    else:
        log_event("updater.download", "У релиза нет sha256-дайджеста — проверка целостности пропущена",
                  "warn")


# верхняя граница размера, если GitHub не сообщил size (страховка от заполнения диска)
_MAX_DOWNLOAD_FALLBACK = 500 * 1024 * 1024   # 500 МБ
_DOWNLOAD_DEADLINE = 900                       # сек на весь трансфер (не на сокет)


def _download_stream(resp, out, max_bytes, deadline, chunk_size=1 << 20):
    """Читать ответ чанками с лимитом размера и общим дедлайном.

    urlopen(timeout=) — таймаут сокета (на одно чтение), он НЕ ограничивает общее
    время: при медленном, но непрерывном потоке скачивание висело бы бесконечно.
    Плюс без лимита размера подменённый/битый ответ мог бы забить диск.
    """
    total = 0
    while True:
        if time.time() > deadline:
            raise TimeoutError("превышено общее время скачивания")
        chunk = resp.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"размер загрузки превысил лимит {max_bytes} байт")
        out.write(chunk)
    return total


def _download_resumable(url: str, dl_path: Path, size: int, deadline: float, max_idle: int = 6, timeout=60) -> None:
    """Скачать url в dl_path с докачкой (HTTP Range) для слабого интернета.

    Недокачанный dl_path сохраняется между попытками и между вызовами: обрыв или таймаут не сбрасывает прогресс, следующая
    попытка (в этом же вызове или при повторном нажатии) продолжает с места обрыва. Сдаёмся после max_idle попыток подряд
    без единого байта или по общему дедлайну (TimeoutError); файл при этом остаётся.
    """
    max_bytes = int(size * 1.05) if size > 0 else _MAX_DOWNLOAD_FALLBACK
    idle, last = 0, None
    while True:
        have = dl_path.stat().st_size if dl_path.exists() else 0
        if size > 0 and have > size:
            dl_path.unlink()
            have = 0
        if size > 0 and have == size:
            return
        previous_size = have
        headers = {"User-Agent": "web_MVS-update", "Accept-Encoding": "identity"}
        if have:
            headers["Range"] = "bytes=%d-" % have
        try:
            if time.time() > deadline:
                raise TimeoutError("превышено общее время скачивания")
            req = urllib.request.Request(url, headers=headers)
            with update_http.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200 and size > 0:
                    declared = resp.headers.get("Content-Length")
                    if declared is not None and int(declared) != size:
                        raise ValueError("Размер HTTP-ответа не совпадает с размером архива релиза")
                if resp.status == 206:
                    ran = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", resp.headers.get("Content-Range", ""))
                    if not ran or int(ran[1]) != have or int(ran[2])+1 != int(ran[3]) or (size and int(ran[3]) != size):
                        raise ValueError("Неверный Content-Range при докачке архива")
                if have and resp.status != 206:               # сервер не умеет докачку — пишем с начала
                    have = 0
                with open(dl_path, "ab" if have else "wb") as out:
                    _download_stream(resp, out, max_bytes - have, deadline, 1 << 16)    # мелкие куски: обрыв на слабой связи не теряет мегабайт
            if size <= 0 or dl_path.stat().st_size >= size:
                return
            last = OSError("соединение закрыто раньше времени")
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 416:                              # на сервере не тот файл, что у нас в обрывке
                dl_path.unlink(missing_ok=True)
        except TimeoutError:
            raise
        except (OSError, urllib.error.URLError, http.client.HTTPException) as exc:
            last = exc
        now = dl_path.stat().st_size if dl_path.exists() else 0
        idle = 0 if now > previous_size else idle + 1
        if idle >= max_idle:
            raise OSError("нет связи: %s (скачано %.1f из %.1f МБ, продолжу с этого места при повторе)" % (last, now / 1e6, size / 1e6))
        log_event("updater.download", "Связь оборвалась — докачаю с места обрыва", "warn",
                  {"have": now, "size": size, "error": str(last)})
        time.sleep(min(30, 2 * (idle + 1)))


def download_latest(extract: bool = True, delta_only: bool = False):
    """Скачать последний релиз (и распаковать во временную папку — для apply_update; для кнопки «перезапустить» на странице
    микроскопа распаковка не нужна: update.ps1 сам распакует архив, extract=False). Только в бандле. Работает в фоне, приложение
    при этом не останавливается. Скачивание идёт в *.part и переименовывается только после проверки размера и sha256 —
    недокачанный файл не принимается за готовое обновление.
    delta_only — только докачка изменившихся файлов (несколько МБ вместо ~77): не вышла — сразу ответ delta_failed, без полной загрузки
    этим же способом (её тогда делает update.ps1, у него системный прокси и повторы)."""
    if not is_frozen():
        return {"ok": False, "error": "Обновление доступно только в собранной версии (.exe)"}
    if not _DL_LOCK.acquire(blocking=False):
        return {"ok": False, "busy": True, "error": "Скачивание уже идёт"}
    global _selected_source
    with _sources_lock:
        _selected_source = None
    try:
        return _download_latest_locked(extract, delta_only)
    finally:
        _DL_LOCK.release()


def _try_delta(asset: dict, tag: str, size: int, part_path: Path, deadline: float, errors=None):
    """Докачать только изменившиеся файлы (см. delta_update). None — не вышло или не выгодно: вызывающий качает архив целиком."""
    try:
        digest = str(asset.get("digest") or "").removeprefix("sha256:")
        st = delta_update.fetch_delta(asset["browser_download_url"], size, _app_dir(), part_path, deadline,
                                     cache_dir=STAGING.with_name(STAGING.name + "_delta"), asset_sha256=digest,
                                     file_hashes=_file_hashes(asset), attempts=1 if asset.get("_source") else 3)
        ver = _zip_version(part_path)
        if ver != _norm(tag):                            # собранный архив обязан быть именно той версии, что в релизе
            raise delta_update.DeltaError("версия в собранном архиве %r, ожидалась %r" % (ver, _norm(tag)))
    except Exception as exc:
        if errors is not None:
            errors.append(exc)
        log_event("updater.download", "Дельта-обновление не вышло — качаю архив целиком", "info", {"reason": str(exc)})
        try:
            part_path.unlink()
        except OSError:
            pass
        return None
    log_event("updater.download", "Дельта-обновление: докачано %.1f МБ из %.1f МБ (%d из %d файлов)" % (
        st["fetched"] / 1e6, size / 1e6, st["changed"], st["files"]), "success", st)
    st["full_size"] = size
    return st


def _download_latest_locked(extract: bool, delta_only: bool = False):
    try:
        # переиспользуем свежий ответ от check_latest (последние 2 минуты),
        # чтобы не делать второй запрос и скачать ту же версию, что в UI
        tag, asset, _ = _fetch_latest_meta(max_age=120)
    except Exception as exc:
        return {"ok": False, "error": "Источники обновлений недоступны: " + str(exc)}
    if asset is None:
        return {"ok": False, "error": "В последнем релизе нет файла web_MVS_*.zip"}

    # архив этой версии уже скачан и проверен (фоновое автообновление или прошлое нажатие) — не стираем и не качаем заново
    tag = asset.get("_version") or _component_version("main", tag)
    if staged_version() == _norm(tag) and (not extract or (STAGED / OLD_EXE_NAME).is_file()):
        return {"ok": True, "version": _norm(tag), "already": True}

    preferred = source_state()["source"]
    if asset.get("_source") and preferred and preferred != asset["_source"]:
        try:
            mirror = _mirror_asset(asset)
            if mirror and (not asset.get("digest") or mirror.get("digest") == asset["digest"]):
                asset = mirror
        except (ValueError, OSError):
            pass  # The exact pinned asset can still be fetched from the original provider.

    # имя приходит из GitHub API — берём только basename, чтобы оно не увело файл из STAGING
    zip_path = STAGING / Path(str(asset.get("name") or "web_MVS_new.zip")).name
    part_path = zip_path.with_name(zip_path.name + ".part")
    dl_path = zip_path.with_name(zip_path.name + ".dl")        # недокачанный полный архив: переживает обрывы и повторные нажатия
    keep = dl_path if dl_path.is_file() else None
    stash = None
    if keep:
        stash = STAGING.with_name(STAGING.name + "_dl")
        shutil.rmtree(stash, ignore_errors=True)
        stash.mkdir(parents=True, exist_ok=True)
        os.replace(keep, stash / keep.name)
    if STAGING.exists():
        shutil.rmtree(STAGING, ignore_errors=True)
    STAGING.mkdir(parents=True, exist_ok=True)
    if stash:
        os.replace(stash / dl_path.name, dl_path)
        shutil.rmtree(stash, ignore_errors=True)

    try:
        delta = _fetch_package(asset, tag, part_path, dl_path, delta_only)
        if extract:
            extracting = STAGING / "extracting"
            with zipfile.ZipFile(part_path) as zf:
                _safe_extract(zf, extracting)
            os.replace(extracting, STAGED)
        os.replace(part_path, zip_path)
    except Exception as exc:
        if delta_only:
            shutil.rmtree(STAGING, ignore_errors=True)
            return {"ok": False, "delta_failed": True, "error": str(exc), **source_state()}
        log_event("updater.download", "Ошибка скачивания/распаковки", "error", {"error": str(exc)})
        try:
            part_path.unlink()
        except OSError:
            pass
        msg = "Ошибка скачивания: " + str(exc)
        if dl_path.is_file() and dl_path.stat().st_size > 0:
            msg += " Скачанное сохранено (%.1f МБ) — повторное нажатие продолжит." % (dl_path.stat().st_size / 1e6)
        return {"ok": False, "error": msg, **source_state()}

    staged_ver = staged_version()
    if not staged_ver and extract:
        try:
            staged_ver = (STAGED / "_internal" / "VERSION").read_text(encoding="utf-8").strip()
        except Exception:
            pass
    log_event("updater.download", "Релиз скачан и проверен", "success", {"version": staged_ver, "extracted": extract, "delta": delta})
    res = {"ok": True, "version": staged_ver or _norm(tag), **source_state()}
    if delta:
        res["delta"] = delta
    return res


def _mirror_asset(asset):
    source = asset.get("_source")
    if not source:
        return None
    other = "GitHub" if source == "Gitea" else "Gitea"
    data = _release_by_tag(asset["_tag"], other) or {}
    for candidate in data.get("assets", []):
        if candidate["name"] != asset["name"] or candidate.get("size") != asset.get("size"):
            continue
        if asset.get("digest") and candidate.get("digest") and asset["digest"] != candidate["digest"]:
            raise ValueError("Зеркала вернули разные SHA-256 одного архива")
        # If the mirror publishes no digest, verify the full ZIP against the first source.
        return candidate
    return None


def _fetch_package(asset, version, part, partial, delta_only):
    deadline = time.time() + _DOWNLOAD_DEADLINE
    cache_dir = STAGING.with_name(STAGING.name + "_delta")
    if cache_dir.is_dir():
        for path in cache_dir.iterdir():
            if re.fullmatch(r"[0-9a-f]{64}(?:-\d+-\d+\.sqlite3|\.dl)", path.name):
                try:
                    if time.time() - path.stat().st_mtime > 14 * 86400:
                        path.unlink()
                except OSError:
                    pass
    primary_delta_errors = []
    errors = []

    def transfer(item, is_primary):
        source = item.get("_source")
        if source:
            _status(source, "up", transfer=True)
            log_event("updater.download", "Источник скачивания — " + source, "info",
                      {"tag": item["_tag"], "name": item["name"]})
        # A mirror without its own matching digest can provide a whole ZIP against the pinned
        # primary checksum, but cannot supply blocks for the persistent delta cache.
        verified_mirror = is_primary or not asset.get("digest") or item.get("digest") == asset["digest"]
        failure = primary_delta_errors if is_primary else []
        if verified_mirror:
            delta = _try_delta(item, version, int(item.get("size") or 0), part, deadline, errors=failure)
            if delta:
                return delta
        if delta_only:
            raise failure[0] if failure else ValueError("Докачка изменившихся файлов не удалась")
        if is_primary and source and failure and not isinstance(failure[0], delta_update.FullDownloadNeeded):
            raise failure[0]
        _fetch_whole(item, version, part, partial, deadline, asset.get("digest"), quick_fail=is_primary and bool(source))
        return None

    try:
        return transfer(asset, True)
    except Exception as exc:
        errors.append(str(exc))
        if delta_only and isinstance(exc, delta_update.FullDownloadNeeded):
            raise
        if asset.get("_source"):
            _status(asset["_source"], "down", transfer=True)
    try:
        mirror = _mirror_asset(asset)
        if mirror:
            try:
                return transfer(mirror, False)
            except Exception:
                _status(mirror["_source"], "down", transfer=True)
                raise
    except Exception as exc:
        errors.append(str(exc))
    # If only the delta path failed and the reserve could not help, still try the primary whole ZIP.
    if not delta_only and asset.get("_source") and primary_delta_errors and not isinstance(primary_delta_errors[0], delta_update.FullDownloadNeeded):
        try:
            _status(asset["_source"], "up", transfer=True)
            _fetch_whole(asset, version, part, partial, deadline, asset.get("digest"), quick_fail=True)
            return None
        except Exception as exc:
            _status(asset["_source"], "down", transfer=True)
            errors.append(str(exc))
    raise OSError("; ".join(errors))


def _fetch_whole(item, version, part, dest, deadline, pinned_digest, quick_fail):
    source = item.get("_source")
    checksum = pinned_digest or item.get("digest") or ""
    if source:
        identity = checksum or f"{source}/{item['_tag']}/{item['name']}"
        key = hashlib.sha256(identity.encode()).hexdigest()
        dest = STAGING.with_name(STAGING.name + "_delta") / (key + ".dl")
        dest.parent.mkdir(parents=True, exist_ok=True)
        log_event("updater.download", "Загружаю полный архив с " + source, "info", {"name": item["name"]})
    try:
        _download_resumable(item["browser_download_url"], dest, int(item.get("size") or 0), deadline,
                            max_idle=1 if quick_fail else 6, timeout=12 if quick_fail else 60)
        _verify_download(dest, {**item, "digest": checksum})
        if source:
            if _zip_version(dest) != _norm(version):
                raise ValueError("Архив не содержит ожидаемую версию приложения")
            if not checksum:
                with zipfile.ZipFile(dest) as bundle:
                    if bundle.testzip() is not None:
                        raise ValueError("Архив повреждён")
        os.replace(dest, part)
    except (ValueError, zipfile.BadZipFile):
        dest.unlink(missing_ok=True)
        raise


def _ps_quote(value) -> str:
    """Экранировать значение для вставки внутрь одинарных кавычек PowerShell.

    В PS одинарная кавычка внутри '...' удваивается. Пути берутся из sys.executable,
    но имя пользователя может содержать апостроф (например O'Brien) — без экранирования
    такой путь разорвёт строку и сломает (в худшем случае — исказит) генерируемый скрипт.
    """
    return str(value).replace("'", "''")


def apply_update():
    """Запустить отделённый апдейтер. Вызвавший эндпоинт после этого должен завершить
    процесс, чтобы апдейтер смог заменить файлы и перезапустить приложение."""
    if not is_frozen():
        return {"ok": False, "error": "Обновление доступно только в собранной версии (.exe)"}
    if not (STAGED / OLD_EXE_NAME).is_file():
        return {"ok": False, "error": "Сначала скачайте обновление"}

    app_dir = _app_dir()
    import config_vault
    from data_layout import PENDING
    if (app_dir / PENDING).exists():
        return {"ok": False, "error": "Сначала завершите обслуживание данных"}
    try:
        config_vault.archive(app_dir)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": "Ошибка сохранения конфигураций: " + str(exc)}
    pid = os.getpid()
    guard = crash_guard.guard_pid() or pid          # сторож держит те же файлы в _internal, пока не вышел
    log_file = app_dir / "update.log"

    # PowerShell-апдейтер: ждёт выхода приложения, заменяет файлы и перезапускает exe
    # НАПРЯМУЮ. Раньше перезапуск шёл через run.bat с запросом UAC в фоне — в detached
    # без окна повышение прав молча проваливалось, и приложение не стартовало. Теперь
    # права даёт встроенный в exe манифест (uac_admin), а detached-хелпер и так наследует
    # админ-токен запущенного приложения. Ход пишем в update.log рядом с exe — для отладки.
    ps = f"""$ErrorActionPreference = 'Continue'
$app = '{_ps_quote(app_dir)}'
$staging = '{_ps_quote(STAGING)}'
$staged = '{_ps_quote(STAGED)}'
$backup = '{_ps_quote(BACKUP)}'
$log = '{_ps_quote(log_file)}'
function W($m) {{ "$(Get-Date -Format 'HH:mm:ss') $m" | Out-File -FilePath $log -Append -Encoding utf8 }}
W "=== apply: жду выхода приложения (pid {pid}) ==="
try {{ Wait-Process -Id {pid} -Timeout 60 }} catch {{}}
try {{ Wait-Process -Id {guard} -Timeout 30 }} catch {{}}
Start-Sleep -Seconds 1
$internal = Join-Path $app '_internal'
# бэкап держим рядом с данными (DATA_DIR\\.update\\backup), а НЕ в %TEMP%: он должен
# пережить сбой/убийство этого скрипта, чтобы приложение можно было восстановить.
# Снимаем прошлый (успешный) бэкап и создаём чистый.
Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $backup -Force | Out-Null

# бэкап текущих _internal и exe ПЕРЕМЕЩЕНИЕМ (быстро и обратимо) — чтобы при сбое
# копирования новой версии откатиться, а не остаться без рабочего приложения.
# Ждём освобождения файлов до $maxTries * $stepMs миллисекунд.
$exeNames = @('{EXE_NAME}', '{OLD_EXE_NAME}')
$maxTries = 30
$stepMs = 500
$ok = $true
for ($i = 0; $i -lt $maxTries; $i++) {{
    try {{
        if (Test-Path -LiteralPath $internal) {{
            Move-Item -LiteralPath $internal -Destination (Join-Path $backup '_internal') -Force -ErrorAction Stop
        }}
        foreach ($name in $exeNames) {{
            $f = Join-Path $app $name
            if (Test-Path -LiteralPath $f) {{ Move-Item -LiteralPath $f -Destination (Join-Path $backup $name) -Force -ErrorAction Stop }}
        }}
        break
    }} catch {{
        W "ожидание освобождения файлов: $_"
        Start-Sleep -Milliseconds $stepMs
        if ($i -eq ($maxTries - 1)) {{ $ok = $false; W "ОШИБКА: файлы не освободились за $($maxTries * $stepMs / 1000) c" }}
    }}
}}
if ($ok) {{
    try {{
        Copy-Item -Path (Join-Path $staged '*') -Destination $app -Recurse -Force -ErrorAction Stop
        W "файлы заменены"
    }} catch {{ W "ОШИБКА копирования: $_ — откатываюсь"; $ok = $false }}
}}
if (-not $ok) {{
    # откат: вернуть сохранённые _internal и exe на место
    if (Test-Path -LiteralPath (Join-Path $backup '_internal')) {{
        Remove-Item -LiteralPath $internal -Recurse -Force -ErrorAction SilentlyContinue
        Move-Item -LiteralPath (Join-Path $backup '_internal') -Destination $internal -Force -ErrorAction SilentlyContinue
    }}
    foreach ($name in $exeNames) {{
        $b = Join-Path $backup $name
        if (Test-Path -LiteralPath $b) {{
            Remove-Item -LiteralPath (Join-Path $app $name) -Force -ErrorAction SilentlyContinue
            Move-Item -LiteralPath $b -Destination (Join-Path $app $name) -Force -ErrorAction SilentlyContinue
        }}
    }}
    W "выполнен откат к предыдущей версии"
}}
$restarted = $false
$exe = $exeNames | ForEach-Object {{ Join-Path $app $_ }} | Where-Object {{ Test-Path -LiteralPath $_ }} | Select-Object -First 1
if ($exe) {{
    W "перезапуск $exe"
    try {{ Start-Process -FilePath $exe -WorkingDirectory $app -ErrorAction Stop; $restarted = $true }}
    catch {{ W "ОШИБКА перезапуска: $_" }}
}} else {{
    W "ОШИБКА: исполняемый файл не найден после обновления"
}}
# бэкап удаляем ТОЛЬКО при успешном обновлении И успешном перезапуске; иначе
# оставляем его на диске для ручного восстановления (путь пишем в лог).
if ($ok -and $restarted) {{
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
}} else {{
    W "бэкап предыдущей версии сохранён: $backup"
}}
Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
W "=== apply: готово ==="
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
"""
    helper = Path(tempfile.gettempdir()) / f"web_mvs_apply_{pid}.ps1"
    # UTF-8 с BOM — иначе PowerShell 5.1 неверно прочитает не-ASCII в путях
    helper.write_bytes(b"\xef\xbb\xbf" + ps.encode("utf-8"))

    CREATE_NEW_CONSOLE = 0x00000010
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_BREAKAWAY_FROM_JOB = 0x01000000
    # ВАЖНО: хелперу нужна СВОЯ консоль (CREATE_NEW_CONSOLE) — без консоли PowerShell-хост
    # молча не инициализируется и скрипт не выполняется (проверено: с DETACHED_PROCESS
    # хелпер не стартовал, update.log не появлялся). Окно прячем через -WindowStyle Hidden.
    # Своя консоль + новая группа также отвязывают хелпер от приложения, чтобы он пережил
    # его выход. CREATE_BREAKAWAY_FROM_JOB — на случай kill-on-close job; если job его не
    # разрешает (или job нет), CreateProcess падает с OSError → откатываемся без него.
    # абсолютный путь к powershell.exe (а не через PATH) — на случай PATH hijacking:
    # apply запускается с админ-токеном, подмена powershell в PATH дала бы выполнение
    # чужого кода. Если по каким-то причинам файла нет — откат на поиск по PATH.
    ps_exe = os.path.expandvars(r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe")
    if not os.path.isfile(ps_exe):
        ps_exe = "powershell"
    cmd = [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-WindowStyle", "Hidden", "-File", str(helper)]
    base = CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(cmd, creationflags=base | CREATE_BREAKAWAY_FROM_JOB, close_fds=True)
    except OSError:
        subprocess.Popen(cmd, creationflags=base, close_fds=True)

    log_event("updater.apply", "Запущен апдейтер; приложение завершается для замены файлов",
              "warn", {"helper": str(helper)})
    return {"ok": True}


_LOG_LINE = re.compile(r"^\ufeff?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")


def update_log_tail(since: float = 0.0, limit: int = 40) -> list:
    """Строки update.log (рядом с exe), записанные не раньше since (секунды Unix, местное время машины), без метки времени.
    Страница по ним показывает ход обновления (скачиваю… / ОШИБКА…): update.ps1 идёт минутами, а на скачивании и стопе приложения
    сама страница ничего не знает. Из исходников и без файла — пусто."""
    if not is_frozen():
        return []
    try:
        with open(_app_dir() / "update.log", "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536))
            raw = f.read()
    except OSError:
        return []
    out = []
    for line in raw.decode("utf-8", "replace").splitlines():
        m = _LOG_LINE.match(line.strip())
        if not m:
            continue
        try:
            ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except (ValueError, OverflowError):
            continue
        if ts >= since:
            out.append(m.group(2))
    return out[-max(1, int(limit)):]


# дополнения (сервисы рядом с приложением), которые update.ps1 умеет обновлять из того же релиза
ADDONS = [
    {"key": "cv", "title": "CV микроскопа (cv_service)", "dir": "cv_service", "marker": "detector.py", "heavy": True},
    {"key": "video", "title": "Видео-ролик микроскопа (video_service)", "dir": "video_service", "marker": "render.py", "heavy": False},
    {"key": "motion", "title": "CV RTSP / движение (motion_service)", "dir": "motion_service", "marker": "motion_engine.py", "heavy": False},
    {"key": "level", "title": "Уровень жидкости / YOLO (level_service)", "dir": "level_service", "marker": "seg_model.py", "heavy": True},
    {"key": "voice", "title": "Звуки камеры / PT-модель (voice_service)", "dir": "voice_service", "marker": "cls_model.py", "heavy": True},
]
_COMPONENT_KEYS = {"main"} | {a["key"] for a in ADDONS}


def components_info() -> dict:
    """Что можно обновить: основное приложение + дополнения (стоят ли рядом, какой версии) и прошлый выбор из update_choice.json."""
    items = [{"key": "main", "title": "Основное приложение (MaxVision)", "installed": True, "version": read_version(), "heavy": False}]
    for a in ADDONS:
        d = DATA_DIR / a["dir"]
        ver = ""
        try:
            ver = (d / "VERSION").read_text(encoding="utf-8").strip().lstrip("vV")
        except OSError:
            pass
        items.append({"key": a["key"], "title": a["title"], "installed": (d / a["marker"]).is_file(), "version": ver,
                      "venv": (d / ".venv" / "Scripts" / "python.exe").is_file(), "heavy": a["heavy"]})
    remembered = []
    try:
        data = json.loads((DATA_DIR / "update_choice.json").read_text(encoding="utf-8-sig"))
        remembered = [k for k in (data.get("components") or []) if k in _COMPONENT_KEYS]
    except (OSError, ValueError, AttributeError):
        pass
    return {"components": items, "remembered": remembered}


def parse_components(value) -> list:
    """'main,cv' -> ['main', 'cv'] (только известные ключи, без повторов); пусто -> []."""
    out = []
    for k in re.split(r"[,;\s]+", str(value or "")):
        k = k.strip().lower()
        if k in _COMPONENT_KEYS and k not in out:
            out.append(k)
    return out


def run_update_script(port: int = 8000, staged: bool = False, components=None, yes: bool = False, no_browser: bool = False) -> dict:
    """Запустить update.ps1 из папки установки (тот же апдейтер, что update.bat): он сам остановит приложение, заменит файлы из
    последнего релиза, запустит приложение и дождётся ответа (при сбое откатит). Здесь только отвязанный запуск: сам скрипт
    приложение останавливает — выходить из процесса тут не нужно. Приложение работает с правами админа (манифест exe), поэтому
    скрипт наследует админ-токен и UAC-окно не показывает."""
    if not is_frozen():
        return {"ok": False, "error": "Обновление доступно только в собранной версии (.exe)"}
    app_dir = _app_dir()
    script = app_dir / "update.ps1"
    if not script.is_file():
        return {"ok": False, "error": "update.ps1 не найден рядом с программой (%s)" % app_dir}
    # абсолютный путь к powershell.exe (не через PATH): запуск идёт с админ-токеном
    ps_exe = os.path.expandvars(r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe")
    if not os.path.isfile(ps_exe):
        ps_exe = "powershell"
    comps = parse_components(components) or ["main"]            # без выбора — как раньше, только основное приложение
    if staged and "main" not in comps:
        return {"ok": False, "error": "Скачанный архив — это основное приложение; отметьте его или обновляйте дополнения отдельно"}
    cmd = [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script),
           "-Root", str(app_dir), "-Port", str(int(port)), "-NoMenu", "-Components", ",".join(comps)]
    if yes:                                      # тяжёлую первую установку CV пользователь подтвердил на странице
        cmd.append("-Yes")
    # no_browser: после обновления не открывать новую вкладку — страница, с которой нажали, сама дождётся и перезагрузится.
    # Первое обновление идёт СТАРЫМ update.ps1 (он заменяется последним) — незнакомый ключ уронил бы запуск, поэтому передаём его, только если скрипт его знает
    no_browser_applied = False
    if no_browser:
        try:
            no_browser_applied = "NoBrowser" in script.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            pass
        if no_browser_applied:
            cmd.append("-NoBrowser")
    if staged:                                   # быстрый перезапуск: архив уже скачан в фоне — скрипт не качает, только распаковывает и меняет
        zp = staged_zip()
        if zp is None:
            return {"ok": False, "error": "Сначала скачайте обновление"}
        cmd += ["-ZipPath", str(zp)]
    CREATE_NEW_CONSOLE, CREATE_NEW_PROCESS_GROUP, CREATE_BREAKAWAY_FROM_JOB = 0x00000010, 0x00000200, 0x01000000
    base = CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP         # своя (скрытая) консоль + своя группа: скрипт переживёт выход приложения
    try:
        subprocess.Popen(cmd, creationflags=base | CREATE_BREAKAWAY_FROM_JOB, close_fds=True, cwd=str(app_dir))
    except OSError:                                              # job не разрешает breakaway (или job нет) — без него
        subprocess.Popen(cmd, creationflags=base, close_fds=True, cwd=str(app_dir))
    log_event("updater.run", "Запущен update.ps1 из папки установки" + ("; приложение будет остановлено и запущено заново" if "main" in comps else ""),
              "warn", {"script": str(script), "components": comps})
    if "main" in comps:                                          # мониторингу: закрытие приложения сейчас — ради обновления, не тревога
        try:
            import sysmon
            sysmon.note_update_restart()
        except Exception:
            pass
    return {"ok": True, "message": "обновление запущено", "components": comps, "restart": "main" in comps,
            "no_browser": no_browser_applied}
