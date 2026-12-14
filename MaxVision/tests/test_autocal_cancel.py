"""Подгонка валов: «Отмена» останавливает задание сразу, после неё можно запускать новое; двойной старт не плодит задания; запись тренажёра короче боевой."""
import sys
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion_service"))

import motion_autocal as ac  # noqa: E402
import motion_autocal_job as aj  # noqa: E402
import motion_trainer  # noqa: E402
import server  # noqa: E402

ZONE = {"id": "r0", "name": "Вал 1", "type": "cycle", "enabled": True, "center": [160, 100], "radius": 50, "red_hsv": [10, 170, 80, 80],
        "blue_hsv": [100, 130, 80, 80], "thin": 0, "blue_alone": 0.5}


class FakeWorker:
    cfg = {"zones": [ZONE], "frame_size": [320, 200]}

    def autocal_frame(self):
        return np.zeros((200, 320, 3), np.uint8), time.time()


def _wait(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _fast_job(**kw):
    """Короткая запись: секунда, кадр каждые 50 мс."""
    return aj.AutocalJob("cam", lambda c: FakeWorker(), None, 1, min_seconds=1, rec_step=0.05, min_frames=5, **kw)


def test_cancel_marks_job_cancelled_at_once_while_recording():
    job = _fast_job()
    job.seconds = 30
    job.start()
    assert _wait(lambda: job.status()["state"] == "recording")
    assert job.running
    job.cancel()
    assert not job.running and job.status()["state"] == "cancelled"          # сразу, не дожидаясь, пока поток заметит флаг
    job.join(3)
    assert not job.is_alive() and job.status()["state"] == "cancelled"


def test_cancelled_job_is_not_revived_by_slow_tuner(monkeypatch):
    """Подбор считает долго и флаг отмены не проверяет: результат «готово» отменённое задание не перезаписывает."""
    release = threading.Event()

    class SlowTuner:
        def __init__(self, store, z, center, R, **kw):
            self.z, self.center, self.R = z, center, R

        def run(self):
            release.wait(5)                                               # как длинный расчёт numpy без проверки отмены
            new = {"center": list(self.center), "radius": self.R, "red_hsv": [1, 2, 3, 4], "blue_hsv": [1, 2, 3, 4], "thin": 0, "blue_alone": 0.5}
            m = {"found": 1.0, "rpm": 1.0, "revs": 1.0, "sectors": [1.0] * 12}
            return {"new": new, "improved": True, "gain_val": 0.1, "before": m, "after": m, "before_val": m, "after_val": m, "frames": 5, "seconds": 0.1, "log": []}

    monkeypatch.setattr(ac, "RodTuner", SlowTuner)
    job = _fast_job()
    job.start()
    assert _wait(lambda: job.status()["state"] == "tuning")
    job.cancel()
    assert not job.running
    release.set()
    job.join(3)
    st = job.status()
    assert st["state"] == "cancelled" and not st["results"]


def _fake_manager():
    return types.SimpleNamespace(_lock=threading.RLock(), workers={"cam": FakeWorker(), "cam2": FakeWorker()}, autocal={})


def test_start_cancel_start_and_double_start():
    m = _fake_manager()
    start = lambda cid="cam": server.Manager.autocal_start(m, cid, [], 30)         # noqa: E731
    first = start()
    assert first["state"] in ("starting", "recording")
    job1 = m.autocal["cam"]
    for cid in ("cam", "cam2"):                                                    # двойной клик и подгонка другой камеры: заданий не прибавляется
        with pytest.raises(RuntimeError):
            start(cid)
    assert m.autocal["cam"] is job1 and "cam2" not in m.autocal
    job1.cancel()                                                                  # «Отмена» → сразу «Подогнать» снова
    assert not job1.running
    second = start()
    job2 = m.autocal["cam"]
    assert job2 is not job1 and second["state"] in ("starting", "recording") and job2.running
    with pytest.raises(RuntimeError):
        start()
    job2.cancel()
    job1.join(3)
    job2.join(3)
    assert not job1.is_alive() and not job2.is_alive()
    assert m.autocal["cam"].status()["state"] == "cancelled"
    start().get("state")                                                           # и после второй отмены снова можно
    m.autocal["cam"].cancel()
    m.autocal["cam"].join(3)


def test_battle_recording_keeps_75s_floor_and_trainer_is_30s():
    m = _fake_manager()
    server.Manager.autocal_start(m, "cam", [], 30)                                 # боевой путь: 30 с подтягиваются до 75 с, шаг записи 1 с, 40 кадров
    j = m.autocal["cam"]
    assert (j.seconds, j.rec_step, j.min_frames) == (75, aj.REC_STEP_S, 40)
    j.cancel()
    j.join(3)
    m2 = _fake_manager()
    tr = types.SimpleNamespace(_lock=threading.RLock(), worker=lambda cam: None, manager=lambda: types.SimpleNamespace(
        autocal_start=lambda cam, zones, seconds, **kw: server.Manager.autocal_start(m2, cam, zones, seconds, **kw)))
    motion_trainer.Trainer.autocal_start(tr, "cam")                                 # учебный путь: по умолчанию 30 с
    j = m2.autocal["cam"]
    assert j.seconds == 30 and j.rec_step == motion_trainer.AUTOCAL_REC_STEP
    j.cancel()
    j.join(3)
