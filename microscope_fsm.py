"""Автомат микроскопа — перенос ST-программы M580 на Python (этап B1).

Это «мозг»: та же логика, что крутил ПЛК, но поверх PlateClient (Python = мастер).
Такт `tick()` = 100 мс (как скан ПЛК). Имена переменных намеренно близки к ST
(`mode`, `t`, `t1`, `t2`, `u`, `m1_sp`, `cmd1`, `cw0/cw1`, `sw0..sw3`) — чтобы легко
сверять с оригиналом.

Цикл пробы (case mode, см. STEP_NAMES):
  0  — ожидание (старт по триггеру «по времени» / «по СВ» / «по CV» или кнопкой «Взять пробу»)
  20 — отвод LED от стекла в retract_pos
  21 — промывка перед пробой (трубка всегда, стекло раз в glass_wash_every проб)
  22 — подвод на зазор по СВ (таблица SVSP/SP, фокус М2 по FOCUS), осадка у стекла
  23 — выдержка: кадры пробы (on_photo) и видео (on_video), разбор CV
  24 — возврат в retract_pos, затем снова 0

Отличие от ST (осознанное): в ST таймер периода `t` в простое не увеличивался, из-за чего
циклический режим (SW.0) фактически не запускался (автор пометил «пока не работает в цикле»).
Здесь период считает отдельный `cycle_t`, поэтому циклический режим реально работает.
`t` остаётся таймером ШАГА внутри цикла.

СВ и стадию подаёт сервис из ПЛК аппарата (SvSource → set_sv/set_stage); без ПЛК берутся
manual_sv/manual_stage из конфига. Без СВ подвод идёт по SP[1].
"""
import math
import threading
import time
from collections import deque
from datetime import datetime

from logger import log_event
from m1_recorder import record

CMD_SET_SP1 = 0x1006   # команда мотору М1 «установить SP»
CMD_SET_SP2 = 0x2006   # команда мотору М2 «установить SP»

# допуск «мотор доехал» (мкм). Реальная плата почти никогда не встаёт РОВНО в цель
# (энкодер даёт 39990 вместо 40000) — точное pos==цель почти не срабатывает, и шаг
# цикла ждал полный таймаут 10 с. Считаем «доехал», если в пределах допуска.
ARRIVE_TOL_UM = 50   # доезд: энкодер в пределах ±50 мкм от цели (для подвода — настройка probe_cycle.arrive_tol_um, это её значение по умолчанию)
ARRIVE_TOL_MIN_UM = 10    # границы настройки допуска подвода: меньше — не поймать дрожание датчика, больше — «доехал» уже не про цель
ARRIVE_TOL_MAX_UM = 300
GLASS_AI = 20        # pos1_ai < GLASS_AI = аналог «у стекла» (страховка на подводе)
AI_HIST_LEN = 3          # сколько замеров аналога подвода усредняем для записи в пробу
AI_HIST_EVERY_TICKS = 5  # замер раз в 0,5 с: 3 замера = ~1 с стоянки у стекла
PAUSE_MAX_SEC = 180     # потолок паузы между пробами, с (настройка probe_cycle.pause_max_sec, 0 — без потолка)
ARRIVE_HOLD_TICKS = 20  # держать в диапазоне ±50 перед переходом (2 с при такте 100 мс)

# автокалибровка нуля М1 по датчику 1271 (зашито). Как это делает прошивка платы (разбор fw, tasks/todo.md п. 2b):
# «Поиск 0» = ход в РАСЧЁТНУЮ 0 (если она уже 0 — дожим ещё 2000 шагов к стеклу), в конце ШТАТНОГО хода прошивка
# сама обнуляет расчётную и энкодер; команды во время хода встают в очередь (повторный «Поиск 0» выполнится
# следом и дожмёт ещё); стоп НЕ снимает флаг поиска — тогда следующий законченный ход обнулит координаты в своей
# конечной точке (снимает его команда «шаги 0»). «Установить 0» и сдвиги по датчику НЕ используем: ноль ставит
# сама прошивка, а лишняя запись в неудачный момент его портит. Процедура: «Поиск 0» -> ждём, пока мотор САМ встанет
# (20–30 с) -> отвод в retract_pos -> там датчик, энкодер и расчётная сходятся (CAL_FAR_TOL_UM)? Да — готово.
# Нет — «Поиск 0» ещё раз (не больше CAL_ATTEMPTS раз), не сошлось — красная плашка. Команды — только когда мотор СТОИТ.
M1_OVERTRAVEL_UM = 9000      # любой из трёх датчиков М1 выше — «Стоп М1» + тревога (config m1_overtravel_um, 0 — выкл.)
OT_TICKS = 2                # выше порога столько тактов подряд (датчик шумит ±10 мкм)
OT_RELEASE_UM = 500         # тревога снимается, когда все датчики ниже порога на столько
OT_STOP_EVERY_TICKS = 5     # пока выше порога — повтор «Стоп М1» (команда стоп в очередь прошивки не встаёт)
OT_STOP_MAX = 40            # не больше стопов за один заход
OT_REALERT_SEC = 300.0      # повтор тревоги, пока датчик всё ещё выше порога
ZL_TOL_UM = 300             # устойчивое расхождение в простое, мкм
# защита от «ухода в ноль»: плата сама уводит голову М1 к стеклу при нормальной цели в 1253 (данные 07.12: 600 мкм -> 0 за 0,3 с,
# цель в регистре не менялась). Расчётная резко упала к стеклу при цели выше ZG_TARGET_UM (или в пробе стоит у стекла ZG_HOLD_TICKS) ->
# «Стоп М1», проба сорвана, тревога high; повтор за ZG_REPEAT_SEC -> авария с одной попыткой отвода. «Поиск 0» не запускаем.
ZG_TARGET_UM = 300          # цель М1 выше этого — «далеко от стекла»
ZG_GLASS_UM = 50            # расчётная не выше — у стекла
ZG_ENC_UM = 200             # и энкодер не выше (на нуле он «пилит» до ~120)
ZG_DROP_UM = 200            # падение расчётной за окно не меньше (ход к стеклу, а не стоянка)
ZG_WINDOW_TICKS = 10        # окно падения (1 с при такте 100 мс)
ZG_HOLD_TICKS = 30          # в пробе (подвод/выдержка) стоит у стекла столько тактов подряд — тоже уход (3 с)
ZG_REARM_UM = 200           # после срабатывания ждём, пока голова отойдёт от стекла выше этого
ZG_REPEAT_SEC = 3600.0      # второй уход за этот срок — Авария
ZG_STOP_EVERY_TICKS = 5     # повтор «Стоп М1» (очередь прошивки может держать старый goto)
ZG_STOP_MAX = 3
ZG_RECOVERY_TIMEOUT_S = 15.0
ZG_RECOVERY_STABLE_S = 1.5
ZG_RECOVERY_FRESH_S = 0.5
CAL_ATTEMPTS = 3          # «Поисков 0» подряд, пока на отводе не сойдётся
CAL_FAR_TOL_UM = 100      # на отводе: |датчик − энкодер| и |датчик − расчётная| не больше, иначе повтор «Поиска 0»
CAL_STILL_TICKS = 15      # «мотор стоит»: расчётная и энкодер не сдвинулись больше 10 мкм за 1,5 с
CAL_MEASURE_TICKS = 20    # замер стоя: медиана за 2 с (датчик шумит ±50–70 мкм)
CAL_MOVE_MIN_TICKS = 10   # после команды движения 1 с не смотрим — телеметрия ещё старая
CAL_MOVE_MIN_S = 15       # таймаут хода не короче, даже если в настройке меньше
CAL_RECHECK_TICKS = 50    # расхождение на отводе: перемерить через 5 с (датчик мог не устояться), потом повтор «Поиска 0»
CAL_CMD_GAP_TICKS = 3     # пауза между командами в один командный регистр: две записи подряд плата может слить в одну
# буксование энкодера у стекла в «Поиске 0»: датчик у нуля, а энкодер мечется туда-сюда (0–100–150) и «мотор не встаёт».
# Поймали → «Стоп М1», снять флаг поиска, отвод на CAL_SLIP_RETRACT_UM, «Поиск 0» ещё раз; повтор не помог → красная плашка.
CAL_SLIP_SENSOR_UM = 300      # датчик 1271 не выше (у стекла)
CAL_SLIP_SWING_UM = 100       # размах энкодера в окне не меньше
CAL_SLIP_WINDOW_TICKS = 20    # окно (2 с при такте 100 мс)
CAL_SLIP_REVERSALS = 2        # смен направления энкодера в окне не меньше (честный ход к нулю идёт в одну сторону)
CAL_SLIP_NOISE_UM = 10        # приращения энкодера меньше этого — шум (шаг регистров 10 мкм), направление не считаем
CAL_SLIP_RETRACT_UM = 3000    # куда отводим после стопа перед повтором «Поиска 0»
CAL_SLIP_RETRIES = 1          # сколько раз повторяем «Поиск 0» после буксования


def slip_detected(buf, sensor, sensor_max=CAL_SLIP_SENSOR_UM, swing_min=CAL_SLIP_SWING_UM,
                  window=CAL_SLIP_WINDOW_TICKS, reversals_min=CAL_SLIP_REVERSALS, noise=CAL_SLIP_NOISE_UM):
    """Буксование энкодера: датчик у стекла (sensor <= sensor_max), а энкодер за окно прошёл размах >= swing_min
    и сменил направление >= reversals_min раз. buf — последние значения энкодера (по такту). Чистая функция."""
    if sensor is None or sensor > sensor_max or len(buf) < window:
        return False
    vals = list(buf)[-window:]
    if max(vals) - min(vals) < swing_min:
        return False
    rev, last = 0, 0
    for a, b in zip(vals, vals[1:]):
        d = b - a
        if abs(d) < noise:
            continue
        s = 1 if d > 0 else -1
        if last and s != last:
            rev += 1
        last = s
    return rev >= reversals_min

# Повтор команды «идти» в цикле: плата за ОДИН goto делает лишь шаг к цели (как ручная
# кнопка «Идти»), поэтому в шагах движения цикла повторяем импульс каждые REDRIVE_TICKS
# тиков (≈0.7 с) до доезда — иначе мотор делает один шаг и стоит («не идёт по заданию»).
REDRIVE_TICKS = 7

# Новый цикл пробы «Взять пробу»: отвод -> промывка -> подвод -> выдержка(скрины+видео) -> возврат.
STEP_NAMES = {0: "ожидание", 20: "отвод", 21: "промывка перед пробой",
              22: "подвод к стеклу", 23: "проба · выдержка", 24: "возврат"}

# Диапазон стадий варки (M.mode), в котором авто-цикл пробы разрешён:
# 3 Сгущение … 9 Готовность. Вне диапазона (1 Остановлен, 2 Набор, 10+ Выгрузка и т.д.)
# новый цикл не стартует. Уже идущий цикл доводится до конца (проб не рвём — безопасность).
CYCLE_STAGE_MIN = 3
CYCLE_STAGE_MAX = 9
# Стадии ВНЕ диапазона, на которых пробы тоже берутся (по умолчанию 20 УНВ — удержание на воде: аппарат поддерживают, чтобы он работал медленнее).
# Правится на вкладке «Цикл» (probe_cycle.stage_extra — список стадий, пусто — только диапазон «от…до»).
CYCLE_EXTRA_STAGES = (20,)


def parse_stage_list(v, default=()):
    """Список стадий 1..21 из списка/строки «20, 21»: мусор пропускаем, повторы убираем. None — default (ключа в настройках нет)."""
    if v is None:
        return tuple(default)
    if isinstance(v, str):
        v = v.replace(";", ",").replace(" ", ",").split(",")
    out = []
    for x in v if isinstance(v, (list, tuple)) else [v]:
        try:
            n = int(float(str(x).strip().replace(",", ".")))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= 21 and n not in out:
            out.append(n)
    return tuple(sorted(out))
# Стадии, на которых безопасно перезапускать приложение для обновления (см. restart_window): 1 Остановлен, 11 Пропарка (после
# калибровки), 12 Надвыгрузка, 13 Собрать аппарат, 14 Термоудар. Список белый: стадия неизвестна или не из списка — не перезапускаем.
RESTART_STAGES = (1, 11, 12, 13, 14)


class MicroscopeFSM:
    def _brewing(self) -> bool:
        """Идёт варка: стадия в зоне авто-цикла (или включено «варить без стадии» и «Автомат»), либо идёт проба."""
        return self.mode != 0 or self._stage_in() or (self._ignore_stage and self.sw0 and not self.manual)

    def mode_state(self) -> str:
        """Режим автомата: fault — авария, manual — ручной, auto — «Автомат» включён (цикл идёт по стадии), off — выключен (проб нет, пока не включат)."""
        return "fault" if self._fault else "manual" if self.manual else "auto" if self.sw0 else "off"

    def _hw_idle(self) -> bool:
        """Варки не было целый час (или с запуска программы не видели) — тогда ежечасная промывка разрешена."""
        return self._last_brew_t is None or time.monotonic() - self._last_brew_t >= self._hw_idle_s

    def _stage_in(self) -> bool:
        """Стадия варки разрешает авто-цикл: в диапазоне «от…до» или в списке «плюс» (вкладка «Цикл»; по умолчанию 20 УНВ)."""
        return self._stage_min <= self.stage <= self._stage_max or self.stage in self._stage_extra

    def restart_window(self):
        """Можно ли сейчас перезапустить приложение (автообновление): (True, "") или (False, причина по-русски).
        Варка прошла, идёт пропарка/после неё, автомат свободен, калибровка нуля не идёт и не ждёт своей очереди."""
        with self._lock:
            if self._zero_lost or not self._position_ready or self._cal_unflag_pending:
                return False, "не подтверждено положение М1"
            if not self._stage_seen:
                return False, "стадия от ПЛК ещё не получена"
            if self._ignore_stage:
                return False, "включено «варить без стадии»"
            if self.stage not in RESTART_STAGES or self._stage_in():
                return False, "идёт варка (стадия %d)" % self.stage
            if not self.plate.status.get("connected", False):
                return False, "нет связи с платой"
            if self.manual:
                return False, "ручной режим"
            if self._fault or self.sw3 or self._halt:
                return False, "авария или «Стоп движения»"
            if self.mode != 0 or self._cv_busy or any(self._unflag.values()):
                return False, "идёт проба или разбор"
            if self._cal_active:
                return False, "идёт автокалибровка нуля"
            if self._ac_armed and self._ac_enabled and self._varka_count >= self._ac_every_n:
                return False, "ждёт автокалибровка нуля"
            return True, ""

    def __init__(self, plate, config, *, zero_file=None):
        self.plate = plate
        self.cfg = config
        self.SP = list(config["SP"])
        self.SVSP = list(config["SVSP"])
        # FOCUS[i] — позиция фокуса М2 (мкм) по тому же индексу СВ, что и SP/SVSP.
        # 0 = не двигать фокус на этом пороге. Длину выравниваем под SP (старые конфиги без FOCUS).
        focus = config.get("FOCUS") or []
        self.FOCUS = [int(focus[i]) if i < len(focus) else 0 for i in range(len(self.SP))]
        # использовать ли фокус М2 по таблице СВ. По умолчанию НЕ используем (безопасно для
        # старых конфигов). Галочка «Не использовать фокус» на вкладке «СВ/МКМ».
        self._ignore_focus = bool(config.get("probe_cycle", {}).get("ignore_focus", True))
        hw = config.get("hourly_wash", {})
        self._hw_enabled = bool(hw.get("enabled", True))
        self._hw_minute = int(hw.get("minute", 3))
        self._hw_on = int(hw.get("sec_on", 30))
        self._hw_off = int(hw.get("sec_off", 59))
        self._hw_idle_s = int(hw.get("idle_s", 3600))   # промывка только если варки не было столько секунд (час)
        self._last_brew_t = None                         # когда последний раз шла варка (monotonic); None — с запуска программы варки не видели

        # параметры нового цикла пробы (правятся на вкладке «Цикл», persist в plate_config)
        pc = config.get("probe_cycle", {})
        self._retract_pos = int(pc.get("retract_pos", 5000))       # отвод/возврат, мкм
        self._pre_wash_sec = int(pc.get("pre_wash_sec", 4))         # промывка перед подводом, с
        self._post_wash_pause_sec = int(pc.get("post_wash_pause_sec", 2))  # пауза после промывки перед подводом, с
        fp = pc.get("fast") or {}                                  # быстрый цикл на подкачке (стадия 5)
        self._fast = {"enabled": bool(fp.get("enabled", True)), "frames": max(1, int(fp.get("frames", 1))),
                      "gap_sec": max(0, int(fp.get("gap_sec", 2))), "pre_wash_sec": max(0, int(fp.get("pre_wash_sec", 2))),
                      "post_wash_pause_sec": max(0, int(fp.get("post_wash_pause_sec", 1)))}
        self._range_latched = False                                # варка пошла: диапазон СВ уже не останавливает пробы
        self._dwell_sec = int(pc.get("dwell_sec", 15))             # выдержка пробы, с
        self._shot_interval_sec = max(1, int(pc.get("shot_interval_sec", 3)))  # период скринов, с
        self._pause_sec = max(0, int(pc.get("pause_sec", 60)))     # пауза между пробами (режим "time"), с
        # потолок паузы: на Усп 13–15.11 семь варок прошли с паузой 600 с и получили по 14 проб за 2,4 ч (мука 100 % от пустых кадров).
        # Пауза выше потолка не применяется (0 — потолок выключен), в журнал пишем один раз.
        self._pause_max_sec = max(0, int(pc.get("pause_max_sec", PAUSE_MAX_SEC)))
        if self._pause_max_sec and self._pause_sec > self._pause_max_sec:
            log_event("microscope_fsm", "Пауза между пробами %d с выше потолка %d с — применяется потолок" % (
                self._pause_sec, self._pause_max_sec), "warn", {"pause_sec": self._pause_sec, "pause_max_sec": self._pause_max_sec})
        self._settle_sec = max(0, int(pc.get("settle_sec", 2)))    # пауза после доезда движения (осадка датчика), с
        # осадка у стекла: пауза после подвода ПЕРЕД первым кадром (потёки/течение в капле гаснут), с
        self._glass_settle_sec = max(0, int(pc.get("glass_settle_sec", 5)))
        # допуск прихода ПОДВОДА, мкм (было зашито 50): датчик прихода должен ARRIVE_HOLD_TICKS подряд быть в ±допуск от цели
        self._arrive_tol_um = max(ARRIVE_TOL_MIN_UM, min(ARRIVE_TOL_MAX_UM, int(pc.get("arrive_tol_um", ARRIVE_TOL_UM))))
        # как часто промывать СТЕКЛО перед пробой (шаг 21): раз в N проб (1 — каждую, 0 — никогда). Трубка — каждую пробу.
        self._glass_wash_every = max(0, int(pc.get("glass_wash_every", 1)))
        self._probe_n = 0             # сколько проб начато (счётчик для «раз в N»)
        self._glass_wash_now = True   # промывать стекло в ЭТОЙ пробе (решается на входе в шаг 21)
        # режим повтора пробы внутри цикла: "time" (по паузе), "sv" (по целому СВ в [from..to])
        # или "cv" (по готовности CV: прошлая проба разобрана → следующая, см. set_cv_dwell)
        self._trigger_mode = self._norm_trigger(pc.get("trigger_mode", "time"))
        # датчик, по которому автомат решает «мотор приехал» (отвод/подвод/возврат):
        # "enc" — энкодер (1285), "calc" — расчётная абс. позиция (1274), "ai" — аналоговый датчик (1271)
        self._arrive_sensor = self._norm_arrive(pc.get("arrive_sensor", "enc"))
        # ВЫДЕРЖКА «ПО CV» (включает microscope_service, когда включён CV): у стекла стоим не
        # dwell_sec, а пока сервис не разберёт _cv_frames кадров (кадр → разбор → следующий) и не
        # даст cv_release. _cv_timeout_sec — страховка, если CV завис. _cv_gap_sec — защитная пауза
        # между пробами в триггере "cv". При выключенном CV всё работает как раньше (по секундам).
        self._cv_dwell = False
        self._cv_frames = 3
        self._cv_gap_sec = 10
        self._cv_timeout_sec = 120
        self._cv_done = 0             # разобрано кадров в текущей выдержке (для подписи шага)
        self._cv_release = False      # сервис: кадры набраны/отказ → можно отводить
        self._cv_busy = False         # сервис ещё разбирает/сохраняет пробу (триггер "cv" ждёт)
        self._cv_last_ok = True       # прошлая проба по CV удалась (иначе ждём обычную паузу)
        self._sv_from = float(pc.get("sv_from", 84))
        self._sv_to = float(pc.get("sv_to", 92))
        # диапазон стадий, в котором авто-цикл разрешён (правится на вкладке «Цикл»); перепутали местами — меняем
        a, b = int(pc.get("stage_from", CYCLE_STAGE_MIN)), int(pc.get("stage_to", CYCLE_STAGE_MAX))
        self._stage_min, self._stage_max = (a, b) if a <= b else (b, a)
        self._stage_extra = parse_stage_list(pc.get("stage_extra"), CYCLE_EXTRA_STAGES)    # «плюс» стадии вне диапазона
        # «варить без стадии»: при ручной варке ПЛК не двигает стадию (стоит), а СВ растёт —
        # тогда авто-цикл гоняем БЕЗ проверки стадии 3..9 (только по триггеру время/СВ).
        self._ignore_stage = bool(pc.get("ignore_stage", False))
        self._last_sv_shot = None    # последнее целое СВ, на котором взяли пробу (режим "sv")
        # подтверждение выхода из ручного при старте варки: если стадия ВХОДИТ в рабочую зону
        # (3..9), а мы в ручном — поднимаем флаг, UI спрашивает оператора «перейти в Автомат?».
        self._manual_confirm = False
        self._stage_prev_in = False   # была ли стадия в рабочей зоне на прошлом такте (для фронта)

        # масштаб датчика 1271 для ЛОГИКИ доезда (тот же коэффициент, что и показ на странице):
        # датчик отдаёт значение в ~10 раз крупнее реальных мкм — приводим к масштабу задания/
        # расчётной позиции, иначе дельта «задание−датчик» огромная (тысячи).
        self._sensor_scale = float(config.get("sensor_display_scale", 0.1) or 0.1)

        # защита от убегания М1: любой датчик выше порога -> «Стоп М1» (повтором) + тревога в Telegram, см. _overtravel_guard
        self._ot_limit = int(config.get("m1_overtravel_um", M1_OVERTRAVEL_UM) or 0)
        self._ot_active = False
        self._ot_ticks = 0
        # Блокировку снимает только проверка нуля и последующего отвода.
        self._zero_file = zero_file
        self._zero_lost = False
        self._zero_hold = False
        self._position_ready = zero_file is None
        self._position_last = None
        self._cal_stop_pending = False
        self._cal_stop_tries = 0
        self._cal_unflag_pending = False
        self._cal_clearing = False
        self._cal_receipts = {}
        self._position_window = deque(maxlen=5)
        self._cal_interrupted = False
        if zero_file is not None:
            try:
                state = zero_file.read_text(encoding="ascii")
            except FileNotFoundError:
                pass
            except (OSError, UnicodeError):
                self._zero_lost = self._zero_hold = True
            else:
                self._zero_lost = True
                self._zero_hold = state != "pending"
        self._seen_restarts = getattr(plate, "restart_count", 0)
        self._ot_stops = 0
        self._ot_alert_t = 0.0

        # защита от ухода в ноль (см. ZG_*): m1_zero_guard в конфиге, по умолчанию вкл.
        self._zg_on = bool(config.get("m1_zero_guard", True))
        self._zg_hist = deque(maxlen=ZG_WINDOW_TICKS + 1)
        self._zg_armed = True
        self._zg_hold = 0
        self._zg_last_t = None
        self._zg_stops = 0
        self._zg_last_recovery = None
        self._zg_recovery_target = None
        self._zg_recovery_sent = False
        self._zg_recovery_sample = None
        self._zg_recovery_stable = None

        # автокалибровка нуля М1 (раз в every_n варок на пропарке — стадия 11)
        ac = config.get("autocal", {}) or {}
        self._ac_enabled = bool(ac.get("enabled", False))
        self._ac_every_n = max(1, int(ac.get("every_n", 3)))
        self._ac_sensor_lo = int(ac.get("sensor_lo", 0))
        self._ac_sensor_hi = int(ac.get("sensor_hi", 50))
        self._ac_timeout_s = max(1, int(ac.get("timeout_sec", 30)))   # таймаут хода мотора (не меньше CAL_MOVE_MIN_S)
        self._varka_count = int(ac.get("count", 0))   # счётчик варок (persist через колбэк)
        # фронт входа в пропарку считаем только после первой стадии из ПЛК: перезапуск программы посреди пропарки —
        # не новая варка
        self._stage_seen = False
        self._stage11_prev = False   # был ли на прошлом такте на стадии 11 (для фронта)
        self._ac_armed = False       # эта пропарка ещё может запустить калибровку (ждём, пока автомат освободится)
        # состояние процедуры калибровки
        self._cal_active = False
        self._cal_tn = 0             # такты калибровки (для трассы раз в секунду)
        self._cal_trace = []         # трасса калибровки для autocal_trace.log
        self._cal_phase = None       # None / pre / find_zero / move / unflag / retract_go / retract / after
        self._cal_step = ""          # что делаем сейчас — для инфо-строки и статуса
        self._cal_trigger = ""       # кто запустил: "пропарка" / "кнопка"
        self._cal_attempt = 0        # сделано «Поисков 0», до CAL_ATTEMPTS
        self._cal_wait = 0           # таймаут текущей фазы (тики)
        self._cal_move_min = 0       # ещё столько тиков не проверяем остановку после команды движения
        self._cal_redrive = 0        # счётчик повтора goto на отводе после калибровки
        self._cal_grace = 0          # пауза перед следующей командой/замером (тики)
        self._cal_emit = None        # команда калибровки на плату в этом такте: ("find_zero",) / ("steps0",) / ("stop",)
        self._cal_slips = 0          # поймано буксований энкодера у стекла в этой калибровке
        self._cal_slip_buf = deque(maxlen=CAL_SLIP_WINDOW_TICKS)   # энкодер по тактам — для slip_detected
        self._cal_still = 0          # тиков подряд мотор стоит
        self._cal_anchor = None      # (расчётная, энкодер) в начале окна «стоит»
        self._cal_samples = []       # замер стоя: [(расчётная, энкодер, датчик)]
        self._cal_view = (None, None, None)   # последние расчётная/энкодер/датчик — в инфо-строку
        self._cal_ok = False         # ноль поставлен и проверен
        self._cal_reason = ""        # почему не удалось
        self._cal_before = None      # замер стоя ДО калибровки {calc, enc, sensor}
        self._cal_after = None       # замер стоя на отводе ПОСЛЕ калибровки
        self._cal_after1 = None      # первый замер на отводе, если он разошёлся и пришлось перемерять
        self._cal_failed = False     # последняя калибровка не удалась — UI мигает красным до успешной
        self._cal_fail_msg = ""      # текст красной плашки
        self._cal_return_manual = False   # калибровку запустили кнопкой из РУЧНОГО режима — по окончании вернуть ручной
        self._cal_result = ""        # итог последней калибровки: "готово"/"не удалось"/"прервано (...)"
        self._cal_last = ac.get("last") or None   # краткий итог последней калибровки (persist) — строка в UI
        self._cal_varka_reset = False   # ноль проверен -> обнулить счётчик варок (persist в такте)
        # снять в прошивке висящий флаг «Поиска 0» командой «шаги 0» (мотор → тиков до отправки); см. CAL_* выше
        self._unflag = {1: 0, 2: 0}
        # колбэк persist счётчика варок (ставит microscope_service): on_varka_count(count)
        self.on_varka_count = None
        # колбэк смены режима автомата (ставит microscope_service): on_mode_change(state, stage, first) — запись в журнал режима (тренд «Автомат / Ручной»)
        self.on_mode_change = None
        self._mode_prev = None
        # колбэк итога калибровки -> журнал autocal.log + persist «последней» (ставит microscope_service)
        self.on_autocal_done = None
        # колбэк «положения трёх датчиков на доезде отвода/подвода» -> мониторинг (ставит microscope_service)
        self.on_probe_positions = None
        self._pp_emit = None
        self._ai_hist = deque(maxlen=AI_HIST_LEN)      # последние замеры аналога подвода для среднего в пробе
        self._m1_row = 1                 # строка СВ-таблицы (индекс SVSP/SP), по которой выбран подвод (для совета по разломам)

        self._period = max(0.02, int(config["poll_interval_ms"]) / 1000.0)
        # предохранитель шага цикла (тики по 100мс): нормальный выход — «доехал», а это
        # защита от зависания. Большой, т.к. реальная плата едет медленно (см. step_timeout_s).
        self._step_timeout_ticks = max(1, int(config.get("step_timeout_s", 300)) * 10)
        # Авария, если М1 N раз подряд не доехал за этот таймаут (см. _m1_timeout_check); 0 — выкл.
        self._m1_timeout_limit = max(0, int((config.get("fault_guard") or {}).get("m1_timeouts", 3)))
        self._m1_timeouts = 0

        # входы (задаются извне; на этапе A заменятся чтением из ПЛК)
        self.sv = float(config.get("manual_sv", 0.0))
        self.stage = int(config.get("manual_stage", 0))

        # --- состояние (как в ST) ---
        self.mode = 0
        self.t = 0            # таймер ШАГА внутри цикла (как ST)
        self.cycle_t = 0      # таймер ПЕРИОДА в простое (наше добавление)
        self.t1 = 0           # таймер формирования команды М1
        self.t2 = 0           # таймер формирования команды М2
        self.u = 0            # обратный отсчёт промывки стекла
        self.m1_sp = 0
        self.m1_sp_old = 0
        self.m2_sp = 0
        self.m2_sp_old = 0
        self.cmd1 = 0
        self.cmd2 = 0
        self.cmd = 0          # команда с ВУ (100/200/300/400)
        self.cmd_old = 0
        self.sw0 = False      # циклический режим
        self.sw1 = False      # движение LED назад к стеклу (флаг-защёлка)
        self.sw2 = False      # движение LED вперёд
        self.sw3 = False      # ЗАПРЕТ движения (наш «Стоп движения»)
        self.manual = False   # РУЧНОЙ РЕЖИМ: автомат не пишет плату вообще (пультом рулит человек)
        self._halt = False    # запрос аварийной остановки (цель = текущая позиция)
        self._emit_cmd1 = False  # выставить команду М1 на плату один раз (по фронту формирования)
        self._emit_cmd2 = False
        self.cw0 = False      # клапан промывки трубки
        self.cw1 = False      # клапан промывки стекла
        self.led_bright = int(config.get("led_bright", 0))
        # восстановить состояние LED из конфига: если сохранена яркость > 0 — включён
        self.led_on = bool(config.get("led_on", self.led_bright > 0))

        # колбэк «снять фото» — дёргается в выдержке (mode 23) КАЖДЫЕ shot_interval_sec (серия).
        # Ставит его microscope_service; он сам решает снимать ли (по режиму камеры auto).
        self.on_photo = None
        self._photo_request = False
        # колбэк «писать видео пробы» — дёргается один раз на входе в выдержку (dwell_sec).
        self.on_video = None
        self._video_request = 0        # длительность видео (сек) при запросе, иначе 0
        # колбэк «проба завершена» — дёргается один раз при выходе из выдержки (mode 23→24),
        # когда вся серия скринов снята. Ставит microscope_service (для CV-анализа пробы).
        self.on_sample_done = None
        self._sample_done_request = False
        # состояние выдержки пробы (mode 23)
        self._dwell_left = 0           # осталось тиков выдержки
        self._shot_t = 0              # тики с прошлого скрина
        self._redrive = 0             # тики с прошлого повтора goto в шаге движения
        self._in_range = 0            # тиков подряд в диапазоне ±50 у цели (выдержка перед переходом)
        self._step_start = None       # позиция энкодера на входе в шаг движения (для доезда отвода)
        self._settle = 0              # тиков паузы после доезда (осадка датчика перед переходом)
        self._settle_ticks = max(0, self._settle_sec * 10)
        self._glass_settle_ticks = max(0, self._glass_settle_sec * 10)
        self._settle_limit = self._settle_ticks   # длина текущей паузы в тиках (для подписи на странице)
        # авария: цикл стоп, видно в UI
        self._fault = False
        self._fault_msg = ""

        self._lock = threading.Lock()
        self._thread = None
        self._running = False

    # ---------- команды снаружи (из API) ----------

    def send_command(self, cmd):
        """Команда с ВУ: 100 цикл / 200 отвод 40мм / 300 промыть стекло / 400 перекл. режим."""
        with self._lock:
            self.cmd = int(cmd)

    def set_sv(self, value):
        with self._lock:
            self.sv = float(value)

    def set_stage(self, stage):
        with self._lock:
            self.stage = int(stage)
            if not self._stage_seen:
                # первая стадия после запуска программы — не фронт пропарки (иначе перезапуск на пропарке = +1 варка)
                self._stage_seen = True
                self._stage11_prev = (self.stage == 11)

    def set_led(self, bright=None, on=None):
        with self._lock:
            if bright is not None:
                self.led_bright = int(bright)
            if on is not None:
                self.led_on = bool(on)

    def set_cyclic(self, on):
        with self._lock:
            if not on:
                self._cancel_zero_recovery()
            self.sw0 = bool(on)

    def set_trigger_mode(self, mode):
        """Сменить триггер пробы на лету: "time", "sv" или "cv". Сбрасываем счётчики отсчёта
        (пауза и точку СВ), чтобы новый режим начал считать заново, а не «держал» старое."""
        with self._lock:
            self._trigger_mode = self._norm_trigger(mode)
            self.cycle_t = 0
            self._last_sv_shot = None
            return {"trigger_mode": self._trigger_mode}

    @staticmethod
    def _norm_arrive(mode):
        mode = str(mode)
        return mode if mode in ("enc", "calc", "ai") else "enc"

    def set_arrive_sensor(self, mode):
        """Сменить датчик прихода на лету (применяется к следующему шагу движения)."""
        with self._lock:
            self._arrive_sensor = self._norm_arrive(mode)
            return {"arrive_sensor": self._arrive_sensor}

    @staticmethod
    def _norm_trigger(mode):
        mode = str(mode)
        return mode if mode in ("time", "sv", "cv") else "time"

    # ---------- выдержка «по CV» (дёргает microscope_service) ----------

    # --- быстрый цикл на подкачке: значения параметров цикла «сейчас» (на стадии 5 — быстрые) ---
    def _fast_on(self):
        return bool(self._fast["enabled"]) and self.stage == 5

    def _pre_wash(self):
        return self._fast["pre_wash_sec"] if self._fast_on() else self._pre_wash_sec

    def _post_wash(self):
        return self._fast["post_wash_pause_sec"] if self._fast_on() else self._post_wash_pause_sec

    def _cv_gap(self):
        return self._fast["gap_sec"] if self._fast_on() else self._cv_gap_sec

    def _pause_eff(self):
        """Пауза между пробами с учётом потолка pause_max_sec (0 — без потолка)."""
        return min(self._pause_sec, self._pause_max_sec) if self._pause_max_sec else self._pause_sec

    def _cv_need(self):
        return self._fast["frames"] if self._fast_on() else self._cv_frames

    def _range_ok(self):
        """Диапазон СВ [sv_from..sv_to] пускает пробу, пока варка не началась. Как только проба пошла (_range_latched) — диапазон больше не
        останавливает до конца варки; на подкачке (стадия 5; СВ там 82–84,5, ниже обычного sv_from) — не проверяется вовсе."""
        return self._range_latched or self.stage == 5 or (self._sv_from <= self.sv <= self._sv_to)

    def set_cv_dwell(self, on, frames=None, gap_sec=None, timeout_sec=None):
        """Вкл/выкл выдержку по CV и её параметры (на лету, из настроек CV)."""
        with self._lock:
            self._cv_dwell = bool(on)
            if frames is not None:
                self._cv_frames = max(1, int(frames))
            if gap_sec is not None:
                self._cv_gap_sec = max(0, int(gap_sec))
            if timeout_sec is not None:
                self._cv_timeout_sec = max(10, int(timeout_sec))

    def cv_begin(self):
        """Сервис начал разбор пробы (сессия кадров запущена)."""
        with self._lock:
            self._cv_busy = True
            self._cv_done = 0

    def cv_progress(self, done):
        """Сколько кадров пробы уже разобрано (для подписи шага)."""
        with self._lock:
            self._cv_done = int(done)

    def cv_release(self, ok=True):
        """Кадры пробы набраны (ok) либо разбор невозможен (нет камеры/кадров) → можно отводить."""
        with self._lock:
            self._cv_release = True
            self._cv_last_ok = bool(ok)

    def cv_end(self):
        """Проба разобрана и сохранена — CV готов к следующей (для триггера "cv")."""
        with self._lock:
            self._cv_busy = False

    def set_ignore_focus(self, on):
        """Галочка «Не использовать фокус»: при True М2 не двигается по таблице СВ."""
        with self._lock:
            self._ignore_focus = bool(on)
            return {"ignore_focus": self._ignore_focus}

    def set_ignore_stage(self, on):
        """«Варить без стадии»: при True авто-цикл не проверяет стадию варки 3..9
        (ручная варка — стадия стоит, двигается только СВ). Сбрасываем точку СВ."""
        with self._lock:
            self._ignore_stage = bool(on)
            self._last_sv_shot = None
            return {"ignore_stage": self._ignore_stage}

    def start_sample(self):
        """Кнопка «Взять пробу»: запустить последовательность (отвод→промывка→подвод→
        выдержка→возврат) с шага 20. Если стоит Ручной режим — снимаем его безопасно и
        запускаем (переводим в Автомат). «Стоп движения» (sw3) остаётся защитой — при нём игнор."""
        with self._lock:
            if self._zero_lost or not self._position_ready or self._cal_unflag_pending:
                return {"status": "blocked", "hint": "не подтверждено положение М1"}
            if self.sw3:
                return {"status": "blocked", "hint": "снимите «Стоп движения»"}
            if self.mode != 0:
                return {"status": "busy", "mode": self.mode}
            if self._cal_active:
                return {"status": "busy_cal", "hint": "идёт автокалибровка нуля"}
            was_manual = self.manual
            if self.manual:
                self._drop_manual_locked()   # снять ручной безопасно (зеркало set_manual(True))
                self.sw0 = True              # тумблер «Автомат» в UI = ручной снят: авто-цикл должен реально идти (иначе «Автомат выключен»)
            self.mode = 20
            self.t = 0
            self.cycle_t = 0
            return {"status": "started", "was_manual": was_manual}

    def confirm_auto(self):
        """Оператор подтвердил переход в Автомат при старте варки: снять ручной, включить
        авто-цикл (sw0). Дальше авто-цикл сам пойдёт по стадии/режиму."""
        with self._lock:
            self._manual_confirm = False
            if self.manual:
                self._drop_manual_locked()
            self.sw0 = True
            return {"status": "auto_on"}

    def decline_auto(self):
        """Оператор отклонил переход: остаёмся в ручном. Не переспрашиваем, пока стадия не
        выйдет из рабочей зоны и не вернётся (фронт)."""
        with self._lock:
            self._manual_confirm = False
            return {"status": "stay_manual"}

    def _drop_manual_locked(self):
        """Безопасно выйти из ручного режима (вызывается ПОД локом). Зеркало очистки из
        set_manual(True): гасим залипшие команды ВУ/моторов и клапаны, фиксируем уставки на
        текущих, чтобы автомат не рванул к старой цели до задания новой (mode 20)."""
        self.manual = False
        self.cmd = self.cmd_old       # погасить возможный фронт команды ВУ
        self.cmd1 = 0
        self.cmd2 = 0
        self._emit_cmd1 = False
        self._emit_cmd2 = False
        self.cw0 = False
        self.cw1 = False
        self.m1_sp_old = self.m1_sp
        self.m2_sp_old = self.m2_sp

    def _arrived(self, pos_ai, pos_enc, target, prefer_ai=False):
        # ДОЕЗД. prefer_ai=True (подвод) — ориентир по АНАЛОГОВОМУ датчику pos1_ai (рег. 1271,
        # «абсолютная позиция по датчику»): он точнее энкодера. Сравниваем |pos1_ai - target|.
        # Иначе (отвод/возврат) — по энкодеру pos1 ±ARRIVE_TOL_UM, аналог лишь страховка «у стекла».
        # Используется только подводом (_reached_hold) — допуск берём из настройки «Допуск прихода подвода».
        if prefer_ai and pos_ai is not None:
            return abs(pos_ai - target) <= self._arrive_tol_um
        near = pos_enc is not None and abs(pos_enc - target) <= self._arrive_tol_um
        at_glass = pos_ai is not None and pos_ai < GLASS_AI
        return near or at_glass

    def _reached_hold(self, pos_ai, pos_enc, target, prefer_ai=False):
        # доезд с выдержкой: в диапазоне держим ARRIVE_HOLD_TICKS (2 с), потом переход.
        # Считаем, что попал (пауза перед следующим шагом); вышел из диапазона — счётчик сброс.
        if self._arrived(pos_ai, pos_enc, target, prefer_ai):
            self._in_range += 1
        else:
            self._in_range = 0
        return self._in_range >= ARRIVE_HOLD_TICKS

    def _note_positions(self, step, target, pos1, pos_enc, pos1_ai, timed_out):
        """Запомнить положения трёх датчиков на доезде (под локом, только чтение): отдаём после выхода из лока."""
        num = lambda v: round(v, 1) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        ai = pos1_ai
        if step == "подвод" and self._ai_hist:                 # аналог подвода — среднее по последним замерам (датчик чуть болтается)
            ai = sum(self._ai_hist) / len(self._ai_hist)
        self._pp_emit = {"t": time.time(), "step": step, "target": num(target), "calc": num(pos1), "enc": num(pos_enc),
                         "ai": num(ai), "timeout": bool(timed_out), "sv": num(self.sv), "stage": self.stage,
                         "row": int(self._m1_row), "sp_row": num(self.SP[self._m1_row]) if 0 <= self._m1_row < len(self.SP) else None}

    def _settle_wait(self, ticks=None):
        """Пауза ПОСЛЕ доезда движения (мотор стоит, датчик оседает — сравнить с энкодером).
        ticks — своя длина паузы (подвод к стеклу ждёт дольше); None — обычная settle_sec.
        Возврат True = пауза истекла, можно переходить к следующему шагу."""
        limit = self._settle_ticks if ticks is None else ticks
        self._settle_limit = limit
        if self._settle >= limit:
            self._settle = 0
            return True
        self._settle += 1
        return False

    def _reached_retract(self, pos_enc, target):
        """Доезд отвода/возврата: стоп СРАЗУ, как энкодер достиг/ПЕРЕШЁЛ черту (по направлению
        движения от старта шага) — без выдержки, чтобы быстрый ход не проскакивал цель."""
        if pos_enc is None:
            return False
        start = self._step_start
        if start is None:
            return abs(pos_enc - target) <= ARRIVE_TOL_UM
        if target >= start:                              # движемся к бОльшим значениям
            return pos_enc >= target - ARRIVE_TOL_UM
        return pos_enc <= target + ARRIVE_TOL_UM         # к меньшим

    def _redrive_goto(self):
        # повтор импульса «идти» к текущей m1_sp каждые REDRIVE_TICKS тиков (вызывается под локом).
        # Первый импульс даёт блок 6 по смене m1_sp; дальше держим темп, как ручная авто-доводка.
        # Позицию блок 7 пишет каждый тик, здесь только просим повторную команду goto.
        self._redrive += 1
        if self._redrive >= REDRIVE_TICKS:
            self._redrive = 0
            self._emit_cmd1 = True
            record(self.plate, "goto_intent", cause="redrive", mode=self.mode,
                   target_um=self.m1_sp, in_range=self._in_range)

    def _overtravel_guard(self, pos1, pos_enc, pos1_ai):
        """Любой из трёх датчиков М1 (расчётная, энкодер, аналоговый) выше m1_overtravel_um -> «Стоп М1» повтором, пока выше,
        и срочная тревога high (Telegram). Штатных ходов дальше ~5000 мкм нет (retract_pos ≤ 5000), поэтому срабатывание — всегда
        поломка: очередь прошивки уехала дальше цели, датчик/энкодер врут. В авто (не в ручном) ещё и Авария: цикл и автокалибровка
        встают, повторный goto не уйдёт. Вызывается ВНЕ лока."""
        lim = self._ot_limit
        if lim <= 0:
            return
        vals = {"calc": pos1, "enc": None if self._zero_lost else pos_enc, "ai": pos1_ai}   # энкодер после ребута платы врёт
        nums ={k: v for k, v in vals.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
        over = {k: v for k, v in nums.items() if v > lim}
        if not over:
            self._ot_ticks = 0
            if self._ot_active and all(v <= lim - OT_RELEASE_UM for v in nums.values()):
                self._ot_active = False
                log_event("microscope_fsm", "М1 вернулся ниже порога %d мкм" % lim, "info", vals)
            return
        self._ot_ticks += 1
        if self._ot_ticks < OT_TICKS:
            return
        now = time.monotonic()
        first = not self._ot_active
        if first:
            self._ot_active = True
            record(self.plate, "overtravel", reason="Сработала защита предела хода М1",
                   calc_um=pos1, enc_um=pos_enc, sensor_um=pos1_ai, target_um=self.m1_sp, limit=lim)
            self._ot_stops = 0
            self._ot_alert_t = now
        if first or (self._ot_ticks % OT_STOP_EVERY_TICKS == 0 and self._ot_stops < OT_STOP_MAX):
            self._ot_stops += 1
            try:
                self.plate.motor_stop(1)
                if first:
                    self.plate.motor_steps(1, 0)       # снять висящий флаг «Поиска 0» (стоп его не снимает)
            except Exception as e:
                log_event("microscope_fsm", "Не удалось послать «Стоп М1» при уходе за порог", "error", {"error": str(e)})
        if first or now - self._ot_alert_t >= OT_REALERT_SEC:
            self._ot_alert_t = now
            what = ", ".join("%s %d" % ({"calc": "расчётная", "enc": "энкодер", "ai": "аналоговый"}[k], round(v))
                              for k, v in over.items())
            with self._lock:
                manual, mode, stage = self.manual, self.mode, self.stage
            text = "М1 ушёл за %d мкм (%s) — послан «Стоп М1»%s" % (
                lim, what, "" if first else " · всё ещё выше порога")
            data = {"limit_um": lim, "calc": nums.get("calc"), "enc": nums.get("enc"), "ai": nums.get("ai"),
                    "manual": manual, "mode": mode, "stage": stage, "stops": self._ot_stops}
            log_event("microscope_fsm", text, "error", data)
            try:
                import sysmon
                sysmon.report("m1_overtravel", "high", text, data)
            except Exception as e:
                log_event("microscope_fsm", "Тревога об уходе М1 не отправлена", "warn", {"error": str(e)})
        if first:
            with self._lock:
                if not self.manual and not self._fault:
                    self._raise_fault("М1 ушёл за %d мкм — послан «Стоп М1»" % lim)

    def _save_zero(self, state):
        """pending — ждём первого поиска, hold — начатая/неудачная серия не повторяется после рестарта."""
        path = self._zero_file
        if path is None:
            return True
        try:
            if state is None:
                path.unlink(missing_ok=True)
            else:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(state, encoding="ascii")
                tmp.replace(path)
            return True
        except OSError as exc:
            log_event("microscope_fsm", "Не удалось сохранить состояние нуля М1: %s" % exc, "error")
            return False

    def _zero_lost_check(self, values, stamp, connected):
        """Новые пакеты, без подстановки расчётной вместо отсутствующего энкодера."""
        n = getattr(self.plate, "restart_count", 0)
        reboot = n != self._seen_restarts
        self._seen_restarts = n
        valid = connected and all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)
        if self._zero_file is not None:
            valid = valid and stamp is not None and 0 <= time.time() - stamp <= 0.5
        fresh = valid and (stamp is None or stamp != self._position_last)
        reason = None
        with self._lock:
            if reboot or not valid or self.manual:
                self._position_window.clear()
                if self._zero_file is not None:
                    self._position_ready = False
            if reboot:
                self._cal_interrupted = self._cal_active
                reason = "Плата перезапустилась"
            elif fresh and stamp is not None and not self._cal_active and not self.manual:
                self._position_window.append(values)
                if len(self._position_window) == self._position_window.maxlen:
                    stable = all(max(c) - min(c) <= 100 for c in zip(*self._position_window))
                    if stable and all(max(v) - min(v) > ZL_TOL_UM for v in self._position_window):
                        reason = "Устойчивое расхождение показаний М1"
                    elif stable and all(max(v) - min(v) <= ZL_TOL_UM for v in self._position_window):
                        self._position_ready = True
            elif self._cal_active or self.manual:
                self._position_window.clear()
            if fresh:
                self._position_last = stamp
            if self._cal_unflag_pending and not valid:
                self._cal_anchor = None
            if not reason or self._zero_lost:
                return valid, fresh
            self._zero_lost = True
            self._zero_hold = self._cal_active or not self._save_zero("pending")
            if self.mode:
                self._raise_fault(reason + " во время пробы")
        text = reason + " — ноль М1 не подтверждён, пробы заблокированы"
        data = dict(zip(("calc", "enc", "sensor"), values))
        log_event("microscope_fsm", text, "warn", data)
        try:
            import sysmon
            sysmon.report("m1_zero_lost", "high", text, data)
        except Exception as exc:
            log_event("microscope_fsm", "Ошибка тревоги М1: %s" % exc, "warn")
        return valid, fresh

    def _zero_guard(self, pos1, pos_enc):
        """Голова М1 ушла к стеклу при далёкой цели -> «Стоп М1», срыв пробы, тревога (Авария при повторе за час).
        Молчит в ручном, во время калибровки, в аварии и после своей команды «Поиск 0/Ноль/Дом» (plate.glass_expected_until).
        Вызывается ВНЕ лока."""
        if not self._zg_on or not isinstance(pos1, (int, float)) or isinstance(pos1, bool):
            return
        with self._lock:
            skip = self.manual or self._cal_active or self._fault
            target, mode = self.m1_sp, self.mode
        expect = time.monotonic() < getattr(self.plate, "glass_expected_until", 0.0)
        if skip or expect:
            self._zg_hist.clear()
            self._zg_hold = 0
            return
        hist = self._zg_hist
        hist.append(pos1)
        glass = pos1 <= ZG_GLASS_UM and (pos_enc is None or pos_enc <= ZG_ENC_UM)
        if pos1 > ZG_REARM_UM:
            self._zg_armed = True
        if not glass or target < ZG_TARGET_UM:
            self._zg_hold = 0
            return
        self._zg_hold = self._zg_hold + 1 if mode in (22, 23) else 0
        if not self._zg_armed:
            return
        drop = max(hist) - pos1
        if drop < ZG_DROP_UM and self._zg_hold < ZG_HOLD_TICKS:
            return
        self._zero_react(pos1, pos_enc, target, mode, drop)

    def _zero_react(self, pos1, pos_enc, target, mode, drop):
        record(self.plate, "zero_guard", reason="Сработала защита от ухода М1 в ноль",
               calc_um=pos1, enc_um=pos_enc, target_um=target, mode=mode, drop_um=drop)
        self._zg_armed = False
        self._zg_hold = 0
        self._zg_hist.clear()
        now = time.monotonic()
        connected = self.plate.status.get("connected", False)
        try:
            self.plate.motor_stop(1)
            self.plate.motor_steps(1, 0)           # снять висящий флаг «Поиска 0»
        except Exception as e:
            log_event("microscope_fsm", "Не удалось послать «Стоп М1» при уходе в ноль", "error", {"error": str(e)})
        self._zg_stops = 1
        with self._lock:
            repeat = self._zg_last_t is not None and now - self._zg_last_t < ZG_REPEAT_SEC
            self._zg_last_t = now
            stage = self.stage
            if mode in (20, 21, 22, 23, 24):         # проба на стекле негодна: срываем шаг, клапаны закрываем
                self.mode = 0
                self.t = 0
                self.cw0 = False
                self.cw1 = False
                self._photo_request = False
            if repeat or not connected:
                why = "повторный уход за %d мин" % (ZG_REPEAT_SEC // 60) if repeat else "нет связи с платой"
                goal = self._retract_pos // 10 * 10
                recover = (
                    repeat and connected and self.sw0 and not self.sw3
                    and (self._ignore_stage or self._stage_in())
                    and ZG_REARM_UM + CAL_FAR_TOL_UM < goal <= 5000
                    and goal + CAL_FAR_TOL_UM < self._ot_limit
                    and (self._zg_last_recovery is None or now - self._zg_last_recovery >= ZG_REPEAT_SEC)
                )
                detail = "ожидаю безопасного отвода" if recover else "нужен ручной сброс"
                self._raise_fault("М1 ушёл в ноль (%s) — %s" % (why, detail))
                if recover:
                    self._zg_last_recovery = now
                    self._zg_recovery_target = goal
                action = "АВАРИЯ (%s)" % why
            else:
                action = "проба сорвана"
        text = "М1 ушёл к стеклу при цели %d мкм (расчётная %d, энкодер %s, падение %d мкм, шаг %s) — «Стоп М1», %s" % (
            target, round(pos1), "—" if pos_enc is None else round(pos_enc), round(drop), STEP_NAMES.get(mode, mode), action)
        data = {"target_um": target, "calc": pos1, "enc": pos_enc, "drop_um": drop, "mode": mode, "stage": stage,
                "repeat": repeat}
        log_event("microscope_fsm", text, "error", data)
        try:
            import sysmon
            sysmon.report("m1_zero", "high", text, data)
        except Exception as e:
            log_event("microscope_fsm", "Тревога об уходе М1 в ноль не отправлена", "warn", {"error": str(e)})

    def _cancel_zero_recovery(self):
        """Под локом: отменить отвод и оставить аварию для оператора."""
        if self._zg_recovery_target is None:
            return
        if self._zg_recovery_sent:
            self.plate.cancel_m1_recovery()
            self.plate.motor_stop(1)
        self._zg_recovery_target = None
        self._zg_recovery_sent = False
        self._zg_recovery_sample = None
        self._zg_recovery_stable = None
        self._fault_msg = "М1 ушёл в ноль — автоматический отвод прерван, нужен ручной сброс"

    def _zero_recovery_tick(self, positions, last_ok, connected):
        """Под локом: одна команда отвода после стопа и подтверждения уставки."""
        goal = self._zg_recovery_target
        if goal is None:
            return
        now = time.monotonic()
        if (
            now - self._zg_last_recovery >= ZG_RECOVERY_TIMEOUT_S
            or self._ot_active or self._zero_lost or not connected
            or last_ok is None or not 0 <= time.time() - last_ok <= ZG_RECOVERY_FRESH_S
            or not (self._ignore_stage or self._stage_in())
            or not all(type(v) in (int, float) and math.isfinite(v)
                       and -ZG_ENC_UM <= v <= goal + CAL_FAR_TOL_UM for v in positions)
        ):
            self._cancel_zero_recovery()
            return
        if self._halt or any(self._unflag.values()) or now - self._zg_last_recovery < 1:
            return
        if not self._zg_recovery_sent:
            if max(positions) > ZG_ENC_UM:
                self._cancel_zero_recovery()
                return
            self._zg_recovery_sent = self.plate.queue_m1_recovery(goal, ZG_ENC_UM)
            if not self._zg_recovery_sent:
                self._cancel_zero_recovery()
            return
        accepted = self.plate.m1_recovery_result
        if accepted is False:
            self._cancel_zero_recovery()
        if accepted is not True:
            return
        sample = self._zg_recovery_sample
        if sample is not None and last_ok <= sample[0]:
            return
        self._zg_recovery_sample = (last_ok, positions)
        if not all(abs(v - goal) <= CAL_FAR_TOL_UM for v in positions):
            self._zg_recovery_stable = None
            return
        if (sample is None or last_ok - sample[0] > ZG_RECOVERY_FRESH_S
                or any(abs(a - b) > 10 for a, b in zip(positions[:2], sample[1][:2]))):
            self._zg_recovery_stable = None
        if self._zg_recovery_stable is None:
            self._zg_recovery_stable = (last_ok, positions[:2])
            return
        stable_at, stable_pos = self._zg_recovery_stable
        if any(abs(a - b) > 10 for a, b in zip(positions[:2], stable_pos)):
            self._zg_recovery_stable = (last_ok, positions[:2])
        elif last_ok - stable_at >= ZG_RECOVERY_STABLE_S:
            self._zg_recovery_target = None
            self._zg_recovery_sent = False
            self._zg_recovery_sample = None
            self._zg_recovery_stable = None
            self._fault = False
            self._fault_msg = ""
            self.sw3 = False
            self.sw0 = True
            self._m1_timeouts = 0
            self.m1_sp = self.m1_sp_old = goal
            self._zg_armed = True
            log_event("microscope_fsm", "М1 подтверждён на отводе, автомат возобновлён", "info",
                      {"positions": positions, "target_um": goal})

    def _raise_fault(self, msg):
        """Авария (вызывается ПОД локом): стоп цикла + авто-цикла + аварийный стоп моторов.
        Сбрасывается оператором или после подтверждённого отвода М1. Видно в UI (label)."""
        self._fault = True
        record(self.plate, "fault", reason="Авария автомата", message=msg)
        self._fault_msg = msg
        self.mode = 0
        self.sw0 = False
        self._halt = True
        self.sw3 = True
        log_event("microscope_fsm", "АВАРИЯ: " + msg, "error", {"msg": msg})

    def _m1_timeout_check(self, step, timed_out):
        """Ход М1 цикла (отвод/подвод/возврат) закончился (под локом). Доехал — счётчик «таймаутов подряд» с нуля;
        не доехал за таймаут шага N раз подряд (fault_guard.m1_timeouts, 0 — выкл.) — Авария: мотор встал или датчик
        врёт, а цикл без неё часами «брал бы пробы» мимо стекла. True — Авария поднята (дальше по шагам не идём)."""
        if not timed_out:
            self._m1_timeouts = 0
            return False
        self._m1_timeouts += 1
        log_event("microscope_fsm", "М1 не доехал за таймаут шага", "warn",
                  {"step": step, "in_row": self._m1_timeouts, "limit": self._m1_timeout_limit})
        if self._m1_timeout_limit and self._m1_timeouts >= self._m1_timeout_limit:
            n, self._m1_timeouts = self._m1_timeouts, 0
            self._raise_fault("М1 не доехал за таймаут шага, подряд: %d (последний — %s)" % (n, step))
            return True
        return False

    def set_fault_guard(self, m1_timeouts=None):
        """Порог Аварии «М1 не доехал N раз подряд» на лету (0 — выкл.)."""
        with self._lock:
            if m1_timeouts is not None:
                self._m1_timeout_limit = max(0, int(m1_timeouts))
            return {"m1_timeouts": self._m1_timeout_limit}

    def clear_fault(self):
        """Сброс аварии оператором: снять запрет движения, погасить флаг. «Автомат» остаётся выключенным —
        оператор проверяет мотор и включает его сам."""
        with self._lock:
            self._cancel_zero_recovery()
            self._fault = False
            self._fault_msg = ""
            self.sw3 = False
            self._m1_timeouts = 0
        return {"status": "cleared"}

    def set_sensor_scale(self, value):
        """Масштаб датчика 1271 для ЛОГИКИ доезда (на лету). Тот же коэффициент, что показ."""
        with self._lock:
            self._sensor_scale = float(value or 1.0)
            return {"sensor_scale": self._sensor_scale}

    def set_autocal(self, enabled=None, every_n=None, sensor_lo=None, sensor_hi=None,
                    timeout_sec=None, count=None):
        """Настройка автокалибровки нуля М1 на лету (без reload)."""
        with self._lock:
            if enabled is not None:
                self._ac_enabled = bool(enabled)
            if every_n is not None:
                self._ac_every_n = max(1, int(every_n))
            if sensor_lo is not None:
                self._ac_sensor_lo = int(sensor_lo)
            if sensor_hi is not None:
                self._ac_sensor_hi = int(sensor_hi)
            if timeout_sec is not None:
                self._ac_timeout_s = max(1, int(timeout_sec))
            if count is not None:
                self._varka_count = max(0, int(count))
            return {"enabled": self._ac_enabled, "every_n": self._ac_every_n,
                    "sensor_lo": self._ac_sensor_lo, "sensor_hi": self._ac_sensor_hi,
                    "timeout_sec": self._ac_timeout_s, "count": self._varka_count}

    def start_autocal(self):
        """Ручной запуск автокалибровки (кнопка). Только когда цикл в простое. Можно и из РУЧНОГО режима
        (как «Взять пробу»): ручной снимается безопасно, калибровка идёт как в автомате, по окончании
        ручной режим возвращается — пульт снова у человека. При «Стоп движения» и без связи — не стартуем."""
        connected = self.plate.status.get("connected", False)
        with self._lock:
            if self._cal_active:
                return {"status": "busy"}
            if self._fault or self._ot_active or self._halt or self._cal_unflag_pending or any(self._unflag.values()):
                return {"status": "blocked", "hint": "проверьте аварии и остановку М1"}
            if self.mode != 0:
                return {"status": "busy_cycle", "mode": self.mode}
            if self.sw3:
                return {"status": "blocked", "hint": "снимите «Стоп движения»"}
            if not connected:
                return {"status": "no_link", "hint": "нет связи с платой"}
            was_manual = self.manual
            if self.manual:
                self._drop_manual_locked()
                self._cal_return_manual = True
            self._cal_begin("кнопка")
            return {"status": "started", "was_manual": was_manual}

    def request_unflag(self, m):
        """Снять в прошивке возможный висящий флаг «Поиска 0» мотора m (после стопа): через 0,5 с шлём «шаги 0» —
        мотор не едет, а следующий законченный ход не обнулит координаты в своей конечной точке. Пауза — чтобы
        не слить со стопом в одну запись командного регистра."""
        with self._lock:
            self._unflag[int(m)] = CAL_CMD_GAP_TICKS + 2

    # ---------- автокалибровка нуля М1 (вызывается ПОД локом) ----------

    def _cal_begin(self, trigger):
        self._cal_active = True
        self._cal_trigger = trigger
        self._cal_interrupted = False
        self._cal_retry_zero = False
        self._cal_zero_first = None
        self._cal_already_back = False
        self._cal_encoder_offset = 0
        self._cal_stop_tries = 0
        self._cal_saved = self._save_zero("hold")
        self._cal_deadline = time.monotonic() + 3 * (self._ac_timeout_s + self._step_timeout_ticks / 10 + 60)
        self._cal_phase = "pre"
        self._cal_tn = 0
        self._cal_trace = []
        self._cal_step = "замер до калибровки"
        self._cal_attempt = 0
        self._cal_slips = 0                    # сколько раз поймали буксование энкодера в этой калибровке
        self._cal_slip_buf.clear()
        self._cal_wait = 60                    # без устойчивого замера за 6 с не начинаем движение
        self._cal_grace = 0
        self._cal_emit = None
        self._cal_still = 0
        self._cal_anchor = None
        self._cal_samples = []
        self._cal_ok = False
        self._cal_reason = ""
        self._cal_before = None
        self._cal_after = None
        self._cal_after1 = None
        self._cal_result = ""

    def _cal_move_ticks(self):
        return max(CAL_MOVE_MIN_S, self._ac_timeout_s) * 10

    def _cal_track_still(self, calc, enc):
        """«Мотор стоит»: расчётная и энкодер не ушли больше чем на 10 мкм (шаг регистров) от начала окна."""
        a = self._cal_anchor
        if calc is None or enc is None:
            self._cal_still, self._cal_anchor = 0, None
        elif a is None or abs(calc - a[0]) > 10 or abs(enc - a[1]) > 10:
            self._cal_still, self._cal_anchor = 0, (calc, enc)
        else:
            self._cal_still += 1
        return self._cal_still >= CAL_STILL_TICKS

    def _cal_measure(self, calc, enc, sensor):
        """Замер стоя: копим CAL_MEASURE_TICKS тиков, отдаём медианы {calc, enc, sensor} (иначе None)."""
        if calc is None or enc is None or sensor is None:
            return None
        self._cal_samples.append((calc, enc, sensor))
        if len(self._cal_samples) < CAL_MEASURE_TICKS:
            return None
        med = [sorted(col)[len(col) // 2] for col in zip(*self._cal_samples)]
        self._cal_samples = []
        return {"calc": int(round(med[0])), "enc": int(round(med[1])), "sensor": int(round(med[2]))}

    def _cal_go(self, phase, step, grace=0):
        self._cal_phase = phase
        self._cal_step = step
        self._cal_grace = grace
        self._cal_samples = []

    def _cal_fail(self, reason):
        """Не вышло (мотор не встал и т.п.) — дальше всё равно снимаем флаг поиска и отводим (у стекла не стоим)."""
        self._cal_ok = False
        self._cal_reason = reason
        log_event("microscope_fsm", "Автокалибровка: не удалось — " + reason, "warn",
                  {"attempt": self._cal_attempt, "view": list(self._cal_view)})
        self._cal_go("unflag", "отвожу")

    def _cal_finish(self, result):
        """Закончить калибровку: итог, плашка, краткая запись для UI. Возвращает данные для журнала."""
        failed = self._cal_failed
        msg = self._cal_fail_msg
        after, before = self._cal_after, self._cal_before
        if result == "готово":
            failed, msg = False, ""
            if after:
                worst = self._far_gap(after)
                if worst > CAL_FAR_TOL_UM:
                    failed = True
                    result = "готово, на отводе расхождение %d мкм" % worst
                    msg = ("ноль поставлен, но на отводе датчик расходится с энкодером/расчётной на %d мкм — "
                           "похоже на масштаб датчика" % worst)
        elif result == "не удалось":
            failed, msg = True, "автокалибровка не удалась: %s" % self._cal_reason
        if result == "готово" and not failed and self._save_zero(None):
            if self._zero_lost:
                record(self.plate, "zero_restored", **after)
            self._zero_lost = self._zero_hold = False
            self._position_ready = True
        elif (self._cal_attempt or self._cal_unflag_pending or self._zero_lost
              or not self._cal_saved or result in ("не удалось", "готово")):
            self._zero_lost = self._zero_hold = True
            self._save_zero("hold")
            if result == "готово":
                result = "не удалось"
                failed, msg = True, "не удалось снять блокировку М1 на диске"
        else:
            self._save_zero(None)
        self._cal_failed, self._cal_fail_msg = failed, msg
        self._cal_result = result
        self._cal_active = False
        self._cal_phase = None
        self._cal_step = ""
        self._cal_emit = None
        diff = lambda d: None if not d else d["sensor"] - d["enc"]
        self._cal_last = {"ts": datetime.now().isoformat(timespec="seconds"), "result": result,
                          "diff_before": diff(before), "diff_after": diff(after)}
        log_event("microscope_fsm", "Автокалибровка закончена: " + result,
                  "warn" if failed else "info", {"before": before, "after": after, "after_first": self._cal_after1})
        return {"ts": self._cal_last["ts"], "trigger": self._cal_trigger, "result": result,
                "reason": self._cal_reason, "searches": self._cal_attempt,
                "before": before, "after": after, "after_first": self._cal_after1, "last": dict(self._cal_last),
                "trace": list(self._cal_trace), "retract_pos": self._retract_pos}

    def _cal_receipt(self, op):
        receipt = self._cal_receipts.get(op)
        if receipt is None:
            return not hasattr(self.plate, "_m1_receipts")  # синхронный симулятор без очереди
        return receipt.ok

    def _cal_abort(self, reason):
        self._cal_reason = reason
        self._emit_cmd1 = False
        if self._cal_attempt or self._cal_phase in ("retract", "after"):
            self._cal_stop_pending = self._cal_unflag_pending = True
            self._cal_anchor = None
        return self._cal_finish("не удалось")

    @staticmethod
    def _cal_gap(m, target):
        values = (*m.values(), target)
        return max(values) - min(values)

    def _cal_tick(self, pos1, pos_enc, pos1_ai):
        """Один такт процедуры калибровки. Возвращает итог (для журнала), когда закончили, иначе None."""
        if time.monotonic() > self._cal_deadline:
            return self._cal_abort("истекло время калибровки")
        self._cal_view = (pos1, pos_enc, pos1_ai)
        still = self._cal_track_still(pos1, pos_enc)
        # диагностика: раз в секунду — фаза, цель, три датчика, «стоит» (уйдёт в autocal_trace.log по окончании)
        self._cal_tn += 1
        if self._cal_tn % 10 == 1 and len(self._cal_trace) < 900:
            self._cal_trace.append("%ds\t%s\tsp=%s\tcalc=%s\tenc=%s\tsensor=%s\tstill=%s" % (
                self._cal_tn // 10, self._cal_phase, self.m1_sp, pos1, pos_enc, pos1_ai, int(still)))
        if self._cal_grace > 0:
            self._cal_grace -= 1
            return None
        ph = self._cal_phase
        if ph in ("retract_go", "slip_back", "slip_stop") or (ph == "after" and self._cal_already_back):
            result = self._cal_receipt("stop" if ph == "slip_stop" else "steps")
            if result is None:
                return None
            if not result:
                return self._cal_abort("плата не подтвердила команду остановки или снятия флага")
        if ph in ("unflag", "retract_go", "slip_stop", "slip_back") and not still:
            return None
        if ph == "move" and pos_enc is not None:
            self._cal_slip_buf.append(pos_enc)     # ряд энкодера для детектора буксования (только пока едем в «Поиске 0»)
        if not still and ph in ("pre", "after", "at_zero", "slip_retract"):
            self._cal_samples = []                 # замер только стоя: поехал — копим заново
        if ph == "pre":
            # замер ДО: на сколько разошлись датчик и энкодер (обычно на отводе) — видно, сколько уполз ноль
            self._cal_wait -= 1
            got = self._cal_measure(pos1, pos_enc, pos1_ai) if still else None
            if not self._cal_saved:
                return self._cal_abort("не удалось сохранить блокировку М1")
            if got:
                if not CAL_FAR_TOL_UM < self._retract_pos <= 5000:
                    return self._cal_abort("недопустимая позиция отвода М1")
                self._cal_before = got
                if got["calc"] <= CAL_FAR_TOL_UM and got["sensor"] <= CAL_SLIP_SENSOR_UM:
                    # При расчётном нуле прошивка дожимает стекло. Сначала подтвердить отвод.
                    self._cal_retry_zero = True
                    self._cal_go("unflag", "у стекла — сначала отвод перед поиском")
                else:
                    self._cal_go("find_zero", "«Поиск 0»")
            elif self._cal_wait <= 0:
                return self._cal_abort("нет устойчивых показаний перед поиском")
        elif ph == "find_zero":
            if not still or self._cal_attempt >= CAL_ATTEMPTS:
                return self._cal_abort("нет подтверждения остановки или исчерпан лимит поисков")
            self._cal_retry_zero = False
            self._cal_zero_first = None
            self._cal_already_back = False
            self._cal_encoder_offset = 0
            self._cal_after1 = None
            self._cal_anchor = None
            self._cal_slip_buf.clear()
            self._cal_attempt += 1
            self._cal_emit = ("find_zero",)
            self._cal_move_min = CAL_MOVE_MIN_TICKS
            self._cal_wait = self._cal_move_ticks()
            self._cal_go("move", "«Поиск 0» %d из %d — жду, пока мотор сам встанет" % (self._cal_attempt, CAL_ATTEMPTS))
        elif ph == "move":
            self._cal_wait -= 1
            if self._cal_move_min > 0:
                self._cal_move_min -= 1
            elif still:
                self._cal_remaining = self._cal_wait
                self._cal_wait = 60
                self._cal_go("at_zero", "проверяю ноль М1")
            elif slip_detected(self._cal_slip_buf, pos1_ai):
                self._cal_slips += 1
                swing = max(self._cal_slip_buf) - min(self._cal_slip_buf)
                log_event("microscope_fsm", "Автокалибровка: энкодер буксует у стекла (датчик %s, размах %d мкм) — Стоп М1 (%d)" %
                          (pos1_ai, swing, self._cal_slips), "warn", {"sensor": pos1_ai, "swing": swing, "slips": self._cal_slips})
                self._cal_emit = ("stop",)
                self._cal_slip_buf.clear()
                self._cal_go("slip_stop", "энкодер буксует — Стоп М1", grace=CAL_CMD_GAP_TICKS * 2)
            elif self._cal_wait <= 0:
                return self._cal_abort("мотор не встал за %d с" % (self._cal_move_ticks() // 10))
        elif ph == "at_zero":
            self._cal_wait -= 1
            if not still:
                # Поздний старт привода: не посылать вторую команду вслед первой.
                self._cal_wait = self._cal_remaining
                self._cal_go("move", "жду окончания хода М1")
                return None
            got = self._cal_measure(pos1, pos_enc, pos1_ai)
            if got:
                gap = self._cal_gap(got, 0)
                self._cal_trace.append("Ноль %d: %s, разброс %d мкм" % (self._cal_attempt, got, gap))
                if gap > CAL_FAR_TOL_UM and self._cal_zero_first is None:
                    self._cal_zero_first = got
                    self._cal_wait = 60
                    self._cal_go("at_zero", "перепроверяю ноль М1")
                else:
                    self._cal_retry_zero = gap > CAL_FAR_TOL_UM
                    # Прошивка обнулила энкодер раньше времени. Только для повторного поиска
                    # сверяем его ХОД от места остановки. Итоговый отвод всегда абсолютный.
                    if (self._cal_retry_zero and got["enc"] == 0
                            and CAL_FAR_TOL_UM < got["calc"] < min(1000, self._retract_pos - CAL_FAR_TOL_UM)
                            and abs(got["sensor"] - got["calc"]) <= CAL_FAR_TOL_UM
                            and self._cal_zero_first["enc"] == 0
                            and self._cal_zero_first["calc"] == got["calc"]
                            and abs(self._cal_zero_first["sensor"] - got["calc"]) <= CAL_FAR_TOL_UM):
                        self._cal_encoder_offset = got["calc"]
                    self._cal_already_back = (self._cal_retry_zero
                                              and self._cal_gap(got, self._retract_pos) <= CAL_FAR_TOL_UM)
                    self._cal_go("unflag", "проверка нуля завершена — отвожу")
            elif self._cal_wait <= 0:
                return self._cal_abort("нет устойчивого замера нуля")
        elif ph == "slip_stop":
            if self._cal_slips > CAL_SLIP_RETRIES or self._cal_attempt >= CAL_ATTEMPTS:
                # повтор тоже забуксовал — сами не лечим: «шаги 0», отвод в retract_pos и красная плашка (тревога в мониторинге)
                self._cal_fail("энкодер буксует у стекла (%d раза подряд) — Стоп М1, ноль не найден" % self._cal_slips)
            else:
                self._cal_emit = ("steps0",)            # стоп не снимает флаг «Поиска 0» — иначе отвод обнулит координаты в своей точке
                self._cal_go("slip_back", "энкодер буксует — отвожу на %d мкм" % CAL_SLIP_RETRACT_UM, grace=CAL_CMD_GAP_TICKS)
        elif ph == "slip_back":
            self.m1_sp = CAL_SLIP_RETRACT_UM
            self.m1_sp_old = CAL_SLIP_RETRACT_UM
            self._step_start = pos_enc
            self._cal_redrive = 0
            self._emit_cmd1 = True
            self._cal_wait = self._step_timeout_ticks + CAL_STILL_TICKS + CAL_MEASURE_TICKS
            self._cal_go("slip_retract", "энкодер буксует — отвожу на %d мкм" % CAL_SLIP_RETRACT_UM, grace=10)
        elif ph == "slip_retract":
            self.m1_sp = CAL_SLIP_RETRACT_UM
            self._cal_wait -= 1
            got = self._cal_measure(pos1, pos_enc, pos1_ai) if still else None
            if got and self._cal_gap(got, CAL_SLIP_RETRACT_UM) <= CAL_FAR_TOL_UM:
                self._cal_go("find_zero", "после буксования — «Поиск 0» ещё раз", grace=CAL_CMD_GAP_TICKS)
            elif self._cal_wait <= 0:
                return self._cal_abort("не подтверждён отвод после буксования")
            elif not self._reached_retract(pos_enc, CAL_SLIP_RETRACT_UM):
                self._cal_redrive += 1
                if self._cal_redrive >= REDRIVE_TICKS:
                    self._cal_redrive = 0
                    self._emit_cmd1 = True
        elif ph == "unflag":
            # «шаги 0»: мотор не едет, а висящий флаг «Поиска 0» снят — отвод не обнулит координаты в своей точке
            self._cal_emit = ("steps0",)
            if self._cal_already_back:
                # Команда поиска не сдвинула М1. Снова проверяем отвод без лишнего goto.
                self._cal_wait = 60
                self._cal_go("after", "проверяю исходную позицию", grace=CAL_CMD_GAP_TICKS)
            else:
                self._cal_go("retract_go", "отвожу в %d мкм" % self._retract_pos, grace=CAL_CMD_GAP_TICKS)
        elif ph == "retract_go":
            # отвод в retract_pos обычным путём (цель + повтор goto до доезда), движение снова разрешено
            self.m1_sp = self._retract_pos
            self.m1_sp_old = self._retract_pos             # без побочки блока 6 (клапан трубки и т.п.)
            self._step_start = pos_enc
            self._cal_redrive = 0
            self._emit_cmd1 = True
            self._cal_wait = self._step_timeout_ticks
            self._cal_go("retract", "отвожу в %d мкм" % self._retract_pos, grace=10)
        elif ph == "retract":
            self.m1_sp = self._retract_pos
            self._cal_wait -= 1
            travel = self._retract_pos - self._cal_encoder_offset
            arrived = (self._reached_retract(pos_enc, travel)
                       or (abs(pos1 - self._retract_pos) <= CAL_FAR_TOL_UM
                           and abs(pos1_ai - self._retract_pos) <= CAL_FAR_TOL_UM))
            if self._cal_wait <= 0 and not arrived:
                return self._cal_abort("истекло время отвода М1")
            if arrived:
                self._cal_wait = 60                        # замер на отводе — не дольше 6 с
                self._cal_go("after", "сверяю датчик с энкодером на отводе")
            else:
                # повтор goto до доезда (плата за один goto делает шаг). Свой счётчик: в mode 0
                # общий _redrive обнуляется каждый такт
                self._cal_redrive += 1
                if self._cal_redrive >= REDRIVE_TICKS:
                    self._cal_redrive = 0
                    self._emit_cmd1 = True
        elif ph == "after":
            self.m1_sp = self._retract_pos
            self._cal_wait -= 1
            got = self._cal_measure(pos1, pos_enc, pos1_ai) if still else None
            gap = self._far_gap(got) if got else None
            if got and self._cal_retry_zero and self._cal_encoder_offset:
                gap = self._far_gap(dict(got, enc=got["enc"] + self._cal_encoder_offset))
            if got and not self._cal_reason and gap > CAL_FAR_TOL_UM:
                if self._cal_after1 is None:
                    # замер мог попасть на неустоявшийся датчик — меряем ещё раз через CAL_RECHECK_TICKS
                    self._cal_after1 = got
                    log_event("microscope_fsm", "Автокалибровка: на отводе датчик расходится на %d мкм — перемеряю" % gap,
                              "warn", got)
                    self._cal_wait = CAL_RECHECK_TICKS + 60
                    self._cal_go("after", "на отводе расхождение %d мкм — перемеряю" % gap, grace=CAL_RECHECK_TICKS)
                else:
                    self._cal_after = got
                    return self._cal_abort("не подтверждён отвод М1, расхождение %d мкм" % gap)
            elif got and self._cal_retry_zero and not self._cal_reason:
                self._cal_after = got
                if self._cal_attempt >= CAL_ATTEMPTS:
                    return self._cal_abort("ноль М1 не подтверждён за %d попытки" % self._cal_attempt)
                log_event("microscope_fsm", "Ноль не сошёлся, отвод подтверждён — повтор поиска", "warn", got)
                self._cal_go("find_zero", "повтор после подтверждённого отвода", grace=CAL_CMD_GAP_TICKS)
            elif got or self._cal_wait <= 0:
                self._cal_after = got or self._cal_after1
                if not got:
                    return self._cal_abort("нет устойчивых данных датчика/энкодера на отводе")
                if not self._cal_reason:
                    self._cal_ok = True
                    self._varka_count = 0
                    self._cal_varka_reset = True
                    log_event("microscope_fsm", "Автокалибровка: на отводе датчик, энкодер и расчётная сошлись", "success", got)
                return self._cal_finish("готово" if self._cal_ok else "не удалось")
        return None

    def _far_gap(self, m):
        return self._cal_gap(m, self._retract_pos)

    def clear_autocal_fail(self):
        """Сбросить красную плашку автокалибровки (кнопка на странице). Итог и журнал не трогаем."""
        with self._lock:
            had = self._cal_failed
            self._cal_failed, self._cal_fail_msg = False, ""
            return {"status": "ok", "was_failed": had}

    def _cal_send(self, what):
        """Команда калибровки на плату (ВНЕ лока). Движение — только с разрешением мотора."""
        p, op = self.plate, what[0]
        if op == "find_zero":
            p.motor_enable(1, True)
            p.motor_find_zero(1)
        elif op == "steps0":
            self._cal_receipts["steps"] = p.motor_steps(1, 0)
        elif op == "stop":
            self._cal_receipts["stop"] = p.motor_stop(1)

    def _enter_manual_locked(self):
        """Вернуть РУЧНОЙ режим (под локом) — зеркало set_manual(True): автомат не пишет плату, залипшие команды погашены,
        уставки зафиксированы на текущих. Нужен, когда калибровку, запущенную из ручного, довели до конца."""
        self.manual = True
        if self._zero_file is not None:
            self._position_ready = False
            self._position_window.clear()
        self.sw0 = False
        self.mode = 0
        self.cmd = self.cmd_old
        self.cmd1 = 0
        self.cmd2 = 0
        self._emit_cmd1 = False
        self._emit_cmd2 = False
        self.cw0 = False
        self.cw1 = False
        self.m1_sp_old = self.m1_sp
        self.m2_sp_old = self.m2_sp

    def reset_cycle(self):
        """Кнопка «Сброс»: прервать цикл — в Ожидание, закрыть клапаны, погасить повтор
        (мотор перестаёт получать goto и останавливается). Ручной режим/запрет не трогаем."""
        with self._lock:
            self._cancel_zero_recovery()
            self.mode = 0
            self.t = 0
            self.cycle_t = 0
            self._redrive = 0
            self._dwell_left = 0
            self.cw0 = False
            self.cw1 = False
        return {"status": "reset"}

    def skip_step(self):
        """Кнопка «Вперёд»: перепрыгнуть на следующий шаг цикла (отладка).
        В ручном режиме/запрете — игнор."""
        with self._lock:
            if self.manual or self.sw3 or self._cal_active or self._zero_lost or not self._position_ready:
                return {"status": "blocked"}
            nxt = {0: 20, 20: 21, 21: 22, 22: 23, 23: 24, 24: 0}.get(self.mode, 20)
            self.mode = nxt
            self.t = 0
            self._redrive = 0
            self._shot_t = 0
            if nxt == 23:
                # вход в выдержку через «Вперёд» — как обычный вход mode 22->23:
                # взводим выдержку и первый скрин сразу (видео при пробе не пишем — только фото)
                self._dwell_left = self._dwell_sec * 10
                self._cv_release = False; self._cv_done = 0
                self._photo_request = True
            return {"status": "skipped", "mode": nxt}

    def set_manual(self, on):
        """Ручной режим: при True автомат перестаёт писать плату (пультом управляет человек).
        Снимает циклический режим и сбрасывает состояние цикла в БЕЗОПАСНОЕ — чтобы после выхода
        из ручного мотор не «доехал» к старой уставке и не сработала подвисшая команда ВУ."""
        with self._lock:
            self._cancel_zero_recovery()
            self.manual = bool(on)
            if on and self._zero_file is not None:
                self._position_ready = False
                self._position_window.clear()
            if on:
                self.sw0 = False
                self.mode = 0
                self.cmd = self.cmd_old       # погасить возможный фронт команды ВУ
                self.cmd1 = 0
                self.cmd2 = 0
                self._emit_cmd1 = False
                self._emit_cmd2 = False
                self.cw0 = False
                self.cw1 = False
                # зафиксировать уставки на «уже выполнено», чтобы авто не двигало моторы при выходе
                self.m1_sp_old = self.m1_sp
                self.m2_sp_old = self.m2_sp

    def set_m1_target(self, um):
        """Ручная цель позиции М1 (мкм). Формирование команды в автомате доедет мотор туда."""
        with self._lock:
            self.m1_sp = int(um)

    def set_m2_target(self, um):
        with self._lock:
            self.m2_sp = int(um)

    def set_movement_inhibit(self, on):
        """Наш «Стоп движения» = SW.3. При True запрещаем движение и требуем немедленной
        остановки (цель моторов = текущая позиция), т.к. плата движется к последней уставке."""
        with self._lock:
            self._cancel_zero_recovery()
            self.sw3 = bool(on)
            if on:
                self._halt = True

    # ---------- снимок состояния (для UI) ----------

    @property
    def state(self):
        with self._lock:
            m = self.mode
            # сколько секунд до таймаута текущего шага движения (чтобы было видно: идёт отсчёт,
            # а не зависло). Только для шагов, где крутится таймер шага self.t.
            step_left = (max(0, self._step_timeout_ticks - self.t) // 10) if m in (20, 22, 24) else None
            # человекочитаемая подпись текущего действия (для вкладки «Цикл»)
            if self._fault:
                label = "⚠ АВАРИЯ: %s" % self._fault_msg       # рядом кнопка «Сбросить аварию»
            elif self._cal_active:
                # калибровка идёт в автомате (mode=0) — что делает алгоритм и живые цифры (видно, почему не сходится)
                num = lambda v: "—" if v is None else "%d" % round(v)
                c, e, s = self._cal_view
                label = "Автокалибровка нуля: %s · энкодер %s · расчётная %s · датчик %s" % (
                    self._cal_step, num(e), num(c), num(s))
            elif m in (20, 22, 24) and self._settle > 0:
                # приехал, идёт пауза осадки датчика (сравнить энкодер/аналог в статике)
                left = (max(0, self._settle_limit - self._settle) + 9) // 10
                label = ("Приехал — жду %d с (осадка у стекла)" if m == 22 else "Приехал — жду %d с (осадка датчика)") % max(1, left)
            elif m == 20:
                label = "Отвожу в %d мкм · таймаут %d с" % (self._retract_pos, step_left)
            elif m == 21:
                if self.t <= self._pre_wash() * 10:
                    left = max(0, self._pre_wash() * 10 - self.t) // 10
                    label = ("Промывка стекла+трубки: осталось %d с" if self._glass_wash_now
                             else "Промывка трубки (стекло — не в этой пробе): осталось %d с") % left
                else:
                    left = max(0, (self._pre_wash() + self._post_wash()) * 10 - self.t + 9) // 10
                    label = "Пауза после промывки: %d с" % max(1, left)
            elif m == 22:
                label = "Подвожу к %d мкм (по СВ %.1f) · таймаут %d с" % (self.m1_sp, self.sv, step_left)
            elif m == 23 and self._cv_dwell:
                label = "Проба · CV: разобрано кадров %d из %d (страховка %d с)" % (
                    self._cv_done, self._cv_need(),
                    max(0, self._cv_timeout_sec * 10 - self.t) // 10)
            elif m == 23:
                label = "Проба · выдержка: осталось %d с (скрин каждые %d с)" % (
                    max(0, self._dwell_left) // 10, self._shot_interval_sec)
            elif m == 24:
                label = "Возврат в %d мкм" % self._retract_pos
            else:
                # Ожидание — поясняем ЧЕГО ждём (чтобы было видно, продолжится ли авто-цикл)
                stage_in = self._ignore_stage or self._stage_in()
                if self.manual:
                    label = "Ручной режим — авто-цикл не идёт"
                elif not self.sw0:
                    label = "Ожидание — «Автомат» выключен"
                elif self._zero_lost:
                    label = ("Ноль М1 не подтверждён — нужна автокалибровка" if self._zero_hold
                             else "Ноль М1 потерян — ожидаю условия для восстановления")
                elif not self._position_ready:
                    label = "Проверяю показания М1"
                elif not stage_in:
                    label = "Ожидание — варка не идёт (стадия %d, нужно 3–9 или 20)" % self.stage
                elif self._trigger_mode == "sv":
                    if self._last_sv_shot is None:
                        label = "Ожидание — жду СВ в диапазоне %g–%g (сейчас %.1f)" % (
                            self._sv_from, self._sv_to, self.sv)
                    else:
                        label = "Ожидание — жду ±1 от %.1f (сейчас %.1f)" % (
                            self._last_sv_shot, self.sv)
                elif self._trigger_mode == "cv" and self._cv_dwell:
                    if self._cv_busy:
                        label = "Ожидание — CV разбирает прошлую пробу"
                    elif not self._range_ok():
                        label = "Ожидание — CV: жду СВ в диапазоне %g–%g (сейчас %.1f)" % (
                            self._sv_from, self._sv_to, self.sv)
                    else:
                        wait = self._cv_gap() if self._cv_last_ok else self._pause_eff()
                        left = max(0, wait * 10 - self.cycle_t) // 10
                        label = "Ожидание — CV готов, след. проба через %d с" % left
                else:
                    left = max(0, self._pause_eff() * 10 - self.cycle_t) // 10
                    label = "Ожидание — след. проба через %d с" % left
            return {
                "mode": m,
                "step": STEP_NAMES.get(m, str(m)),
                "label": label,
                "target": self.m1_sp if m in (20, 22, 24) else None,
                "pre_wash_left_s": max(0, self._pre_wash() * 10 - self.t) // 10 if m == 21 else None,
                "dwell_left_s": max(0, self._dwell_left) // 10 if m == 23 else None,
                "step_timeout_left_s": step_left,   # тикающий отсчёт до таймаута шага движения
                "zero_lost": self._zero_lost,
                "fault": self._fault,
                "fault_msg": self._fault_msg,
                "m1_timeouts": self._m1_timeouts,              # таймаутов М1 подряд сейчас (Авария на m1_timeouts_limit)
                "m1_timeouts_limit": self._m1_timeout_limit,
                "autocal": {
                    "enabled": self._ac_enabled,
                    "every_n": self._ac_every_n,
                    "sensor_lo": self._ac_sensor_lo,
                    "sensor_hi": self._ac_sensor_hi,
                    "timeout_sec": self._ac_timeout_s,
                    "count": self._varka_count,
                    "active": self._cal_active,
                    "phase": self._cal_phase,
                    "step": self._cal_step,
                    "attempt": self._cal_attempt,
                    "attempts": CAL_ATTEMPTS,
                    "failed": self._cal_failed,
                    "fail_msg": self._cal_fail_msg,
                    "result": self._cal_result,
                    "last": self._cal_last,
                },
                "cyclic": self.sw0,
                "inhibit": self.sw3,
                "manual": self.manual,
                "valve_tube": self.cw0,
                "valve_glass": self.cw1,
                "cmd1": self.cmd1,
                "cmd2": self.cmd2,
                "m1_sp": self.m1_sp,
                "m2_sp": self.m2_sp,
                "led_bright": self.led_bright,
                "led_on": self.led_on,
                "sv": self.sv,
                "stage": self.stage,
                "u": self.u,
                # авто-цикл разрешён по стадии (3..9) ИЛИ включено «варить без стадии».
                "stage_ok": self._ignore_stage or self._stage_in(),
                "hw_idle": self._hw_idle() and not self._brewing(),   # ежечасная промывка сейчас разрешена (варки не было час)
                "last_sv_shot": self._last_sv_shot,   # на каком целом СВ взяли последнюю пробу (режим sv)
                "manual_confirm": self._manual_confirm,   # варка началась, а мы в ручном — спросить оператора
                "cycle_params": {
                    "retract_pos": self._retract_pos,
                    "pre_wash_sec": self._pre_wash_sec,
                    "dwell_sec": self._dwell_sec,
                    "shot_interval_sec": self._shot_interval_sec,
                    "pause_sec": self._pause_sec,
                    "pause_capped": self._pause_eff() < self._pause_sec,
                    "trigger_mode": self._trigger_mode,
                    "arrive_sensor": self._arrive_sensor,
                    "sv_from": self._sv_from,
                    "sv_to": self._sv_to,
                    "ignore_stage": self._ignore_stage,
                    "cv_dwell": self._cv_dwell,
                    "cv_frames": self._cv_frames,
                    "cv_gap_sec": self._cv_gap_sec,
                },
            }

    # ---------- жизненный цикл ----------

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="micro-fsm", daemon=True)
        self._thread.start()
        log_event("microscope_fsm", "Автомат микроскопа запущен", "info")

    def stop(self):
        self._running = False
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        log_event("microscope_fsm", "Автомат микроскопа остановлен", "info")

    def _loop(self):
        while self._running:
            start = time.time()
            try:
                self.tick()
            except Exception as e:
                log_event("microscope_fsm", "Ошибка такта автомата", "error", {"error": str(e)})
            elapsed = time.time() - start
            if elapsed < self._period:
                time.sleep(self._period - elapsed)

    # ---------- один такт автомата (перенос ST) ----------

    def tick(self):
        telem = self.plate.telemetry
        pos1 = telem.get("pos1")
        pos1_ai = telem.get("pos1_ai")
        # ЭНКОДЕР (рег.1285) — после доработки прошивки он надёжный, доезд цикла ведём по нему,
        # а не по расчётной 1274 (pos1). Fallback на расчётную, если энкодер не пришёл.
        pos_enc = telem.get("pos1_enc")
        if pos_enc is None:
            pos_enc = pos1
        # датчик для ЛОГИКИ доезда — в масштабе задания/расчётной позиции (телеметрию для показа
        # не трогаем, JS сам умножает). Одна точка: дальше по tick pos1_ai уже приведён.
        if pos1_ai is not None:
            pos1_ai = pos1_ai * self._sensor_scale
        # ПОЗИЦИЯ ДЛЯ ПРИХОДА — по выбранному датчику (вкладка «Цикл»). Нет значения от выбранного
        # датчика — берём энкодер, чтобы цикл не встал. pos_enc ниже остаётся энкодером (для доводки).
        sel = self._arrive_sensor
        pos_sel = pos1 if sel == "calc" else (pos1_ai if sel == "ai" else pos_enc)
        if pos_sel is None:
            pos_sel = pos_enc
        connected = self.plate.status.get("connected", False)

        # защита от убегания М1 — первой, до любой логики: работает всегда (авто, ручной, калибровка)
        valid, fresh = self._zero_lost_check(
            (pos1, telem.get("pos1_enc"), pos1_ai), telem.get("_sample_time"), connected)
        self._overtravel_guard(pos1, pos_enc, pos1_ai)
        self._zero_guard(pos1, pos_enc)
        record(self.plate, "fsm", sample_time=telem.get("_sample_time"), connected=connected,
               mode=self.mode, stage=self.stage, sv=self.sv, target_um=self.m1_sp, manual=self.manual,
               cyclic=self.sw0, inhibit=self.sw3, fault=self._fault, zero_lost=self._zero_lost,
               autocal=self._cal_phase, redrive=self._redrive, in_range=self._in_range,
               calc_um=pos1, enc_um=pos_enc, sensor_um=pos1_ai)

        with self._lock:
            self._zero_recovery_tick((pos1, telem.get("pos1_enc"), pos1_ai), telem.get("_sample_time"), connected)
            # 0) подтверждение перехода из ручного: фронт входа стадии в рабочую зону (3..9),
            # пока стоит Ручной режим -> просим оператора подтвердить переход в Автомат.
            # Флаг держится, пока не подтвердят/отклонят или стадия не выйдет из зоны.
            stage_in = self._stage_in()
            if stage_in and not self._stage_prev_in and self.manual:
                self._manual_confirm = True
            if not stage_in:
                self._manual_confirm = False
            self._stage_prev_in = stage_in

            # 0.5) АВТОКАЛИБРОВКА нуля М1 (см. CAL_* вверху и _cal_tick): фронт входа в стадию 11 (пропарка) ->
            # счётчик варок +1; дошёл до every_n -> калибруем на этой пропарке, как только автомат свободен
            # (не Ручной, проба не идёт, нет «Стоп движения», есть связь). Ход пишем в инфо-строку.
            varka_persist = None   # не None -> сохранить счётчик варок (вне лока, через колбэк)
            cal_done = None        # не None -> итог калибровки (журнал вне лока, через колбэк)
            stage11 = (self.stage == 11)
            if self._stage_seen:
                if stage11 and not self._stage11_prev:
                    self._varka_count += 1
                    varka_persist = self._varka_count
                    self._ac_armed = True
                if not stage11:
                    self._ac_armed = False
                self._stage11_prev = stage11
            recovery = (self._zero_lost and not self._zero_hold and self.sw0 and self._stage_seen
                        and (stage11 or self._stage_in()))
            scheduled = (not self._zero_lost and self._ac_armed and self._ac_enabled
                         and self._varka_count >= self._ac_every_n)
            if ((recovery or scheduled) and fresh and not self._cal_active and not self.manual
                    and self.mode == 0 and not self.sw3 and not self._fault and not self._ot_active
                    and not self._cv_busy and not self._cal_unflag_pending and not any(self._unflag.values()) and not self._halt):
                self._ac_armed = False
                self._cal_begin("восстановление М1" if recovery else "пропарка")
                log_event("microscope_fsm", "Автокалибровка: старт — " + self._cal_trigger, "info")

            # калибровка идёт только в автомате, без «Стоп движения» и со связью — иначе прерываем. «Поиск 0» мог
            # остаться в прошивке с флагом — снимаем его «шагами 0», когда плата снова доступна
            if self._cal_active:
                why = ("ручной" if self.manual else "стоп движения" if self.sw3
                       else "нет связи" if not connected else "перезапуск платы" if self._cal_interrupted
                       else "защита хода М1" if self._ot_active or self._fault
                       else "нет свежих показаний М1" if not valid else None)
                if why:
                    if why == "ручной":
                        self._cal_return_manual = False   # человек сам ушёл в ручной; при обрыве по связи/стопу ручной вернём ниже, а не оставим «Автомат» без цикла
                    if self._cal_attempt or self._cal_phase in ("retract", "after"):
                        self._cal_stop_pending = self._cal_unflag_pending = True
                        self._cal_anchor = None
                    log_event("microscope_fsm", "Автокалибровка прервана: " + why, "warn")
                    if why == "нет свежих показаний М1":
                        self._cal_reason = "нет свежих показаний датчика или энкодера М1"
                        cal_done = self._cal_finish("не удалось")
                    else:
                        cal_done = self._cal_finish("прервано (%s)" % why)

            if self._cal_active and fresh:
                cal_done = self._cal_tick(pos1, pos_enc, pos1_ai)
            if self._cal_varka_reset:
                self._cal_varka_reset = False
                varka_persist = 0

            # калибровка, запущенная кнопкой из ручного режима, закончилась — вернуть ручной
            if self._cal_return_manual and not self._cal_active:
                self._cal_return_manual = False
                self._enter_manual_locked()
                log_event("microscope_fsm", "Автокалибровка закончена — возвращён ручной режим", "info")

            # 1) авто-цикл: гоняем пробу, пока включён «Автомат» (sw0) И стадия варки в рабочем
            # диапазоне 3..9 (общее разрешение). ВНУТРИ — повторяемость по trigger_mode:
            #   "time" — новая проба через _pause_sec (cycle_t капает только в простое);
            #   "sv"   — новая проба на каждом ЦЕЛОМ СВ в [sv_from..sv_to] по мере роста СВ.
            #   "cv"   — новая проба, как только CV разобрал и сохранил прошлую (+ защитная пауза),
            #            и только при СВ в [sv_from..sv_to].
            # Стадия вне диапазона -> ничего не капает, новый цикл не стартует (уже идущий доводим),
            # счётчик СВ сбрасываем (новая варка снимет заново с sv_from).
            stage_ok = self._ignore_stage or self._stage_in()
            if self.sw0 and stage_ok and not self._cal_active and not self._zero_lost and self._position_ready and self._zg_recovery_target is None:   # калибровка или потерян ноль — цикл не стартуем
                if self.mode == 0:
                    if self._trigger_mode == "sv":
                        # запоминаем ТОЧНОЕ СВ на старте цикла и снимаем следующую пробу, когда
                        # СВ отклонилось от него на >=1 в ЛЮБУЮ сторону (рост или падение —
                        # напр. 87.0 -> 86.0). Не по целым: разница считается от точки запуска.
                        if (self._range_ok()
                                and (self._last_sv_shot is None
                                     or abs(self.sv - self._last_sv_shot) >= 1.0)):
                            self._last_sv_shot = self.sv   # точка отсчёта = СВ на старте пробы
                            self.mode = 20
                            self.t = 0
                            self.cycle_t = 0
                    elif self._trigger_mode == "cv" and self._cv_dwell:
                        # по готовности CV: ждём, пока сервис разберёт и сохранит прошлую пробу
                        # (_cv_busy), затем защитную паузу _cv_gap_sec. Прошлая проба не удалась
                        # (нет кадров/таймаут) → обычная пауза pause_sec, чтобы не гонять механику
                        # впустую. CV выключен → ветка ниже (как "time").
                        # + диапазон СВ [sv_from..sv_to]: пока СВ ниже (кристаллов ещё нет) или выше —
                        # проб не берём, отсчёт паузы не идёт (как в триггере «по СВ»)
                        if not self._cv_busy and self._range_ok():
                            self.cycle_t += 1
                            wait = self._cv_gap() if self._cv_last_ok else self._pause_eff()
                            if self.cycle_t > wait * 10:
                                self.mode = 20
                                self.t = 0
                                self.cycle_t = 0
                    else:
                        self.cycle_t += 1
                        if self.cycle_t > self._pause_eff() * 10:
                            self.mode = 20               # авто-цикл гонит последовательность пробы
                            self.t = 0
                            self.cycle_t = 0
            else:
                self.cycle_t = 0
                self._last_sv_shot = None
                self._range_latched = False
            if self.mode == 20:
                self._range_latched = True

            # 2) обратный отсчёт промывки стекла (как ST)
            if self.u > 0:
                self.u -= 1
            if self.u == 1:
                self.cw1 = False

            # 3) ЕЖЕЧАСНАЯ промывка от засахаривания (только в простое mode 0, чтобы не мешать пробе, и ТОЛЬКО когда варки
            # не было целый час — пока варка идёт, хватает обычной промывки пробы). Раз в час на минуте hw_minute:
            # открыть ОБА клапана на ~5 с.
            if self._brewing():
                self._last_brew_t = time.monotonic()
            if self._hw_enabled and self.mode == 0 and self._hw_idle():
                now = datetime.now()
                if now.minute == self._hw_minute and self._hw_on <= now.second < self._hw_off:
                    self.cw0 = True
                    self.cw1 = True
                elif now.minute == self._hw_minute and now.second >= self._hw_off:
                    self.cw0 = False
                    self.cw1 = False

            # 4) команда с ВУ (по фронту cmd<>cmd_old). ИМПУЛЬСНАЯ: после обработки
            # сбрасываем cmd/cmd_old в 0, иначе повторная та же команда (напр. cmd=100
            # «запустить цикл») не даёт фронта и не срабатывает второй раз.
            if self.cmd != self.cmd_old:
                c = self.cmd // 100
                if c in (1, 2, 4) and self._zg_recovery_target is not None:
                    pass
                elif c in (1, 2) and (self._cal_active or self._zero_lost or not self._position_ready):
                    pass                               # идёт автокалибровка — М1 занят, пробу/отвод не начинаем
                elif c == 1:
                    self.mode = 20                     # «Взять пробу» / произвести цикл
                elif c == 2:
                    self.m1_sp = self.SP[0]            # отвести на 40 мм
                elif c == 3:
                    self.cw1 = True                    # промыть стекло
                    self.u = int(self.SP[50]) // 100
                elif c == 4:
                    self.sw0 = not self.sw0            # переключить циклический режим
                self.cmd = 0                           # команда потреблена
                self.cmd_old = 0

            # 5) НОВЫЙ цикл пробы (шаги 20→21→22→23→24). Доезд = энкодер у цели + мотор остановился.
            if self.mode == 0:
                self._redrive = 0; self._in_range = 0
            elif self.mode == 20:
                # отвод в retract_pos (напр. 20000 мкм)
                self.m1_sp = self._retract_pos
                if self.t == 0:
                    self._step_start = pos_sel     # запомнить старт шага (направление отвода)
                    self._settle = 0
                self.t += 1
                # отвод: стоп СРАЗУ, как выбранный датчик перешёл черту retract_pos (не ждём выдержки)
                if self._reached_retract(pos_sel, self._retract_pos) or self.t > self._step_timeout_ticks:
                    if self._settle_wait():        # приехал → пауза settle (осадка датчика) → дальше
                        timed_out = not self._reached_retract(pos_sel, self._retract_pos)
                        self._note_positions("отвод", self._retract_pos, pos1, pos_enc, pos1_ai, timed_out)
                        self.t = 0
                        if not self._m1_timeout_check("отвод", timed_out):
                            self.mode = 21
                else:
                    self._redrive_goto()           # повторяем goto до доезда (как ручная «Идти»)
            elif self.mode == 21:
                # промывка стекла + трубки перед пробой (pre_wash_sec), затем ПАУЗА
                # post_wash_pause_sec с закрытыми клапанами (стекло стекло/успокоилось) -> подвод
                self._redrive = 0; self._in_range = 0
                if self.t == 0:                        # вход в шаг: стекло промываем раз в N проб (1-я проба — с промывкой)
                    n = self._glass_wash_every
                    self._glass_wash_now = n > 0 and self._probe_n % n == 0
                    self._probe_n += 1
                self.t += 1
                if self.t <= self._pre_wash() * 10:
                    self.cw0 = True                    # трубка — каждую пробу
                    self.cw1 = self._glass_wash_now    # стекло — раз в N проб
                else:
                    self.cw0 = False                   # промывка кончилась — пауза перед подводом
                    self.cw1 = False
                if self.t > (self._pre_wash() + self._post_wash()) * 10:
                    self.t = 0
                    self.mode = 22
            elif self.mode == 22:
                # подвод к зазору по СВ (таблица SVSP); клапан трубки ОТКРЫТ на подводе.
                # По той же строке выбираем фокус М2 (FOCUS[i]) — на разных СВ фокус сбит.
                self.m1_sp = self.SP[1]                # по умолчанию SP[1]
                self._m1_row = 1
                focus = 0
                for i in range(1, 50):
                    if self.sv >= self.SVSP[i] and self.SVSP[i] > 0.0:
                        self.m1_sp = self.SP[i]
                        self._m1_row = i
                        focus = self.FOCUS[i] if i < len(self.FOCUS) else 0
                # фокус применяем, если он ВКЛЮЧЁН галочкой. Значение 0 — валидная позиция
                # (новый ноль после set_zero): М2 притянется к 0, а не «не трогать».
                if not self._ignore_focus:
                    self.m2_sp = focus
                self.cw0 = True                        # промывка трубки открыта на подводе
                if self.t == 0:
                    self._settle = 0
                    self._ai_hist.clear()
                self.t += 1
                # аналог подвода «болтается» — для записи в пробу копим 3 замера через 0,5 с (берём среднее)
                if pos1_ai is not None and self.t % AI_HIST_EVERY_TICKS == 0:
                    self._ai_hist.append(pos1_ai)
                # доезд по ВЫБРАННОМУ датчику (довод делает прошивка): аналог — по |датчик − цель|,
                # энкодер/расчётная — ±допуск (+ страховка «аналог у стекла»)
                arrived = self._reached_hold(pos1_ai, pos_sel, self.m1_sp,
                                             prefer_ai=(sel == "ai" and pos1_ai is not None))
                if arrived or self.t > self._step_timeout_ticks:
                    self.cw0 = False                   # по приходу к стеклу — закрыть трубку
                    if self._settle_wait(self._glass_settle_ticks):   # приехал → осадка у стекла (потёки гаснут) → выдержка
                        self._note_positions("подвод", self.m1_sp, pos1, pos_enc, pos1_ai, not arrived)
                        self.t = 0
                        if not self._m1_timeout_check("подвод", not arrived):
                            self._dwell_left = self._dwell_sec * 10
                            self._shot_t = 0
                            self._cv_release = False; self._cv_done = 0
                            self._photo_request = True     # первый скрин сразу у стекла (видео не пишем)
                            self.mode = 23
                else:
                    self._redrive_goto()               # повторяем goto до доезда
            elif self.mode == 23 and self._cv_dwell:
                # выдержка ПО CV: кадры берёт сервис по готовности обработки (кадр → разбор →
                # следующий); отводим, когда он разобрал нужное число кадров (cv_release), либо
                # по страховочному таймауту, если CV завис. Скрины по таймеру тут не запрашиваем.
                self._redrive = 0; self._in_range = 0
                self.t += 1
                timed_out = self.t > self._cv_timeout_sec * 10
                if self._cv_release or timed_out:
                    if not self._cv_release:
                        self._cv_last_ok = False
                        log_event("microscope_fsm", "Проба по CV: таймаут выдержки — отвод без "
                                  "сигнала от CV", "warn",
                                  {"timeout_sec": self._cv_timeout_sec, "frames_done": self._cv_done})
                    self.t = 0
                    self.mode = 24
            elif self.mode == 23:
                # выдержка пробы: серия скринов каждые shot_interval_sec + пишется видео
                self._redrive = 0; self._in_range = 0
                self.t += 1
                self._shot_t += 1
                if self._shot_t >= self._shot_interval_sec * 10:
                    self._shot_t = 0
                    self._photo_request = True
                self._dwell_left -= 1
                if self._dwell_left <= 0:
                    self.t = 0
                    self.mode = 24
                    self._sample_done_request = True   # серия скринов снята → сигнал CV-анализа
            elif self.mode == 24:
                # возврат в retract_pos
                self.m1_sp = self._retract_pos
                if self.t == 0:
                    self._step_start = pos_sel     # запомнить старт шага (направление возврата)
                    self._settle = 0
                self.t += 1
                # возврат: стоп СРАЗУ, как выбранный датчик перешёл черту retract_pos
                if self._reached_retract(pos_sel, self._retract_pos) or self.t > self._step_timeout_ticks:
                    if self._settle_wait():        # приехал → пауза settle (осадка датчика) → дальше
                        self.t = 0
                        self.mode = 0
                        self._m1_timeout_check("возврат", not self._reached_retract(pos_sel, self._retract_pos))
                else:
                    self._redrive_goto()               # повторяем goto до доезда

            # 6) формирование команды мотору М1 (тайминги как ST: 200мс -> 3с)
            if self.m1_sp != self.m1_sp_old and self.cmd1 == 0 and not self.sw1 and not self.sw2:
                if self.m1_sp < self.m1_sp_old:        # движение назад -> вкл клапан трубки
                    self.cw0 = True
                self.t1 += 1
                if self.t1 > 2:                        # ждём 200мс, потом команда
                    self.cmd1 = CMD_SET_SP1
                    self._emit_cmd1 = True             # послать команду на плату один раз
                    record(self.plate, "goto_intent", cause="target_change", mode=self.mode,
                           target_um=self.m1_sp, previous_um=self.m1_sp_old)
                    self.t1 = 0
                    self.m1_sp_old = self.m1_sp
            if self.cmd1 > 0:
                self.t1 += 1
                if self.t1 > 30:                       # 3с -> сброс cmd и выкл клапан
                    # НО в подводе (mode 22) трубка должна оставаться открытой до приезда —
                    # её закрывает сам шаг 22 по доезду; здесь не гасим, иначе мигает.
                    if self.cmd1 == CMD_SET_SP1 and self.mode != 22:
                        self.cw0 = False
                    self.cmd1 = 0
                    self.t1 = 0

            # 6b) формирование команды мотору М2 (фокус)
            if self.m2_sp != self.m2_sp_old:
                self.t2 += 1
                if self.t2 > 2:
                    self.cmd2 = CMD_SET_SP2
                    self._emit_cmd2 = True
                    self.t2 = 0
                    self.m2_sp_old = self.m2_sp
            if self.cmd2 > 0:
                self.t2 += 1
                if self.t2 > 2:
                    self.cmd2 = 0
                    self.t2 = 0

            # 7) сбор выходов; аварийный стоп срабатывает один раз по фронту SW.3
            out = self._collect_outputs()
            halt = self._halt and self.sw3
            if halt:
                self._halt = False
            manual = self.manual
            emit_cmd1 = self._emit_cmd1; self._emit_cmd1 = False
            emit_cmd2 = self._emit_cmd2; self._emit_cmd2 = False
            photo_request = self._photo_request; self._photo_request = False
            video_request = self._video_request; self._video_request = 0
            sample_done = self._sample_done_request; self._sample_done_request = False
            pos_rec = self._pp_emit; self._pp_emit = None
            cal_emit = self._cal_emit; self._cal_emit = None
            # на отводе после калибровки движение пишем обычным путём (цель + goto), поэтому «калибровка рулит сама» — только до него
            cal_owns = self._cal_active and self._cal_phase not in ("retract", "slip_retract")
            # «шаги 0» после стопа: отсчёт идёт, а последний тик ждёт связи
            unflag = []
            clear_cal = False
            if self._cal_clearing:
                cleared = self._cal_receipt("steps")
                if cleared is not None:
                    self._cal_clearing = self._cal_unflag_pending = False
                    if not cleared:
                        self._raise_fault("плата не подтвердила снятие флага поиска М1")
            stop_result = self._cal_receipt("stop") if self._cal_unflag_pending else True
            if self._cal_unflag_pending and stop_result is False and self._cal_stop_tries < 3:
                self._cal_stop_pending = True
            stop_cal = self._cal_stop_pending and connected
            if stop_cal:
                self._cal_stop_tries += 1
                self._cal_stop_pending = False
                self._cal_anchor = None
            elif self._cal_unflag_pending and stop_result is False and self._cal_stop_tries == 3:
                self._cal_stop_tries += 1
                self._raise_fault("плата не подтвердила Стоп М1")
            elif (self._cal_unflag_pending and not self._cal_clearing and stop_result is True
                  and fresh and self._cal_track_still(pos1, pos_enc)):
                self._cal_clearing = clear_cal = True
                self._unflag[1] = 0
            for m in (1, 2):
                if m == 1 and self._cal_unflag_pending:
                    continue
                if self._unflag[m] > 1 or (self._unflag[m] == 1 and connected):
                    self._unflag[m] -= 1
                    if self._unflag[m] == 0:
                        unflag.append(m)

        pos2 = telem.get("pos2")

        # режим автомата изменился (или это первый такт после запуска) — в журнал режима: по нему видно, когда «Автомат» был выключен
        mode_now = self.mode_state()
        if mode_now != self._mode_prev:
            first, self._mode_prev = self._mode_prev is None, mode_now
            if self.on_mode_change:
                try:
                    self.on_mode_change(mode_now, self.stage if self._stage_seen else None, first)
                except Exception as e:
                    log_event("microscope_fsm", "Ошибка записи режима автомата", "warn", {"error": str(e)})

        # persist счётчика варок и итог калибровки — и в Ручном (калибровку могли прервать переходом в ручной)
        if varka_persist is not None and self.on_varka_count:
            try:
                self.on_varka_count(varka_persist)
            except Exception as e:
                log_event("microscope_fsm", "Ошибка persist счётчика варок", "warn", {"error": str(e)})
        if cal_done is not None and self.on_autocal_done:
            try:
                self.on_autocal_done(cal_done)
            except Exception as e:
                log_event("microscope_fsm", "Ошибка журнала автокалибровки", "warn", {"error": str(e)})
        if pos_rec is not None and self.on_probe_positions:        # положения датчиков на отводе/подводе -> мониторинг
            try:
                self.on_probe_positions(pos_rec)
            except Exception as e:
                log_event("microscope_fsm", "Ошибка колбэка положений датчиков", "warn", {"error": str(e)})

        # снять висящий флаг «Поиска 0» в прошивке («шаги 0» — мотор не едет, поэтому можно и в Ручном)
        if stop_cal and not halt:
            self._cal_receipts["stop"] = self.plate.motor_stop(1)
        if clear_cal:
            self._cal_send(("steps0",))
        for m in unflag:
            self.plate.motor_steps(m, 0)

        # РУЧНОЙ РЕЖИМ: автомат не трогает плату — всем (моторы/LED/клапаны) рулит пульт.
        # (защита хода М1 у стекла — аппаратная, в прошивке по регистру 1234, см. m1_stop_sensor)
        if manual:
            if halt:
                self._cal_receipts["stop"] = self.plate.motor_stop(1)
                self.plate.motor_stop(2)
            return

        # видео пробы по триггеру: на входе в выдержку — начать запись на dwell сек (авто-финиш)
        if video_request and self.on_video:
            try:
                self.on_video(video_request)
            except Exception as e:
                log_event("microscope_fsm", "Ошибка колбэка видео", "warn", {"error": str(e)})

        # фото по триггеру: серия скринов в выдержке (колбэк сам решает по режиму auto)
        if photo_request and self.on_photo:
            try:
                self.on_photo()
            except Exception as e:
                log_event("microscope_fsm", "Ошибка колбэка фото", "warn", {"error": str(e)})

        # проба завершена: вся серия скринов снята — запустить CV-анализ пробы (в сервисе, в потоке)
        if sample_done and self.on_sample_done:
            try:
                self.on_sample_done()
            except Exception as e:
                log_event("microscope_fsm", "Ошибка колбэка «проба завершена»", "warn", {"error": str(e)})

        # плату дёргаем ВНЕ лока (её методы потокобезопасны)
        if halt:
            # аварийный стоп: нативная команда СТОП + фиксируем цель на текущей позиции,
            # чтобы после снятия запрета мотор не «доезжал» к старой уставке
            self._cal_receipts["stop"] = self.plate.motor_stop(1)
            self.plate.motor_stop(2)
            with self._lock:
                # стоп не снимает в прошивке флаг «Поиска 0» — снимем «шагами 0» после паузы
                self._unflag[1] = self._unflag[2] = CAL_CMD_GAP_TICKS + 2
                if pos1 is not None:
                    self.m1_sp = pos1
                    self.m1_sp_old = pos1
                if pos2 is not None:
                    self.m2_sp = pos2
                    self.m2_sp_old = pos2
        elif connected and (cal_owns or cal_emit):
            # автокалибровка рулит М1 сама — обычное движение не пишем, только её команды (по одной, мотор стоит)
            if cal_emit:
                self._cal_send(cal_emit)
        elif connected and not out["inhibit"] and (self._cal_active or (self._position_ready and not self._zero_lost)):
            # движение обоих моторов — только при связи и снятом запрете.
            # позицию пишем всегда (OUT-блок дедуплицирует по изменению), команду — по фронту.
            self.plate.write_m1_sp(out["m1_sp"])
            if emit_cmd1:
                self.plate.cmd1(CMD_SET_SP1)
            self.plate.write_m2_sp(out["m2_sp"])
            if emit_cmd2:
                self.plate.cmd2(CMD_SET_SP2)

        # подсветка и клапаны — не движение, пишем всегда (кроме ручного режима — там return выше)
        self.plate.set_led(out["led_bright"], out["led_on"])
        self.plate.set_valve_tube(out["cw0"])
        self.plate.set_valve_glass(out["cw1"])

    def _collect_outputs(self):
        return {
            "inhibit": self.sw3,
            "cmd1": self.cmd1, "cmd2": self.cmd2,
            "m1_sp": self.m1_sp, "m2_sp": self.m2_sp,
            "led_bright": self.led_bright, "led_on": self.led_on,
            "cw0": self.cw0, "cw1": self.cw1,
        }
