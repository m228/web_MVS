"""Сборка учебной варки для урока «Микроскоп» из настоящих проб (запускается у разработчика, не на заводе).

    python -X utf8 scripts/make_micro_pack.py <папка_завода> <начало> <конец> <имя.zip> [--frames 2] [--width 1000]

<папка_завода>: там лежат cv_results/<серийник>/<проба>/ и mvs.db. <начало>, <конец>: метки первой и последней пробы варки
(например 2026-11-30_02_29_48). Результат — один zip: пробы (кадры уменьшены, координаты объектов пересчитаны), а также готовые
ответы настоящих функций приложения (cv_store, report) по этим пробам. Серийник камеры и название завода в набор не попадают.
Приложение при показе урока ничего не считает заново: берёт ответы из zip и отдаёт их только до выбранной на ползунке пробы.
"""
from __future__ import annotations

from contextlib import closing
import argparse
import io
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from data_layout import location

FAKE_SERIAL = "TR-0001"
SCALE_KEYS = ("poly", "bbox", "cx", "cy", "contour", "pts", "points")


def scale(o, f):
    """Координаты объектов и зон разлома под уменьшенный кадр (размеры в мкм не трогаем)."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k in ("poly", "contour", "pts", "points") and isinstance(v, list):
                out[k] = [[round(x * f, 1) for x in p] if isinstance(p, list) else p for p in v]
            elif k == "bbox" and isinstance(v, list) and len(v) == 4:
                out[k] = [round(x * f, 1) for x in v]
            elif k in ("cx", "cy") and isinstance(v, (int, float)):
                out[k] = round(v * f, 1)
            else:
                out[k] = scale(v, f)
        return out
    if isinstance(o, list):
        return [scale(x, f) for x in o]
    return o


BLUR_MIN = 8.0          # cv_analyzer.DEFAULTS["blur_min"]: дисперсия лапласиана ниже — кадр смазан, качество «низкое»


def defocus(im):
    """Учебная расфокусировка: настоящих смазанных кадров в данных нет (blur 35–84 при пороге 8), поэтому для экзамена кадр размываем,
    пока та же мера, что у приложения (дисперсия лапласиана), не опустится ниже порога. Возвращает (картинка, её blur)."""
    import cv2
    import numpy as np
    from PIL import Image
    arr = np.asarray(im)
    sigma = 4.0
    while True:
        out = cv2.GaussianBlur(arr, (0, 0), sigma)
        score = float(cv2.Laplacian(cv2.cvtColor(out, cv2.COLOR_RGB2GRAY), cv2.CV_64F).var())
        if score < BLUR_MIN * 0.6 or sigma > 40:
            return Image.fromarray(out), round(score, 1)
        sigma *= 1.3


def anon(text: str, serial: str) -> str:
    return text.replace(serial, FAKE_SERIAL)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("plant")
    ap.add_argument("first")
    ap.add_argument("last")
    ap.add_argument("out")
    ap.add_argument("--frames", type=int, default=2)
    ap.add_argument("--width", type=int, default=1000)
    ap.add_argument("--blur-idx", default="", help="номера проб (с нуля) для учебной расфокусировки, через запятую; в meta.json попадают как exam.bad_focus")
    a = ap.parse_args()
    from PIL import Image

    plant = Path(a.plant)
    res_root = plant / "cv_results"
    serial = next(p.name for p in res_root.iterdir() if p.is_dir())
    names = sorted(p.name for p in (res_root / serial).iterdir() if p.is_dir() and a.first <= p.name <= a.last and (p / "result.json").is_file())
    if not names:
        print("проб в этом промежутке нет")
        return 1
    blur_names = {names[int(x)] for x in a.blur_idx.split(",") if x.strip()}
    stage = Path(tempfile.mkdtemp(prefix="micro_stage_"))
    try:
        sd = stage / "cv_results" / serial
        for n in names:
            src, dst = res_root / serial / n, sd / n
            dst.mkdir(parents=True)
            r = json.loads((src / "result.json").read_text(encoding="utf-8"))
            r["frames"] = r.get("frames", [])[:a.frames]
            factor = 1.0
            bad = n in blur_names
            for i in range(min(a.frames, len(r["frames"]))):
                im = Image.open(src / ("frame_%d.png" % i)).convert("RGB")
                if bad:
                    im, score = defocus(im)
                    fs = r["frames"][i].setdefault("summary", {})
                    fs["blur"], fs["quality"] = score, "low"
                factor = min(1.0, a.width / im.width)
                if factor < 1.0:
                    im = im.resize((a.width, round(im.height * factor)), Image.LANCZOS)
                im.save(dst / ("frame_%d.jpg" % i), "JPEG", quality=72, optimize=True)
                r["frames"][i]["overlay"] = "frame_%d.jpg" % i
                o = json.loads((src / ("objects_%d.json" % i)).read_text(encoding="utf-8")) if (src / ("objects_%d.json" % i)).is_file() and not bad else []
                (dst / ("objects_%d.json" % i)).write_text(json.dumps(scale(o, factor), ensure_ascii=False), encoding="utf-8")
                if i == 0:
                    t = im.copy()
                    t.thumbnail((240, 240))
                    t.save(dst / "thumb.jpg", "JPEG", quality=80)
            if bad:         # кадры смазаны: приложение само ставит «качество: низкое» (blur ниже blur_min), контуров на смазанном кадре нет
                r["summary"]["quality"] = "low"
                r["summary"]["blur"] = round(sum(f["summary"]["blur"] for f in r["frames"] if f.get("summary", {}).get("blur") is not None) / max(1, sum(1 for f in r["frames"] if f.get("summary", {}).get("blur") is not None)), 1)
            r["fracture"] = scale(r.get("fracture"), factor)
            (dst / "result.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        # база: только журнал и режимы автомата за варку
        db_path = stage / "mvs.db"
        source = location(plant, "mvs.db").resolve()
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src_db:
            with closing(sqlite3.connect(db_path)) as staging_db:
                src_db.backup(staging_db)
        c = sqlite3.connect(db_path)
        t0 = c.execute("select min(t) from journal where serial=? and ts>=? and ts<=?", (serial, a.first, a.last)).fetchone()[0]
        t1 = c.execute("select max(t) from journal where serial=? and ts>=? and ts<=?", (serial, a.first, a.last)).fetchone()[0]
        if t0 is None or t1 is None:        # журнал за эти пробы уже подчищен: время берём из имён папок, строки журнала приложение допишет само из кадров (cv_store._hist_backfill)
            import cv_store as _cs
            t0, t1 = _cs._ts_epoch(names[0]), _cs._ts_epoch(names[-1])
        c.execute("delete from journal where not (serial=? and ts>=? and ts<=?)", (serial, a.first, a.last))
        for tbl in ("fracture_edits", "changes", "model_checks", "boil_hidden"):
            try:
                c.execute("delete from %s" % tbl)
            except sqlite3.Error:
                pass
        try:
            c.execute("delete from mode_log where ts < ? or ts > ?", (t0 - 600, t1 + 600))
        except sqlite3.Error:
            pass
        c.commit()
        c.execute("vacuum")
        c.close()

        import paths
        paths.DATA_DIR = stage
        import db
        import cv_store
        import report
        db.set_path(db_path)
        cv_store.BASE = stage / "cv_results"
        cv_store.HISTORY = stage / "cv_history"

        out = {}
        out["meta.json"] = {"probes": names, "serial": FAKE_SERIAL, "t0": t0, "t1": t1}
        if blur_names:
            out["meta.json"]["exam"] = {"bad_focus": sorted(blur_names), "synthetic_blur": True}
        html = (ROOT / "page" / "microscope.html").read_text(encoding="utf-8")
        names_all = sorted(set(re.findall(r'<input type="checkbox" value="([a-z0-9_]+)"', html[html.index('id="cvSeries"'):])))
        out["trend.json"] = cv_store.trend_range(serial, t0 - 60, t1 + 60, series=names_all, limit=5000)
        out["days.json"] = {"days": cv_store.history_days(serial)}
        out["archive.json"] = {"samples": cv_store.list_archive(serial)}
        # сводка «Объём и мука» по варке, как её видно на каждой пробе: идёт или готова
        rows = [r for day in cv_store._hist_days(serial) for r in cv_store._hist_read(serial, day)]
        rows.sort(key=lambda r: r["t"])
        cv_store._apply_fines_gate(rows)
        groups = cv_store._group_boils(rows)
        avg_n = cv_store.cv_volume.volume_cfg(cv_store._volume_cfg_now())["avg_n"]
        out["boils_final.json"] = [cv_store._boil_summary(g, True, avg_n) for g in reversed(groups)]
        by_ts = {r["ts"]: i for i, r in enumerate(rows)}
        out["boils_open.json"] = {n: [cv_store._boil_summary(g, False, avg_n) for g in reversed(_prefix(groups, by_ts[n]))] for n in names if n in by_ts}
        out["report_full.json"] = report.build(serial, t0 - 60, t1 + 60, anomalies=True)
        out["report_empty.json"] = report.build(serial, t1 + 3600, t1 + 7200, anomalies=True)
        for n in names:
            out["probes/%s/result.json" % n] = cv_store.get_result(serial, n)
            out["probes/%s/sieve.json" % n] = cv_store.probe_sieve(serial, n) or {"empty": True}

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            for k, v in out.items():
                z.writestr(k, anon(json.dumps(v, ensure_ascii=False), serial))
            for n in names:
                for f in sorted((sd / n).iterdir()):
                    if f.name == "result.json":
                        continue
                    z.write(f, "probes/%s/%s" % (n, f.name))
        Path(a.out).write_bytes(buf.getvalue())
        print("готово:", a.out, "проб:", len(names), "МБ: %.1f" % (len(buf.getvalue()) / 1048576))
        return 0
    finally:
        try:
            import db as _db
            _db.close()
        except Exception:
            pass
        shutil.rmtree(stage, ignore_errors=True)


def _prefix(groups, upto_idx):
    """Варки так, как их видела бы страница на пробе с номером upto_idx: всё, что позже, ещё не снято."""
    out, seen = [], 0
    for g in groups:
        if seen >= upto_idx + 1:
            break
        take = g[:upto_idx + 1 - seen]
        seen += len(g)
        out.append(take)
    return out


if __name__ == "__main__":
    sys.exit(main())
