"""Режимы «Оператор» и «КИП» (наладчик): кто что может в интерфейсе и в API.

* Режим хранится на сервере, привязан к cookie браузера: вошёл КИП в одном браузере, остальные остаются «Оператор».
  Состояние только в памяти: перезапуск приложения (в том числе после обновления) сбрасывает всех в «Оператор».
* Пароль один на все заводы, в коде только его SHA-256 (слово в репозитории не читается).
* N неверных вводов подряд с одного адреса: пауза и событие `alert` через sysmon (уйдёт в Telegram, если мониторинг настроен).
* Таймаут КИП считается по реальным действиям (/api/auth/ping от кликов и ввода), фоновые запросы его не продлевают.
* Middleware: запросы с cookie браузера в режиме «Оператор» проверяются по списку разрешённого (запрещено всё, что не разрешено).
  Запрос БЕЗ cookie — «служба» (crash_guard, update.ps1, самопроверка), только если он пришёл с 127.0.0.1 / ::1 и без заголовков
  браузера (Origin, Referer, Sec-Fetch-*, Cookie): такой не ограничивается. Любой другой без cookie (чужой ПК, curl с другого адреса,
  fetch без cookie) — Оператор. Это защита от случайных нажатий, не от взлома.
  Режим работы middleware: off (ничего) / log (пишет, что оператор вызвал закрытое, но пропускает) / enforce (403).
"""
from data_layout import location
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from contextvars import ContextVar
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

from paths import DATA_DIR

PASSWORD_SHA256 = "a1a5936d3b0f8a69fd62c91ed9990d3bd414c5e78c603e2837c65c9f46a93eb8"
COOKIE = "mvs_auth"
SETTINGS_PATH = location(DATA_DIR, "auth_settings.json")
_DENIED_MAX = 500
_DENIED_SAVE_S = 30                              # новые адреса пишем сразу, счётчики — не чаще раза в 30 с

DEFAULTS = {
    "timeout_min": 5,       # через сколько минут без действий КИП возвращается в «Оператор»
    "never": False,         # «не выходить сам»
    "max_fails": 5,         # неверных вводов подряд до паузы и сообщения
    "lock_s": 60,           # пауза после этого
    "mode": "log",          # off / log / enforce
}
MODES = ("off", "log", "enforce")
_LIMITS = {"timeout_min": (1, 720), "max_fails": (3, 20), "lock_s": (10, 3600)}
_MAX_SESSIONS = 200

# --- что можно «Оператор»: (методы, регулярка пути, только_без_query). Всё, чего тут нет, для оператора закрыто. ---
# Путь без query считается безопасным чтением; GET с query у части ручек МЕНЯЕТ настройки (например /api/micro/settings?x=1),
# поэтому такие ручки разрешены только без параметров.
_R = [
    ("GET", r"/api/(alive|version|status|cams|perf|stage_names)", False),
    ("GET", r"/api/(cams/detailed|count_cams|host/load|update/components)", False),
    ("GET", r"/api/rtsp/(display_stream|analysis_only)", False),             # чтение; смена (PUT) закрыта
    ("GET", r"/api/crash/(seen|download)", False),
    ("GET", r"/api/debug/(logs|info)", False),
    ("GET", r"/api/sysmon/state", False),
    ("GET", r"/api/update/(check|state)", False),
    ("GET", r"/api/ui/layout", False),
    ("GET", r"/api/autostart/status", False),
    ("GET", r"/api/multi/config", True),
    ("GET", r"/api/multi/(layout|autostart)", False),                        # раскладка и автостарт /multi: пишут только свой ключ конфига, параметры нужны
    ("PUT", r"/api/ui/layout", False),                                       # порядок блоков главной: пишет только ui_store
    ("GET", r"/api/cam/(events|report|shot)", False),
    ("GET", r"/api/micro/(telemetry|status|enabled|mode_log)", False),
    ("GET", r"/api/micro/(settings|recipe)", True),
    ("GET", r"/api/micro/(confirm_auto|decline_auto)", True),               # «Началась варка — перейти в Автомат?»: интерфейс спрашивает подтверждение до запроса
    ("GET", r"/api/cv/(health|last|prev|samples|result|thumb|objects|overlay|trend|trend/days|trend/export|boils|report|report\.csv"
            r"|compare|compare/around|compare/boil|others/report|anomaly/live|recompute_state|boil-zips|boil-zips/file|changes|probe_sieve)", False),
    ("GET", r"/api/motion/(health|config|state|snapshot|history|stats|visibility|loss_map|camera_state|shafts_live|shafts_history|shafts_stats"
            r"|level_shot|level_shots|rod_mask|logs)", False),
    ("GET", r"/api/trainer/.+", False),             # тренажёр: учебный движок и наборы, настоящие камеры и ПЛК он не трогает
    ("POST", r"/api/trainer/.+", False),
    ("PUT", r"/api/trainer/motion/config", False),
    ("GET", r"/api/level/health", False),
    ("GET", r"/api/voice/(health|state|events|history|report|report\.csv|events\.csv)", False),
    ("GET", r"/api/video/(health|boils|job|files|file)", False),
    ("GET", r"/api/rtsp/(attach|stream|snapshot|preview|stream_state|metrics|close_stream|close_stream_force|saved|status_video_photo)", False),
    ("GET", r"/api/rtsp/(light_state|capabilities)", False),
    # показ GigE в /multi; закрыть остановку потока нельзя: страница при выходе зовёт close_stream_force. save=1 (сохранить параметры камеры) см. oper_allowed
    ("GET", r"/api/camera/(stream|stream_state|metrics|status_video_photo|close_stream|close_stream_force)", False),
]
_RULES = [(m, re.compile(p), noq) for m, p, noq in _R]

# Страницы, закрытые целиком (вместо них заглушка «Нужен КИП»). Остальные страницы открыты, скрытое в них помечено data-kip.
CLOSED_PAGES = ("/camera", "/rtsp", "/network", "/scan")
_NORM_ID = re.compile(r"/\d+")

NEED_KIP = "Недостаточно прав, нужен КИП"
VIEW = ContextVar("mvs_auth_view", default="oper")      # что видит текущий запрос: kip или oper (страницы читают в _page)


def oper_allowed(method: str, path: str, query: str = "") -> bool:
    """Можно ли оператору этот запрос."""
    if not path.startswith("/api/"):                 # страницы и статика; неизвестный адрес пусть отвечает обычным 404
        return path not in CLOSED_PAGES
    if path.startswith("/api/auth/"):
        return True
    for m, rx, noq in _RULES:
        if method == m and rx.fullmatch(path):
            if noq and query:
                return False
            if path == "/api/camera/stream" and _saves_camera(query):       # /multi сам шлёт сохранённые настройки, но «сохранить» (save=1) — только КИП
                return False
            return True
    return False


def _saves_camera(query: str) -> bool:
    return any(v.strip() not in ("", "0") for v in parse_qs(query or "", keep_blank_values=True).get("save", []))


_LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def is_service(scope) -> bool:
    """Служба на этом же ПК: адрес-петля и ни одного заголовка браузера. Адрес берём из сокета (scope["client"]), не из X-Forwarded-For."""
    client = scope.get("client")
    if not client or client[0] not in _LOOPBACK:
        return False
    for k, _ in scope.get("headers") or []:
        if k in (b"origin", b"referer", b"cookie") or k.startswith(b"sec-fetch-"):
            return False
    return True


def _hash(password: str) -> str:
    return hashlib.sha256((password or "").encode("utf-8")).hexdigest()


class Auth:
    def __init__(self, settings_path=SETTINGS_PATH, report_fn=None, clock=time.monotonic, log_fn=None, denied_path=None):
        self._path = settings_path
        self._denied_path = denied_path or settings_path.with_name("auth_denied.json")      # журнал закрытого лежит рядом и переживает перезапуск
        self._report = report_fn
        self._clock = clock
        self._log = log_fn
        self._lock = threading.Lock()
        self._kips: dict = {}            # токен -> время последнего действия (монотонное)
        self._fails: dict = {}           # адрес -> [неверных подряд, до какого времени пауза]
        self._denied: dict = {}          # "GET /api/x" -> [сколько раз, время последнего (unix)]
        self._denied_saved = 0.0         # когда журнал закрытого последний раз писали на диск
        self._cfg = dict(DEFAULTS)
        self._load()
        self._load_denied()

    # ---------- настройки ----------
    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return
        if isinstance(data, dict):
            self._cfg = self._clean({**DEFAULTS, **data})

    @staticmethod
    def _clean(raw: dict) -> dict:
        cfg = dict(DEFAULTS)
        for k, (lo, hi) in _LIMITS.items():
            try:
                cfg[k] = min(hi, max(lo, int(raw.get(k, DEFAULTS[k]))))
            except (TypeError, ValueError):
                pass
        cfg["never"] = bool(raw.get("never", DEFAULTS["never"]))
        cfg["mode"] = raw.get("mode") if raw.get("mode") in MODES else DEFAULTS["mode"]
        return cfg

    def settings(self) -> dict:
        with self._lock:
            return dict(self._cfg)

    def mode(self) -> str:
        return self._cfg["mode"]

    def save_settings(self, raw: dict) -> dict:
        with self._lock:
            self._cfg = self._clean({**self._cfg, **(raw or {})})
            cfg = dict(self._cfg)
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as e:
            self._say("Настройки авторизации не сохранились: %s" % e, "error")
        return cfg

    def _say(self, text: str, level: str = "info") -> None:
        if self._log:
            try:
                self._log("auth", text, level)
            except Exception:
                pass

    def _event(self, text: str, data: dict) -> None:
        """Вход/выход КИП: в журнал приложения и на сервер мониторинга событием уровня medium (только панель и журнал, без Telegram)."""
        self._say(text)
        if self._report:
            try:
                self._report("auth", "medium", text, data)
            except Exception:                            # мониторинг не обязателен
                pass

    # ---------- роль ----------
    def role(self, token) -> str:
        """kip, если токен вошёл и не просрочен; иначе oper."""
        if not token:
            return "oper"
        expired = False
        with self._lock:
            last = self._kips.get(token)
            if last is None:
                return "oper"
            if not self._cfg["never"] and self._clock() - last > self._cfg["timeout_min"] * 60:
                self._kips.pop(token, None)
                expired = True
            else:
                return "kip"
        if expired:
            self._event("Автовыход КИП (%d мин без действий)" % self._cfg["timeout_min"], {"why": "timeout"})
        return "oper"

    def view(self, token) -> str:
        """Что показывать в интерфейсе: при выключенном режиме (off) всё, как раньше."""
        return "kip" if self._cfg["mode"] == "off" else self.role(token)

    def left_s(self, token):
        """Сколько секунд осталось КИП (None — не выходит сам или не КИП)."""
        if self.role(token) != "kip" or self._cfg["never"]:
            return None
        with self._lock:
            return max(0, int(self._cfg["timeout_min"] * 60 - (self._clock() - self._kips[token])))

    def touch(self, token) -> bool:
        """Действие пользователя (клик, ввод): продлевает КИП. False — не КИП."""
        if self.role(token) != "kip":
            return False
        with self._lock:
            self._kips[token] = self._clock()
        return True

    def logout(self, token) -> None:
        with self._lock:
            was = self._kips.pop(token, None) is not None
        if was:
            self._event("Выход КИП", {"why": "logout"})

    # ---------- вход ----------
    def lock_left(self, ip: str) -> int:
        with self._lock:
            until = (self._fails.get(ip) or [0, 0.0])[1]
            return max(0, int(until - self._clock() + 0.999)) if until else 0

    def login(self, token: str, password: str, ip: str):
        """-> (ok, ошибка|None, секунд паузы)."""
        left = self.lock_left(ip)
        if left:
            return False, "locked", left
        if hmac.compare_digest(_hash(password), PASSWORD_SHA256):
            with self._lock:
                self._fails.pop(ip, None)
                if len(self._kips) >= _MAX_SESSIONS:
                    self._kips.pop(min(self._kips, key=self._kips.get), None)
                self._kips[token] = self._clock()
            self._event("Вход КИП с %s" % ip, {"ip": ip, "why": "login"})
            return True, None, 0
        alert = None
        with self._lock:
            rec = self._fails.setdefault(ip, [0, 0.0])
            rec[0] += 1
            n, limit = rec[0], self._cfg["max_fails"]
            if n >= limit:
                rec[0] = 0
                rec[1] = self._clock() + self._cfg["lock_s"]
                alert = n
            lock_s = self._cfg["lock_s"]
        self._say("Неверный пароль КИП с %s (%d)" % (ip, n), "warn")
        if alert:
            self._alert(ip, alert, lock_s)
            return False, "locked", lock_s
        return False, "wrong", 0

    def _alert(self, ip: str, n: int, lock_s: int) -> None:
        text = "Пароль КИП: %d неверных вводов подряд, адрес %s, пауза %d с" % (n, ip, lock_s)
        self._say(text, "error")
        if self._report:
            try:
                self._report("alert", "high", text, {"ip": ip, "fails": n})
            except Exception as e:                       # мониторинг не обязателен
                self._say("Сообщение о подборе пароля не ушло: %s" % e, "warn")

    # ---------- журнал закрытого ----------
    def note_denied(self, method: str, path: str) -> None:
        key = "%s %s" % (method, _NORM_ID.sub("/{n}", path))
        with self._lock:
            if key not in self._denied and len(self._denied) >= _DENIED_MAX:        # сканер с тысячей адресов не раздует файл
                return
            rec = self._denied.setdefault(key, [0, 0.0])
            first = rec[0] == 0
            rec[0] += 1
            rec[1] = time.time()
            save = first or time.time() - self._denied_saved > _DENIED_SAVE_S
        if first:
            self._say("Оператору закрыто: %s" % key, "info")
        if save:
            self._save_denied()

    def _load_denied(self) -> None:
        try:
            data = json.loads(self._denied_path.read_text(encoding="utf-8"))
            for k, v in list(data.items())[:_DENIED_MAX]:
                self._denied[str(k)] = [int(v[0]), float(v[1])]
        except Exception:
            self._denied = {}

    def _save_denied(self) -> None:
        with self._lock:
            snap = {k: list(v) for k, v in self._denied.items()}
            self._denied_saved = time.time()
        try:
            tmp = self._denied_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._denied_path)
        except OSError as e:
            self._say("Журнал закрытого не записался: %s" % e, "warn")

    def denied(self) -> list:
        with self._lock:
            return sorted(({"call": k, "count": v[0], "last": v[1]} for k, v in self._denied.items()),
                          key=lambda x: -x["count"])


def _default_report(kind, level, text, data=None):
    import sysmon
    return sysmon.report(kind, level, text, data)


def _default_log(source, text, level="info"):
    from logger import log_event
    log_event(source, text, level)


auth = Auth(report_fn=_default_report, log_fn=_default_log)


def new_token() -> str:
    return secrets.token_hex(16)


def cookie_token(headers) -> str | None:
    """Токен из заголовка Cookie (список пар байтов ASGI)."""
    for k, v in headers:
        if k == b"cookie":
            try:
                c = SimpleCookie(v.decode("latin-1"))
            except Exception:
                return None
            return c[COOKIE].value if COOKIE in c else None
    return None


def set_cookie_header(token: str) -> tuple:
    return (b"set-cookie", ("%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000" % (COOKIE, token)).encode("latin-1"))


_STUB = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Нужен КИП</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font:16px system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f6fa;color:#142133}
.b{text-align:center;padding:32px 40px;border-radius:16px;background:#fff;box-shadow:0 12px 32px rgba(15,23,42,.12)}
h1{margin:0 0 8px;font-size:22px}p{margin:0 0 16px;color:#5b6b81}a{color:#2563eb;font-weight:600}</style></head>
<body data-auth-stub="1"><div class="b"><h1>Нужен КИП</h1><p>Недостаточно прав для этой страницы. Войдите как КИП значком в правом нижнем углу.</p>
<a href="/">На главную</a></div><script src="/static/js/auth.js"></script></body></html>"""


class AuthMiddleware:
    """ASGI (не BaseHTTPMiddleware): под ним живут потоковые ответы MJPEG, обёртка их бы ломала."""

    def __init__(self, app, auth_obj=None):
        self.app = app
        self.auth = auth_obj or auth

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        token = cookie_token(scope.get("headers") or [])
        is_page = not path.startswith(("/api/", "/static/"))
        if token is None and is_page and method == "GET":        # первый заход браузера: выдаём cookie, дальше он «браузер»
            tok = new_token()
            inner = send

            async def send(msg, _inner=inner, _tok=tok):
                if msg["type"] == "http.response.start":
                    msg = {**msg, "headers": list(msg.get("headers") or []) + [set_cookie_header(_tok)]}
                await _inner(msg)
            token = None
        VIEW.set(self.auth.view(token))
        mode = self.auth.mode()
        # без cookie не ограничиваем только службу (петля 127.0.0.1 и без заголовков браузера); первый заход браузера на страницу и всё остальное — Оператор
        service = token is None and not (is_page and method == "GET") and is_service(scope)
        if mode != "off" and not service and self.auth.role(token) == "oper":
            query = (scope.get("query_string") or b"").decode("latin-1")
            if not oper_allowed(method, path, query):
                self.auth.note_denied(method, path)
                if mode == "enforce":
                    return await self._deny(scope, receive, send, path)
        return await self.app(scope, receive, send)

    async def _deny(self, scope, receive, send, path):
        from starlette.responses import HTMLResponse, JSONResponse
        if path in CLOSED_PAGES and scope["method"] == "GET":
            resp = HTMLResponse(_STUB, status_code=403, headers={"Cache-Control": "no-store"})
        else:
            resp = JSONResponse({"detail": NEED_KIP, "need": "kip"}, status_code=403,
                                headers={"X-Need-Role": "kip", "Cache-Control": "no-store"})
        await resp(scope, receive, send)
