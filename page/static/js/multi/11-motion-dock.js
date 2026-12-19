// ---------- КЗ: нижняя панель — «Зоны · тренды» и «ПЛК · сценарии · группы» + окно разметки зоны ----------
// Фокус на RTSP-камере — панель этой камеры; фокуса нет (пустая ячейка или клик мимо ячеек) — общий вид: все камеры с КЗ.
// Правки применяются сразу (автосохранение с задержкой, PUT /api/motion/config).
const MD_WIN_KEY = 'mvTrendWin';
const MD_WIN_MIN = 30;
const MD_WIN_MAX = 7200;
// статистика зон (ср / мин / макс за окно): считает сервис движения, окно до суток
const MD_STAT_KEY = 'mvStatWin';
const MD_VIS_WINS = [[7200, '2 ч'], [14400, '4 ч'], [86400, '24 ч']];
const MD_VIS_KEY = 'mdVisWin';
const MD_VIS_COLORS = ['#6c7bff', '#f59e0b', '#34d399', '#f472b6'];     // левая — синяя, правая — оранжевая
function mdLoadVisWin() {
  try {
    const v = Number(localStorage.getItem(MD_VIS_KEY));
    if (MD_VIS_WINS.some(([x]) => x === v)) return v;
  } catch (e) { /* без памяти браузера — по умолчанию */ }
  return 86400;
}
const MD_STAT_WINS = [[300, '5 мин'], [900, '15 мин'], [3600, '1 ч'], [10800, '3 ч'], [28800, '8 ч'], [86400, '24 ч']];
const MD_STAT_EVERY_MS = 5000;
const MD_OPEN_KEY = 'mvZoneOpenAll';

// окно трендов, секунд (колесо мыши над графиком); запоминаем между перезапусками страницы
function mdLoadWin() {
  try {
    const v = Number(localStorage.getItem(MD_WIN_KEY));
    if (v >= MD_WIN_MIN && v <= MD_WIN_MAX) return v;
  } catch (e) { /* без памяти браузера — по умолчанию */ }
  return 1200;
}

function mdLoadStatWin() {
  try {
    const v = Number(localStorage.getItem(MD_STAT_KEY));
    if (MD_STAT_WINS.some(([s]) => s === v)) return v;
  } catch (e) { /* без памяти браузера — по умолчанию */ }
  return 10800;
}

function mdLoadOpenAll() {
  try { return localStorage.getItem(MD_OPEN_KEY) === '1'; } catch (e) { return false; }
}

const MD = {
  peekKey: '',          // что сейчас показано во всплывающем кадре (пусто — ничего)
  peekFrames: {},       // id камеры → { t, p } кадр для подсказки (кэш на 3 с)
  statWin: mdLoadStatWin(),
  visWin: mdLoadVisWin(),   // период графика «Видимость стрелок», с
  vis: {},              // id камеры → ответ /api/motion/visibility
  visAt: {},            // id камеры → когда и за какой период запрошено
  stats: {},            // id камеры → ответ /api/motion/stats
  statAt: 0,
  statBusy: false,
  tab: 'zones',
  key: '',
  saveTimer: null,
  rev: 0,
  saveLabel: '',
  saveCls: '',
  editGrp: null,        // { uid, cam, gid, order, draft } — открытый редактор вычисления (gid '' — новое); order и draft — набранное, но не сохранённое
  geSeq: 0,             // номер открытия редактора вычисления: только он входит в ключ перерисовки панели
  trendBusy: false,
  trendDirty: false,
  win: mdLoadWin(),
  open: {},             // ключи «камера-зона» раскрытых строк окон
  openAll: mdLoadOpenAll(),   // галочка «подробно» — раскрыты все строки
  winTimer: null,
  mark: null,           // { cam, pts, cursor, fw, fh, closed }
  markBusy: false,
};
const MD_THR = { flow: [0.9, 0.6], diff: [4.0, 2.0] };
const mdEl = (id) => document.getElementById(id);

// 'cam' — в фокусе RTSP-камера; 'all' — фокуса нет (пустая ячейка / клик мимо): все камеры; 'none' — в фокусе GigE (панели нет)
function mdMode() {
  const s = focusedSource();
  if (!s) return 'all';
  return s.kind === 'rtsp' ? 'cam' : 'none';
}

function mdCamera() {
  const source = focusedSource();
  if (!source || source.kind !== 'rtsp') return { source: null, cam: null };
  return { source, cam: mvCam(source.serial) };
}

const mdCfgCams = () => (MV.cfg && MV.cfg.cameras) || [];

// IP камеры из адреса потока — подпись справа в скобках, чтобы отличать камеры с похожими именами (логин и пароль не показываем)
function mdIp(url) {
  const m = /^[a-z]+:\/\/(?:[^@/]*@)?([^:/?#]+)/i.exec(String(url || ''));
  return m ? m[1] : '';
}
const mdIpTag = (url) => { const ip = mdIp(url); return ip ? ` <span class="md-ip">(${escapeHtml(ip)})</span>` : ''; };

// камеры, чьи зоны и тренды показываем: в фокусе — одна, иначе все с включённым КЗ
function mdShownCams() {
  if (mdMode() === 'cam') {
    const { cam } = mdCamera();
    return cam && cam.enabled ? [cam] : [];
  }
  return mdCfgCams().filter((c) => c.enabled);
}

function mdFmtWin(s) {
  if (s < 120) return Math.round(s) + ' с';
  if (s < 3600) return Math.round(s / 60) + ' мин';
  return (Math.round(s / 360) / 10).toString().replace('.', ',') + ' ч';
}

function setMotionDock(open) {
  MV.dockOpen = open;
  saveView({ dock: open });
  const dock = mdEl('motionDock');
  if (dock) dock.hidden = !open;
  document.getElementById('multiMotionBtn')?.classList.toggle('is-dock', open);
  MD.key = '';
  renderMotionDock();
  if (open) setTimeout(drawAllMotionTiles, 50);
}

// ---------- автосохранение ----------
const MD_SAVE_DELAY = 3000;   // мс тишины после последней правки, потом уходит на сервис
function mdPaintSave() {
  const el = mdEl('mdSave');
  if (el) { el.textContent = MD.saveLabel; el.className = 'motion-dock__save ' + MD.saveCls; }
}

function mdCommit() {
  if (mvReadOnly()) return;        // «Оператор»: конфиг зон только читаем
  MV.dirty = true;
  MD.rev += 1;
  MD.saveLabel = 'изменено, сохраню через 3 с…';
  MD.saveCls = '';
  mdPaintSave();
  clearTimeout(MD.saveTimer);
  MD.saveTimer = setTimeout(mdFlush, MD_SAVE_DELAY);
}

async function mdFlush() {
  const rev = MD.rev;
  const r = await mvJson('/api/motion/config', MV.cfg, 'PUT');
  if (rev !== MD.rev) return;
  if (!r || r.error || !Array.isArray(r.cameras)) {
    MD.saveLabel = 'не сохранено: ' + (r?.error || 'нет ответа сервиса');
    MD.saveCls = 'is-bad';
    // Опрос не должен затереть правки, если сервис перезапускался во время сохранения.
    if (!r || r.transportError || String(r.error).startsWith('сервис движения не отвечает')) {
      clearTimeout(MD.saveTimer);
      MD.saveTimer = setTimeout(() => {
        if (MV.dirty && MD.rev === rev && !mvReadOnly()) mdFlush();
      }, MD_SAVE_DELAY);
    }
  } else {
    MV.cfg = r;
    MV.dirty = false;
    if (MD.resetPending) { MD.resetPending = false; MD.key = ''; renderMotionDock(); }
    MD.saveLabel = '✓ сохранено ' + new Date().toLocaleTimeString();
    MD.saveCls = 'is-ok';
  }
  mdPaintSave();
}

// правка → тут же в локальный конфиг, на сервис уйдёт через 3 с после последней правки
// «вести»: по цвету / по отражателям — одним переключателем на все валы камеры (под кнопкой «Разметить»)
const mdLeadZones = (cam) => (cam ? cam.zones.filter((z) => z.type === 'cycle' && z.enabled !== false && (z.tip_hsv || []).length) : []);

function mdPaintLead(cam) {
  const box = mdEl('mdLead');
  if (!box) return;
  const cyc = !!cam && cam.zones.some((z) => z.type === 'cycle' && z.enabled !== false);
  box.hidden = !cyc;
  if (!cyc) return;
  const zs = mdLeadZones(cam), n = zs.filter((z) => z.tip_lead).length;
  const cur = !zs.length ? '' : n === zs.length ? '1' : n === 0 ? '0' : 'mix';
  box.classList.toggle('is-off', !zs.length || !cam.enabled);
  box.querySelectorAll('button').forEach((b) => {
    b.classList.toggle('on', b.dataset.v === cur);
    b.disabled = !zs.length || !cam.enabled;
  });
  box.title = !zs.length ? 'Отражатели не заданы ни у одного вала: угол только по цвету (вкладка «Валы» → «Цвета палок» → «Светоотражатели»)'
    : cur === 'mix' ? 'У валов по-разному: нажмите, чтобы выровнять' : 'Чем вести угол вала: по цвету (отражатели уточняют) или по отражателям (цвет показывает, где красный конец)';
}

function mdOnLead(e) {
  const b = e.target.closest('button[data-v]');
  const { cam } = mdCamera();
  if (!b || b.disabled || !cam || mvReadOnly()) return;
  mdEdit(() => { mdLeadZones(cam).forEach((z) => { z.tip_lead = b.dataset.v === '1'; }); }, true);
}

function mdEdit(mutate, rerender) {
  if (mvReadOnly()) return;
  mutate();
  mdCommit();
  if (rerender) { MD.key = ''; renderMotionDock(); }
  drawAllMotionTiles();
}

// ---------- каркас панели ----------
function mdPill(st, conn) {
  if (!MV.online) return ['сервис КЗ не запущен', 'is-bad'];
  if (!conn) return ['КЗ выключено', ''];
  if (!st) return ['нет данных', 'is-bad'];
  if (st.result && st.result.corrupt) return ['битый поток — результаты не учитываются', 'is-warn'];
  if (!st.connected) return ['нет связи с камерой', 'is-bad'];
  if (st.result && !st.result.alive) return [st.result.reason || 'нет данных', 'is-bad'];
  const ld = mdPerfTotal(st.id).load;
  const hot = ld != null && ld >= 60;
  return ['жива · ' + st.fps + ' к/с' + (st.decoder === 'gpu' ? ' · GPU' : '') + (hot ? ' · загрузка ' + Math.round(ld) + ' %' : ''), ld != null && ld >= 100 ? 'is-bad' : hot ? 'is-warn' : 'is-ok'];
}

// ---------- замеры: сколько времени уходит на кадр (вкладка «Камеры») ----------
// Этапы одного кадра идут друг за другом в потоке камеры, поэтому их среднее складываем и сравниваем с интервалом между кадрами.
const MD_PERF_STAGES = [['frame', 'чтение кадра', 'Забрать кадр из потока и декодировать'], ['zones', 'зоны', 'Зоны «стоит / движется», в том числе шахта'],
  ['shafts', 'валы', 'Поиск палок по цвету'], ['juice', 'цветомер', 'Мутность образца по кругам'], ['gate', 'уровнемеры', 'Столбики и стрелки: уровень по цвету']];
function mdMs(v) { return (v == null ? '—' : (Math.round(v * 10) / 10).toString().replace('.', ',')) + ' мс'; }
function mdPerfTotal(cid) {
  let sum = 0, mx = 0, budget = null, any = false;
  MD_PERF_STAGES.forEach(([k]) => {
    const m = MV.perf && MV.perf[cid + ':' + k];
    if (!m) return;
    any = true; sum += m.avg; mx += m.max;
    if (m.budget_ms) budget = m.budget_ms;
  });
  return { any, sum, max: mx, budget, load: any && budget ? 100 * sum / budget : null };
}
function mdPerfHtml(c) {
  const t = mdPerfTotal(c.id);
  if (!t.any) return '<span class="md-dim">время обработки кадра: нет данных</span>';
  const chip = (label, m, hint) => {
    const cls = m.load != null && m.load >= 100 ? ' is-bad' : m.load != null && m.load >= 60 ? ' is-warn' : '';
    return '<span class="md-perf__it' + cls + '" title="' + hint + '. Среднее ' + mdMs(m.avg) + ', p95 ' + mdMs(m.p95) + ', макс ' + mdMs(m.max) + ', кадров ' + m.n + '">'
      + label + ' <b>' + mdMs(m.avg) + '</b></span>';
  };
  let h = MD_PERF_STAGES.map(([k, label, hint]) => {
    const m = MV.perf[c.id + ':' + k];
    return m ? chip(label, m, hint) : '';
  }).join('');
  (c.groups || []).filter((g) => g.type === 'level').forEach((g) => {     // уровень декантатора считается в своём потоке раз в infer_interval_s
    const m = MV.perf[g.id + ':level'];
    if (m) h += chip('уровень', m, 'Весь круг: кадр → сервис уровня → уровень');
  });
  const cls = t.load != null && t.load >= 100 ? ' is-bad' : t.load != null && t.load >= 60 ? ' is-warn' : '';
  return '<span class="md-perf__sum' + cls + '" title="Сумма средних по этапам к интервалу между кадрами анализа (' + mdMs(t.budget) + '). Выше 100 % — не успеваем">на кадр <b>'
    + mdMs(t.sum) + '</b> из ' + mdMs(t.budget).replace(' мс', '') + ' · ' + Math.round(t.load) + ' %</span>' + h;
}

// общий вид: сколько камер с КЗ и все ли живы
function mdAllPill() {
  if (!MV.online) return ['сервис КЗ не запущен', 'is-bad'];
  const on = mdCfgCams().filter((c) => c.enabled);
  if (!on.length) return ['КЗ нигде не включено', ''];
  const bad = on.filter((c) => mdPill(MV.states[c.id], true)[1] !== 'is-ok').length;
  const rec = on.filter((c) => (MV.states[c.id] || {}).recording).length;
  return [on.length + ' с КЗ' + (bad ? ' · проблем: ' + bad : '') + (rec ? ' · пишется: ' + rec : ''), bad ? 'is-warn' : 'is-ok'];
}

function renderMotionDock() {
  const dock = mdEl('motionDock');
  if (!dock) return;
  const mode = mdMode();
  dock.hidden = !MV.dockOpen || mode === 'none';   // фокус на GigE-ячейке — панель прячется и возвращается сама
  if (dock.hidden) return;
  const { source, cam } = mdCamera();
  const all = mode === 'all';
  if (MD.tab !== 'zones' && MD.tab !== 'plc' && MD.tab !== 'cams' && MD.tab !== 'level' && MD.tab !== 'shafts' && MD.tab !== 'juice' && MD.tab !== 'config' && MD.tab !== 'export') MD.tab = 'zones';
  const ro = mvReadOnly();
  if (ro && (MD.tab === 'plc' || MD.tab === 'config')) MD.tab = 'zones';       // вкладки настроек оператору скрыты (data-kip)

  const cams = mdCfgCams();
  // вкладки «Уровень / Сок / Валы» есть, только когда это размечено (кнопки «Разметить …» в шапке); нет разметки — нет вкладки
  const mine = all || !cam ? cams : [cam];   // вкладки — по камере под курсором/выбранной; в «все камеры» — по всем
  if (all && MD.tab === 'export') MD.tab = 'zones';
  const has = {
    export: !all && !!source,
    level: mine.some((c) => !!lvGroup(c) || c.zones.some((z) => z.type === 'level')),
    juice: mine.some((c) => c.zones.some((z) => z.type === 'clarity' || z.sugar)),
    shafts: mine.some((c) => c.zones.some((z) => z.type === 'cycle') || (c.groups || []).some((g) => g.type === 'mirror')),
  };
  dock.querySelectorAll('[data-md-tab]').forEach((b) => { if (b.dataset.mdTab in has) b.hidden = !has[b.dataset.mdTab]; });
  if (MD.tab in has && !has[MD.tab] && MV.cfg) MD.tab = 'zones';
  const camKey = all
    ? cams.map((c) => c.id + (c.enabled ? '1' : '0') + c.zones.length + '/' + (c.groups || []).length + (mdSndGroup(c) ? 's' : '')).join(',')
    : (cam ? [cam.enabled ? 1 : 0, cam.zones.length, (cam.groups || []).length, mdSndGroup(cam) ? 's' : ''].join('/') : 'x');
  const key = [mode, source ? source.serial : '', MD.tab, MV.online, MV.canSugarGallery, ro, camKey, MD.editGrp ? MD.editGrp.uid : 0,   // набор в редакторе панель не перерисовывает
    ((MV.cfg && MV.cfg.scenarios) || []).length, state.cameras.length, cams.length,
    MD.tab === 'plc' && typeof pbKey === 'function' ? pbKey() : ''].join('|');

  // шапка: название, тумблер КЗ (серый, когда выключено), разметка, запись
  dock.classList.toggle('is-cv-off', all ? !cams.some((c) => c.enabled) : !(cam && cam.enabled));
  mdEl('mdCamName').textContent = all ? 'Все камеры' : (source.label || source.serial);
  const sw = mdEl('mdSwitch');
  sw.disabled = !MV.online || ro;
  sw.checked = !!(cam && cam.enabled);
  mdEl('mdSwitchWrap').hidden = all;
  mdEl('mdClear').hidden = all || ro;
  mdEl('mdClear').disabled = !MV.online || !cam || MV.dirty;
  mdEl('mdMark').hidden = all;
  const learn = mdEl('mdFlowLearn');
  if (learn) {
    learn.hidden = all || ro || !!window.TRAINER || !bgTargets(cam).length;
    paintFlowStatus(learn.hidden ? null : cam);
    learn.disabled = !cam?.enabled || MV.dirty || !MV.canLearnFlow;
    learn.title = !MV.online ? 'Нет связи с сервисом движения' : !MV.canLearnFlow ? 'Обновите сервис движения для обучения по фону'
      : MV.dirty ? 'Дождитесь сохранения настроек' : 'Автообучение Flow по неподвижному фону';
  }
  mdEl('mdRec').hidden = all;
  mdEl('mdAll').hidden = all;
  mdEl('mdMark').disabled = !(cam && cam.enabled);
  mdEl('mdRec').disabled = !(cam && cam.enabled);
  mdPaintLead(all ? null : cam);
  mdEl('mdRecAll').hidden = !all;
  mdEl('mdRecZip').hidden = !all;
  mdEl('mdRecAll').disabled = !cams.some((c) => c.enabled);
  dock.querySelectorAll('[data-md-tab]').forEach((b) => b.classList.toggle('is-active', b.dataset.mdTab === MD.tab));
  const cap = mdEl('mdCap');
  setCapLine(cap, MV.online, 'Сервис движения работает', 'Сервис движения не запущен (motion_service\\setup.bat, потом перезапуск MaxVision)');
  mdPaintSave();
  if (key === MD.key) return;
  MD.key = key;
  saveView({ tab: MD.tab });

  const body = mdEl('mdBody');
  const restoreUi = mdSnapUi(body);
  if (MD.tab === 'plc') {
    body.innerHTML = mdPlcHtml();
    mdBindPlc();
    if (MD.editGrp) { mdGeRestore(); mdSyncGroupEditor(); }
  } else if (MD.tab === 'export' && source) {
    renderCameraPack(body, source.serial);
  } else if (MD.tab === 'cams') {
    body.innerHTML = mdCamsTabHtml();
  } else if (MD.tab === 'config') {
    body.innerHTML = mcTabHtml();
    if (!MC.current) mcLoadCurrent();
  } else if (MD.tab === 'shafts') {
    body.innerHTML = mdShaftsTabHtml();
    mdShaftsHist(true);
  } else if (MD.tab === 'juice') {
    body.innerHTML = jcTabHtml(mode, cam);
    jcRefresh(true);
  } else if (MD.tab === 'level') {
    body.innerHTML = mdLevelTabHtml(mode, cam);
    lvPaintModel();
    lvRefresh(true);
  } else {
    body.innerHTML = mdZonesTabHtml(mode, cam);
    mdDrawTrends();
  }
  restoreUi();
  if (ro) mdLockBody(body);
  paintMotionDockLive();
}

// «Оператор»: поля и кнопки правки зон остаются на виду (значения видно), но не нажимаются; просмотр (окно статистики, раскрытие строк, графики) работает
const MD_RO_VIEW = '[data-md="vis"],[data-md="shloss"],[data-f="view"],[data-f="ggcolors"],[data-f="bl:nextzone"],[data-f="bl:expandzone"]';
function mdLockBody(body) {
  body.querySelectorAll('[data-md],#mdGe input,#mdGe select,#mdGe textarea,#mdGe button').forEach((c) => {
    if (c.matches(MD_RO_VIEW) || !/^(INPUT|SELECT|TEXTAREA|BUTTON)$/.test(c.tagName)) return;
    c.disabled = true;
  });
}

// Перерисовка вкладки (выбор регистра, цвета и т.п.) пересоздаёт DOM: раскрытые <details> закрывались, а страница из-за
// схлопнувшейся высоты прыгала вверх. Запоминаем раскрытые блоки и прокрутку и возвращаем после — только в той же вкладке.
function mdSnapUi(body) {
  if (MD.snapTab !== MD.tab) { MD.snapTab = MD.tab; return () => { }; }
  const detKey = (d) => ((d.parentElement && d.parentElement.closest('[id]')) || {}).id + '|' + ((d.querySelector('summary') || {}).textContent || '').trim().slice(0, 40);
  const open = {};
  body.querySelectorAll('details').forEach((d) => { open[detKey(d)] = d.open; });
  const x = window.scrollX, y = window.scrollY, h = body.offsetHeight;
  body.style.minHeight = h + 'px';
  return () => {
    body.querySelectorAll('details').forEach((d) => { const k = detKey(d); if (k in open) d.open = open[k]; });
    body.style.minHeight = '';
    window.scrollTo(x, y);
  };
}

// выход пересоздают при выборе вида — номер контроллера, назначенный на вкладке ПЛК, остаётся
const mdKeepPlc = (old, next) => (next && old && old.plc != null ? { ...next, plc: old.plc } : next);
const mdSel = (opts, cur) => opts.map(([v, t]) => `<option value="${v}"${String(v) === String(cur) ? ' selected' : ''}>${t}</option>`).join('');
const mdNum = (attrs, v, extra) => `<input type="number" ${attrs} value="${escapeHtml(v)}" ${extra || ''} />`;
// поле «подпись слева — значение справа» для сеток настроек
const MD_TREND_HELP = 'Колесо мыши над графиком — масштаб по времени, правый край всегда «сейчас».\n' +
  'Линия — метрика зоны. Пунктир: красный — порог «on», оранжевый — «off».\n' +
  'Нижняя полоска: зелёная — крутится, красная — стоит, серая — нет данных или битый поток. Серый фон — кадры, которые не учитывались.';

// значок «?» с подсказкой при наведении — вместо абзацев пояснений под блоками
const mdHelp = (text) => `<span class="md-help" title="${escapeHtml(text)}">?</span>`;
const mdField = (label, ctl, title, cls) => `<label${title ? ` title="${escapeHtml(title)}"` : ''}${cls ? ` class="${cls}"` : ''}><span>${label}</span>${ctl}</label>`;

// ---------- вкладка «Зоны · тренды» ----------
function mdOutCell(o, attrs, withState, pre = 'o', kinds = [['', 'нет'], ['holding', 'регистр'], ['coil', 'coil']]) {
  // адрес нужен только когда вывод включён — иначе поле лишь теснит соседей по строке; pre — приставка полей (o — основной вывод, r — скорость)
  return `<div class="md-out"><select ${attrs} data-f="${pre}kind">${mdSel(kinds, o ? o.kind : '')}</select>` +
    (o && o.kind ? `<input type="number" min="0" max="65535" ${attrs} data-f="${pre}addr" value="${o.address}" title="Адрес регистра / coil" placeholder="адрес" />` : '') +
    // что писать — только у зоны с признаком яркости: бит зоны или состояние окна 0 пусто / 1 стоит / 2 движется
    (withState && o && o.kind ? `<select ${attrs} data-f="oval" title="Что писать: бит зоны 0/1 или состояние окна: 0 — пусто, 1 — стоит, 2 — движется (пока пороги яркости не заданы, пишется бит)">${mdSel([['bit', 'движение'], ['state', 'состояние окна']], o.value || 'bit')}</select>` : '') + '</div>';
}

const MD_FILL_METRICS = [['empty', 'сравнить с пустым'], ['rel', 'яркость относительно фона'], ['lum', 'яркость'], ['tex', 'зернистость'], ['rough', 'неоднородность']];     // «выключено» — снятая галочка блока
const MD_FILL_STATE = ['пусто', 'стоит', 'движется'];       // зона с движением и яркостью
const MD_FILL_PRESENCE = ['нет', 'есть'];                   // зона только по яркости
const MD_FILL_HELP = 'Наличие — есть ли в окне материал. По движению пустое окно и окно со стоящим материалом неотличимы; этот признак различает их.\n' +
  'Сравнить с пустым — насколько окно отличается от снимка «сейчас пусто». Неоднородность — перепады яркости между соседними точками. Яркость — средний свет в окне (0–255; на неё влияют свет и экспозиция камеры — поставьте экспозицию вручную). Яркость относительно фона — яркость окна, делённая на яркость области вокруг окна (общий свет и солнце почти не влияют). Зернистость — резкость мелких деталей.\n' +
  'Пока пороги равны 0, значения только измеряются, решения нет (в ПЛК 0). Когда заданы: выше верхнего — есть (с галочкой «инверсия» наоборот: ниже нижнего — есть). Проще всего «обучить»: записать оба состояния.\n' +
  'С выключенным движением зона пишет в ПЛК бит 0 / 1 по яркости. Движение и яркость вместе: 0 пусто, 1 стоит, 2 движется.\n' +
  'График справа — 2 часа назад (колесо мыши — масштаб, наведите курсор — значение и время). Копится в сервисе движения в памяти, после его перезапуска начинается заново.';
const MD_FILL_NAME = { rel: 'яркость относительно фона', lum: 'яркость', tex: 'зернистость', rough: 'неоднородность', empty: 'разница с пустым' };
const mdFillFmt = (m, v) => (v == null || Number.isNaN(Number(v)) ? '–' : Number(v).toFixed(m === 'lum' ? 0 : 2));

// ср / мин / макс признаков яркости за период (st — zones[id].fill из /api/motion/stats), главный признак жирным
function mdFillStatHtml(z, cur, st) {
  const row = (m) => {
    const s = st && st[m];
    const c = cur && cur.tex !== undefined ? mdFillFmt(m, cur[m]) : '–';
    const txt = `${MD_FILL_NAME[m]}: сейчас <b class="md-zstat__cur">${c}</b>` + (s ? ` · ср ${mdFillFmt(m, s.avg)} · мин ${mdFillFmt(m, s.min)} · макс ${mdFillFmt(m, s.max)}` : ' · ср – · мин – · макс –');
    return `<div class="md-zstat__row${z.fill_metric === m ? ' is-main' : ''}">${txt}</div>`;
  };
  return (['rel', 'rough', 'empty'].includes(z.fill_metric) ? row(z.fill_metric) : '') + row('lum') + row('tex');       // «к металлу» считается только когда выбран (кольцо вокруг окна), у остальных он ноль
}
function mdFillText(z) {
  if (!z || z.tex === undefined) return '–';
  const base = MD_FILL_NAME[z.fill_metric] + ' ' + mdFillFmt(z.fill_metric, z[z.fill_metric]);
  return z.state == null ? base + ' · пороги не заданы' : base + ' · ' + (z.motion === false ? MD_FILL_PRESENCE : MD_FILL_STATE)[z.state];
}

// цвет окна: образцы, допуск, пороги бита и выход в ПЛК (сами образцы берутся пипеткой в окне разметки)
function mdColorHtml(cam, z, a) {
  const c = z.color;
  if (!c) return '';
  const row = (label, body, title) => `<div class="md-zone__row"><span class="md-lbl"${title ? ` title="${title}"` : ''}>${label}</span>${body}</div>`;
  const sw = (c.samples || []).map((s) => `<i class="mk-swatch" style="display:inline-block;background:lab(${s[0]}% ${s[1]} ${s[2]})"></i>`).join('') || '<span class="net-hint">образцов нет — «Разметить» → зона → пипетка</span>';
  return `<div class="md-zr__sw"><span class="md-zr__t">Цвет</span></div>` +
    row('образцы', sw) +
    row('допуск', mdNum(a + ' data-f="ctol"', c.tol, 'min="1" max="100" step="1"'), 'Насколько цвет точки может отличаться от образца') +
    row('цвет тот, %', `<span class="md-ar">▲</span>${mdNum(a + ' data-f="con"', c.on, 'min="0" max="100" step="1"')}<span class="md-ar">▼</span>${mdNum(a + ' data-f="coff"', c.off, 'min="0" max="100" step="1"')}`, 'Бит «цвет тот»: включается, когда такой цвет занимает не меньше верхнего порога окна') +
    mdColorLearnHtml(cam, z, a) +
    row('цвет в ПЛК', mdOutCell(z.color_out, a, false, 'c'), 'Регистр — доля цвета 0–100 %, coil — бит «цвет тот»') +
    `<div class="md-zstat" id="md-cst-${escapeHtml(cam.id + '-' + z.id)}" title="Доля цвета: сейчас, среднее, минимум и максимум за выбранный период (только кадры в норме)"></div>`;
}
// когда снят пустой вид: «05.12 14:30»
const mdWhen = (ts) => { const d = new Date(ts * 1000), p2 = (v) => String(v).padStart(2, '0'); return p2(d.getDate()) + '.' + p2(d.getMonth() + 1) + ' ' + p2(d.getHours()) + ':' + p2(d.getMinutes()); };
const mdEmptyWarnText = (w) => (w ? '⚠ Пустой вид устарел? ' + w + '. Переснимите, когда окно пустое.' : '');
// снимок пустого окна: миниатюра, дата, режим камеры и предупреждение
function mdEmptyShotHtml(e, warn, id, label = 'Пустой вид') {
  if (!e) return '';
  return `<div class="md-empty">${e.thumb ? `<img src="data:image/jpeg;base64,${escapeHtml(e.thumb)}" alt="${escapeHtml(label)}" title="${escapeHtml(label)}" />` : ''}` +
    `<span>${e.ts ? 'снят ' + mdWhen(e.ts) : 'снят раньше, даты нет'}${e.ir == null ? '' : e.ir ? ' · камера в ч/б' : ' · камера в цвете'}</span></div>` +
    `<div class="md-warn"${id ? ` id="${id}"` : ''}${warn ? '' : ' hidden'}>${escapeHtml(mdEmptyWarnText(warn))}</div>`;
}
function mdPaintEmptyWarn(k, zl, alive) {
  const w = alive && zl.empty_warn ? zl.empty_warn : '';
  const line = mdEl('md-ew-' + k), tag = mdEl('md-zw-' + k);
  if (line) { line.textContent = mdEmptyWarnText(w); line.hidden = !w; }
  if (tag) { tag.hidden = !w; tag.title = mdEmptyWarnText(w); }
}

// доля цвета: сейчас и за период (s — zones[id].color из /api/motion/stats)
function mdColorStatHtml(cur, s) {
  const pc = (v) => (v == null ? '–' : Math.round(v) + ' %');
  return `<div class="md-zstat__row is-main">цвет: сейчас <b class="md-zstat__cur">${pc(cur && cur.color_pct)}</b> · ср ${pc(s && s.avg)} · мин ${pc(s && s.min)} · макс ${pc(s && s.max)}</div>`;
}

const mdColorGlHtml = (k) => `<div class="md-gl"><span>цвет</span><i id="md-gc-${k}"></i><em id="md-gcv-${k}">–</em></div>`;
function mdPaintColor(k, zc, zl, alive) {
  const g = mdEl('md-gc-' + k), v = mdEl('md-gcv-' + k);
  if (!zc.color || !g) return;
  const pct = alive && zl.color_pct != null ? Number(zl.color_pct) : null;
  g.innerHTML = mdGauge(pct || 0, zc.color.off, zc.color.on, 0, 100, zl.color_bit ? 'var(--success)' : 'var(--muted)');
  if (v) v.textContent = pct == null ? '–' : Math.round(pct) + ' %';
}
function mdSugarSamples(cam, z) {
  const a = `data-md="z" data-cam="${escapeHtml(cam.id)}" data-i="${cam.zones.indexOf(z)}"`;
  if (!MV.canSugarGallery) return '<small>Для галереи обновите Motion.</small>';
  const gallery = sgList(z);
  const sample = (kind, label) => {
    const rows = gallery[kind], active = sgActive(rows), ref = active.at(-1)?.sample;
    const disabled = rows.length >= 10 ? 'disabled' : '';
    return `<div>
      <button type="button" class="btn-secondary md-x" data-kip ${a} data-f="take${kind}" ${disabled}>${label}</button>
      ${ref ? mdEmptyShotHtml(ref, '', null, label) : '<small>Нет активных фото</small>'}
      <small>${rows.length}/10 · в расчёте ${active.length}</small>
      <button type="button" class="btn-secondary md-x sg-load" data-kip ${a} data-f="load${kind}" ${disabled}>Загрузить фото</button></div>`;
  };
  return `<div class="md-sugar-samples">${sample('empty', 'Сейчас пусто')}
    ${sample('white', 'Сейчас белый сахар')}
    <button type="button" class="btn-secondary md-x sg-open" data-kip ${a} data-f="gallery">Галерея эталонов</button></div>`;
}

async function mdSugarSample(cam, z, white) {
  if (mvReadOnly() || !z.sugar) return;
  const prompt = white ? 'Лоток заполнен белым сахаром без комков?' : 'Лоток сейчас пустой?';
  if (!confirm(z.name + ' · ' + prompt + ' Запомнить текущий кадр?')) return;
  const initial = sgKey(z);
  const r = await mvJson('/api/motion/window_sample', { camera: cam.id, what: white ? 'sugar_white' : 'sugar_empty',
    points: z.points, frame_size: cam.frame_size });
  const ref = white ? r?.white : r?.empty;
  if (!ref) { alert('Образец не снят. ' + (r?.detail || r?.error || 'Нет ответа')); return; }
  const now = mvCam(cam.id)?.zones.find(q => q.id === z.id);
  if (!now?.sugar || sgKey(now) !== initial || mvReadOnly()) { alert('Зона изменилась. Повторите съёмку.'); return; }
  const gallery = structuredClone(sgList(now));
  try {
    if (sgAccept(white ? gallery.white : gallery.empty, ref)) mdEdit(() => sgApply(now, gallery), true);
  } catch (e) { alert(e.message); }
}

async function mdTakeEmpty(cam, z) {
  if (!confirm('Сейчас в окне «' + z.name + '» ПУСТО? Программа запомнит этот вид.')) return;
  const r = await mvJson('/api/motion/window_sample', { camera: cam.id, what: 'empty', points: z.points, frame_size: cam.frame_size });
  if (!r || !r.empty) { alert('Пустой вид не снят: ' + ((r && (r.detail || r.error)) || 'нет ответа')); return; }
  const now = (mvCam(cam.id) || { zones: [] }).zones.find((q) => q.id === z.id);
  if (now) mdEdit(() => { now.empty = r.empty; if (!(now.fill_on > 0)) { now.fill_on = r.fill_on; now.fill_off = r.fill_off; } }, true);
}

// зона слева, её тренд справа
function mdZoneArrow(open) {
  return `<button type="button" class="md-zr__chev" aria-label="Настройки зоны" aria-expanded="${!!open}">
    <svg width="28" height="18" viewBox="0 0 28 18" aria-hidden="true"><path d="M3 4.5 14 14 25 4.5" fill="none" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
  </button>`;
}

function mdZoneCardHtml(cam, z, i) {
  const a = `data-md="z" data-cam="${escapeHtml(cam.id)}" data-i="${i}"`;
  const k = escapeHtml(cam.id + '-' + z.id);
  if (ggIs(z)) return ggCardHtml(cam, z, i);
  if (z.type === 'belt') return blCardHtml(cam, z, i);
  if (z.type === 'cycle') {
    return `<div class="md-zone">
    <div class="md-zone__ctl">
      <div class="md-zone__row"><input type="text" ${a} data-f="name" value="${escapeHtml(z.name)}" title="${escapeHtml(z.id)}" />
        <span class="cv-bit" id="md-zb-${k}" title="Палка найдена">–</span><span class="md-num" id="md-zv-${k}" title="Угол красного конца от вертикали по часовой, °">–</span><span class="md-sp"></span>
        <button type="button" class="btn-secondary md-x" ${a} data-f="del" title="Удалить палку">✕</button></div>
      <div class="md-zstat" id="md-st-${k}" title="Угол красного конца палки от вертикали по часовой (0–360°) и уверенность поиска"></div>
      <div class="md-zone__row"><span class="md-lbl" title="Ось вала на кадре (пиксели кадра разметки): точка, вокруг которой вращается палка">ось x, y</span>${mdNum(a + ' data-f="cx"', Math.round(z.center[0]), 'min="0" step="1"')}${mdNum(a + ' data-f="cy"', Math.round(z.center[1]), 'min="0" step="1"')}
        <span class="md-lbl" title="Окружность вокруг оси, внутри которой ищется палка: должна доставать до её концов">радиус, px</span>${mdNum(a + ' data-f="radius"', z.radius, 'min="20" step="5"')}</div>
      <div class="md-zone__row"><span class="md-lbl">угол в ПЛК</span>${mdOutCell(z.out, a)}<span class="net-hint">регистр — угол в 0,1°</span></div>
      <div class="md-zone__row"><span class="md-lbl">скорость в ПЛК</span>${mdOutCell(z.rpm_out, a, false, 'r', [['', 'нет'], ['holding', 'регистр']])}<span class="net-hint" title="Знаковый int16: ↻ плюс, ↺ минус (−0,79 об/мин → 65457). Стоит — 0">регистр — об/мин ×100, со знаком</span></div>
    </div>
    <div class="md-zone__chart"><canvas id="md-ch-${k}" height="84"></canvas></div>
  </div>`;
  }
  const open = MD.open[k] ?? MD.openAll;
  const mot = z.motion !== false;                                   // движение считается (у старых зон поля нет — значит да)
  const fm = z.fill_metric && z.fill_metric !== 'off';
  const only = !mot && !fm && !!z.color;                            // окно «только цвет»
  const snd = !!mdSndGroup(cam);                                    // звук — свойство камеры, колонка одна и та же во всех её окнах
  const sw = (f, label, on, locked, title) => `<label class="md-lbl" title="${locked ? 'Должен остаться хотя бы один блок: сначала включите другой' : title}"><input type="checkbox" ${a} data-f="${f}"${on ? ' checked' : ''}${locked ? ' disabled' : ''} />${label}</label>`;
  const arrows = (hi, lo, extra) => `<span class="md-ar" title="включить, когда значение ${z.invert ? 'НИЖЕ off' : 'ВЫШЕ on'}">▲</span>${hi}<span class="md-ar" title="выключить, когда значение ${z.invert ? 'выше on' : 'ниже off'}">▼</span>${lo}${extra || ''}`;
  // пороги яркости: сначала тот, при котором материал ЕСТЬ. Обычно — выше on; с инверсией — ниже off (стрелки и подписи меняются местами)
  const fillArrows = (hi, lo) => (z.fill_invert
    ? `<span class="md-ar" title="есть, когда значение НИЖЕ нижнего порога">▼</span>${lo}<span class="md-ar" title="нет, когда значение выше верхнего порога">▲</span>${hi}`
    : `<span class="md-ar" title="есть, когда значение ВЫШЕ верхнего порога">▲</span>${hi}<span class="md-ar" title="нет, когда значение ниже нижнего порога">▼</span>${lo}`);
  const motBody = mot ? `
        <div class="md-zone__row"><span class="md-lbl">метрика</span><select ${a} data-f="type">${mdSel([['motion', 'motion'], ['presence', 'presence']], z.type)}</select>
          <select ${a} data-f="metric">${mdSel([['diff', 'diff'], ['flow', 'flow']], z.metric)}</select></div>
        <div class="md-zone__row"><span class="md-lbl">порог</span>${arrows(mdNum(a + ' data-f="on"', z.on, 'step="0.05" min="0"'), mdNum(a + ' data-f="off"', z.off, 'step="0.05" min="0"'))}</div>
        <div class="md-zone__row"><span class="md-lbl" title="Защита от одиночных всплесков: бит зоны меняется, только когда порог выполнен столько кадров анализа ПОДРЯД. Один проскочивший кадр счёт сбрасывает.">кадров подряд</span>${arrows(mdNum(a + ' data-f="fon"', z.frames_to_on == null ? 3 : z.frames_to_on, 'min="1" max="1000"'), mdNum(a + ' data-f="foff"', z.frames_to_off == null ? 4 : z.frames_to_off, 'min="1" max="1000"'))}</div>
        ${mdLearnHtml(cam, z, a)}
        <div class="md-zstat" id="md-st-${k}" title="Значения диффа и потока по зоне: сейчас, среднее, минимум и максимум за выбранный период (только кадры в норме). Жирным — метрика, по которой решает зона."></div>` : '';
  const fillBody = z.sugar ? `
        <div class="md-zone__row"><span class="md-lbl">Порог, %</span>${fillArrows(
          mdNum(a + ' data-f="fllon"', z.fill_on, 'min="1" max="100" title="Есть при заполнении от этого процента"'),
          mdNum(a + ' data-f="flloff"', z.fill_off, 'min="0" max="99" title="Нет при заполнении до этого процента"'))}</div>
        <div class="md-zone__row"><b id="md-zf-${k}">${z.empty ? 'Ожидаю кадр' : 'Нет эталона пустого лотка'}</b></div>
        <div class="md-zstat" id="md-fst-${k}"></div>
        ${mdSugarSamples(cam, z)}` : fm ? `
        <div class="md-zone__row"><span class="md-lbl">признак</span><select ${a} data-f="fmetric" ${z.sugar ? 'disabled' : ''}>${mdSel(MD_FILL_METRICS, z.fill_metric)}</select></div>
        <div class="md-zone__row"><span class="md-lbl">порог</span>${fillArrows(mdNum(a + ' data-f="fllon"', z.fill_on || 0, 'step="0.01" min="0" title="Верхний порог яркости. 0 — пороги не заданы, только измерение"'), mdNum(a + ' data-f="flloff"', z.fill_off || 0, 'step="0.01" min="0" title="Нижний порог яркости"'))}
          <label class="md-lbl" title="Перевернуть решение: есть, когда значение НИЖЕ нижнего порога (нет — когда выше верхнего). Включайте, если материал в этом окне темнее, чем пустое место. «Обучить» ставит галочку само."><input type="checkbox" ${a} data-f="finvert"${z.fill_invert ? ' checked' : ''} /> инверсия</label></div>
        ${mdBrightHtml(cam, z, a)}
        ${z.fill_metric === 'empty' ? `<div class="md-zone__row"><button type="button" class="btn-secondary md-x" ${a} data-f="takeempty" title="Запомнить, как окно выглядит пустым">сейчас пусто</button><span class="net-hint">${z.empty ? 'пустой вид снят' : 'пустой вид не снят — решения нет'}</span></div>${mdEmptyShotHtml(z.empty, '', 'md-ew-' + k)}` : ''}
        <div class="md-zone__row"><span class="md-lbl md-fill" id="md-zf-${k}">–</span></div>
        <div class="md-zstat" id="md-fst-${k}" title="Признаки яркости: сейчас, среднее, минимум и максимум за выбранный период (только кадры в норме). Жирным — признак, по которому решает окно."></div>` : '';
  const count = Number(mot) + Number(!!fm) + Number(!!z.color);
  const chart = (kind, prefix, title) => mdBigChartHtml(kind, prefix + k, title, '', '', count === 1 && !snd);
  const mini = (id, label, value, gauge) => `<div class="md-zone__chart md-mini">
    <span>${label}<b id="${value}-${k}">–</b><i id="${gauge}-${k}"></i></span>
    <canvas id="${id}-${k}" data-mini="1" height="40"></canvas></div>`;
  return `<div class="md-zr md-window${open ? ' is-open' : ''}" id="md-zr-${k}" data-st="n">
    <div class="md-zr__head" data-zt="${k}">
      <span class="md-zr__bar"></span>
      <div class="md-summary">
        <div class="md-zr__nm"><b>${escapeHtml(z.name)}</b><span class="md-zr__pill" id="md-zp-${k}">–</span>${z.fill_metric === 'empty' ? `<span class="md-zr__warn" id="md-zw-${k}" hidden>пустой вид?</span>` : ''}</div>
        ${z.color && !only ? mdColorGlHtml(k) : ''}
        ${mot ? mini('md-ch', 'Движение', 'md-zv', 'md-gm') : ''}
        ${fm ? mini('md-fmini', z.sugar ? 'Заполнение' : 'Наличие', 'md-gfv', 'md-gf') : ''}
        ${only ? mini('md-ch', 'Цвет', 'md-gcv', 'md-gc') : ''}
      </div>
      <div class="md-window-tools">
        <label class="md-zone__row"><span class="md-lbl">Зона</span><input type="text" ${a} data-f="name" value="${escapeHtml(z.name)}" title="${escapeHtml(z.id)}" /></label>
        <div class="md-zr__sw">
          ${sw('motion', 'Движение', mot, mot && !fm && !z.color, 'Считать движение в зоне')}
          ${sw('fillon', 'Наличие', fm, !!z.sugar || (fm && !mot && !z.color), 'Есть ли в окне материал')}
          ${mdSndSwitch(cam, `data-md="snd" data-cam="${escapeHtml(cam.id)}"`)}
        </div>
        <div class="md-zr__del"><button type="button" class="btn-secondary md-x" ${a} data-f="del" title="Удалить зону">удалить окно</button></div>
        ${(z.out ? `<div class="md-zone__row"><span class="md-lbl" title="Прямой вывод из карточки зоны больше не настраивается: пишите в ПЛК через сценарий. Старый вывод продолжает работать, пока его не убрать.">ПЛК (старый вывод): ${z.out.kind === 'coil' ? 'coil' : 'рег.'} ${z.out.address}</span><button type="button" class="btn-secondary md-x" ${a} data-f="oclear" title="Убрать старый вывод из зоны">убрать</button></div>` : '')}
      </div>
      ${mdZoneArrow(open)}
    </div>
    <div class="md-zr__det md-layout${snd ? ' with-sound' : ''}" data-count="${count}">
      ${mot ? `<div class="md-zr__col">
        <div class="md-zr__sw"><span class="md-zr__t">Движение</span><label class="md-lbl" title="Считать оптический поток (flow) для этой зоны. Самое тяжёлое в анализе: если зона решает по diff и flow не нужен, выключите — процессор разгрузится, а flow этой зоны в графиках и записях будет 0"><input type="checkbox" ${a} data-f="trackflow"${z.metric === 'flow' ? ' checked disabled' : (z.track_flow === false ? '' : ' checked')} /> flow</label></div>${motBody}
      </div>` : ''}
      ${fm ? `<div class="md-zr__col">
        <div class="md-zr__sw"><span class="md-zr__t">Наличие</span>${mdHelp(MD_FILL_HELP)}</div>${fillBody}
      </div>` : ''}
      ${z.color ? `<div class="md-zr__col">${mdColorHtml(cam, z, a)}</div>` : ''}
      ${snd ? mdSndColHtml(cam) : ''}
      <div class="md-zr__charts">
        ${mot ? chart('motion', 'md-mch-', 'движение') : ''}
        ${fm ? chart('fill', 'md-fch-', z.sugar ? 'заполнение, %' : 'наличие') : ''}
        ${only ? chart('motion', 'md-mch-', 'цвет, %') : z.color ? chart('fill', 'md-cch-', 'цвет, %') : ''}
        ${snd ? mdSndChartHtml(cam, 'md-sch-' + k) : ''}
      </div>
    </div>
  </div>`;
}

// «Видимость стрелок»: доля времени, когда стрелка найдена, окнами за период; смотреть, помогли ли подсветка, свет или сдвиг камеры
function mdVisHtml(cam) {
  if (!cam.zones.some((z) => z.type === 'cycle' && z.enabled !== false)) return '';
  const k = escapeHtml(cam.id);
  return `<div class="md-zone md-vis">
    <div class="md-zone__ctl">
      <div class="md-zone__row"><b>Видимость стрелок и отражателей</b><span class="md-sp"></span><span class="md-lbl">за</span><select data-md="vis" title="За какой период показать график и среднее">${mdSel(MD_VIS_WINS, MD.visWin)}</select></div>
      <div class="md-zstat" id="md-vl-${k}">загружаю…</div>
      <div class="net-hint" title="Секунда считается «найдена», если стрелку увидели хотя бы в одном кадре секунды; когда стрелки нет или она достроена по скорости — «не найдена». Отражатель конца «виден», если хотя бы в одном кадре секунды сила кончика не меньше 0,3 и угол не достроен по скорости. Красный конец — тот, что по цвету определён как красный. Время без картинки (обрыв связи) в расчёт не идёт. Сплошная линия — стрелка, пунктир — отражатель красного конца, точки — отражатель синего.">доля времени, когда стрелка найдена · сплошная — стрелка, пунктир — красный отражатель, точки — синий</div>
    </div>
    <div class="md-zone__chart"><canvas id="md-vis-${k}" height="110"></canvas></div>
  </div>`;
}

function mdVisTime(ts, win) {
  const d = new Date(ts * 1000), p2 = (n) => String(n).padStart(2, '0');
  return (win > 86400 ? p2(d.getDate()) + '.' + p2(d.getMonth() + 1) + ' ' : '') + p2(d.getHours()) + ':' + p2(d.getMinutes());
}

function mdDrawVis(cam) {
  const cv = mdEl('md-vis-' + cam.id);
  if (!cv) return;
  const d = MD.vis[cam.id];
  const lg = mdEl('md-vl-' + cam.id);
  const ids = d && d.zones ? Object.keys(d.zones) : [];
  if (lg) {
    lg.innerHTML = !d ? 'загружаю…' : d.error ? escapeHtml(d.error)
      : ids.map((id, n) => {
        const nm = escapeHtml((d.names && d.names[id]) || id), col = MD_VIS_COLORS[n % MD_VIS_COLORS.length], pc = (v) => (v == null ? '—' : v.toFixed(1) + ' %');
        const ta = d.tips_avg && d.tips_avg[id];
        return `<div style="color:${col}">● ${nm} — стрелка <b>${pc(d.avg[id])}</b></div>` +
          (ta ? `<div style="color:${col}">┄ ${nm} — отражатель красного конца <b>${pc(ta.r)}</b> · синего <b>${pc(ta.b)}</b></div>` : '');
      }).join('') + (!d.tips && mdCamHasTips(cam) ? '<div class="net-hint">отражатели: обновите сервис движения</div>' : '');
  }
  const w = cv.clientWidth, hh = cv.height || 110;
  if (!w) return;
  if (cv.width !== w) cv.width = w;
  const g = cv.getContext('2d');
  g.clearRect(0, 0, w, hh);
  g.font = '10px sans-serif'; g.fillStyle = '#94a3b8';
  const vals = ids.flatMap((id) => d.zones[id]).filter((v) => v != null);   // пусто у стрелок — рисуем только если есть хоть какие-то данные
  if (!d || !d.t || !vals.length) { g.fillText(d && d.error ? '' : d ? 'нет данных за период' : 'загружаю…', 8, hh / 2); return; }
  const padL = 30, padB = 14, plotW = w - padL - 4, plotH = hh - padB - 6;
  const lo = 0, hi = 100, stepV = 20;                       // шкала всегда 0–100 %
  const X = (i) => padL + (d.t.length > 1 ? (i / (d.t.length - 1)) * plotW : 0);
  const Y = (v) => 3 + plotH - ((v - lo) / (hi - lo)) * plotH;
  g.lineWidth = 1; g.strokeStyle = 'rgba(148,163,184,.22)';
  for (let v = hi; v >= lo; v -= stepV) {
    g.beginPath(); g.moveTo(padL, Y(v)); g.lineTo(w - 4, Y(v)); g.stroke();
    g.fillText(v + '%', 2, Math.max(9, Y(v) + 3));
  }
  for (let j = 0; j <= 4; j += 1) {
    const i = Math.round((j * (d.t.length - 1)) / 4);
    g.textAlign = j === 0 ? 'left' : j === 4 ? 'right' : 'center';
    g.fillText(mdVisTime(d.t[i], d.window_s), j === 0 ? padL : j === 4 ? w - 4 : X(i), hh - 2);
  }
  g.textAlign = 'left';
  ids.forEach((id, n) => {
    g.strokeStyle = MD_VIS_COLORS[n % MD_VIS_COLORS.length]; g.lineWidth = 1.8; g.beginPath();
    let pen = false;
    d.zones[id].forEach((v, i) => {
      if (v == null) { pen = false; return; }
      if (pen) g.lineTo(X(i), Y(v)); else g.moveTo(X(i), Y(v));
      pen = true;
    });
    g.stroke();
    const tp = d.tips && d.tips[id];
    if (!tp) return;
    [['r', [6, 3], 1.6], ['b', [1.5, 3], 1.3]].forEach(([k, dash, lw]) => {      // отражатель красного конца — пунктир, синего — точки
      g.strokeStyle = MD_VIS_COLORS[n % MD_VIS_COLORS.length]; g.lineWidth = lw; g.setLineDash(dash); g.beginPath();
      let on = false;
      tp[k].forEach((v, i) => {
        if (v == null) { on = false; return; }
        if (on) g.lineTo(X(i), Y(v)); else g.moveTo(X(i), Y(v));
        on = true;
      });
      g.stroke();
    });
    g.setLineDash([]);
  });
}

// у камеры есть зона-цикл с отражателями (для подсказки «обновите сервис», если он не прислал tips)
const mdCamHasTips = (cam) => cam.zones.some((z) => z.type === 'cycle' && z.enabled !== false && (z.tip_hsv || []).length && Number(z.tip_w == null ? 1 : z.tip_w) > 0);

// подтянуть с сервиса (не чаще раза в минуту, сразу при смене периода) и нарисовать
async function mdVisRefresh(cams, force) {
  const now = Date.now();
  await Promise.all(cams.map(async (c) => {
    if (!c.zones.some((z) => z.type === 'cycle' && z.enabled !== false)) return;
    const at = MD.visAt[c.id];
    if (!force && at && at.win === MD.visWin && now - at.t < 60000) return;
    MD.visAt[c.id] = { t: now, win: MD.visWin };
    const r = await mvApi('/api/motion/visibility?camera=' + encodeURIComponent(c.id) + '&window=' + MD.visWin);
    MD.vis[c.id] = r && !r.error ? r : { error: (r && r.error) || 'нет ответа сервиса' };
    mdDrawVis(c);
  }));
}

function mdOnVis(t) {
  MD.visWin = Number(t.value);
  try { localStorage.setItem(MD_VIS_KEY, String(MD.visWin)); } catch (err) { /* не критично */ }
  mdVisRefresh(mdShownCams().filter((c) => c.zones.length), true);
}

const mdLastDelta = {};   // группа → последнее надёжное Δ (палки видны): в удержании показываем его, а не достроенное

// карточка синхронности валов: слева Δ, автокоррекция (тумблер), допуск и эталон, вывод в ПЛК; справа два графика Δ — без коррекции и с ней
function mdMirrorCardHtml(cam, g) {
  const a = `data-md="mg" data-cam="${escapeHtml(cam.id)}" data-gid="${escapeHtml(g.id)}"`;
  const k = escapeHtml(cam.id + '-' + g.id);
  const names = g.zones.map((id) => { const z = cam.zones.find((q) => q.id === id); return escapeHtml(z ? z.name : id); }).join(' ↔ ');
  return `<div class="md-zone md-mirror">
    <div class="md-zone__ctl">
      <div class="md-zone__row"><b>${escapeHtml(g.name)}</b><span class="net-hint">${names}</span><span class="md-sp"></span>
        <span class="cv-bit" id="md-mxb-${k}" title="Авария: рассинхрон больше допуска">–</span><span class="md-num" id="md-mxv-${k}" title="Отклонение от нормы, °">–</span></div>
      <div class="md-zstat" id="md-mxs-${k}"></div>
      <div class="md-zstat md-mxd" id="md-mxd-${k}"></div>
      <div class="md-zone__row md-mx-set">
        <label class="switch-toggle md-sw md-sw--sm" title="Волна Δ за оборот — перекос камеры, он повторяется. Сервис сам выучивает её по скользящему окну и вычитает: Δ держится около нуля, а свет и положение камеры подстраиваются. Учится только форма волны: настоящий сдвиг валов в неё не уходит и виден в Δ сразу."><span class="switch"><input type="checkbox" ${a} data-f="learn"${g.learn === false ? '' : ' checked'} /><span class="switch-track"></span></span><span class="md-lbl md-lbl--on">автокоррекция</span></label>
        <span class="md-lbl" title="За какое время учится форма: скользящее окно. Больше — спокойнее, меньше — быстрее следует за светом и камерой">окно</span>${mdNum(a + ' data-f="learnmin"', g.learn_min || 30, 'min="5" max="240" step="5"')}<span class="md-lbl">мин</span>
        <span class="net-hint" id="md-mxl-${k}"></span></div>
      <div class="md-zone__row md-mx-set"><span class="md-lbl" title="Авария, когда отклонение по модулю не меньше допуска">допуск, °</span>${mdNum(a + ' data-f="tol"', g.tol, 'min="0.5" max="180" step="0.5"')}
        <span class="md-lbl" title="Какое значение суммы углов считать нормой (уровень Δ). Автокоррекция убирает волну, а уровень остаётся за вами">эталон, °</span>${mdNum(a + ' data-f="ref"', g.ref, 'min="-180" max="180" step="0.5"')}
        <span class="md-lbl" title="Регистр — Δ в 0,1° со знаком; coil — авария">вывод в ПЛК</span>${mdOutCell(g.out ? { kind: g.out.kind === 'coils' ? 'coil' : 'holding', address: g.out.address } : null, a)}</div>` +
    (g.table ? `<div class="md-zone__row"><span class="md-lbl">ручная таблица</span><span class="net-hint">перекос от ${Math.min(...g.table).toFixed(1)} до ${Math.max(...g.table).toFixed(1)}°</span><button type="button" class="btn-secondary md-x" ${a} data-f="tclear" title="Убрать ручную таблицу поправки: дальше работает только автокоррекция">сбросить</button></div>` : '') + `
    </div>
    <div class="md-zone__chart md-mx2">
      <div class="md-mxc"><span class="md-mxc__t">без коррекции</span><canvas id="md-mx0-${k}" height="64"></canvas></div>
      <div class="md-mxc"><span class="md-mxc__t">с коррекцией</span><canvas id="md-mx-${k}" height="64"></canvas></div>
    </div>
  </div>`;
}

// параметры камеры: поля в 2–3 колонки
function mdCameraParamsHtml(cam) {
  const so = cam.status_out;
  const a = `data-md="c" data-cam="${escapeHtml(cam.id)}"`;
  return `<details class="md-det" open><summary>Параметры камеры ${mdHelp('При смене настроек камеры сервис переподключается к потоку (несколько секунд без данных).')}</summary>
    <div class="md-fields">
      ${mdField('Название', `<input type="text" ${a} data-f="name" value="${escapeHtml(cam.name)}" />`)}
      ${mdField('Адрес потока', `<input type="text" ${a} data-f="url" value="${escapeHtml(cam.url)}" />`, '', 'md-wide')}
      ${mdField('Поток', `<select ${a} data-f="substream">${mdSel([['0', 'основной'], ['1', 'дополнительный (легче)']], cam.substream ? '1' : '0')}</select>`, 'Дополнительный поток камеры Dahua (subtype=1): картинка меньше, процессор нагружается заметно слабее. Пороги после смены снимите заново — значения diff и flow зависят от разрешения')}
      ${mdField('Декодирование', `<select ${a} data-f="hw_accel">${mdSel([['off', 'процессор'], ['auto', 'видеоядро (авто)'], ['d3d11', 'видеоядро (Direct3D 11)']], cam.hw_accel || 'auto')}</select>`, 'Видеоядро процессора (Intel UHD и т.п.) декодирует видео вместо процессора. Не открылось или не дало кадров — сервис сам вернётся на процессор')}
      ${mdField('Ряд валов', `<select ${a} data-f="row">${mdSel([['', 'не задан'], ['lower', 'нижний (Н)'], ['upper', 'верхний (В)']], cam.row || '')}</select>`, 'Какой ряд валов видит камера: нижний (Н) или верхний (В). Нужен для разностей между валами разных камер — вкладка «Валы»')}
      <div class="md-sub">Анализ движения</div>
      ${mdField('Кадров/с в анализ', mdNum(a + ' data-f="proc_fps"', cam.proc_fps, 'min="0.2" max="30" step="0.5"'))}
      ${mdField('Шаг сравнения, кадров', mdNum(a + ' data-f="frame_gap"', cam.frame_gap, 'min="1" max="10"'), 'Сравнивать кадр не с соседним, а через N кадров: медленное движение виднее')}
      <div class="md-sub">Защита от сбоев</div>
      ${mdField('Зависла через, с', mdNum(a + ' data-f="freeze_timeout_s"', cam.freeze_timeout_s, 'min="1"'), 'Картинка не меняется дольше — камера зависла: в ПЛК нули и статус 0')}
      ${mdField('Серая каша: доля кадра', mdNum(a + ' data-f="corrupt_ratio"', cam.corrupt_ratio == null ? 0.3 : cam.corrupt_ratio, 'min="0" max="1" step="0.05"'), 'Доля кадра, залитая ровным серым (так выглядит битый H.264). 0 — не проверять')}
      ${mdField('Пауза после каши, с', mdNum(a + ' data-f="corrupt_hold_s"', cam.corrupt_hold_s == null ? 2 : cam.corrupt_hold_s, 'min="0" max="60" step="0.5"'), 'Сколько секунд после каши результаты ещё не учитываются')}
      ${mdField('Статус «камера жива»', `<span class="md-out"><select ${a} data-f="skind">${mdSel([['', 'нет'], ['holding', 'регистр'], ['coil', 'coil']], so ? so.kind : '')}</select>` +
        (so && so.kind ? `<input type="number" ${a} data-f="saddr" min="0" max="65535" value="${so.address}" title="Адрес" placeholder="адрес" />` : '') + '</span>')}
    </div></details>`;
}

// общий вид: все RTSP-камеры с тумблером КЗ
function mdCamerasListHtml() {
  const rtsp = state.cameras.filter((c) => c.kind === 'rtsp');
  if (!rtsp.length) return '';
  return `<details class="md-det" open><summary>Камеры</summary><div class="md-camlist">${rtsp.map((c) =>
    `<label class="md-camrow"><span class="switch"><input type="checkbox" data-md="cs" data-serial="${escapeHtml(c.serial)}"${mvEnabled(c.serial) ? ' checked' : ''}${MV.online ? '' : ' disabled'} /><span class="switch-track"></span></span>` +
    `<span>${escapeHtml(c.label)}${mdIpTag(c.connection && c.connection.url)}</span><span class="motion-dock__pill" id="md-cp-${escapeHtml(c.serial)}"></span></label>`).join('')}</div></details>`;
}

// ---------- вкладка «Камеры»: всё, что есть в сервисе, и используется ли оно ----------
// Камера «используется», если её зона стоит в сценарии, пишет в ПЛК сама (вывод зоны или статуса, группа с выводом).
function mdCamUsage(cam) {
  const scen = ((MV.cfg && MV.cfg.scenarios) || []).filter((s) => mdScLive(s).some((x) => x.camera === cam.id))     // пустое место камеру не держит
    .map((s) => s.name + (s.out ? ' (' + mdScOutText(s) + ')' : ''));
  const plc = [];
  cam.zones.forEach((z) => { if (z.out) plc.push(z.name + ' → ' + (z.out.kind === 'coil' ? 'coil ' : 'рег. ') + z.out.address); });
  (cam.groups || []).forEach((g) => { if (g.out) plc.push('группа ' + g.name + ' → ' + (g.out.kind === 'coils' ? 'coil ' : 'рег. ') + g.out.address); });
  if (cam.status_out) plc.push('статус → ' + (cam.status_out.kind === 'coil' ? 'coil ' : 'рег. ') + cam.status_out.address);
  return { scen, plc, used: scen.length > 0 || plc.length > 0 };
}

function mdCamsTabHtml() {
  const cams = mdCfgCams();
  if (!cams.length) return '<p class="net-hint">В сервисе движения камер нет.</p>';
  const byIp = {};
  cams.forEach((c) => { const ip = mdIp(c.url); if (ip) (byIp[ip] = byIp[ip] || []).push(c); });
  const info = cams.map((c) => ({ c, u: mdCamUsage(c) }));
  const idle = info.filter((x) => !x.u.used).length;
  const rows = info.map(({ c, u }) => {
    const ip = mdIp(c.url);
    const twins = (byIp[ip] || []).filter((x) => x.id !== c.id);
    const flows = c.zones.filter((z) => z.type !== 'level' && z.type !== 'clarity' && z.type !== 'belt' && !ggIs(z) && z.motion !== false && (z.metric === 'flow' || z.track_flow !== false)).length;
    const inUi = state.cameras.some((q) => q.serial === c.id);
    const use = u.used
      ? [u.scen.length ? 'сценарии: ' + u.scen.map(escapeHtml).join(', ') : '', u.plc.length ? 'в ПЛК: ' + u.plc.map(escapeHtml).join(', ') : ''].filter(Boolean).join('<br>')
      : '<span class="md-cam__idle">не используется</span>';
    const btn = u.used
      ? `<button type="button" class="btn-secondary md-x" disabled title="Камера стоит в сценарии или пишет в ПЛК. Сначала уберите её оттуда.">Убрать</button>`
      : `<button type="button" class="btn-secondary md-x" data-md="cm" data-cam="${escapeHtml(c.id)}" data-f="rm" title="Убрать камеру и её зоны из сервиса движения">Убрать</button>`;
    return `<div class="md-cam${u.used ? '' : ' is-idle'}" data-peek-cam="${escapeHtml(c.id)}">
      <div class="md-cam__who"><b>${escapeHtml(c.name)}</b>${mdIpTag(c.url)}<span class="md-dim">${escapeHtml(c.id)}${inUi ? '' : ' · нет в списке камер страницы'}</span>
        <span class="motion-dock__pill" id="md-cr-${escapeHtml(c.id)}"></span></div>
      <div class="md-cam__load">${c.substream ? 'подпоток' : 'основной поток'} · ${c.proc_fps} к/с · зон: ${c.zones.length}${flows ? ' · flow считается: ' + flows : ''}${c.enabled ? '' : ' · выключена'}${twins.length ? '<br>та же камера, что: ' + twins.map((x) => escapeHtml(x.id)).join(', ') : ''}</div>
      <div class="md-cam__use">${use}</div>
      <div class="md-cam__act">${btn}</div>
      <div class="md-perf" id="md-perf-${escapeHtml(c.id)}">${mdPerfHtml(c)}</div></div>`;
  }).join('');
  return `<p class="net-hint">Камер в сервисе: ${cams.length}, используется: ${cams.length - idle}${idle ? `, <b>не используется: ${idle}</b> (считают впустую и грузят процессор)` : ''}. Наведите на строку — покажу кадр с зонами.</p><div class="md-cams">${rows}</div>`;
}

function mdOnCamRow(t) {
  const cam = mvCam(t.dataset.cam);
  if (!cam || t.dataset.f !== 'rm') return;
  if (mdCamUsage(cam).used) return;
  if (!confirm('Убрать камеру «' + cam.name + '» (' + cam.id + ') вместе с её зонами (' + cam.zones.length + ')? Она нигде не используется. Если для неё включена запись видео и звука, запись остановится.')) return;
  mdPeekHide();
  mdEdit(() => { MV.cfg.cameras = MV.cfg.cameras.filter((c) => c.id !== cam.id); }, true);
}

// есть что показать на вкладке «Зоны · тренды»: обычные зоны (стёкла уровня — не в счёт) или карточка уровня
// (круги прозрачности сока — отдельная вкладка «Сок»)
const mdHasZoneCards = (c) => c.zones.some((z) => z.type !== 'level' && z.type !== 'clarity') || !!lvGroup(c);

function mdZonesTabHtml(mode, cam) {
  const all = mode === 'all';
  if (!all && !(cam && cam.enabled)) {
    return '<p class="net-hint">Включите КЗ переключателем справа сверху — для этой камеры появятся зоны, тренды и вывод в ПЛК.</p>';
  }
  const shown = mdShownCams();
  let html = '';
  if (!shown.length) {
    html += '<p class="net-hint">КЗ ещё ни у одной камеры не включено. Включите его ниже или выберите ячейку с RTSP-камерой и нажмите тумблер справа сверху.</p>';
  } else {
    if (shown.every((c) => !mdHasZoneCards(c) && !mdSndGroup(c))) {
      html += '<p class="net-hint">Зон нет. Нажмите «Разметить зону» и обведите на кадре то, что должно двигаться (лента, шнек).</p>';
    }
    const cards = shown.filter((c) => mdHasZoneCards(c) || mdSndOwnCard(c, all));
    // графиков нет (только строка «включить звук») — шапка трендов не нужна
    if (cards.some((c) => mdHasZoneCards(c) || mdSndGroup(c))) html += `<div class="md-trendbar"><label class="md-lbl md-openall" title="Раскрыть настройки всех окон"><input type="checkbox" id="mdOpenAll"${MD.openAll ? ' checked' : ''} /> подробно</label><span>Тренды за последние <b id="mdWinLbl">${mdFmtWin(MD.win)}</b> ${mdHelp(MD_TREND_HELP)}</span>` +
      `<span class="md-statwin">Среднее / мин / макс за <select id="mdStatWin">${mdSel(MD_STAT_WINS, MD.statWin)}</select> ${mdHelp('Среднее, минимум и максимум diff и flow каждой зоны за выбранный период, только по кадрам в норме. Копятся в сервисе движения и лежат на диске (data\\trends): после обновления или перезапуска сервиса не обнуляются; хранятся 10 суток. Подробно — CSV-запись и архив. Значения сглажены, как на графиках.')}</span></div>`;
    html += '<div class="md-zones">';
    cards.forEach((c) => {
      if (all) html += `<div class="md-camhead"><b>${escapeHtml(c.name)}${mdIpTag(c.url)}</b><span class="motion-dock__pill" id="md-cp-${escapeHtml(c.id)}"></span></div>`;
      let gridCards = '';
      for (const [i, z] of c.zones.entries()) {
        if (z.type === 'level' || z.type === 'clarity') continue;
        const card = mdZoneCardHtml(c, z, i);
        if (z.type === 'belt' && z.glass_colors) { gridCards += card; continue; }
        if (gridCards) { html += '<div class="grid-gauge-list">' + gridCards + '</div>'; gridCards = ''; }
        html += card;
      }
      if (gridCards) html += '<div class="grid-gauge-list">' + gridCards + '</div>';
      if (mdSndOwnCard(c, all)) html += mdSndCardHtml(c);
      html += mdVisHtml(c);
      html += mdLevelCardHtml(c);
      html += (c.groups || []).filter((g) => g.type === 'mirror').map((g) => mdMirrorCardHtml(c, g)).join('');
    });
    html += '</div>';
  }
  html += all ? mdCamerasListHtml() : mdCameraParamsHtml(cam) + (typeof vrHtml === 'function' ? vrHtml(cam) : '');   // запись видео и звука (22-videorec.js)
  return html;
}

function mdConfirmDelete(message, apply) {
  if (MV.online && !mvReadOnly() && window.confirm(message)) apply();
}

async function mdClearCamera() {
  const { cam } = mdCamera();
  if (!cam || !MV.online || mvReadOnly() || MV.dirty) return;
  if (!window.confirm('Очистить все данные КЗ камеры «' + cam.name + '»?')) return;
  if (window.TRAINER) {
    mdEdit(() => {
      const { id, name, url, enabled } = cam;
      MV.cfg.cameras[MV.cfg.cameras.indexOf(cam)] = { id, name, url, enabled, zones: [], groups: [] };
      mdScDropSources((x) => x.camera === id);
      MD.resetPending = true;
    }, true);
    return;
  }
  if (!MV.canClearHistory) { alert('Для очистки истории обновите сервис движения.'); return; }
  const dock = mdEl('motionDock');
  dock.inert = true;
  MV.dirty = true;
  MD.saveLabel = 'Очищаю данные КЗ…';
  MD.saveCls = '';
  mdPaintSave();
  try {
    const request = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
    const result = await mvJson('/api/motion/config', { ...MV.cfg, clear_camera_history: cam.id, request_id: request }, 'PUT');
    if (result.cleared_camera === cam.id) {
      MV.cfg = result.config;
    } else {
      // На большой базе очистка может длиться дольше тайм-аута прокси. Повторно удаление не запускаем.
      for (;;) {
        const health = await mvApi('/api/motion/health');
        const status = health?.service?.clear_status?.[cam.id];
        if (status?.request !== request || status.state === 'error') throw new Error(status?.error || result.error || 'Сервис не подтвердил очистку');
        if (status.state === 'done') break;
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
      const cfg = await mvApi('/api/motion/config');
      if (!cfg.cameras) throw new Error(cfg.error || 'Не удалось прочитать конфигурацию');
      MV.cfg = cfg;
    }
    delete MV.states[cam.id];
    MD.editGrp = null;
    MD.saveLabel = 'Данные КЗ очищены';
    MD.saveCls = 'is-ok';
  } catch (e) {
    MD.saveLabel = 'Очистка не подтверждена: ' + e.message;
    MD.saveCls = 'is-bad';
  } finally {
    MV.dirty = false;
    dock.inert = false;
    MD.key = '';
    renderMotionDock();
    drawAllMotionTiles();
  }
}

// удалить зону вместе с тем, что без неё не живёт (вычисления только по ней, её место в сценариях); спрашивает подтверждение
function mdDeleteZone(cam, i) {
  const z = cam.zones[i];
  if (!z || !confirm('Удалить зону «' + z.name + '»?')) return;
  mdRemoveZone(cam, i);
}

function mdRemoveZone(cam, i) {
  const z = cam.zones[i];
  mdEdit(() => {
    cam.zones.splice(i, 1);
    const had = (cam.groups || []).map((g) => g.id);
    (cam.groups || []).forEach((g) => { g.zones = g.zones.filter((x) => x !== z.id); if (g.order) g.order = g.order.filter((x) => x !== z.id); });
    cam.groups = (cam.groups || []).filter((g) => g.type === 'kiln_sound' || (g.zones.length && (g.type !== 'mirror' || g.zones.length === 2)));   // у звука зон нет
    // вместе с зоной могло уйти вычисление, у которого она была одна, — его место в сценариях помечаем так же, как место зоны
    const dead = new Set(had.filter((id) => !cam.groups.some((g) => g.id === id)));
    mdScDropSources((x) => x.camera === cam.id && (x.zone === z.id || (!!x.group && dead.has(x.group))));
  }, true);
}

function mdOnZone(t, cam) {
  const i = Number(t.dataset.i), f = t.dataset.f, z = cam.zones[i];
  if (!z) return;
  if (mdOnLearn(t, cam, z) || mdOnBright(t, cam, z) || mdOnColorLearn(t, cam, z)) return;
  if (ggIs(z) && ggOnZone(t, cam, z)) return;
  if (z.type === 'belt' && blOnZone(t, cam, z)) return;
  if (z.sugar && ['gallery','loadwhite','loadempty'].includes(f)) {
    sgOpen(cam, z, f === 'gallery' ? null : f.slice(4)); return;
  }
  if (z.sugar && (f === 'takewhite' || f === 'takeempty')) { mdSugarSample(cam, z, f === 'takewhite'); return; }
  if (t.dataset.f === 'takeempty') { mdTakeEmpty(cam, z); return; }
  if (['ctol', 'con', 'coff', 'ckind', 'caddr'].includes(t.dataset.f) && z.color) {
    const cf = t.dataset.f, v = Math.max(0, Math.min(100, parseFloat(t.value) || 0));
    mdEdit(() => {
      if (cf === 'ctol') z.color.tol = Math.max(1, v);
      else if (cf === 'con') { z.color.on = v; z.color.off = Math.min(z.color.off, v); }
      else if (cf === 'coff') z.color.off = Math.min(v, z.color.on);
      else if (cf === 'ckind') z.color_out = mdKeepPlc(z.color_out, t.value ? { kind: t.value, address: (z.color_out && z.color_out.address) || 0 } : null);
      else if (z.color_out) z.color_out.address = parseInt(t.value, 10) || 0;
    }, cf !== 'caddr');
    return;
  }
  if (f === 'hsvreset') {
    mdEdit(() => { z.red_hsv = SH_RED_DEF.slice(); z.blue_hsv = SH_BLUE_DEF.slice(); z.red_more = []; z.blue_more = []; z.red_not = []; z.blue_not = []; }, true);
    return;
  }
  if (f === 'tipwhite') {                                         // светоотражатели: добавить «пересвет» (белое под прожектором) одной кнопкой
    mdEdit(() => { const arr = z.tip_hsv || []; if (arr.length < 6 && !arr.some((r) => r.join() === SH_TIP_WHITE.join())) z.tip_hsv = arr.concat([SH_TIP_WHITE.slice()]); }, true);
    return;
  }
  if (f === 'hsvndel') {                                       // убрать исключённый цвет («не ловить») конца палки или цвет светоотражателя (w = 'tip')
    mdEdit(() => { (z[t.dataset.w === 'tip' ? 'tip_hsv' : t.dataset.w + '_not'] || []).splice(Number(t.dataset.n), 1); }, true);
    return;
  }
  if (f === 'hsvn') {                                             // порог «ящика» [H1, H2, S1, S2, V1, V2]: исключённый цвет конца (red/blue_not) или светоотражатель (tip_hsv); оттенок «от» выше «до» — через ноль круга
    const w = t.dataset.w, n = Number(t.dataset.n), k = Number(t.dataset.k), key = w === 'tip' ? 'tip_hsv' : w + '_not';
    let fixed = false;
    mdEdit(() => {
      const arr = (z[key] || []).map((r) => r.slice());
      const r = arr[n];
      if (!r) return;
      r[k] = Math.max(0, Math.min(k < 2 ? 179 : 255, parseInt(t.value, 10) || 0));
      if (k >= 2) {                                               // «от» насыщенности/яркости не выше «до»: пары (2,3) и (4,5)
        const lo = k & ~1, hi = lo + 1;
        if (r[lo] > r[hi]) { if (k === lo) r[hi] = r[lo]; else r[lo] = r[hi]; fixed = true; }
      }
      z[key] = arr;
    }, false);
    if (fixed) { MD.key = ''; renderMotionDock(); }
    return;
  }
  if (f === 'hsvxdel') {                                          // убрать дополнительный цвет конца палки
    mdEdit(() => { (z[t.dataset.w + '_more'] || []).splice(Number(t.dataset.n), 1); }, true);
    return;
  }
  if (f === 'hsvx') {                                             // порог дополнительного цвета (строка «ещё цвет»)
    const w = t.dataset.w, n = Number(t.dataset.n), k = Number(t.dataset.k);
    let fixed = false;
    mdEdit(() => {
      const arr = (z[w + '_more'] || []).map((r) => r.slice());
      const r = arr[n];
      if (!r) return;
      r[k] = Math.max(0, Math.min(k < 2 ? 179 : 255, parseInt(t.value, 10) || 0));
      if (r[0] > r[1]) { if (k === 0) r[1] = r[0]; else r[0] = r[1]; fixed = true; }   // нижняя граница оттенка не выше верхней
      z[w + '_more'] = arr;
    }, false);
    if (fixed) { MD.key = ''; renderMotionDock(); }
    return;
  }
  if (f === 'hsv') {                                              // пороги цвета палки (вкладка «Валы»): H/S/V красной и синей половин
    const w = t.dataset.w, k = Number(t.dataset.k);
    let fixed = false;
    mdEdit(() => {
      const arr = shHsvOf(z, w).slice();
      arr[k] = Math.max(0, Math.min(k < 2 ? 179 : 255, parseInt(t.value, 10) || 0));
      if (w === 'blue' && arr[0] > arr[1]) { if (k === 0) arr[1] = arr[0]; else arr[0] = arr[1]; fixed = true; }   // у синего нижняя граница не выше верхней
      z[w + '_hsv'] = arr;
    }, false);
    if (fixed) { MD.key = ''; renderMotionDock(); }
    return;
  }
  if (f === 'del') { mdDeleteZone(cam, i); return; }
  // ключ motion сервис 3.0.46+ отдаёт у сохранённой зоны всегда; старый молча выбросил бы его — галочка «снялась» бы только на экране,
  // а в ПЛК так и шёл бы бит движения
  if (f === 'motion' && !('motion' in z)) {
    t.checked = true;
    alert(MV.dirty ? 'Подождите пару секунд, пока зона сохранится, и нажмите ещё раз.'
      : 'Сервис движения старый: зона без движения требует motion 3.0.46 или новее. Обновите программу и попробуйте ещё раз.');
    return;
  }
  if (z.sugar && (f === 'fillon' || f === 'fmetric')) return;
  if (z.sugar && (f === 'fllon' || f === 'flloff')) {
    const on = f === 'fllon' ? t.valueAsNumber : z.fill_on;
    const off = f === 'flloff' ? t.valueAsNumber : z.fill_off;
    if (!(off >= 0 && off < on && on <= 100)) {
      t.value = f === 'fllon' ? z.fill_on : z.fill_off;
      alert('Пороги от 0 до 100%. Верхний должен быть больше нижнего.');
      return;
    }
  }
  if (f === 'fillon' && !t.checked && z.fill_on > 0 && !confirm('Выключить «Наличие» у зоны «' + z.name + '»? Заданные пороги сотрутся.')) { t.checked = true; return; }
  mdEdit(() => {
    if (f === 'radius') z.radius = Math.max(20, parseFloat(t.value) || 20);
    else if (f === 'cx' || f === 'cy') z.center[f === 'cx' ? 0 : 1] = Math.max(0, parseFloat(t.value) || 0);
    else if (f === 'name') z.name = t.value;
    else if (f === 'type') { z.type = t.value; z.invert = t.value === 'presence'; }
    else if (f === 'metric') { z.metric = t.value; z.on = MD_THR[z.metric][0]; z.off = MD_THR[z.metric][1]; }
    else if (f === 'on' || f === 'off') z[f] = parseFloat(t.value) || 0;
    else if (f === 'fon' || f === 'foff') z[f === 'fon' ? 'frames_to_on' : 'frames_to_off'] = Math.max(1, Math.min(1000, parseInt(t.value, 10) || 1));
    else if (f === 'trackflow') z.track_flow = t.checked;
    else if (f === 'okind') z.out = mdKeepPlc(z.out, t.value ? { kind: t.value, address: (z.out && z.out.address) || 0, value: (z.out && z.out.value) || 'bit' } : null);
    else if (f === 'oaddr' && z.out) z.out.address = parseInt(t.value, 10) || 0;
    else if (f === 'rkind') z.rpm_out = mdKeepPlc(z.rpm_out, t.value ? { kind: 'holding', address: (z.rpm_out && z.rpm_out.address) || 0 } : null);
    else if (f === 'raddr' && z.rpm_out) z.rpm_out.address = parseInt(t.value, 10) || 0;
    else if (f === 'oval' && z.out) z.out.value = t.value;
    else if (f === 'motion') z.motion = t.checked;
    else if (f === 'fillon' || f === 'fmetric') {                   // другой признак — другие числа: прежние пороги не годятся
      z.fill_metric = f === 'fmetric' ? t.value : (t.checked ? 'lum' : 'off');
      z.fill_invert = z.fill_metric === 'tex';                      // яркость: материал светлее; зернистость: материал глаже
      z.fill_on = 0; z.fill_off = 0;
    } else if (f === 'finvert') z.fill_invert = t.checked;
    else if (f === 'fllon' || f === 'flloff') z[f === 'fllon' ? 'fill_on' : 'fill_off'] = Math.max(0, parseFloat(t.value) || 0);
    else if (f === 'oclear') z.out = null;
  }, f === 'type' || f === 'metric' || f === 'okind' || f === 'rkind' || f === 'motion' || f === 'fillon' || f === 'fmetric' || f === 'finvert' || f === 'oclear');
  if (f === 'fllon' || f === 'flloff') mdBrRepaint(cam, z);      // порог поправили руками — строка «пороги стоят» больше не про них
}

// «Проверить связь с сервером»: пульс на сервер мониторинга прямо сейчас (тот же, что шлёт приложение раз в несколько минут) и ответ сервера
async function mdOnPulse() {
  const b = mdEl('mdPulse'), m = mdEl('mdPulseMsg');
  if (!b || !m) return;
  b.disabled = true;
  m.className = 'net-hint';
  m.textContent = 'отправляю пульс…';
  let r;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 40000);
  try { r = await (await fetch('/api/sysmon/send_test', { cache: 'no-store', signal: ctl.signal })).json(); } catch (e) { r = { ok: false, error: 'приложение не ответило' }; }
  clearTimeout(timer);
  b.disabled = false;
  const ok = !!(r && r.ok);
  m.className = 'net-hint ' + (ok ? 'md-pulse--ok' : 'md-pulse--bad');
  m.textContent = ok ? 'сервер принял пульс' : ((r && r.error) || 'нет связи с сервером');
  clearTimeout(mdOnPulse.t);
  mdOnPulse.t = setTimeout(() => { m.textContent = ''; }, 30000);
}

// карточка синхронности: допуск, эталон, автокоррекция, вывод
async function mdOnMirror(t, cam) {
  const g = (cam.groups || []).find((q) => q.id === t.dataset.gid);
  if (!g) return;
  const f = t.dataset.f;
  if (f === 'tclear') { mdEdit(() => { g.table = null; }, true); return; }
  mdEdit(() => {
    if (f === 'tol') g.tol = Math.max(0.5, Math.min(180, parseFloat(t.value) || 10));
    else if (f === 'ref') g.ref = Math.max(-180, Math.min(180, parseFloat(t.value) || 0));
    else if (f === 'learn') g.learn = t.checked;
    else if (f === 'learnmin') g.learn_min = Math.max(5, Math.min(240, parseInt(t.value, 10) || 30));
    else if (f === 'okind') g.out = mdKeepPlc(g.out, t.value ? { kind: t.value === 'coil' ? 'coils' : 'holding', address: (g.out && g.out.address) || 0 } : null);
    else if (f === 'oaddr' && g.out) g.out.address = parseInt(t.value, 10) || 0;
  }, f === 'okind');
}

function mdOnCamera(t, cam) {
  const f = t.dataset.f;
  mdEdit(() => {
    if (f === 'name' || f === 'url') cam[f] = t.value.trim();
    else if (f === 'skind') cam.status_out = mdKeepPlc(cam.status_out, t.value ? { kind: t.value, address: (cam.status_out && cam.status_out.address) || 0 } : null);
    else if (f === 'saddr') { if (cam.status_out) cam.status_out.address = parseInt(t.value, 10) || 0; }
    else if (f === 'frame_gap') cam[f] = parseInt(t.value, 10) || 1;
    else if (f === 'hw_accel') cam[f] = t.value;
    else if (f === 'substream') cam[f] = t.value === '1';
    else if (f === 'row') cam.row = t.value;
    else if (f === 'row_mirror') cam.row_mirror = t.checked;
    else cam[f] = parseFloat(t.value) || 0;
  }, f === 'skind' || f === 'row');
}

// ---------- тренды ----------
async function mdDrawTrends() {
  if (MD.tab !== 'zones' || !MV.dockOpen) return;
  if (MD.trendBusy) { MD.trendDirty = true; return; }
  const cams = mdShownCams().filter((c) => c.zones.length || mdSndGroup(c));
  if (!cams.length) return;
  // точек — по самому широкому графику (первый на странице может быть свёрнутым)
  const wide = Math.max(0, ...Array.from(document.querySelectorAll('.md-zone__chart canvas'), (c) => c.clientWidth));
  const pts = Math.max(60, Math.min(1200, wide || 500));
  MD.trendBusy = true;
  const res = await Promise.all(cams.map((c) => mvApi('/api/motion/history?camera=' + encodeURIComponent(c.id) + '&window=' + MD.win + '&points=' + pts)));
  MD.trendBusy = false;
  res.forEach((h, k) => {
    if (!h || h.error || !h.zones) return;
    // со звуком правый край общий — часы сервиса: без кадров движение и яркость не «прилипают» к правому краю рядом с живым звуком
    const end = h.sound ? Math.max(h.sound.now || 0, (h.t || [])[(h.t || []).length - 1] || 0) : 0;
    cams[k].zones.forEach((z) => { mdDrawChart(cams[k], z, h.zones[z.id], h.t || [], h.ok || [], end, h.glass); mdDrawFillChart(cams[k], z, z.sugar ? h.sugar : h.fill, end); mdDrawColorChart(cams[k], z, h.color, end); });
    mdDrawSound(cams[k], h, end);
    mdDrawMirrorCharts(cams[k], h);
    mdDrawLevelChart(cams[k], h);
  });
  cams.forEach((c) => mdDrawVis(c));            // из кэша: карточка могла перерисоваться
  mdVisRefresh(cams, false);
  if (MD.trendDirty) { MD.trendDirty = false; mdDrawTrends(); }
}

// ---------- значения зон: сейчас / среднее / мин / макс ----------
const mdNumFmt = (v) => (v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2));

// значения вала: красный и синий конец палки (0–360° от вертикали по часовой, синий напротив красного) и значок направления вращения
function mdRodAnglesHtml(z) {
  const rpm = Math.abs(Number(z.rpm) || 0);
  const speed = z.moving === false ? 'стоит' : rpm > 0.02 ? `${rpm.toFixed(2)} об/мин` : '–';
  return `<span style="color:${MV_ROD_RED}">красный <b>${Number(z.angle).toFixed(1)}°</b></span> · <span style="color:${MV_ROD_BLUE}">синий <b>${mvBlueAngle(z.angle).toFixed(1)}°</b></span> · <b title="Скорость вращения вала">${speed}</b> <span title="Направление вращения: ↻ по часовой, ↺ против, ■ стоит">${mvDirIcon(z.rpm)}</span>`;
}

// чем держится угол: показываем только когда видна одна половина палки (обе видны — это норма)
function mdRodSrcHtml(z) {
  if (z.src === 'tip') return ` · <span style="color:${MV_ROD_TIP}" title="Цветные половины палки сейчас не видны, угол держится по светоотражателям на концах">по светоотражателям</span>`;
  const t = z.src === 'red' ? 'только красная половина' : z.src === 'blue' ? 'только синяя половина' : '';
  const col = z.src === 'red' ? MV_ROD_RED : MV_ROD_BLUE;
  return t ? ` · <span style="color:${col}" title="Вторая половина палки сейчас не видна, угол считается по этой">${t}</span>` : '';
}

function mdZoneStatHtml(z, cur, st) {
  if (ggIs(z)) return ggStatHtml(z, cur, st);
  if (z.type === 'cycle') {
    return cur && cur.valid ? `${mdRodAnglesHtml(cur)} · ${cur.coast ? '<span title="Палки не видно (переход по тёмному, блик): угол держится по скорости вращения до coast_s секунд">не видно, держу по скорости</span>' : 'уверенность ' + Number(cur.conf).toFixed(2) + mdRodSrcHtml(cur)}` : 'палка не найдена';
  }
  const row = (m) => {
    const c = cur ? mdNumFmt(Number(cur[m])) : '–';
    const s = st && st[m];
    const txt = `${m}: сейчас <b class="md-zstat__cur">${c}</b>` + (s ? ` · ср ${mdNumFmt(s.avg)} · мин ${mdNumFmt(s.min)} · макс ${mdNumFmt(s.max)}` : ' · ср – · мин – · макс –');
    return `<div class="md-zstat__row${z.metric === m ? ' is-main' : ''}">${txt}</div>`;
  };
  if (z.type === 'belt') return '';
  return row('diff') + row('flow');
}

// Δ с коррекцией за период: среднее / мин / макс (и сама поправка), считает сервис по каждому кадру с видимыми палками
const mdSgn = (v) => (v > 0 ? '+' : '') + Number(v).toFixed(1);
function mdMirrorStatHtml(s, sr) {
  const d = s.delta, cr = s.corr;
  const note = sr && s.span_s < sr.window_s * 0.9 ? ` <span class="md-zstat__note">накоплено за ${mdFmtWin(s.span_s)}</span>` : '';
  return `<div class="md-zstat__row is-main" title="Отклонение Δ уже с поправкой автокоррекции, по каждому кадру, где видны обе палки (без удержания)">Δ с коррекцией за ${mdFmtWin(sr.window_s)}: ср <b class="md-zstat__cur">${mdSgn(d.avg)}°</b> · мин ${mdSgn(d.min)} · макс ${mdSgn(d.max)}${note}</div>` +
    `<div class="md-zstat__row" title="Сколько вычитается из сырой суммы углов: ручная таблица + выученная форма">поправка: ср ${mdSgn(cr.avg)} · от ${mdSgn(cr.min)} до ${mdSgn(cr.max)}°</div>`;
}

function mdPaintZoneStats() {
  mdLoadStats();
  mdShownCams().forEach((c) => {
    const res = (MV.states[c.id] || {}).result;
    const sr = MD.stats[c.id];
    (c.groups || []).filter((g) => g.type === 'mirror').forEach((g) => {
      const el = mdEl('md-mxd-' + c.id + '-' + g.id);
      const gs = sr && sr.groups && sr.groups[g.id];
      if (el) el.innerHTML = gs ? mdMirrorStatHtml(gs, sr) : '';
    });
    const live = {};
    ((res && res.zones) || []).forEach((z) => { live[z.id] = z; });
    mdLevelCardLive(c, sr);
    c.zones.forEach((z) => {
      const fe = mdEl('md-fst-' + c.id + '-' + z.id);
      if (fe && z.fill_metric && z.fill_metric !== 'off') {
        const zs = sr && sr.zones && sr.zones[z.id];
        if (z.sugar) {
          const s = zs?.sugar;
          fe.textContent = s ? `Заполнение · ср ${s.avg}% · мин ${s.min}% · макс ${s.max}%` : 'Нет данных о заполнении';
        } else fe.innerHTML = mdFillStatHtml(z, live[z.id], zs && zs.fill);
      }
      const ce = mdEl('md-cst-' + c.id + '-' + z.id);
      if (ce) ce.innerHTML = mdColorStatHtml(live[z.id], sr && sr.zones && sr.zones[z.id] && sr.zones[z.id].color);
      const el = mdEl('md-st-' + c.id + '-' + z.id);
      if (el) el.innerHTML = mdZoneStatHtml(z, live[z.id], sr && sr.zones && sr.zones[z.id]);
      if (el && z.type === 'gate') ggCalPaint(c, z);          // «это 0 % / 100 %» активны, пока указатель виден
      // накоплено меньше, чем просили (сервис недавно стартовал): честно говорим, за сколько на самом деле.
      // У зоны без движения блока diff / flow нет — пометка идёт под яркостью
      const box = el || fe;
      if (box && z.type !== 'cycle' && sr && sr.zones && sr.zones[z.id] && sr.span_s < sr.window_s * 0.9) {
        const n = document.createElement('div');
        n.className = 'md-zstat__note';
        n.textContent = 'накоплено за ' + mdFmtWin(sr.span_s);
        box.appendChild(n);
      }
    });
  });
}

// раз в несколько секунд (и сразу после смены периода) спрашиваем сервис движения; по одному запросу на камеру
async function mdLoadStats(force) {
  if (MD.statBusy || MD.tab !== 'zones' || !MV.dockOpen) return;
  if (!force && Date.now() - MD.statAt < MD_STAT_EVERY_MS) return;
  const cams = mdShownCams().filter((c) => c.zones.length);
  if (!cams.length) return;
  MD.statBusy = true;
  MD.statAt = Date.now();
  const win = MD.statWin;
  try {
    const res = await Promise.all(cams.map((c) => mvApi('/api/motion/stats?camera=' + encodeURIComponent(c.id) + '&window=' + win)));
    res.forEach((r, i) => { if (r && !r.error && r.zones && win === MD.statWin) MD.stats[cams[i].id] = r; });
  } finally {
    MD.statBusy = false;
  }
  mdPaintZoneStats();
}

// график зоны: ось X — время, правый край — «сейчас», левый — «сейчас − окно»
// временной ряд значений vals (null — нет данных) в диапазоне [lo, hi]; wrap — угол 0..360: на переходе через ноль линию не тянем;
// lines — горизонтальные пунктиры [{v, color}]; bad[i] — серый фон «кадров нет»
function mdDrawSeries(cv, t, vals, ok, lo, hi, opts) {
  const w = cv.clientWidth, hh = (opts && opts.h) || 84;
  if (!w) return;
  if (cv.width !== w) cv.width = w;
  const g = cv.getContext('2d');
  g.clearRect(0, 0, w, hh);
  const strip = opts && opts.strip ? 7 : 0;          // полоска состояния под графиком (цвет на каждую точку)
  const mini = !!(opts && opts.mini);                // маленький график в шапке карточки: без подписей, всё место — линии
  const plotH = hh - (mini ? (strip ? 3 : 0) : 13) - strip, win = (opts && opts.win) || MD.win, n = vals.length;     // полоска рисуется на 3 px ниже графика
  const Y = (v) => plotH - ((v - lo) / (hi - lo)) * (plotH - 6) - 1;
  g.fillStyle = '#94a3b8'; g.font = '10px sans-serif';
  if (!mini) {
    g.fillText(String(hi), 3, 10); g.fillText(String(lo), 3, plotH - 2);
    g.fillText('−' + mdFmtWin(win), 3, hh - 1);
    g.textAlign = 'right'; g.fillText('сейчас', w - 3, hh - 1); g.textAlign = 'left';
  }
  cv._hv = null;
  if (n < 2) return;
  const tEnd = (opts && opts.end) || t[n - 1];
  const X = (i) => w - 1 - ((tEnd - t[i]) / win) * (w - 2);
  const dt = (t[n - 1] - t[0]) / (n - 1);
  const bw = Math.max(1.5, (dt / win) * w + 1);
  const gap = Math.max(dt * 3, 5);
  if (opts.tip) cv._hv = { t, vals, ok, win, w, tEnd, dt, tip: opts.tip };      // для подсказки при наведении (mdOnChartHover)
  for (let i = 0; i < n; i += 1) if (ok[i] === 0) { g.fillStyle = 'rgba(156,163,175,.30)'; g.fillRect(X(i) - bw, 0, bw, plotH); }
  if (strip) for (let i = 0; i < n; i += 1) { g.fillStyle = ok[i] === 0 || !opts.strip[i] ? '#9ca3af' : opts.strip[i]; g.fillRect(X(i) - bw, plotH + 3, bw, strip); }
  if (opts.band) { g.fillStyle = opts.band.color; g.fillRect(0, Y(opts.band.hi), w, Y(opts.band.lo) - Y(opts.band.hi)); }     // подсвеченная полоса между двумя значениями (зона гистерезиса)
  g.setLineDash([4, 3]); g.lineWidth = 1;
  (opts.lines || []).forEach((l) => { g.strokeStyle = l.color; g.beginPath(); g.moveTo(0, Y(l.v)); g.lineTo(w, Y(l.v)); g.stroke(); });
  g.setLineDash([]);
  g.strokeStyle = '#38bdf8'; g.lineWidth = 1.6; g.beginPath();
  let pen = false;
  vals.forEach((v, i) => {
    if (v == null || ok[i] === 0) { pen = false; return; }
    const brk = !pen || t[i] - t[i - 1] > gap || (opts.wrap && Math.abs(v - vals[i - 1]) > 180);
    if (brk) g.moveTo(X(i), Y(v)); else g.lineTo(X(i), Y(v));
    pen = true;
  });
  g.stroke();
}

// график яркости (яркость относительно фона / яркость / зернистость): линия, пороги, полоска «есть / нет»; fh — h.fill из /api/motion/history.
// У зоны без движения тот же график стоит и в шапке карточки
function mdDrawFillChart(cam, z, fh, end) {
  const k = cam.id + '-' + z.id;
  const m = z.fill_metric;
  if (!m || m === 'off') return;
  const cvs = [mdEl('md-fch-' + k), mdEl('md-fmini-' + k)].filter(Boolean);
  if (!cvs.length) return;
  const words = z.motion === false ? MD_FILL_PRESENCE : ['пусто', 'есть'];
  const d = fh && fh.zones && fh.zones[z.id];
  const vals = d ? d[z.sugar ? 'pct' : m] || [] : [];
  const decide = (z.fill_on || 0) > 0;
  const seen = vals.filter((v) => v != null).concat(decide ? [z.fill_on, z.fill_off] : []);
  let lo = seen.length ? Math.min(...seen) : 0, hi = seen.length ? Math.max(...seen) : 1;
  const pad = Math.max((hi - lo) * 0.1, m === 'lum' ? 2 : 0.02);
  lo -= pad; hi += pad;
  if (m === 'lum') { lo = Math.max(0, Math.floor(lo)); hi = Math.min(255, Math.ceil(hi)); } else { lo = Math.max(0, Math.round(lo * 100) / 100); hi = Math.round(hi * 100) / 100; }
  if (z.sugar) { lo = 0; hi = 100; }
  const fill = d ? d.fill : [];
  const lines = decide ? [{ v: z.fill_on, color: '#ef4444' }, { v: z.fill_off, color: '#f59e0b' }] : [];
  const tip = (i) => {
    const f = fill[i];
    if (z.sugar) return vals[i] == null ? 'Нет данных' : 'Заполнение ' + vals[i] + '%' + (f == null ? '' : ' · ' + words[f]);
    return MD_FILL_NAME[m] + ' <b>' + mdFillFmt(m, vals[i]) + '</b>' + (decide && f != null ? ' · ' + words[f] : '');
  };
  cvs.forEach((cv) => mdDrawSeries(cv, fh ? fh.t || [] : [], vals, fh ? fh.ok || [] : [], lo, hi,
    { h: cv.height || 72, mini: !!cv.dataset.mini, end, lines, tip, strip: decide ? fill.map((f) => (f == null ? null : f ? '#4ade80' : '#f87171')) : null }));
}

// график цвета у окна, где цвет идёт вместе с наличием или движением (у «только цвет» он и есть главный график); ch — h.color из /api/motion/history
function mdDrawColorChart(cam, z, ch, end) {
  const cv = z.color && mdEl('md-cch-' + cam.id + '-' + z.id);
  if (!cv) return;
  const d = ch && ch.zones && ch.zones[z.id];
  const vals = d ? d.pct : [], bit = d ? d.bit : [];
  const lines = [{ v: z.color.on, color: '#ef4444' }, { v: z.color.off, color: '#f59e0b' }];
  const tip = (i) => 'цвет <b>' + Math.round(vals[i]) + ' %</b>' + (bit[i] == null ? '' : bit[i] ? ' · тот' : ' · не тот');
  mdDrawSeries(cv, ch ? ch.t || [] : [], vals, ch ? ch.ok || [] : [], 0, 100, { h: cv.height || 72, end, lines, tip, strip: bit.map((b) => (b == null ? null : b ? '#4ade80' : '#f87171')) });
}

// подсказка при наведении на график с _hv: ближайшая точка по времени — значение и время (подсказка и вертикальная линия — два плавающих элемента)
function mdTipEls() {
  let tip = document.getElementById('mdChartTip'), line = document.getElementById('mdChartTipLine');
  if (!tip) {
    tip = document.createElement('div'); tip.id = 'mdChartTip'; tip.className = 'md-ctip'; tip.hidden = true;
    line = document.createElement('div'); line.id = 'mdChartTipLine'; line.className = 'md-ctipline'; line.hidden = true;
    document.body.append(line, tip);
  }
  return [tip, line];
}
function mdOnChartHover(e) {
  const cv = e.target.closest && e.target.closest('canvas');
  const hv = cv && cv._hv;
  const [tip, line] = mdTipEls();
  if (!hv) { tip.hidden = true; line.hidden = true; return; }
  const r = cv.getBoundingClientRect();
  const x = Math.max(0, Math.min(hv.w - 1, (e.clientX - r.left) * (hv.w / r.width)));
  const tc = hv.tEnd - ((hv.w - 1 - x) / (hv.w - 2)) * hv.win;
  let a = 0, b = hv.t.length - 1;                       // ближайшая по времени точка (ряд отсортирован)
  while (b - a > 1) { const mid = (a + b) >> 1; if (hv.t[mid] < tc) a = mid; else b = mid; }
  const i = Math.abs(hv.t[a] - tc) <= Math.abs(hv.t[b] - tc) ? a : b;
  const d = new Date(hv.t[i] * 1000), p2 = (v) => String(v).padStart(2, '0');
  const when = p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds());
  const gap = Math.abs(hv.t[i] - tc) > Math.max(hv.dt * 3, 5);
  tip.innerHTML = gap || hv.vals[i] == null || hv.ok[i] === 0 ? 'нет данных · ' + when : hv.tip(i) + ' · ' + when;
  tip.hidden = false;
  tip.style.left = Math.min(e.clientX + 12, window.innerWidth - tip.offsetWidth - 8) + 'px';
  tip.style.top = Math.max(4, r.top - tip.offsetHeight - 6) + 'px';
  line.hidden = false;
  line.style.left = (r.left + (x * r.width) / hv.w) + 'px';
  line.style.top = r.top + 'px';
  line.style.height = r.height + 'px';
}

// поправка по таблице (36 ячеек по 10°, линейно по кругу) — как mirror_corr в сервисе; нет таблицы — 0
function mdMirrorCorr(table, theta) {
  if (!table || table.length !== 36) return 0;
  const x = (((theta % 360) + 360) % 360) / 10, i = Math.floor(x) % 36, f = x - Math.floor(x);
  return table[i] + (table[(i + 1) % 36] - table[i]) * f;
}

// отклонение валов во времени: Δ = θ1 + θ2 − эталон (зеркально) или θ1 − θ2 − эталон, приведённое к −180..180; по истории углов двух зон
function mdDrawMirrorCharts(cam, h) {
  const wrap = (x) => ((((x + 180) % 360) + 360) % 360) - 180;
  (cam.groups || []).filter((g) => g.type === 'mirror').forEach((g) => {
    const cv = mdEl('md-mx-' + cam.id + '-' + g.id), cv0 = mdEl('md-mx0-' + cam.id + '-' + g.id);
    const a = h.zones[g.zones[0]], b = h.zones[g.zones[1]];
    if (!cv || !cv0 || !a || !b) return;
    const live = (((MV.states[cam.id] || {}).result || {}).groups || []).find((q) => q.id === g.id);
    const shape = g.learn === false ? null : (live && live.shape);         // выученная форма: сейчас одна на всё окно графика (плывёт медленно)
    const plain = [], fixed = [];
    a.flow.forEach((v, i) => {
      if (!a.bit[i] || !b.bit[i]) { plain.push(null); fixed.push(null); return; }
      const raw = g.mode === 'same' ? v - b.flow[i] : v + b.flow[i];
      plain.push(wrap(raw - g.ref));                                                           // как есть: только уровень (эталон)
      fixed.push(wrap(raw - mdMirrorCorr(g.table, v) - mdMirrorCorr(shape, v) - g.ref));       // с поправкой: ручная таблица + выученная форма
    });
    const span = Math.max(20, Math.ceil((g.tol * 2) / 10) * 10);                               // одна шкала на оба графика: сравнивать на глаз
    const o = { h: 64, lines: [{ v: g.tol, color: '#ef4444' }, { v: -g.tol, color: '#ef4444' }, { v: 0, color: '#64748b' }] };
    mdDrawSeries(cv0, h.t || [], plain, h.ok || [], -span, span, o);
    mdDrawSeries(cv, h.t || [], fixed, h.ok || [], -span, span, o);
  });
}

function mdDrawChart(cam, z, d, t, ok, end, glass) {
  const cv = mdEl('md-ch-' + cam.id + '-' + z.id);
  if (!cv) return;
  if (z.type === 'belt' && z.glass_colors) { blDrawGlassChart(cv, glass, z.id, end); return; }
  if (!d) return;
  if (ggIs(z)) { ggDrawChart(cv, d, t, ok, z); return; }
  if (z.type === 'belt') { blDrawChart(cam, z, d, t, ok, end); return; }
  if (z.type === 'cycle') { mdDrawSeries(cv, t, d.flow.map((v, i) => (d.bit[i] ? v : null)), ok, 0, 360, { wrap: true, lines: [{ v: 180, color: '#64748b' }] }); return; }
  const colorOnly = z.color && z.motion === false && (z.fill_metric || 'off') === 'off';
  if (z.motion === false && !colorOnly) return;           // без движения: в шапке и справа — график яркости (mdDrawFillChart)
  if (colorOnly) z = Object.assign({}, z, { metric: 'diff', on: z.color.on, off: z.color.off, invert: false });
  mdDrawMotionChart(cv, z, d, t, ok, end);
  const big = mdEl('md-mch-' + cam.id + '-' + z.id);
  if (big) mdDrawMotionChart(big, z, d, t, ok, end);
}

// график движения: метрика зоны, пороги, полоска «крутится / стоит»; в шапке карточки (data-mini) — без подписей
function mdDrawMotionChart(cv, z, d, t, ok, end) {
  const w = cv.clientWidth, hh = cv.height || 84, strip = 7, mini = !!cv.dataset.mini;
  if (!w) return;
  if (cv.width !== w) cv.width = w;
  const g = cv.getContext('2d');
  g.clearRect(0, 0, w, hh);
  cv._hv = null;
  const ys = z.metric === 'flow' ? d.flow : d.diff, n = ys.length;
  const win = MD.win;
  const plotH = hh - strip - (mini ? 3 : 13);
  const top = Math.max(z.on * 1.6, ...ys, 0.0001);
  const Y = (v) => plotH - (v / top) * (plotH - 6) - 1;
  g.fillStyle = '#94a3b8'; g.font = '10px sans-serif';
  if (!mini) {
    g.fillText(top.toFixed(top < 10 ? 2 : 0), 3, 10);
    g.fillText('−' + mdFmtWin(win), 3, hh - 1);
    g.textAlign = 'right'; g.fillText('сейчас', w - 3, hh - 1); g.textAlign = 'left';
  }
  if (n < 2) return;
  const tEnd = end || t[n - 1];
  const X = (i) => w - 1 - ((tEnd - t[i]) / win) * (w - 2);
  const dt = (t[n - 1] - t[0]) / (n - 1);
  const bw = Math.max(1.5, (dt / win) * w + 1);
  const gap = Math.max(dt * 3, 5);   // разрыв в данных (камера молчала) — линию не тянем
  cv._hv = { t, vals: ys, ok, win, w, tEnd, dt, tip: (i) => z.metric + ' <b>' + mdNumFmt(ys[i]) + '</b>' };      // подсказка при наведении
  for (let i = 0; i < n; i += 1) {
    const bad = ok[i] === 0;
    const x = X(i) - bw;
    if (bad) { g.fillStyle = 'rgba(156,163,175,.30)'; g.fillRect(x, 0, bw, plotH); }
    else if (d.bit[i]) { g.fillStyle = 'rgba(74,222,128,.20)'; g.fillRect(x, 0, bw, plotH); }
    g.fillStyle = bad ? '#9ca3af' : (d.bit[i] ? '#4ade80' : '#f87171');
    g.fillRect(x, plotH + 3, bw, strip);
  }
  g.setLineDash([4, 3]); g.lineWidth = 1;
  g.strokeStyle = '#ef4444'; g.beginPath(); g.moveTo(0, Y(z.on)); g.lineTo(w, Y(z.on)); g.stroke();
  g.strokeStyle = '#f59e0b'; g.beginPath(); g.moveTo(0, Y(z.off)); g.lineTo(w, Y(z.off)); g.stroke();
  g.setLineDash([]);
  g.strokeStyle = '#38bdf8'; g.lineWidth = 1.6; g.beginPath();
  ys.forEach((v, i) => (i && t[i] - t[i - 1] <= gap ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v))));
  g.stroke();
}

// колесо мыши над графиком: вверх — ближе (короче окно), вниз — дальше; окно общее для всех графиков
function mdOnWheel(e) {
  const cv = e.target.closest && e.target.closest('.md-zone__chart canvas');
  if (!cv) return;
  e.preventDefault();
  MD.win = Math.max(MD_WIN_MIN, Math.min(MD_WIN_MAX, Math.round(MD.win * (e.deltaY < 0 ? 0.8 : 1.25))));
  try { localStorage.setItem(MD_WIN_KEY, String(MD.win)); } catch (err) { /* не критично */ }
  const lbl = mdEl('mdWinLbl');
  if (lbl) lbl.textContent = mdFmtWin(MD.win);
  clearTimeout(MD.winTimer);
  MD.winTimer = setTimeout(mdDrawTrends, 120);
}

// ---------- вкладка «ПЛК · сценарии · группы» ----------
function mdSourceOptions() {
  const out = [];
  mdCfgCams().forEach((c) => {
    c.zones.forEach((z) => { if (z.type !== 'cycle' && z.type !== 'level' && z.type !== 'clarity') out.push({ camera: c.id, zone: z.id, gauge: ggIs(z), key: c.id + '/' + z.id, label: c.name + ' · ' + z.name + (ggIs(z) ? ' (%)' : ''), ip: mdIpTag(c.url) }); });
    (c.groups || []).forEach((g) => { if (g.type !== 'mirror' && g.type !== 'level') out.push({ camera: c.id, group: g.id, kiln: mdIsKilnType(g.type), key: 'g:' + c.id + '/' + g.id, label: c.name + ' · ' + g.name, ip: '' }); });
  });
  return out;
}

// объединённую запись понимает motion от 3.0.55: старый сервис ключ молча отбрасывает, и галочка «слетала» бы после сохранения.
// Версия не числом (запуск из исходников — «dev») — не мешаем
function mdMultiSupported() {
  const v = /^(\d+)\.(\d+)\.(\d+)$/.exec(MV.version || '');
  return !v || (Number(v[1]) * 1e6 + Number(v[2]) * 1e3 + Number(v[3])) >= 3000055;
}
const MD_MULTI_HINT = 'Регистры с адресами подряд (100, 101, 102…) уходят одним запросом Modbus (функция 16) и ложатся в контроллер разом. Выключено — по одному, как раньше. Контроллер не принял или не ответил — те же значения пишутся по одному';
// маленькая галочка «объединённая запись»; attrs — data-атрибуты обработчика, field — имя поля для него
function mdMultiBox(attrs, m, text, field) {
  const ok = mdMultiSupported();
  return `<label class="md-multi" title="${ok ? MD_MULTI_HINT : 'Нужен сервис КЗ (motion) 3.0.55 или новее — обновите его'}"><input type="checkbox" ${attrs} data-f="${field || 'multi_write'}"${m.multi_write ? ' checked' : ''}${ok ? '' : ' disabled'} /><span>${text}</span></label>`;
}

function mdPlcHtml() {
  const list = ((MV.cfg && MV.cfg.scenarios) || []).map((s, i) => mdScenarioHtml(s, i)).join('');
  const scens = list ? `<div class="md-sbox">${list}</div>` : '<p class="net-hint">Сценариев нет. Сценарий берёт окна и зоны любых камер или вычисления, считает «хоть одно» / «все» / «сколько» / «уровень» (по наличию или по движению) и пишет одно значение в регистр или coil; «отдельно» пишет каждое окно в свой регистр подряд.</p>';
  return `${typeof mdPlcBoardHtml === 'function' ? mdPlcBoardHtml() : ''}
    <h3 class="md-h md-h--row md-h--sec"><button type="button" class="md-add" data-md="s" data-f="add" title="Добавить сценарий" aria-label="Добавить сценарий">+</button>Сценарии записи <span class="md-dim">объединяют окна и зоны в одно значение</span></h3>${scens}
    ${mdGroupsSectionHtml()}`;
}

const MD_SC_SIGNALS = [['pulp', 'Наличие'], ['move', 'Движение'], ['state', 'Состояние']];     // у зоны без движения «наличие» и «движение» — её бит «есть»
const MD_SC_RULES = [['or', 'Хоть одно'], ['and', 'Все'], ['sum', 'Сколько'], ['level', 'Уровень'], ['each', 'Отдельно']];
const MD_SC_SCALES = [[10, '× 10'], [1, 'как есть']];      // формат значения уровнемера; поля нет (старый сценарий) — × 10
const mdScScale = (s) => (s.scale === 1 ? 1 : 10);
const mdScScaleHint = (s) => '54,3 % → ' + (mdScScale(s) === 1 ? '54' : '543') + ' · нет данных → −1 (в ПЛК тип INT)';
// «Уровень» и «Отдельно»: место источника в списке — это номер окна или адрес регистра
const mdScOrdered = (s) => s.rule === 'level' || s.rule === 'each';
const mdScSrcKey = (x) => (x.group ? 'g:' + x.camera + '/' + x.group : x.camera + '/' + x.zone);
const mdScLive = (s) => s.sources.filter((x) => !x.gone);          // gone — окно или камеру удалили, в списке осталось пустое место
const mdScGone = (s) => s.sources.length - mdScLive(s).length;
// «Состояние» 0 / 1 / 2 читается однозначно только по регистру на окно — сервис другие сочетания отклоняет
const mdScStateOk = (s) => s.rule === 'each' && (!s.out || s.out.kind === 'holding');

// окно или вычисление удалили: в «Уровне» и «Отдельно» место остаётся (иначе следующие окна сдвинулись бы на чужие регистры), в остальных убираем
function mdScDropSources(hit) {
  (MV.cfg.scenarios || []).forEach((s) => {
    if (mdScOrdered(s)) s.sources.forEach((x) => { if (hit(x)) x.gone = true; });
    else s.sources = s.sources.filter((x) => !hit(x));
  });
}

// выход сценария словами: «рег. 10», у «Отдельно» с несколькими окнами — «рег. 10–12»
function mdScOutText(s) {
  const more = (s.outs_extra || []).length ? ' +' + s.outs_extra.length : '';       // «ещё получатели» — число в шапке
  if (!s.out) return 'не пишем' + more;
  const n = s.rule === 'each' ? s.sources.length : 1;
  return (s.out.kind === 'coil' ? 'coil ' : 'рег. ') + s.out.address + (n > 1 ? '–' + (s.out.address + n - 1) : '') + more;
}

// остальные получатели значения («+»): вид, адрес, ПЛК (общий / из списка / свой IP, порт, Unit ID); значение, формат и правило — общие
function mdScRecipientsHtml(s, a, sid, noCoil) {
  const plcs = typeof pbPlcs === 'function' ? pbPlcs() : [{ id: 1 }];
  const row = (x, j) => {
    const own = !!x.modbus;
    const plcVal = own ? 'own' : x.plc != null ? 'p' + x.plc : '';
    const opts = [['', 'ПЛК общий']].concat(plcs.map((p) => ['p' + p.id, 'ПЛК ' + p.id + (p.m && p.m.name ? ' · ' + p.m.name : '')])).concat([['own', 'свой адрес…']]);
    const m = x.modbus || {};
    const addr = own ? `<input type="text" class="md-rcp__host" ${a} data-f="xhost" data-j="${j}" value="${escapeHtml(m.host || '')}" placeholder="IP (пусто — общий)" title="IP-адрес ПЛК получателя; пусто — как у общего ПЛК" />`
      + `<input type="number" min="1" max="65535" ${a} data-f="xport" data-j="${j}" value="${m.port != null ? m.port : ''}" placeholder="порт" title="Порт (пусто — общий)" />`
      + `<input type="number" min="0" max="255" ${a} data-f="xunit" data-j="${j}" value="${m.device_id != null ? m.device_id : ''}" placeholder="Unit" title="Unit ID (пусто — общий)" />` : '';
    return `<div class="md-rcp__row"><b>${j + 2}</b>
      <select ${a} data-f="xkind" data-j="${j}">${mdSel([['holding', 'регистр']].concat(noCoil ? [] : [['coil', 'coil']]), x.kind)}</select>
      <input type="number" min="0" max="65535" ${a} data-f="xaddr" data-j="${j}" value="${x.address}" title="Адрес" />
      <select ${a} data-f="xplc" data-j="${j}">${mdSel(opts, plcVal)}</select>${addr}
      <button type="button" class="btn-secondary md-x" ${a} data-f="xdel" data-j="${j}" title="Убрать получателя">✕</button>
      <span class="net-hint md-rcp__st" id="md-sx-${sid}-${j + 1}"></span></div>`;
  };
  const list = s.outs_extra || [];
  return `<div class="md-rcp"><div class="md-zr__t">Ещё получатели <span class="net-hint">то же значение в другой регистр или ПЛК; первый — «Выход»</span></div>
    ${list.map(row).join('')}
    <div><button type="button" class="btn-secondary md-x" ${a} data-f="xadd" title="Записывать это же значение ещё и сюда">+ получатель</button></div></div>`;
}

// сценарий с этапами печи пишет код этапа как есть: «что считать» и «правило» ему не выбирают
const mdScIsKiln = (s, cams) => mdScLive(s).some((x) => x.group && ((cams.find((c) => c.id === x.camera) || {}).groups || []).some((g) => g.id === x.group && mdIsKilnType(g.type)));
function mdScenarioSummary(s, cams) {
  const pulp = s.signal === 'pulp', st = s.signal === 'state';
  const what = st ? { level: 'уровень снизу вверх', each: 'каждое окно отдельно' }[s.rule] || 'состояние окон 0 / 1 / 2' : {
    or: pulp ? 'хоть в одном есть' : 'хоть одно крутится', and: pulp ? 'есть во всех' : 'все крутятся', sum: pulp ? 'в скольких есть' : 'сколько крутится',
    level: pulp ? 'уровень наличия снизу вверх' : 'уровень снизу вверх', each: pulp ? 'наличие в каждом окне отдельно' : 'каждое окно отдельно' }[s.rule] || '';
  const names = mdScLive(s).map((x) => { const c = cams.find((q) => q.id === x.camera), z = c && (x.group ? (c.groups || []).find((q) => q.id === x.group) : c.zones.find((q) => q.id === x.zone)); return z ? z.name : null; }).filter(Boolean);
  const gone = mdScGone(s);
  const tags = names.slice(0, 5).map((n) => `<span class="md-sr__tag">${escapeHtml(n)}</span>`).join('') + (names.length > 5 ? `<span class="md-sr__tag">+${names.length - 5}</span>` : '')
    + (gone ? `<span class="md-sr__tag md-sr__tag--gone">нет источника: ${gone}</span>` : '');
  if (s.rule === 'value') return `<span>уровнемер · ${mdScScale(s) === 1 ? 'целые %' : '% × 10'}</span>${tags || '<span class="md-sr__tag">нет источников</span>'}`;
  if (mdScIsKiln(s, cams)) return `<span>этапы цикла · код этапа</span>${tags}`;
  return `<span>${pulp ? 'наличие' : st ? 'состояние' : 'движение'} · ${what}</span>${tags || '<span class="md-sr__tag">нет источников</span>'}`;
}

function mdScenarioHtml(s, i) {
  const a = `data-md="s" data-i="${i}"`;
  const cams = mdCfgCams();
  const sid = escapeHtml(s.id);
  const opts = mdSourceOptions();
  const chosen = new Set(mdScLive(s).map(mdScSrcKey));
  // why(v) — почему вариант сейчас нельзя выбрать (пусто — можно)
  const seg = (name, list, cur, f, why = () => '') => `<span class="md-seg">${list.map(([v, t]) => { const no = cur === v ? '' : why(v); return `<label${no ? ` class="is-off" title="${escapeHtml(no)}"` : ''}><input type="radio" name="${name}" ${a} data-f="${f}" value="${v}"${cur === v ? ' checked' : ''}${no ? ' disabled' : ''} /><span>${t}</span></label>`; }).join('')}</span>`;
  const state = s.signal === 'state';
  const whySignal = (v) => (v === 'state' && !mdScStateOk(s) ? '«Состояние» 0 / 1 / 2 — только с правилом «Отдельно» и выходом «регистр»' : '');
  const whyRule = (v) => (state && v !== 'each' ? 'С «Состоянием» возможно только «Отдельно»: иначе 1 «стоит» и 2 «движется» смешиваются'
    : v === 'level' && s.out && s.out.kind === 'coil' ? 'Номер уровня пишется только в регистр — смените выход' : '');
  const noCoil = s.rule === 'value' || s.rule === 'level' || state || mdScIsKiln(s, cams);
  const src = opts.length ? opts.map((o) => { const v = escapeHtml(o.key); return `<label class="md-cp${o.group ? ' md-cp--grp' : ''}" ${o.group ? '' : `data-peek="${v}"`} title="${o.group ? 'Вычисление: берётся его значение (сумма, уровень, % наработки)' : ''}"><input type="checkbox" ${a} data-f="src" value="${v}"${chosen.has(o.key) ? ' checked' : ''} />${o.group ? '<b class="md-sig">Σ</b>' : `<i class="md-dot" id="md-sd-${escapeHtml(o.camera)}-${escapeHtml(o.zone)}"></i>`}<span>${escapeHtml(o.label)}${o.ip}</span></label>`; }).join('')
    : '<span class="net-hint">нет размеченных зон</span>';
  const label = (x) => { const o = opts.find((q) => q.key === mdScSrcKey(x)); return o ? o.label : '—'; };
  const n = s.sources.length;
  // пустое место (окно удалили) называем по камере и id: имени удалённой зоны взять уже неоткуда
  const goneText = (x) => `нет источника (${(cams.find((c) => c.id === x.camera) || { name: x.camera }).name} · ${x.group || x.zone})`;
  const ord = mdScOrdered(s) && (n > 1 || mdScGone(s)) ? `<div><div class="md-zr__t">${s.rule === 'level' ? 'Порядок окон: сверху — верх, снизу — низ (номер — порядок записи)' : 'Порядок записи: каждый источник в свой регистр подряд'}</div><div class="md-ord">${mdScRev(s, s.sources.map((x, j) => {
    const reg = s.out ? (s.out.kind === 'coil' ? 'coil ' : 'рег. ') + (s.out.address + j) : '';
    const hint = s.rule === 'level' ? (j === 0 ? 'низ' : j === n - 1 ? 'верх' : '') : x.gone && reg ? reg + ' → 0' : reg;
    const lv = s.rule === 'level';           // у уровня верх рисуем сверху: ▲ — к верху (j+1), ▼ — к низу (j-1)
    const rm = x.gone ? `<button type="button" class="btn-secondary md-x" ${a} data-f="rmsrc" data-j="${j}" title="Убрать пустое место из сценария">✕</button>` : '';
    return `<div class="md-ord__row${x.gone ? ' is-gone' : ''}"><b>${j + 1}</b><span>${escapeHtml(x.gone ? goneText(x) : label(x))}</span><i>${hint}</i><button type="button" class="btn-secondary md-x" ${a} data-f="${lv ? 'dn' : 'up'}" data-j="${j}"${(lv ? j === n - 1 : j === 0) ? ' disabled' : ''} title="Выше в порядке">▲</button><button type="button" class="btn-secondary md-x" ${a} data-f="${lv ? 'up' : 'dn'}" data-j="${j}"${(lv ? j === 0 : j === n - 1) ? ' disabled' : ''} title="Ниже в порядке">▼</button>${rm}</div>`;
  })).join('')}</div></div>` : '';
  // «Состояние» без порогов яркости: окно отдаёт бит движения, и 1 в регистре тогда значит «движется», а не «стоит»
  const noThr = !state ? [] : mdScLive(s).filter((x) => {
    const z = x.zone && ((cams.find((c) => c.id === x.camera) || {}).zones || []).find((q) => q.id === x.zone);
    return z && z.motion !== false && ((z.fill_metric || 'off') === 'off' || !(z.fill_on > 0));
  }).map(label);
  const warn = (noThr.length ? `<div class="net-hint md-sc-warn">Нет порогов яркости: ${escapeHtml(noThr.join(', '))}. Вместо состояния эти окна пишут движение: 0 или 1.</div>` : '')
    + (state && mdScLive(s).some((x) => x.group) ? '<div class="net-hint md-sc-warn">Вычисление (Σ) пишет своё значение, а не состояние 0 / 1 / 2.</div>' : '')
    + (mdScGone(s) ? `<div class="net-hint md-sc-warn">Нет источника: ${mdScGone(s)}. Место сохранено${s.rule === 'each' ? ', в его регистр пишется 0, остальные адреса не сдвигаются' : ', окно считается неактивным, номера остальных не меняются'}.</div>` : '');
  const open = MD.open['sc-' + s.id];
  const outTxt = mdScOutText(s);
  return `<div class="md-sr${open ? ' is-open' : ''}" id="md-sr-${sid}" data-st="i">
    <div class="md-sr__head" data-zt="sc-${sid}" data-peek-scn="${i}" title="Нажмите, чтобы раскрыть настройки. Наведите — покажу кадры источников с подсвеченными зонами">
      <span class="md-zr__bar"></span>
      <div class="md-sr__nm"><b>${escapeHtml(s.name)}</b><div class="md-sr__sum">${mdScenarioSummary(s, cams)}</div></div>
      <div class="md-sr__val"><b id="md-sv-${sid}">–</b><span><span id="md-su-${sid}"></span> → ${outTxt}</span></div>
      <span class="md-zr__chev">⌄</span>
    </div>
    <div class="md-sr__det">
      <div><div class="md-zr__t">Название</div><input type="text" ${a} data-f="name" value="${escapeHtml(s.name)}" /></div>
      <div><div class="md-zr__t">Источники</div><div class="md-sr__chips">${src}</div></div>
      ${ord}
      ${warn}
      <div class="md-sr__g3">
        ${s.rule === 'value' ? `<div class="md-sr__gate"><div class="md-zr__t">Значение</div><div class="md-sr__fmt">${seg('sk-' + sid, MD_SC_SCALES, mdScScale(s), 'scale')}<span class="net-hint" id="md-sk-${sid}">${mdScScaleHint(s)}</span></div></div>`
          : mdScIsKiln(s, cams) ? '<div class="md-sr__gate"><div class="md-zr__t">Значение</div><span class="net-hint">код текущего этапа цикла, коды задаются в вычислении · нет данных → 0</span></div>'
          : `<div><div class="md-zr__t">Что считать</div>${seg('sg-' + sid, MD_SC_SIGNALS, s.signal || 'move', 'signal', whySignal)}</div>
        <div><div class="md-zr__t">Правило</div>${seg('rl-' + sid, MD_SC_RULES, s.rule, 'rule', whyRule)}</div>`}
        <div><div class="md-zr__t">Выход</div><div class="md-out"><select ${a} data-f="okind">${mdSel([['', 'не писать'], ['holding', 'регистр']].concat(noCoil ? [] : [['coil', 'coil']]), s.out ? s.out.kind : '')}</select>
          <input type="number" min="0" max="65535" ${a} data-f="oaddr" value="${s.out ? s.out.address : 0}" title="Адрес" /></div></div>
      </div>
      ${mdScRecipientsHtml(s, a, sid, noCoil)}
      <div class="md-sr__foot"><span class="net-hint" id="md-ss-${sid}"></span><button type="button" class="btn-secondary md-x md-sr__del" ${a} data-f="del" title="Удалить сценарий">удалить сценарий</button></div>
    </div>
  </div>`;
}

function mdOnPlc(t) {
  const f = t.dataset.f;
  const m = pbPlc(Number(t.dataset.plc) || 1);
  if (!m) return;
  mdEdit(() => {
    if (f === 'enable' || f === 'multi_write') m[f] = t.checked;
    else if (f === 'host') m.host = t.value.trim();
    else if (f === 'write_period_s') m.write_period_s = parseFloat(t.value) || 1;
    else m[f] = parseInt(t.value, 10) || (f === 'port' ? 502 : 0);
  }, true);
}

function mdOnScenario(t) {
  const f = t.dataset.f;
  const list = (MV.cfg.scenarios = MV.cfg.scenarios || []);
  if (f === 'add') {
    let n = 1;
    while (list.some((s) => s.id === 's' + n)) n += 1;
    MD.open['sc-s' + n] = true;
    mdEdit(() => list.push({ id: 's' + n, name: 'Сценарий ' + n, rule: 'or', signal: 'move', sources: [], out: { kind: 'holding', address: 0 } }), true);
    return;
  }
  const s = list[Number(t.dataset.i)];
  if (!s) return;
  if (f === 'del') {
    if (!confirm('Удалить сценарий «' + s.name + '»?')) return;
    mdEdit(() => list.splice(Number(t.dataset.i), 1), true);
    return;
  }
  if (f === 'up' || f === 'dn') {            // порядок источников: j=0 — низ; кнопки 'up'/'dn' двигают на j-1/j+1 (у уровня ▲ вызывает 'dn')
    const j = Number(t.dataset.j), k = f === 'up' ? j - 1 : j + 1;
    if (k < 0 || k >= s.sources.length) return;
    mdEdit(() => { [s.sources[j], s.sources[k]] = [s.sources[k], s.sources[j]]; }, true);
    return;
  }
  if (f === 'rmsrc') {                       // пустое место убирает только человек: следующие окна при этом сдвигаются
    const j = Number(t.dataset.j), x = s.sources[j];
    if (!x || !x.gone) return;
    const last = s.sources.length - 1;
    const reg = (k) => (s.out.kind === 'coil' ? 'coil ' : 'регистр ') + (s.out.address + k);
    let what = j === last ? 'Это последнее место, остальные не сдвинутся.' : 'Номера окон выше уменьшатся на один — уровень в ПЛК будет считаться по-новому.';
    if (s.rule === 'each' && s.out) {
      what = (j === last ? 'Это последнее место, остальные адреса не сдвинутся.'
        : `СЛЕДУЮЩИЕ ОКНА СДВИНУТСЯ на один адрес вниз (${reg(j + 1)} и дальше): проверьте программу ПЛК.`)
        + `\nВ ${reg(last)} сценарий писать перестанет — там останется последнее записанное значение.`;
    } else if (s.rule === 'each') what = j === last ? 'Это последнее место, остальные не сдвинутся.' : 'Следующие окна сдвинутся на одно место вниз.';
    if (!confirm('Убрать пустое место из сценария «' + s.name + '»?\n' + what)) return;
    mdEdit(() => { s.sources.splice(j, 1); }, true);
    return;
  }
  if (f && f[0] === 'x') {                   // получатели «+» (outs_extra)
    if (f === 'xadd') {
      mdEdit(() => { (s.outs_extra = s.outs_extra || []).push({ kind: 'holding', address: s.out ? s.out.address : 0 }); }, true);
      return;
    }
    const j = Number(t.dataset.j), x = (s.outs_extra || [])[j];
    if (!x) return;
    const num = (v, d) => { const n = parseInt(v, 10); return Number.isNaN(n) ? d : n; };
    mdEdit(() => {
      if (f === 'xdel') { s.outs_extra.splice(j, 1); if (!s.outs_extra.length) delete s.outs_extra; }
      else if (f === 'xkind') x.kind = t.value;
      else if (f === 'xaddr') x.address = Math.max(0, num(t.value, 0));
      else if (f === 'xplc') {
        delete x.plc;
        delete x.modbus;
        if (t.value === 'own') x.modbus = { host: '', port: 502, device_id: 1 };
        else if (t.value) x.plc = Number(t.value.slice(1));
      } else if (x.modbus) {
        if (f === 'xhost') x.modbus.host = t.value.trim();
        else if (f === 'xport') x.modbus.port = num(t.value, null);
        else if (f === 'xunit') x.modbus.device_id = num(t.value, null);
      }
    }, f === 'xdel' || f === 'xplc' || f === 'xkind');
    return;
  }
  // уровнемер — число: он в сценарии один (rule value); выбрали обычное окно — уровнемер уходит из источников
  const srcKey =(x) => (x.gone ? '' : mdScSrcKey(x));
  const gauges = new Set(mdSourceOptions().filter((o) => o.gauge).map((o) => o.key));
  // у уровнемера сценарий создаётся без регистра — после выбора регистра шапка строки («→ рег. N») должна обновиться сразу
  // (пока выход «не писать», по вводу адреса не перерисовываем — набранный адрес не должен пропасть)
  const kilns = new Set(mdSourceOptions().filter((o) => o.kiln).map((o) => o.key));
  // уход из «Уровня» / «Отдельно» выбрасывает пустые места; уровнемер и этапы печи берутся одни и вытесняют весь список — спрашиваем
  const keeps = t.value === 'level' || t.value === 'each';
  if (f === 'rule' && !keeps && mdScGone(s) && !confirm('В этом правиле пустые места не хранятся: они уйдут из «' + s.name + '», и при возврате к «Отдельно» следующие окна окажутся на других адресах. Продолжить?')) {
    MD.key = ''; renderMotionDock();
    return;
  }
  if (f === 'src' && t.checked && (gauges.has(t.value) || kilns.has(t.value)) && mdScOrdered(s) && s.sources.length
    && !confirm((gauges.has(t.value) ? 'Уровнемер' : 'Этапы цикла') + ' берётся в сценарии один: остальные источники уйдут из «' + s.name + '», правило сменится, их регистры перестанут обновляться. Продолжить?')) {
    t.checked = false;
    return;
  }
  // сняли галочку в «Отдельно» / «Уровне»: окна после него переезжают на другое место — один клик не должен молча менять адреса в ПЛК
  if (f === 'src' && !t.checked && s.out && (s.rule === 'level' || s.rule === 'each')) {
    const j = s.sources.findIndex((x) => srcKey(x) === t.value), last = s.sources.length - 1;
    const reg = (k) => (s.out.kind === 'coil' ? 'coil ' : 'регистр ') + (s.out.address + k);
    const what = s.rule === 'each'
      ? (j < last ? `СЛЕДУЮЩИЕ ОКНА СДВИНУТСЯ на один адрес вниз (${reg(j + 1)} и дальше): проверьте программу ПЛК.\n` : '')
        + `В ${reg(last)} сценарий писать перестанет — там останется последнее записанное значение.`
      : (j < last ? 'Номера окон выше уменьшатся на один — уровень в ПЛК будет считаться по-новому.' : '');
    if (j >= 0 && what && !confirm('Убрать окно из сценария «' + s.name + '»?\n' + what)) { t.checked = true; return; }
  }
  const redraw = (f === 'src' && (gauges.has(t.value) || kilns.has(t.value) || s.sources.some((x) => kilns.has(srcKey(x))) || s.rule === 'value'))
    || (f === 'oaddr' && !!s.out && (s.rule === 'value' || s.rule === 'each'));         // адреса видны в шапке строки и в порядке записи
  const typed = f === 'okind' ? parseInt((t.parentElement.querySelector('input[data-f="oaddr"]') || {}).value, 10) || 0 : 0;   // адрес, набранный до выбора выхода
  // порядок источников, сводка и доступные варианты зависят от правила, сигнала, выхода и списка источников — перерисовываем; адрес,
  // набранный при выходе «не писать», переносим в новое поле: он не должен пропасть
  const reorder = f === 'rule' || f === 'signal' || f === 'src' || f === 'okind';
  const addrSel = `#mdBody input[data-f="oaddr"][data-i="${t.dataset.i}"]`;
  const idleAddr = reorder ? (document.querySelector(addrSel) || {}).value : undefined;
  mdEdit(() => {
    if (f === 'name') s.name = t.value;
    else if (f === 'rule') { s.rule = t.value; if (!keeps) s.sources = mdScLive(s); }
    else if (f === 'signal') s.signal = t.value;
    else if (f === 'scale') s.scale = Number(t.value);
    else if (f === 'okind') s.out = mdKeepPlc(s.out, t.value ? { kind: t.value, address: (s.out && s.out.address) || typed } : null);
    else if (f === 'oaddr') { if (s.out) s.out.address = parseInt(t.value, 10) || 0; }
    else if (f === 'src') {
      const isGrp = t.value.startsWith('g:');
      const [camera, id] = (isGrp ? t.value.slice(2) : t.value).split('/');
      s.sources = s.sources.filter((x) => srcKey(x) !== t.value);       // пустые места галочка не трогает — их убирают крестиком
      if (t.checked) s.sources.push(isGrp ? { camera, group: id } : { camera, zone: id });
      if (t.checked && gauges.has(t.value)) {
        s.sources = [{ camera, zone: id }];
        s.rule = 'value';
        if (s.signal === 'state') s.signal = 'move';
        if (s.out && s.out.kind !== 'holding') s.out = null;
      } else if (t.checked && kilns.has(t.value)) {          // этапы цикла — число: один источник, значение как есть
        s.sources = [{ camera, group: id }];
        s.rule = 'sum';
        s.signal = 'move';
        if (s.out && s.out.kind !== 'holding') s.out = null;
      } else if (t.checked && s.sources.some((x) => kilns.has(srcKey(x)))) {
        s.sources = s.sources.filter((x) => !kilns.has(srcKey(x)));   // выбрали другое вместо этапов печи
        s.rule = 'or';
      } else if (t.checked && s.rule === 'value') {
        // выбрали обычное окно вместо уровнемера. Просто сняли галочку с него — правило остаётся value: пустой сценарий
        // пишет −1 «нет данных», а не 0 (0 — настоящие «0 %»)
        s.sources = s.sources.filter((x) => !gauges.has(srcKey(x)));
        s.rule = 'or';
      }
    }
    // уровнемер, номер уровня, этапы печи и «Состояние» пишутся только в регистр — у остальных получателей тоже
    if (s.outs_extra && (s.rule === 'value' || s.rule === 'level' || s.signal === 'state' || mdScIsKiln(s, mdCfgCams()))) s.outs_extra.forEach((x) => { x.kind = 'holding'; });
  }, redraw || reorder);
  if (idleAddr !== undefined && !s.out) { const inp = document.querySelector(addrSel); if (inp) inp.value = idleAddr; }
  if (f === 'scale') {        // без перерисовки: адрес, набранный до выбора «регистр», не должен пропасть
    mdEl('md-sk-' + s.id).textContent = mdScScaleHint(s);
    mdEl('md-sr-' + s.id).querySelector('.md-sr__sum').innerHTML = mdScenarioSummary(s, mdCfgCams());
  }
}

function mdBindPlc() {
  pbBind(mdEl('mdBody'));
}

// ---------- группы зон (ниже сценариев; по всем камерам) ----------
const MD_GROUP_TYPES = { sum: 'сумма зон', monotonic: 'уровень снизу вверх', worktimer: 'наработка за окно', mirror: 'синхронность валов', level: 'уровень жидкости', kiln: 'этапы цикла', kiln_sound: 'этапы по звуку' };
// этапы печи по картинке и по звуку: оба — число-код этапа
const mdIsKilnType = (t) => t === 'kiln' || t === 'kiln_sound';
const MD_SOUND_STAGES = [['wait', 'Ожидание', 0], ['drop', 'Сброс', 1], ['load', 'Засыпка', 2], ['stall', 'Нет загрузки', 3]];
const mdSoundCodes = (g) => MD_SOUND_STAGES.map(([k, t, d]) => t.toLowerCase() + ' ' + mdKilnCode(g, k, d)).join(' · ');
// этапы печи: [ключ этапа, подпись, код в ПЛК по умолчанию]
const MD_KILN_STAGES = [['wait_drop', 'Ждём сброс', 0], ['drop', 'Сброс', 1], ['wait_load', 'Ждём засыпку', 0], ['load', 'Засыпка', 2], ['wait_rot', 'Ждём прокрутку', 0], ['rot', 'Прокрутка', 3]];
const mdKilnCode = (g, k, d) => (g.codes && g.codes[k] != null ? g.codes[k] : d);
const mdKilnTime = (s) => (s < 60 ? s + ' с' : Math.floor(s / 60) + ' мин ' + (s % 60) + ' с');
function mdGroupRowHtml(cam, g, i) {
  const a = `data-md="g" data-cam="${escapeHtml(cam.id)}" data-i="${i}"`;
  const k = escapeHtml(cam.id + '-' + g.id);
  const names = (g.type === 'monotonic' && g.order ? g.order : g.zones).map((id) => { const z = cam.zones.find((q) => q.id === id); return `<span class="md-sr__tag">${escapeHtml(z ? z.name : id)}</span>`; }).join('');
  const legacy = g.out ? ({ holding: 'регистр', bits: 'биты в регистр', coils: 'coil на зону' }[g.out.kind] + ' @' + g.out.address) : '';
  const open = MD.open['gr-' + k];
  const det = [];
  if (g.type === 'worktimer') det.push(`окно ${g.window_s} с · шкала ${g.scale} · мин. зон ${g.min_active}`);
  if (g.type === 'monotonic') det.push('окна перечислены снизу вверх; порядок меняется в «Изменить»');
  if (g.type === 'kiln') {
    det.push(`потемнение при сбросе от ${g.drop_pct} % · засыпка до ${g.load_max_s} с · прокрутку ждём ${g.rot_wait_s} с`);
    det.push(`<span>в ПЛК: ${MD_KILN_STAGES.map(([k, t, d]) => t.toLowerCase() + ' ' + mdKilnCode(g, k, d)).join(' · ')}</span>`);
    det.push(`<span id="md-gi-${k}"></span>`);
  }
  if (g.type === 'kiln_sound') {
    det.push(`порог ${g.threshold_db} дБ над фоном · в ПЛК: ${mdSoundCodes(g)}`);
    det.push(`<span id="md-gi-${k}"></span>`);
  }
  if (legacy) det.push(`<span title="Прямой вывод группы больше не настраивается: пишите в ПЛК через сценарий. Старый вывод продолжает работать, пока его не перенесёте.">ПЛК (старый вывод): ${legacy}</span>${g.out.kind === 'holding' ? `<button type="button" class="btn-secondary md-x" ${a} data-f="tosc" title="Создать сценарий с этим выходом и убрать вывод у группы">перенести в сценарий</button>` : ''}`);
  return `<div class="md-sr${open ? ' is-open' : ''}" id="md-gr-${k}" data-st="i">
    <div class="md-sr__head" data-zt="gr-${k}" title="Нажмите, чтобы раскрыть">
      <span class="md-zr__bar"></span>
      <div class="md-sr__nm"><b>${escapeHtml(g.name)}</b><div class="md-sr__sum"><span>${MD_GROUP_TYPES[g.type] || g.type}</span><span class="md-dim">${escapeHtml(cam.name)}</span>${names}</div></div>
      <div class="md-sr__val"><b id="md-gv-${k}">–</b><span id="md-gs-${k}">${legacy ? 'вывод: ' + legacy : mdIsKilnType(g.type) ? 'этап' : 'без вывода'}</span></div>
      <span class="md-zr__chev">⌄</span>
    </div>
    <div class="md-sr__det">
      ${g.type === 'kiln_sound' ? `<canvas class="md-snd" id="md-snd-${k}" height="90" title="Уровень звука 2–8 кГц над фоном за последние 3 минуты. Пунктир — порог: всё, что выше, считается событием"></canvas>` : ''}
      ${det.length ? `<div class="md-sr__foot">${det.join('')}</div>` : ''}
      <div class="md-sr__foot">${g.type === 'mirror' ? '' : `<button type="button" class="btn-secondary md-x" ${a} data-f="edit">Изменить</button>`}<button type="button" class="btn-secondary md-x md-sr__del" ${a} data-f="del" title="Удалить вычисление">удалить</button></div>
    </div>
  </div>`;
}

function mdGroupsSectionHtml() {
  const rows = [];
  mdCfgCams().forEach((cam) => (cam.groups || []).forEach((g, i) => { if (g.type !== 'level') rows.push(mdGroupRowHtml(cam, g, i)); }));   // «уровень» — на своей вкладке
  const list = rows.length ? `<div class="md-sbox">${rows.join('')}</div>` : '<p class="net-hint">Вычислений нет. Вычисление складывает окна одной камеры: сумма — сколько активно, уровень снизу вверх — шахта, наработка за окно — доля времени в % (лента), этапы цикла — сброс, засыпка, прокрутка по кругу. Результат берёт сценарий и пишет в ПЛК. Зоны из РАЗНЫХ камер объединяйте в сценарии выше.</p>';
  return `<div class="md-groups"><h3 class="md-h md-h--row md-h--sec"><button type="button" class="md-add" data-md="g" data-f="add" title="Добавить вычисление" aria-label="Добавить вычисление">+</button>Вычисления <span class="md-dim">считают окна одной камеры; результат берёт сценарий</span></h3>${list}<div id="mdGrpEd">${MD.editGrp ? mdGroupEditorHtml() : ''}</div></div>`;
}

function mdGeZonesHtml(cam, g) {
  const zs = cam.zones.filter((z) => z.type !== 'level' && z.type !== 'clarity' && !ggIs(z));
  if (!zs.length) return '<span class="net-hint">у камеры нет зон</span>';
  return zs.map((z) => `<label class="md-chk"><input type="checkbox" value="${escapeHtml(z.id)}"${g.zones.includes(z.id) ? ' checked' : ''} />${escapeHtml(z.name)}</label>`).join('');
}

// у «уровня» список рисуем сверху вниз от верха шахты: порядок записи (j=0 — низ) не меняется, только показ
const mdScRev = (s, rows) => (s.rule === 'level' ? rows.slice().reverse() : rows);

// порядок зон «снизу вверх» для вычисления monotonic: на экране верх сверху: ▲▼ у каждой выбранной зоны
function mdGeOrderHtml(cam, order) {
  const n = (order || []).length;
  if (!n) return '<span class="net-hint">выберите зоны</span>';
  return order.map((id, j) => {
    const z = cam.zones.find((q) => q.id === id);
    return `<div class="md-ord__row"><b>${j + 1}</b><span>${escapeHtml(z ? z.name : id)}</span><i>${j === 0 ? 'низ' : j === n - 1 ? 'верх' : ''}</i>` +
      `<button type="button" class="btn-secondary md-x" data-md="g" data-f="odn" data-j="${j}"${j === n - 1 ? ' disabled' : ''} title="Выше по шахте">▲</button><button type="button" class="btn-secondary md-x" data-md="g" data-f="oup" data-j="${j}"${j === 0 ? ' disabled' : ''} title="Ниже по шахте">▼</button></div>`;
  }).reverse().join('');
}

// выбор зон поменялся: порядок сохраняем для оставшихся, новые — в конец
function mdGeSyncOrder() {
  const e = MD.editGrp, cam = e && mvCam(e.cam), box = mdEl('geOrder');
  if (!cam || !box) return;
  const ids = [...document.querySelectorAll('#mdGe #geZones input[type=checkbox]:checked')].map((x) => x.value);
  e.order = (e.order || []).filter((id) => ids.includes(id)).concat(ids.filter((id) => !(e.order || []).includes(id)));
  box.innerHTML = mdGeOrderHtml(cam, e.order);
}

// редактируемое вычисление ищем по id, а не по номеру в списке: пока форма открыта, соседнее могут удалить
const mdGeIndex = (cam, e) => (e.gid ? (cam.groups || []).findIndex((q) => q.id === e.gid) : -1);

// набранное в редакторе переживает перерисовку панели (другая вкладка, изменился список камер или сценариев, связь с сервисом мигнула)
const mdGeField = (n) => n.id || (n.dataset.kiln ? 'kiln:' + n.dataset.kiln : n.dataset.snd ? 'snd:' + n.dataset.snd : n.closest('#geZones') ? 'zone:' + n.value : '');
function mdGeSave(n) {
  const e = MD.editGrp, k = mdGeField(n);
  if (e && k) (e.draft = e.draft || {})[k] = n.type === 'checkbox' ? n.checked : n.value;
}
function mdGeRestore() {
  const d = MD.editGrp && MD.editGrp.draft;
  if (!d) return;
  document.querySelectorAll('#mdGe input, #mdGe select').forEach((n) => {
    const k = mdGeField(n);
    if (!(k in d)) return;
    if (n.type === 'checkbox') n.checked = d[k]; else n.value = d[k];
  });
}

function mdGroupEditorHtml() {
  const e = MD.editGrp;
  const cam = e && mvCam(e.cam);
  if (!cam) return '';
  const idx = mdGeIndex(cam, e);
  if (e.gid && idx < 0) return '';
  const g = idx >= 0 ? cam.groups[idx] : { id: '', name: '', type: 'sum', zones: [], out: { kind: 'holding', address: 0 }, window_s: 60, min_active: 1, agg: 'any', scale: 100 };
  if (!e.order) e.order = (g.order && g.order.length ? g.order : g.zones).filter((id) => g.zones.includes(id));
  const camOpts = mdCfgCams().map((c) => [c.id, escapeHtml(c.name)]);       // этапам по звуку зоны не нужны — камера годится любая
  // сетка 2–3 колонки: подпись слева, поле справа; зоны, подсказка и кнопки — на всю ширину
  return `<div class="md-card md-ge" id="mdGe">
    ${mdField('Камера', `<select id="geCam"${e.gid ? ' disabled' : ''}>${mdSel(camOpts, cam.id)}</select>`)}
    ${mdField('Название', `<input type="text" id="geName" value="${escapeHtml(g.name)}" placeholder="Уровень шахты / Наработка" />`)}
    ${mdField('Тип', `<select id="geType">${mdSel([['sum', 'sum — сколько зон активно'], ['monotonic', 'monotonic — уровень снизу вверх'], ['worktimer', 'worktimer — наработка за окно'], ['kiln', 'этапы цикла — сброс, засыпка, прокрутка'], ['kiln_sound', 'этапы по звуку — сброс, засыпка']], g.type)}</select>`)}
    <label class="md-gt" data-for="kiln_sound" title="На сколько звук в полосе 2–8 кГц должен быть громче фона, чтобы это было событием"><span>Порог, дБ</span><input type="number" id="geSndThr" min="10" max="60" value="${g.threshold_db || 30}" /></label>
    <div class="md-gt md-ge__zones" data-for="kiln_sound"><span>Коды в ПЛК</span>${MD_SOUND_STAGES.map(([k, t, d]) => `<label class="md-code"><span>${t}</span><input type="number" min="0" max="65535" data-snd="${k}" value="${mdKilnCode(g, k, d)}" /></label>`).join('')}</div>
    <p class="net-hint md-gt md-ge__full" data-for="kiln_sound">Слушает звук этой камеры, картинка и зоны не нужны — работает и ночью. Первое громкое событие — сброс, следующее через 8–45 с — засыпка; прокрутку по звуку не слышно. Первые 30 с слушает фон. В ПЛК пишет сценарий с этим вычислением; нет звука — пишется 0.</p>
    <label class="md-gt" data-for="kiln" title="Насколько зона должна потемнеть после движения, чтобы это считалось сбросом"><span>Потемнение, %</span><input type="number" id="geDrop" min="1" max="60" value="${g.drop_pct || 12}" /></label>
    <label class="md-gt" data-for="kiln" title="Движение после сброса дольше этого — засыпка кончилась, идёт прокрутка"><span>Засыпка до, с</span><input type="number" id="geLoad" min="3" max="120" value="${g.load_max_s || 10}" /></label>
    <label class="md-gt" data-for="kiln" title="Сколько ждать прокрутку после засыпки; не началась — ждём следующий сброс"><span>Ждать прокрутку, с</span><input type="number" id="geRot" min="5" max="600" value="${g.rot_wait_s || 60}" /></label>
    <div class="md-gt md-ge__zones" data-for="kiln"><span>Коды в ПЛК</span>${MD_KILN_STAGES.map(([k, t, d]) => `<label class="md-code"><span>${t}</span><input type="number" min="0" max="65535" data-kiln="${k}" value="${mdKilnCode(g, k, d)}" /></label>`).join('')}</div>
    <p class="net-hint md-gt md-ge__full" data-for="kiln">Выберите зоны, в которых видно движение. У зон включите признак «яркость относительно фона»: по потемнению после движения виден сброс, пороги «есть / нет» для этого не нужны. В ПЛК пишет сценарий с этим вычислением; нет кадров — пишется 0.</p>
    <label class="md-gt" data-for="worktimer"><span>Окно, с</span><input type="number" id="geWin" min="1" value="${g.window_s || 60}" /></label>
    <label class="md-gt" data-for="worktimer" title="Минимум активных зон"><span>Мин. зон</span><input type="number" id="geMin" min="1" value="${g.min_active || 1}" /></label>
    <label class="md-gt" data-for="worktimer" title="100 = проценты; 1000 или 4095 — для аналогового выхода"><span>Шкала</span><input type="number" id="geScale" min="1" value="${g.scale || 100}" /></label>
    <label class="md-gt" data-for="worktimer"><span>Рабочая, если</span><select id="geAgg">${mdSel([['any', 'хоть один кадр активен'], ['majority', 'не меньше половины кадров'], ['all', 'все кадры активны'], ['fill', 'по наполнению ленты']], g.agg || 'any')}</select></label>
    <div class="md-ge__zones" id="geZonesRow"><span>Зоны</span><span class="md-ge__chk" id="geZones">${mdGeZonesHtml(cam, g)}</span></div>
    <div class="md-gt md-ge__full" data-for="monotonic"><div class="md-zr__t">Порядок: сверху — верх, снизу — низ (номер — порядок записи)</div><div class="md-ord" id="geOrder">${mdGeOrderHtml(cam, e.order)}</div></div>
    <div class="md-ge__btns"><button type="button" class="btn-primary" data-md="g" data-f="ok">Готово</button><button type="button" class="btn-secondary" data-md="g" data-f="cancel">Отмена</button></div></div>`;
}

function mdSyncGroupEditor() {
  const t = mdEl('geType');
  if (!t) return;
  document.querySelectorAll('#mdGe .md-gt').forEach((n) => { n.hidden = n.dataset.for !== t.value; });
  const zones = mdEl('geZonesRow');
  if (zones) zones.hidden = t.value === 'kiln_sound';
}

function mdOnGroup(t) {
  const f = t.dataset.f;
  if (f === 'add') {
    const { cam: focused } = mdCamera();
    const first = focused && focused.zones.length ? focused : mdCfgCams().find((c) => c.zones.length) || focused || mdCfgCams()[0];
    if (!first) { alert('Сначала включите КЗ хотя бы для одной камеры'); return; }
    MD.editGrp = { uid: ++MD.geSeq, cam: first.id, gid: '' };
    MD.key = '';
    renderMotionDock();
    return;
  }
  if (f === 'edit') {
    const g = ((mvCam(t.dataset.cam) || {}).groups || [])[Number(t.dataset.i)];
    if (!g) return;
    MD.editGrp = { uid: ++MD.geSeq, cam: t.dataset.cam, gid: g.id };
    MD.key = '';
    renderMotionDock();
    return;
  }
  if (f === 'cancel') { MD.editGrp = null; MD.key = ''; renderMotionDock(); return; }
  if (f === 'oup' || f === 'odn') {            // порядок зон в редакторе вычисления
    const e = MD.editGrp, cam0 = e && mvCam(e.cam), j = Number(t.dataset.j), k = f === 'oup' ? j - 1 : j + 1;
    if (!cam0 || !e.order || k < 0 || k >= e.order.length) return;
    [e.order[j], e.order[k]] = [e.order[k], e.order[j]];
    mdEl('geOrder').innerHTML = mdGeOrderHtml(cam0, e.order);
    return;
  }
  const cam = mvCam(f === 'ok' ? (MD.editGrp && MD.editGrp.cam) : t.dataset.cam);
  if (!cam) return;
  if (f === 'del') {
    const i = Number(t.dataset.i);
    if (!confirm('Удалить группу «' + cam.groups[i].name + '»?')) return;
    const gid = cam.groups[i].id;
    if (MD.editGrp && MD.editGrp.cam === cam.id && MD.editGrp.gid === gid) MD.editGrp = null;
    mdEdit(() => { cam.groups.splice(i, 1); mdScDropSources((x) => x.camera === cam.id && x.group === gid); }, true);
    return;
  }
  if (f === 'tosc') {          // старый вывод группы → сценарий с тем же регистром; у группы вывод снимаем
    const g = cam.groups[Number(t.dataset.i)];
    if (!g || !g.out || g.out.kind !== 'holding') return;
    const list = (MV.cfg.scenarios = MV.cfg.scenarios || []);
    let n = 1;
    while (list.some((x) => x.id === 's' + n)) n += 1;
    MD.open['sc-s' + n] = true;
    mdEdit(() => {
      const sc = { id: 's' + n, name: cam.name + ' · ' + g.name, rule: 'sum', signal: 'move', sources: [{ camera: cam.id, group: g.id }], out: { kind: 'holding', address: g.out.address } };
      if (cam.modbus) sc.modbus = { ...cam.modbus };      // у камеры был свой ПЛК — сценарий пишет туда же
      list.push(sc);
      g.out = null;
    }, true);
    return;
  }
  if (f === 'ok') {
    const type = mdEl('geType').value;
    const ids = type === 'kiln_sound' ? [] : [...document.querySelectorAll('#mdGe #geZones input[type=checkbox]:checked')].map((x) => x.value);
    if (!ids.length && type !== 'kiln_sound') { alert('Выберите хотя бы одну зону'); return; }
    const idx = mdGeIndex(cam, MD.editGrp);
    if (MD.editGrp.gid && idx < 0) { alert('Это вычисление уже удалено'); MD.editGrp = null; MD.key = ''; renderMotionDock(); return; }
    const old = idx >= 0 ? cam.groups[idx] : null;
    if (type === 'kiln_sound' && (cam.groups || []).some((q, n) => q.type === 'kiln_sound' && n !== idx)) { alert('У этой камеры вычисление «этапы по звуку» уже есть: звук у камеры один'); return; }
    const ng = { id: old ? old.id : '', name: mdEl('geName').value.trim() || 'Вычисление', type, zones: ids,
      out: old ? old.out : null };      // вывод в ПЛК у группы больше не правится: пишет сценарий; старый вывод сохраняем как был
    if (!ng.id) { let n = 1; while ((cam.groups || []).some((q) => q.id === 'g' + n)) n += 1; ng.id = 'g' + n; }
    if (type === 'monotonic') {
      const o = (MD.editGrp.order || []).filter((id) => ids.includes(id));
      ng.order = o.concat(cam.zones.map((z) => z.id).filter((id) => ids.includes(id) && !o.includes(id)));
    }
    if (type === 'kiln') {
      // сервис отклонит такой конфиг целиком — скажем об этом сразу, пока форма открыта
      const zs = cam.zones.filter((z) => ids.includes(z.id));
      if (zs.some((z) => z.type !== 'motion' || z.motion === false)) { alert('Для этапов цикла нужны зоны с движением: в зоне должно быть включено «движение»'); return; }
      if (!zs.some((z) => (z.fill_metric || 'off') !== 'off')) { alert('Включите хотя бы у одной зоны признак «вид окна» (лучше «яркость относительно фона») — по нему виден сброс'); return; }
      const num = (id, d) => { const v = parseFloat(mdEl(id).value); return Number.isFinite(v) ? v : d; };
      Object.assign(ng, { drop_pct: num('geDrop', 12), load_max_s: num('geLoad', 10), rot_wait_s: num('geRot', 60),
        // пустое поле — код по умолчанию, а не молчаливый ноль
        codes: Object.fromEntries([...document.querySelectorAll('#mdGe input[data-kiln]')].map((x) => {
          const v = parseInt(x.value, 10), d = MD_KILN_STAGES.find(([k]) => k === x.dataset.kiln)[2];
          return [x.dataset.kiln, Number.isFinite(v) ? v : d];
        })) });
      if (!old && !mdEl('geName').value.trim()) ng.name = 'Этапы цикла';
    }
    if (type === 'kiln_sound') {
      const thr = parseFloat(mdEl('geSndThr').value);
      Object.assign(ng, { stall_min: old && old.stall_min != null ? old.stall_min : 6,        // правится в колонке «Звук»
        threshold_db: Number.isFinite(thr) ? Math.min(60, Math.max(10, thr)) : 30,
        codes: Object.fromEntries([...document.querySelectorAll('#mdGe input[data-snd]')].map((x) => {
          const v = parseInt(x.value, 10), d = MD_SOUND_STAGES.find(([k]) => k === x.dataset.snd)[2];
          return [x.dataset.snd, Number.isFinite(v) ? v : d];
        })) });
      if (!old && !mdEl('geName').value.trim()) ng.name = 'Этапы по звуку';
    }
    if (type === 'worktimer') {
      if (mdEl('geAgg').value === 'fill' && cam.zones.some((z) => ids.includes(z.id) && z.type !== 'belt')) { alert('«По наполнению ленты» считается только по зонам-лентам'); return; }
      Object.assign(ng,{ window_s: parseInt(mdEl('geWin').value, 10) || 60, min_active: Math.min(ids.length, parseInt(mdEl('geMin').value, 10) || 1),
        agg: mdEl('geAgg').value, scale: parseInt(mdEl('geScale').value, 10) || 100 });
    }
    mdEdit(() => {
      cam.groups = cam.groups || [];
      if (idx >= 0) cam.groups[idx] = ng; else cam.groups.push(ng);
      MD.editGrp = null;
    }, true);
  }
}

// этапы по звуку: этап в шапке строки, счётчики, и график уровня за 3 минуты с линией порога
function mdPaintSound(k, g) {
  const s = mdEl('md-gs-' + k);
  if (s) s.textContent = g.stage ? g.stage_name + ' · ' + mdKilnTime(g.since_s) : g.stage_name;
  const info = mdEl('md-gi-' + k);
  if (info) {
    info.textContent = !g.stage ? (g.error || 'нет звука') : (g.level == null ? 'уровень: копится фон' : 'сейчас ' + Math.round(g.level) + ' дБ над фоном')
      + ' · сбросов ' + g.drops + ', засыпок ' + g.loads + (g.drop_ago_s == null ? '' : ' · последний сброс ' + mdKilnTime(g.drop_ago_s) + ' назад');
  }
  const cv = mdEl('md-snd-' + k);
  const w = cv ? cv.clientWidth : 0;
  if (!w) return;
  if (cv.width !== w) cv.width = w;
  const h = cv.height, x = cv.getContext('2d'), hi = Math.max(60, g.threshold + 15), lo = -10;
  const Y = (v) => h - 2 - ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * (h - 4);
  x.clearRect(0, 0, w, h);
  const data = g.series || [], n = 180, step = (w - 30) / (n - 1);
  x.fillStyle = '#94a3b8'; x.font = '10px sans-serif';
  x.fillText(Math.round(g.threshold) + ' дБ', 2, Y(g.threshold) - 3);
  x.setLineDash([5, 4]); x.strokeStyle = '#f87171'; x.lineWidth = 1;
  x.beginPath(); x.moveTo(30, Y(g.threshold)); x.lineTo(w, Y(g.threshold)); x.stroke();
  x.setLineDash([]);
  x.strokeStyle = '#6c7bff'; x.lineWidth = 1.5; x.beginPath();
  data.forEach((v, i) => { const px = w - (data.length - 1 - i) * step; if (i) x.lineTo(px, Y(v)); else x.moveTo(px, Y(v)); });
  x.stroke();
}

// ---------- живые значения ----------
// шкала порога: закрашено текущее значение, синие метки — off и on; между ними серая зона гистерезиса
function mdGauge(v, off, on, lo, hi, color) {
  const p = (x) => Math.max(0, Math.min(100, ((x - lo) / (hi - lo)) * 100)).toFixed(1);
  const [a, b] = off <= on ? [off, on] : [on, off];
  return `<svg viewBox="0 0 100 10" preserveAspectRatio="none"><rect x="0" y="3" width="100" height="4" rx="2" class="md-g-bg"/><rect x="${p(a)}" y="3" width="${(p(b) - p(a)).toFixed(1)}" height="4" class="md-g-hy"/>` +
    `<rect x="0" y="3" width="${p(v)}" height="4" rx="2" style="fill:${color}"/><line x1="${p(a)}" x2="${p(a)}" y1="0" y2="10" class="md-g-m"/><line x1="${p(b)}" x2="${p(b)}" y1="0" y2="10" class="md-g-m"/></svg>`;
}

// строка окна: цвет и плашка состояния и шкалы порогов. С движением и яркостью: красный — пусто, жёлтый — стоит, зелёный — движется;
// только по яркости (motion=false): зелёный — есть, красный — нет, серый — нет кадров или пороги не заданы
const MD_ZSTATE = { 0: ['e', 'пусто'], 1: ['p', 'стоит'], 2: ['m', 'движется'] };
function mdPaintZoneRow(k, zc, zl, alive) {
  const row = mdEl('md-zr-' + k);
  if (!row) return;
  mdPaintColor(k, zc, zl, alive);
  mdPaintEmptyWarn(k, zl, alive);
  const bright = zc.motion === false;
  let st, txt;
  if (zc.sugar) [st, txt] = !alive || !zl.sugar ? ['i', 'нет данных'] : [zl.fill == null ? 'i' : zl.fill ? 'm' : 'e', mvPresence(zl)];
  else if (bright && zc.color && (zc.fill_metric || 'off') === 'off') [st, txt] = !alive ? ['i', 'нет данных'] : zl.color_bit ? ['m', 'цвет тот'] : ['e', 'не тот'];
  else if (bright) [st, txt] = !alive ? ['i', 'нет данных'] : zl.state == null ? ['i', 'не настроено'] : zl.state ? ['m', 'есть'] : ['e', 'нет'];
  else if (zl.state != null) [st, txt] = MD_ZSTATE[zl.state];
  else if (zl.bit) [st, txt] = ['m', 'движется'];
  else [st, txt] = ['i', 'стоит'];
  row.dataset.st = st;
  const pl = mdEl('md-zp-' + k);
  if (pl) pl.textContent = txt;
  const gm = mdEl('md-gm-' + k);
  if (gm) {
    const v = Number(zl.value) || 0;
    gm.innerHTML = mdGauge(v, zc.off, zc.on, 0, Math.max(zc.on * 2, v * 1.15, 0.5), zl.bit ? 'var(--success)' : 'var(--muted)');
  }
  const gf = mdEl('md-gf-' + k);
  if (gf && zc.sugar) {
    const pct = alive ? zl.sugar?.fill : null;
    gf.innerHTML = pct == null ? '' : mdGauge(pct, zc.fill_off, zc.fill_on, 0, 100, zl.fill ? 'var(--success)' : 'var(--muted)');
    mdEl('md-gfv-' + k).textContent = pct == null ? '–' : pct + '%';
  } else if (gf && zl.tex !== undefined) {
    const m = zc.fill_metric, v = Number(zl[m]) || 0;
    const [lo, hi] = m === 'rel' ? [0.4, 1.0] : m === 'lum' ? [0, 255] : [0, Math.max(zc.fill_on * 1.6, v * 1.2, 1)];
    gf.innerHTML = mdGauge(v, zc.fill_off, zc.fill_on, lo, hi, zl.fill ? (bright ? 'var(--success)' : 'var(--warning)') : bright && zl.fill == null ? 'var(--muted)' : 'var(--danger)');
    const gv = mdEl('md-gfv-' + k);
    if (gv) gv.textContent = m === 'lum' ? v.toFixed(0) : v.toFixed(2);
  }
}

function paintMotionDockLive() {
  if (!MV.dockOpen) return;
  const mode = mdMode();
  if (mode === 'none') return;
  if (MD.tab === 'shafts' && typeof mdPaintShafts === 'function') mdPaintShafts();
  if (typeof vrTick === 'function') vrTick();
  const { source, cam } = mdCamera();
  const pe = mdEl('mdPill');
  if (pe) {
    const [pill, cls] = mode === 'all' ? mdAllPill() : mdPill(MV.states[source.serial], cam && cam.enabled);
    pe.textContent = pill;
    pe.className = 'motion-dock__pill ' + cls;
  }
  const st0 = source && MV.states[source.serial];
  const rec = mdEl('mdRec');
  if (rec) {
    const on = !!(st0 && st0.recording);
    rec.textContent = on ? '■' : '●';
    rec.classList.toggle('is-rec', on);
    rec.title = on ? 'Остановить запись метрик в CSV' : 'Писать метрики каждого кадра в CSV (для калибровки порогов)';
  }
  const recAll = mdEl('mdRecAll');
  if (recAll && mode === 'all') {
    const n = mdCfgCams().filter((c) => c.enabled && (MV.states[c.id] || {}).recording).length;
    recAll.textContent = n ? '■ все (' + n + ')' : '● все';
    recAll.classList.toggle('is-rec', n > 0);
  }
  mdCfgCams().forEach((c) => {
    const st = MV.states[c.id];
    const res = st && st.result;
    mdLearnTick(c, res);
    mdBrightTick(c, res);
    mdColorLearnTick(c, res);
    if (MD.tab === 'zones') mdSndPaint(c);
    ((res && res.zones) || []).forEach((z) => {
      const bit = mdEl('md-zb-' + c.id + '-' + z.id);
      if (bit) { bit.textContent = z.bit; bit.classList.toggle('on', z.bit === 1); }
      const val = mdEl('md-zv-' + c.id + '-' + z.id);
      if (val) val.textContent = ggIs(z) ? ggValueText(z) : Number(z.value).toFixed(2);
      const fl = mdEl('md-zf-' + c.id + '-' + z.id);
      const zc = c.zones.find((q) => q.id === z.id);
      if (fl) fl.textContent = zc?.sugar ? (res.alive && z.sugar ? mvPresence(z) : 'Нет данных') : mdFillText(z);
      if (zc && zc.type === 'belt') blPaintLive(c, zc, z, !!res.alive);
      else if (zc && zc.type !== 'cycle') mdPaintZoneRow(c.id + '-' + z.id, zc, z, !!res.alive);
    });
    ((res && res.groups) || []).forEach((g) => {
      const b = mdEl('md-gv-' + c.id + '-' + g.id);
      if (b) { b.textContent = g.type === 'mirror' ? g.alarm : g.value; b.classList.toggle('on', g.type === 'mirror' ? g.alarm === 0 : g.value > 0); }
      const grow = mdEl('md-gr-' + c.id + '-' + g.id);
      // этапы печи: подсвечиваем, пока идёт сброс / засыпка / прокрутка (коды ожидания могут быть и не нулями)
      const busy = mdIsKilnType(g.type) && (g.bits || []).some(Boolean);
      if (grow) grow.dataset.st = g.type === 'mirror' ? (g.alarm ? 'e' : 'm') : (mdIsKilnType(g.type) ? busy : g.value > 0) ? 'm' : 'i';
      if (g.type === 'kiln_sound') mdPaintSound(c.id + '-' + g.id, g);
      if (g.type === 'kiln') {
        const s = mdEl('md-gs-' + c.id + '-' + g.id);
        if (s) s.textContent = g.stage ? g.stage_name + ' · ' + mdKilnTime(g.since_s) : g.stage_name;
        const info = mdEl('md-gi-' + c.id + '-' + g.id);
        if (info) info.textContent = 'сбросов с запуска: ' + g.cycles + (g.cycles ? ' · при последнем потемнело на ' + g.dark + ' %' : '');
      }
      if (g.type !== 'mirror') return;
      const k = c.id + '-' + g.id, ok = g.valid && g.delta != null;
      const v = mdEl('md-mxv-' + k);
      if (ok && !g.hold) mdLastDelta[k] = g.delta;
      const shown = ok ? (g.hold && mdLastDelta[k] != null ? mdLastDelta[k] : g.delta) : null;      // удержание: палку не видно, угол достроен — Δ с него не показываем
      if (v) {
        v.textContent = shown != null ? (shown > 0 ? '+' : '') + shown.toFixed(1) + '°' : '—';
        v.style.color = ok && g.alarm ? '#f87171' : '';
        v.style.opacity = ok && g.hold ? '.45' : '';
        v.title = ok && g.hold ? 'Палку не видно, угол достроен по скорости: показано последнее надёжное значение' : 'Отклонение от нормы, °';
      }
      const ab = mdEl('md-mxb-' + k);
      if (ab) { ab.textContent = g.alarm; ab.style.color = g.alarm ? '#f87171' : ''; }
      const ls = mdEl('md-mxl-' + k);
      if (ls) ls.textContent = g.learn ? (g.learn.ready ? 'учится · форма ±' + (g.learn.amp / 2).toFixed(1) + '°' : 'копит: ' + g.learn.bins + ' из 36 ячеек') : 'выключена';
      const s = mdEl('md-mxs-' + k);
      if (s) {                  // оба вала: красный и синий конец и направление каждого; ниже — отклонение Δ уже в заголовке карточки
        const rod = (zid, name) => { const z = (res.zones || []).find((q) => q.id === zid); return z && z.valid ? `<div>${escapeHtml(name)}: ${mdRodAnglesHtml(z)}</div>` : `<div>${escapeHtml(name)}: не видно</div>`; };
        const ids = ((c.groups || []).find((q) => q.id === g.id) || { zones: [] }).zones;
        s.innerHTML = ids.map((zid) => rod(zid, (c.zones.find((q) => q.id === zid) || { name: zid }).name)).join('');
      }
    });
  });
  // статус каждой камеры (заголовки зон и список камер в общем виде)
  state.cameras.filter((c) => c.kind === 'rtsp').forEach((c) => {
    const p = mdEl('md-cp-' + c.serial);
    if (!p) return;
    const [txt, cls] = mdPill(MV.states[c.serial], mvEnabled(c.serial));
    p.textContent = txt;
    p.className = 'motion-dock__pill ' + cls;
  });
  (MV.scen || []).forEach((s) => {
    const b = mdEl('md-sv-' + s.id);
    const sc = ((MV.cfg && MV.cfg.scenarios) || []).find((q) => q.id === s.id);
    const gauge = !!sc && sc.rule === 'value', none = gauge && ggNoData(s.value);
    // формат — из статуса, а не из конфига: число посчитано им; старый сервис поля не шлёт и пишет × 10
    const bits = s.bits || [];
    const each = !!sc && sc.rule === 'each';
    if (b) {
      b.textContent = gauge ? (none ? '−1' : s.scale === 1 ? s.value + ' %' : ggFmt(s.value / 10)) : each ? bits.join(' · ') || '–' : s.value;
      b.classList.toggle('md-sr__val--list', each);
    }
    const pulp = s.signal === 'pulp';
    const kiln = !!sc && mdScIsKiln(sc, mdCfgCams());
    const row = mdEl('md-sr-' + s.id);
    if (row) row.dataset.st = gauge ? (none ? 'i' : 'm') : (each ? bits.some(Boolean) : s.value > 0) ? (pulp ? 'p' : 'm') : 'i';
    const un = mdEl('md-su-' + s.id);
    if (un) un.textContent = gauge ? (none ? 'нет данных' : 'пишем ' + s.value) : kiln ? 'этап' : each ? 'по окнам' : sc && (sc.rule === 'sum' || sc.rule === 'level') ? 'из ' + bits.length : s.value > 0 ? 'да' : 'нет';
    const info = mdEl('md-ss-' + s.id);
    if (info) {
      // «Состояние» — не счёт «крутится N из M»; «Отдельно» пишет не сумму, а значение каждого окна по порядку
      const count = gauge || kiln || s.signal === 'state' ? '' : (pulp ? 'есть в ' : 'крутится ') + bits.filter(Boolean).length + ' из ' + bits.length + ' · ';
      const gone = sc ? mdScGone(sc) : 0;
      // статус записи по получателям: [0] — «Выход», дальше «+»; старый сервис списка не шлёт — тогда общий статус
      const o0 = (s.outs || [])[0] || s;
      info.textContent = count + 'пишем ' + (each ? bits.join(', ') || 'ничего' : s.value) + ' · ' + (gone ? 'нет источника: ' + gone + ' · ' : '') +
        (!s.plc ? 'запись в ПЛК выключена' : o0.ok === null ? 'ПЛК: ждёт' : o0.ok ? 'ПЛК: записано' : 'ПЛК: ошибка ' + (o0.error || ''));
    }
    (s.outs || []).forEach((o, k) => {
      const el = k ? mdEl('md-sx-' + s.id + '-' + k) : null;
      if (el) el.textContent = (o.target ? o.target + ' · ' : '') + (o.ok === null ? 'не пишется (связь выключена)' : o.ok ? 'записано' : 'ошибка ' + (o.error || ''));
    });
  });
  if (MD.tab === 'plc') pbPaintLive();
  // точка у каждой зоны в списке источников: зелёная — крутится, красная — стоит, серая — нет кадров
  mdCfgCams().forEach((c) => {
    const res = (MV.states[c.id] || {}).result;
    c.zones.forEach((zc) => {
      const dot = mdEl('md-sd-' + c.id + '-' + zc.id);
      if (!dot) return;
      const z = res && res.alive ? (res.zones || []).find((q) => q.id === zc.id) : null;
      dot.className = 'md-dot ' + (!z ? 'is-na' : z.bit ? 'is-on' : 'is-off');
    });
  });
  if (MD.tab === 'cams') {
    mdCfgCams().forEach((c) => {
      const p = mdEl('md-cr-' + c.id);
      if (!p) return;
      const [txt, cls] = mdPill(MV.states[c.id], c.enabled);
      p.textContent = txt;
      p.className = 'motion-dock__pill ' + cls;
      const pf = mdEl('md-perf-' + c.id);
      if (pf) pf.innerHTML = mdPerfHtml(c);
    });
  }
  if (MD.tab === 'level') mdLevelPaintLive();
  if (MD.tab === 'juice') jcPaintLive();
  if (MD.tab === 'zones') mdPaintZoneStats();
  if (MD.tab === 'zones') { shPrevPaint(); ggPrevPaint(); }      // превью цветов уровнемеров (только в раскрытом блоке)
  if (MD.tab === 'zones' && (MV.tick % 2 === 0)) mdDrawTrends();
}

// ---------- всплывающий кадр: на какой камере и где именно эта зона ----------
// Наведение на источник сценария — кадр этой камеры с подсвеченной зоной; на строку сценария — кадры всех его источников.
function mdPeekFrame(camId) {
  const hit = MD.peekFrames[camId];
  if (hit && Date.now() - hit.t < 3000) return hit.p;
  const p = fetch('/api/motion/snapshot?camera=' + encodeURIComponent(camId) + '&w=640')
    .then((r) => (r.ok ? r.blob() : null)).then((b) => (b ? createImageBitmap(b) : null)).catch(() => null);
  MD.peekFrames[camId] = { t: Date.now(), p };
  return p;
}

function mdPeekCanvas(cam, bmp, hotIds, width) {
  const cv = document.createElement('canvas');
  cv.width = width;
  cv.height = Math.round(width * bmp.height / bmp.width);
  const g = cv.getContext('2d');
  g.drawImage(bmp, 0, 0, cv.width, cv.height);
  const fs = cam.frame_size || [bmp.width, bmp.height];
  const sx = cv.width / fs[0], sy = cv.height / fs[1];
  g.font = '600 12px sans-serif';
  cam.zones.forEach((z) => {
    if (!z.points || z.points.length < 3) return;
    const hot = hotIds.includes(z.id);
    g.beginPath();
    z.points.forEach(([x, y], i) => (i ? g.lineTo(x * sx, y * sy) : g.moveTo(x * sx, y * sy)));
    g.closePath();
    if (hot) { g.fillStyle = 'rgba(250,204,21,.32)'; g.fill(); }
    g.lineWidth = hot ? 3 : 1;
    g.strokeStyle = hot ? '#facc15' : 'rgba(255,255,255,.4)';
    g.stroke();
    if (hot) {
      const [x, y] = z.points[0];
      g.fillStyle = '#facc15';
      g.fillText(z.name, Math.max(4, Math.min(cv.width - 60, x * sx)), Math.max(14, y * sy - 5));
    }
  });
  return cv;
}

async function mdPeekShow(items, ev) {
  const box = mdEl('mdPeek');
  if (!box) return;
  const byCam = new Map();
  items.forEach(({ camera, zone }) => { byCam.set(camera, (byCam.get(camera) || []).concat(zone)); });
  const key = MD.peekKey;
  box.hidden = false;
  box.textContent = 'загружаю кадр…';
  mdPeekMove(ev);
  const parts = await Promise.all([...byCam].map(async ([camId, zones]) => {
    const cam = mvCam(camId);
    const bmp = cam ? await mdPeekFrame(camId) : null;
    return { cam, bmp, zones };
  }));
  if (MD.peekKey !== key) return;            // пока грузилось, мышь ушла
  box.textContent = '';
  box.classList.toggle('is-multi', parts.length > 1);
  parts.forEach(({ cam, bmp, zones }) => {
    if (!cam) return;
    const fig = document.createElement('div');
    const names = zones.filter(Boolean).map((id) => { const z = cam.zones.find((q) => q.id === id); return z ? z.name : id; }).join(', ');
    const cap = document.createElement('div');
    cap.textContent = cam.name + (mdIp(cam.url) ? ' (' + mdIp(cam.url) + ')' : '') + (names ? ' · ' + names : '');
    fig.appendChild(cap);
    if (bmp) fig.appendChild(mdPeekCanvas(cam, bmp, zones, parts.length > 1 ? 300 : 440));
    else { const na = document.createElement('div'); na.className = 'md-dim'; na.textContent = 'кадра нет — камера не подключена'; fig.appendChild(na); }
    box.appendChild(fig);
  });
  mdPeekMove(ev);
}

function mdPeekMove(ev) {
  const box = mdEl('mdPeek');
  if (!box || box.hidden || !ev) return;
  const pad = 16;
  const x = Math.min(ev.clientX + pad, window.innerWidth - box.offsetWidth - 8);
  const y = Math.min(ev.clientY + pad, window.innerHeight - box.offsetHeight - 8);
  box.style.left = Math.max(8, x) + 'px';
  box.style.top = Math.max(8, y) + 'px';
}

function mdPeekHide() {
  MD.peekKey = '';
  const box = mdEl('mdPeek');
  if (box) box.hidden = true;
}

function mdBindPeek(body) {
  const box = document.createElement('div');
  box.id = 'mdPeek';
  box.className = 'mv-peek';
  box.hidden = true;
  document.body.appendChild(box);
  const SEL = '[data-peek],[data-peek-scn],[data-peek-cam]';
  const target = (e) => (e.target.closest ? e.target.closest(SEL) : null);
  body?.addEventListener('mouseover', (e) => {
    const t = target(e);
    if (!t) return;
    let key, items;
    if (t.dataset.peek) {
      const [camera, zone] = t.dataset.peek.split('/');
      key = t.dataset.peek;
      items = [{ camera, zone }];
    } else if (t.dataset.peekCam) {
      const cam = mvCam(t.dataset.peekCam);
      key = 'cam' + t.dataset.peekCam;
      items = cam ? (cam.zones.length ? cam.zones.map((z) => ({ camera: cam.id, zone: z.id })) : [{ camera: cam.id, zone: '' }]) : [];
      if (!items.length) return;
    } else {
      const s = ((MV.cfg && MV.cfg.scenarios) || [])[Number(t.dataset.peekScn)];
      key = 'scn' + t.dataset.peekScn;
      items = s ? mdScLive(s).flatMap((x) => {       // источник-группа — показываем её окна
        if (!x.group) return [x];
        const g = ((mvCam(x.camera) || {}).groups || []).find((q) => q.id === x.group);
        return g ? g.zones.map((z) => ({ camera: x.camera, zone: z })) : [];
      }) : [];
      if (!items.length) return;
    }
    if (key === MD.peekKey) return;
    MD.peekKey = key;
    mdPeekShow(items, e);
  });
  body?.addEventListener('mousemove', (e) => { if (MD.peekKey) mdPeekMove(e); });
  body?.addEventListener('mouseout', (e) => {
    const to = e.relatedTarget && e.relatedTarget.closest ? e.relatedTarget.closest(SEL) : null;
    if (!to || to !== target(e)) mdPeekHide();
  });
  body?.addEventListener('click', mdPeekHide);
}

// ---------- включение КЗ и запись CSV ----------
async function mdSetEnabled(serial, want, onFail) {
  if (mvReadOnly()) { if (onFail) onFail(); return; }
  const src = getSource(serial);
  const r = await mvJson('/api/motion/vision', { serial, enabled: want, name: src ? src.label : serial, url: (src && src.connection && src.connection.url) || '' });
  if (r && r.error) { alert('КЗ: ' + r.error); if (onFail) onFail(); return; }
  if (r && r.cameras) MV.cfg = r;
  log.info('КЗ: анализ движения ' + (want ? 'включён' : 'выключен'), { serial });
  MD.key = '';
  renderMotionDock();
  drawAllMotionTiles();
}

async function mdOnRec() {
  const { source } = mdCamera();
  if (!source) return;
  const st = MV.states[source.serial];
  const r = await mvJson('/api/motion/record', { camera: source.serial, on: !(st && st.recording) });
  if (r && r.error) alert('Запись CSV: ' + r.error);
}

// запись СРАЗУ по всем камерам с КЗ: «● все» включает у всех (если у части уже идёт — досоздаёт остальным), «■ все» гасит всех
async function mdOnRecAll() {
  const on = mdCfgCams().filter((c) => c.enabled);
  const rec = on.filter((c) => (MV.states[c.id] || {}).recording).length;
  const r = await mvJson('/api/motion/record_all', { on: rec < on.length });
  if (r && r.error) alert('Запись CSV: ' + r.error);
}

// все записи одним архивом (CSV по камерам + summary.txt); через fetch, чтобы ошибку («записей нет») показать, а не скачать пустышку
async function mdOnRecZip() {
  const btn = mdEl('mdRecZip');
  if (btn.disabled) return;
  const label = btn.textContent;
  const eta = mdEl('mdZipEta');
  const start = performance.now();
  let active = true;
  let timer;
  btn.disabled = true;
  btn.innerHTML = '<svg viewBox="0 0 76 32" aria-hidden="true"><path d="M38 1.5H60a14.5 14.5 0 0 1 0 29H16a14.5 14.5 0 0 1 0-29Z" pathLength="100" stroke-dashoffset="100"/></svg><b>0%</b>';
  eta.hidden = false;
  eta.textContent = 'Подготовка…';
  function paint(p) {
    btn.querySelector('path').style.strokeDashoffset = 100 - p;
    btn.querySelector('b').textContent = p + '%';
    if (p === 100) eta.textContent = 'Готово';
    else if (p >= 2) {
      const secs = Math.max(1, Math.ceil((performance.now() - start) / 1000 * (100 - p) / p));
      eta.textContent = 'Осталось ≈ ' + mdFmtWin(secs);
    }
  }
  async function poll(job) {
    const state = await mvApi('/api/motion/records/progress?job=' + encodeURIComponent(job), { cache: 'no-store' });
    if (!active) return;
    if (Number.isFinite(state?.percent)) paint(Math.max(0, Math.min(99, state.percent)));
    timer = setTimeout(() => poll(job), 500);
  }
  try {
    const r = await fetch('/api/motion/records.zip', { cache: 'no-store' });
    if (!r.ok) { alert('Архив записей: ' + (await r.text())); return; }
    const job = r.headers.get('X-Archive-Job');
    if (job) poll(job);
    else eta.textContent = 'Сборка…';  // прежний Motion без показаний прогресса
    const m = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(await r.blob());
    active = false;
    clearTimeout(timer);
    a.download = m ? m[1] : 'motion_records.zip';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    paint(100);
    btn.classList.add('is-done');
    await new Promise((resolve) => setTimeout(resolve, 1400));
  } catch (e) {
    alert('Архив записей: загрузка прервалась. Повторите скачивание.');
  } finally {
    active = false;
    clearTimeout(timer);
    eta.hidden = true;
    btn.classList.remove('is-done');
    btn.textContent = label;
    btn.disabled = false;
  }
}

// ---------- инициализация ----------
// Измеряем текущую высоту до отмены перехода, чтобы быстрый повторный клик не давал скачка.
function mdResizeWindow(row, from) {
  if (!row || !from || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  row.getAnimations().forEach((a) => { if (a.id === 'md-resize') a.cancel(); });
  const to = row.offsetHeight;
  if (from !== to) row.animate([{ height: from + 'px', overflow: 'clip' }, { height: to + 'px', overflow: 'clip' }],
    { id: 'md-resize', duration: 210, easing: 'ease-out' });
}

function mdSetWindowOpen(row, open) {
  const height = row.matches('.md-window') ? row.offsetHeight : 0;
  row.classList.toggle('is-open', open);
  row.querySelector('button.md-zr__chev, .grid-gauge-expand')?.setAttribute('aria-expanded', String(open));
  mdResizeWindow(row, height);
}

function initMotionDock() {
  const tip = document.createElement('div');
  tip.id = 'mvTip';
  tip.className = 'mv-tip';
  tip.hidden = true;
  document.body.appendChild(tip);

  mdEl('mdSwitch')?.addEventListener('change', (e) => {
    const { source } = mdCamera();
    if (source) mdSetEnabled(source.serial, e.target.checked, () => { e.target.checked = !e.target.checked; });
  });
  // смена режима без перезагрузки (вход / выход / автовыход КИП): панель и рамки перестраиваются, окно разметки закрывается
  window.addEventListener('mvs-role', () => {
    if (mvReadOnly() && MD.mark && typeof closeMarkModal === 'function') closeMarkModal();
    MD.key = '';
    renderMotionDock();
    drawAllMotionTiles();
  });
  mdEl('mdAll')?.addEventListener('click', () => setFocus(-1));   // общий вид: фокус снимаем
  mdEl('mdClear')?.addEventListener('click', mdClearCamera);
  mdEl('mdMark')?.addEventListener('click', () => openMarkModal('zone'));
  mdEl('mdFlowLearn')?.addEventListener('click', openFlowLearning);
  mdEl('mdLead')?.addEventListener('click', mdOnLead);
  mdEl('mdRec')?.addEventListener('click', mdOnRec);
  mdEl('mdRecAll')?.addEventListener('click', mdOnRecAll);
  mdEl('mdRecZip')?.addEventListener('click', mdOnRecZip);
  mdEl('mdPulse')?.addEventListener('click', mdOnPulse);
  document.querySelectorAll('[data-md-tab]').forEach((b) => b.addEventListener('click', () => {
    MD.tab = b.dataset.mdTab;
    MD.key = '';
    renderMotionDock();
  }));

  const body = mdEl('mdBody');
  mdBindPeek(body);
  const dispatch = (t) => {
    const kind = t.dataset && t.dataset.md;
    if (!kind) return;
    if (mvReadOnly() && !t.matches(MD_RO_VIEW)) return;         // «Оператор»: запасная защита, если поле как-то оказалось живым
    const zone = t.closest('.md-window-tools')?.closest('.md-window');
    const height = zone?.offsetHeight;
    if (kind === 'z') { const cam = mvCam(t.dataset.cam); if (cam) mdOnZone(t, cam); }
    else if (kind === 'g') mdOnGroup(t);
    else if (kind === 'snd') { const cam = mvCam(t.dataset.cam); if (cam) mdOnSound(t, cam); }
    else if (kind === 'vis') mdOnVis(t);
    else if (kind === 'mg') { const cam = mvCam(t.dataset.cam); if (cam) mdOnMirror(t, cam); }
    else if (kind === 'c') { const cam = mvCam(t.dataset.cam); if (cam) mdOnCamera(t, cam); }
    else if (kind === 'p') mdOnPlc(t);
    else if (kind === 's') mdOnScenario(t);
    else if (kind === 'cm') mdOnCamRow(t);
    else if (kind === 'lv') mdOnLevel(t);
    else if (kind === 'sh') mdOnShafts(t);
    else if (kind === 'jc') jcOnEvent(t);
    else if (kind === 'shloss') mdOnShLoss(t);
    else if (kind === 'shac') mdOnShAc(t);
    else if (kind === 'shpick') mdOnShPick(t);
    else if (kind === 'cs') mdSetEnabled(t.dataset.serial, t.checked, () => { t.checked = !t.checked; });
    if (zone && !zone.isConnected) mdResizeWindow(mdEl(zone.id), height);
  };
  body?.addEventListener('change', (e) => { if (e.target.tagName !== 'BUTTON') dispatch(e.target); });
  body?.addEventListener('input', (e) => { if (e.target.dataset && (e.target.dataset.f === 'hsv' || e.target.dataset.f === 'hsvx' || e.target.dataset.f === 'hsvn') && typeof shOnSlide === 'function') shOnSlide(e.target); else if (e.target.dataset && e.target.dataset.f === 'ggtol') ggOnSlide(e.target); });
  body?.addEventListener('click', (e) => {
    const button = e.target.closest('button[data-md]');
    if (button) dispatch(button);
  });
  const geDraft = (e) => { if (e.target.closest && e.target.closest('#mdGe')) mdGeSave(e.target); };
  body?.addEventListener('input', geDraft);
  body?.addEventListener('change', geDraft);
  body?.addEventListener('change', (e) => {
    if (e.target.id === 'geType') mdSyncGroupEditor();
    if (e.target.closest && e.target.closest('#geZones')) mdGeSyncOrder();
    // другая камера в редакторе группы — перечитываем её зоны, не трогая остальные поля
    if (e.target.id === 'geCam' && MD.editGrp) {
      MD.editGrp.cam = e.target.value;
      MD.editGrp.order = [];
      Object.keys(MD.editGrp.draft || {}).filter((k) => k.startsWith('zone:')).forEach((k) => delete MD.editGrp.draft[k]);   // отметки зон прежней камеры
      const cam = mvCam(e.target.value);
      if (cam) { mdEl('geZones').innerHTML = mdGeZonesHtml(cam, { zones: [] }); mdGeSyncOrder(); }
    }
  });
  body?.addEventListener('click', (e) => {          // строка окна: нажали на шапку — раскрыли настройки
    const h = e.target.closest && e.target.closest('[data-zt]');
    if (!h || e.target.closest('label, input, select, button:not(.md-zr__chev), a, .md-help')) return;
    const row = h.parentElement, key = h.dataset.zt;
    const open = !row.classList.contains('is-open');
    mdSetWindowOpen(row, open);
    MD.open[key] = open;
    if (open || row.matches('.md-window')) mdDrawTrends();
    if (open) row.querySelectorAll('canvas[data-voicechart]').forEach(voiceDraw);
  });
  body?.addEventListener('change', (e) => {          // «подробно» — раскрыть / свернуть все строки
    if (e.target.id !== 'mdOpenAll') return;
    MD.openAll = e.target.checked;
    try { localStorage.setItem(MD_OPEN_KEY, MD.openAll ? '1' : '0'); } catch (err) { /* не критично */ }
    MD.open = {};
    body.querySelectorAll('.md-zr').forEach((r) => mdSetWindowOpen(r, MD.openAll));
    if (MD.openAll) body.querySelectorAll('canvas[data-voicechart]').forEach(voiceDraw);
    mdDrawTrends();
  });
  body?.addEventListener('wheel', mdOnWheel, { passive: false });
  if (body) mdBindGrips(body);                 // высота графиков в карточке зоны — тянем мышью (20-zone-bright.js)
  body?.addEventListener('mousemove', mdOnChartHover);
  body?.addEventListener('mouseleave', () => { const [tip, line] = mdTipEls(); tip.hidden = true; line.hidden = true; });
  body?.addEventListener('change', (e) => {
    if (e.target.id !== 'mdStatWin') return;
    MD.statWin = Number(e.target.value);
    MD.stats = {};
    try { localStorage.setItem(MD_STAT_KEY, String(MD.statWin)); } catch (err) { /* не критично */ }
    mdPaintZoneStats();
    mdLoadStats(true);
  });

  mkInit();                                       // окно разметки (28-mark.js)
  window.addEventListener('beforeunload', (e) => { if (MV.dirty) { e.preventDefault(); e.returnValue = ''; } });
}
