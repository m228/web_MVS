"""Пассивная запись микроскопа. В потоке Modbus нет файловых операций."""
import atexit
import json
import queue
import re
import stat
import sys
import threading
import time
from collections import deque
from datetime import datetime

from logger import log_event
from m1_blackbox import _OPS
from paths import DATA_DIR, read_version

WINDOW = 300
KEEP = 30
MAX_ROWS = 60000      # запас при такте 20 мс, защита от переполнения памяти


def record(plate, kind, **fields):
    """Диагностика не меняет исход и порядок команд. У симуляторов записи нет."""
    try:
        recorder = getattr(plate, "recorder", None)
        if recorder is not None:
            if kind in ("queue", "out", "recovery_request"):
                frame = sys._getframe(1)
                while frame.f_back and frame.f_globals.get("__name__") == "microscope_plc":
                    frame = frame.f_back
                fields["source"] = f"{frame.f_globals.get('__name__')}.{frame.f_code.co_name}:{frame.f_lineno}"
            recorder.emit(kind, **fields)
    except Exception:
        pass


def attach(plate, recorder):
    """При перезапуске микроскопа из настроек не теряем текущие пять минут."""
    try:
        if recorder is None:
            recorder = Recorder(DATA_DIR / "logs" / "m1_incidents")
            recorder.start()
            atexit.register(recorder.close)
        plate.recorder = recorder
        record(plate, "start", poll_ms=plate.cfg["poll_interval_ms"],
               sensor_scale=plate.cfg.get("sensor_display_scale", 0.1))
        return recorder
    except Exception as exc:
        log_event("m1_recorder", "Не удалось запустить запись М1", "warn", {"error": str(exc)})
        return None


class Recorder:
    def __init__(self, root):
        self._queue = queue.Queue(maxsize=16384)
        self._lock = threading.Lock()
        self._lost = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="m1-recorder", daemon=True)
        self._archive = Archive(root)
        self._warn_at = float("-inf")

    def start(self):
        self._thread.start()

    def emit(self, kind, **fields):
        with self._lock:
            if self._lost:
                fields["dropped_before"] = self._lost
            try:
                self._queue.put_nowait((time.monotonic(), time.time(), kind,
                                        threading.current_thread().name, fields))
                self._lost = 0
            except queue.Full:
                self._lost += 1

    def close(self):
        self._stop.set()
        self._thread.join(timeout=3)

    def _run(self):
        while not self._stop.is_set() or not self._queue.empty():
            try:
                try:
                    row = self._queue.get(timeout=0.25)
                except queue.Empty:
                    self._archive.expire(time.monotonic())
                else:
                    self._archive.add(*row)
            except Exception as exc:
                if time.monotonic() - self._warn_at > 60:
                    self._warn_at = time.monotonic()
                    log_event("m1_recorder", "Ошибка сохранения записи М1", "warn", {"error": str(exc)})
        self._archive.finish("Остановка приложения до конца окна")


class Archive:
    """Работает только в фоновом потоке. Отсчёт окна не зависит от перевода часов."""
    def __init__(self, root):
        self.root = root
        self.history = deque()
        self.trace = None
        self.deadline = 0
        self.folder = None
        self.retry_at = 0
        self.incomplete = False
        self.pending_notes = deque(maxlen=256)
        self.part = 0
        self.left_zero = False
        self.flags = set()
        self.black = False
        self.frames = deque(maxlen=6)
        self.camera_serial = None
        self.before_dark = None
        self.version = read_version()
        self.truncated_at = float("-inf")
        self.sequence = 0

    def _reason(self, kind, data):
        if kind == "camera":
            was_black = self.black
            self.black = data["streaming"] and data["black_s"] >= 120
            if self.black and not was_black:
                return "Чёрный кадр 120 с"
        if kind == "sample":
            flags = set()
            if any((data.get(key) or 0) > 9000 for key in ("calc_um", "enc_um", "sensor_um")):
                flags.add("М1 выше 9000 мкм")
            calc = data.get("calc_um")
            if calc is not None and calc > 200:
                self.left_zero = True
            if calc is not None and calc <= 50:
                if (data.get("target_um") or 0) >= 300:
                    flags.add("М1 у нуля при ненулевой цели")
                elif self.left_zero:
                    flags.add("М1 вернулся к нулю")
                self.left_zero = False
            new = flags - self.flags
            self.flags = flags
            return ", ".join(sorted(new))
        if kind == "queue":
            if data["reg"] == 1248:
                return {0x1000: "Поиск 0 М1", 0x1008: "Установка нуля М1",
                        0x1003: "М1 в начало", 0x1004: "М1 в конец"}.get(data["value"])
            if data["reg"] == 1570 and data["value"] == 0xAAAA:
                return "Команда перезапуска платы"
        return data.get("reason")

    def expire(self, now):
        while self.history and self.history[0][0] < now - WINDOW:
            self.history.popleft()
        if self.deadline and now > self.deadline:
            self.finish("Запись завершена")

    def add(self, now, wall, kind, thread, data):
        self.expire(now)
        reason = self._reason(kind, data)
        stamp = datetime.fromtimestamp(wall)
        if kind == "camera":
            jpeg = data.pop("_jpeg", None)
            if self.camera_serial != data.get("serial") or not data["streaming"]:
                self.frames.clear()
                self.before_dark = None
                self.camera_serial = data.get("serial")
            if jpeg:
                name = stamp.strftime("camera_%Y%m%d_%H%M%S_%f.jpg")
                self.frames.append((now, name, jpeg))
                if data.get("live"):
                    self.before_dark = self.frames[-1]
            if reason:
                captures = {name: img for when, name, img in self.frames if now - when <= 35}
                if self.before_dark and now - self.before_dark[0] <= WINDOW:
                    captures[self.before_dark[1]] = self.before_dark[2]
                data["images"] = sorted(captures)
        self.sequence += 1
        item = dict(seq=self.sequence, time=stamp.isoformat(timespec="microseconds"),
                    mono=now, kind=kind, thread=thread, **data)
        if data.get("reg") in (1248, 1249):
            item["command"] = _OPS.get(data["value"] & 15, "unknown")
        if reason:
            item["reason"] = reason
        line = json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        if len(self.history) >= MAX_ROWS:
            self.truncated_at = self.history.popleft()[0]
        self.history.append((now, line))
        if reason:
            if self.folder and now - self.opened_at >= 1800:
                self.finish("Продолжение в следующей папке с перекрытием 5 минут")
            self.deadline = now + WINDOW
            self.pending_notes.append(f"{item['time']}  {reason}")
        if not self.deadline or now < self.retry_at:
            return
        try:
            if not self.trace:
                self._open(stamp, now)
            else:
                self.trace.write(line)
            if kind == "camera" and reason:
                for name, image in captures.items():
                    try:
                        (self.folder / name).write_bytes(image)
                    except OSError as exc:
                        self._note(f"Ошибка записи {name}: {exc}")
            while self.pending_notes:
                self._note(self.pending_notes[0])
                self.pending_notes.popleft()
            if data.get("dropped_before"):
                self._note(f"Пропущено строк в очереди: {data['dropped_before']}")
                self.incomplete = True
        except OSError:
            self.incomplete = True
            self.retry_at = now + 5
            if self.trace:
                trace, self.trace = self.trace, None
                trace.close()
            raise

    def _open(self, stamp, now):
        if not self.folder:
            folder = self.root / stamp.strftime("M1_%Y%m%d_%H%M%S_%f")
            folder.mkdir(parents=True, exist_ok=False)
            self.folder = folder
            self.opened_at = now
            self.notes = folder / "events.txt"
            self._note(f"MaxVision {self.version} | М1 | ±{WINDOW} с | время ПК")
            if self.truncated_at >= now - WINDOW:
                self.incomplete = True
                self._note("Часть предыстории потеряна из-за переполнения буфера")
        if self.incomplete:
            self._note("В записи возможны пропуски. Повторные строки сверять по seq.")
        # При ENOSPC последняя строка может оборваться даже посреди UTF-8.
        # Не дописываем в повреждённый файл, восстанавливаем из кольца в новую часть.
        name = f"trace_{self.part:03d}.jsonl" if self.part else "trace.jsonl"
        self.trace = (self.folder / name).open("x", encoding="utf-8", buffering=1)
        self.part += 1
        self.trace.write("".join(line for _, line in self.history))
        try:
            self._prune(self.folder)
        except (OSError, UnicodeError) as exc:
            log_event("m1_recorder", "Не удалось очистить старые записи М1", "warn", {"error": str(exc)})

    def _note(self, text):
        with self.notes.open("a", encoding="utf-8") as file:
            file.write(text + "\n")

    def finish(self, message):
        trace, self.trace = self.trace, None
        incomplete = self.incomplete
        self.folder = None
        self.incomplete = False
        self.pending_notes.clear()
        self.part = 0
        self.deadline = self.retry_at = 0
        if trace:
            trace.close()
            self._note("Запись неполная" if incomplete else message)

    def _prune(self, current):
        # Только собственные папки с известными файлами. Чужие вложения не удаляем.
        old = sorted(p for p in self.root.iterdir() if p != current
                     and re.fullmatch(r"M1_\d{8}_\d{6}_\d{6}", p.name)
                     and p.is_dir() and not p.is_symlink()
                     and not getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        for folder in old[:max(0, len(old) - KEEP + 1)]:
            files = list(folder.iterdir())
            if not {"events.txt", "trace.jsonl"}.issubset(p.name for p in files):
                continue
            if any(not p.is_file() or p.is_symlink() or
                   not re.fullmatch(r"events\.txt|trace(?:_\d{3,})?\.jsonl|camera_\d{8}_\d{6}_\d{6}\.jpg", p.name) for p in files):
                continue
            notes = folder / "events.txt"
            if not notes.read_text(encoding="utf-8").startswith("MaxVision "):
                continue
            for path in files:
                path.unlink()
            folder.rmdir()
