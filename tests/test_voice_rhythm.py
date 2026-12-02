"""voice_service/rhythm.py: «ожидаемые» сброс и засыпка своей печи там, где их закрыл длинный звук соседа."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "voice_service"))                    # в конец: server.py есть и у других сервисов

import rhythm  # noqa: E402

P, GAP, T0 = 230.0, 36.0, 1000.0


def cycles(n, start=T0):
    ev = []
    for i in range(n):
        t = start + i * P
        ev += [[t, "1_pervyj", 1.0, 50, 4.0], [t + GAP, "2_vtoroj", 1.0, 60, 10.0]]
    return ev


def test_nothing_to_guess_when_all_present():
    assert rhythm.guess(cycles(12)) == []


def test_drop_hidden_under_long_neighbor_sound():
    hidden = T0 + 5 * P
    ev = [e for e in cycles(12) if e[0] != hidden] + [[hidden - 2, "3_sosed", 0.99, 50, 9.5]]
    g = rhythm.guess(sorted(ev))
    assert [k for _, k in g] == ["drop"] and abs(g[0][0] - hidden) < 1


def test_load_hidden_under_neighbor_sound():
    hidden = T0 + 4 * P + GAP
    ev = [e for e in cycles(12) if e[0] != hidden] + [[hidden - 3, "3_sosed", 0.99, 50, 10.0]]
    g = rhythm.guess(sorted(ev))
    assert [k for _, k in g] == ["load"] and abs(g[0][0] - hidden) < 1


def test_drop_and_its_load_both_hidden():
    hidden = T0 + 5 * P
    ev = [e for e in cycles(12) if not hidden - 1 <= e[0] <= hidden + GAP + 1] + [[hidden - 2, "3_sosed", 0.99, 50, 10.0], [hidden + GAP - 3, "3_sosed", 0.99, 50, 10.0]]
    g = rhythm.guess(sorted(ev))
    assert [k for _, k in g] == ["drop", "load"]


def test_pause_is_not_guessed():
    # печь простояла: интервал 385 с (1,67 периода), не кратен — звук не терялся
    ev = cycles(6) + cycles(6, start=T0 + 5 * P + 385.0)
    assert rhythm.guess(ev) == []


def test_short_neighbor_sound_hides_nothing():
    hidden = T0 + 5 * P
    ev = [e for e in cycles(12) if e[0] != hidden] + [[hidden, "3_sosed", 0.99, 40, 3.0]]
    assert rhythm.guess(sorted(ev)) == []


def test_needs_enough_history():
    assert rhythm.guess(cycles(3)) == []


def test_history_endpoint_returns_guessed(tmp_path):
    import importlib.util
    import pytest
    for lib in ("PIL", "matplotlib", "httpx"):
        pytest.importorskip(lib)
    from fastapi.testclient import TestClient
    spec = importlib.util.spec_from_file_location("voice_server", ROOT / "voice_service" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    app = server.create_app(model_dir=tmp_path / "m", data_dir=tmp_path / "d", cameras=lambda: [], listen=False)
    with TestClient(app) as c:
        r = c.get("/history?camera=x&window=3600").json()
    assert r["events"] == [] and r["guessed"] == []
