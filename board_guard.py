"""Тёмный поток: сверить и восстановить настройки света один раз за эпизод. Плату не перезапускать."""
import threading
import time

import camera_params
from logger import log_event

TICK_S = 5.0


class BoardGuard:
    def __init__(self, src, clock=time.time, sleep=time.sleep):
        self.src = src
        self.clock = clock
        self.armed = True
        self.light = None            # {"t", "diff", "text"} — последний раз, когда свет в плате разошёлся с сохранённым
        self.light_at = None         # когда при этом чёрном кадре уже переписывали свет (None — ещё нет)
        self._stop = threading.Event()
        self._thread = None

    # ---- фон
    def start(self):
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="board-guard", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception as e:                      # защита не должна падать сама
                log_event("board_guard", "Ошибка защиты платы: %s" % e, "warn")

    # ---- решение
    def _blocked(self):
        """Почему сейчас нельзя трогать плату ('' — можно): идёт шаг автомата (подвод, проба, отвод), калибровка нуля,
        или плата и так не отвечает (с ней разбирается тревога «плата не отвечает»)."""
        st = self.src["state"]() or {}
        if st.get("mode"):
            return "идёт шаг автомата"
        if (st.get("autocal") or {}).get("active"):
            return "идёт калибровка нуля"
        if (self.src["status"]() or {}).get("connected") is False:
            return "плата не отвечает"
        return ""

    def tick(self):
        """Один проход. Возвращает результат перезапуска или None (ничего не делали)."""
        cam = self.src["camera"]() or {}
        if cam.get("live"):
            self.armed = True
            self.light_at = None
        if not self.armed:
            return None
        st = self.src["state"]() or {}
        if not camera_params.black_alarm(cam.get("black_s") or 0, cam.get("streaming"), st.get("led_on"), st.get("led_bright"),
                                         (cam.get("current") or {}).get("exposure_time")):
            return None
        now = self.clock()
        if self._blocked():
            return None
        self.armed = False
        fn = self.src.get("light")
        if fn is None:
            return None
        try:
            diff = fn() or {}
        except Exception as e:
            log_event("board_guard", "Не удалось сверить свет с платой: %s" % e, "warn")
            return None
        if not diff:
            return None
        text = ", ".join("%s: должно %s, в плате %s" % (k, v[0], v[1]) for k, v in sorted(diff.items()))
        self.light_at = now
        self.light = {"t": now, "diff": diff, "text": text}
        log_event("board_guard", "Кадр чёрный, свет в плате не тот (%s) — записал сохранённый заново" % text, "warn", {"diff": diff})
        return "light"
