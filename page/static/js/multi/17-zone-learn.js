// ---------- КЗ: обучение порогов зоны «стоит / движется» ----------
// Оператор держит зону в покое и жмёт «стоит ▶», потом в движении — «движется ▶». Пока идёт запись, складываем значения зоны из
// опроса /api/motion/state (сглаженные diff и flow — ровно то, что сравнивается с порогами), по двум наборам считаем on/off и запас.
// Применяет человек кнопкой: одно кривое обучение не должно молча сломать выход в ПЛК. Сервис движения ничего об обучении не знает.
const MD_LEARN_DURS = [[30, '30 с'], [60, '1 мин'], [120, '2 мин']];
const MD_LEARN_MIN = 8;          // меньше значений в наборе — камера молчала, считать не по чему
const MD_LEARN_WEAK = 1.5;       // запас ниже — «почти не различить» (применить можно, решение Макса)
const MD_LEARN_GOOD = 3;         // запас выше — «годится»
const MD_LEARN_BETTER = 1.3;     // другая метрика разделяет во столько раз лучше — подсказываем переключиться
const MD_LEARN_PH = { still: 'стоит', move: 'движется' };
const MDL = { dur: 30, z: {} };  // z: «камера-зона» → { phase, until, lastTs, still: {diff, flow}, move: {diff, flow} }

// перцентиль p (0–100) с линейной интерполяцией
function mdPct(arr, p) {
  const s = arr.slice().sort((a, b) => a - b);
  if (!s.length) return 0;
  const x = (s.length - 1) * p / 100, i = Math.floor(x), f = x - i;
  return i + 1 < s.length ? s[i] + (s[i + 1] - s[i]) * f : s[i];
}

// знаков после запятой для порога: по величине (12.3 / 4.07 / 0.635), но не грубее десятой доли зазора «стоит — движется»,
// иначе при узком зазоре округление выносит on за сигнал и зона не включится никогда
function mdLearnDigits(v, gap) {
  const byV = v >= 10 ? 1 : v >= 1 ? 2 : 3;
  return Math.min(4, Math.max(byV, Math.ceil(-Math.log10(Math.max(gap, 1e-9) / 10))));
}
const mdLearnRound = (v, d) => Math.round(v * 10 ** d) / 10 ** d;

// Шум = p95 «стоит», сигнал = p10 «движется». off чуть выше шума (четверть зазора), on — посередине.
// null — данных мало; ok=false — движение не выше покоя (перепутаны кнопки или зона не видит движения), пороги не посчитать.
function mdLearnCalc(still, move) {
  if (!still || !move || still.length < MD_LEARN_MIN || move.length < MD_LEARN_MIN) return null;
  const noise = mdPct(still, 95), sig = mdPct(move, 10);
  const ratio = sig / Math.max(noise, 1e-6);
  if (!(sig > noise)) return { noise, sig, ratio, ok: false };
  const gap = sig - noise, d = mdLearnDigits(sig, gap);
  const off = mdLearnRound(noise + 0.25 * gap, d);
  let on = mdLearnRound(noise + 0.5 * gap, d);
  if (on <= off) on = mdLearnRound(off + 10 ** -d, d);
  return { noise, sig, ratio, on, off, ok: true, grade: ratio < MD_LEARN_WEAK ? 'bad' : ratio < MD_LEARN_GOOD ? 'weak' : 'good' };
}

const mdLearnSet = () => ({ diff: [], flow: [] });
function mdLearnGet(k) {
  if (!MDL.z[k]) MDL.z[k] = { phase: null, until: 0, lastTs: 0, still: null, move: null };
  return MDL.z[k];
}

// строка «обучить» и место под результат — внутри блока «Движение» раскрытой строки зоны
function mdLearnHtml(cam, z, a) {
  const k = cam.id + '-' + z.id, L = MDL.z[k];
  const btn = (ph) => {
    const rec = L && L.phase === ph;
    return `<button type="button" class="btn-secondary md-lbtn${rec ? ' is-rec' : ''}${mdLearnDone(L, ph) ? ' is-done' : ''}" ${a} data-f="l${ph}" id="md-lb-${ph}-${escapeHtml(k)}"` +
      ` title="${rec ? 'Остановить запись' : `Записать, как зона выглядит, когда ${MD_LEARN_PH[ph] === 'стоит' ? 'всё стоит' : 'идёт движение'}. Держите это состояние, пока идёт отсчёт`}">${mdLearnBtnText(L, ph)}</button>`;
  };
  return `<div class="md-zone__row md-learn"><span class="md-lbl" title="Автоподбор порогов: запишите покой и движение, программа посчитает on/off и покажет, насколько уверенно зона их различает. Порядок записи любой">обучить</span>` +
    `${btn('still')}${btn('move')}<select ${a} data-f="ldur" title="Сколько записывать каждое состояние">${mdSel(MD_LEARN_DURS, MDL.dur)}</select></div>` +
    `<div class="md-learn__res" id="md-lr-${escapeHtml(k)}">${mdLearnResHtml(cam, z, a)}</div>`;
}

// запись состояния есть и годится для расчёта (✓ на кнопке)
const mdLearnDone = (L, ph) => !!(L && L.phase !== ph && L[ph] && L[ph].diff.length >= MD_LEARN_MIN);

function mdLearnBtnText(L, ph) {
  if (L && L.phase === ph) return '■ ' + Math.max(0, Math.ceil((L.until - Date.now()) / 1000)) + ' с';
  return (mdLearnDone(L, ph) ? '✓ ' : '') + MD_LEARN_PH[ph] + ' ▶';
}

const mdLearnFmt = (v) => (v >= 10 ? v.toFixed(1) : v >= 1 ? v.toFixed(2) : v.toFixed(3)).replace('.', ',');
const mdLearnNum = (v) => String(v).replace('.', ',');     // порог — как посчитан, без потери знаков
const mdLearnX = (r) => (r > 99 ? '> 99' : r.toFixed(1).replace('.', ','));

function mdLearnResHtml(cam, z, a) {
  const L = MDL.z[cam.id + '-' + z.id];
  if (!L || (!L.still && !L.move)) return '';
  if (L.phase) return `<span class="md-learn__msg">идёт запись «${MD_LEARN_PH[L.phase]}»: значений ${L[L.phase].diff.length}…</span>`;
  const reset = `<button type="button" class="btn-secondary md-x md-learn__reset" ${a} data-f="lreset" title="Забыть записи и начать заново">сбросить</button>`;
  const few = ['still', 'move'].find((ph) => L[ph] && L[ph].diff.length < MD_LEARN_MIN);
  if (few) {
    return `<span class="md-learn__msg md-learn--bad">«${MD_LEARN_PH[few]}»: записано всего ${L[few].diff.length} значений (нужно ≥ ${MD_LEARN_MIN}) — камера молчала, поток битый или панель была закрыта. Запишите ещё раз.</span>`;
  }
  const miss = ['still', 'move'].filter((ph) => !L[ph]);
  if (miss.length) return `<span class="md-learn__msg">записано «${MD_LEARN_PH[miss[0] === 'still' ? 'move' : 'still']}». Теперь запишите «${MD_LEARN_PH[miss[0]]}».</span>`;
  const m = z.metric, r = mdLearnCalc(L.still[m], L.move[m]);     // не null: недобор значений отсеян выше
  if (!r.ok) {
    return `<span class="md-learn__msg md-learn--bad">${m}: в «движется» значение не выше, чем в «стоит» (${mdLearnFmt(r.sig)} против ${mdLearnFmt(r.noise)}). Перепутаны записи или зона не видит движения: сдвиньте или увеличьте её.</span>${reset}`;
  }
  const word = { good: 'годится', weak: 'слабо: возможны ложные срабатывания', bad: 'почти не различить: сдвиньте или увеличьте зону, проверьте свет' }[r.grade];
  const same = z.on === r.on && z.off === r.off;
  let html = `<div class="md-learn__line md-learn--${r.grade}"><span><b>${m}</b>: стоит ≤ ${mdLearnFmt(r.noise)} · движется ≥ ${mdLearnFmt(r.sig)} · запас ×${mdLearnX(r.ratio)} — ${word}</span></div>` +
    `<div class="md-learn__line">` + (same
      ? `<span class="md-learn--good">✓ пороги стоят: ▲ ${mdLearnNum(r.on)}, ▼ ${mdLearnNum(r.off)}</span>`
      : `<span>порог ▲ ${mdLearnNum(z.on)} → <b>${mdLearnNum(r.on)}</b>, ▼ ${mdLearnNum(z.off)} → <b>${mdLearnNum(r.off)}</b></span>` +
        `<button type="button" class="btn-primary md-learn__apply" ${a} data-f="lapply" title="Поставить эти пороги зоне">Применить</button>`) + `${reset}</div>`;
  const o = m === 'diff' ? 'flow' : 'diff';
  const ro = Math.max(...L.move[o], 0) > 0 ? mdLearnCalc(L.still[o], L.move[o]) : null;     // flow у зоны не считается — одни нули, не сравниваем
  if (ro && ro.ok && ro.ratio >= MD_LEARN_WEAK && ro.ratio > r.ratio * MD_LEARN_BETTER) {
    html += `<div class="md-learn__line md-learn__hint"><span>${o} разделяет лучше: запас ×${mdLearnX(ro.ratio)} против ×${mdLearnX(r.ratio)}</span>` +
      `<button type="button" class="btn-secondary md-learn__apply" ${a} data-f="lmetric" title="Переключить зону на ${o} с порогами ▲ ${mdLearnNum(ro.on)} / ▼ ${mdLearnNum(ro.off)}">перейти на ${o}</button></div>`;
  }
  return html;
}

// кнопки и список строки «обучить»; true — поле обучения (обработано здесь)
function mdOnLearn(t, cam, z) {
  const f = t.dataset.f;
  if (!['lstill', 'lmove', 'ldur', 'lapply', 'lmetric', 'lreset'].includes(f)) return false;
  const k = cam.id + '-' + z.id, L = mdLearnGet(k);
  if (f === 'ldur') { MDL.dur = Number(t.value) || 30; return true; }
  if (f === 'lreset') { delete MDL.z[k]; mdLearnRepaint(cam, z); return true; }
  if (f === 'lstill' || f === 'lmove') {
    const ph = f.slice(1);
    if (L.phase === ph) { L.phase = null; mdLearnRepaint(cam, z); return true; }   // повторное нажатие — стоп, что успели — оставляем
    L.phase = ph;
    L.until = Date.now() + MDL.dur * 1000;
    L.lastTs = 0;
    L[ph] = mdLearnSet();
    mdLearnRepaint(cam, z);
    return true;
  }
  if (!L.still || !L.move) return true;
  const m = f === 'lmetric' ? (z.metric === 'diff' ? 'flow' : 'diff') : z.metric;
  const r = mdLearnCalc(L.still[m], L.move[m]);
  if (!r || !r.ok) return true;
  mdEdit(() => { z.metric = m; z.on = r.on; z.off = r.off; }, true);
  return true;
}

// перерисовать кнопки и результат одной зоны, не трогая остальную панель
function mdLearnRepaint(cam, z) {
  const k = cam.id + '-' + z.id, L = MDL.z[k];
  ['still', 'move'].forEach((ph) => {
    const b = mdEl('md-lb-' + ph + '-' + k);
    if (!b) return;
    b.textContent = mdLearnBtnText(L, ph);
    b.classList.toggle('is-rec', !!(L && L.phase === ph));
    b.classList.toggle('is-done', mdLearnDone(L, ph));
  });
  const res = mdEl('md-lr-' + k);
  if (res) res.innerHTML = mdLearnResHtml(cam, z, `data-md="z" data-cam="${escapeHtml(cam.id)}" data-i="${cam.zones.indexOf(z)}"`);
}

// каждый опрос состояния: идёт запись — берём новое значение зоны (только кадры в норме и только новые: опрос чаще кадров)
function mdLearnTick(cam, res) {
  Object.keys(MDL.z).forEach((k) => {
    const L = MDL.z[k];
    if (!L.phase || k.indexOf(cam.id + '-') !== 0) return;
    const z = cam.zones.find((q) => cam.id + '-' + q.id === k);
    if (!z) { delete MDL.z[k]; return; }
    const zl = res && res.alive && !res.corrupt ? (res.zones || []).find((q) => q.id === z.id) : null;
    if (zl && res.ts && res.ts !== L.lastTs) {
      L.lastTs = res.ts;
      L[L.phase].diff.push(Number(zl.diff) || 0);
      L[L.phase].flow.push(Number(zl.flow) || 0);
    }
    if (Date.now() >= L.until) L.phase = null;
    mdLearnRepaint(cam, z);
  });
}

// Временный фон существует только в этом окне и в записи сервиса, без зоны в конфиге.
const bgTargets = cam => (cam?.zones || []).filter(z => z.enabled !== false && z.type === 'motion'
  && z.motion !== false && z.metric === 'flow' && !z.invert);

// Запись ведёт Motion. Вкладка хранит диалог и результат отдельно для каждой камеры.
const flowSessions = new Map();
function paintFlowStatus(cam) {
  const hint = mdEl('mdFlowStatus');
  if (!hint) return;
  const job = flowSessions.get(cam?.id);
  if (job && !job.dialog.open && !job.valid()) { job.dispose(); return; }
  const label = job?.label || '';
  if (hint.textContent !== label) hint.textContent = label;
  hint.className = job?.kind || '';
}

async function openFlowLearning() {
  const { cam } = mdCamera();
  const zones = bgTargets(cam);
  if (!MV.canLearnFlow || !cam?.enabled || !zones.length || mvReadOnly() || MV.dirty || mdEl('flowDialog')) return;
  const signature = c => JSON.stringify([c?.id, c?.url, c?.enabled, c?.frame_size, c?.frame_gap, c?.proc_fps, bgTargets(c)]);
  const previous = flowSessions.get(cam.id);
  if (previous?.valid()) {
    document.body.appendChild(previous.dialog);
    previous.dialog.showModal();
    return;
  }
  previous?.dispose();
  const initial = signature(cam);
  const dlg = document.createElement('dialog');
  dlg.id = 'flowDialog';
  dlg.className = 'network-modal__card motion-mark__card mk-card';
  dlg.setAttribute('aria-labelledby', 'flowTitle');
  dlg.innerHTML = `
    <div class="network-modal__header">
      <div class="network-modal__title-group"><h2 id="flowTitle">Обучить без остановки</h2>
      <span class="network-modal__serial">${escapeHtml(cam.name || cam.id)} · Flow</span></div>
      <button type="button" class="modal-close-btn" data-close aria-label="Закрыть">×</button>
    </div>
    <div class="network-modal__body mk-body">
      <div class="mk-side">
        <b>1. Отметьте неподвижный фон</b>
        <span>Выберите стойку или основание рядом с механизмами. Для прямоугольника укажите два противоположных угла.</span>
        <div class="md-zone__row"><select aria-label="Форма фона" data-shape><option value="rect">Прямоугольник</option><option value="poly">Полигон</option></select>
          <button class="btn-secondary" data-undo>Назад</button><button class="btn-secondary" data-clear>Очистить</button></div>
        <b>2. Выберите вращающиеся зоны</b>
        ${zones.map((z,i) => `<label class="flow-choice"><input type="checkbox" checked value="${i}">${escapeHtml(z.name || z.id)}</label>`).join('')}
        <div class="md-zone__row"><select data-duration aria-label="Время обучения">${mdSel(MD_LEARN_DURS,60)}</select>
          <button class="btn-primary" data-start disabled>Обучить</button></div>
        <span role="status" data-info>Получаю кадр…</span>
        <div data-results></div>
        <button class="btn-primary" data-apply hidden>Применить пороги</button>
      </div>
      <div class="mk-main"><div class="flow-stage"><img alt="Кадр камеры"><svg viewBox="0 0 1 1"></svg></div>
        <div class="flow-key"><b>■ Фон</b>　<span>■ Выбранные зоны</span>　Кадр разметки</div>
      </div>
    </div>`;
  document.body.appendChild(dlg);
  const get = s => dlg.querySelector(s);
  const svg = get('svg'), img = get('img'), start = get('[data-start]'), info = get('[data-info]');
  const shape = get('[data-shape]'), apply = get('[data-apply]'), results = get('[data-results]');
  const chosen = () => [...dlg.querySelectorAll('input:checked')].map(e => zones[+e.value]);
  const points = [], size = [];
  let token = '', timer, proposal, url, retryUntil;
  const request = (action, data={}) => mvJson('/api/motion/learn_flow?camera=' + encodeURIComponent(cam.id), {action, token, ...data});
  function stop() {
    clearTimeout(timer);
    if (token) request('cancel');
    token = '';
  }
  const valid = () => !mvReadOnly() && signature(mvCam(cam.id)) === initial;
  const job = {dialog: dlg, valid, dispose, label: '', kind: ''};
  function status(label, kind = '') {
    job.label = label;
    job.kind = kind;
    if (label) flowSessions.set(cam.id, job);
    else if (flowSessions.get(cam.id) === job) flowSessions.delete(cam.id);
    if (mdCamera().cam?.id === cam.id) paintFlowStatus(cam);
  }
  const roleChanged = () => { if (mvReadOnly()) dispose(); };
  window.addEventListener('mvs-role', roleChanged);
  function dispose() {
    stop();
    status('');
    dlg.onclose = null;
    if (dlg.open) dlg.close();
    window.removeEventListener('mvs-role', roleChanged);
    if (url) URL.revokeObjectURL(url);
    dlg.remove();
  }
  dlg.onclose = () => {
    if (!job.label || !valid()) { dispose(); return; }
    // Снять окно с экрана, сохранив кадр, выбор зон и текущий опрос.
    dlg.remove();
    dlg.inert = false;
    delete dlg.dataset.closing;
  };
  function close() {
    if (!dlg.open || dlg.dataset.closing) return;
    dlg.dataset.closing = '1';
    dlg.inert = true;
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) dlg.close();
    else dlg.animate([{opacity:1},{opacity:0}],{duration:130}).finished.then(() => dlg.close());
  }
  dlg.oncancel = e => { e.preventDefault(); close(); };
  get('[data-close]').onclick = close;
  dlg.showModal();
  function controls() {
    dlg.querySelectorAll('select,input,[data-clear],[data-undo]').forEach(e => e.disabled = !!token);
    start.textContent = token ? 'Отменить' : 'Обучить';
    start.disabled = !token && (!mkContour(shape.value,points) || !chosen().length);
  }
  function draw() {
    status('');
    controls();
    apply.hidden = true;
    results.replaceChildren();
    if (!size.length) return;
    const poly = mkContour(shape.value,points);
    const fs = cam.frame_size || size;
    const selected = chosen();
    const paths = zones.map(z => {
      const pts = z.points.map(([x,y]) => [x*size[0]/fs[0],y*size[1]/fs[1]]);
      const color = selected.includes(z) ? '#31d898' : '#9ca5b0';
      return `<polygon points="${pts.join(' ')}" fill="${color}" stroke="${color}"/>`;
    });
    if (points.length) paths.push(`<${poly?'polygon':'polyline'} points="${(poly||points).join(' ')}" fill="#48caff" stroke="#48caff"/>`);
    svg.innerHTML = paths.join('') + points.map(([x,y]) => `<circle cx="${x}" cy="${y}" r="${size[0]/180}" fill="#48caff"/>`).join('');
    info.textContent = !chosen().length ? 'Выберите хотя бы одну зону.' : !poly ?
      (shape.value === 'rect' ? 'Укажите два угла фона.' : 'Обведите фон по точкам. Минимум три, контур замкнётся сам.') :
      'Фон выделен. Во время записи все выбранные механизмы должны двигаться.';
  }
  svg.onclick = e => {
    if (token || !size.length || points.length >= 64) return;
    if (shape.value === 'rect' && points.length === 2) points.length = 0;
    const r = svg.getBoundingClientRect();
    points.push([Math.round((e.clientX-r.left)*size[0]/r.width),Math.round((e.clientY-r.top)*size[1]/r.height)]);
    draw();
  };
  get('[data-undo]').onclick = () => { points.pop(); draw(); };
  get('[data-clear]').onclick = shape.onchange = () => { points.length = 0; draw(); };
  dlg.querySelectorAll('input,[data-duration]').forEach(e => e.onchange = draw);
  const current = () => MV.online && MV.canLearnFlow && !mvReadOnly() && !MV.dirty && signature(mdCamera().cam) === initial;
  function show(samples) {
    proposal = [];
    let safe = true;
    for (const z of chosen()) {
      const s = samples.find(v => v.id === z.id);
      const r = s && mdLearnCalc(s.bg, s.move);
      const ok = r?.ok && r.grade === 'good' && r.off < r.on && Math.max(...s.bg) < r.off && Math.min(...s.move) > r.on;
      safe = safe && !!ok;
      const line = document.createElement('div');
      line.className = 'flow-row ' + (ok ? 'md-learn--good' : 'md-learn--bad');
      line.innerHTML = `<b>${escapeHtml(z.name || z.id)}</b> · ${ok ? 'запас ×'+mdLearnX(r.ratio) : 'недостаточно данных или запаса'}` +
        (r ? `<br>Макс. фона ${mdLearnFmt(Math.max(...s.bg))} · мин. движения ${mdLearnFmt(Math.min(...s.move))}` : '') +
        (ok ? `<br>▼ OFF ${mdLearnNum(z.off)} → <b>${mdLearnNum(r.off)}</b>　▲ ON ${mdLearnNum(z.on)} → <b>${mdLearnNum(r.on)}</b>` : '');
      results.appendChild(line);
      if (ok) proposal.push({id:z.id, on:r.on, off:r.off});
    }
    info.textContent = safe ? 'Проверьте пороги. Фон только оценивает шум. Подтвердите остановку при первой возможности.' :
      'Пороги не применены. Измените фон или выбор зон и повторите запись.';
    apply.hidden = !safe;
    status(safe ? '✓ Готово' : '⚠ Повторить', safe ? 'done' : 'bad');
  }
  async function poll(id, action, data) {
    const r = await request(action,data);
    if (token !== id) return;
    if (!valid()) {
      if (!dlg.open) { dispose(); return; }
      stop();
      status('');
      controls();
      info.textContent = 'Настройки камеры изменились. Откройте обучение заново.';
      return;
    }
    if ((r?.transportError || String(r?.error).startsWith('сервис движения не отвечает')) && Date.now() < retryUntil) {
      status('Нет связи', 'bad');
      info.textContent = 'Нет связи. Проверяю запись…';
      timer = setTimeout(() => poll(id,'status'), 1500);
      return;
    }
    if (!r || r.error || r.detail || !Number.isFinite(r.left)) {
      status('⚠ Повторить', 'bad');
      stop();
      controls();
      info.textContent = r?.error || r?.detail || 'Камера или настройки изменились. Откройте обучение заново.';
    } else if (r.samples) {
      stop();
      controls();
      show(r.samples);
    } else {
      status(`${Math.ceil(r.left)} с`);
      info.textContent = `Осталось ${job.label} · замеров ${r.count}. Можно закрыть окно.`;
      timer = setTimeout(() => poll(id,'status'), 800);
    }
  }
  start.onclick = () => {
    if (token) { stop(); draw(); return; }
    if (!current()) { info.textContent = 'Настройки изменились. Откройте обучение заново.'; return; }
    draw();
    token = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
    controls();
    retryUntil = Date.now() + (+get('[data-duration]').value + 30) * 1000;
    status('Запуск…');
    poll(token,'start',{size, points:mkContour(shape.value,points), duration:+get('[data-duration]').value, zones:chosen().map(z=>z.id)});
  };
  apply.onclick = () => {
    if (!current()) { status(''); apply.hidden = true; info.textContent = 'Настройки изменились. Повторите обучение.'; return; }
    status('');
    const now = mdCamera().cam;
    mdEdit(() => {
      for (const {id,on,off} of proposal) Object.assign(now.zones.find(z=>z.id===id),{on,off});
    }, true);
    close();
  };
  try {
    const res = await fetch('/api/motion/snapshot?camera='+encodeURIComponent(cam.id)+'&w=1280&t='+Date.now());
    if (!res.ok) throw Error();
    const blob = await res.blob();
    if (!dlg.open) return;
    img.src = url = URL.createObjectURL(blob);
    await img.decode();
    const w = +res.headers.get('X-Frame-W'), h = +res.headers.get('X-Frame-H');
    if (!w || !h) throw Error();
    size.push(w,h);
    svg.setAttribute('viewBox', '0 0 '+w+' '+h);
    svg.setAttribute('preserveAspectRatio','none');
    draw();
  } catch { info.textContent = 'Нет кадра. Проверьте камеру и откройте окно заново.'; }
}
