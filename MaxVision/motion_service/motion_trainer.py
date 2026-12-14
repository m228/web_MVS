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
# подгонка валов в уроке: запись короче боевой (там 150 с), чтобы ученик не ждал; вырезы берём вдвое чаще, чтобы кадров хватило
AUTOCAL_SECONDS, AUTOCAL_MIN_SECONDS, AUTOCAL_REC_STEP, AUTOCAL_MIN_FRAMES = 30, 10, 0.5, 25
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
    # «Валы · часть 2»: тот же стенд (две камеры, те же ролики), другой урок на странице
    "shafts2": {"clips": {"main": "shafts_down.mp4"}, "start": "main", "zones": ("cycle",), "camera": ("autocal_watch",), "groups": ("mirror",),
                "row": "lower", "up": ("shafts_up.mp4", "upper"), "shafts": True},
    # лента по клеткам; «секунды в минуте» — группа worktimer, которую заводит сама разметка ленты
    "belt": {"clips": {"empty": "belt_empty.mp4", "still": "belt_still.mp4", "move": "belt_move.mp4"}, "start": "move", "zones": ("belt",), "camera": (),
             "groups": ("worktimer",)},
    # урок «ПЛК и сценарии»: та же лента, но сценарии из интерфейса работают и пишут в тестовый контроллер
    "plc": {"clips": {"empty": "belt_empty.mp4", "still": "belt_still.mp4", "move": "belt_move.mp4"}, "start": "move", "zones": ("belt",), "camera": (),
            "groups": ("worktimer",), "plc": True},
    # Экзамен КЗ: ролики шахты, учебный ПЛК и два ряда валов.
    "examkz": {"clips": {"empty": "shaft_empty.mp4", "still": "shaft_still.mp4", "shafts": "shafts_down.mp4"},
               "start": "still", "zones": ("motion", "presence", "cycle"), "camera": (),
               "row": "lower", "up": ("shafts_up.mp4", "upper"), "shafts": True, "plc": True},
}


class TrainerOff(Exception):
    """Учебный движок не запущен."""


TEST_HOST = "training-plc"      # адрес тестового контроллера: любой другой адрес для записи закрыт


class _Res:
    """Ответ pymodbus-клиента без ошибки."""
    registers = ()

    def __init__(self, regs=()):
        self.registers = list(regs)

    @staticmethod
    def isError() -> bool:
        return False


class TestPlc:
    """Тестовый контроллер урока «ПЛК и сценарии»: Modbus-клиент без сети. Принимает записи сценариев в память и
    отдаёт их интерфейсу, чтобы ученик видел, что значения улетели. Больше ничего ни с чем не соединено."""

    def __init__(self):
        self._lock = threading.Lock()
        self.regs: dict = {}                    # (вид, адрес) -> значение
        self.writes = 0

    def reset(self):
        with self._lock:
            self.regs, self.writes = {}, 0

    def connect(self) -> bool:
        return True

    def close(self):
        pass

    def write_register(self, address, value, **_kw):
        with self._lock:
            self.regs[("holding", int(address))] = int(value) & 0xFFFF
            self.writes += 1
        return _Res()

    def write_registers(self, address, values, **_kw):
        with self._lock:
            for i, v in enumerate(values):
                self.regs[("holding", int(address) + i)] = int(v) & 0xFFFF
            self.writes += 1
        return _Res()

    def write_coil(self, address, value, **_kw):
        with self._lock:
            self.regs[("coil", int(address))] = int(bool(value))
            self.writes += 1
        return _Res()

    def read_holding_registers(self, address, count=1, **_kw):
        with self._lock:
            return _Res([self.regs.get(("holding", int(address) + i), 0) for i in range(int(count))])

    def snapshot(self) -> dict:
        with self._lock:
            return {"host": TEST_HOST, "writes": self.writes,
                    "registers": [{"kind": k, "address": a, "value": v} for (k, a), v in sorted(self.regs.items())]}


TEST_PLC = TestPlc()


def plc_factory(host, _port=502):
    """Фабрика Modbus-клиентов учебного движка: только тестовый контроллер, на любой другой адрес — отказ."""
    if host == TEST_HOST:
        return TEST_PLC
    raise RuntimeError("тренажёр: запись в настоящий ПЛК запрещена")


def no_plc(*_a, **_k):        # прежнее имя: тесты и вызовы извне
    return plc_factory(*_a)


def clean_scenarios(cfg, cam_ids) -> list:
    """Сценарии из конфига интерфейса для урока с тестовым ПЛК: только на учебные камеры (новый сценарий без источников остаётся), запись всегда в тестовый
    контроллер (свой адрес сценария и номер ПЛК отбрасываются), не больше MAX_ZONES."""
    out = []
    for sc in (cfg or {}).get("scenarios") or []:
        if not isinstance(sc, dict):
            continue
        sc = copy.deepcopy(sc)
        raw = [x for x in sc.get("sources") or [] if isinstance(x, dict)]
        srcs = [x for x in raw if x.get("camera") in cam_ids]
        if raw and not srcs:        # все источники с чужих камер: отбрасываем; пустой (только что созданный) сценарий оставляем
            continue
        sc["sources"] = srcs
        sc["modbus"] = None
        if isinstance(sc.get("out"), dict):
            sc["out"].pop("plc", None)
        out.append(sc)
    return out[:MAX_ZONES]


def clean_shafts(cfg) -> Optional[dict]:
    """Блок «валы» из конфига интерфейса: эталон, допуски, коррекция, усреднение; адреса ПЛК не берём."""
    raw = (cfg or {}).get("shafts")
    if not isinstance(raw, dict):
        return None
    out = {k: raw[k] for k in ("align", "avg_s", "stop_s") if k in raw}
    out["pairs"] = {pid: {k: p[k] for k in ("ref", "tol_angle", "tol_rpm", "learn", "learn_min") if k in p}
                    for pid, p in (raw.get("pairs") or {}).items() if isinstance(p, dict)}
    return out


def clean_out(out):
    """Выход в тестовый ПЛК (урок с plc): вид и адрес как есть, номер ПЛК отбрасываем: пишем всегда в тестовый."""
    if not isinstance(out, dict) or out.get("kind") not in ("holding", "coil"):
        return None
    return {k: v for k, v in out.items() if k != "plc"}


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
        z["out"] = clean_out(z.get("out")) if spec.get("plc") else None
        z.pop("rpm_out", None)
        z.pop("color_out", None)
        zones.append(z)
    zones = zones[:MAX_ZONES]
    extra = {k: copy.deepcopy(cam[k]) for k in ("frame_size",) + spec["camera"] if k in cam}
    if spec.get("groups"):
        ids = {z.get("id") for z in zones}
        extra["groups"] = [dict(copy.deepcopy(g), out=clean_out(g.get("out")) if spec.get("plc") else None) for g in cam.get("groups") or []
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
        self._scenarios: list = []              # сценарии урока «ПЛК и сценарии»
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
            self._cams, self._shafts, self._scenarios = {}, None, []
            TEST_PLC.reset()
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
            self.clip, self.lesson, self._cams, self._shafts, self._scenarios = "", "", {}, None, []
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
        if spec.get("plc"):
            cfg = {"version": 1, "modbus": {"enable": True, "host": TEST_HOST, "port": 502, "device_id": 1, "write_period_s": 1.0},
                   "cameras": cams, "scenarios": copy.deepcopy(self._scenarios)}
        else:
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
            before = (self._cams, self._shafts, self._scenarios)
            self._cams = {cid: clean_zones(raw, self.lesson, cid) for cid in self.cam_ids()}
            self._scenarios = clean_scenarios(raw, self.cam_ids()) if LESSONS[self.lesson].get("plc") else []
            self._shafts = clean_shafts(raw) if LESSONS[self.lesson].get("shafts") else None
            try:
                self._apply()
            except Exception:
                self._cams, self._shafts, self._scenarios = before
                raise
            return self.config()

    def _take_from_mgr(self):
        """Подгонка и эталон меняют настройки внутри движка: забираем их, иначе следующее сохранение страницы их затрёт."""
        cfg = self.mgr.cfg
        self._cams = {cid: clean_zones(cfg, self.lesson, cid) for cid in self.cam_ids()}
        if LESSONS[self.lesson].get("shafts"):
            self._shafts = clean_shafts(cfg)

    def autocal_start(self, cam: str, seconds: float = AUTOCAL_SECONDS) -> dict:
        """Подгонка валов на учебной камере; применить результат — отдельно. Запись короткая (по умолчанию 30 с, в бою 150), кадры чаще."""
        with self._lock:
            self.worker(cam)
            try:
                return self.manager().autocal_start(cam, [], seconds or AUTOCAL_SECONDS, min_seconds=AUTOCAL_MIN_SECONDS,
                                                    rec_step=AUTOCAL_REC_STEP, min_frames=AUTOCAL_MIN_FRAMES)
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

    def plc(self) -> dict:
        """Что записано в тестовый контроллер."""
        self.manager()
        return TEST_PLC.snapshot()

    def set_clip(self, clip: str) -> dict:
        with self._lock:
            self.manager()
            if clip not in self._clips:
                raise ValueError("нет такого ролика: %s" % clip)
            if clip != self.clip:
                self.clip = clip
                self._apply()
            return self.status()
