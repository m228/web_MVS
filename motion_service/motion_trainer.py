"""Тренажёр: второй, учебный движок КЗ рядом с рабочим.

Своя папка данных (data\\training), вместо камеры ролик по кругу. Рабочий конфиг не читается и не пишется,
в ПЛК писать нечем: связь выключена, выходов и сценариев нет, а клиент Modbus на любой вызов отвечает ошибкой.
Из присланного интерфейсом конфига берутся только зоны того вида, которому учит урок, — остальное собирается здесь заново.
"""
from __future__ import annotations

import copy
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import motion_engine  # noqa: E402
import motion_shafts  # noqa: E402

log = logging.getLogger("motion")

CAMERA_ID = "rtsp_train"          # под тем же id учебная камера стоит в ячейке страницы
CAMERA_UP = "rtsp_train_up"       # урок «Валы»: вторая камера, верхний ряд валов
CLIENT_URL = "training://lesson"  # что видит интерфейс вместо пути к ролику
IDLE_S = 900.0                    # страницу закрыли и забыли — учебный движок гаснет сам
MAX_ZONES = 12
# урок: ролики, с какого начинать, какие зоны разрешены и какие настройки камеры (кроме зон) берутся из интерфейса
LESSONS = {
    "zone": {"clips": {"still": "kiln_still.mp4", "move": "kiln_move.mp4"}, "start": "move", "zones": ("motion", "presence"), "camera": ()},
    "juice": {"clips": {"main": "juice.mp4"}, "start": "main", "zones": ("clarity",), "camera": ("clarity_refs", "clarity_clean", "clarity_shift")},
    "gauge": {"clips": {"main": "gauge.mp4"}, "start": "main", "zones": ("gate", "tube"), "camera": ()},
    "kiln": {"clips": {"yes": "kiln_still.mp4", "no": "kiln_empty.mp4"}, "start": "yes", "zones": ("motion", "presence"), "camera": ()},
    # окно шахты жома: тёмное зернистое пустое и светлое волокнистое с жомом (запись 15.08, кадр увеличен)
    "pulp": {"clips": {"yes": "shaft_full.mp4", "no": "shaft_empty.mp4", "still": "shaft_still.mp4", "move": "shaft_full.mp4"}, "start": "yes", "zones": ("motion", "presence"), "camera": ()},
    "shapes": {"clips": {"yes": "kiln_still.mp4", "no": "kiln_empty.mp4"}, "start": "no", "zones": ("motion", "presence"), "camera": ()},
    "forms": {"clips": {"yes": "kiln_still.mp4", "no": "kiln_empty.mp4"}, "start": "yes", "zones": ("motion", "presence"), "camera": ()},
    # две камеры одной машины: нижняя (rtsp_train) и верхняя (rtsp_train_up), у каждой свой ролик; ряд камеры ставит движок, а не интерфейс
    "shafts": {"clips": {"main": "shafts_down.mp4"}, "start": "main", "zones": ("cycle",), "camera": ("autocal_watch",), "groups": ("mirror",),
               "row": "lower", "up": ("shafts_up.mp4", "upper"), "shafts": True},
    # лента по клеткам; «секунды в минуте» — группа worktimer, которую заводит сама разметка ленты
    "belt": {"clips": {"empty": "belt_empty.mp4", "still": "belt_still.mp4", "move": "belt_move.mp4"}, "start": "move", "zones": ("belt",), "camera": (),
             "groups": ("worktimer",)},
}


class TrainerOff(Exception):
    """Учебный движок не запущен."""


def no_plc(*_a, **_k):
    raise RuntimeError("тренажёр: запись в ПЛК запрещена")


def clean_shafts(cfg) -> Optional[dict]:
    """Блок «валы» из конфига интерфейса: эталон, допуски, коррекция, усреднение; адреса ПЛК не берём."""
    raw = (cfg or {}).get("shafts")
    if not isinstance(raw, dict):
        return None
    out = {k: raw[k] for k in ("align", "avg_s", "stop_s") if k in raw}
    out["pairs"] = {pid: {k: p[k] for k in ("ref", "tol_angle", "tol_rpm", "learn", "learn_min") if k in p}
                    for pid, p in (raw.get("pairs") or {}).items() if isinstance(p, dict)}
    return out


def clean_zones(cfg, lesson: str, cam_id: str = CAMERA_ID) -> tuple:
    """(зоны, настройки камеры урока вместе с frame_size) из конфига интерфейса: только зоны урока и без выходов в ПЛК."""
    spec = LESSONS[lesson]
    cams = (cfg or {}).get("cameras") or []
    cam = next((c for c in cams if isinstance(c, dict) and c.get("id") == cam_id), None)
    if cam is None:
        return [], {}
    zones = []
    for z in cam.get("zones") or []:
        if not isinstance(z, dict) or z.get("type", "motion") not in spec["zones"]:
            continue
        z = copy.deepcopy(z)
        z["out"] = None
        z.pop("rpm_out", None)
        z.pop("color_out", None)
        zones.append(z)
    zones = zones[:MAX_ZONES]
    extra = {k: copy.deepcopy(cam[k]) for k in ("frame_size",) + spec["camera"] if k in cam}
    if spec.get("groups"):
        ids = {z.get("id") for z in zones}
        extra["groups"] = [dict(copy.deepcopy(g), out=None) for g in cam.get("groups") or []
                           if isinstance(g, dict) and g.get("type") in spec["groups"] and set(g.get("zones") or []) <= ids][:MAX_ZONES]
    return zones, extra


class Trainer:
    def __init__(self, root: Path, manager_factory: Callable, idle_s: float = IDLE_S):
        self.root = Path(root)                  # сюда движок пишет свои тренды; стирается при каждом старте и стопе
        self.factory = manager_factory          # (папка данных) -> Manager
        self.idle_s = idle_s
        self.mgr = None
        self.clip = ""
        self.lesson = ""
        self.run = 0                            # номер запуска: страница урока видит, что движок забрали в другом окне
        self._clips: dict = {}
        self._up: Optional[Path] = None         # ролик второй камеры (только урок «Валы»)
        self._cams: dict = {}                   # id камеры → (зоны, настройки камеры) из интерфейса
        self._shafts: Optional[dict] = None     # блок «валы» (эталон, допуски) из интерфейса
        self._seen = 0.0
        self._lock = threading.RLock()
        self._timer: Optional[threading.Timer] = None

    # --- жизнь ---
    def start(self, clips_dir, lesson: str = "zone") -> dict:
        spec = LESSONS.get(lesson)
        if not spec:
            raise ValueError("нет такого урока: %s" % lesson)
        clip = spec["start"]
        clips = {k: Path(clips_dir) / v for k, v in spec["clips"].items()}
        up = Path(clips_dir) / spec["up"][0] if spec.get("up") else None
        missing = [p.name for p in list(clips.values()) + ([up] if up else []) if not p.is_file()]
        if missing:
            raise ValueError("нет учебных роликов: %s" % ", ".join(missing))
        with self._lock:
            self.stop()
            mgr = self.factory(self.root)
            mgr.start()
            self.mgr, self._clips, self.clip, self.lesson = mgr, clips, clip, lesson
            self._up = up
            self._cams, self._shafts = {}, None
            self.run += 1
            self._seen = time.monotonic()
            try:
                self._apply()
            except Exception:
                self.stop()
                raise
            self._arm()
            log.info("Тренажёр запущен: урок %s", lesson)
            return self.status()

    def stop(self) -> dict:
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            mgr, self.mgr = self.mgr, None
            self.clip, self.lesson, self._cams, self._shafts = "", "", {}, None
            if mgr is not None:
                mgr.shutdown()
                log.info("Тренажёр остановлен")
            shutil.rmtree(self.root, ignore_errors=True)
            return self.status()

    def _arm(self):
        self._timer = threading.Timer(min(30.0, max(0.05, self.idle_s / 4)), self._idle_check)
        self._timer.daemon = True
        self._timer.start()

    def _idle_check(self):
        with self._lock:
            if self.mgr is None:
                return
            if time.monotonic() - self._seen > self.idle_s:
                self.stop()
            else:
                self._arm()

    # --- доступ ---
    def manager(self):
        """Учебный Manager; каждое обращение откладывает отключение по простою."""
        mgr = self.mgr
        if mgr is None:
            raise TrainerOff()
        self._seen = time.monotonic()
        return mgr

    def cam_ids(self) -> list:
        """Камеры текущего урока: у «Валов» две (нижняя и верхняя), у остальных одна."""
        spec = LESSONS.get(self.lesson) or {}
        return [CAMERA_ID] + ([CAMERA_UP] if spec.get("up") else [])

    def worker(self, cam: str = ""):
        cam = cam or CAMERA_ID
        if cam not in self.cam_ids():
            raise ValueError("нет такой учебной камеры: %s" % cam)
        return self.manager().worker(cam)

    def status(self) -> dict:
        return {"active": self.mgr is not None, "clip": self.clip, "lesson": self.lesson, "run": self.run}

    # --- конфиг и ролик ---
    def _cam_cfg(self, cid: str, name: str, url: str, row: str) -> dict:
        zones, extra = self._cams.get(cid, ([], {}))
        cam = {"id": cid, "name": name, "enabled": True, "url": url, "loop": True, "proc_fps": 3,
               "hw_accel": "off", "freeze_eps": 0,          # спокойный ролик иначе объявляется «камера застыла»
               "zones": zones, **extra}
        if row:
            cam["row"] = row
        return cam

    def _config(self, url: str) -> dict:
        spec = LESSONS[self.lesson]
        cams = [self._cam_cfg(CAMERA_ID, "Нижняя камера" if spec.get("up") else "Учебная камера", url, spec.get("row", ""))]
        if spec.get("up"):
            cams.append(self._cam_cfg(CAMERA_UP, "Верхняя камера", str(self._up), spec["up"][1]))
        cfg = {"version": 1, "modbus": {"enable": False}, "cameras": cams, "scenarios": []}
        if self._shafts is not None:
            cfg["shafts"] = self._shafts
        return cfg

    def _apply(self):
        self.mgr.apply(self._config(str(self._clips[self.clip])))

    def config(self) -> dict:
        cfg = copy.deepcopy(self.manager().cfg)
        for c in cfg["cameras"]:
            c["url"] = CLIENT_URL
        return cfg

    def put_config(self, raw: dict) -> dict:
        with self._lock:
            self.manager()
            before = (self._cams, self._shafts)
            self._cams = {cid: clean_zones(raw, self.lesson, cid) for cid in self.cam_ids()}
            self._shafts = clean_shafts(raw) if LESSONS[self.lesson].get("shafts") else None
            try:
                self._apply()
            except Exception:
                self._cams, self._shafts = before
                raise
            return self.config()

    def _take_from_mgr(self):
        """Подгонка и эталон меняют настройки внутри движка: забираем их, иначе следующее сохранение страницы их затрёт."""
        cfg = self.mgr.cfg
        self._cams = {cid: clean_zones(cfg, self.lesson, cid) for cid in self.cam_ids()}
        if LESSONS[self.lesson].get("shafts"):
            self._shafts = clean_shafts(cfg)

    def autocal_start(self, cam: str, seconds: float) -> dict:
        """Подгонка валов на учебной камере; применить результат — отдельно."""
        with self._lock:
            self.worker(cam)
            try:
                return self.manager().autocal_start(cam, [], seconds)
            except KeyError:
                raise ValueError("нет такой учебной камеры: %s" % cam)
            except RuntimeError as e:
                raise ValueError(str(e))

    def autocal_status(self, cam: str) -> dict:
        self.worker(cam)
        j = self.manager().autocal.get(cam)
        return j.status() if j else {"state": "idle", "camera": cam, "progress": 0.0, "text": "", "results": {}, "applied": []}

    def autocal_cancel(self, cam: str) -> dict:
        self.worker(cam)
        j = self.manager().autocal.get(cam)
        if j and j.running:
            j.cancel()
        return {"ok": True}

    def autocal_apply(self, cam: str) -> dict:
        with self._lock:
            self.worker(cam)
            try:
                res = self.manager().autocal_apply(cam, [])
            except KeyError:
                raise ValueError("готового результата подгонки нет")
            self._take_from_mgr()
            return res

    def shafts_calibrate(self, pair: str, window) -> dict:
        """Эталон разности углов пары: «сейчас» или среднее за window секунд. Как в рабочем сервисе, но результат запоминает тренажёр."""
        with self._lock:
            m = self.manager()
            if pair not in motion_shafts.PAIRS:
                raise ValueError("нет такой пары валов: %s" % pair)
            cfg = copy.deepcopy(m.cfg)
            if window is not None:
                st = m.shafts.stats(pair, float(window))
                if st["n"] < motion_shafts.AUTO_REF_MIN_POINTS or st["ref_suggest"] is None:
                    raise ValueError("мало данных: за окно набралось %d с с видимыми палками без удержания, нужно хотя бы %d" % (st["n"], motion_shafts.AUTO_REF_MIN_POINTS))
                cfg["shafts"]["pairs"][pair]["ref"] = st["ref_suggest"]
                new = m.apply(cfg)
                self._take_from_mgr()
                return {"pair": pair, "ref": new["shafts"]["pairs"][pair]["ref"], "before": st["ref"], "n": st["n"], "span_s": st["span_s"]}
            snap = m.shafts.snapshot()["pairs"].get(pair)
            if not snap or not snap.get("valid") or snap.get("raw") is None:
                raise ValueError("нет данных: у обоих валов пары палка должна быть найдена (ряд камеры задан, КЗ включено)")
            cfg["shafts"]["pairs"][pair]["ref"] = round(motion_engine.ang_diff(snap["raw"], 0.0), 2)
            new = m.apply(cfg)
            self._take_from_mgr()
            return {"pair": pair, "ref": new["shafts"]["pairs"][pair]["ref"]}

    def clarity_sample(self, zones: list, seconds: float) -> dict:
        """Цвет кругов сока за последние секунды — для кнопок «чистый» / «грязный»."""
        res = self.worker().clarity_sample([str(z) for z in zones or []], seconds)
        if not res:
            raise ValueError("на учебной камере нет кругов прозрачности")
        return {"zones": res}

    def window_sample(self, points: list, frame_size, what: str, **extra) -> dict:
        """Пипетка, «сейчас пусто» и предпросмотр окна разметки — по кадру учебного ролика."""
        if what not in ("color", "empty", "preview") or len(points or []) < 3:
            raise ValueError("замер: нужны точки окна и вид color, empty или preview")
        res = self.worker().window_sample([[float(p[0]), float(p[1])] for p in points], frame_size, what, **extra)
        if not res:
            raise ValueError("кадра ещё нет")
        return res

    def set_clip(self, clip: str) -> dict:
        with self._lock:
            self.manager()
            if clip not in self._clips:
                raise ValueError("нет такого ролика: %s" % clip)
            if clip != self.clip:
                self.clip = clip
                self._apply()
            return self.status()
