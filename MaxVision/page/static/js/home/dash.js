// static/js/home/dash.js — блоки главной на данных программы. Список GigE-камер, автозапуск, обновление и галочку
// микроскопа ведёт index.js; здесь всё остальное. Каждый опрос ждёт ответа предыдущего и стоит, пока вкладка скрыта.
(() => {
  const $ = (id) => document.getElementById(id);
  if (!$('dTime')) return;
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (v, d = 0) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d).replace('.', ',') : '—');

  async function get(url) {
    const control = new AbortController();
    const timer = setTimeout(() => control.abort(), 8000);
    try {
      const response = await fetch(url, { cache: 'no-store', signal: control.signal });
      return response.ok ? await response.json() : null;
    } catch (error) {
      return null;                                   // блок покажет «нет связи», следующий опрос повторит
    } finally {
      clearTimeout(timer);
    }
  }

  function every(ms, task) {
    const run = async () => {
      let ok = !document.hidden;                     // вкладка открыта в фоне — не ждать полминуты после её показа
      if (ok) {
        try { ok = await task(); } catch (error) { window.AppLog?.debug('home', 'Блок главной не обновился', { error: error.message }); }
      }
      setTimeout(run, ok === false ? Math.min(ms, 4000) : ms);   // нет ответа (приложение только поднялось) — переспросить скорее
    };
    run();
  }

  function pill(el, state, text) {
    el.className = 'd-pill ' + state;                // ok | bad | '' (серый)
    el.innerHTML = '<u></u>' + esc(text);
  }

  function ago(seconds) {
    if (seconds < 90) return 'только что';
    if (seconds < 3600) return Math.round(seconds / 60) + ' мин назад';
    if (seconds < 86400) return Math.round(seconds / 3600) + ' ч назад';
    return Math.round(seconds / 86400) + ' дн назад';
  }

  // ── часы ──
  const pad = (n) => String(n).padStart(2, '0');
  const tick = () => {
    const d = new Date();
    $('dTime').textContent = pad(d.getHours()) + ':' + pad(d.getMinutes());
    $('dSec').textContent = pad(d.getSeconds());
    $('dDate').textContent = d.toLocaleDateString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' });
  };
  tick(); setInterval(tick, 1000);

  // ── камеры: GigE приносит index.js, RTSP — база программы ──
  let gige = 0, rtsp = 0;
  function donut() {
    const total = gige + rtsp, a = total ? gige / total * 100 : 0, b = total ? rtsp / total * 100 : 0;
    $('dCamTotal').textContent = total;
    $('dCamRtsp').textContent = rtsp;
    $('dSegGige').setAttribute('stroke-dasharray', `${Math.max(0, a - (b ? 2 : 0))} 100`);
    $('dSegRtsp').setAttribute('stroke-dasharray', `${Math.max(0, b - (a ? 2 : 0))} 100`);
    $('dSegRtsp').setAttribute('stroke-dashoffset', -a);
  }
  document.addEventListener('mv-cams', (e) => { gige = e.detail; donut(); });

  async function loadRtsp() {
    const data = await get('/api/rtsp/saved');
    if (!data) return false;
    const items = data.items || [];
    rtsp = items.length;
    donut();
    // адрес с паролем на главную не выводим — только название и IP
    $('dRtspRows').innerHTML = items.map((c) => `<tr><td><u class="idle"></u><b>${esc(c.label || c.ip || 'RTSP')}</b> <span class="d-tag r">RTSP</span>
      <small>${esc(c.ip || '')}</small></td><td><div class="d-acts"><a class="d-open" href="/multi">Открыть</a></div></td></tr>`).join('');
  }
  every(30000, loadRtsp);
  $('refreshCamsBtn').addEventListener('click', loadRtsp);

  // ── нагрузка ──
  const history = [];
  every(3000, async () => {
    const data = await get('/api/host/load');
    const set = (gauge, value, el) => {
      $(gauge).style.strokeDasharray = `${value ?? 0} 100`;
      $(el).textContent = value == null ? '—' : Math.round(value) + '%';
    };
    set('gCpu', data?.cpu?.total, 'vCpu');
    set('gGpu', data?.gpu?.total, 'vGpu');
    const links = (data?.adapters || []).filter((a) => a.camera_link && a.rx_mbps != null);
    $('vNet').textContent = links.length ? Math.round(links.reduce((s, a) => s + a.rx_mbps, 0)) : '—';
    $('dCamLive').textContent = data?.streams?.cameras ?? '—';
    if (data?.cpu) { history.push(data.cpu.total); if (history.length > 40) history.shift(); }
    if (history.length > 1) {
      const pts = history.map((v, i) => `${(i * 300 / (history.length - 1)).toFixed(1)},${(59 - v * 0.57).toFixed(1)}`);
      $('sparkLine').setAttribute('d', 'M' + pts.join('L'));
      $('sparkArea').setAttribute('d', 'M0,60L' + pts.join('L') + 'L300,60Z');
    }
  });

  // ── мониторинг: тревоги, отправка, запуски, диск ──
  every(30000, async () => {
    const data = await get('/api/sysmon/state');
    if (!data || data.error) {
      pill($('dSend'), '', 'нет данных');
      $('dAlertTitle').textContent = 'Мониторинг не запущен';
      $('dAlertNote').textContent = data?.error || '';
      return false;
    }
    const send = data.send || {};
    if (!send.configured || data.config?.enabled === false) pill($('dSend'), '', 'отправка выключена');
    else if (send.ok === false) pill($('dSend'), 'bad', 'сервер не отвечает');
    else if (send.ok) pill($('dSend'), 'ok', 'сервер на связи');
    else pill($('dSend'), '', 'ещё не отправлялось');
    const alerts = Object.values(data.alerts || {});
    $('dCalm').classList.toggle('is-alert', alerts.length > 0);
    $('dAlertTitle').textContent = alerts.length ? `Тревог: ${alerts.length}` : 'Тревог нет';
    $('dAlertNote').textContent = alerts.length ? alerts.map((a) => a.text).join(' · ')
      : (send.last_ok_t ? 'отправлено ' + ago(Date.now() / 1000 - send.last_ok_t) : '');
    const starts = data.starts || [];
    $('dStarts').innerHTML = starts.slice(0, 3).map((s) => `<li title="${esc(s.text)}"><span>${esc(s.text)}</span>
      <time>${new Date(s.t * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</time></li>`).join('');
    if (starts.length) {
      const up = Math.max(0, Date.now() / 1000 - starts[0].t);
      const [big, small] = up >= 86400 ? [[Math.floor(up / 86400), 'дн'], [Math.floor(up % 86400 / 3600), 'ч']]
        : [[Math.floor(up / 3600), 'ч'], [Math.floor(up % 3600 / 60), 'мин']];
      $('dUptime').innerHTML = `${big[0]} <em>${big[1]}</em> ${small[0]} <em>${small[1]}</em>`;
    }
    const disk = data.snapshot?.disk;
    if (disk) $('dDisk').innerHTML = `${Math.round(disk.free_gb)} <em>ГБ</em>`;
  });

  // ── микроскоп ──
  const micro = $('dMicro');
  every(3000, async () => {
    if (micro.classList.contains('is-off')) return;
    const data = await get('/api/micro/telemetry');
    const plc = data?.plc || {}, values = plc.values || {}, live = !!plc.connected;
    pill($('dPlate'), data?.connection?.connected ? 'ok' : 'bad', 'плата');
    pill($('dPlc'), plc.enabled === false ? '' : live ? 'ok' : 'bad', 'ПЛК');
    const stage = live ? (values.stage ?? data?.fsm?.stage) : data?.fsm?.stage;
    const names = window.StageNames || { titles: {}, substages: {} };
    $('dStage').textContent = stage ? (names.titles[stage] || plc.stage_name || 'стадия ' + stage) : '—';
    const last = Math.max(0, ...Object.keys(names.titles).map(Number));
    $('dStageBar').style.width = stage && last ? Math.min(100, stage / last * 100) + '%' : '0';
    const cook = live ? values.cook_time : null;
    $('dCook').textContent = cook > 0 ? `${Math.floor(cook / 3600)}:${pad(Math.floor(cook / 60) % 60)}:${pad(Math.floor(cook % 60))}` : '—';
    document.querySelectorAll('[data-plc]').forEach((el) => { el.textContent = num(live ? values[el.dataset.plc] : null, +el.dataset.d); });
    document.querySelectorAll('[data-valve]').forEach((el) => {
      const v = live ? values[el.dataset.valve] : null;
      el.hidden = typeof v !== 'number';                         // клапаны читаются не на каждом заводе
      if (el.hidden) return;
      el.querySelector('u').style.width = Math.max(0, Math.min(100, v)) + '%';
      el.querySelector('b').textContent = Math.round(v) + ' %';
    });
  });
  every(15000, async () => {
    if (micro.classList.contains('is-off')) return;
    const health = await get('/api/cv/health');
    pill($('dCv'), !health || !health.enabled ? '' : health.online ? 'ok' : 'bad', 'анализ');
    const sample = (await get('/api/cv/samples?limit=1'))?.samples?.[0];
    if (!sample) return;
    const summary = sample.summary || {}, volume = summary.volume_pct || {};
    const mean = (list) => { const v = list.filter((x) => typeof x === 'number'); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
    const models = ['m1', 'm2', 'm3'];
    $('dProbeSize').textContent = num(mean(models.map((m) => volume.mean_um?.[m])) ?? summary.size_um?.mean, 0);
    $('dProbeFines').textContent = num(mean(models.map((m) => volume[m]?.fines)), 1);
    const t = String(sample.ts).match(/(\d{4})\D?(\d\d)\D?(\d\d)\D?(\d\d)\D?(\d\d)\D?(\d\d)/);
    $('dProbeAge').textContent = t ? 'последняя проба · ' + ago((Date.now() - new Date(t[1], t[2] - 1, t[3], t[4], t[5], t[6])) / 1000) : 'последняя проба';
  });

  // ── версии и сервисы ──
  const SERVICES = [['cv', 'Анализ кристаллов'], ['motion', 'Контроль движения'], ['level', 'Уровень'], ['voice', 'Звуки'], ['video', 'Видео']];
  every(20000, async () => {
    const [parts, ...health] = await Promise.all([get('/api/update/components'), ...SERVICES.map(([key]) => get(`/api/${key}/health`))]);
    const version = await get('/api/version');
    if (version?.version && $('updateCurrent').textContent === '—') $('updateCurrent').textContent = version.version;
    $('dServices').innerHTML = SERVICES.map(([key, title], i) => {
      const part = (parts?.components || []).find((c) => c.key === key), h = health[i];
      const online = !!h?.online, installed = online || !!part?.installed;
      const [cls, state] = online ? ['ok', 'работает'] : !installed ? ['off', 'не установлен']
        : h?.enabled === false ? ['off', 'выключен'] : ['bad', 'не отвечает'];
      const ver = (online && h.service?.version) || part?.version || '—';
      return `<li class="${cls}"><u></u><span>${title}</span><em>${state}</em><b>${esc(ver)}</b></li>`;
    }).join('');
  });

  // ── события ──
  let since = 0;
  every(3000, async () => {
    const data = await get('/api/debug/logs?since_id=' + since);
    if (!data) return;
    since = data.last_id ?? since;
    const list = $('dLog');
    (data.items || []).filter((e) => e.level !== 'debug').slice(-40).forEach((e) => {
      const li = document.createElement('li');
      li.className = e.level === 'warn' || e.level === 'error' ? 'warn' : e.level === 'success' ? 'good' : '';
      li.title = `${e.source}: ${e.message}`;
      li.innerHTML = `<u></u><time>${new Date(e.time).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</time><span></span>`;
      li.querySelector('span').textContent = e.message;
      list.prepend(li);
    });
    while (list.children.length > 40) list.lastChild.remove();
  });
  document.querySelectorAll('.d-chips button').forEach((button) => button.addEventListener('click', () => {
    document.querySelectorAll('.d-chips button').forEach((x) => x.classList.toggle('on', x === button));
    $('dLogCard').classList.toggle('only-warn', button.dataset.f === 'warn');
  }));

  // ── плитки разделов: свечение за мышкой и волна по клику ──
  document.querySelectorAll('.d-tile').forEach((tile) => {
    tile.addEventListener('pointermove', (e) => {
      const r = tile.getBoundingClientRect();
      tile.style.setProperty('--mx', e.clientX - r.left + 'px');
      tile.style.setProperty('--my', e.clientY - r.top + 'px');
    });
    tile.addEventListener('pointerdown', (e) => {
      if (e.target.closest('.d-mini')) return;
      const r = tile.getBoundingClientRect(), wave = document.createElement('span');
      wave.className = 'd-ripple';
      wave.style.left = e.clientX - r.left + 'px'; wave.style.top = e.clientY - r.top + 'px';
      tile.appendChild(wave);
      wave.addEventListener('animationend', () => wave.remove());
    });
  });

  // ── выключатели оформления ──
  const bind = (id, name, tool) => {
    const button = $(id);
    if (!tool || tool.available === false) { button.hidden = true; return; }
    const show = () => { button.textContent = `${name}: ${tool.enabled() ? 'вкл' : 'выкл'}`; };
    button.addEventListener('click', () => { tool.set(!tool.enabled()); show(); });
    show();
  };
  bind('dWebBtn', 'Паутина', window.MvWeb);
  bind('dCursorBtn', 'Своя мышка', window.MvCursor);
})();
