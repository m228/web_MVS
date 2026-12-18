"""motion_color — цвет в окне и признаки «вида окна», общие для окон и лент.

Цвет окна (cfg["color"]): образцы в Lab (взяты пипеткой с кадра) и допуск. Точка «того цвета», если она ближе допуска хотя бы к одному
образцу; яркость в расстоянии весит вдвое меньше оттенка (тень и свет меняют в основном её). Результат — доля таких точек в окне, 0..100 %.

«Сравнить с пустым» (cfg["empty"]): маленький серый снимок окна, пока в нём пусто. Значение признака — средняя разница нынешнего окна с этим
снимком; общий свет выравнивается по металлу вокруг окна, если он виден.

«Неоднородность»: типичный (медианный) перепад яркости между соседними точками окна — гладкое мало, куски и осадок много."""
from __future__ import annotations

import base64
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
IR_SPREAD = 1.5             # средняя разница между цветовыми каналами меньше — камера в чёрно-белом режиме
THUMB_MAX = 160             # длинная сторона миниатюры пустого окна, точек
# когда снимок пустого окна считать устаревшим (только предупреждение; пороги выбраны без замеров на заводе)
WATCH_HOLD_S = 60.0         # режим камеры или общий свет должны держаться изменёнными столько секунд
WATCH_LIGHT = (0.6, 1.7)    # яркость металла вокруг: во столько раз темнее / светлее, чем на снимке
WATCH_TAU_S = 600.0         # медленное среднее разницы, пока в окне «пусто»
WATCH_DRIFT_K = 0.75        # оно выше этой доли нижнего порога — пустое окно уползает от снимка
WATCH_STUCK_S = 12 * 3600.0 # «есть» без перерыва дольше этого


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


def is_ir(sq: Optional[np.ndarray]) -> Optional[bool]:
    """Кусок цветного кадра → камера в чёрно-белом режиме? None — цвета в кадре нет, судить не по чему."""
    if sq is None or sq.ndim != 3 or not sq.size:
        return None
    s = sq[::4, ::4].astype(np.int16)
    return bool(float((s.max(axis=2) - s.min(axis=2)).mean()) < IR_SPREAD)


def jpeg_b64(img: np.ndarray, max_side: int = THUMB_MAX, quality: int = 70) -> str:
    h, w = img.shape[:2]
    k = min(1.0, max_side / float(max(w, h)))
    if k < 1.0:
        img = cv2.resize(img, (max(1, int(round(w * k))), max(1, int(round(h * k)))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""


def match_mask(lab: np.ndarray, samples, tol: float) -> np.ndarray:
    """Какие точки близки хотя бы к одному образцу."""
    w = np.array([COLOR_L_WEIGHT, 1.0, 1.0], np.float32)
    hit = np.zeros(len(lab), bool)
    for s in samples:
        hit |= (((lab - np.asarray(s, np.float32)) * w) ** 2).sum(axis=1) <= float(tol) ** 2
    return hit


def match_png(sq: np.ndarray, mask: np.ndarray, samples, tol: float, rgb=(244, 114, 182), max_side: int = 480) -> tuple:
    """Подсветка для окна разметки: (доля 0..100, PNG base64 — точки «того цвета» залиты, остальное прозрачно)."""
    h, w = mask.shape
    k = min(1.0, max_side / float(max(w, h)))
    if k < 1.0:
        size = (max(1, int(round(w * k))), max(1, int(round(h * k))))
        sq = cv2.resize(sq, size, interpolation=cv2.INTER_AREA)
        mask = cv2.resize(mask.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST) > 0
    hit = np.zeros(mask.shape, bool)
    if samples:
        hit[mask] = match_mask(lab_pixels(sq[mask]), samples, tol)
    out = np.zeros(mask.shape + (4,), np.uint8)
    out[hit] = (rgb[2], rgb[1], rgb[0], 150)
    pct = 100.0 * float(hit.sum()) / max(1, int(mask.sum()))
    ok, buf = cv2.imencode(".png", out)
    return pct, (base64.b64encode(buf.tobytes()).decode("ascii") if ok else "")


class EmptyWatch:
    """Не устарел ли снимок пустого окна. Ничего не решает и не переснимает — только строка предупреждения (warn, "" — всё в порядке)."""

    def __init__(self):
        self.t: Optional[float] = None
        self.ir_s = self.light_s = self.stuck_s = self.seen_s = 0.0
        self.ema: Optional[float] = None
        self.warn = ""

    def step(self, now: float, empty: dict, diff: float, fill: Optional[int], fill_off: float, ring: Optional[float], ir: Optional[bool]) -> str:
        dt = 0.0 if self.t is None else min(5.0, max(0.0, now - self.t))     # пауза в кадрах в счёт не идёт
        self.t = now
        was_ir = empty.get("ir")
        self.ir_s = self.ir_s + dt if (was_ir is not None and ir is not None and bool(was_ir) != ir) else 0.0
        k = ring / float(empty["ring"]) if ring and empty.get("ring") else 1.0
        self.light_s = self.light_s + dt if not WATCH_LIGHT[0] <= k <= WATCH_LIGHT[1] else 0.0
        self.stuck_s = self.stuck_s + dt if fill == 1 else 0.0
        if fill == 0:
            self.seen_s += dt
            self.ema = diff if self.ema is None else self.ema + (diff - self.ema) * min(1.0, dt / WATCH_TAU_S)
        if self.ir_s >= WATCH_HOLD_S:
            self.warn = "снимок сделан в %s режиме, а камера сейчас в %s" % (("чёрно-белом", "цветном") if was_ir else ("цветном", "чёрно-белом"))
        elif self.light_s >= WATCH_HOLD_S:
            self.warn = "общий свет сильно изменился с момента снимка (в %.1f раза %s)" % ((k, "светлее") if k > 1 else (1 / max(k, 0.01), "темнее"))
        elif fill_off > 0 and self.seen_s >= WATCH_TAU_S and self.ema is not None and self.ema > WATCH_DRIFT_K * fill_off:
            self.warn = "пустое окно всё дальше от снимка (%.1f при нижнем пороге %g): налёт, грязь или свет" % (self.ema, fill_off)
        elif self.stuck_s >= WATCH_STUCK_S:
            self.warn = "«есть» без перерыва больше %d ч: если окно пустое, снимок устарел" % int(WATCH_STUCK_S // 3600)
        else:
            self.warn = ""
        return self.warn


def empty_diff(cur: np.ndarray, mask: np.ndarray, empty: Optional[dict], ring: Optional[float]) -> float:
    """Разница окна с его пустым снимком, градации серого. ring — медиана яркости металла вокруг окна сейчас (None — не видно)."""
    if not empty:
        return 0.0
    ref = np.asarray(empty["g"], np.float32).reshape(EMPTY_N, EMPTY_N)
    gain = 1.0
    if ring and empty.get("ring"):
        gain = min(2.5, max(0.4, float(empty["ring"]) / max(1.0, ring)))
    return float(np.abs(small_patch(cur) * gain - ref)[small_mask(mask)].mean())


def sugar_white(crop, mask):
    """Fixed spatial reference. Smooth over crystals, excluding the tray edges."""
    if crop.ndim != 3:
        raise ValueError("Нужен цветной кадр")
    size = (EMPTY_N, EMPTY_N)
    weight = cv2.resize(mask.astype(np.float32), size, interpolation=cv2.INTER_AREA)
    rgb = cv2.resize(crop * mask[:, :, None].astype(np.float32), size, interpolation=cv2.INTER_AREA)
    rgb /= np.maximum(weight[:, :, None], .001)
    ok = weight > .5
    if not ok.any():
        raise ValueError("Слишком узкая зона")
    gray = cv2.cvtColor(rgb, cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(rgb / 255, cv2.COLOR_BGR2Lab)[:, :, 2]
    if np.median(gray[ok]) < 100 or np.median(gray[ok]) > 248:
        raise ValueError("Проверьте освещение белого сахара")
    def profile(channel):
        channel[~ok] = np.median(channel[ok])
        return np.round(cv2.medianBlur(channel, 3), 1).ravel().tolist()
    return dict(g=profile(gray), b=profile(b))


class SugarZero:
    """Only learn a stable, sparse footprint. Never write into the operator's reference."""
    def __init__(self):
        self.anchor = None
        self.since = self.last = 0.
        self.pending = None

    def apply(self, product, area, gray, yellow, now):
        n = max(1, int(area.sum()))
        if not product.any() or product.sum() > .25 * n:
            self.anchor = self.pending = None
            return False
        if (self.anchor is None or now - self.last > 3 or now < self.last
                or np.count_nonzero(product ^ self.anchor) > .055 * n):
            self.brightness = gray.copy()
            self.hot = yellow.copy()
            self.anchor = product.copy()
            self.since = now
            self.pending = None
        self.last = now
        if now - self.since < 5:
            return False
        # A new clump must survive even on top of a previously learned trace.
        stable = self.anchor & (np.abs(gray - self.brightness) < 14) & (~yellow | self.hot)
        removed = bool((product & stable).any())
        # Renew the footprint only after another stable interval. A fresh spot stays visible.
        if self.pending is None or np.count_nonzero(product ^ self.pending) > .005 * n:
            self.pending = product.copy()
            self.pending_since = now
        elif now - self.pending_since >= 5:
            self.anchor = self.pending
            self.brightness = gray.copy()
            self.hot = yellow.copy()
            self.pending = None
        product[stable] = False
        return removed


def sugar_grid(frame, bbox, mask, cfg, zero=None, now=0.):
    """Fixed camera. Compare with the 32×32 empty tray before measuring surface b*."""
    if frame is None or frame.ndim != 3:
        return None
    x, y, w, h = bbox
    grid = cfg["sugar"]
    cols, rows = grid["cols"], grid["rows"]
    if w < cols * 3 or h < rows * 3:
        return None
    size = (cols * 8, rows * 8)
    crop = cv2.resize(frame[y:y+h, x:x+w], size, interpolation=cv2.INTER_AREA)
    area = cv2.resize(mask.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST) > 0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
    lab = cv2.cvtColor(crop.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)
    light, b = lab[:, :, 0], lab[:, :, 2]
    def field(values):
        return cv2.resize(np.asarray(values, np.float32).reshape(EMPTY_N, EMPTY_N), size)

    full = grid.get("white")
    empty = cfg.get("empty")
    # Keep the fixed reference during yellow runs. Manual threshold applies after correction.
    corrected = b - field(full["b"]) + 1 if full else b
    usable = area & (light > 42) & (light < 98)
    if empty:
        ref = field(empty["g"])
        delta = gray - ref
        if full:
            white = field(full["g"])
            # Compare smoothed brightness at the resolution of the two stored profiles.
            patch = small_patch(cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2GRAY))
            local = cv2.resize(cv2.medianBlur(patch, 3), size)
            contrast = local - ref
            # Compare to the local brightness of *both* states, including shaded areas.
            product = (np.abs(local - white) < np.abs(contrast)) & (np.abs(contrast) > 6)
            product |= (np.abs(white - ref) < 12) & (delta > 12)
        else:
            product = (delta > 23) & (light > 61) & (b > -1.8)
        product = cv2.medianBlur(product.astype(np.uint8), 3) > 0
        product = area & (product | ((corrected >= 5) & (np.abs(delta) > 10) & usable))
    else:
        product = area.copy()  # Colour only. No presence or fill estimate without a tray.
    raw = round(100 * int(product.sum()) / max(1, int(area.sum())), 1) if empty else None
    yellow = corrected >= grid["yellow"]
    auto = bool(empty and zero and grid.get("auto_zero", True) and zero.apply(product, area, gray, yellow, now))
    fill = round(100 * int(product.sum()) / max(1, int(area.sum())), 1) if auto else raw
    product &= usable

    def cells(a):
        return a.reshape(rows, 8, cols, 8).transpose(0, 2, 1, 3).reshape(-1, 64)

    count = cells(product).sum(axis=1)
    hot = cells(product & yellow).sum(axis=1)
    total = cells(area).sum(axis=1)
    accepted = (total >= 16) & (count >= total * .45)
    spots = (hot >= 6) & (hot >= count * .25)
    values = np.sort(cells(np.where(product, corrected, np.inf)), axis=1)
    idx = np.arange(len(count))
    med = (values[idx, count // 2] + values[idx, np.maximum(count - 1, 0) // 2]) / 2
    valid = accepted.sum() >= max(1, np.ceil((total >= 16).sum() * .5))
    avg = float(np.median(med[accepted])) if valid else None
    # Provisional camera scale: white b*=1, yellow clumps b*=9. Not ICUMSA.
    return dict(cols=cols, rows=rows,
                cells="".join(np.where(spots, "2", np.where(accepted, "1", "0"))),
                b=round(avg, 1) if valid else None,
                score=round(min(100., max(0., (avg - 1) * 12.5)), 1) if valid else None,
                fill=fill, raw_fill=raw, zero=auto,
                yellow=round(100 * int(hot.sum()) / int(count.sum()), 1) if count.sum() >= 16 else None,
                spots=int(spots.sum()))
