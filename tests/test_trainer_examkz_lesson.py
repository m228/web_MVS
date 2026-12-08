"""Экзамен «КЗ и мультипросмотр» (lesson-examkz.js): структура файла читается как текст, оценщики прогоняются в node с заглушками страницы КЗ."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "page" / "static" / "js" / "trainer"
SRC = (JS / "lesson-examkz.js").read_text(encoding="utf-8")
KEYS = "a_zone a_fill a_stop a_scen a_live b_corner b_fill b_stop b_scale b_dup c_fill c_stop c_scale c_chain c_juice c_gauge".split()


def test_exam_keys_and_flags():
    for k in KEYS:
        assert len(re.findall(r"\b" + k + r"\b", SRC)) >= 3, k          # оценка, WHAT, BACK
    assert "exam: true" in SRC
    assert re.search(r"const LIMIT = 16;", SRC) and re.search(r"const TOL = 2;", SRC)
    assert len(KEYS) == 16
    assert "window.TRAINER_LESSONS.examkz" in SRC


def test_back_links_point_to_existing_lessons_and_steps():
    lessons = (JS / "lessons.js").read_text(encoding="utf-8")
    ids = set(re.findall(r"id: '([a-z0-9]+)'", lessons))
    block = SRC[SRC.index("const L = {"):SRC.index("const BACK")]
    links = re.findall(r"(\w+): \{ title: '[^']+', href: '([^']+)' \}", block)
    assert len(links) == 4
    for lid, href in links:
        assert lid in ids, lid
        assert href == "/trainer/multi?lesson=" + lid
    files = {"belt": "lesson-belt.js", "plc": "lesson-plc.js", "juice": "lesson-juice.js", "gauge": "lesson-gauge.js"}
    back = SRC[SRC.index("const BACK"):SRC.index("const WHAT")]
    pairs = re.findall(r"\['(\w+)', '([^']+)'\]", back)
    assert len(pairs) == 16
    for lid, step in pairs:
        assert lid in files and lid in ids
        assert step in (JS / files[lid]).read_text(encoding="utf-8"), (lid, step)


HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const mode = process.argv[3];                       // right | empty
let NOW = 1e6;
Date.now = () => NOW;
Math.random = () => 0.5;                            // порядок ответов не меняется: верный первым
global.window = { TRAINER_LESSONS: {} };
global.location = { reload() {} };
global.document = {};
const REF = [[390, 16], [784, 22], [885, 626], [237, 620]];
const cam = { id: 'rtsp_train', frame_size: [960, 640], zones: [], groups: [] };
global.MV = { cfg: { scenarios: [] }, states: {}, dockOpen: true };
global.BL_DEF = { fill_on_pct: 10, stop_s: 10 };
global.mdEdit = (f) => f();
global.blOrder = (p) => p;
global.blAddSeconds = (c, z) => c.groups.push({ id: 'sec1', type: 'worktimer', zones: [z.id], window_s: 60, scale: 60, out: null });
global.setInterval = (f) => setTimeout(() => { try { f(); } catch (e) { console.error(e); } }, 0);     // одноразово: в браузере таймер асинхронный
global.clearInterval = () => {};
let regs = [];
global.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ registers: regs, writes: 1 }) });
window.TRAINER_UI = { CAM: 'rtsp_train', byId: () => null, cam: () => cam, tile: () => null, saved: () => true, openPanel: () => ({}) };
new Function(src)();
const L = window.TRAINER_LESSONS.examkz;
const S = L.steps, last = S[S.length - 1];
const out = {};
const press = (i, arg) => S[i].onExtra(String(arg === undefined ? 'go' : arg));
(async () => {
  L.start(); await new Promise((r) => setTimeout(r, 20));
  const zone = (extra) => ({ id: 'belt1', name: 'Лента', type: 'belt', points: REF, ...extra });
  if (mode === 'right') {
    cam.zones.push(zone({ fill_on_pct: 20, stop_s: 5 }));
    cam.groups.push({ id: 'sec1', type: 'worktimer', zones: ['belt1'], scale: 100 });
    MV.cfg.scenarios.push({ id: 's1', sources: [{ camera: 'rtsp_train', group: 'sec1' }], out: { kind: 'holding', address: 7 } });
    regs = [{ kind: 'holding', address: 7, value: 40 }];
    L.start(); await new Promise((r) => setTimeout(r, 20));
    MV.states.rtsp_train = { result: { alive: true, zones: [{ id: 'belt1', cells: 'x', state: 0, fill_pct: 2 }] } };
  }
  press(2); press(3); press(4);
  S[5].enter(); NOW += 30000; press(5);
  out.live = S[6].done({ sinceClip: mode === 'right' ? 13 : 0 });
  S[7].enter();                                      // сид части Б
  await new Promise((r) => setTimeout(r, 20));
  out.seeded = cam.zones.map((z) => [z.id, z.fill_on_pct, z.stop_s]);
  out.groupScale = cam.groups.map((g) => g.scale);
  if (mode === 'right') {                            // эталонное исправление: одна лента, порог, стоп, шкала 60, углы
    cam.zones.splice(1, 1); cam.zones[0].points = REF; cam.zones[0].fill_on_pct = 20; cam.zones[0].stop_s = 5; cam.groups[0].scale = 60;
  }
  press(8);
  for (let i = 9; i < 15; i++) press(i, mode === 'right' ? 0 : 1);
  out.text = last.text(); out.passed = last.passed();
  out.html = last.extra();
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        pytest.skip("нет node")
    h = tmp_path_factory.mktemp("h") / "h.js"
    h.write_text(HARNESS, encoding="utf-8")

    def go(mode):
        r = subprocess.run([node, str(h), str(JS / "lesson-examkz.js"), mode], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])
    return go


def test_reference_run_gives_zero_errors(run):
    o = run("right")
    assert o["live"] is True
    assert o["seeded"] == [["belt1", 3, 1], ["belt2", 3, 1]] and o["groupScale"] == [100]
    assert "Ошибок: 0 из 16" in o["text"] and o["passed"] is True and "Все ответы верны" in o["html"]


def test_empty_run_reports_every_error(run):
    o = run("empty")
    assert o["live"] is True                      # без ленты оценка a_live ставится сразу (ленты нет)
    assert "Ошибок: 16 из 16" in o["text"] and o["passed"] is False
    assert o["html"].count('class="tr-miss"') == 16 and "Пересдать экзамен" in o["html"]
    assert "/trainer/multi?lesson=belt" in o["html"]
