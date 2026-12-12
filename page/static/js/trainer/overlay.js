// Оверлей тренажёра: подсветка нужных мест, надпись у зоны, нарисованная мышка, карточка шага, проверка действия.
(() => {
  const T = window.TRAINER;
  const lesson = T && window.TRAINER_LESSONS[T.lesson];
  if (!lesson) return;

  // на странице урока одна камера, и она всегда живая (в обычной работе сохранённая камера открывается кадром раз в 5 с)
  if (typeof RtspApi !== 'undefined') {       // страница КЗ; у урока про микроскоп учебной камеры нет
    RtspApi.buildStreamUrl = (serial) => '/api/trainer/stream?cam=' + encodeURIComponent(serial || 'rtsp_train');      // страница дописывает к адресу «&r=…»
    window.wallOnConnect = (tile) => { tile.stopped = false; tile.view = 'live'; tile.liveSince = Date.now(); return false; };
  }

  if (lesson.exam) document.documentElement.classList.add('tr-exam');       // экзамен: без подсветки, мышки, подсказок и выхода

  const [FW, FH] = lesson.frame || [1, 1];          // размер кадра учебного ролика
  document.documentElement.style.setProperty('--tr-ratio', String(FW / FH));
  if (lesson.aspect) {                    // широкий ролик: ячейка без чёрных полос, чтобы камера и кнопки помещались на экране вместе
    document.documentElement.classList.add('tr-wide');
    document.documentElement.style.setProperty('--tr-aspect', lesson.aspect);
  }
  // fresh — шаг ещё не был выполнен, когда на него пришли: только такой переключается сам (после «Назад» — кнопкой «Далее»)
  const S = { i: -1, passed: new Set(), fresh: true, doneAt: 0, scrollKey: '', clip: '', clipAt: 0, busy: false, dead: '', why: false, example: false, min: false, polls: 0 };
  const PAUSE = 1200;       // сколько видно «✓ выполнено» перед переходом, мс
  // hold — секунд держать выполненный шаг на экране (чтобы успеть прочитать текст и увидеть галочку): у шага или у всего урока; без него PAUSE (или pause, мс)
  const holdMs = (s) => { const h = s.hold !== undefined ? s.hold : lesson.hold; return h > 0 ? h * 1000 : (s.pause || PAUSE); };

  const el = (tag, cls, parent) => { const e = document.createElement(tag); if (cls) e.className = cls; (parent || document.body).appendChild(e); return e; };
  const svg = (cls) => { const e = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); e.setAttribute('class', cls); document.body.appendChild(e); return e; };
  const dim = svg('tr-dim');               // затемнение с окнами: подсвеченных мест может быть несколько
  const live = svg('tr-live');             // контуры зон поверх камеры
  const shape = svg('tr-example');         // пример обводки на кадре разметки
  const tags = el('div', 'tr-tags');       // подписи к подсвеченным местам
  const badges = el('div', 'tr-badges');   // надписи под зонами: словами, что с каждой
  const card = el('section', 'tr-card');
  card.setAttribute('role', 'dialog');
  card.setAttribute('aria-label', 'Тренажёр');
  card.innerHTML = '<header><span class="tr-num"></span><b class="tr-title"></b><span class="tr-ok" title="Шаг выполнен" hidden>✓</span><button type="button" class="tr-ico" data-tr="min" title="Свернуть карточку" aria-label="Свернуть">–</button>' +
    '<button type="button" class="tr-ico" data-tr="exit" title="Закончить урок: учебные настройки сотрутся" aria-label="Закрыть">✕</button></header>' +
    '<div class="tr-body"><p class="tr-text"><span></span><sup class="tr-note-ref" hidden> <a href="#tr-tour-details" aria-label="К пояснению">*</a></sup></p><p class="tr-clip"></p><p class="tr-status" aria-live="polite"></p><div class="tr-extra"></div>' +
    '<footer><button type="button" data-tr="back">Назад</button>' +
    '<button type="button" data-tr="example">Покажи пример</button><span class="tr-sp"></span>' +
    '<button type="button" data-tr="next" class="tr-next">Далее</button></footer></div>';
  const q = (s) => card.querySelector(s);
  const btn = (name) => card.querySelector('[data-tr="' + name + '"]');
  const set = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  const draw = (node, html) => { if (node.dataset.drawn !== html) { node.dataset.drawn = html; node.innerHTML = html; } };   // без перерисовки анимация не сбивается

  const step = () => lesson.steps[S.i];
  const ctx = () => ({ sinceClip: S.clipAt ? (Date.now() - S.clipAt) / 1000 : 0, sinceStep: S.stepAt ? (Date.now() - S.stepAt) / 1000 : 0 });

  async function setClip(name) {
    if (!name || name === S.clip) { S.clipAt = Date.now(); return; }
    S.busy = true;
    paint();
    const st = await T.ready;
    if (st.ok) {
      const r = await fetch('/api/trainer/clip?name=' + name, { method: 'POST' }).then((x) => x.json()).catch((e) => ({ error: String(e) }));
      if (r.error) S.dead = r.error;
      else { S.clip = name; S.clipAt = Date.now(); delete MV.states.rtsp_train; }
    }
    S.busy = false;
    paint();
  }

  function go(i) {
    const was = lesson.steps[S.i];
    if (was && was.leave) { try { was.leave(); } catch (e) { /* уход с шага не должен ронять урок */ } }     // leave: снять то, что шаг включил в enter
    S.i = Math.max(0, Math.min(lesson.steps.length - 1, i));
    S.why = false;
    const s = step();
    S.example = !!s.example;
    S.fresh = !S.passed.has(S.i);
    S.doneAt = 0;
    S.stepAt = Date.now();
    // подсветка и подписи плывут с нуля: новый шаг не выскакивает резко
    [dim, tags].forEach((n) => { n.style.transition = 'none'; n.style.opacity = '0'; });
    requestAnimationFrame(() => requestAnimationFrame(() => [dim, tags].forEach((n) => { n.style.transition = 'opacity .7s ease'; n.style.opacity = '1'; })));
    S.scrollKey = '';
    if (s.finish && (!s.passed || s.passed())) {
      try {
        const part = lesson.exam ? 'practice' : 'done';
        T.realStore.setItem('mvs_trainer_' + part + '_' + T.lesson + (lesson.practiceVersion || ''), new Date().toISOString());
      } catch (e) { /* отметка не критична */ }
    }
    setClip(s.clip);
    if (s.enter) { try { s.enter(); } catch (e) { /* подготовка шага не должна ронять урок */ } }       // enter — разовая подготовка шага (например, учебная «поломка»)
    paint();
  }

  // шаг сам перейдёт дальше, как только выполнен
  const selfGo = (s) => !!s.done && S.fresh;

  // что подсветить сейчас: [{ node, rect, label }], первое — главное
  function targets(s) {
    if (S.min || !s.target || lesson.exam) return [];
    let list = [];
    try { list = s.target() || []; } catch (e) { return []; }
    if (!Array.isArray(list)) list = [[list, '']];
    return list.filter(([n]) => n && n.getClientRects().length).map(([node, label, side]) => ({ node, label: label || '', side, rect: node.getBoundingClientRect() }));
  }

  // подвезти экран, чтобы подсвеченное было видно; только когда набор подсветок сменился — не мешаем крутить самому
  function bring(list) {
    const key = S.i + '|' + list.map((t) => t.label).join('|');
    if (!list.length || key === S.scrollKey) return false;
    S.scrollKey = key;
    const H = window.innerHeight, TOP = 90, main = list[0];
    const top = Math.min(...list.map((t) => t.rect.top)), bottom = Math.max(...list.map((t) => t.rect.bottom));
    if (top >= TOP && bottom <= H - 20) return false;
    if (main.node.closest('.modal-backdrop')) { main.node.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); return true; }
    let dy;
    if (bottom - top <= H - TOP - 40) dy = top - (TOP + (H - TOP - (bottom - top)) / 2);
    else dy = main.rect.bottom >= bottom - 80 ? main.rect.bottom - (H - 90) : main.rect.top - TOP;      // всё не влезает — главное и то, что рядом
    window.scrollBy({ top: dy, behavior: 'smooth' });      // страница плывёт к нужному месту, не прыгает
    return true;
  }

  function paintLights(list) {
    const holes = list.map((t) => 'x="' + Math.round(t.rect.left - 6) + '" y="' + Math.round(t.rect.top - 6) +
      '" width="' + Math.round(t.rect.width + 12) + '" height="' + Math.round(t.rect.height + 12) + '" rx="10"');
    dim.style.display = list.length ? 'block' : 'none';
    draw(dim, '<defs><mask id="trHoles"><rect width="100%" height="100%" fill="#fff"/>' + holes.map((h) => '<rect ' + h + ' fill="#000"/>').join('') +
      '</mask></defs><rect class="tr-shade" width="100%" height="100%" mask="url(#trHoles)"/>' + holes.map((h) => '<rect class="tr-frame" ' + h + '/>').join(''));
    while (tags.children.length < list.length) el('span', 'tr-tag', tags);
    const placed = [];
    [...tags.children].forEach((tag, i) => {
      const t = list[i];
      tag.hidden = !t || !t.label;
      if (tag.hidden) return;
      set(tag, t.label);
      const w = tag.offsetWidth, h = tag.offsetHeight, x = Math.max(6, Math.min(window.innerWidth - w - 6, t.rect.left - 6));
      const clash = (y) => y < 4 || placed.some((p) => x < p.right && x + w > p.left && y < p.bottom && y + h > p.top);
      let y = t.rect.top - h - 12;
      if (t.side === 'below') {                 // третий элемент пары [узел, подпись, 'below']: выноска под узлом, чтобы не закрыть то, что над ним
        y = t.rect.bottom + 12;
        while (clash(y) && y < window.innerHeight) y += h + 4;
      } else if (clash(y)) y = t.rect.bottom + 12;
      tag.style.left = x + 'px';
      tag.style.top = y + 'px';
      placed.push({ left: x, right: x + w, top: y, bottom: y + h });
    });
    return placed;
  }

  // контуры зон на камере и надписи под ними; возвращает занятые области — карточка туда не встаёт
  const ICONS = { go: '<b>›</b><b>›</b><b>›</b>', stop: '■', '': '' };
  function paintMarks(s) {
    let marks = [];
    try { if (!S.min && !S.busy && s.watch) marks = s.watch() || []; } catch (e) { marks = []; }
    live.style.display = marks.length ? 'block' : 'none';
    draw(live, marks.map((m) => '<polygon class="' + m.kind + '" points="' + m.pts.map((p) => Math.round(p[0]) + ',' + Math.round(p[1])).join(' ') + '"/>').join(''));
    while (badges.children.length < marks.length) el('div', 'tr-badge', badges);
    return [...badges.children].map((badge, i) => {
      const m = marks[i];
      badge.hidden = !m;
      if (!m) return null;
      badge.className = 'tr-badge ' + m.kind + (m.small ? ' is-small' : '');
      draw(badge, '<i>' + ICONS[m.icon || ''] + '</i><span></span>');
      set(badge.lastChild, m.text);
      const xs = m.pts.map((p) => p[0]), ys = m.pts.map((p) => p[1]);
      const box = { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) };
      const bw = badge.offsetWidth, bh = badge.offsetHeight;
      const x = Math.max(6, Math.min(window.innerWidth - bw - 6, (box.left + box.right - bw) / 2));
      const y = Math.max(6, Math.min(window.innerHeight - bh - 6, box.bottom + (m.small ? 6 + (m.row || 0) * (bh + 4) : 10)));
      badge.style.left = x + 'px';
      badge.style.top = y + 'px';
      return { left: Math.min(box.left, x), right: Math.max(box.right, x + bw), top: box.top, bottom: y + bh };
    }).filter(Boolean);
  }

  // карточка встаёт как можно ближе к главному месту и не закрывает ничего из подсвеченного
  function placeCard(list, extra) {
    const w = card.offsetWidth, h = card.offsetHeight, W = window.innerWidth, H = window.innerHeight, m = 12;
    const foot = document.querySelector('#motionMarkModal.show .network-modal__footer');     // «Замкнуть» и «Отмена» тоже нужны
    const column = list.length && list[0].node.closest('.md-zr__col');    // кнопки обучения: всю колонку настроек оставляем открытой
    const keep = list.map((t) => [t.rect, 20]).concat(extra.map((r) => [r, 20]))
      .concat(foot ? [[foot.getBoundingClientRect(), 20]] : [], column ? [[column.getBoundingClientRect(), 1]] : [],
        [...document.querySelectorAll('#motionMarkModal.show .mk-side')].map((f) => [f.getBoundingClientRect(), 2]));
    const anchor = list.length ? list[0].rect : { left: W, right: W, top: H, bottom: H };
    const score = (x, y) => {
      const covered = keep.reduce((sum, [r, k]) => sum + k * Math.max(0, Math.min(x + w, r.right + 14) - Math.max(x, r.left - 14)) *
        Math.max(0, Math.min(y + h, r.bottom + 14) - Math.max(y, r.top - 14)), 0);
      const gap = Math.hypot(Math.max(0, anchor.left - x - w, x - anchor.right), Math.max(0, anchor.top - y - h, y - anchor.bottom));
      return covered * 100 + gap;
    };
    let best = null;
    for (let x = m; ; x = Math.min(x + 40, W - w - m)) {
      for (let y = 70; ; y = Math.min(y + 30, H - h - m)) {
        const v = score(x, y);
        if (!best || v < best[0]) best = [v, x, y];
        if (y >= H - h - m) break;
      }
      if (x >= W - w - m) break;
    }
    const now = [parseFloat(card.style.left), parseFloat(card.style.top)];
    if (!Number.isNaN(now[0]) && now[0] <= W - w && now[1] <= H - h && score(now[0], now[1]) <= best[0] + 60) return;   // не прыгаем по мелочи
    card.style.left = Math.max(m, best[1]) + 'px';
    card.style.top = Math.max(m, best[2]) + 'px';
  }

  function paintExample(s) {
    const cv = document.getElementById('mmCanvas');
    const show = !S.min && S.example && s.example && MD.mark && !MD.mark.closed && cv && cv.getClientRects().length;
    shape.style.display = show ? 'block' : 'none';
    if (!show) return;
    const c = cv.getBoundingClientRect();
    Object.assign(shape.style, { left: c.left + 'px', top: c.top + 'px', width: c.width + 'px', height: c.height + 'px' });
    shape.setAttribute('viewBox', '0 0 ' + FW + ' ' + FH);
    shape.setAttribute('preserveAspectRatio', 'none');
    const e = s.example;                       // контур (массив точек) или кружки { dots, r }
    draw(shape, e.dots ? e.dots.map(([x, y], i) => '<circle cx="' + x + '" cy="' + y + '" r="' + e.r + '"/><text x="' + x + '" y="' + (y - e.r - 8) + '">' + (i + 1) + '</text>').join('')
      : '<polygon points="' + e.map((p) => p.join(',')).join(' ') + '"/>');
  }

  function paintScreen() {
    const s = step();
    if (!s) return;
    let list = targets(s);
    if (bring(list)) list = targets(s);
    const labels = paintLights(list);
    const zones = paintMarks(s);
    paintExample(s);
    placeCard(list, labels.concat(zones));
  }

  function paint() {
    const s = step();
    if (!s) return;
    const c = ctx();
    if (!S.busy && s.done) { try { if (s.done(c)) S.passed.add(S.i); } catch (e) { /* страница ещё не готова */ } }
    const ok = !s.done || S.passed.has(S.i);
    if (ok && !S.busy && !S.dead && selfGo(s) && S.i < lesson.steps.length - 1) {
      if (!S.doneAt) S.doneAt = Date.now();
      else if (Date.now() - S.doneAt >= holdMs(s)) { go(S.i + 1); return; }
    }
    let status = '';
    if (S.dead) status = 'Тренажёр не работает: ' + S.dead;
    else if (S.busy) status = 'переключаю ролик…';
    else if (s.done) { try { status = S.passed.has(S.i) ? '' : (s.status ? s.status(c) : ''); } catch (e) { status = 'жду страницу…'; } }
    else if (s.status) { try { status = s.status(c); } catch (e) { status = ''; } }                       // шаг без действия: строка состояния (например, «варка на паузе»)
    if (card.dataset.step !== String(S.i)) {                    // новый шаг: текст не подменяется рывком, а проявляется
      card.dataset.step = String(S.i);
      const body = q('.tr-body'), head = q('.tr-title');
      [body, head].forEach((n) => { n.classList.remove('tr-swap'); void n.offsetWidth; n.classList.add('tr-swap'); });
    }
    set(q('.tr-num'), (S.i + 1) + ' / ' + lesson.steps.length);
    const val = (v) => (typeof v === 'function' ? v() : v);
    set(q('.tr-title'), val(s.title));
    set(q('.tr-text > span'), val(s.text));
    const details = s.details ? s.details() : '';
    q('.tr-note-ref').hidden = !details;
    draw(q('.tr-extra'), details || (s.extra ? s.extra() : ''));
    set(q('.tr-clip'), lesson.clips[S.clip] || '');
    q('.tr-clip').dataset.clip = S.clip;
    set(q('.tr-status'), status);
    q('.tr-ok').hidden = !(s.done && S.passed.has(S.i));       // галочка вверху справа вместо надписи «выполнено»
    q('.tr-status').classList.toggle('is-bad', !!S.dead);
    q('.tr-body').hidden = S.min;
    btn('back').hidden = !!lesson.linear;
    btn('back').disabled = S.i === 0 || !!lesson.linear;
    btn('example').hidden = !s.example;
    btn('next').hidden = !!s.done && !(ok && !selfGo(s));       // шаг с действием переключается сам — кнопка только когда нужна
    btn('next').disabled = !ok || S.busy;
    set(btn('next'), s.finish ? (lesson.backLabel || 'К списку уроков') : 'Далее');
    paintScreen();
  }

  // куда сейчас вести мышку: список точек экрана
  function mousePlan() {
    const s = step();
    if (!s || S.min || S.busy || S.dead || lesson.exam || lesson.noMouse) return [];
    let p = null;
    try { p = !s.done ? btn('next') : S.passed.has(S.i) ? (selfGo(s) ? null : btn('next')) : s.point && s.point(); } catch (e) { return []; }
    if (!p) return [];
    if (p.screen) return p.screen.map(([x, y], i) => ({ x, y, click: i > 0 || !p.lead }));     // готовые точки экрана (например, перетаскивание на плитке камеры)
    if (p.path) {
      const cv = document.getElementById('mmCanvas');
      if (!cv || !cv.getClientRects().length) return [];
      const c = cv.getBoundingClientRect();
      return p.path.map(([x, y], i) => ({ x: c.left + x / FW * c.width, y: c.top + y / FH * c.height, click: i > 0 || !p.lead }));
    }
    if (!p.getClientRects().length) return [];
    let r = p.getBoundingClientRect();
    if (p !== S.pointed) {                    // новая цель мышки за краем экрана («Замкнуть» под кадром) — подвезти
      S.pointed = p;
      if (r.top < 0 || r.bottom > window.innerHeight) { p.scrollIntoView({ block: 'nearest' }); r = p.getBoundingClientRect(); }
    }
    return [{ x: r.left + Math.min(r.width / 2, 120), y: r.top + r.height / 2, click: true }];
  }

  // настоящая мышка: учебная стрелка выезжает из того места, где она сейчас, а не из случайной точки рядом с целью
  let pointer = null;
  ['mousemove', 'pointerdown'].forEach((ev) => document.addEventListener(ev, (e) => { pointer = { x: e.clientX, y: e.clientY }; }, true));
  const M = { key: '', t0: 0, cycle: -1, start: null, prevEnd: null, end: null };
  // нет данных о мышке (ещё не двигали, сенсорный экран) — подводим снизу справа, у края экрана с другой стороны
  const fallbackStart = (p) => ({ x: p.x + (p.x > window.innerWidth - 200 ? -140 : 140), y: p.y + (p.y > window.innerHeight - 160 ? -110 : 110) });

  const mouse = el('div', 'tr-mouse');
  mouse.setAttribute('aria-hidden', 'true');
  mouse.innerHTML = '<i></i><svg viewBox="0 0 24 24"><path d="M3 2l7.6 19 2.7-7.7L21 10.6z"/></svg>';
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const MOVE = 750, HOLD = 450, REST = 600;       // ход к точке, щелчок, пауза перед повтором, мс

  function animateMouse(now) {
    const aim = mousePlan();
    mouse.hidden = !aim.length;
    if (aim.length) {
      const leg = MOVE + HOLD, moves = aim.length, period = moves * leg + REST;
      // новая цель (следующий шаг) — показ начинается сначала, откуда мышка стоит сейчас
      const key = S.i + '|' + aim.map((p) => Math.round(p.x / 30) + ',' + Math.round(p.y / 30)).join(';');
      if (key !== M.key) { M.prevEnd = M.end; M.key = key; M.t0 = now; M.cycle = -1; }
      M.end = aim[aim.length - 1];
      const local = calm ? moves * leg - HOLD : now - M.t0, cycle = Math.floor(local / period);
      if (cycle !== M.cycle) { M.cycle = cycle; M.start = pointer ? { x: pointer.x, y: pointer.y } : cycle === 0 && M.prevEnd ? { x: M.prevEnd.x, y: M.prevEnd.y } : fallbackStart(aim[0]); }
      const plan = [M.start].concat(aim);
      const t = calm ? local : local % period;
      const k = Math.min(plan.length - 2, Math.floor(t / leg));
      const a = plan[Math.max(0, k)], b = plan[Math.max(0, k) + 1] || a;
      const into = Math.min(leg, t - Math.max(0, k) * leg);
      const f = Math.min(1, into / MOVE), e = f < .5 ? 2 * f * f : 1 - (2 - 2 * f) ** 2 / 2;
      mouse.style.transform = 'translate(' + (a.x + (b.x - a.x) * e) + 'px,' + (a.y + (b.y - a.y) * e) + 'px)';
      const press = into > MOVE ? (into - MOVE) / HOLD : -1;
      const ripple = mouse.firstChild;
      ripple.style.opacity = press >= 0 && b.click ? String(1 - press) : '0';
      ripple.style.transform = 'scale(' + (0.4 + Math.max(0, press)) + ')';
    }
    requestAnimationFrame(animateMouse);
  }

  async function exit() {
    btn('exit').disabled = true;
    if (!S.taken && !lesson.noEngine) await fetch('/api/trainer/stop', { method: 'POST' }).catch(() => {});      // чужой урок не гасим
    location.href = lesson.back || '/trainer';       // обзорный тур «Подсказка» возвращает на страницу, откуда пришли
  }

  card.addEventListener('click', (e) => {
    e.stopPropagation();                      // клик по карточке не должен снимать фокус камеры и закрывать окна страницы
    if (e.target.closest('.tr-note-ref a')) {
      e.preventDefault();
      q('#tr-tour-details')?.focus();
      return;
    }
    const ex = e.target.closest('[data-ex]');
    if (ex && step() && step().onExtra) { step().onExtra(ex.dataset.ex); paint(); return; }
    const b = e.target.closest('[data-tr]');
    if (!b) return;
    const a = b.dataset.tr;
    if (a === 'exit' || (a === 'next' && step().finish)) exit();
    else if (a === 'next') go(S.i + 1);
    else if (a === 'back' && !lesson.linear) go(S.i - 1);
    else { S[a] = !S[a]; paint(); }
  });

  async function watch() {
    const st = await fetch('/api/trainer/status').then((x) => x.json()).catch(() => null);
    if (!st || lesson.noEngine) return;
    if (!st.active) S.dead = st.online ? 'учебный движок остановлен. Закройте урок крестиком и начните урок заново' : st.error;
    else if (st.run && S.run && st.run !== S.run) { S.dead = 'урок запустили в другом окне. Закройте лишнее и начните заново'; S.taken = true; }
  }

  window.addEventListener('DOMContentLoaded', async () => {
    const st = await T.ready;
    if (!st.ok) S.dead = st.error;
    S.run = st.run;
    if (lesson.start) lesson.start();
    go(0);
    requestAnimationFrame(animateMouse);
    setInterval(() => { paint(); S.polls += 1; if (S.polls % 25 === 0 && st.ok) watch(); }, 400);
    window.addEventListener('resize', paintScreen);
    // подсветка не должна отставать: прокрутка (в том числе внутри окна разметки), клики и ввод названия
    window.addEventListener('scroll', paintScreen, true);
    ['click', 'input'].forEach((ev) => document.addEventListener(ev, () => setTimeout(paintScreen, 60), true));
  });
})();
