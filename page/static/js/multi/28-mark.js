// ---------- окно разметки ----------
// Слева: что размечаем (Зона | Цветомер | Валы | Уровень), у зоны — что считать (наличие / цвет / движение), форма и «как считать»
// (окно целиком или по клеткам). Справа — кадр. Готовые зоны правятся здесь же: выбрать в списке и тянуть точки.
// MD.mark: { cam, kind: zone | juice | rods | gauge | glass, pts, closed, edit (id зоны на правке), mm / shape / area (у зоны), … }

const MK_THR_COLOR = [20, 16];
const MK_PRESETS = {
  belt: { label: 'Лента', name: 'Лента', mm: ['presence', 'motion'], shape: 'quad', area: 'cells' },
  stone: { label: 'Наличие по текстуре', name: 'Наличие по текстуре', mm: ['presence', 'motion'], shape: 'poly', area: 'whole', sign: 'tex' },
  shaft: { label: 'Наличие по яркости', name: 'Наличие по яркости', mm: ['presence', 'motion'], shape: 'quad', area: 'whole', sign: 'rel' },
};
const MK_SIGNS = [['empty', 'сравнить с пустым'], ['lum', 'яркость'], ['rel', 'яркость относительно фона'], ['tex', 'зернистость'], ['rough', 'неоднородность']];
const MK_SIGN_HELP = {
  empty: 'Нажмите «сейчас пусто», пока в окне ничего нет: всё, что заметно отличается от этого снимка, — наличие.',
  lum: 'Средний свет в окне. Пороги задаются в карточке зоны («обучить»).',
  rel: 'Яркость окна, делённая на яркость области вокруг окна: свет и солнце почти не мешают. Пороги — в карточке зоны.',
  tex: 'Резкость мелких деталей: волокна, крошка. Пороги — в карточке зоны.',
  rough: 'Перепады яркости между соседними точками: гладкая поверхность мало, куски и осадок много. Пороги — в карточке зоны.',
};
const MK_SHAPE_HINT = {
  circle: 'Круг: клик в центр, второй клик по краю.',
  rect: 'Прямоугольник: два клика по противоположным углам (с Shift — квадрат).',
  quad: 'Четыре угла в любом порядке.',
  poly: 'Ломаная: клики по контуру, Enter или «Замкнуть» — готово (минимум 3 точки).',
};
const MK_EDIT_HINT = 'Правка: тяните точки мышью, внутри фигуры — переносит её целиком. «Сохранить» — применить.';
const mkClone = (v) => JSON.parse(JSON.stringify(v));

// ---------- кадр, точки ----------
async function mdLoadMarkFrame() {
  const m = MD.mark;
  if (!m || m.busy || (m.pts.length && m.fw && (!m.closed || m.drag) && !m.pip && !m.force)) return;   // кадр стоит, пока ставят и тянут точки; готовая фигура и пипетка — снова живой
  m.force = false;
  m.busy = true;
  try {
    const r = await fetch('/api/motion/snapshot?camera=' + encodeURIComponent(m.cam) + '&w=1280&t=' + Date.now());
    if (!r.ok) { m.noFrame = true; mdEl('mmHint').textContent = 'Кадра ещё нет — камера не подключилась. Подождите или проверьте адрес потока.'; return; }
    if (m.noFrame) { m.noFrame = false; mdEl('mmHint').textContent = m.hint; }      // кадр пришёл — убрать устаревшее «кадра нет»
    const first = !m.fw;
    m.fw = Number(r.headers.get('X-Frame-W')) || m.fw;
    m.fh = Number(r.headers.get('X-Frame-H')) || m.fh;
    const blob = await r.blob();
    const img = mdEl('mmImg');
    const old = img.src;
    img.src = URL.createObjectURL(blob);
    if (old.startsWith('blob:')) URL.revokeObjectURL(old);
    if (first && m.pending) { const id = m.pending; m.pending = null; mkEdit(id); }
    mkLive();
  } catch (e) { /* ждём следующий кадр */ } finally { m.busy = false; }
}

const mkFrame = (m) => [m.fw || mdEl('mmImg').naturalWidth, m.fh || mdEl('mmImg').naturalHeight];
const mkFs = (cam, m) => cam.frame_size || mkFrame(m);                                    // пиксели разметки в конфиге
const mkToCfg = (cam, m, p) => { const fs = mkFs(cam, m), f = mkFrame(m); return [Math.round(p[0] * fs[0] / f[0]), Math.round(p[1] * fs[1] / f[1])]; };
const mkFromCfg = (cam, m, p) => { const fs = mkFs(cam, m), f = mkFrame(m); return [p[0] * f[0] / fs[0], p[1] * f[1] / fs[1]]; };
const mkRectPts = (a, b) => [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]];
const mkBox = (pts) => { const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]); return [[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]]; };

// точки, поставленные человеком, → контур фигуры (null — фигура ещё не готова)
function mkContour(shape, pts) {
  if (shape === 'circle') {
    if (pts.length < 2) return null;
    const [c, e] = pts, r = Math.hypot(e[0] - c[0], e[1] - c[1]);
    return r < 3 ? null : Array.from({ length: 32 }, (_, i) => [c[0] + r * Math.cos(i / 32 * 2 * Math.PI), c[1] + r * Math.sin(i / 32 * 2 * Math.PI)]);
  }
  if (shape === 'rect') { if (pts.length < 2) return null; const [a, b] = mkBox(pts); return b[0] - a[0] < 3 || b[1] - a[1] < 3 ? null : mkRectPts(a, b); }
  if (shape === 'quad') return pts.length === 4 ? blOrder(pts) : null;
  return pts.length >= 3 ? pts : null;
}

// контур окна из конфига → точки, за которые его тянут
function mkHandles(shape, poly) {
  if (shape === 'circle') {
    const c = [poly.reduce((s, p) => s + p[0], 0) / poly.length, poly.reduce((s, p) => s + p[1], 0) / poly.length];
    return [c, poly[0].slice()];
  }
  if (shape === 'rect') return mkBox(poly);
  return poly.map((p) => p.slice());
}

// радиус поиска палки по умолчанию, пикселей кадра разметки: 17 % ширины (на 1920 — 326; достаёт до концов палки у ступицы)
const mdRodRadius = (fs, pct) => Math.round(fs[0] * (pct || 17) / 100);

function mdMarkPoint(event) {
  const m = MD.mark, cv = mdEl('mmCanvas'), r = cv.getBoundingClientRect(), [fw, fh] = mkFrame(m);
  return [Math.max(0, Math.min(fw, Math.round((event.clientX - r.left) / r.width * fw))), Math.max(0, Math.min(fh, Math.round((event.clientY - r.top) / r.height * fh)))];
}

// ---------- открытие и переключение ----------
function mdMarkKindOf(kind) { return kind === true || kind === 'rods' ? 'rods' : kind === 'glass' || kind === 'juice' || kind === 'gauge' || kind === 'belt' ? kind : 'zone'; }   // false/событие click → зона

function openMarkModal(kind, opts) {                      // opts: { camera, replace } — «разметить заново» из карточки уровнемера (в том числе из общего вида)
  if (mvReadOnly()) return;                               // «Оператор»: окно разметки не открывается
  const own = opts && opts.camera ? mvCam(opts.camera) : null;
  const { source, cam } = own ? { source: state.cameras.find((q) => q.serial === own.id) || { serial: own.id, label: own.name }, cam: own } : mdCamera();
  if (!source || !cam || !cam.enabled) return;
  MD.mark = { cam: cam.id, fw: 0, fh: 0, busy: false, opts: opts || null, pts: [] };
  mdEl('mmCam').textContent = source.label || source.serial;
  mdEl('mmImg').removeAttribute('src');
  const k = mdMarkKindOf(kind);
  mdMarkSetKind(k === 'belt' ? 'zone' : k);
  if (k === 'belt') mkPreset('belt');
  const modal = mdEl('motionMarkModal');
  modal.classList.add('show');
  modal.setAttribute('aria-hidden', 'false');
  mdLoadMarkFrame();
  MD.markTimer = setInterval(mdLoadMarkFrame, 1000);
  mdMarkUi();
}

// чистое состояние выбранного вида разметки: точки и настройки сброшены, кадр и камера остаются
function mdMarkSetKind(kind) {
  const m = MD.mark;
  const rods = kind === 'rods', glass = kind === 'glass', juice = kind === 'juice', gauge = kind === 'gauge', zone = kind === 'zone';
  Object.assign(m, { kind, sugar: false, gallery: {empty:[],white:[]}, sugarWhite: null, clearTray: false, calibrating: false, offCells: new Set(), pts: [], cursor: null, closed: false, rods, glass, juice, gauge, ruler: null, polys: [], edit: null, drag: null, pip: false,   // тот же объект: загрузка кадра держит на него ссылку
    mm: new Set(['motion']), shape: 'poly', area: 'whole', sign: 'empty', empty: null, samples: [], tol: 12, radiusTouched: false, preset: null, note: '',
    live: null, liveAgain: false, moved: false, outs: {}, plcSig: null });
  if (gauge) ggMarkReset(m, m.opts);
  if (zone) { mdEl('mmName').value = ''; mdEl('mmType').value = 'motion'; mdEl('mmMetric').value = 'diff'; mdEl('mmBeltCols').value = 12; mdEl('mmBeltRows').value = 16; }
  m.rodPct = juice ? 2 : 17;                 // участок — маленький кружок (2 % ширины кадра: ролик 19.11, 1920 px — участок ≈ 40 px), вал — большая окружность
  mdEl('mmRodR').min = juice ? 1 : 3;
  mdEl('mmRodR').step = juice ? 0.5 : 1;
  mdEl('mmRodR').value = m.rodPct; mdEl('mmRodRv').textContent = m.rodPct + ' %';
  mdMarkUi();
}

function mkPreset(key) {
  const p = MK_PRESETS[key], m = MD.mark;
  mdMarkSetKind('zone');
  Object.assign(m, { mm: new Set(p.mm), shape: p.shape, area: p.area, sign: p.sign || 'empty', preset: key });
  mdEl('mmName').value = p.name;
  mdMarkUi();
}

function closeMarkModal() {
  clearInterval(MD.markTimer);
  const modal = mdEl('motionMarkModal');
  modal.classList.remove('show');
  modal.setAttribute('aria-hidden', 'true');
  const old = mdEl('mmImg').src;
  if (old.startsWith('blob:')) URL.revokeObjectURL(old);
  MD.mark = null;
}

// ---------- что показывать слева и в подвале ----------
function mkHint(m) {
  if (m.pip) return 'Пипетка: кликните по нужному цвету на кадре.';
  if (m.gauge) return ggMarkHint(m);
  if (m.edit) return MK_EDIT_HINT;
  if (m.sugar && m.closed) return 'Проверьте сетку. Эталоны можно добавить позже через правку зоны.';
  if (m.juice) return 'Кликайте по центру каждого участка по порядку. ПКМ — убрать последнюю точку. Радиус кружка — ползунком слева (кружок должен лежать целиком внутри измеряемой области). Enter — готово.';
  if (m.rods) return 'Кликните по оси левого вала (красная точка в центре палки), затем по оси правого. ПКМ — убрать точку. Радиус окружности — ползунком слева (она должна доставать до концов палки). Enter — готово.';
  if (m.glass) return m.polys.length ? 'Нижнее готово. Теперь обведите ВЕРХНЕЕ стекло (жёлтое) или нажмите «Готово», если стекло одно.'
    : 'Обведите НИЖНЕЕ (рабочее) стекло: клики по углам внутри стекла. ПКМ — убрать точку. Enter — замкнуть (минимум 3 точки). Потом обведите верхнее; если стекло одно — «Готово».';
  if (m.closed) return 'Фигура готова: точки можно подтянуть мышью. Проверьте настройки слева и нажмите «Добавить зону».';
  return MK_SHAPE_HINT[m.shape] + ' ПКМ — убрать точку. Пока ставятся точки, кадр стоит.';
}

// чего не хватает, чтобы сохранить зону (пустая строка — всё есть)
function mkMissing(m) {
  if (!m.mm.size) return 'выберите, что считать';
  if (!mkContour(m.shape, m.pts) || !m.closed) return 'обведите окно на кадре';
  if (m.sugar && ['mmSugarCols', 'mmSugarRows', 'mmYellow'].some(id => !mdEl(id).value || !mdEl(id).validity.valid))
    return 'задайте сетку 2–40 и порог 1–50';
  if (m.sugar && !MV.canSugarGallery) return 'обновите Motion для галереи';
  if (m.sugar && m.calibrating) return 'дождитесь образца';
  if (m.mm.has('color') && !m.samples.length) return 'возьмите цвет пипеткой';
  return '';
}

function mkResultText(m) {
  const P = m.mm.has('presence'), C = m.mm.has('color'), M = m.mm.has('motion'), out = [];
  if (m.area === 'cells') out.push('занято, %', 'движется, % / идёт 0/1', 'состояние 0 / 1 / 2');
  else if (P && M) out.push('0 пусто / 1 стоит / 2 движется');
  else if (P) out.push('есть 0/1');
  else if (M) out.push('движется 0/1');
  if (C) out.push('цвет, % (отдельный регистр)', 'цвет тот 0/1');
  return out.map((t) => `<span class="mk-chip">${t}</span>`).join('') || '<span class="mk-chip">—</span>';
}

function mkListHtml(cam, m) {
  const icon = { cycle: 'вал', clarity: 'участок', gate: 'уровень', tube: 'уровень', level: 'стекло', belt: 'клетки' };
  return ((cam && cam.zones) || []).map((z) => `<button type="button" class="mk-zone${m.edit === z.id ? ' is-on' : ''}" data-mm-edit="${escapeHtml(z.id)}" title="Править на кадре">${escapeHtml(z.name)}<i>${z.sugar ? 'сетка' : icon[z.type] || 'зона'}</i></button>`).join('') || '<span class="net-hint">пока ничего</span>';
}

function mdMarkUi() {
  const m = MD.mark;
  if (!m) return;
  const cam = mvCam(m.cam), zone = m.kind === 'zone', level = m.gauge || m.glass;
  mdEl('mmJuiceMode').hidden = !(m.juice || m.sugar);
  document.querySelectorAll('[data-jmode]').forEach(b => {
    b.classList.toggle('on', (b.dataset.jmode === 'sugar') === m.sugar);
    b.disabled = !!m.edit;
  });
  mdEl('mmSugar').hidden = !m.sugar;
  mdEl('mmZone').classList.toggle('is-sugar', m.sugar);
  const tab = m.sugar ? 'juice' : level ? 'gauge' : m.kind;
  document.querySelectorAll('#mmTabs [data-mm-kind]').forEach((b) => { b.classList.toggle('is-active', b.dataset.mmKind === tab); b.disabled = !!m.edit && b.dataset.mmKind !== tab; });
  mdEl('mmTitle').textContent = m.edit ? 'Правка' : 'Разметка';
  mdEl('mmZone').hidden = !zone;
  mdEl('mmDevice').hidden = zone;
  if (zone) {
    mdEl('mmPresets').hidden = !!m.edit;
    document.querySelectorAll('#mmPresets [data-mm-preset]').forEach((b) => b.classList.toggle('on', m.preset === b.dataset.mmPreset));
    document.querySelectorAll('[data-mm-m]').forEach((b) => { b.classList.toggle('on', m.mm.has(b.dataset.mmM)); b.setAttribute('aria-pressed', String(m.mm.has(b.dataset.mmM))); });
    document.querySelectorAll('[data-mm-shape]').forEach((b) => b.classList.toggle('on', m.shape === b.dataset.mmShape));
    document.querySelectorAll('[data-mm-area]').forEach((b) => b.classList.toggle('on', m.area === b.dataset.mmArea));
    mdEl('mmBelt').hidden = m.area !== 'cells';
    const whole = m.area === 'whole';
    mdEl('mmSetPresence').hidden = !m.mm.has('presence');
    mdEl('mmSignRow').hidden = !whole || m.sugar;
    mdEl('mmSign').value = m.sign;
    mdEl('mmEmptyRow').hidden = !whole || m.sign !== 'empty';
    const old = mkOld(m, cam), snap = mkCurEmpty(m, cam);
    mdEl('mmEmpty').disabled = !m.closed || !mkContour(m.shape, m.pts);
    mdEl('mmPhotoRow').hidden = !m.sugar;
    if (m.sugar) {
      const busy = mdEl('mmEmpty').disabled || m.calibrating || !MV.canSugarGallery;
      mdEl('mmWhitePhoto').disabled = mdEl('mmWhite').disabled = busy || m.gallery.white.length >= 10;
      mdEl('mmPhoto').disabled = mdEl('mmEmpty').disabled = busy || m.gallery.empty.length >= 10;
      mdEl('mmClearTray').hidden = !snap;
      const hint = mdEl('mmTrayHint');
      hint.style.color = snap ? '#4ade80' : '#fbbf24';
      hint.textContent = snap ? 'Эталон пустого лотка выбран. Доступны цвет и заполнение.' : 'Только цвет. Наличие сахара неизвестно. Загрузите фото пустого лотка или нажмите «сейчас пусто», когда лоток опустеет.';
      mdEl('mmWhiteClear').hidden = !m.sugarWhite;
      mdEl('mmWhiteState').textContent = m.sugarWhite
        ? '✓ Подгонка по белому включена. Порог применяется после поправки.'
        : 'Ручной порог b*. Для автоподгонки дождитесь полного лотка белого сахара без комков.';
    }
    mdEl('mmEmptyState').textContent = m.empty ? '✓ снято' : snap ? 'снято раньше' : 'не снято';
    mdEl('mmEmptyShot').hidden = !whole || m.sign !== 'empty' || !snap;
    mdEl('mmEmptyShot').innerHTML = snap ? mdEmptyShotHtml(snap, !m.empty && old ? mkLiveZone(cam, old.id).empty_warn : '') : '';
    mdEl('mmSignHelp').textContent = whole ? MK_SIGN_HELP[m.sign] : 'У клеток свой признак: зерно и белизна. «Лента сейчас пустая» — в карточке зоны.';
    mdEl('mmSetColor').hidden = !m.mm.has('color');
    mdEl('mmSwatches').innerHTML = m.samples.map((c, i) => `<button type="button" class="mk-swatch" data-mm-sample="${i}" style="background:lab(${c[0]}% ${c[1]} ${c[2]})" title="Образец ${i + 1}: щелчок — убрать">×</button>`).join('');
    mdEl('mmPip').classList.toggle('on', m.pip);
    mdEl('mmPip').disabled = m.samples.length >= 6;
    mdEl('mmTol').value = m.tol; mdEl('mmTolV').textContent = m.tol;
    mdEl('mmSetMotion').hidden = !m.mm.has('motion') || !whole;
    mdEl('mmResult').innerHTML = m.sugar ? (snap ? 'Цветность · жёлтые участки · заполнение' : 'Цветность · жёлтые участки') : mkResultText(m);
  } else {
    mdEl('mmGauge').hidden = !level;
    mdEl('mmGShape').hidden = mdEl('mmDirBox').hidden = !level;
    if (level) {
      const gk = m.glass ? 'glass' : m.gk;
      mdEl('mmGauge').querySelectorAll('[data-ggk]').forEach((b) => { b.classList.toggle('on', b.dataset.ggk === gk); b.disabled = (!!m.replace || !!m.edit) && b.dataset.ggk !== gk; });
      mdEl('mmDirBox').hidden = !(m.gauge && m.gk === 'tube');
      mdEl('mmGShape').hidden = !(m.gauge && !m.edit && (m.gk === 'tube' || m.ruler));      // форма зоны: прямоугольник или ломаная
      mdEl('mmGShape').querySelectorAll('[data-ggs]').forEach((b) => b.classList.toggle('on', (m.gs || 'rect') === b.dataset.ggs));
      if (m.gauge) mdEl('mmDir').value = m.dir;
    }
    mdEl('mmRodBox').hidden = !(m.rods || m.juice);
    mdEl('mmResult').innerHTML = (m.juice ? ['мутность 0–100 на участок'] : m.rods ? ['угол левого и правого', 'разность', 'обороты'] : m.glass ? ['уровень по двум стёклам'] : ['уровень 0–100 %'])
      .map((t) => `<span class="mk-chip">${t}</span>`).join('');
  }
  mdEl('mmList').innerHTML = mkListHtml(cam, m);
  mdEl('mmResult').previousElementSibling.textContent = m.sugar ? 'В цветомере' : 'В ПЛК и тренды:';
  mkPlcUi(m, cam);
  if (m.sugar) mdEl('mmPlcBox').hidden = true;
  mdEl('mmDel').hidden = !m.edit;
  // подвал
  const ok = mdEl('mmOk'), close = mdEl('mmClose'), undo = mdEl('mmUndo');
  mdEl('mmCopy').hidden = !m.edit || m.glass || m.sugar;
  close.textContent = 'Замкнуть (Enter)';
  if (m.edit) {
    close.hidden = true; ok.hidden = false; ok.textContent = 'Сохранить'; undo.disabled = !(zone && m.shape === 'poly' && !m.closed && m.pts.length);
    ok.disabled = zone ? !!mkMissing(m) : false;
  } else if (zone) {
    close.hidden = m.shape !== 'poly' || m.closed; close.disabled = m.pts.length < 3;
    ok.hidden = false; ok.textContent = 'Добавить зону'; ok.disabled = !!mkMissing(m); undo.disabled = !m.pts.length;
  } else if (m.gauge) {
    ok.disabled = false; ggMarkUi(m);
  } else if (m.rods) {
    close.hidden = true; ok.hidden = false; ok.textContent = 'Добавить валы'; ok.disabled = m.pts.length < 2; undo.disabled = !m.pts.length;
  } else if (m.juice) {
    close.hidden = true; ok.hidden = false; ok.textContent = m.pts.length ? 'Добавить участки: ' + m.pts.length : 'Добавить участки'; ok.disabled = !m.pts.length; undo.disabled = !m.pts.length;
  } else {
    close.hidden = false; close.textContent = m.polys.length ? 'Замкнуть верхнее (Enter)' : 'Замкнуть нижнее (Enter)'; close.disabled = m.pts.length < 3;
    ok.hidden = false; ok.textContent = 'Готово'; ok.disabled = !m.polys.length; undo.disabled = !m.pts.length && !m.polys.length;
  }
  const miss = zone && !ok.hidden && ok.disabled ? mkMissing(m) : '';
  mdEl('mmNeed').textContent = m.note || (miss ? 'Осталось: ' + miss : '');
  if (!m.gauge || m.edit || m.pip) mdEl('mmHint').textContent = m.hint = mkHint(m);
  if (m.noFrame) mdEl('mmHint').textContent = 'Кадра ещё нет — камера не подключилась. Подождите или проверьте адрес потока.';
  mkPaintLive();
  mdDrawMark();
  mkLive();
}

// ---------- предпросмотр: что окно показывает прямо сейчас, до сохранения ----------
const mkOld = (m, cam) => (m.edit && cam ? cam.zones.find((z) => z.id === m.edit) || null : null);
const mkLiveZone = (cam, id) => ((((MV.states[cam.id] || {}).result || {}).zones || []).find((z) => z.id === id) || {});

// снимок пустого окна, который будет действовать после «Сохранить»: только что снятый или прежний, пока окно не двигали
function mkCurEmpty(m, cam) {
  if (m.sugar) return sgActive(m.gallery.empty).at(-1)?.sample;
  if (m.empty) return m.empty.empty;
  if (m.clearTray) return null;
  const old = mkOld(m, cam);
  return old && old.empty && old.fill_metric === 'empty' && !m.moved ? old.empty : null;
}

const mkLiveWanted = (m) => m.kind === 'zone' && m.closed && !m.drag && !!mkContour(m.shape, m.pts)
  && ((m.mm.has('presence') && m.area === 'whole') || (m.mm.has('color') && m.samples.length > 0));

function mkLiveBody(m, cam) {
  const body = { camera: m.cam, what: 'preview', frame_size: mkFs(cam, m), points: mkContour(m.shape, m.pts).map((p) => mkToCfg(cam, m, p)) };
  if (m.mm.has('color') && m.samples.length) body.color = { samples: m.samples, tol: m.tol };
  if (m.mm.has('presence') && m.sign === 'empty') { const e = mkCurEmpty(m, cam); if (e) body.empty = { g: e.g, ring: e.ring }; }
  return body;
}

async function mkLive() {
  const m = MD.mark, cam = m && mvCam(m.cam);
  if (!cam || !m.fw) return;
  if (!mkLiveWanted(m)) { if (m.live) { m.live = null; mkPaintLive(); mdDrawMark(); } return; }
  if (m.liveBusy) { m.liveAgain = true; return; }
  m.liveBusy = true;
  const body = mkLiveBody(m, cam), sig = JSON.stringify(body);
  let r = null;
  try { r = await mvJson('/api/motion/window_sample', body); } catch (e) { /* следующий кадр спросит снова */ }
  m.liveBusy = false;
  if (MD.mark !== m) return;
  if (mkLiveWanted(m) && JSON.stringify(mkLiveBody(m, cam)) === sig) {
    m.live = r && r.box ? r : { error: (r && (r.detail || r.error)) || 'нет ответа' };
    if (m.live.mask) { m.live.img = new Image(); m.live.img.onload = mdDrawMark; m.live.img.src = 'data:image/png;base64,' + m.live.mask; }
    mkPaintLive();
    mdDrawMark();
  } else m.liveAgain = true;                            // пока ждали ответ, окно или настройки поменяли
  if (m.liveAgain) { m.liveAgain = false; mkLive(); }
}

function mkLiveRows(m, cam) {
  const r = m.live, old = mkOld(m, cam), out = [];
  if (m.kind !== 'zone' || !m.closed) return out;
  if (r && r.error) return [['warn', 'Предпросмотр не отвечает: ' + escapeHtml(r.error)]];
  if (m.mm.has('color')) {
    if (!m.samples.length) out.push(['color', 'Цвет: возьмите образец пипеткой']);
    else if (r && r.color_pct != null) {
      const [on, off] = old && old.color ? [old.color.on, old.color.off] : MK_THR_COLOR;
      const say = r.color_pct >= on ? 'тот цвет' : r.color_pct < off ? 'не тот' : 'между порогами';
      out.push(['color', `Цвет: <b>${Math.round(r.color_pct)} %</b> окна · порог ▲${on} ▼${off} → <b>${say}</b> · розовым залито то, что засчитано`]);
    }
    if (r && r.ir) out.push(['warn', 'Камера сейчас в чёрно-белом режиме: цвета в кадре нет']);
  }
  if (m.mm.has('presence')) {
    if (m.area === 'cells') out.push(['presence', 'Наличие по клеткам видно в карточке зоны после сохранения']);
    else if (r) {
      const s = m.sign, v = r[s], same = old && old.fill_metric === s && old.fill_on > 0;
      if (m.sugar && !mkCurEmpty(m, cam)) out.push(['presence', 'Только цвет · заполнение без эталона не измеряется']);
      else if (m.sugar) out.push(['presence', 'Заполнение по сетке · результат после сохранения']);
      else if (s === 'empty' && v == null) out.push(['presence', 'Наличие: пустой вид не снят — нажмите «сейчас пусто»']);
      else if (v != null) {
        const on = same ? old.fill_on : s === 'empty' ? (m.empty ? m.empty.fill_on : 12) : 0;
        const off = same ? old.fill_off : s === 'empty' ? (m.empty ? m.empty.fill_off : 9) : 0;
        const inv = same ? old.fill_invert : s === 'tex';
        const say = !on ? '' : (inv ? v <= off : v >= on) ? 'есть' : (inv ? v > on : v < off) ? 'нет' : 'между порогами';
        out.push(['presence', `Наличие · ${MD_FILL_NAME[s]}: <b>${mdFillFmt(s, v)}</b>` + (on ? ` · порог ▲${on} ▼${off}${inv ? ' (инверсия)' : ''} → <b>${say}</b>` : ' · пороги задаст «обучить» в карточке')]);
      }
    }
  }
  if (m.mm.has('motion') && m.area === 'whole') {
    const z = old && old.motion !== false ? mkLiveZone(cam, old.id) : {};
    out.push(['motion', z.diff != null ? `Движение (сохранённая зона сейчас): diff <b>${mdNumFmt(z.diff)}</b> · flow <b>${mdNumFmt(z.flow)}</b>` : 'Движение по одному кадру не меряется — смотрите в карточке после сохранения']);
  }
  return out;
}

function mkPaintLive() {
  const m = MD.mark, box = mdEl('mmLive');
  if (!m || !box) return;
  const html = mkLiveRows(m, mvCam(m.cam)).map(([k, t]) => `<div class="mk-live__row mk-live__row--${k}">${t}</div>`).join('');
  if (box.innerHTML !== html) box.innerHTML = html;
  box.hidden = !html;
}

// ---------- адреса ПЛК прямо в окне ----------
const MK_KINDS_ALL = [['', 'нет'], ['holding', 'регистр'], ['coil', 'coil']];
const MK_KINDS_REG = [['', 'нет'], ['holding', 'регистр']];

function mkPlcSpec(m, cam) {
  if (m.kind === 'zone') {
    const out = [];
    if (m.area === 'cells' && (m.mm.has('presence') || m.mm.has('motion'))) out.push({ key: 'out', label: 'лента', kinds: MK_KINDS_ALL, belt: true });
    if (m.mm.has('color')) out.push({ key: 'color_out', label: 'цвет', kinds: MK_KINDS_ALL });
    return out;
  }
  if (!m.edit) return [];                      // валы и участки добавляются пачкой — адреса задаются правкой каждого
  if (m.rods) return [{ key: 'out', label: 'угол ×10', kinds: MK_KINDS_REG }, { key: 'rpm_out', label: 'об/мин ×100', kinds: MK_KINDS_REG }];
  if (m.juice) return [{ key: 'out', label: 'мутность', kinds: MK_KINDS_REG }];
  return [];
}

function mkPlcUi(m, cam) {
  const spec = cam ? mkPlcSpec(m, cam) : [], old = mkOld(m, cam);
  const via = m.kind === 'zone' && m.area === 'whole' && (m.mm.has('presence') || m.mm.has('motion'));
  spec.forEach((s) => { if (!(s.key in m.outs)) m.outs[s.key] = old && old[s.key] ? mkClone(old[s.key]) : null; });
  mdEl('mmPlcBox').hidden = !spec.length && !via;
  const html = spec.map((s) => {
    const o = m.outs[s.key];
    return `<div class="mk-row"><span>${s.label}</span>${mdOutCell(o, `data-mmo="${s.key}"`, false, 'o', s.kinds)}` +
      (s.belt && o ? `<select data-mmo="${s.key}" data-f="oval" title="${BL_VALUE_HELP}">${mdSel(BL_VALUES, o.value || 'bit')}</select>` : '') + '</div>';
  }).join('') + (via ? `<p class="net-hint">${m.mm.has('presence') && m.mm.has('motion') ? 'Наличие и движение пишутся' : m.mm.has('presence') ? 'Наличие пишется' : 'Движение пишется'} в ПЛК через сценарий (вкладка «ПЛК · сценарии · группы»).${old && old.out ? ' Старый прямой вывод (' + old.out.kind + ' ' + old.out.address + ') сохранится.' : ''}</p>` : '');
  const sig = JSON.stringify([spec.map((s) => s.key), m.outs, via, m.edit, [...m.mm]]);
  if (m.plcSig !== sig) { m.plcSig = sig; mdEl('mmPlc').innerHTML = html; }
}

function mkOnPlc(t) {
  const m = MD.mark, key = t.dataset.mmo, f = t.dataset.f;
  if (!m || !key) return;
  const cur = m.outs[key];
  const spec = mkPlcSpec(m, mvCam(m.cam)).find((s) => s.key === key) || {};
  if (f === 'okind') m.outs[key] = mdKeepPlc(cur, t.value ? Object.assign({ kind: t.value, address: (cur && cur.address) || 0 }, spec.belt ? { value: (cur && cur.value) || 'bit' } : {}) : null);
  else if (!cur) return;
  else if (f === 'oaddr') cur.address = parseInt(t.value, 10) || 0;
  else cur.value = t.value;
  const o = m.outs[key];
  if (o && (o.value === 'state' || o.value === 'fill')) o.kind = 'holding';       // числу нужен регистр
  if (f === 'oaddr') { m.plcSig = null; return; }                                  // поле не перерисовываем, пока в нём печатают
  mdMarkUi();
}

// адреса из окна → в зону (только те, что окно показывало)
function mkApplyOuts(m, z, keys) {
  keys.forEach((k) => { if (k in m.outs) z[k] = m.outs[k] ? mkClone(m.outs[k]) : null; });
}

function mkDelete() {
  const m = MD.mark, cam = m && mvCam(m.cam), z = cam && mkOld(m, cam);
  if (!z) return;
  if (z.type === 'level') { const g = lvGroup(cam); if (g) lvDelGlass(cam, g, g.zones.indexOf(z.id)); else mdDeleteZone(cam, cam.zones.indexOf(z)); }
  else mdDeleteZone(cam, cam.zones.indexOf(z));
  if (!(mvCam(cam.id) || { zones: [] }).zones.some((q) => q.id === z.id)) closeMarkModal();
}

// ---------- рисование ----------
function mdDrawMark() {
  const m = MD.mark, img = mdEl('mmImg'), cv = mdEl('mmCanvas');
  if (!m || !img.clientWidth) return;
  const w = img.clientWidth, h = img.clientHeight;
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; cv.style.width = w + 'px'; cv.style.height = h + 'px'; }
  cv.style.left = img.offsetLeft + 'px'; cv.style.top = img.offsetTop + 'px';
  const g = cv.getContext('2d');
  g.clearRect(0, 0, w, h);
  mdPaintMark(g, 1);
  mdDrawLoupe();
}

const mkPath = (g, pts, closed) => { g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); if (closed) g.closePath(); };
const mkDots = (g, pts, u, color) => pts.forEach((p) => { g.beginPath(); g.arc(p[0], p[1], 5 * u, 0, 7); g.fillStyle = color; g.fill(); g.lineWidth = 1.5 * u; g.strokeStyle = '#000'; g.stroke(); });

// метки разметки (зоны-ориентиры, точки, окружности) в координатах отображаемого кадра; u — толщина «единицы» (1/увеличение в лупе)
function mdPaintMark(g, u) {
  const m = MD.mark, img = mdEl('mmImg');
  const w = img.clientWidth, h = img.clientHeight;
  const cam = mvCam(m.cam);
  const [fw, fh] = mkFrame(m);
  if (!fw || !fh) return;
  const sx = w / fw, sy = h / fh;
  const rs = (cam && cam.frame_size) || [fw, fh];
  const cfg = (p) => [p[0] * (w / rs[0]), p[1] * (h / rs[1])], scr = (p) => [p[0] * sx, p[1] * sy];
  g.lineWidth = 2 * u; g.font = 'bold ' + 14 * u + 'px sans-serif';
  ((cam && cam.zones) || []).forEach((z) => {      // уже размеченные зоны — для ориентира
    if (z.id === m.edit || (m.glass && m.edit && z.type === 'level' && z.id === m.edit)) return;
    g.strokeStyle = '#9ca3af'; g.fillStyle = 'rgba(156,163,175,.12)'; g.lineWidth = 2 * u;
    if (z.type === 'cycle' || z.type === 'clarity') { g.beginPath(); const c = cfg(z.center); g.arc(c[0], c[1], z.radius * (w / rs[0]), 0, 7); g.stroke(); return; }
    mkPath(g, (z.outline || z.points).map(cfg), true); g.fill(); g.stroke();
    if (z.type === 'gate' && z.ruler) { mkPath(g, z.ruler.map(cfg), true); g.stroke(); }
  });
  if (m.juice || m.rods) {                          // участки и валы: точка и окружность выбранного радиуса
    const color = m.juice ? '#34d399' : '#38bdf8', n0 = m.juice ? jcNextNumber(cam) : 0;
    const r = mdRodRadius(rs, m.rodPct) * (w / rs[0]);
    m.pts.forEach((p, i) => {
      const [x, y] = scr(p);
      g.lineWidth = 2 * u; g.strokeStyle = color; g.beginPath(); g.arc(x, y, r, 0, 7); g.stroke();
      mkDots(g, [[x, y]], u, color);
      if (m.juice && !m.edit) { g.fillStyle = color; g.textAlign = 'center'; g.fillText(String(n0 + i), x, y - r - 5 * u); g.textAlign = 'left'; }
    });
    return;
  }
  if (m.gauge) {
    g.lineWidth = 2 * u;
    ggPaintMark(g, u, m, sx, sy);
    if (m.edit) { mkDots(g, m.pts.map(scr), u, '#fbbf24'); if (m.ruler) mkDots(g, m.ruler.map(scr), u, '#38bdf8'); }
    return;
  }
  if (m.glass) {
    (m.polys || []).forEach((poly, k) => {              // стёкла, которые уже обведены: нижнее — голубое, верхнее — жёлтое
      g.lineWidth = 2 * u; g.strokeStyle = k ? '#fbbf24' : '#38bdf8'; g.fillStyle = k ? 'rgba(251,191,36,.18)' : 'rgba(56,189,248,.18)';
      mkPath(g, poly.map(scr), true); g.fill(); g.stroke();
    });
    const color = m.polys.length ? '#fbbf24' : '#38bdf8', pts = m.pts.map(scr);
    g.lineWidth = 2 * u; g.strokeStyle = color;
    mkPath(g, m.cursor && !m.edit ? pts.concat([scr(m.cursor)]) : pts, !!m.edit); g.stroke();
    mkDots(g, pts, u, color);
    return;
  }
  // зона
  const colors = { presence: '#4ade80', color: '#f472b6', motion: '#38bdf8' };
  const list = ['presence', 'color', 'motion'].filter((k) => m.mm.has(k));
  const main = colors[list[0]] || '#38bdf8';
  let work = m.pts;
  if (!m.closed && m.cursor && m.pts.length) work = m.pts.concat([m.cursor]);
  const full = mkContour(m.shape, work);
  if (full) {
    const pts = full.map(scr);
    if (m.sugar) {
      const {cols, rows} = mkSugarSettings();
      const [a, b] = mkBox(pts);
      g.save(); mkPath(g, pts, true); g.clip();
      const res = cam && MV.states[cam.id]?.result;
      const live = m.edit && !m.moved && !m.empty && res?.alive && !res.corrupt &&
        res.zones?.find(z => z.id === m.edit)?.sugar;
      g.lineWidth = u;
      for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
        const w = (b[0]-a[0])/cols, h = (b[1]-a[1])/rows;
        const cell = live && live.cols === cols && live.rows === rows && live.cells[r*cols+c];
        g.strokeStyle = cell === '2' ? '#ff9900' : cell === '0' ? '#788896' : '#00e5b0';
        if (cell === '2') { g.fillStyle = '#ff990055'; g.fillRect(a[0]+c*w, a[1]+r*h, w, h); }
        g.strokeRect(a[0]+c*w, a[1]+r*h, w, h);
      }
      g.restore();
    }
    if (m.area === 'cells') {
      const [a, b] = mkBox(pts);
      const quad = m.shape === 'quad' || m.shape === 'rect' ? pts : mkRectPts(a, b);
      const cols = mkInt('mmBeltCols', 12), rows = mkInt('mmBeltRows', 16);
      g.save(); mkPath(g, pts, true); g.clip();
      const res = cam && MV.states[cam.id]?.result;
      const zone = m.edit && !m.moved && res?.alive && res.zones.find(z => z.id === m.edit);
      const liveCells = zone && zone.cols === cols && zone.rows === rows ? zone.cells : '';
      blPaintCells(g, quad, cols, rows, mkMaskCells(m, cols, rows, liveCells), 'rgba(255,255,255,.55)');
      g.restore();
    }
    const live = m.closed && m.live && m.live.img && m.live.img.complete && m.live.img.naturalWidth ? m.live : null;
    g.lineWidth = 2 * u; g.fillStyle = m.area === 'cells' || live ? 'rgba(0,0,0,0)' : main + '22';
    mkPath(g, pts, true); g.fill();
    if (live && cam) {                                  // розовым — точки, засчитанные как «тот цвет»
      const [bx, by, bw, bh] = live.box, a = scr(mkFromCfg(cam, m, [bx, by])), b = scr(mkFromCfg(cam, m, [bx + bw, by + bh]));
      g.drawImage(live.img, a[0], a[1], b[0] - a[0], b[1] - a[1]);
    }
    list.forEach((k, i) => {                          // несколько галочек — контур в несколько цветов
      g.strokeStyle = colors[k]; g.setLineDash(i ? [8 * u, (8 + 8 * (i - 1)) * u] : []); g.lineDashOffset = 8 * (i - 1) * u;
      mkPath(g, pts, true); g.stroke();
    });
    g.setLineDash([]); g.lineDashOffset = 0;
  } else if (work.length) {
    g.lineWidth = 2 * u; g.strokeStyle = main; mkPath(g, work.map(scr), false); g.stroke();
  }
  mkDots(g, m.pts.map(scr), u, '#fff');
}

const mkInt = (id, def) => Math.max(2, Math.min(40, parseInt(mdEl(id).value, 10) || def));

// лупа справа сверху: кусок кадра вокруг курсора в MD_LOUPE_K раз крупнее, с метками и прицелом — чтобы ставить точки точно
const MD_LOUPE = 220, MD_LOUPE_K = 4;
function mdDrawLoupe() {
  const m = MD.mark, lp = mdEl('mmLoupe'), img = mdEl('mmImg');
  if (!lp) return;
  if (!m || (m.closed && !m.drag && !m.pip) || (m.edit && !m.drag && !m.pip) || !m.mouse || !img.clientWidth || !img.naturalWidth) { lp.hidden = true; return; }
  const w = img.clientWidth, h = img.clientHeight;
  const [fw, fh] = mkFrame(m);
  const sx = w / fw, sy = h / fh;
  const cx = m.mouse[0] * sx, cy = m.mouse[1] * sy;            // центр лупы в отображаемых пикселях
  const dpr = window.devicePixelRatio || 1, L = Math.round(MD_LOUPE * dpr);
  if (lp.width !== L) { lp.width = L; lp.height = L; }
  lp.hidden = false;
  lp.classList.toggle('left', cx > w - MD_LOUPE - 40 && cy < MD_LOUPE + 40);      // курсор подошёл к лупе — она уходит влево
  const g = lp.getContext('2d');
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.fillStyle = '#000'; g.fillRect(0, 0, L, L);
  const hx = MD_LOUPE / (2 * MD_LOUPE_K) / sx, hy = MD_LOUPE / (2 * MD_LOUPE_K) / sy;   // полуразмер области в пикселях кадра
  const kx = img.naturalWidth / fw, ky = img.naturalHeight / fh;
  g.imageSmoothingEnabled = true;
  g.drawImage(img, (m.mouse[0] - hx) * kx, (m.mouse[1] - hy) * ky, 2 * hx * kx, 2 * hy * ky, 0, 0, L, L);
  const k = MD_LOUPE_K * dpr;                                   // метки: из отображаемых пикселей в пиксели лупы
  g.setTransform(k, 0, 0, k, L / 2 - cx * k, L / 2 - cy * k);
  mdPaintMark(g, 1 / MD_LOUPE_K);
  g.setTransform(1, 0, 0, 1, 0, 0);                             // прицел по центру: тёмная подложка + белая линия, с зазором вокруг точки
  const c = L / 2, gap = 7 * dpr, len = 22 * dpr;
  [['#000', 3 * dpr], ['#fff', 1.2 * dpr]].forEach(([col, lw]) => {
    g.strokeStyle = col; g.lineWidth = lw; g.beginPath();
    g.moveTo(c - gap - len, c); g.lineTo(c - gap, c); g.moveTo(c + gap, c); g.lineTo(c + gap + len, c);
    g.moveTo(c, c - gap - len); g.lineTo(c, c - gap); g.moveTo(c, c + gap); g.lineTo(c, c + gap + len);
    g.stroke();
  });
}

// ---------- мышь: ставить и тянуть точки ----------
// что под курсором: точка (за неё тянут) или внутренность фигуры (переносим целиком); null — пусто
function mkHit(m, p) {
  const img = mdEl('mmImg'), k = mkFrame(m)[0] / (img.clientWidth || 1), near = 12 * k;
  for (const key of ['pts', 'ruler']) {
    const list = m[key] || [];
    const i = list.findIndex((q) => Math.hypot(q[0] - p[0], q[1] - p[1]) <= near);
    if (i >= 0) return { key, i };
  }
  const shape = m.kind === 'zone' ? mkContour(m.shape, m.pts) : m.gauge ? (m.pts.length === 2 ? mkRectPts(...mkBox(m.pts)) : m.pts) : m.pts;
  const inside = (poly) => poly && poly.length > 2 && poly.reduce((c, a, i) => { const b = poly[(i + 1) % poly.length];
    return (a[1] > p[1]) !== (b[1] > p[1]) && p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0] ? !c : c; }, false);
  if (inside(shape) || inside(m.ruler)) return { key: 'all' };
  return null;
}

const mkDraggable = (m) => !!m.edit || (m.kind === 'zone' && m.closed);

function mkDown(e) {
  const m = MD.mark;
  if (!m || e.button !== 0 || m.pip || !mkDraggable(m)) return;
  const p = mdMarkPoint(e), hit = mkHit(m, p);
  if (!hit) return;
  e.preventDefault();
  m.drag = Object.assign(hit, { from: p, screenX: e.clientX, screenY: e.clientY, pts: mkClone(m.pts), ruler: m.ruler ? mkClone(m.ruler) : null });
}

function mkMove(e) {
  const m = MD.mark;
  if (!m) return;
  const p = mdMarkPoint(e);
  m.mouse = p;
  if (!m.closed && !m.edit) m.cursor = p;
  const d = m.drag;
  if (d) {
    if (!d.moved && m.area === 'cells' && Math.hypot(e.clientX - d.screenX, e.clientY - d.screenY) < 4) return;
    const dx = p[0] - d.from[0], dy = p[1] - d.from[1], [fw, fh] = mkFrame(m);
    const mv = (q) => [Math.max(0, Math.min(fw, Math.round(q[0] + dx))), Math.max(0, Math.min(fh, Math.round(q[1] + dy)))];
    if (d.key === 'all') { m.pts = d.pts.map(mv); if (d.ruler) m.ruler = d.ruler.map(mv); }
    else if (d.key === 'pts' && m.kind === 'zone' && m.shape === 'circle' && d.i === 0) m.pts = d.pts.map(mv);      // центр круга несёт весь круг
    else m[d.key] = d[d.key].map((q, i) => (i === d.i ? mv(d[d.key][d.i]) : q));
    d.moved = true;
    m.moved = true; m.empty = m.sugarWhite = null; m.gallery = {empty:[], white:[]};                  // окно сдвинули — прежний снимок пустого к нему не подходит
  }
  mdDrawMark();
}

function mkUp() {
  const m = MD.mark;
  if (!m || !m.drag) return;
  m.justDragged = !!m.drag.moved;
  m.drag = null;
  mdMarkUi();
}

function mkMaskCells(m, cols, rows, liveCells) {
  return Array.from({length: cols * rows}, (_, i) => m.offCells.has(i) ? 'x' : (liveCells && liveCells[i] === '2' ? '2' : '0')).join('');
}

function mkToggleCell(m, p) {
  const grid = m.gauge && m.gk === 'grid' && m.pts.length === 2;
  if (!grid && !(m.kind === 'zone' && m.area === 'cells' && m.closed)) return false;
  const contour = grid ? ggShape(m.pts) : mkContour(m.shape, m.pts);
  const corners = grid || ['quad','rect'].includes(m.shape) ? contour : mkRectPts(...mkBox(contour));
  const cols = grid ? 12 : mkInt('mmBeltCols', 12), rows = grid ? 16 : mkInt('mmBeltRows', 16);
  const at = blProject(blOrder(corners));
  const inside = poly => {
    let hit = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [x,y] = poly[i], [a,b] = poly[j];
      if ((y > p[1]) !== (b > p[1]) && p[0] < (a-x)*(p[1]-y)/(b-y)+x) hit = !hit;
    }
    return hit;
  };
  if (!inside(contour)) return false;
  for (let y=0; y<rows; y++) for (let x=0; x<cols; x++) {
    if (!inside([at(x/cols,y/rows),at((x+1)/cols,y/rows),at((x+1)/cols,(y+1)/rows),at(x/cols,(y+1)/rows)])) continue;
    const i = y*cols+x;
    if (m.offCells.has(i)) m.offCells.delete(i);
    else if (m.offCells.size < cols*rows-1) m.offCells.add(i);
    mdDrawMark();
    return true;
  }
  return false;
}

function mkClick(e) {
  const m = MD.mark;
  if (!m) return;
  if (m.justDragged) { m.justDragged = false; return; }
  const p = mdMarkPoint(e);
  if (m.pip) { mkPick(p); return; }
  if (mkToggleCell(m, p)) return;
  if (m.edit && !(m.kind === 'zone' && !m.closed)) return;
  if (m.closed || (m.rods && m.pts.length >= 2)) return;
  if (m.kind === 'zone') {
    if (m.shape === 'rect' && m.pts.length === 1 && e.shiftKey) {           // квадрат: равные стороны в пикселях кадра
      const a = m.pts[0], s = Math.max(Math.abs(p[0] - a[0]), Math.abs(p[1] - a[1]));
      m.pts.push([a[0] + s * Math.sign(p[0] - a[0] || 1), a[1] + s * Math.sign(p[1] - a[1] || 1)]);
    } else m.pts.push(p);
    if ((m.shape === 'circle' || m.shape === 'rect') && m.pts.length === 2) m.closed = !!mkContour(m.shape, m.pts) || (m.pts.pop(), false);
    if (m.shape === 'quad' && m.pts.length === 4) { m.closed = true; m.pts = blOrder(m.pts); }
  } else {
    if (m.gauge && (m.gk === 'tube' || m.gk === 'grid' || m.ruler) && !m.edit && (m.gs || 'rect') === 'rect' && m.pts.length >= 2) return;     // прямоугольник — ровно два клика
    m.pts.push(p);
    if (m.gauge) ggMarkClicked(m);
  }
  mdMarkUi();
}

// убрать последнюю точку; у стёкол, когда точек нет, — вернуться к правке ранее замкнутого полигона
function mdMarkUndo() {
  const m = MD.mark;
  if (!m) return;
  if (m.edit && m.closed) return;
  if (m.kind === 'zone') {
    if (!m.pts.length) return;
    m.closed = false; m.pts.pop(); m.empty = m.sugarWhite = null; m.gallery = {empty:[], white:[]};
  } else if (m.edit) return;
  else if (m.glass && !m.pts.length && m.polys.length) m.pts = m.polys.pop();
  else if (m.gauge) ggMarkUndo(m);
  else m.pts.pop();
  mdMarkUi();
}

function mdMarkClose() {
  const m = MD.mark;
  if (!m) return;
  if (m.gauge) { ggMarkNext(m); return; }
  if (m.glass) {                                  // стёкла: замкнули полигон — следующий; второй замкнут — сохраняем
    if (m.pts.length < 3) return;
    m.polys.push(m.pts);
    m.pts = [];
    m.cursor = null;
    if (m.polys.length >= 2) { mdMarkSave(); return; }
    mdMarkUi();
    return;
  }
  if (m.kind !== 'zone' || m.closed || m.shape !== 'poly' || m.pts.length < 3) return;
  m.closed = true;
  m.cursor = null;
  mdMarkUi();
}

// ---------- замеры по кадру: пипетка и «сейчас пусто» ----------
async function mkSample(points, what) {
  const m = MD.mark, cam = mvCam(m.cam);
  const r = await mvJson('/api/motion/window_sample', { camera: m.cam, what, frame_size: mkFs(cam, m), points: points.map((p) => mkToCfg(cam, m, p)) });
  if (!r || r.error || r.detail) {
    if (MD.mark === m) { m.note = 'Замер не удался: ' + ((r && (r.detail || r.error)) || 'нет ответа') + '. Сервис движения должен быть обновлён.'; mdMarkUi(); }
    return null;
  }
  return MD.mark === m ? r : null;
}

async function mkPick(p) {
  const m = MD.mark, d = Math.max(3, Math.round(mkFrame(m)[0] / 250));
  m.pip = false; m.note = '';
  mdMarkUi();
  const r = await mkSample([[p[0] - d, p[1] - d], [p[0] + d, p[1] - d], [p[0] + d, p[1] + d], [p[0] - d, p[1] + d]], 'color');
  if (r && r.lab) { m.samples.push(r.lab); mdMarkUi(); }
}

async function mkSugarSample(kind, files) {
  const m = MD.mark;
  if (!m?.sugar || !m.closed || m.calibrating) return;
  const cam = mvCam(m.cam), poly = mkContour(m.shape, m.pts), gallery = m.gallery;
  const current = () => MD.mark === m && m.gallery === gallery && m.closed;
  const rows = gallery[kind];
  if (rows.length + (files?.length || 1) > 10) {
    m.note = 'Можно добавить ещё ' + (10-rows.length) + ' фото.'; mdMarkUi(); return;
  }
  if (!files && !confirm(kind === 'white' ? 'Лоток заполнен белым сахаром без комков?' : 'Лоток пустой?')) return;
  const errors = [];
  m.calibrating = true; m.note = ''; mdMarkUi();
  try {
    for (const file of files || [null]) {
      try {
        const ref = file ? await sgUpload(m.cam, poly.map(p => mkToCfg(cam,m,p)), mkFs(cam,m), kind, file)
          : (await mkSample(poly, 'sugar_' + kind))?.[kind];
        if (!current() || !ref) return;
        if (sgAccept(rows, ref)) {
          if (kind === 'white') m.sugarWhite = ref;
          else { m.empty = {empty:ref}; m.clearTray = false; }
        }
      } catch (e) { errors.push((file ? file.name + ' · ' : '') + e.message); }
    }
    if (current()) m.note = errors.length ? errors.join(' · ') : 'В галерее ' + rows.length + ' из 10';
  } finally { if (MD.mark === m) { m.calibrating = false; mdMarkUi(); } }
}

async function mkTakeEmpty() {
  const m = MD.mark, poly = mkContour(m.shape, m.pts);
  const current = () => MD.mark === m && m.closed && JSON.stringify(poly) === JSON.stringify(mkContour(m.shape, m.pts));
  if (!poly) return;
  m.force = true;
  await mdLoadMarkFrame();                       // показать то, что сейчас будем запоминать
  if (!current() || !confirm('Сейчас в окне ПУСТО? Программа запомнит этот вид и всё заметно отличающееся будет считать наличием.')) return;
  m.note = '';
  const r = await mkSample(poly, 'empty');
  if (current() && r && r.empty) { m.empty = r; mdMarkUi(); }
}

// ---------- правка готовой зоны ----------
function mkEdit(id) {
  const m = MD.mark, cam = mvCam(m.cam), z = cam && cam.zones.find((q) => q.id === id);
  if (!z) return;
  const kind = z.type === 'cycle' ? 'rods' : z.type === 'clarity' ? 'juice' : z.type === 'level' ? 'glass' : ggIs(z) ? 'gauge' : 'zone';
  m.opts = null;
  mdMarkSetKind(kind);
  if (!m.fw) { m.pending = id; mdMarkUi(); return; }          // кадра ещё нет: откроем, когда придёт
  const at = (p) => mkFromCfg(cam, m, p);
  m.edit = id;
  if (kind === 'rods' || kind === 'juice') {
    m.pts = [at(z.center)];
    m.rodPct = Math.round(z.radius / mkFs(cam, m)[0] * 1000) / 10;
    mdEl('mmRodR').min = 0.5; mdEl('mmRodR').step = 0.1; mdEl('mmRodR').value = m.rodPct; mdEl('mmRodRv').textContent = m.rodPct + ' %';
  } else if (kind === 'glass') {
    m.pts = z.points.map(at); m.closed = true;
  } else if (kind === 'gauge') {
    Object.assign(m, { gk: z.type, dir: z.direction || 'up', dirTouched: true, pts: z.points.map(at), ruler: z.ruler ? z.ruler.map(at) : null });
    m.rulerPts = m.ruler ? m.ruler.slice() : null;
  } else {
    const belt = z.type === 'belt';
    const poly = (z.outline || z.points).map(at);
    const shape = z.shape || (belt ? (z.outline ? 'poly' : 'quad') : poly.length === 4 ? 'quad' : 'poly');
    const mm = new Set();
    if (belt) { mm.add('presence'); mm.add('motion'); } else { if (z.motion !== false) mm.add('motion'); if (z.fill_metric && z.fill_metric !== 'off') mm.add('presence'); }
    if (z.color) mm.add('color');
    Object.assign(m, { shape, area: belt ? 'cells' : 'whole', mm, pts: mkHandles(shape, poly), closed: true, moved: false,
      sign: z.fill_metric && z.fill_metric !== 'off' ? z.fill_metric : 'empty', samples: z.color ? mkClone(z.color.samples || []) : [], tol: z.color ? z.color.tol : 12 });
    if (z.sugar) { mkSetSugar(m, z.sugar); m.gallery = structuredClone(sgList(z)); m.galleryKey = sgKey(z); }
    m.orig = JSON.stringify(m.pts);
    mdEl('mmName').value = z.name;
    mdEl('mmType').value = z.type === 'presence' ? 'presence' : 'motion';
    mdEl('mmMetric').value = z.metric || 'diff';
    if (belt) { m.offCells = new Set(z.off_cells || []); mdEl('mmBeltCols').value = blVal(z, 'cols'); mdEl('mmBeltRows').value = blVal(z, 'rows'); }
  }
  mdMarkUi();
}

const mkFreeId = (cam, pre) => { let n = 1; while (cam.zones.some((z) => z.id === pre + n) || (cam.groups || []).some((q) => q.id === pre + n)) n += 1; return pre + n; };

// копия зоны: те же настройки, чуть в стороне, без адресов ПЛК — и сразу на правку
function mkCopy() {
  const m = MD.mark, cam = mvCam(m.cam), z = cam && cam.zones.find((q) => q.id === m.edit);
  if (!z || z.sugar) return;
  const c = mkClone(z);
  c.id = mkFreeId(cam, { cycle: 'rod', clarity: 'j', belt: 'belt', gate: 'gate', tube: 'tube' }[z.type] || 'z');
  c.name = (z.name + ' (копия)').slice(0, 80);
  ['out', 'rpm_out', 'color_out'].forEach((k) => { if (k in c) c[k] = null; });
  const fs = mkFs(cam, m), d = Math.round(fs[0] * 0.03);
  const shift = (p) => [Math.min(fs[0], p[0] + d), Math.min(fs[1], p[1] + d)];
  if (c.center) c.center = shift(c.center);
  ['points', 'outline', 'ruler'].forEach((k) => { if (c[k] && c[k].length) c[k] = c[k].map(shift); });
  delete c.empty;
  if (c.base) c.base = {};
  mdEdit(() => { cam.zones.push(c); if (c.type === 'belt') blAddSeconds(cam, c); }, true);
  mkEdit(c.id);
  m.note = 'Копия создана: передвиньте её на место и нажмите «Сохранить».';
  mdMarkUi();
}

// ---------- сохранение ----------
// новое окно по выбранному слева; fs-точки уже посчитаны
function mkBuild(m, cam) {
  const toCfg = (p) => mkToCfg(cam, m, p);
  const poly = mkContour(m.shape, m.pts).map(toCfg);
  const P = m.mm.has('presence'), C = m.mm.has('color'), M = m.mm.has('motion');
  const color = C ? { color: { samples: mkClone(m.samples), tol: m.tol, on: MK_THR_COLOR[0], off: MK_THR_COLOR[1] }, color_out: null } : {};
  if (m.area === 'cells') {
    const four = m.shape === 'quad' || m.shape === 'rect';
    const [a, b] = mkBox(poly);
    return Object.assign({ type: 'belt', enabled: true, metric: 'flow', shape: m.shape, cols: mkInt('mmBeltCols', 12), rows: mkInt('mmBeltRows', 16), off_cells: Array.from(m.offCells), base: {},
      points: blOrder(four ? poly : mkRectPts(a, b)), out: null }, four ? {} : { outline: poly }, color);
  }
  const metric = mdEl('mmMetric').value, type = M ? mdEl('mmType').value : 'motion';
  const z = Object.assign({ type, enabled: true, metric, shape: m.shape, points: poly, motion: M,
    on: MD_THR[metric][0], off: MD_THR[metric][1], invert: type === 'presence', smooth: 5, frames_to_on: 3, frames_to_off: 4, blur: 5, flicker_comp: true, out: null }, color);
  z.fill_metric = P ? m.sign : 'off';
  if (P) Object.assign(z, mkFillDefaults(m));
  if (m.sugar) {
    z.fill_on = 30; z.fill_off = 15;
    z.sugar = {...mkSugarSettings(), presence: 'percent', auto_zero: mdEl('mmAutoZero').checked};
    sgApply(z, m.gallery);
  }
  return z;
}

// пороги признака «наличие»: у «сравнить с пустым» они приходят вместе со снимком, у остальных их задаёт «обучить» в карточке
function mkFillDefaults(m) {
  const empty = m.sign === 'empty';
  return Object.assign({ fill_invert: m.sign === 'tex', fill_on: empty ? (m.empty ? m.empty.fill_on : 12) : 0, fill_off: empty ? (m.empty ? m.empty.fill_off : 9) : 0 },
    empty && m.empty ? { empty: m.empty.empty } : {});
}

function mkSetSugar(m, cfg) {
  m.sugar = true;
  m.sugarWhite = cfg.white || null;
  mdEl('mmAutoZero').checked = cfg.auto_zero !== false;
  mdEl('mmSugarCols').value = cfg.cols;
  mdEl('mmSugarRows').value = cfg.rows;
  mdEl('mmYellow').value = cfg.yellow;
}

function mkSugarSettings() {
  return {cols: mkInt('mmSugarCols', 5), rows: mkInt('mmSugarRows', 3),
    yellow: Math.max(1, Math.min(50, Number(mdEl('mmYellow').value) || 5))};
}

function mkSaveZone(m, cam) {
  if (mkMissing(m)) return;
  const name = mdEl('mmName').value.trim();
  if (m.sugar && m.edit && (!mkOld(m, cam)?.sugar || sgKey(mkOld(m, cam)) !== m.galleryKey)) {
    m.note = 'Зона изменилась. Откройте разметку заново.'; mdMarkUi(); return;
  }
  if (m.sugar && m.edit && m.moved && Object.values(sgList(mkOld(m, cam))).some(a => a.length) &&
      !confirm('Границы изменились. Прежние эталоны не подходят к новой зоне и будут удалены. Продолжить?')) return;
  if (m.sugar && !mkCurEmpty(m, cam) &&
      !confirm('Нет эталона пустого лотка. Наличие и заполнение сахара измеряться не будут. Сохранить только цвет?')) return;
  const next = mkBuild(m, cam);
  if (m.sugar) { MD.tab = 'juice'; MD.key = ''; }
  if (!cam.frame_size) cam.frame_size = mkFrame(m);
  const old = m.edit && cam.zones.find((z) => z.id === m.edit);
  mkApplyOuts(m, next, [next.color ? 'color_out' : '', next.type === 'belt' ? 'out' : ''].filter(Boolean));
  if (!old) {
    mdEdit(() => {
      next.id = mkFreeId(cam, next.type === 'belt' ? 'belt' : 'z');
      next.name = name || (next.type === 'belt' ? 'Лента ' : 'Зона ') + next.id.replace(/\D/g, '');
      cam.zones.push(next);
      if (next.type === 'belt') blAddSeconds(cam, next);
    }, true);
    log.success('КЗ: зона добавлена', { serial: cam.id });
    closeMarkModal();
    return;
  }
  const wasBelt = old.type === 'belt', isBelt = next.type === 'belt';
  const moved = m.moved || JSON.stringify(m.pts) !== m.orig || old.shape !== m.shape && !!old.shape;
  if (wasBelt !== isBelt) {
    const own = wasBelt ? blSecGroup(cam, old) : null;
    const used = (cam.groups || []).filter((g) => g !== own && (g.zones || []).includes(old.id));
    if (used.length) { m.note = 'Нельзя сменить «целиком / по клеткам»: зона входит в вычисление «' + used[0].name + '». Сначала уберите её оттуда.'; mdMarkUi(); return; }
    if (!confirm('Сменить «целиком / по клеткам» у зоны «' + old.name + '»? Пороги и эталон настроятся заново.')) return;
  }
  mdEdit(() => {
    const keep = { id: old.id, name: name || old.name, enabled: old.enabled, out: old.out || null };
    if (wasBelt !== isBelt) {
      if (wasBelt) { const g = blSecGroup(cam, old); if (g) cam.groups.splice(cam.groups.indexOf(g), 1); }
      if (keep.out && !['bit', 'state'].includes(keep.out.value || 'bit')) keep.out = null;
      const z = Object.assign(next, keep, { color_out: next.color ? old.color_out || null : undefined });
      mkApplyOuts(m, z, [next.color ? 'color_out' : '', isBelt ? 'out' : ''].filter(Boolean));
      cam.zones.splice(cam.zones.indexOf(old), 1, z);
      if (isBelt) blAddSeconds(cam, z);
      return;
    }
    old.name = keep.name;
    if (next.sugar) old.sugar = next.sugar;
    old.shape = m.shape;
    if (moved) { old.points = next.points; if (isBelt) { if (next.outline) old.outline = next.outline; else delete old.outline; old.off_cells = []; old.base = {}; } }
    if (isBelt) {
      if (old.cols !== next.cols || old.rows !== next.rows) Object.assign(old, { cols: next.cols, rows: next.rows, off_cells: [], base: {} });
      old.off_cells = next.off_cells;
    } else {
      if (old.metric !== next.metric) Object.assign(old, { metric: next.metric, on: next.on, off: next.off });
      Object.assign(old, { type: next.type, invert: next.type === old.type ? old.invert : next.invert, motion: next.motion });
      if ((old.fill_metric || 'off') !== next.fill_metric) {
        delete old.empty;
        Object.assign(old, { fill_metric: next.fill_metric, fill_on: 0, fill_off: 0 }, next.fill_metric !== 'off' ? mkFillDefaults(m) : {});
      } else if (next.fill_metric === 'empty') {
        if (m.empty) Object.assign(old, { empty: m.empty.empty });
        else if (moved || m.clearTray) delete old.empty;
      }
    }
    if (next.color) old.color = Object.assign({}, next.color, old.color ? { on: old.color.on, off: old.color.off } : {});
    else { delete old.color; delete old.color_out; }
    mkApplyOuts(m, old, [next.color ? 'color_out' : '', isBelt ? 'out' : ''].filter(Boolean));
  }, true);
  log.success('КЗ: зона изменена', { serial: cam.id });
  closeMarkModal();
}

// два вала: две зоны-цикла и группа mirror (синхронность); центры — кликнутые точки в пикселях кадра разметки
function mdMarkSaveRods(m, cam) {
  if (m.pts.length < 2) return;
  const pts = m.pts.slice(0, 2).sort((p, q) => p[0] - q[0]);          // левый вал — первый
  mdEdit(() => {
    const fs = mkFs(cam, m);
    cam.frame_size = fs;
    const ids = [mkFreeId(cam, 'rod'), null];
    const mk = (id, name, p) => ({ id, name, enabled: true, type: 'cycle', metric: 'flow', points: [], on: 0, off: 0, invert: false, track_flow: false, smooth: 3,
      frames_to_on: 1, frames_to_off: 1, blur: 0, flicker_comp: false, out: null, center: mkToCfg(cam, m, p), radius: mdRodRadius(fs, m.rodPct) });
    cam.zones.push(mk(ids[0], window.TRAINER ? 'Вал 1' : 'Вал левый', pts[0]));       // в тренажёре валы называют по номеру
    ids[1] = mkFreeId(cam, 'rod');
    cam.zones.push(mk(ids[1], window.TRAINER ? 'Вал 2' : 'Вал правый', pts[1]));
    cam.groups = cam.groups || [];
    cam.groups.push({ id: mkFreeId(cam, 'sync'), name: 'Синхронность валов', type: 'mirror', zones: ids, mode: 'mirror', ref: 0, tol: 10, frames_to_on: 3, frames_to_off: 5, out: null });
  }, true);
  log.success('КЗ: валы добавлены', { serial: cam.id });
  closeMarkModal();
}

// правка прибора: меняется только геометрия, всё настроенное остаётся
function mkSaveDevice(m, cam) {
  const z = cam.zones.find((q) => q.id === m.edit);
  if (!z) return;
  const toCfg = (p) => mkToCfg(cam, m, p);
  if (m.gauge && m.ruler && !ggRulerOk(ggQuad(m.ruler.map(toCfg), 'up'))) { m.note = 'Линейка должна стоять вертикально: два угла внизу, два вверху.'; mdMarkUi(); return; }
  mdEdit(() => {
    if (m.rods || m.juice) {
      z.center = toCfg(m.pts[0]);
      if (m.radiusTouched) z.radius = Math.max(m.rods ? 20 : 3, mdRodRadius(mkFs(cam, m), m.rodPct));
      mkApplyOuts(m, z, m.rods ? ['out', 'rpm_out'] : ['out']);
    } else if (m.gauge) {
      const shape = ggShape(m.pts);
      z.points = (shape.length === 4 ? ggQuad(shape, z.type === 'tube' ? m.dir : 'up') : shape).map(toCfg);
      if (z.type === 'tube') z.direction = m.dir; else z.ruler = ggQuad(m.ruler.map(toCfg), 'up');
    } else z.points = m.pts.map(toCfg);
  }, true);
  log.success('КЗ: разметка изменена', { serial: cam.id, zone: z.id });
  closeMarkModal();
}

function mdMarkSave() {
  const m = MD.mark, cam = m && mvCam(m.cam);
  if (!cam) return;
  const [fw, fh] = mkFrame(m);
  if (m.kind === 'zone') mkSaveZone(m, cam);
  else if (m.edit) mkSaveDevice(m, cam);
  else if (m.rods) mdMarkSaveRods(m, cam);
  else if (m.gauge) ggMarkSave(m, cam, fw, fh);
  else if (m.juice) jcMarkSave(m, cam, fw, fh);
  else lvMarkSave(m, cam, fw, fh);
}

function mkEnter() {
  const m = MD.mark;
  if (m.edit) { mdMarkSave(); return; }
  if (m.glass) { if (m.pts.length >= 3) mdMarkClose(); else if (m.polys.length) mdMarkSave(); }
  else if (m.rods) { if (m.pts.length >= 2) mdMarkSave(); }
  else if (m.gauge) ggMarkEnter(m);
  else if (m.juice) { if (m.pts.length) mdMarkSave(); }
  else if (!m.closed) mdMarkClose();
  else mdMarkSave();
}

// ---------- привязка к странице (зовётся из initMotionDock) ----------
function mkInit() {
  mdEl('mmSign').innerHTML = MK_SIGNS.map(([v, t]) => `<option value="${v}">${t}</option>`).join('');
  mdEl('mmPresets').innerHTML = Object.entries(MK_PRESETS).map(([k, p]) => `<button type="button" data-mm-preset="${k}">${p.label}</button>`).join('');
  const cv = mdEl('mmCanvas');
  cv.addEventListener('mousedown', mkDown);
  cv.addEventListener('mousemove', mkMove);
  window.addEventListener('mouseup', mkUp);
  cv.addEventListener('click', mkClick);
  cv.addEventListener('mouseleave', () => { if (MD.mark) { MD.mark.mouse = null; mdDrawLoupe(); } });
  cv.addEventListener('contextmenu', (e) => { e.preventDefault(); mdMarkUndo(); });
  mdEl('mmImg').addEventListener('load', mdDrawMark);
  mdEl('motionMarkModal').addEventListener('click', (e) => {
    const m = MD.mark, b = e.target.closest('button');
    if (!m || !b || b.disabled) return;
    const d = b.dataset;
    if (d.jmode) {
      if (m.edit || (d.jmode === 'sugar') === m.sugar) return;
      if (d.jmode === 'cups') { mdMarkSetKind('juice'); return; }
      mdMarkSetKind('zone');
      mkSetSugar(m, {cols: 5, rows: 3, yellow: 5});
      m.mm = new Set(['presence']); m.shape = 'rect';
      mdEl('mmName').value = 'Сахар';
      mdMarkUi();
      return;
    }
    if (d.mmKind) {
      if (m.sugar && d.mmKind === 'juice') return;
      if (m.sugar && d.mmKind === 'zone') { mdMarkSetKind('zone'); return; }
      if (m.edit || (d.mmKind === 'gauge' ? !(m.gauge || m.glass) : m.kind !== d.mmKind)) { m.edit = null; mdMarkSetKind(d.mmKind); }
    }
    else if (d.mmPreset) mkPreset(d.mmPreset);
    else if (d.mmM) { if (m.mm.has(d.mmM)) m.mm.delete(d.mmM); else m.mm.add(d.mmM); m.pip = false; mdMarkUi(); }
    else if (d.mmShape) { if (m.shape !== d.mmShape) { Object.assign(m, { shape: d.mmShape, pts: [], closed: false, empty: null, sugarWhite: null, gallery: {empty:[],white:[]}, moved: true }); mdMarkUi(); } }
    else if (d.mmArea) { m.area = d.mmArea; mdMarkUi(); }
    else if (d.ggs) { if (m.gauge && (m.gs || 'rect') !== d.ggs) { m.gs = d.ggs; m.pts = []; m.cursor = null; mdMarkUi(); } }
    else if (d.ggk) {                                             // вид уровнемера: смена начинает разметку заново
      if (d.ggk === 'glass') mdMarkSetKind('glass');
      else { if (!m.gauge) mdMarkSetKind('gauge'); Object.assign(m, { gk: d.ggk, offCells: new Set(), gs: 'rect', pts: [], ruler: null, cursor: null, dirTouched: false, dir: 'up' }); mdMarkUi(); }
    } else if (d.mmEdit) mkEdit(d.mmEdit);
    else if (d.mmSample) { m.samples.splice(Number(d.mmSample), 1); mdMarkUi(); }
    else if (b.id === 'mmPip') { m.pip = !m.pip; mdMarkUi(); mdLoadMarkFrame(); }
    else if (b.id === 'mmEmpty') m.sugar ? mkSugarSample('empty') : mkTakeEmpty();
    else if (b.id === 'mmCopy') mkCopy();
    else if (b.id === 'mmDel') mkDelete();
  });
  mdEl('mmPlc').addEventListener('change', (e) => { if (e.target.dataset.f !== 'oaddr') mkOnPlc(e.target); });
  mdEl('mmPlc').addEventListener('input', (e) => { if (e.target.dataset.f === 'oaddr') mkOnPlc(e.target); });
  mdEl('mmSign').addEventListener('change', (e) => { const m = MD.mark; if (!m) return; m.sign = e.target.value; m.empty = null; e.target.blur(); mdMarkUi(); });
  mdEl('mmTol').addEventListener('input', (e) => { const m = MD.mark; if (!m) return; m.tol = Number(e.target.value) || 12; mdEl('mmTolV').textContent = m.tol; mkLive(); });
  mdEl('mmRodR').addEventListener('input', (e) => {
    if (!MD.mark) return;
    MD.mark.rodPct = Number(e.target.value) || 17;
    MD.mark.radiusTouched = true;
    mdEl('mmRodRv').textContent = MD.mark.rodPct + ' %';
    mdDrawMark();
  });
  mdEl('mmDir').addEventListener('change', (e) => { const m = MD.mark; if (!m) return; m.dir = e.target.value; m.dirTouched = true; e.target.blur(); mdMarkUi(); });
  mdEl('mmWhite').onclick = () => mkSugarSample('white');
  for (const [kind, btn, input, clear] of [['white','mmWhitePhoto','mmWhiteFile','mmWhiteClear'],['empty','mmPhoto','mmFile','mmClearTray']]) {
    mdEl(btn).onclick = () => mdEl(input).click();
    mdEl(input).onchange = e => {
      const files = Array.from(e.target.files); e.target.value = '';
      if (files.length) mkSugarSample(kind, files);
    };
    mdEl(clear).onclick = () => {
      const m = MD.mark;
      if (m.calibrating || !confirm('Отключить все эталоны этого вида? Включить их можно в галерее.')) return;
      m.gallery[kind].forEach(r => { r.enabled = false; });
      if (kind === 'white') m.sugarWhite = null;
      else Object.assign(m, {empty:null, clearTray:true});
      m.note = ''; mdMarkUi();
    };
  }
  ['mmSugarCols', 'mmSugarRows', 'mmYellow'].forEach(id => mdEl(id).addEventListener('input', () => {
    if (MD.mark?.sugar) mdMarkUi();
  }));
  ['mmBeltCols', 'mmBeltRows'].forEach((id) => mdEl(id).addEventListener('input', () => { if (MD.mark) MD.mark.offCells.clear(); mdDrawMark(); }));
  mdEl('mmUndo').addEventListener('click', mdMarkUndo);
  mdEl('mmCancel').addEventListener('click', closeMarkModal);
  mdEl('mmX').addEventListener('click', closeMarkModal);
  mdEl('mmClose').addEventListener('click', mdMarkClose);
  mdEl('mmOk').addEventListener('click', mdMarkSave);
  document.addEventListener('keydown', (e) => {
    if (!MD.mark) return;
    if (e.key === 'Escape') { if (MD.mark.pip) { MD.mark.pip = false; mdMarkUi(); } else closeMarkModal(); }
    else if (e.key === 'Enter' && !/SELECT|TEXTAREA|BUTTON/.test((e.target || {}).tagName || '')) { e.preventDefault(); mkEnter(); }
  });
  window.addEventListener('resize', mdDrawMark);
}
