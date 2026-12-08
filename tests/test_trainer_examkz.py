"""Экзамен «КЗ и мультипросмотр»: движковая часть (регистрация урока, зоны/сценарии как у «ПЛК», тестовый контроллер, меню)."""
import re
from pathlib import Path

import trainer_api
from motion_service import motion_trainer as mt

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "page" / "static" / "js" / "trainer"
BELT = ("belt_empty.mp4", "belt_still.mp4", "belt_move.mp4")


def test_examkz_registered_like_plc():
    assert mt.LESSONS["examkz"] == mt.LESSONS["plc"]
    spec = mt.LESSONS["examkz"]
    assert spec["start"] == "move" and spec["zones"] == ("belt",) and spec["groups"] == ("worktimer",) and spec["plc"] is True
    assert tuple(spec["clips"].values()) == BELT
    assert trainer_api.PACK["examkz"] == BELT
    assert "lesson-examkz" in trainer_api.LESSON_SCRIPTS
    assert trainer_api.LESSON_SCRIPTS.index("lesson-examkz") < trainer_api.LESSON_SCRIPTS.index("overlay")


def test_examkz_clean_zones_keeps_outputs_like_plc():
    belt = {"id": "belt1", "type": "belt", "points": [[390, 16], [784, 22], [885, 626], [237, 620]], "cols": 12, "rows": 16,
            "out": {"kind": "holding", "address": 7, "value": "fill", "plc": 2}}
    other = {"id": "z1", "type": "motion", "points": [[0, 0], [10, 0], [10, 10]]}
    groups = [{"id": "sec1", "type": "worktimer", "zones": ["belt1"], "window_s": 60, "scale": 60, "out": {"kind": "holding", "address": 8}},
              {"id": "m1", "type": "mirror", "zones": ["belt1"]}]
    cfg = {"cameras": [{"id": "rtsp_train", "zones": [belt, other], "groups": groups}]}
    got = mt.clean_zones(cfg, "examkz")
    assert got == mt.clean_zones(cfg, "plc")
    zones, extra = got
    assert [(z["id"], z["out"]) for z in zones] == [("belt1", {"kind": "holding", "address": 7, "value": "fill"})]
    assert [(g["id"], g["out"]) for g in extra["groups"]] == [("sec1", {"kind": "holding", "address": 8})]


def test_examkz_test_plc_available():
    assert mt.plc_factory(mt.TEST_HOST) is mt.TEST_PLC
    mt.TEST_PLC.reset()
    mt.TEST_PLC.write_register(8, 24)
    assert mt.TEST_PLC.snapshot()["registers"] == [{"kind": "holding", "address": 8, "value": 24}]
    mt.TEST_PLC.reset()


def test_examkz_menu_and_belt_helpers():
    sections = (JS / "lessons.js").read_text(encoding="utf-8")
    assert re.search(r"id: 'examkz', title: 'Экзамен: КЗ и мультипросмотр'.*ready: true", sections)
    assert "requires" not in re.search(r"\{[^{}]*id: 'examkz'[^{}]*\}", sections).group(0)
    assert "UI.belt = { REF, problem: quadProblem, toRef }" in (JS / "lesson-belt.js").read_text(encoding="utf-8")
    assert (JS / "lesson-examkz.js").exists()
