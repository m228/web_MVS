"""Тренажёр: учебный движок не трогает рабочий конфиг и не пишет в ПЛК, приложение не пускает запросы мимо учебной ветки."""
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "motion_service"))

import motion_trainer  # noqa: E402
import server  # noqa: E402
import trainer_api  # noqa: E402


def _clip(path: Path, moving: bool):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (320, 200))
    rng = np.random.default_rng(1)
    base = rng.integers(0, 255, (200, 320, 3), np.uint8)
    for i in range(40):
        w.write(np.roll(base, i * 7, axis=1) if moving else base)
    w.release()


@pytest.fixture
def pack(tmp_path):
    d = tmp_path / "pack"
    d.mkdir()
    for name in trainer_api.PACK_FILES:
        _clip(d / name, name == "kiln_move.mp4")
    return d


def _bad_cfg():
    """То, что мог бы прислать интерфейс: ПЛК включён, выходы, сценарии, чужая камера и чужой путь."""
    zone = {"id": "z1", "name": "Скип", "type": "motion", "metric": "diff", "points": [[10, 10], [300, 10], [300, 190], [10, 190]],
            "on": 4, "off": 2, "out": {"kind": "holding", "address": 100}}
    return {"modbus": {"enable": True, "host": "10.0.0.1"},
            "scenarios": [{"id": "s1", "sources": [{"camera": "rtsp_train", "zone": "z1"}]}],
            "cameras": [{"id": "rtsp_train", "url": "rtsp://real/stream", "status_out": {"kind": "coil", "address": 1}, "frame_size": [320, 200], "zones": [zone]},
                        {"id": "rtsp_1", "url": "rtsp://real/other", "zones": []}]}


def test_trainer_never_touches_real_config_or_plc(tmp_path, pack):
    app = server.create_app(tmp_path / "data", client_factory=lambda *a, **k: pytest.fail("рабочему движку ПЛК тут не нужен"))
    with TestClient(app) as c:
        real = (tmp_path / "data" / "motion_config.json")
        before = real.read_bytes() if real.exists() else None
        real_cfg = c.get("/config").json()
        assert c.get("/trainer/state").status_code == 409
        assert c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "zone"}).json()["active"]
        r = c.put("/trainer/config", json=_bad_cfg())
        assert r.status_code == 200, r.text
        inner = app.state.trainer.mgr.cfg
        assert inner["modbus"]["enable"] is False and inner["scenarios"] == []
        assert [x["id"] for x in inner["cameras"]] == ["rtsp_train"]
        cam = inner["cameras"][0]
        assert cam["url"] == str(pack / "kiln_move.mp4") and cam["status_out"] is None and cam["freeze_eps"] == 0
        assert cam["zones"][0]["out"] is None and cam["zones"][0]["name"] == "Скип"
        assert r.json()["cameras"][0]["url"] == motion_trainer.CLIENT_URL           # путь к файлу наружу не отдаём
        assert c.get("/config").json() == real_cfg
        assert (real.read_bytes() if real.exists() else None) == before
        assert c.post("/trainer/stop").json() == {"active": False, "clip": "", "lesson": "", "run": 1}
        assert not (tmp_path / "data" / "training").exists()


def test_trainer_counts_still_and_motion_on_clips(tmp_path, pack):
    app = server.create_app(tmp_path / "data")
    with TestClient(app) as c:
        c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "zone"})
        c.put("/trainer/config", json=_bad_cfg())

        def diff_of(clip):
            assert c.post("/trainer/clip", json={"clip": clip}).status_code == 200
            end, vals = time.time() + 25, []
            while time.time() < end and len(vals) < 8:
                res = (c.get("/trainer/camera_state").json() or {}).get("result")
                if res and res["alive"] and res["zones"]:
                    vals.append(res["zones"][0]["diff"])
                time.sleep(0.4)
            assert vals, "учебная камера не дала ни одного живого кадра"
            return max(vals)

        assert diff_of("still") < 1.0
        assert diff_of("move") > 4.0
        assert c.get("/trainer/snapshot").headers["X-Frame-W"] == "320"


def test_trainer_rejects_bad_start_and_clip(tmp_path, pack):
    app = server.create_app(tmp_path / "data")
    with TestClient(app) as c:
        assert c.post("/trainer/start", json={"clips_dir": str(tmp_path / "нет"), "lesson": "zone"}).status_code == 400
        assert c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "нет"}).status_code == 400
        c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "zone"})
        assert c.post("/trainer/clip", json={"clip": "../x"}).status_code == 400


def test_trainer_stops_when_forgotten(tmp_path, pack):
    t = motion_trainer.Trainer(tmp_path / "training", lambda d: server.Manager(d, auto_record=False), idle_s=0.4)
    t.start(pack)
    end = time.time() + 15
    while t.status()["active"] and time.time() < end:
        time.sleep(0.1)
    assert not t.status()["active"]


def test_no_plc_client_raises():
    with pytest.raises(RuntimeError):
        motion_trainer.no_plc("10.0.0.1", 502)


def test_guard_blocks_real_api_from_trainer_page():
    app = FastAPI()
    app.add_middleware(trainer_api.TrainerGuard)

    @app.get("/api/{rest:path}")
    def any_api(rest: str):
        return {"hit": rest}

    c = TestClient(app)
    from_trainer = {"Referer": "http://pc:8000/trainer/multi?lesson=zone"}
    assert c.get("/api/micro/estop", headers=from_trainer).status_code == 403
    assert c.get("/api/motion/config", headers=from_trainer).status_code == 403
    assert c.get("/api/trainer/status", headers=from_trainer).status_code == 200
    assert c.get("/api/micro/estop", headers={"Referer": "http://pc:8000/multi"}).status_code == 200
    assert c.get("/api/micro/estop").status_code == 200


def test_catalog_can_read_auth_status_but_lesson_cannot():
    app = FastAPI()
    app.add_middleware(trainer_api.TrainerGuard)

    @app.get("/api/auth/status")
    def auth_status():
        return {"role": "oper"}

    c = TestClient(app)
    assert c.get("/api/auth/status", headers={"Referer": "http://testserver/trainer"}).status_code == 200
    assert c.get("/api/auth/status", headers={"Referer": "http://testserver/trainer/multi"}).status_code == 403


def test_pack_upload_requires_kip(tmp_path, monkeypatch):
    auth = trainer_api.mvs_auth
    monkeypatch.setattr(auth.auth, "role", lambda token: "kip" if token == "kip-session" else "oper")
    app = FastAPI()
    app.include_router(trainer_api.router(ROOT / "page", tmp_path, lambda: "http://x", "1"))
    c = TestClient(app)
    path = "/api/trainer/pack"
    assert c.post(path, content=b"not a zip").status_code == 403
    c.cookies.set(auth.COOKIE, "kip-session")
    assert c.post(path, content=b"not a zip").status_code == 400


def test_proxy_passes_camera_state_with_empty_error(tmp_path, monkeypatch):
    answers = {"/trainer/camera_state?camera=rtsp_train": {"id": "rtsp_train", "error": "", "result": None}, "/trainer/state": {"error": "тренажёр не запущен"}}
    monkeypatch.setattr(trainer_api.motion_client, "_call", lambda url, path, *a, **k: answers[path])
    app = FastAPI()
    app.include_router(trainer_api.router(ROOT / "page", tmp_path, lambda: "http://x", "1"))
    c = TestClient(app)
    assert c.get("/api/trainer/motion/camera_state?camera=rtsp_train").status_code == 200
    assert c.get("/api/trainer/motion/state").status_code == 409


def test_pack_takes_only_known_files(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("folder/kiln_still.mp4", b"a")
        z.writestr("../evil.py", b"x")
    assert trainer_api.unpack(buf.getvalue(), tmp_path / "p") == ["kiln_still.mp4"]
    assert [p.name for p in (tmp_path / "p").iterdir()] == ["kiln_still.mp4"]
    assert not (tmp_path / "evil.py").exists()
    assert trainer_api.missing_files(tmp_path / "p") == [n for n in trainer_api.PACK_FILES if n != "kiln_still.mp4"]
    with pytest.raises(ValueError):
        trainer_api.unpack(b"not zip", tmp_path / "p")


def test_lesson_page_loads_sandbox_first_and_targets_exist():
    html = (ROOT / "page" / "multi.html").read_text(encoding="utf-8")
    page = trainer_api.inject(html, "1")
    assert page.index("trainer/sandbox.js") < page.index("js/logger.js")
    assert page.index("multi/09-init.js") < page.index("trainer/lessons.js") < page.index("trainer/overlay.js")
    for lesson in trainer_api.PACK:                      # урок каждого раздела подключён между общим файлом и оверлеем
        if lesson not in ("zone", "micro", "exam"):          # «Микроскоп» и экзамен живут на странице микроскопа (tests/test_trainer_micro.py)
            assert page.index("trainer/lessons.js") < page.index("trainer/lesson-%s.js" % lesson) < page.index("trainer/overlay.js")
    lessons = (ROOT / "page" / "static" / "js" / "trainer" / "lessons.js").read_text(encoding="utf-8")
    scripts = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "page" / "static" / "js" / "multi").glob("*.js"))
    # элементы и переменные страницы, на которые опираются шаги: переименуют в интерфейсе — урок не должен сломаться молча
    ids = set(re.findall(r"(?:getElementById|byId)\('([A-Za-z0-9_]+)'\)", lessons))
    assert {"mdMark", "mmOk", "mmName", "mmClose", "mmCancel", "multiMotionBtn"} <= ids
    for el in ids:
        assert 'id="%s"' % el in html, el
    for piece in ("md-lb-", "md-lr-", "data-zt=", "data-tile-screen", "const mdLearnDone", "function mdLearnCalc", "const MDL", "MD.openAll", "mk-side", "data-mm-m=", "data-mm-shape=", "data-mm-edit", "mmEmpty", "mmPip", "mmResult"):
        assert piece in scripts + html, piece


def test_juice_lesson_keeps_cups_and_refs_but_no_plc(tmp_path, pack):
    app = server.create_app(tmp_path / "data")
    cup = {"id": "j1", "name": "Стакан 1", "type": "clarity", "center": [100, 100], "radius": 20, "points": [], "out": {"kind": "holding", "address": 5}}
    motion = {"id": "z1", "type": "motion", "points": [[1, 1], [50, 1], [50, 50]]}
    cfg = {"cameras": [{"id": "rtsp_train", "frame_size": [320, 200], "clarity_clean": [20, 0, 0], "clarity_shift": [30, 0, 0],
                        "zones": [cup, motion], "status_out": {"kind": "coil", "address": 1}}]}
    with TestClient(app) as c:
        assert c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "juice"}).json() == {"active": True, "clip": "main", "lesson": "juice", "run": 1}
        r = c.put("/trainer/config", json=cfg)
        assert r.status_code == 200, r.text
        cam = app.state.trainer.mgr.cfg["cameras"][0]
        assert [z["id"] for z in cam["zones"]] == ["j1"] and cam["zones"][0]["out"] is None
        assert cam["clarity_clean"] == [20, 0, 0] and cam["clarity_shift"] == [30, 0, 0] and cam["status_out"] is None
        end, got = time.time() + 20, None
        while time.time() < end and not got:
            s = c.post("/trainer/clarity_sample", json={"zones": ["j1"], "seconds": 5})
            got = s.status_code == 200 and "lab" in (s.json()["zones"].get("j1") or {})
            time.sleep(0.5)
        assert got, s.text


def test_shafts_lesson_keeps_mirror_group_without_plc():
    rod = lambda i: {"id": "rod%d" % i, "type": "cycle", "center": [100 * i, 100], "radius": 50, "points": [], "out": {"kind": "holding", "address": i},
                     "rpm_out": {"kind": "holding", "address": 9}}                                                    # noqa: E731
    groups = [{"id": "s1", "type": "mirror", "zones": ["rod1", "rod2"], "out": {"kind": "coils", "address": 3}},
              {"id": "s2", "type": "mirror", "zones": ["rod1", "нет"]}, {"id": "k1", "type": "kiln_sound", "zones": []}]
    zones, extra = motion_trainer.clean_zones({"cameras": [{"id": "rtsp_train", "zones": [rod(1), rod(2)], "groups": groups}]}, "shafts")
    assert [z["out"] for z in zones] == [None, None] and all("rpm_out" not in z for z in zones)
    assert [(g["id"], g["out"]) for g in extra["groups"]] == [("s1", None)]
    assert "groups" not in motion_trainer.clean_zones({"cameras": [{"id": "rtsp_train", "zones": [], "groups": groups}]}, "zone")[1]


def test_belt_lesson_keeps_belt_and_seconds_group_without_plc():
    belt = {"id": "belt1", "type": "belt", "points": [[390, 16], [784, 22], [885, 626], [237, 620]], "cols": 12, "rows": 16,
            "out": {"kind": "holding", "address": 7, "value": "fill"}}
    other = {"id": "z1", "type": "motion", "points": [[0, 0], [10, 0], [10, 10]], "out": {"kind": "coils", "address": 1}}
    groups = [{"id": "sec1", "type": "worktimer", "zones": ["belt1"], "window_s": 60, "scale": 60, "out": {"kind": "holding", "address": 8}},
              {"id": "m1", "type": "mirror", "zones": ["belt1"]}]
    zones, extra = motion_trainer.clean_zones({"cameras": [{"id": "rtsp_train", "zones": [belt, other], "groups": groups}]}, "belt")
    assert [(z["id"], z["out"]) for z in zones] == [("belt1", None)]
    assert [(g["id"], g["out"]) for g in extra["groups"]] == [("sec1", None)]
    assert belt["out"]["address"] == 7                      # присланный конфиг не испорчен


def test_lesson_files_are_the_ones_the_pack_gives():
    files = lambda v: sorted(set(list(v["clips"].values()) + ([v["up"][0]] if v.get("up") else [])))      # noqa: E731 — у «Валов» второй ролик верхней камеры
    assert {k: files(v) for k, v in motion_trainer.LESSONS.items()} == {k: sorted(v) for k, v in trainer_api.PACK.items() if k not in ("micro", "exam")}      # у урока про микроскоп вместо роликов учебная варка
    assert json.loads((ROOT / "component_versions.json").read_text(encoding="utf-8"))["motion"]


def test_lessons_reference_existing_page_elements_and_menu_order():
    """Уроки ищут на странице элементы по id и data-атрибутам: переименование на странице не должно молча ломать урок."""
    import re
    root = Path(__file__).resolve().parents[1]
    html = (root / "page" / "multi.html").read_text(encoding="utf-8")
    base = root / "page" / "static" / "js" / "trainer"
    for name in ("lesson-shapes.js", "lesson-belt.js", "lesson-gauge.js", "lesson-juice.js"):
        js = (base / name).read_text(encoding="utf-8")
        for id_ in re.findall(r"byId\('([A-Za-z]+)'\)", js):
            assert 'id="%s"' % id_ in html, (name, id_)
        for attr in re.findall(r"\[(data-(?:mm-shape|mm-area|mm-m|ggs|ggk)=\"[a-z]+\")\]", js):
            assert attr.replace('="', '="') in html, (name, attr)
    sections = (base / "lessons.js").read_text(encoding="utf-8")
    order = re.findall(r"id: '([a-z]+)'", sections.split("TRAINER_SECTIONS")[1])
    assert order[:8] == ["tour", "microtour", "shapes", "zone", "pulp", "belt", "plc", "juice"]
    assert order[-2:] == ["exam", "examkz"]



def test_shafts_lesson_two_cameras_rows_and_calibrate(tmp_path, pack):
    """Урок «Валы»: две учебные камеры с рядами, пары верх–низ считаются, эталон и подгонка живут в учебном движке и переживают сохранение страницы."""
    rod = lambda cam, i: {"id": "%s_r%d" % (cam, i), "type": "cycle", "name": "Вал", "center": [100 + 150 * i, 100], "radius": 50, "points": [], "out": {"kind": "holding", "address": 9}}      # noqa: E731
    cams = [{"id": cid, "frame_size": [320, 200], "row": "upper" if cid.endswith("up") else "lower", "zones": [rod(cid, 0), rod(cid, 1)]} for cid in ("rtsp_train", "rtsp_train_up")]
    cfg = {"cameras": cams + [{"id": "rtsp_1", "zones": []}], "shafts": {"pairs": {"lnv": {"ref": 12.5, "tol_angle": 10, "out_angle": {"kind": "holding", "address": 5}}}, "avg_s": 2,
                                                                          "shafts": {"nl": {"out_rpm": {"kind": "holding", "address": 7}}}}}
    app = server.create_app(tmp_path / "data")
    with TestClient(app) as c:
        assert c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "shafts"}).json()["lesson"] == "shafts"
        assert c.put("/trainer/config", json=cfg).status_code == 200
        inner = app.state.trainer.mgr.cfg
        assert [(x["id"], x["row"]) for x in inner["cameras"]] == [("rtsp_train", "lower"), ("rtsp_train_up", "upper")]       # ряд ставит движок, а не интерфейс
        assert all(z["out"] is None for x in inner["cameras"] for z in x["zones"])
        assert inner["shafts"]["pairs"]["lnv"]["ref"] == 12.5 and inner["shafts"]["pairs"]["lnv"]["tol_angle"] == 10
        assert inner["shafts"]["pairs"]["lnv"]["out_angle"] is None and inner["shafts"]["shafts"]["nl"]["out_rpm"] is None       # адресов ПЛК нет
        end, shafts = time.time() + 10, {}
        while time.time() < end and not shafts:               # снимок валов появляется после первого тика (раз в секунду)
            shafts = c.get("/trainer/state").json()["shafts"]["shafts"]
            time.sleep(0.3)
        assert {sid: v["assigned"] for sid, v in shafts.items()} == {"nl": True, "np": True, "vl": True, "vp": True}
        assert c.get("/trainer/camera_state", params={"camera": "rtsp_train_up"}).json()["id"] == "rtsp_train_up"
        assert c.get("/trainer/camera_state", params={"camera": "rtsp_1"}).status_code == 400
        assert c.get("/trainer/snapshot", params={"camera": "rtsp_train_up", "w": 160}).status_code in (200, 404)
        # эталон и подгонка меняют настройки внутри движка: тренажёр забирает их, иначе следующее сохранение страницы их затрёт
        trainer, mgr = app.state.trainer, app.state.trainer.mgr
        changed = json.loads(json.dumps(mgr.cfg))
        changed["shafts"]["pairs"]["lnv"]["ref"] = 33.0
        mgr.apply(changed)
        trainer._take_from_mgr()
        assert trainer._shafts["pairs"]["lnv"]["ref"] == 33.0 and trainer._shafts["pairs"]["lnv"]["tol_angle"] == 10
        assert [z["id"] for z in trainer._cams["rtsp_train_up"][0]] == ["rtsp_train_up_r0", "rtsp_train_up_r1"]
        assert c.get("/trainer/autocal", params={"camera": "rtsp_train_up"}).json()["state"] == "idle"
        assert c.get("/trainer/autocal", params={"camera": "нет"}).status_code == 400
        assert c.post("/trainer/autocal/apply", json={"camera": "rtsp_train"}).status_code == 400          # подгонки не было — применять нечего
        assert c.post("/trainer/shafts/calibrate", json={"pair": "нет"}).status_code in (400, 404)
        assert c.get("/trainer/shafts/live").status_code == 200


def test_single_camera_lessons_have_no_second_camera(tmp_path, pack):
    app = server.create_app(tmp_path / "data")
    with TestClient(app) as c:
        c.post("/trainer/start", json={"clips_dir": str(pack), "lesson": "zone"})
        assert [x["id"] for x in app.state.trainer.mgr.cfg["cameras"]] == ["rtsp_train"]
        assert c.get("/trainer/camera_state", params={"camera": "rtsp_train_up"}).status_code == 400


def test_belt_lesson_shows_seconds_and_percent_by_group_scale():
    """Урок ленты: секунды (шкала 60) и проценты (шкала 100) ученик ставит сам в редакторе вычисления; нужные узлы есть на странице."""
    base = ROOT / "page" / "static" / "js"
    lesson = (base / "trainer" / "lesson-belt.js").read_text(encoding="utf-8")
    scripts = "".join(p.read_text(encoding="utf-8") for p in (base / "multi").glob("*.js"))
    assert "scaleStep(100," in lesson and "scaleStep(60," in lesson
    for piece in ('id="geScale"', 'data-f="edit"', 'id="md-gr-${k}"', "data-zt=\"gr-${k}\"", "MD.open['gr-' + k]", 'id="mdGe"', 'data-f="ok"'):
        assert piece in scripts, piece
    assert "geScale" in lesson and "'gr-'" in lesson and "MD.editGrp" in lesson


def test_belt_clip_names_agree_between_service_and_pack():
    """Новый ролик ленты: имя файла меняют в двух местах (motion_trainer.LESSONS и trainer_api.PACK) и пересобирают манифест; здесь они не должны разойтись."""
    in_service = set(motion_trainer.LESSONS["belt"]["clips"].values())
    assert in_service == set(trainer_api.PACK["belt"])
    manifest = json.loads((ROOT / "page" / "static" / "trainer-pack.json").read_text(encoding="utf-8"))
    assert in_service <= set(manifest["files"])


def test_menu_has_no_glass_card_and_shafts_are_one_card_with_two_buttons():
    """«Стёкла уровня» убраны из меню (вернём, когда появятся ролики); обе части «Валов» рисуются одной карточкой с двумя кнопками."""
    src = (ROOT / "page" / "static" / "js" / "trainer" / "lessons.js").read_text(encoding="utf-8")
    sections = src.split("TRAINER_SECTIONS")[1]
    order = re.findall(r"id: '([a-z0-9]+)'", sections)
    assert "glass" not in order and order.index("shafts2") == order.index("shafts") + 1
    shafts2 = next(l for l in sections.splitlines() if "id: 'shafts2'" in l)
    assert "joinTo: 'shafts'" in shafts2 and "requires" in shafts2
    html = (ROOT / "page" / "trainer.html").read_text(encoding="utf-8")
    assert "function joined(" in html and "tm-btns" in html and "!s.ready ? 'Скоро'" in html


def test_shafts_are_two_sections_part_two_locked_until_part_one():
    """«Валы» — два раздела: часть 2 закрыта замком (requires), пока не пройдена часть 1; ролики и учебный стенд у них одни."""
    base = ROOT / "page" / "static" / "js" / "trainer"
    sections = (base / "lessons.js").read_text(encoding="utf-8").split("TRAINER_SECTIONS")[1]
    one = next(l for l in sections.splitlines() if "id: 'shafts'" in l)
    two = next(l for l in sections.splitlines() if "id: 'shafts2'" in l)
    assert "Валы · часть 1" in one and "requires" not in one and "Валы · часть 2" in two and "requires: 'shafts'" in two
    assert sections.index("id: 'shafts'") < sections.index("id: 'shafts2'") < sections.index("id: 'micro'")
    assert trainer_api.PACK["shafts2"] == trainer_api.PACK["shafts"]
    assert motion_trainer.LESSONS["shafts2"] == motion_trainer.LESSONS["shafts"]
    scripts = trainer_api.LESSON_SCRIPTS
    assert scripts.index("lesson-shafts") < scripts.index("lesson-shafts2") < scripts.index("overlay")       # часть 2 берёт помощников из первого файла
    assert "window.TRAINER_LESSONS.shafts2" in (base / "lesson-shafts2.js").read_text(encoding="utf-8")
    assert "requires" in (ROOT / "page" / "trainer.html").read_text(encoding="utf-8")
    assert "lesson === 'shafts2'" in (base / "sandbox.js").read_text(encoding="utf-8")                  # у обеих частей две учебные камеры


def test_shafts_pipette_step_follows_the_modal_and_explains_autocal():
    """Шаг «Покажите метки»: пока открыто окно пипетки, подсказка идёт по окну (метка → «готово»), а не по кнопке под ним; шаг не засчитывается под открытым окном.
    Окно в тренажёре само включает стоп-кадр, обводит метку и подставляет цвет второму валу; про автоподгонку сказано, что на заводе нужно ~5 минут."""
    base = ROOT / "page" / "static" / "js"
    one = (base / "trainer" / "lesson-shafts.js").read_text(encoding="utf-8")
    two = (base / "trainer" / "lesson-shafts2.js").read_text(encoding="utf-8")
    ui = (base / "multi" / "16-shafts.js").read_text(encoding="utf-8")
    assert "pipOpen() ? pipTarget(id)" in one and "&& !pipOpen()" in one and "&& !pipOpen()" in one
    assert "pipOpen" not in two and "T.lesson !== 'shafts2'" in two          # часть 2: метки уже стоят заготовкой на обеих камерах, пипетки и заготовка только в части 2
    assert "не меньше примерно 5 минут" in one and "до 30 секунд" in one
    assert "is-trainer" in ui and "стоп-кадр включён: метка не крутится" in ui and "data-pipring" in ui and "shPipAutoTip" in ui
    assert "sh-pipov__ring" in (ROOT / "page" / "static" / "style.css").read_text(encoding="utf-8")


def test_plc_lesson_test_controller_takes_only_its_own_host():
    """Урок «ПЛК и сценарии»: тестовый контроллер принимает записи в память, любой другой адрес закрыт, выходы чистятся от номера ПЛК."""
    import motion_trainer as mt
    plc = mt.plc_factory(mt.TEST_HOST, 502)
    plc.reset()
    assert plc.connect() and not plc.write_register(7, 123).isError() and not plc.write_coil(3, True).isError()
    assert plc.read_holding_registers(7, count=1).registers == [123]
    assert {(r["kind"], r["address"], r["value"]) for r in plc.snapshot()["registers"]} == {("holding", 7, 123), ("coil", 3, 1)}
    with pytest.raises(RuntimeError):
        mt.plc_factory("192.168.1.20", 502)
    assert mt.clean_out({"kind": "holding", "address": 5, "plc": 2}) == {"kind": "holding", "address": 5}
    assert mt.clean_out({"kind": "bad", "address": 5}) is None and mt.clean_out(None) is None
    sc = {"id": "s1", "sources": [{"camera": "rtsp_train", "group": "sec1"}, {"camera": "other", "zone": "z"}], "modbus": {"host": "x"}, "out": {"kind": "holding", "address": 9, "plc": 3}}
    got = mt.clean_scenarios({"scenarios": [sc, {"id": "s2", "sources": [{"camera": "other"}]}]}, ["rtsp_train"])
    assert [s["id"] for s in got] == ["s1"] and got[0]["modbus"] is None and got[0]["out"] == {"kind": "holding", "address": 9} and len(got[0]["sources"]) == 1
    # только что созданный сценарий без источников не пропадает, пустой список источников остаётся пустым
    got = mt.clean_scenarios({"scenarios": [{"id": "s3", "sources": []}, {"id": "s4"}]}, ["rtsp_train"])
    assert [s["id"] for s in got] == ["s3", "s4"] and got[0]["sources"] == [] and got[1]["sources"] == []
