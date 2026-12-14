// Урок «Валы · часть 2» (раздел закрыт замком, пока не пройдена часть 1; общие помощники — window.TRAINER_SHAFTS из lesson-shafts.js).
// Обе камеры в начале урока уже размечены так, как ученик размечал верхнюю в части 1: два вала, оси, круги, метки на концах палок, ведение по ним, группа синхронности.
// Здесь только разность валов: вкладка «Валы» (пары), виджет «разность валов», эталон (ноль разности), допуск, сторож подгонки.
(() => {
  const H = window.TRAINER_SHAFTS;
  if (!H) return;
  const { UI, UP, DOWN, CAMS, AXES, RADIUS, TIP_KEY, cam, rods, tile, rodsTab, num, saved, byId, seeStatus, pair, pairCfg, CROSS, CROSS_NAME,
    soft, pairBox, tabOpen, toTab, ringMarks } = H;

  // ---- обе камеры из части 1: два вала с метками, ведут по ним ----
  // Верхняя: метки из того, что ученик выбрал в части 1 (жёлтые по умолчанию). Нижняя: всегда жёлтые: замер на ролике shafts_down.mp4 показал, что
  // белые метки («пересвет») у нижней камеры дают разворот палки на 180° (разность пары ±170…180°), а жёлтые и без меток — нет.
  const YELLOW = [19, 39, 130, 255, 215, 255];        // метка жёлтая (H≈28–31, яркость 255)
  let seeded = false, tries = 0, seedTimer = null;
  const seedAll = () => {
    if (seeded || ++tries > 120) { clearInterval(seedTimer); return; }
    const T = window.TRAINER;
    if (!T || T.lesson !== 'shafts2') { clearInterval(seedTimer); return; }       // заготовка только в части 2
    const cs = CAMS.map(cam);
    if (cs.some((c) => !c || !c.zones) || typeof mdEdit !== 'function' || typeof mkFreeId !== 'function') return;
    seeded = true;
    clearInterval(seedTimer);
    let upTips = null;
    try { upTips = JSON.parse(T.realStore.getItem(TIP_KEY)); } catch (e) { upTips = null; }
    if (!Array.isArray(upTips) || !upTips.length) upTips = [YELLOW];
    const tipsOf = { [UP]: upTips, [DOWN]: [YELLOW] };
    mdEdit(() => {
      CAMS.forEach((id) => {
        if (rods(id).length >= 2) return;
        const c = cam(id), tips = tipsOf[id];
        const fs = c.frame_size || [1280, 720], r = (RADIUS[id][0] + RADIUS[id][1]) / 2 * fs[0] / 1280;
        c.frame_size = fs;
        const ids = [mkFreeId(c, 'rod'), null];
        const mk = (rid, name, a) => ({ id: rid, name, enabled: true, type: 'cycle', metric: 'flow', points: [], on: 0, off: 0, invert: false, track_flow: false, smooth: 3,
          frames_to_on: 1, frames_to_off: 1, blur: 0, flicker_comp: false, out: null, center: [a[0] * fs[0] / 1280, a[1] * fs[1] / 720], radius: r,
          tip_hsv: tips.map((t) => t.slice()), tip_lead: true });
        c.zones.push(mk(ids[0], 'Вал 1', AXES[id][0]));
        ids[1] = mkFreeId(c, 'rod');
        c.zones.push(mk(ids[1], 'Вал 2', AXES[id][1]));
        c.groups = c.groups || [];
        c.groups.push({ id: mkFreeId(c, 'sync'), name: 'Синхронность валов', type: 'mirror', zones: ids, mode: 'mirror', ref: 0, tol: 10, frames_to_on: 3, frames_to_off: 5, out: null });
      });
    }, true);
  };
  seedTimer = setInterval(seedAll, 500);

  const lightPair = (p) => pairBox(p) && pairBox(p).querySelector('[data-f="calibavg"]');
  const widgetOpen = () => typeof SHW !== 'undefined' && !!SHW.open;
  const widgetEl = () => (typeof SHW !== 'undefined' ? SHW.el : null);

  const steps = [
    {
      title: 'Обе камеры уже размечены',
      text: 'Валы · часть 2. Обе камеры уже размечены так же, как вы размечали верхнюю в первой части: на каждой два вала, круги на осях, метки на концах палок, ведение по меткам. Разметку повторять не надо: займёмся тем, ради чего камер две, — разностью валов между верхним и нижним рядом. Нажмите «Далее».',
      why: 'Валы верха и низа должны идти в такт, и по двум камерам это видно только через разность углов пар. Нижняя камера смотрит с другой стороны, поэтому ноль у пар свой: его потом задаёт эталон.',
      target: () => [[tile(DOWN), 'нижняя камера: размечена'], [tile(UP), 'верхняя камера: размечена']], watch: ringMarks(DOWN),
    },
    UI.openPanel(),
    {
      title: 'Разность валов между рядами', pause: 4000,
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
      text: 'Вы посмотрели разность валов между рядами, открыли виджет, сняли эталон и задали допуск. На настоящих камерах порядок тот же.',
      why: 'Запомните: после сдвига камеры запускают автоподгонку и снимают эталон заново; смотрят на Δ между рядами, а не только на скорость.',
      target: () => [[tile(DOWN), 'итог'], [tile(UP), '']],
    },
  ];

  window.TRAINER_LESSONS.shafts2 = { title: 'Валы · часть 2', frame: [1280, 720], aspect: '1280 / 720', clips: {}, steps, start: H.renameShafts };
})();
