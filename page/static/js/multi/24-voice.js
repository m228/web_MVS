// ---------- КЗ: Voice_Service — PT-модель называет звуки камеры. Блок «Распознавание» в колонке «Звук» ----------
// Модель загружается отсюда; камеры сервис берёт сам — те, где стоит галочка «Звук». Распознанное лежит в voice_service\data\voice.db.
const VOICE = { at: 0, busy: false, state: null, events: {}, msg: '' };
const VOICE_HELP = 'Отдельный Voice_Service: на каждый звук громче порога PT-модель называет класс. Записываются время, класс и уверенность; сам звук не хранится, фон не записывается.\n' +
  '«Модель…» — залить .pt (YOLO-cls) с этого компьютера. «CSV» — всё распознанное таблицей.';
const voiceTime = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU');

// классы модели по-русски и цвет метки; порядок — как строки на тренде. Незнакомый класс показывается как есть
const VOICE_CLASSES = {
  '1_pervyj': ['первый', '#f59e0b'], '5_pervyj_dovesok': ['довесок первого', '#fcd34d'],
  '6_vtoroj_dovesok': ['довесок второго', '#86efac'], '2_vtoroj': ['второй', '#22c55e'],
  '3_sosed': ['сосед', '#a78bfa'], '4_shum': ['шум', '#94a3b8'],
};
const voiceName = (cls) => (VOICE_CLASSES[cls] ? VOICE_CLASSES[cls][0] : cls);

// ---------- тренд распознанных звуков ----------
const VOICE_WINS = [[3600, '1 час'], [28800, '8 часов'], [86400, 'сутки'], [604800, '7 дней']];
const VOICE_WIN_KEY = 'mvVoiceWin';
const VOICE_ROW = 15, VOICE_LEFT = 140, VOICE_EVERY_MS = 10000;
const voiceHist = {};                                      // камера → { at, win, data }
let voiceWin = (() => {
  let v = 0;
  try { v = Number(localStorage.getItem(VOICE_WIN_KEY)); } catch (err) { /* не критично */ }
  return VOICE_WINS.some((w) => w[0] === v) ? v : 28800;
})();

function mdVoiceTrendHtml(cam) {
  const c = escapeHtml(cam.id);
  const opts = VOICE_WINS.map(([v, t]) => `<option value="${v}"${v === voiceWin ? ' selected' : ''}>${t}</option>`).join('');
  return `<div class="md-zc md-vtr"><div class="md-zr__t">распознанные звуки <select data-md="snd" data-cam="${c}" data-f="voice_win" title="За какое время показывать">${opts}</select></div>
    <canvas class="md-vtr__cv" data-voicechart="${c}" height="${VOICE_ROW * Object.keys(VOICE_CLASSES).length + 16}"></canvas></div>`;
}

function voiceDraw(cv) {
  const w = cv.clientWidth;
  if (!w) return;
  const h = voiceHist[cv.dataset.voicechart], data = h && h.data;
  const events = (data && data.events) || [];
  const rows = Object.keys(VOICE_CLASSES).concat(Array.from(new Set(events.map((e) => e[1]))).filter((k) => !VOICE_CLASSES[k]));
  const hh = VOICE_ROW * rows.length + 16;
  if (cv.width !== w) cv.width = w;
  if (cv.height !== hh) cv.height = hh;
  const g = cv.getContext('2d');
  g.clearRect(0, 0, w, hh);
  g.font = '11px sans-serif';
  const win = (data && data.window) || voiceWin, end = (data && data.now) || Date.now() / 1000;
  const plotW = Math.max(10, w - VOICE_LEFT - 4);
  const X = (ts) => VOICE_LEFT + (1 - (end - ts) / win) * plotW;
  rows.forEach((k, i) => {
    const y = i * VOICE_ROW, n = events.filter((e) => e[1] === k).length;
    g.fillStyle = 'rgba(148,163,184,.10)';
    if (i % 2 === 0) g.fillRect(VOICE_LEFT, y, plotW, VOICE_ROW);
    g.fillStyle = '#94a3b8';
    g.fillText(voiceName(k) + (data ? ' · ' + n : ''), 3, y + VOICE_ROW - 4);
  });
  const marks = [];
  events.forEach((e) => {
    const row = rows.indexOf(e[1]), x = X(e[0]);
    if (row < 0 || x < VOICE_LEFT) return;
    g.fillStyle = (VOICE_CLASSES[e[1]] || [e[1], '#38bdf8'])[1];
    g.fillRect(x - 1, row * VOICE_ROW + 2, 3, VOICE_ROW - 4);
    marks.push({ x, row, e });
  });
  cv._marks = marks;
  const stamp = (ts) => {
    const d = new Date(ts * 1000), t = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    return win > 43200 ? d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' }) + ' ' + t : t;
  };
  g.fillStyle = '#94a3b8';
  [0, 0.5, 1].forEach((f) => {
    g.textAlign = f === 0 ? 'left' : f === 1 ? 'right' : 'center';
    g.fillText(stamp(end - win * (1 - f)), VOICE_LEFT + plotW * f, hh - 3);
  });
  g.textAlign = 'center';
  const note = !h ? 'загружаю…' : !data ? h.error : events.length ? '' : 'за это время звуков нет';
  if (note) g.fillText(note, VOICE_LEFT + plotW / 2, (VOICE_ROW * rows.length) / 2 + 4);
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
  cv.title = best ? new Date(best.e[0] * 1000).toLocaleString('ru-RU') + ' · ' + voiceName(best.e[1]) + ' · ' + Math.round(best.e[2] * 100) + ' % · ' +
    Math.round(best.e[3]) + ' дБ' : '';
});

// история для всех трендов на экране: не чаще раза в 10 с на камеру
async function voiceTrendRefresh(force) {
  const cams = new Set(Array.from(document.querySelectorAll('#mdBody canvas[data-voicechart]'), (c) => c.dataset.voicechart));
  for (const cid of cams) {
    const h = voiceHist[cid], win = voiceWin;
    if (!force && h && h.win === win && Date.now() - h.at < VOICE_EVERY_MS) continue;
    voiceHist[cid] = { ...(h && h.win === win ? h : {}), at: Date.now(), win };      // метка до запроса: второй такой же не уйдёт
    const r = await mvApi('/api/voice/history?camera=' + encodeURIComponent(cid) + '&window=' + win);
    if (win !== voiceWin) return;
    const ok = r && r.events;
    voiceHist[cid] = { at: Date.now(), win, data: ok ? r : null, error: ok ? '' : r && r.error === 'HTTP 404' ? 'обновите Voice_Service' : 'Voice_Service не запущен' };
  }
  document.querySelectorAll('#mdBody canvas[data-voicechart]').forEach(voiceDraw);
}

function mdVoiceHtml(cam) {
  const c = escapeHtml(cam.id), a = `data-md="snd" data-cam="${c}"`;
  return `<div class="md-voice" data-voice="${c}">
        <div class="md-zone__row"><span class="md-lbl">распознавание</span>${mdHelp(VOICE_HELP)}</div>
        <div class="md-zone__row"><button type="button" class="btn-secondary md-x" ${a} data-f="voice_pick">Модель…</button><button type="button" class="btn-secondary md-x" ${a} data-f="voice_csv">CSV</button>
          <input type="file" accept=".pt" hidden ${a} data-f="voice_file" /></div>
        <div class="md-voice__body">${voiceBody(cam.id)}</div>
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
  const list = VOICE.events[cid] || [];
  return out + list.map((e, i) => line(voiceTime(e.ts) + ' · ' + voiceName(e.cls) + ' · ' + Math.round(e.conf * 100) + ' %', i ? 'md-snd-cnt' : 'md-voice__last')).join('');
}

function voicePaint() {
  document.querySelectorAll('#mdBody [data-voice]').forEach((el) => {
    const html = voiceBody(el.dataset.voice), body = el.querySelector('.md-voice__body');
    if (body && body.innerHTML !== html) body.innerHTML = html;
  });
}

// не чаще раза в 3 с и только пока блок на экране (зовёт mdSndPaint)
async function voiceRefresh(force) {
  voiceTrendRefresh(force);
  const boxes = Array.from(document.querySelectorAll('#mdBody [data-voice]'));
  if (!boxes.length || VOICE.busy || (!force && Date.now() - VOICE.at < 3000)) return;
  VOICE.busy = true;
  try {
    const s = await mvApi('/api/voice/state');
    VOICE.state = s && s.online ? s : { online: false };
    if (VOICE.state.online) {
      for (const cid of new Set(boxes.map((b) => b.dataset.voice))) {
        const r = await mvApi('/api/voice/events?limit=5&camera=' + encodeURIComponent(cid));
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
  if (f === 'voice_win') {
    voiceWin = Number(t.value) || voiceWin;
    try { localStorage.setItem(VOICE_WIN_KEY, String(voiceWin)); } catch (err) { /* не критично */ }
    document.querySelectorAll('#mdBody select[data-f="voice_win"]').forEach((s) => { s.value = String(voiceWin); });
    voiceTrendRefresh(true);
    return true;
  }
  if (f === 'voice_pick') { t.parentElement.querySelector('input[type="file"]')?.click(); return true; }
  if (f === 'voice_file') { const file = t.files && t.files[0]; t.value = ''; voiceUpload(file); return true; }
  if (f === 'voice_csv') { window.location.href = '/api/voice/events.csv'; return true; }
  return false;
}
