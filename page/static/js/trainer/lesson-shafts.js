// Урок «Валы» в двух частях.
// Часть 1: одна камера (верхняя): подготовка валов, оси, цвета, автоподгонка с «задетой» камерой.
// Часть 2: две камеры (добавляется нижняя): четыре вала, разность верха и низа, эталон, допуск, сторож.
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

  // ---- автоподгонка: состояние задания и кнопки в панели ----
  const ac = (id) => (typeof SHAC !== 'undefined' && SHAC.data && SHAC.data[id]) || null;
  const acBox = (id) => document.querySelector('[data-shac="' + id + '"]');
  const acBtn = (id, f) => document.querySelector('button[data-md="shac"][data-cam="' + id + '"][data-f="' + f + '"]');
  const acRunning = (d) => !!d && ['starting', 'recording', 'tuning'].includes(d.state);
  const acResults = (d) => Object.keys((d && d.results) || {}).map((k) => d.results[k]);
  const acImproved = (d) => acResults(d).some((r) => r.improved);
  const acGood = (d) => acResults(d).length > 0 && acResults(d).every((r) => r.after.found >= 0.9);        // палки после подгонки находятся почти везде
  // применено, либо подгонка ничего не улучшила, потому что и так всё хорошо
  const acApplied = (id) => { const d = ac(id); return !!(d && d.state === 'done' && ((d.applied || []).length > 0 || (!acImproved(d) && acGood(d)))); };
  const acLine = (d) => acResults(d).map((r) => nice(r.name) + ': ' + (Math.abs(r.before.rpm) < 0.25 ? 'сбивалась' : pct(r.before.found)) + ' → ' + pct(r.after.found)).join(' · ');
  const acStatus = (id) => {
    const d = ac(id);
    if (!d || d.state === 'idle') return 'нажмите «Подогнать валы» в блоке ' + NAME[id] + ' камеры';
    if (acRunning(d)) return (d.text || 'идёт подгонка') + ' · ' + Math.round(100 * (d.progress || 0)) + ' %';
    if (d.state === 'error') return 'не вышло: ' + (d.error || 'ошибка') + '. Нажмите «Подогнать валы» ещё раз';
    if (d.state === 'cancelled') return 'отменено — нажмите «Подогнать валы» ещё раз';
    if (d.state === 'done') {
      if (acApplied(id)) return acImproved(d) ? 'применено · найдена ' + acLine(d) : 'лучше не стало: настройки оставлены · ' + acLine(d);
      if (!acImproved(d)) return 'лучше не стало: ' + acLine(d) + '. Нажмите «Подогнать валы» ещё раз';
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

  // учебная «поломка» верхней камеры: оси сдвинуты, цвета слишком строгие. Разово, чтобы «было → стало» у автоподгонки было видно
  let spoiled = false;
  const spoil = () => {
    if (spoiled || !added(UP)) return;
    spoiled = true;
    mdEdit(() => {
      rods(UP).forEach((z, i) => {
        z.center = [z.center[0] + (i ? -24 : 22), z.center[1] + (i ? 18 : -16)];
        z.red_hsv = [12, 170, 90, 90];
        z.blue_hsv = [88, 130, 100, 100];
      });
    }, true);
  };

  const openDet = (title) => [...document.querySelectorAll('details.md-det')].find((d) => d.querySelector('summary') && d.querySelector('summary').textContent.trim().startsWith(title)) || null;
  const detOpen = (title) => { const d = openDet(title); return !!(d && d.open); };
  const pairBox = (pid) => document.querySelector('[data-shpair="' + pid + '"]');
  const tabOpen = () => MD.tab === 'shafts';
  const toTab = () => (!tabOpen() ? [[rodsTab(), 'вкладка «Валы»']] : []);
  // кнопка «+ пересвет» первого нижнего вала, у которого отражатель ещё не задан
  const tipBtn = () => {
    const z = rods(DOWN).find((q) => !(q.tip_hsv || []).length);
    return z ? document.querySelector('[data-shcol="' + DOWN + '/' + z.id + '"] [data-f="tipwhite"]') : null;
  };

  // оси и добавление валов: одни и те же шаги для верхней и нижней камеры
  const focusStep = (id) => ({
    title: 'Выберите ' + (id === DOWN ? 'нижнюю' : 'верхнюю') + ' камеру',
    text: 'Нажмите на ' + (id === DOWN ? 'левую' : 'правую') + ' плитку: это ' + NOM[id] + ' камера. Панель КЗ работает с той камерой, что выбрана.',
    why: 'У каждой камеры своя разметка, свои цвета и своя подгонка. Верхний и нижний валы — две отдельные камеры.',
    target: () => [[tile(id), NOM[id] + ' камера']], point: () => tile(id),
    done: () => focused() === id || added(id),
    status: () => (focused() === id ? NOM[id] + ' камера выбрана' : 'выбрана другая камера'),
  });
  const axesStep = (id) => ({
    title: 'Отметьте две оси: ' + NOM[id] + ' камера',
    text: 'Кликните по оси первого вала слева: это середина палки, где сходятся красная и синяя половины (мышка покажет). Потом второго справа. Круг должен чуть выходить за концы палки, но не задевать соседний вал: радиус подправьте ползунком. Ошиблись — правой кнопкой уберите точку.',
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
  const runStep = (id, title, text, why) => ({
    title, text, why, target: acLight(id), point: () => acPoint(id), pause: 3000,
    done: () => acApplied(id), status: () => acStatus(id),
  });
  const part = (n, list) => list.map((s) => Object.assign({}, s, { title: 'Часть ' + n + ' · ' + s.title }));

  const part1 = [
    {
      title: 'Одна камера', enter: () => { if (typeof SHAC !== 'undefined') SHAC.sec = 120; },
      text: 'Урок в двух частях. Часть 1: одна камера, верхняя (правая плитка). Разметим два вала, проверим скорость и научим программу находить палки после того, как камеру «задели». Часть 2: добавим нижнюю камеру и сравним верх с низом. Нажмите «Далее»: потом урок будет переходить дальше сам.',
      why: 'Это учебные камеры: вместо живой картинки идёт запись с завода. Настоящие настройки и ПЛК тренажёр не трогает.',
      target: () => [[tile(UP), 'верхняя камера: с неё начинаем']],
    },
    {
      title: 'Валы готовят руками',
      text: 'Посмотрите на палки: каждая окрашена в два цвета, красный конец и синий. На концах приклеены светоотражающие метки, они блестят белым или жёлтым. Нажмите «Далее».',
      why: 'Мало поставить камеру: обычная камера и компьютерное зрение плохо находят серую палку на сером железе. Цвет и метки делают руками на заводе, и от этой работы зависит, будет ли программа видеть палку днём и ночью.',
      target: () => [[tile(UP), 'красный и синий конец, метка на конце']],
    },
    UI.openPanel(),
    focusStep(UP),
    UI.openMark('rods', 'Валы', 'У валов своя разметка: ось и круг, внутри которого программа ищет палку.', () => rods(UP).length > 0),
    axesStep(UP),
    addStep(UP),
    {
      title: 'Вкладка «Валы»: имена и ряд',
      text: 'Откройте вкладку «Валы». Вверху «Ряды камер»: верхней камере задан верхний ряд. Валы названы по номеру: Вал 1 слева на кадре, Вал 2 справа. Потом нажмите «Далее».',
      why: 'Ряд нужен, чтобы позже сопоставить валы верха и низа. Номер вала берётся по положению оси в кадре, поэтому в обоих рядах Вал 1 стоит слева, Вал 2 справа.',
      target: () => (!tabOpen() ? [[rodsTab(), 'вкладка «Валы»']] : [[openDet('Ряды камер'), 'ряд у камеры'], [tile(UP), '']]),
      point: () => (!tabOpen() ? rodsTab() : null),
      status: () => (tabOpen() ? 'вкладка открыта, прочитайте и нажмите «Далее»' : 'откройте вкладку «Валы»'),
    },
    {
      title: 'Цвета палок: что видит программа',
      text: 'Раскройте блок «Цвета палок» (внизу вкладки). У каждого вала картинка-маска: красные точки — то, что принято за красный конец, голубые — за синий. Двигайте ползунки и смотрите, как меняется маска. Потом нажмите «Далее».',
      why: 'Палка ловится по цвету. Если маска пустая, палка пропадает, если в ней корпус и фон, программа ловит лишнее. Пипетка берёт цвет прямо с палки, а «не ловить» вырезает мешающий цвет.',
      target: () => (!tabOpen() ? toTab() : [[openDet('Цвета палок') && openDet('Цвета палок').querySelector('summary'), 'раскройте «Цвета палок»']]),
      point: () => (!tabOpen() ? rodsTab() : (!detOpen('Цвета палок') && openDet('Цвета палок') ? openDet('Цвета палок').querySelector('summary') : null)),
      status: () => (detOpen('Цвета палок') ? 'блок открыт: поиграйте ползунками и нажмите «Далее»' : 'раскройте блок «Цвета палок»'),
    },
    {
      title: 'Скорость валов', pause: 4000,
      text: 'На плитке у каждого вала плашка: имя, скорость и направление, ниже углы красного и синего концов. Метки на концах палки показывают, что именно нашла программа. Подождите, пока посчитается скорость.',
      why: 'Зелёная рамка — палка найдена. Вал 1 и Вал 2 крутятся навстречу друг другу, поэтому стрелки у них разные.',
      target: () => [[tile(UP), 'рамка, метки на концах палки и плашка']],
      done: (ctx) => ctx.sinceStep > 12 && rowTurning(UP),
      status: () => (rowTurning(UP) ? 'оба вала видны и крутятся' : 'палок видно: ' + seenCount([UP]) + ' из 2, жду скорость'),
    },
    {
      title: 'Камеру задели', enter: spoil, pause: 6000,
      text: 'Представим, что камеру задели: оси сдвинулись, цвета перестали подходить. Урок сам сдвинул оси и сделал цвета строже. Посмотрите: круги ушли с палок, рамки покраснели, часть валов «не видна».',
      why: 'Так бывает после чистки, ремонта или смены света. Подбирать цвета, ось и радиус руками долго, для этого сделана автоподгонка.',
      target: () => [[tile(UP), 'круги мимо палок']],
      done: (ctx) => ctx.sinceStep > 8, status: () => 'палок видно: ' + seenCount([UP]) + ' из 2',
    },
    {
      title: 'Автоподгонка: как она работает',
      text: 'Откройте вкладку «Валы», блок «Автоподгонка». Программа запишет вращение палок, потом переберёт разные значения: цвет красной и синей половин, центр оси, радиус, размер кончика. Каждый вариант пробует на записи и «щупает» его, сколько кадров палка находится. Выбирает лучший.',
      why: 'Человек тут не нужен, нужна запись. Ничего двигать не надо, палки крутятся сами. Результат применяет только ваша кнопка, прежние настройки остаются в резервной копии.',
      target: () => (!tabOpen() ? toTab() : [[openDet('Автоподгонка'), 'блок «Автоподгонка»']]),
      point: () => (!tabOpen() ? rodsTab() : null),
      status: () => (tabOpen() ? 'прочитайте и нажмите «Далее»' : 'откройте вкладку «Валы»'),
    },
    runStep(UP, 'Подгонка верхней камеры', 'В блоке верхней камеры нажмите «Подогнать валы». Идёт запись (2 минуты) и подбор, это несколько минут. Когда появится результат, нажмите «Применить».', 'Смотрите на строку «найдена до → после»: доля кадров, где палка найдена. Полоска показывает, в каких секторах угла палка терялась. На заводе подгонку запускают после сдвига камеры или смены света.'),
    {
      title: 'Первая часть пройдена',
      text: 'Одна камера настроена: оси, цвета и подгонка. Но по одной камере не увидеть, что вал провернуло относительно вала другого ряда. Во второй части добавим нижнюю камеру и сравним верх с низом. Нажмите «Далее».',
      why: 'Скорость вала одной камеры говорит, что он крутится. Разность верха и низа говорит, что валы идут в такт.',
      target: () => [[tile(UP), 'верхняя камера готова'], [tile(DOWN), 'теперь она']],
    },
  ];

  const part2 = [
    {
      title: 'Две камеры',
      text: 'Теперь нижняя камера (левая плитка). Те же шаги: оси, круги, цвета. Потом из двух камер получится четыре вала, а между верхом и низом появится разность.',
      why: 'Верх и низ смотрят на одну машину с разных сторон, поэтому «ноль» у них разный. Это учтёт эталон.',
      target: () => [[tile(DOWN), 'нижняя камера'], [tile(UP), 'верхняя уже готова']],
    },
    focusStep(DOWN),
    UI.openMark('rods', 'Валы', 'Нижняя камера размечается так же, как верхняя.', () => rods(DOWN).length > 0),
    axesStep(DOWN),
    addStep(DOWN),
    {
      title: 'Вкладка «Валы»: ряды',
      text: 'Откройте вкладку «Валы». В «Рядах камер» нижней камере задан нижний ряд, верхней верхний. Теперь четыре вала: у каждого ряда свой Вал 1 слева и Вал 2 справа. Потом нажмите «Далее».',
      why: 'Вал 1 нижнего ряда сравнивается с Валом 1 верхнего, Вал 2 с Валом 2. Без заданного ряда пары между верхом и низом не считаются.',
      target: () => (!tabOpen() ? [[rodsTab(), 'вкладка «Валы»']] : [[openDet('Ряды камер'), 'ряд у каждой камеры'], [tile(DOWN), '']]),
      point: () => (!tabOpen() ? rodsTab() : null),
      status: () => (tabOpen() ? 'вкладка открыта, прочитайте и нажмите «Далее»' : 'откройте вкладку «Валы»'),
    },
    {
      title: 'Светоотражатели',
      text: 'У обоих нижних валов в строке «Светоотражатели» нажмите «+ пересвет»: так программа узнаёт метку на конце палки, белую под светом. У верхней камеры метки жёлтые, их добавляют пипеткой по кончику; тут цвета хватает.',
      why: 'Метка видна там, где цвет теряется, и держит угол точнее. Жёлтые метки добавляют пипеткой по кончику. Неподвижные блики (люк, лампа) программа отсеивает сама, пока вал крутится.',
      target: () => {
        const b = tipBtn();
        return b ? [[b, 'нажмите «+ пересвет»']] : toTab().concat([[openDet('Цвета палок') && openDet('Цвета палок').querySelector('summary'), 'раскройте «Цвета палок»']]);
      },
      point: tipBtn,
      done: () => rods(DOWN).length >= 2 && rods(DOWN).every((z) => (z.tip_hsv || []).length > 0) && saved(),
      status: () => 'отражатели заданы у ' + rods(DOWN).filter((z) => (z.tip_hsv || []).length).length + ' из 2 нижних валов',
    },
    {
      title: 'Вести по отражателям',
      text: 'Выберите нижнюю камеру (левая плитка). Под кнопкой «Разметить» появился переключатель «вести»: выберите «по отражателям».',
      why: 'По цвету палка теряется (бирюзовый корпус, красная шестерня), а отражатель в свете виден всегда. Цвет в этом режиме только подсказывает, где красный конец.',
      target: () => (focused() !== DOWN ? [[tile(DOWN), 'выберите нижнюю камеру']] : [[byId('mdLead'), 'вести: по цвету / по отражателям']]),
      point: () => { if (focused() !== DOWN) return tile(DOWN); const b = byId('mdLead'); return b && b.querySelector('button[data-v="1"]'); },
      done: () => rods(DOWN).length > 0 && rods(DOWN).every((z) => z.tip_lead) && saved(),
      status: () => (rods(DOWN).length && rods(DOWN).every((z) => z.tip_lead) ? 'ведёт по отражателям' : 'выберите «по отражателям»'),
    },
    {
      title: 'Проверка: четыре вала', pause: 5000,
      text: 'Под каждым валом написана скорость и направление. Подождите, пока посчитается скорость у всех четырёх.',
      why: 'Зелёная рамка — палка найдена. Вал 1 и Вал 2 каждого ряда крутятся навстречу друг другу.',
      target: () => [[tile(DOWN), 'нижние валы'], [tile(UP), 'верхние валы']],
      done: (ctx) => ctx.sinceStep > 20 && seenCount(CAMS) === 4,
      status: (ctx) => (seenCount(CAMS) === 4 ? 'все четыре вала видны' + (ctx.sinceStep <= 20 ? ' · посмотрите ещё ' + Math.ceil(20 - ctx.sinceStep) + ' с' : '') : 'палок видно: ' + seenCount(CAMS) + ' из 4'),
    },
    {
      title: 'Разность валов между рядами', pause: 4000,
      text: 'Прокрутите вкладку «Валы» до пар. Вал 1: верх и низ, Вал 2: верх и низ. Δ угла — на сколько градусов верхний вал отстал или убежал от нижнего.',
      why: 'Ради этого всё и затевалось: валы верха и низа должны идти в такт, и по камерам это видно только через разность. Если один вал провернуло, Δ начнёт расти. Δ скорости показывает, что один крутится быстрее.',
      target: () => (!tabOpen() ? toTab() : [[pairBox('lnv'), 'Вал 1: верх и низ'], [pairBox('rnv'), 'Вал 2: верх и низ']]),
      point: () => (!tabOpen() ? rodsTab() : null),
      done: (ctx) => ctx.sinceStep > 6 && CROSS.every((p) => pair(p) && pair(p).valid),
      status: () => (CROSS.every((p) => pair(p) && pair(p).valid) ? 'Δ угла: ' + CROSS.map((p) => num(pair(p).angle_diff, 1) + '°').join(' и ') + ' (пока без эталона)' : 'жду все четыре вала'),
    },
    {
      title: 'Виджет «разность валов»',
      text: 'В верхней панели нажмите значок виджета: четыре круга валов с углами и разности пар. Окно можно перетащить, колесо мыши меняет размер.',
      why: 'То же, что на вкладке, но видно сразу, без панели КЗ: верх, низ, Вал 1 и Вал 2.',
      target: () => [[byId('multiShaftsBtn'), 'значок виджета']], point: () => byId('multiShaftsBtn'),
      done: () => typeof SHW !== 'undefined' && !!SHW.open,
      status: () => (typeof SHW !== 'undefined' && SHW.open ? 'виджет открыт' : 'виджет закрыт'),
    },
    {
      title: 'Эталон: ноль разности', pause: 3000,
      text: 'Камеры смотрят под разными углами, поэтому «ноль» у каждой пары свой. У обеих пар (Вал 1 и Вал 2) нажмите «эталон = среднее за период». Валы идут как обычно, точно ловить ноль не нужно.',
      why: 'Эталон снимают, когда валы стоят в нужном положении. После него Δ показывает отклонение от этого положения, и именно оно идёт в тревогу и в ПЛК. Сдвинули камеру: эталон снимают заново.',
      target: () => (!tabOpen() ? toTab() : CROSS.map((p) => [pairBox(p) && pairBox(p).querySelector('[data-f="calibavg"]'), 'эталон ' + CROSS_NAME[p]])),
      point: () => {
        if (!tabOpen()) return rodsTab();
        const p = CROSS.find((q) => pairCfg(q) && Math.abs(pairCfg(q).ref) < 0.01);
        return p ? pairBox(p).querySelector('[data-f="calibavg"]') : null;
      },
      done: () => CROSS.every((p) => pairCfg(p) && Math.abs(pairCfg(p).ref) >= 0.01) && saved(),
      status: () => 'эталон: ' + CROSS.map((p) => (pairCfg(p) ? num(pairCfg(p).ref, 1) + '°' : '–')).join(' и ') + (CROSS.every((p) => pairCfg(p) && Math.abs(pairCfg(p).ref) >= 0.01) ? '' : ' · если «мало данных», подождите полминуты'),
    },
    {
      title: 'Автокоррекция: волна за оборот',
      text: 'У каждой пары два графика: Δ угла без коррекции и с ней. Без коррекции Δ качается за оборот вала, с коррекцией держится около нуля. Включена по умолчанию. Нажмите «Далее».',
      why: 'Волна за оборот — перекос камер, он повторяется. Сервис выучивает её по скользящему окну и вычитает, а настоящий разъезд валов в неё не уходит и виден сразу. Тревога и запись в ПЛК идут по Δ с коррекцией.',
      target: () => (!tabOpen() ? toTab() : [[pairBox('lnv') && pairBox('lnv').querySelector('.md-mx2'), 'без коррекции и с ней'], [pairBox('lnv') && pairBox('lnv').querySelector('[data-f="learn"]'), 'автокоррекция']]),
      point: () => (!tabOpen() ? rodsTab() : null),
    },
    {
      title: 'Допуск и тревога',
      text: 'У пары «Вал 1: верх и низ» впишите «допуск угла» 10. Теперь, когда Δ дойдёт до 10°, загорится тревога пары.',
      why: 'Допуск 0 — тревога выключена. Рядом есть допуск скорости и тревога «вал стоит» в блоке «Время кадров». В ПЛК тревоги и разности уходят регистрами; в тренажёре запись в ПЛК выключена.',
      target: () => (!tabOpen() ? toTab() : [[pairBox('lnv') && pairBox('lnv').querySelector('[data-f="tol_angle"]'), 'допуск угла'], [pairBox('lnv') && pairBox('lnv').querySelector('.cv-bit'), 'тревога пары']]),
      point: () => (!tabOpen() ? rodsTab() : pairBox('lnv') && pairBox('lnv').querySelector('[data-f="tol_angle"]')),
      done: () => !!pairCfg('lnv') && pairCfg('lnv').tol_angle > 0 && saved(),
      status: () => (pairCfg('lnv') && pairCfg('lnv').tol_angle > 0 ? 'допуск ' + num(pairCfg('lnv').tol_angle, 1) + '°' : 'допуск не задан'),
    },
    {
      title: 'Время кадров',
      text: 'Блок «Время кадров»: у каждой камеры своя задержка кадра, и углы двух камер сравниваются по времени съёмки. Здесь же «оценка расхождения камер». Нажмите «Далее».',
      why: 'Камера отдаёт кадр с задержкой в секунды, у разных камер она разная. Если её не учесть, Δ покажет «разъезд», которого нет. Задержку меряют скриптом cam_latency_check, а потом вписывают в поле камеры.',
      target: () => (!tabOpen() ? toTab() : [[openDet('Время кадров'), 'блок «Время кадров»']]),
      point: () => (!tabOpen() ? rodsTab() : null),
    },
    {
      title: 'Сторож автоподгонки',
      text: 'В блоке «Автоподгонка» включите «следить и подгонять сам» у любой камеры.',
      why: 'Раз в 30 минут сервис смотрит, как часто палка находится. Если реже порога, сам запускает подгонку, применяет, когда стало заметно лучше, и через 30 минут сверяет: стало хуже, вернёт прежние настройки. Всё пишется в журнал. На учебных камерах сторож ничего не запустит: он ждёт накопленной истории.',
      target: () => (!tabOpen() ? toTab() : CAMS.map((id) => [document.querySelector('[data-md="shac"][data-cam="' + id + '"][data-f="watch"]'), 'сторож ' + NAME[id] + ' камеры'])),
      point: () => (!tabOpen() ? rodsTab() : document.querySelector('[data-md="shac"][data-f="watch"]')),
      done: () => CAMS.some((id) => cam(id) && cam(id).autocal_watch && cam(id).autocal_watch.on) && saved(),
      status: () => (CAMS.some((id) => cam(id) && cam(id).autocal_watch && cam(id).autocal_watch.on) ? 'сторож включён' : 'сторож выключен'),
    },
    {
      title: 'Готово', finish: true,
      text: 'Вы разметили два ряда валов, подобрали цвета и отражатели, прогнали автоподгонку, сняли эталон и проверили разность верха и низа. На настоящих камерах порядок тот же.',
      why: 'Запомните: валы готовят руками (два цвета и метки), центр точно на оси, круг чуть дальше концов палки; после сдвига камеры запускают автоподгонку и снимают эталон; смотрят на Δ между рядами, а не только на скорость.',
      target: () => [[tile(DOWN), 'итог'], [tile(UP), '']],
    },
  ];

  const steps = part(1, part1).concat(part(2, part2));
  window.TRAINER_LESSONS.shafts = { title: 'Валы', frame: [1280, 720], aspect: '1280 / 720', clips: {}, steps, start: renameShafts };
})();
