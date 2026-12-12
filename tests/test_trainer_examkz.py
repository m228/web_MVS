import re
from pathlib import Path

import trainer_api
from motion_service import motion_trainer as mt

JS = Path(__file__).resolve().parents[1] / "page/static/js/trainer"


def test_examkz_has_matching_pack_and_engine_spec():
    spec = mt.LESSONS["examkz"]
    assert spec["start"] in spec["clips"]
    assert set(spec["clips"]) == {"empty", "still", "shafts"}
    assert tuple(spec["clips"].values()) + (spec["up"][0],) == trainer_api.PACK["examkz"]
    assert set(spec["zones"]) == {"motion", "presence", "cycle"}
    assert spec["shafts"] and spec["plc"]
    assert trainer_api.LESSON_SCRIPTS.index("lesson-examkz") < trainer_api.LESSON_SCRIPTS.index("overlay")


def test_examkz_keeps_training_outputs():
    output = {"kind": "holding", "address": 100}
    zone = {"id": "signal", "type": "motion", "out": {**output, "plc": 2}}
    belt = {"id": "belt", "type": "belt"}
    cfg = {"cameras": [{"id": mt.CAMERA_ID, "zones": [zone, belt]}]}
    zones, _ = mt.clean_zones(cfg, "examkz")
    assert [(z["id"], z["out"]) for z in zones] == [("signal", output)]


def test_examkz_test_plc_available():
    assert mt.plc_factory(mt.TEST_HOST) is mt.TEST_PLC
    mt.TEST_PLC.reset()
    try:
        mt.TEST_PLC.write_register(100, 1)
        assert mt.TEST_PLC.snapshot()["registers"] == [{"kind": "holding", "address": 100, "value": 1}]
    finally:
        mt.TEST_PLC.reset()


def test_examkz_menu():
    sections = (JS / "lessons.js").read_text(encoding="utf-8")
    assert re.search(r"id: 'examkz', title: 'Экзамен: КЗ и мультипросмотр'.*ready: true", sections)
    assert "requires" not in re.search(r"\{[^{}]*id: 'examkz'[^{}]*\}", sections).group(0)
