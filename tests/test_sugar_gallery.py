"""Gallery profiles, uploads, persistence and camera export without any live source."""
import base64
import importlib.util
import json
from pathlib import Path
import sys
import time
import zipfile

import cv2
import numpy as np
import pytest

MS = Path(__file__).resolve().parents[1] / "motion_service"
sys.path.insert(0, str(MS))
import motion_engine as me
import sugar_gallery as sg

BOX = [[0, 0], [99, 0], [99, 59], [0, 59]]


def zone(**kw):
    return dict(id="z1", motion=False, points=BOX, fill_metric="empty", sugar=kw)


def row(v, white=False, enabled=True):
    ref = {"g": [v] * 1024}
    if white:
        ref["b"] = [v / 10] * 1024
    return dict(enabled=enabled, sample=ref)


@pytest.mark.parametrize("kind", ["white", "empty"])
def test_limit_and_median(kind):
    rows = [row(i, kind == "white") for i in [100, 110, 120, 130, 140, 150, 160, 170, 180, 250]]
    raw = zone(gallery={kind: rows})
    cfg = me._norm_zone(raw, "z")
    assert me._norm_zone(cfg, "z") == cfg
    ref = cfg["sugar"]["white"] if kind == "white" else cfg["empty"]
    assert ref["g"] == [145] * 1024
    if kind == "white":
        assert ref["b"] == [14.5] * 1024
    rows[0]["enabled"] = False
    cfg = me._norm_zone(raw, "z")
    ref = cfg["sugar"]["white"] if kind == "white" else cfg["empty"]
    assert ref["g"][0] == 150
    rows.append(row(100, kind == "white"))
    with pytest.raises(ValueError):
        me._norm_zone(raw, "z")


def test_no_active_empty_overrides_cached_reference():
    raw = zone(gallery={"empty": [row(100, enabled=False)], "white": [row(210, True)]})
    raw["empty"] = row(110)["sample"]
    cfg = me._norm_zone(raw, "z")
    assert "empty" not in cfg
    z = me.ZoneRT(cfg, (100, 60), (100, 60))
    z.step_color(np.full((60, 100, 3), 210, np.uint8), 0)
    assert z.fill is None and z.sugar["fill"] is None and z.sugar["score"] is not None


def request(kind, ext, value):
    raw = cv2.imencode(ext, np.full((60, 100, 3), value, np.uint8))[1].tobytes()
    return raw, dict(what="sugar_file_" + kind, points=BOX, frame_size=[100, 60],
                     photo=base64.b64encode(raw).decode(), photo_ts=1700000000)


def test_wrong_shape_and_bad_image(tmp_path):
    _, req = request("empty", ".jpg", 130)
    for change in (dict(frame_size=[100, 100]), dict(photo="AAAA"), dict(photo="!")):
        with pytest.raises(ValueError):
            sg.upload(tmp_path, "cam", {**req, **change})
    assert not list(tmp_path.iterdir())


def test_motion_upload_restart_export_and_delete(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from camera_pack import CameraPack
    spec = importlib.util.spec_from_file_location("gallery_motion_server", MS / "server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setenv("MOTION_AUTORECORD", "0")
    monkeypatch.setenv("MOTION_SHOTS_MIN", "0")
    root = tmp_path / "motion_service" / "data"
    cfg = dict(cameras=[dict(id="cam", enabled=False, url="", frame_size=[100, 60], zones=[zone()])])
    originals = {}
    with TestClient(mod.create_app(root)) as client:
        assert client.get("/health").json()["sugar_gallery"]
        assert client.put("/config", json=cfg).status_code == 200
        refs = {}
        for kind, ext, v in [("empty", ".jpg", 120), ("white", ".png", 220)]:
            raw, req = request(kind, ext, v)
            response = client.post("/cameras/cam/window_sample", json=req)
            sample = response.json()[kind]
            originals[sample["photo"]] = raw
            refs[kind] = [dict(enabled=kind == "white", sample=sample)]
        cfg["cameras"][0]["zones"] = [zone(gallery=refs)]
        assert client.put("/config", json=cfg).status_code == 200
    with TestClient(mod.create_app(root)) as client:
        saved = client.get("/config").json()
        z = saved["cameras"][0]["zones"][0]
        assert z["sugar"]["gallery"] == refs
        assert "empty" not in z
        pack = CameraPack(tmp_path, "cam", lambda: "")
        pack.out_dir.mkdir(parents=True, exist_ok=True)
        pack._build(tmp_path / "out.zip", time.time()-60, time.time(), ({"photos"}, "cam", None))
        with zipfile.ZipFile(tmp_path / "out.zip") as archive:
            rows = json.loads(archive.read("sugar_refs/gallery.json"))
            assert len(rows) == 2 and not rows[0]["enabled"]
            for name, raw in originals.items():
                assert archive.read("sugar_refs/" + name) == raw
        z["sugar"]["gallery"]["white"].clear()
        z["sugar"]["gallery"]["empty"][0]["enabled"] = True
        checked = client.put("/config", json=saved).json()["cameras"][0]["zones"][0]
        assert checked["empty"]["g"][0] == 120 and "white" not in checked["sugar"]
        assert len(list(sg.folder(root, "cam").iterdir())) == 1


def test_old_motion_must_not_silently_discard_gallery(monkeypatch):
    import motion_client
    monkeypatch.setattr(motion_client, "health", lambda _: {"version": "3.0.92"})
    cfg = dict(cameras=[dict(zones=[zone(gallery={})])])
    assert "error" in motion_client.put_config("", cfg)
    monkeypatch.setattr(motion_client, "health", lambda _: None)
    assert motion_client.put_config("", cfg)["transportError"]
