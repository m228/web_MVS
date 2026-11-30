// ---------- виджет нагрузки и вкладка «Конфиг» панели КЗ ----------

// Виджет — как у валов: плавает поверх страницы, тянется мышкой, колесо меняет размер, место и состояние помнит браузер.
const LW_KEY = 'mvs_load_widget';
const LW = { open: false, x: null, y: null, s: 1, el: null, drag: null };

function lwSave() {
  try { localStorage.setItem(LW_KEY, JSON.stringify({ open: LW.open, x: LW.x, y: LW.y, s: LW.s })); } catch (e) { /* не критично */ }
}

function lwPlace() {
  if (!LW.el || LW.el.hidden) return;
  const w = LW.el.offsetWidth * LW.s, h = LW.el.offsetHeight * LW.s;
  if (LW.x === null) { LW.x = window.innerWidth - w - 24; LW.y = window.innerHeight - h - 24; }
  LW.x = Math.max(0, Math.min(window.innerWidth - w, LW.x));
  LW.y = Math.max(0, Math.min(window.innerHeight - h, LW.y));
  LW.el.style.left = `${LW.x}px`; LW.el.style.top = `${LW.y}px`; LW.el.style.transform = `scale(${LW.s})`;
}

function lwSet(on) {
  LW.open = !!on;
  if (!LW.el) return;
  LW.el.hidden = !LW.open;
  document.getElementById('multiLoadBtn')?.classList.toggle('is-on', LW.open);
  lwPlace();
  lwSave();
}

// кольца процессора, видеоядра и сети; вызывается из renderHostLoad (21-load.js) после каждого замера
function lwRings(r) {
  if (!LW.el || !r || !r.ready) return;
  const net = Math.max(0, ...(r.adapters || []).map((a) => (a.link_mbps && a.rx_mbps != null ? (100 * Math.max(a.rx_mbps, a.tx_mbps || 0)) / a.link_mbps : 0)));
  const values = { cpu: r.cpu ? r.cpu.total : null, gpu: r.gpu ? r.gpu.total : null, net: (r.adapters || []).length ? net : null };
  let bad = false;
  Object.entries(values).forEach(([key, v]) => {
    const ring = LW.el.querySelector(`[data-ring="${key}"]`);
    const pct = v == null ? 0 : Math.max(0, Math.min(100, v));
    const limit = key === 'net' ? 70 : 85;
    ring.classList.toggle('is-bad', pct >= limit);
    ring.classList.toggle('is-warn', pct >= limit - 15 && pct < limit);
    ring.querySelector('.v').setAttribute('stroke-dasharray', `${pct} 100`);
    ring.querySelector('b').textContent = v == null ? '—' : `${Math.round(v)}%`;
    bad = bad || pct >= limit;
  });
  LW.el.classList.toggle('is-bad', bad);
  if (!LW.placed) { LW.placed = true; lwPlace(); }      // высота окна известна только после первых цифр
}

function lwInit() {
  LW.el = document.getElementById('loadWidget');
  if (!LW.el) return;
  try {
    const v = JSON.parse(localStorage.getItem(LW_KEY) || 'null');
    if (v) { LW.x = Number.isFinite(v.x) ? v.x : null; LW.y = Number.isFinite(v.y) ? v.y : null; LW.s = Number.isFinite(v.s) ? Math.max(0.7, Math.min(1.8, v.s)) : 1; LW.open = !!v.open; }
  } catch (e) { /* не критично */ }
  document.getElementById('multiLoadBtn')?.addEventListener('click', (e) => { e.stopPropagation(); lwSet(!LW.open); });
  LW.el.querySelector('[data-close]').addEventListener('click', (e) => { e.stopPropagation(); lwSet(false); });
  LW.el.addEventListener('pointerdown', (e) => {
    if (e.target.closest('button')) return;
    LW.drag = { dx: e.clientX - LW.x, dy: e.clientY - LW.y };
    LW.el.setPointerCapture(e.pointerId); LW.el.classList.add('is-drag');
  });
  LW.el.addEventListener('pointermove', (e) => {
    if (!LW.drag) return;
    LW.x = e.clientX - LW.drag.dx; LW.y = e.clientY - LW.drag.dy; lwPlace();
  });
  const end = () => { if (!LW.drag) return; LW.drag = null; LW.el.classList.remove('is-drag'); lwSave(); };
  LW.el.addEventListener('pointerup', end); LW.el.addEventListener('pointercancel', end);
  LW.el.addEventListener('wheel', (e) => {
    e.preventDefault();
    LW.s = Math.max(0.7, Math.min(1.8, LW.s * (e.deltaY < 0 ? 1.08 : 1 / 1.08)));
    lwPlace(); lwSave();
  }, { passive: false });
  window.addEventListener('resize', lwPlace);
  if (LW.open) lwSet(true);
}

// ---------- вкладка «Конфиг» ----------
const MC_SECTIONS = [
  ['layout', 'Раскладка и автостарт', 'сколько камер на экране, какая где стоит'],
  ['show', 'Режим показа', 'подпоток, «только анализ»'],
  ['cameras', 'Камеры RTSP', 'адреса и названия; камеры, которых нет в файле, не удаляются'],
  ['save', 'Фото и видео', 'проект, интервал, длительность по камерам'],
  ['motion', 'КЗ', 'зоны, группы, сценарии и выводы в ПЛК'],
  ['browser', 'Вид в этом браузере', 'режимы камер, расширенные, положение галереи'],
];
const MC = { current: null, file: null, name: '', note: '', noteKind: '', passwords: false, busy: false };

function mcBrowser() {
  return { layout_view: { big: WALL.big, pos: WALL.pos, modes: WALL.modes, overN: WALL.overN } };
}

function mcSummary(sections) {
  const s = sections || {};
  const parts = [];
  if (s.layout?.multi_layout) parts.push(`на экране ${s.layout.multi_layout.layout}, ячеек ${(s.layout.multi_layout.tiles || []).filter(Boolean).length}`);
  if (s.cameras) parts.push(`камер ${s.cameras.length}`);
  if (s.motion?.cameras) parts.push(`камер КЗ ${s.motion.cameras.length}, зон ${s.motion.cameras.reduce((n, c) => n + (c.zones || []).length, 0)}`);
  else if (sections && !s.motion) parts.push('настроек КЗ нет (сервис не отвечал)');
  return parts.join(' · ');
}

function mcTabHtml() {
  const file = MC.file;
  const shown = file || MC.current;
  const checks = file ? MC_SECTIONS.filter(([key]) => key in file.sections || (key === 'browser' && file.browser)).map(([key, title, sub]) => `
      <label class="mc__check"><input type="checkbox" data-mc-section="${key}"${key === 'motion' ? '' : ' checked'} />
        <span>${title}<small>${sub}</small></span></label>`).join('') : '';
  return `<div class="mc">
    <div>
      <div class="mc__box">
        <h4>Сохранить настройки в файл</h4>
        <label class="mc__check"><input type="checkbox" id="mcPasswords"${MC.passwords ? ' checked' : ''} />
          <span>Вместе с паролями камер<small>без галочки на их месте «***»: такой файл загрузится только на ПК, где эти камеры уже есть</small></span></label>
        <div class="mc__row"><button type="button" class="btn-secondary" data-mc="save">Сохранить файл</button>
          <button type="button" class="btn-secondary" data-mc="refresh">Показать действующие</button></div>
      </div>
      <div class="mc__box" style="margin-top:14px">
        <h4>Загрузить из файла</h4>
        <div class="mc__row" style="margin-top:0"><button type="button" class="btn-secondary" data-mc="pick">Выбрать файл…</button>
          ${file ? '<button type="button" class="btn-secondary" data-mc="cancel">Отмена</button>' : ''}</div>
        <input type="file" id="mcFile" accept=".json,application/json" hidden />
        ${file ? `<p class="mc__note"><b>${escapeHtml(MC.name)}</b> от ${escapeHtml(file.exported_at || '—')}, версия ${escapeHtml(file.app || '—')}${file.passwords ? '' : ', без паролей'}. ${escapeHtml(mcSummary(file.sections))}</p>
        <p class="mc__note">Что загрузить:</p>${checks}
        <p class="mc__warn">Настройки КЗ заменяются целиком, включая выводы в ПЛК, — поэтому по умолчанию не отмечены.</p>
        <div class="mc__row"><button type="button" class="btn-primary" data-mc="apply"${MC.busy ? ' disabled' : ''}>Загрузить отмеченное</button></div>
        <p class="mc__note">Перед загрузкой действующие настройки сохраняются копией в data\\config_backups.</p>` : ''}
        <p class="mc__note ${MC.noteKind}" role="status">${escapeHtml(MC.note)}</p>
      </div>
    </div>
    <div class="mc__box">
      <h4>${file ? 'Что в файле' : 'Действующие настройки'}</h4>
      <p class="mc__note" style="margin:0 0 8px">${shown ? escapeHtml(mcSummary(shown.sections)) : 'читаю…'}</p>
      <pre>${shown ? escapeHtml(JSON.stringify(shown.sections, (k, v) => (!MC.passwords && /password/i.test(k) && v ? '***' : v), 2)) : ''}</pre>
    </div>
  </div>`;
}

function mcRender() {
  const body = document.getElementById('mdBody');
  if (body && MD.tab === 'config') body.innerHTML = mcTabHtml();
}

async function mcLoadCurrent() {
  try {
    const r = await fetch('/api/multi/config_export', { cache: 'no-store' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    MC.current = await r.json();
  } catch (e) {
    MC.note = `Не удалось прочитать настройки: ${e.message}`; MC.noteKind = 'is-bad';
  }
  mcRender();
}

async function mcDownload() {
  const r = await fetch(`/api/multi/config_export?passwords=${MC.passwords}`, { cache: 'no-store' });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const data = await r.json();
  data.browser = mcBrowser();
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const a = document.createElement('a');
  a.href = url; a.download = `maxvision-multi-${data.exported_at.replace(/[: ]/g, '-')}.json`;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  MC.note = `Файл сохранён в загрузки${MC.passwords ? ' — в нём пароли камер, храните его как пароль' : ''}`; MC.noteKind = 'is-ok';
}

async function mcApply(body) {
  const chosen = [...body.querySelectorAll('[data-mc-section]:checked')].map((c) => c.dataset.mcSection);
  if (!chosen.length) { MC.note = 'Не отмечено ни одного раздела'; MC.noteKind = 'is-bad'; return; }
  const names = MC_SECTIONS.filter(([k]) => chosen.includes(k)).map(([, t]) => t.toLowerCase()).join(', ');
  if (!confirm(`Загрузить из файла «${MC.name}»: ${names}?\nДействующие настройки этих разделов будут заменены.`)) return;
  const server = chosen.filter((k) => k !== 'browser');
  let result = { ok: true, applied: [], errors: [] };
  if (server.length) {
    const r = await fetch('/api/multi/config_import', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ config: MC.file, sections: server }) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    result = await r.json();
  }
  if (chosen.includes('browser') && MC.file.browser?.layout_view) {
    const v = MC.file.browser.layout_view;
    saveView({ wall: v });
    result.applied.push('browser');
  }
  MC.note = [result.applied.length ? `Загружено разделов: ${result.applied.length}.` : '', ...(result.errors || []),
    result.applied.length ? 'Перезагружаю страницу…' : ''].filter(Boolean).join(' ');
  MC.noteKind = result.errors?.length ? 'is-bad' : 'is-ok';
  log.info('Загружены настройки из файла', { applied: result.applied, errors: result.errors });
  if (result.applied.length) {
    AS.ready = false;                                       // уходящая страница не должна записать свою раскладку поверх загруженной
    clearTimeout(AS.timer);
    setTimeout(() => location.reload(), result.errors?.length ? 6000 : 1500);
  }
}

function mcInit() {
  const body = document.getElementById('mdBody');
  if (!body) return;
  body.addEventListener('click', async (e) => {
    const act = e.target.closest('[data-mc]')?.dataset.mc;
    if (!act) return;
    try {
      if (act === 'pick') { document.getElementById('mcFile').click(); return; }
      if (act === 'refresh') { MC.file = null; MC.note = ''; await mcLoadCurrent(); return; }
      if (act === 'cancel') { MC.file = null; MC.note = ''; }
      if (act === 'save') await mcDownload();
      if (act === 'apply' && !MC.busy) { MC.busy = true; try { await mcApply(body); } finally { MC.busy = false; } }
    } catch (error) {
      MC.note = `Не получилось: ${error.message}`; MC.noteKind = 'is-bad';
    }
    mcRender();
  });
  body.addEventListener('change', async (e) => {
    if (e.target.id === 'mcPasswords') { MC.passwords = e.target.checked; return; }
    if (e.target.id !== 'mcFile' || !e.target.files?.[0]) return;
    const file = e.target.files[0];
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('файл слишком большой');
      const data = JSON.parse(await file.text());
      if (data?.kind !== 'maxvision-multi' || !data.sections) throw new Error('это не файл настроек мультипросмотра');
      MC.file = data; MC.name = file.name; MC.note = ''; MC.noteKind = '';
    } catch (error) {
      MC.file = null; MC.note = `Файл не прочитан: ${error.message}`; MC.noteKind = 'is-bad';
    }
    mcRender();
  });
}

function initPanels() {
  lwInit();
  mcInit();
}
