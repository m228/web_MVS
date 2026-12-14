"""Лёгкий показ (preview_cache): порядок источников, запрос не ждёт камеру, защита от блокировки входа."""
import cv2
import numpy as np
import pytest

import preview_cache as pc

JPEG = cv2.imencode(".jpg", np.full((720, 1280, 3), 90, np.uint8))[1].tobytes()


def size(jpeg):
    h, w = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR).shape[:2]
    return w, h


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Worker:
    def __init__(self, frame=None, url="rtsp://admin:pw@10.0.0.5:554/cam/realmonitor?channel=1&subtype=0"):
        self.last_frame, self.rtsp_url = frame, url

    def _apply_digital_zoom(self, frame):
        return frame


def make(workers=None, cameras=None, motion=None, http=None, grab=None):
    calls = {"http": [], "grab": [], "motion": []}
    clock = Clock()

    def http_fn(url, path):
        calls["http"].append(path)
        return http(path) if http else None

    def grab_fn(url, width):
        calls["grab"].append(url)
        return grab

    def shot(serial, width):
        calls["motion"].append(serial)
        return (JPEG, 1280, 720)

    p = pc.Previews(lambda: workers or {}, lambda: cameras or [], lambda: motion or {}, shot, grab_fn,
                    http_fn=http_fn, clock=clock, start_threads=False)
    return p, calls, clock


def run(p, serial, width=640):
    p.get(serial, width)
    while not p._queue.empty():
        p.refresh(p._queue.get())
    return p.get(serial, width)


CAMS = [{"serial": "c1", "url": "rtsp://admin:pw@10.0.0.5:554/cam/realmonitor?channel=2&subtype=0"}]


def test_running_capture_answers_at_once():
    p, calls, _ = make(workers={"c1": Worker(np.zeros((720, 1280, 3), np.uint8))})
    jpeg, age, source = p.get("c1", 640)
    assert source == "app" and age == 0 and size(jpeg) == (640, 360)
    assert not calls["http"] and not calls["grab"] and p._queue.empty()


def test_request_never_waits_for_camera():
    p, calls, _ = make(cameras=CAMS, http=lambda path: JPEG)
    assert p.get("c1")[0] is None and not calls["http"], "первый запрос только ставит задачу в очередь"
    p.get("c1")
    assert p._queue.qsize() == 1, "вторая задача на ту же камеру не ставится"


def test_motion_frame_first_when_fresh():
    motion = {"cameras": {"c1": {"connected": True, "age_s": 1.0}}}
    p, calls, _ = make(cameras=CAMS, motion=motion)
    assert run(p, "c1")[2] == "motion" and not calls["http"]


def test_stale_motion_frame_is_not_used():
    motion = {"cameras": [{"id": "c1", "connected": True, "age_s": 40.0}]}
    p, calls, _ = make(cameras=CAMS, motion=motion, http=lambda path: JPEG)
    assert run(p, "c1")[2] == "camera" and not calls["motion"]


def test_http_remembers_working_path_and_refreshes_after_period():
    p, calls, clock = make(cameras=CAMS, http=lambda path: JPEG if "ISAPI" in path else None)
    jpeg, _, source = run(p, "c1", 320)
    assert source == "camera" and size(jpeg) == (320, 180)
    assert calls["http"] == ["/cgi-bin/snapshot.cgi?channel=2", "/ISAPI/Streaming/channels/201/picture"]
    run(p, "c1", 320)
    assert len(calls["http"]) == 2, "кадр свежий — к камере не ходим"
    clock.t += pc.FRESH_S + 0.1
    run(p, "c1", 320)
    assert calls["http"][2:] == ["/ISAPI/Streaming/channels/201/picture"]


def test_wrong_password_stops_http_for_ten_minutes():
    def refuse(path):
        raise pc.AuthError("401")

    p, calls, clock = make(cameras=CAMS, http=refuse)
    run(p, "c1")
    assert len(calls["http"]) == 1, "после отказа другие адреса не пробуем"
    for _ in range(5):
        clock.t += 60
        run(p, "c1")
    assert len(calls["http"]) == 1
    clock.t += pc.AUTH_BACKOFF_S
    run(p, "c1")
    assert len(calls["http"]) == 2


def test_rtsp_grab_is_last_and_rare():
    p, calls, clock = make(cameras=CAMS, grab=JPEG)
    assert run(p, "c1")[2] == "rtsp" and len(calls["grab"]) == 1
    for _ in range(3):
        clock.t += pc.FRESH_S + 0.1
        run(p, "c1")
    assert len(calls["grab"]) == 1, "не чаще раза в %s с" % pc.GRAB_EVERY_S


def test_old_picture_is_not_shown_as_current():
    p, _, clock = make(cameras=CAMS, http=lambda path: JPEG)
    assert run(p, "c1")[0]
    clock.t += pc.STALE_S + 1
    assert p.get("c1")[0] is None


def test_unknown_camera_gives_nothing():
    p, calls, _ = make()
    assert run(p, "nope")[0] is None and not calls["http"] and not calls["grab"]


@pytest.mark.parametrize("url, first", [
    ("rtsp://a:b@1.2.3.4/Streaming/Channels/101", "/ISAPI/Streaming/channels/101/picture"),
    ("rtsp://a:b@1.2.3.4/cam/realmonitor?channel=3&subtype=1", "/cgi-bin/snapshot.cgi?channel=3"),
    ("rtsp://a:b@1.2.3.4/stream1", "/cgi-bin/snapshot.cgi?channel=1"),
])
def test_snapshot_paths(url, first):
    assert pc.snapshot_paths(url)[0] == first


def test_http_snapshot_needs_login():
    assert pc.http_snapshot("rtsp://10.0.0.5/stream1", "/x") is None
