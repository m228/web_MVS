"""voice_replay — прогнать записанный звук (mka/mkv/wav) через тот же детектор и модель, что и Voice_Service, и записать события в CSV.

    python scripts/voice_replay.py ФАЙЛ [ФАЙЛ ...] --model E:\\cams_len\\voice_service\\model\\26l_cls.pt --out events.csv [--threshold 30]

Нужны numpy, matplotlib, PIL, ultralytics и ffmpeg (в PATH или VOICE_FFMPEG). Без --model классы не определяются — только окна детектора.
Файлы идут по имени; время события — секунды от начала его файла (имя файла несёт дату и время начала записи).
Для проверки деления склеек (voice_service/audio.py) и сравнения с тем, что Voice_Service записал вживую.
"""
from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "voice_service"))
import audio  # noqa: E402
import overlap  # noqa: E402


def pcm(path: str, ffmpeg: str):
    """Файл → поток float32 моно audio.SR кусками по 0,1 с."""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostats", "-i", path, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(audio.SR), "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    need = audio.SR // 10 * 2
    while True:
        b = p.stdout.read(need)
        if not b:
            break
        yield np.frombuffer(b[:len(b) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    p.wait()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--model")
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold", type=float, default=30.0)
    ap.add_argument("--gap", type=float, default=audio.GAP_S, help="тише дольше этого (с) — звук кончился; меньше — склейки делятся")
    ap.add_argument("--nosplit", action="store_true", help="не делить склейки по ступеньке уровня (как было до v3.0.72)")
    ap.add_argument("--depth", type=float, default=audio.SPLIT_DEPTH)
    ap.add_argument("--rise", type=float, default=audio.SPLIT_RISE)
    ap.add_argument("--clips", help="папка, куда класть клип каждого события (wav), чтобы послушать")
    a = ap.parse_args()
    ffmpeg = os.environ.get("VOICE_FFMPEG") or shutil.which("ffmpeg")
    if not ffmpeg:
        sys.exit("нет ffmpeg")
    model = None
    if a.model:
        from cls_model import ClsModel
        model = ClsModel(a.model)
    audio.SPLIT_DEPTH, audio.SPLIT_RISE = a.depth, a.rise
    det = audio.Detector(a.threshold, gap_s=a.gap, split=not a.nosplit)
    clips = Path(a.clips) if a.clips else None
    if clips:
        clips.mkdir(parents=True, exist_ok=True)
    rows = []
    for f in sorted(a.files):
        det.restart()                                    # новый файл: время события — от его начала, фон остаётся от прошлого
        for chunk in pcm(f, ffmpeg):
            for e in det.feed(chunk):
                cls, conf = "", ""
                if model:
                    probs = model.predict(audio.picture(e["clip"]))
                    cls = max(probs, key=probs.get)
                    conf = round(probs[cls], 4)
                rows.append([Path(f).name, round(e["at_s"], 2), e["dur_s"], e["peak_db"], cls, conf])
                if model:                                # второе мнение по кускам, как в сервисе (overlap.py)
                    for p in e.get("parts") or []:
                        p["ts"] = p["at_s"]
                    for x in overlap.refine(e, cls, lambda clip: model.predict(audio.picture(clip))):
                        rows.append([Path(f).name, round(x["ts"], 2), x["dur_s"], x["peak_db"], x["cls"], round(x["conf"], 4)])
                if clips:
                    import wave
                    with wave.open(str(clips / ("%s_%07.2f_%s.wav" % (Path(f).stem, e["at_s"], cls or "x"))), "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(audio.SR)
                        w.writeframes((np.clip(e["clip"], -1, 1) * 32767).astype("<i2").tobytes())
        print(f, len(rows), "событий всего", flush=True)
    with open(a.out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["файл", "с от начала файла", "длительность, с", "пик, дБ", "класс", "уверенность"])
        w.writerows(rows)


if __name__ == "__main__":
    main()
