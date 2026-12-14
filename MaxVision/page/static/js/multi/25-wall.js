// ---------- общее окно камер ----------
// Ячейки живут в state.tiles, как и раньше; камер может быть больше, чем помещается на экране, — остальные прокруткой.
// У RTSP-камеры три режима (tile.view): 'live' — живой поток, 'shot' — картинка раз в 5 с, 'off' — только анализ.
// Живых потоков не больше четырёх: браузер держит не больше шести соединений с программой, и при восьми потоках она «замирала».
// «Расширить» и крупный просмотр — те же ячейки, переставленные в крупную область и галерею: потоки не переоткрываются.
const WALL = {
  counts: [1, 2, 4, 6, 8, 12, 16], maxLive: 4, period: 5000,
  big: [], over: null, overFocus: 0, overN: 1, pos: 'left', modes: {}, busy: false, timer: null, filled: false,
};
(() => {
  const saved = (typeof VIEW === 'object' && VIEW.wall) || {};
  if (saved.pos === 'bottom') WALL.pos = 'bottom';
  // после загрузки страницы живых потоков нет: выбор «Живая» и раскрытые крупно камеры действуют только до перезагрузки,
  // помним лишь «5 с» и «только анализ»
  if (saved.modes && typeof saved.modes === 'object') {
    WALL.modes = Object.fromEntries(Object.entries(saved.modes).filter(([, mode]) => mode !== 'live'));
  }
  if ([1, 2, 4].includes(saved.overN)) WALL.overN = saved.overN;
})();

function wallSave() {
  saveView({ wall: { pos: WALL.pos, modes: WALL.modes, overN: WALL.overN } });
}

const WALL_ARROWS = '<svg class="out" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 10l6-6M14 4h6v6M10 14l-6 6M4 14v6h6"/></svg>'
  + '<svg class="in" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 4l-6 6M14 4v6h6M4 20l6-6M4 14h6v6"/></svg>';
const WALL_LOUPE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>';

function wallSource(tile) {
  return tile && tile.serial ? getSource(tile.serial) : null;
}

// какие камеры сейчас раскрыты крупно: крупный просмотр поверх страницы важнее расширенных
const wallForced = () => WALL.over || WALL.big;
const wallIndex = (serial) => state.tiles.findIndex((t) => t.serial === serial);

// ячейки, которым положен живой поток: GigE (кадры идут только потоком), затем раскрытые крупно, затем выбранные «живая» — новые вперёд
function wallLiveSet() {
  const live = new Set();
  state.tiles.forEach((t, i) => { if (t.connected && t.kind === 'gige') live.add(i); });
  const add = (i) => { if (live.size < WALL.maxLive && state.tiles[i]?.connected && state.tiles[i].kind === 'rtsp') live.add(i); };
  wallForced().forEach((serial) => add(wallIndex(serial)));
  state.tiles.map((t, i) => [t, i]).filter(([t]) => t.view === 'live')
    .sort((a, b) => (b[0].liveSince || 0) - (a[0].liveSince || 0)).forEach(([, i]) => add(i));
  return live;
}

// 'live' | 'shot' | 'off' — что ячейка показывает на самом деле (null — камеры нет или она отключена кнопкой)
function wallMode(tile) {
  const source = wallSource(tile);
  if (!source) return null;
  if (tile.connected && !tile.hidden) return 'live';
  if (source.kind !== 'rtsp' || tile.stopped) return null;
  if (tile.view === 'off' || (HOST_LOAD.analysisOnly && tile.view !== 'shot' && tile.view !== 'live')) return 'off';
  return 'shot';
}

// привести потоки в соответствие с режимами: кому живой — открыть, остальным — закрыть
function wallApply() {
  const live = wallLiveSet();
  state.tiles.forEach((tile, i) => {
    if (!tile.connected || tile.kind !== 'rtsp') return;
    const forced = wallForced().includes(tile.serial);
    // «Только анализ» открытую крупно камеру показывает: человек сам попросил на неё посмотреть
    setTileHidden(i, !live.has(i) || (tile.view === 'off' && !forced));
  });
  wallPaint();
}

function wallToast(text) {
  let box = document.getElementById('mwToast');
  if (!box) {
    box = document.createElement('div'); box.id = 'mwToast'; box.className = 'mw-toast'; box.setAttribute('role', 'status');
    document.body.appendChild(box);
  }
  box.textContent = text; box.classList.add('is-on');
  clearTimeout(box.timer); box.timer = setTimeout(() => box.classList.remove('is-on'), 2800);
}

function wallSetMode(index, mode) {
  const tile = state.tiles[index];
  const source = wallSource(tile);
  if (!source || source.kind !== 'rtsp') return;
  tile.view = mode;
  tile.stopped = false;
  WALL.modes[tile.serial] = mode;
  if (mode !== 'live') {                                   // «5 с» и «анализ» у раскрытой крупно камеры сворачивают её
    WALL.big = WALL.big.filter((s) => s !== tile.serial);
  } else {
    tile.liveSince = Date.now();
  }
  if (mode === 'live' && !tile.connected) startStream(index);
  if (mode === 'live') {
    const live = wallLiveSet();
    state.tiles.forEach((other, i) => {                    // пятая живая: самая давняя переходит на картинку раз в 5 с
      if (other.view !== 'live' || !other.connected || live.has(i)) return;
      if (wallForced().includes(other.serial)) return;
      other.view = 'shot'; WALL.modes[other.serial] = 'shot';
      wallToast(i === index ? 'Все четыре живых места заняты крупными камерами'
        : `Живых не больше четырёх: «${wallSource(other)?.label || other.serial}» переведена на кадр раз в 5 с`);
    });
  }
  wallSave();
  wallRender();
}

// что выбрать камере при подключении (кнопка, автостарт): картинку раз в 5 с; живую включает только человек
function wallOnConnect(tile, source) {
  tile.stopped = false;
  if (source.kind !== 'rtsp') return true;
  if (!source.saved) tile.view = 'live';                    // новую камеру показываем: в базу она попадает по первым кадрам
  else if (HOST_LOAD.analysisOnly && tile.view !== 'shot') tile.view = tile.view === 'live' ? 'live' : 'off';
  else if (!tile.view) tile.view = 'shot';
  if (tile.view === 'live') tile.liveSince = Date.now();
  return false;
}

// ---------- расстановка ячеек ----------
function wallRender() {
  renderGrid();
  wallApply();
}

function wallBox(grid, name) {
  let box = grid.querySelector(`:scope > .${name}`);
  if (!box) { box = document.createElement('div'); box.className = name; grid.appendChild(box); }
  return box;
}

// узлы переставляются, только если стоят не на месте: перенос не переоткрывает поток, но лишних переносов не делаем
function wallPut(box, nodes) {
  nodes.forEach((node, i) => { if (box.children[i] !== node) box.insertBefore(node, box.children[i] || null); });
  while (box.children.length > nodes.length) box.lastElementChild.remove();
}

function wallPlace(grid) {
  WALL.big = WALL.big.filter((s) => wallIndex(s) >= 0);
  const forced = wallForced().map(wallIndex).filter((i) => i >= 0);
  const wide = forced.length > 0;
  const count = state.layout;
  grid.className = `multi-grid multi-grid--${count}`;
  grid.classList.toggle('is-dense', !wide && count >= 12);
  grid.classList.toggle('is-scroll', !wide && state.tiles.length > count);
  grid.classList.toggle('is-wide', wide);
  grid.classList.toggle('is-over', !!WALL.over);
  grid.classList.toggle('is-bottom', wide && (!!WALL.over || WALL.pos === 'bottom'));
  if (!wide) {
    wallPut(grid, state.tiles.map((t) => t.el));
  } else {
    const stage = wallBox(grid, 'mw-stage');
    const gallery = wallBox(grid, 'mw-gallery');
    stage.dataset.n = forced.length;
    wallPut(stage, forced.map((i) => state.tiles[i].el));
    wallPut(gallery, state.tiles.filter((t, i) => t.serial && !forced.includes(i)).map((t) => t.el));
    wallPut(grid, [stage, gallery]);
    wallFitPair(stage);
  }
  const head = document.getElementById('mwWide');
  if (head) head.hidden = !WALL.big.length || !!WALL.over;
  const label = document.getElementById('mwWideCount');
  if (label) label.textContent = `${WALL.big.length} из 4`;
  document.querySelectorAll('#mwWide [data-pos]').forEach((b) => b.classList.toggle('is-active', b.dataset.pos === WALL.pos));
}

// две крупные: рядом или друг под другом — как картинка 16:9 выйдет больше
function wallFitPair(stage) {
  if (!stage || Number(stage.dataset.n) !== 2) { if (stage) delete stage.dataset.dir; return; }
  requestAnimationFrame(() => {
    const size = (w, h) => Math.min(w, (h * 16) / 9);
    const w = stage.clientWidth, h = stage.clientHeight;
    stage.dataset.dir = size(w, h / 2) > size(w / 2, h) ? 'rows' : 'cols';
    drawAllMotionTiles();
  });
}

// значки, ползунки и счётчики — по текущему состоянию
function wallPaint() {
  state.tiles.forEach((tile) => {
    const el = tile.el;
    if (!el) return;
    const source = wallSource(tile);
    const mode = wallMode(tile);
    el.dataset.mode = mode || '';
    const slider = el.querySelector('[data-tile-mode]');
    slider.hidden = !(source && source.kind === 'rtsp');
    slider.dataset.on = mode || '';
    slider.querySelectorAll('button').forEach((b) => b.classList.toggle('is-active', b.dataset.m === mode));
    wallSlide(slider);
    const big = WALL.big.includes(tile.serial) && !!tile.serial;
    const wide = el.querySelector('[data-tile-wide]');
    wide.hidden = !(source && source.kind === 'rtsp') || !!WALL.over;
    wide.setAttribute('aria-pressed', big);
    wide.title = big ? 'Свернуть в галерею' : 'Расширить (до четырёх камер)';
    wide.setAttribute('aria-label', wide.title);
    el.querySelector('[data-tile-loupe]').hidden = !source || !!WALL.over;
  });
  const live = wallLiveSet();
  const shown = state.tiles.filter((t, i) => live.has(i) && !t.hidden).length;
  document.querySelectorAll('#mwLiveDots i').forEach((d, i) => d.classList.toggle('is-on', i < shown));
  const n = document.getElementById('mwLiveN');
  if (n) n.textContent = shown;
  const count = document.getElementById('mwCount');
  if (count) count.textContent = state.layout;
  const less = document.getElementById('mwLess'), more = document.getElementById('mwMore');
  if (less) less.disabled = state.layout === WALL.counts[0];
  if (more) more.disabled = state.layout === WALL.counts[WALL.counts.length - 1];
}

// капля под выбранным режимом: ширина пунктов разная — берём по месту
function wallSlide(slider) {
  const b = slider.querySelector('button.is-active');
  const u = slider.querySelector('u');
  u.style.opacity = b ? '1' : '0';
  if (b && b.offsetWidth) { u.style.left = `${b.offsetLeft}px`; u.style.width = `${b.offsetWidth}px`; }
}

// все RTSP-камеры должны быть в окне: чего нет в ячейках — в пустые, не хватило — новые ячейки
function wallAutofill() {
  const used = new Set(state.tiles.map((t) => t.serial).filter(Boolean));
  let added = 0;
  state.cameras.filter((c) => c.kind === 'rtsp' && !used.has(c.serial)).forEach((cam) => {
    let tile = state.tiles.find((t) => !t.serial);
    if (!tile) { tile = newTile(); state.tiles.push(tile); }
    tile.serial = cam.serial; tile.kind = 'rtsp'; tile.view = WALL.modes[cam.serial] || null; tile.stopped = false;
    added += 1;
  });
  if (added) { wallRender(); saveMultiLayoutSoon(); }
}

// ---------- расширить ----------
// камеру, раскрытую крупно, подключаем; после сворачивания она вернётся к своему режиму
function wallEnsureConnected(index) {
  const tile = state.tiles[index];
  if (!tile || tile.connected || !wallSource(tile)) return;
  if (!tile.view) tile.view = 'shot';
  startStream(index);
}

function wallExpand(index) {
  const tile = state.tiles[index];
  if (!tile || !tile.serial) return;
  if (WALL.big.includes(tile.serial)) {
    WALL.big = WALL.big.filter((s) => s !== tile.serial);
  } else {
    if (WALL.big.length >= 4) { wallToast('Крупно — не больше четырёх камер. Сначала сверните одну'); return; }
    WALL.big.push(tile.serial);
    wallEnsureConnected(index);
    setFocus(index);
  }
  wallSave();
  wallRender();
}

function wallSwap(a, b) {
  if (a === b || !state.tiles[a] || !state.tiles[b]) return;
  const x = state.tiles[a], y = state.tiles[b];
  const i = WALL.big.indexOf(x.serial), j = WALL.big.indexOf(y.serial);
  if (i >= 0 && j >= 0) [WALL.big[i], WALL.big[j]] = [WALL.big[j], WALL.big[i]];
  else if (j >= 0 && x.serial) { WALL.big[j] = x.serial; wallEnsureConnected(a); }          // из галереи на крупную — заменить
  else if (i >= 0 && y.serial) { WALL.big[i] = y.serial; wallEnsureConnected(b); }
  else { state.tiles[a] = y; state.tiles[b] = x; }
  wallSave();
  wallRender();
  saveMultiLayoutSoon();
}

// ---------- крупный просмотр поверх страницы ----------
function wallOpenOver(index) {
  const assigned = state.tiles.filter((t) => t.serial).map((t) => t.serial);
  const first = state.tiles[index]?.serial || state.tiles[state.focused]?.serial || assigned[0];
  if (!first) { wallToast('Нет камер для просмотра'); return; }
  WALL.over = [...new Set([first, ...WALL.big, ...assigned])].slice(0, WALL.overN);
  WALL.overFocus = 0;
  const bar = document.getElementById('mwOverBar');
  const menu = document.getElementById('multiToolbar');
  if (menu && bar) {                                       // меню камеры переезжает в окно просмотра целиком — кнопки и их окошки те же
    wallOpenOver.home = menu.nextSibling;
    bar.querySelector('[data-over-menu]').appendChild(menu);
    bar.hidden = false;
  }
  document.body.classList.add('mw-is-over');
  WALL.over.forEach((s) => wallEnsureConnected(wallIndex(s)));
  setFocus(wallIndex(first));
  wallRender();
  wallOverButtons();
  requestAnimationFrame(() => document.documentElement.style.setProperty('--mw-over-top', `${bar?.offsetHeight || 78}px`));
}

function wallCloseOver() {
  if (!WALL.over) return;
  WALL.over = null;
  const bar = document.getElementById('mwOverBar');
  const menu = document.getElementById('multiToolbar');
  const shell = document.querySelector('.app-shell');
  if (menu && shell) shell.insertBefore(menu, wallOpenOver.home || null);
  if (bar) bar.hidden = true;
  document.body.classList.remove('mw-is-over');
  document.querySelectorAll('.multi-tile__screen').forEach(wallZoomReset);
  wallRender();
}

function wallOverButtons() {
  document.querySelectorAll('#mwOverBar [data-n]').forEach((b) => b.classList.toggle('is-active', Number(b.dataset.n) === WALL.overN));
}

function wallOverCount(n) {
  WALL.overN = n;
  const keep = WALL.over[WALL.overFocus] || WALL.over[0];
  const assigned = state.tiles.filter((t) => t.serial).map((t) => t.serial);
  WALL.over = [...new Set([keep, ...WALL.over, ...WALL.big, ...assigned])].slice(0, n);
  WALL.overFocus = 0;
  WALL.over.forEach((s) => wallEnsureConnected(wallIndex(s)));
  wallSave(); wallRender(); wallOverButtons();
}

// приближение в крупном просмотре — только картинка на экране, камеру не трогает
function wallZoomReset(screen) {
  screen._zoom = null;
  screen.querySelectorAll('img, canvas').forEach((n) => { n.style.transform = ''; n.style.transformOrigin = ''; });
}

function wallZoomApply(screen) {
  const z = screen._zoom;
  z.x = Math.min(0, Math.max(screen.clientWidth * (1 - z.k), z.x));
  z.y = Math.min(0, Math.max(screen.clientHeight * (1 - z.k), z.y));
  screen.querySelectorAll('img, canvas').forEach((n) => {
    n.style.transformOrigin = `${-n.offsetLeft}px ${-n.offsetTop}px`;
    n.style.transform = `translate(${z.x}px,${z.y}px) scale(${z.k})`;
  });
}

function initWallOverEvents(grid) {
  const overScreen = (e) => (WALL.over && !e.target.closest('button, select') ? e.target.closest('.mw-stage [data-tile-screen]') : null);
  grid.addEventListener('wheel', (e) => {
    const screen = overScreen(e);
    if (!screen) return;
    e.preventDefault();
    const z = screen._zoom || { k: 1, x: 0, y: 0 };
    const r = screen.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
    const k = Math.min(6, Math.max(1, z.k * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
    screen._zoom = { k, x: px - ((px - z.x) * k) / z.k, y: py - ((py - z.y) * k) / z.k };
    wallZoomApply(screen);
  }, { passive: false });
  let grab = null;
  // перехват до обработчиков КЗ: в крупном просмотре мышь двигает картинку, а не радиус вала и не рамку зума
  grid.addEventListener('mousedown', (e) => {
    const screen = overScreen(e);
    if (!screen) return;
    e.stopPropagation(); e.preventDefault();
    const z = screen._zoom || { k: 1, x: 0, y: 0 };
    screen._zoom = z;
    grab = { screen, x: e.clientX - z.x, y: e.clientY - z.y };
    setFocus(Number(screen.closest('.multi-tile').dataset.tile));
    WALL.overFocus = Math.max(0, WALL.over.indexOf(state.tiles[state.focused]?.serial));
  }, true);
  window.addEventListener('mousemove', (e) => {
    if (!grab) return;
    grab.screen._zoom.x = e.clientX - grab.x; grab.screen._zoom.y = e.clientY - grab.y;
    wallZoomApply(grab.screen);
  });
  window.addEventListener('mouseup', () => { grab = null; });
  grid.addEventListener('mousemove', (e) => { if (overScreen(e)?._zoom?.k > 1) { e.stopPropagation(); const tip = document.getElementById('mvTip'); if (tip) tip.hidden = true; } }, true);
  grid.addEventListener('dblclick', (e) => { const screen = overScreen(e); if (screen) { e.stopPropagation(); wallZoomReset(screen); } }, true);
  // щелчок по камере в ленте — поставить её в выбранное окно (уже открытая меняется местом)
  grid.addEventListener('click', (e) => {
    if (!WALL.over) return;
    const el = e.target.closest('.mw-gallery .multi-tile');
    if (!el) return;
    e.stopPropagation(); e.preventDefault();
    const serial = state.tiles[Number(el.dataset.tile)]?.serial;
    if (!serial) return;
    WALL.over[Math.min(WALL.overFocus, WALL.over.length - 1)] = serial;
    wallEnsureConnected(wallIndex(serial));
    setFocus(wallIndex(serial));
    wallRender();
  }, true);
}

// ---------- кадр раз в 5 секунд ----------
// По одному запросу за раз (одно соединение), только для видимых ячеек; обновление — только пока вкладка на экране.
function wallVisible(el) {
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.bottom > 0 && r.top < window.innerHeight && r.right > 0 && r.left < window.innerWidth;
}

function wallDropPreview(tile) {
  if (tile.previewUrl) URL.revokeObjectURL(tile.previewUrl);
  tile.previewUrl = ''; tile.previewSerial = ''; tile.previewAt = 0; tile.previewNext = 0;
}

async function wallPreviewStep() {
  if (WALL.busy) return;
  const now = Date.now();
  let pick = null;
  state.tiles.forEach((tile, i) => {
    if (tile.previewSerial && tile.previewSerial !== tile.serial) wallDropPreview(tile);
    if (wallMode(tile) !== 'shot' || (tile.previewNext || 0) > now || !tile.el || !wallVisible(tile.el)) return;
    if (document.hidden && tile.previewUrl) return;       // вкладка не на экране: не обновляем, но первую картинку берём — чтобы не встречать чёрным
    if (!pick || (tile.previewNext || 0) < (pick.tile.previewNext || 0)) pick = { tile, i };
  });
  if (!pick) return;
  const { tile, i } = pick;
  const serial = tile.serial;
  const width = Math.max(320, Math.min(960, Math.ceil((tile.el.clientWidth * (window.devicePixelRatio || 1)) / 160) * 160));
  WALL.busy = true;
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(), 6000);
  try {
    const r = await fetch(`/api/rtsp/preview?serial_number=${encodeURIComponent(serial)}&w=${width}`, { cache: 'no-store', signal: control.signal });
    const blob = r.status === 200 ? await r.blob() : null;
    if (tile.serial !== serial) return;
    if (blob) {
      const old = tile.previewUrl;
      tile.previewUrl = URL.createObjectURL(blob); tile.previewSerial = serial;
      tile.previewAt = Date.now() - 1000 * Number(r.headers.get('X-Frame-Age') || 0);
      tile.previewNext = Date.now() + WALL.period;
      const index = state.tiles.indexOf(tile);
      if (index >= 0) renderTile(index);
      if (old) setTimeout(() => URL.revokeObjectURL(old), 1000);
      tile.el.classList.remove('is-tick'); void tile.el.offsetWidth; tile.el.classList.add('is-tick');
    } else {
      tile.previewNext = Date.now() + (tile.previewUrl ? WALL.period : 1500);       // первого кадра ждём чаще: сервер добывает его фоном
      if (tile.previewUrl && Date.now() - tile.previewAt > 60000) { wallDropPreview(tile); tile.previewNext = Date.now() + WALL.period; renderTile(i); }
    }
  } catch (e) {
    tile.previewNext = Date.now() + WALL.period;           // программа перезапускается — не долбим
  } finally {
    clearTimeout(timer);
    WALL.busy = false;
  }
}

// ---------- управление ----------
function wallStep(delta) {
  const i = WALL.counts.indexOf(state.layout);
  const next = WALL.counts[Math.max(0, Math.min(WALL.counts.length - 1, (i < 0 ? 0 : i) + delta))];
  if (next === state.layout) return;
  WALL.big = [];
  wallSave();
  setLayout(next);
  const n = document.getElementById('mwCount');
  if (n) { n.classList.remove('is-pop'); void n.offsetWidth; n.classList.add('is-pop'); }
}

function initWall() {
  const grid = document.getElementById('multiGrid');
  document.getElementById('mwLess')?.addEventListener('click', () => wallStep(-1));
  document.getElementById('mwMore')?.addEventListener('click', () => wallStep(1));
  document.querySelector('.mw-step')?.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft') wallStep(-1); else if (e.key === 'ArrowRight') wallStep(1);
  });
  document.getElementById('mwLoupe')?.addEventListener('click', () => wallOpenOver(state.focused));
  document.getElementById('mwCollapse')?.addEventListener('click', () => { WALL.big = []; wallSave(); wallRender(); });
  document.getElementById('mwWide')?.addEventListener('click', (e) => {
    const pos = e.target.closest('[data-pos]')?.dataset.pos;
    if (pos) { WALL.pos = pos; wallSave(); wallRender(); }
  });
  document.getElementById('mwOverClose')?.addEventListener('click', wallCloseOver);
  document.getElementById('mwOverBar')?.addEventListener('click', (e) => {
    const n = Number(e.target.closest('[data-n]')?.dataset.n);
    if (n && WALL.over) wallOverCount(n);
  });
  // «заливка» кнопок режимов начинается от места щелчка
  document.querySelectorAll('.mw-tg').forEach((tg) => {
    tg.addEventListener('pointerdown', (e) => {
      const r = tg.getBoundingClientRect();
      tg.style.setProperty('--x', `${e.clientX - r.left}px`); tg.style.setProperty('--y', `${e.clientY - r.top}px`);
    });
    tg.querySelector('input').addEventListener('change', () => {
      tg.classList.remove('is-pop'); void tg.offsetWidth; tg.classList.add('is-pop');
      clearTimeout(tg.timer); tg.timer = setTimeout(() => tg.classList.remove('is-pop'), 1400);
    });
  });
  if (grid) initWallOverEvents(grid);
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && WALL.over && !document.querySelector('.modal-backdrop.show')) wallCloseOver();
  });
  window.addEventListener('resize', () => { wallFitPair(document.querySelector('.mw-stage')); wallPaint(); });
  WALL.timer = setInterval(wallPreviewStep, 150);     // 16 камер раз в 5 с — чуть больше трёх запросов в секунду
}
