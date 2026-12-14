"""Поддельная RTSP-камера на 127.0.0.1 для тестов сканера и стендов: авторизация Basic/Digest, счётчик попыток входа,
настоящий видеопоток MJPEG поверх RTSP/TCP (его открывает cv2/FFmpeg). Это не тест — вспомогательный модуль.

failed — запросы С паролем, отклонённые камерой: именно за них Dahua/Hikvision блокируют вход.
Запрос без пароля с ответом 401 — обычное приветствие RTSP, неудачной попыткой не считается.

Запуск отдельной камерой для стенда:  python tests/fake_rtsp.py --port 554 --user admin --password secret
"""
import base64
import hashlib
import re
import socket
import socketserver
import struct
import threading
import time

REALM = "fake-camera"
NONCE = "0123456789abcdef"


def _jpeg(width, height, color):
    import cv2
    import numpy as np
    img = np.zeros((height, width, 3), np.uint8)
    img[:] = color
    cv2.rectangle(img, (width // 8, height // 8), (width // 2, height // 2), (255, 255, 255), -1)
    cv2.putText(img, "FAKE", (width // 2, height - height // 8), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 3)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def _split_jpeg(data):
    """Таблицы квантования и сжатые данные обычного JPEG — то, что по RFC 2435 едет в RTP."""
    tables, i = {}, 2
    while i + 4 <= len(data):
        marker, length = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
        body = data[i + 4:i + 2 + length]
        if marker == 0xDB:                      # DQT: может нести несколько таблиц подряд
            while body:
                tables[body[0] & 0x0F] = body[1:65]
                body = body[65:]
        if marker == 0xDA:                      # SOS: дальше до EOI идут данные
            return tables[0] + tables[1], data[i + 2 + length:-2]
        i += 2 + length
    raise ValueError("в JPEG нет SOS")


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        cam = self.server.camera
        sock = self.request
        cam.count(+1)
        buf = b""
        send_lock = threading.Lock()
        try:
            while not cam.closed.is_set():
                while b"\r\n\r\n" not in buf:
                    if buf.startswith(b"$") and len(buf) >= 4:          # RTCP от клиента — пропускаем
                        need = 4 + struct.unpack(">H", buf[2:4])[0]
                        if len(buf) >= need:
                            buf = buf[need:]
                            continue
                    chunk = sock.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                while buf.startswith(b"$"):
                    buf = buf[4 + struct.unpack(">H", buf[2:4])[0]:]
                head, buf = buf.split(b"\r\n\r\n", 1)
                lines = head.decode("utf-8", "replace").split("\r\n")
                method, uri = lines[0].split()[:2]
                if method == "SETUP":
                    cam.setups.append(method)
                if cam.hang is True or cam.hang == method:              # принимает соединение и молчит
                    while sock.recv(4096):                              # до обрыва со стороны клиента
                        pass
                    return
                headers = dict((k.strip().lower(), v.strip()) for k, v in (x.split(":", 1) for x in lines[1:] if ":" in x))
                cseq = headers.get("cseq", "0")
                code, extra, body = cam.answer(method, uri, headers)
                reason = {200: "OK", 401: "Unauthorized", 404: "Not Found"}.get(code, "Error")
                out = ["RTSP/1.0 %d %s" % (code, reason), "CSeq: %s" % cseq] + extra
                if body:
                    out.append("Content-Length: %d" % len(body))
                with send_lock:
                    sock.sendall(("\r\n".join(out) + "\r\n\r\n").encode() + body)
                if method == "PLAY" and code == 200:
                    threading.Thread(target=self._stream, args=(sock, send_lock), daemon=True).start()
                if method == "TEARDOWN":
                    return
        except OSError:
            return
        finally:
            cam.count(-1)

    def _stream(self, sock, send_lock):
        cam = self.server.camera
        qtables, scan = _split_jpeg(cam.jpeg)
        seq, ts = 0, 0
        try:
            while not cam.closed.is_set():
                offset = 0
                while offset < len(scan):
                    part = scan[offset:offset + 1300]
                    last = offset + len(part) >= len(scan)
                    payload = struct.pack(">I", offset) + bytes([1, 255, cam.width // 8, cam.height // 8])
                    if offset == 0:
                        payload += struct.pack(">BBH", 0, 0, len(qtables)) + qtables
                    payload += part
                    rtp = struct.pack(">BBHII", 0x80, 26 | (0x80 if last else 0), seq & 0xFFFF, ts, 0x1234) + payload
                    with send_lock:
                        sock.sendall(b"$\x00" + struct.pack(">H", len(rtp)) + rtp)
                    seq += 1
                    offset += len(part)
                ts += 3600
                time.sleep(0.04)
        except OSError:
            return


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False


class FakeCamera:
    def __init__(self, user="admin", password="secret", auth="digest", paths=None, path_before_auth=False,
                 hang=False, port=0, width=320, height=240, color=(40, 120, 40), host="127.0.0.1"):
        """auth: digest | basic | None. paths — какие пути поток отдают (None = любой).
        path_before_auth — 404 на чужой путь без проверки пароля (иначе, как Dahua, сначала 401).
        hang: True — принимает соединение и молчит, "SETUP" — отвечает до SETUP и там зависает (открытие потока висит)."""
        self.user, self.password, self.auth = user, password, auth
        self.paths, self.path_before_auth, self.hang = paths, path_before_auth, hang
        self.width, self.height, self.host = width, height, host
        self.jpeg = b"" if hang else _jpeg(width, height, color)
        self.failed, self.accepted, self.active = 0, 0, 0     # active — открытые сейчас соединения
        self.tried = []                       # (логин) каждого запроса с паролем
        self.setups = []                      # дошедшие SETUP (при hang="SETUP" — сколько открытий сейчас висит)
        self.log = []                         # (метод, uri, был ли пароль, код)
        self.closed = threading.Event()
        self._lock = threading.Lock()
        self._server = _Server((host, port), _Handler)
        self._server.camera = self
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def url(self, path="/stream1", user=None, password=None):
        cred = "%s:%s@" % (user, password) if user is not None else ""
        return "rtsp://%s%s:%d%s" % (cred, self.host, self.port, path)

    def count(self, delta):
        with self._lock:
            self.active += delta

    def close(self):
        self.closed.set()
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _auth_ok(self, method, header):
        if self.auth == "basic":
            expect = "Basic " + base64.b64encode(("%s:%s" % (self.user, self.password)).encode()).decode()
            try:
                self.tried.append(base64.b64decode(header.split()[1]).decode().split(":")[0])
            except Exception:
                self.tried.append("?")
            return header == expect
        f = dict(re.findall(r'(\w+)="?([^",]*)"?', header))
        self.tried.append(f.get("username", "?"))
        md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
        ha1 = md5("%s:%s:%s" % (self.user, REALM, self.password))
        ha2 = md5("%s:%s" % (method, f.get("uri", "")))
        if f.get("qop"):
            expect = md5("%s:%s:%s:%s:%s:%s" % (ha1, NONCE, f.get("nc"), f.get("cnonce"), f["qop"], ha2))
        else:
            expect = md5("%s:%s:%s" % (ha1, NONCE, ha2))
        return header.startswith("Digest ") and f.get("username") == self.user and f.get("response") == expect

    def answer(self, method, uri, headers):
        path = re.sub(r"^rtsp://[^/]*", "", uri) or "/"
        base = path.split("/trackID")[0] or "/"
        known = self.paths is None or base.rstrip("/") in [p.rstrip("/") for p in self.paths]
        has_auth = "authorization" in headers
        code, extra, body = 200, [], b""
        with self._lock:
            if method == "DESCRIBE" and self.path_before_auth and not known:
                code = 404
            elif self.auth and not (has_auth and self._auth_ok(method, headers["authorization"])):
                if method != "OPTIONS" or has_auth:
                    code = 401
                    self.failed += 1 if has_auth else 0
                    extra = ['WWW-Authenticate: Basic realm="%s"' % REALM] if self.auth == "basic" else \
                        ['WWW-Authenticate: Digest realm="%s", nonce="%s"' % (REALM, NONCE)]
            else:
                self.accepted += 1 if has_auth else 0
                if method == "DESCRIBE" and not known:
                    code = 404
            if code == 200 and method == "OPTIONS":
                extra = ["Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN"]
            elif code == 200 and method == "DESCRIBE":
                body = ("v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=fake\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
                        "m=video 0 RTP/AVP 26\r\na=control:trackID=0\r\n").encode()
                extra = ["Content-Type: application/sdp", "Content-Base: %s/" % uri.rstrip("/")]
            elif code == 200 and method == "SETUP":
                extra = ["Transport: RTP/AVP/TCP;unicast;interleaved=0-1", "Session: 11223344"]
            elif code == 200 and method == "PLAY":
                extra = ["Session: 11223344"]
            self.log.append((method, uri, has_auth, code))
        return code, extra, body


def closed_port():
    """Порт, на котором никто не слушает: подключение отклоняется сразу."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8554)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="secret")
    ap.add_argument("--open", action="store_true", help="без пароля")
    args = ap.parse_args()
    cam = FakeCamera(args.user, args.password, None if args.open else "digest", port=args.port, width=640, height=360)
    print("fake RTSP 127.0.0.1:%d" % cam.port, flush=True)
    seen = None
    while True:
        time.sleep(1)
        now = (cam.failed, cam.accepted)
        if now != seen:
            seen = now
            print("failed=%d accepted=%d" % now, flush=True)
