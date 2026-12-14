// Вкладка «ПЛК · сценарии · группы»: контроллеры и перенос значений на них.
// ПЛК 1 — cfg.modbus, добавленные — cfg.plcs[{id, …}]. У выхода {kind, address, plc}: без ключа plc он идёт в свой ПЛК камеры или сценария,
// а без него в первый (motion_engine.plc_target). Перенести плитку на ПЛК = задать выход, крестик или перенос вниз = убрать его.

const PB_TYPES = [['zone', 'Зоны'], ['shaft', 'Валы'], ['glass', 'Стёкла'], ['level', 'Уровни'], ['group', 'Группы'], ['cam', 'Камеры'], ['sc', 'Сценарии']];
const PB_FIRST = 100;           // с какого регистра раздаём на пустом контроллере
const PB_GROUP_BITS = { mirror: 1, level: 2, kiln: 3 };
const PB_VALUE = { bit: 'движение', state: 'состояние' };
const PB = { filter: 'all', sel: new Set(), drag: [] };

// несколько контроллеров понимает motion от 3.0.58: старый сервис номер молча отбросит и начнёт писать всё в первый
function pbSupported() {
  const v = /^(\d+)\.(\d+)\.(\d+)$/.exec(MV.version || '');
  return !v || (Number(v[1]) * 1e6 + Number(v[2]) * 1e3 + Number(v[3])) >= 3000058;
}
const PB_OLD = 'Нужен сервис КЗ (motion) 3.0.58 или новее — обновите его';

const pbPlcs = () => [{ id: 1, m: MV.cfg.modbus }].concat((MV.cfg.plcs || []).map((p) => ({ id: p.id, m: p })));
const pbPlc = (id) => (pbPlcs().find((p) => p.id === id) || {}).m;

// все значения, которые можно писать: {key, type, name, sub, owner (камера / сценарий / null), box, field, kinds, size, cam, scId, zone}
function pbValues() {
  const list = [];
  if (!MV.cfg) return list;
  const add = (v) => list.push(Object.assign({ kinds: ['holding', 'coil'], size: 1, owner: null }, v));
  const cams = mdCfgCams();
  cams.forEach((c) => {
    c.zones.forEach((z) => {
      const base = { owner: c, cam: c.id, box: z, field: 'out', name: z.name };
      const off = z.enabled === false ? ' · зона выключена' : '';
      const key = c.id + '/' + z.id;
      if (z.type === 'cycle') {
        add({ ...base, key: key + ':a', type: 'shaft', sub: c.name + ' · угол ×10' + off });
        add({ ...base, key: key + ':r', type: 'shaft', field: 'rpm_out', kinds: ['holding'], sub: c.name + ' · об/мин ×100' + off });
      } else if (z.type === 'clarity') add({ ...base, key, type: 'glass', kinds: ['holding'], sub: c.name + ' · мутность' + off });
      else if (ggIs(z)) {       // уровнемер пишется только через сценарий: пока его нет — плитка-заготовка, перенос создаст сценарий
        if (!pbHasScenario(c.id, 'zone', z.id)) add({ ...base, key: 'new:' + key, type: 'level', box: {}, owner: null, cam: '', kinds: ['holding'], sub: c.name + ' · уровень' + off, make: () => pbNewScenario(c.id, 'zone', z.id, z.name, 'value') });
      } else if (z.type === 'belt') {         // что именно писать, выбирают в карточке ленты
        const what = (z.out && z.out.value) || 'bit';
        add({ ...base, key, type: 'zone', zone: true, kinds: what === 'state' || what === 'fill' ? ['holding'] : ['holding', 'coil'], sub: c.name + ' · ' + (BL_VALUES.find((v) => v[0] === what) || [])[1] + off });
      } else if (z.type !== 'level') {        // окна стёкол декантатора сами не пишутся — пишется их вычисление «уровень»
        const states = z.motion !== false && (z.fill_metric || 'off') !== 'off';
        add({ ...base, key, type: 'zone', zone: true, states, sub: c.name + ' · ' + (z.motion === false ? 'наличие' : PB_VALUE[(z.out && z.out.value) || 'bit']) + off });
      }
    });
    (c.groups || []).forEach((g) => {
      // прямой вывод бывает у синхронности валов и у настроенных раньше вычислений; остальные пишутся через сценарий
      if (g.type !== 'mirror' && !g.out) {
        if (!pbHasScenario(c.id, 'group', g.id)) {
          add({ key: 'new:' + c.id + '/g:' + g.id, type: g.type === 'level' ? 'level' : 'group', box: {}, field: 'out', name: g.name, kinds: ['holding'],
            sub: c.name + ' · ' + (g.type === 'level' ? 'уровень' : mdIsKilnType(g.type) ? 'этапы цикла' : 'вычисление'), make: () => pbNewScenario(c.id, 'group', g.id, g.name, 'sum') });
        }
        return;
      }
      const bits = g.out && g.out.kind === 'coils' ? (PB_GROUP_BITS[g.type] || g.zones.length) : 1;
      add({ key: c.id + '/g:' + g.id, type: 'group', owner: c, cam: c.id, box: g, field: 'out', name: g.name, size: bits,
        kinds: g.out ? [g.out.kind] : ['holding'], sub: c.name + ' · ' + (g.type === 'mirror' ? 'рассинхрон' : 'вычисление') });
    });
    add({ key: c.id + ':alive', type: 'cam', owner: c, cam: c.id, box: c, field: 'status_out', name: 'Камера жива', sub: c.name });
  });
  const sh = MV.cfg.shafts;
  const hasShafts = cams.some((c) => c.zones.some((z) => z.type === 'cycle'));
  if (sh) {
    SH_IDS_ALL().forEach((id) => {
      const x = (sh.shafts || {})[id];
      if (x && (hasShafts || x.out_rpm)) add({ key: 'sh:' + id, type: 'shaft', box: x, field: 'out_rpm', shaft: true, kinds: ['holding'], name: SH_NAME[id] + ' скорость', sub: 'валы · об/мин ×100' });
    });
    SH_PAIRS.forEach((id) => {
      const x = (sh.pairs || {})[id];
      if (!x) return;
      if (hasShafts || x.out_angle) add({ key: 'pa:' + id, type: 'shaft', box: x, field: 'out_angle', shaft: true, kinds: ['holding'], name: 'Δ угла ' + SH_PAIR_NAME[id], sub: 'пара · 0,1°' });
      if (hasShafts || x.out_rpm) add({ key: 'pr:' + id, type: 'shaft', box: x, field: 'out_rpm', shaft: true, kinds: ['holding'], name: 'Δ скорости ' + SH_PAIR_NAME[id], sub: 'пара · 0,01 об/мин' });
    });
  }
  (MV.cfg.scenarios || []).forEach((s) => {
    const noCoil = s.rule === 'value' || s.rule === 'level' || s.signal === 'state' || mdScIsKiln(s, cams);
    const live = mdScLive(s), one = live.length === 1 ? live[0] : null;
    const src = one && cams.find((c) => c.id === one.camera);
    const grp = src && one.group ? (src.groups || []).find((g) => g.id === one.group) : null;     // сценарий одного вычисления показываем как его
    const level = s.rule === 'value' || (grp && grp.type === 'level');
    const rule = ((MD_SC_RULES.find((r) => r[0] === s.rule) || [])[1] || s.rule).toLowerCase();
    add({ key: 'sc:' + s.id, type: level ? 'level' : grp ? 'group' : 'sc', owner: s, scId: s.id, box: s, field: 'out', name: s.name,
      kinds: noCoil ? ['holding'] : ['holding', 'coil'], size: s.rule === 'each' ? Math.max(1, s.sources.length) : 1,
      sub: s.rule === 'value' ? (src ? src.name + ' · ' : '') + (s.scale === 1 ? 'целые %' : '% × 10') : grp ? src.name + (level ? ' · уровень' : ' · вычисление') : 'сценарий · ' + rule });
  });
  return list;
}
const SH_IDS_ALL = () => ['nl', 'np', 'vl', 'vp'];

// уже есть сценарий, который пишет именно это окно / вычисление (оно у него единственный источник)
const pbHasScenario = (cam, kind, id) => (MV.cfg.scenarios || []).some((s) => {
  const live = mdScLive(s);
  return live.length === 1 && live[0].camera === cam && live[0][kind] === id;
});
function pbNewScenario(cam, kind, id, name, rule) {
  const list = (MV.cfg.scenarios = MV.cfg.scenarios || []);
  let n = 1;
  while (list.some((s) => s.id === 's' + n)) n += 1;
  const s = { id: 's' + n, name, rule, signal: 'move', sources: [{ camera: cam, [kind]: id }], out: null };
  list.push(s);
  return s;
}

// где сейчас значение: номер контроллера, 'own' — свой ПЛК камеры или карточки, null — никуда не пишется
function pbWhere(v) {
  const o = v.box[v.field];
  if (!o) return null;
  if (o.plc != null) return o.plc;
  const own = v.owner && v.owner.modbus;
  if (own) return own.enable || own.host ? 'own' : null;
  return 1;
}

// один и тот же контроллер под двумя номерами — адреса общие
function pbLinkKey(v, at) {
  const m = at === 'own' ? v.owner.modbus : pbPlc(at);
  return m && m.host ? [m.host, m.port, m.device_id].join(':') : 'plc' + at;
}
const pbSize = (v) => (v.box[v.field] && v.box[v.field].kind === 'coils' ? v.size : v.box[v.field] && v.box[v.field].kind === 'bits' ? 1 : v.size);
const pbCoil = (o) => o.kind === 'coil' || o.kind === 'coils';

// занятые диапазоны: пересечение на одном контроллере и в одной таблице (регистры / coil) — ошибка настройки
function pbClashes(values) {
  const used = values.map((v) => ({ v, at: pbWhere(v) })).filter((x) => x.at !== null)
    .map((x) => { const o = x.v.box[x.v.field]; return { key: x.v.key, link: pbLinkKey(x.v, x.at) + (pbCoil(o) ? 'c' : 'r'), a: o.address, b: o.address + pbSize(x.v) - 1 }; });
  const bad = new Set();
  used.forEach((x, i) => used.slice(i + 1).forEach((y) => { if (x.link === y.link && x.a <= y.b && y.a <= x.b) { bad.add(x.key); bad.add(y.key); } }));
  return bad;
}

function pbNextAddr(values, plc, coil, moving) {
  const link = pbLinkKey({}, plc);
  let next = PB_FIRST;
  values.forEach((v) => {
    const at = pbWhere(v);
    if (at === null || v.key === moving || pbLinkKey(v, at) !== link) return;
    const o = v.box[v.field];
    if (pbCoil(o) === coil) next = Math.max(next, o.address + pbSize(v));
  });
  return Math.min(next, 65535);
}

// перенести значения на контроллер (plc — номер) или убрать запись (null)
function pbAssign(keys, plc) {
  if (plc !== null && plc !== 1 && !pbSupported()) { alert(PB_OLD); return; }
  mdEdit(() => {
    keys.forEach((key) => {
      const values = pbValues();
      const v = values.find((x) => x.key === key);
      if (!v || pbWhere(v) === plc) return;
      const old = v.box[v.field];
      if (plc === null) { v.box[v.field] = null; return; }
      if (v.make) v.box = v.make();
      const kind = old && v.kinds.includes(old.kind) ? old.kind : v.kinds[0];
      const out = { kind, address: pbNextAddr(values, plc, pbCoil({ kind }), key) };
      if (v.zone) out.value = (old && old.value) || 'bit';
      if (plc !== 1 || (v.owner && v.owner.modbus)) out.plc = plc;      // у владельца свой ПЛК — первый тоже называем явно
      v.box[v.field] = out;
    });
    PB.sel.clear();
  }, true);
}

function pbTile(v, at, bad) {
  const o = v.box[v.field];
  const reg = at === null ? '' : `<label class="pb-reg">${pbCoil(o) ? 'coil' : 'рег.'}<input type="number" min="0" max="65535" value="${o.address}" data-pb="addr" draggable="false" /></label><button type="button" class="pb-x" data-pb="unset" title="Не писать">×</button>`;
  const range = at !== null && pbSize(v) > 1 ? ` · занимает ${o.address}–${o.address + pbSize(v) - 1}` : '';
  const pick = v.zone && v.states && at !== null;
  const sub = `<span${pick ? ' class="pb-pick" data-pb="value" title="Что писать: нажмите — движение 0/1 или состояние 0 пусто / 1 стоит / 2 движется"' : ''}>${escapeHtml(v.sub)}</span>`;
  const title = v.name + ' — ' + v.sub + range + (bad.has(v.key) ? ' · этот адрес занят и другим значением' : '');
  return `<div class="pb-t pb-t--${v.type}${PB.sel.has(v.key) ? ' is-sel' : ''}${bad.has(v.key) ? ' is-bad' : ''}" draggable="true" data-key="${escapeHtml(v.key)}" title="${escapeHtml(title)}"><div class="pb-nm"><b>${escapeHtml(v.name)}</b>${sub}</div>${reg}</div>`;
}

function pbBlockHtml(p, own, bad) {
  const m = p.m, open = MD.open['plc' + p.id];
  const a = `data-md="p" data-plc="${p.id}"`;
  const tiles = own.slice().sort((x, y) => x.box[x.field].address - y.box[y.field].address).map((v) => pbTile(v, p.id, bad)).join('');
  const cfg = open ? `<div class="md-plc__grid pb-cfg">
      <label><span>IP контроллера</span><input type="text" class="md-plc__ip" ${a} data-f="host" value="${escapeHtml(m.host)}" placeholder="192.168.0.10" /></label>
      <label><span>Порт</span>${mdNum(a + ' data-f="port"', m.port, 'min="1" max="65535"')}</label>
      <label><span>Unit ID</span>${mdNum(a + ' data-f="device_id"', m.device_id, 'min="0" max="255"')}</label>
      <label title="Значения пишутся сразу при изменении и ещё раз с этим периодом"><span>Обновлять не реже, с</span>${mdNum(a + ' data-f="write_period_s"', m.write_period_s, 'min="0.1" step="0.1"')}</label>
      ${mdMultiBox(a, m, 'Подряд идущие регистры — одним запросом')}
      <label class="md-plc__ping"><span>Проверка связи, регистр</span>${mdNum('data-pb="pingaddr"', 0, 'min="0" max="65535"')}<button type="button" class="btn-secondary md-x" data-pb="ping" data-plc="${p.id}">Прочитать</button></label>
    </div><div class="pb-foot"><span class="net-hint" data-pb="pinginfo">Проверка только читает один регистр, в ПЛК ничего не пишется.</span>${p.id > 1 ? `<button type="button" class="btn-secondary md-x" data-pb="del" data-plc="${p.id}">удалить ПЛК</button>` : ''}</div>` : '';
  return `<div class="pb-plc${m.enable ? ' is-on' : ''}" data-drop="${p.id}">
    <div class="pb-head" data-pb="open" data-plc="${p.id}" title="Нажмите — настройки подключения">
      <span class="pb-no">ПЛК ${p.id}</span><span class="pb-name" data-pb="name" data-plc="${p.id}" title="Двойной клик — подписать">${escapeHtml(m.name || 'без подписи')}</span>
      <span class="pb-state" data-pbstate="${p.id}"></span><span class="pb-ip">${escapeHtml(m.host || 'IP не задан')}</span><span class="pb-cnt">${own.length}</span>
      <label class="switch-toggle md-sw" title="Запись в этот ПЛК"><span class="switch"><input type="checkbox" ${a} data-f="enable"${m.enable ? ' checked' : ''} /><span class="switch-track"></span></span></label>
    </div>
    <div class="pb-grid">${tiles || '<div class="pb-empty">перетащи сюда значения</div>'}</div>${cfg}</div>`;
}

// свой ПЛК камеры или карточки уровня: показываем отдельно, перенести оттуда на общий ПЛК можно
function pbOwnHtml(values, bad) {
  const groups = new Map();
  values.filter((v) => pbWhere(v) === 'own').forEach((v) => {
    const m = v.owner.modbus, k = [m.host, m.port, m.device_id, m.enable].join('|');
    if (!groups.has(k)) groups.set(k, { m, list: [] });
    groups.get(k).list.push(v);
  });
  return [...groups.values()].map((g) => `<div class="pb-plc pb-plc--own${g.m.enable ? ' is-on' : ''}">
    <div class="pb-head"><span class="pb-no">свой</span><span class="pb-name">настройки камеры / карточки уровня</span><span class="pb-ip">${escapeHtml(g.m.host || 'IP не задан')}${g.m.enable ? '' : ' · выключен'}</span><span class="pb-cnt">${g.list.length}</span></div>
    <div class="pb-grid">${g.list.map((v) => pbTile(v, 'own', bad)).join('')}</div></div>`).join('');
}

function mdPlcBoardHtml() {
  if (!MV.cfg || !MV.cfg.modbus) return '<p class="net-hint">Нет настроек: сервис КЗ не отвечает.</p>';
  const values = pbValues(), bad = pbClashes(values);
  const known = new Set(pbPlcs().map((p) => p.id));
  const free = values.filter((v) => { const at = pbWhere(v); return at === null || (at !== 'own' && !known.has(at)); });
  [...PB.sel].forEach((k) => { if (!values.some((v) => v.key === k)) PB.sel.delete(k); });
  const chips = [['all', 'Все', free.length]].concat(PB_TYPES.map(([k, t]) => [k, t, free.filter((v) => v.type === k).length]).filter((c) => c[2]))
    .map(([k, t, n]) => `<button type="button" class="pb-chip${PB.filter === k ? ' is-on' : ''}" data-pb="filter" data-k="${k}">${t} <i>${n}</i></button>`).join('');
  if (PB.filter !== 'all' && !free.some((v) => v.type === PB.filter)) PB.filter = 'all';
  const pool = PB_TYPES.filter(([k]) => PB.filter === 'all' || PB.filter === k).map(([k, t]) => {
    const l = free.filter((v) => v.type === k);
    return l.length ? `<div class="pb-sec">${t}</div><div class="pb-grid">${l.map((v) => pbTile(v, null, bad)).join('')}</div>` : '';
  }).join('') || '<p class="net-hint">Всё назначено.</p>';
  const to = PB.sel.size ? `<div class="pb-bar">Выбрано ${PB.sel.size} → ${pbPlcs().map((p) => `<button type="button" class="btn-secondary md-x" data-pb="to" data-plc="${p.id}">ПЛК ${p.id}</button>`).join('')}<button type="button" class="btn-secondary md-x" data-pb="to" data-plc="0">не писать</button></div>` : '';
  const ok = pbSupported();
  return `<div class="md-h md-h--row md-h--sec"><button type="button" class="md-add" data-pb="add" title="${ok ? 'Добавить ПЛК' : PB_OLD}"${ok ? '' : ' disabled'}>+</button>Подключения <span class="md-dim">двойной клик по названию — подписать</span><span class="md-dim" id="md-plcsum"></span></div>
    ${pbPlcs().map((p) => pbBlockHtml(p, values.filter((v) => pbWhere(v) === p.id), bad)).join('')}${pbOwnHtml(values, bad)}
    <h3 class="md-h md-h--row md-h--sec">Значения <span class="md-dim">перетащи на ПЛК или выдели несколько · не назначено: ${free.length}</span></h3>
    <div class="pb-chips">${chips}</div><div class="pb-pool" data-drop="0">${pool}</div>${to}`;
}

// подпись состояния записи в каждый контроллер: по камерам, сценариям и валам
function pbPaintLive() {
  if (!MV.cfg || !MV.cfg.modbus) return;
  const res = {};
  const put = (id, ok, err) => { const r = res[id] || (res[id] = { ok: 0, bad: [] }); if (ok === false) r.bad.push(err || 'ошибка'); else if (ok) r.ok += 1; };
  pbValues().forEach((v) => {
    const at = pbWhere(v);
    if (at === null || at === 'own') return;
    if (v.scId) { const s = (MV.scen || []).find((q) => q.id === v.scId); if (s) put(at, s.ok, s.error); }
    else if (v.cam) {
      const p = (MV.states[v.cam] || {}).plc || {};
      const o = v.box[v.field], one = p.by ? p.by[String(o.plc || '')] : p;
      if (one) put(at, one.ok, one.error);
    } else if (v.shaft && MV.shafts && MV.shafts.plc) put(at, MV.shafts.plc.ok, 'ошибка записи валов');
  });
  document.querySelectorAll('[data-pbstate]').forEach((e) => {
    const id = Number(e.dataset.pbstate), m = pbPlc(id), r = res[id];
    const [txt, cls] = !m || !m.enable ? ['', ''] : !r ? ['', ''] : r.bad.length ? ['ошибка записи', 'is-bad'] : r.ok ? ['записано', 'is-ok'] : ['ждём', ''];
    e.textContent = txt;
    e.className = 'pb-state ' + cls;
    e.title = r && r.bad.length ? [...new Set(r.bad)].join('; ') : '';
  });
}

// что на вкладке видно из настроек: изменилось — перерисовываем
const pbKey = () => (MV.cfg && MV.cfg.modbus ? JSON.stringify([MV.cfg.modbus, MV.cfg.plcs, pbValues().map((v) => [v.key, v.name, v.sub, v.box[v.field]])]) : '');

function pbRedraw() { MD.key = ''; renderMotionDock(); }

function pbRename(span) {
  const m = pbPlc(Number(span.dataset.plc));
  if (!m || span.querySelector('input')) return;
  span.innerHTML = `<input type="text" maxlength="30" value="${escapeHtml(m.name || '')}" placeholder="например, Участок 1" />`;
  const i = span.firstChild;
  let done = false;
  const finish = (save) => {
    if (done) return;
    done = true;
    const name = i.value.trim();
    if (save && name !== (m.name || '')) mdEdit(() => { if (name) m.name = name; else delete m.name; }, true);
    else pbRedraw();
  };
  i.addEventListener('blur', () => finish(true));
  i.addEventListener('keydown', (e) => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); });
  i.addEventListener('change', (e) => e.stopPropagation());
  i.focus();
  i.select();
}

async function pbClick(e) {
  if (MD.tab !== 'plc' || !MV.cfg) return;
  const hit = e.target.closest('[data-pb]'), tile = e.target.closest('.pb-t');
  const act = hit ? hit.dataset.pb : '';
  if (act === 'add') {
    if (!pbSupported()) return;
    const ids = new Set((MV.cfg.plcs || []).map((p) => p.id));
    let id = 2;
    while (ids.has(id)) id += 1;
    MD.open['plc' + id] = true;
    mdEdit(() => { MV.cfg.plcs = (MV.cfg.plcs || []).concat({ id, enable: false, host: '', port: 502, device_id: 1, write_period_s: 1 }).sort((a, b) => a.id - b.id); }, true);
  } else if (act === 'del') {
    const id = Number(hit.dataset.plc);
    const busy = pbValues().filter((v) => (v.box[v.field] || {}).plc === id);
    if (busy.length) { alert('На ПЛК ' + id + ' назначены значения (' + busy.length + '). Сначала перенесите их в другой ПЛК или уберите.'); return; }
    if (!confirm('Удалить ПЛК ' + id + '?')) return;
    mdEdit(() => { MV.cfg.plcs = (MV.cfg.plcs || []).filter((p) => p.id !== id); if (!MV.cfg.plcs.length) delete MV.cfg.plcs; }, true);
  } else if (act === 'unset') pbAssign([tile.dataset.key], null);
  else if (act === 'to') pbAssign([...PB.sel], Number(hit.dataset.plc) || null);
  else if (act === 'filter') { PB.filter = hit.dataset.k; pbRedraw(); }
  else if (act === 'value') {
    const v = pbValues().find((x) => x.key === tile.dataset.key);
    if (v && v.box[v.field]) mdEdit(() => { v.box[v.field].value = v.box[v.field].value === 'state' ? 'bit' : 'state'; }, true);
  } else if (act === 'ping') {
    const m = pbPlc(Number(hit.dataset.plc)), box = hit.closest('.pb-plc'), info = box.querySelector('[data-pb="pinginfo"]');
    info.textContent = 'читаю…';
    const r = await mvJson('/api/motion/modbus_ping', { host: m.host, port: m.port, device_id: m.device_id, address: parseInt(box.querySelector('[data-pb="pingaddr"]').value, 10) || 0 });
    info.textContent = r.error ? r.error : (r.ok ? 'связь есть, регистр = ' + r.info + ' (только чтение)' : 'нет связи: ' + r.info);
  } else if (tile) {
    if (e.target.closest('input, label, button')) return;
    const k = tile.dataset.key;
    if (PB.sel.has(k)) PB.sel.delete(k); else PB.sel.add(k);
    pbRedraw();
  } else if (act === 'open') {
    if (e.target.closest('label, input, button, [data-pb="name"]')) return;
    const k = 'plc' + hit.dataset.plc;
    MD.open[k] = !MD.open[k];
    pbRedraw();
  }
}

function pbChange(e) {
  if (e.target.dataset.pb !== 'addr') return;
  const tile = e.target.closest('.pb-t');
  const v = pbValues().find((x) => x.key === tile.dataset.key);
  if (v && v.box[v.field]) mdEdit(() => { v.box[v.field].address = Math.min(65535, Math.max(0, parseInt(e.target.value, 10) || 0)); }, true);
}

// слушатели вешаются один раз на тело панели: оно переживает перерисовки вкладок
function pbBind(body) {
  if (!body || body.dataset.pbBound) return;
  body.dataset.pbBound = '1';
  body.addEventListener('click', pbClick);
  body.addEventListener('change', pbChange);
  body.addEventListener('dblclick', (e) => { const s = e.target.closest('[data-pb="name"]'); if (s && MD.tab === 'plc') pbRename(s); });
  const clear = () => body.querySelectorAll('.is-over').forEach((x) => x.classList.remove('is-over'));
  body.addEventListener('dragstart', (e) => {
    const t = e.target.closest && e.target.closest('.pb-t');
    if (!t) return;
    const k = t.dataset.key;
    PB.drag = PB.sel.has(k) ? [...PB.sel] : [k];
    e.dataTransfer.setData('text/plain', PB.drag.join(','));
    e.dataTransfer.effectAllowed = 'move';
  });
  body.addEventListener('dragover', (e) => {
    const z = e.target.closest('[data-drop]');
    clear();
    if (z && PB.drag.length) { e.preventDefault(); z.classList.add('is-over'); }
  });
  body.addEventListener('drop', (e) => {
    const z = e.target.closest('[data-drop]');
    clear();
    if (!z || !PB.drag.length) return;
    e.preventDefault();
    const keys = PB.drag;
    PB.drag = [];
    pbAssign(keys, Number(z.dataset.drop) || null);
  });
  body.addEventListener('dragend', () => { PB.drag = []; clear(); });
}
