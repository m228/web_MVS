"""Подставной Voice_Service для тестов motion_service: /events и /history по списку событий, которые видны не сразу, а через delay с
(настоящая модель отвечает через несколько секунд после начала звука)."""
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class VoiceStub:
    def __init__(self):
        self.events = []                      # [id, ts, cls, dur_s, видно с какого времени]
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                now = time.time()
                seen = sorted((e for e in stub.events if e[4] <= now), key=lambda e: e[1])
                path = urllib.parse.urlparse(self.path).path
                if path == "/events":
                    body = {"events": [{"id": e[0], "ts": e[1], "cls": e[2], "dur_s": e[3], "conf": 1.0} for e in reversed(seen)][:30]}
                elif path == "/history":
                    body = {"now": now, "events": [[e[1], e[2], 1.0, 50.0, e[3]] for e in seen]}
                else:
                    self.send_error(404)
                    return
                raw = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def add(self, ts: float, cls: str, dur: float = 4.0, delay: float = 5.0):
        """Звук начался в ts, длится dur с, модель назвала его cls и ответила через delay с (отрицательная — уже в базе)."""
        self.events.append([len(self.events) + 1, ts, cls, dur, ts + delay])

    def close(self):
        self.server.shutdown()
        self.server.server_close()
