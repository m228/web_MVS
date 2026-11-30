"""Лёгкий показ в мультипросмотре: небольшой кадр камеры раз в несколько секунд вместо живого потока.

Браузер держит не больше шести соединений с программой, поэтому запрос кадра НИКОГДА не ждёт камеру: отдаётся то, что уже есть,
а свежий кадр добывается фоном (не больше двух одновременно). Откуда берётся кадр, по порядку — от дешёвого к дорогому:

  1. приложение уже держит камеру — последний кадр захвата;
  2. камеру держит сервис КЗ и кадр свежий — его кадр;
  3. снимок самой камерой по HTTP (Dahua / Hikvision): кодирует камера, этому ПК почти даром;
  4. один кадр из RTSP отдельным процессом (scan_grab) — не чаще раза в 30 секунд.

Неверный пароль на снимке по HTTP камеры считают попытками подбора и блокируют вход, поэтому после отказа в доступе к этой камере
по HTTP не обращаемся 10 минут.
"""
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from logger import log_event

FRESH_S = 4.5                 # моложе — новый кадр не добываем
STALE_S = 60.0                # старше — не показываем: лучше «нет кадра», чем давняя картинка под видом свежей
GRAB_EVERY_S = 30.0
FAIL_BACKOFF_S = 30.0
AUTH_BACKOFF_S = 600.0
MOTION_MAX_AGE_S = 10.0
HTTP_TIMEOUT_S = 4.0
MAX_BYTES = 8 * 1024 * 1024
WORKERS = 2


class AuthError(Exception):
    """Камера не приняла логин и пароль."""


def snapshot_paths(rtsp_url: str) -> list:
    """Адреса снимка по HTTP, начиная с подходящего производителю (угадывается по пути RTSP)."""
    parsed = urllib.parse.urlparse(rtsp_url or "")
    query = urllib.parse.parse_qs(parsed.query)
    hik = re.search(r"/Streaming/Channels/(\d+?)0\d", parsed.path or "", re.IGNORECASE)
    try:
        channel = int(hik.group(1)) if hik else int((query.get("channel") or ["1"])[0])
    except ValueError:
        channel = 1
    dahua = "/cgi-bin/snapshot.cgi?channel=%d" % channel
    hikvision = "/ISAPI/Streaming/channels/%d01/picture" % channel
    return [hikvision, dahua] if hik else [dahua, hikvision]


def http_snapshot(rtsp_url: str, path: str, timeout: float = HTTP_TIMEOUT_S):
    """JPEG от самой камеры или None (нет такого адреса / не картинка). AuthError — не тот пароль."""
    parsed = urllib.parse.urlparse(rtsp_url or "")
    host = parsed.hostname
    if not host or not parsed.username:
        return None
    user = urllib.parse.unquote(parsed.username)
    password = urllib.parse.unquote(parsed.password or "")
    base = "http://%s" % host
    manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    manager.add_password(None, base, user, password)
    # ProxyHandler({}) — камера в локальной сети: через системный прокси запрос повисает
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPDigestAuthHandler(manager),
                                         urllib.request.HTTPBasicAuthHandler(manager))
    try:
        with opener.open(base + path, timeout=timeout) as response:
            data = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise AuthError(str(error.code))
        return None
    return data if data[:2] == b"\xff\xd8" and len(data) <= MAX_BYTES else None


def encode(frame, width: int):
    """Кадр BGR -> уменьшенный JPEG или None."""
    import cv2
    h, w = frame.shape[:2]
    if width and w > width:
        frame = cv2.resize(frame, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return buf.tobytes() if ok else None


def reshape(jpeg: bytes, width: int, zoom=None):
    """Чужой JPEG -> нужной ширины, с цифровым зумом ячейки (разметка КЗ рисуется по нему)."""
    import cv2
    import numpy as np
    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        return None
    if zoom is not None:
        frame = zoom(frame)
    return encode(frame, width)


class _Entry:
    __slots__ = ("jpeg", "taken", "source", "pending", "next_try", "next_grab", "auth_until", "path", "width")

    def __init__(self):
        self.jpeg, self.taken, self.source = None, 0.0, ""
        self.pending = False
        self.next_try = self.next_grab = self.auth_until = 0.0
        self.path = None                    # адрес снимка, который уже сработал у этой камеры
        self.width = 640


class Previews:
    def __init__(self, workers_fn, cameras_fn, motion_state_fn, motion_shot_fn, grab_fn,
                 http_fn=http_snapshot, clock=time.monotonic, start_threads=True):
        self._workers_fn, self._cameras_fn = workers_fn, cameras_fn
        self._motion_state_fn, self._motion_shot_fn = motion_state_fn, motion_shot_fn
        self._grab_fn, self._http_fn, self._clock = grab_fn, http_fn, clock
        self._entries: dict = {}
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._motion = (-1e9, {})
        self._threads = start_threads
        self._started = False

    def get(self, serial: str, width: int = 640):
        """(jpeg или None, возраст кадра в секундах, источник). Камеру не ждёт."""
        width = max(160, min(1920, int(width or 640)))
        now = self._clock()
        with self._lock:
            entry = self._entries.setdefault(serial, _Entry())
            entry.width = width
        worker = self._workers_fn().get(serial)
        frame = getattr(worker, "last_frame", None)
        if frame is not None:                                   # приложение держит камеру — это дёшево и свежо
            frame = frame.copy()
            jpeg = encode(worker._apply_digital_zoom(frame), width)
            if jpeg:
                entry.jpeg, entry.taken, entry.source = jpeg, now, "app"
                return jpeg, 0.0, "app"
        if not entry.pending and now - entry.taken >= FRESH_S and now >= entry.next_try:
            entry.pending = True
            self._queue.put(serial)
            self._ensure_threads()
        age = now - entry.taken
        if entry.jpeg is None or age > STALE_S:
            return None, age, entry.source
        return entry.jpeg, age, entry.source

    def _ensure_threads(self):
        if not self._threads or self._started:
            return
        self._started = True
        for i in range(WORKERS):
            threading.Thread(target=self._loop, name="preview-%d" % i, daemon=True).start()

    def _loop(self):
        while True:
            self.refresh(self._queue.get())

    def _url(self, serial: str):
        worker = self._workers_fn().get(serial)
        url = getattr(worker, "rtsp_url", None)
        if url:
            return url
        for item in self._cameras_fn():
            if item.get("serial") == serial:
                return item.get("url")
        return None

    def _motion_alive(self, serial: str) -> bool:
        now = self._clock()
        taken, state = self._motion
        if now - taken > 3.0:
            state = self._motion_state_fn() or {}
            self._motion = (now, state)
        cams = state.get("cameras") if isinstance(state, dict) else None
        if isinstance(cams, dict):
            cam = cams.get(serial)
        else:
            cam = next((c for c in cams or [] if c.get("id") == serial), None)
        age = (cam or {}).get("age_s")
        return bool(cam and cam.get("connected") and age is not None and age <= MOTION_MAX_AGE_S)

    def refresh(self, serial: str) -> None:
        """Добыть свежий кадр (вызывается из фонового потока)."""
        entry = self._entries.get(serial)
        if entry is None:
            return
        try:
            result = self._fetch(serial, entry)
            if result:
                entry.jpeg, entry.source, entry.taken = result[0], result[1], self._clock()
            else:
                entry.next_try = self._clock() + FAIL_BACKOFF_S
        except Exception as error:
            entry.next_try = self._clock() + FAIL_BACKOFF_S
            log_event("preview", "Кадр для лёгкого показа не получен", "debug",
                      {"serial_number": serial, "error": type(error).__name__})
        finally:
            entry.pending = False

    def _fetch(self, serial: str, entry: _Entry):
        worker = self._workers_fn().get(serial)
        zoom = getattr(worker, "_apply_digital_zoom", None)
        if self._motion_alive(serial):
            shot = self._motion_shot_fn(serial, 0 if zoom else entry.width)
            if shot:
                jpeg = reshape(shot[0], entry.width, zoom)
                if jpeg:
                    return jpeg, "motion"
        url = self._url(serial)
        if not url:
            return None
        now = self._clock()
        if now >= entry.auth_until:
            for path in ([entry.path] if entry.path else snapshot_paths(url)):
                try:
                    raw = self._http_fn(url, path)
                except AuthError:
                    entry.auth_until = now + AUTH_BACKOFF_S
                    log_event("preview", "Камера не приняла пароль для снимка по HTTP — 10 минут не пробуем", "warn",
                              {"serial_number": serial})
                    break
                except OSError:
                    break                                   # веб-порт камеры не отвечает — другой адрес не поможет
                jpeg = reshape(raw, entry.width, zoom) if raw else None
                if jpeg:
                    entry.path = path
                    return jpeg, "camera"
        if now >= entry.next_grab:
            entry.next_grab = now + GRAB_EVERY_S
            got = self._grab_fn(url, entry.width)
            jpeg = reshape(got, entry.width, zoom) if got else None
            if jpeg:
                return jpeg, "rtsp"
        return None
