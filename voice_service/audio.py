"""audio — из потока звука в картинку для модели: уровень, фон, событие, спектрограмма. Только numpy, без сети и модели.

    уровень   энергия 2–8 кГц окном 1024 отсчёта с шагом 20 мс, сглаженная по 0,5 с;
    фон       медиана уровня за последние 5 минут;
    событие   уровень выше фона на threshold_db; тише дольше 0,7 с — событие кончилось; короче 0,6 с — не событие;
    картинка  6 с, из них 1,5 с до начала основной части звука.

Картинка (picture) и поиск основной части повторяют нарезку, на которой модель училась (tmp/sound_lab/split.py):
менять частоту, окно, шкалу яркости или палитру можно только вместе с переобучением.
"""
from __future__ import annotations

from collections import deque
from typing import Optional

import numpy as np

SR = 32000
STEP = 0.02                      # шаг уровня, с
NFFT = 1024
HOP = int(STEP * SR)
SMOOTH = int(0.5 / STEP)         # 25 шагов
WINDOW_S, LEAD_S = 6.0, 1.5
SIZE = 320
FMAX = 10000
DB_RANGE = (-105.0, -22.0)       # ОДНА шкала яркости на все картинки

BG_S = 300.0                     # за сколько секунд считается фон
BG_MIN_S = 30.0                  # раньше этого фона ещё нет — «слушаю фон»
BG_EVERY = 25                    # в фон идёт каждый 25-й шаг (раз в 0,5 с)
GAP_S = 0.7
MIN_S = 0.6
SPLIT_DEPTH = 6.0                # провал уровня внутри события не меньше стольких дБ от предыдущего пика …
SPLIT_RISE = 8.0                 # … и за ним подъём не меньше стольких дБ: начался второй звук поверх первого
FADE_S = 0.05
MAX_S = 10.0                     # дольше — классифицируем начало, не дожидаясь конца
BUFFER_S = 30.0
SILENT_DB = -85.0                # тише — не звук, а нули (микрофон выключен): в фон не берём

_WIN = np.hanning(NFFT).astype(np.float32)
_LO, _HI = int(2000 * NFFT / SR), int(8000 * NFFT / SR) + 1
_LUT: Optional[np.ndarray] = None


def _magma() -> np.ndarray:
    global _LUT
    if _LUT is None:
        from matplotlib import colormaps
        _LUT = colormaps["magma"]
    return _LUT


def picture(x: np.ndarray):
    """Спектрограмма куска WINDOW_S секунд: PIL-картинка SIZE×SIZE, низкие частоты внизу."""
    from PIL import Image
    need = int(WINDOW_S * SR)
    x = np.pad(x[:need], (0, max(0, need - len(x))))
    starts = np.linspace(0, need - NFFT, SIZE * 2).astype(int)
    frames = x[starts[:, None] + np.arange(NFFT)] * _WIN
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2 / (_WIN.sum() ** 2)
    power = power[:, :int(FMAX * NFFT / SR) + 1]
    power = (power[0::2] + power[1::2]) / 2
    db = 10 * np.log10(power + 1e-14)
    gray = np.clip((db - DB_RANGE[0]) / (DB_RANGE[1] - DB_RANGE[0]), 0, 1).T[::-1]
    rgb = (_magma()(gray)[..., :3] * 255).astype(np.uint8)
    return Image.fromarray(rgb).resize((SIZE, SIZE), Image.BILINEAR)


def main_offset(rel: np.ndarray) -> float:
    """Где в событии начинается основная часть звука (с от начала события): первое место, где громко (не тише пика
    минус 10 дБ) и так остаётся ещё некоторое время; нет такого — самое громкое место."""
    peak = float(rel.max())
    loud = rel >= peak - 10
    need = min(int(1.5 / STEP), max(int(loud.sum()) // 2, 1))
    share = np.convolve(loud, np.ones(need) / need, mode="full")[need - 1:]
    hit = np.flatnonzero(loud & (share[:len(loud)] >= 0.8))
    return (int(hit[0]) if len(hit) else int(np.argmax(rel))) * STEP


def split_points(rel: np.ndarray, depth: Optional[float] = None, rise: Optional[float] = None) -> list:
    """Шаги, где один звук кончается и сразу, без тишины, начинается другой: локальный минимум уровня, до которого уровень падал
    не меньше чем на depth дБ от пика левой части, а после него поднялся не меньше чем на rise дБ (в пределах 3 с)."""
    depth = SPLIT_DEPTH if depth is None else depth
    rise = SPLIT_RISE if rise is None else rise
    n, win, look = len(rel), int(0.75 / STEP), int(3.0 / STEP)
    pts, last = [], 0
    for m in range(win, n - win):
        if rel[m] > rel[m - win:m + win + 1].min():
            continue
        if (m - last) * STEP < MIN_S:
            continue
        if rel[last:m].max() - rel[m] >= depth and rel[m:m + look].max() - rel[m] >= rise:
            pts.append(m)
            last = m
    return pts


class Detector:
    """Чистая логика: feed(отсчёты) → список готовых событий {at_s, dur_s, peak_db, clip}.

    at_s — начало события в секундах от начала потока; clip — WINDOW_S секунд звука для картинки."""

    def __init__(self, threshold_db: float = 30.0, bg_s: float = BG_S, bg_min_s: float = BG_MIN_S, gap_s: float = GAP_S, split: bool = True):
        self.threshold = float(threshold_db)
        self.split = split                       # делить событие, где второй звук поднялся поверх первого (см. split_points)
        self.gap_s = float(gap_s)                # тише дольше этого — событие кончилось
        self.bg_hist: deque = deque(maxlen=int(bg_s / (STEP * BG_EVERY)))
        self.bg_min = max(1, int(bg_min_s / (STEP * BG_EVERY)))
        self.bg: Optional[float] = None
        self.rel: Optional[float] = None
        self.restart()

    def restart(self):
        """Звук прерывался: буфер и текущее событие забываем, фон оставляем."""
        self._audio = np.zeros(0, np.float32)
        self._base = 0                       # номер (в потоке) первого отсчёта в буфере
        self._energy: list = []              # энергия шагов, ещё нужных для сглаживания
        self._energy_base = 0                # номер шага первой из них
        self._next = 0                       # следующий шаг, для которого считать энергию
        self._level_at = 0                   # следующий шаг, для которого считать уровень
        self._ev: Optional[dict] = None      # идущее событие
        self._skip = False                   # хвост слишком длинного звука: ждём тишины
        self._ready: list = []               # события, которым не хватает звука на картинку
        self._quiet = 0
        self._mute = 0                       # подряд шагов с уровнем «нули» (SILENT_DB)

    @property
    def silent_s(self) -> float:
        """Сколько секунд подряд на входе нули (микрофон выключен или отвалился)."""
        return self._mute * STEP

    @property
    def seconds(self) -> float:
        return (self._base + len(self._audio)) / SR

    @property
    def listening(self) -> bool:
        return len(self.bg_hist) < self.bg_min

    def feed(self, x: np.ndarray) -> list:
        self._audio = np.concatenate((self._audio, np.asarray(x, np.float32)))
        total = self._base + len(self._audio)
        n = (total - NFFT) // HOP + 1 - self._next if total >= NFFT else 0
        if n > 0:
            idx = (np.arange(self._next, self._next + n) * HOP - self._base)[:, None] + np.arange(NFFT)
            power = np.abs(np.fft.rfft(self._audio[idx] * _WIN, axis=1)[:, _LO:_HI]) ** 2
            self._energy.extend(power.sum(axis=1).tolist())
            self._next += n
        half = SMOOTH // 2
        while self._level_at + half < self._next:          # уровень по центрированному окну, как при нарезке
            i = self._level_at
            a = max(i - half, self._energy_base) - self._energy_base
            part = self._energy[a:i + half + 1 - self._energy_base]
            self._step(i, float(10 * np.log10(sum(part) / len(part) + 1e-9)))
            self._level_at += 1
        drop = self._level_at - half - self._energy_base
        if drop > 0:
            del self._energy[:drop]
            self._energy_base += drop
        out = self._collect()
        keep = int(BUFFER_S * SR)
        if len(self._audio) > keep:
            cut = len(self._audio) - keep
            self._audio, self._base = self._audio[cut:], self._base + cut
        return out

    def _step(self, i: int, db: float):
        self._mute = self._mute + 1 if db <= SILENT_DB else 0
        if i % BG_EVERY == 0 and db > SILENT_DB:
            self.bg_hist.append(db)
            if len(self.bg_hist) >= self.bg_min:
                self.bg = float(np.median(self.bg_hist))
        if self.bg is None:
            self.rel = None
            return
        self.rel = db - self.bg
        loud = self.rel > self.threshold
        if self._skip:
            self._quiet = 0 if loud else self._quiet + 1
            if self._quiet * STEP > self.gap_s:
                self._skip = False
            return
        ev = self._ev
        if ev is None:
            if loud:
                self._ev = {"from": i, "rel": [self.rel], "last": i}
            return
        ev["rel"].append(self.rel)
        if loud:
            ev["last"] = i
        ended = (i - ev["last"]) * STEP > self.gap_s
        long = (i - ev["from"]) * STEP >= MAX_S
        if ended or long:
            self._close(ev)
            self._ev = None
            self._skip, self._quiet = long and not ended, 0

    def _close(self, ev: dict):
        n = ev["last"] - ev["from"] + 1
        dur = (n - 1) * STEP
        if dur < MIN_S - 1e-9:
            return
        rel = np.asarray(ev["rel"][:n], np.float32)
        start = ev["from"] * STEP
        item = {"at_s": start, "dur_s": round(dur, 2), "peak_db": round(float(rel.max()), 1), "clip_from": max(start + main_offset(rel) - LEAD_S, 0.0), "rel": rel}
        if self.bg is not None:
            item["abs_db"] = round(item["peak_db"] + self.bg, 1)        # пик по абсолютной шкале: микрофоны двух камер сравниваются только так
        bounds = [0] + (split_points(rel) if self.split else []) + [n]
        parts = []                                   # куски окна, если в нём второй звук поднялся поверх первого (см. overlap.py)
        for k, (i, j) in enumerate(zip(bounds, bounds[1:])):
            seg = rel[i:j]
            sdur = (len(seg) - 1) * STEP
            if sdur < MIN_S - 1e-9:
                continue
            s0 = (ev["from"] + i) * STEP
            parts.append({"at_s": s0, "dur_s": round(sdur, 2), "peak_db": round(float(seg.max()), 1), "clip_from": max(s0 + main_offset(seg) - LEAD_S, 0.0),
                          "mask_to": s0 if k else None, "mask_from": (ev["from"] + j) * STEP if j < n else None})
            if self.bg is not None:
                parts[-1]["abs_db"] = round(parts[-1]["peak_db"] + self.bg, 1)
        if len(parts) > 1:
            item["parts"] = parts
        self._ready.append(item)

    def _cut(self, clip_from: float, mask_to: Optional[float] = None, mask_from: Optional[float] = None) -> np.ndarray:
        """WINDOW_S секунд звука от clip_from; прежний звук (до mask_to) и следующий (после mask_from) гасятся с короткой плавной кромкой."""
        i = max(int(clip_from * SR) - self._base, 0)
        clip = self._audio[i:i + int(WINDOW_S * SR)].copy()
        fade = int(FADE_S * SR)
        if mask_to is not None:
            cut = int((mask_to - clip_from) * SR)
            if cut > 0:
                lo = max(cut - fade, 0)
                clip[:lo] = 0.0
                clip[lo:cut] *= np.linspace(0.0, 1.0, cut - lo, dtype=np.float32)
        if mask_from is not None:
            cut = int((mask_from - clip_from) * SR)
            if cut < len(clip):
                hi = min(cut + fade, len(clip))
                clip[hi:] = 0.0
                clip[max(cut, 0):hi] *= np.linspace(1.0, 0.0, hi - max(cut, 0), dtype=np.float32)
        return clip

    def _collect(self) -> list:
        out = []
        while self._ready:
            e = self._ready[0]
            need = max([e["clip_from"]] + [p["clip_from"] for p in e.get("parts", [])])
            if int((need + WINDOW_S) * SR) > self._base + len(self._audio):
                break
            self._ready.pop(0)
            e["clip"] = self._cut(e.pop("clip_from"))
            for p in e.get("parts", []):
                p["clip"] = self._cut(p.pop("clip_from"), p.pop("mask_to"), p.pop("mask_from"))
            out.append(e)
        return out
