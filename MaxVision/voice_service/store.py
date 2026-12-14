"""store — что распознала модель: data\\voice.db. Звук и картинки не хранятся, только ответ модели."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

_FIELDS = ("id", "ts", "camera", "camera_name", "cls", "conf", "probs", "peak_db", "dur_s", "model", "info")


def _num(v) -> str:
    """Число для CSV с запятой: русский Excel «3.1» читает как дату «03.янв». Значения нет — пусто."""
    return "" if v is None else str(v).replace(".", ",")


class Store:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._c = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, camera TEXT NOT NULL, "
                        "camera_name TEXT, cls TEXT NOT NULL, conf REAL NOT NULL, probs TEXT NOT NULL, peak_db REAL, dur_s REAL, model TEXT)")
        if "info" not in {r[1] for r in self._c.execute("PRAGMA table_info(events)")}:
            self._c.execute("ALTER TABLE events ADD COLUMN info TEXT")        # JSON: confirmed / was / reason (объединение микрофонов, kilns.py)
        self._c.execute("CREATE INDEX IF NOT EXISTS events_ts ON events (ts)")
        self._c.execute("CREATE TABLE IF NOT EXISTS beats (camera TEXT NOT NULL, minute INTEGER NOT NULL, PRIMARY KEY (camera, minute))")
        self._c.commit()

    def add(self, ts: float, camera: str, camera_name: str, cls: str, conf: float, probs: dict, peak_db: float, dur_s: float, model: str, info: Optional[dict] = None) -> int:
        with self._lock:
            cur = self._c.execute("INSERT INTO events (ts, camera, camera_name, cls, conf, probs, peak_db, dur_s, model, info) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                  (ts, camera, camera_name, cls, conf, json.dumps(probs, ensure_ascii=False), peak_db, dur_s, model,
                                   json.dumps(info, ensure_ascii=False) if info else None))
            self._c.commit()
            return cur.lastrowid

    def add_info(self, row: int, patch: dict):
        """Дописать в info записанного события (например, «подтверждено вторым микрофоном»)."""
        with self._lock:
            old = self._c.execute("SELECT info FROM events WHERE id=?", (row,)).fetchone()
            if old is None:
                return
            info = {**json.loads(old[0] or "{}"), **patch}
            self._c.execute("UPDATE events SET info=? WHERE id=?", (json.dumps(info, ensure_ascii=False), row))
            self._c.commit()

    def beat(self, camera: str, ts: float):
        """Отметка: в эту минуту звук камеры принимался и модель была загружена (по ним отчёт отличает простой от «нет данных»)."""
        with self._lock:
            self._c.execute("INSERT OR IGNORE INTO beats (camera, minute) VALUES (?,?)", (camera, int(ts // 60)))
            self._c.commit()

    def beats(self, camera: str, since: float, until: float) -> tuple:
        """(минуты с отметками на отрезке, самая первая минута камеры в базе или None)."""
        with self._lock:
            rows = self._c.execute("SELECT minute FROM beats WHERE camera=? AND minute>=? AND minute<=?", (camera, int(since // 60), int(until // 60))).fetchall()
            first = self._c.execute("SELECT MIN(minute) FROM beats WHERE camera=?", (camera,)).fetchone()[0]
        return {r[0] for r in rows}, first

    def between(self, camera: str, since: float, until: float) -> list:
        """[[время, класс, уверенность, пик дБ, длительность с], …] камеры на отрезке, по возрастанию времени."""
        with self._lock:
            rows = self._c.execute("SELECT ts, cls, conf, peak_db, dur_s FROM events WHERE camera=? AND ts>=? AND ts<=? ORDER BY ts",
                                   (camera, since, until)).fetchall()
        return [list(r) for r in rows]

    def last(self, limit: int = 50, camera: Optional[str] = None) -> list:
        """Последние события, свежие первыми."""
        sql, args = "SELECT %s FROM events" % ", ".join(_FIELDS), []
        if camera:
            sql, args = sql + " WHERE camera=?", [camera]
        with self._lock:
            rows = self._c.execute(sql + " ORDER BY ts DESC, id DESC LIMIT ?", args + [max(1, min(int(limit), 1000))]).fetchall()
        out = [dict(zip(_FIELDS, r)) for r in rows]
        for r in out:
            r["probs"], r["info"] = json.loads(r["probs"]), json.loads(r["info"] or "{}")
        return out

    def history(self, camera: str, since: float, limit: int = 30000) -> list:
        """Для тренда: [[время, класс, уверенность, пик дБ, длительность с], …] камеры с момента since, по возрастанию времени. Не влезло — самые свежие."""
        with self._lock:
            rows = self._c.execute("SELECT ts, cls, conf, peak_db, dur_s FROM events WHERE camera=? AND ts>=? ORDER BY ts DESC LIMIT ?",
                                   (camera, since, limit)).fetchall()
        return [list(r) for r in reversed(rows)]

    def csv_text(self) -> str:
        """Вся таблица в CSV для Excel: разделитель «;», вероятности — по колонке на класс."""
        with self._lock:
            rows = self._c.execute("SELECT %s FROM events ORDER BY ts, id" % ", ".join(_FIELDS)).fetchall()
        items = [dict(zip(_FIELDS, r)) for r in rows]
        for r in items:
            r["probs"] = json.loads(r["probs"])
        classes = sorted({c for r in items for c in r["probs"]})
        out = io.StringIO()
        w = csv.writer(out, delimiter=";", lineterminator="\r\n")
        w.writerow(["время", "камера", "класс", "уверенность", "пик, дБ над фоном", "длительность, с", "модель", *classes])
        for r in items:
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])), r["camera_name"] or r["camera"], r["cls"],
                        _num(round(r["conf"], 4)), _num(r["peak_db"]), _num(r["dur_s"]), r["model"], *[_num(r["probs"].get(c)) for c in classes]])
        return out.getvalue()

    def close(self):
        with self._lock:
            self._c.close()
