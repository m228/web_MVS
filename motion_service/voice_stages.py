"""voice_stages — этапы печи (сброс, засыпка) по ответам Voice_Service, а не по громкости.

Раньше этап решала громкость: «первый звук — сброс, следующий через 8–45 с — засыпка». Печи она не различала: звук соседа между нашими
сбросом и засыпкой давал «сброс, засыпка, сброс». Теперь этап — это то, что назвала модель для камеры: класс 1_pervyj — сброс, 2_vtoroj — засыпка.
Звук соседа, шум и «довески» этапом не становятся. Запасного счёта по громкости нет: Voice не отвечает — этап «Voice не отвечает», код ожидания.

Простой «печь не грузит» (stall): от последней своей засыпки прошло больше stall_s. Считается только пока Voice слышит камеру: не отвечает,
не слышит звук или без модели — это «нет данных», а не простой, и отсчёт начинается заново с того момента, как Voice снова слушает.
«Печь, вероятно, полная»: два сброса в пределах DOUBLE_S — колокол не смог опуститься и открывался повторно (10 из 10 двойных сбросов
01–03.12, прослушаны на слух; с уровнемером не сверялось). Повторный сброс считается, только если он не короче FULL_MIN_S и назван
с уверенностью от FULL_MIN_CONF: 04.12 07:37 довесок (1,3 с, 60 %) назвали вторым сбросом, а у тех десяти повтор был от 4,4 с и от 99 %.
Пометка держится до следующего обычного сброса; на код в ПЛК не влияет.

Засыпка взята за основу, потому что на сверке со SCADA 03.12 она совпала с ходом скипа 52 раза из 52. Сбросы: два в пределах DOUBLE_S —
один (затвор открывали в два приёма), тише DROP_MIN_DB над фоном — не сброс (подтверждённый ложный был 31 дБ, настоящие от 38).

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
from bisect import bisect_right
from typing import Callable, Optional

log = logging.getLogger("motion.voice")

DEFAULT_URL = "http://127.0.0.1:18775"
CLASS_STAGE = {"1_pervyj": "drop", "2_vtoroj": "load"}
STAGE_CODE = {"wait": 0, "drop": 1, "load": 2, "stall": 4}      # номер этапа в истории (таблица sound), как HIST_STAGES в motion_sound
DOUBLE_S = 25.0               # сбросы (засыпки) не дальше этого друг от друга считаются одним
DROP_MIN_DB = 35.0            # «сброс» тише — не считаем
FULL_MIN_S, FULL_MIN_CONF = 3.0, 0.9   # повторный сброс короче или с меньшей уверенностью пометку «печь полная» не ставит
DEAF_S = 30.0                 # Voice не опрашивался дольше — что было в это время, не знаем: отсчёт простоя заново
STALL_LOOKBACK_S = 43200.0    # столько истории берём до окна графика, чтобы увидеть простой, начавшийся раньше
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
        self.last_load: Optional[float] = None
        self.seen_drop: Optional[float] = None     # последний сброс и засыпка, в том числе записанные до запуска: по ним склеиваются двойные
        self.seen_load: Optional[float] = None
        self.drop_solid = False                    # годится ли последний сброс (seen_drop) как повторный для «печь полная»
        self.full_at: Optional[float] = None       # последний двойной сброс, после которого обычного ещё не было: печь, вероятно, полная
        self.oldest: Optional[float] = None        # самое раннее из последних событий: засыпки среди них нет — она была раньше
        self.ok_since: Optional[float] = None      # с какого времени Voice непрерывно отвечает
        self.heard_since: Optional[float] = None   # с какого времени Voice непрерывно слышит камеру (говорит сам Voice)
        self.why = ""                              # почему этапов нет, хотя Voice отвечает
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
        if c.polled_at is not None and now - c.polled_at > DEAF_S:
            c.ok_since = None
        c.polled_at = now
        if c.started is None:
            c.started = now
        try:
            events = self.fetch("%s/events?limit=30&camera=%s" % (self.url, urllib.parse.quote(cid)))["events"]
        except Exception as e:  # noqa: BLE001 — нет связи с Voice: этап «Voice не отвечает», сервис не падает
            if c.ok or not c.error:
                log.warning("[%s] Voice_Service не отвечает: %s", cid, e)
            c.ok, c.error, c.why, c.ok_since = False, str(e)[:120], "", None
            return c
        if not c.ok and c.error:
            log.info("[%s] Voice_Service снова отвечает", cid)
        c.ok, c.error = True, ""
        try:
            health = self.fetch("%s/state" % self.url)
        except Exception:  # noqa: BLE001 — нет подробностей о Voice: этапы по его ответам всё равно считаем
            health = {}
        mine = next((x for x in health.get("cameras") or [] if x.get("id") == cid), None)
        c.why = ("в Voice не загружена модель" if "model" in health and not health["model"]
                 else "Voice не слышит камеру" if mine is not None and mine.get("ok") is False else "")
        c.heard_since = mine.get("heard_since") if mine else None
        if c.why:
            c.ok_since = None
        elif c.ok_since is None:
            c.ok_since = now
        if events:
            c.oldest = min(e["ts"] for e in events)
        for e in sorted(events, key=lambda x: (x["ts"], x["id"])):
            if e["id"] in c.seen:
                continue
            c.seen.add(e["id"])
            stage = CLASS_STAGE.get(e["cls"])
            if stage is None or weak_drop(stage, e.get("peak_db")):
                continue
            prev = c.seen_drop if stage == "drop" else c.seen_load
            repeat = prev is not None and abs(e["ts"] - prev) <= DOUBLE_S          # ответ по старому звуку может прийти позже нового
            if stage == "drop":
                newest = prev is None or e["ts"] >= prev
                solid = solid_repeat(e.get("conf"), e.get("dur_s"))
                if repeat:
                    if solid if newest else c.drop_solid:      # судим по тому из двух звуков, что позже по времени
                        c.full_at = max(e["ts"], prev)
                elif c.full_at is not None and e["ts"] > c.full_at:
                    c.full_at = None
                if newest:
                    c.drop_solid = solid
                c.seen_drop = max(e["ts"], prev or 0.0)
            else:
                c.seen_load = max(e["ts"], prev or 0.0)
                c.last_load = c.seen_load
            if not c.primed:
                continue
            if stage == "drop":
                c.drops += not repeat
                c.last_drop = e["ts"]
            else:
                c.loads += not repeat
            c.active.append((max(e["ts"] + float(e.get("dur_s") or 0.0), now + HOLD_S), stage, e["ts"]))
        c.primed = True
        if len(c.seen) > SEEN_MAX:
            c.seen = {e["id"] for e in events}
        return c

    @staticmethod
    def _stall_from(c: _Cam) -> Optional[float]:
        """С какого времени печь не грузит, насколько это известно: последняя засыпка, но не раньше, чем Voice начал слушать."""
        heard = c.heard_since if c.heard_since is not None else c.ok_since
        if heard is None:
            return None
        return max(heard, c.last_load if c.last_load is not None else (c.oldest or 0.0))

    def state(self, cid: str, now: Optional[float] = None, stall_s: float = 0.0) -> dict:
        """Этап камеры сейчас: {ok, stage ('drop' | 'load' | 'wait' | 'stall' | 'novoice'), since (с какого времени), drops, loads,
        last_drop, full_at (время двойного сброса: печь, вероятно, полная), error}. stall_s — через сколько секунд без засыпки «печь не грузит» (0 — не считать)."""
        now = self.clock() if now is None else now
        with self._lock:
            c = self._poll(cid, now)
            live = [a for a in c.active if a[0] > now]
            if len(live) != len(c.active):
                c.last_end = max([a[0] for a in c.active] + [c.last_end or 0.0])
                c.active = live
            out = {"ok": c.ok and not c.why, "drops": int(c.drops), "loads": int(c.loads), "last_drop": c.last_drop, "error": c.why or c.error,
                   "answers": c.ok, "full_at": c.full_at if c.ok and not c.why else None}
            if not c.ok or c.why:
                return {**out, "stage": "novoice", "since": None}
            if live:
                _until, stage, start = max(live, key=lambda a: a[2])
                return {**out, "stage": stage, "since": start}
            quiet = self._stall_from(c)
            if stall_s > 0 and quiet is not None and now - quiet > stall_s:
                return {**out, "stage": "stall", "since": quiet}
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
            events = [(r[0], float(r[4] or 0.0), CLASS_STAGE[r[1]]) for r in rows if r[1] in CLASS_STAGE and not weak_drop(CLASS_STAGE[r[1]], r[3])]
        except Exception as e:  # noqa: BLE001
            if not hit or hit[2] is not None:
                log.warning("[%s] история Voice_Service не прочиталась: %s", cid, e)
            events = None                                          # отказ тоже помним на HIST_CACHE_S: панель не должна ждать таймаут на каждый запрос
        with self._lock:
            self._hist[cid] = (now, window, events)
        return events


def weak_drop(stage: str, peak_db) -> bool:
    """Слишком тихий «сброс»: настоящие намного громче."""
    return stage == "drop" and peak_db is not None and float(peak_db) < DROP_MIN_DB


def solid_repeat(conf, dur_s) -> bool:
    """Повторный сброс похож на настоящий (то же правило, что в voice_service/shift.py). Нет значения — не отбрасываем."""
    return (dur_s is None or float(dur_s) >= FULL_MIN_S) and (conf is None or float(conf) >= FULL_MIN_CONF)


def stage_codes(events: list, rows: list, step: int, stall_s: float = 0.0) -> list:
    """Номер этапа для каждой корзины истории звука: rows — [(время последней секунды корзины, …)], корзина — step секунд от кратного step.
    Самый «старший» из этапов, звук которых пересекает корзину; звуков нет, а последняя засыпка раньше stall_s — простой."""
    loads = sorted(ts for ts, _dur, st in events if st == "load")
    out = []
    for r in rows:
        lo = (int(r[0]) // step) * step
        hi = lo + step
        code = max([STAGE_CODE[st] for ts, dur, st in events if ts < hi and ts + max(dur, 1.0) > lo] + [0])
        i = bisect_right(loads, lo)
        if not code and stall_s > 0 and i and lo - loads[i - 1] > stall_s:
            code = STAGE_CODE["stall"]
        out.append(code)
    return out
