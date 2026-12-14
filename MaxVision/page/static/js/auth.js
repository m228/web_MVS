// static/js/auth.js — режимы «Оператор» и «КИП» (наладчик). Подключается на каждой странице (см. app._page).
//   * значок человечка в правом нижнем углу: «Оператор» — в костюме, «КИП» — в каске и жилетке; клик открывает окошко;
//   * вход по паролю, выход, обратный отсчёт до автовыхода, настройки авторизации (только КИП);
//   * блоки с атрибутом data-kip видны только в режиме КИП (скрывает CSS по <html data-role>, роль ставит сервер);
//   * 403 «нужен КИП» от сервера показывается плашкой; таймер КИП продлевают только клики и ввод.
"use strict";

(function () {
  const root = document.documentElement;
  const embedded = new URLSearchParams(location.search).get('embed') === '1';
  const STATUS_MS = 15000;      // опрос статуса (таймер НЕ продлевает)
  const PING_MS = 15000;        // не чаще: «пользователь что-то нажал»
  const TOAST_MS = 3500;

  let st = { role: root.dataset.role === 'kip' ? 'kip' : 'oper', view: root.dataset.role === 'kip' ? 'kip' : 'oper',
             left_s: null, never: false, mode: 'log', lock_s: 0, closed_pages: [] };
  let expiresAt = null;         // Date.now() момента автовыхода
  let lockUntil = 0;
  let lastPing = 0;
  let pop = null, btn = null, toastEl = null, toastT = 0;

  const ICON_OPER = '<svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">'
    + '<path d="M4 31c0-7 5-11 12-11s12 4 12 11z" fill="#334155"/>'
    + '<path d="M12.500 20.500 16 26l3.500-5.500z" fill="#fff"/><path d="M15 21.500h2l1 7-2 1.500-2-1.500z" fill="#dc2626"/>'
    + '<circle cx="16" cy="11.500" r="6" fill="#f2c9a0"/>'
    + '<path d="M10 10.500c.5-4 3-5.500 6-5.500s5.500 1.500 6 5.500c-2-1.500-4-2-6-2s-4 .5-6 2z" fill="#3b2f2a"/></svg>';
  const ICON_KIP = '<svg viewBox="0 0 32 32" width="30" height="30" aria-hidden="true">'
    + '<path d="M4 31c0-7 5-11 12-11s12 4 12 11z" fill="#f97316"/>'
    + '<path d="M9 31v-8m14 8v-8" stroke="#fef3c7" stroke-width="2"/>'
    + '<path d="M12.500 20.500 16 26l3.500-5.500z" fill="#1e293b"/>'
    + '<circle cx="16" cy="12.500" r="5.500" fill="#f2c9a0"/>'
    + '<path d="M9.500 11.500c0-5 3-8 6.500-8s6.500 3 6.500 8z" fill="#facc15"/><rect x="7" y="10.500" width="18" height="2.600" rx="1.300" fill="#eab308"/>'
    + '<rect x="14.700" y="3.500" width="2.600" height="5" fill="#eab308"/></svg>';

  const CSS = `
  .mva-btn{position:fixed;right:16px;bottom:16px;z-index:10000;width:44px;height:44px;border-radius:50%;padding:0;cursor:pointer;
    display:grid;place-items:center;background:var(--surface-strong,#fff);border:2px solid var(--border,#cbd5e1);
    box-shadow:0 6px 18px rgba(15,23,42,.18);transition:transform .15s}
  .mva-btn:hover{transform:scale(1.07)}
  .mva-btn.kip{border-color:#f97316}
  .mva-pop{position:fixed;right:16px;bottom:70px;z-index:10000;width:320px;max-width:calc(100vw - 32px);max-height:calc(100vh - 100px);overflow:auto;
    padding:14px;border-radius:14px;background:var(--surface-strong,#fff);color:var(--text,#142133);
    border:1px solid var(--border,#cbd5e1);box-shadow:0 14px 34px rgba(15,23,42,.24);font:14px system-ui,sans-serif}
  .mva-pop h4{margin:0 0 8px;font-size:15px}
  .mva-pop[data-kind=kip]{width:220px;padding:10px 12px}
  .mva-pop[data-kind=kip][data-cfg]{width:320px}
  .mva-pop .mva-head{display:flex;justify-content:space-between;align-items:center;margin:0 0 4px}
  .mva-pop .mva-head h4{margin:0}
  .mva-pop button.mva-gear{width:28px;height:28px;padding:0;margin:0;border:0;border-radius:8px;background:none;color:inherit;cursor:pointer;display:grid;place-items:center}
  .mva-pop button.mva-gear:hover{background:rgba(100,116,139,.18)}
  .mva-pop .mva-sub{margin:0 0 10px;color:var(--muted,#5b6b81);font-size:13px}
  .mva-pop input[type=password],.mva-pop input[type=number],.mva-pop select{width:100%;box-sizing:border-box;padding:8px 10px;margin:0 0 8px;border-radius:9px;
    border:1px solid var(--border,#cbd5e1);background:var(--surface-strong,#fff);color:inherit;font:inherit}
  .mva-pop button.mva-b{padding:8px 12px;margin:0 6px 6px 0;border-radius:9px;border:1px solid var(--border,#cbd5e1);cursor:pointer;
    background:var(--surface-strong,#fff);color:inherit;font:600 13px system-ui,sans-serif}
  .mva-pop button.mva-main{background:var(--accent,#2563eb);border-color:var(--accent,#2563eb);color:#fff}
  .mva-pop .mva-err{color:var(--danger,#dc2626);min-height:18px;margin:0 0 6px;font-size:13px}
  .mva-pop label{display:block;margin:0 0 4px;font-size:12px;color:var(--muted,#5b6b81)}
  .mva-pop label.mva-sw{display:flex!important;flex-direction:row!important;justify-content:space-between!important;align-items:center;gap:10px;
    margin:2px 0 10px;font-size:14px;color:inherit;text-align:left;cursor:pointer;position:relative}
  .mva-pop label.mva-sw input{position:absolute;opacity:0;width:0!important;height:0!important;margin:0!important;padding:0}
  .mva-pop label.mva-sw i{position:relative;flex:none;width:36px;height:20px;border-radius:10px;background:#94a3b8;transition:background .15s}
  .mva-pop label.mva-sw i::after{content:'';position:absolute;left:2px;top:2px;width:16px;height:16px;border-radius:50%;background:#fff;
    box-shadow:0 1px 3px rgba(0,0,0,.3);transition:transform .15s}
  .mva-pop label.mva-sw input:checked+i{background:var(--accent,#2563eb)}
  .mva-pop label.mva-sw input:checked+i::after{transform:translateX(16px)}
  .mva-pop label.mva-sw input:focus-visible+i{outline:2px solid var(--accent,#2563eb);outline-offset:2px}
  .mva-pop .mva-log{margin:6px 0 0;padding:8px;border-radius:9px;background:rgba(100,116,139,.12);font:12px/1.5 ui-monospace,Consolas,monospace;
    max-height:160px;overflow:auto;white-space:pre-wrap;word-break:break-all}
  .mva-grid{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}
  .mva-grid .mva-wide{grid-column:1 / -1}
  .mva-pop hr{border:0;border-top:1px solid var(--border,#cbd5e1);margin:10px 0}
  .mva-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:10002;padding:10px 16px;border-radius:12px;
    background:var(--surface-strong,#fff);color:var(--text,#142133);border:1px solid var(--danger,#dc2626);
    box-shadow:0 12px 28px rgba(15,23,42,.22);font:14px system-ui,sans-serif}`;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function mmss(sec) {
    const s = Math.max(0, Math.round(sec));
    return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  }

  function toast(text) {
    if (!toastEl) { toastEl = el('div', 'mva-toast'); toastEl.setAttribute('role', 'alert'); document.body.appendChild(toastEl); }
    toastEl.textContent = text;
    toastEl.style.display = 'block';
    clearTimeout(toastT);
    toastT = setTimeout(() => { toastEl.style.display = 'none'; }, TOAST_MS);
  }

  async function api(path, method, body) {
    const r = await window.fetch(path, { method: method || 'GET', cache: 'no-store',
      headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined });
    let data = null;
    try { data = await r.json(); } catch (e) { /* не JSON */ }
    return { ok: r.ok, status: r.status, data };
  }

  // ---------- состояние ----------
  function apply(next) {
    const wasKip = st.role === 'kip';
    const wasView = root.dataset.role;
    st = { ...st, ...next };
    expiresAt = st.role === 'kip' && st.left_s != null ? Date.now() + st.left_s * 1000 : null;
    lockUntil = st.lock_s ? Date.now() + st.lock_s * 1000 : 0;
    root.dataset.authRole = st.role;
    root.dataset.role = st.view === 'kip' ? 'kip' : 'oper';
    if (wasView !== root.dataset.role) window.dispatchEvent(new CustomEvent('mvs-role', { detail: { role: st.role, view: st.view } }));   // страницы подстраиваются (вкладки и т.п.)
    const stub = document.body.dataset.authStub === '1';
    const onClosed = (st.closed_pages || []).includes(location.pathname);
    if (wasKip && st.role !== 'kip') {
      toast('Режим КИП закончился, теперь режим Оператора');
      if (onClosed) setTimeout(() => location.reload(), 900);
    } else if (!wasKip && st.role === 'kip' && stub) {
      location.reload();
    }
    paint();
  }

  async function refresh() {
    try {
      const r = await api('/api/auth/status');
      if (r.ok && r.data) apply(r.data);
    } catch (e) { /* сервер перезапускается: следующий опрос */ }
  }

  function tick() {
    if (btn) {
      if (pop && pop.dataset.kind === 'kip') {                      // отсчёт только в окошке, на значке его нет
        const left = pop.querySelector('[data-left]');
        if (left) left.textContent = expiresAt ? 'Выход через ' + mmss((expiresAt - Date.now()) / 1000) : 'Сам не выходит';
      }
      if (pop && pop.dataset.kind === 'oper') {
        const err = pop.querySelector('.mva-err');
        if (err && lockUntil && Date.now() < lockUntil) err.textContent = 'Слишком много попыток, подождите ' + Math.ceil((lockUntil - Date.now()) / 1000) + ' с';
        else if (err && lockUntil && err.dataset.lock === '1') { err.textContent = ''; err.dataset.lock = ''; lockUntil = 0; }
      }
    }
    if (expiresAt && Date.now() > expiresAt + 500) { expiresAt = null; refresh(); }
  }

  // ---------- окошко ----------
  function paint() {
    if (!btn) return;
    const kip = st.role === 'kip';
    btn.classList.toggle('kip', kip);
    btn.querySelector('.mva-i').innerHTML = kip ? ICON_KIP : ICON_OPER;
    btn.title = kip ? 'Режим КИП' : 'Режим Оператора: войти как КИП';
    if (pop) { const kindNow = pop.dataset.kind; if (kindNow !== (kip ? 'kip' : 'oper')) buildPop(); }
  }

  function closePop() { if (pop) { pop.remove(); pop = null; } }

  function buildPop() {
    const was = pop;
    pop = el('div', 'mva-pop');
    pop.dataset.kind = st.role === 'kip' ? 'kip' : 'oper';
    if (st.role !== 'kip') buildLogin(pop); else buildKip(pop);
    if (was) was.remove();
    document.body.appendChild(pop);
  }

  function buildLogin(box) {
    box.appendChild(el('h4', '', 'Режим: Оператор'));
    box.appendChild(el('p', 'mva-sub', 'Настройки, моторы и камеры доступны в режиме КИП.'));
    const pw = el('input'); pw.type = 'password'; pw.placeholder = 'Пароль КИП'; pw.autocomplete = 'off';
    const err = el('div', 'mva-err');
    const go = el('button', 'mva-b mva-main', 'Войти как КИП'); go.type = 'button';
    async function submit() {
      go.disabled = true;
      const r = await api('/api/auth/login', 'POST', { password: pw.value });
      go.disabled = false;
      pw.value = '';
      if (r.ok && r.data && r.data.ok) { closePop(); await refresh(); return; }
      if (r.data && r.data.error === 'locked') { lockUntil = Date.now() + (r.data.lock_s || 60) * 1000; err.dataset.lock = '1'; tick(); }
      else err.textContent = 'Неверный пароль';
    }
    go.addEventListener('click', submit);
    pw.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
    box.append(pw, err, go);
    setTimeout(() => pw.focus(), 0);
    if (lockUntil > Date.now()) { err.dataset.lock = '1'; tick(); }
  }

  function buildKip(box) {
    const head = el('div', 'mva-head'); head.appendChild(el('h4', '', 'Режим: КИП'));
    const cfgBtn = el('button', 'mva-gear'); cfgBtn.type = 'button'; cfgBtn.title = 'Настройки'; cfgBtn.setAttribute('aria-label', 'Настройки');
    cfgBtn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>';
    head.appendChild(cfgBtn);
    const left = el('p', 'mva-sub'); left.dataset.left = '1';
    const out = el('button', 'mva-b', 'Выйти'); out.type = 'button';
    out.addEventListener('click', async () => { await api('/api/auth/logout', 'POST'); closePop(); await refresh(); });
    const area = el('div');
    cfgBtn.addEventListener('click', () => {
      if (area.firstChild) { area.replaceChildren(); delete box.dataset.cfg; }
      else { box.dataset.cfg = '1'; buildSettings(area); }
    });
    box.append(head, left, out, area);
    tick();
  }

  function numField(grid, label, id, min, max) {
    const w = el('div'); const l = el('label', '', label); const i = el('input'); i.type = 'number'; i.min = min; i.max = max; i.dataset.k = id;
    w.append(l, i); grid.appendChild(w); return i;
  }

  async function buildSettings(box) {
    const r = await api('/api/auth/settings');
    if (!r.ok || !r.data) { box.appendChild(el('p', 'mva-err', 'Не удалось прочитать настройки')); return; }
    const c = r.data;
    box.appendChild(el('hr'));
    const grid = el('div', 'mva-grid'); box.appendChild(grid);
    const t = numField(grid, 'Автовыход, мин', 'timeout_min', 1, 720); t.value = c.timeout_min;
    const mf = numField(grid, 'Ошибок до паузы', 'max_fails', 3, 20); mf.value = c.max_fails;
    const ls = numField(grid, 'Пауза, с', 'lock_s', 10, 3600); ls.value = c.lock_s;
    const sw = el('div'); sw.appendChild(el('label', '', 'Защита'));
    const sel = el('select');
    [['off', 'Выкл'], ['log', 'Журнал'], ['enforce', 'Блок']].forEach(([v, n]) => {
      const o = el('option', '', n); o.value = v; sel.appendChild(o);
    });
    sel.value = c.mode;
    sw.appendChild(sel); grid.appendChild(sw);
    // тумблер внизу, под полями ввода
    const nlab = el('label', 'mva-sw'); const nv = el('input'); nv.type = 'checkbox'; nv.checked = !!c.never;
    nlab.append(el('span', '', 'Не выходить сам'), nv, el('i'));
    box.appendChild(nlab);
    const save = el('button', 'mva-b mva-main', 'Сохранить'); save.type = 'button';
    const msg = el('span', 'mva-sub');
    save.addEventListener('click', async () => {
      const body = { timeout_min: Number(t.value), never: nv.checked, max_fails: Number(mf.value), lock_s: Number(ls.value), mode: sel.value };
      const rs = await api('/api/auth/settings', 'POST', body);
      msg.textContent = rs.ok ? 'Сохранено' : 'Не сохранилось';
      if (rs.ok) refresh();
    });
    const jr = el('button', 'mva-b', 'Что закрыто оператору'); jr.type = 'button';
    const log = el('div', 'mva-log'); log.style.display = 'none';
    jr.addEventListener('click', async () => {
      const rj = await api('/api/auth/denied');
      log.style.display = 'block';
      const calls = (rj.data && rj.data.calls) || [];
      log.textContent = calls.length ? calls.slice(0, 40).map((x) => x.count + '× ' + x.call).join('\n') : 'Пока оператор ничего закрытого не вызывал';
    });
    box.append(save, jr, msg, log);
  }

  // ---------- действия пользователя продлевают КИП ----------
  function onAction() {
    if (st.role !== 'kip' || Date.now() - lastPing < PING_MS) return;
    lastPing = Date.now();
    api('/api/auth/ping', 'POST').then(refresh).catch(() => {});      // статус заново: сервер скажет, сколько осталось
  }

  // ---------- 403 «нужен КИП» ----------
  function wrapFetch() {
    const orig = window.fetch.bind(window);
    let last = 0;
    window.fetch = async function (...args) {
      const r = await orig(...args);
      if (r.status === 403 && r.headers.get('X-Need-Role') === 'kip' && Date.now() - last > 2500) {
        last = Date.now();
        toast('Недостаточно прав, нужен КИП');
      }
      return r;
    };
  }

  function init() {
    wrapFetch();
    if (embedded) return;                                   // вид внутри SCADA: без значка, роль — как у оператора
    const style = el('style'); style.textContent = CSS; document.head.appendChild(style);
    btn = el('button', 'mva-btn'); btn.type = 'button'; btn.setAttribute('aria-label', 'Режим Оператора / КИП');
    btn.append(el('span', 'mva-i'));
    btn.addEventListener('click', () => { if (pop) closePop(); else buildPop(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closePop(); });
    document.addEventListener('pointerdown', (e) => { if (pop && !pop.contains(e.target) && !btn.contains(e.target)) closePop(); }, true);
    document.body.appendChild(btn);
    paint();
    document.addEventListener('pointerdown', onAction, true);
    document.addEventListener('keydown', onAction, true);
    setInterval(tick, 1000);
    setInterval(refresh, STATUS_MS);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    refresh();
  }

  if (document.body) init(); else document.addEventListener('DOMContentLoaded', init);
})();
