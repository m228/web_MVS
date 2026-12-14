"""«Сбор данных» (data_pack.py): состав архива, пароли не уезжают, пишущийся кусок не берётся, отказ сервисов и диска, отмена;
звук за 14 суток не удаляется лимитом записи; уровень звука по секундам из сервиса движения."""
import json
import sys
import time
import zipfile
from pathlib import Path

import pytest

import data_pack

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "motion_service"))
import motion_videorec  # noqa: E402

PASSWORD = "s3cr@t pass"
CFG = {"cameras": [
    {"id": "rtsp_4", "name": "ИОП 2", "url": "rtsp://admin:%s@10.0.0.3:554/cam" % PASSWORD, "groups": [{"type": "kiln_sound", "threshold_db": 20.0}]},
    {"id": "rtsp_2", "name": "ИОП", "url": "http://10.0.0.2/video?password=%s" % "qwerty123", "groups": []},
], "plc": {"password": "plcpass99", "ip": "10.0.0.9"}}


def stamp(ago_s):
    return time.strftime("%Y%m%d_%H%M%S", time.localtime(time.time() - ago_s))


def make(path, size=1000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path.name


@pytest.fixture
def plant(tmp_path, monkeypatch):
    sound, other = tmp_path / "video_rec" / "rtsp_4", tmp_path / "video_rec" / "rtsp_2"
    f = {"new": make(sound / (stamp(3600) + "_audio.mka")), "two": make(sound / (stamp(2 * 86400) + "_audio.mka")),
         "old": make(sound / (stamp(9 * 86400) + "_audio.mka")), "clip": make(sound / (stamp(3500) + "_clip.mkv"), 5000),
         "done_raw": make(sound / (stamp(1300) + ".mkv")), "writing": make(sound / (stamp(100) + ".mkv")),
         "other": make(other / (stamp(3600) + "_audio.mka"))}
    (tmp_path / "voice_service" / "model").mkdir(parents=True)
    (tmp_path / "voice_service" / "model" / "m.pt").write_bytes(b"model")
    (tmp_path / "voice_service" / "service.log").write_bytes(("слушаю rtsp://admin:%s@10.0.0.3/cam\n" % PASSWORD).encode("utf-8") + b"\xff\xfe bad\n")
    rec = {"limit_gb": 20, "cameras": {"rtsp_4": {"folder": str(sound), "on": True, "keep": "events"}, "rtsp_2": {"folder": str(other), "on": False}}}
    mc, vc = data_pack.motion_client, data_pack.voice_client
    monkeypatch.setattr(mc, "get_config", lambda url: json.loads(json.dumps(CFG)))
    monkeypatch.setattr(mc, "video_rec", lambda url: rec)
    monkeypatch.setattr(mc, "sound_csv", lambda url, cam, window=0: b"ts;time;level_db\n1;x;2.0\n")
    monkeypatch.setattr(mc, "logs", lambda url, n=100: {"lines": ["rtsp://u:%s@h/x" % PASSWORD]})
    monkeypatch.setattr(vc, "events_csv", lambda url, timeout=30: "время;класс\n".encode("utf-8"))
    monkeypatch.setattr(vc, "health", lambda url, timeout=1: {"version": "3.0.3"})
    monkeypatch.setattr(vc, "state", lambda url: {"model": {"name": "m.pt"}, "cameras": []})
    monkeypatch.setattr(vc, "models", lambda url: {"current": "m.pt"})
    col = data_pack.Collector(tmp_path, lambda: "http://m", lambda: "http://v", lambda: "9.9.9")
    return col, f, tmp_path


def collect(col, **kw):
    assert col.start(**kw).get("state") in ("running", "done")
    col.join(30)
    s = col.status()
    assert s["state"] == "done", s
    return zipfile.ZipFile(col.file(s["file"])), s


def test_zip_has_period_audio_of_sound_camera_only_and_no_passwords(plant):
    col, f, _ = plant
    z, s = collect(col, days=3)
    names = z.namelist()
    assert z.testzip() is None and s["percent"] == 100
    assert sorted(n for n in names if n.startswith("audio/")) == sorted("audio/rtsp_4/" + f[k] for k in ("new", "two"))
    for need in ("voice_events.csv", "sound_level/rtsp_4.csv", "config/motion_config.json", "config/video_rec.json",
                 "logs/voice_service.log", "logs/motion_service.json", "info.json"):
        assert need in names
    assert not any(n.startswith(("video/", "model/")) for n in names)
    for n in names:
        if not n.startswith("audio/"):
            text = z.read(n).decode("utf-8", "replace")
            assert PASSWORD not in text and "qwerty123" not in text and "plcpass99" not in text and "admin:" not in text, n
    info = json.loads(z.read("info.json"))
    assert info["audio_files"] == 2 and info["app_version"] == "9.9.9" and info["warnings"] == []


def test_all_period_video_and_model_skip_the_piece_being_written(plant):
    col, f, _ = plant
    z, _s = collect(col, days=0, video=True, model=True)
    names = z.namelist()
    assert "audio/rtsp_4/" + f["old"] in names and "video/rtsp_4/" + f["clip"] in names and "video/rtsp_4/" + f["done_raw"] in names
    assert "video/rtsp_4/" + f["writing"] not in names and "model/m.pt" in names
    assert not any("rtsp_2/" in n and n.startswith("audio/") for n in names)


def test_dead_services_still_give_zip_with_warnings(plant, monkeypatch):
    col, _f, _ = plant
    monkeypatch.setattr(data_pack.voice_client, "events_csv", lambda url, timeout=30: None)
    monkeypatch.setattr(data_pack.motion_client, "video_rec", lambda url: {"error": "сервис движения не отвечает"})
    z, s = collect(col, days=1)
    assert "info.json" in z.namelist() and any("Voice_Service" in w for w in s["warnings"]) and any("звук не взят" in w for w in s["warnings"])


def test_no_space_is_an_error_and_leaves_nothing(plant, monkeypatch):
    col, _f, tmp = plant
    monkeypatch.setattr(data_pack, "MIN_FREE_BYTES", 1 << 60)
    col.start(days=3)
    col.join(30)
    s = col.status()
    assert s["state"] == "error" and "мало места" in s["error"] and list((tmp / "export").iterdir()) == []


def test_cancel_bad_period_and_only_two_zips_kept(plant, monkeypatch):
    col, _f, tmp = plant
    assert "error" in col.start(days=7) and "error" in col.start(days="abc")
    real = data_pack.motion_client.get_config
    monkeypatch.setattr(data_pack.motion_client, "get_config", lambda url: (col.cancel(), real(url))[1])
    col.start(days=3)
    col.join(30)
    assert col.status()["state"] == "cancelled" and list((tmp / "export").iterdir()) == []
    monkeypatch.setattr(data_pack.motion_client, "get_config", real)
    for n in ("datapack_20200101_000000.zip", "datapack_20200102_000000.zip"):
        (tmp / "export" / n).write_bytes(b"old")
    _z, s = collect(col, days=1)
    kept = sorted(p.name for p in (tmp / "export").iterdir())
    assert kept == ["datapack_20200102_000000.zip", s["file"]]
    assert col.file("../voice_service/service.log") is None and col.file("datapack_x.zip") is None


def test_ready_zip_is_offered_after_restart(plant):
    col, _f, tmp = plant
    _z, s = collect(col, days=1)
    again = data_pack.Collector(tmp, lambda: "", lambda: "").status()
    assert again["state"] == "done" and again["file"] == s["file"] and again["size"] == s["size"]


def test_limit_keeps_fresh_audio_but_removes_old_audio_and_video(tmp_path):
    rec = motion_videorec.VideoRec(tmp_path, lambda: [], ffmpeg=lambda: None)
    d = tmp_path / "video_rec" / "rtsp_4"
    fresh = [make(d / (stamp(a * 86400) + "_audio.mka"), 3000) for a in (0.1, 13)]
    old = make(d / (stamp(15 * 86400) + "_audio.mka"), 3000)
    clips = [make(d / (stamp(a) + "_clip.mkv"), 3000) for a in (7200, 600)]
    rec.limit_gb = 4000 / (1 << 30)                     # места на один файл сверх свежего звука
    assert rec.purge() == 2
    left = sorted(p.name for p in d.iterdir())
    assert left == sorted(fresh + [clips[1]]) and old not in left and clips[0] not in left
    assert rec.status()["audio_keep_days"] == 14


def test_motion_service_gives_sound_level_by_seconds(tmp_path):
    """Настоящий сервис движения на свободном порту и клиент приложения."""
    uvicorn = pytest.importorskip("uvicorn")
    import socket
    import threading
    import motion_store
    import server as srv
    cams = [{"id": "rtsp_4", "name": "ИОП 2", "url": "", "enabled": False,
             "groups": [{"id": "g1", "name": "звук", "type": "kiln_sound", "zones": []}]}, {"id": "rtsp_2", "name": "ИОП", "url": "", "enabled": False}]
    (tmp_path / "motion_config.json").write_text(json.dumps({"cameras": cams}), encoding="utf-8")
    store = motion_store.store_for(tmp_path)
    now = int(time.time())
    for i in range(5):
        store.add_sound("rtsp_4", now - 10 + i, 12.5 + i, 0)
    store.flush()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(srv.create_app(tmp_path), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d" % port
    try:
        end = time.time() + 10
        while not server.started and time.time() < end:
            time.sleep(0.05)
        for window in (60, 0):
            lines = data_pack.motion_client.sound_csv(url, "rtsp_4", window).decode("utf-8").splitlines()
            assert lines[0] == "ts;time;level_db" and len(lines) == 6 and lines[-1].endswith(";16.5")
        assert data_pack.motion_client.sound_csv(url, "rtsp_2") is None
    finally:
        server.should_exit = True
        thread.join(30)
