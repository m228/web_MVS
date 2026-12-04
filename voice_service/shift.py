"""shift — отчёт за смену по распознанным звукам печи: загрузки, в среднем за час, цикл, простои. Чистая логика.

Загрузка — «засыпка» (на сверке со SCADA 03.12 совпала с ходом скипа 52 из 52); два звука не дальше DOUBLE_S — один. Сброс тише
DROP_MIN_DB не считается. Простой — между двумя засыпками прошло больше stall_s. Пока звук не принимался (нет отметок о приёме),
это «нет данных», а не простой. Два сброса подряд (повторный не короче FULL_MIN_S и с уверенностью от FULL_MIN_CONF) — «печь, вероятно, полная» (колокол не опустился); за время до появления отметок (старые записи базы) приём считается неизвестным.
"""
from __future__ import annotations

import csv
import io
import time
from statistics import median

DROP, LOAD = "1_pervyj", "2_vtoroj"
DOUBLE_S = 25.0
DROP_MIN_DB = 35.0
FULL_MIN_S, FULL_MIN_CONF = 3.0, 0.9   # повторный сброс короче или с меньшей уверенностью — не «печь полная»: так выглядит довесок, названный сбросом
CYCLE_RANGE = (150.0, 330.0)        # какие интервалы между засыпками считаем обычным циклом
NO_DATA_MIN = 2                     # столько минут без отметки о приёме внутри перерыва — «нет данных»
SILENT_S = 1800.0                   # без отметок о приёме (старые записи): столько без единого звука — тоже «нет данных»
SHIFT_START_H, SHIFT_H = 8, 12      # смены 08–20 и 20–08 местного времени
LOOK_S = 6 * 3600                   # столько истории до смены берём, чтобы увидеть начавшийся раньше простой
MAX_BACK = 60                       # смен назад


def bounds(now: float, back: int = 0) -> tuple:
    """(начало, конец) смены: back=0 — идущая, 1 — прошлая и так далее."""
    t = time.localtime(now)
    day = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, SHIFT_START_H, 0, 0, 0, 0, -1))
    start = day if now >= day else day - 86400
    while start + SHIFT_H * 3600 <= now:
        start += SHIFT_H * 3600
    start -= max(0, min(int(back), MAX_BACK)) * SHIFT_H * 3600
    return start, start + SHIFT_H * 3600


def title(start: float) -> str:
    h = time.localtime(start).tm_hour
    return "%s, %s" % (time.strftime("%d.%m", time.localtime(start)), "день 08–20" if h < 14 else "ночь 20–08")


def _merge(times: list) -> list:
    out, last = [], None
    for t in times:
        if last is None or t - last > DOUBLE_S:
            out.append(t)
        last = t
    return out


def solid_repeat(conf, dur_s) -> bool:
    """Повторный сброс похож на настоящий: не короче FULL_MIN_S и назван уверенно. Нет значения — не отбрасываем."""
    return (dur_s is None or float(dur_s) >= FULL_MIN_S) and (conf is None or float(conf) >= FULL_MIN_CONF)


def _repeated(sounds: list) -> list:
    """sounds — [(время, годится ли как повтор)]. Времена первых звуков тех серий, где не позже чем через DOUBLE_S был годный повтор."""
    out, first, last, done = [], None, None, False
    for t, solid in sounds:
        if last is None or t - last > DOUBLE_S:
            first, done = t, False
        elif solid and not done:
            out.append(first)
            done = True
        last = t
    return out


def _missing(beats: set, first_beat, a: float, b: float) -> int:
    """Минут без отметки о приёме звука на отрезке (только после первой отметки; крайние неполные минуты не считаем)."""
    if first_beat is None:
        return 0
    lo, hi = max(int(a // 60) + 1, int(first_beat)), int(b // 60)
    return sum(1 for m in range(lo, hi) if m not in beats)


def report(events: list, beats: set, first_beat, start: float, end: float, now: float, stall_s: float = 360.0) -> dict:
    """events — [[время, класс, уверенность, пик дБ, длительность], …] по возрастанию (с запасом до смены); beats — минуты (время // 60),
    в которые звук принимался; first_beat — самая первая такая минута в базе или None."""
    stop = max(start, min(end, now))
    loads = _merge([e[0] for e in events if e[1] == LOAD and e[0] <= stop])
    loud = [e for e in events if e[1] == DROP and e[0] <= stop and (e[3] is None or e[3] >= DROP_MIN_DB)]
    drops = _merge([e[0] for e in loud])
    full = [round(t, 1) for t in _repeated([(e[0], solid_repeat(e[2], e[4])) for e in loud]) if t >= start]
    inside = [t for t in loads if t >= start]
    total_min = int((stop - start) // 60)
    gone = min(_missing(beats, first_beat, start, stop), total_min)
    unknown = total_min if first_beat is None else max(0, min(int(first_beat), int(stop // 60)) - int(start // 60))
    cycles = [b - a for a, b in zip(inside, inside[1:]) if CYCLE_RANGE[0] <= b - a <= CYCLE_RANGE[1]]
    seen = bool(events) or bool(beats)
    stalls = []
    before = [t for t in loads if t < start]
    marks = ([before[-1]] if before else [start]) + inside + [None]      # None — «сейчас» или конец смены
    for a, b in zip(marks, marks[1:]):
        till = stop if b is None else b
        gap = till - a
        if not seen or stall_s <= 0 or gap <= stall_s or till <= start:
            continue
        lo, hi = max(a, start), min(till, stop)
        if hi - lo < 1:
            continue
        old = till if first_beat is None else min(till, first_beat * 60.0)          # до этого времени приём не отмечался
        heard = [a] + [e[0] for e in events if a < e[0] < old] + [old]
        silent = old > a and max(y - x for x, y in zip(heard, heard[1:])) >= SILENT_S
        kind = "нет данных" if silent or _missing(beats, first_beat, a, till) >= NO_DATA_MIN else "простой"
        stalls.append({"from": round(lo, 1), "to": round(hi, 1), "minutes": round((hi - lo) / 60.0, 1), "kind": kind, "open": b is None and now < end})
    covered_h = max(0.0, (total_min - gone) / 60.0)
    return {"title": title(start), "start": start, "end": end, "now": now, "stall_min": round(stall_s / 60.0, 1),
            "loads": len(inside), "drops": len([t for t in drops if t >= start]), "full": full,
            "per_hour": round(len(inside) / covered_h, 1) if covered_h >= 0.25 else None,
            "cycle_s": round(median(cycles)) if cycles else None,
            "stalls": stalls, "stall_count": sum(s["kind"] == "простой" for s in stalls),
            "stall_minutes": round(sum(s["minutes"] for s in stalls if s["kind"] == "простой")),
            "no_data_minutes": gone, "unknown_minutes": unknown, "minutes": total_min, "has_events": seen}


def _num(v) -> str:
    return "" if v is None else str(v).replace(".", ",")


def csv_text(r: dict, camera: str) -> str:
    """Отчёт для Excel: разделитель «;», дробные с запятой."""
    stamp = lambda t: time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(t))
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerows([["Отчёт за смену", r["title"]], ["Камера", camera], ["Составлен", stamp(r["now"])],
                 ["Загрузок (засыпок)", r["loads"]], ["Сбросов", r["drops"]], ["Загрузок в среднем за час", _num(r["per_hour"])],
                 ["Обычный цикл, с", _num(r["cycle_s"])], ["Простоем считается без засыпки дольше, мин", _num(r["stall_min"])],
                 ["Простоев", r["stall_count"]], ["Всего минут простоя", r["stall_minutes"]], ["Минут без приёма звука", r["no_data_minutes"]],
                 ["Минут, за которые приём не отмечался (старые записи)", r["unknown_minutes"]],
                 ["Печь, вероятно, полная (двойной сброс), раз", len(r["full"])],
                 ["Когда", ", ".join(time.strftime("%H:%M:%S", time.localtime(t)) for t in r["full"])], [],
                 ["Начало", "Конец", "Минут", "Что это"]])
    for s in r["stalls"]:
        w.writerow([stamp(s["from"]), "ещё идёт" if s["open"] else stamp(s["to"]), _num(s["minutes"]), s["kind"]])
    return out.getvalue()
