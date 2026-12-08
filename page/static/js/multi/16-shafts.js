// ---------- КЗ · вкладка «Валы»: скорости и разности четырёх валов (НЛВ, НПВ, ВЛВ, ВПВ) ----------
// Н/В — нижний/верхний ряд (поле «ряд валов» у камеры), Л/П — левый/правый вал в ряду (по положению оси в кадре).
// Четыре пары: НЛВ–НПВ, ВЛВ–ВПВ, НЛВ–ВЛВ, НПВ–ВПВ; у каждой разность скоростей (об/мин, по модулю) и разность углов (°, от эталона).
// Расчёт и запись в ПЛК — motion_service/motion_shafts.py; тут только настройки, показ и график. Снимок приходит в MV.shafts из /api/motion/state.
const SH_IDS = ['nl', 'np', 'vl', 'vp'];
const SH_PAIRS = ['nlr', 'vlr', 'lnv', 'rnv'];
const SH_NAME = { nl: 'НЛВ', np: 'НПВ', vl: 'ВЛВ', vp: 'ВПВ' };
const SH_FULL = { nl: 'нижний левый вал', np: 'нижний правый вал', vl: 'верхний левый вал', vp: 'верхний правый вал' };
const SH_PAIR_NAME = { nlr: 'НЛВ–НПВ', vlr: 'ВЛВ–ВПВ', lnv: 'НЛВ–ВЛВ', rnv: 'НПВ–ВПВ' };
const SH_PAIR_NOTE = { nlr: 'левый и правый нижнего ряда', vlr: 'левый и правый верхнего ряда', lnv: 'левые валы двух рядов', rnv: 'правые валы двух рядов' };
// статистика разностей за период (ср / мин / макс / по модулю): считает сервис по секундной истории (до 5 ч, в памяти, без кадров с удержанием)
const SH_STAT_WINS = [[300, '5 мин'], [900, '15 мин'], [1800, '30 мин'], [3600, '1 ч'], [7200, '2 ч'], [10800, '3 ч'], [18000, '5 ч']];
const SH_STAT_KEY = 'mvs_sh_stat_win';
const shLoadStatWin = () => { try { const v = Number(localStorage.getItem(SH_STAT_KEY)); if (SH_STAT_WINS.some(([x]) => x === v)) return v; } catch (e) { /* не критично */ } return 3600; };
const SH = { histAt: 0, busy: false, hist: {}, note: '', noteCls: '', statWin: shLoadStatWin(), stats: {}, statAt: 0, statBusy: false };

const shCfg = () => (MV.cfg && MV.cfg.shafts) || null;
const shSnap = () => MV.shafts || null;
const shSgn = (v, d) => (v > 0 ? '+' : '') + Number(v).toFixed(d);

// подпись вала на плитке: «НЛВ» для зоны-цикла камеры, которая назначена валом; иначе null
function shShaftOf(camId, zoneId) {
  const s = shSnap();
  if (!s || !s.shafts) return null;
  return SH_IDS.map((id) => s.shafts[id]).find((x) => x && x.camera === camId && x.zone === zoneId) || null;
}

// подпись вала с учётом «зеркально верхней»: у такой камеры её левый по кадру вал — правый у главной (верхней) камеры, и наоборот.
// Только подпись: расчёт, пары и запись в ПЛК остаются по сторонам кадра
function shLabel(sh) {
  if (!sh) return null;
  const c = typeof mvCam === 'function' ? mvCam(sh.camera) : null;
  return c && c.row_mirror ? sh.short.replace(/[ЛП]/, (m) => (m === 'Л' ? 'П' : 'Л')) : sh.short;
}
const shPairLabel = (p) => {
  const s = shSnap();
  return s && s.shafts && s.shafts[p.a] && s.shafts[p.b] ? shLabel(s.shafts[p.a]) + '–' + shLabel(s.shafts[p.b]) : p.short;
};

// разности пар, в которых участвует вал этой камеры — для подписи на плитке
function shPairsOfCamera(camId) {
  const s = shSnap();
  if (!s || !s.pairs) return [];
  return SH_PAIRS.map((id) => s.pairs[id]).filter((p) => p && (s.shafts[p.a].camera === camId || s.shafts[p.b].camera === camId));
}

// ---- карта потерь: где (угол палки) и когда (час суток) палка пропадает, по секундным трендам сервиса ----
const SH_LOSS_WINS = [[86400, '24 ч'], [7 * 86400, '7 сут'], [14 * 86400, '14 сут']];
const SH_LOSS_KEY = 'mvs_sh_loss_win';
const shLoss = { win: (() => { try { const v = Number(localStorage.getItem(SH_LOSS_KEY)); if (SH_LOSS_WINS.some(([x]) => x === v)) return v; } catch (e) { /* не критично */ } return 7 * 86400; })(), data: {}, at: {}, busy: false };

function mdLossHtml() {
  const blocks = [];
  mdCfgCams().forEach((c) => {
    (c.zones || []).forEach((z) => {
      if (z.type !== 'cycle' || z.enabled === false) return;
      const sh = shShaftOf(c.id, z.id);
      const k = escapeHtml(c.id + '/' + z.id);
      blocks.push(`<div class="md-zone sh-loss" data-shloss="${k}" data-cam="${escapeHtml(c.id)}" data-zone="${escapeHtml(z.id)}">
        <div class="md-zone__ctl">
          <div class="md-zone__row"><b>${escapeHtml(sh ? shLabel(sh) : z.name)}</b><span class="net-hint">${escapeHtml(c.name)}</span></div>
          <div class="md-zstat" data-shlosst="${k}">загружаю…</div>
        </div>
        <div class="md-zone__chart sh-loss__ch"><canvas width="170" height="170" data-shlossring="${k}"></canvas><canvas width="360" height="84" data-shlosshour="${k}"></canvas></div>
      </div>`);
    });
  });
  if (!blocks.length) return '<span class="net-hint">Размеченных валов нет: нужны зоны-цикл («Разметить валы»).</span>';
  return `<div class="md-zone__row"><span class="md-lbl">за</span><select data-md="shloss" title="За какой период показать карту">${mdSel(SH_LOSS_WINS, shLoss.win)}</select>
    <span class="net-hint" title="Секунда считается «найдена», если стрелку увидели хотя бы в одном кадре секунды. Время без картинки (обрыв связи) в расчёт не идёт. Секунды полной потери (угла нет) входят в часы, но не в углы.">зелёный — стрелка найдена, красный — теряется, серый — мало данных</span></div>${blocks.join('')}`;
}

const shLossColor = (p) => `hsl(${Math.round(120 * Math.max(0, Math.min(1, p)))}, 62%, 44%)`;

function shDrawLoss(block) {
  const k = block.dataset.shloss, d = shLoss.data[k], note = block.querySelector('[data-shlosst]');
  const ring = block.querySelector('[data-shlossring]'), hrs = block.querySelector('[data-shlosshour]');
  if (!d || !ring || !hrs) return;
  if (d.error) { note.textContent = d.error; return; }
  const MINN = 120;                                           // меньше секунд — «мало данных»
  const nsec = d.sector.n.length, deg = 360 / nsec;
  const g = ring.getContext('2d'), W = ring.width, cx = W / 2, R = W / 2 - 4, r0 = R * 0.5;
  g.clearRect(0, 0, W, W);
  let worstS = null;
  for (let i = 0; i < nsec; i += 1) {
    const n = d.sector.n[i], p = n >= MINN ? d.sector.f[i] / n : null;
    const a0 = ((i * deg - 90) * Math.PI) / 180, a1 = (((i + 1) * deg - 90) * Math.PI) / 180;
    g.beginPath(); g.arc(cx, cx, R, a0, a1); g.arc(cx, cx, r0, a1, a0, true); g.closePath();
    g.fillStyle = p === null ? 'rgba(120,120,130,.35)' : shLossColor(p); g.fill();
    g.strokeStyle = 'rgba(0,0,0,.35)'; g.lineWidth = 1; g.stroke();
    if (p !== null && (worstS === null || p < worstS.p)) worstS = { p, i };
  }
  g.fillStyle = '#6b7280'; g.font = 'bold 13px sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText(d.avg === null ? '—' : Math.round(d.avg) + ' %', cx, cx);
  g.font = '10px sans-serif'; g.fillText('0°', cx, 11);
  const h = hrs.getContext('2d'), HW = hrs.width, HH = hrs.height, bw = HW / 24, top = 12, bot = 14;
  h.clearRect(0, 0, HW, HH);
  let worstH = null;
  for (let i = 0; i < 24; i += 1) {
    const n = d.hour.n[i], p = n >= MINN ? d.hour.f[i] / n : null;
    const bh = p === null ? 6 : Math.max(2, p * (HH - top - bot));
    h.fillStyle = p === null ? 'rgba(120,120,130,.35)' : shLossColor(p);
    h.fillRect(i * bw + 1, HH - bot - bh, bw - 2, bh);
    if (p !== null && (worstH === null || p < worstH.p)) worstH = { p, i };
  }
  h.fillStyle = '#9ca3af'; h.font = '10px sans-serif'; h.textAlign = 'center';
  [0, 6, 12, 18, 23].forEach((x) => h.fillText(String(x), x * bw + bw / 2, HH - 2));
  const days = Math.round(d.window_s / 86400 * 10) / 10;
  note.innerHTML = d.seconds < MINN ? 'за этот период данных почти нет' :
    `найдена в среднем <b>${d.avg} %</b> времени` +
    (worstS && worstS.p < d.avg / 100 - 0.05 ? ` · хуже всего на углах <b>${worstS.i * deg}–${(worstS.i + 1) * deg}°</b> (${Math.round(worstS.p * 100)} %)` : '') +
    (worstH && worstH.p < d.avg / 100 - 0.05 ? ` · хуже всего в <b>${worstH.i}–${worstH.i + 1} ч</b> (${Math.round(worstH.p * 100)} %)` : '') +
    (worstS && worstH && worstS.p >= d.avg / 100 - 0.05 && worstH.p >= d.avg / 100 - 0.05 ? (d.avg >= 97 ? ' · потерь почти нет' : ' · потери равномерные: ни угол, ни час не выделяются') : '');
  ring.title = 'Доля «найдена» по углу красного конца палки (0° — вверх, по часовой), ' + deg + '° на сектор. За ' + days + ' сут.';
  hrs.title = 'Доля «найдена» по часам суток (местное время). За ' + days + ' сут.';
}

async function shLossRefresh(force) {
  if (MD.tab !== 'shafts' || shLoss.busy) return;
  const blocks = [...document.querySelectorAll('[data-shloss]')];
  if (!blocks.length) return;
  const now = Date.now(), cams = [...new Set(blocks.map((b) => b.dataset.cam))];
  const stale = cams.filter((id) => force || !shLoss.at[id] || shLoss.at[id].win !== shLoss.win || now - shLoss.at[id].t > 60000);
  blocks.forEach((b) => { if (shLoss.data[b.dataset.shloss] && !stale.includes(b.dataset.cam)) shDrawLoss(b); });
  if (!stale.length) return;
  shLoss.busy = true;
  try {
    await Promise.all(stale.map(async (id) => {
      shLoss.at[id] = { t: now, win: shLoss.win };
      const r = await mvApi('/api/motion/loss_map?camera=' + encodeURIComponent(id) + '&window=' + shLoss.win);
      blocks.filter((b) => b.dataset.cam === id).forEach((b) => {
        const one = r && !r.error && r.zones ? r.zones[b.dataset.zone] : null;
        shLoss.data[b.dataset.shloss] = one ? Object.assign({ window_s: r.window_s }, one) : { error: (r && r.error) || 'нет ответа сервиса (или он старой версии)' };
        shDrawLoss(b);
      });
    }));
  } finally { shLoss.busy = false; }
}

function mdOnShLoss(t) {
  shLoss.win = Number(t.value);
  try { localStorage.setItem(SH_LOSS_KEY, String(shLoss.win)); } catch (e) { /* не критично */ }
  shLossRefresh(true);
}

// ---- цвета палок: пороги красного и синего конца по каждому валу + превью того, что попадает в маску, + пипетка ----
// Таблица: у каждого конца палки четыре порога (оттенок от/до, насыщенность от, яркость от) в одну строку; ползунки покрашены в свой цвет.
// Пипетка: клик по палке на картинке — сервис находит её цвет (rod_pick), диапазон ставится вокруг него; следующий клик добавляет цвет в диапазон.
const SH_RED_DEF = [16, 165, 50, 55];
const SH_BLUE_DEF = [82, 135, 55, 60];
// колонки таблицы: [подпись, индекс в массиве порогов, максимум, подсказка]; у красного «от» — индекс 1, «до» — 0 (красный лежит по краям круга оттенков)
const SH_HSV_COLS = {
  red: [['оттенок от', 1, 179, 'Красный лежит по краям круга оттенков: от этого значения до 179 и от 0 до «оттенок до»'], ['оттенок до', 0, 179, 'Верхняя граница красного за нулём круга оттенков: от 0 до этого значения'],
    ['насыщенность от', 2, 255, 'Минимальная насыщенность. Ниже — цвет блёклый (корпус, фон)'], ['яркость от', 3, 255, 'Минимальная яркость. Ниже — тень']],
  blue: [['оттенок от', 0, 179, 'Голубой/синий: нижняя граница оттенка (0–179, шкала OpenCV)'], ['оттенок до', 1, 179, 'Верхняя граница оттенка'],
    ['насыщенность от', 2, 255, 'Минимальная насыщенность. Бирюзовый корпус рядом по цвету, поэтому слишком низкое значение захватывает и его'], ['яркость от', 3, 255, 'Минимальная яркость']],
};
const SH_END = { red: ['Красный конец', MV_ROD_RED, 0], blue: ['Синий конец', MV_ROD_BLUE, 200], tip: ['Светоотражатели', MV_ROD_TIP, 50] };    // подпись, цвет точки, базовый оттенок (°) для заливки ползунков
const SH_TIP_WHITE = [0, 179, 0, 60, 235, 255];            // «пересвет»: отражатель под прожектором белый, яркость под 255, насыщенность почти 0 (оттенок любой)
const SH_HUE_TRK = 'linear-gradient(90deg,' + Array.from({ length: 13 }, (_, i) => `hsl(${Math.round(i * 29.8)},85%,50%)`).join(',') + ')';
const SH_PREV_W = 240;
const shView = {};                                         // вал → 'mask' | 'raw': что показывать на картинке
const SHP = { act: null };                                 // открытое окно пипетки: { key, w } (подробности — shPip ниже)

function shHsvOf(z, w) {
  const v = z[w + '_hsv'];
  return Array.isArray(v) && v.length === 4 ? v : (w === 'red' ? SH_RED_DEF : SH_BLUE_DEF);
}

function shTrack(col, base) {
  if (col === 1 || col === 0) return SH_HUE_TRK;
  return col === 2 ? `linear-gradient(90deg,#6b7280,hsl(${base},100%,50%))` : `linear-gradient(90deg,#000,hsl(${base},90%,62%))`;
}

function shColorRowHtml(w, z, a, key, title) {            // title — своя подпись строки (шибер: «Указатель» вместо «Красный конец»)
  const v = shHsvOf(z, w), [endName, color, base] = SH_END[w], name = title || endName, what = title ? 'указатель' : (w === 'red' ? 'красный' : 'синий') + ' конец палки';
  const cells = SH_HSV_COLS[w].map(([lbl, k, max, tip]) => `<label class="sh-hsv" title="${escapeHtml(tip)}">` +
    `<input type="range" class="sh-rng" style="--trk:${shTrack(k, base)}" ${a} data-f="hsv" data-w="${w}" data-k="${k}" min="0" max="${max}" step="1" value="${v[k]}" /><output>${v[k]}</output></label>`).join('');
  return `<div class="sh-tn"><i class="sh-dot" style="background:${color}"></i>${name}</div>${cells}` +
    `<div class="sh-tact"><button type="button" class="btn-secondary md-x sh-pipbtn" data-md="shpick" data-w="${w}" data-f="pip" title="Откроется большой кадр: наведите на ${what} — лупа покажет цвет и «ловится / не ловится», клик добавит цвет отдельной строкой «ещё цвет». Оттенков у одного конца может быть несколько (светлый, тёмный, на солнце)">пипетка</button>` +
    `<button type="button" class="btn-secondary md-x sh-pipbtn" data-md="shpick" data-w="${w}" data-f="pip" data-mode="not" title="Пипетка наоборот: кликните по цвету, который ловить НЕ нужно (корпус, блик, пластина) — он вырежется из маски отдельной строкой «не ловить»">не ловить</button></div>`;
}

// OpenCV HSV (оттенок 0..179, насыщенность и яркость 0..255) → цвет CSS hsl(): для точки-образца в строке
function shHsv2Css(h, s, v) {
  const sv = s / 255, vv = v / 255, l = vv * (1 - sv / 2), sl = (l === 0 || l === 1) ? 0 : (vv - l) / Math.min(l, 1 - l);
  return `hsl(${Math.round(h * 2)},${Math.round(sl * 100)}%,${Math.round(l * 100)}%)`;
}
function shNotMidHue(r) { return r[0] <= r[1] ? (r[0] + r[1]) / 2 : ((r[0] + r[1] + 180) / 2) % 180; }   // середина диапазона оттенка; «от» выше «до» — через ноль круга

// исключённый цвет конца палки (red_not / blue_not): «ящик» оттенок/насыщенность/яркость «от и до», вырезается из маски этого конца. Две строки сетки: оттенок от/до, насыщ. от, ярк. от — и под ними насыщ. до, ярк. до
// w = 'tip' — та же строка «ящика» для цвета светоотражателя (tip_hsv): он не вырезается, а ловится как кончик палки
function shNotRowHtml(w, z, a, n) {
  const tip = w === 'tip', r = (tip ? z.tip_hsv || [] : z[w + '_not'] || [])[n], base = SH_END[w][2];
  const cell = (k, cap, tt) => `<label class="sh-hsv"${tt ? ` title="${escapeHtml(tt)}"` : ''}>${cap ? `<span class="sh-hsv__cap">${cap}</span>` : ''}<input type="range" class="sh-rng" style="--trk:${shTrack(k < 2 ? 0 : (k < 4 ? 2 : 3), base)}" ${a} data-f="hsvn" data-w="${w}" data-n="${n}" data-k="${k}" min="0" max="${k < 2 ? 179 : 255}" step="1" value="${r[k]}" /><output>${r[k]}</output></label>`;
  const dot = shHsv2Css(shNotMidHue(r), (r[2] + r[3]) / 2, (r[4] + r[5]) / 2);
  return `<div class="sh-tn sh-tn--more"><i class="sh-dot${tip ? '' : ' sh-dot--not'}" style="background:${dot}"></i>${tip ? 'отражатель' : 'не ловить'}</div>` +
    cell(0, '', 'Оттенок «от». Если «от» выше «до» — диапазон идёт через ноль круга оттенков (так лежит красный)' + (tip ? '. Белый пересвет — оттенок любой: 0–179' : '')) + cell(1, '', 'Оттенок «до»') + cell(2, '', 'Насыщенность «от»') + cell(4, '', 'Яркость «от»' + (tip ? ': отражатель под прожектором почти в пересвете, 220–255' : '')) +
    `<div class="sh-tact"><button type="button" class="btn-secondary md-x" ${a} data-f="hsvndel" data-w="${w}" data-n="${n}" title="${tip ? 'Убрать этот цвет отражателя' : 'Убрать этот цвет из исключений'}">убрать</button></div>` +
    '<div></div><div></div><div></div>' + cell(3, 'до', 'Насыщенность «до»' + (tip ? ': у белого пересвета — низкая (до 60)' : '')) + cell(5, 'до', 'Яркость «до»') + '<div></div>';
}

// «вести»: по цвету (отражатели помогают, угол — среднее) / по отражателям (видны — угол по ним, цвет только говорит, где красный конец).
// Переключается в шапке КЗ под кнопкой «Разметить» (на все валы камеры); здесь — только как сейчас
function shTipLeadHtml(z) {
  return `ведёт: <b title="Переключатель — в шапке КЗ под кнопкой «Разметить»">${z.tip_lead ? 'по отражателям' : 'по цвету'}</b>`;
}

// строка «Светоотражатели»: заголовок с кнопками; цвета отражателя — строками-«ящиками» ниже (shNotRowHtml с w = 'tip')
function shTipHeadHtml(z, a) {
  const n = (z.tip_hsv || []).length;
  return `<div class="sh-tn"><i class="sh-dot" style="background:${MV_ROD_TIP}"></i>Светоотражатели</div>` +
    `<div class="net-hint sh-tipnote">${n ? shTipLeadHtml(z, a) : 'не заданы: угол только по цвету'}</div>` +
    `<div class="sh-tact"><button type="button" class="btn-secondary md-x sh-pipbtn" data-md="shpick" data-w="tip" data-f="pip" data-mode="tip" title="Откроется большой кадр: кликните по светоотражателю на конце палки — его цвет добавится строкой «отражатель». Белый пересвет и жёлтый — разные строки">пипетка</button>` +
    `<button type="button" class="btn-secondary md-x" ${a} data-f="tipwhite" title="Добавить «пересвет»: белое, яркость 235–255, насыщенность до 60 — так выглядит отражатель под прожектором"${(z.tip_hsv || []).some((r) => r.join() === SH_TIP_WHITE.join()) ? ' disabled' : ''}>+ пересвет</button></div>`;
}

// дополнительный цвет конца палки (red_more / blue_more): обычный диапазон «от и до» с теми же тремя порогами; в маску он добавляется «ИЛИ»
function shExtraRowHtml(w, z, a, n) {
  const r = (z[w + '_more'] || [])[n], base = SH_END[w][2];
  const cells = [0, 1, 2, 3].map((k) => `<label class="sh-hsv"><input type="range" class="sh-rng" style="--trk:${shTrack(k, base)}" ${a} data-f="hsvx" data-w="${w}" data-n="${n}" data-k="${k}" min="0" max="${k < 2 ? 179 : 255}" step="1" value="${r[k]}" /><output>${r[k]}</output></label>`).join('');
  return `<div class="sh-tn sh-tn--more"><i class="sh-dot" style="background:hsl(${Math.round(r[0] + r[1])},75%,48%)"></i>ещё цвет</div>${cells}` +
    `<div class="sh-tact"><button type="button" class="btn-secondary md-x" ${a} data-f="hsvxdel" data-w="${w}" data-n="${n}" title="Убрать этот цвет из списка">убрать</button></div>`;
}

function mdRodColorsHtml() {
  const blocks = [];
  mdCfgCams().forEach((c) => {
    (c.zones || []).forEach((z, i) => {
      if (z.type !== 'cycle' || z.enabled === false) return;
      const a = `data-md="z" data-cam="${escapeHtml(c.id)}" data-i="${i}"`;
      const sh = shShaftOf(c.id, z.id);
      const k = escapeHtml(c.id + '/' + z.id);
      const head = SH_HSV_COLS.red.map(([lbl, , , tip]) => `<div class="sh-th" title="${escapeHtml(tip)}">${lbl}</div>`).join('');
      const more = (w) => (z[w + '_more'] || []).map((_, n) => shExtraRowHtml(w, z, a, n)).join('') + (z[w + '_not'] || []).map((_, n) => shNotRowHtml(w, z, a, n)).join('');
      blocks.push(`<div class="sh-col" data-shcol="${k}" data-cam="${escapeHtml(c.id)}" data-zone="${escapeHtml(z.id)}">
        <div class="sh-col__head"><b>${escapeHtml(sh ? shLabel(sh) : z.name)}</b><span class="net-hint">${escapeHtml(c.name)} · ${escapeHtml(z.name)}</span><span class="md-sp"></span>
          <button type="button" class="btn-secondary md-x" ${a} data-f="hsvreset" title="Вернуть пороги цвета этого вала к значениям по умолчанию">по умолчанию</button></div>
        <div class="sh-col__body">
          <div class="sh-prev"><img alt="" width="${SH_PREV_W}" data-shprev="${k}" />
            <div class="sh-seg"><button type="button" class="on" data-md="shpick" data-f="view" data-v="mask" title="Что считает палкой детектор: красные точки — красный конец, голубые — синий">маска</button><button type="button" data-md="shpick" data-f="view" data-v="raw" title="Сам кадр без масок: найти палку и взять цвет пипеткой">кадр</button></div></div>
          <div class="sh-tbl"><div class="sh-th"></div>${head}<div class="sh-th"></div>${shColorRowHtml('red', z, a, c.id + '/' + z.id)}${more('red')}${shColorRowHtml('blue', z, a, c.id + '/' + z.id)}${more('blue')}${shTipHeadHtml(z, a)}${(z.tip_hsv || []).map((_, n) => shNotRowHtml('tip', z, a, n)).join('')}</div>
        </div>
        <div class="net-hint sh-col__note" data-shprevn="${k}"></div>
      </div>`);
    });
  });
  if (!blocks.length) return '<span class="net-hint">Размеченных валов нет: нужны зоны-цикл («Разметить валы»).</span>';
  return `<div class="net-hint sh-colhint">Палка красно-синяя: ловим её красный и синий конец по цвету. На картинке красные точки — то, что принято за красный конец, голубые — за синий; нужно, чтобы палка светилась целиком, а корпус и фон — нет. Двигайте ползунки или нажмите «пипетка»: откроется большой кадр, наведите на палку и кликните — цвет добавится отдельной строкой «ещё цвет» (у одного конца их может быть до шести: светлый, тёмный, на солнце). Если в маску лезет лишнее (бирюзовый корпус, блик) — «не ловить»: тот же большой кадр, но клик по лишнему цвету вырезает его из маски этого конца. Светоотражатели на концах палки — «+ пересвет» (белое под прожектором) или пипеткой по кончику (жёлтый): они видны и там, где цвет теряется, и держат угол точнее; неподвижные блики (люк, лампа) отсеиваются сами, пока вал крутится. Изменения сохраняются сразу.</div><div class="sh-cols">${blocks.join('')}</div>`;
}

// превью: пробные пороги берём прямо с ползунков, сервис возвращает кадр вокруг оси с масками; не чаще раза в 4 с на вал, при правке — сразу
const shPrevAt = {};
function shHsvStr(block, w) {
  if (!block.querySelector(`input[data-f="hsv"][data-w="${w}"]`)) return '';      // у шибера синего конца нет — параметр пустой
  return [0, 1, 2, 3].map((k) => { const r = block.querySelector(`input[data-w="${w}"][data-k="${k}"]`); return r ? r.value : ''; }).join(',');
}
function shMoreStr(block, w) {                            // «H1,H2,S,V;H1,H2,S,V» по строкам «ещё цвет» — пустая строка тоже посылается: «дополнительных нет»
  const rows = {};
  block.querySelectorAll(`input[data-f="hsvx"][data-w="${w}"]`).forEach((i) => { (rows[i.dataset.n] = rows[i.dataset.n] || [])[Number(i.dataset.k)] = i.value; });
  return Object.keys(rows).sort((x, y) => x - y).map((n) => rows[n].join(',')).join(';');
}
function shNotStr(block, w) {                             // «H1,H2,S1,S2,V1,V2;…» по строкам «не ловить» (w = 'tip' — по строкам «отражатель»); пустая строка тоже посылается: «исключений нет»
  const rows = {};
  block.querySelectorAll(`input[data-f="hsvn"][data-w="${w}"]`).forEach((i) => { (rows[i.dataset.n] = rows[i.dataset.n] || [])[Number(i.dataset.k)] = i.value; });
  return Object.keys(rows).sort((x, y) => x - y).map((n) => rows[n].join(',')).join(';');
}
function shPrevLoad(block, force) {
  const k = block.dataset.shcol, img = block.querySelector('img[data-shprev]'), note = block.querySelector('[data-shprevn]');
  if (!img || (!force && Date.now() - (shPrevAt[k] || 0) < 4000)) return;
  shPrevAt[k] = Date.now();
  const raw = shView[k] === 'raw' ? '&raw=1' : '';
  const url = '/api/motion/rod_mask?camera=' + encodeURIComponent(block.dataset.cam) + '&zone=' + encodeURIComponent(block.dataset.zone) +
    '&red=' + shHsvStr(block, 'red') + '&blue=' + shHsvStr(block, 'blue') + '&red_more=' + shMoreStr(block, 'red') + '&blue_more=' + shMoreStr(block, 'blue') + '&red_not=' + shNotStr(block, 'red') + '&blue_not=' + shNotStr(block, 'blue') + '&tip=' + shNotStr(block, 'tip') + '&w=' + SH_PREV_W * 2 + raw + '&t=' + Date.now();      // вдвое больше, чем показываем: чётче на плотных экранах
  fetch(url).then((r) => (r.ok ? r.blob() : Promise.reject(r.status))).then((b) => {
    const u = URL.createObjectURL(b);
    const old = img.src;
    img.src = u;
    if (old && old.startsWith('blob:')) URL.revokeObjectURL(old);
    if (note && !SHP.act) note.textContent = '';
  }).catch(() => { if (note) note.textContent = 'картинки нет: камера не подключена или сервис движения старой версии'; });
}
function shPrevPaint() {
  document.querySelectorAll('[data-shcol]').forEach((b) => { if (!b.closest('details:not([open])')) shPrevLoad(b, false); });     // свёрнутый блок кадры не тянет
}
let shSlideTimer = 0;
function shOnSlide(t) {                                   // ползунок двигают: значение рядом + быстрое обновление картинки
  const o = t.parentElement && t.parentElement.querySelector('output');
  if (o) o.textContent = t.value;
  const block = t.closest('[data-shcol]');
  if (!block) return;
  clearTimeout(shSlideTimer);
  shSlideTimer = setTimeout(() => shPrevLoad(block, true), 250);
}

// ---- пипетка: большое окно с кадром вокруг оси, лупа под курсором и «ловится / не ловится» ----
// Кадр берём с сервера (rod_mask?raw=1, родное разрешение) и обновляем не чаще раза в SH_PIP_EVERY секунд, чтобы успеть нажать (есть «стоп-кадр»).
// Цвет под курсором считаем здесь, по тому кадру, который виден: палка за 5 с поворачивается на ~24°, цвет с более позднего кадра с сервера был бы чужим.
const SH_PIP_EVERY = 5;
const SH_PIP_W = 900;
const shPip = { el: null, key: '', w: 'red', mode: 'add', cv: null, ctx: null, lp: null, lctx: null, timer: 0, left: SH_PIP_EVERY, freeze: false, tint: false, loaded: false, busy: false };

function shRgb2Hsv(r, g, b) {                              // как в OpenCV: оттенок 0..179, насыщенность и яркость 0..255
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  let h = 0;
  if (d > 0) {
    if (mx === r) h = ((g - b) / d) % 6; else if (mx === g) h = (b - r) / d + 2; else h = (r - g) / d + 4;
    h *= 60;
    if (h < 0) h += 360;
  }
  return [Math.round(h / 2) % 180, mx ? Math.round(255 * d / mx) : 0, mx];
}

// цвет «с кончика пипетки»: в окне ±3 px берём пиксели, сильнее всего отличающиеся от фона окна (медианы) — это и есть тонкая палка; оттенок усредняем по кругу
function shPipSample(cx, cy) {
  const W = shPip.cv.width, H = shPip.cv.height, r = 3;
  const x0 = Math.max(0, cx - r), y0 = Math.max(0, cy - r), x1 = Math.min(W, cx + r + 1), y1 = Math.min(H, cy + r + 1);
  const w = x1 - x0, h = y1 - y0;
  if (w < 1 || h < 1) return null;
  const d = shPip.ctx.getImageData(x0, y0, w, h).data, n = w * h;
  const med = (ch) => { const a = []; for (let i = 0; i < n; i++) a.push(d[i * 4 + ch]); a.sort((p, q) => p - q); return a[n >> 1]; };
  const m = [med(0), med(1), med(2)];
  const px = [];
  for (let i = 0; i < n; i++) {
    const R = d[i * 4], G = d[i * 4 + 1], B = d[i * 4 + 2], hsv = shRgb2Hsv(R, G, B);
    px.push({ R, G, B, hsv, dist: Math.hypot(R - m[0], G - m[1], B - m[2]), live: hsv[1] >= 40 && hsv[2] >= 40 });
  }
  const pool = px.filter((p) => p.live).length >= 3 ? px.filter((p) => p.live) : px;      // тени и блёклое — не палка
  pool.sort((p, q) => q.dist - p.dist);
  const top = pool.slice(0, Math.max(3, Math.round(0.04 * n)));
  const sx = top.reduce((a, p) => a + Math.sin(p.hsv[0] * 2 * Math.PI / 180), 0), cxs = top.reduce((a, p) => a + Math.cos(p.hsv[0] * 2 * Math.PI / 180), 0);
  const hue = Math.round(((Math.atan2(sx, cxs) * 180 / Math.PI + 360) % 360) / 2) % 180;
  const mid = (arr) => arr.sort((p, q) => p - q)[arr.length >> 1];
  return { h: hue, s: mid(top.map((p) => p.hsv[1])), v: mid(top.map((p) => p.hsv[2])), rgb: [Math.round(top.reduce((a, p) => a + p.R, 0) / top.length), Math.round(top.reduce((a, p) => a + p.G, 0) / top.length), Math.round(top.reduce((a, p) => a + p.B, 0) / top.length)] };
}

// цвет для режима «не ловить»: лишнее (корпус, блик) — обычно пятно, а не тонкая палка, поэтому берём не «самое отличное от фона», а типичный цвет окна ±4 px:
// медиана насыщенности и яркости, оттенок усредняем по кругу
function shPipSampleFlat(cx, cy) {
  const W = shPip.cv.width, H = shPip.cv.height, r = 4;
  const x0 = Math.max(0, cx - r), y0 = Math.max(0, cy - r), x1 = Math.min(W, cx + r + 1), y1 = Math.min(H, cy + r + 1);
  const w = x1 - x0, h = y1 - y0;
  if (w < 1 || h < 1) return null;
  const d = shPip.ctx.getImageData(x0, y0, w, h).data, n = w * h, hs = [], ss = [], vs = [];
  let sx = 0, cxs = 0, R = 0, G = 0, B = 0;
  for (let i = 0; i < n; i++) {
    const hsv = shRgb2Hsv(d[i * 4], d[i * 4 + 1], d[i * 4 + 2]);
    hs.push(hsv[0]); ss.push(hsv[1]); vs.push(hsv[2]);
    sx += Math.sin(hsv[0] * 2 * Math.PI / 180); cxs += Math.cos(hsv[0] * 2 * Math.PI / 180);
    R += d[i * 4]; G += d[i * 4 + 1]; B += d[i * 4 + 2];
  }
  const mid = (arr) => arr.sort((p, q) => p - q)[arr.length >> 1];
  return { h: Math.round(((Math.atan2(sx, cxs) * 180 / Math.PI + 360) % 360) / 2) % 180, s: mid(ss), v: mid(vs), rgb: [Math.round(R / n), Math.round(G / n), Math.round(B / n)] };
}
// цвет для режима «отражатель»: кончик — самое яркое место (пересвет, часто белый — поэтому не «самое цветное», как у палки):
// в окне ±3 px берём четверть самых ярких пикселей, медиана насыщенности и яркости, оттенок по кругу
function shPipSampleBright(cx, cy) {
  const W = shPip.cv.width, H = shPip.cv.height, r = 3;
  const x0 = Math.max(0, cx - r), y0 = Math.max(0, cy - r), x1 = Math.min(W, cx + r + 1), y1 = Math.min(H, cy + r + 1);
  const w = x1 - x0, h = y1 - y0;
  if (w < 1 || h < 1) return null;
  const d = shPip.ctx.getImageData(x0, y0, w, h).data, n = w * h, px = [];
  for (let i = 0; i < n; i++) px.push({ R: d[i * 4], G: d[i * 4 + 1], B: d[i * 4 + 2], hsv: shRgb2Hsv(d[i * 4], d[i * 4 + 1], d[i * 4 + 2]) });
  px.sort((p, q) => q.hsv[2] - p.hsv[2]);
  const top = px.slice(0, Math.max(3, Math.round(n / 4)));
  const sx = top.reduce((a, p) => a + Math.sin(p.hsv[0] * Math.PI / 90), 0), cxs = top.reduce((a, p) => a + Math.cos(p.hsv[0] * Math.PI / 90), 0);
  const mid = (arr) => arr.sort((p, q) => p - q)[arr.length >> 1];
  return { h: Math.round(((Math.atan2(sx, cxs) * 180 / Math.PI + 360) % 360) / 2) % 180, s: mid(top.map((p) => p.hsv[1])), v: mid(top.map((p) => p.hsv[2])),
    rgb: [0, 1, 2].map((c) => Math.round(top.reduce((a, p) => a + [p.R, p.G, p.B][c], 0) / top.length)) };
}
const shPipGate = (key) => { const b = document.querySelector(`[data-shcol="${key}"]`); return !!b && b.dataset.shkind === 'gate'; };   // пипетка шибера: «указатель», без концов палки
const shPipSmp = (x, y) => (shPip.mode === 'not' ? shPipSampleFlat(x, y) : shPip.mode === 'tip' ? shPipSampleBright(x, y) : shPipSample(x, y));

// цвета светоотражателей (строки «отражатель», читаем с ползунков карточки) и в какую строку попадает цвет (номер с 1 или 0)
function shPipTipBoxes(key) {
  const block = document.querySelector(`[data-shcol="${key}"]`), rows = {};
  if (block) block.querySelectorAll('input[data-f="hsvn"][data-w="tip"]').forEach((i) => { (rows[i.dataset.n] = rows[i.dataset.n] || [])[Number(i.dataset.k)] = parseInt(i.value, 10) || 0; });
  return Object.keys(rows).sort((a, b) => a - b).map((n) => rows[n]);
}
const shPipTipHit = (key, h, s, v) => shPipTipBoxes(key).findIndex((r) => shBoxHit(r, h, s, v)) + 1;
// «ящик» вокруг цвета отражателя: белый (насыщенность < 50) — оттенок любой, насыщенность до s+50; цветной — оттенок ±10, насыщенность от s−70; яркость от v−40 до 255
function shTipBox(smp) {
  const cl = (q, hi) => Math.max(0, Math.min(hi, Math.round(q)));
  if (smp.s < 50) return [0, 179, 0, cl(smp.s + 50, 255), cl(smp.v - 40, 255), 255];
  return [(smp.h - 10 + 180) % 180, (smp.h + 10) % 180, cl(smp.s - 70, 255), 255, cl(smp.v - 40, 255), 255];
}

// какие диапазоны сейчас у конца палки (читаем с ползунков карточки: там то, что видит детектор)
function shPipRanges(key, w) {
  const block = document.querySelector(`[data-shcol="${key}"]`);
  const out = { main: [0, 0, 0, 0], more: [], not: [] };
  if (!block) return out;
  const val = (sel) => { const r = block.querySelector(sel); return r ? parseInt(r.value, 10) || 0 : 0; };
  out.main = [0, 1, 2, 3].map((k) => val(`input[data-f="hsv"][data-w="${w}"][data-k="${k}"]`));
  const rows = {};
  block.querySelectorAll(`input[data-f="hsvx"][data-w="${w}"]`).forEach((i) => { (rows[i.dataset.n] = rows[i.dataset.n] || [])[Number(i.dataset.k)] = parseInt(i.value, 10) || 0; });
  out.more = Object.keys(rows).sort((a, b) => a - b).map((n) => rows[n]);
  const nrows = {};
  block.querySelectorAll(`input[data-f="hsvn"][data-w="${w}"]`).forEach((i) => { (nrows[i.dataset.n] = nrows[i.dataset.n] || [])[Number(i.dataset.k)] = parseInt(i.value, 10) || 0; });
  out.not = Object.keys(nrows).sort((a, b) => a - b).map((n) => nrows[n]);
  return out;
}
// «ящик» исключения [H1, H2, S1, S2, V1, V2]: оттенок «от» выше «до» — через ноль круга (как hsv_box_hit на сервере)
function shBoxHit(r, h, s, v) {
  return (r[0] <= r[1] ? (h >= r[0] && h <= r[1]) : (h >= r[0] || h <= r[1])) && s >= r[2] && s <= r[3] && v >= r[4] && v <= r[5];
}
// в какое исключение попал цвет: номер строки «не ловить» (с 1) или 0
function shPipExcluded(key, w, h, s, v) {
  return shPipRanges(key, w).not.findIndex((r) => shBoxHit(r, h, s, v)) + 1;
}
// ловится ли цвет: '' — нет, иначе чем именно («основной» / «ещё цвет N»); исключённый цвет не ловится, что бы ни говорили диапазоны
function shPipCovered(key, w, h, s, v) {
  const R = shPipRanges(key, w), m = R.main;
  if (R.not.some((r) => shBoxHit(r, h, s, v))) return '';
  if (s >= m[2] && v >= m[3] && (w === 'red' ? (h <= m[0] || h >= m[1]) : (h >= m[0] && h <= m[1]))) return 'основной диапазон';
  const i = R.more.findIndex((r) => h >= r[0] && h <= r[1] && s >= r[2] && v >= r[3]);
  return i >= 0 ? 'ещё цвет ' + (i + 1) : '';
}

function shPipOpen(key, w, mode) {
  shPipClose();
  const block = document.querySelector(`[data-shcol="${key}"]`);
  if (!block) return;
  const name = (block.querySelector('.sh-col__head b') || {}).textContent || '';
  const sub = (block.querySelector('.sh-col__head .net-hint') || {}).textContent || '';
  SHP.act = { key, w };
  Object.assign(shPip, { key, w, mode: mode === 'not' || mode === 'tip' ? mode : 'add', left: SH_PIP_EVERY, freeze: false, tint: false, loaded: false });
  const el = document.createElement('div');
  el.className = 'sh-pipov';
  const notMode = shPip.mode === 'not', tipMode = shPip.mode === 'tip';
  const title = tipMode ? 'Пипетка · светоотражатель' : notMode ? 'Пипетка · не ловить' : 'Пипетка';
  el.innerHTML = `<div class="sh-pipov__box" role="dialog" aria-label="${title}">
    <div class="sh-pipov__head"><b>${title}</b><span class="net-hint">${escapeHtml(name)} · ${escapeHtml(sub)}</span>
      ${tipMode || shPipGate(key) ? '' : '<div class="sh-seg" data-pipend><button type="button" data-w="red">красный конец</button><button type="button" data-w="blue">синий конец</button></div>'}
      <span class="md-sp"></span>
      <span class="net-hint" data-pipclock></span>
      <label class="sh-chk"><input type="checkbox" data-pipfreeze /> стоп-кадр</label>
      <label class="sh-chk"><input type="checkbox" data-piptint /> показать, что ловится</label>
      <button type="button" class="btn-secondary md-x" data-pipnow>обновить кадр</button>
      <button type="button" class="btn-secondary md-x" data-pipdone>готово</button></div>
    <div class="net-hint sh-pipov__note" data-pipnote hidden></div>
    <div class="sh-pipov__stage"><canvas data-pipcv></canvas><canvas data-piptc class="sh-pipov__tint"></canvas><div class="sh-pipov__ring" data-pipring hidden></div>
      <div class="sh-loupe" data-piploupe hidden><canvas width="120" height="120"></canvas><div class="sh-loupe__tag" data-piptag></div></div>
      <div class="sh-pipov__msg" data-pipmsg>загружаю кадр…</div></div>
    <div class="sh-pipov__foot" data-pipfoot></div></div>`;
  document.body.appendChild(el);
  shPip.el = el;
  shPip.cv = el.querySelector('[data-pipcv]');
  shPip.ctx = shPip.cv.getContext('2d', { willReadFrequently: true });
  shPip.lp = el.querySelector('[data-piploupe] canvas');
  shPip.lctx = shPip.lp.getContext('2d');
  shPip.lctx.imageSmoothingEnabled = false;
  el.addEventListener('mousedown', (e) => { if (e.target === el) shPipClose(); });
  el.querySelector('[data-pipdone]').addEventListener('click', shPipClose);
  el.querySelector('[data-pipnow]').addEventListener('click', () => { shPip.left = SH_PIP_EVERY; shPipLoad(); });
  el.querySelector('[data-pipfreeze]').addEventListener('change', (e) => { shPip.freeze = e.target.checked; shPipClock(); });
  el.querySelector('[data-piptint]').addEventListener('change', (e) => { shPip.tint = e.target.checked; shPipTint(); });
  el.querySelectorAll('[data-pipend] button').forEach((b) => b.addEventListener('click', () => { shPip.w = SHP.act.w = b.dataset.w; shPipEnd(); shPipTint(); }));
  shPip.cv.addEventListener('mousemove', shPipMove);
  shPip.cv.addEventListener('mouseleave', () => { const l = el.querySelector('[data-piploupe]'); if (l) l.hidden = true; });
  shPip.cv.addEventListener('click', shPipClick);
  document.addEventListener('keydown', shPipKey);
  shPipEnd();
  shPip.mark = null;
  if (shTrainerTip()) {                                     // тренажёр: кадр стоит сразу (метка не крутится), а рамка покажет метку, когда кадр загрузится
    shPip.freeze = true;
    el.querySelector('[data-pipfreeze]').checked = true;
    shPipClock();
    shPipNote('Стоп-кадр включён: метка не крутится. Рамка на кадре: самая яркая компактная точка, похожая на метку на конце палки. Кликните по ней (или по метке, если рамка встала не туда).');
    shPipAutoTip();
  }
  shPipLoad();
  shPip.timer = setInterval(() => { if (!shPip.freeze && --shPip.left <= 0) { shPip.left = SH_PIP_EVERY; shPipLoad(); } shPipClock(); shPipRingPlace(); }, 1000);
}
function shPipKey(e) { if (e.key === 'Escape') shPipClose(); }
function shPipClose() {
  clearInterval(shPip.timer);
  document.removeEventListener('keydown', shPipKey);
  if (shPip.el) shPip.el.remove();
  shPip.el = null;
  SHP.act = null;
}
function shPipClock() {
  const c = shPip.el && shPip.el.querySelector('[data-pipclock]');
  if (c) c.textContent = shPip.freeze ? (shTrainerTip() ? 'стоп-кадр включён: метка не крутится' : 'кадр стоит') : 'кадр обновится через ' + shPip.left + ' с';
}

// ---- режим тренажёра (html.is-trainer), окно «светоотражатель»: стоп-кадр сразу, рамка вокруг метки, цвет для второго вала подставляется сам ----
const shTrainerTip = () => document.documentElement.classList.contains('is-trainer') && shPip.mode === 'tip';
function shPipNote(text) {
  const n = shPip.el && shPip.el.querySelector('[data-pipnote]');
  if (n) { n.textContent = text; n.hidden = !text; }
}
// метка — компактное яркое пятно (белое или жёлтое, как на врезке урока) не у самого центра кадра (там ось), а ближе к концу палки;
// кадр делим на клетки 10×10 px и считаем яркие пиксели; берём клетку с самым плотным соседством 3×3, у которой ободок 5×5 почти пуст (блик-«лужа» отпадает)
function shPipFindMark() {
  const W = shPip.cv.width, H = shPip.cv.height, C = 10, gw = Math.ceil(W / C), gh = Math.ceil(H / C), cnt = new Uint16Array(gw * gh);
  const d = shPip.ctx.getImageData(0, 0, W, H).data;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = (y * W + x) * 4, R = d[i], G = d[i + 1], B = d[i + 2], mx = Math.max(R, G, B), mn = Math.min(R, G, B);
      if ((mx >= 235 && mx - mn <= 0.27 * mx) || (mx >= 230 && R >= B + 70 && G >= 0.55 * R)) cnt[Math.floor(y / C) * gw + Math.floor(x / C)]++;
    }
  }
  const sum = (cx, cy, r) => { let t = 0; for (let j = cy - r; j <= cy + r; j++) for (let i = cx - r; i <= cx + r; i++) if (i >= 0 && j >= 0 && i < gw && j < gh) t += cnt[j * gw + i]; return t; };
  let best = null;
  for (let cy = 0; cy < gh; cy++) {
    for (let cx = 0; cx < gw; cx++) {
      const s3 = sum(cx, cy, 1);
      if (s3 < 6 || Math.hypot((cx + 0.5) * C - W / 2, (cy + 0.5) * C - H / 2) < 0.15 * Math.min(W, H)) continue;
      if (sum(cx, cy, 2) - s3 > 0.5 * s3) continue;
      if (!best || s3 > best.s) best = { s: s3, cx, cy };
    }
  }
  if (!best) return null;
  let sx = 0, sy = 0, st = 0;                               // центр тяжести ярких пикселей вокруг найденной клетки
  for (let j = best.cy - 1; j <= best.cy + 1; j++) {
    for (let i = best.cx - 1; i <= best.cx + 1; i++) {
      if (i < 0 || j < 0 || i >= gw || j >= gh) continue;
      const n = cnt[j * gw + i];
      sx += (i + 0.5) * C * n; sy += (j + 0.5) * C * n; st += n;
    }
  }
  return st ? { x: sx / st, y: sy / st } : null;
}
function shPipRingPlace() {
  const ring = shPip.el && shPip.el.querySelector('[data-pipring]');
  if (!ring) return;
  if (!shPip.mark || !shPip.loaded) { ring.hidden = true; return; }
  const r = shPip.cv.getBoundingClientRect(), st = shPip.el.querySelector('.sh-pipov__stage').getBoundingClientRect();
  const k = r.width / shPip.cv.width, size = Math.max(36, 88 * k);
  ring.style.width = ring.style.height = size + 'px';
  ring.style.left = (r.left - st.left + shPip.mark.x * k - size / 2) + 'px';
  ring.style.top = (r.top - st.top + shPip.mark.y * k - size / 2) + 'px';
  ring.hidden = false;
}
function shPipAssist() {                                    // после загрузки кадра: найти метку и обвести
  if (!shTrainerTip()) return;
  shPip.mark = shPipTipBoxes(shPip.key).length ? null : shPipFindMark();     // метка уже взята: рамка не нужна
  shPipRingPlace();
  if (!shPip.mark && !shPipTipBoxes(shPip.key).length) shPipNote('Стоп-кадр включён: метка не крутится. Рамку программа не поставила: найдите самую яркую точку на конце палки и кликните по ней.');
}
// у обоих валов камеры метки одни и те же: если у соседнего вала цвет метки уже задан, программа подставляет его сама, ученику остаётся проверить и нажать «готово»
function shPipAutoTip() {
  const block = document.querySelector(`[data-shcol="${shPip.key}"]`);
  const cam = block && mvCam(block.dataset.cam), z = cam && cam.zones.find((q) => q.id === block.dataset.zone);
  if (!z || (z.tip_hsv || []).length) return;
  const src = cam.zones.find((q) => q !== z && q.type === 'cycle' && (q.tip_hsv || []).length);
  if (!src) return;
  const sb = document.querySelector(`[data-shcol="${cam.id}/${src.id}"] .sh-col__head b`), name = (sb && sb.textContent) || 'первого вала';
  mdEdit(() => { z.tip_hsv = src.tip_hsv.map((r) => r.slice()); }, true);
  shPip.tint = true;
  const ck = shPip.el && shPip.el.querySelector('[data-piptint]');
  if (ck) ck.checked = true;
  shPipNote('Программа уже нашла метку: цвет такой же, как у «' + name + '» (метки у валов одинаковые). Жёлтым подсвечено то, что она ловит. Проверьте и нажмите «готово».');
  shPipEnd();
}
// какой конец сейчас берём и что в его списке цветов
function shPipEnd() {
  if (!shPip.el) return;
  if (shPip.mode === 'tip') {
    const boxes = shPipTipBoxes(shPip.key);
    shPip.el.querySelector('[data-pipfoot]').innerHTML = '<span class="net-hint">Цвета светоотражателей:</span>' +
      (boxes.length ? boxes.map((r, i) => `<span class="sh-chip"><i class="sh-dot" style="background:${shHsv2Css(shNotMidHue(r), (r[2] + r[3]) / 2, (r[4] + r[5]) / 2)}"></i>отражатель ${i + 1}: оттенок ${r[0]}${r[0] > r[1] ? '→' : '–'}${r[1]}, насыщ. ${r[2]}–${r[3]}, ярк. ${r[4]}–${r[5]}</span>`).join('') : '<span class="net-hint">пока нет</span>') +
      '<span class="net-hint">Наведите на светоотражатель на конце палки: зелёная галочка — такой цвет уже ловится, жёлтый плюс — клик добавит его. «Показать, что ловится» подсветит всё, что сейчас примется за отражатель (неподвижные блики сервис отсеет сам, пока вал крутится).</span>';
    return;
  }
  shPip.el.querySelectorAll('[data-pipend] button').forEach((b) => b.classList.toggle('on', b.dataset.w === shPip.w));
  const R = shPipRanges(shPip.key, shPip.w), dotH = (r) => Math.round(r[0] + r[1]);
  const m = R.main, mainDot = shPip.w === 'red' ? 0 : Math.round(m[0] + m[1]);
  const chip = (txt, hue) => `<span class="sh-chip"><i class="sh-dot" style="background:hsl(${hue},75%,48%)"></i>${txt}</span>`;
  const mainTxt = shPip.w === 'red' ? `основной: оттенок ≤ ${m[0]} или ≥ ${m[1]}, насыщ. ≥ ${m[2]}, ярк. ≥ ${m[3]}` : `основной: оттенок ${m[0]}–${m[1]}, насыщ. ≥ ${m[2]}, ярк. ≥ ${m[3]}`;
  const gate = shPipGate(shPip.key), obj = gate ? 'указатель' : 'палку';
  shPip.el.querySelector('[data-pipfoot]').innerHTML = '<span class="net-hint">Что сейчас ловится у ' + (gate ? 'указателя' : (shPip.w === 'red' ? 'красного' : 'синего') + ' конца') + ':</span>' + chip(mainTxt, mainDot) +
    R.more.map((r, i) => chip(`ещё цвет ${i + 1}: оттенок ${r[0]}–${r[1]}, насыщ. ≥ ${r[2]}, ярк. ≥ ${r[3]}`, dotH(r))).join('') +
    R.not.map((r, i) => `<span class="sh-chip sh-chip--not"><i class="sh-dot sh-dot--not" style="background:${shHsv2Css(shNotMidHue(r), (r[2] + r[3]) / 2, (r[4] + r[5]) / 2)}"></i>не ловить ${i + 1}: оттенок ${r[0]}${r[0] > r[1] ? '→' : '–'}${r[1]}, насыщ. ${r[2]}–${r[3]}, ярк. ${r[4]}–${r[5]}</span>`).join('') +
    (shPip.mode === 'not'
      ? '<span class="net-hint">Наведите на то, что ловиться НЕ должно (корпус, блик): в лупе — цвет, который исключится; красный минус — сейчас ловится, клик вырежет его; зелёная галочка — уже исключён или и так не ловится.</span>'
      : '<span class="net-hint">Наведите на ' + obj + ': в лупе — цвет, который возьмётся; зелёная галочка — такой цвет уже ловится, красный плюс — клик добавит его.</span>');
}
async function shPipLoad() {
  if (!shPip.el || shPip.busy) return;
  shPip.busy = true;
  const block = document.querySelector(`[data-shcol="${shPip.key}"]`);
  const msg = shPip.el.querySelector('[data-pipmsg]');
  try {
    const r = await fetch('/api/motion/rod_mask?camera=' + encodeURIComponent(block.dataset.cam) + '&zone=' + encodeURIComponent(block.dataset.zone) + '&raw=1&w=' + SH_PIP_W + '&t=' + Date.now());
    if (!r.ok) throw new Error(r.status);
    const bmp = await createImageBitmap(await r.blob());
    if (!shPip.el) return;
    shPip.cv.width = bmp.width; shPip.cv.height = bmp.height;
    shPip.ctx.drawImage(bmp, 0, 0);
    const tc = shPip.el.querySelector('[data-piptc]');
    tc.width = bmp.width; tc.height = bmp.height;
    shPip.loaded = true;
    msg.hidden = true;
    shPipTint();
    shPipAssist();
  } catch (e) {
    if (!shPip.loaded) { msg.hidden = false; msg.textContent = 'Кадра нет: камера не подключена или сервис движения старой версии.'; }
  } finally { shPip.busy = false; }
}
// подсветка того, что ловится сейчас (по ползункам карточки): красным для красного конца, голубым для синего
function shPipTint() {
  const tc = shPip.el && shPip.el.querySelector('[data-piptint]') ? shPip.el.querySelector('[data-piptc]') : null;
  if (!tc || !shPip.loaded) return;
  const t = tc.getContext('2d');
  t.clearRect(0, 0, tc.width, tc.height);
  if (!shPip.tint) return;
  const R = shPipRanges(shPip.key, shPip.w), m = R.main, red = shPip.w === 'red';
  const src = shPip.ctx.getImageData(0, 0, tc.width, tc.height), out = t.createImageData(tc.width, tc.height), d = src.data, o = out.data;
  if (shPip.mode === 'tip') {                              // отражатели — жёлтым
    const boxes = shPipTipBoxes(shPip.key);
    for (let i = 0; i < d.length; i += 4) {
      const [h, s, v] = shRgb2Hsv(d[i], d[i + 1], d[i + 2]);
      if (boxes.some((r) => shBoxHit(r, h, s, v))) { o[i] = 250; o[i + 1] = 204; o[i + 2] = 21; o[i + 3] = 200; }
    }
    t.putImageData(out, 0, 0);
    return;
  }
  for (let i = 0; i < d.length; i += 4) {
    const [h, s, v] = shRgb2Hsv(d[i], d[i + 1], d[i + 2]);
    const hit = ((s >= m[2] && v >= m[3] && (red ? (h <= m[0] || h >= m[1]) : (h >= m[0] && h <= m[1]))) || R.more.some((r) => h >= r[0] && h <= r[1] && s >= r[2] && v >= r[3])) && !R.not.some((r) => shBoxHit(r, h, s, v));
    if (hit) { o[i] = red ? 255 : 40; o[i + 1] = red ? 40 : 200; o[i + 2] = red ? 40 : 255; o[i + 3] = 175; }
  }
  t.putImageData(out, 0, 0);
}
function shPipPos(e) {
  const r = shPip.cv.getBoundingClientRect();
  return { x: Math.floor((e.clientX - r.left) * shPip.cv.width / r.width), y: Math.floor((e.clientY - r.top) * shPip.cv.height / r.height), r };
}
function shPipMove(e) {
  if (!shPip.loaded) return;
  const { x, y, r } = shPipPos(e), loupe = shPip.el.querySelector('[data-piploupe]');
  const smp = shPipSmp(x, y);
  if (!smp) { loupe.hidden = true; return; }
  const tipMode = shPip.mode === 'tip';
  const by = tipMode ? (shPipTipHit(shPip.key, smp.h, smp.s, smp.v) ? 'отражатель ' + shPipTipHit(shPip.key, smp.h, smp.s, smp.v) : '') : shPipCovered(shPip.key, shPip.w, smp.h, smp.s, smp.v);
  const ex = tipMode ? 0 : shPipExcluded(shPip.key, shPip.w, smp.h, smp.s, smp.v);
  const notMode = shPip.mode === 'not';
  // режим «ловить»: ✓ — уже ловится, ＋ — клик добавит, ⊘ — исключён. Режим «не ловить»: ✓ — уже исключён или и так не ловится, － — сейчас ловится, клик вырежет
  const ok = notMode ? !by : !!by, N = 15, S = shPip.lp.width;
  const head = notMode ? (ok ? (ex ? '✓ уже исключён' : '✓ и так не ловится') : '－ ловится') : (by ? '✓ ловится' : (ex ? '⊘ исключён' : '＋ не ловится'));
  const sub = notMode ? (ok ? (ex ? 'не ловить ' + ex : 'исключать нечего') : escapeHtml(by) + ' · клик вырежет') : (by ? escapeHtml(by) : (ex ? 'не ловить ' + ex + ' — уберите строку' : (tipMode ? 'клик добавит цвет отражателя' : 'клик добавит цвет')));
  shPip.lctx.clearRect(0, 0, S, S);
  shPip.lctx.drawImage(shPip.cv, x - (N >> 1), y - (N >> 1), N, N, 0, 0, S, S);     // 15×15 пикселей кадра, увеличенных, без сглаживания
  shPip.lctx.strokeStyle = '#fff'; shPip.lctx.lineWidth = 1;
  shPip.lctx.strokeRect(S / 2 - S / N / 2, S / 2 - S / N / 2, S / N, S / N);
  loupe.className = 'sh-loupe ' + (ok ? 'ok' : 'no');
  loupe.querySelector('[data-piptag]').innerHTML = `<i class="sh-dot sh-dot--lg" style="background:rgb(${smp.rgb.join(',')})"></i><span><b>${head}</b><br><small>${sub} · H ${smp.h} S ${smp.s} V ${smp.v}</small></span>`;
  const st = shPip.el.querySelector('.sh-pipov__stage').getBoundingClientRect();
  loupe.hidden = false;                                    // размер лупы с подписью — после заполнения: у края кадра она переходит на другую сторону курсора
  let lx = e.clientX - st.left + 22, ly = e.clientY - st.top + 24;
  const lw = loupe.offsetWidth + 6, lh = loupe.offsetHeight + 6;
  if (lx + lw > st.width) lx = e.clientX - st.left - lw - 22;
  if (ly + lh > st.height) ly = e.clientY - st.top - lh - 18;
  loupe.style.left = Math.max(0, lx) + 'px';
  loupe.style.top = Math.max(0, ly) + 'px';
  loupe.hidden = false;
  shPip.cur = smp;
}
function shPipClick(e) {
  if (!shPip.loaded) return;
  const { x, y } = shPipPos(e), smp = shPipSmp(x, y);
  const msg = (html) => { const f = shPip.el && shPip.el.querySelector('[data-pipmsg]'); if (f) { f.hidden = false; f.innerHTML = html; clearTimeout(shPip.msgT); shPip.msgT = setTimeout(() => { f.hidden = true; }, 3500); } };
  if (!smp) return;
  if (shPip.mode === 'tip') {                              // светоотражатель: «ящик» вокруг цвета кончика строкой «отражатель»
    const key = shPip.key, hit = shPipTipHit(key, smp.h, smp.s, smp.v);
    if (hit) { msg('Этот цвет уже ловится (отражатель ' + hit + ')'); return; }
    const block = document.querySelector(`[data-shcol="${key}"]`);
    const cam = block && mvCam(block.dataset.cam), z = cam && cam.zones.find((q) => q.id === block.dataset.zone);
    if (!z) return;
    if ((z.tip_hsv || []).length >= 6) { msg('Не больше шести цветов отражателя — уберите ненужный в таблице.'); return; }
    const box = shTipBox(smp);
    mdEdit(() => { z.tip_hsv = (z.tip_hsv || []).concat([box]); }, true);
    msg('Добавлен цвет отражателя: H ' + smp.h + ', S ' + smp.s + ', V ' + smp.v);
    if (shTrainerTip()) { shPip.mark = null; shPipRingPlace(); shPipNote('Метка взята: цвет добавлен строкой «отражатель». «Показать, что ловится» подсветит всё, что программа примет за метку. Нажмите «готово».'); }
    shPipEnd();
    shPipTint();
    const nb = document.querySelector(`[data-shcol="${key}"]`);
    if (nb) shPrevLoad(nb, true);
    shPipMove(e);
    return;
  }
  const key = shPip.key, w = shPip.w, by = shPipCovered(key, w, smp.h, smp.s, smp.v), ex = shPipExcluded(key, w, smp.h, smp.s, smp.v), notMode = shPip.mode === 'not';
  if (notMode && !by) { msg(ex ? 'Этот цвет уже исключён (не ловить ' + ex + ')' : 'Этот цвет и так не ловится — исключать нечего'); return; }
  if (!notMode && by) { msg('Этот цвет уже ловится (' + escapeHtml(by) + ')'); return; }
  if (!notMode && ex) { msg('Этот цвет исключён (не ловить ' + ex + '): уберите строку в таблице, если он нужен'); return; }
  const block = document.querySelector(`[data-shcol="${key}"]`);
  const cam = block && mvCam(block.dataset.cam), z = cam && cam.zones.find((q) => q.id === block.dataset.zone);
  if (!z) return;
  const cl = (q, hi) => Math.max(0, Math.min(hi, Math.round(q)));
  if (notMode) {
    if ((z[w + '_not'] || []).length >= 6) { msg('Не больше шести исключённых цветов — уберите ненужный в таблице.'); return; }
    // «ящик» вокруг цвета: оттенок ±7 (у края круга — через ноль: «от» выше «до»), насыщенность ±40, яркость ±45
    const box = [(smp.h - 7 + 180) % 180, (smp.h + 7) % 180, cl(smp.s - 40, 255), cl(smp.s + 40, 255), cl(smp.v - 45, 255), cl(smp.v + 45, 255)];
    mdEdit(() => { z[w + '_not'] = (z[w + '_not'] || []).concat([box]); }, true);
    msg('Исключён цвет: H ' + smp.h + ', S ' + smp.s + ', V ' + smp.v);
  } else {
    if ((z[w + '_more'] || []).length >= 6) { msg('Не больше шести дополнительных цветов — уберите ненужный в таблице.'); return; }
    const range = [cl(smp.h - 6, 179), cl(smp.h + 6, 179), cl(Math.max(10, smp.s - 45), 255), cl(Math.max(10, smp.v - 50), 255)];
    mdEdit(() => { z[w + '_more'] = (z[w + '_more'] || []).concat([range]); }, true);      // сохраняет и перерисовывает карточки; окно остаётся
    msg('Добавлен цвет: H ' + smp.h + ', S ' + smp.s + ', V ' + smp.v);
  }
  shPipEnd();
  shPipTint();
  const nb = document.querySelector(`[data-shcol="${key}"]`);
  if (nb) shPrevLoad(nb, true);
  shPipMove(e);
}

function mdOnShPick(t) {
  const block = t.closest('[data-shcol]');
  if (!block) return;
  const key = block.dataset.shcol;
  if (t.dataset.f === 'view') {                            // переключатель «маска / кадр» на маленькой картинке карточки
    shView[key] = t.dataset.v;
    t.closest('.sh-seg').querySelectorAll('button').forEach((b) => b.classList.toggle('on', b === t));   // только свой переключатель: в карточке есть и «вести»
    shPrevLoad(block, true);
    return;
  }
  shPipOpen(key, t.dataset.w, t.dataset.mode);             // пипетка: большое окно («не ловить» — режим исключения)
}

function mdShaftsTabHtml() {
  const sc = shCfg();
  if (!MV.cfg) return '<p class="net-hint">Нет связи с сервисом движения.</p>';
  if (!sc) return '<p class="net-hint">Сервис движения старой версии: обновите его (UpdaterMotion.bat) — расчёта валов в нём ещё нет.</p>';
  const cams = mdCfgCams();
  const rows = cams.map((c) => `<label class="md-camrow"><span>${escapeHtml(c.name)}${mdIpTag(c.url)}</span>` +
    `<select data-md="c" data-cam="${escapeHtml(c.id)}" data-f="row" title="Какой ряд валов видит камера. Левый и правый вал определяются по положению осей в кадре (нужны две зоны-цикла «Разметить валы»)">` +
    mdSel([['', 'не задан'], ['lower', 'нижний (Н)'], ['upper', 'верхний (В)']], c.row || '') + '</select>' +
    `<span class="md-camrow" title="Камера видит те же валы зеркально главной (верхней): её левый вал в кадре — правый у верхней. В подписях левый и правый меняются местами, расчёт не меняется"><input type="checkbox" data-md="c" data-cam="${escapeHtml(c.id)}" data-f="row_mirror"${c.row_mirror ? ' checked' : ''} /> зеркально верхней</span></label>`).join('');
  const shafts = SH_IDS.map((id) => {
    const o = sc.shafts[id].out_rpm;
    return `<tr><td><b>${SH_NAME[id]}</b> <span class="net-hint">${SH_FULL[id]}</span></td><td id="md-shs-${id}" class="net-hint">–</td>` +
      `<td class="md-num" id="md-sha-${id}">–</td><td class="md-num" id="md-shv-${id}">–</td>` +
      `<td>${mdOutCell(o, `data-md="sh" data-id="${id}"`, false, 'sr', [['', 'нет'], ['holding', 'регистр']])}</td></tr>`;
  }).join('');
  const pairs = SH_PAIRS.map((id) => mdShaftPairHtml(id, sc.pairs[id])).join('');
  const colors = mdRodColorsHtml();
  const timing = mdShTimingHtml(sc, cams);
  const loss = mdLossHtml();
  const autocal = mdAutocalHtml();
  return `<details class="md-det" open><summary>Ряды камер ${mdHelp('Задайте каждой камере ряд валов. Левый и правый вал в ряду определяются по положению оси в кадре: левее — левый. У камеры должны быть размечены две зоны-цикла (кнопка «Разметить валы»).')}</summary>
      <div class="md-camlist">${rows || '<span class="net-hint">В сервисе движения камер нет.</span>'}</div></details>
    <details class="md-det" open><summary>Скорости валов ${mdHelp('Скорость вала — обороты в минуту по наклону угла за окно (в карточке зоны). Регистр пишется ×100; 0 — нет данных. То же, что «скорость» в зоне-цикле, только по названию вала.')}</summary>
      <table class="md-table"><thead><tr><th>Вал</th><th>Откуда</th><th>Угол</th><th>Скорость</th><th>Регистр скорости в ПЛК</th></tr></thead><tbody>${shafts}</tbody></table></details>
    <details class="md-det" open><summary>Время кадров ${mdHelp('Камеры отдают кадр с задержкой (очередь кодера и декодера), и у разных камер она разная. Углы двух камер сравниваются по времени СЪЁМКИ кадра: приход минус задержка камеры. Задержку меряет tools\cam_latency_check.py (по времени, вшитому в картинку камеры). Здесь видно, идут ли камеры в такт: разъезд кадров — на сколько секунд разнесены последние кадры двух камер после поправки на задержку.')}</summary>${timing}</details>
    <details class="md-det" open><summary>Карта потерь ${mdHelp('Где и когда палка пропадает: кольцо — по углу красного конца (0° вверху, по часовой), столбики — по часам суток. Помогает понять, виновато ли освещение в определённый час или палка теряется в одном положении (блик, тень, цвет корпуса).')}</summary>${loss}</details>
    <details class="md-det" open><summary>Автоподгонка ${mdHelp('Сама подбирает цвета красной и синей половин палки, центр оси и радиус по записи вращения. Нужна после сдвига камеры, смены света или когда палка то пропадает, то ловится. Результат применяется только вашей кнопкой.')}</summary>${autocal}</details>
    <details class="md-det"><summary>Цвета палок ${mdHelp('Красная и синяя половины палки находятся по цвету. Если палка то пропадает, то ловится — подберите пороги: картинка показывает, что именно попадает в маску. У каждого вала свои пороги (ракурс и свет разные).')}</summary>${colors}</details>
    <div class="md-sub">Разности валов</div>
    <div class="md-statwin">Среднее / мин / макс за <select data-md="sh" data-f="statwin">${mdSel(SH_STAT_WINS, SH.statWin)}</select> ${mdHelp('Среднее, минимум, максимум и среднее по модулю Δ угла и Δ скорости каждой пары за выбранный период — по всем четырём парам сразу. Берутся только секунды, когда видны обе палки и ни у одной нет удержания. История копится в сервисе движения (до 5 ч) и после его перезапуска начинается заново.')}</div>
    <div class="net-hint" id="md-sh-note"></div>
    ${pairs}`;
}

// «Время кадров»: выравнивание камер по времени съёмки, усреднение Δ, задержка и частота кадров каждой камеры, разъезд кадров пар
function mdShTimingHtml(sc, cams) {
  const rows = cams.filter((c) => c.row).map((c) => `<tr><td>${escapeHtml(c.name)}${mdIpTag(c.url)}</td><td class="md-num" id="md-sht-fps-${escapeHtml(c.id)}">–</td>` +
    `<td class="md-num" id="md-sht-dt-${escapeHtml(c.id)}">–</td>` +
    `<td class="md-num" id="md-sht-q-${escapeHtml(c.id)}">–</td>` +
    `<td>${mdNum(`data-md="c" data-cam="${escapeHtml(c.id)}" data-f="latency_s"`, c.latency_s || 0, 'min="0" max="15" step="0.05"')}</td></tr>`).join('');
  const align = sc.align !== false;
  const avg = sc.avg_s == null ? 4 : sc.avg_s;
  const stopS = sc.stop_s == null ? 0 : sc.stop_s;
  return `<div class="md-zone__row md-mx-set">
      <label class="switch-toggle md-sw md-sw--sm" title="Сравнивать углы двух камер на ОДИН момент времени съёмки (интерполяция между кадрами) вместо «последнего кадра каждой камеры». Результат запаздывает на задержку камер + 0,6 с — для тревоги это не важно"><span class="switch"><input type="checkbox" data-md="sh" data-id="_" data-f="align"${align ? ' checked' : ''} /><span class="switch-track"></span></span><span class="md-lbl md-lbl--on">по времени съёмки</span></label>
      <span class="md-lbl" title="Δ угла каждой пары усредняется за это окно: шум распознавания ≈ ±1° сглаживается, настоящий сдвиг не прячется. Тревога и запись в ПЛК идут по среднему. 0 — без усреднения">усреднение Δ, с</span>${mdNum('data-md="sh" data-id="_" data-f="avg_s"', avg, 'min="0" max="60" step="0.5"')}
      <span class="md-lbl" title="Тревога «вал стоит»: вал не крутится (за 10 с угол сдвинулся меньше 5°) дольше стольких секунд. Горит отдельно от тревоги по Δ угла и не гасит её. Палку не видно — счёт не сбрасывается. 0 — выключена">тревога «стоит», с</span>${mdNum('data-md="sh" data-id="_" data-f="stop_s"', stopS, 'min="0" max="3600" step="5"')}</div>
    <table class="md-table"><thead><tr><th>Камера</th><th>кадров/с</th><th>шаг кадров p50 / p95, мс</th><th title="Сколько секунд кадр простоял в очереди: обработка не успевала за камерой (камера даёт кадров больше, чем сервис разбирает). Сервис сам выбрасывает кадры из очереди, пока она длиннее 0,5 с. Дольше 1 с — Δ между камерами не доверяем: тревога стоит как есть, самоподстройка не учится. Растёт или часто красная — снизьте «Кадров/с в анализ» (вал ≈ 4°/с, хватает 4–5)">очередь, с (сейчас / макс за мин.)</th><th title="Через сколько секунд после съёмки кадр приходит в сервис. Меряется tools\cam_latency_check.py">задержка кадра, с</th></tr></thead><tbody>${rows || '<tr><td colspan="5" class="net-hint">Задайте ряд камеры</td></tr>'}</tbody></table>
    <div class="net-hint" id="md-sht-lag"></div><div class="md-zstat" id="md-sht-pairs"></div><div class="md-zstat" id="md-sht-off"></div>`;
}

function mdPaintShTiming() {
  const s = shSnap();
  const t = s && s.timing;
  if (!t) return;
  Object.keys(t.cameras || {}).forEach((cid) => {
    const c = t.cameras[cid];
    const f = mdEl('md-sht-fps-' + cid), d = mdEl('md-sht-dt-' + cid);
    if (f) f.textContent = c.fps == null ? '–' : c.fps.toFixed(1);
    if (d) d.textContent = c.dt_p50_ms == null ? '–' : c.dt_p50_ms + ' / ' + c.dt_p95_ms;
    const q = mdEl('md-sht-q-' + cid);
    if (q) {                                                  // очередь кадров: null — источник не отдаёт время потока (файл) и очередь не меряется
      const mx = c.lag_max_s == null ? 0 : c.lag_max_s;
      q.textContent = c.lag_s == null ? '–' : c.lag_s.toFixed(2) + ' / ' + mx.toFixed(2) + (c.skipped ? ' · выброшено ' + c.skipped : '');
      q.style.color = mx > 1 ? '#f87171' : mx > 0.5 ? '#f59e0b' : '';
    }
  });
  const lag = mdEl('md-sht-lag');
  if (lag) lag.textContent = t.aligned ? 'Сравнение на момент «сейчас − ' + t.compare_lag_s + ' с»: кадры обеих камер выровнены по времени съёмки.' : 'Кадры сравниваются «последний с каждой камеры» (выравнивание выключено или ряды ещё копятся).';
  const off = mdEl('md-sht-off');
  if (off) off.innerHTML = mdShOffsetHtml(t.offset);
  const p = mdEl('md-sht-pairs');
  if (!p) return;
  const rows = SH_PAIRS.filter((id) => t.pairs && t.pairs[id] && !t.pairs[id].same_camera && t.pairs[id].skew_avg_s != null).map((id) => {
    const x = t.pairs[id];
    const inStep = x.skew_avg_s < 0.5;
    return `<div class="md-zstat__row" title="Разъезд = |время съёмки последнего кадра первой камеры − второй|. Задержки указаны верно — он порядка половины периода кадров (десятые доли секунды); если секунды, задержка камеры в настройке не та">${SH_PAIR_NAME[id]}: разъезд кадров ср <b class="md-zstat__cur">${x.skew_avg_s.toFixed(2)} с</b> (${x.skew_avg_deg.toFixed(1)}°) · макс ${x.skew_max_s.toFixed(2)} с (${x.skew_max_deg.toFixed(1)}°) · <span style="color:${inStep ? '#4ade80' : '#f59e0b'}">${inStep ? 'в такт' : 'не в такт — проверьте задержки'}</span></div>`;
  });
  p.innerHTML = rows.join('');
}

// Оценка расхождения камер по Δ углов левых/правых валов двух рядов (сервис: motion_shafts.camera_offset): чья камера старше и на сколько секунд
function mdShOffsetHtml(o) {
  if (!o) return '';
  const tip = 'Оценка по Δ углов пар НЛВ–ВЛВ и НПВ–ВПВ за последние 5 минут: Δ делим на скорость вала. Левые и правые валы крутятся навстречу, поэтому задержка камеры даёт Δ с разными знаками, а ошибка эталона или ракурса — с одинаковыми. Δ меряется от эталона: оценка показывает, на сколько камеры разошлись с момента, когда снят эталон. Влияют только секунды, в которые оба вала видны и крутятся.';
  const s = o.s, name = escapeHtml(o.name);
  if (s < 0.3) return `<div class="md-zstat__row" title="${tip}">Оценка расхождения камер: <span style="color:#4ade80">в такт (меньше 0,3 с)</span></div>`;
  if (o.agree === false) return `<div class="md-zstat__row" title="${tip}">Оценка расхождения камер: <span style="color:#f59e0b">пары не согласны — похоже, это не задержка камеры (эталон или ракурс)</span></div>`;
  const cur = o.latency_s == null ? 0 : o.latency_s;
  const note = o.agree === true ? 'обе пары согласны' : 'по одной паре';
  return `<div class="md-zstat__row" title="${tip}">Оценка расхождения камер: кадры «${name}» старше на <b class="md-zstat__cur">${s.toFixed(1)} с</b> (${note}) · <span style="color:#f59e0b">задержка кадра ${name}: сейчас ${cur.toFixed(2)} → ${(cur + s).toFixed(2)} с; после правки снимите эталон заново</span></div>`;
}

function mdShaftPairHtml(id, p) {
  const a = `data-md="sh" data-id="${id}"`;
  return `<div class="md-zone md-mirror" data-shpair="${id}">
    <div class="md-zone__ctl">
      <div class="md-zone__row"><b>${SH_PAIR_NAME[id]}</b><span class="net-hint">${SH_PAIR_NOTE[id]}</span><span class="md-sp"></span>
        <span class="cv-bit" id="md-shb-${id}" title="Тревога: разность больше допуска (угла или скорости)">–</span></div>
      <div class="md-zstat" id="md-shst-${id}"></div>
      <div class="md-zone__row"><span class="md-lbl" title="Отклонение углов от эталона, °. Левый и правый вал одного ряда — зеркально (сумма), левые и правые валы рядов — одинаково (разность). Показано среднее за время усреднения (блок «Время кадров»), тревога идёт по нему же">Δ угла</span><span class="md-num" id="md-sha-p-${id}">–</span>
        <span class="md-lbl" title="|скорость первого| − |скорость второго|, об/мин. Направление вращения не важно">Δ скорости</span><span class="md-num" id="md-shr-${id}">–</span></div>
      <div class="md-zone__row md-mx-set"><span class="md-lbl" title="Тревога, когда |Δ угла| не меньше допуска. 0 — тревога по углу выключена">допуск угла, °</span>${mdNum(a + ' data-f="tol_angle"', p.tol_angle, 'min="0" max="180" step="0.5"')}
        <span class="md-lbl" title="Какое значение считать нулём. Камеры смотрят под разными ракурсами, поэтому ноль снимается вручную, когда валы стоят в нужном положении">эталон, °</span>${mdNum(a + ' data-f="ref"', p.ref, 'min="-180" max="180" step="0.5"')}
        <button type="button" class="btn-secondary md-x" ${a} data-f="calib" title="Принять текущее положение валов за ноль разности углов (нужны оба вала в кадре)">эталон = сейчас</button>
        <button type="button" class="btn-secondary md-x" ${a} data-f="calibavg" title="Автоподбор: ноль = среднее значение разности углов за период, выбранный вверху блока. Валы при этом идут как обычно, точно ловить «ноль» не нужно">эталон = среднее за период</button></div>
      <div class="md-zone__row md-mx-set"><span class="md-lbl" title="Тревога, когда |Δ скорости| не меньше допуска. 0 — тревога по скорости выключена">допуск скорости, об/мин</span>${mdNum(a + ' data-f="tol_rpm"', p.tol_rpm, 'min="0" step="0.1"')}</div>
      <div class="md-zone__row md-mx-set">
        <label class="switch-toggle md-sw md-sw--sm" title="Волна Δ за оборот — перекос камер, он повторяется. Сервис сам выучивает её по скользящему окну и вычитает: Δ держится около эталона, а свет и положение камер подстраиваются. Учится только форма волны: настоящий разъезд валов в неё не уходит и виден в Δ сразу. Тревога и запись в ПЛК идут по Δ с коррекцией."><span class="switch"><input type="checkbox" ${a} data-f="learn"${p.learn === false ? '' : ' checked'} /><span class="switch-track"></span></span><span class="md-lbl md-lbl--on">автокоррекция</span></label>
        <span class="md-lbl" title="За какое время учится форма: скользящее окно. Больше — спокойнее, меньше — быстрее следует за светом и камерой">окно</span>${mdNum(a + ' data-f="learnmin"', p.learn_min || 30, 'min="5" max="240" step="5"')}<span class="md-lbl">мин</span>
        <span class="net-hint" id="md-shl-${id}"></span></div>
      <div class="md-zone__row md-mx-set"><span class="md-lbl" title="Регистр: Δ угла в 0,1° со знаком (uint16). Адрес не задан — в ПЛК не пишется. ПЛК включается на вкладке «ПЛК · сценарии · группы»">Δ угла → ПЛК</span>${mdOutCell(p.out_angle, a, false, 'oa', [['', 'нет'], ['holding', 'регистр']])}
        <span class="md-lbl" title="Регистр: Δ скорости в 0,01 об/мин со знаком (uint16)">Δ скорости → ПЛК</span>${mdOutCell(p.out_rpm, a, false, 'or', [['', 'нет'], ['holding', 'регистр']])}</div>
    </div>
    <div class="md-zone__chart md-mx2">
      <div class="md-mxc"><span class="md-mxc__t">Δ угла без коррекции, °</span><canvas id="md-shc-w-${id}" height="64"></canvas></div>
      <div class="md-mxc"><span class="md-mxc__t">Δ угла с коррекцией, °</span><canvas id="md-shc-a-${id}" height="64"></canvas></div>
      <div class="md-mxc"><span class="md-mxc__t">Δ скорости, об/мин</span><canvas id="md-shc-r-${id}" height="64"></canvas></div>
    </div>
  </div>`;
}

const shClamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

async function mdOnShafts(t) {
  const sc = shCfg();
  if (!sc) return;
  const id = t.dataset.id, f = t.dataset.f;
  if (f === 'statwin') {                                     // период статистики: один на весь блок
    SH.statWin = Number(t.value);
    SH.stats = {};
    try { localStorage.setItem(SH_STAT_KEY, String(SH.statWin)); } catch (e) { /* не критично */ }
    mdPaintShaftStats();
    mdShaftsStats(true);
    return;
  }
  if (f === 'align' || f === 'avg_s' || f === 'stop_s') {    // настройки блока «Время кадров» и тревога «стоит»: на весь блок валов
    mdEdit(() => { if (f === 'align') sc.align = t.checked; else if (f === 'stop_s') sc.stop_s = shClamp(parseFloat(t.value) || 0, 0, 3600); else sc.avg_s = shClamp(parseFloat(t.value) || 0, 0, 60); });
    return;
  }
  if (f === 'calib') { shCalibrate(id); return; }
  if (f === 'calibavg') { shCalibrateAvg(id); return; }
  const out = (cur, kindF) => (f === kindF ? mdKeepPlc(cur, t.value ? { kind: t.value, address: (cur && cur.address) || 0 } : null) : cur);
  mdEdit(() => {
    if (SH_PAIRS.includes(id)) {
      const p = sc.pairs[id];
      if (f === 'tol_angle') p.tol_angle = shClamp(parseFloat(t.value) || 0, 0, 180);
      else if (f === 'tol_rpm') p.tol_rpm = Math.max(0, parseFloat(t.value) || 0);
      else if (f === 'ref') p.ref = shClamp(parseFloat(t.value) || 0, -180, 180);
      else if (f === 'learn') p.learn = t.checked;
      else if (f === 'learnmin') p.learn_min = shClamp(parseInt(t.value, 10) || 30, 5, 240);
      else if (f === 'oakind') p.out_angle = out(p.out_angle, 'oakind');
      else if (f === 'oaaddr') { if (p.out_angle) p.out_angle.address = shClamp(parseInt(t.value, 10) || 0, 0, 65535); }
      else if (f === 'orkind') p.out_rpm = out(p.out_rpm, 'orkind');
      else if (f === 'oraddr') { if (p.out_rpm) p.out_rpm.address = shClamp(parseInt(t.value, 10) || 0, 0, 65535); }
    } else if (sc.shafts[id]) {
      const s = sc.shafts[id];
      if (f === 'srkind') s.out_rpm = out(s.out_rpm, 'srkind');
      else if (f === 'sraddr') { if (s.out_rpm) s.out_rpm.address = shClamp(parseInt(t.value, 10) || 0, 0, 65535); }
    }
  }, /kind$/.test(f));
}

function shSetNote(text, cls) {
  SH.note = text || '';
  SH.noteCls = cls || '';
  const n = mdEl('md-sh-note');
  if (n) { n.textContent = SH.note; n.style.color = cls === 'bad' ? '#f87171' : ''; }
}

// «эталон = сейчас»: сервис запоминает текущую разность за ноль и сам сохраняет конфиг; потом перечитываем его
async function shCalibrate(pid) {
  const p = shSnap() && shSnap().pairs && shSnap().pairs[pid];
  if (!p || !p.valid) { shSetNote('Нет данных: у обоих валов пары должна быть найдена палка (ряд камеры задан, КЗ включено).', 'bad'); return; }
  if (!confirm('Принять текущее положение валов ' + SH_PAIR_NAME[pid] + ' за ноль разности углов? Валы должны стоять там, где разность должна быть равна нулю.')) return;
  if (MV.dirty) { clearTimeout(MD.saveTimer); await mdFlush(); }       // несохранённые правки уйдут раньше, чтобы эталон не затёрся
  const r = await mvJson('/api/motion/shafts_calibrate', { pair: pid });
  if (!r || r.error) { shSetNote('Эталон не снят: ' + ((r && r.error) || 'нет ответа'), 'bad'); return; }
  MV.dirty = false;
  await mvRefreshConfig();
  MD.key = '';
  renderMotionDock();
  shSetNote('Эталон ' + SH_PAIR_NAME[pid] + ' = ' + shSgn(r.ref, 1) + '°, разность углов теперь около нуля.', 'ok');
}

// автоподбор эталона: ноль = среднее Δ угла за выбранный период. Разовое действие по кнопке (не постоянная подстройка:
// постоянная впитала бы настоящий рассинхрон). Если за период валы реально разошлись, эталон тоже съедет — поэтому показываем цифры и спрашиваем.
async function shCalibrateAvg(pid) {
  const st = SH.stats[pid];
  const need = 30;
  if (!st || st.window_s !== SH.statWin || !st.angle || st.n < need || st.ref_suggest == null) {
    shSetNote('Мало данных для ' + SH_PAIR_NAME[pid] + ': за ' + mdFmtWin(SH.statWin) + ' набралось ' + ((st && st.n) || 0) + ' с с видимыми палками без удержания, нужно хотя бы ' + need + '. Подождите или выберите период короче.', 'bad');
    return;
  }
  const a = st.angle;
  const after = shSgn(a.min - a.avg, 1) + '…' + shSgn(a.max - a.avg, 1);
  if (!confirm('Принять за ноль среднее ' + SH_PAIR_NAME[pid] + ' за ' + mdFmtWin(st.span_s) + ' (' + st.n + ' с)?\n\n' +
    'Эталон: ' + shSgn(st.ref, 1) + '° → ' + shSgn(st.ref_suggest, 1) + '°\n' +
    'Среднее Δ сейчас ' + shSgn(a.avg, 1) + '°, после эталона среднее станет ≈ 0, колебания ' + after + '°.\n\n' +
    'Делайте, когда валы работают штатно: если за этот период они реально разошлись, расхождение уйдёт в эталон.')) return;
  if (MV.dirty) { clearTimeout(MD.saveTimer); await mdFlush(); }
  const r = await mvJson('/api/motion/shafts_calibrate', { pair: pid, window: SH.statWin });
  if (!r || r.error) { shSetNote('Эталон не снят: ' + ((r && r.error) || 'нет ответа'), 'bad'); return; }
  MV.dirty = false;
  await mvRefreshConfig();
  MD.key = '';
  renderMotionDock();
  SH.stats = {};
  mdShaftsStats(true);
  shSetNote('Эталон ' + SH_PAIR_NAME[pid] + ': ' + shSgn(r.before, 1) + '° → ' + shSgn(r.ref, 1) + '° (среднее за ' + mdFmtWin(r.span_s) + ').', 'ok');
}

// ср / мин / макс за период под каждой парой (значения приходят раз в 5 с, перерисовка — вместе с общим опросом)
const shFmtStat = (a, unit, d) => `ср <b class="md-zstat__cur">${shSgn(a.avg, d)}${unit}</b> · мин ${shSgn(a.min, d)} · макс ${shSgn(a.max, d)} · по модулю ${Number(a.avg_abs).toFixed(d)}`;
function mdPaintShaftStats() {
  SH_PAIRS.forEach((id) => {
    const el = mdEl('md-shst-' + id);
    if (!el) return;
    const st = SH.stats[id];
    if (!st) { el.innerHTML = ''; return; }
    if (!st.angle) { el.innerHTML = `<div class="md-zstat__row">за ${mdFmtWin(st.window_s)} нет данных: палки не видны или идёт удержание</div>`; return; }
    const note = st.span_s < st.window_s * 0.9 ? ` <span class="md-zstat__note">накоплено за ${mdFmtWin(st.span_s)}</span>` : '';
    const tip = 'Отклонение углов от эталона за период; «по модулю» — среднее |Δ|, показывает, насколько валы расходятся в целом, без взаимной компенсации + и −';
    const raw = st.angle_raw;                                          // старый сервис отдаёт одну строку (angle) — показываем как раньше
    el.innerHTML = (raw
      ? `<div class="md-zstat__row is-main" title="${tip}. Без автокоррекции: от эталона, волна за оборот не вычтена">Δ угла без коррекции за ${mdFmtWin(st.window_s)}: ${shFmtStat(raw, '°', 1)}${note}</div>` +
        `<div class="md-zstat__row is-main" title="${tip}. С автокоррекцией: из Δ вычтена выученная волна за оборот; по этим числам идут тревога и запись в ПЛК">Δ угла с коррекцией: ${shFmtStat(st.angle, '°', 1)}</div>`
      : `<div class="md-zstat__row is-main" title="${tip}">Δ угла за ${mdFmtWin(st.window_s)}: ${shFmtStat(st.angle, '°', 1)}${note}</div>`) +
      `<div class="md-zstat__row" title="|скорость первого| − |скорость второго| за период">Δ скорости: ${shFmtStat(st.rpm, ' об/мин', 2)}</div>`;
  });
}

async function mdShaftsStats(force) {
  if (MD.tab !== 'shafts' || SH.statBusy || (!force && Date.now() - SH.statAt < 5000)) return;
  SH.statBusy = true;
  SH.statAt = Date.now();
  const win = SH.statWin;
  try {
    for (const id of SH_PAIRS) {
      const r = await mvApi('/api/motion/shafts_stats?pair=' + id + '&window=' + win);
      if (r && !r.error && win === SH.statWin) SH.stats[id] = r;
    }
  } finally { SH.statBusy = false; }
  mdPaintShaftStats();
}

// живые значения: таблица валов и разности пар (раз в секунду вместе с опросом сервиса)
function mdPaintShafts() {
  const s = shSnap();
  if (!s || !s.shafts) return;
  const camName = (id) => { const c = id && mvCam(id); return c ? c.name : ''; };
  SH_IDS.forEach((id) => {
    const x = s.shafts[id];
    const src = mdEl('md-shs-' + id), ang = mdEl('md-sha-' + id), v = mdEl('md-shv-' + id);
    if (src) src.textContent = x.assigned ? camName(x.camera) + ' · ' + ((mvCam(x.camera) || { zones: [] }).zones.find((z) => z.id === x.zone) || { name: x.zone }).name : 'не назначен (задайте ряд камеры и разметьте валы)';
    if (ang) ang.textContent = x.valid ? x.angle.toFixed(1) + '°' : '—';
    if (v) { v.textContent = x.valid ? Math.abs(x.rpm).toFixed(2) + ' об/мин ' + mvDirIcon(x.rpm) : '—'; v.style.opacity = x.coast ? '.5' : ''; }
  });
  SH_PAIRS.forEach((id) => {
    const p = s.pairs[id];
    const a = mdEl('md-sha-p-' + id), r = mdEl('md-shr-' + id), b = mdEl('md-shb-' + id);
    if (a) { a.textContent = p.valid ? shSgn(p.angle_diff, 1) + '°' : '—'; a.style.color = p.valid && p.alarm_angle ? '#f87171' : ''; }
    if (r) { r.textContent = p.valid ? shSgn(p.rpm_diff, 2) + ' об/мин' : '—'; r.style.color = p.valid && p.alarm_rpm ? '#f87171' : ''; }
    if (b) { const al = p.alarm_angle || p.alarm_rpm ? 1 : 0; b.textContent = al; b.style.color = al ? '#f87171' : ''; }
    const l = mdEl('md-shl-' + id);
    if (l) l.textContent = !p.learn ? 'выключена' : (p.learn.ready ? 'учится · форма ±' + (p.learn.amp / 2).toFixed(1) + '°' : 'копит: ' + p.learn.bins + ' из 36 ячеек');
  });
  if (SH.noteCls === '' && !SH.note) shSetNote('', '');
  mdShaftsHist();
  mdShaftsStats();
  mdPaintShaftStats();
  mdPaintShTiming();
  shPrevPaint();
  shLossRefresh(false);
  shAcPaintAll();
}

// графики разностей: тянем историю сервиса раз в 5 с, пока вкладка открыта
async function mdShaftsHist(force) {
  if (MD.tab !== 'shafts' || SH.busy || (!force && Date.now() - SH.histAt < 5000)) return;
  SH.busy = true;
  SH.histAt = Date.now();
  try {
    const win = MD.win || 600;
    for (const id of SH_PAIRS) {
      const h = await mvApi('/api/motion/shafts_history?pair=' + id + '&window=' + win + '&points=300');
      if (h && !h.error && h.t) { SH.hist[id] = h; mdDrawShaftChart(id); }
    }
  } finally { SH.busy = false; }
}

function mdDrawShaftChart(id) {
  const h = SH.hist[id];
  if (!h || h.t.length < 2) return;
  const ok = h.t.map(() => 1);
  const span = (vals, min) => Math.max(min, Math.ceil(Math.max(...vals.map((v) => Math.abs(v))) * 1.2));
  const ca = mdEl('md-shc-a-' + id), cr = mdEl('md-shc-r-' + id), cw = mdEl('md-shc-w-' + id);
  const pc = (shCfg() || { pairs: {} }).pairs[id] || {};
  const m = span((h.angle_raw || []).concat(h.angle), 5);             // один масштаб у обоих графиков угла: разницу с коррекцией и без видно сразу
  if (cw && h.angle_raw) mdDrawSeries(cw, h.t, h.angle_raw, ok, -m, m, { lines: [{ v: 0, color: '#64748b' }] });
  if (ca) { mdDrawSeries(ca, h.t, h.angle, ok, -m, m, { lines: [{ v: 0, color: '#64748b' }].concat(pc.tol_angle ? [{ v: pc.tol_angle, color: '#f59e0b' }, { v: -pc.tol_angle, color: '#f59e0b' }] : []) }); }
  if (cr) { const m = span(h.rpm, 1); mdDrawSeries(cr, h.t, h.rpm, ok, -m, m, { lines: [{ v: 0, color: '#64748b' }].concat(pc.tol_rpm ? [{ v: pc.tol_rpm, color: '#f59e0b' }, { v: -pc.tol_rpm, color: '#f59e0b' }] : []) }); }
}

// ---- автоподгонка валов: запись вращения (≈2 оборота) → подбор цветов, оси и радиуса → «было → стало» → «Применить» ----
// Считает сервис движения (motion_autocal.py); тут кнопка, ход, результат. Результат — предложение: настройки меняются только по «Применить».
const SHAC_MIN = window.TRAINER ? 10 : 75;                         // в тренажёре запись короче (по умолчанию 30 с), в бою 150 с
const SHAC = { data: {}, at: {}, busy: {}, starting: {}, sec: window.TRAINER ? 30 : 150 };
const shAcRunning = (d) => !!d && ['starting', 'recording', 'tuning'].includes(d.state);

function mdAutocalHtml() {
  const cams = mdCfgCams().filter((c) => (c.zones || []).some((z) => z.type === 'cycle' && z.enabled !== false));
  if (!cams.length) return '<span class="net-hint">Размеченных валов нет: нужны зоны-цикл («Разметить валы»).</span>';
  return `<div class="net-hint">Палки крутятся сами, ничего двигать не надо. Сервис запишет вращение (по умолчанию 150 с — около двух оборотов), подберёт цвета красной и синей половин, центр оси и радиус и покажет, что стало лучше. Применяется кнопкой.</div>` + cams.map((c) => {
    const k = escapeHtml(c.id), w = Object.assign({ on: false, min_pct: 95 }, c.autocal_watch);
    return `<div class="md-zone sh-ac" data-shac="${k}"><div class="md-zone__ctl">
      <div class="md-zone__row"><label class="switch-toggle md-sw md-sw--sm" title="Раз в 30 минут сервис смотрит, как часто палки находятся. Если реже порога — сам подгоняет цвета, ось и радиус, применяет результат, если он заметно лучше, и через 30 минут сверяет: стало хуже — возвращает прежние настройки. Всё пишется в журнал."><span class="switch"><input type="checkbox" data-md="shac" data-cam="${k}" data-f="watch"${w.on ? ' checked' : ''} /><span class="switch-track"></span></span><span class="md-lbl md-lbl--on">следить и подгонять сам</span></label>
        <span class="md-lbl" title="Ниже этой видимости палки за 30 минут — подгонка запускается сама">порог, %</span>${mdNum(`data-md="shac" data-cam="${k}" data-f="watchpct"`, w.min_pct, 'min="50" max="100" step="1"')}
        <a class="net-hint" href="/api/motion/autocal/report?camera=${k}" target="_blank" rel="noopener" title="Видимость палок днём и ночью, проверка текущих настроек на снимках, история подгонок">отчёт день / ночь</a></div>
      <div class="md-zone__row"><b>${escapeHtml(c.name)}</b>${mdIpTag(c.url)}<span class="md-sp"></span>
        <span class="md-lbl" title="Сколько секунд записывать вращение. ${window.TRAINER ? 'В обучении хватает короткой записи: от 10 до 300 с' : 'Вал делает оборот примерно за 75 с; от 75 до 300 с'}">запись, с</span>${mdNum(`data-md="shac" data-cam="${k}" data-f="sec"`, SHAC.sec, `min="${SHAC_MIN}" max="300" step="${window.TRAINER ? 5 : 15}"`)}
        <button type="button" class="btn-secondary md-x" data-md="shac" data-cam="${k}" data-f="start" title="Записать вращение палок и подобрать цвета, центр и радиус">Подогнать валы</button></div>
      <div data-shacst="${k}"></div></div></div>`;
  }).join('');
}

const shPct = (v) => Math.round(100 * v) + ' %';
function shAcResultHtml(d) {
  const ids = Object.keys(d.results || {});
  const rows = ids.map((zid) => {
    const r = d.results[zid], b = r.before, a = r.after;
    const lost = Math.abs(b.rpm) < 0.25;                              // до подгонки палку не удавалось отслеживать (залипала на неподвижной цели)
    const sect = (a.sectors || []).map((p, i) => `<i style="background:${shLossColor(p)}" title="${i * 30}–${i * 30 + 30}°: ${shPct(p)}"></i>`).join('');
    const o = r.old, n = r.new, hs = (v) => 'H ' + v[0] + '–' + v[1] + ', S ≥ ' + v[2] + ', V ≥ ' + v[3];
    const rd = (v) => 'красный H ≤ ' + v[0] + ' или ≥ ' + v[1] + ', S ≥ ' + v[2] + ', V ≥ ' + v[3];
    const tip = `Было: ось ${o.center.map(Math.round).join(', ')}, радиус ${Math.round(o.radius)}; ${rd(o.red_hsv)}; синий ${hs(o.blue_hsv)}.\n` +
      `Стало: ось ${n.center.map(Math.round).join(', ')}, радиус ${Math.round(n.radius)}; ${rd(n.red_hsv)}; синий ${hs(n.blue_hsv)}.\n` +
      `Кадров в записи ${r.frames}, расчёт ${Math.round(r.seconds)} с. На кадрах, не участвовавших в подборе, найдена ${shPct(r.after_val.found)}.` +
      (n.tip_hsv ? `\nОтражатели: ${n.tip_hsv.length} цв., длина кончика ${n.tip_len}, кольцо ${n.tip_r0}–${n.tip_r1} радиуса${n.tip_thin ? ', «тонкое» ' + n.tip_thin : ''}.` : '');
    const tp = r.tips || {};                                          // ось по кончикам светоотражателей: найдена — на сколько сдвинули; не нашли — почему
    const tipNote = tp.applied ? `<span class="net-hint" style="color:${MV_ROD_TIP}" title="Ось найдена по кончикам светоотражателей: ${tp.kept} прямых, разброс ${tp.dist_med} px. Цвета кончика: ${tp.chosen === 'fitted' ? 'подобраны' : 'прежние'}">ось по отражателям: сдвиг ${Math.round(tp.shift_px)} px</span>`
      : (tp.ran ? `<span class="net-hint" title="${escapeHtml(tp.reason || '')}">отражатели: ось не найдена</span>` : '');
    const verdict = (d.applied || []).includes(zid) ? '<b>применено</b>' : (r.improved ? '' : '<span class="net-hint">лучше не стало — не предлагаю</span>');
    return `<div class="md-zone__row sh-acrow" title="${escapeHtml(tip)}"><b>${escapeHtml(r.name)}</b>${tipNote}
      <span>найдена ${lost ? '<span class="net-hint">до: сбивалась</span>' : '<span class="net-hint">' + shPct(b.found) + '</span>'} → <b>${shPct(a.found)}</b></span>
      <span class="sh-strip">${sect}</span>
      <span class="net-hint">${a.revs.toFixed(1).replace('.', ',')} оборота в записи · ${Math.abs(a.rpm).toFixed(2).replace('.', ',')} об/мин</span>${verdict}</div>`;
  }).join('');
  const any = ids.some((k) => d.results[k].improved && !(d.applied || []).includes(k));
  return rows + (any ? `<div class="md-zone__row"><button type="button" class="btn-secondary md-x" data-md="shac" data-cam="${escapeHtml(d.camera)}" data-f="apply" title="Записать найденные настройки в зоны. Прежний конфиг остаётся в резервной копии (data\\backups)">Применить</button></div>` : '');
}

function shAcPaint(cam) {
  const box = document.querySelector(`[data-shacst="${cam}"]`);
  if (!box) return;
  const d = SHAC.data[cam];
  let html = '';
  if (!d || d.state === 'idle') html = '';
  else if (shAcRunning(d)) html = `<div class="sh-bar"><i style="width:${Math.round(100 * (d.progress || 0))}%"></i></div><div class="md-zone__row"><span class="net-hint">${escapeHtml(d.text || '')}</span><span class="md-sp"></span>` +
    `<button type="button" class="btn-secondary md-x" data-md="shac" data-cam="${escapeHtml(cam)}" data-f="cancel">Отмена</button></div>`;
  else if (d.state === 'error') html = `<div class="net-hint" style="color:#f87171">Не вышло: ${escapeHtml(d.error || 'ошибка')}</div>`;
  else if (d.state === 'cancelled') html = '<div class="net-hint">Отменено.</div>';
  else if (d.state === 'done') html = shAcResultHtml(d);
  if (box.dataset.h !== html) { box.dataset.h = html; box.innerHTML = html; }
}

async function shAcRefresh(cam, force) {
  const d = SHAC.data[cam];
  const every = shAcRunning(d) ? 1500 : 30000;
  if (SHAC.busy[cam] || (!force && Date.now() - (SHAC.at[cam] || 0) < every)) return;
  SHAC.busy[cam] = true;
  try {
    const r = await mvApi('/api/motion/autocal?camera=' + encodeURIComponent(cam));
    SHAC.at[cam] = Date.now();
    SHAC.data[cam] = r && r.error ? { state: 'error', error: /HTTP 404|HTTP 405/.test(r.error) ? 'сервис движения старой версии: обновите его (UpdaterMotion.bat)' : r.error } : r;
  } finally { SHAC.busy[cam] = false; }
  shAcPaint(cam);
}

function shAcPaintAll() {
  document.querySelectorAll('[data-shac]').forEach((b) => { shAcPaint(b.dataset.shac); shAcRefresh(b.dataset.shac, false); });
}

async function mdOnShAc(t) {
  const cam = t.dataset.cam, f = t.dataset.f;
  if (f === 'sec') { SHAC.sec = shClamp(parseInt(t.value, 10) || SHAC.sec, SHAC_MIN, 300); t.value = SHAC.sec; return; }
  if (f === 'watch' || f === 'watchpct') {                    // сторож подгонки: настройка камеры (сохраняется вместе с конфигом КЗ)
    const c = mvCam(cam);
    if (!c) return;
    const pct = shClamp(parseFloat(t.value) || 95, 50, 100);
    mdEdit(() => {
      const w = c.autocal_watch = Object.assign({ on: false, min_pct: 95, check_min: 30, cooldown_h: 2 }, c.autocal_watch);
      if (f === 'watch') w.on = !!t.checked; else w.min_pct = pct;
    }, false);
    if (f === 'watchpct') t.value = pct;
    return;
  }
  if (f === 'start') {
    if (SHAC.starting[cam] || shAcRunning(SHAC.data[cam])) return;        // двойной клик: запрос уже ушёл, идёт задание — второе не плодим
    SHAC.starting[cam] = true;
    try {
      if (MV.dirty) { clearTimeout(MD.saveTimer); await mdFlush(); }
      const r = await mvJson('/api/motion/autocal', { camera: cam, zones: [], seconds: SHAC.sec });
      if (r && r.error) {                                                  // «уже идёт» и прочие отказы: не затираем картину ошибкой, а спрашиваем сервис, что идёт на самом деле
        SHAC.data[cam] = { state: 'error', error: r.error };
        shAcPaint(cam);
        if (/уже идёт|HTTP 409/.test(r.error)) {
          await Promise.all([...document.querySelectorAll('[data-shac]')].map((b) => shAcRefresh(b.dataset.shac, true)));
          if (!shAcRunning(SHAC.data[cam])) { SHAC.data[cam] = { state: 'error', error: r.error }; shAcPaint(cam); }      // идёт задание другой камеры: у неё теперь видна «Отмена», а тут причина отказа
        }
      } else { SHAC.data[cam] = r; shAcPaint(cam); }
      SHAC.at[cam] = Date.now();
    } finally { SHAC.starting[cam] = false; }
  } else if (f === 'cancel') {
    await mvJson('/api/motion/autocal/cancel', { camera: cam });
    SHAC.busy[cam] = false;                                                // опрос мог зависнуть на ответе «идёт» — отмена должна сразу показаться
    shAcRefresh(cam, true);
  } else if (f === 'apply') {
    if (!confirm('Записать найденные настройки (ось, радиус, цвета) в зоны камеры? Прежний конфиг останется в резервной копии (data\\backups).')) return;
    if (MV.dirty) { clearTimeout(MD.saveTimer); await mdFlush(); }
    const r = await mvJson('/api/motion/autocal/apply', { camera: cam, zones: [] });
    if (r && r.error) { SHAC.data[cam] = Object.assign({}, SHAC.data[cam], { state: 'error', error: r.error }); shAcPaint(cam); return; }
    MV.dirty = false;
    await mvRefreshConfig();
    await shAcRefresh(cam, true);
    MD.key = '';
    renderMotionDock();
  }
}

// ---- плавающий виджет «разность валов»: четыре вала-круга с углами и разности углов (Верх / Низ / слева / справа), как на SCADA ----
// Включается значком в верхней панели, двигается мышью (за любое место), колесо — размер; место, размер и «открыт» помнит браузер.
// В кружке — угол красного конца вала (°, от вертикали по часовой); снаружи — разность углов пары от эталона (красная — выше допуска).
const SH_WD = { w: 210, h: 280, r: 40 };
const SH_WD_CIRCLE = { vl: [56, 82], vp: [154, 82], nl: [56, 198], np: [154, 198] };        // вал → центр круга
const SH_WD_PAIR = { vlr: [105, 22, 'Верх'], nlr: [105, 258, 'Низ'], lnv: [56, 140, ''], rnv: [154, 140, ''] };   // пара → центр подписи и название
const SHW_KEY = 'mvs_shafts_widget';
const SHW_LIVE_MS = 125;          // живой опрос углов для виджета (~8 Гц); полный снимок КЗ приходит раз в секунду
const SHW = { open: false, x: null, y: null, s: 1.15, el: null, cv: null, drag: null, corr: true, live: null, liveAt: 0, liveT: null };       // corr: разности пар после автокоррекции (около нуля) или сырые
const SH_WD_TOGGLE = [146, 247, 56, 22];                    // переключатель «авто / сырые»: x, y, ширина, высота в координатах SH_WD

// сам рисунок в координатах SH_WD; off — данных нет (КЗ не работает): везде прочерки
function shPaintWidget(ctx, s, off, corr) {
  const { w, h, r } = SH_WD, F = (px, b) => (b ? 'bold ' : '') + px + 'px sans-serif';
  const bad = !off && (SH_PAIRS.some((id) => s.pairs[id] && s.pairs[id].valid && s.pairs[id].alarm_angle)        // красное — только настоящий аларм по углу (допуск угла > 0 на вкладке «Валы»)
    || SH_IDS.some((id) => s.shafts[id] && s.shafts[id].alarm_stop));                                           // или вал стоит дольше «тревога „стоит“» (0 — выключена)
  ctx.save();
  ctx.clearRect(0, 0, w, h);
  ctx.beginPath(); ctx.roundRect(0, 0, w, h, 18); ctx.fillStyle = 'rgba(15,17,22,.92)'; ctx.fill();
  ctx.lineWidth = 2; ctx.strokeStyle = bad ? '#f87171' : 'rgba(148,163,184,.45)'; ctx.stroke();
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  SH_PAIRS.forEach((id) => {
    const p = s.pairs[id], [x, y, name] = SH_WD_PAIR[id], ok = !off && p && p.valid;
    ctx.font = F(22, true); ctx.fillStyle = !ok ? '#9ca3af' : (p.alarm_angle) ? '#f87171' : '#f3f4f6';
    const dv = corr || !Number.isFinite(p && p.angle_diff_raw) ? (p && p.angle_diff) : p.angle_diff_raw;         // «сырые» — до автокоррекции (старый сервис отдаёт только одно значение)
    ctx.globalAlpha = ok && p.stale ? 0.45 : 1;                // кадры одной из камер стоят в очереди: разность — это задержка, а не вал; цифра тусклая, тревога на это время не меняется
    ctx.fillText(ok ? shSgn(dv, 1) + '°' : '—', x, y);
    ctx.globalAlpha = 1;
    if (name) { ctx.textAlign = 'left'; ctx.font = F(13); ctx.fillStyle = '#9ca3af'; ctx.fillText(name, 14, y); ctx.textAlign = 'center'; }
  });
  SH_IDS.forEach((id) => {
    const x = s.shafts[id], [cx, cy] = SH_WD_CIRCLE[id], ok = !off && x && x.valid;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fillStyle = 'rgba(255,255,255,.08)'; ctx.fill();
    const stop = !off && x && x.alarm_stop;                    // вал стоит дольше допуска: красный кружок и подпись (стрелку не прячем — видно, где встал)
    ctx.lineWidth = stop ? 3 : 1.5; ctx.strokeStyle = stop ? '#f87171' : 'rgba(148,163,184,.55)'; ctx.stroke();
    if (ok) {                                  // стрелка вала: красная половина на угле, синяя напротив
      const a = (x.angle * Math.PI) / 180, dx = Math.sin(a) * (r - 4), dy = -Math.cos(a) * (r - 4);
      ctx.globalAlpha = x.coast ? 0.45 : 1; ctx.lineWidth = 4; ctx.lineCap = 'round';
      const sr = x.src, litR = sr === 'red' || sr === 'both', litB = sr === 'blue' || sr === 'both';      // половина видна — яркая, не видна — тёмная и тусклая
      ctx.strokeStyle = litB ? MV_ROD_BLUE : '#1e3a52'; ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx - dx, cy - dy); ctx.stroke();
      ctx.strokeStyle = litR ? MV_ROD_RED : '#5c2323'; ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + dx, cy + dy); ctx.stroke();
      // светоотражатели на концах: виден — жёлтая точка, не виден — тёмная; старый сервис (без tip) — как раньше, только когда держится по ним
      const te = Array.isArray(x.tip) ? [!x.coast && x.tip[0] >= MV_TIP_SEEN, !x.coast && x.tip[1] >= MV_TIP_SEEN] : x.tip === undefined && sr === 'tip' ? [true, true] : null;
      if (te) {
        ctx.globalAlpha = 1;                   // тёмная точка и так тусклая — прозрачность удержания на неё не накладываем
        [[cx + dx, cy + dy, te[0]], [cx - dx, cy - dy, te[1]]].forEach(([px, py, on]) => { ctx.fillStyle = on ? MV_ROD_TIP : MV_ROD_TIP_OFF; ctx.beginPath(); ctx.arc(px, py, 3.5, 0, Math.PI * 2); ctx.fill(); });
      }
      ctx.globalAlpha = 1;
    }
    ctx.beginPath(); ctx.roundRect(cx - 27, cy - 11, 54, 22, 7); ctx.fillStyle = 'rgba(30,41,59,.95)'; ctx.fill();
    ctx.lineWidth = 1; ctx.strokeStyle = 'rgba(148,163,184,.6)'; ctx.stroke();
    ctx.font = F(15, true); ctx.fillStyle = !ok ? '#9ca3af' : x.coast ? '#7b828f' : '#f3f4f6';       // палка не видна (удержание) — угол тусклый, как и стрелка
    ctx.fillText(ok ? (((Math.round(x.angle) % 360) + 360) % 360) + '°' : '—', cx, cy + 1);
    if (stop) { ctx.font = F(11, true); ctx.fillStyle = '#f87171'; ctx.fillText('СТОИТ', cx, cy + 25); }
  });
  const [tx, ty, tw, th] = SH_WD_TOGGLE;                       // переключатель: с автокоррекцией (значки волны → ровная линия) / без
  ctx.beginPath(); ctx.roundRect(tx, ty, tw, th, th / 2);
  ctx.fillStyle = corr ? 'rgba(56,189,248,.22)' : 'rgba(148,163,184,.12)'; ctx.fill();
  ctx.lineWidth = 1; ctx.strokeStyle = corr ? 'rgba(56,189,248,.8)' : 'rgba(148,163,184,.5)'; ctx.stroke();
  ctx.lineWidth = 1.6; ctx.lineCap = 'round'; ctx.strokeStyle = corr ? '#7dd3fc' : '#9ca3af';
  ctx.beginPath();
  if (corr) { ctx.moveTo(tx + 8, ty + th / 2); ctx.lineTo(tx + 20, ty + th / 2); }
  else { ctx.moveTo(tx + 8, ty + th / 2 + 4); ctx.bezierCurveTo(tx + 11, ty + th / 2 - 8, tx + 14, ty + th / 2 + 8, tx + 17, ty + th / 2 - 4); ctx.lineTo(tx + 20, ty + th / 2 + 3); }
  ctx.stroke();
  ctx.textAlign = 'left'; ctx.font = F(11, true); ctx.fillStyle = corr ? '#7dd3fc' : '#9ca3af';
  ctx.fillText(corr ? 'авто' : 'сырые', tx + 25, ty + th / 2 + 0.5);
  ctx.restore();
}

function shwSave() {
  try { localStorage.setItem(SHW_KEY, JSON.stringify({ open: SHW.open, x: SHW.x, y: SHW.y, s: SHW.s, corr: SHW.corr })); } catch (e) { /* не критично */ }
}

// не даём окну уехать за экран (после смены размера окна браузера или масштаба виджета)
function shwClamp() {
  const w = SH_WD.w * SHW.s, h = SH_WD.h * SHW.s;
  SHW.x = Math.max(0, Math.min(window.innerWidth - w, SHW.x));
  SHW.y = Math.max(0, Math.min(window.innerHeight - h, SHW.y));
}

function shwPlace() {
  if (!SHW.el) return;
  shwClamp();
  const dpr = window.devicePixelRatio || 1, w = SH_WD.w * SHW.s, h = SH_WD.h * SHW.s;
  SHW.el.style.left = SHW.x + 'px'; SHW.el.style.top = SHW.y + 'px';
  SHW.el.style.width = w + 'px'; SHW.el.style.height = h + 'px';
  SHW.cv.width = Math.round(w * dpr); SHW.cv.height = Math.round(h * dpr);
  shwPaint();
}

function shwPaint() {
  if (!SHW.open || !SHW.cv) return;
  const s0 = shSnap(), fresh = SHW.live && performance.now() - SHW.liveAt < 2500;       // живой снимок, пока идёт; иначе секундный
  const s = fresh ? SHW.live : s0;
  if (!s || !s.shafts || !s.pairs) return;
  const ctx = SHW.cv.getContext('2d'), k = SHW.cv.width / SH_WD.w;
  ctx.setTransform(k, 0, 0, k, 0, 0);
  shPaintWidget(ctx, s, !MV.online, SHW.corr);
}

function shwBuild() {
  if (SHW.el) return;
  const el = document.createElement('div');
  el.className = 'shw'; el.hidden = true;
  el.title = 'Разность углов валов, °. «авто» — разности пар после автокоррекции, около нуля; «сырые» — без неё. В кружках всегда угол вала. Тусклая разность — кадры одной из камер стоят в очереди (обработка не успевает), цифра недостоверна, тревога на это время не меняется. Переключатель — внизу справа. Перетащи, чтобы подвинуть; колесо мыши — размер.';
  el.innerHTML = '<canvas class="shw__cv"></canvas><button type="button" class="shw__x" title="Закрыть" aria-label="Закрыть">×</button>';
  document.body.appendChild(el);
  SHW.el = el; SHW.cv = el.querySelector('canvas');
  el.querySelector('.shw__x').addEventListener('click', (e) => { e.stopPropagation(); shwSet(false); });
  el.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.shw__x')) return;
    SHW.drag = { dx: e.clientX - SHW.x, dy: e.clientY - SHW.y, x0: e.clientX, y0: e.clientY };
    el.setPointerCapture(e.pointerId); el.classList.add('is-drag');
  });
  el.addEventListener('pointermove', (e) => {
    if (!SHW.drag) return;
    SHW.x = e.clientX - SHW.drag.dx; SHW.y = e.clientY - SHW.drag.dy;
    shwClamp(); el.style.left = SHW.x + 'px'; el.style.top = SHW.y + 'px';
  });
  const end = (e) => {
    if (!SHW.drag) return;
    const d = SHW.drag; SHW.drag = null; el.classList.remove('is-drag');
    if (e.type === 'pointerup' && Math.hypot(e.clientX - d.x0, e.clientY - d.y0) < 4) {             // клик без перетаскивания по переключателю
      const [tx, ty, tw, th] = SH_WD_TOGGLE, px = (e.clientX - SHW.x) / SHW.s, py = (e.clientY - SHW.y) / SHW.s;
      if (px >= tx - 4 && px <= tx + tw + 4 && py >= ty - 4 && py <= ty + th + 4) { SHW.corr = !SHW.corr; shwPaint(); }
    }
    shwSave();
  };
  el.addEventListener('pointerup', end); el.addEventListener('pointercancel', end);
  el.addEventListener('wheel', (e) => {
    e.preventDefault();
    SHW.s = Math.max(0.7, Math.min(2.2, SHW.s * (e.deltaY < 0 ? 1.08 : 1 / 1.08)));
    shwPlace(); shwSave();
  }, { passive: false });
  window.addEventListener('resize', () => { if (SHW.open) shwPlace(); });
}

// живые значения (углы, разности пар, аварии) поверх секундного снимка MV.shafts — для подписей на плитках; остальное (скорости, ссылки на камеры) остаётся от секундного
function shLiveMerge(r) {
  const s = MV.shafts;
  if (!s || !s.shafts || !s.pairs || !r || !r.shafts || !r.pairs) return;
  Object.keys(r.shafts).forEach((id) => { if (s.shafts[id]) Object.assign(s.shafts[id], { valid: r.shafts[id].valid, angle: r.shafts[id].angle, coast: r.shafts[id].coast, src: r.shafts[id].src, alarm_stop: r.shafts[id].alarm_stop }); });
  Object.keys(r.pairs).forEach((id) => {
    const p = r.pairs[id];
    if (s.pairs[id]) Object.assign(s.pairs[id], { valid: p.valid, angle_diff: p.angle_diff, angle_diff_raw: p.angle_diff_raw, alarm_angle: p.alarm_angle, alarm_rpm: p.alarm_rpm, stale: p.stale });
  });
}

// один запрос лёгкого снимка; если виджет открыт и сам только что получил свежий — второй раз не ходим
async function shLiveFetch() {
  if (SHW.live && performance.now() - SHW.liveAt < SHW_LIVE_MS) return;
  const r = await mvApi('/api/motion/shafts_live');
  if (r && r.shafts && r.pairs && !r.error) { SHW.live = r; SHW.liveAt = performance.now(); shLiveMerge(r); }
}

// быстрый опрос лёгкого снимка валов: только пока виджет открыт, запросы идут строго по очереди (не копятся)
async function shwLiveLoop() {
  clearTimeout(SHW.liveT);
  if (!SHW.open) return;
  const t0 = performance.now();
  try {
    if (MV.online && !document.hidden) {
      await shLiveFetch();
      shwPaint();
    }
  } catch (e) { /* следующий шаг попробует снова */ }
  if (SHW.open) SHW.liveT = setTimeout(shwLiveLoop, Math.max(0, SHW_LIVE_MS - (performance.now() - t0)));
}

function shwSet(on) {
  SHW.open = !!on;
  shwBuild();
  SHW.el.hidden = !SHW.open;
  document.getElementById('multiShaftsBtn')?.classList.toggle('is-on', SHW.open);
  if (SHW.open) {
    if (SHW.x === null) { SHW.x = window.innerWidth - SH_WD.w * SHW.s - 24; SHW.y = 110; }
    shwPlace();
    shwLiveLoop();
  } else { clearTimeout(SHW.liveT); }
  shwSave();
}

// значок виден, когда у камер назначены валы (иначе показывать нечего); вызывается раз в секунду из опроса КЗ
function shwUpdate() {
  const s = shSnap(), btn = document.getElementById('multiShaftsBtn');
  const has = !!(s && s.shafts && SH_IDS.some((id) => s.shafts[id] && s.shafts[id].assigned));
  if (btn) btn.hidden = !has;
  if (SHW.open) shwPaint();
}

function shwInit() {
  try {
    const v = JSON.parse(localStorage.getItem(SHW_KEY) || 'null');
    if (v) { SHW.x = Number.isFinite(v.x) ? v.x : null; SHW.y = Number.isFinite(v.y) ? v.y : null; SHW.s = Number.isFinite(v.s) ? Math.max(0.7, Math.min(2.2, v.s)) : SHW.s; SHW.open = !!v.open; if (typeof v.corr === 'boolean') SHW.corr = v.corr; }
  } catch (e) { /* не критично */ }
  document.getElementById('multiShaftsBtn')?.addEventListener('click', (e) => { e.stopPropagation(); shwSet(!SHW.open); });
  if (SHW.open) shwSet(true);
}
