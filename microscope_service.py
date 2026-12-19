"""Сборка микроскопа в один singleton для веб-эндпоинтов (по образцу камерного manager).

Связывает PlateClient (драйвер платы) и MicroscopeFSM (автомат) и даёт приложению
простой фасад: запустить/остановить, отдать телеметрию/статус/состояние автомата,
принять команды. app.py дёргает только `micro`.
"""
import threading
import time
from copy import deepcopy

import microscope_fsm
import m1_recorder
import plate_config
import stage_map
import substages
from perf_stats import PERF
from board_guard import BoardGuard
from microscope_plc import PlateClient
from microscope_fsm import MicroscopeFSM
from sv_source import SvSource
from logger import log_event


# поля ПЛК (sv_source), которые пишем в запись пробы CV — режим варки на момент пробы
PLC_KEYS = ("temp_app", "level", "current", "press_top", "cook_time", "substage", "v_syrup", "v_water", "v_product", "seed_qty", "seed_slurry", "seed_mu")


class MicroscopeService:
    def __init__(self):
        self.cfg = None
        self.plate = None
        self._recorder = None
        self.fsm = None
        self.sv_source = None
        self.guard = None                # защита от чёрного кадра (board_guard), живёт, пока запущен микроскоп
        # заводка: момент перехода «Сгущение(3) → Затравка и далее(4..9)»; None — варка не отслеживается
        self._last_stage = None
        self._pump_runs = 0              # сколько раз началась подкачка (стадия 5) в идущей варке
        self._stab_runs = 0              # сколько раз началась стабилизация (стадия 6)
        self._grow_runs = 0              # сколько раз начался рост (стадия 7)
        self._phase_last = None          # прошлая стадия для счёта фаз
        self._phase_ready = False        # счётчики подтянуты из журнала (перезапуск посреди варки)
        self._seed_ts = None
        self._fit_key = None            # заводка, для которой уже растянут порог муки (первая проба «готовности»)
        self._boil_t_s = None           # время с заводки до «готовности» идущей варки (известно с первой пробы стадии 9)
        self._refit_busy = False
        self._started = False
        self._last_approach = None       # последний приход подвода {row, sp_row, ai, enc, calc, …} — уходит в ближайшую пробу
        self._lock = threading.Lock()
        # CV: сессия пробы — фоновый поток «кадр → разбор → следующий» на время выдержки
        self._probe_collecting = False            # сессия сейчас набирает кадры у стекла
        self._cv_run_lock = threading.Lock()      # один разбор за раз
        # статус последнего разбора — показывается в UI (вместо тихих отказов)
        self._cv_status = {"state": "idle", "message": "", "ts": None}
        self._cv_dev: dict = {}      # на чём считал сайдкар в последней пробе: мониторинг по нему ловит «CV на CPU» (Усп с 26.11)
        # автофокус М2 (поиск фокуса по резкости) — фоновый поток + статус/результат
        self._af_thread = None
        self._af_running = False
        self._af_status = {"running": False, "phase": "idle", "table": [], "best": None, "message": ""}
        self._zip_thread = None                   # фоновый сборщик архивов варок (один на процесс, переживает reload)
        self._mc_thread = None                    # фоновый автозапуск проверки модели (вне варки)
        self._mc_failed_sig = None                # подпись настроек, на которой проверка упала с ошибкой: автозапуск её не долбит

    def start(self):
        with self._lock:
            if self._started:
                return
            self.cfg = plate_config.load()
            self._migrate_cv_thresholds()
            self.plate = PlateClient(self.cfg)
            self._recorder = m1_recorder.attach(self.plate, self._recorder)
            from paths import DATA_DIR
            self.fsm = MicroscopeFSM(self.plate, self.cfg, zero_file=DATA_DIR / "m1_zero.lock")
            self.fsm.on_photo = self._auto_photo   # кадры пробы в выдержке (см. _auto_photo)
            self.fsm.on_video = self._auto_video   # запись видео пробы на выдержку (см. _auto_video)
            self.fsm.on_varka_count = self._persist_varka   # persist счётчика варок (автокалибровка)
            self.fsm.on_mode_change = self._log_mode        # режим автомата (Автомат / выключен / Ручной / авария) -> журнал режима
            self.fsm.on_autocal_done = self._log_autocal    # итог автокалибровки -> autocal.log + «последняя»
            self.fsm.on_probe_positions = self._on_probe_positions   # три датчика на отводе/подводе -> мониторинг
            # довод по датчику делает прошивка платы, доезд цикла идёт по выбранному датчику (энкодер/аналог).
            # Автокалибровка нуля работает в ПК (см. set_autocal).
            self._sync_cv_fsm()                    # выдержка «по CV» (N кадров), если CV включён
            self.plate.start()
            self.fsm.start()
            # режим «Автомат» (галочка камеры) = мастер авто-цикла: включаем циклический режим
            if self.cfg.get("camera_mode") in ("auto", "trigger"):
                self.fsm.set_cyclic(True)
            # этап A: источник СВ/стадии из ПЛК (если включён в конфиге)
            svc = self.cfg.get("sv_source", {}) or {}
            if svc.get("enabled"):
                self.sv_source = SvSource(svc, on_update=self._on_sv,
                                          fallback_host=self.cfg.get("host", ""))
                self.sv_source.start()
            self.guard = BoardGuard({"camera": self._guard_camera, "state": lambda: self.fsm.state, "status": lambda: self.plate.status,
                                     "light": self.plate.reapply_led})
            self.guard.start()
            self._started = True
            if self._zip_thread is None or not self._zip_thread.is_alive():
                self._zip_thread = threading.Thread(target=self._boil_zip_loop, name="boil-zip", daemon=True)
                self._zip_thread.start()
            if self._mc_thread is None or not self._mc_thread.is_alive():
                self._mc_thread = threading.Thread(target=self._model_check_loop, name="model-check-auto", daemon=True)
                self._mc_thread.start()
            log_event("microscope_service", "Микроскоп запущен",
                      "info", {"host": self.cfg.get("host"), "port": self.cfg.get("port"),
                               "sv_source": bool(svc.get("enabled"))})

    def _guard_camera(self):
        """Камера микроскопа для защиты от чёрного кадра: идёт ли поток, сколько он чёрный, жив ли последний кадр."""
        from camera_core import manager
        serial = (plate_config.load().get("camera_serial") or "").strip()
        w = manager.workers.get(serial) if serial else None       # воркер не создаём ради проверки
        bw = getattr(w, "black", None)
        cur = getattr(w, "current_config", None)
        camera = {"serial": serial, "streaming": bool(w is not None and w.running), "current": dict(cur) if cur else None,
                  "black_s": bw.seconds() if bw is not None else 0.0, "live": bool(bw is not None and bw.live())}
        snapshot = getattr(w, "black_snapshot", None)
        jpeg = None
        if camera["streaming"] and snapshot and time.monotonic() - snapshot[0] < 2:
            try:
                import cv2
                ok, buf = cv2.imencode(".jpg", snapshot[1], [cv2.IMWRITE_JPEG_QUALITY, 90])
                if ok:
                    jpeg = buf.tobytes()
            except Exception as exc:
                log_event("m1_recorder", "Не удалось сжать кадр М1: %s" % exc, "warn")
        m1_recorder.record(self.plate, "camera", _jpeg=jpeg, serial=serial, live=camera["live"],
                           streaming=camera["streaming"], black_s=camera["black_s"],
                           median=getattr(bw, "med", None), p99=getattr(bw, "p99", None),
                           exposure=(camera["current"] or {}).get("exposure_time"))
        return camera

    def guard_status(self):
        """Последний перезапуск платы защитой от чёрного кадра ({} — не было) — для мониторинга."""
        return {}  # совместимость с мониторингом старых записей о перезапусках

    BOIL_ZIP_TICK_S = 120       # раз во столько сборщик архивов смотрит, нет ли законченной варки без архива

    def _boil_quiet(self):
        """Варки сейчас нет — архив можно собирать: стадия вне зоны авто-цикла пробы (3…9, 20 УНВ — та же проверка,
        что у цикла), проба не набирается и не разбирается. Нет связи с ПЛК — стадия 0, решают проба и «варка закончена»."""
        if self._probe_collecting or self._cv_run_lock.locked():
            return False
        fsm = self.fsm
        return not (fsm is not None and fsm._stage_in())

    def _boil_zip_loop(self):
        """Фон: законченные варки → ZIP (boil_archive), только в перерыве между варками, по одной, с паузами между пробами.
        Варка началась посреди сборки — бросаем (.part удаляется), соберётся в следующий перерыв. Ошибки — в лог."""
        import boil_archive
        failed = set()
        while True:
            time.sleep(self.BOIL_ZIP_TICK_S)
            try:
                cfg = self.cfg or {}
                st = boil_archive.settings(cfg.get("cv"))
                serial = (cfg.get("camera_serial") or "").strip()
                if not (self._started and st["enabled"] and serial and self._boil_quiet()):
                    continue
                dest = boil_archive.out_dir(st)
                for g in boil_archive.pending(serial, dest):
                    name = boil_archive.archive_name(serial, g)
                    if name in failed:                # битая проба и т.п. — не долбим одну варку, остальные идут; повтор после перезапуска
                        continue
                    t0 = time.time()
                    try:
                        p = boil_archive.pack(serial, g, dest, int(st["early_jpeg_quality"] or 0),
                                              stop=lambda: not (self._started and self._boil_quiet()), pause_s=0.05)
                    except Exception as e:
                        failed.add(name)
                        log_event("microscope_service", "Архив варки не собран", "warn", {"file": name, "error": repr(e)})
                        continue
                    if p is None:
                        log_event("microscope_service", "Архив варки отложен: началась варка", "info", {"boil": g[0]["ts"]})
                        break
                    log_event("microscope_service", "Архив варки собран", "info",
                              {"file": p.name, "mb": round(p.stat().st_size / 1e6), "sec": round(time.time() - t0)})
                    gone = boil_archive.enforce_limit(dest, float(st["max_gb"]))
                    if gone:
                        log_event("microscope_service", "Старые архивы варок удалены (лимит места)", "info", {"files": gone})
            except Exception as e:
                log_event("microscope_service", "Сборщик архивов варок: сбой", "warn", {"error": repr(e)})

    def active(self) -> bool:
        """Микроскоп на этом клиенте работает (запущен автомат): окно перезапуска решает он, иначе — ночное (auto_update)."""
        return bool(self._started and self.fsm is not None)

    def restart_window(self):
        """Окно для перезапуска приложения (автообновление): (True, "") или (False, причина). Кроме автомата смотрит связь с ПЛК
        (стадия без связи «залипает»), набор/разбор пробы и проверку модели."""
        import model_check
        fsm = self.fsm
        if not self._started or fsm is None:
            return False, "микроскоп выключен"
        if self.sv_source is None or not self.sv_source.status().get("connected"):
            return False, "нет связи с ПЛК"
        if self._probe_collecting or self._cv_run_lock.locked():
            return False, "идёт проба или разбор"
        if model_check.STATE["running"]:
            return False, "идёт проверка модели"
        return fsm.restart_window()

    MODEL_CHECK_TICK_S = 60      # раз во столько смотрим, не устарела ли проверка модели и нет ли окна между варками

    def _mc_health(self):
        import cv_client
        cv = self.cv_config()
        return cv_client.health(cv.get("service_url", "http://127.0.0.1:8765")) if cv.get("enabled") else None

    def model_check_status(self):
        import model_check
        return model_check.status(self.cv_config(), self._mc_health())

    def model_check_run(self, by="manual"):
        """Запуск проверки модели по эталону. Идёт варка (проба, стадия цикла) — отказ: прогон ~70 кадров грузит видеокарту и мешает пробам."""
        import model_check
        if not self._boil_quiet():
            return {"started": False, "reason": "boil"}
        cv = self.cv_config()
        return model_check.start(cv, cv.get("service_url", "http://127.0.0.1:8765"), self._mc_health(),
                                 stop=lambda: not (self._started and self._boil_quiet()), by=by)

    def _model_check_loop(self):
        """Фон: настройки CV / модель сменились после последней проверки — прогнать эталон, но только в перерыве между варками.
        Варка началась посреди прогона — он прерывается (ничего не пишется) и повторится в следующий перерыв."""
        while True:
            time.sleep(self.MODEL_CHECK_TICK_S)
            try:
                self._model_check_tick()
            except Exception as e:
                log_event("microscope_service", "Автозапуск проверки модели: сбой", "warn", {"error": repr(e)})

    def _model_check_tick(self):
        """Один заход автозапуска. Возвращает True, если проверка запущена (и дождалась конца)."""
        import cv_client
        import model_check
        cv = self.cv_config()
        if not (self._started and cv.get("enabled") and cv.get("model_check_auto", True) and self._boil_quiet()) or model_check.STATE["running"]:
            return False
        h = cv_client.health(cv.get("service_url", "http://127.0.0.1:8765"))
        st = model_check.status(cv, h)
        if not (st["ref"]["present"] and st["online"] and st["stale"]):
            return False
        sig = model_check.signature(cv, (h or {}).get("detector"), (h or {}).get("model_path"))
        if sig == self._mc_failed_sig:
            return False
        r = self.model_check_run(by="auto")
        if not r.get("started"):
            return False
        log_event("microscope_service", "Проверка модели запущена автоматически (настройки изменились)", "info", {"sig": sig})
        while model_check.STATE["running"]:
            time.sleep(2)
        if model_check.STATE["error"]:
            self._mc_failed_sig = sig
        return True

    def _photo_suffix(self):
        """Суффикс в конец имени сырого скрина: стадия варки + СВ (напр. «st7_SV82_2» = стадия 7,
        СВ 82.2), чтобы по имени было видно, на какой стадии и при каком СВ снят кадр.
        Точку в СВ меняем на «_» (в имени файла точка нежелательна)."""
        stage = self.fsm.stage if self.fsm else None
        sv = self.fsm.sv if self.fsm else None
        parts = []
        if stage is not None:
            parts.append("st%d" % int(stage))
        if sv is not None:
            parts.append("SV" + ("%.1f" % float(sv)).replace(".", "_"))
        return "_".join(parts)

    def _migrate_cv_thresholds(self):
        """Один раз: старые сохранённые пороги групп/формы заменяем стартовыми из «Памятки оператора»
        (группы 500/900 мкм, игла 3,0, выпуклость 0,90, вытянутые от 1,6). Округлость и уверенность
        модели не трогаем. Метка th_ver в plate_config.json — чтобы не затирать правки Макса снова."""
        cv = (self.cfg or {}).get("cv") or {}
        if int(cv.get("th_ver", 0)) >= 2:
            return
        patch = {"th_ver": 2,
                 "groups": {"small_max_um": 500.0, "medium_max_um": 900.0},
                 "shape": {"max_aspect": 3.0, "min_solidity": 0.90, "suspect_aspect": 1.6}}
        self.cfg = plate_config.save({"cv": patch})
        log_event("microscope_service", "Пороги CV обновлены на стартовые из памятки (th_ver=2)", "info", patch)

    def _auto_photo(self):
        """Колбэк автомата: дёргается на входе в выдержку пробы и далее каждые shot_interval_sec
        (не зависит от camera_mode: camera_mode рулит лишь авто-СТАРТОМ цикла по стадии).
          * CV включён → на первом вызове стартует СЕССИЯ ПРОБЫ (см. _cv_probe_session): кадры
            берутся подряд по готовности обработки, а не по этому таймеру; повторные вызовы — no-op;
          * CV выключен, тумблер «Сырые фото» (вкладка «Цикл») включён → по таймеру пишем сырой
            файл в датасет (png/jpg), как раньше.
        Нужен серийник и живой стрим. Все причины пропуска пишем в лог, чтобы было видно почему."""
        cfg = self.cfg or {}
        if (cfg.get("cv") or {}).get("enabled"):
            self._start_probe_session()
            return
        if not (cfg.get("probe_cycle") or {}).get("photo_enabled", False):
            return
        serial = (cfg.get("camera_serial") or "").strip()
        if not serial:
            log_event("microscope_service", "Скрин пробы пропущен: не задан camera_serial", "warn")
            return
        try:
            from camera_core import manager as cam_manager
            worker = cam_manager.get(serial)
            if not worker.running:
                log_event("microscope_service",
                          "Скрин пробы пропущен: камера не стримит (открой страницу/поток камеры)",
                          "warn", {"serial": serial})
                return
            fmt = (cfg.get("probe_cycle") or {}).get("photo_format", "png")
            worker.photo_suffix = self._photo_suffix()
            worker.snap("microscope", fmt)
            log_event("microscope_service", "Скрин пробы: запрошен снимок", "info",
                      {"serial": serial, "format": fmt})
        except Exception as e:
            log_event("microscope_service", "Ошибка скрина пробы", "warn", {"error": str(e)})

    def _auto_video(self, duration):
        """Колбэк автомата: на входе в выдержку — писать видео пробы на duration сек (авто-финиш).
        Как и скрин, делается всегда при пробе (не зависит от camera_mode); нужен серийник и стрим."""
        cfg = self.cfg or {}
        serial = (cfg.get("camera_serial") or "").strip()
        if not serial:
            return
        try:
            from camera_core import manager as cam_manager
            worker = cam_manager.get(serial)
            if not worker.running:
                log_event("microscope_service",
                          "Видео пробы пропущено: камера не стримит", "warn", {"serial": serial})
                return
            worker.on_video(int(duration), "microscope")
            log_event("microscope_service", "Видео пробы: старт записи", "info",
                      {"serial": serial, "duration": int(duration)})
        except Exception as e:
            log_event("microscope_service", "Ошибка видео пробы", "warn", {"error": str(e)})

    # ---------- CV: анализ пробы (компьютерное зрение) ----------
    # Кадры пробы живут в ПАМЯТИ: камера → модель. На диск идёт только распознанный overlay
    # (JPEG) + result.json. Сырые файлы пишутся лишь при тумблере «Сырые фото».
    # Темп кадров задаёт сама обработка: кадр разобран → берём следующий. У стекла стоим не по
    # секундам, а до frames_per_probe разобранных кадров — потом сервис даёт автомату «отводи»
    # (fsm.cv_release). Триггер "cv" запускает следующую пробу, когда эта сохранена (fsm.cv_end).

    PROBE_MAX_FRAMES = 12      # потолок кадров на пробу (overlay каждого ~15 МБ в памяти)
    PROBE_MODE_DWELL = 23      # режим автомата «выдержка у стекла» (см. microscope_fsm)

    def _set_cv_status(self, state, message=""):
        """Статус разбора для UI: idle / running / ok / no_camera / no_frames / overexposed / black /
        sidecar_offline / error. Любой отказ виден на странице, а не только в логе."""
        # t — эпоха: мониторинг по ней отличает свежий отказ от залипшего с прошлой варки
        self._cv_status = {"state": state, "message": message, "ts": time.strftime("%H:%M:%S"), "t": time.time()}
        if state != "running":      # «разобрано кадров N из M» идёт на каждый кадр — в журнал не пишем; остальное (итог пробы, отказы) — да
            log_event("cv_status", "CV: %s — %s" % (state, message), "info" if state in ("idle", "ok") else "warn",
                      {"state": state, "stage": getattr(self.fsm, "stage", None)})

    def cv_status(self):
        return {**self._cv_status, **self._cv_dev}

    def _cv_frames_per_probe(self, cv, stage=None):
        """Кадров на пробу: на подкачке (стадия 5) — из быстрого цикла (probe_cycle.fast.frames), иначе обычное cv.frames_per_probe."""
        fast = ((self.cfg or {}).get("probe_cycle") or {}).get("fast") or {}
        if stage == 5 and fast.get("enabled", True):
            return max(1, min(self.PROBE_MAX_FRAMES, int(fast.get("frames", 1))))
        return max(1, min(self.PROBE_MAX_FRAMES, int(cv.get("frames_per_probe", 3))))

    def _sync_cv_fsm(self):
        """Передать автомату настройки выдержки «по CV» (вкл / кадров / защитная пауза /
        страховка) — на старте и при каждой правке настроек CV."""
        if not self.fsm:
            return
        cv = (self.cfg or {}).get("cv") or {}
        self.fsm.set_cv_dwell(bool(cv.get("enabled")),
                              frames=self._cv_frames_per_probe(cv),
                              gap_sec=cv.get("gap_sec", 10),
                              timeout_sec=cv.get("dwell_timeout_sec", 120))

    def _probe_at_glass(self):
        """Автомат стоит в выдержке у стекла — кадры пробы можно брать."""
        return self.fsm is not None and self.fsm.mode == self.PROBE_MODE_DWELL

    def _start_probe_session(self):
        """Запустить сессию пробы в фоне (не блокируем FSM); уже набирает кадры — ничего не делаем."""
        if self._probe_collecting:
            return
        self._probe_collecting = True
        threading.Thread(target=self._cv_probe_session, daemon=True).start()

    def _grab_frame(self, worker, save_raw=False, fmt=None, timeout=5.0):
        """Следующий кадр стрима → в память (при save_raw — ещё и сырым файлом в датасет).
        None — камера не отдала кадр за timeout."""
        got = threading.Event()
        box = []

        def sink(img):
            box.append(img)
            got.set()

        if save_raw:
            worker.photo_suffix = self._photo_suffix()
        worker.snap("microscope" if save_raw else None, fmt, save=save_raw, sink=sink)
        if got.wait(timeout):
            return box[0]
        worker.snap_once = False     # кадра нет — снять запрос, чтобы он не сработал позже
        return None

    def _overexposed(self, img, worker, serial):
        """Пересвеченный кадр (белое поле — экспозиция не та) в пробу не идёт: статус «пересвет»
        на странице и ошибка в журнал с тем, что сейчас стоит в камере."""
        import camera_params
        over, med, sat = camera_params.overexposure(img)
        if over:
            cur = getattr(worker, "current_config", None) or {}
            self._set_cv_status("overexposed", "проба пропущена: кадр пересвечен (яркость %d из 255, экспозиция %s мкс) — проверь камеру" % (
                med, cur.get("exposure_time", "?")))
            log_event("microscope_service", "CV: кадр пробы пересвечен — в пробу не идёт", "error",
                      {"serial": serial, "median": round(med), "saturated_pct": round(sat * 100, 1), "camera": cur})
        return over

    def _black(self, img, worker, serial):
        """Абсолютно чёрный кадр (нет света или плата зависла) в пробу не идёт: статус «black» и ошибка в журнал."""
        import camera_params
        black, med, p99 = camera_params.blackness(img)
        if black:
            cur = getattr(worker, "current_config", None) or {}
            self._set_cv_status("black", "проба пропущена: кадр абсолютно чёрный (яркость %d из 255) — нет света, проверь плату и подсветку" % med)
            log_event("microscope_service", "CV: кадр пробы чёрный — в пробу не идёт", "error",
                      {"serial": serial, "median": round(med), "p99": round(p99), "camera": cur})
        return black

    def _cv_probe_session(self):
        """Сессия пробы (фон): у стекла «снять кадр → разобрать → следующий», пока не разобрано
        frames_per_probe кадров. Затем автомату — «отводи» (cv_release), а проба досохраняется
        (разломы по серии + overlay JPEG). В конце cv_end: CV готов к следующей пробе.
        Любой отказ (нет камеры/кадров) тоже отпускает автомат — у стекла он не зависает."""
        cfg = self.cfg or {}
        cv = cfg.get("cv") or {}
        serial = (cfg.get("camera_serial") or "").strip()
        fsm = self.fsm
        released = False
        locked = False
        if fsm:
            fsm.cv_begin()
        try:
            if not serial:
                self._set_cv_status("no_camera", "проба не разобрана: камера не выбрана")
                log_event("microscope_service", "CV: проба пропущена — не задан camera_serial", "warn")
                return
            from camera_core import manager as cam_manager
            worker = cam_manager.get(serial)
            for _ in range(20):          # страница сама перезапускает оборвавшийся поток (сторож) — даём ей до 10 с, прежде чем пропускать пробу
                if worker.running:
                    break
                time.sleep(0.5)
            if not worker.running:
                self._set_cv_status("no_camera", "проба не разобрана: камера не стримит")
                log_event("microscope_service",
                          "CV: проба пропущена — камера не стримит (открой страницу/поток камеры)",
                          "warn", {"serial": serial})
                return
            # прошлая проба ещё досохраняется / идёт ручной разбор — ждём, но недолго
            locked = self._cv_run_lock.acquire(timeout=10)
            if not locked:
                self._set_cv_status("error", "проба не разобрана: CV занят прошлым разбором")
                log_event("microscope_service", "CV: проба пропущена — CV занят более 10 с", "warn")
                return
            pc = cfg.get("probe_cycle") or {}
            save_raw = bool(pc.get("photo_enabled", False))
            fmt = pc.get("photo_format", "png")
            stage = fsm.stage if fsm else None
            need = self._cv_frames_per_probe(cv, stage)
            deadline = time.time() + max(10, int(cv.get("dwell_timeout_sec", 120)))   # страховка
            run = self._cv_begin(cfg)
            overexposed = False
            while (self._probe_at_glass() and len(run["overlays"]) < need
                   and time.time() < deadline):
                img = self._grab_frame(worker, save_raw, fmt)
                if img is None or not self._probe_at_glass():
                    break      # камера молчит / кадр пришёл уже после начала отвода (в движении)
                if self._overexposed(img, worker, serial) or self._black(img, worker, serial):
                    overexposed = True
                    break      # экспозиция/свет те же — следующие кадры будут такими же белыми или чёрными
                self._cv_analyze_one(run, img)
                done = len(run["overlays"])
                if fsm:
                    fsm.cv_progress(done)
                self._set_cv_status("running", "проба: разобрано кадров %d из %d" % (done, need))
            self._probe_collecting = False
            done = len(run["overlays"])
            if fsm:
                fsm.cv_release(ok=done > 0)     # кадры набраны → отвод; сохранение идёт параллельно
            released = True
            if done:
                self._cv_finish(run, stage, serial)
            elif not overexposed:      # пересвет: статус и запись в журнал уже есть
                self._set_cv_status("no_frames", "нет кадров пробы: камера не отдала кадр")
                log_event("microscope_service", "CV: кадры пробы не получены", "warn",
                          {"serial": serial})
        except Exception as e:
            self._set_cv_status("error", "ошибка разбора: %s" % e)
            log_event("microscope_service", "Ошибка CV-анализа пробы", "error", {"error": str(e)})
        finally:
            self._probe_collecting = False
            if locked:
                self._cv_run_lock.release()
            if fsm:
                if not released:
                    fsm.cv_release(ok=False)
                fsm.cv_end()

    def lab_snap(self, label):
        """Калибровка разломов: снять ЖИВОЙ кадр с камеры и сохранить его чистым PNG с меткой
        (fracture / ok / unknown) в fracture_lab/. Не мешает пробе: во время набора кадров пробы отказ."""
        import fracture_lab
        cfg = self.cfg or {}
        serial = (cfg.get("camera_serial") or "").strip()
        if not serial:
            return {"error": "no_camera", "hint": "камера не выбрана"}
        from camera_core import manager as cam_manager
        worker = cam_manager.get(serial)
        if not worker.running:
            return {"error": "no_camera", "hint": "камера не стримит — подключи поток"}
        if self._probe_collecting or self._cv_run_lock.locked():
            return {"error": "busy", "hint": "идёт проба/разбор — подожди"}
        img = self._grab_frame(worker)
        if img is None:
            return {"error": "no_frame", "hint": "камера не отдала кадр за 5 с"}
        return {"status": "ok", "name": fracture_lab.save_frame(img, label)}

    def analyze_last_probe(self):
        """Ручной разбор (кнопка «Разобрать пробу», /api/cv/analyze): взять ЖИВОЙ кадр с камеры
        и разобрать его. Сырых файлов на диске нет, поэтому разбираем то, что камера видит сейчас."""
        cfg = self.cfg or {}
        serial = (cfg.get("camera_serial") or "").strip()
        if not serial:
            self._set_cv_status("no_camera", "камера не выбрана")
            return {"status": "no_camera"}
        from camera_core import manager as cam_manager
        worker = cam_manager.get(serial)
        if not worker.running:
            self._set_cv_status("no_camera", "камера не стримит — подключи поток")
            return {"status": "no_camera"}
        if self._cv_run_lock.locked():
            return {"status": "busy"}
        stage = self.fsm.stage if self.fsm else None
        self._set_cv_status("running", "разбор…")
        threading.Thread(target=self._cv_live_worker, args=(stage, worker, serial), daemon=True).start()
        return {"status": "started"}

    def _cv_live_worker(self, stage, worker, serial):
        """Фон: снять один живой кадр в память и разобрать."""
        if not self._cv_run_lock.acquire(blocking=False):
            return
        try:
            img = self._grab_frame(worker)
            if img is None:
                self._set_cv_status("no_frames", "камера не отдала кадр за 5 с")
                log_event("microscope_service", "CV: живой кадр не получен за 5 с", "warn")
                return
            if self._overexposed(img, worker, serial) or self._black(img, worker, serial):
                return
            run = self._cv_begin(self.cfg or {})
            self._cv_analyze_one(run, img)
            self._cv_finish(run, stage, serial)
        except Exception as e:
            self._set_cv_status("error", "ошибка разбора: %s" % e)
            log_event("microscope_service", "Ошибка CV-анализа кадра", "error", {"error": str(e)})
        finally:
            self._cv_run_lock.release()

    def _cv_begin(self, cfg):
        """Начать разбор: настройки + проверка сайдкара. Возвращает накопитель кадров серии."""
        import cv_client
        cv = cfg.get("cv") or {}
        fr_cfg = cfg.get("fracture") or {}
        url = cv.get("service_url", "http://127.0.0.1:8765")
        self._set_cv_status("running", "разбор…")
        return {
            "cv": cv, "url": url,
            "sidecar_ok": cv_client.health(url) is not None,    # кристаллы (YOLO) — опционально
            "fr_cfg": fr_cfg, "fr_on": fr_cfg.get("enabled", True),
            # overlays — ЧИСТЫЕ кадры серии (контуры в картинку не впекаем — их рисует браузер)
            "frame_recs": [], "overlays": [], "zones": [], "timing": {}, "answered": 0, "shape": None,
            "svs": [],       # СВ на момент каждого кадра: от него зависит, идёт ли брак в рассев
            "plc": [],       # снимки полей ПЛК (PLC_KEYS) на момент каждого кадра — в запись пробы
            "t0": time.time(),
            "phase": self._current_phase(self.fsm.stage if self.fsm else None, (self._plc_snapshot() or {}).get("substage")),    # фаза на начало пробы (стадия + подстадия ПЛК): она же и остаётся у пробы
            "stage": self.fsm.stage if self.fsm else None,                          # стадия на начало пробы (9 = «готовность»: длительность варки становится известной)
        }

    def _cv_analyze_one(self, run, img):
        """Один кадр (BGR, из памяти) → сайдкар (детекции) → cv_analyzer (измерения) + зоны
        разломов. Результат копится в run; сырой кадр нигде не сохраняется."""
        import cv2
        import cv_analyzer
        import cv_fracture
        import cv_pipeline
        cv = run["cv"]
        snap = self._plc_snapshot()
        if snap:
            run["plc"].append(snap)
        # --- кристаллы (сайдкар YOLO), если он поднят ---
        summary, objects = None, []
        t_cv = time.perf_counter()
        if run["sidecar_ok"]:
            det = cv_pipeline.detect(run["url"], img, cv)
            if det:
                resp = det["resp"]
                run["answered"] += 1
                run["timing"] = det["timing"]
                # чем и как снята проба: паспорт модели от сайдкара + параметры, что реально ушли в infer
                run["detector"] = resp.get("detector")
                dd, tm = (resp.get("detector") or {}), (det["timing"] or {})
                self._cv_dev = {"device": str(dd.get("device") or ""), "device_name": str(dd.get("device_name") or ""),
                                "infer_ms": tm.get("infer_ms") or tm.get("total_ms"), "dev_t": time.time()}
                run["infer"] = det["meta"]
                sv = self.fsm.sv if self.fsm else None
                run["svs"].append(sv)
                objs = det["objs"]
                seed_age_s = (max(0, int(run.get("t0", time.time()) - self._seed_ts)) if self._seed_ts is not None else None)   # время с заводки — для плавного порога муки
                if seed_age_s is not None and run.get("stage") == 9 and self._boil_t_s is None:
                    self._boil_t_s = seed_age_s       # первая проба «готовности»: длительность варки известна — эта и все следующие пробы сразу считаются по растянутой кривой
                res = cv_analyzer.analyze(img, objs, cv_cfg=cv, with_overlay=False, sv=sv,
                                          phase=run.get("phase"), seed_age_s=seed_age_s,
                                          boil_t_s=self._boil_t_s if self._seed_ts is not None else None)
                summary, objects = res["summary"], res["objects"]
                tm = run.get("timing") or {}
                PERF.record("microscope:cv", (time.perf_counter() - t_cv) * 1000.0, got=len(objects),
                            note="сайдкар %d мс (infer %d, NMS %d), частей %s" % (tm.get("total_ms") or 0, tm.get("infer_ms") or 0, tm.get("nms_ms") or 0, tm.get("tiles", "—")))
        # --- разломы (чистый OpenCV, всегда) ---
        t_fr = time.perf_counter()
        run["zones"].append(cv_fracture.detect_zones(img, run["fr_cfg"]) if run["fr_on"] else [])
        if run["fr_on"]:
            PERF.record("microscope:fracture", (time.perf_counter() - t_fr) * 1000.0, got=len(run["zones"][-1]))
        run["frame_recs"].append({"file": "frame_%d" % len(run["overlays"]),
                                  "summary": summary, "objects": objects})
        run["overlays"].append(img)
        run["shape"] = img.shape

    def _cv_finish(self, run, stage, serial):
        """Закрыть разбор: подтвердить разломы по серии кадров, сохранить пробу (чистые кадры в
        JPEG + объекты с контурами + result.json), выставить итоговый статус."""
        import cv_analyzer
        import cv_fracture
        import cv_store
        cv = run["cv"]
        overlays = run["overlays"]
        # миниатюра пробы — кадр 0 с контурами (в ленте проб видно, что распознано)
        thumb_img = cv_analyzer.draw_objects(overlays[0], run["frame_recs"][0]["objects"])
        # подтверждение разломов по серии кадров; зоны уходят в result.json — их рисует браузер
        fracture = None
        if run["fr_on"]:
            confirmed, fr_summary = cv_fracture.confirm(run["zones"], run["fr_cfg"])
            fr_summary["area_pct"] = cv_fracture.area_pct(confirmed, run["shape"])
            cv_fracture.draw(thumb_img, confirmed, confirmed=True)
            cands = cv_fracture.candidates(run["zones"], confirmed, run["fr_cfg"])
            cv_fracture.number_zones(confirmed, cands)
            fracture = {"summary": fr_summary, "zones": confirmed, "candidates": cands,
                        "size": [int(run["shape"][1]), int(run["shape"][0])]}
            if fr_summary["has_fracture"]:
                log_event("microscope_service",
                          "Разлом обнаружен: %d зон (%.1f%% кадра)" % (
                              fr_summary["zones"], fr_summary["area_pct"]),
                          "warn", {"serial": serial, "zones": fr_summary["zones"]})

        saved = cv_store.save_sample(serial, stage, run["frame_recs"], overlays, run["timing"],
                                     keep_last=int(cv.get("keep_last", 50)), keep_boils=int(cv.get("keep_boils", 10)), fracture=fracture,
                                     jpeg_quality=int(cv.get("overlay_jpeg_quality", 85)), frame_format=str(cv.get("frame_format", "png")), max_gb=float(cv.get("archive_max_gb", 30)),
                                     thumb_img=thumb_img,
                                     sv=(sum(x for x in run["svs"] if x is not None) / max(1, len([x for x in run["svs"] if x is not None]))
                                         if any(x is not None for x in run["svs"]) else None),
                                     plc=self._plc_summary(run), phase=run.get("phase"),
                                     detector=run.get("detector"), infer=run.get("infer"), approach=self._take_approach())
        if saved and stage == 9 and self._fit_key != self._seed_ts:
            self._fit_key = self._seed_ts                 # первая проба «готовности» этой варки: длительность известна — растягиваем порог муки и пересчитываем варку
            self._spawn_refit(serial)
        if not saved:
            self._set_cv_status("error", "не удалось сохранить пробу (см. лог)")
        elif not run["sidecar_ok"]:
            self._set_cv_status("sidecar_offline", "сайдкар не отвечает — кристаллы не посчитаны")
            log_event("microscope_service", "CV: сайдкар не отвечает, кристаллы не посчитаны",
                      "warn", {"url": run["url"]})
        elif run["answered"] == 0:
            self._set_cv_status("sidecar_offline", "сайдкар не вернул детекции (см. лог)")
        else:
            self._set_cv_status("ok", "разбор готов: %d крист., кадров %d" % (
                round(saved["summary"].get("count") or 0), len(overlays)))

    def _spawn_refit(self, serial):
        """Фоновый пересчёт плавного порога муки под длительность варок (авто: пользователю ничего нажимать не нужно). Один за раз."""
        if self._refit_busy:
            return
        self._refit_busy = True

        def run():
            try:
                import cv_store
                n = cv_store.refit_curve(serial)
                if n:
                    log_event("microscope_service", "Плавный порог муки растянут под длительность варки: пересчитано проб %d" % n, "info", {"serial": serial})
            except Exception as e:
                log_event("microscope_service", "Не удалось растянуть плавный порог муки", "warn", {"error": str(e)})
            finally:
                self._refit_busy = False
        threading.Thread(target=run, name="cv-refit", daemon=True).start()

    def _phase_init(self):
        """Счётчики фаз после перезапуска приложения посреди варки — по журналу идущей варки (иначе вторая подкачка стала бы первой)."""
        if self._phase_ready:
            return
        serial = ((self.cfg or {}).get("camera_serial") or "").strip()
        if not serial:
            return
        self._phase_ready = True
        try:
            import cv_store
            st = cv_store.phase_state(serial)
            self._pump_runs, self._stab_runs, self._grow_runs, self._phase_last = st["pump"], st["stab"], st["grow"], st["last"]
            if self._seed_ts is None and st.get("seed_ts") is not None:
                self._seed_ts = st["seed_ts"]                  # заводка идущей варки — из журнала: иначе после перезапуска порог муки скачет на пороге фазы
                self._boil_t_s = st.get("boil_t_s")
                self._fit_key = self._seed_ts if self._boil_t_s else None
        except Exception as e:
            log_event("microscope_service", "Счётчики фаз из журнала не подтянулись", "warn", {"error": str(e)})

    def _count_phases(self, stage):
        """Фазы варки по порядку стадий: каждая новая «5» — новая подкачка, каждая новая «6» — новая стабилизация, каждая новая «7» — новый рост;
        сгущение (2–3) — новая варка. Счёт нужен как запасной путь, когда подстадия ПЛК номера не несёт (50 / 70)."""
        self._phase_init()
        prev, self._phase_last = self._phase_last, stage
        if stage in (2, 3) and prev not in (2, 3):
            self._pump_runs = self._stab_runs = self._grow_runs = 0
        elif stage == 5 and prev != 5:
            self._pump_runs += 1
        elif stage == 6 and prev != 6:
            self._stab_runs += 1
        elif stage == 7 and prev != 7:
            self._grow_runs += 1

    def _current_phase(self, stage, sub=None):
        """Фаза пробы, начатой на стадии stage (sub — подстадия ПЛК на этот момент): p<N> подкачка, s<N> стабилизация, g<N> рост, clr / gbp / gzp
        или None. Номер — из подстадии (72 → g1), а нет его — по порядку входа в стадию. УНВ / пауза посреди варки — фаза последней настоящей стадии."""
        import cv_store
        if stage in cv_store.PAUSE_STAGES:
            stage, sub = self._phase_last, None
        if stage in (5, 6, 7):
            return cv_store.phase_key(stage, {5: self._pump_runs, 6: self._stab_runs, 7: self._grow_runs}, sub)
        return None

    def _note_stage(self, stage):
        """Заводка = переход из «Сгущения»(3) в 4..9 (затравка и далее). Вход в 2/3 из другой стадии —
        новая варка, отсчёт сбрасывается. Перезапуск приложения посреди варки момент заводки теряет (None).
        УНВ / пауза (cv_store.PAUSE_STAGES) пропускаются: иначе рост 7 → 20 → 7 считался вторым ростом."""
        import cv_store
        if stage is None or stage in cv_store.PAUSE_STAGES:
            return
        self._count_phases(stage)
        prev, self._last_stage = self._last_stage, stage
        if prev == 3 and 4 <= stage <= 9:
            self._seed_ts = time.time()
            self._boil_t_s = None
            self._spawn_refit((self.cfg or {}).get("camera_serial") or "")           # началась новая варка — предыдущая закрыта (в т.ч. без «готовности»)
        elif stage in (2, 3) and prev not in (2, 3):
            self._seed_ts = None
            self._boil_t_s = None
            self._spawn_refit((self.cfg or {}).get("camera_serial") or "")

    def _plc_snapshot(self):
        """Текущие значения ПЛК из sv_source для записи пробы (только чтение). Нет связи — None."""
        src = self.sv_source
        if not src:
            return None
        try:
            st = src.status()
        except Exception:
            return None
        if not st.get("connected"):
            return None
        vals = st.get("values") or {}
        snap = {k: vals[k] for k in PLC_KEYS if vals.get(k) is not None}
        return snap or None

    def _plc_summary(self, run):
        """Среднее по кадрам пробы (время варки — последнее значение) + время с заводки на начало пробы."""
        out = {}
        for k in PLC_KEYS:
            vals = [s[k] for s in run.get("plc", []) if s.get(k) is not None]
            if not vals:
                continue
            # разрежение — до тысячных (на экране так же), остальное до десятых; время варки и подстадия — последнее
            out[k] = (int(vals[-1]) if k in ("cook_time", "substage")
                      else round(sum(vals) / len(vals), 3 if k in ("press_top", "seed_qty", "seed_slurry", "seed_mu") else 1))
        try:                                                    # доза клапанов с прошлой записанной пробы (sv_source копит каждую секунду)
            out.update(self.sv_source.take_valves() if self.sv_source else {})
        except Exception as e:
            log_event("microscope_service", "Доза клапанов не снята", "warn", {"error": str(e)})
        if self._seed_ts is not None:
            out["seed_age_s"] = max(0, int(run.get("t0", time.time()) - self._seed_ts))
        return out or None

    def _on_sv(self, sv, stage):
        # СВ/стадия из ПЛК -> в автомат (заменяет ручной ввод, пока источник жив)
        self._note_stage(stage)
        if self.fsm:
            if sv is not None:
                self.fsm.set_sv(sv)
            if stage is not None:
                self.fsm.set_stage(stage)

    def stop(self):
        with self._lock:
            if not self._started:
                return
            if self.guard:
                self.guard.stop()
            for obj in (self.sv_source, self.fsm, self.plate):
                try:
                    if obj is not None:
                        obj.stop()
                except Exception:
                    pass
            self.sv_source = None
            self._started = False
            log_event("microscope_service", "Микроскоп остановлен", "info")

    def reload(self):
        """Перечитать plate_config.json и перезапустить плату+автомат с новыми настройками
        (чтобы правки SP/SVSP/периодов/адресов применялись без перезапуска приложения)."""
        was = self._started
        manual = self.is_manual()        # до stop(): новый автомат всегда «Автомат», цикл выключен (кроме camera_mode auto)
        self.stop()
        if was:
            self.start()   # start() сам вызывает plate_config.load()
            # «Сохранить» (параметры цикла, таблица подвода, «Применить») не должно гасить автомат: возвращаем как было —
            # Ручной остаётся Ручным, Автомат — с включённым циклом (иначе на странице «Автомат · цикл выкл» и проб нет)
            self.manual_mode(manual)
        return {"status": "reloaded", "host": self.cfg.get("host") if self.cfg else None}

    # ---------- чтение для эндпоинтов ----------

    def telemetry(self):
        return self.plate.telemetry if self.plate else {}

    def ext(self):
        return self.plate.ext if self.plate else {}

    def status(self):
        return self.plate.status if self.plate else {"connected": False, "reconnecting": False}

    def state(self):
        return self.fsm.state if self.fsm else {}

    def config(self):
        return self.cfg or {}

    def sv_status(self):
        if self.sv_source:
            return {"enabled": True, **self.sv_source.status()}
        return {"enabled": False, "connected": False, "values": {}}

    def set_plc_source(self, patch):
        """Вкладка «ПЛК»: сохранить источник данных аппарата (Modbus / OPC UA) и перезапустить ТОЛЬКО его —
        плата и автомат не трогаются, цикл пробы не прерывается. Микроскоп выключен — только сохраняем."""
        old_sv = deepcopy((self.cfg or {}).get("sv_source") or {})
        cfg = plate_config.save({"sv_source": patch})
        svc = cfg.get("sv_source", {}) or {}
        if "stage_map" in patch:
            self._log_stage_map_change(old_sv, svc)
        old = new = None
        with self._lock:                      # под замком только подмена источника; старый гасим вне замка (закрытие сессии ждёт сеть)
            if self.cfg is not None:
                self.cfg["sv_source"] = svc
            if self._started:
                old, self.sv_source = self.sv_source, None
                if svc.get("enabled"):
                    new = SvSource(svc, on_update=self._on_sv, fallback_host=cfg.get("host", ""))
                    new.adopt_valves(old)     # доза клапанов с прошлой пробы не теряется
                    self.sv_source = new
        if old is not None:
            old.stop()                        # остановленный не зовёт on_update — новые значения не перетрёт
        if new is not None:
            with self._lock:
                if self._started and self.sv_source is new:   # пока гасили старый, микроскоп могли выключить
                    new.start()
        log_event("microscope_service", "Источник данных аппарата: настройки применены", "info",
                  {"protocol": svc.get("protocol"), "enabled": bool(svc.get("enabled")), "running": self._started})

    def plc_running(self):
        """Работает ли микроскоп (источник ПЛК живёт внутри него)."""
        return bool(self._started)

    CYCLE_LABELS = {"ignore_stage": "варить без стадии", "stage_from": "стадия от", "stage_to": "стадия до", "stage_extra": "плюс стадии", "sv_from": "СВ от", "sv_to": "СВ до", "trigger_mode": "триггер",
                    "pause_sec": "пауза, с", "dwell_sec": "выдержка, с", "arrive_sensor": "датчик прихода", "arrive_tol_um": "допуск подвода, мкм", "retract_pos": "отвод, мкм",
                    "pre_wash_sec": "промывка, с", "shot_interval_sec": "скрин каждые, с", "photo_format": "формат кадра"}
    MODE_LABELS = {"auto": "Автомат включён", "off": "Автомат выключен — проб нет", "manual": "Ручной режим", "fault": "Авария автомата"}

    def _log_mode(self, state, stage, first):
        """Колбэк автомата: режим сменился → в журнал режима (db.mode_log, тренд «Автомат / Ручной»). first — первый такт нового автомата:
        запуск приложения (в первый раз за процесс) или перезапуск автомата после применения настроек."""
        import db
        booted = getattr(self, "_mode_booted", False)
        self._mode_booted = True
        text = ("Запуск приложения: " if first and not booted else "Автомат перезапущен: " if first else "") + self.MODE_LABELS.get(state, state)
        db.mode_add(time.time(), "start" if first and not booted else "mode", state, stage, text)

    def _log_cycle_patch(self, patch):
        """Правки цикла пробы и режима камеры → в журнал режима: кто и когда тронул «стадии от…до», «СВ от…до» и т.п. (видно на тренде)."""
        import db
        old = ((self.cfg or {}).get("probe_cycle") or {})
        new = patch.get("probe_cycle") or {}
        sm = (self.cfg or {}).get("sv_source")
        stage = lambda x: stage_map.label(sm, x, substages.STAGE_NAMES)      # «3 СГУЩЕНИЕ»: название из карты стадий, иначе наше
        def show(x, k=None):
            if k in ("stage_from", "stage_to") and x is not None:
                return stage(x)
            if k == "stage_extra":
                return ", ".join(stage(n) for n in x) if x else "нет"
            return "—" if x is None else "вкл" if x is True else "выкл" if x is False else x
        # «плюс» по умолчанию — 20 УНВ (ключа в старых настройках нет)
        was = lambda k: old.get(k, list(microscope_fsm.CYCLE_EXTRA_STAGES) if k == "stage_extra" else None)
        ch = ["%s %s → %s" % (self.CYCLE_LABELS.get(k, k), show(was(k), k), show(v, k))
              for k, v in new.items() if not isinstance(v, dict) and was(k) != v]
        if patch.get("camera_mode") is not None and patch["camera_mode"] != (self.cfg or {}).get("camera_mode"):
            ch.append("режим камеры %s → %s" % ((self.cfg or {}).get("camera_mode") or "—", patch["camera_mode"]))
        if ch:
            fsm = self.fsm
            db.mode_add(time.time(), "setting", None, fsm.stage if fsm is not None and fsm._stage_seen else None, "Настройки цикла: " + ", ".join(ch))

    def _log_stage_map_change(self, old_sv, new_sv):
        """Правка карты стадий (вкладка «ПЛК») → в журнал режима: названия и состав стадий поменялись, на тренде видно когда."""
        try:
            import db
            what = stage_map.describe_change(old_sv, new_sv)
            if what:
                fsm = self.fsm
                db.mode_add(time.time(), "setting", None, fsm.stage if fsm is not None and fsm._stage_seen else None, "Карта стадий изменена: " + what)
        except Exception as e:
            log_event("microscope_service", "Не удалось записать правку карты стадий в журнал режима", "warn", {"error": str(e)})

    def _log_cycle_patch_safe(self, patch):
        try:
            self._log_cycle_patch(patch)
        except Exception as e:
            log_event("microscope_service", "Не удалось записать правку цикла в журнал режима", "warn", {"error": str(e)})

    def apply_settings(self, patch):
        """Сохранить правки (IP камеры/платы и т.п.) в plate_config.json и перезапуститься."""
        self._log_cycle_patch_safe(patch)
        plate_config.save(patch)
        return self.reload()

    def cv_config(self):
        """Текущий блок CV из конфига (вкладка «CV»)."""
        return (self.cfg or {}).get("cv", {}) if self.cfg else {}

    def set_cv(self, patch):
        """Живое обновление настроек CV (тумблер/пороги/масштаб) — БЕЗ reload платы,
        чтобы не прерывать цикл. Пороги читаются на каждый анализ, так что применяются сразу."""
        plate_config.save({"cv": patch})
        if self.cfg is not None:
            cur = self.cfg.setdefault("cv", {})
            for k, v in patch.items():
                if isinstance(v, dict) and isinstance(cur.get(k), dict):
                    cur[k].update(v)
                else:
                    cur[k] = v
        self._sync_cv_fsm()     # вкл/кадров/пауза — сразу в автомат (выдержка «по CV»)
        log_event("microscope_service", "Настройки CV обновлены", "info", {"patch": patch})
        return self.cv_config()

    def _live_patch(self, key, patch):
        """Живое обновление вложенного блока конфига (без reload платы)."""
        plate_config.save({key: patch})
        if self.cfg is not None:
            cur = self.cfg.setdefault(key, {})
            for k, v in patch.items():
                if isinstance(v, dict) and isinstance(cur.get(k), dict):
                    cur[k].update(v)
                else:
                    cur[k] = v
        return (self.cfg or {}).get(key, {})

    def fracture_config(self):
        """Блок настроек разломов (вкладка «Разломы», Часть B)."""
        return (self.cfg or {}).get("fracture", {}) if self.cfg else {}

    def set_fracture(self, patch):
        """Живое обновление порогов разломов — применяется к следующей пробе."""
        res = self._live_patch("fracture", patch)
        log_event("microscope_service", "Настройки разломов обновлены", "info", {"patch": patch})
        return res

    def approach_config(self):
        """Блок советов по подводу от разломов (шаг, порог зон, предельный зазор)."""
        return (self.cfg or {}).get("approach_correction", {}) if self.cfg else {}

    def approach_advice(self, serial):
        """Советы по подводу: пробы за 30 суток по строкам СВ-таблицы → «дальше» (был разлом) или «ближе» (подряд чистые). Только расчёт, ничего не двигает."""
        import approach_advice
        import cv_store
        cfg = self.cfg or plate_config.load()          # микроскоп выключен (cfg не загружен) — таблица всё равно читается из конфига
        ap = cfg.get("approach_correction") or {}
        res = approach_advice.compute(cv_store.approach_rows(serial), cfg.get("SP") or [], cfg.get("SVSP") or [],
                                      step_um=ap.get("step_um", 50), min_zones=ap.get("min_zones", 1), max_gap_um=ap.get("max_gap_um", 1500),
                                      min_gap_um=ap.get("min_gap_um", 500), clean_n=ap.get("clean_n", 5), weak_pct=ap.get("weak_pct", 15))
        res["mode"] = "advise"
        applied = ap.get("applied") or {}
        SP = cfg.get("SP") or []
        for r in res["rows"]:                          # совет уже применён и стоит в таблице → галочка отмечена (снять = вернуть прежний SP)
            if r.get("status") in ("advice", "closer"):
                continue                               # на новом зазоре набрался новый совет (ещё дальше/ближе) — он важнее старой отметки
            a = applied.get(str(r["row"]))
            if a and a.get("active") and r["row"] < len(SP) and abs(float(SP[r["row"]]) - float(a.get("to", -1))) <= 0.5:
                r["applied"] = {"from": a.get("from"), "to": a.get("to"), "ts": a.get("ts")}
        return res

    def approach_apply(self, row, sp_from, sp_to, on=True):
        """Галочка у совета: on — записать sp_to в SP строки СВ-таблицы (sp_from — SP, от которого считался совет), off — вернуть прежний SP.
        Без reload автомата: правим конфиг и живой список SP автомата — следующий подвод пойдёт уже по новому зазору."""
        cfg = self.cfg or plate_config.load()
        SP = [float(x) for x in (cfg.get("SP") or [])]
        SVSP = cfg.get("SVSP") or []
        try:
            row = int(row)
        except (TypeError, ValueError):
            return {"status": "error", "error": "нет номера строки"}
        if not (1 <= row < len(SP) and row < len(SVSP) and SVSP[row] > 0):
            return {"status": "error", "error": "такой строки нет в таблице подвода"}
        ap = cfg.get("approach_correction") or {}
        cap = float(ap.get("max_gap_um", 1500))
        rec = dict((ap.get("applied") or {}).get(str(row)) or {})
        if on:
            try:
                sp_from, sp_to = float(sp_from), float(sp_to)
            except (TypeError, ValueError):
                return {"status": "error", "error": "нет значений зазора"}
            if abs(SP[row] - sp_from) > 0.5:
                return {"status": "error", "error": "таблица изменилась: зазор строки сейчас %d, совет считался от %d — обнови список" % (SP[row], sp_from)}
            if abs(sp_to - SP[row]) <= 0.5:
                return {"status": "error", "error": "зазор и так %d — менять нечего" % SP[row]}
            if sp_to > SP[row] and sp_to > cap:
                return {"status": "error", "error": "выше предельного зазора %d мкм" % cap}
            low = float(ap.get("min_gap_um", 500))
            if sp_to < SP[row] and sp_to < low:
                return {"status": "error", "error": "ниже минимального зазора %d мкм" % low}
            new = int(round(sp_to))
            rec = {"from": int(SP[row]), "to": new, "sv": SVSP[row], "ts": time.time(), "active": True}
        else:
            if not rec.get("active") or abs(SP[row] - float(rec.get("to", -1))) > 0.5:
                return {"status": "error", "error": "зазор строки менялся после совета — вернуть нечего, правь таблицу руками"}
            new = int(rec["from"])
            rec["active"] = False
        SP[row] = new
        out = [int(round(x)) for x in SP]
        plate_config.save({"SP": out, "approach_correction": {"applied": {str(row): rec}}})
        if self.cfg is not None:
            self.cfg["SP"] = out
            self.cfg.setdefault("approach_correction", {}).setdefault("applied", {})[str(row)] = rec
        if self.fsm is not None and row < len(self.fsm.SP):
            self.fsm.SP[row] = new                     # живая правка: автомат читает SP[i] на каждом подводе
        log_event("microscope_service", "Совет по подводу %s: строка %d (СВ от %s), зазор %s → %s мкм" % (
            "применён" if on else "снят", row, SVSP[row], int(rec["from"]) if on else int(rec["to"]), new), "info",
            {"row": row, "from": rec.get("from"), "to": rec.get("to"), "on": bool(on)})
        return {"status": "ok", "row": row, "sp": new, "on": bool(on)}

    def set_approach(self, patch):
        """Живое обновление настроек советов по подводу (шаг мкм / порог зон / предельный зазор)."""
        res = self._live_patch("approach_correction", patch)
        log_event("microscope_service", "Настройки автоподвода обновлены", "info", {"patch": patch})
        return res

    def set_photo_enabled(self, on):
        """Тумблер «Сырые фото» (вкладка «Цикл»): вкл — кадры пробы дополнительно пишутся в датасет
        (для дообучения модели). CV от него не зависит: кадр в модель идёт из памяти. Без reload платы."""
        on = bool(on)
        plate_config.save({"probe_cycle": {"photo_enabled": on}})
        if self.cfg is not None:
            self.cfg.setdefault("probe_cycle", {})["photo_enabled"] = on
        log_event("microscope_service", "Сырые фото пробы: " + ("вкл" if on else "выкл"),
                  "info", {"photo_enabled": on})
        return {"photo_enabled": on}

    def set_arrive_sensor(self, mode):
        """Датчик прихода мотора для цикла (enc/calc/ai) — сразу, без перезапуска платы, и в конфиг."""
        mode = str(mode) if str(mode) in ("enc", "calc", "ai") else "enc"
        res = self.fsm.set_arrive_sensor(mode) if self.fsm else {"arrive_sensor": mode}
        self._log_cycle_patch_safe({"probe_cycle": {"arrive_sensor": mode}})
        plate_config.save({"probe_cycle": {"arrive_sensor": mode}})
        if self.cfg is not None:
            self.cfg.setdefault("probe_cycle", {})["arrive_sensor"] = mode
        log_event("microscope_service", "Датчик прихода цикла: " + mode, "info", {"arrive_sensor": mode})
        return res

    def set_trigger_mode(self, mode):
        """Сменить триггер пробы (time/sv/cv) сразу, без перезапуска платы, и запомнить в конфиг."""
        mode = str(mode) if str(mode) in ("time", "sv", "cv") else "time"
        res = self.fsm.set_trigger_mode(mode) if self.fsm else {"trigger_mode": mode}
        self._log_cycle_patch_safe({"probe_cycle": {"trigger_mode": mode}})
        plate_config.save({"probe_cycle": {"trigger_mode": mode}})
        if self.cfg is not None:
            self.cfg.setdefault("probe_cycle", {})["trigger_mode"] = mode
        log_event("microscope_service", "Триггер пробы: " + mode, "info", {"trigger_mode": mode})
        return res

    def set_ignore_stage(self, on):
        """«Варить без стадии» — авто-цикл без проверки стадии 3..9. Сразу, без reload."""
        on = bool(on)
        res = self.fsm.set_ignore_stage(on) if self.fsm else {"ignore_stage": on}
        self._log_cycle_patch_safe({"probe_cycle": {"ignore_stage": on}})
        plate_config.save({"probe_cycle": {"ignore_stage": on}})
        if self.cfg is not None:
            self.cfg.setdefault("probe_cycle", {})["ignore_stage"] = on
        log_event("microscope_service", "Варить без стадии: " + ("вкл" if on else "выкл"),
                  "info", {"ignore_stage": on})
        return res

    # ---------- автофокус М2 (поиск фокуса по резкости) ----------

    def autofocus(self, start, end, coarse, fine):
        """Запустить двухпроходный автофокус М2 в фоне. Только в РУЧНОМ режиме (автомат не
        должен перетирать фокус). Грубый свип шагом coarse -> пик -> точный шагом fine вокруг."""
        if not self.fsm or not self.plate:
            return {"status": "error", "error": "микроскоп не запущен"}
        if not self.fsm.manual:
            return {"status": "error", "error": "включите Ручной режим"}
        if self._af_running:
            return {"status": "error", "error": "автофокус уже идёт"}
        serial = (self.cfg or {}).get("camera_serial", "")
        try:
            from camera_core import manager as cam_manager
            cam = cam_manager.get(serial) if serial else None
        except Exception:
            cam = None
        if not cam or not getattr(cam, "running", False):
            return {"status": "error", "error": "камера не стримит (подключите видео)"}
        start = max(0, int(start)); end = max(start, int(end))
        coarse = max(10, int(coarse)); fine = max(1, int(fine))
        self._af_running = True
        self._af_status = {"running": True, "phase": "coarse", "table": [], "best": None, "message": "старт"}
        self._af_thread = threading.Thread(target=self._autofocus_run, name="autofocus",
                                           args=(cam, start, end, coarse, fine), daemon=True)
        self._af_thread.start()
        log_event("microscope_service", "Автофокус запущен", "info",
                  {"start": start, "end": end, "coarse": coarse, "fine": fine})
        return {"status": "started"}

    def autofocus_stop(self):
        self._af_running = False
        return {"status": "stopping"}

    def autofocus_status(self):
        return dict(self._af_status)

    def _goto_m2_settle(self, pos, tol=50, stuck_s=5.0, max_s=25.0):
        """Довести М2 до pos повтором goto (плата за импульс делает лишь шаг). Возврат:
        'arrived' — доехал (|pos2-pos|<=tol); 'stuck' — 5 с без движения (упор/приехал);
        'timeout'/'abort'. Упор безопасен (спец. проход), детектим по отсутствию движения."""
        p = self.plate
        last = None
        no_move_since = time.time()
        t0 = time.time()
        while self._af_running and (time.time() - t0) < max_s:
            p.motor_goto(2, pos)                        # импульс к цели (redrive)
            time.sleep(0.35)
            cur = (p.telemetry or {}).get("pos2")
            if cur is None:
                continue
            if abs(cur - pos) <= tol:
                return "arrived"
            if last is not None and abs(cur - last) < 5:   # позиция не меняется
                if (time.time() - no_move_since) >= stuck_s:
                    return "stuck"
            else:
                no_move_since = time.time()               # было движение — сбрасываем таймер упора
            last = cur
        return "abort" if not self._af_running else "timeout"

    def _measure(self, cam):
        """Замер резкости ПОСЛЕ перемещения. Камера медленная (~1 fps), поэтому сначала ждём
        СВЕЖИЙ кадр в новой позиции (по счётчику image_number), иначе замерим старый кадр (до
        движения). Затем небольшой запас и усредняем пару замеров."""
        def frame_n():
            try:
                return cam.metrics.get("image_number")
            except Exception:
                return None
        start_n = frame_n()
        t0 = time.time()
        # ждём новый кадр (до 3 с — с запасом на 1 fps); если счётчика нет — просто пауза 1.2 с
        while self._af_running and (time.time() - t0) < 3.0:
            n = frame_n()
            if start_n is None:
                if (time.time() - t0) >= 1.2:
                    break
            elif n is not None and n != start_n:
                break
            time.sleep(0.1)
        time.sleep(0.4)   # дать свежему кадру осесть
        vals = []
        for _ in range(2):
            s = cam.sharpness()
            if s is not None:
                vals.append(s)
            time.sleep(0.15)
        return round(sum(vals) / len(vals), 1) if vals else None

    def _autofocus_run(self, cam, start, end, coarse, fine):
        try:
            table = []
            # 1) грубый свип
            pos = start
            while self._af_running and pos <= end:
                st = self._goto_m2_settle(pos)
                sh = self._measure(cam)
                if sh is not None:
                    table.append({"pos": pos, "sharp": sh})
                self._af_status = {"running": True, "phase": "coarse", "table": list(table),
                                   "best": None, "message": "грубо: %d мкм" % pos}
                if st == "stuck":
                    break                                 # упор — дальше некуда
                pos += coarse
            if not self._af_running:
                self._finish_af(table, None, "остановлено")
                return
            if not table:
                self._finish_af(table, None, "нет данных (камера не даёт кадры)")
                return
            # 2) пик грубого прохода -> точный свип вокруг ±coarse
            best = max(table, key=lambda r: r["sharp"])["pos"]
            lo = max(start, best - coarse)
            hi = min(end, best + coarse)
            pos = lo
            while self._af_running and pos <= hi:
                if not any(r["pos"] == pos for r in table):
                    st = self._goto_m2_settle(pos)
                    sh = self._measure(cam)
                    if sh is not None:
                        table.append({"pos": pos, "sharp": sh})
                    self._af_status = {"running": True, "phase": "fine", "table": sorted(table, key=lambda r: r["pos"]),
                                       "best": None, "message": "точно: %d мкм" % pos}
                    if st == "stuck" and pos > best:
                        break
                pos += fine
            # 3) лучшая точка -> переезжаем туда
            best_row = max(table, key=lambda r: r["sharp"])
            if self._af_running:
                self._goto_m2_settle(best_row["pos"])
            self._finish_af(table, best_row, "готово")
        except Exception as e:
            log_event("microscope_service", "Ошибка автофокуса", "error", {"error": str(e)})
            self._finish_af([], None, "ошибка: %s" % e)

    def _finish_af(self, table, best_row, message):
        self._af_running = False
        self._af_status = {
            "running": False, "phase": "done",
            "table": sorted(table, key=lambda r: r["pos"]),
            "best": best_row, "message": message,
        }
        log_event("microscope_service", "Автофокус завершён", "info",
                  {"best": best_row, "points": len(table), "message": message})

    def set_ignore_focus(self, on):
        """Галочка «Не использовать фокус» (вкладка СВ/МКМ) — сразу, persist в конфиг."""
        on = bool(on)
        res = self.fsm.set_ignore_focus(on) if self.fsm else {"ignore_focus": on}
        plate_config.save({"probe_cycle": {"ignore_focus": on}})
        if self.cfg is not None:
            self.cfg.setdefault("probe_cycle", {})["ignore_focus"] = on
        log_event("microscope_service", "Фокус по таблице: " + ("выкл" if on else "вкл"),
                  "info", {"ignore_focus": on})
        return res

    def set_sensor_filter(self, enabled=None, avg_sec=None):
        """Фильтр датчика перемещения (1271): вкл/выкл + окно усреднения (сек). Сразу, без reload.
        Отфильтрованное значение идёт и в показ, и в логику доезда/watchdog. Persist в конфиг."""
        patch = {}
        if enabled is not None:
            patch["enabled"] = bool(enabled)
        if avg_sec is not None:
            patch["avg_sec"] = max(0.1, float(avg_sec))
        if self.plate:
            self.plate.set_sensor_filter(patch.get("enabled"), patch.get("avg_sec"))
        if patch:
            plate_config.save({"sensor_filter": patch})
            if self.cfg is not None:
                self.cfg.setdefault("sensor_filter", {}).update(patch)
        log_event("microscope_service", "Фильтр датчика 1271", "info", patch)
        return {"status": "ok", **patch}

    def clear_fault(self):
        """Сброс аварии оператором: снять запрет, погасить флаг."""
        if self.fsm:
            return self.fsm.clear_fault()
        return {"status": "no_fsm"}

    def set_fault_guard(self, m1_timeouts):
        """Порог Аварии «М1 не доехал N раз подряд» (0 — выкл.): сразу в автомат + persist в конфиг."""
        patch = {"m1_timeouts": max(0, min(20, int(m1_timeouts)))}
        res = self.fsm.set_fault_guard(**patch) if self.fsm else patch
        plate_config.save({"fault_guard": patch})
        if self.cfg is not None:
            self.cfg.setdefault("fault_guard", {}).update(patch)
        log_event("microscope_service", "Порог аварии по таймаутам М1", "info", patch)
        return {"status": "ok", **res}

    def _persist_varka(self, count):
        """Колбэк FSM: сохранить счётчик варок в конфиг (переживает перезапуск)."""
        plate_config.save({"autocal": {"count": int(count)}})
        if self.cfg is not None:
            self.cfg.setdefault("autocal", {})["count"] = int(count)

    def _log_autocal(self, info):
        """Колбэк FSM: калибровка нуля закончилась. Строка в autocal.log (каталог данных) — по журналу видно, на сколько
        уползает ноль между калибровками (датчик − энкодер ДО) и сошлось ли ПОСЛЕ; краткий итог — в конфиг для UI."""
        from paths import DATA_DIR

        def pos(d):
            return "-" if not d else "calc=%s enc=%s sensor=%s diff=%s" % (
                d["calc"], d["enc"], d["sensor"], d["sensor"] - d["enc"])
        try:
            line = "%s\t%s\t%s\tsearches=%s\tbefore: %s\tafter: %s\t%s\n" % (
                info.get("ts"), info.get("trigger"), info.get("result"), info.get("searches"),
                pos(info.get("before")), pos(info.get("after")), info.get("reason") or "")
            path = DATA_DIR / "autocal.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
            trace = info.get("trace") or []
            if trace:                                    # трасса хода (раз в секунду) — разбор «куда поехал мотор»
                with open(path.with_name("autocal_trace.log"), "a", encoding="utf-8") as f:
                    f.write("# %s\t%s\t%s\tretract_pos=%s\n" % (info.get("ts"), info.get("trigger"),
                                                                 info.get("result"), info.get("retract_pos")))
                    f.write("\n".join(trace) + "\n")
        except Exception as e:
            log_event("microscope_service", "Не удалось записать журнал автокалибровки", "warn", {"error": str(e)})
        last = info.get("last")
        if last:
            plate_config.save({"autocal": {"last": last}})
            if self.cfg is not None:
                self.cfg.setdefault("autocal", {})["last"] = last

    def _on_probe_positions(self, info):
        """Колбэк FSM: три датчика на доезде отвода/подвода -> мониторинг заводских ПК (sysmon). Только чтение."""
        import sysmon
        if info.get("step") == "подвод":                  # положение подвода уйдёт в ближайшую пробу (галерея, советы по разломам)
            self._last_approach = dict(info)
        sysmon.record_positions(info)

    def _take_approach(self, max_age_s=900):
        """Последний приход подвода для пробы: берём один раз и только свежий (иначе проба без подвода — ручной снимок и т.п.)."""
        info, self._last_approach = self._last_approach, None
        if not info or time.time() - float(info.get("t") or 0) > max_age_s:
            return None
        return {k: info.get(k) for k in ("row", "sp_row", "target", "ai", "enc", "calc", "sv", "timeout")}

    def set_autocal(self, enabled=None, every_n=None, sensor_lo=None, sensor_hi=None, timeout_sec=None):
        """Автокалибровка нуля М1: вкл/выкл + через сколько варок + пороги датчика + таймаут.
        Сразу, без reload; persist в конфиг."""
        patch = {}
        if enabled is not None:
            patch["enabled"] = bool(enabled)
        if every_n is not None:
            patch["every_n"] = max(1, int(every_n))
        if sensor_lo is not None:
            patch["sensor_lo"] = int(sensor_lo)
        if sensor_hi is not None:
            patch["sensor_hi"] = int(sensor_hi)
        if timeout_sec is not None:
            patch["timeout_sec"] = max(1, int(timeout_sec))
        res = self.fsm.set_autocal(**patch) if self.fsm else patch
        if patch:
            plate_config.save({"autocal": patch})
            if self.cfg is not None:
                self.cfg.setdefault("autocal", {}).update(patch)
        log_event("microscope_service", "Автокалибровка нуля", "info", patch)
        return {"status": "ok", **(res or patch)}

    def start_autocal(self):
        """Ручной запуск автокалибровки (кнопка)."""
        if self.fsm:
            return self.fsm.start_autocal()
        return {"status": "no_fsm"}

    def clear_autocal_fail(self):
        """Сбросить красную плашку автокалибровки (кнопка)."""
        if self.fsm:
            return self.fsm.clear_autocal_fail()
        return {"status": "no_fsm"}

    def reset_varka_count(self):
        """Сбросить счётчик варок в 0 (кнопка)."""
        if self.fsm:
            self.fsm.set_autocal(count=0)
        self._persist_varka(0)
        return {"status": "ok", "count": 0}

    def set_sensor_display_scale(self, value):
        """Масштаб датчика 1271: и показ на странице, И логика доезда (FSM), чтобы датчик был
        в масштабе задания — иначе дельта «задание−датчик» огромная и подгон не сходится."""
        v = float(value)
        plate_config.save({"sensor_display_scale": v})
        if self.cfg is not None:
            self.cfg["sensor_display_scale"] = v
        if self.fsm:
            self.fsm.set_sensor_scale(v)   # тот же коэффициент в логику доезда
        log_event("microscope_service", "Масштаб датчика 1271 = %s (показ+доезд)" % v, "info",
                  {"sensor_display_scale": v})
        return {"status": "ok", "sensor_display_scale": v}

    def set_m1_stop_sensor(self, value):
        """Записать порог аппаратной блокировки «Стоп М1 при положении аналог. датчика» в
        регистр прошивки (1234, m1_stop_sensor, мкм). Прошивка сама стопит М1 у предела."""
        if not self.plate:
            return {"error": "not_started"}
        reg = int(((self.cfg or {}).get("ext_map", {}).get("m1_stop_sensor", {})).get("reg", 1234))
        val = int(round(float(value)))
        self.plate.write_reg(reg, val)
        log_event("microscope_service", "Стоп М1 по датчику (рег. %d) = %d мкм" % (reg, val),
                  "info", {"reg": reg, "value": val})
        return {"status": "ok", "reg": reg, "value": val}

    def set_lock_bit(self, bit, disabled):
        """Блокировки прошивки (рег. 1535): бит=1 → блокировка ОТКЛЮЧЕНА. Меняем один бит по
        последнему прочитанному значению; не прочитали (нет связи) — не пишем вслепую."""
        if not self.plate:
            return {"error": "not_started"}
        bit = int(bit)
        if not 0 <= bit <= 15:
            return {"error": "bad_bit"}
        spec = (self.cfg or {}).get("ext_map", {}).get("locks") or {}
        reg = int(spec.get("reg", 1535))
        cur = (self.plate.ext or {}).get("locks")
        if cur is None:
            return {"error": "no_value", "hint": "регистр блокировок ещё не прочитан"}
        cur = int(cur) & 0xFFFF
        new = (cur | (1 << bit)) if disabled else (cur & ~(1 << bit) & 0xFFFF)
        if new == cur:
            return {"status": "unchanged", "reg": reg, "value": cur}
        self.plate.write_reg(reg, new)
        log_event("microscope_service",
                  "Блокировка бит %d (рег. %d): %s, маска %s → %s" % (
                      bit, reg, "ОТКЛЮЧЕНА" if disabled else "включена", format(cur, "016b"), format(new, "016b")),
                  "warn", {"reg": reg, "bit": bit, "disabled": bool(disabled), "old": cur, "new": new})
        return {"status": "ok", "reg": reg, "value": new}

    def set_cycle_autostart(self, on):
        """Запомнить галочку «Автостарт цикла» в конфиг БЕЗ перезапуска платы.
        Включение гасит «Автостарт мультипросмотра»: при запуске открывается что-то одно."""
        on = bool(on)
        patch = {"cycle_autostart": on}
        if on:
            patch["multi_autostart"] = False
        plate_config.save(patch)
        if self.cfg is not None:
            self.cfg["cycle_autostart"] = on
            if on:
                self.cfg["multi_autostart"] = False
        log_event("microscope_service", "Автостарт цикла после перезапуска: " + ("вкл" if on else "выкл"),
                  "info", {"cycle_autostart": on})
        return {"status": "ok", "cycle_autostart": on}

    def set_camera_serial(self, serial):
        """Запомнить серийник камеры микроскопа в конфиг БЕЗ перезапуска платы/автомата.
        Нужен для скринов/видео пробы (_auto_photo читает cfg['camera_serial']). Камера
        находится автоматически в UI, но серверу её серийник надо знать явно. reload не
        делаем — просто пишем в JSON и обновляем кэш cfg на лету, чтобы не рвать цикл."""
        serial = (serial or "").strip()
        if not serial:
            return {"status": "empty"}
        if self.cfg is not None and self.cfg.get("camera_serial") == serial:
            return {"status": "unchanged", "camera_serial": serial}
        plate_config.save({"camera_serial": serial})
        if self.cfg is not None:
            self.cfg["camera_serial"] = serial   # чтобы _auto_photo увидел сразу, без reload
        log_event("microscope_service", "Серийник камеры сохранён в конфиг", "info",
                  {"camera_serial": serial})
        return {"status": "ok", "camera_serial": serial}

    # ---------- команды от эндпоинтов ----------

    def command(self, cmd):
        if self.fsm:
            self.fsm.send_command(cmd)

    def set_led(self, bright=None, on=None):
        if self.fsm:
            self.fsm.set_led(bright, on)

    def set_sv(self, value):
        if self.fsm:
            self.fsm.set_sv(value)

    def set_stage(self, stage):
        if self.fsm:
            self.fsm.set_stage(stage)
        self._note_stage(stage)      # ручная стадия (отладка/тест) тоже двигает отсчёт заводки

    def set_cyclic(self, on):
        if self.fsm:
            self.fsm.set_cyclic(on)

    def take_sample(self):
        """Кнопка «Взять пробу»: запустить цикл пробы (шаги 20→24)."""
        if self.fsm:
            return self.fsm.start_sample()
        return {"status": "no_fsm"}

    def cycle_reset(self):
        """Кнопка «Сброс»: прервать цикл, в Ожидание."""
        if self.fsm:
            return self.fsm.reset_cycle()
        return {"status": "no_fsm"}

    def confirm_auto(self):
        """Подтверждение перехода в Автомат при старте варки (из диалога UI)."""
        if self.fsm:
            return self.fsm.confirm_auto()
        return {"status": "no_fsm"}

    def decline_auto(self):
        """Отклонение перехода — остаёмся в ручном."""
        if self.fsm:
            return self.fsm.decline_auto()
        return {"status": "no_fsm"}

    def cycle_skip(self):
        """Кнопка «Вперёд»: перепрыгнуть на следующий шаг цикла."""
        if self.fsm:
            return self.fsm.skip_step()
        return {"status": "no_fsm"}

    def stop_movement(self, on):
        if self.fsm:
            self.fsm.set_movement_inhibit(on)

    # ---------- РУЧНОЙ ПУЛЬТ платы (прямое управление, как родной конфигуратор) ----------

    def manual_mode(self, on):
        """Верхний тумблер «Автомат/Ручной». Ручной — автомат не трогает плату (рулит пульт).
        Автомат (on=False) — сразу включаем авто-цикл (sw0), чтобы верхний тумблер был
        единственным выключателем автоматики (раньше sw0 включался отдельно на вкладке камеры)."""
        on = bool(on)
        if self.fsm:
            self.fsm.set_manual(on)
            if on:
                # При входе в РУЧНОЙ физически гасим все DQ (клапаны) на плате. FSM в ручном
                # плату не трогает (ранний return в tick), поэтому cw0/cw1 закрываются только
                # ВНУТРИ объекта, а слово выходов 1250 висело бы в последнем состоянии — из-за
                # этого промывка трубки оставалась открытой. Обнуляем слово клапанов явно:
                # буфер OUT[valves] станет 0, поток опроса платы запишет 0 следующим тактом.
                if self.plate:
                    idx = int((self.cfg or {}).get("out", {}).get("valves", 0))
                    self.plate.set_out(idx, 0)
            else:
                self.fsm.set_cyclic(True)   # «Автомат» = авто-цикл включён
        return {"manual": bool(self.fsm.manual) if self.fsm else False}

    def is_manual(self):
        return bool(self.fsm.manual) if self.fsm else False

    def motor_op(self, m, op, value=None):
        """Ручная команда мотору m (1/2). Работает ТОЛЬКО в ручном режиме (иначе автомат
        затрёт следующим тактом). op: goto/steps/shift/stop/find_zero/set_zero/
        home_start/home_end/dir_fwd/dir_back/enable/disable."""
        if not self.plate or not self.fsm:
            return {"error": "not_started"}
        if not self.fsm.manual:
            return {"error": "not_manual"}
        p, m = self.plate, int(m)
        ops = {
            "stop": lambda: p.motor_stop(m),
            "find_zero": lambda: p.motor_find_zero(m),
            "set_zero": lambda: p.motor_set_zero(m),
            "home_start": lambda: p.motor_home(m, "start"),
            "home_end": lambda: p.motor_home(m, "end"),
            "dir_fwd": lambda: p.motor_direction(m, True),
            "dir_back": lambda: p.motor_direction(m, False),
            "enable": lambda: p.motor_enable(m, True),
            "disable": lambda: p.motor_enable(m, False),
            "goto": lambda: p.motor_goto(m, float(value)),
            "steps": lambda: p.motor_steps(m, int(float(value))),
            "shift": lambda: p.motor_shift(m, float(value)),
        }
        fn = ops.get(op)
        if fn is None:
            return {"error": "bad_op"}
        if op in ("goto", "steps", "shift") and value is None:
            return {"error": "no_value"}
        m1_recorder.record(p, "manual", motor=m, op=op, value=value)
        # перед любым движением разрешаем мотор (best-effort: если оператор забыл «разрешён»)
        if op in ("goto", "steps", "shift", "home_start", "home_end", "find_zero"):
            p.motor_enable(m, True)
        fn()
        if op == "stop":
            # стоп не снимает в прошивке флаг «Поиска 0»: иначе следующий законченный ход обнулит координаты там,
            # где кончился. Через 0,5 с автомат пошлёт «шаги 0» (мотор не едет)
            self.fsm.request_unflag(m)
        return {"status": "ok", "m": m, "op": op, "value": value}

    def led_native(self, bright=None, freq=None, on=None):
        """LED-фара: яркость (%)/частота (Гц)/вкл. Работает и в авто (через FSM), и в ручном
        (немедленной нативной записью). Частоту FSM не трогает — пишем всегда.
        Значения persist в plate_config (без reload), чтобы после перезапуска LED был тем же."""
        if self.fsm:
            self.fsm.set_led(bright, on)
        if self.plate:
            if self.is_manual():
                self.plate.set_led_native(bright, freq, on)
            elif freq is not None:
                self.plate.set_led_native(freq=freq)
        # запомнить в конфиг: яркость (+ led_on по яркости) и частоту
        patch = {}
        if bright is not None:
            patch["led_bright"] = int(bright)
            patch["led_on"] = bool(on) if on is not None else int(bright) > 0
        elif on is not None:
            patch["led_on"] = bool(on)
        if freq is not None:
            patch["led_freq"] = int(freq)
        if patch:
            plate_config.save(patch)
            if self.cfg is not None:
                self.cfg.update(patch)

    def dq_bit(self, bit, on):
        """Дискретный выход DQ (клапан и пр.). Только в ручном режиме (в авто клапаны у автомата)."""
        if not self.plate or not self.is_manual():
            return {"error": "not_manual"}
        self.plate.set_dq_bit(int(bit), bool(on))
        return {"status": "ok", "bit": int(bit), "on": bool(on)}

    # ---------- ручное движение моторов (нативные команды платы) ----------

    def move_motor(self, m, um):
        """Идти мотором m (1/2) в позицию um (мкм): снять стоп, разрешить мотор, задать цель.
        Дальше формирование команды в автомате доведёт мотор до позиции (нативная 0x1006/0x2006)."""
        if not self.fsm or not self.plate:
            return
        self.fsm.set_movement_inhibit(False)       # иначе автомат не пишет моторы
        en = (self.cfg or {}).get("motor_enable", {}).get(str(m))
        if en:
            self.plate.write_reg(en, 1)            # разрешить мотор
        if int(m) == 2:
            self.fsm.set_m2_target(um)
        else:
            self.fsm.set_m1_target(um)

    def enable_motor(self, m, on):
        en = (self.cfg or {}).get("motor_enable", {}).get(str(m))
        if en and self.plate:
            self.plate.write_reg(en, 1 if on else 0)

    def estop(self):
        """Аварийный стоп (в любом режиме): нативная команда СТОП обоим моторам + запрет
        движения автомата + обесточить оба мотора."""
        if self.fsm:
            self.fsm.set_movement_inhibit(True)
        if self.plate:
            for m in (1, 2):
                self.plate.motor_stop(m)          # нативная команда СТОП (0x1007/0x2007)
                self.plate.motor_enable(m, False)  # обесточить мотор


# singleton, с которым работает app.py
micro = MicroscopeService()
