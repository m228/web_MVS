// Урок «Валы · часть 2» (раздел закрыт замком, пока не пройдена часть 1; общие помощники — window.TRAINER_SHAFTS из lesson-shafts.js).
// Начинается, как и часть 1, с отражателей: нижняя камера, где по одному цвету палка теряется, потом метки и видимость «с метками».
// Верхняя камера в начале урока уже размечена (оси, метки, ведение по ним: цвета меток берутся из того, что ученик выбрал в части 1).
// Дальше: виджет «разность валов» (что в нём настраивается и чего нет), эталон, допуск, сторож подгонки.
(() => {
  const H = window.TRAINER_SHAFTS;
  if (!H) return;
  const { UI, UP, DOWN, CAMS, AXES, RADIUS, TIP_KEY, TIP_WHITE, cam, rods, tile, rodsTab, num, saved, byId, seenCount, pair, pairCfg, CROSS, CROSS_NAME,
    soft, seeStatus, pipOpen, pipTarget, pipPoint, tipsSet, tipsCount, tipBtn, pairBox, tabOpen, toTab, colorsChain, colorsPoint, ringMarks, insetHtml, focusStep, axesStep, addStep, leadStep } = H;

  // ---- верхняя камера из части 1: два вала с метками, ведут по ним ----
  const YELLOW = [19, 39, 130, 255, 215, 255];        // на случай, если часть 1 не проходили: метка верхней камеры жёлтая (H≈28–31, яркость 255)
  let seeded = false, tries = 0;
  const seedUp = () => {
    if (seeded || ++tries > 120) { clearInterval(seedTimer); return; }       // eslint-disable-line no-use-before-define
    const c = cam(UP);
    if (!c || !c.zones || typeof mdEdit !== 'function' || typeof mkFreeId !== 'function') return;
    seeded = true;
    clearInterval(seedTimer);                                                // eslint-disable-line no-use-before-define
    if (rods(UP).length >= 2) return;
    let tips = null;
    try { tips = JSON.parse(window.TRAINER.realStore.getItem(TIP_KEY)); } catch (e) { tips = null; }
    if (!Array.isArray(tips) || !tips.length) tips = [YELLOW];
    const fs = c.frame_size || [1280, 720], r = (RADIUS[UP][0] + RADIUS[UP][1]) / 2 * fs[0] / 1280;
    mdEdit(() => {
      c.frame_size = fs;
      const ids = [mkFreeId(c, 'rod'), null];
      const mk = (id, name, a) => ({ id, name, enabled: true, type: 'cycle', metric: 'flow', points: [], on: 0, off: 0, invert: false, track_flow: false, smooth: 3,
        frames_to_on: 1, frames_to_off: 1, blur: 0, flicker_comp: false, out: null, center: [a[0] * fs[0] / 1280, a[1] * fs[1] / 720], radius: r,
        tip_hsv: tips.map((t) => t.slice()), tip_lead: true });
      c.zones.push(mk(ids[0], 'Вал 1', AXES[UP][0]));
      ids[1] = mkFreeId(c, 'rod');
      c.zones.push(mk(ids[1], 'Вал 2', AXES[UP][1]));
      c.groups = c.groups || [];
      c.groups.push({ id: mkFreeId(c, 'sync'), name: 'Синхронность валов', type: 'mirror', zones: ids, mode: 'mirror', ref: 0, tol: 10, frames_to_on: 3, frames_to_off: 5, out: null });
    }, true);
  };
  const seedTimer = setInterval(seedUp, 500);

  // ---- замер: как часто обе палки нижней камеры были видны «по цвету» и «с метками» (только показываем, шаги от него не зависят) ----
  const M = { phase: '', color: [0, 0], tips: [0, 0] };       // [секунд всего, секунд обе палки видны]
  setInterval(() => {
    const m = M[M.phase];
    if (!m || rods(DOWN).length < 2) return;
    m[0] += 1;
    if (seenCount([DOWN]) === 2) m[1] += 1;
  }, 1000);
  const share = (m) => (m[0] ? Math.round(100 * m[1] / m[0]) + ' %' : '–');
  const phase = (p) => () => { M.phase = p; };

  const lightPair = (p) => pairBox(p) && pairBox(p).querySelector('[data-f="calibavg"]');
  const widgetOpen = () => typeof SHW !== 'undefined' && !!SHW.open;
  const widgetEl = () => (typeof SHW !== 'undefined' ? SHW.el : null);

  const steps = [
    {
      title: 'Две камеры: сначала метки', inset: DOWN, extra: () => insetHtml(DOWN), enter: phase(''),
      text: 'Валы · часть 2. Начнём, как и в первой части, с отражателей, теперь на нижней камере: во врезке видно метки на концах палок (розовым подсвечены самые яркие точки). Верхняя камера уже размечена: оси, метки и ведение по ним взяты из части 1. Нажмите «Далее».',
      why: 'Нижняя камера смотрит на палки с другой стороны: корпус бирюзовый, на валу красная шестерня. Цвет тут легко путается, и это хорошо видно, если сравнить палку без меток и с метками.',
      target: () => [[tile(DOWN), 'нижняя камера: метки на концах палок'], [tile(UP), 'верхняя уже размечена']], watch: ringMarks(DOWN),
    },
    UI.openPanel(),
    focusStep(DOWN),
    UI.openMark('rods', 'Валы', 'Нижняя камера размечается так же, как верхняя.', () => rods(DOWN).length > 0),
    axesStep(DOWN),
    addStep(DOWN),
    {
      title: 'Без отражателей: только цвет', enter: phase('color'), pause: 3000,
      text: 'У нижних валов метки пока не заданы: программа ищет палку только по цвету. Посмотрите нижнюю плитку полминуты: зелёная рамка — палка найдена, красная — нет. Урок считает, как часто обе палки были найдены.',
      why: 'На заводе по одному цвету палки теряются: бирюзовый корпус и красная шестерня путают цвет, красно-синяя покраска помогла не сильно. Цифра ниже — не оценка вам: это то, что реально видно на этой записи.',
      target: () => [[tile(DOWN), 'рамки и плашки нижних валов']],
      done: soft(() => true, 25, 25),
      status: (ctx) => seeStatus([DOWN]) + ' · обе найдены ' + share(M.color) + ' времени' + (ctx.sinceStep < 25 ? ' · смотрите ещё ' + Math.ceil(25 - ctx.sinceStep) + ' с' : ''),
    },
    {
      title: 'Светоотражатели нижней камеры', inset: DOWN, extra: () => insetHtml(DOWN), enter: phase(''),
      text: 'У нижних валов метки белые под светом. Вкладка «Валы» → «Цвета палок» → строка «Светоотражатели»: у каждого вала нажмите «+ пересвет» (белое под прожектором) или пипеткой кликните по метке, как в части 1.',
      why: 'Метка видна там, где цвет теряется, и держит угол точнее. Неподвижные блики (люк, лампа) программа отсеивает сама, пока вал крутится.',
      target: () => (pipOpen() ? pipTarget(DOWN) : colorsChain(() => tipBtn(DOWN, TIP_WHITE) || tipBtn(DOWN, H.TIP_PIP), 'нажмите «+ пересвет»')()),
      point: () => (pipOpen() ? pipPoint(DOWN) : colorsPoint(() => tipBtn(DOWN, TIP_WHITE) || tipBtn(DOWN, H.TIP_PIP))()),
      done: () => tipsSet(DOWN) && saved() && !pipOpen(),
      status: () => 'метки заданы у ' + tipsCount(DOWN) + ' из 2 нижних валов',
    },
    leadStep(DOWN),
    {
      title: 'С отражателями: видно лучше', enter: phase('tips'), pause: 3000,
      text: 'Те же полминуты, теперь по меткам. Смотрите нижнюю и верхнюю плитки: рамки, жёлтые точки на концах палок, скорость под каждым валом.',
      why: 'Для сравнения: сколько времени обе нижние палки были найдены только по цвету и сколько с метками. Если на записи разницы нет, так тоже бывает: на заводе она заметна ночью и при смене света.',
      target: () => [[tile(DOWN), 'нижние валы'], [tile(UP), 'верхние валы']],
      done: soft(() => true, 25, 25),
      status: (ctx) => 'по цвету обе были видны ' + share(M.color) + ', с метками ' + share(M.tips) + ' · ' + seeStatus(CAMS) + (ctx.sinceStep < 25 ? ' · ещё ' + Math.ceil(25 - ctx.sinceStep) + ' с' : ''),
    },
    {
      title: 'Разность валов между рядами', enter: phase(''), pause: 4000,
      text: 'Теперь четыре вала. Прокрутите вкладку «Валы» до пар: Вал 1 верх и низ, Вал 2 верх и низ. Δ угла — на сколько градусов верхний вал отстал или убежал от нижнего.',
      why: 'Ради этого всё и затевалось: валы верха и низа должны идти в такт, и по камерам это видно только через разность. Если один вал провернуло, Δ начнёт расти. Δ скорости показывает, что один крутится быстрее.',
      target: () => (!tabOpen() ? toTab() : [[pairBox('lnv'), 'Вал 1: верх и низ'], [pairBox('rnv'), 'Вал 2: верх и низ']]),
      point: () => (!tabOpen() ? rodsTab() : null),
      done: soft(() => CROSS.every((p) => pair(p) && pair(p).valid), 6, 30),
      status: () => (CROSS.every((p) => pair(p) && pair(p).valid) ? 'Δ угла: ' + CROSS.map((p) => num(pair(p).angle_diff, 1) + '°').join(' и ') + ' (пока без эталона)' : 'ещё считается · ' + seeStatus(CAMS)),
    },
    {
      title: 'Виджет «разность валов»',
      text: 'В верхней панели нажмите значок виджета: четыре круга валов с углами и разности пар.',
      why: 'То же, что на вкладке, но видно сразу, без панели КЗ: верх, низ, Вал 1 и Вал 2. Жёлтые точки на концах стрелок — метки видны.',
      target: () => [[byId('multiShaftsBtn'), 'значок виджета']], point: () => byId('multiShaftsBtn'),
      done: widgetOpen,
      status: () => (widgetOpen() ? 'виджет открыт' : 'виджет закрыт'),
    },
    {
      title: 'Виджет: что в нём настраивается',
      text: 'Настроек у виджета три. 1) Переключатель «авто / сырые» внизу: разности после автокоррекции или без неё. Нажмите на него. 2) Окно можно перетащить за любое место. 3) Колесо мыши над виджетом меняет размер. Крестик справа вверху закрывает окно.',
      why: '«Авто»: разности без волны за оборот (перекос камер, повторяется каждый оборот), около нуля. «Сырые»: как есть, с волной. Тревога и запись в ПЛК идут по значению с коррекцией. Положение, размер и выбор «авто / сырые» виджет запоминает.',
      target: () => [[widgetEl(), 'переключатель «авто / сырые» внизу']], point: () => widgetEl(),
      done: () => typeof SHW !== 'undefined' && SHW.open && SHW.corr === false,
      status: () => (typeof SHW !== 'undefined' && SHW.corr === false ? 'переключено на «сырые»: разности с волной за оборот' : 'нажмите на «авто» внизу виджета'),
    },
    {
      title: 'Виджет: чего в нём нет',
      enter: () => { if (typeof SHW !== 'undefined' && SHW.corr === false) { SHW.corr = true; if (typeof shwSave === 'function') shwSave(); } },
      text: 'Вернули «авто». Чего в виджете нет: допуска и тревоги (их задают у пары на вкладке «Валы»), эталона (ноль разности), выбора камер и рядов, графиков и истории, записи в ПЛК. Он только показывает: углы, разности и красную рамку при тревоге. Нажмите «Далее».',
      why: 'Виджет нужен, чтобы глянуть на валы, не открывая панель КЗ. Всё, что нужно настроить, настраивают на вкладке «Валы»: этим и займёмся.',
      target: () => [[widgetEl(), 'виджет: только показ']],
    },
    {
      title: 'Эталон: ноль разности', pause: 3000,
      text: 'Камеры смотрят под разными углами, поэтому «ноль» у каждой пары свой. На вкладке «Валы» у обеих пар (Вал 1 и Вал 2) нажмите «эталон = среднее за период». Валы идут как обычно, точно ловить ноль не нужно.',
      why: 'Эталон снимают, когда валы стоят в нужном положении. После него Δ показывает отклонение от этого положения, и именно оно идёт в тревогу и в ПЛК. Сдвинули камеру: эталон снимают заново.',
      target: () => (!tabOpen() ? toTab() : CROSS.map((p) => [lightPair(p), 'эталон ' + CROSS_NAME[p]])),
      point: () => {
        if (!tabOpen()) return rodsTab();
        const p = CROSS.find((q) => pairCfg(q) && Math.abs(pairCfg(q).ref) < 0.01);
        return p ? lightPair(p) : null;
      },
      done: () => CROSS.every((p) => pairCfg(p) && Math.abs(pairCfg(p).ref) >= 0.01) && saved(),
      status: () => 'эталон: ' + CROSS.map((p) => (pairCfg(p) ? num(pairCfg(p).ref, 1) + '°' : '–')).join(' и ') + (CROSS.every((p) => pairCfg(p) && Math.abs(pairCfg(p).ref) >= 0.01) ? '' : ' · если «мало данных», подождите полминуты'),
    },
    {
      title: 'Допуск и тревога',
      text: 'У пары «Вал 1: верх и низ» впишите «допуск угла» 10. Теперь, когда Δ дойдёт до 10°, загорится тревога пары.',
      why: 'Допуск 0 — тревога выключена. Рядом есть допуск скорости и тревога «вал стоит» в блоке «Время кадров» (там же задержка кадра каждой камеры: углы сравниваются по времени съёмки). В ПЛК тревоги и разности уходят регистрами; в тренажёре запись в ПЛК выключена.',
      target: () => (!tabOpen() ? toTab() : [[pairBox('lnv') && pairBox('lnv').querySelector('[data-f="tol_angle"]'), 'допуск угла'], [pairBox('lnv') && pairBox('lnv').querySelector('.cv-bit'), 'тревога пары']]),
      point: () => (!tabOpen() ? rodsTab() : pairBox('lnv') && pairBox('lnv').querySelector('[data-f="tol_angle"]')),
      done: () => !!pairCfg('lnv') && pairCfg('lnv').tol_angle > 0 && saved(),
      status: () => (pairCfg('lnv') && pairCfg('lnv').tol_angle > 0 ? 'допуск ' + num(pairCfg('lnv').tol_angle, 1) + '°' : 'допуск не задан'),
    },
    {
      title: 'Сторож автоподгонки',
      text: 'В блоке «Автоподгонка» включите «следить и подгонять сам» у любой камеры.',
      why: 'Раз в 30 минут сервис смотрит, как часто палка находится. Если реже порога, сам запускает подгонку, применяет, когда стало заметно лучше, и через 30 минут сверяет: стало хуже, вернёт прежние настройки. Всё пишется в журнал. На учебных камерах сторож ничего не запустит: он ждёт накопленной истории.',
      target: () => (!tabOpen() ? toTab() : CAMS.map((id) => [document.querySelector('[data-md="shac"][data-cam="' + id + '"][data-f="watch"]'), 'сторож ' + H.NAME[id] + ' камеры'])),
      point: () => (!tabOpen() ? rodsTab() : document.querySelector('[data-md="shac"][data-f="watch"]')),
      done: () => CAMS.some((id) => cam(id) && cam(id).autocal_watch && cam(id).autocal_watch.on) && saved(),
      status: () => (CAMS.some((id) => cam(id) && cam(id).autocal_watch && cam(id).autocal_watch.on) ? 'сторож включён' : 'сторож выключен'),
    },
    {
      title: 'Готово', finish: true,
      text: 'Вы разметили два ряда валов, показали программе метки, сравнили палку без меток и с ними, посмотрели виджет, сняли эталон и задали допуск. На настоящих камерах порядок тот же.',
      why: 'Запомните: палку ведут по светоотражателям (по одному цвету она теряется), центр точно на оси, круг чуть дальше концов палки; после сдвига камеры запускают автоподгонку и снимают эталон; смотрят на Δ между рядами, а не только на скорость.',
      target: () => [[tile(DOWN), 'итог'], [tile(UP), '']],
    },
  ];

  window.TRAINER_LESSONS.shafts2 = { title: 'Валы · часть 2', frame: [1280, 720], aspect: '1280 / 720', clips: {}, steps, start: H.renameShafts };
})();
