"""Урок «Микроскоп»: учебная варка из zip отвечает только до выбранной пробы, ничего настоящего не трогает, шаги урока опираются на настоящие элементы страницы."""
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import trainer_api  # noqa: E402
import trainer_micro  # noqa: E402

PROBES = ["2026-11-30_02_29_48", "2026-11-30_02_31_18", "2026-11-30_02_32_54", "2026-11-30_02_34_24"]
MEAN = [200.0, 205.0, 400.0, 210.0]        # третья проба выбивается


def _result(ts, i):
    return {"ts": ts, "stage": 7, "sv": 81.0 + i, "plc": {"temp_app": 70.0, "level": 40.0, "substage": 5}, "summary": {"count": 30 + i}, "frames": [{"idx": 0}]}


@pytest.fixture()
def pack(tmp_path):
    d = tmp_path / "pack"
    d.mkdir()
    series = {s: [float(i) for i in range(4)] for s in ("small", "medium", "large", "reject", "median", "het_avg")}
    series["mean"] = MEAN
    trend = {"from": 0, "to": 1, "t": [1000.0 + 90 * i for i in range(4)], "ts": PROBES, "boil": [1] * 4, "fines_um": [None] * 4, "phase": [None] * 4,
             "stage": [7] * 4, "substage": [None] * 4, "series": series}
    files = {
        "meta.json": {"probes": PROBES, "serial": "TR-0001", "t0": 1000.0, "t1": 1270.0, "exam": {"bad_focus": [PROBES[1]]}},
        "trend.json": trend,
        "days.json": {"days": []},
        "archive.json": {"samples": [{"ts": ts, "stage": 7} for ts in reversed(PROBES)]},
        "boils_final.json": [{"id": PROBES[0], "n": 4, "finished": True}],
        "boils_open.json": {ts: [{"id": PROBES[0], "n": i + 1, "finished": False}] for i, ts in enumerate(PROBES)},
        "report_full.json": {"boils": [{"start": PROBES[0]}]},
        "report_empty.json": {"boils": []},
    }
    for i, ts in enumerate(PROBES):
        files["probes/%s/result.json" % ts] = _result(ts, i)
        files["probes/%s/sieve.json" % ts] = {"ts": ts, "sv": 81.0 + i}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, json.dumps(v))
        for ts in PROBES:
            z.writestr("probes/%s/frame_0.jpg" % ts, b"jpeg-" + ts.encode())
            z.writestr("probes/%s/thumb.jpg" % ts, b"thumb-" + ts.encode())
            z.writestr("probes/%s/objects_0.json" % ts, json.dumps([{"size_um": 100}]))
    (d / "micro_a.zip").write_bytes(buf.getvalue())
    trainer_micro._open.clear()
    return d


def test_remap_only_known_get_addresses_and_reads_cookie():
    assert trainer_micro.remap("/api/cv/result", "ts=1", "x=1; trmk=a:7") == ("/api/trainer/cv/result", "ts=1&pack=a&k=7")
    assert trainer_micro.remap("/api/micro/telemetry", "", "") == ("/api/trainer/micro/telemetry", "pack=a&k=0")
    assert trainer_micro.remap("/api/camera/stream", "_=5", "trmk=c:12")[0] == "/api/trainer/micro/frame"
    assert trainer_micro.remap("/api/cv/settings", "", "trmk=zz:1")[1] == "pack=a&k=0"          # чужое значение cookie не принимается
    for bad in ("/api/micro/estop", "/api/cv/analyze", "/api/cv/fracture/edit", "/api/cv/model/upload", "/api/motion/config", "/api/cv/last/../x"):
        assert trainer_micro.remap(bad, "", "") is None


def test_answers_show_only_probes_taken_so_far(pack):
    def ask(name, **q):
        return trainer_micro.answer(pack, name, {"pack": "a", **q})
    assert ask("cv/last", k="1")["ts"] == PROBES[1]
    assert ask("cv/prev", k="0") == {"empty": True} and ask("cv/prev", k="2")["ts"] == PROBES[1]
    assert [s["ts"] for s in ask("cv/samples", k="1")["samples"]] == [PROBES[1], PROBES[0]]
    assert len(ask("cv/trend", k="2")["t"]) == 3 and len(ask("cv/trend", k="2")["series"]["mean"]) == 3
    assert list(ask("cv/trend", k="3", series="het_avg,mean")["series"]) == ["het_avg", "mean"]
    assert ask("cv/result", k="1", ts=PROBES[3]) == {"empty": True}                            # проба из будущего
    assert ask("cv/result", k="3", ts=PROBES[3])["ts"] == PROBES[3]
    assert ask("cv/thumb", k="0", ts=PROBES[2]).status_code == 404
    assert ask("cv/overlay", k="2", ts=PROBES[2], idx="0").body == b"jpeg-" + PROBES[2].encode()
    assert ask("cv/objects", k="0", ts=PROBES[2]) == {"objects": []}
    assert ask("cv/boils", k="1")["boils"][0]["finished"] is False and ask("cv/boils", k="3")["boils"][0]["finished"] is True
    assert ask("cv/report", k="2")["boils"] == [] and len(ask("cv/report", k="3")["boils"]) == 1      # отчёт появляется, когда варка снята до конца
    assert ask("cv/boils", k="3", offset="1") == {"boils": []}
    assert ask("micro/telemetry", k="2")["fsm"]["sv"] == 83.0 and ask("micro/telemetry", k="2")["plc"]["connected"]
    assert ask("micro/meta")["outlier"] == 2                                                   # выскочка по среднему размеру
    assert ask("micro/meta")["bad_focus"] == [PROBES[1]]                                       # смазанные пробы экзамена
    assert ask("cv/nothing").status_code == 404
    assert ask("cv/thumb", k="3", ts="../../etc/passwd").status_code == 404


def test_missing_pack_answers_409(tmp_path):
    assert trainer_micro.answer(tmp_path, "cv/last", {"pack": "a"}).status_code == 409


def test_guard_maps_page_requests_and_keeps_everything_else_closed(pack):
    app = FastAPI()
    app.add_middleware(trainer_api.TrainerGuard)
    app.include_router(trainer_api.router(ROOT / "page", pack, lambda: "http://x", "1"))

    @app.api_route("/api/{rest:path}", methods=["GET", "POST"])
    def real_api(rest: str):
        return {"real": rest}

    c = TestClient(app)
    page = {"Referer": "http://pc:8000/trainer/microscope?lesson=micro", "Cookie": "trmk=a:2"}
    assert c.get("/api/cv/last", headers=page).json()["ts"] == PROBES[2]                       # не настоящий журнал, а учебная проба
    assert c.get("/api/cv/thumb?ts=" + PROBES[1], headers=page).content == b"thumb-" + PROBES[1].encode()
    assert c.get("/api/camera/stream?x=1", headers=page).content == b"jpeg-" + PROBES[2].encode()
    assert c.get("/api/micro/estop", headers=page).status_code == 403
    assert c.get("/api/cv/analyze", headers=page).status_code == 403
    assert c.post("/api/cv/settings", headers=page, json={}).status_code == 403                # запись в учебной варке закрыта
    other = {"Referer": "http://pc:8000/trainer/multi?lesson=zone", "Cookie": "trmk=a:2"}
    assert c.get("/api/cv/last", headers=other).status_code == 403                             # подмена только со страницы урока про микроскоп
    assert c.get("/api/cv/last", headers={"Referer": "http://pc:8000/microscope"}).json() == {"real": "cv/last"}
    assert "/static/js/trainer/lesson-micro.js" in c.get("/trainer/microscope").text


def test_micro_lesson_targets_exist_on_the_page():
    html = (ROOT / "page" / "microscope.html").read_text(encoding="utf-8")
    js = (ROOT / "page" / "static" / "js" / "trainer" / "lesson-micro.js").read_text(encoding="utf-8")
    for id_ in re.findall(r"byId\('([A-Za-z]+)'\)", js):
        assert 'id="%s"' % id_ in html, id_
    for tab in re.findall(r"ptab\('([a-z]+)'\)", js):
        assert 'data-ptab="%s"' % tab in html, tab
    assert 'id="cvSeries"' in html and 'value="het_avg"' in html and 'id="repOut"' in html
    sections = (ROOT / "page" / "static" / "js" / "trainer" / "lessons.js").read_text(encoding="utf-8")
    assert "id: 'micro'" in sections and "page: 'microscope'" in sections
    assert "micro" in trainer_api.PACK and trainer_api.PACK["micro"] == ("micro_a.zip",)


def test_exam_is_registered_and_hides_hints():
    base = ROOT / "page" / "static"
    sections = (base / "js" / "trainer" / "lessons.js").read_text(encoding="utf-8")
    assert "id: 'exam'" in sections
    assert trainer_api.PACK["exam"] == ("micro_c.zip",)
    css = (base / "trainer.css").read_text(encoding="utf-8")
    assert ".tr-exam" in css and "#hintsBtn" in css
    js = (base / "js" / "trainer" / "lesson-micro.js").read_text(encoding="utf-8")
    assert "TRAINER_LESSONS.exam" in js and "exam: true" in js


def test_exam_has_focus_and_odd_end_tasks():
    js = (ROOT / "page" / "static" / "js" / "trainer" / "lesson-micro.js").read_text(encoding="utf-8")
    exam = js[js.index("TRAINER_LESSONS.exam"):]
    for key in ("probeAsk('focus'", "choiceAsk('trust'", "choiceAsk('svend'", "bad_focus", "stalled", "LIMIT = 7"):
        assert key in exam, key
    assert "Практическая часть" in exam and "6 из 7" in exam


def test_defocus_drops_blur_below_the_app_threshold():
    import numpy as np
    from PIL import Image
    sys.path.insert(0, str(ROOT / "scripts"))
    import make_micro_pack
    rng = np.random.default_rng(1)
    im = Image.fromarray((rng.random((300, 400, 3)) * 255).astype("uint8"))
    out, score = make_micro_pack.defocus(im)
    assert score < make_micro_pack.BLUR_MIN and out.size == im.size


def test_exam_result_screen_lists_mistakes_and_lessons():
    """В конце экзамена: список ошибок (что ответили, что ждали), куда вернуться, пересдача; ответы считаются по данным варки."""
    js = (ROOT / "page" / "static" / "js" / "trainer" / "lesson-micro.js").read_text(encoding="utf-8")
    exam = js[js.index("TRAINER_LESSONS.exam"):]
    for key in ("resultHtml", "Ваш ответ", "Ожидалось", "Вернитесь", "data-ex=\"retry\"", "location.reload()", "probeAsk('small'", "faster", "nearMax"):
        assert key in exam, key
    for key in ("worst", "small", "focus", "trust", "svend", "fines", "size"):          # у каждого оценённого ответа есть название и шаг урока
        assert (key + ": '") in exam, key
    assert "outlier" not in exam                      # выскочки в ровной варке нет: задание про неё снято
    css = (ROOT / "page" / "static" / "trainer.css").read_text(encoding="utf-8")
    assert ".tr-miss" in css
    assert "--seg-n: 3" in css and ".micro-tele-seg.report { --seg-i: 2; }" in css       # три вкладки урока: ползунок считает по трём ячейкам


def _exam_trend(z):
    tr = json.loads(z.read("trend.json"))
    return tr["ts"], tr["series"]


def test_real_exam_pack_if_downloaded():
    """Если набор на месте: варка экзамена ровная (без «готовности» с её скачками), две смазанные пробы, СВ в конце разгоняется, ответы не двусмысленны."""
    path = ROOT / "data" / "training_pack" / "micro_c.zip"
    if not path.is_file():
        pytest.skip("набор не скачан")
    z = zipfile.ZipFile(path)
    meta = json.loads(z.read("meta.json"))
    bad = meta.get("exam", {}).get("bad_focus", [])
    assert len(bad) == 2 and meta["serial"] == "TR-0001"
    for ts in bad:
        r = json.loads(z.read("probes/%s/result.json" % ts))
        assert r["summary"]["quality"] == "low" and all(f["summary"]["quality"] == "low" for f in r["frames"])
    sv = [json.loads(z.read("probes/%s/result.json" % ts))["sv"] for ts in meta["probes"]]
    assert sv[-1] - sv[-8] > 1 and sv[-1] - sv[-8] >= 1.5 * (sv[-9] - sv[-16])         # СВ в конце растёт быстрее, чем раньше
    assert "DA7692824" not in z.read("trend.json").decode("utf-8")
    ts, series = _exam_trend(z)
    assert 40 <= len(ts) <= 70
    # ровность: ни одна точка малых/средних/больших не отстоит от медианы своих соседей (по 3 слева и справа) больше чем на 15 пунктов
    for name in ("small", "medium", "large"):
        v = series[name]
        for i in range(3, len(v)):
            near = sorted(x for x in v[max(0, i - 3):i + 4] if x is not None)
            assert abs(v[i] - near[len(near) // 2]) <= 15, (name, ts[i])
    # однозначность ответов: у самой неоднородной и самой «малой» пробы допуск 2 п.п. не накрывает пол-варки
    for name in ("het_avg", "small"):
        v = series[name]
        top = [t for t, x in zip(ts, v) if x is not None and x >= max(y for y in v if y is not None) - 2]
        assert 1 <= len(top) <= 3, (name, top)
    rep = json.loads(z.read("report_full.json"))["totals"]
    assert rep["fines_avg"]["median"] is not None and rep["fin_um"]["median"] is not None
