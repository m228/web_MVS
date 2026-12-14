"""Режим подсказок («?»): тексты page/static/hints/<страница>.json и подключение на странице.

Подсказки только читают JSON и рисуют поверх страницы: ничего не пишут в приложение и на сервер.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "page" / "static"


def _items(page):
    data = json.loads((STATIC / "hints" / f"{page}.json").read_text(encoding="utf-8"))
    assert data["page"] == page
    return data["items"]


def test_microscope_hints_valid():
    items = _items("microscope")
    assert len(items) >= 5
    for it in items:
        assert it["sel"].strip(), it
        assert it["title"].strip() and it["short"].strip(), it
        assert it.get("pos", "tr") in ("tr", "in"), it
        assert isinstance(it.get("more", []), list), it
        # 1–3 предложения в короткой карточке
        assert len(re.findall(r"[.!?](?:\s|$)", it["short"])) <= 3, it["short"]


def test_microscope_page_wires_hints():
    html = (ROOT / "page" / "microscope.html").read_text(encoding="utf-8")
    assert 'id="hintsBtn"' in html
    assert "/static/hints.css" in html
    assert re.search(r'<script src="/static/js/hints\.js" data-page="microscope"', html)


def test_hints_engine_is_read_only():
    js = (STATIC / "js" / "hints.js").read_text(encoding="utf-8")
    # единственный сетевой запрос — чтение JSON с текстами
    assert js.count("fetch(") == 1
    assert "method:" not in js and "POST" not in js
    assert "localStorage.setItem" not in js
