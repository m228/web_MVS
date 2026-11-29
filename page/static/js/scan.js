const log = {
  info: (m, p) => window.AppLog?.info('scan', m, p),
  success: (m, p) => window.AppLog?.success('scan', m, p),
  error: (m, p) => window.AppLog?.error('scan', m, p),
};

const form = document.getElementById('scanForm');
const startBtn = document.getElementById('scanStartBtn');
const stopBtn = document.getElementById('scanStopBtn');
const statusEl = document.getElementById('scanStatus');
const noteEl = document.getElementById('scanNote');
const album = document.getElementById('scanAlbum');
const dlg = document.getElementById('scanAddDlg');
const addForm = document.getElementById('scanAddForm');
const addBtn = document.getElementById('scanAddSubmit');
const addError = document.getElementById('scanAddError');

let timer = null;
let polling = false;
let addIp = null;
let rendered = new Map(); // ip -> {el, key}: плитки не пересоздаём, иначе мигают картинки

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (s) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[s]));

// подпись плитки без кадра
const STATUS_TEXT = {
  pending: 'проверяю…',
  noframe: 'нет кадра',
  auth: 'нужен пароль',
  denied: 'пароль не подошёл',
  nopath: 'поток не найден',
  silent: 'не отвечает',
  skipped: 'не проверена',
  saved: 'уже в списке',
};

const ERRORS = {
  need_password: 'Камере нужен пароль — введите логин и пароль.',
  need_login: 'Введите логин: пароль без логина не используется.',
  rejected: 'Камера не приняла логин и пароль. Эту же пару повторно не отправляем 30 минут, чтобы камера не заблокировала вход.',
  no_stream: 'Поток по известным путям не найден — добавьте камеру по адресу: Мульти → «+ RTSP».',
  no_response: 'Камера не ответила.',
  not_found: 'Этой камеры нет в результатах сканирования — просканируйте снова.',
  bad_login: 'В логине есть недопустимые символы.',
  unsupported_url: 'Адрес этой камеры нестандартный — пароль меняется в «Мульти» (карандаш у камеры).',
  save_failed: 'Не удалось записать список камер — подробности в журнале.',
};

async function post(url, body) {
  try {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    return await r.json();
  } catch {
    return { error: 'нет связи с программой' };
  }
}

function tileKey(scanId, it) { return `${scanId}|${it.status}|${it.saved ? 1 : 0}|${it.label}`; }

function renderTile(it, scanId) {
  const el = document.createElement('div');
  const status = it.saved && it.status !== 'frame' ? 'saved' : it.status;
  el.className = `scan-tile scan-tile--${status}${it.saved ? ' scan-tile--saved' : ''}`;
  el.title = it.saved ? `Уже добавлена: ${it.label || it.ip}` : 'Двойной клик — добавить камеру';
  const img = status === 'frame'
    ? `<img class="scan-tile__img" src="/api/scan/frame?ip=${encodeURIComponent(it.ip)}&t=${scanId}" alt="" />`
    : `<div class="scan-tile__img scan-tile__img--none">${esc(STATUS_TEXT[status] || status)}</div>`;
  const label = it.saved && it.label && it.label !== it.ip ? `<div class="scan-tile__name">${esc(it.label)}</div>` : '';
  el.innerHTML = `${img}<div class="scan-tile__ip">${esc(it.ip)}</div>${label}`;
  el.addEventListener('dblclick', () => openAdd(it));
  return el;
}

function renderAlbum(items, scanId) {
  const alive = new Set(items.map((i) => i.ip));
  for (const [ip, r] of rendered) {
    if (!alive.has(ip)) { r.el.remove(); rendered.delete(ip); }
  }
  let prev = null;
  for (const it of items) {
    const key = tileKey(scanId, it);
    let r = rendered.get(it.ip);
    if (!r || r.key !== key) {
      const el = renderTile(it, scanId);
      if (r) r.el.replaceWith(el); else album.appendChild(el);
      r = { el, key };
      rendered.set(it.ip, r);
    }
    // порядок по IP: плитка встаёт после предыдущей
    if (prev ? r.el.previousElementSibling !== prev : album.firstElementChild !== r.el) {
      prev ? prev.after(r.el) : album.prepend(r.el);
    }
    prev = r.el;
  }
}

function renderStatus(st) {
  const withFrame = st.items.filter((i) => i.status === 'frame').length;
  if (st.running) {
    statusEl.textContent = st.phase === 'ports'
      ? `Ищу камеры… ${st.done} / ${st.total} адресов, найдено ${st.items.length}`
      : `Снимаю кадры… ${st.done} / ${st.total}`;
  } else if (st.error) {
    statusEl.textContent = 'Сканирование прервано ошибкой — подробности в журнале.';
  } else if (st.scan_id) {
    statusEl.textContent = `Готово за ${st.seconds} с${st.stopped ? ' (остановлено)' : ''}: камер ${st.items.length}, с кадром ${withFrame}`;
  } else {
    statusEl.textContent = '';
  }
  startBtn.disabled = st.running;
  stopBtn.classList.toggle('hidden', !st.running);
}

// один цикл опроса на страницу; пропала связь — пробуем снова, а не замираем
async function poll() {
  clearTimeout(timer);
  timer = null;
  if (polling) return;
  polling = true;
  let again = 0;
  try {
    const st = await (await fetch('/api/scan/state')).json();
    renderStatus(st);
    renderAlbum(st.items, st.scan_id);
    if (st.running) again = 1000;
  } catch {
    statusEl.textContent = 'Нет связи с программой…';
    again = 3000;
  } finally {
    polling = false;
  }
  if (again) { clearTimeout(timer); timer = setTimeout(poll, again); }
}

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const d = new FormData(form);
  const user = String(d.get('user') || '').trim();
  const password = String(d.get('password') || '');
  startBtn.disabled = true;
  const res = await post('/api/scan/start', {
    prefix: String(d.get('prefix') || '').trim(),
    first: Number(d.get('first')),
    last: Number(d.get('last')),
    user,
    password,
  });
  noteEl.textContent = '';
  if (res.error === 'already_running') {
    noteEl.textContent = 'Сканирование уже идёт — ниже его ход. Новое можно запустить после него или после «Стоп».';
  } else if (res.error) {
    startBtn.disabled = false;
    noteEl.textContent = ERRORS[res.error] && res.error !== 'bad_range' ? ERRORS[res.error]
      : res.error === 'bad_range' ? 'Проверьте подсеть и диапазон (например 10.32.2, от 1 до 254)' : `Не удалось запустить: ${res.error}`;
    return;
  } else {
    if (!user) noteEl.textContent = 'Логин не введён — камеры проверяются только без пароля.';
    log.info('Сканирование запущено', { prefix: d.get('prefix') });
  }
  poll();
});

stopBtn.addEventListener('click', async () => { await post('/api/scan/stop'); poll(); });

function openAdd(it) {
  addIp = it.ip;
  const hint = document.getElementById('scanAddHint');
  document.getElementById('scanAddTitle').textContent = it.saved ? `${it.ip} — уже в списке` : `Добавить ${it.ip}`;
  addForm.user.value = form.user.value.trim();
  addForm.password.value = '';
  addError.textContent = '';
  addBtn.disabled = false;
  addBtn.textContent = it.saved ? 'Сменить пароль' : 'Добавить';
  if (it.saved) {
    hint.textContent = `«${it.label || it.ip}»: имя, ключ и настройки камеры сохраняются. Меняется только пароль — и только если камера примет новый.`;
  } else if (it.status === 'frame' || it.status === 'noframe') {
    hint.textContent = 'Пароль можно оставить пустым — возьмётся тот, с которым камера ответила.';
  } else if (it.status === 'denied') {
    hint.textContent = 'Пароль из сканирования не подошёл: введите верный.';
  } else {
    hint.textContent = 'Введите логин и пароль камеры.';
  }
  dlg.showModal();
}

document.getElementById('scanAddCancel').addEventListener('click', () => dlg.close());
addForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (addBtn.disabled) return;
  addBtn.disabled = true;
  addError.textContent = '';
  const ip = addIp;
  const res = await post('/api/scan/add', { ip, user: addForm.user.value.trim(), password: addForm.password.value });
  addBtn.disabled = false;
  if (!res.ok) {
    log.error('Не удалось добавить камеру', { ip, error: res.error });
    addError.textContent = ERRORS[res.error] || `Не удалось: ${res.error || 'ошибка'}`;
    return;
  }
  dlg.close();
  addForm.password.value = '';
  noteEl.textContent = {
    added: `${ip} добавлена в список RTSP`,
    password_updated: `${ip}: пароль обновлён. Если у камеры включено КЗ, откройте «Мульти» — только так анализ получит новый пароль`,
    exists: `${ip} уже в списке («${res.label}») — ничего не менялось`,
  }[res.result] || '';
  log.success('Камера из сканера', { ip, result: res.result });
  poll();
});

poll(); // страницу могли открыть во время идущего скана
