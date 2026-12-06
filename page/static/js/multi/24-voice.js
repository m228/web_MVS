// ---------- КЗ: Voice_Service — PT-модель называет звуки камеры. Блок «Распознавание» в колонке «Звук» ----------
// Модель загружается отсюда; камеры сервис берёт сам — те, где стоит галочка «Звук». Распознанное лежит в voice_service\data\voice.db.
const VOICE = { at: 0, busy: false, state: null, events: {}, msg: '' };
const VOICE_HELP = 'Отдельный Voice_Service: на каждый звук громче порога PT-модель называет класс. Записываются время, класс и уверенность; сам звук не хранится, фон не записывается.\n' +
  '«Модель…» — залить .pt (YOLO-cls) с этого компьютера. «CSV» — всё распознанное таблицей.';
const PACK = { at: 0, busy: false, s: null, days: 3, video: false, model: false, msg: '' };       // «Сбор данных» (data_pack.py)
const PACK_HELP = 'Всё для разбора звуков одним ZIP: распознанные звуки, звук камер с галочкой «Звук», уровень по секундам, настройки без паролей и журналы.\n' +
  'Звук занимает около 0,5 ГБ в сутки; с видеоклипами архив намного больше. Хранятся два последних архива в папке export.';
const voiceTime = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU');

// что за звук — по-русски и цветом; порядок — как строки на тренде. own — своя печь (подписывается именем камеры), n — соседняя
// цвета сброса и засыпки у обеих печей те же, что на графике уровня звука (MD_SND_COLOR)
const VOICE_KINDS = {
  drop: ['сброс', '#f59e0b', 'own'], load: ['засыпка', '#4ade80', 'own'],
  n_drop: ['сброс', '#f59e0b', 'n'], n_load: ['засыпка', '#4ade80', 'n'], n_one: ['один звук', '#64748b', 'n'],
  noise: ['шум', '#94a3b8', ''],
};
// короткие звуки рядом с основными (после сброса и перед засыпкой) модель называет, в базу и CSV они идут, но на экране не нужны
const VOICE_HIDDEN = ['5_pervyj_dovesok', '6_vtoroj_dovesok'];
const VOICE_BY_CLASS = { '1_pervyj': 'drop', '2_vtoroj': 'load', '4_shum': 'noise', '5_pervyj_dovesok': '', '6_vtoroj_dovesok': '' };   // '' — не показываем
const VOICE_NEIGHBOR = '3_sosed';
// у соседней печи модель знает один класс; её сброс и засыпку различаем по паузе между двумя звуками (по разметке — 17–18 с, у своей около 34)
const VOICE_PAIR_S = [12, 25];

// items — [{ts, cls}] по возрастанию времени → вид каждого (ключ VOICE_KINDS; незнакомый класс — как есть)
function voiceKinds(items) {
  const kinds = items.map((e) => (e.cls in VOICE_BY_CLASS ? VOICE_BY_CLASS[e.cls] : e.cls));
  let open = -1;                                             // звук соседа, которому ещё нет пары
  items.forEach((e, i) => {
    if (e.cls !== VOICE_NEIGHBOR) return;
    const gap = open < 0 ? -1 : e.ts - items[open].ts;
    if (gap >= VOICE_PAIR_S[0] && gap <= VOICE_PAIR_S[1]) { kinds[open] = 'n_drop'; kinds[i] = 'n_load'; open = -1; return; }
    kinds[i] = 'n_one';
    open = i;
  });
  return kinds;
}

// как подписать печь: own — имя камеры; n — имя камеры соседней печи: единственной, чьё имя отличается только номером («ИОП» и «ИОП 2»),
// такой нет или их несколько — «сосед»
function voiceFurnace(who, cid) {
  const own = (mvCam(cid) || {}).name || 'своя печь';
  if (who === 'own') return own;
  const stem = (name) => String(name || '').replace(/[\s№#-]*\d+$/, '').trim().toLowerCase();
  const twins = ((MV.cfg && MV.cfg.cameras) || []).filter((c) => c.id !== cid && c.name !== own && stem(c.name) === stem(own));
  return twins.length === 1 ? twins[0].name : 'сосед';
}

function voiceName(kind, cid) {
  const k = VOICE_KINDS[kind];
  if (!k) return kind;
  return k[2] ? voiceFurnace(k[2], cid) + ' · ' + k[0] : k[0];
}

// строки тренда: заголовок печи, под ним её звуки; потом шум и незнакомые классы
function voiceLines(kinds, cid) {
  const lines = [];
  ['own', 'n'].forEach((who) => {
    lines.push({ head: voiceFurnace(who, cid), who });
    Object.keys(VOICE_KINDS).filter((k) => VOICE_KINDS[k][2] === who && (k !== 'n_one' || kinds.includes(k))).forEach((kind) => lines.push({ kind }));
  });
  Array.from(new Set(kinds)).filter((k) => k && (!VOICE_KINDS[k] || !VOICE_KINDS[k][2])).forEach((kind) => lines.push({ kind, alone: true }));
  return lines;
}

// сбросы и засыпки обеих печей для графика уровня звука: [{ts, dur, kind, furnace, name, color}]; нет истории — пусто
const VOICE_DUR_S = { drop: 3, n_drop: 3, load: 9, n_load: 5 };         // длина полосы, если сервис её не прислал
function voiceSoundMarks(cid) {
  const h = typeof voiceHist !== 'undefined' && voiceHist[cid], events = (h && h.data && h.data.events) || [];
  const kinds = voiceKinds(events.map((e) => ({ ts: e[0], cls: e[1] })));
  return events.map((e, i) => ({ ts: e[0], dur: e[4] || VOICE_DUR_S[kinds[i]], kind: kinds[i] }))
    .filter((m) => m.kind in VOICE_DUR_S)
    .map((m) => ({ ...m, furnace: voiceFurnace(VOICE_KINDS[m.kind][2], cid), name: voiceName(m.kind, cid), color: VOICE_KINDS[m.kind][1] }));
}

// ---------- тренд распознанных звуков ----------
const VOICE_WINS = [[3600, '1 час'], [28800, '8 часов'], [86400, 'сутки'], [604800, '7 дней']];
const VOICE_WIN_KEY = 'mvVoiceWin';
const VOICE_ROW = 16, VOICE_LEFT = 130, VOICE_EVERY_MS = 10000;
const voiceHist = {};                                      // камера → { at, win, data }
let voiceWin = (() => {
  let v = 0;
  try { v = Number(localStorage.getItem(VOICE_WIN_KEY)); } catch (err) { /* не критично */ }
  return VOICE_WINS.some((w) => w[0] === v) ? v : 3600;
})();

function mdVoiceTrendHtml(cam) {
  const c = escapeHtml(cam.id);
  const opts = VOICE_WINS.map(([v, t]) => `<option value="${v}"${v === voiceWin ? ' selected' : ''}>${t}</option>`).join('');
  return `<div class="md-zc md-vtr"><div class="md-zr__t">распознанные звуки <select data-md="snd" data-cam="${c}" data-f="voice_win" title="За какое время показывать">${opts}</select></div>
    <canvas class="md-vtr__cv" data-voicechart="${c}" height="${VOICE_ROW * 6 + 18}"></canvas></div>`;
}

function voiceDraw(cv) {
  const w = cv.clientWidth;
  if (!w) return;
  const h = voiceHist[cv.dataset.voicechart], data = h && h.data;
  const since = ((data && data.now) || 0) - voiceWin;
  const events = ((data && data.events) || []).filter((e) => e[0] >= since);
  const cid = cv.dataset.voicechart, kinds = voiceKinds(events.map((e) => ({ ts: e[0], cls: e[1] })));
  const lines = voiceLines(kinds, cid);
  const hh = VOICE_ROW * lines.length + 18;
  if (cv.width !== w) cv.width = w;
  if (cv.height !== hh) cv.height = hh;
  const g = cv.getContext('2d');
  g.clearRect(0, 0, w, hh);
  const win = voiceWin, end = (data && data.now) || Date.now() / 1000;
  const plotW = Math.max(10, w - VOICE_LEFT - 6);
  const X = (ts) => VOICE_LEFT + (1 - (end - ts) / win) * plotW;
  lines.forEach((l, i) => {
    const y = i * VOICE_ROW, base = y + VOICE_ROW - 4;
    if (l.head) {                                            // название печи крупнее, над ним черта
      g.fillStyle = 'rgba(148,163,184,.30)';
      if (i) g.fillRect(6, y, w - 12, 1);
      g.font = 'bold 12px sans-serif'; g.fillStyle = '#94a3b8';
      g.fillText(l.head, 8, base, VOICE_LEFT - 12);
      return;
    }
    const color = (VOICE_KINDS[l.kind] || [l.kind, '#38bdf8'])[1], n = kinds.filter((q) => q === l.kind).length;
    g.fillStyle = 'rgba(148,163,184,.10)';
    g.fillRect(VOICE_LEFT, y + 2, plotW, VOICE_ROW - 4);
    g.fillStyle = color;
    g.fillRect(l.alone ? 8 : 16, y + 5, 7, 7);
    g.font = '11px sans-serif'; g.fillStyle = '#94a3b8';
    g.fillText((VOICE_KINDS[l.kind] || [l.kind])[0] + (data ? ' — ' + n : ''), l.alone ? 20 : 28, base, VOICE_LEFT - 34);
  });
  const marks = [];
  const mark = (row, x, color, e, name) => {
    g.fillStyle = color;
    g.fillRect(x - 1.5, row * VOICE_ROW + 2, 3, VOICE_ROW - 4);
    marks.push({ x, row, e, name });
  };
  events.forEach((e, i) => {
    const row = lines.findIndex((l) => l.kind === kinds[i]), x = X(e[0]);
    if (row < 0 || x < VOICE_LEFT) return;
    mark(row, x, (VOICE_KINDS[kinds[i]] || [kinds[i], '#38bdf8'])[1], e, voiceName(kinds[i], cid));
  });
  // «ожидаемые» звуки своей печи, закрытые звуком соседа: догадка по ритму (voice_service/rhythm.py), метка пустая
  ((data && data.guessed) || []).forEach(([ts, k]) => {
    const row = lines.findIndex((l) => l.kind === k), x = X(ts);
    if (row < 0 || x < VOICE_LEFT) return;
    g.strokeStyle = VOICE_KINDS[k][1]; g.lineWidth = 1.5;
    g.strokeRect(x - 1.5, row * VOICE_ROW + 2.5, 3, VOICE_ROW - 5);
    marks.push({ x, row, e: [ts], name: voiceName(k, cid) + ' · ожидаемый (закрыт звуком соседа, по ритму)', guess: true });
  });
  // в строке с названием печи — её циклы: полоса от сброса до засыпки
  ['own', 'n'].forEach((who) => {
    const row = lines.findIndex((l) => l.who === who);
    let from = null;
    events.forEach((e, i) => {
      const k = VOICE_KINDS[kinds[i]];
      if (!k || k[2] !== who) return;
      if (kinds[i] === 'drop' || kinds[i] === 'n_drop') { from = e[0]; return; }
      if ((kinds[i] === 'load' || kinds[i] === 'n_load') && from !== null && e[0] - from < 60 && X(from) >= VOICE_LEFT) {
        g.fillStyle = 'rgba(148,163,184,.65)';
        g.fillRect(X(from), row * VOICE_ROW + 5, Math.max(3, X(e[0]) - X(from)), VOICE_ROW - 9);
        from = null;
      }
    });
  });
  cv._marks = marks;
  const stamp = (ts) => {
    const d = new Date(ts * 1000), t = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    return win > 43200 ? d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' }) + ' ' + t : t;
  };
  g.font = '11px sans-serif'; g.fillStyle = '#94a3b8';
  [0, 0.5, 1].forEach((f) => {
    g.textAlign = f === 0 ? 'left' : f === 1 ? 'right' : 'center';
    g.fillText(stamp(end - win * (1 - f)), VOICE_LEFT + plotW * f, hh - 3);
  });
  g.textAlign = 'center';
  const note = !h ? 'загружаю…' : !data ? h.error : events.length ? '' : 'за это время звуков нет';
  if (note) g.fillText(note, VOICE_LEFT + plotW / 2, (VOICE_ROW * lines.length) / 2 + 4);
  g.textAlign = 'left';
}

// подсказка: ближайшая метка в строке под мышью
document.addEventListener('mousemove', (ev) => {
  const cv = ev.target;
  if (!cv || !cv.dataset || !cv.dataset.voicechart) return;
  const r = cv.getBoundingClientRect(), x = (ev.clientX - r.left) * (cv.width / r.width);
  const row = Math.floor(((ev.clientY - r.top) * (cv.height / r.height)) / VOICE_ROW);
  let best = null;
  (cv._marks || []).forEach((m) => { if (m.row === row && Math.abs(m.x - x) <= 5 && (!best || Math.abs(m.x - x) < Math.abs(best.x - x))) best = m; });
  cv.title = !best ? '' : new Date(best.e[0] * 1000).toLocaleString('ru-RU') + ' · ' + best.name +
    (best.guess ? '' : ' · ' + Math.round(best.e[2] * 100) + ' % · ' + Math.round(best.e[3]) + ' дБ');
});

// история для всех трендов на экране: не чаще раза в 10 с на камеру
async function voiceTrendRefresh(force) {
  const cams = new Set(Array.from(document.querySelectorAll('#mdBody canvas[data-voicechart]'), (c) => c.dataset.voicechart));
  for (const cid of cams) {
    const h = voiceHist[cid], win = Math.max(voiceWin, Math.round((typeof MD !== 'undefined' && MD.win) || 0));
    if (!force && h && h.win === win && Date.now() - h.at < VOICE_EVERY_MS) continue;
    voiceHist[cid] = { ...(h && h.win === win ? h : {}), at: Date.now(), win };      // метка до запроса: второй такой же не уйдёт
    const r = await mvApi('/api/voice/history?camera=' + encodeURIComponent(cid) + '&window=' + win);
    const ok = r && r.events;
    voiceHist[cid] = { at: Date.now(), win, data: ok ? r : null, error: ok ? '' : r && r.error === 'HTTP 404' ? 'обновите Voice_Service' : 'Voice_Service не запущен' };
  }
  document.querySelectorAll('#mdBody canvas[data-voicechart]').forEach(voiceDraw);
}

// какая печь слышна этой камере: «своя» — для печи микрофон главный; «слышит» — печь соседа, которую он слышит громко (подтверждает и отсеивает её звуки)
function voiceKilnHtml(cid, a) {
  const cam = ((VOICE.state && VOICE.state.cameras) || []).find((c) => c.id === cid) || {};
  const opts = (v) => ['', '1', '2'].map((k) => `<option value="${k}"${String(v || '') === k ? ' selected' : ''}>${k ? 'печь ' + k : '—'}</option>`).join('');
  return `<span class="md-lbl">печь</span><select ${a} data-f="kiln_own" title="Печь, для которой этот микрофон главный. «—» — камера работает сама по себе, как раньше">${opts(cam.kiln)}</select>
    <span class="md-lbl">слышит</span><select ${a} data-f="kiln_hears" title="Печь соседа, которую этот микрофон слышит громко (по ней подтверждает и отсеивает чужие звуки). «—» — не слышит">${opts(cam.hears)}</select>`;
}

async function voiceKilnSave(cid, field, value) {
  const cams = {};
  for (const c of (VOICE.state && VOICE.state.cameras) || []) if (c.kiln || c.hears) cams[c.id] = { kiln: c.kiln || null, hears: c.hears || null };
  cams[cid] = { ...(cams[cid] || { kiln: null, hears: null }), [field]: value ? Number(value) : null };
  VOICE.msg = 'печи: сохраняю…';
  voicePaint();
  const r = await mvApi('/api/voice/kilns', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cameras: cams }) });
  VOICE.msg = r && r.status === 'ok' ? '✓ печи сохранены' : 'Печи не сохранились: ' + ((r && (r.error || r.detail)) || 'нет ответа');
  voiceRefresh(true);
}

function mdVoiceHtml(cam) {
  const c = escapeHtml(cam.id), a = `data-md="snd" data-cam="${c}"`;
  return `<div class="md-voice" data-voice="${c}">
        <div class="md-zone__row"><span class="md-lbl">распознавание</span>${mdHelp(VOICE_HELP)}</div>
        <div class="md-zone__row"><button type="button" class="btn-secondary md-x" ${a} data-f="voice_pick">Модель…</button><button type="button" class="btn-secondary md-x" ${a} data-f="voice_csv">CSV</button>
          <input type="file" accept=".pt" hidden ${a} data-f="voice_file" /></div>
        <div class="md-zone__row">${voiceKilnHtml(cam.id, a)}</div>
        <div class="md-voice__body">${voiceBody(cam.id)}</div>
        <div class="md-shift" data-shift="${c}">${voiceReportHtml(cam.id)}</div>
        <div class="md-pack" data-pack="${c}">${packHtml(cam.id)}</div>
      </div>`;
}

function voiceBody(cid) {
  const s = VOICE.state;
  const line = (text, cls) => `<div class="${cls}">${escapeHtml(text)}</div>`;
  let out = VOICE.msg ? line(VOICE.msg, 'md-snd-cnt') : '';
  if (!s) return out + line('проверяю сервис…', 'md-snd-cnt');
  if (!s.online) return out + line('Voice_Service не запущен', 'md-snd-err');
  out += s.model ? line('модель ' + s.model.name + ' · классов ' + s.model.classes.length, 'md-snd-cnt') : line(s.load_error || 'модель не загружена', 'md-snd-err');
  const cam = (s.cameras || []).find((c) => c.id === cid);
  if (s.error) out += line(s.error, 'md-snd-err');
  else if (cam && !cam.ok) out += line(cam.error || cam.state, 'md-snd-err');
  else if (cam && cam.state !== 'слушаю') out += line(cam.state, 'md-snd-cnt');
  if (cam && cam.kiln) out += line('микрофон печи ' + cam.kiln + (cam.hears ? ' · слышит и печь ' + cam.hears : ''), 'md-snd-cnt');       // привязка камера → печь (data\kilns.json)
  if (cam && cam.mic_fail) out += line('микрофон не слышит: ' + cam.mic_fail, 'md-snd-err');       // два микрофона печей (voice_service/kilns.py)
  const old = (VOICE.events[cid] || []).filter((e) => !VOICE_HIDDEN.includes(e.cls)).reverse(), kinds = voiceKinds(old);   // пары соседа — от старых к новым
  const list = old.map((e, i) => voiceTime(e.ts) + ' · ' + voiceName(kinds[i], cid) + ' · ' + Math.round(e.conf * 100) + ' %').reverse().slice(0, 5);
  return out + list.map((text, i) => line(text, i ? 'md-snd-cnt' : 'md-voice__last')).join('');
}

function voicePaint() {
  document.querySelectorAll('#mdBody [data-voice]').forEach((el) => {
    const html = voiceBody(el.dataset.voice), body = el.querySelector('.md-voice__body');
    if (body && body.innerHTML !== html) body.innerHTML = html;
  });
}

// ---------- отчёт за смену: загрузки, в среднем за час, простои (voice_service/shift.py) ----------
const SHIFT = { back: 0, data: {}, at: {}, busy: false };
const SHIFT_BACK = ['идущая смена', 'прошлая', 'позапрошлая', '3 смены назад', '4 смены назад', '5 смен назад'];
const SHIFT_EVERY_MS = 30000;
const shiftClock = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
const shiftNum = (v) => (v == null ? '–' : String(v).replace('.', ','));

function voiceReportStall(cid) { return mdSndStallMin(mdSndGroup(mvCam(cid))); }

function voiceReportHtml(cid) {
  const a = `data-md="snd" data-cam="${escapeHtml(cid)}"`, r = SHIFT.data[cid];
  const line = (text, cls) => `<div class="${cls || 'md-snd-cnt'}">${escapeHtml(text)}</div>`;
  const opts = SHIFT_BACK.map((t, i) => `<option value="${i}"${i === SHIFT.back ? ' selected' : ''}>${t}</option>`).join('');
  let out = `<div class="md-zone__row"><span class="md-lbl">отчёт за смену</span>${mdHelp('Смены 08–20 и 20–08. Загрузка — «засыпка», названная моделью. Простой — без засыпки дольше, чем задано выше. Пока звук не принимался — «нет данных», а не простой. Двойной сброс — колокол не закрылся, вероятно, печь полная.')}</div>
    <div class="md-zone__row"><select ${a} data-f="shift_back" title="Какая смена">${opts}</select><button type="button" class="btn-secondary md-x" ${a} data-f="shift_csv">CSV</button></div>`;
  if (!r) return out + line('считаю…');
  if (r.error) return out + line(r.error, 'md-snd-err');
  out += line(r.title) + line('загрузок ' + r.loads + ' · в час ' + shiftNum(r.per_hour) + ' · цикл ' + (r.cycle_s ? r.cycle_s + ' с' : '–'), 'md-voice__last') +
    line('простоев ' + r.stall_count + ' · всего ' + r.stall_minutes + ' мин');
  const full = r.full || [];
  if (full.length) out += line('вероятно, печь полная: ' + full.length + ' раз (' + full.slice(-6).map(shiftClock).join(', ') + (full.length > 6 ? ' — последние 6' : '') + ')', 'md-snd-err');
  out += r.stalls.slice(-5).reverse().map((s) => line(shiftClock(s.from) + '–' + (s.open ? 'идёт' : shiftClock(s.to)) + ' · ' + shiftNum(s.minutes) + ' мин' + (s.kind === 'простой' ? '' : ' · ' + s.kind))).join('');
  if (r.no_data_minutes) out += line('звук не принимался ' + r.no_data_minutes + ' мин', 'md-snd-err');
  if (r.unknown_minutes) out += line('за ' + r.unknown_minutes + ' мин смены приём не отмечался (записи до обновления)');
  return out;
}

function voiceReportPaint(force) {
  document.querySelectorAll('#mdBody [data-shift]').forEach((el) => {
    if (!force && el.contains(document.activeElement) && document.activeElement.tagName === 'SELECT') return;     // открытый список не перерисовываем
    const html = voiceReportHtml(el.dataset.shift);
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
  });
}

async function voiceReportRefresh(force) {
  const cams = new Set(Array.from(document.querySelectorAll('#mdBody [data-shift]'), (c) => c.dataset.shift));
  if (!cams.size || SHIFT.busy) return;
  SHIFT.busy = true;
  try {
    for (const cid of cams) {
      if (!force && Date.now() - (SHIFT.at[cid] || 0) < SHIFT_EVERY_MS) continue;
      SHIFT.at[cid] = Date.now();
      const back = SHIFT.back;
      const r = await mvApi('/api/voice/report?camera=' + encodeURIComponent(cid) + '&back=' + back + '&stall_min=' + voiceReportStall(cid));
      if (back !== SHIFT.back) { SHIFT.at[cid] = 0; continue; }       // пока шёл ответ, выбрали другую смену
      SHIFT.data[cid] = r && r.stalls ? r : { error: r && r.error === 'HTTP 404' ? 'обновите Voice_Service' : 'Voice_Service не запущен' };
    }
  } finally { SHIFT.busy = false; }
  voiceReportPaint(force);
}

function shiftOn(t) {
  const f = t.dataset.f, cid = t.dataset.cam;
  if (f === 'shift_back') {
    SHIFT.back = Number(t.value) || 0;
    SHIFT.data = {}; SHIFT.at = {};
    voiceReportPaint(true);
    voiceReportRefresh(true);
    return true;
  }
  if (f === 'shift_csv') {
    window.location.href = '/api/voice/report.csv?camera=' + encodeURIComponent(cid) + '&back=' + SHIFT.back + '&stall_min=' + voiceReportStall(cid) +
      '&name=' + encodeURIComponent((mvCam(cid) || {}).name || cid);
    return true;
  }
  return false;
}

// ---------- «Сбор данных»: ZIP для разбора ----------
const packSize = (b) => (b >= 1073741824 ? (b / 1073741824).toFixed(1).replace('.', ',') + ' ГБ' : Math.max(1, Math.round(b / 1048576)) + ' МБ');

function packHtml(cid) {
  const s = PACK.s || {}, run = s.state === 'running', a = `data-md="snd" data-cam="${escapeHtml(cid)}"`;
  const line = (text, cls) => `<div class="${cls || 'md-snd-cnt'}">${escapeHtml(text)}</div>`;
  const opts = [[3, '3 суток'], [1, 'сутки'], [0, 'всё']].map(([v, t]) => `<option value="${v}"${v === PACK.days ? ' selected' : ''}>${t}</option>`).join('');
  const box = (f, on, text) => `<label class="md-lbl md-pack__chk"><input type="checkbox" ${a} data-f="${f}"${on ? ' checked' : ''}${run ? ' disabled' : ''} /> ${text}</label>`;
  let out = `<div class="md-zone__row"><span class="md-lbl">сбор данных</span>${mdHelp(PACK_HELP)}</div>
    <div class="md-zone__row"><select ${a} data-f="pack_days" title="За какое время брать звук"${run ? ' disabled' : ''}>${opts}</select>
      <button type="button" class="btn-secondary md-x" ${a} data-f="${run ? 'pack_cancel' : 'pack_start'}">${run ? 'Отмена' : 'Сбор данных'}</button></div>
    <div class="md-zone__row">${box('pack_video', PACK.video, 'видеоклипы')}${box('pack_model', PACK.model, 'модель')}</div>`;
  if (run) {
    out += `<div class="md-pack__bar" role="progressbar" aria-valuenow="${s.percent}" aria-valuemin="0" aria-valuemax="100"><i style="width:${s.percent}%"></i></div>` +
      line(s.percent + ' % · ' + s.step + (s.total_bytes ? ' · ' + packSize(s.done_bytes) + ' из ' + packSize(s.total_bytes) : ''));
  } else if (s.state === 'done' && s.file) {
    out += `<div class="md-zone__row"><button type="button" class="btn-primary md-x" ${a} data-f="pack_get">Скачать ZIP</button><span class="md-lbl">${packSize(s.size)}</span></div>` +
      line(s.folder + '\\' + s.file);
  } else if (s.state === 'cancelled') out += line(s.step);
  if (PACK.msg) out += line(PACK.msg, 'md-snd-err');
  if (s.state === 'error') out += line(s.error, 'md-snd-err');
  if (!run) out += (s.warnings || []).slice(0, 6).map((w) => line('не взято: ' + w, 'md-snd-err')).join('');
  return out;
}

function packPaint(force) {
  document.querySelectorAll('#mdBody [data-pack]').forEach((el) => {
    // открытый список периода не перерисовываем под рукой
    if (!force && el.contains(document.activeElement) && document.activeElement.tagName === 'SELECT') return;
    const html = packHtml(el.dataset.pack);
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
  });
}

// пока идёт сбор — раз в секунду, иначе раз в 10 с (зовёт voiceRefresh, пока блок на экране)
async function packRefresh(force) {
  if (!document.querySelector('#mdBody [data-pack]') || PACK.busy) return;
  const every = PACK.s && PACK.s.state === 'running' ? 900 : 10000;
  if (!force && Date.now() - PACK.at < every) return;
  PACK.busy = true;
  try {
    const r = await mvApi('/api/datapack');
    if (r && r.state) PACK.s = r;
    PACK.at = Date.now();
  } finally { PACK.busy = false; }
  packPaint();
}

async function packSend(path, body) {
  PACK.msg = '';
  const r = await mvApi(path, { method: 'POST', body: JSON.stringify(body || {}), headers: { 'Content-Type': 'application/json' } });
  if (r && r.state) PACK.s = r;
  else PACK.msg = (r && (r.error || r.detail)) || 'нет ответа';
  PACK.at = 0;
  packPaint(true);
  packWatch();
}

// свой таймер на время сбора: полоса должна двигаться, даже если звуку камеры нечего обновлять
function packWatch() {
  clearTimeout(PACK.timer);
  if (!PACK.s || PACK.s.state !== 'running') return;
  PACK.timer = setTimeout(async () => { await packRefresh(true); packWatch(); }, 1000);
}

function packOn(t) {
  const f = t.dataset.f;
  if (f === 'pack_days') { PACK.days = Number(t.value); return true; }
  if (f === 'pack_video') { PACK.video = t.checked; return true; }
  if (f === 'pack_model') { PACK.model = t.checked; return true; }
  if (f === 'pack_start') { packSend('/api/datapack', { days: PACK.days, video: PACK.video, model: PACK.model }); return true; }
  if (f === 'pack_cancel') { packSend('/api/datapack/cancel'); return true; }
  if (f === 'pack_get') { if (PACK.s && PACK.s.file) window.location.href = '/api/datapack/file?name=' + encodeURIComponent(PACK.s.file); return true; }
  return false;
}

// не чаще раза в 3 с и только пока блок на экране (зовёт mdSndPaint)
async function voiceRefresh(force) {
  voiceTrendRefresh(force);
  packRefresh();
  voiceReportRefresh();
  const boxes = Array.from(document.querySelectorAll('#mdBody [data-voice]'));
  if (!boxes.length || VOICE.busy || (!force && Date.now() - VOICE.at < 3000)) return;
  VOICE.busy = true;
  try {
    const s = await mvApi('/api/voice/state');
    VOICE.state = s && s.online ? s : { online: false };
    if (VOICE.state.online) {
      for (const cid of new Set(boxes.map((b) => b.dataset.voice))) {
        const r = await mvApi('/api/voice/events?limit=40&camera=' + encodeURIComponent(cid));
        if (r && r.events) VOICE.events[cid] = r.events;
      }
    }
    VOICE.at = Date.now();
  } finally { VOICE.busy = false; }
  voicePaint();
}

async function voiceUpload(file) {
  if (!file) return;
  VOICE.msg = 'загружаю ' + file.name + '…';
  voicePaint();
  const r = await mvApi('/api/voice/model/upload?name=' + encodeURIComponent(file.name), { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } });
  VOICE.msg = r && r.model ? '✓ модель загружена' : 'Модель не загрузилась: ' + ((r && (r.error || r.detail)) || 'нет ответа');
  if (r && r.model) log.success('КЗ: модель звука загружена', { name: r.model.name });
  voicePaint();
  voiceRefresh(true);
}

// кнопки блока; true — событие наше
function mdOnVoice(t) {
  const f = t.dataset.f;
  if (f && f.startsWith('pack_')) return packOn(t);
  if (f && f.startsWith('shift_')) return shiftOn(t);
  if (f === 'voice_win') {
    voiceWin = Number(t.value) || voiceWin;
    try { localStorage.setItem(VOICE_WIN_KEY, String(voiceWin)); } catch (err) { /* не критично */ }
    document.querySelectorAll('#mdBody select[data-f="voice_win"]').forEach((s) => { s.value = String(voiceWin); });
    voiceTrendRefresh(true);
    return true;
  }
  if (f === 'kiln_own' || f === 'kiln_hears') { voiceKilnSave(t.dataset.cam, f === 'kiln_own' ? 'kiln' : 'hears', t.value); return true; }
  if (f === 'voice_pick') { t.parentElement.querySelector('input[type="file"]')?.click(); return true; }
  if (f === 'voice_file') { const file = t.files && t.files[0]; t.value = ''; voiceUpload(file); return true; }
  if (f === 'voice_csv') { window.location.href = '/api/voice/events.csv'; return true; }
  return false;
}
