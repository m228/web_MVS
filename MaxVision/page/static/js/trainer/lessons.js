// Уроки тренажёра. Раздел программы — свой урок. Шаг: что сделать (text), зачем (why), что подсветить (target),
// проверка (done — выполнено: урок сам идёт дальше), строка состояния (status), ролик на этом шаге (clip).
// target — что подсветить: элемент или несколько пар [элемент, подпись]; первая пара главная (к ней подвозится экран).
// point — куда ведёт нарисованная мышка: элемент, путь по кадру разметки ({ path } в пикселях ролика) или ничего.
// watch — метки поверх камеры: [{ pts, kind, text }]; pause — сколько показывать «выполнено» перед переходом, мс.
// Проверки смотрят на настоящее состояние страницы КЗ (MV, MD, MDL) — те же переменные, что и в обычной работе.
// точки зоны (в пикселях кадра, на котором размечали) -> точки экрана поверх картинки камеры в ячейке
window.TRAINER_UI = {
  CAM: 'rtsp_train',
  byId: (id) => document.getElementById(id),
  cam: () => (typeof mvCam === 'function' ? mvCam('rtsp_train') : null),
  tile: () => document.querySelector('[data-tile-screen]'),
  saved: () => !MV.dirty,
  // мышка «щёлкает» в точке кадра разметки: подъезжает снизу справа
  tap: ([x, y]) => ({ path: [[x + 90, y + 100], [x, y]], lead: true }),
  // первые три шага почти всех уроков
  intro(text, label) {
    return { title: 'Что будем делать', text: text + ' Нажмите «Далее»: потом урок будет переходить дальше сам.',
      why: 'Это учебная камера: вместо живой картинки идёт запись с завода. Настоящие настройки и ПЛК тренажёр не трогает.',
      target: () => [[this.tile(), label]] };
  },
  openPanel() {
    return { title: 'Откройте панель КЗ', text: 'Нажмите кнопку КЗ в меню камеры.', why: 'КЗ — компьютерное зрение. В этой панели разметка, значения и графики.',
      target: () => [[this.byId('multiMotionBtn'), 'кнопка КЗ']], point: () => this.byId('multiMotionBtn'), done: () => MV.dockOpen };
  },
  openMark(kind, name, why, already) {
    const tab = () => document.querySelector('[data-mm-kind="' + kind + '"]');
    return { title: 'Откройте разметку', text: 'Нажмите «Разметить», потом вкладку «' + name + '».', why,
      target: () => (!MD.mark ? [[this.byId('mdMark'), 'нажмите']] : [[tab(), 'вкладка «' + name + '»']]),
      point: () => (!MD.mark ? this.byId('mdMark') : tab()), done: () => !!(MD.mark && MD.mark.kind === kind) || already() };
  },
  // плитка камеры: у уроков про одну камеру она первая, у «Валов» две (нижняя и верхняя)
  tileIndex: (camId) => Math.max(0, (typeof state !== 'undefined' ? state.tiles : []).findIndex((t) => t && t.serial === camId)),
  tileOf(camId) { return document.querySelectorAll('[data-tile-screen]')[this.tileIndex(camId)] || null; },
  onScreen(points, cam) {
    const idx = cam ? this.tileIndex(cam.id) : 0;
    const el = document.querySelectorAll('[data-tile-screen]')[idx], g = typeof tileFrameGeom === 'function' ? tileFrameGeom(idx) : null;
    if (!el || !g || !cam || MD.mark) return null;
    const r = el.getBoundingClientRect();
    return zonePointsOnTile({ points }, cam, g).map(([x, y]) => [r.left + x, r.top + y]);
  },
};

// главы: 1 — простое (печь, шахта, лента), 2 — сложнее, 3 — экзамен. Порядок по нарастанию сложности.
// Уроки «kiln» (порог по яркости) и «forms» (все формы) остались в коде, но из меню убраны: азы разметки учит первый урок.
window.TRAINER_CHAPTERS = [
  { id: 1, title: 'Глава 1. Знакомство и первые зоны', note: 'Сначала разберитесь в интерфейсе, затем попробуйте разметку печи, шахты и ленты.' },
  { id: 2, title: 'Глава 2. Сложнее', note: 'Стаканы, уровнемер, валы, микроскоп: свои признаки и своё окно разметки.' },
  { id: 3, title: 'Глава 3. Экзамен', note: 'Задание без подсказок.' },
];

window.TRAINER_SECTIONS = [
  { chapter: 1, id: 'tour', pack: 'zone', title: 'Знакомство: мультипросмотр и КЗ', note: 'Камеры, управление показом, разметка, разделы КЗ и экспорт.', ready: true },
  { chapter: 1, id: 'microtour', pack: 'micro', page: 'microscope', title: 'Знакомство: микроскоп', note: 'Подсказки на рабочем экране, камера, галерея проб, рассев, тренды и отчёт.', ready: true },
  { chapter: 1, id: 'shapes', title: 'Печь: первая зона', note: 'Обвести камень, поправить зону, собрать наличие, цвет и движение в одной зоне.', ready: true },
  { chapter: 1, id: 'zone', title: 'Зона движения', note: 'Разметить зону, обучить пороги «стоит / движется», проверить. Шахта жома ждёт своего ролика.', ready: true },
  { chapter: 1, id: 'pulp', title: 'Шахта жома: три состояния', note: 'Окно шахты: жом есть и идёт, жома нет, жом есть и стоит. Наличие по яркости и движение в одной зоне.', ready: true },
  { chapter: 1, id: 'belt', title: 'Лента и жом', note: 'Лента по клеткам: пусто, жом стоит, жом идёт, пороги, секунды в минуте.', ready: true },
  { chapter: 1, id: 'plc', title: 'ПЛК и сценарии', note: 'Куда программа пишет результат: подключения, сценарии, вычисления. Секунды ленты в тестовый контроллер.', ready: true },
  { chapter: 2, id: 'juice', title: 'Стаканы сока', note: 'Чистый и мутный сок: на что смотреть и какие настройки за что отвечают.', ready: true },
  { chapter: 2, id: 'gauge', title: 'Шибер: указатель', note: 'Рейка и красный указатель: линейка, ход указателя, значение в процентах.', ready: true },
  { chapter: 2, id: 'shafts', group: 'Валы', title: 'Валы · часть 1', note: 'Светоотражатели на палках, разметка валов по ним, автоподгонка: одна камера.', ready: true },
  // requires — раздел закрыт замком, пока не пройден указанный
  { chapter: 2, id: 'shafts2', joinTo: 'shafts', title: 'Валы · часть 2', note: 'Две камеры: нижняя без отражателей и с ними, виджет «разность валов», эталон, допуск, сторож подгонки.', ready: true, requires: 'shafts' },
  { chapter: 2, id: 'micro', title: 'Микроскоп', note: 'Одна варка по пробам: камера и распознавание, однородность, тренды, отчёт.', ready: true, page: 'microscope' },
  { chapter: 3, id: 'exam', title: 'Экзамен: микроскоп', note: 'Тест из 9 заданий и практика на экзаменационной варке.', ready: true, page: 'microscope' },
  { chapter: 3, id: 'examkz', title: 'Экзамен: КЗ и мультипросмотр', note: 'Тест из 9 вопросов и практика с учебной лентой и тестовым ПЛК.', ready: true },
];

window.TRAINER_LESSONS = (() => {
  const CAM = 'rtsp_train';
  const cam = () => (typeof mvCam === 'function' ? mvCam(CAM) : null);
  const zone = () => { const c = cam(); return c && c.zones[0] ? c.zones[0] : null; };
  const key = () => (zone() ? CAM + '-' + zone().id : '');
  const learn = () => (zone() ? MDL.z[key()] : null);
  const live = () => {
    const st = MV.states[CAM], r = st && st.result, z = zone();
    return r && r.alive && z ? (r.zones || []).find((q) => q.id === z.id) || null : null;
  };
  const saved = () => !MV.dirty;

  // эталон в пикселях кадра учебного ролика (960×580): внутри кучи камня, с отступом ~35 px от балки сверху и ~25 px от бортов и дна
  const REF = [[245, 335], [500, 272], [860, 215], [905, 265], [800, 420], [605, 490], [440, 495], [300, 425]];
  // балка над камнем (нижняя кромка на ~15 px ниже настоящей: касание кромки тоже считается захватом)
  const BEAM = [[0, 175], [960, 25], [960, 162], [0, 312]];
  const inside = (p, x, y) => {
    let hit = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      if ((p[i][1] > y) !== (p[j][1] > y) && x < (p[j][0] - p[i][0]) * (y - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0]) hit = !hit;
    }
    return hit;
  };
  // насколько зона годится: cover — доля камня внутри зоны, pure — доля зоны на камне, beam — доля зоны на балке
  function zoneQuality(pts) {
    let ref = 0, own = 0, both = 0, beam = 0;
    for (let x = 5; x < 960; x += 10) {
      for (let y = 5; y < 580; y += 10) {
        const r = inside(REF, x, y), o = inside(pts, x, y);
        if (r) ref += 1;
        if (!o) continue;
        own += 1;
        if (r) both += 1;
        if (inside(BEAM, x, y)) beam += 1;
      }
    }
    const q = { cover: ref ? both / ref : 0, pure: own ? both / own : 0, beam: own ? beam / own : 0 };
    q.problem = !own ? 'зона пустая'
      : q.beam > 0.05 ? 'зона задевает балку: подвиньте точки внутрь камней, балку не захватывайте — блики на ней дают ложное движение'
        : q.cover < 0.35 ? 'в зону попала малая часть камня — растяните зону на кучу'
          : q.pure < 0.72 ? 'зона идёт по краю кучи и задевает борт или фон: подвиньте точки внутрь камней, чуть отступив от краёв' : '';
    return q;
  }
  // точки зоны в пикселях учебного кадра, какого бы размера ни был кадр разметки
  const toRef = (pts, fs) => pts.map((p) => [p[0] * 960 / fs[0], p[1] * 580 / fs[1]]);
  const zoneProblem = () => { const z = zone(), c = cam(); return z ? zoneQuality(toRef(z.points, c.frame_size || [960, 580])).problem : ''; };

  const count = (ph) => { const L = learn(); return L && L[ph] ? L[ph].diff.length : 0; };
  const recorded = (ph) => { const L = learn(); return !!(L && mdLearnDone(L, ph)); };
  const recStatus = (ph) => {
    const L = learn();
    if (L && L.phase === ph) return 'идёт запись, значений: ' + count(ph);
    if (L && L.phase) return 'нажата другая кнопка — остановите её повторным нажатием';
    return recorded(ph) ? 'записано значений: ' + count(ph) : 'запись ещё не начата';
  };
  const result = () => {
    const L = learn(), z = zone();
    return L && L.still && L.move && !L.phase ? mdLearnCalc(L.still[z.metric], L.move[z.metric]) : null;
  };
  const lbtn = (ph) => () => document.getElementById('md-lb-' + ph + '-' + key());
  const byId = (id) => document.getElementById(id);
  const row = () => document.querySelector('[data-zt="' + key() + '"]');
  const inResult = (f) => document.querySelector('[id="md-lr-' + key() + '"] [data-f="' + f + '"]');
  // кнопка записи; пока идёт запись, мышка не мешает
  const pointRec = (ph) => () => {
    const L = learn(), b = lbtn(ph)();
    if (!b) return row();
    return (L && L.phase === ph) || recorded(ph) ? null : b;
  };
  const pointOutline = () => {
    if (zone()) return null;
    const m = MD.mark;
    if (!m) return byId('mdMark');
    if (!m.closed) return !m.pts.length ? { path: REF } : m.pts.length >= 4 ? byId('mmClose') : null;
    return zoneQuality(toRef(m.pts, [m.fw || 960, m.fh || 580])).problem ? byId('mmCancel') : null;
  };
  const pointAdd = () => {
    if (zone()) return null;
    const m = MD.mark;
    if (!m) return byId('mdMark');
    if (!m.closed) return pointOutline();
    return byId('mmName').value.trim() ? byId('mmOk') : byId('mmName');
  };
  const pointApply = () => {
    const r = result(), z = zone();
    if (!r) return row();
    if (!r.ok || r.grade !== 'good') return inResult('lreset');
    return z.on === r.on && z.off === r.off ? null : inResult('lapply');
  };
  const tile = () => document.querySelector('[data-tile-screen]');
  const bitIs = (want, ctx) => { const z = live(); return ctx.sinceClip > 10 && !!z && z.bit === want; };
  const bitStatus = (ctx) => {
    const z = live();
    if (!z) return 'жду кадры учебной камеры…';
    return 'зона сейчас: ' + (z.bit ? 'ДВИЖЕТСЯ (1)' : 'СТОИТ (0)') + (ctx.sinceClip <= 10 ? ' · подождите ' + Math.ceil(10 - ctx.sinceClip) + ' с' : '');
  };

  // ---- что подсвечивать: подсветка переезжает вслед за действием ----
  const lightOutline = () => {
    if (zone()) return [[tile(), 'зона добавлена']];
    const m = MD.mark;
    if (!m) return [[byId('mdMark'), 'нажмите']];
    if (!m.closed) {
      const list = [[byId('mmStage'), m.pts.length ? 'ставьте точки внутри камней, не по краю' : 'обведите камень']];
      if (m.pts.length >= 4) list.push([byId('mmClose'), 'когда обвели — сюда']);
      return list;
    }
    return zoneQuality(toRef(m.pts, [m.fw || 960, m.fh || 580])).problem ? [[byId('mmCancel'), 'разметить заново']] : [[byId('mmStage'), 'зона годится']];
  };
  const lightAdd = () => {
    const m = MD.mark;
    if (zone() || !m || !m.closed) return lightOutline();
    return byId('mmName').value.trim() ? [[byId('mmOk'), 'теперь «Добавить зону»']]
      : [[byId('mmName'), '1. впишите название'], [byId('mmOk'), '2. добавьте зону']];
  };
  const lightRec = (ph) => () => {
    const L = learn(), b = lbtn(ph)();
    if (!b) return [[row(), 'раскройте зону']];
    const cam1 = [tile(), ph === 'still' ? 'смотрите: камень лежит' : 'смотрите: камень движется'];
    if (L && L.phase === ph) return [[b, 'идёт запись'], cam1, [byId('md-lr-' + key()), '']];
    return [[b, recorded(ph) ? 'записано' : 'нажмите'], cam1];
  };
  const lightApply = () => {
    const r = result(), z = zone(), box = byId('md-lr-' + key());
    if (!r) return [[row(), 'раскройте зону']];
    if (!r.ok || r.grade !== 'good') return [[inResult('lreset'), ''], [box, 'запас мал: сбросьте и запишите заново']];
    return z.on === r.on && z.off === r.off ? [[box, 'пороги стоят']] : [[inResult('lapply'), ''], [box, 'проверьте запас и нажмите «Применить»']];
  };
  const lightCheck = () => [[row(), 'и в строке зоны'], [tile(), 'смотрите на камеру']];

  // ---- надпись у зоны: по цвету понимают не все ----
  const watchBit = () => {
    const z = live();
    return z ? mark(!!z.bit, z.bit ? 'ЗОНА: ДВИЖЕТСЯ' : 'ЗОНА: СТОИТ') : [];
  };
  const watchClip = (ph) => () => mark(ph === 'move', ph === 'move' ? 'КАМЕНЬ ДВИЖЕТСЯ' : 'КАМЕНЬ СТОИТ');
  // метка поверх камеры: контур зоны и надпись под ним
  const mark = (move, text) => {
    const z = zone(), pts = z && window.TRAINER_UI.onScreen(z.points, cam());
    return pts ? [{ pts, kind: move ? 'is-move' : 'is-still', icon: move ? 'go' : 'stop', text }] : [];
  };

  const zoneSteps = [
    {
      title: 'Что будем делать', clip: 'move',
      text: 'Камера смотрит в скип с известняковым камнем. Научим программу отличать «камень движется» от «стоит». Нажмите «Далее»: потом урок будет переходить дальше сам.',
      why: 'Это учебная камера: вместо живой картинки идёт запись с завода. Настоящие настройки и ПЛК тренажёр не трогает.',
      target: () => [[tile(), 'учебная камера']],
    },
    {
      title: 'Откройте панель КЗ', text: 'Нажмите кнопку КЗ в меню камеры.',
      why: 'КЗ — компьютерное зрение. В этой панели зоны, пороги и графики.',
      target: () => [[byId('multiMotionBtn'), 'кнопка КЗ']], point: () => byId('multiMotionBtn'), done: () => MV.dockOpen,
      status: () => (MV.dockOpen ? 'панель открыта' : 'панель закрыта'),
    },
    {
      title: 'Откройте разметку', text: 'В панели нажмите «Разметить». Слева вверху должно быть выбрано «Зона».',
      why: 'Зона говорит программе, куда смотреть. Всё вне зоны на решение не влияет.',
      target: () => [[byId('mdMark'), 'нажмите']], point: () => byId('mdMark'), done: () => !!(MD.mark && MD.mark.kind === 'zone') || !!zone(),
    },
    {
      title: 'Обведите камень',
      text: 'Слева оставьте «Движение» и форму «Ломаная». Кликайте внутри кучи камня в скипе, чуть отступив от краёв, 4–8 точек — это углы зоны. Мышка показывает порядок. Потом «Замкнуть» или Enter. Балку и борта не захватывайте.',
      why: 'В зоне должно быть только то, что движется вместе с материалом. Балки, лампы и пар дают ложные срабатывания. Ошиблись — «Убрать точку»; у замкнутой фигуры точки подтягиваются мышью.',
      target: lightOutline, example: REF, point: pointOutline,
      done: () => {
        if (zone()) return !zoneProblem();
        const m = MD.mark;
        return !!(m && m.closed && !zoneQuality(toRef(m.pts, [m.fw || 960, m.fh || 580])).problem);
      },
      status: () => {
        if (zone()) return zoneProblem() || 'зона годится';
        const m = MD.mark;
        if (!m) return 'окно разметки закрыто — нажмите «Разметить»';
        if (!m.closed) return 'точек: ' + m.pts.length;
        const p = zoneQuality(toRef(m.pts, [m.fw || 960, m.fh || 580])).problem;
        return p ? p + '. Подтяните точки мышью или нажмите «Отмена» и разметьте заново' : 'зона годится';
      },
    },
    {
      title: 'Назовите и добавьте зону',
      text: 'Название — «Скип». В блоке «Движение»: метрика — разность кадров (diff), бит 1, когда движется. Нажмите «Добавить зону».',
      why: 'Бит 1 означает «движется». diff — насколько соседние кадры отличаются. Название увидят в журнале и в сценариях ПЛК.',
      target: lightAdd, point: pointAdd,
      done: () => !!zone() && zone().type === 'motion' && !zoneProblem() && saved(),
      status: () => {
        const z = zone();
        if (!z) return 'зона ещё не добавлена';
        if (z.type !== 'motion') return 'бит должен быть «движется»: раскройте зону и смените тип на motion';
        return zoneProblem() ? zoneProblem() + '. Раскройте зону, «удалить окно» и разметьте заново' : saved() ? 'зона сохранена' : 'сохраняется…';
      },
    },
    {
      title: 'Раскройте зону', text: 'Нажмите на строку зоны в панели.',
      why: 'Внутри — метрика, пороги и кнопки обучения.',
      target: () => [[row(), 'нажмите на строку зоны']], point: row, done: () => !!(MD.openAll || MD.open[key()]),
    },
    {
      title: 'Обучение: «стоит»', clip: 'still',
      text: 'Камень на ролике сейчас лежит. Нажмите «стоит ▶» и дождитесь конца записи (30 с).',
      why: 'Даже у неподвижной картинки значение не ноль: шум камеры и пар. Программа запоминает этот уровень покоя.',
      target: lightRec('still'), watch: watchClip('still'), point: pointRec('still'), done: () => recorded('still'), status: () => recStatus('still'),
    },
    {
      title: 'Обучение: «движется»', clip: 'move',
      text: 'Теперь камень движется. Нажмите «движется ▶» и дождитесь конца записи.',
      why: 'Второй уровень — сигнал движения. Порог встанет между покоем и движением.',
      target: lightRec('move'), watch: watchClip('move'), point: pointRec('move'), done: () => recorded('move'), status: () => recStatus('move'),
    },
    {
      title: 'Примените пороги', text: 'Посмотрите «запас» и нажмите «Применить».',
      why: 'Запас — во сколько раз движение выше покоя. От 3 — годится. Меньше — зону надо двигать или менять метрику. Пока не нажато «Применить», пороги старые.',
      target: lightApply, point: pointApply, pause: 2500,
      done: () => { const r = result(), z = zone(); return !!(r && r.ok && r.grade === 'good' && z.on === r.on && z.off === r.off && saved()); },
      status: () => {
        const r = result(), z = zone();
        if (!r) return 'нет двух записей — вернитесь на шаги назад';
        if (!r.ok || r.grade !== 'good') return 'запас мал. «сбросить» и перезапишите оба состояния';
        return z.on === r.on && z.off === r.off ? (saved() ? 'пороги стоят' : 'сохраняется…') : 'пороги ещё не применены';
      },
    },
    {
      title: 'Проверка: покой', clip: 'still', text: 'Камень лежит. Под зоной на камере и в строке зоны должно быть «стоит». Ничего нажимать не надо.',
      why: 'Обученные пороги всегда проверяют на живой картинке: цифры могут быть хорошими, а решение — нет.',
      target: lightCheck, watch: watchBit, done: (ctx) => bitIs(0, ctx), status: bitStatus, pause: 3000,
    },
    {
      title: 'Проверка: движение', clip: 'move', text: 'Камень пошёл. Под зоной на камере и в строке зоны должно стать «движется».',
      why: 'Бит зоны — то, что уходит в ПЛК: 1 — движется, 0 — стоит.',
      target: lightCheck, watch: watchBit, done: (ctx) => bitIs(1, ctx), status: bitStatus, pause: 3000,
    },
    {
      title: 'Готово', finish: true, target: lightCheck, watch: watchBit,
      text: 'Вы разметили зону, обучили пороги и проверили их. На настоящей камере порядок тот же.',
      why: 'Запомните: в зоне только материал; «стоит» пишем, когда точно стоит; запас от 3; после «Применить» проверить на живой картинке.',
    },
  ];

  window.TRAINER_UI.skip = { REF, problem: (pts) => zoneQuality(pts).problem };      // тот же скип нужен уроку про печь

  return {
    zone: { title: 'Зона движения', frame: [960, 580], clips: { still: 'на ролике: камень СТОИТ', move: 'на ролике: камень ДВИЖЕТСЯ' }, steps: zoneSteps },
  };
})();
