"""Voice_Service (voice_service/): детектор громких звуков, картинка, запись ответов модели, выбор камер и HTTP — без torch."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SVC = ROOT / "voice_service"
sys.path.append(str(SVC))                    # в конец: server.py есть и у других сервисов

import audio  # noqa: E402
import listener  # noqa: E402
from store import Store  # noqa: E402

rng = np.random.default_rng(1)


def noise(seconds, level=0.001):
    return (rng.standard_normal(int(seconds * audio.SR)) * level).astype(np.float32)


def feed(det, x):
    events = []
    for i in range(0, len(x), audio.SR // 10):
        events += det.feed(x[i:i + audio.SR // 10])
    return events


def test_background_only_gives_nothing():
    det = audio.Detector(30)
    assert feed(det, noise(90)) == [] and not det.listening and abs(det.rel) < 6


def test_loud_sound_becomes_one_event_with_clip():
    det = audio.Detector(30)
    events = feed(det, np.concatenate((noise(40), noise(3, 0.2), noise(15))))
    assert len(events) == 1
    e = events[0]
    assert abs(e["at_s"] - 40) < 0.4 and 2.5 < e["dur_s"] < 4 and e["peak_db"] > 40
    assert len(e["clip"]) == int(audio.WINDOW_S * audio.SR)
    assert np.abs(e["clip"][:audio.SR]).max() < 0.02 < np.abs(e["clip"][2 * audio.SR:3 * audio.SR]).max(), "1,5 с тишины до звука"


def test_short_click_and_quiet_start_are_ignored():
    det = audio.Detector(30)
    assert feed(det, np.concatenate((noise(40), noise(0.1, 0.2), noise(10)))) == []
    early = audio.Detector(30)
    assert feed(early, np.concatenate((noise(10), noise(3, 0.2), noise(10)))) == [], "первые 30 с фона ещё нет"


def test_two_sounds_two_events_and_long_noise_one():
    det = audio.Detector(30)
    two = feed(det, np.concatenate((noise(40), noise(2, 0.2), noise(4), noise(2, 0.2), noise(10))))
    assert len(two) == 2
    long = feed(det, np.concatenate((noise(5), noise(40, 0.2), noise(10))))
    assert len(long) == 1 and long[0]["dur_s"] <= audio.MAX_S + 0.1


def test_background_is_median_of_last_five_minutes():
    det = audio.Detector(30)
    assert det.bg_hist.maxlen == 600                      # 5 минут по значению раз в 0,5 с
    feed(det, noise(60))
    assert det.bg == pytest.approx(float(np.median(det.bg_hist)), abs=0.5)
    zeros = len(det.bg_hist)
    feed(det, np.zeros(20 * audio.SR, np.float32))
    assert len(det.bg_hist) <= zeros + 2, "нули (микрофон выключен) фон не занижают"


def test_picture_size_and_low_frequencies_at_bottom():
    pytest.importorskip("PIL")                   # картинку рисует venv самого сервиса; в venv приложения этих библиотек нет
    pytest.importorskip("matplotlib")
    t = np.arange(int(audio.WINDOW_S * audio.SR)) / audio.SR
    img = np.asarray(audio.picture((0.5 * np.sin(2 * np.pi * 500 * t)).astype(np.float32)), int)
    assert img.shape == (320, 320, 3)
    assert img[290:].sum() > img[:30].sum()


def test_store_and_csv(tmp_path):
    s = Store(tmp_path / "v.db")
    s.add(1000.0, "c1", "ИОП 2", "1_pervyj", 0.9, {"1_pervyj": 0.9, "4_shum": 0.1}, 44.0, 3.0, "best.pt")
    s.add(2000.0, "c2", "", "4_shum", 0.8, {"1_pervyj": 0.2, "4_shum": 0.8}, 33.0, 1.0, "best.pt")
    assert [e["camera"] for e in s.last()] == ["c2", "c1"] and s.last(5, "c1")[0]["probs"]["4_shum"] == 0.1
    lines = s.csv_text().splitlines()
    assert len(lines) == 3 and lines[0].endswith("1_pervyj;4_shum")
    assert lines[1].split(";")[1:] == ["ИОП 2", "1_pervyj", "0,9", "44,0", "3,0", "best.pt", "0,9", "0,1"], "дробные — с запятой, иначе Excel делает даты"
    assert s.history("c1", 0) == [[1000.0, "1_pervyj", 0.9, 44.0, 3.0]] and s.history("c1", 1001) == [] and s.history("c2", 0, 5)[0][1] == "4_shum"
    s.close()


def test_only_cameras_with_sound_checkbox():
    cams = [{"id": "a", "url": "rtsp://u:p@x/1", "groups": [{"type": "kiln_sound", "threshold_db": 24}]},
            {"id": "b", "url": "rtsp://x/2", "groups": [{"type": "sum"}]},
            {"id": "c", "url": "rtsp://x/3", "enabled": False, "groups": [{"type": "kiln_sound"}]}]
    assert listener.sound_cameras(cams) == {"a": ("rtsp://u:p@x/1", 24.0, "a")}
    assert "u:p" not in listener.mask("ошибка rtsp://u:p@x/1")
    cmd = listener.build_cmd("ffmpeg", "rtsp://x/1")
    assert cmd[cmd.index("-ar") + 1] == "32000" and cmd[cmd.index("-allowed_media_types") + 1] == "audio"


class FakeModel:
    def __init__(self, path):
        if not Path(path).read_bytes().startswith(b"PT"):
            raise ValueError("не модель")
        self.name = Path(path).name

    def info(self):
        return {"name": self.name, "classes": ["1_pervyj", "4_shum"], "imgsz": 320, "device": "cpu"}

    def predict(self, image):
        return {"1_pervyj": 0.7, "4_shum": 0.3}


def test_server_upload_classify_and_events(tmp_path):
    for lib in ("PIL", "matplotlib", "httpx"):
        pytest.importorskip(lib)
    from fastapi.testclient import TestClient
    spec = importlib.util.spec_from_file_location("voice_server", SVC / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    app = server.create_app(model_dir=tmp_path / "model", data_dir=tmp_path / "data", model_factory=FakeModel, listen=False)
    event = {"ts": 1000.0, "camera": "c1", "camera_name": "ИОП 2", "peak_db": 40.0, "dur_s": 2.0, "clip": noise(6)}
    with TestClient(app) as c:
        app.state.classify(dict(event))
        assert c.get("/events").json()["events"] == [] and c.get("/health").json()["model"] is None, "без модели ничего не пишется"
        r = c.post("/model/upload?name=../../best.pt", content=b"PT" + b"0" * 2000)
        assert r.status_code == 200, r.text
        assert (tmp_path / "model" / "best.pt").is_file() and c.get("/models").json() == {"files": ["best.pt"], "current": "best.pt"}
        bad = c.post("/model/upload?name=best.pt", content=b"XX" + b"0" * 2000)
        assert bad.status_code == 400 and (tmp_path / "model" / "best.pt").read_bytes().startswith(b"PT"), "битый файл рабочий не затирает"
        app.state.classify(dict(event))
        e = c.get("/events").json()["events"][0]
        assert (e["cls"], e["conf"], e["camera"], e["model"]) == ("1_pervyj", 0.7, "c1", "best.pt")
        assert c.get("/history?camera=c1&window=604800").json()["events"] == [], "событие старше 7 суток в тренд не идёт"
        app.state.classify(dict(event, ts=__import__("time").time() - 100))
        assert c.get("/history?camera=c1&window=3600").json()["events"][0][1] == "1_pervyj"
        assert "1_pervyj" in c.get("/events.csv").content.decode("utf-8-sig")
    again = server.create_app(model_dir=tmp_path / "model", data_dir=tmp_path / "data", model_factory=FakeModel, listen=False)
    with TestClient(again) as c:
        assert c.get("/health").json()["model"]["name"] == "best.pt", "после перезапуска модель та же"


def test_app_starts_voice_service_with_motion_address(tmp_path):
    import services
    d = tmp_path / "voice_service"
    (d / ".venv" / "Scripts").mkdir(parents=True)
    (d / ".venv" / "Scripts" / "python.exe").write_text("")
    (d / "server.py").write_text("")
    act, url, launch = services.decide("voice", {"motion": {"service_url": "http://127.0.0.1:9001"}}, tmp_path)
    assert (act, url) == ("start", "http://127.0.0.1:18775")
    assert launch["env"]["VOICE_PORT"] == "18775" and launch["env"]["MOTION_URL"] == "http://127.0.0.1:9001"
