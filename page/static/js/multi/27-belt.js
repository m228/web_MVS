// Лента по клеткам (зона type=belt, motion_service/motion_belt.py): разметка по четырём углам, карточка зоны, клетки на картинке.
// Состояние клетки в живых данных: x выключена, 0 пусто, 1 стоит, 2 идёт.

const BL_VALUES = [['bit', 'идёт 0/1'], ['state', 'состояние 0/1/2'], ['fill', 'занято, %'], ['present', 'есть 0/1'], ['stop', 'лента не движется 0/1']];
const BL_VALUE_HELP = 'Что писать в регистр:\n• идёт — 1, когда материал есть и движется\n• состояние — 0 пусто, 1 стоит, 2 идёт\n• занято — доля клеток с материалом, 0–100\n• есть — 1, когда занято не меньше порога\n• лента не движется — 1, когда камера жива, а движения материала нет дольше заданного времени. Пустая лента тоже считается: по картинке пустую идущую и пустую стоящую не различить';
const BL_AGG = [['fill', 'по наполнению'], ['majority', 'пока идёт']];
const BL_AGG_HELP = '• по наполнению — секунда весит долю занятых клеток: пол ленты свободно всю минуту — 30 с. Лента не движется — 0\n• пока идёт — секунда целиком, если горит «идёт», сколько бы клеток ни было занято';
const BL_WHITE = [['auto', 'в темноте и в ч/б'], ['always', 'всегда'], ['never', 'никогда']];
const BL_CELL = { 1: 'rgba(250,204,21,.38)', 2: 'rgba(74,222,128,.40)', x: 'rgba(0,0,0,.45)' };
const BL_STATE = [['e', 'пусто'], ['p', 'стоит'], ['m', 'идёт']];
// значения по умолчанию для полей, которых у только что размеченной зоны ещё нет (их проставит сервис)
const BL_DEF = { cols: 12, rows: 16, fill_on_pct: 10, move_on_pct: 5, stop_s: 10, cell_flow: 0.3, smooth: 5, frames_to_on: 3, frames_to_off: 4, grain_thr: 4.5, white_mode: 'auto', white: 140, white_ir: 112, dark_level: 80 };
const blVal = (z, f) => (z[f] == null ? BL_DEF[f] : z[f]);

// четыре угла в порядке: верх-лево, верх-право, низ-право, низ-лево (как motion_belt.order_corners)
function blOrder(pts) {
  const cx = pts.reduce((s, p) => s + p[0], 0) / 4, cy = pts.reduce((s, p) => s + p[1], 0) / 4;
  const q = pts.slice(0, 4).sort((a, b) => Math.atan2(a[1] - cy, a[0] - cx) - Math.atan2(b[1] - cy, b[0] - cx));
  let k = 0;
  q.forEach((p, i) => { if (p[0] + p[1] < q[k][0] + q[k][1]) k = i; });
  return q.slice(k).concat(q.slice(0, k));
}

// перспектива «единичный квадрат → четырёхугольник»: (u, v) в долях ленты → точка кадра
function blProject(q) {
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = q;
  const dx1 = x1 - x2, dx2 = x3 - x2, dy1 = y1 - y2, dy2 = y3 - y2, sx = x0 - x1 + x2 - x3, sy = y0 - y1 + y2 - y3;
  const den = dx1 * dy2 - dx2 * dy1 || 1;
  const g = (sx * dy2 - dx2 * sy) / den, h = (dx1 * sy - sx * dy1) / den;
  const a = x1 - x0 + g * x1, b = x3 - x0 + h * x3, d = y1 - y0 + g * y1, e = y3 - y0 + h * y3;
  return (u, v) => { const w = g * u + h * v + 1; return [(a * u + b * v + x0) / w, (d * u + e * v + y0) / w]; };
}

// клетки и сетка на любом холсте; quad — углы уже в точках холста
function blPaintCells(ctx, quad, cols, rows, cells, line) {
  const at = blProject(blOrder(quad));
  const poly = (pts) => { ctx.beginPath(); pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]))); ctx.closePath(); };
  if (cells && cells.length === cols * rows) {
    for (let i = 0; i < cells.length; i += 1) {
      const col = BL_CELL[cells[i]];
      if (!col) continue;
      const x = i % cols, y = Math.floor(i / cols);
      poly([at(x / cols, y / rows), at((x + 1) / cols, y / rows), at((x + 1) / cols, (y + 1) / rows), at(x / cols, (y + 1) / rows)]);
      ctx.fillStyle = col; ctx.fill();
    }
  }
  if (line) {
    ctx.strokeStyle = line; ctx.lineWidth = 1; ctx.beginPath();
    for (let x = 1; x < cols; x += 1) { const a = at(x / cols, 0), b = at(x / cols, 1); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
    for (let y = 1; y < rows; y += 1) { const a = at(0, y / rows), b = at(1, y / rows); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
    ctx.stroke();
  }
}

const BL_GLASS_LABELS = ['Сок', 'Пена', 'Пусто'];
const BL_GLASS_DEFAULT = ['#805311','#b3a493','#231a19'];
const glassText = g => g.auto && g.juice != null
  ? 'Сок ' + g.juice.toLocaleString('ru-RU') + ' %' + (g.windows.filter(x => x != null).length === 1 ? ' · одно окно' : '')
  : g.juice_only ? "Сок до верхней отметки или выше" : g.foam_only ? "Всё стекло в пене" : (g.juice == null ? "Сок —" : "Сок " + g.juice.toLocaleString("ru-RU") + " %") + (g.surface == null || g.surface === g.juice ? "" : (g.juice == null ? " · край пустоты " : " · верх пены ") + g.surface + "%");
const blText = (lz) => (!lz ? '' : lz.glass ? glassText(lz.glass) : BL_STATE[lz.state || 0][1] + ' · занято ' + Math.round(lz.fill_pct || 0) + ' %');

// плитка камеры
function drawBeltOnTile(ctx, z, cam, g, lz, st, problem) {
  const pts = zonePointsOnTile(z, cam, g);
  const cols = blVal(z, 'cols'), rows = blVal(z, 'rows');
  const live = lz && !problem && lz.cells;
  const off = new Set(z.off_cells || []);
  const cells = live ? lz.cells : Array.from({ length: cols * rows }, (_, i) => (off.has(i) ? 'x' : '0')).join('');
  blPaintCells(ctx, pts, cols, rows, z.outline ? cells.replace(/x/g, '0') : cells, z.glass_colors ? 'rgba(255,255,255,.38)' : null);
  const q = blOrder(pts);
  ctx.strokeStyle = MV_COLORS[mvZoneMode(st, lz)][0];
  ctx.lineWidth = 2; ctx.beginPath();
  q.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
  ctx.closePath(); ctx.stroke();
  if (live && lz.glass) {
    const at = blProject(q);
    for (const [level, color] of [[lz.glass.surface, '#69dcff'], [lz.glass.juice, '#ffc65c']]) {
      if (level == null) continue;
      const v = 1 - level / 100;
      ctx.strokeStyle = color; ctx.beginPath(); ctx.moveTo(...at(0, v)); ctx.lineTo(...at(1, v)); ctx.stroke();
    }
  }
  const label = z.name + (lz && !problem ? '  ' + blText(lz) : '');
  ctx.lineWidth = 3; ctx.strokeStyle = '#000'; ctx.strokeText(label, q[0][0] + 4, q[0][1] + 15);
  ctx.fillStyle = '#fff'; ctx.fillText(label, q[0][0] + 4, q[0][1] + 15); ctx.lineWidth = 2;
}

// ---------- карточка зоны ----------
// «секунды в минуте» — обычное вычисление «наработка за окно» из одной этой зоны с окном 60 и шкалой 60
const blSecGroup = (cam, z) => (cam.groups || []).find((g) => g.type === 'worktimer' && g.zones.length === 1 && g.zones[0] === z.id);
function blAddSeconds(cam, z) {
  cam.groups = cam.groups || [];
  let n = 1;
  while (cam.groups.some((g) => g.id === 'sec' + n) || cam.zones.some((q) => q.id === 'sec' + n)) n += 1;
  cam.groups.push({ id: 'sec' + n, name: z.name + ' · секунд в минуте', type: 'worktimer', zones: [z.id], window_s: 60, scale: 60, min_active: 1, agg: 'fill', out: null });
}

function blCardHtml(cam, z, i) {
  const a = `data-md="z" data-cam="${escapeHtml(cam.id)}" data-i="${i}"`;
  const k = escapeHtml(cam.id + '-' + z.id);
  const open = MD.open[k] ?? MD.openAll;
  const num = (f, attrs) => mdNum(`${a} data-f="bl:${f}"`, blVal(z, f), attrs);
  const row = (label, body, title) => `<div class="md-zone__row"><span class="md-lbl"${title ? ` title="${title}"` : ''}>${label}</span>${body}</div>`;
  if (z.glass_colors) {
    const chips = BL_GLASS_LABELS.map((label,j) => `<button type="button" class="btn-secondary md-x" ${a} data-f="bl:pick${j}"><i class="sh-dot" style="background:${escapeHtml(z.glass_colors[j])}"></i> ${label}</button>`).join('');
    const others = cam.zones.filter(zone => zone.glass_colors);
    return `<div class="md-zr grid-gauge${open ? ' is-open' : ''}" id="md-zr-${k}">
      <div class="grid-gauge-head">
        <button type="button" class="grid-gauge-next md-zr__nm" ${a} data-f="bl:nextzone" title="${others.length > 1 ? 'Следующая зона' : 'Настройки зоны'}"><b>${escapeHtml(z.name)}</b><span class="md-zr__pill" id="md-zp-${k}">–</span></button>
        <div class="md-zone__chart"><canvas id="md-ch-${k}" data-mini="1" height="40"></canvas></div>
        <button type="button" class="grid-gauge-expand" ${a} data-f="bl:expandzone" aria-label="Настройки зоны" aria-expanded="${!!open}">⌄</button>
      </div>
      <div class="grid-gauge-fold"><div class="grid-gauge-clip"><div class="md-zr__det grid-gauge-settings">
        <canvas class="bl-grid" id="bl-grid-${k}" data-cam="${escapeHtml(cam.id)}" data-i="${i}" width="200" height="${Math.round(200 * blVal(z,'rows') / blVal(z,'cols'))}" title="Нажмите на клетку, чтобы исключить её или вернуть"></canvas>
        <div>${row('Название', `<input type="text" ${a} data-f="name" value="${escapeHtml(z.name)}">`)}
          ${row('Уровнемер', `<select ${a} data-f="bl:glass"><option value="1">по сетке</option><option value="">выкл</option></select>`)}
          ${row('Сетка', num('cols','min="2" max="40"') + ' × ' + num('rows','min="2" max="40"'))}
          ${row('Движение от', num('cell_flow','min="0.01" step="0.05"'))}
          ${row('Цвета', `<select ${a} data-f="bl:glass_auto"><option value="1">авто по окнам</option><option value="" ${z.glass_auto === false ? 'selected' : ''}>вручную</option></select>`)}
          ${z.glass_auto === false ? row('Образцы', `<span class="grid-gauge-chips">${chips}</span>`) :
            `<div id="bl-read-${k}" class="grid-read" title="Отключите столбцы сетки между окнами. Подгонка цветов занимает две минуты.">Автоподгонка…</div>`}
          <button type="button" class="btn-secondary md-x" ${a} data-f="del">удалить уровнемер</button>
        </div></div></div></div></div>`;
  }
  const sec = blSecGroup(cam, z);
  const bases = Object.keys(z.base || {}).map((m) => (m === 'ir' ? 'ч/б' : 'цвет'));
  const out = mdOutCell(z.out, a) + (z.out ? `<select ${a} data-f="oval" title="${BL_VALUE_HELP}">${mdSel(BL_VALUES, z.out.value || 'bit')}</select>` : '');
  return `<div class="md-zr${open ? ' is-open' : ''}" id="md-zr-${k}" data-st="n">
    <div class="md-zr__head" data-zt="${k}" title="Нажмите, чтобы раскрыть настройки ленты">
      <span class="md-zr__bar"></span>
      <div class="md-zr__nm"><b>${escapeHtml(z.name)}</b><span class="md-zr__pill" id="md-zp-${k}">–</span></div>
      <div class="md-zr__gz" ${z.glass_colors ? 'style="display:none"' : ''}>${z.color ? mdColorGlHtml(k) : ''}<div class="md-gl"><span>занято</span><i id="md-gm-${k}"></i><em id="md-zv-${k}">–</em></div>${sec ? `<div class="md-gl"><span>с/мин</span><i id="bl-sg-${k}"></i><em id="bl-sv-${k}">–</em></div>` : ''}</div>
      <div class="md-zone__chart" ${z.glass_colors ? 'style="display:none"' : ''}><canvas id="md-ch-${k}" data-mini="1" height="40"></canvas></div>
      <span class="md-zr__chev">⌄</span>
    </div>
    <div class="md-zr__det md-zr__det--belt">
      <div class="md-zr__col">
        ${row('название', `<input type="text" ${a} data-f="name" value="${escapeHtml(z.name)}" title="${escapeHtml(z.id)}" />`)}
        ${row('есть от, %', num('fill_on_pct', 'min="0.1" max="100" step="1"'), 'Занято не меньше этой доли клеток — «есть», меньше — «нет»')}
        ${row('идёт от, %', num('move_on_pct', 'min="0.1" max="100" step="1"'), 'Клеток с движущимся материалом не меньше этой доли — «идёт»')}
        ${row('стоит через, с', num('stop_s', 'min="0" max="3600" step="1"'), 'Через столько секунд без движения материала выставляется «лента не движется»')}
        ${z.glass_colors ? '' : row('в ПЛК', out)}
        ${row('секунд в минуте', sec ? mdOutCell(sec.out, a, false, 'g', [['', 'не писать'], ['holding', 'регистр']]) : `<button type="button" class="btn-secondary md-x" ${a} data-f="bl:addsec">считать</button>`, 'Учтённые секунды за последнюю минуту')}
        ${sec ? row('секунды считать', `<select ${a} data-f="bl:agg" title="${BL_AGG_HELP}">${mdSel(BL_AGG, sec.agg === 'fill' ? 'fill' : 'majority')}</select>`, BL_AGG_HELP) : ''}
      </div>
      <div class="md-zr__col">
        ${row('Уровнемер', `<select ${a} data-f="bl:glass"><option value="">выкл</option><option value="1" ${z.glass_colors ? 'selected' : ''}>по сетке</option></select>`)}
        <canvas class="bl-grid" id="bl-grid-${k}" data-cam="${escapeHtml(cam.id)}" data-i="${i}" width="240" height="${Math.round(240 * Math.min(1.5, Math.max(0.5, blVal(z, 'rows') / blVal(z, 'cols'))))}" title="Клетки ленты: жёлтые — стоит, зелёные — идёт. Щелчок выключает клетку (блик, ролик, борт) и включает обратно"></canvas>
        <div class="md-zone__row"><button type="button" class="btn-secondary md-x" ${a} data-f="bl:base" title="Каждая клетка запомнит, как выглядит без материала. Отдельно для цветного и чёрно-белого режима камеры. Нажимать, когда лента идёт пустая">лента сейчас пустая</button>${bases.length ? `<button type="button" class="btn-secondary md-x" ${a} data-f="bl:nobase">забыть</button>` : ''}</div>
        <div class="md-zone__row"><span class="net-hint" id="bl-bs-${k}">${bases.length ? 'эталон пустой ленты: ' + bases.join(', ') : 'эталона пустой ленты нет — общие пороги'}</span></div>
      </div>
      <div class="md-zr__col">
        ${row('сетка',num('cols', 'min="2" max="40" step="1"') + num('rows', 'min="2" max="40" step="1"'), 'Клеток поперёк и вдоль ленты. Смена сетки перезапускает камеру и стирает эталон и выключенные клетки')}
        ${row('движение клетки от', num('cell_flow', 'min="0.01" step="0.05"'), 'Оптический поток в клетке, с которого она считается движущейся')}
        ${row('сглаживание, кадров', num('smooth', 'min="1" max="100" step="1"'), 'Клетка усредняется по стольким последним кадрам. Меньше — быстрее реагирует, но сильнее мигает')}
        ${row('вкл / выкл, кадров', num('frames_to_on', 'min="1" max="1000" step="1"') + num('frames_to_off', 'min="1" max="1000" step="1"'), 'Сколько кадров подряд нужно, чтобы клетка включилась / погасла')}
        ${row('зернистость от', num('grain_thr', 'min="0.1" step="0.1"'), 'Перепады яркости вдоль ленты: выше — клетка зернистая, клетка считается занятой')}
        ${row('яркости верить', `<select ${a} data-f="bl:white_mode">${mdSel(BL_WHITE, blVal(z, 'white_mode'))}</select>`, 'Белая клетка на тёмной ленте считается занятой. Днём пустая лента бликует, поэтому по умолчанию только в темноте и в ч/б')}
        ${row('белое от: цвет / ч/б', num('white', 'min="0" max="255" step="1"') + num('white_ir', 'min="0" max="255" step="1"'))}
        ${row('темно, если ниже', num('dark_level', 'min="0" max="255" step="1"'), 'Медиана яркости всего кадра, ниже которой считается темно')}
        ${mdColorHtml(cam, z, a)}
        <div class="md-zr__del"><button type="button" class="btn-secondary md-x" ${a} data-f="del" title="Удалить зону">${z.glass_colors ? 'удалить уровнемер' : 'удалить ленту'}</button></div>
      </div>
      <div class="md-zr__charts" ${z.glass_colors ? 'style="display:none"' : ''}>${mdBigChartHtml('motion', 'md-mch-' + k, 'занято, %')}${z.color ? mdBigChartHtml('fill', 'md-cch-' + k, 'цвет, %') : ''}</div>
    </div>
  </div>`;
}

// правки карточки; false — поле общее (название, удаление), им занимается mdOnZone
// Keep the press point in card coordinates before the layout expands.
document.addEventListener('pointerdown', e => {
  const button = e.target.closest?.('.grid-gauge-head button');
  if (!button) return;
  const r = button.getBoundingClientRect();
  button._gridPress = [e.clientX-r.left, e.clientY-r.top];
});
function blOnZone(t, cam, z) {
  const f = t.dataset.f;
  if (f === 'okind' || f === 'oaddr' || f === 'oval') {
    mdEdit(() => {
      if (f === 'okind') z.out = mdKeepPlc(z.out, t.value ? { kind: t.value, address: (z.out && z.out.address) || 0, value: (z.out && z.out.value) || 'bit' } : null);
      else if (!z.out) return;
      else if (f === 'oaddr') z.out.address = parseInt(t.value, 10) || 0;
      else z.out.value = t.value;
      if (z.out && (z.out.value === 'state' || z.out.value === 'fill')) z.out.kind = 'holding';      // числу нужен регистр
    }, f !== 'oaddr');
    return true;
  }
  if (f === 'gkind' || f === 'gaddr') {
    const g = blSecGroup(cam, z);
    if (!g) return true;
    mdEdit(() => {
      if (f === 'gkind') g.out = mdKeepPlc(g.out, t.value ? { kind: 'holding', address: (g.out && g.out.address) || 0 } : null);
      else if (g.out) g.out.address = parseInt(t.value, 10) || 0;
    }, f === 'gkind');
    return true;
  }
  if (!f.startsWith('bl:')) return false;
  const key = f.slice(3);
  if (key === 'nextzone' || key === 'expandzone') {
    const zones = cam.zones.filter(zone => zone.glass_colors);
    const cycle = key === 'nextzone' && zones.length > 1;
    const target = cycle ? zones[(zones.indexOf(z) + 1) % zones.length] : z;
    for (const zone of cycle ? [z,target] : [target]) {
      const id = cam.id + '-' + zone.id, row = mdEl('md-zr-' + id);
      if (!row) continue;
      const open = cycle ? zone === target : !row.classList.contains('is-open');
      const trigger = cycle && open ? row.querySelector('.grid-gauge-next') : t;
      const rect = trigger.getBoundingClientRect(), card = row.getBoundingClientRect();
      const point = trigger._gridPress || [rect.width / 2, rect.height / 2];
      row.style.setProperty('--press-x', (rect.left - card.left + point[0]) + 'px');
      row.style.setProperty('--press-y', (rect.top - card.top + point[1]) + 'px');
      row.classList.toggle('is-open',open);
      MD.open[id] = open;
      row.querySelector('.grid-gauge-expand').setAttribute('aria-expanded',String(open));
      if (cycle && open) { row.scrollIntoView({block:'nearest'}); row.querySelector('.grid-gauge-next').focus({preventScroll:true}); }
    }
    return true;
  }
  if (key === 'glass_auto') { mdEdit(() => { z.glass_auto = !!t.value; }, true); return true; }
  if (key === 'glass' && t.value && z.out) { t.value = ''; alert('Сначала отключите выход ленты в ПЛК.'); return true; }
  if (key === 'glass') { mdEdit(() => { if (t.value) z.glass_colors = BL_GLASS_DEFAULT.slice(); else delete z.glass_colors; }, true); return true; }
  if (/^pick[012]$/.test(key)) {
    ggPipOpen(cam.id, z.id, key.slice(-1));
    return true;
  }
  if (/^glass[012]$/.test(key)) { mdEdit(() => { z.glass_colors[Number(key.slice(-1))] = t.value; }, false); return true; }
  if (key === 'addsec') { mdEdit(() => blAddSeconds(cam, z), true); return true; }
  if (key === 'agg') { const g = blSecGroup(cam, z); if (g) mdEdit(() => { g.agg = t.value; }, false); return true; }
  if (key === 'base') { blTakeBase(cam, z); return true; }
  if (key === 'nobase') { if (confirm('Забыть эталон пустой ленты?')) mdEdit(() => { z.base = {}; }, true); return true; }
  if (key === 'white_mode') { mdEdit(() => { z.white_mode = t.value; }, false); return true; }
  const v = parseFloat(t.value);
  if (!Number.isFinite(v)) return true;
  if (key === 'cols' || key === 'rows') {
    const n = Math.max(2, Math.min(40, Math.round(v)));
    if (n === blVal(z, key)) return true;
    mdEdit(() => { z[key] = n; z.off_cells = []; z.base = {}; }, true);
    return true;
  }
  const lo = Number(t.min || 0), hi = t.max ? Number(t.max) : Infinity;
  const whole = ['smooth', 'frames_to_on', 'frames_to_off'].includes(key);
  mdEdit(() => { z[key] = Math.max(lo, Math.min(hi, whole ? Math.round(v) : v)); }, false);
  return true;
}

async function blTakeBase(cam, z) {
  if (!confirm('Лента сейчас идёт ПУСТАЯ, без материала? Клетки запомнят, как она выглядит (последние 20 секунд).')) return;
  const r = await mvJson('/api/motion/belt_sample', { camera: cam.id, zone: z.id, seconds: 20 });
  if (!r || !r.lum) {
    alert('Эталон не снят: ' + ((r && (r.detail || r.error)) || 'нет ответа') + (MV.dirty ? '\nНастройки ещё сохраняются — повторите через несколько секунд.' : ''));
    return;
  }
  const now = (mvCam(cam.id) || { zones: [] }).zones.find((q) => q.id === z.id);
  if (!now) return;
  mdEdit(() => { now.base = Object.assign({}, now.base, { [r.mode]: { lum: r.lum, grain: r.grain } }); }, true);
  log.success('КЗ: эталон пустой ленты снят', { serial: cam.id, mode: r.mode, frames: r.frames });
}

// клетки в карточке: живое состояние, у камеры без данных — только сетка и выключенные
function blPaintGrid(cv, z, lz) {
  const cols = blVal(z, 'cols'), rows = blVal(z, 'rows');
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, cv.width, cv.height);
  const off = new Set(z.off_cells || []);
  let cells = '';
  for (let i = 0; i < cols * rows; i += 1) cells += off.has(i) ? 'x' : (lz && lz.cells && lz.cells.length === cols * rows && lz.cells[i] !== 'x' ? lz.cells[i] : '0');
  const q = [[0.5, 0.5], [cv.width - 0.5, 0.5], [cv.width - 0.5, cv.height - 0.5], [0.5, cv.height - 0.5]];
  blPaintCells(ctx, q, cols, rows, cells, 'rgba(148,163,184,.35)');
  ctx.strokeStyle = 'rgba(148,163,184,.7)'; ctx.strokeRect(0.5, 0.5, cv.width - 1, cv.height - 1);
}

function blPaintLive(cam, z, lz, alive) {
  const k = cam.id + '-' + z.id;
  const row = mdEl('md-zr-' + k);
  if (!row) return;
  const [st, txt] = !alive ? ['i', 'нет данных'] : BL_STATE[lz.state || 0];
  row.dataset.st = st;
  mdPaintColor(k, z, lz, alive);
  const pill = mdEl('md-zp-' + k);
  if (pill) pill.textContent = alive && lz.glass ? glassText(lz.glass) : txt;
  const read = mdEl('bl-read-' + k);
  if (read) {
    const g = alive && lz.glass;
    if (!g?.auto) read.textContent = alive ? 'Ожидание замера' : 'Нет связи';
    else {
      const count = g.windows.filter(x => x != null).length;
      const lines = g.windows.map((x, i) => {
        const name = g.windows.length === 3 ? ['Левое', 'Центр', 'Правое'][i] : 'Окно ' + (i + 1);
        const swatch = (g.colors?.[i] || []).map((c, j) => /^#[0-9a-f]{6}$/i.test(c) ?
          `<i class="sh-dot" title="${BL_GLASS_LABELS[[0,2,1][j]]}" style="background:${c}"></i>` : '').join('');
        return `<div>${name} ${swatch} ${x == null ? '—' : x.toLocaleString('ru-RU') + ' %'}</div>`;
      });
      const state = g.elapsed < 120 ? 'Подгонка ' + g.elapsed + ' / 120 с' : 'Авто';
      const html = `<div>${state} · ${count} из ${g.windows.length}${count === 1 ? ' · низкая уверенность' : ''}</div>` + lines.join('');
      if (read._last !== html || !read.childElementCount) { read.innerHTML = html; read._last = html; }
    }
  }
  const val = mdEl('md-zv-' + k);
  if (val) val.textContent = alive ? Math.round(lz.fill_pct) + ' %' : '–';
  const thr = blVal(z, 'fill_on_pct');
  const gauge = mdEl('md-gm-' + k);
  if (gauge) gauge.innerHTML = mdGauge(Number(lz.fill_pct) || 0, thr * 0.8, thr, 0, 100, lz.fill ? 'var(--success)' : 'var(--muted)');
  const sec = blSecGroup(cam, z);
  if (sec) {
    const res = (MV.states[cam.id] || {}).result;
    const lg = ((res && res.groups) || []).find((g) => g.id === sec.id);
    const v = lg && alive ? Math.round(lg.value * sec.window_s / (sec.scale || 60)) : null;
    const sv = mdEl('bl-sv-' + k), sg = mdEl('bl-sg-' + k);
    if (sv) sv.textContent = v == null ? '–' : v + ' с';
    if (sg) sg.innerHTML = mdGauge(v || 0, 0, 0, 0, 60, 'var(--success)');
  }
  const cv = mdEl('bl-grid-' + k);
  if (cv) blPaintGrid(cv, z, alive ? lz : null);
}

// щелчок по клетке в карточке — выключить / включить
document.addEventListener('click', (e) => {
  const cv = e.target.closest && e.target.closest('canvas.bl-grid');
  if (!cv) return;
  const cam = mvCam(cv.dataset.cam), z = cam && cam.zones[Number(cv.dataset.i)];
  if (!z) return;
  const r = cv.getBoundingClientRect();
  const cols = blVal(z, 'cols'), rows = blVal(z, 'rows');
  const x = Math.min(cols - 1, Math.max(0, Math.floor((e.clientX - r.left) / r.width * cols)));
  const y = Math.min(rows - 1, Math.max(0, Math.floor((e.clientY - r.top) / r.height * rows)));
  const off = new Set(z.off_cells || []);
  const n = y * cols + x;
  if (off.has(n)) off.delete(n); else if (off.size < cols * rows - 1) off.add(n);
  mdEdit(() => { z.off_cells = Array.from(off).sort((p, q) => p - q); }, false);
  const res = (MV.states[cam.id] || {}).result;
  blPaintGrid(cv, z, res && res.alive ? res.zones.find((q) => q.id === z.id) : null);
});

// ---------- графики и значения ----------
function blDrawGlassChart(cv, glass, zoneId, end) {
  const values = glass?.zones?.[zoneId] || [];
  const ok = values.map((v, i) => v == null ? 0 : glass.ok[i]);
  mdDrawSeries(cv, glass?.t || [], values, ok, 0, 100, {
    mini: true, h: 40, end, lines: [{ v: 50, color: '#394654' }],
    tip: i => values[i] == null ? 'Нет замера' : 'Сок <b>' + values[i].toLocaleString('ru-RU', {maximumFractionDigits: 1}) + ' %</b>',
  });
}

function blDrawChart(cam, z, d, t, ok, end) {
  const thr = blVal(z, 'fill_on_pct');
  const as = { metric: 'diff', on: thr, off: thr * 0.8 };
  ['md-ch-', 'md-mch-'].forEach((pre) => {
    const cv = mdEl(pre + cam.id + '-' + z.id);
    if (!cv) return;
    mdDrawMotionChart(cv, as, d, t, ok, end);
    if (cv._hv) cv._hv.tip = (i) => 'занято <b>' + Math.round(d.diff[i]) + ' %</b> · ' + (d.bit[i] ? 'идёт' : 'не идёт');
  });
}
