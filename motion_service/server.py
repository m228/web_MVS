"""Сервис движения: анализ видео с IP-камер по зонам (датчик вращения, уровень шахты, жом на ленте) → Modbus.

Запускается РЯДОМ с web_MVS (как cv_service и video_service), своим venv; web_MVS раз в минуту спрашивает /health.
Настройки (камеры, зоны, выводы в ПЛК) лежат в data\\motion_config.json и правятся в мультипросмотре web_MVS (кнопка «КЗ», нижняя панель)
(или PUT /config). Каждая камера — свой поток; изменили одну — перезапускается только она.

Эндпоинты:
  GET  /health                    — жив, версия, сколько камер и сколько из них «живы».
  GET  /config   PUT /config      — весь конфиг (проверяется; ошибка → 400 с текстом по-русски).
  GET  /state                     — состояние всех камер (биты зон, метрики flow/diff, группы, ПЛК) и сценариев записи.
  GET  /cameras/{id}/state        — то же по одной камере.
  GET  /cameras/{id}/snapshot     — последний кадр JPEG (?w=1280 — уменьшить; заголовки X-Frame-W/H — размер оригинала).
  GET  /cameras/{id}/loss_map     — карта потерь палки: доля «найдена» по секторам угла и по часам суток (?window=секунды, до 14 суток).
  GET  /cameras/{id}/rod_mask     — что видит детектор палки: кадр вокруг оси зоны-цикла с масками красной/синей половин
                                    (?zone=id&red=H1,H2,S,V&blue=H1,H2,S,V — пробные пороги цвета; &red_more=H1,H2,S,V;… и &blue_more= — дополнительные цвета конца палки; пусто — настроенные; ?w=640).
  POST /cameras/{id}/autocal      — {"zones": [id…], "seconds": 150}: записать вращение палок и подогнать цвета, ось и радиус (75–300 с, ≥1 оборота).
  GET  /cameras/{id}/autocal      — ход и результат подгонки: до/после по каждой палке (найдена, обороты, сектора), новые настройки.
  GET  /cameras/{id}/autocal/report — HTML-отчёт «день / ночь» по видимости палок (?days=10&shots=16 — сколько дневных и ночных снимков прогнать).
  GET  /autocal/watch             — сторож подгонки: состояние по камерам и последние события (включается на камере: autocal_watch.on).
  POST /cameras/{id}/autocal/cancel — отменить.   POST /cameras/{id}/autocal/apply — {"zones": [id…]}: применить результат (сохраняет настройки).
  GET  /cameras/{id}/rod_pick     — пипетка: цвет палки в точке картинки rod_mask (?zone=id&u=0..1&v=0..1) → {h, s, v}; rod_mask принимает ещё ?raw=1 (кадр без масок).
  GET  /cameras/{id}/level_shot   — снимок для графика уровня, ближайший к моменту (?group=lvl&ts=unix-секунды; &dir=-1/1 — соседний
                                    раньше/позже; X-Shot-Ts — его время).
  GET  /cameras/{id}/level_shots  — снимки уровня с разметкой кадра (?group=lvl&since=unix — только новее): {"shots": [{ts, meta}]}.
  GET  /cameras/{id}/history      — ряды flow/diff/bit для графиков калибровки (?n=300).
  GET  /cameras/{id}/stats        — среднее / мин / макс flow и diff по зонам за последние ?window=10800 секунд (до суток).
  POST /cameras/{id}/record       — {"on": true|false}: писать метрики каждого кадра в базу data\\motion.db.
  POST /record                    — то же сразу для всех включённых камер.
  GET  /records.zip               — CSV записей за последние дни (?days=7, собираются из базы) + summary.txt со сводкой сбоев, одним архивом.
  GET  /video_rec  PUT /video_rec — запись видео со звуком на диск (data\\video_rec): настройки и ход по камерам; PUT {"limit_gb": 20}.
  POST /cameras/{id}/video_rec    — {"on": true|false, "stream": "sub"|"main", "area": [x,y,w,h в долях кадра]|null, "fps": 5}: только присланные поля.
  POST /modbus/ping               — {"host","port","device_id","address"}: прочитать один регистр (только чтение).
  GET  /logs                      — последние строки журнала сервиса.

Порт 8768 (MOTION_PORT), адрес 127.0.0.1 (MOTION_HOST). Данные — MOTION_DATA (по умолчанию data\\ рядом).
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional

from fastapi import Body, FastAPI, HTTPException, Response
from fastapi.responses import StreamingResponse

MV_DATA_LAYOUT_VERSION = 2
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# «Stream timeout triggered…» от ffmpeg на каждой попытке подключения к мёртвой камере — шум; о смене состояния камеры пишем сами
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

import motion_engine as engine  # noqa: E402
import sugar_gallery  # noqa: E402
import motion_lvldec  # noqa: E402
import motion_records  # noqa: E402
import motion_sound  # noqa: E402
import motion_store  # noqa: E402
import motion_trainer  # noqa: E402
import motion_trends  # noqa: E402
import motion_videorec  # noqa: E402
import voice_stages  # noqa: E402
from perf_stats import PERF  # noqa: E402
from motion_autocal_job import AutocalJob  # noqa: E402
from motion_autocal_report import build_report  # noqa: E402
from motion_autocal_watch import AutocalWatch  # noqa: E402
from motion_camera import CameraWorker, open_capture  # noqa: E402
from motion_modbus import LinkRegistry, ModbusLink  # noqa: E402
from motion_scenarios import ScenarioRunner  # noqa: E402
from motion_shafts import AUTO_REF_MIN_POINTS, PAIRS, ShaftRunner  # noqa: E402

log = logging.getLogger("motion")


def _read_version() -> str:
    try:
        return (HERE / "VERSION").read_text(encoding="utf-8").strip() or "dev"
    except Exception:
        return "dev"


SERVICE_VERSION = _read_version()


class RingLog(logging.Handler):
    def __init__(self, n=300):
        super().__init__()
        self.lines: deque = deque(maxlen=n)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

    def emit(self, record):
        try:
            self.lines.append(self.format(record))
        except Exception:
            pass


# «Мягкие» поля зоны-стакана: движок читает их из конфига на каждом кадре, поэтому смена не требует перезапуска камеры (иначе каждая правка порога
# = переподключение потока и ~10 с «проверяю, есть ли сок» с 65535 в ПЛК). Геометрия (центр, радиус, ядро), эталоны, вывод в ПЛК, rough_on — перезапуск.
HOT_CLARITY_KEYS = ("t_turb", "t_dirty", "hyst", "hold_s", "smooth_s", "glare_pct", "off_max", "rough_hi", "rough_lo", "rough_smooth_s", "rough_hold_s", "label", "name")
# То же у уровнемеров: подбор цвета пипеткой и допуска не должен рвать поток и сбрасывать удерживаемое значение. Разметка и направление — перезапуск.
HOT_GAUGE_KEYS = ("name", "smooth", "hold_s", "min_area", "flip", "red_hsv", "red_more", "red_not", "fill_colors", "empty_colors", "tol", "min_quality")


# И у ленты по клеткам: пороги, выключенные клетки и эталон пустой ленты. Углы и сетка — перезапуск.
HOT_BELT_KEYS = ("name", "off_cells", "base", "grain_thr", "grain_white", "white", "white_ir", "white_delta", "white_mode", "dark_level",
                 "cell_flow", "fill_on_pct", "move_on_pct", "smooth", "frames_to_on", "frames_to_off", "stop_s")


def _hot_keys(zone: dict) -> tuple:
    kind = zone.get("type")
    if kind == "belt":
        return HOT_BELT_KEYS
    return HOT_CLARITY_KEYS if kind == "clarity" else HOT_GAUGE_KEYS if kind in engine.GAUGE_TYPES else ()


def _mb_conn(mb: Optional[dict]) -> Optional[dict]:
    """Настройки ПЛК без «объединённой записи» и подписи: они меняются на ходу, камеры из-за них не перезапускаются."""
    return {k: v for k, v in mb.items() if k not in ("multi_write", "name")} if mb else mb


OUT_KEYS = ("out", "rpm_out", "color_out")      # выходы в ПЛК зоны (и вычисления): переносятся на ходу, поток камеры из-за них не рвётся


def _strip_hot(cam: dict) -> dict:
    """Камера без «мягких» полей стаканов и уровнемеров, выходов в ПЛК и вычисления по звуку — для сравнения «изменилось только мягкое?»."""
    out = dict(cam)
    out.pop("status_out", None)
    out.pop("autocal_watch", None)              # настройка сторожа подгонки читается из конфига сервиса, потоку камеры не нужна
    if out.get("modbus"):
        out["modbus"] = _mb_conn(out["modbus"])
    out["zones"] = [{k: v for k, v in z.items() if k not in _hot_keys(z) and k not in OUT_KEYS} for z in cam["zones"]]
    out["groups"] = [{k: v for k, v in g.items() if k not in OUT_KEYS}
                     for g in cam["groups"] if g["type"] != "kiln_sound"]   # звук считает свой поток: галочка и порог не рвут видео
    return out


def _hot_update(worker, new_cam: dict) -> bool:
    """Камера отличается от работающей только мягкими полями (стаканы, уровнемеры, выходы в ПЛК, звук) → записать их в конфиг рабочего
    потока на месте (True);
    иначе False."""
    old = worker.cfg
    if _strip_hot(old) != _strip_hot(new_cam):
        return False
    old["autocal_watch"] = new_cam["autocal_watch"]
    if "modbus" in new_cam:
        old["modbus"] = new_cam["modbus"]
    kept = {g["id"]: g for g in old["groups"] if g["type"] != "kiln_sound"}   # объекты остальных групп оставляем те же
    for g in new_cam["groups"]:
        if g["type"] != "kiln_sound":
            kept[g["id"]].update({k: g[k] for k in OUT_KEYS if k in g})
    old["groups"] = [g if g["type"] == "kiln_sound" else kept[g["id"]] for g in new_cam["groups"]]
    old["status_out"] = new_cam["status_out"]
    grid_changed = False
    for oz, nz in zip(old["zones"], new_cam["zones"]):
        if oz.get("glass_colors") and oz.get("off_cells") != nz.get("off_cells"):
            grid_changed = True
        for k in _hot_keys(oz):
            if k in nz:
                oz[k] = nz[k]
        oz.update({k: nz[k] for k in OUT_KEYS if k in nz})
    if grid_changed:
        worker.sync_glass()
    return True


class Manager:
    """Конфиг на диске + рабочие потоки камер."""

    def __init__(self, data_dir: Path, capture_factory: Callable = open_capture, client_factory=None, level_post=None,
                 auto_record: bool = False, shots_min: float = 0.0, keep_days: float = motion_trends.KEEP_DAYS,
                 shots_keep_days: float = motion_trends.SHOTS_KEEP_DAYS):
        self.dir = Path(data_dir)
        self.auto_record = auto_record          # первый запуск без recording.json: писать метрики по всем камерам сразу (ручное «выкл» запоминается)
        self.shots_min = shots_min              # раз в сколько минут снимать все камеры «в один момент» (0 — не снимать)
        self.keep_days = keep_days              # сырые тренды и записи по кадрам старше этого удаляются (корзины статистики — никогда)
        self.shots_keep_days = shots_keep_days  # JPEG снимков старше этого удаляются (сводка по зонам остаётся в базе)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "motion_config.json"
        self.capture_factory = capture_factory
        self.links = LinkRegistry(client_factory)
        self.client_factory = client_factory
        self.level_post = level_post              # запрос к сервису уровня; None — настоящий HTTP (в тестах подменяется)
        self.workers: dict[str, CameraWorker] = {}
        self.cfg = engine.default_config()
        self.rec_all = False                    # «писать все»: камера, перезапущенная правкой настроек, продолжает писать в новый файл
        self.rec_cams: set = set()              # камеры, у которых запись включена по одной (кнопка «●» камеры)
        self._lock = threading.RLock()
        self.scenarios = ScenarioRunner(self)
        self.shafts = ShaftRunner(self)
        self._halt = threading.Event()
        self._hk: Optional[threading.Thread] = None
        self.autocal: dict[str, AutocalJob] = {}   # подгонка валов по камере (последнее задание; пересоздание воркеров при сохранении настроек его не трогает)
        self.watch = AutocalWatch(self)            # сторож видимости палок: сам запускает подгонку при просадке и откатывает, если стало хуже
        self.video = motion_videorec.VideoRec(self.dir, lambda: self.cfg["cameras"],   # запись видео со звуком на диск (data\video_rec)
                                              activity=self._motion_activity)
        self.voice = voice_stages.VoiceStages()                    # этапы печи (сброс, засыпка) называет модель Voice_Service, не громкость
        self.sound = motion_sound.SoundHub(lambda: self.cfg["cameras"], sink=self._sound_point, voice=self.voice)   # уровень звука камеры

    def _motion_activity(self, cid: str, t0: float, t1: float) -> Optional[list]:
        """Для нарезки записи: секундные строки движения камеры за [t0, t1] или None, если у неё нет окон движения."""
        cam = next((c for c in self.cfg["cameras"] if c["id"] == cid), None)
        zones = engine.motion_zones(cam) if cam else {}
        return motion_store.store_for(self.dir).activity(cid, zones, t0, t1) if zones else None

    # --- звук камер: история для графика ---
    def _sound_point(self, cid: str, ts: int, level: float, stage: int):
        """Секунда звука → data\\motion.db (пачками, как тренды). Ошибку диска ловит и пишет в журнал поток звука."""
        if self._halt.is_set():                  # база уже закрывается: не открывать её заново
            return
        with self._lock:
            cam = next((c for c in self.cfg["cameras"] if c["id"] == cid), None)
            if cam is None or self.sound._group(cam) is None:
                return
            store = motion_store.store_for(self.dir)
            store.add_sound(cid, ts, level, stage)
            store.maybe_flush(ts)

    def sound_history(self, cid: str, window: float, points: int) -> Optional[dict]:
        """Звук камеры за последние window секунд, не больше ~points точек (максимум в корзине). None — у камеры звук не слушается."""
        cam = next((c for c in self.cfg["cameras"] if c["id"] == cid), None)
        if cam is None or not any(g["type"] == "kiln_sound" for g in cam["groups"]):
            return None
        now = time.time()
        step = max(1, math.ceil(window / points))
        try:
            rows = motion_store.store_for(self.dir).sound_history(cid, now - window, now + 5, step)
        except (OSError, sqlite3.Error) as e:                  # диск не должен ронять графики движения и яркости
            log.warning("[%s] история звука не прочиталась: %s", cid, e)
            rows = []
        stall_s = next((float(g.get("stall_min", 6)) * 60 for g in cam["groups"] if g["type"] == "kiln_sound"), 0.0)
        events = self.voice.history_events(cid, window + step + (voice_stages.STALL_LOOKBACK_S if stall_s else 0))   # этапы полоски — из Voice_Service
        stage = voice_stages.stage_codes(events, rows, step, stall_s) if events is not None else [0] * len(rows)
        return {"now": round(now, 2), "step": step, "t": [r[0] for r in rows], "level": [round(r[1], 1) for r in rows],
                "stage": stage, "voice": events is not None}

    def sound_csv(self, cid: str, window: float) -> Optional[str]:
        """Уровень звука камеры по секундам за последние window секунд (0 — всё) для сбора данных. None — звук у камеры не слушается."""
        cam = next((c for c in self.cfg["cameras"] if c["id"] == cid), None)
        if cam is None or not any(g["type"] == "kiln_sound" for g in cam["groups"]):
            return None
        now = time.time()
        rows = motion_store.store_for(self.dir).sound_history(cid, now - window if window > 0 else 0, now + 5, 1)
        return "ts;time;level_db\n" + "".join("%d;%s;%.1f\n" % (r[0], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r[0])), r[1]) for r in rows)

    # --- автоподгонка валов ---
    def autocal_start(self, cid: str, zones: list, seconds: float, **job_kw) -> dict:
        """Запустить подгонку. KeyError — нет камеры, ValueError — нечего подгонять, RuntimeError — уже идёт (одна на сервис).
        job_kw — параметры записи задания (min_seconds, rec_step, min_frames): короткая запись тренажёра."""
        with self._lock:
            w = self.workers.get(cid)
            if not w:
                raise KeyError(cid)
            if not any(z["type"] == "cycle" and z["enabled"] and (not zones or z["id"] in zones) for z in w.cfg["zones"]):
                raise ValueError("у камеры нет включённых зон-палок%s" % (" с такими id" if zones else ""))
            busy = next((c for c, j in self.autocal.items() if j.running), None)
            if busy:
                raise RuntimeError("подгонка уже идёт (камера %s) — дождитесь конца или отмените" % busy)
            job = AutocalJob(cid, lambda c: self.workers.get(c), zones, seconds, **job_kw)
            self.autocal[cid] = job
            job.start()
            return job.status()

    def autocal_apply(self, cid: str, zones: list) -> dict:
        """Результат подгонки → в настройки зон (ось, радиус, цвета, тонкость). Применяются только улучшившие (improved) палки. KeyError — нет результата."""
        with self._lock:
            job = self.autocal.get(cid)
            st = job.status() if job else None
            if not st or st["state"] != "done":
                raise KeyError(cid)
            cfg = json.loads(json.dumps(self.cfg))
            cam = next((c for c in cfg["cameras"] if c["id"] == cid), None)
            if cam is None:
                raise KeyError(cid)
            done, skipped = [], []
            for zid, r in st["results"].items():
                if zones and zid not in zones:
                    continue
                z = next((x for x in cam["zones"] if x["id"] == zid), None)
                if z is None or not r["improved"]:
                    skipped.append(zid)
                    continue
                z.update(center=r["new"]["center"], radius=r["new"]["radius"], red_hsv=r["new"]["red_hsv"], blue_hsv=r["new"]["blue_hsv"],
                         thin=r["new"]["thin"], blue_alone=r["new"]["blue_alone"])
                z.update({k: r["new"][k] for k in ("tip_hsv", "tip_len", "tip_r0", "tip_r1", "tip_thin") if k in r["new"]})     # отражатели — если подгонка их считала
                done.append(zid)
            if done:
                self.apply(cfg)
                job.mark_applied(done)
                log.info("[%s] результат автоподгонки применён: %s", cid, ", ".join(done))
            return {"applied": done, "skipped": skipped}

    # --- конфиг ---
    def load(self):
        if not self.path.is_file():
            log.info("Конфига нет — пустой (камеры включаются кнопкой «КЗ» в мультипросмотре web_MVS)")
            return
        try:
            self.cfg = engine.normalize_config(engine.from_disk(json.loads(self.path.read_text(encoding="utf-8-sig"))))
        except Exception as e:
            bad = self.path.with_name(self.path.name + ".corrupt")
            try:
                os.replace(self.path, bad)
            except OSError:
                pass
            log.error("Конфиг не прочитан (%s) — файл сохранён как %s, стартуем пустыми", e, bad.name)
            self.cfg = engine.default_config()

    # --- запись метрик переживает перезапуск сервиса (обновление, сбой): что включили — то после старта пишется дальше, новым запуском ---
    def _load_rec(self):
        try:
            d = json.loads((self.dir / "recording.json").read_text(encoding="utf-8-sig"))
            self.rec_all = bool(d.get("all"))
            self.rec_cams = {str(c) for c in (d.get("cams") or [])}
        except FileNotFoundError:
            if self.auto_record:
                self.rec_all = True
                self._save_rec()
        except (OSError, ValueError, AttributeError):
            pass

    def _save_rec(self):
        try:
            tmp = self.dir / "recording.json.tmp"
            tmp.write_text(json.dumps({"all": self.rec_all, "cams": sorted(self.rec_cams)}), encoding="utf-8")
            os.replace(tmp, self.dir / "recording.json")
        except OSError as e:
            log.warning("Не удалось запомнить, что запись включена: %s", e)

    def _save(self, cfg: dict):
        cfg = engine.to_disk(cfg)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        bk = self.dir / "backups"
        bk.mkdir(exist_ok=True)
        (bk / ("motion_config_%s.json" % time.strftime("%Y%m%d_%H%M%S"))).write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        for old in sorted(bk.glob("motion_config_*.json"))[:-20]:
            try:
                old.unlink()
            except OSError:
                pass

    def apply(self, raw: dict, save: bool = True) -> dict:
        """Проверить, сохранить, перезапустить ТОЛЬКО изменившиеся камеры. ValueError — конфиг плохой, ничего не тронуто."""
        new = engine.normalize_config(raw)
        if save:
            engine.check_plc_refs(new)
            engine.check_each_outputs(new)
        with self._lock:
            old_cams = {c["id"]: c for c in self.cfg["cameras"]}
            same_mb = _mb_conn(new["modbus"]) == _mb_conn(self.cfg["modbus"])
            if save:
                self._save(new)
                sugar_gallery.keep_saved(self.dir, self.cfg, new)
            self.cfg = new
            keep = {}
            for c in new["cameras"]:
                w = self.workers.get(c["id"])
                if w and same_mb and w.is_alive() and (old_cams.get(c["id"]) == c or _hot_update(w, c)):
                    keep[c["id"]] = w
                    w.mb = w.cfg["modbus"] or new["modbus"]     # галочка объединённой записи — со следующей записи
                    w.plcs = engine.plc_table(new)              # добавленные контроллеры — тоже на ходу
                    w.update_writers()                          # выход перенесли в другой контроллер — нужен поток записи в него
            for cid, w in list(self.workers.items()):
                if cid not in keep:
                    w.stop()
            self.workers = keep
            for c in new["cameras"]:
                if c["id"] not in self.workers:
                    w = CameraWorker(c, new["modbus"], self.links, self.dir, self.capture_factory, self.level_post)
                    w.sound_states = self.sound.states
                    w.plcs = engine.plc_table(new)
                    self.workers[c["id"]] = w
                    if (self.rec_all or c["id"] in self.rec_cams) and c["enabled"] and c["url"]:
                        w.start_record()
                    w.start()
            return new

    def clear_camera(self, cid: str) -> dict:
        with self._lock:
            cams = self.cfg["cameras"]
            cam = next((c for c in cams if c["id"] == cid), None)
            if (not cam or not engine.ID_RE.fullmatch(cid) or Path(cid).is_reserved()
                    or any(c is not cam and c["id"].lower() == cid.lower() for c in cams)):
                raise ValueError("Невозможно однозначно определить очищаемую камеру")
            reset = {key: cam[key] for key in ("id", "name", "url", "enabled")}
            new = dict(self.cfg, cameras=[reset if c is cam else c for c in cams])
            job = self.autocal.pop(cid, None)
            if job:
                job.cancel()
            worker = self.workers.pop(cid, None)
            try:
                if worker:
                    worker.stop()
                    worker.join()
                    for thread in worker.level_threads:
                        thread.join()
                self._clear_camera_history(cid)
                if cid in self.rec_cams:
                    self.rec_cams.discard(cid)
                    self._save_rec()
                return self.apply(new)
            finally:
                if cid not in self.workers:
                    self.apply(self.cfg, save=False)

    def _clear_camera_history(self, cid: str):
        root = self.dir.resolve()
        edits = []
        for parent, name in ((root / "juice_base", cid), (root / "level_shots", cid), (root, "mirror_learn_%s.json" % cid)):
            if parent.exists() and any(p.name != name and p.name.lower() == name.lower() for p in parent.iterdir()):
                raise ValueError("В архиве есть другой регистр имени камеры: " + cid)
        for log_path in (root / "shots").glob("*/*/log.json"):
            if log_path.resolve() != log_path:
                raise OSError("Перенаправлен каталог снимков")
            data = json.loads(log_path.read_text(encoding="utf-8"))
            cameras = data.get("cameras") if isinstance(data, dict) else None
            if not isinstance(cameras, dict):
                raise ValueError("Повреждён журнал снимка " + str(log_path))
            if any(k != cid and k.lower() == cid.lower() for k in cameras):
                raise ValueError("В архиве снимков есть другой регистр имени камеры: " + cid)
            if cid in cameras:
                del cameras[cid]
                edits.append((log_path, data))
        for subdir in ("juice_base", "level_shots"):
            folder = root / subdir / cid
            if folder.exists():
                if folder.resolve() != folder:
                    raise OSError("Каталог камеры перенаправлен: " + str(folder))
                shutil.rmtree(folder)
        (root / ("mirror_learn_%s.json" % cid)).unlink(missing_ok=True)
        for log_path, data in edits:
            (log_path.parent / (cid + ".jpg")).unlink(missing_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=log_path.parent, delete=False) as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            try:
                os.replace(f.name, log_path)
            finally:
                Path(f.name).unlink(missing_ok=True)
        motion_store.store_for(root).clear_camera(cid)

    def record_all(self, on: bool) -> dict:
        """Запись метрик СРАЗУ по всем включённым камерам (по файлу на камеру) или остановка всех. {камера: имя файла}."""
        with self._lock:
            self.rec_all = bool(on)
            if not on:
                self.rec_cams.clear()
            self._save_rec()
            out = {}
            for cid, w in self.workers.items():
                if not on:
                    w.stop_record()
                elif w.cfg["enabled"] and w.cfg["url"]:
                    out[cid] = w.start_record()
            return out

    def record_camera(self, cid: str, on: bool):
        """Запись одной камеры; имя файла или None. Включённая запись запоминается (см. _load_rec)."""
        w = self.worker(cid)
        with self._lock:
            if on:
                self.rec_cams.add(cid)
            else:
                self.rec_cams.discard(cid)
            self._save_rec()
        if on:
            return w.start_record()
        w.stop_record()
        return None

    # --- снимки «в один момент» и уборка старого ---
    def take_shots(self, ts: Optional[float] = None):
        """Снять все включённые камеры одновременно: data\\shots\\<день>\\<время>\\<камера>.jpg + log.json. -> папка или None."""
        ts = ts or time.time()
        with self._lock:
            workers = [w for w in self.workers.values() if w.cfg["enabled"] and w.cfg["url"]]
        if not workers:
            return None
        if motion_trends.low_disk(self.dir):
            log.warning("снимок пропущен: на диске меньше %d МБ свободного места", motion_trends.MIN_FREE_BYTES >> 20)
            return None
        cams = {w.id: w.shot() for w in workers}
        try:
            with self._lock:
                current = {w.id: cams[w.id] for w in workers if self.workers.get(w.id) is w}
                return motion_trends.write_shot(self.dir, ts, current) if current else None
        except (OSError, sqlite3.Error) as e:
            log.warning("снимок не записан: %s", e)
            return None

    def _housekeeping(self):
        """Фон: уборка старого раз в час и снимки по часам (:00, :20, :40 при шаге 20 мин)."""
        next_clean = 0.0
        next_shot = 0.0
        while not self._halt.is_set():
            now = time.time()
            if now >= next_clean:
                next_clean = now + 3600
                try:
                    days, vacuum = self.keep_days, 5000
                    if motion_trends.low_disk(self.dir):
                        days, vacuum = min(days, motion_trends.LOW_DISK_DAYS), 500000     # место нужно сейчас — страницы отдаём диску все
                        log.warning("мало места на диске (< %d МБ): сырые записи режу до %g сут.", motion_trends.MIN_FREE_BYTES >> 20, days)
                    n = motion_trends.purge(self.dir, days, now, self.shots_keep_days, vacuum)
                    if n:
                        log.info("уборка: убрано %d старых строк/файлов/папок (сырое старше %g сут., снимки старше %g сут.)", n, days, self.shots_keep_days)
                except Exception as e:  # noqa: BLE001
                    log.warning("уборка старых записей не удалась: %s", e)
            try:
                motion_store.store_for(self.dir).maybe_flush(now)          # камеры, давно не писавшие, не держат хвост в памяти
            except Exception as e:  # noqa: BLE001
                log.warning("буфер записи не сброшен на диск: %s", e)
            if self.shots_min > 0:
                step = self.shots_min * 60.0
                if not next_shot:
                    next_shot = (now // step + 1) * step
                if now >= next_shot:
                    next_shot = (now // step + 1) * step
                    try:
                        self.take_shots(now)
                    except Exception as e:  # noqa: BLE001
                        log.warning("снимки камер не сделаны: %s", e)
            self._halt.wait(5.0)

    def start(self):
        motion_store.store_for(self.dir)         # открыть базу и перенести старые CSV-тренды до запуска камер
        self.load()
        self._load_rec()
        self.apply(self.cfg, save=False)
        self.scenarios.start()
        self.shafts.start()
        self.watch.start()
        self.video.start()
        self.sound.start()
        if self.auto_record or self.shots_min > 0 or self.keep_days:
            self._hk = threading.Thread(target=self._housekeeping, daemon=True, name="housekeeping")
            self._hk.start()

    def shutdown(self):
        self._halt.set()
        self.video.shutdown()                    # первым: ffmpeg должен успеть закрыть файлы
        self.sound.shutdown()
        self.watch.stop()
        for j in self.autocal.values():
            j.cancel()
        self.scenarios.stop()
        self.shafts.stop()
        with self._lock:
            for w in self.workers.values():
                w.stop()
            self.workers = {}
        self.links.close_all()
        if self._hk and self._hk.is_alive() and self._hk is not threading.current_thread():
            self._hk.join(15)                   # уборка/снимки в разгаре — дать закончить, иначе они заново откроют базу после закрытия
        motion_store.close_for(self.dir)

    def worker(self, cid: str) -> CameraWorker:
        w = self.workers.get(cid)
        if not w:
            raise HTTPException(404, "нет такой камеры: %s" % cid)
        return w


def create_app(data_dir: Optional[Path] = None, capture_factory: Callable = open_capture, client_factory=None, level_post=None) -> FastAPI:
    if not data_dir and (HERE.parent / ".maxvision-transfer.json").exists():
        raise RuntimeError("Незавершённое обслуживание данных MaxVision")
    default_data = (HERE.parent / "data" / "motion" if (HERE.parent / ".maxvision-data-v2").is_file()
                    else HERE / (os.environ.get("MOTION_DATA") or "data"))
    data_dir = Path(data_dir or default_data)
    ring = RingLog()
    logging.getLogger("motion").addHandler(ring)
    # автозапись, снимки раз в 20 мин, сырое 60 суток и JPEG снимков 10 суток — по умолчанию; MOTION_AUTORECORD=0 / MOTION_SHOTS_MIN=0 / MOTION_KEEP_DAYS=N / MOTION_SHOTS_KEEP_DAYS=N меняют
    mgr = Manager(data_dir, capture_factory, client_factory, level_post,
                  auto_record=os.environ.get("MOTION_AUTORECORD", "1") != "0",
                  shots_min=float(os.environ.get("MOTION_SHOTS_MIN", "20")),
                  keep_days=float(os.environ.get("MOTION_KEEP_DAYS", str(motion_trends.KEEP_DAYS))),
                  shots_keep_days=float(os.environ.get("MOTION_SHOTS_KEEP_DAYS", str(motion_trends.SHOTS_KEEP_DAYS))))

    # тренажёр: отдельный учебный движок со своей папкой; поднимается только на время урока, в ПЛК писать не может
    trainer = motion_trainer.Trainer(data_dir / "training", lambda d: Manager(d, capture_factory, motion_trainer.plc_factory, level_post,
                                                                              auto_record=False, shots_min=0.0))

    @asynccontextmanager
    async def lifespan(_app):
        mgr.start()
        try:
            yield
        finally:
            trainer.stop()
            mgr.shutdown()

    app = FastAPI(title="web_MVS motion service", version=SERVICE_VERSION, lifespan=lifespan)
    app.state.mgr = mgr
    app.state.trainer = trainer

    clear_status = {}
    clear_status_lock = threading.Lock()

    @app.get("/health")
    def health():
        sts = [w.state() for w in mgr.workers.values()]
        alive = sum(1 for s in sts if s["result"] and s["result"]["alive"])
        return {"ok": True, "service": "motion", "version": SERVICE_VERSION, "clear_camera_history": True, "learn_flow": True, "sugar_gallery": True, "clear_status": dict(clear_status), "cameras": len(sts), "alive": alive}

    @app.get("/perf")
    def perf():
        """Сколько времени уходит на обработку кадра: по камерам (чтение, валы, зоны, сок) и по уровню декантатора."""
        cams = [{"id": w.id, "name": w.cfg.get("name") or w.id, "proc_fps": w.cfg.get("proc_fps"),
                 "groups": [{"id": g["id"], "name": g.get("name") or g["id"]} for g in w.cfg.get("groups", []) if g.get("type") == "level"]}
                for w in mgr.workers.values()]
        return {"cameras": cams, "perf": PERF.snapshot()}

    @app.get("/config")
    def get_config():
        return mgr.cfg

    @app.put("/config")
    def put_config(cfg: dict = Body(...)):
        try:
            if "clear_camera_history" in cfg:
                cid = cfg["clear_camera_history"]
                request_id = cfg.get("request_id")
                if not isinstance(request_id, str) or not engine.ID_RE.fullmatch(request_id) or not any(c["id"] == cid for c in mgr.cfg["cameras"]):
                    raise ValueError("Неизвестная камера или запрос очистки")
                with clear_status_lock:
                    previous = clear_status.get(cid, {})
                    if previous.get("state") == "running":
                        raise HTTPException(409, "Очистка этой камеры уже выполняется")
                    if previous.get("request") == request_id:
                        if previous["state"] == "done":
                            return {"cleared_camera": cid, "config": mgr.cfg}
                        raise ValueError(previous["error"])
                    clear_status[cid] = {"request": request_id, "state": "running"}
                try:
                    config = mgr.clear_camera(cid)
                except Exception as exc:
                    clear_status[cid] = {"request": request_id, "state": "error", "error": str(exc)}
                    raise
                clear_status[cid] = {"request": request_id, "state": "done"}
                return {"cleared_camera": cid, "config": config}
            new = mgr.apply(cfg)
        except (OSError, sqlite3.Error) as e:
            raise HTTPException(500, "Ошибка очистки или сохранения: %s" % e)
        except ValueError as e:
            raise HTTPException(400, str(e))
        log.info("Конфиг сохранён: камер %d", len(new["cameras"]))
        return new

    @app.get("/state")
    def state():
        return {"cameras": [w.state() for w in mgr.workers.values()], "scenarios": mgr.scenarios.snapshot(), "shafts": mgr.shafts.snapshot(),
                "perf": PERF.snapshot(),      # сколько времени уходит на кадр по камерам (панель КЗ, вкладка «Камеры»)
                "autocal_events": mgr.watch.recent()}      # что сделал сторож подгонки валов (приложение переносит это в свой журнал)

    @app.get("/autocal/watch")
    def autocal_watch_state():
        # состояние сторожа подгонки по камерам (фаза, кулдаун, последняя видимость) и последние события, включая тихие проверки
        return mgr.watch.snapshot()

    @app.get("/shafts/live")
    def shafts_live():
        # лёгкий снимок углов и разностей для плавающего виджета (опрос 6–8 раз в секунду, без побочных эффектов)
        return mgr.shafts.live()

    @app.get("/cameras/{cid}/sound.csv")
    def sound_csv(cid: str, window: float = 0.0):
        data = mgr.sound_csv(cid, window)
        if data is None:
            raise HTTPException(status_code=404, detail="у камеры звук не слушается")
        return Response(data.encode("utf-8"), media_type="text/csv; charset=utf-8")

    @app.get("/shafts/history")
    def shafts_history(pair: str, window: float = 3600.0, points: int = 600):
        # разности пары валов (угол, скорость) за последние window секунд, ужатые до points точек; история в памяти сервиса (≈5,5 ч)
        if pair not in PAIRS:
            raise HTTPException(404, "нет такой пары валов: %s" % pair)
        return mgr.shafts.history(pair, max(0.0, min(float(window), 20000.0)), max(10, min(int(points), 2000)))

    @app.get("/shafts/stats")
    def shafts_stats(pair: str, window: float = 3600.0):
        # среднее / мин / макс / по модулю разности углов и скоростей пары за window секунд (до 5 ч) + эталон «по среднему»; кадры с удержанием не считаются
        if pair not in PAIRS:
            raise HTTPException(404, "нет такой пары валов: %s" % pair)
        return mgr.shafts.stats(pair, float(window) if math.isfinite(window) else 3600.0)

    @app.post("/shafts/calibrate")
    def shafts_calibrate(req: dict = Body(...)):
        """Эталон разности углов пары. Без window: «ноль» = текущее положение валов (валы должны стоять там, где разность считается нулевой).
        С window (секунды): ноль = среднее сырого угла за это окно — для случая, когда валы идут и точного «нуля» не поймать."""
        pid = str(req.get("pair") or "")
        if pid not in PAIRS:
            raise HTTPException(404, "нет такой пары валов: %s" % pid)
        if req.get("window") is not None:
            try:
                win = float(req["window"])
            except (TypeError, ValueError):
                raise HTTPException(400, "window — число секунд")
            st = mgr.shafts.stats(pid, win if math.isfinite(win) else 3600.0)
            if st["n"] < AUTO_REF_MIN_POINTS or st["ref_suggest"] is None:
                raise HTTPException(409, "мало данных: за окно набралось %d с с видимыми палками без удержания, нужно хотя бы %d" % (st["n"], AUTO_REF_MIN_POINTS))
            cfg = json.loads(json.dumps(mgr.cfg))
            cfg["shafts"]["pairs"][pid]["ref"] = st["ref_suggest"]
            new = mgr.apply(cfg)
            return {"pair": pid, "ref": new["shafts"]["pairs"][pid]["ref"], "before": st["ref"], "n": st["n"], "span_s": st["span_s"]}
        snap = mgr.shafts.snapshot()["pairs"].get(pid)
        if not snap or not snap.get("valid") or snap.get("raw") is None:
            raise HTTPException(409, "нет данных: у обоих валов пары палка должна быть найдена (ряд камеры задан, КЗ включено)")
        cfg = json.loads(json.dumps(mgr.cfg))
        cfg["shafts"]["pairs"][pid]["ref"] = round(engine.ang_diff(snap["raw"], 0.0), 2)
        new = mgr.apply(cfg)
        return {"pair": pid, "ref": new["shafts"]["pairs"][pid]["ref"]}

    @app.get("/cameras/{cid}/state")
    def cam_state(cid: str):
        return mgr.worker(cid).state()

    @app.get("/cameras/{cid}/snapshot")
    def snapshot(cid: str, w: int = 0):
        r = mgr.worker(cid).snapshot_jpeg(max(0, min(int(w), 4096)))
        if r is None:
            raise HTTPException(404, "кадра ещё нет (камера не подключилась)")
        data, (fw, fh) = r
        return Response(content=data, media_type="image/jpeg",
                        headers={"X-Frame-W": str(fw), "X-Frame-H": str(fh), "Cache-Control": "no-store"})

    @app.get("/cameras/{cid}/loss_map")
    def loss_map(cid: str, window: float = 7 * 86400.0):
        """Где и когда палка пропадает: по секторам угла и по часам суток, за ?window секунд (от часа до 14 суток)."""
        r = mgr.worker(cid).loss_map(window if math.isfinite(window) else 7 * 86400.0)
        if r.get("error"):
            raise HTTPException(500, r["error"])
        return r

    def _rod_mask(m, cid, zone, red, blue, w, raw, red_more, blue_more, red_not, blue_not, tip, fill, empty, tol):
        def hsv(txt, default, name, pair_ok):
            return None if not txt.strip() else engine._hsv4([float(x) for x in txt.split(",")], default, name, pair_ok)
        try:
            r, b = hsv(red, None, "red", True), hsv(blue, None, "blue", False)
            more = lambda txt, name: None if txt is None else engine._more([[float(x) for x in item.split(",")] for item in txt.split(";") if item.strip()], name)   # noqa: E731 — «H1,H2,S,V;H1,H2,S,V»; пусто — без дополнительных
            nots = lambda txt, name: None if txt is None else engine._nots([[float(x) for x in item.split(",")] for item in txt.split(";") if item.strip()], name)   # noqa: E731
            colors = lambda txt, name: None if txt is None else engine._colors([[float(x) for x in item.split(",")] for item in txt.split(";") if item.strip()], name)   # noqa: E731
            if tol is not None and not (math.isfinite(tol) and 1 <= tol <= 60):
                raise ValueError("tol: от 1 до 60")
            data = m.worker(cid).rod_mask_jpeg(zone, r, b, max(120, min(int(w), 1600)), bool(raw), more(red_more, "red_more"), more(blue_more, "blue_more"),
                                                 nots(red_not, "red_not"), nots(blue_not, "blue_not"), nots(tip, "tip"),
                                                 colors(fill, "fill"), colors(empty, "empty"), tol)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if data is None:
            raise HTTPException(404, "кадра ещё нет (камера не подключилась)")
        return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/cameras/{cid}/rod_mask")
    def rod_mask(cid: str, zone: str, red: str = "", blue: str = "", w: int = 640, raw: int = 0, red_more: Optional[str] = None, blue_more: Optional[str] = None,
                 red_not: Optional[str] = None, blue_not: Optional[str] = None, tip: Optional[str] = None,
                 fill: Optional[str] = None, empty: Optional[str] = None, tol: Optional[float] = None):
        """Что видит детектор палки или уровнемера: кадр вокруг зоны с масками. red/blue — пробные пороги «H1,H2,S,V» (пусто — настроенные);
        red_not / blue_not — пробные исключённые цвета «H1,H2,S1,S2,V1,V2;…» (пусто — без них, нет параметра — как в настройках);
        tip — пробные цвета светоотражателей в том же виде (жёлтым на маске; пусто — без них, нет параметра — как в настройках);
        fill / empty — пробные образцы цвета уровнемера-столбика «L,a,b;…», tol — допуск цвета (нет параметра — как в настройках)."""
        return _rod_mask(mgr, cid, zone, red, blue, w, raw, red_more, blue_more, red_not, blue_not, tip, fill, empty, tol)

    @app.post("/cameras/{cid}/autocal")
    def autocal_start(cid: str, req: dict = Body(default={})):
        """Записать вращение палок (по умолчанию 150 с ≈ 2 оборота) и подогнать цвета, ось и радиус. Применяет человек: POST …/autocal/apply."""
        try:
            return mgr.autocal_start(cid, [str(z) for z in (req.get("zones") or [])], float(req.get("seconds") or 150))
        except KeyError:
            raise HTTPException(404, "нет такой камеры: %s" % cid)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @app.get("/cameras/{cid}/autocal")
    def autocal_status(cid: str):
        j = mgr.autocal.get(cid)
        return j.status() if j else {"state": "idle", "camera": cid, "progress": 0.0, "text": "", "results": {}, "applied": []}

    @app.get("/cameras/{cid}/autocal/report")
    def autocal_report(cid: str, days: int = 10, shots: int = 16):
        """Отчёт «день / ночь» (HTML): видимость палок по периодам неизменных настроек, текущие настройки на дневных и ночных снимках, журнал сторожа.
        shots — сколько дневных и сколько ночных снимков прогнать (0 — не прогонять, быстрее)."""
        cam = next((c for c in mgr.cfg["cameras"] if c["id"] == cid), None)
        if cam is None:
            raise HTTPException(404, "нет такой камеры: %s" % cid)
        try:
            page = build_report(mgr.dir, cid, cam, max(1, min(int(days), 30)), shots > 0, shots_per_part=max(1, min(int(shots), 200)))
        except Exception as e:  # noqa: BLE001 — отчёт вспомогательный: причина — в ответ, сервис не страдает
            log.exception("отчёт день/ночь не собрался")
            raise HTTPException(500, "отчёт не собрался: %s" % e)
        return Response(page, media_type="text/html; charset=utf-8")

    @app.post("/cameras/{cid}/autocal/cancel")
    def autocal_cancel(cid: str):
        j = mgr.autocal.get(cid)
        if j and j.running:
            j.cancel()
        return {"ok": True}

    @app.post("/cameras/{cid}/autocal/apply")
    def autocal_apply(cid: str, req: dict = Body(default={})):
        try:
            return mgr.autocal_apply(cid, [str(z) for z in (req.get("zones") or [])])
        except KeyError:
            raise HTTPException(409, "готового результата подгонки нет")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/cameras/{cid}/rod_pick")
    def rod_pick(cid: str, zone: str, u: float, v: float):
        """Пипетка: цвет палки в точке картинки rod_mask (u, v — доли 0..1 по ширине и высоте): {h, s, v, x, y, n}, оттенок 0..179 (шкала OpenCV)."""
        try:
            r = mgr.worker(cid).rod_pick(zone, u, v)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if r is None:
            raise HTTPException(404, "кадра ещё нет (камера не подключилась)")
        return r

    @app.get("/cameras/{cid}/level_shot")
    def level_shot(cid: str, group: str, ts: float, dir: int = 0):      # noqa: A002 — имя параметра в адресе
        r = mgr.worker(cid).level_shot(group, ts, dir)
        if r is None:
            raise HTTPException(404, "снимка на это время нет (их хранят 2 ч)")
        data, t = r
        return Response(content=data, media_type="image/jpeg", headers={"X-Shot-Ts": str(t), "Cache-Control": "no-store"})

    @app.get("/cameras/{cid}/level_shots")
    def level_shots(cid: str, group: str, since: float = 0.0):
        rows = mgr.worker(cid).level_shot_list(group, since if math.isfinite(since) else 0.0)
        if rows is None:
            raise HTTPException(404, "нет такой группы-уровня: %s" % group)
        return {"shots": rows}

    @app.post("/cameras/{cid}/learn_flow")
    def learn_flow(cid: str, req: dict = Body(...)):
        try:
            return mgr.worker(cid).engine.learn_flow(req)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/cameras/{cid}/history")
    def history(cid: str, n: int = 300, window: float = 0, points: int = 600):
        # window > 0 — последние window секунд из длинной истории (до 2 ч), ужатые до points точек; иначе последние n кадров
        window, points = max(0.0, min(float(window), 7200.0)), max(10, min(int(points), 2000))
        out = mgr.worker(cid).history(max(1, min(int(n), 900)), window, points)
        sound = mgr.sound_history(cid, window, points) if window > 0 else None   # звук — из базы: есть и ночью, и при мёртвой картинке
        if sound is not None:
            out["sound"] = sound
        return out

    @app.get("/cameras/{cid}/visibility")
    def cam_visibility(cid: str, window: float = 86400.0):
        # видимость палок (зоны-циклы): доля времени «найдена» окнами за последние window секунд (до 7 суток)
        r = mgr.worker(cid).visibility(window)
        if "error" in r:
            raise HTTPException(500, r["error"])
        return r

    @app.get("/cameras/{cid}/stats")
    def cam_stats(cid: str, window: float = 10800.0):
        # среднее / мин / макс flow и diff по каждой зоне за последние window секунд (до суток), только по кадрам в норме
        return mgr.worker(cid).stats(window)

    @app.post("/cameras/{cid}/mirror_table")
    def mirror_table(cid: str, req: dict = Body(...)):
        """Таблица поправки зеркальности группы mirror по последним ~5 минутам, пока валы заведомо ровные: перекос от угла камеры и объектива
        в каждом положении палки. Конфиг не меняет — сохраняет интерфейс (поле group.table)."""
        cam = next((c for c in mgr.cfg["cameras"] if c["id"] == cid), None)
        g = next((x for x in (cam or {}).get("groups", []) if x["id"] == str(req.get("group")) and x["type"] == "mirror"), None)
        if g is None:
            raise HTTPException(404, "нет такой группы синхронности валов")
        try:
            table, info = engine.build_mirror_table(mgr.worker(cid).mirror_samples(g["zones"], g["mode"]))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return dict(info, table=table)

    @app.post("/cameras/{cid}/clarity_sample")
    def clarity_sample(cid: str, req: dict = Body(...)):
        """Цвет кругов-прозрачности за последние `seconds` секунд (по умолчанию 30): медиана Lab, число кадров и разброс. Это эталон «чистый»
        или «грязный»; конфиг не меняет — сохраняет интерфейс (zone.clean / zone.dirty / camera.clarity_shift)."""
        if not any(c["id"] == cid for c in mgr.cfg["cameras"]):
            raise HTTPException(404, "нет такой камеры")
        zones = [str(z) for z in (req.get("zones") or [])]
        res = mgr.worker(cid).clarity_sample(zones, float(req.get("seconds", 30)))
        if not res:
            raise HTTPException(404, "у камеры нет включённых кругов прозрачности")
        return {"zones": res}

    @app.post("/cameras/{cid}/window_sample")
    def window_sample(cid: str, req: dict = Body(...)):
        """Замер по последнему кадру для окна разметки: цвет пипеткой (what = color), снимок пустого окна (empty) или что окно
        показывает сейчас (preview, с color и empty из окна)."""
        if not any(c["id"] == cid for c in mgr.cfg["cameras"]):
            raise HTTPException(404, "нет такой камеры")
        pts = req.get("points") or []
        what = str(req.get("what") or "")
        try:
            if len(pts) >= 3 and what in ("sugar_file_white", "sugar_file_empty"):
                return sugar_gallery.upload(mgr.dir, cid, req)
            if len(pts) < 3 or what not in ("color", "empty", "preview", "sugar_white", "sugar_empty"):
                raise ValueError("нужны what = color | empty | preview | sugar_white | sugar_empty и не меньше трёх точек")
            res = mgr.worker(cid).window_sample([[float(p[0]), float(p[1])] for p in pts], req.get("frame_size"), what,
                                                archive_sugar=True, **engine.preview_args(req))
        except (ValueError, TypeError, IndexError) as e:
            raise HTTPException(400, str(e))
        if not res:
            raise HTTPException(409, "кадра ещё нет (камера не подключилась)")
        return res

    @app.post("/cameras/{cid}/belt_sample")
    def belt_sample(cid: str, req: dict = Body(...)):
        """Клетки ленты `zone` за последние `seconds` секунд (по умолчанию 20) — эталон «пустая лента» нынешнего режима камеры
        (color / ir). Конфиг не меняет — сохраняет интерфейс (zone.base[mode])."""
        if not any(c["id"] == cid for c in mgr.cfg["cameras"]):
            raise HTTPException(404, "нет такой камеры")
        try:
            res = mgr.worker(cid).belt_sample(str(req.get("zone") or ""), float(req.get("seconds", 20)))
        except ValueError as e:
            raise HTTPException(409, str(e))
        if not res:
            raise HTTPException(404, "у камеры нет такой включённой ленты")
        return res

    @app.post("/cameras/{cid}/record")
    def record(cid: str, req: dict = Body(...)):
        return {"recording": mgr.record_camera(cid, bool(req.get("on")))}

    @app.post("/record")
    def record_all(req: dict = Body(...)):
        return {"recording": mgr.record_all(bool(req.get("on")))}

    @app.get("/video_rec")
    def video_rec_status():
        return mgr.video.status()

    @app.put("/video_rec")
    def video_rec_limit(req: dict = Body(...)):
        try:
            return mgr.video.set_limit(req.get("limit_gb"))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/cameras/{cid}/video_rec")
    def video_rec_camera(cid: str, req: dict = Body(...)):
        if not any(c["id"] == cid for c in mgr.cfg["cameras"]):
            raise HTTPException(404, "нет такой камеры")
        try:
            return mgr.video.set_camera(cid, req)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/shots/now")
    def shots_now():
        """Снять все камеры прямо сейчас (проверка; обычно снимает сам по часам). -> путь папки снимка."""
        folder = mgr.take_shots()
        if folder is None:
            raise HTTPException(404, "нет включённых камер")
        return {"folder": str(folder)}

    archive_progress = {}

    @app.get("/records/progress")
    def records_progress(job: str):
        return {"percent": archive_progress.get(job)}

    @app.get("/records.zip")
    def records_zip(days: float = 7.0):
        """Записи за последние days суток (CSV собирается из базы) + summary.txt (когда и на сколько камеры пропадали) — одним архивом."""
        for w in list(mgr.workers.values()):
            w.flush_record()
        label = lambda z: z.get("name") if z.get("motion", True) else "%s [по яркости: «крутится» = есть]" % z.get("name")
        names = {c["id"]: {"name": c.get("name"), "zones": {z["id"]: label(z) for z in c.get("zones", [])}} for c in mgr.cfg.get("cameras", [])}
        job = uuid.uuid4().hex

        def report(percent):
            archive_progress[job] = max(archive_progress.get(job, 0), percent)

        data = motion_records.stream_zip(mgr.dir, max(0.01, min(float(days), 31.0)), names=names, progress=report)
        if data is None:
            raise HTTPException(404, "записей ещё нет — включите запись («● все» в общем виде панели КЗ)")
        def chunks():
            try:
                report(0)
                yield from data
            finally:
                archive_progress.pop(job, None)

        return StreamingResponse(chunks(), media_type="application/zip",
                                 headers={"X-Archive-Job": job, "Cache-Control": "no-store",
                                          "Content-Disposition": 'attachment; filename="motion_records_%s.zip"' % time.strftime("%Y%m%d_%H%M")})

    @app.post("/modbus/ping")
    def modbus_ping(req: dict = Body(...)):
        try:
            mb = engine.normalize_modbus(req, base=None)
            addr = int(req.get("address", 0))
        except ValueError as e:
            raise HTTPException(400, str(e))
        link = ModbusLink(mb["host"], mb["port"], mb["device_id"], client_factory)
        ok, info = link.read_holding(addr)
        link.close()
        return {"ok": ok, "info": info}

    @app.post("/level/import")
    def level_import(req: dict = Body(...)):
        """Текст config.ini от LVLDec → фрагмент настроек камеры (зоны, пороги, ПЛК). Ничего не сохраняет: панель сама кладёт его в камеру."""
        try:
            return motion_lvldec.import_ini(str(req.get("ini") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/logs")
    def logs(n: int = 100):
        return {"lines": list(ring.lines)[-max(1, min(int(n), 300)):]}

    def _train(fn):
        try:
            return fn()
        except motion_trainer.TrainerOff:
            raise HTTPException(409, "тренажёр не запущен")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/trainer/status")
    def trainer_status():
        return trainer.status()

    @app.post("/trainer/start")
    def trainer_start(req: dict = Body(...)):
        return _train(lambda: trainer.start(str(req.get("clips_dir") or ""), str(req.get("lesson") or "zone")))

    @app.post("/trainer/stop")
    def trainer_stop():
        return trainer.stop()

    @app.post("/trainer/clip")
    def trainer_clip(req: dict = Body(...)):
        return _train(lambda: trainer.set_clip(str(req.get("clip") or "")))

    @app.post("/trainer/clarity_sample")
    def trainer_clarity_sample(req: dict = Body(...)):
        return _train(lambda: trainer.clarity_sample(req.get("zones") or [], float(req.get("seconds") or 30)))

    @app.post("/trainer/window_sample")
    def trainer_window_sample(req: dict = Body(...)):
        return _train(lambda: trainer.window_sample(req.get("points") or [], req.get("frame_size"), str(req.get("what") or ""), **engine.preview_args(req)))

    @app.get("/trainer/plc")
    def trainer_plc():
        return _train(trainer.plc)

    @app.get("/trainer/config")
    def trainer_get_config():
        return _train(trainer.config)

    @app.put("/trainer/config")
    def trainer_put_config(cfg: dict = Body(...)):
        return _train(lambda: trainer.put_config(cfg))

    @app.get("/trainer/state")
    def trainer_state():
        def f():
            m = trainer.manager()
            return {"cameras": [w.state() for w in m.workers.values()], "scenarios": [], "shafts": m.shafts.snapshot(), "perf": {}, "autocal_events": []}
        return _train(f)

    @app.get("/trainer/camera_state")
    def trainer_camera_state(camera: str = ""):
        return _train(lambda: trainer.worker(camera).state())

    @app.get("/trainer/snapshot")
    def trainer_snapshot(w: int = 0, camera: str = ""):
        r = _train(lambda: trainer.worker(camera).snapshot_jpeg(max(0, min(int(w), 4096))))
        if r is None:
            raise HTTPException(404, "кадра ещё нет")
        data, (fw, fh) = r
        return Response(content=data, media_type="image/jpeg", headers={"X-Frame-W": str(fw), "X-Frame-H": str(fh), "Cache-Control": "no-store"})

    @app.get("/trainer/history")
    def trainer_history(n: int = 300, window: float = 0, points: int = 600, camera: str = ""):
        window, points = max(0.0, min(float(window), 7200.0)), max(10, min(int(points), 2000))
        return _train(lambda: trainer.worker(camera).history(max(1, min(int(n), 900)), window, points))

    @app.get("/trainer/stats")
    def trainer_stats(window: float = 10800.0, camera: str = ""):
        return _train(lambda: trainer.worker(camera).stats(window))

    @app.get("/trainer/visibility")
    def trainer_visibility(window: float = 86400.0, camera: str = ""):
        return _train(lambda: trainer.worker(camera).visibility(window))

    # --- валы в тренажёре: те же расчёты, что в рабочем сервисе, но на учебном движке ---
    @app.get("/trainer/shafts/live")
    def trainer_shafts_live():
        return _train(lambda: trainer.manager().shafts.live())

    @app.get("/trainer/shafts/history")
    def trainer_shafts_history(pair: str, window: float = 3600.0, points: int = 600):
        if pair not in PAIRS:
            raise HTTPException(404, "нет такой пары валов: %s" % pair)
        return _train(lambda: trainer.manager().shafts.history(pair, max(0.0, min(float(window), 20000.0)), max(10, min(int(points), 2000))))

    @app.get("/trainer/shafts/stats")
    def trainer_shafts_stats(pair: str, window: float = 3600.0):
        if pair not in PAIRS:
            raise HTTPException(404, "нет такой пары валов: %s" % pair)
        return _train(lambda: trainer.manager().shafts.stats(pair, float(window) if math.isfinite(window) else 3600.0))

    @app.post("/trainer/shafts/calibrate")
    def trainer_shafts_calibrate(req: dict = Body(...)):
        win = req.get("window")
        return _train(lambda: trainer.shafts_calibrate(str(req.get("pair") or ""), None if win is None else float(win)))

    @app.get("/trainer/rod_mask")
    def trainer_rod_mask(camera: str, zone: str, red: str = "", blue: str = "", w: int = 640, raw: int = 0, red_more: Optional[str] = None, blue_more: Optional[str] = None,
                         red_not: Optional[str] = None, blue_not: Optional[str] = None, tip: Optional[str] = None,
                         fill: Optional[str] = None, empty: Optional[str] = None, tol: Optional[float] = None):
        _train(lambda: trainer.worker(camera))
        return _rod_mask(trainer.manager(), camera, zone, red, blue, w, raw, red_more, blue_more, red_not, blue_not, tip, fill, empty, tol)

    @app.get("/trainer/rod_pick")
    def trainer_rod_pick(camera: str, zone: str, u: float, v: float):
        try:
            r = _train(lambda: trainer.worker(camera)).rod_pick(zone, u, v)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if r is None:
            raise HTTPException(404, "кадра ещё нет")
        return r

    @app.get("/trainer/autocal")
    def trainer_autocal_status(camera: str):
        return _train(lambda: trainer.autocal_status(camera))

    @app.post("/trainer/autocal")
    def trainer_autocal_start(req: dict = Body(...)):
        return _train(lambda: trainer.autocal_start(str(req.get("camera") or ""), float(req.get("seconds") or motion_trainer.AUTOCAL_SECONDS)))

    @app.post("/trainer/autocal/cancel")
    def trainer_autocal_cancel(req: dict = Body(...)):
        return _train(lambda: trainer.autocal_cancel(str(req.get("camera") or "")))

    @app.post("/trainer/autocal/apply")
    def trainer_autocal_apply(req: dict = Body(...)):
        return _train(lambda: trainer.autocal_apply(str(req.get("camera") or "")))

    return app


def main():
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    host = os.environ.get("MOTION_HOST", "127.0.0.1")
    port = int(os.environ.get("MOTION_PORT", "8768"))
    log.info("motion_service %s -> http://%s:%d", SERVICE_VERSION, host, port)
    root = HERE.parent
    if (root / "data_layout.py").is_file():
        sys.path.insert(0, str(root))
        from data_layout import installation_lock
        with installation_lock(root, False):
            uvicorn.run(create_app(), host=host, port=port, log_level="warning")
    else:
        uvicorn.run(create_app(), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
