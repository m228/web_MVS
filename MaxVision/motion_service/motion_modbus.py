"""modbus_out — запись результатов в контроллер по Modbus TCP.

Один ModbusLink на (host, port, device_id) — на нём могут сидеть несколько камер, обращения под замком
(клиент pymodbus не потокобезопасен). Ошибки связи НЕ валят детекцию: пишем в лог не чаще раза в 10 с и пробуем снова.

Обычная запись — по одному регистру (функция 06) или coil (05) в порядке списка. Объединённая запись (галочка в настройках ПЛК,
по умолчанию выключена): подряд идущие holding-регистры — одним запросом (функция 16). Её запасной путь:
- контроллер ответил «недопустимая функция» (код 1), а по одному пишется — на этом канале функция 16 больше не используется;
- ответил другим исключением Modbus — эта серия дописывается по одному, в следующий раз снова функция 16;
- не ответил или оборвал соединение — на новом соединении то же самое сразу уходит по одному; после MULTI_FAILS таких случаев
  подряд при проходящей одиночной записи функцию 16 не пробуем MULTI_PAUSE_S.

Совместимость pymodbus: в 3.6–3.9 адрес устройства называется slave=, с 3.10 — device_id=. Имя берём из сигнатуры
клиента, поэтому сервис работает и в venv со свежим pymodbus, и с тем, что закреплён в основном приложении. На молчание
контроллера 3.6.x возвращает объект ошибки без exception_code, свежие версии бросают исключение — здесь это один случай.
"""
from __future__ import annotations

import inspect
import logging
import threading
import time
from contextlib import contextmanager
from typing import Optional

log = logging.getLogger("motion.modbus")

MAX_REGS = 100              # регистров в одном запросе (предел протокола 123, берём с запасом)
ILLEGAL_FUNCTION = 1        # код исключения Modbus «недопустимая функция»
MULTI_TIMEOUT_S = 1.0       # сколько ждём ответа на функцию 16 (и на запись по одному сразу после её молчания): вместе не дольше обычного таймаута 2 с
MULTI_FAILS = 3             # молчаний на функцию 16 подряд при проходящей записи по одному — и пауза
MULTI_PAUSE_S = 600.0       # столько функцию 16 не пробуем; потом одна проба
MULTI_LOG_S = 600.0         # не чаще — в лог о неудаче функции 16


class ModbusLink:
    def __init__(self, host: str, port: int = 502, device_id: int = 1, client_factory=None):
        self.host, self.port, self.device_id = host, int(port), int(device_id)
        self._factory = client_factory
        self._client = None
        self._kw: Optional[str] = None
        self._lock = threading.Lock()
        self._last_err_log = 0.0
        self.ok = False                 # последняя операция прошла
        self.last_error = ""
        self.last_ok_ts = 0.0
        self.requests = 0               # сколько Modbus-запросов записи ушло (для проверки и диагностики)
        # объединённая запись: всё это живёт, пока жив канал (переподключение не сбрасывает, перезапуск сервиса — сбрасывает)
        self.multi = True               # False — контроллер ответил «недопустимая функция»
        self._illegal = ""              # такой ответ в текущем вызове, ещё не подтверждённый прошедшей записью по одному
        self._suspect = False           # на функцию 16 не ответили, и с тех пор не прошла ни одна запись по одному
        self._silent = 0                # молчаний подряд, после которых запись по одному проходила
        self._pause_until = 0.0         # time.monotonic()
        self._multi_logged: Optional[float] = None

    # --- служебное ---
    def _make_client(self):
        if self._factory:
            return self._factory(self.host, self.port)
        from pymodbus.client import ModbusTcpClient
        return ModbusTcpClient(self.host, port=self.port, timeout=2)

    def _unit_kw(self) -> str:
        if self._kw is None:
            try:
                params = inspect.signature(self._client.write_register).parameters
                self._kw = "device_id" if "device_id" in params else "slave"
            except (TypeError, ValueError):
                self._kw = "device_id"
        return self._kw

    def _open(self):
        self._client = self._make_client()
        self._kw = None

    def _ensure(self) -> bool:
        if self._client is None:
            self._open()
        if not getattr(self._client, "connected", False):
            return bool(self._client.connect())
        return True

    def _err(self, msg: str):
        self.ok, self.last_error = False, msg
        now = time.time()
        if now - self._last_err_log > 10:
            self._last_err_log = now
            log.warning(msg)

    def _drop(self):
        try:
            if self._client:
                self._client.close()
        except Exception:
            pass
        self._client = None

    # --- операции ---
    def write(self, items, multi: bool = False) -> bool:
        """items = [(kind, address, value)], kind: holding | coil. True — все записи прошли.

        multi=False — по одному в порядке списка, до первой ошибки. multi=True — подряд идущие holding-регистры одним запросом
        (все значения серии ложатся в ПЛК разом), с запасным путём по одному (см. начало файла)."""
        if not items:
            return True
        with self._lock:
            try:
                if not self._ensure():
                    self._err("Modbus: нет связи с %s:%s" % (self.host, self.port))
                    return False
                kw = {self._unit_kw(): self.device_id}
                self._illegal = ""      # «недопустимую функцию» подтверждает только запись по одному в ЭТОМ же вызове
                grouped = multi and self._multi_now()
                if not (self._write_grouped(items, kw) if grouped else self._write_each(items, kw)):
                    return False
                self.ok, self.last_error, self.last_ok_ts = True, "", time.time()
                return True
            except Exception as e:
                self._err("Modbus %s:%s: исключение: %s" % (self.host, self.port, e))
                self._drop()
                return False

    def _put(self, item, kw: dict):
        """Один coil (функция 05) или регистр (06). -> ответ pymodbus."""
        kind, addr, val = item
        if kind == "coil":
            res = self._client.write_coil(addr, bool(val), **kw)
        else:
            res = self._client.write_register(addr, int(val) & 0xFFFF, **kw)
        self.requests += 1
        if not res.isError():
            self._single_passed()
        return res

    def _failed(self, item, res) -> bool:
        self._err("Modbus %s:%s: ошибка записи %s@%s: %s" % (self.host, self.port, "coil" if item[0] == "coil" else "holding", item[1], res))
        return False

    def _write_each(self, items, kw: dict) -> bool:
        for item in items:
            res = self._put(item, kw)
            if res.isError():
                return self._failed(item, res)
        return True

    # --- объединённая запись ---
    def _multi_now(self) -> bool:
        return self.multi and not self._suspect and time.monotonic() >= self._pause_until

    @staticmethod
    def _plan(items) -> list:
        """items → [(первый адрес, [значения] | None, [номера в списке])]. Серия подряд идущих holding-адресов (≥ 2, не больше
        MAX_REGS) — одна операция со значениями; остальное — по одному элементу (значения None). Серия стоит на месте ПОСЛЕДНЕГО
        своего элемента в списке: ничто не пишется раньше того, что стоит в списке после него и в конце (status камеры — последний
        в списке — не опережает значения). Повтор адреса внутри серии — берётся последнее значение."""
        where: dict = {}                       # адрес → номера элементов
        for i, (kind, addr, _val) in enumerate(items):
            if kind != "coil":
                where.setdefault(int(addr), []).append(i)
        ops: list = []
        taken: set = set()
        run: list = []
        for a in sorted(where) + [None]:
            if run and (a is None or a != run[-1] + 1 or len(run) >= MAX_REGS):
                if len(run) > 1:
                    idx = sorted(i for x in run for i in where[x])
                    ops.append((run[0], [int(items[where[x][-1]][2]) & 0xFFFF for x in run], idx))
                    taken.update(idx)
                run = []
            if a is not None:
                run.append(a)
        ops += [(None, None, [i]) for i in range(len(items)) if i not in taken]
        return sorted(ops, key=lambda op: op[2][-1])

    def _write_grouped(self, items, kw: dict) -> bool:
        done: set = set()
        for first, values, idx in self._plan(items):
            if values is not None and self._multi_now():
                answer = self._multi(first, values, kw)
                if answer == "ok":
                    done.update(idx)
                    continue
                if answer == "silent":
                    return self._after_silence([it for i, it in enumerate(items) if i not in done], kw)
            for i in idx:                      # одиночный элемент или серия, которую одним запросом не приняли
                res = self._put(items[i], kw)
                if res.isError():
                    if getattr(res, "exception_code", None) is not None:      # ПЛК отвечает: всё, что в списке РАНЬШЕ сбойного,
                        for j in range(i):                                    # должно быть записано, как при записи по одному
                            if j not in done:
                                if self._put(items[j], kw).isError():
                                    break
                                done.add(j)
                    return self._failed(items[i], res)
                done.add(i)
        return True

    @contextmanager
    def _short(self):
        """Одна попытка с таймаутом MULTI_TIMEOUT_S: без повторов внутри pymodbus (свежие версии повторяют запрос 3 раза — это
        8 с молчания под замком канала). Настройки клиента потом возвращаются. У клиента без этих полей ничего не меняется."""
        client = self._client
        tm = getattr(client, "transaction", None)
        unanswered = getattr(tm, "_no_response_devices", None)
        if unanswered:                         # 3.6.x: после пропущенного ответа иначе читает до конца таймаута даже при быстром ответе
            unanswered.clear()
        changes = [(tm, "retries", 0)] + [(getattr(o, "comm_params", None), "timeout_connect", MULTI_TIMEOUT_S) for o in (client, tm)]
        saved = []
        for obj, name, value in changes:
            if obj is not None and hasattr(obj, name):
                saved.append((obj, name, getattr(obj, name)))
                setattr(obj, name, value)
        try:
            yield
        finally:
            for obj, name, value in reversed(saved):
                setattr(obj, name, value)

    def _multi(self, addr: int, values: list, kw: dict) -> str:
        """Серия функцией 16. -> «ok» | «refused» (ПЛК ответил исключением Modbus) | «silent» (ответа нет)."""
        self.requests += 1
        try:
            with self._short():
                res = self._client.write_registers(addr, values, **kw)
        except Exception as e:                 # свежий pymodbus на молчание и обрыв бросает исключение
            self._multi_log(addr, values, "нет ответа: %s" % (e,))
            return "silent"
        if not res.isError():
            self._silent, self._illegal = 0, ""
            return "ok"
        code = getattr(res, "exception_code", None)
        if code is None:                       # pymodbus 3.6.x на молчание возвращает объект ошибки
            self._multi_log(addr, values, "нет ответа: %s" % (res,))
            return "silent"
        self._silent = 0
        self._illegal = str(res) if code == ILLEGAL_FUNCTION else ""
        if code != ILLEGAL_FUNCTION:
            self._multi_log(addr, values, "ответ %s" % (res,))
        return "refused"

    def _multi_log(self, addr: int, values: list, what: str):
        now = time.monotonic()
        if self._multi_logged is None or now - self._multi_logged >= MULTI_LOG_S:
            self._multi_logged = now
            log.warning("Modbus %s:%s unit %s: запись нескольких регистров (функция 16) @%s..%s не прошла, %s; эти значения пишем по одному",
                        self.host, self.port, self.device_id, addr, addr + len(values) - 1, what)

    def _after_silence(self, items: list, kw: dict) -> bool:
        """Функция 16 осталась без ответа: то же самое сразу по одному, на новом соединении (опоздавший ответ не спутается со
        следующим) и с коротким таймаутом — если молчит весь контроллер, вызов не должен длиться дольше обычного."""
        self._suspect = True
        self._drop()
        self._open()
        with self._short():
            if not self._ensure():
                self._err("Modbus: нет связи с %s:%s" % (self.host, self.port))
                return False
            return self._write_each(items, kw)

    def _single_passed(self):
        """Запись по одному прошла: только теперь ясно, что дело было в функции 16, а не в связи или в самом контроллере."""
        if self._suspect:
            self._suspect = False
            self._silent += 1
            if self._silent >= MULTI_FAILS:
                self._pause_until = time.monotonic() + MULTI_PAUSE_S
                log.warning("Modbus %s:%s unit %s: на запись нескольких регистров (функция 16) нет ответа %d раз подряд, а по одному "
                            "пишется; функцию 16 не пробуем %d с", self.host, self.port, self.device_id, self._silent, int(MULTI_PAUSE_S))
        if self._illegal:
            self.multi = False
            log.warning("Modbus %s:%s unit %s: контроллер не принял запись нескольких регистров (функция 16): %s; пишем по одному до "
                        "перезапуска сервиса", self.host, self.port, self.device_id, self._illegal)
            self._illegal = ""

    def read_holding(self, address: int) -> tuple[bool, str]:
        """Только чтение одного регистра — проверка связи без записи в ПЛК. (успех, значение или текст ошибки)."""
        with self._lock:
            try:
                if not self._ensure():
                    return False, "нет связи с %s:%s" % (self.host, self.port)
                res = self._client.read_holding_registers(int(address), count=1, **{self._unit_kw(): self.device_id})
                if res.isError():
                    return False, "ПЛК ответил ошибкой: %s" % (res,)
                return True, str(res.registers[0])
            except Exception as e:
                self._drop()
                return False, str(e) or e.__class__.__name__

    def close(self):
        with self._lock:
            self._drop()


FAN_WAIT_S = 0.5            # сколько расчёт ждёт запись, когда контроллеров несколько


class FanOut:
    """Запись в несколько контроллеров из одного потока расчёта: молчащий не задерживает остальные. Пока прошлая запись в контроллер
    не кончилась, новую в него не начинаем. Один контроллер — обычный вызов, как раньше."""

    def __init__(self):
        self._running: dict = {}

    def busy(self, key) -> bool:
        t = self._running.get(key)
        return t is not None and t.is_alive()

    def run(self, jobs: dict, alone: bool):
        """jobs = {канал: функция без аргументов}; alone — других контроллеров в настройках нет."""
        if alone and not any(t.is_alive() for t in self._running.values()):
            for job in jobs.values():
                job()
            return
        started = []
        for key, job in jobs.items():
            if self.busy(key):
                continue
            t = threading.Thread(target=self._guard, args=(job,), daemon=True, name="plc-write")
            self._running[key] = t
            t.start()
            started.append(t)
        end = time.monotonic() + FAN_WAIT_S
        for t in started:
            t.join(max(0.0, end - time.monotonic()))

    @staticmethod
    def _guard(job):
        try:
            job()
        except Exception:       # noqa: BLE001
            log.exception("запись в ПЛК: сбой")


class LinkRegistry:
    """Общие каналы на (host, port, device_id): две камеры в один ПЛК пишут через один клиент."""

    def __init__(self, client_factory=None):
        self._links: dict = {}
        self._lock = threading.Lock()
        self._factory = client_factory

    def get(self, host: str, port: int, device_id: int) -> ModbusLink:
        key = (host, int(port), int(device_id))
        with self._lock:
            if key not in self._links:
                self._links[key] = ModbusLink(host, port, device_id, self._factory)
            return self._links[key]

    def close_all(self):
        with self._lock:
            links, self._links = list(self._links.values()), {}
        for l in links:
            l.close()
