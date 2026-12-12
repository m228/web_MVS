// Заслон тренажёра: подключается на странице урока ПЕРВЫМ скриптом.
// Наружу уходят только запросы /api/trainer/ и файлы /static/. Всё, чего нет в таблице ниже, на сервер не отправляется:
// чтение получает пустой ответ, запись — отказ. Настройки браузера пишутся в память и пропадают вместе со страницей, кроме темы: её выбор сохраняется.
(() => {
  const realFetch = window.fetch.bind(window);
  const realStore = window.localStorage;
  const openedAt = Date.now();

  const memory = new Map();
  try { Object.keys(realStore).filter((k) => /theme/i.test(k)).forEach((k) => memory.set(k, realStore.getItem(k))); } catch (e) { /* без темы */ }
  // урок «Микроскоп»: на тренде для начала минимум линий (мука, СВ, стадия), остальные включает ученик; ключи те же, что читает страница (02-cv.js)
  if (new URLSearchParams(location.search).get('lesson') === 'micro') {
    memory.set('microCvTrendSeries7', JSON.stringify(['fines_avg', 'sv', 'stage']));
    memory.set('microCvFlatSeen', '1');
  }
  const store = {
    getItem: (k) => (memory.has(String(k)) ? memory.get(String(k)) : null),
    // тема переживает урок: выбранная в уроке остаётся и в меню тренажёра, и в приложении
    setItem: (k, v) => { memory.set(String(k), String(v)); if (/theme/i.test(k)) { try { realStore.setItem(k, String(v)); } catch (e) { /* без темы */ } } },
    removeItem: (k) => { memory.delete(String(k)); if (/theme/i.test(k)) { try { realStore.removeItem(k); } catch (e) { /* без темы */ } } },
    clear: () => memory.clear(),
    key: (i) => [...memory.keys()][i] || null,
    get length() { return memory.size; },
  };
  Object.defineProperty(window, 'localStorage', { configurable: true, get: () => store });

  const lesson = new URLSearchParams(location.search).get('lesson') || 'zone';
  // каждый заход на урок начинается с чистого учебного движка; запросы КЗ ждут, пока он поднимется
  // урок «Микроскоп» без учебной камеры: страница спрашивает учебную варку из набора (сервер переводит адреса, см. trainer_micro.py)
  const MICRO = lesson === 'micro' || lesson === 'microtour' || lesson === 'exam';
  const MICRO_GET = /^\/api\/(cv\/(last|prev|samples|result|probe_sieve|thumb|overlay|objects|trend|trend\/days|boils|report|others\/report|health|settings|fracture\/settings|recompute_state|model|model_check|anomaly\/live)|micro\/telemetry|camera\/stream)$/;
  const ready = MICRO ? Promise.resolve({ ok: true, run: 'micro' })
    : realFetch('/api/trainer/start?lesson=' + encodeURIComponent(lesson === 'tour' ? 'zone' : lesson), { method: 'POST' })
    .then(async (r) => { const j = await r.json().catch(() => ({})); return r.ok && !j.error ? { ok: true, run: j.run } : { ok: false, error: j.error || 'HTTP ' + r.status }; })
    .catch((e) => ({ ok: false, error: String(e) }));

  const json = (body, status) => new Response(JSON.stringify(body), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
  // валы: расчёты пар, автоподгонка и превью цвета палки идут на учебный движок так же, как обычные запросы КЗ
  const MOTION = ['health', 'config', 'state', 'plc', 'camera_state', 'snapshot', 'history', 'stats', 'visibility', 'clarity_sample', 'window_sample',
    'shafts_live', 'shafts_history', 'shafts_stats', 'shafts_calibrate', 'autocal', 'autocal/cancel', 'autocal/apply', 'rod_mask', 'rod_pick'];
  const SHAFTS = lesson === 'shafts' || lesson === 'shafts2' || lesson === 'examkz';            // у урока про валы две учебные камеры: нижняя и верхняя
  const CAMS = SHAFTS ? [['rtsp_train', 'Нижняя камера'], ['rtsp_train_up', 'Верхняя камера']] : [['rtsp_train', 'Учебная камера']];
  const FAKE = {
    // у каждой камеры свой адрес: страница считает камеры с одним адресом одной и той же
    '/api/rtsp/saved': () => ({ items: CAMS.map(([serial, label], i) => ({ url: 'training://lesson' + (i ? '/' + serial : ''), label, serial, autostart: true })) }),
    '/api/multi/config': () => ({ autostart: true, layout: { layout: CAMS.length, tiles: CAMS.map((c) => c[0]) } }),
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
        const search = p === '/api/rtsp/preview' ? url.search.replace('serial_number=', 'camera=') : url.search;     // кадр плитки: какая камера — по серийнику
        return realFetch('/api/trainer/motion/' + m + search, send);
      }
      if (FAKE[p]) return json(FAKE[p]());
    } else if (url.protocol === 'blob:' || url.protocol === 'data:') {
      return realFetch(input, opts);
    }
    return method === 'GET' ? json({}) : json({ error: 'тренажёр: это действие выключено' }, 403);
  }
  window.fetch = route;
  // картинка-превью цвета палки грузится тегом img, мимо fetch: адрес переводим на учебную ветку (обычный /api/ страница тренажёра не пускает)
  const imgSrc = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  if (imgSrc && imgSrc.set) {
    Object.defineProperty(HTMLImageElement.prototype, 'src', {
      configurable: true, enumerable: imgSrc.enumerable, get: imgSrc.get,
      set(v) { imgSrc.set.call(this, typeof v === 'string' && v.startsWith('/api/motion/rod_mask?') ? v.replace('/api/motion/', '/api/trainer/motion/') : v); },
    });
  }

  const xhrOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function open(method, url, ...rest) {
    if (!new URL(url, location.href).pathname.startsWith('/api/trainer/')) throw new Error('тренажёр: это действие выключено');
    return xhrOpen.call(this, method, url, ...rest);
  };
  if (navigator.sendBeacon) navigator.sendBeacon = () => false;

  window.TRAINER = { lesson, ready, realFetch, realStore };
  document.documentElement.classList.add('is-trainer');
})();
