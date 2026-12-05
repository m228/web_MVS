"""motion_color — цвет в окне и признаки «вида окна», общие для окон и лент.

Цвет окна (cfg["color"]): образцы в Lab (взяты пипеткой с кадра) и допуск. Точка «того цвета», если она ближе допуска хотя бы к одному
образцу; яркость в расстоянии весит вдвое меньше оттенка (тень и свет меняют в основном её). Результат — доля таких точек в окне, 0..100 %.

«Сравнить с пустым» (cfg["empty"]): маленький серый снимок окна, пока в нём пусто. Значение признака — средняя разница нынешнего окна с этим
снимком; общий свет выравнивается по металлу вокруг окна, если он виден.

«Неоднородность»: типичный (медианный) перепад яркости между соседними точками окна — гладкое мало, куски и осадок много."""
from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

COLOR_TOL = 12.0            # допуск цвета: расстояние в Lab до образца
COLOR_L_WEIGHT = 0.5        # яркость в расстоянии весит вдвое меньше оттенка
COLOR_MAX_SAMPLES = 6
COLOR_MAX_PIX = 20000       # окно крупнее прореживается: доля считается с той же точностью, а процессор свободнее
EMPTY_N = 32                # снимок пустого окна приводится к N×N
EMPTY_ON, EMPTY_OFF = 12.0, 9.0     # пороги разницы с пустым по умолчанию, градации серого
ROUGH_SIGMA = 1.0


def crop_mask(points, wh) -> tuple:
    """Полигон в точках кадра → (bbox (x, y, w, h), маска bbox, точки)."""
    W, H = wh
    pts = np.round(np.asarray(points, np.float64)).astype(np.int32)
    pts[:, 0] = np.clip(pts[:, 0], 0, W - 1)
    pts[:, 1] = np.clip(pts[:, 1], 0, H - 1)
    x, y, w, h = cv2.boundingRect(pts)
    w, h = max(1, w), max(1, h)
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [pts - [x, y]], 255)
    mask = m > 0
    if not mask.any():
        mask[:] = True
    return (x, y, w, h), mask, pts


def lab_pixels(bgr: np.ndarray) -> np.ndarray:
    """Точки BGR (N, 3) → Lab с плавающей точкой (L 0..100)."""
    return cv2.cvtColor(bgr.reshape(-1, 1, 3).astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab).reshape(-1, 3)


def color_share(lab: np.ndarray, samples, tol: float) -> float:
    """Доля точек (0..100 %), близких хотя бы к одному образцу."""
    if not len(lab) or not samples:
        return 0.0
    w = np.array([COLOR_L_WEIGHT, 1.0, 1.0], np.float32)
    hit = np.zeros(len(lab), bool)
    for s in samples:
        hit |= (((lab - np.asarray(s, np.float32)) * w) ** 2).sum(axis=1) <= float(tol) ** 2
    return 100.0 * float(hit.mean())


class ColorRT:
    """Цвет одного окна на конкретном разрешении кадра: доля нужного цвета, сглаженная за smooth кадров, и бит с гистерезисом."""

    def __init__(self, color: dict, points, wh, smooth: int, hysteresis):
        self.cfg = color
        self.bbox, mask, _ = crop_mask(points, wh)
        ys, xs = np.nonzero(mask)
        step = max(1, len(ys) // COLOR_MAX_PIX)
        self.ys, self.xs = ys[::step], xs[::step]
        self.smooth = max(1, int(smooth))
        self.hys = hysteresis
        self.reset()

    def reset(self):
        self.hist: list = []
        self.pct = 0.0
        self.bit = 0
        self.hys.reset()

    def step(self, frame: Optional[np.ndarray], present: Optional[int] = None) -> int:
        """Следующий цветной кадр → бит «цвет тот». present = 0 — в окне ничего нет: цвет не считается."""
        if frame is None or frame.ndim != 3 or present == 0:
            self.reset()
            return 0
        x, y, w, h = self.bbox
        sq = frame[y:y + h, x:x + w]
        self.hist.append(color_share(lab_pixels(sq[self.ys, self.xs]), self.cfg["samples"], self.cfg["tol"]))
        del self.hist[:-self.smooth]
        self.pct = sum(self.hist) / len(self.hist)
        self.bit = int(self.hys.update(self.pct))
        return self.bit


def roughness(cur: np.ndarray, mask: np.ndarray) -> float:
    g = cv2.GaussianBlur(cur.astype(np.float32), (0, 0), ROUGH_SIGMA)
    mag = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    return float(np.median(mag[mask]))


def small_patch(cur: np.ndarray) -> np.ndarray:
    return cv2.resize(cur, (EMPTY_N, EMPTY_N), interpolation=cv2.INTER_AREA).astype(np.float32)


def small_mask(mask: np.ndarray) -> np.ndarray:
    m = cv2.resize(mask.astype(np.float32), (EMPTY_N, EMPTY_N), interpolation=cv2.INTER_AREA) >= 0.5
    if not m.any():
        m[:] = True
    return m


def empty_diff(cur: np.ndarray, mask: np.ndarray, empty: Optional[dict], ring: Optional[float]) -> float:
    """Разница окна с его пустым снимком, градации серого. ring — медиана яркости металла вокруг окна сейчас (None — не видно)."""
    if not empty:
        return 0.0
    ref = np.asarray(empty["g"], np.float32).reshape(EMPTY_N, EMPTY_N)
    gain = 1.0
    if ring and empty.get("ring"):
        gain = min(2.5, max(0.4, float(empty["ring"]) / max(1.0, ring)))
    return float(np.abs(small_patch(cur) * gain - ref)[small_mask(mask)].mean())
