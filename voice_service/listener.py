"""listener — звук камер: какие камеры слушать (спрашиваем сервис движения), ffmpeg на каждую, события в очередь.

Слушается камера, у которой в настройках КЗ стоит галочка «Звук» (вычисление kiln_sound); порог — из него же.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Callable, Optional

import numpy as np

import audio

log = logging.getLogger("voice")

STALL_S = 20.0                   # звука нет дольше — ffmpeg перезапускается
RETRY_MIN_S, RETRY_MAX_S = 5.0, 60.0
DEAF_S = 30.0                    # звука не было дольше — «слушаю с такого-то времени» начинается заново
# Модели учились на звуке камер с 16 кГц (выше 8 кГц ничего нет). Камера с 32 кГц (ИОП) сначала режется до 16 кГц, потом возвращается к audio.SR:
# картинка выходит такой же, как при обучении. Для камер с 16 кГц это то же, что было.
MODEL_SR = 16000
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))       # localhost — без системного прокси


def mask(text) -> str:
    """Логин и пароль из rtsp-адреса не должны попадать в журнал и на страницу."""
    out = re.sub(r"(?<=://)[^\n]*@", "***@", str(text))
    return re.sub(r"(?i)\b(password|passwd|pwd)=[^&\s'\"]+", r"\1=***", out)


def find_ffmpeg() -> Optional[str]:
    """VOICE_FFMPEG → ffmpeg из пакета imageio-ffmpeg (requirements.txt) → из PATH."""
    env = os.environ.get("VOICE_FFMPEG")
    if env:
        return env if Path(env).is_file() else None
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return shutil.which("ffmpeg")


def motion_cameras(url: str) -> list:
    """Камеры из настроек сервиса движения. Бросает, если он не отвечает."""
    with _opener.open(url.rstrip("/") + "/config", timeout=5) as r:
        return json.loads(r.read().decode("utf-8")).get("cameras") or []


def sound_cameras(cameras: list) -> dict:
    """{id: (адрес, порог, имя)} — камеры с включённой галочкой «Звук»."""
    out = {}
    for c in cameras:
        g = next((g for g in c.get("groups") or [] if g.get("type") == "kiln_sound"), None)
        if g and c.get("enabled", True) and c.get("url"):
            out[c["id"]] = (c["url"], float(g.get("threshold_db") or 30), c.get("name") or c["id"])
    return out


def build_cmd(ffmpeg: str, url: str) -> list:
    low = str(url).lower()
    if low.startswith(("rtsp://", "rtsps://")):
        src = ["-rtsp_transport", "tcp", "-timeout", "10000000", "-allowed_media_types", "audio"]     # картинку не тянем
    elif "://" in low:
        src = []
    else:
        src = ["-re"]            # файл читаем в реальном времени, как живой источник
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostats", *src, "-i", url, "-map", "0:a:0", "-vn",
            "-af", "aresample=async=1:first_pts=0,aresample=%d" % MODEL_SR, "-ac", "1", "-ar", str(audio.SR), "-c:a", "pcm_s16le",
            "-flush_packets", "1", "-f", "s16le", "pipe:1"]


_job = None


def _kill_with_parent(proc: subprocess.Popen):
    """Сервис убили (обновление, диспетчер задач) — Windows сама закрывает job и гасит ffmpeg."""
    global _job
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("IoInfo", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t),
                        ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _job is None:
            job = k32.CreateJobObjectW(None, None)
            info = Extended()
            info.Basic.LimitFlags = 0x2000                  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not job or not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            _job = job
        if not k32.AssignProcessToJobObject(_job, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
    except Exception as e:  # noqa: BLE001 — слушать важнее подстраховки
        log.warning("ffmpeg не привязан к сервису (%s)", e)


class Listener(threading.Thread):
    """Держит ffmpeg со звуком одной камеры и кормит детектор; после обрыва перезапускает."""

    def __init__(self, cid: str, url: str, threshold: float, name: str, ffmpeg: str, emit: Callable, stall_s: float = STALL_S):
        super().__init__(daemon=True, name="listen-" + cid)
        self.cid, self.url, self.title, self.ffmpeg, self.emit, self.stall_s = cid, url, name, ffmpeg, emit, stall_s
        self.detector = audio.Detector(threshold)
        self.error = ""
        self._last = 0.0                     # monotonic последнего куска звука
        self._heard = 0.0                    # monotonic последнего куска, переживает перезапуск ffmpeg
        self.heard_since = 0.0               # время, с которого звук идёт без перерывов дольше DEAF_S
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    @property
    def alive_sound(self) -> bool:
        return self.is_alive() and self._last > 0 and time.monotonic() - self._last < 5.0

    def _read(self, pipe):
        need = audio.SR // 10 * 2            # 0,1 с
        buf = b""
        while True:
            chunk = pipe.read(need - len(buf))
            if not chunk:
                return
            buf += chunk
            if len(buf) < need:
                continue
            x = np.frombuffer(buf, dtype="<i2").astype(np.float32) / 32768.0
            buf = b""
            self._last, self.error = time.monotonic(), ""
            if not self._heard or self._last - self._heard > DEAF_S:
                self.heard_since = time.time()
            self._heard = self._last
            try:
                for e in self.detector.feed(x):
                    # время события — «сейчас» минус то, сколько звука прошло с его начала
                    at = e.pop("at_s")
                    ts = time.time() - (self.detector.seconds - at)
                    for p in e.get("parts") or []:
                        p["ts"] = ts + (p.pop("at_s") - at)
                    self.emit({**e, "ts": ts, "camera": self.cid, "camera_name": self.title})
            except Exception:  # noqa: BLE001 — сбой разбора не должен останавливать приём звука
                log.exception("[%s] сбой разбора звука", self.cid)
                self.detector.restart()

    def _run_once(self) -> bool:
        self.detector.restart()
        self._last = 0.0
        proc = subprocess.Popen(build_cmd(self.ffmpeg, self.url), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _kill_with_parent(proc)
        tail: deque = deque(maxlen=3)
        readers = [threading.Thread(target=self._read, args=(proc.stdout,), daemon=True),
                   threading.Thread(target=lambda: [tail.append(mask(x.decode("utf-8", "replace").strip())) for x in iter(proc.stderr.readline, b"")],
                                    daemon=True)]
        for r in readers:
            r.start()
        started, stalled = time.monotonic(), False
        try:
            while proc.poll() is None and not self._halt.wait(0.5):
                if time.monotonic() - (self._last or started) > self.stall_s:
                    stalled = True
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    pass
            for r in readers:
                r.join(2)
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
        if not self._halt.is_set():
            self.error = ("звука нет %d с" % int(self.stall_s)) if stalled else (" · ".join(list(tail)[-2:]) or "поток звука оборвался")[:300]
        return self._last > 0

    def run(self):
        delay, said = RETRY_MIN_S, None
        while not self._halt.is_set():
            t0 = time.monotonic()
            try:
                got = self._run_once()
            except Exception as e:  # noqa: BLE001 — поток не должен умирать молча
                got, self.error = False, mask("звук не запустился: %s" % e)
            self._last = 0.0
            if self._halt.is_set():
                break
            if got and time.monotonic() - t0 > RETRY_MAX_S:
                delay, said = RETRY_MIN_S, None
            if self.error != said:
                said = self.error
                log.warning("[%s] звук камеры прервался: %s", self.cid, self.error)
            self._halt.wait(delay)
            delay = min(delay * 2, RETRY_MAX_S)

    def snapshot(self) -> dict:
        d, ok = self.detector, self.alive_sound
        state = "нет звука" if not ok else "копится фон" if d.listening else "слушаю"
        return {"id": self.cid, "name": self.title, "ok": ok, "state": state, "threshold_db": d.threshold, "heard_since": round(self.heard_since, 1) if ok else None,
                "level_db": round(d.rel, 1) if ok and d.rel is not None else None, "silent_s": round(d.silent_s, 1) if ok else 0.0, "error": "" if ok else (self.error or "подключаюсь")}


class Hub:
    """Слушатели камер и разбор событий моделью (в одном потоке: модель считает по одной картинке)."""

    def __init__(self, cameras: Callable[[], list], classify: Callable[[dict], None], ffmpeg: Callable[[], Optional[str]] = find_ffmpeg,
                 tick_s: float = 5.0, beat: Optional[Callable[[list], None]] = None, idle: Optional[Callable[[], None]] = None):
        self.cameras, self.classify, self.ffmpeg, self.tick_s = cameras, classify, ffmpeg, tick_s
        self.beat = beat                     # каждый тик: состояния камер — отметить, где звук принимается
        self.idle = idle                     # каждые 0,5 с в потоке разбора: событиям двух микрофонов пора решиться (kilns.py)
        self.listeners: dict[str, Listener] = {}
        self.error = ""
        self._queue: queue.Queue = queue.Queue(maxsize=100)
        self._lock = threading.RLock()
        self._halt = threading.Event()
        self._threads: list = []

    def _emit(self, event: dict):
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            log.warning("модель не успевает: событие пропущено")

    def sync(self):
        try:
            wanted = sound_cameras(self.cameras())
        except Exception as e:  # noqa: BLE001 — нет связи с КЗ: слушаем то, что слушали
            self.error = mask("сервис движения не отвечает: %s" % e)
            return
        exe = self.ffmpeg() if wanted else None
        self.error = "" if exe or not wanted else "нет ffmpeg — запустите voice_service\\setup.bat"
        if not exe:
            wanted = {}
        with self._lock:
            if self._halt.is_set():
                return
            self._stop([c for c, x in self.listeners.items() if c not in wanted or x.url != wanted[c][0] or not x.is_alive()])
            for cid, (url, thr, name) in wanted.items():
                x = self.listeners.get(cid)
                if x:
                    x.detector.threshold, x.title = thr, name
                    continue
                x = self.listeners[cid] = Listener(cid, url, thr, name, exe, self._emit)
                x.start()
                log.info("[%s] слушаю звук камеры: %s", cid, mask(url))

    def _stop(self, cids: list):
        gone = [self.listeners.pop(c) for c in cids if c in self.listeners]
        for x in gone:
            x.stop()
        for x in gone:
            x.join(10)
            log.info("[%s] звук камеры больше не слушаю", x.cid)

    def states(self) -> list:
        with self._lock:
            return [x.snapshot() for x in self.listeners.values()]

    def _watch(self):
        while not self._halt.is_set():
            try:
                self.sync()
                if self.beat:
                    self.beat(self.states())
            except Exception as e:  # noqa: BLE001
                log.warning("сбой присмотра за камерами: %s", mask(e))
            self._halt.wait(self.tick_s)

    def _idle(self):
        if self.idle:
            try:
                self.idle()
            except Exception:  # noqa: BLE001
                log.exception("сбой объединения микрофонов")

    def _work(self):
        while not self._halt.is_set():
            try:
                event = self._queue.get(timeout=0.5)
            except queue.Empty:
                self._idle()
                continue
            self._idle()
            try:
                self.classify(event)
            except Exception:  # noqa: BLE001
                log.exception("событие не разобрано")

    def start(self):
        self._halt.clear()
        self._threads = [threading.Thread(target=f, daemon=True, name=n) for f, n in ((self._watch, "voice-watch"), (self._work, "voice-model"))]
        for t in self._threads:
            t.start()

    def shutdown(self):
        self._halt.set()
        for t in self._threads:
            t.join(10)
        with self._lock:
            self._stop(list(self.listeners))
