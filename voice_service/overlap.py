"""overlap — второе мнение, когда звук соседа накрыл звук своей печи.

Окно звука целиком даёт один класс. Если сосед звучит дольше обычного и поверх него поднялся ещё один звук, модель называет всё окно «сосед» и
своего звука в базе нет. Детектор (audio.py) заранее режет такое окно на куски по ступеньке уровня; здесь куски показываются модели, но только
для длинных окон, названных «сосед». Режем все окна подряд нельзя: цельная засыпка сама имеет провал, и пошли бы ложные засыпки.
Кусок принимается, если модель называет его своим звуком (не «сосед», не «шум») с уверенностью не ниже MIN_CONF.
"""
from __future__ import annotations

from typing import Callable

NEIGHBOR, IGNORE = "3_sosed", ("3_sosed", "4_shum")
LONG_S = 7.0                 # окно короче — обычный звук соседа (2–6 с), прятать под ним нечему
MIN_CONF = 0.9
MIN_PART_S = 1.0


def refine(event: dict, whole_cls: str, predict_clip: Callable[[object], dict]) -> list:
    """event — как отдаёт Detector (с parts и ts у каждого куска), whole_cls — класс всего окна, predict_clip(клип) → {класс: вероятность}.
    Возвращает свои звуки, найденные в кусках: [{ts, cls, conf, probs, peak_db, dur_s}]."""
    if whole_cls != NEIGHBOR or event["dur_s"] < LONG_S:
        return []
    out = []
    for p in event.get("parts") or []:
        if p["dur_s"] < MIN_PART_S:
            continue
        probs = predict_clip(p["clip"])
        cls = max(probs, key=probs.get)
        if cls not in IGNORE and probs[cls] >= MIN_CONF:
            out.append({"ts": p["ts"], "cls": cls, "conf": probs[cls], "probs": probs, "peak_db": p["peak_db"], "dur_s": p["dur_s"], "abs_db": p.get("abs_db")})
    return out
