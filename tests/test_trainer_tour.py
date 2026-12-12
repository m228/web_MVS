"""Обзорная «Подсказка» страницы КЗ (lesson-tour.js): подключена, опирается на существующие блоки, кнопки на месте."""
import re
from pathlib import Path

import trainer_api

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "page" / "static" / "js" / "trainer"
TOUR, MICROTOUR = (JS / "lesson-tour.js").read_text(encoding="utf-8").split("  const micro = window.TRAINER_MICRO;", 1)
HTML = (ROOT / "page" / "multi.html").read_text(encoding="utf-8")
SCRIPTS = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "page" / "static" / "js" / "multi").glob("*.js"))


def test_tour_script_injected_between_lessons_and_overlay():
    page = trainer_api.inject(HTML, "1")
    assert page.index("trainer/lessons.js") < page.index("trainer/lesson-tour.js") < page.index("trainer/overlay.js")


def test_tour_blocks_exist_on_page():
    ids = set(re.findall(r"(?:byId|getElementById)\('([A-Za-z0-9_]+)'\)", TOUR))
    assert {"multiDrawer", "multiToolbar", "multiMotionBtn", "mdRec", "mdMark", "mdBody", "mdSwitchWrap", "mdCap"} <= ids
    for el in ids:
        assert 'id="%s"' % el in HTML, el
    for cls in set(re.findall(r"q\('\.([a-z_-]+)'\)", TOUR)):
        assert 'class="%s' % cls in HTML or " %s" % cls in HTML or "%s " % cls in HTML, cls
    for piece in ("data-md-tab=", "function setMotionDock", "function setFocus", "mc__box", 'data-md-tab="config"'):
        assert piece in SCRIPTS + HTML, piece


def test_tour_lesson_shape():
    assert "window.TRAINER_LESSONS.tour" in TOUR
    assert "back: '/multi'" in TOUR and "noMouse: true" in TOUR
    assert TOUR.count("title: '") >= 12
    assert len(re.findall(r"finish: true", TOUR)) == 1
    for name in ("Верхняя панель", "Подпоток и качество", "Список камер", "Меню камеры", "Зоны", "Выбор конфигов", "Запись"):
        assert "title: '%s" % name in TOUR, name


def test_tour_runs_on_zone_engine_and_exits_to_page():
    assert "lesson === 'tour' ? 'zone' : lesson" in (JS / "sandbox.js").read_text(encoding="utf-8")
    overlay = (JS / "overlay.js").read_text(encoding="utf-8")
    assert "lesson.back || '/trainer'" in overlay and "lesson.backLabel" in overlay and "lesson.noMouse" in overlay


def test_top_buttons_are_accented_and_hidden_in_trainer():
    assert 'id="trainerLink"' in HTML and 'href="/trainer"' in HTML
    assert re.search(r'id="tourLink"[^>]*>', HTML) and 'href="/trainer/multi?lesson=tour"' in HTML
    for i in ("trainerLink", "tourLink"):
        tag = re.search(r'<a [^>]*id="%s"[^>]*>' % i, HTML).group(0)
        assert "hint-btn" in tag, i
    assert "/static/hints.css" in HTML
    assert "#tourLink" in (ROOT / "page" / "static" / "trainer.css").read_text(encoding="utf-8")


def test_intro_lessons_share_existing_training_packs_and_hints():
    sections = (JS / "lessons.js").read_text(encoding="utf-8").split("window.TRAINER_SECTIONS = [")[1]
    ids = re.findall(r"id: '(\w+)'", sections)
    assert ids[:3] == ["tour", "microtour", "shapes"]
    assert "id: 'tour', pack: 'zone'" in sections
    assert "id: 'microtour', pack: 'micro'" in sections
    assert "lesson === 'microtour'" in (JS / "sandbox.js").read_text(encoding="utf-8")
    assert "/static/hints/microscope.json" in MICROTOUR and "noEngine: true" in MICROTOUR
