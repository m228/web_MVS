"""voice_stages — этапы печи (сброс, засыпка) по ответам Voice_Service, а не по громкости.

Раньше этап решала громкость: «первый звук — сброс, следующий через 8–45 с — засыпка». Печи она не различала: звук соседа между нашими
сбросом и засыпкой давал «сброс, засыпка, сброс». Теперь этап — это то, что назвала модель для камеры: класс 1_pervyj — сброс, 2_vtoroj — засыпка.
Звук соседа, шум и «довески» этапом не становятся. Запасного счёта по громкости нет: Voice не отвечает — этап «Voice не отвечает», код ожидания.

Модель отвечает через несколько секунд после начала звука (ей нужна картинка на 6 с), этап и код появляются с этой задержкой.
Код этапа держится, пока идёт звук, и не меньше HOLD_S с момента, когда ответ получен (сценарий пишет в ПЛК раз в секунду).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from typing import Callable, Optional

log = logging.getLogger("motion.voice")

DEFAULT_URL = "http://127.0.0.1:18775"
CLASS_STAGE = {"1_pervyj": "drop", "2_vtoroj": "load"}
STAGE_CODE = {"wait": 0, "drop": 1, "load": 2}      # номер этапа в истории (таблица sound), как HIST_STAGES в motion_sound
HOLD_S = 3.0
POLL_S = 1.0                  # не чаще раза в секунду на камеру
HIST_CACHE_S = 3.0
TIMEOUT_S = 2.0
SEEN_MAX = 2000
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # localhost — без системного прокси


def _get(url: str):
    with _opener.open(url, timeout=TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8"))


class _Cam:
    def __init__(self):
        self.seen: set = set()
        self.primed = False                   # первый опрос только запоминает уже записанное: старое не считается и этапа не даёт
        self.polled_at: Optional[float] = None
        self.started: Optional[float] = None
        self.ok = False
        self.error = ""
        self.drops = self.loads = 0
        self.last_drop: Optional[float] = None
        self.last_end: Optional[float] = None
        self.active: list = []                # [(до какого времени держим, этап, начало звука)]


class VoiceStages:
    def __init__(self, url: Optional[str] = None, fetch: Callable = _get, clock: Callable = time.time):
        self.url = (url or os.environ.get("VOICE_URL") or DEFAULT_URL).rstrip("/")
        self.fetch, self.clock = fetch, clock
        self._cams: dict[str, _Cam] = {}
        self._hist: dict[str, tuple] = {}     # камера → (когда взято, окно, события)
        self._lock = threading.Lock()

    def _poll(self, cid: str, now: float) -> _Cam:
        c = self._cams.setdefault(cid, _Cam())
        if c.polled_at is not None and now - c.polled_at < POLL_S:
            return c
        c.polled_at = now
        if c.started is None:
            c.started = now
        try:
            events = self.fetch("%s/events?limit=30&camera=%s" % (self.url, urllib.parse.quote(cid)))["events"]
        except Exception as e:  # noqa: BLE001 — нет связи с Voice: этап «Voice не отвечает», сервис не падает
            if c.ok or not c.error:
                log.warning("[%s] Voice_Service не отвечает: %s", cid, e)
            c.ok, c.error = False, str(e)[:120]
            return c
        if not c.ok and c.error:
            log.info("[%s] Voice_Service снова отвечает", cid)
        c.ok, c.error = True, ""
        for e in sorted(events, key=lambda x: (x["ts"], x["id"])):
            if e["id"] in c.seen:
                continue
            c.seen.add(e["id"])
            stage = CLASS_STAGE.get(e["cls"])
            if stage is None or not c.primed:
                continue
            if stage == "drop":
                c.drops += 1
                c.last_drop = e["ts"]
            else:
                c.loads += 1
            c.active.append((max(e["ts"] + float(e.get("dur_s") or 0.0), now + HOLD_S), stage, e["ts"]))
        c.primed = True
        if len(c.seen) > SEEN_MAX:
            c.seen = {e["id"] for e in events}
        return c

    def state(self, cid: str, now: Optional[float] = None) -> dict:
        """Этап камеры сейчас: {ok, stage ('drop' | 'load' | 'wait' | 'novoice'), since (с какого времени), drops, loads, last_drop, error}."""
        now = self.clock() if now is None else now
        with self._lock:
            c = self._poll(cid, now)
            live = [a for a in c.active if a[0] > now]
            if len(live) != len(c.active):
                c.last_end = max([a[0] for a in c.active] + [c.last_end or 0.0])
                c.active = live
            out = {"ok": c.ok, "drops": c.drops, "loads": c.loads, "last_drop": c.last_drop, "error": c.error}
            if not c.ok:
                return {**out, "stage": "novoice", "since": None}
            if live:
                _until, stage, start = max(live, key=lambda a: a[2])
                return {**out, "stage": stage, "since": start}
            return {**out, "stage": "wait", "since": c.last_end or c.started}

    def history_events(self, cid: str, window: float, now: Optional[float] = None) -> Optional[list]:
        """Свои звуки камеры за последние window секунд: [(начало, длительность, этап)] по возрастанию времени. None — Voice не отвечает."""
        now = self.clock() if now is None else now
        with self._lock:
            hit = self._hist.get(cid)
            if hit and now - hit[0] < HIST_CACHE_S and hit[1] >= window:
                return hit[2]
        try:
            rows = self.fetch("%s/history?camera=%s&window=%d" % (self.url, urllib.parse.quote(cid), int(window)))["events"]
            events = [(r[0], float(r[4] or 0.0), CLASS_STAGE[r[1]]) for r in rows if r[1] in CLASS_STAGE]
        except Exception as e:  # noqa: BLE001
            if not hit or hit[2] is not None:
                log.warning("[%s] история Voice_Service не прочиталась: %s", cid, e)
            events = None                                          # отказ тоже помним на HIST_CACHE_S: панель не должна ждать таймаут на каждый запрос
        with self._lock:
            self._hist[cid] = (now, window, events)
        return events


def stage_codes(events: list, rows: list, step: int) -> list:
    """Номер этапа для каждой корзины истории звука: rows — [(время последней секунды корзины, …)], корзина — step секунд от кратного step.
    Самый «старший» из этапов, звук которых пересекает корзину."""
    out = []
    for r in rows:
        lo = (int(r[0]) // step) * step
        hi = lo + step
        out.append(max([STAGE_CODE[st] for ts, dur, st in events if ts < hi and ts + max(dur, 1.0) > lo] + [0]))
    return out
