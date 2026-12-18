"""motion_belt — лента по клеткам (зона type=belt).

Ленту по четырём углам выпрямляем в прямоугольник и режем на клетки. Каждая клетка решает за себя: пусто, жом стоит, жом идёт.
  жом есть  — клетка зернистая (перепады яркости вдоль хода ленты) или белая на тёмной ленте;
  жом идёт  — жом есть и в этой клетке есть оптический поток.
Поток считается один раз по всей выпрямленной ленте, клетки берут из него свои значения.
Итог зоны: занято % (клеток с жомом), движется % (клеток с идущим жомом), бит «жом идёт», состояние 0 пусто / 1 стоит / 2 движется.

Яркости верим не всегда: днём пустая лента бликует и бывает белой. white_mode: auto — только в чёрно-белом режиме камеры и в темноте
(медиана кадра ниже dark_level), always, never.

«Своя пустая лента» клетки (cfg["base"], отдельно для color и ir): яркость и зерно каждой клетки, снятые, пока лента пустая. Есть эталон —
пороги клетки считаются от него, нет — общие.
"""
from __future__ import annotations

from collections import deque
from typing import Optional

import cv2
import numpy as np

import motion_color
import motion_glass

RECT_SHORT, RECT_LONG = 600, 800      # выпрямленная лента, точек: на 600×800 подобраны пороги зерна
WIDE_RATIO = 1.15                    # шире, чем высокая, во столько раз — лента лежит горизонтально
CELL_MIN_PX = 12              # клетка мельче этого — медиана по ней шумит
GRID_MIN, GRID_MAX = 2, 40
FB = dict(pyr_scale=0.5, levels=3, winsize=15, iterations=3, poly_n=5, poly_sigma=1.2, flags=0)
IR_SPREAD = 1.5               # средняя разница между цветовыми каналами меньше — камера в чёрно-белом режиме
OFF_RATIO = 0.8               # выключение — при 80 % от порога включения
BASE_GRAIN_K = 1.5            # с эталоном: зернистая — в полтора раза зернистее своей пустой ленты…
BASE_GRAIN_FLOOR = 0.7        # …но не ниже этой доли общего порога (почти гладкий эталон не должен ловить шум)
MODES = ("color", "ir")
OUT_VALUES = ("bit", "state", "fill", "present", "stop")     # что писать в ПЛК: идёт / 0-1-2 / занято % / жом есть / лента не движется
WHITE_MODES = ("auto", "always", "never")


def order_corners(pts) -> np.ndarray:
    """Четыре угла в порядке: верх-лево, верх-право, низ-право, низ-лево (щёлкать можно в любом порядке)."""
    p = np.asarray(pts, np.float32).reshape(4, 2)
    c = p.mean(axis=0)
    p = p[np.argsort(np.arctan2(p[:, 1] - c[1], p[:, 0] - c[0]))]     # по кругу, в координатах кадра (y вниз) — по часовой стрелке
    start = int(np.argmin(p[:, 0] + p[:, 1]))
    return np.roll(p, -start, axis=0)


def rect_size(quad: np.ndarray, cols: int, rows: int) -> tuple:
    """Размер выпрямленной ленты: 600×800 (лента сверху вниз — так подобраны пороги зерна) или 800×600 (лента заметно шире, чем
    высокая); маленькую на кадре ленту не растягиваем; стороны кратны сетке клеток."""
    tl, tr, br, bl = quad
    w = max(1.0, (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2)
    h = max(1.0, (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2)
    tw, th = (RECT_LONG, RECT_SHORT) if w > h * WIDE_RATIO else (RECT_SHORT, RECT_LONG)
    k = min(1.0, float(np.sqrt(w * h / (tw * th))))
    cw = max(CELL_MIN_PX, int(round(tw * k / cols)))
    ch = max(CELL_MIN_PX, int(round(th * k / rows)))
    return cw * cols, ch * rows


def cell_median(a: np.ndarray, cols: int, rows: int) -> np.ndarray:
    """Медиана по каждой клетке (массив кратен сетке) → вектор rows*cols построчно."""
    h, w = a.shape[:2]
    c = a.reshape(rows, h // rows, cols, w // cols).transpose(0, 2, 1, 3).reshape(rows * cols, -1)
    return np.median(c, axis=1).astype(np.float32)


def draw_cells(img: np.ndarray, quad, cells: str, cols: int, rows: int) -> None:
    """Раскраска клеток на снимке: жом стоит — жёлтый, идёт — зелёный; пустые не трогаем, выключенные затемняем."""
    if not cells or len(cells) != cols * rows:
        return
    q = np.asarray(quad, np.float32)
    m = cv2.getPerspectiveTransform(np.float32([[0, 0], [cols, 0], [cols, rows], [0, rows]]), q)
    layer = img.copy()
    colors = {"1": (0, 200, 240), "2": (60, 200, 60), "x": (40, 40, 40)}
    for i, s in enumerate(cells):
        if s not in colors:
            continue
        y, x = divmod(i, cols)
        box = np.float32([[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1]]).reshape(-1, 1, 2)
        cv2.fillConvexPoly(layer, np.round(cv2.perspectiveTransform(box, m)).astype(np.int32), colors[s])
    cv2.addWeighted(layer, 0.4, img, 0.6, 0, img)


def glass_reading(classes, enabled, nonempty):
    """Trace down each window from its first visible cell. Detached dark spots do not count."""
    rows, cols = classes.shape
    edges = [[], []]  # material surface and juice surface
    valid_cols = enabled.sum(axis=0) >= 3
    groups = np.cumsum(valid_cols & ~np.r_[False, valid_cols[:-1]])
    juice_only = foam_only = 0
    visible = 0
    for x in range(cols):
        ys = np.flatnonzero(enabled[:, x])
        if len(ys) < 3:
            continue
        visible += 1
        labels = classes[ys, x]
        juice_only += int(np.all(labels == 0))
        if np.all(labels == 1):
            foam_only += 1
        if labels[0] != 2:
            continue
        for j in range(1, len(ys)):
            if ys[j] != ys[j - 1] + 1:
                break
            if labels[j - 1] == 2 and nonempty[ys[j], x]:
                edges[0].append((x, int(ys[j])))
            if labels[j] < 0:
                break
            if labels[j] == 0:
                edges[1].append((x, int(ys[j])))
                break
            if labels[j] == 2 and labels[j - 1] != 2:
                break

    def consensus(points):
        # Adjacent columns in one opening provide only one vote.
        by_opening = {}
        for x, y in points:
            by_opening.setdefault(groups[x], []).append(y)
        heights = [float(np.median(v)) for v in by_opening.values()]
        if not heights:
            return None
        best = min(heights, key=lambda h: (-sum(abs(h-v)<=1 for v in heights), abs(h-np.median(heights))))
        agree = [v for v in heights if abs(v-best)<=1]
        return round(100*(1-float(np.median(agree))/rows), 1) if len(agree)>=2 else None

    surface, juice = map(consensus, edges)
    return {"surface": surface, "juice": juice if surface is not None and juice is not None and juice <= surface else None,
            "juice_only": int(groups[-1]) >= 2 and juice_only == visible,
            "foam_only": int(groups[-1]) >= 2 and foam_only == visible}


class _Bits:
    """Гистерезис с «несколько кадров подряд» сразу для всех клеток."""

    def __init__(self, n: int):
        self.state = np.zeros(n, bool)
        self.cnt = np.zeros(n, np.int32)

    def update(self, on: np.ndarray, off: np.ndarray, n_on: int, n_off: int) -> np.ndarray:
        change = np.where(self.state, off, on)
        self.cnt = np.where(change, self.cnt + 1, 0)
        flip = self.cnt >= np.where(self.state, n_off, n_on)
        self.state = self.state ^ flip
        self.cnt[flip] = 0
        return self.state


class BeltRT:
    """Лента на конкретном разрешении кадра. Пороги читаются из cfg на каждом кадре (меняются на ходу), сетка и углы — при создании."""

    def __init__(self, zcfg: dict, points, cur_wh, outline=None, color_hys=None, interval=0.2):
        self.interval = interval
        self.cfg = zcfg
        self.id, self.name = zcfg["id"], zcfg["name"]
        self.cols, self.rows = zcfg["cols"], zcfg["rows"]
        self.n = self.cols * self.rows
        self.quad = order_corners(points)
        self.size = rect_size(self.quad, self.cols, self.rows)
        w, h = self.size
        dst = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        self.matrix = cv2.getPerspectiveTransform(self.quad, dst)
        W, H = cur_wh
        x, y, bw, bh = cv2.boundingRect(np.round(self.quad).astype(np.int32))
        x, y = max(0, x), max(0, y)
        self.bbox = (x, y, max(1, min(bw, W - x)), max(1, min(bh, H - y)))
        self.inside = np.ones(self.n, bool)         # клетки внутри контура (круг, ломаная); без контура — все
        if outline:
            m = np.zeros((H, W), np.uint8)
            cv2.fillPoly(m, [np.round(np.asarray(outline, np.float32)).astype(np.int32)], 255)
            r = cv2.warpPerspective(m, self.matrix, self.size, flags=cv2.INTER_NEAREST)
            cover = r.reshape(self.rows, h // self.rows, self.cols, w // self.cols).transpose(0, 2, 1, 3).reshape(self.n, -1)
            self.inside = (cover > 0).mean(axis=1) >= 0.5
            if not self.inside.any():
                self.inside[:] = True
        self.enabled = self.inside.copy()
        c = zcfg.get("color")
        self.color = motion_color.ColorRT(c, outline or points, cur_wh, zcfg.get("smooth", 5), color_hys) if c and color_hys else None
        self.reset()

    def reset(self):
        self.gauge = None
        self.glass_hist = deque(maxlen=7)
        self.glass = {}
        self.hist: deque = deque(maxlen=int(self.cfg.get("smooth", 5)))
        self.raw: deque = deque(maxlen=600)        # (время, режим, яркость, зерно) — для эталона пустой ленты
        self.pulp = _Bits(self.n)
        self.moving = _Bits(self.n)
        self.present_bit = self.move_bit = False
        self.present_cnt = self.move_cnt = 0
        self.fill_pct = self.move_pct = self.flow = 0.0
        self.mode = "color"
        self.white = False                          # яркости сейчас верим
        self.still_since: Optional[float] = None    # с какого времени лента не движется
        self.stop = 0
        self.bit = 0
        self.ready = False
        if self.color:
            self.color.reset()

    def _look(self, gray: np.ndarray, frame: Optional[np.ndarray]) -> None:
        """Режим камеры и верить ли яркости — по прореженному кадру (дёшево)."""
        ir = False
        if frame is not None and frame.ndim == 3:
            x, y, w, h = self.bbox
            s = frame[y:y + h:8, x:x + w:8].astype(np.int16)
            ir = float((s.max(axis=2) - s.min(axis=2)).mean()) < IR_SPREAD
        self.mode = "ir" if ir else "color"
        how = self.cfg.get("white_mode", "auto")
        self.white = how == "always" or (how == "auto" and (ir or float(np.median(gray[::8, ::8])) < self.cfg["dark_level"]))

    def _pulp_votes(self, lum: np.ndarray, grain: np.ndarray) -> tuple:
        """Клетки: (есть жом — пора включать, жома нет — пора выключать)."""
        c = self.cfg
        base = (c.get("base") or {}).get(self.mode)
        ir = self.mode == "ir"
        if base and len(base["lum"]) == self.n:
            g_thr = np.maximum(np.asarray(base["grain"], np.float32) * BASE_GRAIN_K, c["grain_thr"] * BASE_GRAIN_FLOOR)
            l_thr = np.asarray(base["lum"], np.float32) + c["white_delta"]
        else:
            g_thr = np.full(self.n, c["grain_thr"], np.float32)
            l_thr = np.full(self.n, c["white_ir"] if ir else c["white"], np.float32)

        def pulp(k: float) -> np.ndarray:
            p = grain >= g_thr * k
            if self.white:
                lit = lum >= (l_thr if k >= 1 else l_thr - 8)
                if not ir:                      # в цвете белой клетке нужно хоть немного зерна: ровный блик — не жом
                    lit &= grain >= c["grain_white"] * k
                p |= lit
            return p

        return pulp(1.0), ~pulp(OFF_RATIO)

    def step(self, prev: np.ndarray, cur: np.ndarray, dt: float, now: float, frame: Optional[np.ndarray], calib_dt: float) -> int:
        """Следующий кадр → бит «жом идёт»."""
        c = self.cfg
        a = cv2.warpPerspective(prev, self.matrix, self.size, flags=cv2.INTER_LINEAR)
        b = cv2.warpPerspective(cur, self.matrix, self.size, flags=cv2.INTER_LINEAR)
        fl = cv2.calcOpticalFlowFarneback(a, b, None, **FB)
        mag = np.sqrt(fl[..., 0] ** 2 + fl[..., 1] ** 2)
        if dt > 1e-3:
            mag *= calib_dt / dt
        lum = cell_median(b, self.cols, self.rows)
        grain = cell_median(np.abs(cv2.Sobel(b, cv2.CV_32F, 0, 1)) , self.cols, self.rows)
        flow = cell_median(mag, self.cols, self.rows)
        self._look(cur, frame)
        self.raw.append((now, self.mode, lum, grain))
        self.enabled = self.inside.copy()
        self.enabled[[i for i in c.get("off_cells", []) if 0 <= i < self.n]] = False
        if c.get("glass_colors") and frame is not None and frame.ndim == 3:
            patch = cv2.warpPerspective(frame, self.matrix, self.size)
            if c.get("glass_auto", True):
                mask = self.enabled.reshape(self.rows, self.cols)
                if self.gauge is None or not np.array_equal(mask, self.gauge.mask):
                    self.gauge = motion_glass.WindowGauge(mask, self.interval)
                self.glass = self.gauge.update(patch, now)
            else:
                rgb = np.stack([cell_median(patch[..., k], self.cols, self.rows) for k in (2, 1, 0)], axis=1)
                self.glass_hist.append(rgb)
                samples = np.array([list(bytes.fromhex(value[1:])) for value in c["glass_colors"]], np.float32)
                dist = np.linalg.norm(np.median(self.glass_hist, axis=0)[:, None] - samples, axis=2)
                labels = dist.argmin(axis=1)
                ordered = np.sort(dist, axis=1)
                labels[(ordered[:, 0] > 65) | (ordered[:, 1] - ordered[:, 0] < 8)] = -1
                shape = (self.rows, self.cols)
                self.glass = glass_reading(labels.reshape(shape), self.enabled.reshape(shape),
                                           (dist[:, 2] > 65).reshape(shape) | np.isin(labels.reshape(shape), [0, 1])) if len(self.glass_hist) >= 5 else {}
        else:
            self.gauge = None
            self.glass_hist.clear()
            self.glass = {}
        if self.hist.maxlen != c["smooth"]:
            self.hist = deque(self.hist, maxlen=c["smooth"])
        if self.hist and self.hist[-1][3] != self.mode:       # камера переключила цвет ↔ ч/б: прежние кадры в среднее не идут
            self.hist.clear()
        self.hist.append((lum, grain, flow, self.mode))
        lum, grain, flow = (np.mean([h[i] for h in self.hist], axis=0) for i in range(3))

        n_on, n_off = c["frames_to_on"], c["frames_to_off"]
        on, off = self._pulp_votes(lum, grain)
        pulp = self.pulp.update(on, off, n_on, n_off) & self.enabled
        m_thr = c["cell_flow"]
        moving = self.moving.update(flow >= m_thr, flow < m_thr * OFF_RATIO, n_on, n_off) & pulp

        total = max(1, int(self.enabled.sum()))
        self.fill_pct = 100.0 * int(pulp.sum()) / total
        self.move_pct = 100.0 * int(moving.sum()) / total
        self.flow = float(flow[pulp].mean()) if pulp.any() else 0.0
        self.present_bit = self._level(self.present_bit, self.fill_pct, c["fill_on_pct"])
        self.move_bit = self._level(self.move_bit, self.move_pct, c["move_on_pct"])
        self.bit = int(self.present_bit and self.move_bit)
        if self.bit:
            self.still_since, self.stop = None, 0
        else:
            self.still_since = now if self.still_since is None else self.still_since
            self.stop = int(now - self.still_since >= c["stop_s"])
        if self.color:
            self.color.step(frame, int(self.present_bit))
        self.ready = True
        return self.bit

    @staticmethod
    def _level(state: bool, value: float, thr: float) -> bool:
        """Порог по доле клеток: включение от thr, выключение ниже 80 % от него."""
        return value >= (thr * OFF_RATIO if state else thr)

    def cells(self) -> str:
        """Клетки построчно: x выключена, 0 пусто, 1 жом стоит, 2 жом идёт."""
        v = self.pulp.state.astype(np.int8) + (self.pulp.state & self.moving.state)
        if self.cfg.get("glass_colors"):
            v = np.where(self.moving.state, 2, 0)
        return "".join("x" if not e else str(int(s)) for e, s in zip(self.enabled, v))

    def info(self, alive: bool) -> dict:
        live = alive and self.ready
        present = int(live and self.present_bit)
        return {**({"glass": self.glass if live else {}} if self.cfg.get("glass_colors") else {}),
                "fill_pct": round(self.fill_pct, 1) if live else 0.0, "move_pct": round(self.move_pct, 1) if live else 0.0,
                "fill": present, "state": (2 if self.bit and live else present),
                "stop": self.stop if live else 0, "cols": self.cols, "rows": self.rows, "mode": self.mode, "white": bool(self.white),
                "base": bool((self.cfg.get("base") or {}).get(self.mode)),
                "cells": self.cells() if live else "", "quad": [[round(float(x), 1), round(float(y), 1)] for x, y in self.quad]}

    def sample(self, seconds: float) -> dict:
        """Эталон пустой ленты: медианы клеток за последние seconds секунд в нынешнем режиме камеры."""
        if not self.raw:
            raise ValueError("кадров ещё нет")
        last, mode = self.raw[-1][0], self.raw[-1][1]
        sel = [r for r in list(self.raw) if r[1] == mode and last - r[0] <= seconds]
        lum = np.median(np.stack([r[2] for r in sel]), axis=0)
        grain = np.median(np.stack([r[3] for r in sel]), axis=0)
        return {"mode": mode, "frames": len(sel), "lum": [round(float(v), 1) for v in lum], "grain": [round(float(v), 2) for v in grain]}
