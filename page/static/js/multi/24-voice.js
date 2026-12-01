// ---------- КЗ: Voice_Service — PT-модель называет звуки камеры. Блок «Распознавание» в колонке «Звук» ----------
// Модель загружается отсюда; камеры сервис берёт сам — те, где стоит галочка «Звук». Распознанное лежит в voice_service\data\voice.db.
const VOICE = { at: 0, busy: false, state: null, events: {}, msg: '' };
const VOICE_HELP = 'Отдельный Voice_Service: на каждый звук громче порога PT-модель называет класс. Записываются время, класс и уверенность; сам звук не хранится, фон не записывается.\n' +
  '«Модель…» — залить .pt (YOLO-cls) с этого компьютера. «CSV» — всё распознанное таблицей.';
const voiceTime = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU');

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
  return out + list.map((e, i) => line(voiceTime(e.ts) + ' · ' + e.cls + ' · ' + Math.round(e.conf * 100) + ' %', i ? 'md-snd-cnt' : 'md-voice__last')).join('');
}

function voicePaint() {
  document.querySelectorAll('#mdBody [data-voice]').forEach((el) => {
    const html = voiceBody(el.dataset.voice), body = el.querySelector('.md-voice__body');
    if (body && body.innerHTML !== html) body.innerHTML = html;
  });
}

// не чаще раза в 3 с и только пока блок на экране (зовёт mdSndPaint)
async function voiceRefresh(force) {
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
  if (f === 'voice_pick') { t.parentElement.querySelector('input[type="file"]')?.click(); return true; }
  if (f === 'voice_file') { const file = t.files && t.files[0]; t.value = ''; voiceUpload(file); return true; }
  if (f === 'voice_csv') { window.location.href = '/api/voice/events.csv'; return true; }
  return false;
}
