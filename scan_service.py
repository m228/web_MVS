"""Сканер подсети для страницы «Scan Camera».

Проходит по x.x.x.<от>..<до>, находит хосты с RTSP на портах 554/5054/8554/80, снимает с каждого один кадр
и держит превью в памяти (альбом). Рабочие порт/путь/пароль запоминаются на сервере — по двойному клику камера
добавляется без повторного ввода пароля. В базу камер ничего не пишет, пока пользователь сам не добавит камеру.

Камеры стоят в работе круглые сутки, поэтому:
* пробуется ТОЛЬКО введённая человеком пара логин/пароль, не больше одной неудачной попытки входа на камеру
  (Dahua и Hikvision после нескольких неудач блокируют вход); без логина — только запрос без пароля;
* уже добавленные камеры паролем не опрашиваются совсем;
* кадр снимается в отдельном процессе (scan_grab.py), чтобы не задерживать открытия рабочих камер.
"""
import base64
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, unquote

import rtsp_store
from logger import log_event
from scan_grab import MARK

PORTS = (554, 5054, 8554, 80)
# пути потока разных производителей: Dahua, Hikvision, типовые
PATHS = (
    "/cam/realmonitor?channel=1&subtype=0",
    "/Streaming/Channels/101",
    "/h264/ch1/main/av_stream",
    "/live/ch0",
    "/stream1",
    "/",
)
THUMB_W = 320
GRAB_TIMEOUT = 20.0          # на один кадр; дольше — процесс снимается
GRAB_PARALLEL = 4            # одновременных процессов съёмки: не отбирать процессор у рабочих камер
REJECT_TTL = 30 * 60         # ту же отклонённую пару камере не повторяем: повторные «Сканировать» тоже копят блокировку
_PREFIX_RE = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")
_PARAM_RE = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))')


def parse_prefix(text):
    """'10.32.2' или '10.32.2.0' -> '10.32.2'; мусор -> None."""
    parts = str(text or "").strip().split(".")
    if len(parts) == 4 and parts[3].isdigit():
        parts = parts[:3]
    m = _PREFIX_RE.match(".".join(parts))
    if not m or any(int(g) > 255 for g in m.groups()):
        return None
    return ".".join(str(int(g)) for g in m.groups())


def bad_user(user):
    """Логин уходит в заголовок RTSP как есть: перевод строки и прочие управляющие символы не пропускаем."""
    return any(ord(c) < 32 or ord(c) == 127 for c in user)


def rtsp_port(ip, port, timeout):
    """Камера = на порту отвечает RTSP (а не просто принимает TCP: прокси/VPN принимают соединение на любом адресе)."""
    try:
        with socket.create_connection((ip, port), timeout=timeout) as sk:
            sk.settimeout(timeout * 2)
            sk.sendall(f"OPTIONS rtsp://{ip}:{port}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
            data = b""
            while len(data) < 5:
                chunk = sk.recv(64)
                if not chunk:
                    break
                data += chunk
            return data.startswith(b"RTSP/")
    except OSError:
        return False


def find_port(ip, timeout, stop=None):
    for port in PORTS:
        if stop is not None and stop.is_set():
            return None
        if rtsp_port(ip, port, timeout):
            return port
    return None


def describe(ip, port, path, authorization=None, timeout=3.0):
    """Один запрос DESCRIBE -> (код ответа, [заголовки WWW-Authenticate]). Код 0 — ответа нет."""
    req = f"DESCRIBE rtsp://{ip}:{port}{path} RTSP/1.0\r\nCSeq: 2\r\nAccept: application/sdp\r\n"
    if authorization:
        req += f"Authorization: {authorization}\r\n"
    try:
        deadline = time.monotonic() + timeout
        with socket.create_connection((ip, port), timeout=timeout) as sk:
            sk.settimeout(timeout)
            sk.sendall((req + "\r\n").encode("utf-8"))
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 16384 and time.monotonic() < deadline:
                chunk = sk.recv(4096)
                if not chunk:
                    break
                data += chunk
        lines = data.split(b"\r\n\r\n")[0].decode("latin1").split("\r\n")
        code = int(lines[0].split()[1])
    except (OSError, ValueError, IndexError):
        return 0, []
    return code, [ln.split(":", 1)[1].strip() for ln in lines[1:] if ln.lower().startswith("www-authenticate:")]


def auth_header(challenges, method, uri, user, password):
    """Ответ на приглашение камеры. Digest MD5 или Basic — то же, что умеет FFmpeg, которым программа открывает поток.
    None — такой способ не поддерживаем (тогда пароль не отправляется вовсе)."""
    md5 = lambda s: hashlib.md5(s.encode("utf-8")).hexdigest()
    for ch in challenges:
        if not ch.lower().startswith("digest"):
            continue
        p = {k.lower(): (a or b) for k, a, b in _PARAM_RE.findall(ch[6:])}
        if p.get("algorithm", "MD5").upper() != "MD5" or "nonce" not in p:
            continue
        realm, nonce = p.get("realm", ""), p["nonce"]
        qop = [q.strip() for q in p.get("qop", "").split(",") if q.strip()]
        ha1, ha2 = md5(f"{user}:{realm}:{password}"), md5(f"{method}:{uri}")
        extra = ""
        if "auth" in qop:
            cnonce = os.urandom(8).hex()
            response = md5(f"{ha1}:{nonce}:00000001:{cnonce}:auth:{ha2}")
            extra = f', qop=auth, nc=00000001, cnonce="{cnonce}"'
        elif qop:
            continue
        else:
            response = md5(f"{ha1}:{nonce}:{ha2}")
        if "opaque" in p:
            extra += f', opaque="{p["opaque"]}"'
        name = user.replace("\\", "\\\\").replace('"', '\\"')
        return (f'Digest username="{name}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
                f'response="{response}"{extra}')
    if any(ch.lower().startswith("basic") for ch in challenges):
        return "Basic " + base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return None


class Rejected:
    """Пары логин/пароль, которые камера уже отклонила (пароль не хранится — только отпечаток)."""

    def __init__(self, ttl=REJECT_TTL, clock=time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._lock = threading.Lock()
        self._items = {}

    @staticmethod
    def _key(ip, port, user, password):
        return ip, port, hashlib.sha256(f"{user}\0{password}".encode("utf-8")).hexdigest()

    def add(self, ip, port, user, password):
        with self._lock:
            self._items[self._key(ip, port, user, password)] = self.clock()

    def has(self, ip, port, user, password):
        with self._lock:
            at = self._items.get(self._key(ip, port, user, password))
        return at is not None and self.clock() - at < self.ttl


def check(ip, port, user, password, rejected, paths=PATHS, stop=None):
    """Найти путь потока, потратив не больше ОДНОЙ неудачной попытки входа. -> (статус, путь):
    open — пароль не нужен; ok — пара принята; auth — нужен пароль, а проверять нечем; denied — камера пару отклонила;
    nopath — потока по известным путям нет; silent — камера не ответила; skipped — скан остановили."""
    for path in paths:
        if stop is not None and stop.is_set():
            return "skipped", None
        code, challenges = describe(ip, port, path)
        if code == 200:
            return "open", path
        if code != 401:
            continue
        if not user:
            return "auth", path
        if rejected.has(ip, port, user, password):
            return "denied", path
        header = auth_header(challenges, "DESCRIBE", f"rtsp://{ip}:{port}{path}", user, password)
        if header is None:
            return "auth", path
        if stop is not None and stop.is_set():
            return "skipped", None
        code, _ = describe(ip, port, path, header)
        if code == 200:
            return "ok", path
        if code == 404:             # пароль принят, но такого пути у камеры нет — смотрим следующий
            continue
        if code in (401, 403):
            rejected.add(ip, port, user, password)
            return "denied", path
        return "silent", path       # непонятный ответ на пароль: больше этой камере его не шлём
    return "nopath", None


def build_url(ip, port, path, user, password):
    cred = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""
    return f"rtsp://{cred}{ip}:{port}{path}"


def grab_command():
    if getattr(sys, "frozen", False):
        return [sys.executable, "--scan-grab"]
    return [sys.executable, str(Path(__file__).with_name("scan_grab.py"))]


def run_grab(task, stop=None, timeout=GRAB_TIMEOUT):
    """Запустить scan_grab отдельным процессом -> (jpeg, (ширина, высота)) или None. Процесс не переживает вызов."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    try:
        # stderr в никуда: FFmpeg пишет туда адрес камеры вместе с паролем
        proc = subprocess.Popen(grab_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=flags)
    except OSError as e:
        log_event("scan", "Не удалось запустить съёмку кадра", "warn", {"error": str(e)})
        return None
    data = (json.dumps({**task, "limit": timeout + 5}) + "\n").encode("utf-8")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                out, _ = proc.communicate(data, timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                data = None             # задание уже отправлено
                if (stop is not None and stop.is_set()) or time.monotonic() > deadline:
                    return None
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
    start = out.find(MARK)
    if start < 0:
        return None
    head, _, body = out[start + len(MARK):].partition(b"\n")
    try:
        w, h, size = (int(x) for x in head.split())
    except ValueError:
        return None
    return (body[:size], (w, h)) if size and len(body) >= size else None


def grab(url, stop=None):
    return run_grab({"url": url, "width": THUMB_W}, stop)


def _last_octet(ip):
    return int(ip.rsplit(".", 1)[1])


class ScanJob:
    def __init__(self):
        self._lock = threading.Lock()
        self._add_lock = threading.Lock()       # два «Добавить» подряд не должны задваивать камеру и попытки входа
        self._stop = threading.Event()
        self._thread = None
        self.rejected = Rejected()              # переживает повторные сканы
        self.scan_id = 0
        self.reset()

    def reset(self):
        self.running = False
        self.phase = ""          # "ports" | "frames" | ""
        self.total = 0           # адресов к проверке
        self.done = 0
        self.prefix = ""
        self.user = ""
        self.error = ""
        self.started = 0.0
        self.finished = 0.0
        self.items = {}          # ip -> {ip, port, status[, w, h]}; status — см. check() плюс pending/frame/noframe/saved
        self._found = {}         # ip -> {port, path, user, password, jpeg}: только проверенное подключение

    def start(self, prefix, first, last, user, password, port_timeout=0.7):
        with self._lock:
            if self.running:
                return False
            self.reset()
            self._stop.clear()
            self.scan_id += 1
            self.running = True
            self.phase = "ports"
            self.prefix, self.user = prefix, user
            self.total = last - first + 1
            self.started = time.time()
            self._thread = threading.Thread(
                target=self._run, args=(prefix, first, last, user, password if user else "", port_timeout),
                name="scan-camera", daemon=True)
            self._thread.start()
        return True

    def stop(self):
        self._stop.set()

    def _run(self, prefix, first, last, user, password, port_timeout):
        try:
            ips = [f"{prefix}.{i}" for i in range(first, last + 1)]
            found = {}

            def look(ip):
                if self._stop.is_set():
                    return
                port = find_port(ip, port_timeout, self._stop)
                with self._lock:
                    self.done += 1
                    if port:
                        found[ip] = port
                        self.items[ip] = {"ip": ip, "port": port, "status": "pending"}

            with ThreadPoolExecutor(64) as ex:
                list(ex.map(look, ips))
            with self._lock:
                self.phase = "frames"
                self.total, self.done = len(found), 0
            saved = {rtsp_store.host_of(e) for e in rtsp_store.load()}
            slots = threading.Semaphore(GRAB_PARALLEL)

            def shoot(ip):
                if self._stop.is_set():
                    return
                try:
                    self._shoot(ip, found[ip], user, password, ip in saved, slots)
                except Exception as e:  # noqa: BLE001 — одна странная камера не должна ронять скан
                    log_event("scan", "Камеру проверить не удалось", "warn", {"ip": ip, "error": type(e).__name__})
                    self._set(ip, "noframe")
                with self._lock:
                    self.done += 1

            with ThreadPoolExecutor(min(16, max(1, len(found)))) as ex:
                list(ex.map(shoot, sorted(found, key=_last_octet)))
        except Exception as e:  # noqa: BLE001
            log_event("scan", "Сканирование прервано ошибкой", "error", {"error": f"{type(e).__name__}: {e}"})
            with self._lock:
                self.error = type(e).__name__
        finally:
            with self._lock:
                for it in self.items.values():
                    if it["status"] == "pending":
                        it["status"] = "skipped"
                self.running = False
                self.phase = ""
                self.finished = time.time()

    def _set(self, ip, status, **extra):
        with self._lock:
            if ip in self.items:
                self.items[ip].update(status=status, **extra)

    def _shoot(self, ip, port, user, password, saved, slots):
        if saved:                       # работает и так — пароль ей не шлём, чтобы не копить блокировку
            self._set(ip, "saved")
            return
        status, path = check(ip, port, user, password, self.rejected, stop=self._stop)
        if status not in ("ok", "open"):
            self._set(ip, status)
            return
        if status == "open":
            user = password = ""
        with self._lock:
            self._found[ip] = {"port": port, "path": path, "user": user, "password": password, "jpeg": None}
        with slots:
            if self._stop.is_set():
                self._set(ip, "skipped")
                return
            res = grab(build_url(ip, port, path, user, password), self._stop)
        if res is None:
            self._set(ip, "skipped" if self._stop.is_set() else "noframe")
            return
        with self._lock:
            if ip in self._found:
                self._found[ip]["jpeg"] = res[0]
        self._set(ip, "frame", w=res[1][0], h=res[1][1])

    def state(self):
        with self._lock:
            items = sorted(self.items.values(), key=lambda i: _last_octet(i["ip"]))
            return {
                "running": self.running, "phase": self.phase, "total": self.total, "done": self.done,
                "scan_id": self.scan_id, "prefix": self.prefix, "user": self.user, "error": self.error,
                "stopped": self._stop.is_set(), "items": [dict(i) for i in items],
                "seconds": round((self.finished or time.time()) - self.started) if self.started else 0,
            }

    def frame(self, ip):
        with self._lock:
            f = self._found.get(ip)
            return f["jpeg"] if f else None

    def connection(self, ip):
        """Найденная камера: порт и, если подключение проверено, путь/логин/пароль. None — скан такой не видел."""
        with self._lock:
            it = self.items.get(ip)
            if not it:
                return None
            f = self._found.get(ip)
            if not f:
                return {"port": it["port"], "path": None, "user": "", "password": "", "verified": False}
            return {"port": f["port"], "path": f["path"], "user": f["user"], "password": f["password"], "verified": True}

    # ---------- добавление найденной камеры ----------

    def add(self, ip, user, password, busy_serials=()):
        """Добавить камеру (или сменить пароль уже добавленной). -> {"ok": True, "result": ...} или {"error": ...}.
        "changed" — пары (serial, новый URL) для работающих захватов; на страницу его не отдавать."""
        conn = self.connection(ip)
        if not conn:
            return {"error": "not_found"}
        if bad_user(user):
            return {"error": "bad_login"}
        if password and not user:
            return {"error": "need_login"}
        with self._add_lock:
            saved = rtsp_store.find_by_host(ip)
            if saved is None:
                return {"error": "save_failed"}
            if saved:
                return self._change_password(ip, saved, user, password)
            return self._add_new(ip, conn, user, password, busy_serials)

    def _add_new(self, ip, conn, user, password, busy_serials):
        port = conn["port"]
        same = user == conn["user"] and password == conn["password"]
        if conn["verified"] and (same or (not password and user in ("", conn["user"]))):
            path, user, password = conn["path"], conn["user"], conn["password"]
        else:
            # без пароля в окне — только проверка без пароля: пустой пароль сами не подставляем
            status, path = check(ip, port, user if password else "", password, self.rejected)
            if status == "open":
                if not password:
                    user = ""
            elif status != "ok":
                return {"error": {"auth": "need_password", "denied": "rejected", "nopath": "no_stream"}.get(status, "no_response")}
        entry = rtsp_store.add_found(build_url(ip, port, path, user, password), ip, busy_serials)
        if entry is None:
            return {"error": "save_failed"}
        return {"ok": True, "result": "added", "serial": entry["serial"], "label": entry["label"]}

    def _change_password(self, ip, saved, user, password):
        """Камера уже в списке: имя, ключ, масштаб, fps, автостарт и путь не трогаем. Меняется только пароль —
        и только если камера приняла новый."""
        label = saved[0].get("label") or ip
        unchanged = {"ok": True, "result": "exists", "label": label, "serial": saved[0].get("serial") or ""}
        if not password:
            return unchanged
        parts = rtsp_store.split_url(saved[0].get("url"))
        if not parts or parts["scheme"].lower() != "rtsp":
            return {"error": "unsupported_url"}
        old_user, _, old_password = parts["userinfo"].partition(":")
        if (unquote(old_user), unquote(old_password)) == (user, password):
            return unchanged
        status, _ = check(ip, parts["port"] or 554, user, password, self.rejected, paths=(parts["tail"] or "/",))
        if status == "open":            # камера пароль не спрашивает — проверить новый нечем, рабочий адрес не трогаем
            return unchanged
        if status != "ok":
            return {"error": {"auth": "need_password", "denied": "rejected", "nopath": "no_stream"}.get(status, "no_response")}
        cred = f"{quote(user, safe='')}:{quote(password, safe='')}"
        changes = {}
        for entry in saved:             # каналы одного устройства с той же старой парой получают новую вместе
            p = rtsp_store.split_url(entry.get("url"))
            if p and (p["port"], p["userinfo"]) == (parts["port"], parts["userinfo"]):
                host = p["host"] + (f":{p['port']}" if p["port"] else "")
                changes[entry["url"]] = f"{p['scheme']}://{cred}@{host}{p['tail']}"
        done = rtsp_store.change_urls(changes)
        if done is None:
            return {"error": "save_failed"}
        return {"ok": True, "result": "password_updated", "label": label, "changed": done}


job = ScanJob()
