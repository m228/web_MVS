"""voice_client — HTTP-клиент к Voice_Service (voice_service/: звук камеры → PT-модель) из основного приложения.

Как level_client: сервис — отдельный процесс рядом, тут только тонкий клиент, БЕЗ системного прокси. Ошибки глушим:
сервис необязателен — вернётся {"error": текст}.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

DEFAULT_URL = "http://127.0.0.1:18775"
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _base(service_url: str) -> str:
    return (service_url or DEFAULT_URL).rstrip("/")


def _open(service_url: str, path: str, body=None, raw: Optional[bytes] = None, timeout: float = 5.0) -> bytes:
    if raw is not None:
        data, headers = raw, {"Content-Type": "application/octet-stream"}
    elif body is not None:
        data, headers = json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"}
    else:
        data, headers = None, {}
    req = urllib.request.Request(_base(service_url) + path, data=data, method="POST" if data is not None else "GET", headers=headers)
    with _opener.open(req, timeout=timeout) as r:
        return r.read()


def _call(service_url: str, path: str, body=None, raw: Optional[bytes] = None, timeout: float = 5.0) -> dict:
    try:
        return json.loads(_open(service_url, path, body, raw, timeout).decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return {"error": json.loads(e.read().decode("utf-8")).get("error") or "HTTP %d" % e.code}
        except Exception:
            return {"error": "HTTP %d" % e.code}
    except Exception:
        return {"error": "Voice_Service не отвечает (%s)" % _base(service_url)}


def health(service_url: str, timeout: float = 1.0) -> Optional[dict]:
    """Статус сервиса или None, если не запущен."""
    r = _call(service_url, "/health", timeout=timeout)
    return None if "error" in r else r


def state(service_url: str, timeout: float = 2.0) -> dict:
    return _call(service_url, "/state", timeout=timeout)


def events(service_url: str, limit: int = 50, camera: str = "", timeout: float = 3.0) -> dict:
    return _call(service_url, "/events?" + urllib.parse.urlencode({"limit": int(limit), "camera": camera}), timeout=timeout)


def history(service_url: str, camera: str, window: float, timeout: float = 5.0) -> dict:
    """Распознанное камерой за последние window секунд — для тренда."""
    return _call(service_url, "/history?" + urllib.parse.urlencode({"camera": camera, "window": float(window)}), timeout=timeout)


def report(service_url: str, camera: str, back: int, stall_min: float, timeout: float = 10.0) -> dict:
    """Отчёт за смену (back=0 — идущая)."""
    return _call(service_url, "/report?" + urllib.parse.urlencode({"camera": camera, "back": int(back), "stall_min": float(stall_min)}), timeout=timeout)


def report_csv(service_url: str, camera: str, back: int, stall_min: float, name: str = "", timeout: float = 30.0) -> Optional[tuple]:
    """(байты CSV, заголовок Content-Disposition) или None."""
    q = urllib.parse.urlencode({"camera": camera, "back": int(back), "stall_min": float(stall_min), "name": name})
    try:
        with _opener.open(_base(service_url) + "/report.csv?" + q, timeout=timeout) as r:
            return r.read(), r.headers.get("Content-Disposition") or 'attachment; filename="smena.csv"'
    except Exception:
        return None


def events_csv(service_url: str, timeout: float = 30.0) -> Optional[bytes]:
    try:
        return _open(service_url, "/events.csv", timeout=timeout)
    except Exception:
        return None


def models(service_url: str, timeout: float = 2.0) -> dict:
    return _call(service_url, "/models", timeout=timeout)


def model_upload(service_url: str, data: bytes, name: str = "model.pt", timeout: float = 180.0) -> dict:
    """Залить .pt (сырые байты) — сервис сохранит в model/ и горячо загрузит."""
    return _call(service_url, "/model/upload?name=" + urllib.parse.quote(name), raw=data, timeout=timeout)


def kilns_set(service_url: str, cameras: dict, timeout: float = 5.0) -> dict:
    """Привязка камер к печам: {камера: {"kiln": 1|2|None, "hears": 1|2|None}}."""
    return _call(service_url, "/kilns/config", body={"cameras": cameras}, timeout=timeout)


def model_load(service_url: str, path: str, timeout: float = 120.0) -> dict:
    return _call(service_url, "/model/load", body={"path": path}, timeout=timeout)
