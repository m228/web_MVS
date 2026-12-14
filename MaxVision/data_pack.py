"""data_pack — «Сбор данных» из колонки «Звук»: всё для разбора распознавания звуков одним ZIP.

В архиве: распознанные звуки (CSV из Voice_Service), звук камер с галочкой «Звук» за выбранный период, уровень звука по секундам,
настройки без логинов и паролей, журналы, info.json со списком взятого и того, что взять не удалось; по галочкам — видеоклипы и
модель .pt. Собирается в фоне (один сборщик за раз) в <данные>\\export; хранятся два последних архива.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable, Optional

import motion_client
import voice_client

PERIODS = (1, 3, 0)                     # суток; 0 — всё, что есть на диске
DEFAULT_DAYS = 3
KEEP_ZIPS = 2
MIN_FREE_BYTES = 3 << 30                # столько должно остаться на диске после сборки: ниже 2 ГБ встаёт запись камер
CHUNK = 1 << 20
SEGMENT_S = 600                         # кусок записи начался раньше границы периода, но заходит в него
ZIP_RE = re.compile(r"^datapack_\d{8}_\d{6}\.zip$")
AUDIO_RE = re.compile(r"^(\d{8}_\d{6})_audio\.mka$")
VIDEO_RE = re.compile(r"^(\d{8}_\d{6})(?:_full|_kept|_clip)?\.mkv$")
RAW_RE = re.compile(r"^\d{8}_\d{6}\.mkv$")
SECRET_KEY_RE = re.compile(r"(?i)pass|pwd|login|user|token|secret|api_?key")


def mask(text: str) -> str:
    """Логин и пароль из rtsp-адреса или параметра адреса не должны уехать в архив. Режем с запасом — до последней «@» строки."""
    out = re.sub(r"(?<=://)[^\n]*@", "***@", str(text))
    return re.sub(r"(?i)\b(password|passwd|pwd|token)=[^&\s'\"]+", r"\1=***", out)


def clean(value, key: str = ""):
    """Настройки без секретов: поля с паролем/логином/токеном — «***», в строках вырезаются логины из адресов."""
    if isinstance(value, dict):
        return {k: clean(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v, key) for v in value]
    if value not in (None, "") and not isinstance(value, bool) and SECRET_KEY_RE.search(key):
        return "***"
    return mask(value) if isinstance(value, str) else value


def sound_cameras(cfg: dict) -> list:
    """[(id, имя, порог)] камер с галочкой «Звук»."""
    out = []
    for c in cfg.get("cameras") or []:
        g = next((g for g in c.get("groups") or [] if g.get("type") == "kiln_sound"), None)
        if g:
            out.append((c["id"], c.get("name") or c["id"], g.get("threshold_db")))
    return out


def _started(name: str) -> Optional[float]:
    try:
        return time.mktime(time.strptime(name[:15], "%Y%m%d_%H%M%S"))
    except (ValueError, OverflowError):
        return None


def pick_files(folder: Path, since: float, video: bool, recording: bool) -> list:
    """Файлы записи одной камеры за период: звук всегда, видео — по галочке. Самый новый неразобранный кусок идущей записи
    ещё пишется — его не берём."""
    try:
        files = sorted(p for p in Path(folder).iterdir() if p.is_file())
    except OSError:
        return []
    raw = [p.name for p in files if RAW_RE.match(p.name)]
    writing = raw[-1] if recording and raw else None
    out = []
    for p in files:
        m = AUDIO_RE.match(p.name) or (VIDEO_RE.match(p.name) if video else None)
        if not m or p.name == writing:
            continue
        t = _started(p.name)
        if t is not None and t + SEGMENT_S >= since:
            out.append(p)
    return out


class _Cancelled(Exception):
    pass


class Collector:
    def __init__(self, data_dir: Path, motion_url: Callable[[], str], voice_url: Callable[[], str], version: Callable[[], str] = lambda: ""):
        self.data_dir = Path(data_dir)
        self.out_dir = self.data_dir / "export"
        self.motion_url, self.voice_url, self.version = motion_url, voice_url, version
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._s = {"state": "idle", "step": "", "done_bytes": 0, "total_bytes": 0, "error": "", "warnings": [], "file": "", "size": 0}

    # --- управление ---
    def status(self) -> dict:
        with self._lock:
            s = dict(self._s, warnings=list(self._s["warnings"]))
        if s["state"] != "running":                              # после перезапуска программы показываем последний готовый архив
            done = self.latest()
            if s["state"] == "idle" and done:
                s.update(state="done", file=done.name, size=done.stat().st_size)
            elif s["state"] == "done" and not (self.out_dir / s["file"]).is_file():
                s.update(state="idle", file="", size=0)
        total = s["total_bytes"]
        s["percent"] = 100 if s["state"] == "done" else (min(99, int(100 * s["done_bytes"] / total)) if total else 0)
        s["folder"] = str(self.out_dir)
        return s

    def start(self, days=DEFAULT_DAYS, video: bool = False, model: bool = False) -> dict:
        try:
            days = int(days)
        except (TypeError, ValueError):
            return {"error": "период — 1, 3 или 0 (всё)"}
        if days not in PERIODS:
            return {"error": "период — 1, 3 или 0 (всё)"}
        return self._launch((days, bool(video), bool(model)))

    def _launch(self, args):
        with self._lock:
            if self._s["state"] == "running":
                return {"error": "сбор уже идёт"}
            self._cancel.clear()
            self._s = {"state": "running", "step": "готовлю список", "done_bytes": 0, "total_bytes": 0, "error": "", "warnings": [], "file": "", "size": 0}
            self._thread = threading.Thread(target=self._run, args=args, daemon=True, name="datapack")
            self._thread.start()
        return self.status()

    def cancel(self) -> dict:
        self._cancel.set()
        return self.status()

    def join(self, timeout: float = 60.0):
        if self._thread:
            self._thread.join(timeout)

    def latest(self) -> Optional[Path]:
        zips = self._zips()
        return zips[-1] if zips else None

    def file(self, name: str) -> Optional[Path]:
        p = self.out_dir / name
        return p if ZIP_RE.match(name or "") and p.is_file() else None

    def _zips(self) -> list:
        try:
            return sorted(p for p in self.out_dir.iterdir() if ZIP_RE.match(p.name))
        except OSError:
            return []

    # --- сборка ---
    def _set(self, **kw):
        with self._lock:
            self._s.update(kw)

    def _warn(self, text: str):
        with self._lock:
            self._s["warnings"].append(mask(text))

    def _check(self):
        if self._cancel.is_set():
            raise _Cancelled()

    def _run(self, days: int, video: bool, model: bool):
        part = None
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            for old in self.out_dir.glob("datapack_*.part"):       # остатки сборки, прерванной выключением
                old.unlink()
            name = time.strftime("datapack_%Y%m%d_%H%M%S.zip")
            part = self.out_dir / (name + ".part")
            self._build(part, days, video, model)
            self._check()
            final = self.out_dir / name
            part.replace(final)
            for old in self._zips()[:-KEEP_ZIPS]:
                try:
                    old.unlink()
                except OSError:
                    pass                                          # старый архив сейчас скачивают
            self._set(state="done", step="готово", file=name, size=final.stat().st_size)
        except _Cancelled:
            self._set(state="cancelled", step="сбор отменён")
        except Exception as e:  # noqa: BLE001 — причина должна дойти до экрана
            self._set(state="error", step="", error=mask(e)[:300])
        finally:
            if part is not None and part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass

    def _plan(self, cfg: dict, rec: dict, since: float, days: int, video: bool, model: bool) -> list:
        """[(путь в архиве, файл)] — всё крупное, по нему считается полоса."""
        items = []
        cams = sound_cameras(cfg)
        if not cams:
            self._warn("нет камер с галочкой «Звук» (или сервис движения не отвечает) — звук не взят")
        for cid, title, _ in cams:
            info = (rec.get("cameras") or {}).get(cid) or {}
            folder = info.get("folder")
            if not folder:
                self._warn("камера %s: не знаю папку записи — звук не взят" % title)
                continue
            found = pick_files(Path(folder), since, video, bool(info.get("on")))
            if not any(AUDIO_RE.match(p.name) for p in found):
                hint = " (при «хранить всё» звук лежит внутри видео — отметьте «видеоклипы»)" if info.get("keep") == "all" and not video else ""
                self._warn("камера %s: звуковых файлов за период нет%s" % (title, hint))
            items += [("%s/%s/%s" % ("audio" if AUDIO_RE.match(p.name) else "video", Path(folder).name, p.name), p) for p in found]
        if model:
            mdir = self.data_dir / "voice_service" / "model"
            current = (voice_client.models(self.voice_url()) or {}).get("current")
            path = mdir / Path(str(current)).name if current else None
            if path and path.is_file():
                items.append(("model/" + path.name, path))
            else:
                self._warn("файл модели не найден — не взят")
        return items

    def _build(self, target: Path, days: int, video: bool, model: bool):
        now = time.time()
        since = now - days * 86400 if days else 0.0
        murl, vurl = self.motion_url(), self.voice_url()
        cfg = motion_client.get_config(murl)
        if "error" in cfg:
            self._warn("настройки КЗ: " + cfg["error"])
            cfg = {}
        rec = motion_client.video_rec(murl)
        if "error" in rec:
            self._warn("запись камер: " + rec["error"])
            rec = {}
        items = self._plan(cfg, rec, since, days, video, model)
        sizes = []
        for _, p in items:
            try:
                sizes.append(p.stat().st_size)
            except OSError:
                sizes.append(0)
        total = sum(sizes)
        free = shutil.disk_usage(str(self.out_dir)).free
        if total + MIN_FREE_BYTES > free:
            raise RuntimeError("мало места на диске: нужно %.1f ГБ и ещё %d ГБ запаса, свободно %.1f ГБ — выберите период короче или без видео"
                               % (total / (1 << 30), MIN_FREE_BYTES >> 30, free / (1 << 30)))
        self._set(total_bytes=total)
        taken = []
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            def text(arc: str, data):
                z.writestr(arc, data)
                taken.append(arc)

            self._set(step="распознанные звуки и настройки")
            csv = voice_client.events_csv(vurl, timeout=120.0)
            if csv is None:
                self._warn("Voice_Service не отвечает — списка распознанных звуков в архиве нет")
            else:
                text("voice_events.csv", csv)
            if cfg:
                text("config/motion_config.json", json.dumps(clean(cfg), ensure_ascii=False, indent=1))
            if rec:
                text("config/video_rec.json", json.dumps(clean(rec), ensure_ascii=False, indent=1))
            for cid, title, _ in sound_cameras(cfg):
                self._check()
                data = motion_client.sound_csv(murl, cid, days * 86400 if days else 0)
                if data is None:
                    self._warn("камера %s: уровень звука по секундам не получен (обновите сервис движения)" % title)
                else:
                    text("sound_level/%s.csv" % re.sub(r"[^\w.-]", "_", cid), data)
            for arc, p in (("logs/voice_service.log", self.data_dir / "voice_service" / "service.log"),
                           ("logs/voice_service.log.1", self.data_dir / "voice_service" / "service.log.1")):
                if p.is_file():
                    try:
                        text(arc, mask(p.read_bytes().decode("utf-8", "replace")))
                    except OSError as e:
                        self._warn("журнал %s не прочитан: %s" % (p.name, e))
                elif not arc.endswith(".1"):
                    self._warn("журнала Voice_Service нет")
            logs = motion_client.logs(murl, 1000)
            if "error" not in logs:
                text("logs/motion_service.json", json.dumps(clean(logs), ensure_ascii=False, indent=1))

            self._set(step="звук и файлы")
            done = 0
            for (arc, p), size in zip(items, sizes):
                self._check()
                try:
                    with open(p, "rb") as src:                     # сначала открываем: удалённый лимитом файл не оставит пустышку
                        info = zipfile.ZipInfo.from_file(p, arc)
                        info.compress_type = zipfile.ZIP_STORED    # звук, видео и модель не сжимаются — не тратим процессор камер
                        with z.open(info, "w", force_zip64=True) as dst:
                            while True:
                                self._check()
                                block = src.read(CHUNK)
                                if not block:
                                    break
                                dst.write(block)
                                with self._lock:
                                    self._s["done_bytes"] = min(total, self._s["done_bytes"] + len(block))
                    taken.append(arc)
                except FileNotFoundError:
                    self._warn("%s удалён, пока шёл сбор" % p.name)
                done += size
                self._set(done_bytes=min(total, done))

            health = voice_client.health(vurl, timeout=3.0)
            state = voice_client.state(vurl)
            audio = [a for a in taken if a.startswith("audio/")]
            text("info.json", json.dumps({
                "made": time.strftime("%Y-%m-%d %H:%M:%S"), "app_version": self.version(), "days": days or "всё", "video": video, "model_file": model,
                "voice": clean({"health": health, "model": state.get("model"), "cameras": state.get("cameras")}),
                "sound_cameras": [{"id": c, "name": n, "threshold_db": t} for c, n, t in sound_cameras(cfg)],
                "audio_files": len(audio), "audio_first": min((a.rsplit("/", 1)[1] for a in audio), default=""),
                "audio_last": max((a.rsplit("/", 1)[1] for a in audio), default=""),
                "warnings": self.status()["warnings"], "files": taken}, ensure_ascii=False, indent=1))
