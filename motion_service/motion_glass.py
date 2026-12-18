"""Three-window juice gauge. Each run of unmasked columns is one opening."""
from collections import deque
from statistics import mean

import cv2
import numpy as np


def palette(rows):
    """Fit the three reference colours for a single opening, excluding masked cells."""
    a = rows.reshape(-1, 3)
    a = a[np.isfinite(a[:, 0])]
    if len(a) < 12:
        return None
    r, g, b = a.T
    brown = (r-b > 24) & (g-b > 7) & (r > g) & (r > 50)
    dark = (r < 66) & (g < 58) & (b < 62) & (r-b < 24)
    light = (g > 133) & (b > 100) & (r-b < 63) & (r > 130)
    if brown.mean() < .08 or brown.sum() <= 20:
        # In deep shadow require two distinct clusters before relaxing the thresholds.
        brown = (r-b >= 12) & (g-b >= 4) & (r > g) & (r >= 32)
        dark = (r-b < 6) & (r < 55) & (g < 52) & (b < 52)
        if brown.mean() < .08 or dark.mean() < .04:
            return None
    juice = np.median(a[brown], axis=0)
    empty = np.median(a[dark], axis=0) if dark.sum() > max(20, len(a)*.008) else np.array([35,26,25])
    if np.linalg.norm(juice-empty) < 20:
        return None
    seen = bool(light.sum() > max(20, len(a)*.008))
    foam = np.median(a[light], axis=0) if seen else np.array([198,184,158])
    return juice, empty, foam, seen


def detect(c,motion,colors):
    if colors is None:return np.zeros(48)
    juice,empty,foam,_=colors
    r,g,b=c.T
    delta=juice-empty
    strength=((c-empty)@delta)/(delta@delta)
    chroma=juice[0]-juice[2]
    warm=np.clip((r-b)/max(chroma,14),0,1.3)
    pale=(g>110)&(b>80)&(np.linalg.norm(c-foam,axis=1)<60)&(warm<.65)
    signal=.44*np.clip(strength,0,1.2)+.43*warm+.22*np.clip(motion/14,0,1)
    signal[(g-b<3)|(r-b<min(14,.64*chroma))|pale]=0
    return signal

def edge(row):
    hits=np.flatnonzero(np.convolve((row>.54).astype(int),np.ones(6),'valid')>=5)
    if not len(hits):return None
    # A five-of-six match can start one empty row above the liquid.
    y = int(hits[0])
    if row[y] < 0:
        return None  # The edge of a mask is not a liquid surface.
    if row[y] <= .54:
        y += 1
    above = row[:y]
    above = above[above >= 0]
    below = row[y:y+10]
    if not above.size or np.any(below[:6]<0) or below[below>=0].mean()<.52 or above.mean()>=.49:
        return None
    return 100*(1-y/48)

class LevelTransition:
    """Crossfade only changes of membership. Never feed an old filtered value back."""

    SPAN = 1.6

    def __init__(self):
        self.prev = {}
        self.changes = deque()

    def update(self, edges, now):
        current = {i: x for i, x in enumerate(edges) if x is not None}
        if not current.keys() & self.prev.keys():
            self.changes.clear()
        elif current.keys() != self.prev.keys():
            self.changes.append((now, self.prev))
        self.prev = current
        if not current:
            return None
        while self.changes and now - self.changes[0][0] >= self.SPAN:
            self.changes.popleft()
        # Each previous set contributes only the part of its interval still within SPAN.
        # Project its raw mean by the change seen in windows present throughout.
        common = set(current)
        value = mean(current.values())
        left = now - self.SPAN
        right = now
        result = 0.
        for t, previous in reversed(self.changes):
            common.intersection_update(previous)
            if not common:
                break
            result += (right-t) * value
            value = mean(previous.values()) + mean(current[j]-previous[j] for j in common)
            right = t
        level = (result + (right-left)*value) / self.SPAN if self.changes else value
        return min(100., max(0., level))


class WindowGauge:
    def __init__(self, mask, interval=0.2):
        self.interval = interval
        self.mask = mask.copy()
        active = np.flatnonzero(mask.sum(axis=0) >= 3)
        self.groups = [g for g in np.split(active, np.flatnonzero(np.diff(active)>1)+1) if g.size]
        self.start = None
        self.next_fit = 0
        self.samples = deque(maxlen=310)
        self.colors = [None] * len(self.groups)
        self.history = deque(maxlen=4)
        self.transition = LevelTransition()
        self.prev = None
        self.stamp = None

    def strips(self, patch):
        # Use the inner half of each window to keep the steel frame out.
        h, w = patch.shape[:2]
        rows, cols = self.mask.shape
        result = []
        for g in self.groups:
            left, right = g[0]*w//cols, (g[-1]+1)*w//cols
            margin = (right-left)//4
            strip = patch[:,left+margin:right-margin,::-1]
            rgb = cv2.resize(strip, (1,48), interpolation=cv2.INTER_AREA).reshape(48,3).astype(float)
            # Never include disabled cells in either calibration or detection.
            valid = self.mask[:, g]
            if not valid.all():
                # Keep the enabled part of a partially masked row.
                cells = np.repeat(valid, w//cols, axis=1)[:,margin:right-left-margin]
                pixels = np.repeat(cells, h//rows, axis=0).astype(np.float32)
                weights = cv2.resize(pixels, (1,48), interpolation=cv2.INTER_AREA).reshape(-1,1)
                total = cv2.resize(strip*pixels[:,:,None], (1,48), interpolation=cv2.INTER_AREA).reshape(-1,3)
                rgb = np.divide(total, weights, out=np.full_like(rgb,np.nan), where=weights>0)
            result.append(rgb)
        return np.array(result)

    def update(self, patch, now):
        if not self.groups:
            return dict(juice=None, windows=[], auto=True, elapsed=0)
        if self.stamp is not None and (now < self.stamp or now-self.stamp > max(2., 3*self.interval)):
            self.__init__(self.mask, self.interval)
        self.stamp = now
        if self.start is None:
            self.start = now
        elapsed = now-self.start
        c = self.strips(patch)
        if self.next_fit <= 120 or any(col is None for col in self.colors):
            if not self.samples or elapsed-self.samples[-1][0] >= .39:
                self.samples.append((elapsed,c))
            if elapsed >= self.next_fit:
                batch = np.array([v for _, v in self.samples])
                for j, old in enumerate(self.colors):
                    if self.next_fit <= 120 or old is None:
                        self.colors[j] = palette(batch[:,j])
                self.next_fit = (int(elapsed//5)+1)*5
                if self.next_fit > 120:
                    self.samples.clear()
        motion = np.zeros(c.shape[:2]) if self.prev is None else np.abs(c-self.prev).mean(2)
        self.prev = c
        signals = np.array([detect(x,m,col) for x,m,col in zip(c,motion,self.colors)])
        signals[~np.isfinite(c[:,:,0])] = -1
        self.history.append(signals)
        edges = [edge(row) if len(self.history)>=4 and col is not None else None
                 for row,col in zip(np.mean(self.history,0),self.colors)]
        value = self.transition.update(edges,now)
        return dict(auto=True, elapsed=min(120, int(elapsed)), juice=None if value is None else round(value,1),
                    windows=[None if x is None else round(x,1) for x in edges],
                    colors=[None if z is None else ['#%02x%02x%02x'%tuple(v.astype(int)) for v in z[:3]]
                            for z in self.colors])
