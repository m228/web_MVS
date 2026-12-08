// Урок «Валы» в двух разделах меню. Этот файл: общие помощники (window.TRAINER_SHAFTS) и «Валы · часть 1»;
// «Валы · часть 2» живёт в lesson-shafts2.js и закрыта замком (requires в lessons.js), пока не пройдена часть 1.
// Часть 1: верхняя камера: светоотражатели на палках, разметка валов, метки в программу, ведение по ним, автоподгонка («задели камеру» → «подогнали»).
// Часть 2: нижняя камера (без меток палка теряется, с метками видна), виджет «разность валов», эталон, допуск, сторож подгонки.
// Обе части начинаются с отражателей. Шаги засчитываются по тому, что ученик разметил: от случайности зрения (видна ли палка в этот момент)
// условие шага не зависит — самое долгое, что зависит от зрения, ждёт ограниченное время и идёт дальше (soft).
// Нижняя камера — rtsp_train, верхняя — rtsp_train_up. Валы называются по номеру: Вал 1 слева на кадре, Вал 2 справа, в обоих рядах одинаково.
(() => {
  const UI = window.TRAINER_UI, { byId, saved } = UI;
  const DOWN = 'rtsp_train', UP = 'rtsp_train_up';
  const CAMS = [DOWN, UP];
  const NAME = { [DOWN]: 'нижней', [UP]: 'верхней' };
  const NOM = { [DOWN]: 'нижняя', [UP]: 'верхняя' };
  // ось вала — точка поворота палки (середина палки, где сходятся красная и синяя половины), а не центр колеса; найдена подгонкой по роликам
  const AXES = { [DOWN]: [[397, 272], [748, 278]], [UP]: [[409, 276], [912, 288]] };      // оси на кадре учебного ролика, в пикселях 1280×720
  // круг должен доставать до концов палки и не задевать соседний вал: у нижней камеры валы ближе друг к другу, круг меньше
  const RADIUS = { [DOWN]: [140, 182], [UP]: [195, 255] };
  const NEAR = 24;                                                         // на сколько пикселей можно промахнуться мимо оси
  const TIP_KEY = 'mvs_trainer_shafts_up_tips';                            // что ученик выбрал в части 1: цвета меток верхней камеры (для части 2)

  // имена на странице: вкладка «Валы» и плитки зовут валы НЛВ/ВЛВ…, в уроке — по номеру (ряд виден по камере)
  const SHAFT_NAME = { 'НЛВ': 'Вал 1', 'НПВ': 'Вал 2', 'ВЛВ': 'Вал 1', 'ВПВ': 'Вал 2' };
  const PAIR_NAME = { 'НЛВ–НПВ': 'низ: Вал 1–2', 'ВЛВ–ВПВ': 'верх: Вал 1–2', 'НЛВ–ВЛВ': 'Вал 1: верх–низ', 'НПВ–ВПВ': 'Вал 2: верх–низ' };
  const renameShafts = () => {
    if (typeof SH_NAME !== 'undefined') Object.assign(SH_NAME, { nl: 'Вал 1', np: 'Вал 2', vl: 'Вал 1', vp: 'Вал 2' });
    if (typeof SH_FULL !== 'undefined') Object.assign(SH_FULL, { nl: 'Вал 1, нижний ряд', np: 'Вал 2, нижний ряд', vl: 'Вал 1, верхний ряд', vp: 'Вал 2, верхний ряд' });
    if (typeof SH_PAIR_NAME !== 'undefined') Object.assign(SH_PAIR_NAME, { nlr: PAIR_NAME['НЛВ–НПВ'], vlr: PAIR_NAME['ВЛВ–ВПВ'], lnv: PAIR_NAME['НЛВ–ВЛВ'], rnv: PAIR_NAME['НПВ–ВПВ'] });
    if (typeof SH_PAIR_NOTE !== 'undefined') Object.assign(SH_PAIR_NOTE, { nlr: 'два вала нижнего ряда', vlr: 'два вала верхнего ряда', lnv: 'Вал 1 верхнего и нижнего ряда', rnv: 'Вал 2 верхнего и нижнего ряда' });
    if (typeof shShaftOf === 'function') {
      const own = shShaftOf;
      shShaftOf = (c, z) => { const s = own(c, z); return s ? Object.assign({}, s, { short: SHAFT_NAME[s.short] || s.short }) : s; };       // eslint-disable-line no-global-assign
    }
    if (typeof shPairsOfCamera === 'function') {
      const own = shPairsOfCamera;
      shPairsOfCamera = (c) => own(c).map((p) => Object.assign({}, p, { short: PAIR_NAME[p.short] || p.short }));       // eslint-disable-line no-global-assign
    }
  };
  const nice = (n) => String(n || '').replace(/вал\s+левый/i, 'Вал 1').replace(/вал\s+правый/i, 'Вал 2');

  const cam = (id) => (typeof mvCam === 'function' ? mvCam(id) : null);
  const rods = (id) => { const c = cam(id); return c ? c.zones.filter((z) => z.type === 'cycle') : []; };
  const sync = (id) => { const c = cam(id); return c ? (c.groups || []).find((g) => g.type === 'mirror') || null : null; };
  const scale = (p, fs) => [p[0] * 1280 / fs[0], p[1] * 720 / fs[1]];
  const near = (p, a) => Math.hypot(p[0] - a[0], p[1] - a[1]) <= NEAR;
  const radiusOk = (id, px) => px >= RADIUS[id][0] && px <= RADIUS[id][1];
  const mark = (id) => (MD.mark && MD.mark.rods && MD.mark.cam === id ? MD.mark : null);
  const focused = () => ((typeof state !== 'undefined' && state.tiles[state.focused]) || {}).serial;
  const tile = (id) => UI.tileOf(id);
  const rodsTab = () => document.querySelector('[data-md-tab="shafts"]');
  const num = (v, d) => Number(v).toFixed(d).replace('.', ',');
  const pct = (v) => Math.round(100 * v) + ' %';

  const markProblem = (id) => {
    const m = mark(id);
    if (!m) return 'окно разметки закрыто';
    const pts = m.pts.map((p) => scale(p, [m.fw || 1280, m.fh || 720]));
    const bad = pts.findIndex((p, i) => !AXES[id][i] || !near(p, AXES[id][i]));
    if (bad >= 0) return 'точка ' + (bad + 1) + ' мимо оси (сначала Вал 1, потом Вал 2) — уберите правой кнопкой';
    if (pts.length < 2) return 'осей отмечено: ' + pts.length + ' из 2';
    const r = (m.rodPct || 17) * 12.8;
    return radiusOk(id, r) ? '' : r < RADIUS[id][0] ? 'радиус мал: круг должен чуть выходить за концы палки' : 'радиус велик: круги соседних валов заходят друг на друга, уменьшите ползунком «радиус»';
  };
  const zonesProblem = (id) => {
    const z = rods(id), c = cam(id);
    if (z.length < 2) return 'валы ещё не добавлены';
    const fs = c.frame_size || [1280, 720];
    if (!AXES[id].every((a) => z.some((r) => near(scale(r.center, fs), a)))) return 'центры не на осях';
    return z.every((r) => radiusOk(id, r.radius * 1280 / fs[0])) ? '' : 'радиус круга не тот';
  };
  const added = (id) => !zonesProblem(id) && !!sync(id);

  // зона вала по месту на кадре: 0 — слева (Вал 1)
  const rod = (id, i) => rods(id).slice().sort((a, b) => a.center[0] - b.center[0])[i] || null;
  const result = (id) => { const st = MV.states[id], r = st && st.result; return r && r.alive ? r : null; };
  const live = (id, i) => { const r = result(id), z = rod(id, i); return r && z ? (r.zones || []).find((q) => q.id === z.id) || null : null; };
  const seen = (id, i) => { const z = live(id, i); return !!(z && z.valid); };
  const turning = (id, i) => { const z = live(id, i); return !!(z && z.valid && Math.abs(Number(z.rpm) || 0) > 0.3); };
  const rowTurning = (id) => turning(id, 0) && turning(id, 1);
  const seenCount = (ids) => ids.reduce((n, id) => n + (seen(id, 0) ? 1 : 0) + (seen(id, 1) ? 1 : 0), 0);
  const pair = (pid) => (MV.shafts && MV.shafts.pairs && MV.shafts.pairs[pid]) || null;
  const pairCfg = (pid) => (MV.cfg && MV.cfg.shafts && MV.cfg.shafts.pairs && MV.cfg.shafts.pairs[pid]) || null;
  const CROSS = ['lnv', 'rnv'];                                           // верх против низа: Вал 1 двух рядов и Вал 2 двух рядов
  const CROSS_NAME = { lnv: 'Вал 1', rnv: 'Вал 2' };

  // «мягкое» условие шага: действие ученика не нужно, а то, что показывает зрение, зависит от случайности кадра:
  // ждём min секунд, потом идём дальше, как только видно (cond), но не дольше max секунд
  const soft = (cond, min, max) => (ctx) => ctx.sinceStep > min && (ctx.sinceStep > max || !!cond());

  // ---- светоотражатели: метки в программе и режим «вести» ----
  const tipsSet = (id) => rods(id).length >= 2 && rods(id).every((z) => (z.tip_hsv || []).length > 0);
  const tipsCount = (id) => rods(id).filter((z) => (z.tip_hsv || []).length).length;
  const tipLead = (id) => rods(id).length >= 2 && rods(id).every((z) => z.tip_lead);
  const openDet = (title) => [...document.querySelectorAll('details.md-det')].find((d) => d.querySelector('summary') && d.querySelector('summary').textContent.trim().startsWith(title)) || null;
  const detOpen = (title) => { const d = openDet(title); return !!(d && d.open); };
  const detSummary = (title) => (openDet(title) ? openDet(title).querySelector('summary') : null);
  const pairBox = (pid) => document.querySelector('[data-shpair="' + pid + '"]');
  const tabOpen = () => MD.tab === 'shafts';
  const toTab = () => (!tabOpen() ? [[rodsTab(), 'вкладка «Валы»']] : []);
  // кнопка строки «Светоотражатели» первого вала камеры, у которого метка ещё не задана: пипетка (mode) или «+ пересвет» (f)
  const tipBtn = (id, sel) => {
    const z = rods(id).find((q) => !(q.tip_hsv || []).length);
    return z ? document.querySelector('[data-shcol="' + id + '/' + z.id + '"] ' + sel) : null;
  };
  const TIP_PIP = '[data-md="shpick"][data-mode="tip"]', TIP_WHITE = '[data-f="tipwhite"]';
  // вкладка «Валы» → блок «Цвета палок» → нужная кнопка: подсветка и мышка идут по цепочке
  const colorsChain = (finalNode, label) => () => {
    if (!tabOpen()) return [[rodsTab(), 'вкладка «Валы»']];
    if (!detOpen('Цвета палок') && openDet('Цвета палок')) return [[detSummary('Цвета палок'), 'раскройте «Цвета палок»']];
    const b = finalNode();
    return b ? [[b, label]] : [[openDet('Цвета палок'), 'блок «Цвета палок»']];
  };
  const colorsPoint = (finalNode) => () => {
    if (!tabOpen()) return rodsTab();
    if (!detOpen('Цвета палок') && openDet('Цвета палок')) return detSummary('Цвета палок');
    return finalNode();
  };

  // окно «Пипетка · светоотражатель» закрывает страницу: пока оно открыто, кнопки под ним недоступны, и подсказка с мышкой ведут по окну:
  // метка не взята → рамка на метке (или кадр), метка взята → «готово». Окно и его части — из 16-shafts.js
  const pipOpen = () => typeof SHP !== 'undefined' && !!SHP.act;
  const pipEl = (sel) => (pipOpen() ? document.querySelector('.sh-pipov ' + sel) : null);
  const pipZoneTips = (id) => { const z = pipOpen() && rods(id).find((q) => SHP.act.key === id + '/' + q.id); return !!(z && (z.tip_hsv || []).length); };
  const pipTarget = (id) => {
    if (pipZoneTips(id)) return [[pipEl('[data-pipdone]'), 'готово']];
    const ring = pipEl('[data-pipring]:not([hidden])');
    return ring ? [[ring, 'метка: кликните по ней']] : [[pipEl('[data-pipcv]'), 'кликните по метке']];
  };
  const pipPoint = (id) => (pipZoneTips(id) ? pipEl('[data-pipdone]') : (pipEl('[data-pipring]:not([hidden])') || pipEl('[data-pipcv]')));

  // ---- автоподгонка: состояние задания и кнопки в панели ----
  const ac = (id) => (typeof SHAC !== 'undefined' && SHAC.data && SHAC.data[id]) || null;
  const acBox = (id) => document.querySelector('[data-shac="' + id + '"]');
  const acBtn = (id, f) => document.querySelector('button[data-md="shac"][data-cam="' + id + '"][data-f="' + f + '"]');
  const acRunning = (d) => !!d && ['starting', 'recording', 'tuning'].includes(d.state);
  const acResults = (d) => Object.keys((d && d.results) || {}).map((k) => d.results[k]);
  const acImproved = (d) => acResults(d).some((r) => r.improved);
  // подгонка закончена: результат применён, либо она ничего не улучшила (настройки остаются прежними) — иначе шаг не пройти, если зрение на записи слабое
  const acApplied = (id) => { const d = ac(id); return !!(d && d.state === 'done' && ((d.applied || []).length > 0 || !acImproved(d))); };
  const acLine = (d) => acResults(d).map((r) => nice(r.name) + ': ' + (Math.abs(r.before.rpm) < 0.25 ? 'сбивалась' : pct(r.before.found)) + ' → ' + pct(r.after.found)).join(' · ');
  const acStatus = (id) => {
    const d = ac(id);
    if (!d || d.state === 'idle') return 'нажмите «Подогнать валы» в блоке ' + NAME[id] + ' камеры';
    if (acRunning(d)) return (d.text || 'идёт подгонка') + ' · ' + Math.round(100 * (d.progress || 0)) + ' %';
    if (d.state === 'error') return 'не вышло: ' + (d.error || 'ошибка') + '. Нажмите «Подогнать валы» ещё раз';
    if (d.state === 'cancelled') return 'отменено — нажмите «Подогнать валы» ещё раз';
    if (d.state === 'done') {
      if (acApplied(id)) return acImproved(d) ? 'применено · найдена ' + acLine(d) : 'лучше не стало, настройки оставлены · ' + acLine(d);
      return 'готово: ' + acLine(d) + '. Нажмите «Применить»';
    }
    return '';
  };
  const acPoint = (id) => {
    const d = ac(id);
    if (!acBox(id)) return rodsTab();
    if (acRunning(d) || acApplied(id)) return null;
    if (d && d.state === 'done' && acImproved(d)) return acBtn(id, 'apply');
    return acBtn(id, 'start');
  };
  const acLight = (id) => () => {
    const box = acBox(id), d = ac(id);
    if (!box) return [[rodsTab(), 'вкладка «Валы»']];
    const list = [[box, acRunning(d) ? 'идёт подгонка' : 'блок автоподгонки']];
    if (!acRunning(d) && !acApplied(id)) list.unshift([d && d.state === 'done' && acImproved(d) ? acBtn(id, 'apply') : acBtn(id, 'start'), d && d.state === 'done' ? 'применить' : 'нажмите']);
    list.push([tile(id), 'смотрите, как круги встанут на палки']);
    return list;
  };

  // ---- наглядно: где отражатели ----
  // кольцо: где будет круг вала (метка стоит у конца палки, внутри круга); точки и радиус — из разметки урока, на кадре ролика 1280×720
  const circle = (c, r, n = 56) => Array.from({ length: n }, (_, i) => [c[0] + r * Math.cos(2 * Math.PI * i / n), c[1] + r * Math.sin(2 * Math.PI * i / n)]);
  const onTile = (id, pts) => {
    const c = cam(id), g = typeof tileFrameGeom === 'function' ? tileFrameGeom(UI.tileIndex(id)) : null;
    if (!c || !g) return null;
    const fs = c.frame_size || [g.nw, g.nh];
    return UI.onScreen(pts.map((p) => [p[0] * fs[0] / 1280, p[1] * fs[1] / 720]), c);
  };
  const ringMarks = (id) => () => AXES[id].map((a, i) => {
    const pts = onTile(id, circle(a, (RADIUS[id][0] + RADIUS[id][1]) / 2));
    return pts ? { pts, kind: 'is-clear', small: true, text: 'Вал ' + (i + 1) + ': метка у конца палки' } : null;
  }).filter(Boolean);
  // врезка в карточке: кадр вокруг каждой оси, самые яркие точки (метки, но и блики тоже) подсвечены розовым
  const INSET = 190;
  const insetHtml = (id) => '<div style="display:flex;gap:8px">' + AXES[id].map((a, i) =>
    '<figure style="margin:0;flex:1;min-width:0"><canvas data-shi="' + id + '|' + i + '" style="width:100%;aspect-ratio:1;display:block;border-radius:8px;border:1px solid #38bdf8;background:#000"></canvas>' +
    '<figcaption style="font-size:12px;color:#9fb3d9;margin-top:2px">Вал ' + (i + 1) + ' · розовым — самые яркие точки: метки и блики</figcaption></figure>').join('') + '</div>';
  const paintInsets = () => {
    document.querySelectorAll('canvas[data-shi]').forEach((cv) => {
      const [id, i] = cv.dataset.shi.split('|');
      const img = document.querySelectorAll('[data-tile-frame]')[UI.tileIndex(id)], a = AXES[id] && AXES[id][Number(i)];
      if (!img || !img.naturalWidth || !a) return;
      const dpr = window.devicePixelRatio || 1, size = Math.round((cv.clientWidth || INSET) * dpr);
      if (cv.width !== size) { cv.width = size; cv.height = size; }
      const R = RADIUS[id][0] * 1.1, kx = img.naturalWidth / 1280, ky = img.naturalHeight / 720, g = cv.getContext('2d', { willReadFrequently: true });
      try {
        g.drawImage(img, (a[0] - R) * kx, (a[1] - R) * ky, 2 * R * kx, 2 * R * ky, 0, 0, size, size);
        const im = g.getImageData(0, 0, size, size), d = im.data;
        for (let p = 0; p < d.length; p += 4) {
          const mx = Math.max(d[p], d[p + 1], d[p + 2]), mn = Math.min(d[p], d[p + 1], d[p + 2]);
          if (mx >= 235 && (mx - mn) <= 0.27 * mx) { d[p] = 255; d[p + 1] = 43; d[p + 2] = 214; }        // белое: яркость почти 255, насыщенность до ~70
          else if (mx >= 230 && d[p] >= d[p + 2] + 70 && d[p + 1] >= 0.55 * d[p]) { d[p] = 255; d[p + 1] = 43; d[p + 2] = 214; }      // жёлтое: красный и зелёный высоко, синий низко
        }
        g.putImageData(im, 0, 0);
      } catch (e) { /* кадр ещё не готов или недоступен: врезка пустая */ }
    });
  };
  setInterval(paintInsets, 300);

  // учебная «поломка» камеры: оси сдвинуты, цвета слишком строгие. Разово, чтобы «было → стало» у автоподгонки было видно
  let spoiled = false;
  const spoil = (id) => {
    if (spoiled || !added(id)) return;
    spoiled = true;
    mdEdit(() => {
      rods(id).forEach((z, i) => {
        z.center = [z.center[0] + (i ? -24 : 22), z.center[1] + (i ? 18 : -16)];
        z.red_hsv = [12, 170, 90, 90];
        z.blue_hsv = [88, 130, 100, 100];
      });
    }, true);
  };

  // оси и добавление валов: одни и те же шаги для верхней и нижней камеры
  const focusStep = (id) => ({
    title: 'Выберите ' + (id === DOWN ? 'нижнюю' : 'верхнюю') + ' камеру',
    text: 'Нажмите на плитку: это ' + NOM[id] + ' камера. Панель КЗ работает с той камерой, что выбрана.',
    why: 'У каждой камеры своя разметка, свои цвета и своя подгонка. Верхний и нижний валы — две отдельные камеры.',
    target: () => [[tile(id), NOM[id] + ' камера']], point: () => tile(id),
    done: () => focused() === id || added(id),
    status: () => (focused() === id ? NOM[id] + ' камера выбрана' : 'выбрана другая камера'),
  });
  const axesStep = (id) => ({
    title: 'Отметьте две оси: ' + NOM[id] + ' камера',
    text: 'Кликните по оси первого вала слева: это середина палки, где она крутится (мышка покажет). Потом второго справа. Круг должен чуть выходить за концы палки, но не задевать соседний вал: радиус подправьте ползунком. Ошиблись — правой кнопкой уберите точку.',
    why: 'От оси программа считает угол палки. Если центр сбит, угол и разность валов будут врать. Круг чужого вала в зоне поиска сбивает палку.',
    example: { dots: AXES[id], r: 14 },
    target: () => (rods(id).length ? [[tile(id), 'валы добавлены']] : mark(id) ? [[byId('mmStage'), 'сначала Вал 1, потом Вал 2']] : [[byId('mdMark'), 'снова откройте разметку']]),
    point: () => {
      if (rods(id).length) return null;
      const m = mark(id);
      if (!m) return byId('mdMark');
      const n = m.pts.length;
      if (n >= 2) return markProblem(id) ? byId('mmUndo') : null;
      return n && !near(scale(m.pts[0], [m.fw || 1280, m.fh || 720]), AXES[id][0]) ? byId('mmUndo') : UI.tap(AXES[id][n]);
    },
    done: () => rods(id).length > 0 || markProblem(id) === '',
    status: () => (rods(id).length ? 'валы добавлены' : markProblem(id)),
  });
  const addStep = (id) => ({
    title: 'Добавьте валы: ' + NOM[id] + ' камера', text: 'Круги должны накрывать палки целиком. Нажмите «Добавить валы».',
    why: 'Программа сама заведёт две зоны (Вал 1 и Вал 2) и проверку «валы идут зеркально».',
    target: () => (rods(id).length ? [[tile(id), 'круги на камере']] : [[byId('mmOk'), 'нажмите'], [byId('mmRodBox'), 'радиус круга']]),
    point: () => (rods(id).length ? null : byId('mmOk')), done: () => added(id) && saved(),
    status: () => (!rods(id).length ? 'ещё не добавлены' : zonesProblem(id) ? zonesProblem(id) + '. Удалите палки на вкладке «Зоны · тренды» и разметьте заново' : 'сохраняется…'),
  });
  // отражатели: пипеткой по метке (любого цвета) или кнопкой «+ пересвет» (белая метка под прожектором)
  const tipsStep = (id, title, text, why) => ({
    title, text, why, inset: id, extra: () => insetHtml(id),
    target: () => (pipOpen() ? pipTarget(id) : colorsChain(() => tipBtn(id, TIP_PIP), 'пипетка: клик по метке')()),
    point: () => (pipOpen() ? pipPoint(id) : colorsPoint(() => tipBtn(id, TIP_PIP))()),
    done: () => tipsSet(id) && saved() && !pipOpen(),            // окно закрыто «готово»: иначе следующий шаг начался бы под ним
    status: () => 'метки заданы у ' + tipsCount(id) + ' из 2 валов' + (pipOpen() ? (pipZoneTips(id) ? ' · нажмите «готово»' : ' · кликните по метке на кадре') : tipsSet(id) ? ' · закройте окно: «готово»' : ' · вкладка «Валы» → «Цвета палок» → «Светоотражатели»'),
  });
  const leadStep = (id) => ({
    title: 'Вести по отражателям',
    text: 'Выберите ' + NOM[id] + ' камеру (плитка). Под кнопкой «Разметить» появился переключатель «вести»: нажмите «по отражателям».',
    why: 'Теперь угол палки берётся по меткам: они видны в свете почти всегда. Цвет в этом режиме только подсказывает, какой конец красный.',
    target: () => (focused() !== id ? [[tile(id), 'выберите ' + NOM[id] + ' камеру']] : [[byId('mdLead'), 'вести: по цвету / по отражателям']]),
    point: () => { if (focused() !== id) return tile(id); const b = byId('mdLead'); return b && b.querySelector('button[data-v="1"]'); },
    done: () => tipLead(id) && saved(),
    status: () => (tipLead(id) ? 'ведёт по отражателям' : tipsSet(id) ? 'выберите «по отражателям»' : 'сначала задайте метки'),
  });
  const runStep = (id, title, text, why) => ({
    title, text, why, target: acLight(id), point: () => acPoint(id), pause: 3000,
    done: (ctx) => acApplied(id) || ctx.sinceStep > 420, status: () => acStatus(id),
  });
  // что сейчас видно по камере: слова, без утверждений о причине
  const seeStatus = (ids) => 'палок видно: ' + seenCount(ids) + ' из ' + 2 * ids.length;

  // ---------------- часть 1: верхняя камера ----------------
  const part1 = [
    {
      title: 'Одна камера',
      text: 'Валы · часть 1. Работаем с верхней камерой, нижнюю не трогаем до части 2. Разметим два вала, покажем программе светоотражатели на палках, проверим скорость и запустим автоподгонку. Нажмите «Далее»: потом урок будет переходить дальше сам.',
      why: 'Это учебные камеры: вместо живой картинки идёт запись с завода. Настоящие настройки и ПЛК тренажёр не трогает.',
      target: () => [[tile(UP), 'верхняя камера: с неё начинаем']],
    },
    {
      title: 'Отражатели: метки на концах палок', inset: UP, extra: () => insetHtml(UP),
      text: 'На концах каждой палки приклеены светоотражающие метки: в свете они блестят белым или жёлтым. На врезке видно, где они (розовым подсвечены самые яркие точки). Кольцо на кадре — где будет круг вала: метка стоит у конца палки, внутри круга. Нажмите «Далее».',
      why: 'Сначала зрение искало палку по цвету: красный и синий конец. Но на заводе цвет теряется (корпус, красная шестерня, смена света), и красно-синяя покраска помогла не сильно. Метка в свете видна почти всегда, поэтому ведём палку по меткам.',
      target: () => [[tile(UP), 'метки на концах палок']], watch: ringMarks(UP),
    },
    UI.openPanel(),
    focusStep(UP),
    UI.openMark('rods', 'Валы', 'У валов своя разметка: ось и круг, внутри которого программа ищет палку.', () => rods(UP).length > 0),
    axesStep(UP),
    addStep(UP),
    {
      title: 'Справка: цвет палок',
      text: 'Справка, трогать ничего не надо. На вкладке «Валы» в блоке «Цвета палок» видно, как программа ищет палку по цвету: красные точки на картинке — красный конец, голубые — синий. Это запасной путь, мы идём по меткам. Откройте блок, посмотрите и нажмите «Далее».',
      why: 'Цвет настраивают, когда меток нет или они мало видны: пипетка берёт цвет прямо с палки, «не ловить» вырезает мешающий. С метками цвет нужен лишь для направления: какой конец красный.',
      target: () => (!tabOpen() ? toTab() : [[detSummary('Цвета палок'), 'блок «Цвета палок»']]),
      point: () => (!tabOpen() ? rodsTab() : (!detOpen('Цвета палок') && openDet('Цвета палок') ? detSummary('Цвета палок') : null)),
    },
    tipsStep(UP, 'Покажите метки программе',
      'Вкладка «Валы» → «Цвета палок» → строка «Светоотражатели». У вала 1 нажмите «пипетка»: откроется большой кадр, стоп-кадр уже включён (метка не крутится), метка обведена рамкой. Кликните по метке и нажмите «готово». У Вала 2 программа сама подставит цвет метки (метки у валов одинаковые): откройте «пипетку», проверьте и нажмите «готово». Белую метку можно добавить и кнопкой «+ пересвет».',
      'Пипетка берёт цвет метки прямо с кадра. Рамку ставит программа: она ищет самое яркое компактное пятно на конце палки, но блик может быть похож, поэтому последнее слово за вами. Неподвижные блики (люк, лампа) программа отсеивает сама, пока вал крутится: метка пробегает точку за доли секунды, блик светится всё время.'),
    leadStep(UP),
    {
      title: 'Скорость валов', pause: 4000,
      text: 'На плитке у каждого вала плашка: имя, скорость и направление. На концах палки жёлтые точки: метка видна. Подождите, пока посчитается скорость.',
      why: 'Зелёная рамка — палка найдена, красная — в этот момент нет. Вал 1 и Вал 2 крутятся навстречу друг другу, поэтому стрелки у них разные. Дальше шаг не ждёт зрения: пойдёт сам.',
      target: () => [[tile(UP), 'рамка, метки на концах палки и плашка']],
      done: soft(() => rowTurning(UP), 10, 25),
      status: () => (rowTurning(UP) ? 'оба вала видны и крутятся' : seeStatus([UP]) + ' · жду скорость'),
    },
    {
      title: 'Камеру задели', enter: () => spoil(UP), pause: 6000,
      text: 'Представим, что камеру задели: оси сдвинулись, цвета перестали подходить. Урок сам сдвинул оси и сделал цвета строже. Посмотрите: круги ушли с палок, рамки могут покраснеть, скорость пропасть.',
      why: 'Так бывает после чистки, ремонта или смены света. Подбирать ось, радиус, цвета и метки руками долго, для этого сделана автоподгонка.',
      target: () => [[tile(UP), 'круги мимо палок']],
      done: (ctx) => ctx.sinceStep > 8, status: () => seeStatus([UP]),
    },
    runStep(UP, 'Автоподгонка верхней камеры',
      'Откройте вкладку «Валы», блок «Автоподгонка» верхней камеры и нажмите «Подогнать валы». Программа запишет вращение палок (в обучении запись сокращена до 30 секунд, это упрощение) и переберёт: центр оси, радиус, цвета, цвет и размер меток. Каждый вариант пробует на записи и считает, на скольких кадрах палка находится. Когда появится результат, нажмите «Применить».',
      'Важно: на настоящем заводе подгонка должна идти не меньше примерно 5 минут, иначе подбор ненадёжен: за короткую запись палка успевает показать не все положения и условия. Здесь мы сократили запись до 30 секунд ради упрощения и обучения, на заводе так делать нельзя. Ничего двигать не надо, палки крутятся сами. Строка «найдена до → после»: доля кадров, где палка найдена. Результат применяет только ваша кнопка, прежние настройки остаются в резервной копии. Если лучше не стало, настройки остаются прежними, и шаг считается пройденным.'),
    {
      title: 'Палка найдена, скорость идёт', pause: 4000,
      text: 'После подгонки круги встали на палки. Посмотрите плитку: рамки, жёлтые точки на концах палок, у каждого вала скорость.',
      why: 'Так выглядит настроенная камера: круг на палке, метки видны, угол и скорость считаются. На заводе подгонку запускают после сдвига камеры или смены света.',
      target: () => [[tile(UP), 'круги на палках, метки, скорость']],
      done: soft(() => rowTurning(UP), 8, 20),
      status: () => (rowTurning(UP) ? 'оба вала видны и крутятся' : seeStatus([UP]) + ' · смотрите плитку'),
    },
    {
      title: 'Первая часть пройдена', finish: true,
      enter: () => {            // что ученик выбрал: цвета меток верхней камеры нужны части 2, там верхняя камера уже размечена
        try {
          const tips = rods(UP).map((z) => z.tip_hsv || []).find((t) => t.length);
          if (tips) window.TRAINER.realStore.setItem(TIP_KEY, JSON.stringify(tips));
        } catch (e) { /* не критично: часть 2 возьмёт жёлтый по умолчанию */ }
      },
      text: 'Верхняя камера настроена: оси, метки, ведение по ним и подгонка. В части 2: нижняя камера (без меток на ней палка теряется, с метками видна), виджет «разность валов», эталон, допуск и сторож. Нажмите «К списку уроков»: часть 2 откроется.',
      why: 'Запомните: палку ведут по светоотражателям, цвет только справка; центр точно на оси, круг чуть дальше концов палки; после сдвига камеры запускают автоподгонку.',
      target: () => [[tile(UP), 'верхняя камера готова']],
    },
  ];

  window.TRAINER_SHAFTS = {
    UI, UP, DOWN, CAMS, NAME, NOM, AXES, RADIUS, TIP_KEY, TIP_PIP, TIP_WHITE,
    renameShafts, cam, rods, sync, tile, rodsTab, num, pct, focused, saved, byId,
    seen, seenCount, rowTurning, pair, pairCfg, CROSS, CROSS_NAME, soft, seeStatus,
    pipOpen, pipTarget, pipPoint, tipsSet, tipsCount, tipLead, tipBtn, openDet, detOpen, detSummary, pairBox, tabOpen, toTab, colorsChain, colorsPoint,
    ringMarks, insetHtml, focusStep, axesStep, addStep, tipsStep, leadStep, added,
  };

  window.TRAINER_LESSONS.shafts = { title: 'Валы · часть 1', frame: [1280, 720], aspect: '1280 / 720', clips: {}, steps: part1, start: renameShafts };
})();
