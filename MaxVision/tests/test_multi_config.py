"""Настройки мультипросмотра одним файлом (multi_config): пароли, копия перед загрузкой, выбор разделов."""
import json

import pytest

import multi_config as mc
import plate_config
import rtsp_store
import save_settings

URL = "rtsp://admin:p@ss#1@10.0.0.5:554/cam/realmonitor?channel=1&subtype=0"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(rtsp_store, "STORE", tmp_path / "rtsp_cameras.json")
    monkeypatch.setattr(save_settings, "STORE", tmp_path / "save_settings.json")
    monkeypatch.setattr(plate_config, "CONFIG_PATH", tmp_path / "plate_config.json")
    monkeypatch.setattr(mc, "BACKUP_DIR", tmp_path / "backups")
    rtsp_store.save({"url": URL, "label": "Печь", "serial": "rtsp_1"})
    save_settings.update("rtsp_1", photo_project="p1")
    state = {"motion": {"cameras": [{"id": "rtsp_1", "url": URL, "zones": []}], "plc": {"password": "plcpw"}}, "only": []}

    def put(cfg):
        state["motion"] = cfg
        return cfg

    state["deps"] = mc.Deps(lambda: state["motion"], put, state["only"].append)
    return state


def test_export_hides_passwords_by_default(env):
    text = json.dumps(mc.export(env["deps"]), ensure_ascii=False)
    assert "p@ss" not in text and "plcpw" not in text and "admin:***@10.0.0.5" in text
    assert "p@ss#1" in json.dumps(mc.export(env["deps"], passwords=True))


def test_import_restores_hidden_passwords_and_makes_backup(env):
    file = mc.export(env["deps"])
    file["sections"]["cameras"][0]["label"] = "Печь 2"
    file["sections"]["motion"]["cameras"][0]["zones"] = [{"id": "z"}]
    r = mc.apply(env["deps"], file, list(mc.SECTIONS))
    assert r["ok"] and r["applied"] == list(mc.SECTIONS), r
    cam = rtsp_store.load()[0]
    assert cam["url"] == URL and cam["label"] == "Печь 2"
    assert env["motion"]["cameras"][0] == {"id": "rtsp_1", "url": URL, "zones": [{"id": "z"}]}
    assert env["motion"]["plc"]["password"] == "plcpw"
    backup = json.loads((mc.BACKUP_DIR / r["backup"]).read_text(encoding="utf-8"))
    assert backup["sections"]["cameras"][0]["label"] == "Печь", "в копии — настройки ДО загрузки"


def test_only_chosen_sections(env):
    file = mc.export(env["deps"])
    file["sections"]["cameras"][0]["label"] = "другое"
    file["sections"]["show"] = {"substream": True, "analysis_only": True}
    r = mc.apply(env["deps"], file, ["show"])
    assert r["applied"] == ["show"] and env["only"] == [True] and rtsp_store.load()[0]["label"] == "Печь"
    assert plate_config.load()["rtsp"]["substream"] is True


def test_unknown_camera_without_password_is_refused_whole(env):
    file = mc.export(env["deps"])
    file["sections"]["cameras"].append({"url": "rtsp://admin:***@10.0.0.9:554/s", "serial": "rtsp_9"})
    file["sections"]["cameras"][0]["label"] = "не должно записаться"
    r = mc.apply(env["deps"], file, ["cameras"])
    assert not r["ok"] and "10.0.0.9" in r["errors"][0]
    assert [c["label"] for c in rtsp_store.load()] == ["Печь"] and "***" not in rtsp_store.STORE.read_text(encoding="utf-8")


def test_import_does_not_delete_cameras(env):
    file = mc.export(env["deps"])
    file["sections"]["cameras"] = []
    assert mc.apply(env["deps"], file, ["cameras"])["ok"] and len(rtsp_store.load()) == 1


def test_autostart_switches_off_microscope_cycle(env):
    plate_config.save({"cycle_autostart": True})
    file = mc.export(env["deps"])
    file["sections"]["layout"] = {"multi_autostart": True, "multi_layout": {"layout": 12, "tiles": ["rtsp_1"]}}
    assert mc.apply(env["deps"], file, ["layout"])["ok"]
    cfg = plate_config.load()
    assert cfg["multi_autostart"] and not cfg["cycle_autostart"] and cfg["multi_layout"]["layout"] == 12


@pytest.mark.parametrize("bad", [None, {}, {"kind": "other", "sections": {}}, {"kind": mc.KIND}])
def test_foreign_file(env, bad):
    r = mc.apply(env["deps"], bad, ["layout"])
    assert not r["ok"] and not mc.BACKUP_DIR.exists()


def test_motion_service_down(env):
    file = mc.export(env["deps"])
    env["motion"] = {"error": "не отвечает"}
    r = mc.apply(env["deps"], file, ["motion"])
    assert not r["ok"] and "не отвечает" in r["errors"][0]
