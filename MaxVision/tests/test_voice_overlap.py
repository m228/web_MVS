"""voice_service: деление окна, где второй звук поднялся поверх первого (audio.split_points, Detector parts) и второе мнение (overlap.refine)."""
import sys
from pathlib import Path

import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[1] / "voice_service"))     # в конец: server.py есть и у других сервисов

import audio  # noqa: E402
import overlap  # noqa: E402

rng = np.random.default_rng(7)


def noise(seconds, level=0.001):
    return (rng.standard_normal(int(seconds * audio.SR)) * level).astype(np.float32)


def feed(det, x):
    out = []
    for i in range(0, len(x), audio.SR // 10):
        out += det.feed(x[i:i + audio.SR // 10])
    return out


def two_sounds():
    """Первый звук 3 с, провал на 1 с (выше порога, ≈9 дБ вниз), второй громче на 18 дБ — одно окно без тишины."""
    return np.concatenate((noise(40), noise(3, 0.15), noise(1, 0.05), noise(3, 0.4), noise(15)))


def test_second_sound_on_top_gives_one_window_with_two_parts():
    events = feed(audio.Detector(30), two_sounds())
    assert len(events) == 1, "окно по-прежнему одно: целиком оно классифицируется как раньше"
    parts = events[0]["parts"]
    assert len(parts) == 2 and parts[0]["at_s"] < parts[1]["at_s"]
    assert 3.0 < parts[1]["at_s"] - parts[0]["at_s"] < 5.0
    assert parts[1]["peak_db"] > parts[0]["peak_db"] + 5


def test_part_clip_hides_the_neighbour_sound():
    e = feed(audio.Detector(30), two_sounds())[0]
    second = e["parts"][1]["clip"]
    assert len(second) == int(audio.WINDOW_S * audio.SR)
    assert np.abs(second[:audio.SR // 2]).max() < 1e-6, "до начала второго звука клип тихий"
    assert np.abs(second).max() > 0.2
    first = e["parts"][0]["clip"]
    assert np.abs(first[-audio.SR // 2:]).max() < 1e-6 or len(first) < audio.WINDOW_S * audio.SR, "после первого звука клип тихий"


def test_steady_sound_has_no_parts():
    e = feed(audio.Detector(30), np.concatenate((noise(40), noise(4, 0.3), noise(15))))[0]
    assert "parts" not in e


def test_split_can_be_switched_off():
    e = feed(audio.Detector(30, split=False), two_sounds())[0]
    assert "parts" not in e


def test_gap_s_is_a_parameter():
    x = np.concatenate((noise(40), noise(2, 0.3), noise(1.0), noise(2, 0.3), noise(15)))      # уровень сглажен по 0,5 с: настоящая тишина ≈0,5 с
    assert len(feed(audio.Detector(30), x)) == 1, "тишина короче 0,7 с — один звук"
    assert len(feed(audio.Detector(30, gap_s=0.3), x)) == 2


class FakeModel:
    """Целое окно «сосед», второй кусок — свой сброс; кусок отличает по тому, что в клипе до его середины тишина."""
    def __init__(self, path):
        self.path = path

    def info(self):
        return {"name": "best.pt", "classes": ["1_pervyj", "3_sosed"]}

    def predict(self, image):
        return {"3_sosed": 0.99, "1_pervyj": 0.01} if not getattr(FakeModel, "own", False) else {"1_pervyj": 0.97, "3_sosed": 0.03}


def test_server_classify_stores_own_sound_found_under_neighbour(tmp_path):
    import importlib.util
    import sqlite3
    import pytest
    for lib in ("PIL", "matplotlib", "fastapi"):
        pytest.importorskip(lib)
    spec = importlib.util.spec_from_file_location("voice_server_ovl", Path(__file__).resolve().parents[1] / "voice_service" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "best.pt").write_bytes(b"PT" + b"0" * 2000)
    answers = iter([False, False, True])                # целое окно «сосед», первый кусок «сосед», второй кусок — свой

    class Seq(FakeModel):
        def predict(self, image):
            FakeModel.own = next(answers)
            return super().predict(image)

    app = server.create_app(model_dir=tmp_path / "model", data_dir=tmp_path / "data", model_factory=Seq, listen=False)
    e = feed(audio.Detector(30), two_sounds())[0]
    for p in e["parts"]:
        p["ts"] = 1000.0 + p.pop("at_s")
    event = {**e, "ts": 1000.0 + 40.0, "camera": "c1", "camera_name": "ИОП 2"}
    event["dur_s"] = 9.0                                # окно длиннее 7 с, как при настоящей склейке
    app.state.classify(event)
    rows = sqlite3.connect(str(tmp_path / "data" / "voice.db")).execute("SELECT cls, ts FROM events ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["3_sosed", "1_pervyj"], "окно записано как «сосед», свой звук добавлен отдельной строкой"


def ev(dur, parts):
    return {"dur_s": dur, "parts": [{"ts": 100.0 + i, "clip": None, "peak_db": 40.0, "dur_s": d} for i, d in enumerate(parts)]}


def test_refine_finds_own_sound_under_long_neighbour():
    answers = iter([{"3_sosed": 0.99, "1_pervyj": 0.01}, {"1_pervyj": 0.97, "3_sosed": 0.03}])
    out = overlap.refine(ev(9.0, [4.0, 3.0]), "3_sosed", lambda clip: next(answers))
    assert len(out) == 1 and out[0]["cls"] == "1_pervyj" and out[0]["ts"] == 101.0 and out[0]["conf"] == 0.97


def test_refine_does_nothing_for_other_classes_and_short_windows():
    boom = lambda clip: (_ for _ in ()).throw(AssertionError("модель не должна вызываться"))  # noqa: E731
    assert overlap.refine(ev(9.0, [4.0, 3.0]), "2_vtoroj", boom) == []
    assert overlap.refine(ev(4.0, [2.0, 2.0]), "3_sosed", boom) == []
    assert overlap.refine({"dur_s": 9.0}, "3_sosed", boom) == []


def test_refine_ignores_neighbour_noise_and_unsure_parts():
    for probs in ({"3_sosed": 0.98, "1_pervyj": 0.02}, {"4_shum": 0.95, "1_pervyj": 0.05}, {"1_pervyj": 0.7, "2_vtoroj": 0.3}):
        assert overlap.refine(ev(9.0, [4.0, 3.0]), "3_sosed", lambda clip, p=probs: p) == []
    assert overlap.refine(ev(9.0, [0.8, 0.7]), "3_sosed", lambda clip: {"1_pervyj": 1.0}) == [], "слишком короткие куски"
