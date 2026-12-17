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


def test_auto_refresh_tabs(server, browser):
    """Две открытые вкладки пропустили отсчёт. У каждой свои камеры и выбранная ячейка."""
    ctx = browser.new_context()
    pages = []
    errors = []
    version = ["old"]

    def alive(route):
        route.fulfill(json={"boot": "same", "app": version[0]})

    def document(route):
        response = route.fetch()
        html = response.text()
        if version[0] == "old":
            html = html.replace("crash-watch.js?v=", "crash-watch.js?v=old&origin=")
        route.fulfill(response=response, body=html)

    try:
        ctx.route("**/api/motion/**", lambda route: route.fulfill(json={"error": "offline"}))
        cameras = [{"serial": key, "label": key, "url": "rtsp://127.0.0.1:1/" + key}
                   for key in ("demo0", "demo1", "offline")]
        ctx.route("**/api/rtsp/saved", lambda route: route.fulfill(json={"items": cameras}))
        ctx.route("**/api/alive?*", alive)
        ctx.add_init_script("""document.addEventListener('DOMContentLoaded', () => {
          window.started = [];
          window.startStream = i => { window.started.push(i); state.tiles[i].connected = true; };
        });""")
        ctx.route("**/multi?*", document)
        current = ctx.request.get(server + "/api/version").json()["app"]
        for i in range(2):
            page = ctx.new_page()
            pages.append(page)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(server + "/multi?test=refresh#zones")
            page.wait_for_function("AS.ready")
            page.evaluate("""i => {
              setLayout(4);
              // Автозаполнение уже расставило камеры. Перенос в другую ячейку освобождает прежнюю.
              assignSource(0, 'demo0');
              assignSource(1, 'demo1');
              assignSource(3, 'offline');
              state.tiles[i].connected = true;
              saveView({focus:i, dock:true, tab:'zones'});
              MV.dirty = true;
            }""", i)
            assert page.evaluate("state.tiles.map(t => t.serial)") == ["demo0", "demo1", None, "offline"]
        version[0] = current
        for page in pages:
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        pages[0].wait_for_timeout(350)
        for i, page in enumerate(pages):
            assert "v=" not in page.url
            page.evaluate("MV.dirty=false; document.dispatchEvent(new Event('visibilitychange'))")
            page.wait_for_url("**/multi?test=refresh&v=" + current + "#zones", timeout=9000)
            page.wait_for_function("AS.ready")
            saved = page.evaluate("AS.pending")
            assert saved["tiles"][i] == "demo" + str(i)
            assert saved["layout"] == 4 and saved["active"] == ["demo" + str(i)]
            assert saved["tiles"][3] == "offline" and saved["view"]["focus"] == i
            page.wait_for_function("MV.dockOpen && MD.tab === 'zones'", timeout=6000)
            assert page.evaluate("takeUpdateFlag() === null")
            assert page.evaluate("window.started") == [i]
            assert page.evaluate("state.focused") == i
            assert page.evaluate("state.tiles.map(t => t.serial)") == saved["tiles"]
        assert not errors
    finally:
        ctx.close()


def test_flow_background(browser, server):
    """Закрытие окна не отменяет Motion, а смена камеры не переносит результат."""
    page = browser.new_page(reduced_motion="reduce")
    page.set_default_timeout(7000)
    try:
        # Используем настоящую панель без автостарта камер и опроса заводских сервисов.
        page.route("**/auth.js*", lambda r: r.fulfill(body="", content_type="application/javascript"))
        page.route("**/09-init.js*", lambda r: r.fulfill(body="", content_type="application/javascript"))
        page.route("**/motion/snapshot?*", lambda r: r.fulfill(
            content_type="image/svg+xml", headers={"X-Frame-W": "800", "X-Frame-H": "400"},
            body='<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400"/>'))
        page.goto(server + "/multi")
        page.evaluate("""() => {
          document.documentElement.dataset.role = 'kip';
          const zones = [{id:'z', type:'motion', metric:'flow', on:4, off:2,
            points:[[0,0],[90,0],[90,90],[0,90]]}];
          MV.cfg = {cameras:['A','B'].map(id=>({id, enabled:true, zones:structuredClone(zones)}))};
          MV.online = MV.canLearnFlow = MV.dockOpen = true;
          window.selectCam = id => {
            focusedSource = () => ({kind:'rtsp',serial:id,label:id});
            renderMotionDock();
          };
          initMotionDock();
          selectCam('A');
          window.calls = [];
          mdEdit = mutate => mutate();
          mvJson = async (path, req) => {
            calls.push([path, req.action]);
            if (req.action === 'cancel') return {};
            if (req.action === 'start') return {left:30,count:0};
            if (!window.retried) {
              window.retried = true;
              return {error:'сервис движения не отвечает (timeout)'};
            }
            return {left:0,samples:[{id:'z',bg:Array(12).fill(.1),move:Array(12).fill(5)}]};
          };
        }""")

        def start():
            page.click("#mdFlowLearn")
            page.wait_for_function("document.querySelector('.flow-stage svg').viewBox.baseVal.width === 800")
            for x in (160, 230):
                page.locator(".flow-stage svg").click(position={"x": x, "y": x // 2})
            page.click("[data-start]")

        start()
        page.click("#flowDialog [data-close]")
        page.wait_for_selector("#flowDialog", state="detached")
        assert "30 с" == page.inner_text("#mdFlowStatus")
        page.evaluate("selectCam('B')")
        assert not page.inner_text("#mdFlowStatus")
        page.wait_for_function("flowSessions.get('A')?.kind === 'done'")
        assert not page.inner_text("#mdFlowStatus")
        assert page.evaluate("calls.every(([p])=>p.endsWith('camera=A'))")
        assert page.evaluate("calls.map(c=>c[1])") == ["start", "status", "status", "cancel"]
        page.evaluate("selectCam('A')")
        assert "Готово" in page.inner_text("#mdFlowStatus")
        page.click("#mdFlowLearn")
        page.keyboard.press("Escape")
        page.wait_for_selector("#flowDialog", state="detached")
        assert page.evaluate("mvCam('A').zones[0].on") == 4
        page.click("#mdFlowLearn")
        page.click("#flowDialog [data-apply]")
        assert page.evaluate("mvCam('A').zones[0].on") != 4
        assert page.evaluate("mvCam('B').zones[0].on") == 4
        assert not page.inner_text("#mdFlowStatus")

        page.wait_for_selector("#flowDialog", state="detached")
        start()
        page.click("#flowDialog [data-start]")
        assert page.evaluate("calls.at(-1)[1]") == "cancel"
        page.keyboard.press("Escape")
        page.wait_for_selector("#flowDialog", state="detached")
        assert not page.inner_text("#mdFlowStatus")

        page.evaluate("mvJson = async () => ({left:0, samples:[]})")
        start()
        page.keyboard.press("Escape")
        page.wait_for_selector("#flowDialog", state="detached")
        assert "Повторить" in page.inner_text("#mdFlowStatus")
        page.click("#mdFlowLearn")
        assert page.is_hidden("#flowDialog [data-apply]")
        page.keyboard.press("Escape")
        page.wait_for_selector("#flowDialog", state="detached")
        page.evaluate("mvCam('A').url = 'changed'; renderMotionDock()")
        assert not page.inner_text("#mdFlowStatus")
        assert page.evaluate("flowSessions.size") == 0
    finally:
        page.close()
