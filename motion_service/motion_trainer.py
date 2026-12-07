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

log = logging.getLogger("motion")

CAMERA_ID = "rtsp_train"          # под тем же id учебная камера стоит в ячейке страницы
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
    "shafts": {"clips": {"main": "shafts.mp4"}, "start": "main", "zones": ("cycle",), "camera": (), "groups": ("mirror",)},
    # лента по клеткам; «секунды в минуте» — группа worktimer, которую заводит сама разметка ленты
    "belt": {"clips": {"empty": "belt_empty.mp4", "still": "belt_still.mp4", "move": "belt_move.mp4"}, "start": "move", "zones": ("belt",), "camera": (),
             "groups": ("worktimer",)},
}


class TrainerOff(Exception):
    """Учебный движок не запущен."""


def no_plc(*_a, **_k):
    raise RuntimeError("тренажёр: запись в ПЛК запрещена")


def clean_zones(cfg, lesson: str) -> tuple:
    """(зоны, настройки камеры урока вместе с frame_size) из конфига интерфейса: только зоны урока и без выходов в ПЛК."""
    spec = LESSONS[lesson]
    cams = (cfg or {}).get("cameras") or []
    cam = next((c for c in cams if isinstance(c, dict) and c.get("id") == CAMERA_ID), None)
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
        self._zones: list = []
        self._extra: dict = {}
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
        missing = [p.name for p in clips.values() if not p.is_file()]
        if missing:
            raise ValueError("нет учебных роликов: %s" % ", ".join(missing))
        with self._lock:
            self.stop()
            mgr = self.factory(self.root)
            mgr.start()
            self.mgr, self._clips, self.clip, self.lesson = mgr, clips, clip, lesson
            self._zones, self._extra = [], {}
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
            self.clip, self.lesson, self._zones, self._extra = "", "", [], {}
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

    def worker(self):
        return self.manager().worker(CAMERA_ID)

    def status(self) -> dict:
        return {"active": self.mgr is not None, "clip": self.clip, "lesson": self.lesson, "run": self.run}

    # --- конфиг и ролик ---
    def _config(self, url: str) -> dict:
        cam = {"id": CAMERA_ID, "name": "Учебная камера", "enabled": True, "url": url, "loop": True, "proc_fps": 3,
               "hw_accel": "off", "freeze_eps": 0,          # спокойный ролик иначе объявляется «камера застыла»
               "zones": self._zones, **self._extra}
        return {"version": 1, "modbus": {"enable": False}, "cameras": [cam], "scenarios": []}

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
            before = (self._zones, self._extra)
            self._zones, self._extra = clean_zones(raw, self.lesson)
            try:
                self._apply()
            except Exception:
                self._zones, self._extra = before
                raise
            return self.config()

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
