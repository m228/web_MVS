"""Дым интерфейса в настоящем браузере (Chromium, Playwright): каждая страница открывается без ошибок JS,
без ошибок в консоли, без падений запросов и ответов 5xx, а безопасные кнопки (вкладки, окна, логи, фильтры) нажимаются.

Зачем: остальные тесты читают JS как текст или гоняют его в node на поддельном DOM — сломанная кнопка, пустое окно
или упавший обработчик через них проходили. Здесь страницы живые.

Сервер — настоящий uvicorn (tests/browser_serve.py), но без lifespan: камеры, плата, ПЛК, мониторинг и автообновление
не стартуют, данные — пустая песочница. Кнопки с последствиями (Подключить, Применить, Сохранить, Обновить…) не нажимаются.

Нужно: pip install playwright && python -m playwright install chromium (см. requirements-dev.txt).
Нет Playwright или браузера — тесты пропускаются, а не падают.
"""
import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["/", "/camera", "/rtsp", "/multi", "/network", "/scan", "/monitor", "/microscope"]
SETTLE_MS = 1500


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    data = tmp_path_factory.mktemp("browser_data")
    (data / "plate_config.json").write_text(json.dumps({"micro_enabled": True}), encoding="utf-8")   # иначе /microscope — заглушка «выключен»
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-X", "utf8", str(ROOT / "tests" / "browser_serve.py"), str(port), str(data)],
                            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/api/version" % port, timeout=1)
                break
            except Exception:
                if proc.poll() is not None:
                    pytest.fail("сервер для браузерных тестов не поднялся (код %s)" % proc.returncode)
                time.sleep(0.3)
        else:
            pytest.fail("сервер для браузерных тестов не ответил за 45 с")
        yield "http://127.0.0.1:%d" % port
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as e:
            pytest.skip("Chromium не установлен (python -m playwright install chromium): %s" % str(e)[:80])
        yield b
        b.close()


class Page:
    """Страница + всё, что на ней пошло не так."""

    def __init__(self, browser, base, path):
        self.problems = []
        self.page = browser.new_page()
        pg = self.page
        pg.on("dialog", lambda d: d.dismiss())                       # alert/confirm не должны вешать тест
        pg.on("pageerror", lambda e: self.problems.append("JS-ошибка: %s" % str(e)[:200]))
        pg.on("console", lambda m: self.problems.append("console.error: %s" % m.text[:200]) if m.type == "error" else None)
        pg.on("response", lambda r: self.problems.append("HTTP %s %s" % (r.status, r.url[len(base):][:80])) if r.status >= 500 else None)
        pg.on("requestfailed", lambda r: self.problems.append("запрос упал: %s (%s)" % (r.url[len(base):][:80], r.failure)))
        self.base = base
        self.path = path
        pg.goto(base + path, wait_until="domcontentloaded")
        pg.wait_for_timeout(SETTLE_MS)

    def click(self, selector, nth=None):
        loc = self.page.locator(selector)
        if nth is not None:
            loc = loc.nth(nth)
        loc.click(timeout=5000)
        self.page.wait_for_timeout(200)

    def close(self):
        self.page.close()


@pytest.fixture
def open_page(browser, server):
    opened = []

    def _open(path):
        p = Page(browser, server, path)
        opened.append(p)
        return p
    yield _open
    for p in opened:
        p.close()


def _assert_clean(p):
    assert not p.problems, "%s:\n  %s" % (p.path, "\n  ".join(sorted(set(p.problems))))


@pytest.mark.parametrize("path", PAGES)
def test_page_opens_clean(open_page, path):
    p = open_page(path)
    assert p.page.title().strip(), "%s: пустой заголовок" % path
    assert p.page.locator("button:visible, a:visible").count() > 0, "%s: на странице нет ни одной кнопки/ссылки" % path
    _assert_clean(p)


def test_microscope_kip_tabs_hidden_for_operator(open_page):
    """Режим «Опер» (по умолчанию): вкладки наладчика (data-kip) скрыты, остальное видно."""
    p = open_page("/microscope")
    assert p.page.evaluate("document.documentElement.dataset.role") != "kip", "в песочнице страница не должна быть в режиме КИП"
    assert p.page.locator(".micro-ptab[data-kip]").first.is_hidden(), "вкладки КИП видны оператору"
    assert p.page.locator("#winCamBtn").is_visible()
    _assert_clean(p)


def test_microscope_tabs_switch(open_page):
    """Все вкладки панели и окна телеметрии микроскопа открываются, активной становится нажатая.
    Вид КИП включаем атрибутом страницы (пароль не вводим): проверяем сами вкладки, а не вход."""
    p = open_page("/microscope")
    p.page.evaluate("document.documentElement.dataset.role = 'kip'")
    p.page.wait_for_timeout(300)
    tabs = p.page.locator(".micro-ptab")
    n = tabs.count()
    assert n >= 10, "вкладок панели микроскопа %d" % n
    for i in range(n):
        p.click(".micro-ptab", nth=i)
        assert "is-active" in (tabs.nth(i).get_attribute("class") or ""), "вкладка %d не стала активной" % i
    for btn in ("#winCvBtn", "#winCamBtn", "#telePlcBtn", "#teleCvBtn", "#teleTrendBtn", "#teleCfgBtn", "#teleReportBtn", "#teleCompareBtn", "#telePlateBtn"):
        p.click(btn)
        assert "is-active" in (p.page.locator(btn).get_attribute("class") or ""), "%s не стала активной" % btn
    _assert_clean(p)


def test_logs_panel_opens_on_pages(open_page):
    for path in ("/", "/multi", "/microscope", "/monitor"):
        p = open_page(path)
        p.click("#logsBtn")
        _assert_clean(p)


def test_multi_toolbar_safe_buttons(open_page):
    p = open_page("/multi")
    for btn in ("#mwMore", "#mwLess", "#mwLoupe", "#cameraJournalBtn"):
        p.click(btn)
    _assert_clean(p)


def test_home_filters_and_toggles(open_page):
    p = open_page("/")
    for btn in ("#dWebBtn", "#dWebBtn", "#dCursorBtn", "#dCursorBtn"):
        p.click(btn)
    chips = p.page.locator(".d-chips button")
    for i in range(min(chips.count(), 3)):
        chips.nth(i).click(timeout=5000)
    _assert_clean(p)
