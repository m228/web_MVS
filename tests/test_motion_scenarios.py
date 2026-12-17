"""Сценарии записи в ПЛК, правила «Уровень» / «Отдельно» и сигнал «Состояние»: значения в регистрах не должны смещаться.

Здесь же — проверка панели (11-motion-dock.js) в node на поддельном DOM: редактор вычисления не перерисовывается от набора,
а удаление окна в панели не сдвигает источники.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "motion_service"))

import motion_engine as me  # noqa: E402
import motion_scenarios as sc  # noqa: E402

BOX = [[0, 0], [10, 0], [10, 10], [0, 10]]


def _zone(zid, **kw):
    return dict({"id": zid, "name": zid.upper(), "points": BOX, "out": None}, **kw)


def _cfg(scenarios, cameras=None, **top):
    cameras = cameras if cameras is not None else [
        {"id": "a", "zones": [_zone("z1"), _zone("z2"), _zone("z3")]}, {"id": "b", "zones": [_zone("z1")]}]
    return dict({"modbus": {"enable": True, "host": "plc"}, "cameras": cameras, "scenarios": scenarios}, **top)


def _each(srcs, address=100, **kw):
    return dict({"id": "s1", "name": "окна", "rule": "each", "signal": "pulp",
                 "out": {"kind": "holding", "address": address}, "sources": srcs}, **kw)


def _src(*ids, cam="a"):
    return [{"camera": cam, "zone": z} for z in ids]


def _states(**fill):
    return {"a": {"result": {"alive": True, "zones": [{"id": k, "bit": v, "fill": v, "state": v} for k, v in fill.items()]}}}


def _writes(scn, states):
    bits = sc.source_bits(scn["sources"], states, scn["signal"])
    return sc.writes_for(scn, bits, sc.evaluate(scn["rule"], bits))


# ───────────────────────── удалённое окно: место сохраняется, пишется 0, адреса не сдвигаются ─────────────────────────
@pytest.mark.parametrize("rule", ["each", "level"])
def test_deleted_zone_keeps_its_place(rule):
    cfg = me.normalize_config(_cfg([_each(_src("z1", "z2", "z3"), rule=rule)]))
    cfg["cameras"][0]["zones"] = [z for z in cfg["cameras"][0]["zones"] if z["id"] != "z2"]       # удалили среднее окно
    cfg = me.normalize_config(cfg)
    s = cfg["scenarios"][0]
    assert s["sources"] == [{"camera": "a", "zone": "z1"}, {"camera": "a", "zone": "z2", "gone": True}, {"camera": "a", "zone": "z3"}]
    assert me.normalize_config(cfg) == cfg, "повторная проверка (перезапуск сервиса) ничего не меняет"
    bits = sc.source_bits(s["sources"], _states(z1=1, z3=1), "pulp")
    assert bits == [1, 0, 1]
    if rule == "each":
        assert _writes(s, _states(z1=1, z3=1)) == [("holding", 100, 1), ("holding", 101, 0), ("holding", 102, 1)]
    else:
        assert sc.evaluate("level", bits) == 3, "номер верхнего окна не изменился"


def test_deleted_camera_keeps_places_and_reused_zone_id_does_not_rebind():
    srcs = [{"camera": "b", "zone": "z1"}] + _src("z1")
    cfg = me.normalize_config(_cfg([_each(srcs)]))
    cams = cfg["cameras"]
    cfg = me.normalize_config(dict(cfg, cameras=cams[:1]))                    # камеру b убрали
    assert cfg["scenarios"][0]["sources"] == [{"camera": "b", "zone": "z1", "gone": True}, {"camera": "a", "zone": "z1"}]
    cfg = me.normalize_config(dict(cfg, cameras=cams))                        # камера (и окно с тем же id) снова есть
    s = cfg["scenarios"][0]
    assert s["sources"][0]["gone"] is True, "новое окно с освободившимся id само в чужой регистр не пишет"
    states = dict(_states(z1=1), b={"result": {"alive": True, "zones": [{"id": "z1", "bit": 1, "fill": 1}]}})
    assert _writes(s, states) == [("holding", 100, 0), ("holding", 101, 1)]
    # человек выбрал это окно снова: пустое место остаётся, пока его не уберут, новый источник — в конце
    cfg["scenarios"][0]["sources"].append({"camera": "b", "zone": "z1"})
    assert [x.get("gone", False) for x in me.normalize_config(cfg)["scenarios"][0]["sources"]] == [True, False, False]


def test_two_places_of_the_same_deleted_id_are_both_kept():
    gone = {"camera": "a", "zone": "z9", "gone": True}
    cfg = me.normalize_config(_cfg([_each([dict(gone), dict(gone)] + _src("z1"))]))
    assert cfg["scenarios"][0]["sources"] == [gone, gone, {"camera": "a", "zone": "z1"}]


def test_deleted_group_and_source_that_became_a_number_keep_places():
    raw =_cfg([_each([{"camera": "a", "group": "g1"}] + _src("z1"))], cameras=[
        {"id": "a", "zones": [_zone("z1")], "groups": [{"id": "g1", "type": "sum", "zones": ["z1"]}]}])
    cfg = me.normalize_config(raw)
    # вычисление переделали в этапы печи — это уже код этапа, а не окно: место остаётся пустым, сценарий не схлопывается в один источник
    cfg["cameras"][0]["zones"][0]["fill_metric"] = "lum"
    cfg["cameras"][0]["groups"] = [{"id": "g1", "type": "kiln", "zones": ["z1"]}]
    s = me.normalize_config(cfg)["scenarios"][0]
    assert s["rule"] == "each" and s["sources"] == [{"camera": "a", "group": "g1", "gone": True}, {"camera": "a", "zone": "z1"}]
    cfg["cameras"][0]["groups"] = []
    s = me.normalize_config(cfg)["scenarios"][0]
    assert s["sources"][0] == {"camera": "a", "group": "g1", "gone": True} and len(s["sources"]) == 2


GATE = {"id": "z2", "name": "Шибер", "type": "gate", "ruler": [[300, 470], [360, 470], [360, 70], [300, 70]],
        "points": [[290, 60], [370, 60], [370, 480], [290, 480]]}


def test_zone_that_became_gauge_keeps_place_in_ordered_rules():
    cams = [{"id": "a", "zones": [_zone("z1"), GATE]}]
    s = me.normalize_config(_cfg([_each(_src("z1", "z2"))], cameras=cams))["scenarios"][0]
    assert s["rule"] == "each" and "scale" not in s and s["sources"][1] == {"camera": "a", "zone": "z2", "gone": True}
    # в обычном правиле всё по-прежнему: уровнемер забирает сценарий себе
    s = me.normalize_config(_cfg([_each(_src("z1", "z2"), rule="sum", signal="move")], cameras=cams))["scenarios"][0]
    assert s["rule"] == "value" and s["sources"] == _src("z2")


@pytest.mark.parametrize("rule", ["or", "and", "sum"])
def test_old_rules_still_drop_deleted_sources(rule):
    """Прежнее поведение (оно в рабочих конфигах): удалённый источник просто уходит из сценария, пометок нет."""
    raw = _cfg([{"id": "s1", "rule": rule, "sources": _src("z1", "zz", "z1") + [{"camera": "q", "zone": "z1"}],
                 "out": {"kind": "coil", "address": 3}}])
    s = me.normalize_config(raw)["scenarios"][0]
    assert s == {"id": "s1", "name": "s1", "rule": rule, "signal": "move", "sources": _src("z1"),
                 "out": {"kind": "coil", "address": 3}, "modbus": None}


def test_leaving_ordered_rule_drops_empty_places():
    gone = {"camera": "a", "zone": "z9", "gone": True}
    s = me.normalize_config(_cfg([_each([gone] + _src("z1"), rule="or")]))["scenarios"][0]
    assert s["sources"] == _src("z1")


def test_runner_keeps_writing_same_addresses_after_zone_removed():
    sent = []

    class Link:
        last_error = ""

        def write(self, w, multi=False):        # multi — объединённая запись (функция 16)
            sent.append(list(w))
            return True

    class Mgr:
        links = type("L", (), {"get": lambda self, *a: Link()})()
        workers = {"a": type("W", (), {"state": lambda self: _states(z1=1, z2=1, z3=1)["a"]})()}
        cfg = me.normalize_config(_cfg([_each(_src("z1", "z2", "z3"))]))

    r = sc.ScenarioRunner(Mgr())
    r.tick(100.0)
    cfg = Mgr.cfg
    cfg["cameras"][0]["zones"] = [z for z in cfg["cameras"][0]["zones"] if z["id"] != "z1"]
    r.mgr.cfg = me.normalize_config(cfg)
    r.tick(100.5)
    assert sent[-1] == [("holding", 100, 0), ("holding", 101, 1), ("holding", 102, 1)]


def test_dead_camera_gives_zero_in_every_register():
    s = me.normalize_config(_cfg([_each(_src("z1", "z2"), signal="state")]))["scenarios"][0]
    dead = {"a": {"result": {"alive": False, "zones": [{"id": "z1", "bit": 1, "state": 2}, {"id": "z2", "bit": 1, "state": 1}]}}}
    assert _writes(s, dead) == [("holding", 100, 0), ("holding", 101, 0)]


# ───────────────────────── «Состояние» и «Уровень»: только там, где значение однозначно ─────────────────────────
@pytest.mark.parametrize("rule", ["or", "and", "sum", "level"])
def test_state_signal_rejected_outside_each(rule):
    with pytest.raises(ValueError, match="только с правилом «Отдельно»"):
        me.normalize_config(_cfg([_each(_src("z1"), rule=rule, signal="state")]))


def test_state_signal_each_register_only():
    with pytest.raises(ValueError, match="только в регистр"):
        me.normalize_config(_cfg([_each(_src("z1"), signal="state", out={"kind": "coil", "address": 1})]))
    for out in ({"kind": "holding", "address": 1}, None):
        s = me.normalize_config(_cfg([_each(_src("z1"), signal="state", out=out)]))["scenarios"][0]
        assert s["signal"] == "state"


def test_level_number_is_not_written_to_coil():
    with pytest.raises(ValueError, match="только в регистр"):
        me.normalize_config(_cfg([_each(_src("z1"), rule="level", out={"kind": "coil", "address": 1})]))


def test_state_signal_is_ignored_for_kiln_stage_code():
    """Этапы печи берутся одни и пишут код этапа: сигнал им не нужен, конфиг из-за него не отклоняется."""
    cams = [{"id": "a", "zones": [_zone("z1", fill_metric="lum")], "groups": [{"id": "g1", "type": "kiln", "zones": ["z1"]}]}]
    s = me.normalize_config(_cfg([{"id": "s1", "rule": "or", "signal": "state", "sources": [{"camera": "a", "group": "g1"}],
                                   "out": {"kind": "holding", "address": 1}}], cameras=cams))["scenarios"][0]
    assert (s["rule"], s["signal"]) == ("sum", "move")


# ───────────────────────── «Отдельно» и чужие адреса ─────────────────────────
def _check(raw):
    me.check_each_outputs(me.normalize_config(raw))


def _other(address, **kw):
    return dict({"id": "s2", "name": "сумма", "rule": "sum", "out": {"kind": "holding", "address": address}, "sources": _src("z1")}, **kw)


def test_each_range_must_not_overlap_other_scenario():
    each = _each(_src("z1", "z2", "z3"))                       # 100..102
    for addr in (100, 102):
        with pytest.raises(ValueError, match="сценарий «сумма»"):
            _check(_cfg([each, _other(addr)]))
    _check(_cfg([each, _other(99)]))
    _check(_cfg([each, _other(103)]))
    _check(_cfg([each, _other(101, out={"kind": "coil", "address": 101})]))                       # coil и регистр — разные таблицы
    _check(_cfg([each, _other(101, modbus={"enable": True, "host": "other"})]))                   # другой контроллер
    _check(_cfg([dict(each, modbus={"enable": False, "host": "plc"}), _other(101)]))              # эта связь выключена — не пишет
    with pytest.raises(ValueError, match="уже пишет"):
        _check(_cfg([each, _each(_src("z1", "z2"), address=102, id="s2")]))


def test_each_range_grows_with_sources_and_empty_place_still_occupies_register():
    _check(_cfg([_each(_src("z1")), _other(101)]))
    with pytest.raises(ValueError, match="100–101"):
        _check(_cfg([_each(_src("z1", "z2")), _other(101)]))
    with pytest.raises(ValueError, match="100–101"):
        _check(_cfg([_each(_src("z1", "zz")), _other(101)]))                                       # в пустое место пишется 0


@pytest.mark.parametrize("who, cam, top", [
    ("окно", {"zones": [_zone("z1", out={"kind": "holding", "address": 101}), _zone("z2")]}, {}),
    ("вычисление", {"zones": [_zone("z1"), _zone("z2")],
                    "groups": [{"id": "g1", "type": "sum", "zones": ["z1"], "out": {"kind": "holding", "address": 101}}]}, {}),
    ("статус камеры", {"zones": [_zone("z1"), _zone("z2")], "status_out": {"kind": "holding", "address": 101}}, {}),
    ("скорость вала", {"zones": [_zone("z1"), _zone("z2")]},
     {"shafts": {"shafts": {"nl": {"out_rpm": {"kind": "holding", "address": 101}}}}}),
])
def test_each_range_must_not_overlap_other_writers(who, cam, top):
    raw = _cfg([_each(_src("z1", "z2"))], cameras=[dict(cam, id="a")], **top)
    with pytest.raises(ValueError, match=who):
        _check(raw)


def test_group_coils_range_overlap_and_disabled_camera():
    cam = {"id": "a", "zones": [_zone("z1"), _zone("z2")],
           "groups": [{"id": "g1", "type": "sum", "zones": ["z1", "z2"], "out": {"kind": "coils", "address": 99}}]}
    scn = _each(_src("z1"), out={"kind": "coil", "address": 100})                                   # coils группы: 99 и 100
    with pytest.raises(ValueError, match="вычисление"):
        _check(_cfg([scn], cameras=[cam]))
    _check(_cfg([scn], cameras=[dict(cam, enabled=False)]))


def test_each_range_must_fit_into_address_space():
    with pytest.raises(ValueError, match="65535"):
        _check(_cfg([_each(_src("z1", "z2"), address=65535)]))
    _check(_cfg([_each(_src("z1", "z2"), address=65534)]))


def test_old_rules_may_share_addresses_as_before():
    _check(_cfg([_other(5), _other(5, id="s3")]))


def test_save_rejects_overlap_but_stored_file_still_loads(tmp_path):
    """Проверка пересечений — только при сохранении: из-за неё сервис не должен стартовать с пустыми настройками."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("motion_server_sc", ROOT / "motion_service" / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    mgr = srv.Manager(tmp_path, lambda *a, **k: None, None, None)
    bad = _cfg([_each(_src("z1", "z2")), _other(101)], modbus={"enable": True, "host": "plc"})
    for c in bad["cameras"]:
        c["url"] = ""                                    # без адреса поток камеры не запускается
    try:
        with pytest.raises(ValueError, match="уже пишет"):
            mgr.apply(bad)
        assert not mgr.path.exists() and mgr.cfg["scenarios"] == [], "отклонённое не сохранено и не применено"
        mgr.path.write_text(json.dumps(bad), encoding="utf-8")
        mgr.load()
        assert [s["id"] for s in mgr.cfg["scenarios"]] == ["s1", "s2"]
        mgr.apply(mgr.cfg, save=False)
    finally:
        mgr.shutdown()


# ───────────────────────── панель (node, поддельный DOM) ─────────────────────────
HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const els = {};
let writes = 0, html = '', checked = [], fields = [];
const el = (id) => els[id] || (els[id] = { id, hidden: false, dataset: {}, style: {}, textContent: '', offsetHeight: 0,
  classList: { toggle() {}, add() {}, remove() {} }, querySelectorAll: () => [], querySelector: () => null });
Object.defineProperty(el('mdBody'), 'innerHTML', { get: () => html, set: (v) => { html = v; writes += 1; } });
const cam = { id: 'a', name: 'A', enabled: true, url: '', zones: [{ id: 'z1', name: 'Z1', type: 'motion' }, { id: 'z2', name: 'Z2', type: 'motion' }], groups: [] };
const ctx = {
  console, JSON, Math, Object, Set, Array, Number, String, Date,
  localStorage: { getItem: () => null, setItem() {} },
  window: { scrollX: 0, scrollY: 0, scrollTo() {}, addEventListener() {} },
  document: { getElementById: el, querySelectorAll: (q) => (q.includes('#geZones') ? checked : q.includes('#mdGe input') ? fields : []), querySelector: () => null },
  setTimeout: () => 0, clearTimeout() {}, confirm: () => true, alert() {},
  state: { cameras: [] }, MV: { online: true, dockOpen: true, cfg: { modbus: {}, cameras: [cam], scenarios: [] }, states: {} },
  mvReadOnly: () => false, focusedSource: () => null, mvCam: (id) => ctx.MV.cfg.cameras.find((c) => c.id === id), escapeHtml: (s) => String(s),
  ggIs: () => false, lvGroup: () => null, mdSndGroup: () => null, saveView() {}, setCapLine() {}, drawAllMotionTiles() {}, shPairsOfCamera: () => [],
};
vm.createContext(ctx);
for (const name of ['11-motion-dock.js', '17-zone-learn.js']) {
  vm.runInContext(fs.readFileSync(require('path').join(process.argv[2], name), 'utf8'), ctx);
}
vm.runInContext('paintMotionDockLive = () => {}; mdBindPlc = () => {}; mdPaintLead = () => {}; mdPill = () => ["", ""];', ctx);
const run = (code) => vm.runInContext(code, ctx);
const out = {};
// редактор нового вычисления: две галочки → панель (опрос раз в секунду) не должна перерисоваться
run("MD.tab = 'plc'; MD.editGrp = { uid: 1, cam: 'a', gid: '' }; renderMotionDock();");
const before = writes;
checked = [{ value: 'z1' }, { value: 'z2' }];
run('mdGeSyncOrder(); renderMotionDock(); renderMotionDock();');
out.redrawAfterChecks = writes - before;
// перерисовка по другой причине (добавили сценарий) возвращает набранное
const name = { id: 'geName', value: 'Шахта', type: 'text', dataset: {}, closest: () => null };
const box = { id: '', value: 'z2', type: 'checkbox', checked: true, dataset: {}, closest: () => ({}) };
fields = [name, box];
ctx.name_ = name; ctx.box_ = box;
run('mdGeSave(name_); mdGeSave(box_);');
name.value = ''; box.checked = false;
run("MV.cfg.scenarios.push({ id: 's9', name: 's', rule: 'or', sources: [] }); renderMotionDock();");
out.restored = [writes - before, name.value, box.checked];
// удаление окна: в «Отдельно» и «Уровне» место остаётся, в остальных источник уходит
run(`MV.cfg.scenarios = ['each', 'level', 'sum'].map((rule, i) => ({ id: 's' + i, name: rule, rule, signal: 'pulp', out: { kind: 'holding', address: 10 },
  sources: [{ camera: 'a', zone: 'z1' }, { camera: 'a', zone: 'z2' }] }));
  mdScDropSources((x) => x.zone === 'z1');`);
out.dropped = run('MV.cfg.scenarios.map((s) => s.sources)');
out.outText = run('MV.cfg.scenarios.map(mdScOutText)');
out.html = run('mdScenarioHtml(MV.cfg.scenarios[0], 0)');
// новое окно с освободившимся id не отмечено галочкой
out.z1checked = /value="a\/z1" checked/.test(out.html);
out.sumHtml = run('mdScenarioHtml(MV.cfg.scenarios[2], 2)');
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def panel(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не найден")
    script = tmp_path_factory.mktemp("panel") / "harness.js"
    script.write_text(HARNESS, encoding="utf-8")
    r = subprocess.run([node, str(script), str(ROOT / "page" / "static" / "js" / "multi")],
                       capture_output=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_panel_editor_is_not_redrawn_by_checking_zones(panel):
    assert panel["redrawAfterChecks"] == 0


def test_panel_editor_keeps_typed_values_over_redraw(panel):
    assert panel["restored"] == [1, "Шахта", True]


def test_panel_delete_keeps_places_only_in_ordered_rules(panel):
    gone = [{"camera": "a", "zone": "z1", "gone": True}, {"camera": "a", "zone": "z2"}]
    assert panel["dropped"] == [gone, gone, [{"camera": "a", "zone": "z2"}]]
    assert panel["outText"] == ["рег. 10–11", "рег. 10", "рег. 10"]
    assert "нет источника" in panel["html"] and "рег. 10 → 0" in panel["html"] and 'data-f="rmsrc"' in panel["html"]
    assert panel["z1checked"] is False


def test_panel_offers_state_signal_only_for_each_into_registers(panel):
    assert 'value="state" disabled' not in panel["html"], "«Отдельно» в регистр — «Состояние» доступно"
    assert 'value="state" disabled' in panel["sumHtml"]
