// Вылеты (подключается на каждой странице, см. app._page):
//   * приложение упало и сторож поднял его заново — открытая вкладка сама перезагружается (на /multi сначала запоминает раскладку
//     и подключённые камеры той же меткой, что и кнопка «Обновить»);
//   * после вылета внизу страницы плашка «был вылет · Скачать отчёт».
"use strict";

(function () {
  const POLL_MS = 3000;
  const TIMEOUT_MS = 5000;
  let boot = null;
  let flagged = null;           // метка камер, которую поставила ЭТА вкладка (а не «Обновить» и не соседняя)
  let bar = null;

  // раскладка и камеры /multi: только если обновление сейчас не идёт — оно ставит метку само
  function keepCameras() {
    if (typeof AS !== 'undefined' && !AS.ready) return;
    if (flagged || typeof muSaveFlag !== 'function' || typeof MU === 'undefined' || MU.busy) return;
    if (freshFlag()) return;      // метку уже поставили (обновление из другой вкладки)
    muSaveFlag('');
    flagged = localStorage.getItem(MU_FLAG);
  }

  function freshFlag() {
    try {
      const f = JSON.parse(localStorage.getItem(MU_FLAG) || 'null');
      return !!f && Date.now() - Number(f.ts || 0) < MU_FLAG_MAX_AGE_MS;
    } catch (e) { return false; }
  }

  function dropCameras() {
    if (!flagged) return;
    const mine = flagged;
    flagged = null;
    if (localStorage.getItem(MU_FLAG) === mine && !MU.busy) muDropFlag();
  }

  function paint(crash) {
    if (!crash) { if (bar) { bar.remove(); bar = null; } return; }
    if (bar && bar.dataset.id === crash.id) return;
    if (bar) bar.remove();
    bar = document.createElement('div');
    bar.dataset.id = crash.id;
    bar.setAttribute('role', 'alert');
    bar.style.cssText = 'position:fixed;left:16px;bottom:16px;z-index:10001;display:flex;align-items:center;gap:12px;max-width:calc(100vw - 32px);'
      + 'padding:10px 14px;border-radius:12px;font-size:14px;background:var(--surface-strong,#fff);color:var(--text,#142133);'
      + 'border:1px solid var(--danger,#dc2626);box-shadow:0 12px 28px rgba(15,23,42,.18)';
    const d = new Date(crash.t * 1000);
    const two = (n) => String(n).padStart(2, '0');
    const when = `${two(d.getDate())}.${two(d.getMonth() + 1)} в ${two(d.getHours())}:${two(d.getMinutes())}`;
    const text = document.createElement('span');
    text.textContent = `Был вылет ${when}${crash.count > 1 ? ` (всего ${crash.count})` : ''} — приложение поднялось само.`;
    text.title = crash.text;
    const link = document.createElement('a');
    link.href = '/api/crash/download?id=' + encodeURIComponent(crash.id);
    link.textContent = 'Скачать отчёт';
    link.style.cssText = 'color:var(--accent,#2563eb);font-weight:600;white-space:nowrap';
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '✕';
    close.title = 'Скрыть';
    close.style.cssText = 'border:0;background:transparent;color:var(--muted,#5b6b81);cursor:pointer;font-size:14px';
    close.addEventListener('click', async () => {
      try { await fetch('/api/crash/seen', { cache: 'no-store' }); } catch (e) { /* скроется при следующем ответе */ }
      paint(null);
    });
    bar.append(text, link, close);
    document.body.appendChild(bar);
  }

  // Версия загруженной страницы важна и при первом ответе после сна или BFCache.
  const pageVersion = new URL(document.currentScript.src).searchParams.get('v');
  const trainer = location.pathname === '/trainer' || location.pathname.startsWith('/trainer/');
  let navigating = false;
  let timer;
  let polling = false;
  let edited = null;
  let deferred = false;
  document.addEventListener('input', (e) => { edited = e.target; }, true);

  function hasDraft() {
    if (edited === document.activeElement && edited?.matches('textarea, input:not([type=checkbox],[type=radio],[type=range]), [contenteditable=true]')) return true;
    if (document.querySelector('input.is-dirty, select.is-dirty, textarea.is-dirty, #cvCurve.is-dirty')) return true;
    if (typeof MV !== 'undefined' && MV.dirty) return true;
    if (typeof MD !== 'undefined' && (MD.mark || MD.editGrp)) return true;
    return edited?.isConnected && edited.closest('[role=dialog],dialog')?.getClientRects().length;
  }

  // Общая точка для автообновления, кнопки и восстановления после сбоя.
  window.mvsReload = function (version) {
    if (navigating) return;
    deferred = true;
    if (hasDraft()) return;
    if (!trainer && !window.dispatchEvent(new Event('mvs-before-refresh', { cancelable: true }))) return;
    if (!trainer && typeof muKeepTab === 'function') muKeepTab(pageVersion);
    navigating = true;
    if (!version || version === pageVersion) {
      location.reload();
      return;
    }
    const url = new URL(location.href);
    url.searchParams.set('v', version);
    location.replace(url.href);
  };

  async function poll() {
    if (polling || navigating) return;
    polling = true;
    clearTimeout(timer);
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), TIMEOUT_MS);
    try {
      const path = trainer ? '/api/trainer/version' : '/api/alive?page=1';
      const r = await fetch(path, { cache: 'no-store', signal: abort.signal });
      const data = r.ok ? await r.json() : null;
      if (data?.app && (deferred || (pageVersion && data.app !== pageVersion))) {
        window.mvsReload(data.app);
        return;
      }
      if (data && data.boot) {
        if (boot && data.boot !== boot && data.after_crash && !(typeof MU !== 'undefined' && MU.busy)) {
          window.mvsReload();
          return;
        }
        boot = data.boot;
        dropCameras();
        paint(data.crash);
      }
    } catch (e) {
      if (boot) keepCameras();
    } finally {
      clearTimeout(timeout);
      polling = false;
      if (!navigating) timer = setTimeout(poll, POLL_MS);
    }
  }

  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
  window.addEventListener('pageshow', (e) => { if (e.persisted) { navigating = false; poll(); } });
  poll();
})();
