"""Учебный набор тренажёра: манифест (размер + sha256), проверка «на месте», докачка только недостающего, урок «Лента» опирается на настоящие элементы."""
import hashlib
import http.server
import json
import re
import sys
import threading
from functools import partial
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motion_service"))
sys.path.insert(0, str(ROOT / "scripts"))

import make_trainer_manifest  # noqa: E402
import trainer_api  # noqa: E402
import trainer_pack  # noqa: E402


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def remote(tmp_path):
    """Свой «релиз»: папка, которую отдаёт локальный http-сервер; считает, что и сколько раз запросили."""
    src = tmp_path / "remote"
    src.mkdir()
    hits = []

    class H(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            hits.append(self.path.lstrip("/"))
            super().do_GET()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(H, directory=str(src)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield src, "http://127.0.0.1:%d/" % srv.server_port, hits
    srv.shutdown()


def _publish(src: Path, base: str, blobs: dict) -> dict:
    for n, b in blobs.items():
        (src / n).write_bytes(b)
    return {"base_url": base, "files": {n: {"size": len(b), "sha256": _sha(b)} for n, b in blobs.items()}}


def test_check_ok_missing_bad_and_cache(tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    pack.mkdir()
    m = {"files": {"a.mp4": {"size": 3, "sha256": _sha(b"abc")}, "b.mp4": {"size": 3, "sha256": _sha(b"xyz")}, "c.mp4": {"size": 1, "sha256": _sha(b"q")}}}
    (pack / "a.mp4").write_bytes(b"abc")
    (pack / "b.mp4").write_bytes(b"xxx")                    # размер тот же, содержимое другое
    assert trainer_pack.check(pack, m, ["a.mp4", "b.mp4", "c.mp4", "own.mp4"]) == {"a.mp4": "ok", "b.mp4": "bad", "c.mp4": "missing", "own.mp4": "missing"}
    (pack / "c.mp4").write_bytes(b"qq")                     # не тот размер: bad без хэша
    (pack / "own.mp4").write_bytes(b"1")                    # нет в манифесте: годится любой
    calls = []
    real = trainer_pack.sha256_file
    monkeypatch.setattr(trainer_pack, "sha256_file", lambda p: calls.append(p.name) or real(p))
    assert trainer_pack.check(pack, m, ["a.mp4", "b.mp4", "c.mp4", "own.mp4"]) == {"a.mp4": "ok", "b.mp4": "bad", "c.mp4": "bad", "own.mp4": "ok"}
    assert calls == []                                      # a и b уже проверены и не менялись: хэш заново не считается


def test_downloads_once_then_nothing(tmp_path, remote):
    src, base, hits = remote
    m = _publish(src, base, {"a.mp4": b"a" * 5000, "b.mp4": b"b" * 7000})
    pack = tmp_path / "pack"
    d = trainer_pack.Downloader(pack, m)
    st = d.start(["a.mp4", "b.mp4"], wait=True)
    assert not st["running"] and not st["errors"] and st["total"] == 12000 and st["done"] == 12000
    assert trainer_pack.check(pack, m, ["a.mp4", "b.mp4"]) == {"a.mp4": "ok", "b.mp4": "ok"}
    assert sorted(hits) == ["a.mp4", "b.mp4"] and not list(pack.glob("*.part"))
    st = trainer_pack.Downloader(pack, m).start(["a.mp4", "b.mp4"], wait=True)       # второй раз: всё на месте, в сеть не ходим
    assert st["total"] == 0 and not st["running"] and sorted(hits) == ["a.mp4", "b.mp4"]


def test_redownloads_only_deleted_or_broken(tmp_path, remote):
    src, base, hits = remote
    m = _publish(src, base, {"a.mp4": b"a" * 100, "b.mp4": b"b" * 200, "c.mp4": b"c" * 300})
    pack = tmp_path / "pack"
    trainer_pack.Downloader(pack, m).start(["a.mp4", "b.mp4", "c.mp4"], wait=True)
    hits.clear()
    (pack / "a.mp4").unlink()                               # удалили
    (pack / "b.mp4").write_bytes(b"B" * 200)                # подменили
    trainer_pack.Downloader(pack, m).start(["a.mp4", "b.mp4", "c.mp4"], wait=True)
    assert sorted(hits) == ["a.mp4", "b.mp4"]
    assert trainer_pack.check(pack, m, ["a.mp4", "b.mp4", "c.mp4"]) == {"a.mp4": "ok", "b.mp4": "ok", "c.mp4": "ok"}


def test_corrupt_download_never_replaces_file(tmp_path, remote):
    src, base, _ = remote
    m = _publish(src, base, {"a.mp4": b"a" * 100})
    (src / "a.mp4").write_bytes(b"Z" * 100)                 # на сервере другое содержимое той же длины
    pack = tmp_path / "pack"
    st = trainer_pack.Downloader(pack, m).start(["a.mp4"], wait=True)
    assert "контрольная сумма" in st["errors"]["a.mp4"]
    assert not (pack / "a.mp4").exists() and not list(pack.glob("*.part"))
    (src / "a.mp4").write_bytes(b"a" * 50)                  # обрыв: пришло меньше
    st = trainer_pack.Downloader(pack, m).start(["a.mp4"], wait=True)
    assert "50 из 100" in st["errors"]["a.mp4"] and not (pack / "a.mp4").exists()


def test_unknown_name_and_bad_scheme_are_refused(tmp_path):
    m = {"base_url": "https://example.test/x/", "files": {"a.mp4": {"size": 1, "sha256": "0" * 64}}}
    with pytest.raises(ValueError):
        trainer_pack.Downloader(tmp_path, m).start(["../evil.py"])
    with pytest.raises(ValueError):
        trainer_pack.url_for({"base_url": "http://evil.test/"}, "a.mp4")
    assert trainer_pack.url_for(m, "a b.mp4") == "https://example.test/x/a%20b.mp4"
    assert trainer_pack.url_for({"base_url": "https://x/"}, "a.mp4", "http://127.0.0.1:9/") == "http://127.0.0.1:9/a.mp4"


def test_repo_manifest_covers_every_clip_and_matches_pack_files():
    m = trainer_pack.load_manifest(ROOT / "page" / "static" / "trainer-pack.json")
    assert set(m["files"]) == set(trainer_api.PACK_FILES)
    assert m["base_url"].startswith("https://")
    assert all(int(v["size"]) < 60 * 1024 * 1024 for v in m["files"].values())


def test_api_status_download_and_progress(tmp_path, remote, monkeypatch):
    src, base, hits = remote
    m = _publish(src, base, {n: n.encode() * 50 for n in trainer_api.PACK_FILES})
    page = tmp_path / "page"
    (page / "static").mkdir(parents=True)
    (page / "static" / "trainer-pack.json").write_text(json.dumps(m), encoding="utf-8")
    monkeypatch.setattr(trainer_api.motion_client, "_call", lambda url, path, *a, **k: {"active": False})
    app = FastAPI()
    app.include_router(trainer_api.router(page, tmp_path / "pack", lambda: "http://x", "1"))
    c = TestClient(app)
    st = c.get("/api/trainer/status").json()
    assert st["can_download"] and sorted(st["missing"]) == sorted(trainer_api.PACK_FILES) and not any(st["ready"].values())
    assert st["lessons"]["belt"]["need"] == sum(m["files"][n]["size"] for n in trainer_api.PACK["belt"])
    assert c.post("/api/trainer/pack/download?lesson=нет").status_code == 404
    assert c.post("/api/trainer/pack/download?lesson=belt").status_code == 200
    for _ in range(100):
        if not c.get("/api/trainer/pack/progress").json()["running"]:
            break
        threading.Event().wait(0.05)
    st = c.get("/api/trainer/status").json()
    assert st["ready"]["shafts2"] == st["ready"]["shafts"] is False and st["lessons"]["shafts2"]["files"] == st["lessons"]["shafts"]["files"]      # у части 2 те же ролики
    assert st["ready"]["belt"] and not st["ready"]["juice"] and sorted(hits) == sorted(trainer_api.PACK["belt"])        # скачан только раздел
    assert c.post("/api/trainer/pack/download?lesson=all").status_code == 200
    for _ in range(100):
        if not c.get("/api/trainer/pack/progress").json()["running"]:
            break
        threading.Event().wait(0.05)
    st = c.get("/api/trainer/status").json()
    assert all(st["ready"].values()) and not st["missing"]
    assert st["ready"]["shafts2"] and st["ready"]["shafts"]
    assert len(hits) == len(trainer_api.PACK_FILES)                                                                    # belt второй раз не качался


def test_manifest_script_builds_from_pack(tmp_path):
    for n in trainer_api.PACK_FILES:
        (tmp_path / n).write_bytes(n.encode())
    m = make_trainer_manifest.build(tmp_path)
    assert set(m["files"]) == set(trainer_api.PACK_FILES) and m["files"]["belt_empty.mp4"]["size"] == len(b"belt_empty.mp4")
    assert m["files"]["belt_empty.mp4"]["sha256"] == _sha(b"belt_empty.mp4")


def test_belt_lesson_targets_exist():
    html = (ROOT / "page" / "multi.html").read_text(encoding="utf-8")
    lesson = (ROOT / "page" / "static" / "js" / "trainer" / "lesson-belt.js").read_text(encoding="utf-8")
    scripts = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "page" / "static" / "js" / "multi").glob("*.js"))
    for el in set(re.findall(r"byId\('([A-Za-z0-9_]+)'\)", lesson)):
        assert 'id="%s"' % el in html, el
    for piece in ("data-mm-preset=", "belt: { label: 'Лента'","const blSecGroup", "const BL_DEF", 'data-f="bl:${f}"', "md-zr-", "md-zp-", "data-zt=", "MD.openAll"):
        assert piece in scripts + html, piece
    for f in ("fill_on_pct", "stop_s"):
        assert "'%s'" % f in scripts


def test_default_pack_falls_back_after_invalid_file(tmp_path):
    import io

    calls = []
    data = b"lesson"
    manifest = {"base_url": trainer_pack.GITEA_PACK, "files": {"a.mp4": {"size": len(data), "sha256": _sha(data)}}}

    def open_file(url, timeout):
        calls.append(url)
        return io.BytesIO(b"broken" if url.startswith(trainer_pack.GITEA_PACK) else data)

    status = trainer_pack.Downloader(tmp_path, manifest, opener=open_file).start(["a.mp4"], wait=True)
    assert calls == [trainer_pack.GITEA_PACK + "a.mp4", trainer_pack.GITHUB_PACK + "a.mp4"]
    assert status["done"] == status["total"] == len(data) and not status["errors"]
    assert (tmp_path / "a.mp4").read_bytes() == data
