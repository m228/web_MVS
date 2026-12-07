// Заслон тренажёра: подключается на странице урока ПЕРВЫМ скриптом.
// Наружу уходят только запросы /api/trainer/ и файлы /static/. Всё, чего нет в таблице ниже, на сервер не отправляется:
// чтение получает пустой ответ, запись — отказ. Настройки браузера пишутся в память и пропадают вместе со страницей.
(() => {
  const realFetch = window.fetch.bind(window);
  const realStore = window.localStorage;
  const openedAt = Date.now();

  const memory = new Map();
  try { Object.keys(realStore).filter((k) => /theme/i.test(k)).forEach((k) => memory.set(k, realStore.getItem(k))); } catch (e) { /* без темы */ }
  const store = {
    getItem: (k) => (memory.has(String(k)) ? memory.get(String(k)) : null),
    setItem: (k, v) => { memory.set(String(k), String(v)); },
    removeItem: (k) => { memory.delete(String(k)); },
    clear: () => memory.clear(),
    key: (i) => [...memory.keys()][i] || null,
    get length() { return memory.size; },
  };
  Object.defineProperty(window, 'localStorage', { configurable: true, get: () => store });

  const lesson = new URLSearchParams(location.search).get('lesson') || 'zone';
  // каждый заход на урок начинается с чистого учебного движка; запросы КЗ ждут, пока он поднимется
  // урок «Микроскоп» без учебной камеры: страница спрашивает учебную варку из набора (сервер переводит адреса, см. trainer_micro.py)
  const MICRO = lesson === 'micro' || lesson === 'exam';
  const MICRO_GET = /^\/api\/(cv\/(last|prev|samples|result|probe_sieve|thumb|overlay|objects|trend|trend\/days|boils|report|others\/report|health|settings|fracture\/settings|recompute_state|model|model_check|anomaly\/live)|micro\/telemetry|camera\/stream)$/;
  const ready = MICRO ? Promise.resolve({ ok: true, run: 'micro' }) : realFetch('/api/trainer/start?lesson=' + encodeURIComponent(lesson), { method: 'POST' })
    .then(async (r) => { const j = await r.json().catch(() => ({})); return r.ok && !j.error ? { ok: true, run: j.run } : { ok: false, error: j.error || 'HTTP ' + r.status }; })
    .catch((e) => ({ ok: false, error: String(e) }));

  const json = (body, status) => new Response(JSON.stringify(body), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
  const MOTION = ['health', 'config', 'state', 'camera_state', 'snapshot', 'history', 'stats', 'visibility', 'clarity_sample', 'window_sample'];
  const FAKE = {
    '/api/rtsp/saved': () => ({ items: [{ url: 'training://lesson', label: 'Учебная камера', serial: 'rtsp_train', autostart: true }] }),
    '/api/multi/config': () => ({ autostart: true, layout: { layout: 1, tiles: ['rtsp_train'] } }),
    '/api/cams/detailed': () => ({}),
    // без растущего счётчика кадров страница считает поток зависшим и переоткрывает его
    '/api/rtsp/metrics': () => ({ image_number: Math.floor((Date.now() - openedAt) / 200), fps: 4 }),
  };

  async function route(input, opts) {
    const url = new URL(typeof input === 'string' ? input : input.url || String(input), location.href);
    const method = String((opts && opts.method) || (input && input.method) || 'GET').toUpperCase();
    if (url.origin === location.origin) {
      const p = url.pathname;
      if (p.startsWith('/static/') || p.startsWith('/api/trainer/')) return realFetch(input, opts);
      if (MICRO && method === 'GET' && MICRO_GET.test(p)) return realFetch(input, opts);
      const m = p.startsWith('/api/motion/') ? p.slice('/api/motion/'.length) : p === '/api/rtsp/preview' ? 'snapshot' : p === '/api/motion/vision' ? 'config' : '';
      if (MOTION.includes(m)) {
        const st = await ready;
        if (!st.ok) return json({ error: st.error }, 409);
        const send = p === '/api/motion/vision' ? { method: 'GET' } : opts;     // «включить КЗ» в тренажёре уже сделано
        return realFetch('/api/trainer/motion/' + m + url.search, send);
      }
      if (FAKE[p]) return json(FAKE[p]());
    } else if (url.protocol === 'blob:' || url.protocol === 'data:') {
      return realFetch(input, opts);
    }
    return method === 'GET' ? json({}) : json({ error: 'тренажёр: это действие выключено' }, 403);
  }
  window.fetch = route;

  const xhrOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function open(method, url, ...rest) {
    if (!new URL(url, location.href).pathname.startsWith('/api/trainer/')) throw new Error('тренажёр: это действие выключено');
    return xhrOpen.call(this, method, url, ...rest);
  };
  if (navigator.sendBeacon) navigator.sendBeacon = () => false;

  window.TRAINER = { lesson, ready, realFetch, realStore };
  document.documentElement.classList.add('is-trainer');
})();
