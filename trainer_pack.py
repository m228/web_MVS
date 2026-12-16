"""Учебный набор тренажёра: список роликов с размером и sha256, проверка на месте, докачка недостающего.

Набор качается ОДИН раз и лежит в DATA_DIR/data/training_pack (рядом с exe, обновление программы эту папку не трогает).
При открытии тренажёра файлы сверяются с манифестом: размер совпал и хэш совпал, значит ролик годен и не качается.
Нет файла или он битый (удалили, оборвалась загрузка, подменили), докачивается только он.

Только стандартная библиотека. Манифест: page/static/trainer-pack.json (делает scripts/make_trainer_manifest.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import update_http
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote, urlsplit

GITEA_PACK = update_http.GATEWAY + "/assets/trainer-pack/"
GITHUB_PACK = "https://github.com/m228/web_MVS/releases/download/trainer-pack/"

CHUNK = 256 * 1024
TIMEOUT = 30.0
VERIFIED = ".verified.json"       # кэш проверки: имя -> [размер, mtime_ns, sha256], чтобы не считать хэши заново при каждом открытии
LOCAL = ("127.0.0.1", "localhost", "::1")


def load_manifest(path: Path) -> dict:
    """Манифест набора; нет файла или он испорчен: пустой (тренажёр работает с тем, что уже лежит)."""
    try:
        m = json.loads(Path(path).read_text(encoding="utf-8"))
        files = {n: v for n, v in (m.get("files") or {}).items() if isinstance(v, dict) and int(v.get("size", 0)) > 0 and len(str(v.get("sha256", ""))) == 64}
        return {"base_url": str(m.get("base_url") or ""), "files": files}
    except (OSError, ValueError, TypeError):
        return {"base_url": "", "files": {}}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _cache_load(pack_dir: Path) -> dict:
    try:
        return json.loads((pack_dir / VERIFIED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _cache_save(pack_dir: Path, cache: dict) -> None:
    try:
        (pack_dir / VERIFIED).write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass                      # кэш не обязателен: в худшем случае хэш посчитается снова


def check(pack_dir: Path, manifest: dict, names) -> dict:
    """{имя: 'ok' | 'missing' | 'bad'}. Размер не тот: bad без хэша. Размер тот: хэш (из кэша, если файл не менялся).
    Файла нет в манифесте: годится любой лежащий (набор, собранный вручную)."""
    pack_dir = Path(pack_dir)
    files = manifest.get("files") or {}
    cache = _cache_load(pack_dir)
    new = dict(cache)
    out = {}
    for n in names:
        p = pack_dir / n
        try:
            st = p.stat()
        except OSError:
            out[n] = "missing"
            continue
        want = files.get(n)
        if want is None:
            out[n] = "ok"
            continue
        if st.st_size != int(want["size"]):
            out[n] = "bad"
            continue
        c = cache.get(n)
        if not (isinstance(c, list) and c[:2] == [st.st_size, st.st_mtime_ns]):
            c = [st.st_size, st.st_mtime_ns, sha256_file(p)]
            new[n] = c
        out[n] = "ok" if c[2] == want["sha256"] else "bad"
    if new != cache:
        _cache_save(pack_dir, new)
    return out


def url_for(manifest: dict, name: str, override: str = "") -> str:
    base = (override or manifest.get("base_url") or "").strip()
    if not base:
        raise ValueError("в манифесте нет адреса набора")
    parts = urlsplit(base)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOCAL):
        raise ValueError("набор берётся только по https")
    return base.rstrip("/") + "/" + quote(name)


def download_one(url: str, dest: Path, size: int, sha256: str, progress: Optional[Callable[[int], None]] = None,
                 opener: Optional[Callable] = None) -> None:
    """Скачать в .part, сверить размер и sha256, потом заменить файл целиком. Битый файл на место не попадает."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    got = 0
    deadline = time.monotonic() + max(180, size / 8192)
    try:
        with (opener or update_http.urlopen)(url, timeout=TIMEOUT) as r, open(part, "wb") as f:
            while True:
                b = (getattr(r, "read1", None) or r.read)(CHUNK)
                if not b:
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError("истекло время скачивания файла")
                got += len(b)
                if got > size:
                    raise ValueError("файл больше, чем в манифесте")
                f.write(b)
                h.update(b)
                if progress:
                    progress(len(b))
        if got != size:
            raise ValueError("скачано %d из %d байт" % (got, size))
        if h.hexdigest() != sha256:
            raise ValueError("контрольная сумма не совпала")
        os.replace(part, dest)
    finally:
        try:
            part.unlink()
        except OSError:
            pass


class Downloader:
    """Одна загрузка за раз, в фоне. Состояние для страницы: идёт ли, какой файл, сколько байт, ошибки."""

    def __init__(self, pack_dir: Path, manifest: dict, override_url: str = "", opener: Optional[Callable] = None):
        self.pack_dir = Path(pack_dir)
        self.manifest = manifest
        self.override = override_url
        self.opener = opener
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.state = {"running": False, "file": "", "done": 0, "total": 0, "errors": {}, "finished": 0.0}

    def status(self) -> dict:
        with self._lock:
            return dict(self.state, errors=dict(self.state["errors"]))

    def start(self, names, wait: bool = False) -> dict:
        """Скачать из names только то, чего нет или что битое. Возвращает состояние; ValueError, если уже идёт."""
        files = self.manifest.get("files") or {}
        unknown = [n for n in names if n not in files]
        if unknown:
            raise ValueError("нет в манифесте: " + ", ".join(sorted(unknown)))
        with self._lock:
            if self.state["running"]:
                raise ValueError("загрузка уже идёт")
            self.state = {"running": True, "file": "", "done": 0, "total": 0, "errors": {}, "finished": 0.0}
        state = check(self.pack_dir, self.manifest, names)
        todo = [n for n in names if state[n] != "ok"]
        with self._lock:
            self.state["total"] = sum(int(files[n]["size"]) for n in todo)
            if not todo:
                self.state.update(running=False, finished=time.time())
                return dict(self.state)
        self._thread = threading.Thread(target=self._run, args=(todo,), daemon=True, name="trainer-pack")
        self._thread.start()
        if wait:
            self._thread.join()
        return self.status()

    def _progress(self, n: int) -> None:
        with self._lock:
            self.state["done"] += n

    def _run(self, todo) -> None:
        files = self.manifest["files"]
        for n in todo:
            with self._lock:
                self.state["file"] = n
            try:
                url = url_for(self.manifest, n, self.override)
                urls = [url]
                if not self.override and url.startswith(GITEA_PACK):
                    urls.append(url_for(self.manifest, n, GITHUB_PACK))
                with self._lock:
                    done_before = self.state["done"]
                for index, address in enumerate(urls):
                    with self._lock:
                        self.state["source"] = urlsplit(address).hostname
                    try:
                        download_one(address, self.pack_dir / n, int(files[n]["size"]), files[n]["sha256"], self._progress, self.opener)
                        break
                    except Exception:
                        with self._lock:
                            self.state["done"] = done_before
                        if index + 1 == len(urls):
                            raise
            except Exception as e:                       # сеть, обрыв, хэш: файл остаётся недокачанным, остальные пробуем дальше
                with self._lock:
                    self.state["errors"][n] = str(e) or e.__class__.__name__
        with self._lock:
            self.state.update(running=False, file="", finished=time.time())
