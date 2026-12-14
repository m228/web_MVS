"""motion_service/voice_stages.py: этапы печи по ответам Voice_Service, а не по громкости."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motion_service"))

import motion_sound as snd  # noqa: E402
import voice_stages as vs  # noqa: E402

GROUP = {"id": "snd", "name": "Звук", "threshold_db": 30, "codes": {"wait": 0, "drop": 1, "load": 2}}


class FakeVoice:
    """Подмена Voice_Service: события лежат в списке, как в базе; fetch отвечает на /events и /history."""
    def __init__(self):
        self.events = []                       # [id, ts, cls, dur]
        self.down = False

    def add(self, ts, cls, dur=4.0):
        self.events.append([len(self.events) + 1, ts, cls, dur])

    def __call__(self, url):
        if self.down:
            raise OSError("connection refused")
        if "/events" in url:
            last = sorted(self.events, key=lambda e: -e[1])[:30]
            return {"events": [{"id": e[0], "ts": e[1], "cls": e[2], "dur_s": e[3], "conf": 1.0} for e in last]}
        return {"events": [[e[1], e[2], 1.0, 50.0, e[3]] for e in sorted(self.events, key=lambda e: e[1])]}


def make():
    fake = FakeVoice()
    clock = [1000.0]
    return fake, clock, vs.VoiceStages(url="http://voice", fetch=fake, clock=lambda: clock[0])


def test_neighbour_sound_between_drop_and_load_is_not_a_stage():
    fake, clock, v = make()
    v.state("c1", 1000.0)                                   # первый опрос: пусто
    fake.add(1001.0, "1_pervyj")                            # свой сброс
    clock[0] = 1008.0
    s = v.state("c1", 1008.0)
    assert (s["stage"], s["drops"], s["loads"]) == ("drop", 1, 0)
    fake.add(1022.0, "3_sosed", 5.0)                        # сосед между сбросом и засыпкой: этапа не даёт
    clock[0] = 1030.0
    s = v.state("c1", 1030.0)
    assert (s["stage"], s["drops"], s["loads"]) == ("wait", 1, 0)
    fake.add(1036.0, "2_vtoroj", 10.0)                      # своя засыпка
    clock[0] = 1043.0
    s = v.state("c1", 1043.0)
    assert (s["stage"], s["drops"], s["loads"]) == ("load", 1, 1), "было бы «сброс, засыпка, сброс»: два сброса и одна засыпка"


def test_only_main_classes_make_stages_and_nothing_counted_twice():
    fake, clock, v = make()
    v.state("c1", 1000.0)
    for cls in ("5_pervyj_dovesok", "6_vtoroj_dovesok", "4_shum", "3_sosed"):
        fake.add(1001.0, cls, 1.0)
    fake.add(1002.0, "1_pervyj")
    clock[0] = 1005.0
    for _ in range(3):
        clock[0] += 1.0
        s = v.state("c1", clock[0])
    assert (s["drops"], s["loads"]) == (1, 0)


def test_code_is_held_at_least_three_seconds_after_answer():
    fake, clock, v = make()
    v.state("c1", 1000.0)
    fake.add(1001.0, "1_pervyj", 1.0)                       # звук 1 с, ответ пришёл через 7 с
    clock[0] = 1008.0
    assert v.state("c1", 1008.0)["stage"] == "drop"
    assert v.state("c1", 1010.5)["stage"] == "drop"
    assert v.state("c1", 1011.5)["stage"] == "wait"


def test_events_already_in_base_at_start_are_not_counted():
    fake, clock, v = make()
    fake.add(990.0, "1_pervyj")
    fake.add(995.0, "2_vtoroj")
    s = v.state("c1", 1000.0)
    assert (s["stage"], s["drops"], s["loads"]) == ("wait", 0, 0)


def test_voice_down_means_no_stage_and_no_fallback():
    fake, clock, v = make()
    v.state("c1", 1000.0)
    fake.down = True
    clock[0] = 1002.0
    s = v.state("c1", 1002.0)
    assert (s["ok"], s["stage"]) == (False, "novoice")
    fake.down = False
    fake.add(1003.0, "1_pervyj")
    clock[0] = 1010.0
    s = v.state("c1", 1010.0)
    assert (s["ok"], s["stage"], s["drops"]) == (True, "drop", 1)


def test_group_state_takes_stage_from_voice_not_from_loudness():
    class Loud:                                             # детектор по громкости «слышит сброс» — Voice с ним не согласен
        cid = "c1"
        def snapshot(self, now):
            return {"stage": "drop", "stage_name": "сброс", "since_s": 1, "level": 40.0, "series": [40], "drops": 5, "loads": 0, "drop_ago_s": 1, "error": ""}
    fake, clock, v = make()
    v.state("c1", 1000.0)
    g = snd.group_state(GROUP, Loud(), 1001.0, "", v, "c1")
    assert (g["stage"], g["value"], g["bits"], g["drops"], g["level"]) == ("wait", 0, [0, 0], 0, 40.0)
    fake.add(1001.5, "2_vtoroj", 3.0)
    clock[0] = 1008.0
    g = snd.group_state(GROUP, Loud(), 1008.0, "", v, "c1")
    assert (g["stage"], g["value"], g["bits"], g["loads"]) == ("load", 2, [0, 1], 1)
    fake.down = True
    clock[0] = 1020.0
    g = snd.group_state(GROUP, Loud(), 1020.0, "", v, "c1")
    assert (g["stage"], g["value"], g["stage_name"], g["self_alive"]) == ("novoice", 0, "Voice не отвечает", True)
    assert g["error"] == "Voice_Service не отвечает"


def test_no_sound_stays_no_sound_even_with_voice():
    g = snd.group_state(GROUP, None, 1000.0, "", make()[2], "c1")
    assert (g["stage"], g["value"], g["self_alive"]) == (None, 0, False)


def test_history_stage_codes_from_voice():
    fake, clock, v = make()
    fake.add(1001.0, "1_pervyj", 3.0)
    fake.add(1020.0, "3_sosed", 5.0)
    fake.add(1037.0, "2_vtoroj", 10.0)
    events = v.history_events("c1", 600, 1100.0)
    rows = [(t, 30.0, 0) for t in (1004, 1024, 1039, 1049)]            # корзины по 10 с
    assert vs.stage_codes(events, rows, 10) == [1, 0, 2, 2]
    fake.down = True
    assert v.history_events("c1", 600, 1200.0) is None
