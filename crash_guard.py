"""Сторож приложения: упало или зависло — поднимаем снова.

Тот же exe приложения запускается два раза: первый процесс (надзиратель) ничего не делает сам, только держит дочерний
(само приложение) и следит за ним. Новых exe, служб и установок не нужно.

  вылет (любой ненулевой код)            → отчёт в logs\\crashes, пауза, запуск заново;
  нет ответа /api/alive HANG_FAILS раз   → зависло: убиваем и запускаем заново;
  код 0 (обновление, Ctrl+C)             → штатный выход, надзиратель тоже выходит;
  окно закрыли крестиком / выход из Windows → не поднимаем (так решил Макс).

Падения подряд не останавливают сторожа: растёт только пауза (3 с → 30 с → 2 мин → 5 мин).
Ход — в logs\\guard.log и в окне консоли.
"""
import ctypes
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable, Optional

import crash_report

CHILD_ENV = "WEB_MVS_CHILD"          # у дочернего процесса: PID надзирателя
RESTARTED_ENV = "WEB_MVS_RESTARTED"  # дочерний запущен после вылета
NO_GUARD_FLAG = "--no-guard"

APP_PORT = 8000                      # тот же, что run.PORT
TICK_S = 1.0
PROBE_EVERY_S = 10.0
PROBE_TIMEOUT_S = 5.0
HANG_FAILS = 6                       # около минуты молчания у уже отвечавшего приложения
START_TIMEOUT_S = 300.0              # столько ждём первый ответ (прогрев камер и сервисов бывает долгим)
WINDOW_S = 600.0                     # окно, в котором считаем «падает подряд»
DELAYS = ((10, 300.0), (6, 120.0), (3, 30.0), (0, 3.0))     # (падений за окно не меньше, пауза перед запуском)
PAGE_WAIT_S = 45.0                   # после перезапуска ждём вкладку; не пришла при автостарте — открываем сами

# штатные коды: 0; Ctrl+C / закрытие консоли; завершение при выходе из Windows
CLEAN_CODES = (0, 0xC000013A, 0x40010004)


def should_supervise(argv, env, frozen: bool) -> bool:
    return bool(frozen and not env.get(CHILD_ENV) and NO_GUARD_FLAG not in argv)


def restart_delay(recent: int) -> float:
    return next(delay for threshold, delay in DELAYS if recent >= threshold)


def probe_alive(port: int) -> bool:
    """Отвечает ли приложение. Без системного прокси: на заводском сервере он перехватывает даже 127.0.0.1."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://127.0.0.1:%d/api/alive" % port, timeout=PROBE_TIMEOUT_S) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("boot"))
    except Exception:
        return False


def _echo(line: str) -> None:
    try:
        print(line, flush=True)
    except Exception:
        pass


class Guard:
    """Цикл надзора. spawn / probe / clock / sleep подменяются в тестах."""

    def __init__(self, data_dir, args, spawn: Callable, probe: Callable[[], bool], version: str = "",
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 record: Callable = crash_report.record, say: Optional[Callable[[str], None]] = None):
        self.data_dir, self.args, self.version = Path(data_dir), list(args), version
        self.spawn, self.probe, self.clock, self.sleep, self.record = spawn, probe, clock, sleep, record
        self.say = say or self._log
        self.stopping = threading.Event()        # окно закрывают / Ctrl+C: больше не поднимать
        self.crashes: list = []                  # времена вылетов (monotonic)
        self.child = None

    def _log(self, text: str) -> None:
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text)
        try:
            p = self.data_dir / "logs" / "guard.log"
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and p.stat().st_size > 1_000_000:
                os.replace(p, p.with_name("guard.log.1"))
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        # в окно — отдельным потоком: если консоль встала (выделение мышью), сторож всё равно должен убить и поднять
        echo = threading.Thread(target=_echo, args=("[сторож] " + text,), daemon=True)
        echo.start()
        echo.join(1.0)      # не ждать — выход посреди print ронял бы самого сторожа; ждать вечно — нельзя

    def _watch(self, proc) -> tuple:
        """Ждать, пока дочерний процесс не выйдет или не зависнет. → (вид, код, отвечал ли хоть раз)."""
        started = self.clock()
        next_probe = started + PROBE_EVERY_S
        answered, fails = False, 0
        while True:
            code = proc.poll()
            if code is not None:
                return "exit", code, answered
            self.sleep(TICK_S)
            now = self.clock()
            if now < next_probe or self.stopping.is_set():
                continue
            next_probe = now + PROBE_EVERY_S
            if self.probe():
                answered, fails = True, 0
                continue
            fails += 1
            if (answered and fails >= HANG_FAILS) or (not answered and now - started >= START_TIMEOUT_S and fails >= HANG_FAILS):
                if proc.poll() is not None:
                    continue
                self.say("приложение не отвечает %d проверок подряд — зависло, перезапускаю" % fails)
                self._kill(proc)
                return "hang", proc.poll(), answered

    def _kill(self, proc) -> None:
        try:
            proc.kill()
            proc.wait(timeout=30)
        except Exception as e:
            self.say("не удалось остановить зависший процесс: %s" % e)

    def run(self) -> int:
        args, restarted = list(self.args), False
        while True:
            started = self.clock()
            try:
                self.child = self.spawn(args, restarted)
            except OSError as e:                 # exe заменяют прямо сейчас или его держит антивирус
                self.say("не удалось запустить приложение: %s" % e)
                if self._pause(DELAYS[1][1]):
                    return 1
                continue
            kind, code, answered = self._watch(self.child)
            uptime = self.clock() - started
            if self.stopping.is_set():
                self.say("выход по команде пользователя или Windows — не перезапускаю")
                return 0
            if kind == "exit" and (code & 0xFFFFFFFF) in CLEAN_CODES:
                return 0
            if kind == "exit" and not answered:
                kind = "start"
            now = self.clock()
            self.crashes = [t for t in self.crashes if now - t < WINDOW_S] + [now]
            try:
                item = self.record(self.data_dir, kind, code, uptime, self.version)
                self.say("%s после %d с работы; отчёт: %s" % (item.get("text"), uptime, item.get("file") or "не собран"))
            except Exception as e:
                self.say("вылет (код %s); отчёт не записан: %s" % (code, e))
            delay = restart_delay(len(self.crashes))
            self.say("запускаю заново через %d с (вылетов за 10 минут: %d)" % (delay, len(self.crashes)))
            if self._pause(delay):
                return 0
            restarted = True
            if "--no-open" not in args:          # вкладка уже открыта — вторую не открываем
                args.append("--no-open")

    def _pause(self, seconds: float) -> bool:
        """Пауза перед запуском. True — пока ждали, попросили выйти."""
        end = self.clock() + seconds
        while self.clock() < end:
            if self.stopping.is_set():
                return True
            self.sleep(min(TICK_S, max(0.0, end - self.clock())))
        return self.stopping.is_set()


def _spawn_self(args, restarted: bool):
    env = dict(os.environ)
    env[CHILD_ENV] = str(os.getpid())
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"          # дочерний exe — самостоятельный экземпляр, а не часть этого
    env.pop(RESTARTED_ENV, None)
    if restarted:
        env[RESTARTED_ENV] = "1"
    return subprocess.Popen([sys.executable, *args], env=env)


_handler_ref = None


def _watch_console(guard: Guard) -> None:
    """Крестик, выход из Windows, Ctrl+C: дочерний получает то же событие сам — наше дело не поднять его обратно."""
    global _handler_ref
    if os.name != "nt":
        signal.signal(signal.SIGINT, lambda *_: guard.stopping.set())
        return
    from ctypes import wintypes

    def handler(event):
        guard.stopping.set()
        return event in (0, 1)      # Ctrl+C/Break: сами не умираем, ждём штатного выхода дочернего; остальное — по умолчанию

    _handler_ref = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_handler_ref, True)


def port_busy(port: int, host: str = "0.0.0.0") -> bool:
    """Порт уже слушают (проверяем привязкой: VPN-клиенты умеют «принимать» любые подключения)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return False
        except OSError:
            return True


_mutex = None


def take_single_instance(name: str) -> bool:
    """Именованный mutex на всё время жизни сторожа. False — другой сторож уже работает (в том числе ещё запускается)."""
    global _mutex
    if os.name != "nt":
        return True
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        return error != 5                       # «отказано в доступе» — mutex чужой, значит сторож уже есть
    if error == 183:                            # ERROR_ALREADY_EXISTS
        k.CloseHandle(handle)
        return False
    _mutex = handle
    return True


def run(data_dir, port: int, argv, version: str = "") -> int:
    """Точка входа надзирателя (run.py, только собранный exe)."""
    if not take_single_instance("Global\\web_MVS_guard_%d" % port) or port_busy(port):
        print("MaxVision уже запущен или порт %d занят другой программой: http://localhost:%d" % (port, port))
        time.sleep(5)
        return 0
    try:
        import console_guard
        console_guard.disable_quick_edit()
    except Exception:
        pass
    guard = Guard(data_dir, argv, _spawn_self, lambda: probe_alive(port), version)
    _watch_console(guard)
    return guard.run()


# ---------- сторона дочернего процесса ----------

_restarted = False
_guard_pid: Optional[int] = None


def restarted() -> bool:
    """Этот процесс поднят сторожем после вылета."""
    return _restarted


def guard_pid() -> Optional[int]:
    return _guard_pid


def init_child(env=None, exit_fn: Callable[[int], None] = os._exit) -> None:
    """Начало работы приложения: запомнить, что сказал сторож, и УБРАТЬ его переменные из окружения. Иначе их унаследует
    апдейтер, а за ним новый exe — и тот решит, что он дочерний, и останется без сторожа."""
    global _restarted, _guard_pid
    env = os.environ if env is None else env
    watch_parent(env, exit_fn)
    try:
        _guard_pid = int(env.get(CHILD_ENV) or 0) or None
    except ValueError:
        _guard_pid = None
    _restarted = bool(env.get(RESTARTED_ENV))
    env.pop(CHILD_ENV, None)
    env.pop(RESTARTED_ENV, None)


def watch_parent(env=None, exit_fn: Callable[[int], None] = os._exit) -> bool:
    """Надзирателя сняли (диспетчер задач) — выходим следом, чтобы не остаться без присмотра с занятым портом."""
    env = os.environ if env is None else env
    if os.name != "nt" or not env.get(CHILD_ENV):
        return False
    try:
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = k.OpenProcess(0x00100000, False, int(env[CHILD_ENV]))      # SYNCHRONIZE
        if not handle:
            return False
    except Exception:
        return False

    def wait():
        if k.WaitForSingleObject(handle, 0xFFFFFFFF) == 0:
            exit_fn(0)

    threading.Thread(target=wait, name="guard-parent", daemon=True).start()
    return True


_page_seen = threading.Event()


def page_seen() -> None:
    _page_seen.set()


def reopen_page_if_missing(url: str, wait_s: float = PAGE_WAIT_S, open_fn: Callable[[str], object] = webbrowser.open) -> threading.Thread:
    """После вылета: открытая вкладка сама перезагрузится. Если ни одна не пришла (закрыта), а камеры или микроскоп должны
    работать по «Автостарту» — открываем страницу, иначе GigE-камера без вкладки не стримит."""
    def wait():
        if not _page_seen.wait(wait_s):
            try:
                open_fn(url)
            except Exception:
                pass

    t = threading.Thread(target=wait, name="guard-reopen", daemon=True)
    t.start()
    return t
