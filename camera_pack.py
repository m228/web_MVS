"""Build a portable SQLite extract and selected media for one camera."""
from data_layout import location
import hashlib
import json
import re
import sqlite3
import tempfile
import threading
import time
import zipfile
import zlib
from contextlib import closing
from pathlib import Path

import data_pack
import day_capture
import motion_client

GROUPS = {"trends", "metrics", "sound", "events", "photos", "audio", "video"}
# Table, time column, stored units per second.
SERIES = {
    "trends": [("trend", "ts", 10), ("tip", "ts", 1), ("stat", "key", 0.1)],
    "metrics": [("rec", "ts", 1000), ("rec_zone", "ts", 1000), ("rec_x", "ts", 1000), ("rec_sugar", "ts", 1000)],
    "sound": [("sound", "ts", 1)],
    "photos": [("shot", "ts", 1)],
}


class CameraPack(data_pack.Collector):
    def __init__(self, root, camera, motion_url):
        super().__init__(root, motion_url, lambda: "")
        self.camera = camera
        self.out_dir /= "camera/" + hashlib.sha256(camera.encode()).hexdigest()[:24]

    def collect(self, hours, groups, label, daily_dir, preview=False):
        if type(hours) is not int or hours not in (0, 1, 6, 24):
            return {"error": "Выберите период"}
        if not isinstance(groups, list) or not groups or not all(isinstance(g, str) and g in GROUPS for g in groups):
            return {"error": "Выберите данные для экспорта"}
        end = time.time()
        args = (end - hours * 3600 if hours else 0, end, (set(groups), label, daily_dir))
        if preview:
            # Independent status and cancellation state while a real export is running.
            reader = CameraPack(self.data_dir, self.camera, self.motion_url)
            return reader._build(None, *args)
        return self._launch(args)

    def _sugar_photos(self, motion, files):
        # The current calibration is relevant even if it predates the selected interval.
        config = motion / "motion_config.json"
        if not config.is_file():
            return []
        try:
            cameras = json.loads(config.read_text(encoding="utf-8-sig"))["cameras"]
        except (OSError, ValueError, KeyError, TypeError):
            self._warn("Не удалось прочитать галерею эталонов")
            return []
        base = motion / "sugar_refs" / hashlib.sha256(self.camera.encode()).hexdigest()[:24]
        rows = []
        for cam in cameras:
            if cam.get("id") != self.camera:
                continue
            for z in cam.get("zones", []):
                gallery = (z.get("sugar") or {}).get("gallery", {})
                for kind in ("empty", "white"):
                    for r in gallery.get(kind, []):
                        s = r["sample"]
                        name = s.get("photo", "")
                        photo = None
                        if re.fullmatch(r"[a-f0-9]{64}\.(?:jpg|png)", name):
                            path = base / name
                            if path.is_file() and path.resolve().is_relative_to(motion.resolve()):
                                photo = "sugar_refs/" + name
                                files[photo] = path
                            else:
                                self._warn("Нет исходного фото эталона " + name)
                        rows.append(dict(zone=z["id"], points=z["points"], frame_size=cam.get("frame_size"),
                                         kind=kind, enabled=r["enabled"], ts=s.get("ts"), photo=photo))
        return rows

    def _build(self, target, start, end, selection):
        groups, label, daily_dir = selection
        motion = location(self.data_dir, "motion_service/data")
        counts, files = {}, {}
        estimated_db = 0
        preview = target is None

        def add_file(base, path, prefix):
            base = base.resolve()
            path = path.resolve()
            if base in path.parents and path.is_file():
                files[prefix + "/" + path.relative_to(base).as_posix()] = path

        with tempfile.TemporaryDirectory(dir=None if preview else self.out_dir) as tmp:
            extract = Path(tmp) / "camera.sqlite"
            with closing(sqlite3.connect(":memory:" if preview else extract.as_uri(), uri=True)) as db:
                db.set_progress_handler(lambda: int(self._cancel.is_set()), 10000)

                def attach(path, alias):
                    if not path.is_file():
                        self._warn("Нет базы " + path.name)
                        return False
                    db.execute(f"ATTACH DATABASE ? AS {alias}", (path.resolve().as_uri() + "?mode=ro",))
                    return True

                def copy(alias, table, where, args=()):
                    nonlocal estimated_db
                    self._check()
                    if not db.execute(f"SELECT 1 FROM {alias}.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                        if table != "rec_sugar":  # optional on older Motion versions
                            self._warn("Нет таблицы " + table)
                        return
                    if preview:
                        query = f"FROM {alias}.{table} WHERE {where}"
                        count = db.execute("SELECT COUNT(*) " + query, args).fetchone()[0]
                        counts[table] = count
                        if count:
                            sample = db.execute("SELECT * " + query + " LIMIT 128", args).fetchall()
                            payload = json.dumps(sample, ensure_ascii=False, default=str).encode()
                            estimated_db += round(count * len(zlib.compress(payload)) / len(sample))
                        return
                    self._set(step="Выборка SQLite · " + table)
                    db.execute(f"CREATE TABLE main.{table} AS SELECT * FROM {alias}.{table} WHERE {where}", args)
                    counts[table] = db.execute(f"SELECT count(*) FROM main.{table}").fetchone()[0]

                if groups.intersection(SERIES) and attach(motion / "motion.db", "m"):
                    cam = "(SELECT id FROM m.names WHERE name=?)"
                    for group, series in SERIES.items():
                        if group in groups:
                            for table, field, scale in series:
                                copy("m", table, f"cam={cam} AND {field} BETWEEN ? AND ?", (self.camera, start * scale, end * scale))
                    if "metrics" in groups:
                        copy("m", "rec_run", f"cam={cam} AND t0<=? AND (t1 IS NULL OR t1>=?)", (self.camera, end, start))
                        if preview and "rec_run" in counts:
                            copy("m", "rec_run_x", f"run IN (SELECT id FROM m.rec_run WHERE cam={cam} AND t0<=? AND (t1 IS NULL OR t1>=?))", (self.camera, end, start))
                        elif "rec_run" in counts:
                            copy("m", "rec_run_x", "run IN (SELECT id FROM main.rec_run)")
                    refs = []
                    for table in counts:
                        for _, name, *_ in db.execute(f"PRAGMA main.table_info({table})"):
                            if name in ("cam", "zone", "status"):
                                refs.append(f"SELECT DISTINCT {name} FROM main.{table}")
                    if refs:
                        copy("m", "names", "id IN (" + " UNION ".join(refs) + ")")
                if groups & {"events", "photos"} and attach(location(self.data_dir, "cam_events.db"), "e"):
                    where = "cam=? AND t0<=? AND (t1 IS NULL OR t1>=?)"
                    args = (self.camera, end, start)
                    if "events" in groups:
                        copy("e", "episodes", where, args)
                    if "photos" in groups and any(row[1] == "shot" for row in db.execute("PRAGMA e.table_info(episodes)")):
                        base = location(self.data_dir, "event_shots")
                        for rel, in db.execute(f"SELECT shot FROM e.episodes WHERE {where} AND shot<>''", args):
                            add_file(base, base / rel, "event_shots")
                if "sound" in groups and attach(location(self.data_dir, "voice_service/data") / "voice.db", "v"):
                    copy("v", "events", "camera=? AND ts BETWEEN ? AND ?", (self.camera, start, end))
                db.commit()

            if "photos" in groups:
                refs = self._sugar_photos(motion, files)
                if refs:
                    index = Path(tmp) / "gallery.json"
                    index.write_text(json.dumps(refs, ensure_ascii=False, indent=1), encoding="utf-8")
                    files["sugar_refs/gallery.json"] = index
                if daily_dir is None:
                    self._warn("Суточные кадры пропущены: папка общая для нескольких камер")
                else:
                    for p in daily_dir.glob("*/*.jpg"):
                        try:
                            stamp = time.mktime(time.strptime(p.parent.name + p.stem, "%Y-%m-%d%H%M%S"))
                        except ValueError:
                            continue
                        if start <= stamp <= end:
                            add_file(daily_dir, p, "day_shots")
                base = motion / "shots"
                for p in base.glob("*/*/*.jpg"):
                    if p.stem != self.camera:
                        continue
                    try:
                        stamp = time.mktime(time.strptime(p.parent.parent.name + p.parent.name, "%Y%m%d%H%M%S"))
                    except ValueError:
                        continue
                    if start <= stamp <= end:
                        add_file(base, p, "shots")
                safe = re.sub(r"[^\w.-]", "_", self.camera)
                base = motion / "level_shots"
                if safe not in ("", ".", ".."):
                    for p in (base / safe).glob("*/*"):
                        if p.suffix in (".jpg", ".json") and p.stem.isdigit() and start <= int(p.stem) <= end:
                            add_file(base, p, "level_shots")
            if groups & {"audio", "video"}:
                rec = motion_client.video_rec(self.motion_url())
                info = (rec.get("cameras") or {}).get(self.camera, {})
                if info.get("folder"):
                    base = Path(info["folder"])
                    for p in data_pack.pick_files(base, start, "video" in groups, info.get("on")):
                        category = "audio" if data_pack.AUDIO_RE.match(p.name) else "video"
                        if category in groups and data_pack._started(p.name) <= end:
                            add_file(base, p, category)
                else:
                    self._warn("Папка аудио- и видеозаписи камеры недоступна")
            if preview:
                size = estimated_db + (1024 if any(counts.values()) else 0)
                for path in files.values():
                    try:
                        size += path.stat().st_size + 128
                    except FileNotFoundError:
                        continue
                return {"bytes": size, "warnings": self._s["warnings"]}
            if not any(counts.values()) and not files:
                raise ValueError("За выбранный период данных нет")
            if counts:
                files["camera.sqlite"] = extract
            self._set(step="Упаковка ZIP")
            stored = []
            with zipfile.ZipFile(target, "w", allowZip64=True) as archive:
                for name, path in files.items():
                    self._check()
                    try:
                        source = path.open("rb")
                    except FileNotFoundError:
                        self._warn("Файл удалён во время сборки: " + name)
                        continue
                    with source:
                        item = zipfile.ZipInfo(name)
                        if name.endswith((".sqlite", ".json")):
                            item.compress_type = zipfile.ZIP_DEFLATED
                        with archive.open(item, "w", force_zip64=True) as dest:
                            while block := source.read(data_pack.CHUNK):
                                self._check()
                                dest.write(block)
                    stored.append(name)
                manifest = dict(camera=self.camera, label=label, start=start, end=end, categories=sorted(groups),
                                rows=counts, files=stored, warnings=self.status()["warnings"])
                archive.writestr("info.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                self._set(rows=sum(v for k, v in counts.items() if k != "names"), files=len(stored))
