"""rhythm — «ожидаемые» звуки своей печи там, где их закрыл звук соседа.

Печь повторяет сброс и засыпку с постоянным периодом. Если звук соседа лёг поверх сброса или засыпки, модель видит одно окно и называет его
«сосед»; своего звука в базе нет. Здесь по ритму находим такие места. Это догадка, а не ответ модели: на экране рисуется отдельно.

Вход — события одной камеры как в Store.history: [[время, класс, уверенность, пик дБ, длительность с], …] по возрастанию времени.
Выход — [[время, "drop" | "load"], …].
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from statistics import median

DROP, LOAD, NEIGHBOR = "1_pervyj", "2_vtoroj", "3_sosed"
PERIOD_RANGE = (150.0, 320.0)       # какие интервалы между сбросами считаем обычным периодом
GAP_RANGE = (20.0, 60.0)            # какая пауза сброс → засыпка обычная
LONG_S = 7.0                        # сосед не короче — окно могло накрыть и наш звук (обычный звук соседа 2–6 с)
PAD_S = 3.0                         # запас на неточность начала и конца
NEAR_S = 10.0                       # рядом свой звук такого же вида уже есть — не гадаем
MIN_CYCLES = 5
MAX_EVENT_S = 10.0                  # дольше окно не бывает (audio.MAX_S)


def _near(times: list, t: float, r: float) -> bool:
    """Есть ли в отсортированном списке время не дальше r от t."""
    i = bisect_left(times, t - r)
    return i < len(times) and times[i] <= t + r


def guess(events: list) -> list:
    drops = [e[0] for e in events if e[1] == DROP]
    loads = [e[0] for e in events if e[1] == LOAD]
    longs = [(e[0], e[4]) for e in events if e[1] == NEIGHBOR and e[4] is not None and e[4] >= LONG_S]
    long_t = [x[0] for x in longs]

    def covered(t: float) -> bool:
        """Длинный звук соседа накрывает момент t."""
        lo, hi = bisect_left(long_t, t - MAX_EVENT_S - PAD_S), bisect_right(long_t, t + PAD_S)
        return any(s - PAD_S <= t <= s + d + PAD_S for s, d in longs[lo:hi])

    steps = [b - a for a, b in zip(drops, drops[1:]) if PERIOD_RANGE[0] <= b - a <= PERIOD_RANGE[1]]
    gaps = []
    for d in drops:
        i = bisect_right(loads, d)
        if i < len(loads) and GAP_RANGE[0] <= loads[i] - d <= GAP_RANGE[1]:
            gaps.append(loads[i] - d)
    if len(steps) < MIN_CYCLES or len(gaps) < MIN_CYCLES:
        return []
    period, gap = median(steps), median(gaps)
    out, all_drops = [], list(drops)
    for a, b in zip(drops, drops[1:]):
        n = round((b - a) / period)
        if n < 2 or abs((b - a) - n * period) > 0.1 * period:
            continue                                    # не кратно периоду: печь стояла, а не звук потерялся
        for k in range(1, n):
            t = a + (b - a) * k / n
            if covered(t) and not _near(drops, t, NEAR_S):
                out.append([t, "drop"])
                all_drops.append(t)
    for d in sorted(all_drops):
        t = d + gap
        if covered(t) and not _near(loads, t, NEAR_S):
            out.append([t, "load"])
    return sorted(out)
