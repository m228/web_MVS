"""Проверка объединения двух микрофонов печей на записи: joined.csv (его пишет tmp/sound_lab/two_mics/join.py) → voice_service/kilns.py.

    python scripts/voice_two_mics_replay.py JOINED.csv [--shift 2.4] [--dead-min 10]

Для каждой строки joined.csv (звук, слышанный камерами rtsp_2 = ИОП и rtsp_4 = ИОП 2) создаются события обеих камер с классом модели и
абсолютным уровнем (abs2/abs4), в порядке прихода подаются в kilns.Joiner. Считается по печам: сбросы, засыпки, пары «сброс → засыпка через
≤ 60 с», пауза и цикл — до объединения (то, что каждая камера говорит сама) и после. --shift сдвигает время ИОП 2 (часы камер расходятся).
Только чтение; torch и модель не нужны.
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "voice_service"))
import kilns  # noqa: E402

IOP, IOP2 = "rtsp_2", "rtsp_4"


def events_from(path: Path, shift: float = 0.0) -> list:
    out = []
    for r in csv.DictReader(path.open(encoding="utf-8-sig"), delimiter=";"):
        for cam, k in ((IOP, "2"), (IOP2, "4")):
            if not r["cls" + k]:
                continue
            ts = float(r["t"]) + (shift if cam == IOP2 else 0.0)
            dur = float(r["dur" + k])
            out.append({"camera": cam, "camera_name": cam, "ts": ts, "cls": r["cls" + k], "conf": float(r["conf" + k]), "probs": {}, "peak_db": float(r["rel" + k]),
                        "dur_s": dur, "abs_db": float(r["abs" + k]), "model": "m", "arrive": ts + dur + 1.5})
    return sorted(out, key=lambda e: e["arrive"])


def join(events: list, cfg: kilns.Config = None) -> list:
    """Прогон Joiner с приходом событий по их времени; возвращает записанное (с итоговыми классами)."""
    j, written = kilns.Joiner(cfg or kilns.Config(kilns.EXAMPLE_CAMERAS)), []
    for e in events:
        written += j.flush(e["arrive"]).write
        written += j.add(dict(e), e["arrive"]).write
    written += j.flush(0, everything=True).write
    return written


def stats(events: list) -> dict:
    drops = sorted(e["ts"] for e in events if e["cls"] == "1_pervyj")
    loads = sorted(e["ts"] for e in events if e["cls"] == "2_vtoroj")
    gaps = [min(l - d for l in loads if 0 < l - d <= 60) for d in drops if any(0 < l - d <= 60 for l in loads)]
    period = [b - a for a, b in zip(loads, loads[1:]) if 60 < b - a < 500]
    return {"сбросов": len(drops), "засыпок": len(loads), "пар": len(gaps), "пауза_с": round(statistics.median(gaps), 1) if gaps else None,
            "цикл_с": round(statistics.median(period), 1) if period else None}


def report(events: list, written: list) -> dict:
    own = kilns.OWN
    res = {}
    for cam, title in ((IOP, "печь 1 (ИОП)"), (IOP2, "печь 2 (ИОП 2)")):
        before = [e for e in events if e["camera"] == cam and e["cls"] in own]
        after = [e for e in written if e["camera"] == cam and e["cls"] in own]
        res[title] = {"до объединения": stats(before), "после": stats(after)}
    res["переименовано в «сосед» (печь 1 на ИОП 2)"] = sum(1 for e in written if e["info"].get("was"))
    iop = [e for e in written if e["camera"] == IOP and e["cls"] in kilns.OWN]
    res["подтверждено ИОП 2 (событий печи 1)"] = "%d из %d" % (sum(1 for e in iop if e["info"].get("confirmed")), len(iop))
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("joined")
    ap.add_argument("--shift", type=float, default=0.0, help="на сколько секунд время ИОП 2 уходит вперёд (по записи 05.12 от −0,2 до +2,4)")
    args = ap.parse_args()
    ev = events_from(Path(args.joined), args.shift)
    for k, v in report(ev, join(ev)).items():
        print(k, "→", v)


if __name__ == "__main__":
    main()
