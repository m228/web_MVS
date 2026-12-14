"""Отчёт о вылете: что произошло, и один zip со всем, что нужно для разбора.

Пишет надзиратель (crash_guard) в момент, когда приложение уже упало; читает само приложение после перезапуска (плашка на
странице, «Скачать отчёт», сообщение в Telegram). Всё лежит в logs\\crashes:
  crash_<дата_время>.zip  — отчёт (храним последние KEEP);
  state.json              — список вылетов с отметками seen (плашку закрыли) и reported (ушло в мониторинг);
  last_crash.txt          — трогается при каждом вылете: по нему update.ps1 видит, что новая версия падала.
"""
import json
import os
import re
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Optional

KEEP = 30
DIR_NAME = "crashes"
MARKER = "last_crash.txt"
# что кладём в отчёт и сколько с конца: (файл относительно папки программы, байт)
TAILS = (("logs/crash.log", 200_000), ("logs/app.log", 600_000), ("logs/events.log", 800_000), ("logs/guard.log", 100_000),
         ("update.log", 100_000))

_lock = threading.RLock()
# пароль камеры: rtsp://логин:пароль@хост, в строке запроса он же в виде %3A…%40, и параметр password=
_SECRETS = (
    # до ПОСЛЕДНЕГО @ перед адресом: в пароле бывают @, / и пробелы
    (re.compile(r"(://[^:/@\s\"']+:)[^\r\n\"']*@(?=[\w.\-\[\]]+(?::\d+)?(?:[/?\s\"',;)}\\]|$))", re.M), r"\1***@"),
    (re.compile(r"(?i)(%3A%2F%2F(?:(?!%3A|%40)[^&\s\"])+%3A)[^&\s\"]*%40"), r"\1***%40"),
    (re.compile(r"(?i)([?&](?:password|passwd|pwd|token)=)[^&\s\"]+"), r"\1***"),
    (re.compile(r'(?i)("(?:password|passwd|pwd|token)"\s*:\s*")[^"]*"'), r'\1***"'),
)
_CREATE_NO_WINDOW = 0x08000000


def mask(text: str) -> str:
    for rx, repl in _SECRETS:
        text = rx.sub(repl, text)
    return text


def crash_dir(data_dir) -> Path:
    return Path(data_dir) / "logs" / DIR_NAME


def describe(kind: str, code: Optional[int]) -> str:
    """Причина по-русски для плашки и Telegram."""
    if kind == "hang":
        return "приложение зависло (перестало отвечать)"
    if kind == "start":
        return "приложение не запустилось, код %s" % code_hex(code)
    known = {0xC0000005: "обращение к чужой памяти", 0xC0000374: "порча памяти (heap)", 0xC0000409: "переполнение буфера",
             0xC00000FD: "переполнение стека", 3: "ошибка запуска или аварийный выход библиотеки", 1: "процесс завершён с ошибкой"}
    value = (code or 0) & 0xFFFFFFFF
    return "вылет, код %s%s" % (code_hex(code), " — " + known[value] if value in known else "")


def code_hex(code: Optional[int]) -> str:
    if code is None:
        return "?"
    value = code & 0xFFFFFFFF
    return "0x%08X" % value if value > 255 else str(value)


def _tail(path: Path, limit: int) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            text = f.read().decode("utf-8", "replace")
        # обрезанную первую строку выбрасываем: в ней мог остаться хвост пароля без начала адреса
        return text.split("\n", 1)[-1] if size > limit else text
    except OSError:
        return None


def windows_events(timeout: float = 20) -> str:
    """Последние записи Windows об аварийном завершении и зависании (журнал Application, 1000/1002)."""
    if os.name != "nt":
        return ""
    query = "*[System[(EventID=1000 or EventID=1002)]]"
    try:
        r = subprocess.run(["wevtutil", "qe", "Application", "/q:" + query, "/c:8", "/rd:true", "/f:text"], capture_output=True,
                           timeout=timeout, creationflags=_CREATE_NO_WINDOW)
    except Exception as e:
        return "не прочитал журнал Windows: %s" % e
    raw = r.stdout or r.stderr or b""
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace")


def load(data_dir) -> list:
    """Список вылетов, старые первыми. Битый или отсутствующий state.json — пустой список."""
    try:
        data = json.loads((crash_dir(data_dir) / "state.json").read_text(encoding="utf-8"))
        return [x for x in data.get("items", []) if isinstance(x, dict) and x.get("id")]
    except (OSError, ValueError, AttributeError):
        return []


def _store(data_dir, items: list) -> None:
    d = crash_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "state.json.tmp"
    tmp.write_text(json.dumps({"items": items[-KEEP:]}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, d / "state.json")


def record(data_dir, kind: str, code: Optional[int], uptime_s: float, version: str = "", now: Optional[float] = None,
           events_fn=windows_events) -> dict:
    """Записать вылет и собрать zip. Ошибки сбора не бросаются: перезапуск важнее отчёта."""
    now = time.time() if now is None else now
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
    d = crash_dir(data_dir)
    item = {"id": stamp, "t": now, "kind": kind, "code": code, "uptime_s": round(uptime_s), "version": version,
            "text": describe(kind, code), "file": "", "seen": False, "reported": False}
    with _lock:
        d.mkdir(parents=True, exist_ok=True)
        items = load(data_dir)
        n = 1
        while any(x["id"] == item["id"] for x in items):
            n += 1
            item["id"] = "%s-%d" % (stamp, n)
        try:
            (d / MARKER).write_text(item["id"], encoding="utf-8")
        except OSError:
            pass
        name = "crash_%s.zip" % item["id"]
        try:
            info = ["MaxVision %s" % (version or "?"), "время вылета: %s" % time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(now)),
                    "что случилось: %s" % item["text"], "проработало до этого: %d с" % item["uptime_s"], "компьютер: %s" % os.environ.get("COMPUTERNAME", "?")]
            with zipfile.ZipFile(d / name, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("info.txt", "\n".join(info) + "\n")
                for rel, limit in TAILS:
                    text = _tail(Path(data_dir) / rel, limit)
                    if text is not None:
                        z.writestr(Path(rel).name, mask(text))
                z.writestr("windows_events.txt", mask(events_fn() or ""))
            item["file"] = name
        except Exception as e:
            item["error"] = str(e)
        items.append(item)
        for old in items[:-KEEP]:
            if old.get("file"):
                try:
                    (d / old["file"]).unlink()
                except OSError:
                    pass
        _store(data_dir, items)
    return item


def _mark(data_dir, key: str, ids) -> None:
    with _lock:
        items = load(data_dir)
        changed = False
        for x in items:
            if x["id"] in ids and not x.get(key):
                x[key] = changed = True
        if changed:
            _store(data_dir, items)


def mark_seen(data_dir) -> None:
    _mark(data_dir, "seen", [x["id"] for x in load(data_dir)])


def mark_reported(data_dir, ids) -> None:
    _mark(data_dir, "reported", list(ids))


def unreported(data_dir) -> list:
    return [x for x in load(data_dir) if not x.get("reported")]


def latest_unseen(data_dir) -> Optional[dict]:
    items = [x for x in load(data_dir) if not x.get("seen")]
    if not items:
        return None
    return dict(items[-1], count=len(items))


def report_path(data_dir, crash_id: str) -> Optional[Path]:
    """Файл отчёта по id из списка (никаких путей от клиента)."""
    for x in load(data_dir):
        if x["id"] == crash_id and x.get("file"):
            p = crash_dir(data_dir) / Path(x["file"]).name
            return p if p.is_file() else None
    return None
