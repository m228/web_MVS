"""Остановка RTSP-камеры: подключение закрывает только поток захвата.

release() из потока запроса, пока захват сидит в read(), ронял всё приложение (crash.log объекта, 10–28.11.2026:
access violation / 0xc0000374, в стеке force_close ← /api/rtsp/close_stream_force).
"""
import threading
import time

import numpy as np
import pytest

from camera_core import manager
from camera_core.rtsp_worker import RtspCameraWorker


class FakeCapture:
    """read() «ждёт кадр» заметное время; запоминает, из какого потока и во время чего его закрыли."""

    def __init__(self, delay=0.05):
        self.delay = delay
        self.open = True
        self.reading = False
        self.released_in = None
        self.released_while_reading = False
        self.readers = set()

    def isOpened(self):
        return self.open

    def get(self, prop):
        return 25.0

    def read(self):
        self.readers.add(threading.current_thread())
        self.reading = True
        time.sleep(self.delay)
        self.reading = False
        return self.open, np.zeros((32, 32, 3), np.uint8)

    def grab(self):
        return self.read()[0]

    def retrieve(self):
        return True, np.zeros((32, 32, 3), np.uint8)

    def release(self):
        self.released_in = threading.current_thread()
        self.released_while_reading = self.reading and threading.current_thread() not in self.readers
        self.open = False


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def cam(data_dir, monkeypatch):
    opened = []
    worker = RtspCameraWorker("T-force", manager, "rtsp://10.0.0.1/a")

    def open_capture():
        c = FakeCapture()
        c.url = worker.rtsp_url
        opened.append(c)
        return c

    monkeypatch.setattr(worker, "_open_capture", open_capture)
    worker.autostart = True
    yield worker, opened
    worker.force_close()
    t = worker._capture_thread
    if t:
        t.join(5)


@pytest.mark.parametrize("fps", [None, 8])
def test_force_close_leaves_release_to_capture_thread(cam, fps):
    worker, opened = cam
    worker.ensure_capture(target_fps=fps)
    thread = worker._capture_thread
    assert wait_for(lambda: opened and opened[0].reading)
    worker.force_close()
    assert opened[0].released_in is not threading.current_thread()
    thread.join(5)
    assert not thread.is_alive()
    assert opened[0].released_in is thread and not opened[0].released_while_reading
    assert worker.capture is None and worker.running is False
    assert len(opened) == 1, "после остановки камера сама не переоткрывается"


def test_reconnect_before_old_thread_exits_reopens_with_new_url(cam):
    """«Сохранить» с новым адресом: остановка и сразу новое подключение, пока старый поток ещё ждёт кадр."""
    worker, opened = cam
    worker.ensure_capture()
    thread = worker._capture_thread
    assert wait_for(lambda: opened and opened[0].reading)
    opened[0].delay = 0.4
    time.sleep(0.1)
    worker.force_close()
    worker.rtsp_url = "rtsp://10.0.0.2/b"
    worker.autostart = True
    worker.ensure_capture()
    assert wait_for(lambda: len(opened) == 2 and opened[1].readers)
    assert opened[1].url == "rtsp://10.0.0.2/b"
    assert opened[0].released_in is thread and not opened[0].released_while_reading
    assert worker._capture_thread is thread, "второго потока захвата той же камеры нет"


def test_many_quick_toggles_never_release_from_outside(cam):
    worker, opened = cam
    for _ in range(40):
        worker.ensure_capture()
        time.sleep(0.02)
        worker.force_close()
    t = worker._capture_thread
    if t:
        t.join(5)
    assert opened
    assert all(c.released_in is not threading.current_thread() and not c.released_while_reading for c in opened)
    assert wait_for(lambda: all(not c.open for c in opened)), "ни одно подключение не осталось открытым"


def test_video_writer_is_not_closed_during_write(cam):
    """Остановка во время записи видео: файл закрывается только между кадрами."""
    worker, _ = cam
    state = {"writing": False, "bad": False, "released": False}

    class Writer:
        def write(self, img):
            state["writing"] = True
            time.sleep(0.2)
            state["writing"] = False

        def release(self):
            state["released"] = True
            state["bad"] |= state["writing"]

    worker.video_writer = Writer()
    worker.save_video, worker.video_duration, worker.video_start = 1, None, time.time()
    worker._check_video_finished = lambda: None
    worker._write_video = lambda img, fps: worker.video_writer.write(img)
    t = threading.Thread(target=worker._maybe_save, args=(None, 8))
    t.start()
    assert wait_for(lambda: state["writing"])
    worker.force_close()
    t.join(5)
    assert state["released"] and not state["bad"] and worker.video_writer is None
