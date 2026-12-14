// Урок «Все формы и признаки»: пять фигур по очереди (круг, 2 точки, квадрат, 4 угла, ломаная), у каждой свой набор признаков
// (движение, наличие «с пустым» и по яркости, цвет с пипеткой и адресом ПЛК, поток), потом копия, удаление, заготовка и вкладки.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  const STONE = [560, 380];                                   // камень на учебном кадре 960×580
  const q = (sel) => document.querySelector('#motionMarkModal ' + sel);
  const mark = () => (MD.mark && MD.mark.kind === 'zone' ? MD.mark : null);
  const zs = () => { const c = cam(); return c ? c.zones.filter((z) => z.type === 'motion' || z.type === 'presence') : []; };
  const fz = (k) => zs()[k] || null;                           // k-я добавленная зона: порядок фигур в уроке
  const toRef = (pts, fs) => pts.map((p) => [p[0] * 960 / fs[0], p[1] * 580 / fs[1]]);
  const inside = (p, x, y) => {
    let hit = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      if ((p[i][1] > y) !== (p[j][1] > y) && x < (p[j][0] - p[i][0]) * (y - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0]) hit = !hit;
    }
    return hit;
  };
  const area = (p) => Math.abs(p.reduce((s, a, i) => { const b = p[(i + 1) % p.length]; return s + a[0] * b[1] - b[0] * a[1]; }, 0)) / 2;
  const circle = (c, r) => Array.from({ length: 32 }, (_, i) => [c[0] + r * Math.cos(i / 32 * 2 * Math.PI), c[1] + r * Math.sin(i / 32 * 2 * Math.PI)]);

  // фигуры урока: shape — как в окне, pts — куда кликать (пиксели учебного кадра), outline — контур для «покажи пример»
  const FORMS = [
    { shape: 'circle', label: 'Круг', pts: [[560, 380], [700, 380]], outline: circle([560, 380], 140),
      text: 'Выберите «Круг». Клик в центр камня, второй клик по краю: радиус задаёт расстояние.' },
    { shape: 'rect', label: '2 точки', pts: [[270, 290], [830, 520]], outline: [[270, 290], [830, 290], [830, 520], [270, 520]],
      text: 'Выберите «2 точки». Два клика по противоположным углам.' },
    { shape: 'rect', label: '2 точки', square: true, pts: [[420, 290], [650, 520]], outline: [[420, 290], [650, 290], [650, 520], [420, 520]],
      text: 'Квадрат — те же «2 точки». Первый клик по углу, второй клик с зажатым Shift: стороны выровняются.' },
    { shape: 'quad', label: '4 угла', pts: [[300, 300], [820, 300], [850, 520], [270, 520]], outline: [[300, 300], [820, 300], [850, 520], [270, 520]],
      text: 'Выберите «4 угла». Четыре клика по углам в любом порядке; фигура замкнётся сама.' },
    { shape: 'poly', label: 'Ломаная', pts: [[300, 330], [500, 300], [780, 300], [830, 420], [640, 520], [380, 500]], outline: [[300, 330], [500, 300], [780, 300], [830, 420], [640, 520], [380, 500]],
      text: 'Выберите «Ломаная». Кликайте по контуру кучи, потом «Замкнуть» или Enter.' },
  ];

  // что не так с фигурой, которую поставил человек (пустая строка — годится)
  function problem(F, poly) {
    if (!poly) return 'фигура ещё не готова';
    const a = area(poly) / (960 * 580), ys = poly.map((p) => p[1]), xs = poly.map((p) => p[0]);
    if (!inside(poly, STONE[0], STONE[1])) return 'камень не попал в фигуру';
    if (Math.min(...ys) < 190) return 'фигура захватывает балку над камнем';
    if (a < 0.03) return 'фигура слишком мала';
    if (a > 0.5) return 'фигура слишком большая';
    const w = Math.max(...xs) - Math.min(...xs), h = Math.max(...ys) - Math.min(...ys);
    if (F.square && Math.abs(w - h) > 0.08 * Math.max(w, h)) return 'это не квадрат: второй клик нужен с зажатым Shift';
    return '';
  }
  const poly = (m) => { const c = typeof mkContour === 'function' ? mkContour(m.shape, m.pts) : null; return c ? toRef(c, [m.fw || 960, m.fh || 580]) : null; };
  const zonePoly = (z) => toRef(z.points, cam().frame_size || [960, 580]);
  const sameShape = (F, m) => m.shape === F.shape;

  const reopen = () => [[byId('mdMark'), 'нажмите «Разметить»']];

  // шаг «обведите»: выбрать форму и поставить точки
  function drawStep(k, F) {
    const now = () => { const m = mark(); return m && sameShape(F, m) ? m : null; };
    const bad = () => { const m = now(); return m && m.closed ? problem(F, poly(m)) : ''; };
    return {
      title: (k + 1) + '. ' + (F.square ? 'Квадрат' : F.label), clip: 'yes', text: F.text, example: F.outline,
      target: () => {
        if (fz(k)) return [[tile(), 'зона добавлена']];
        const m = mark();
        if (!m) return reopen();
        if (!sameShape(F, m)) return [[q('[data-mm-shape="' + F.shape + '"]'), F.label]];
        if (m.closed) return bad() ? [[byId('mmCancel'), 'разметить заново']] : [[byId('mmStage'), 'годится']];
        return F.shape === 'poly' && m.pts.length >= F.pts.length ? [[byId('mmClose'), 'замкнуть']] : [[byId('mmStage'), 'клик по кадру']];
      },
      point: () => {
        if (fz(k)) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        if (!sameShape(F, m)) return q('[data-mm-shape="' + F.shape + '"]');
        if (m.closed) return bad() ? byId('mmCancel') : null;
        return F.shape === 'poly' && m.pts.length >= F.pts.length ? byId('mmClose') : UI.tap(F.pts[Math.min(m.pts.length, F.pts.length - 1)]);
      },
      done: () => !!fz(k) || (!!now() && !!now().closed && !bad()),
      status: () => { const m = mark(); return fz(k) ? 'фигура готова' : !m ? 'окно разметки закрыто' : !sameShape(F, m) ? 'выберите «' + F.label + '»' : m.closed ? (bad() || 'фигура годится') : 'точек: ' + m.pts.length; },
    };
  }

  // шаг «нажмите плитку»: нужные плитки «что считать» включены, ненужные выключены
  function tilesStep(k, title, text, want, extra) {
    const wrong = () => { const m = mark(); return m ? ['presence', 'color', 'motion'].find((t) => m.mm.has(t) !== want.includes(t)) : null; };
    return {
      title, text, target: () => (fz(k) ? [[tile(), 'зона добавлена']] : mark() ? [[q('[data-mm-m="' + (wrong() || want[0]) + '"]'), 'нажмите']] : reopen()),
      point: () => (fz(k) || !mark() ? null : wrong() ? q('[data-mm-m="' + wrong() + '"]') : null),
      done: () => !!fz(k) || (!!mark() && !wrong() && (!extra || extra(mark()))),
    };
  }

  // шаг «добавьте зону»
  const addStep = (k, text) => ({
    title: 'Добавьте зону', text,
    target: () => (fz(k) ? [[tile(), 'зона на камере']] : mark() ? [[byId('mmOk'), 'нажмите'], [byId('mmResult'), 'это уйдёт в ПЛК']] : reopen()),
    point: () => (fz(k) ? null : mark() ? byId('mmOk') : byId('mdMark')),
    done: () => !!fz(k) && saved(),
    status: () => (fz(k) ? (saved() ? 'зона сохранена' : 'сохраняется…') : mark() ? (byId('mmOk').disabled ? 'ещё чего-то не хватает: ' + (byId('mmNeed').textContent || 'обведите окно') : 'можно добавлять') : 'окно закрыто'),
  });

  const steps = [
    UI.intro('Пройдём все формы окна: круг, две точки, квадрат, четыре угла и ломаную. С каждой возьмём свои признаки: движение, наличие, цвет.', 'учебная камера: скип печи'),
    UI.openPanel(),
    UI.openMark('zone', 'Зона', '', () => zs().length > 0),
    // 1. круг — только движение (оно включено само)
    drawStep(0, FORMS[0]),
    addStep(0, 'Здесь считаем только движение, оно включено. Нажмите «Добавить зону».'),
    // 2. две точки — наличие «сравнить с пустым»
    drawStep(1, FORMS[1]),
    tilesStep(1, 'Наличие вместо движения', 'Включите «Наличие», а «Движение» выключите: окно только скажет, есть ли в нём камень.', ['presence']),
    { title: '«Сейчас пусто»', clip: 'no', text: 'В скипе пусто. Нажмите «сейчас пусто» и подтвердите: это снимок пустого окна.',
      target: () => (fz(1) ? [[tile(), 'зона добавлена']] : mark() ? [[byId('mmEmpty'), 'нажмите']] : reopen()),
      point: () => (fz(1) || !mark() || mark().empty ? null : byId('mmEmpty')), done: () => !!fz(1) || !!(mark() && mark().empty) },
    addStep(1, 'Нажмите «Добавить зону».'),
    // 3. квадрат — цвет, пипетка, адрес ПЛК
    drawStep(2, FORMS[2]),
    tilesStep(2, 'Цвет', 'Включите «Цвет» (движение пусть остаётся): окно будет мерить долю нужного цвета.', ['color', 'motion']),
    { title: 'Пипетка', clip: 'yes', text: 'Нажмите «пипетка» и кликните по камню на кадре. Ниже сразу видна доля цвета, розовым залито засчитанное.',
      target: () => (fz(2) ? [[tile(), 'зона добавлена']] : !mark() ? reopen() : mark().pip ? [[byId('mmStage'), 'кликните по камню']] : [[byId('mmPip'), 'пипетка']]),
      point: () => { const m = mark(); return fz(2) ? null : !m ? byId('mdMark') : m.samples.length ? null : m.pip ? UI.tap(STONE) : byId('mmPip'); },
      done: () => !!fz(2) || !!(mark() && mark().samples.length), status: () => (mark() ? 'образцов: ' + mark().samples.length : 'окно закрыто') },
    { title: 'Цвет в ПЛК', text: 'Внизу слева «В ПЛК»: у цвета выберите «регистр» и впишите адрес, например 100. Куда писать, решаете вы.',
      target: () => (fz(2) ? [[tile(), 'зона добавлена']] : mark() ? [[byId('mmPlcBox'), 'здесь адрес']] : reopen()),
      point: () => { const m = mark(); const sel = q('#mmPlc select'), inp = q('#mmPlc input'); return fz(2) || !m ? null : !m.outs.color_out ? sel : !(m.outs.color_out.address > 0) ? inp : null; },
      done: () => !!fz(2) || !!(mark() && mark().outs.color_out && mark().outs.color_out.address > 0),
      status: () => { const m = mark(); return !m ? 'окно закрыто' : !m.outs.color_out ? 'выберите «регистр»' : m.outs.color_out.address > 0 ? 'адрес задан' : 'впишите адрес больше нуля'; } },
    addStep(2, 'Нажмите «Добавить зону». Тренажёр в настоящий ПЛК ничего не пишет.'),
    // 4. четыре угла — наличие по яркости
    drawStep(3, FORMS[3]),
    { title: 'Наличие по яркости', text: 'Включите «Наличие». Движение оставьте. В «признак» выберите «яркость»: окно будет мерить средний свет.',
      target: () => (fz(3) ? [[tile(), 'зона добавлена']] : !mark() ? reopen() : !mark().mm.has('presence') ? [[q('[data-mm-m="presence"]'), 'нажмите']] : [[byId('mmSign'), 'выберите «яркость»']]),
      point: () => { const m = mark(); return fz(3) || !m ? null : !m.mm.has('presence') ? q('[data-mm-m="presence"]') : m.sign !== 'lum' ? byId('mmSign') : null; },
      done: () => !!fz(3) || !!(mark() && mark().mm.has('presence') && mark().sign === 'lum'),
      status: () => { const m = mark(); return !m ? 'окно закрыто' : !m.mm.has('presence') ? 'включите «Наличие»' : m.sign !== 'lum' ? 'выберите признак «яркость»' : 'готово'; } },
    addStep(3, 'Пороги для яркости задаются потом кнопкой «обучить» в карточке зоны. Нажмите «Добавить зону».'),
    // 5. ломаная — движение по потоку
    drawStep(4, FORMS[4]),
    { title: 'Метрика движения', text: 'В блоке «Движение» в списке «метрика» выберите «оптический поток (flow)».',
      target: () => (fz(4) ? [[tile(), 'зона добавлена']] : mark() ? [[byId('mmMetric'), 'выберите «flow»']] : reopen()),
      point: () => (fz(4) || !mark() || byId('mmMetric').value === 'flow' ? null : byId('mmMetric')),
      done: () => !!fz(4) || (!!mark() && byId('mmMetric').value === 'flow') },
    addStep(4, 'Нажмите «Добавить зону».'),
    // копия и удаление
    { title: 'Копия зоны', text: 'Нажмите «Разметить», выберите любую свою зону в списке «Размечено» и нажмите «Копировать зону».',
      target: () => (!MD.mark ? [[byId('mdMark'), 'нажмите']] : mark() && mark().edit ? [[byId('mmCopy'), 'копировать']] : [[q('[data-mm-edit]'), 'выберите зону']]),
      point: () => (!MD.mark ? byId('mdMark') : mark() && mark().edit ? byId('mmCopy') : q('[data-mm-edit]')), done: () => zs().length > 5 },
    { title: 'Удаление', text: 'Копия нам не нужна. Нажмите «Удалить» слева внизу и подтвердите.',
      target: () => (mark() && mark().edit ? [[byId('mmDel'), 'удалить']] : [[tile(), 'зона удалена']]),
      point: () => (mark() && mark().edit ? byId('mmDel') : null), done: () => zs().length === 5 && saved(),
      status: () => (zs().length > 5 ? 'копия ещё есть' : saved() ? 'копия удалена' : 'сохраняется…') },
    // заготовка
    { title: 'Заготовка', text: 'Нажмите «Разметить» и вверху слева выберите заготовку «Наличие по текстуре»: форма и признаки встанут сами.',
      target: () => (!MD.mark ? [[byId('mdMark'), 'нажмите']] : [[q('[data-mm-preset="stone"]'), 'заготовка']]),
      point: () => (!MD.mark ? byId('mdMark') : q('[data-mm-preset="stone"]')), done: () => !!(mark() && mark().preset === 'stone') },
    // другие виды
    (() => {
      const seen = new Set(), want = ['juice', 'rods', 'gauge'];
      return { title: 'Другие виды разметки', text: 'Вверху слева загляните во вкладки «Цветомер», «Валы» и «Уровень»: у каждой свой набор. На них есть отдельные уроки.',
        target: () => [[q('[data-mm-kind="' + (want.find((x) => !seen.has(x)) || 'zone') + '"]'), 'загляните']],
        point: () => q('[data-mm-kind="' + (want.find((x) => !seen.has(x)) || 'zone') + '"]'),
        done: () => { if (MD.mark && want.includes(MD.mark.kind)) seen.add(MD.mark.kind); return want.every((x) => seen.has(x)); },
        status: () => 'просмотрено: ' + seen.size + ' из 3' };
    })(),
    { title: 'Закройте окно', text: 'Нажмите «Отмена»: заготовка не нужна.',
      target: () => (MD.mark ? [[byId('mmCancel'), 'нажмите']] : [[tile(), 'готово']]), point: () => (MD.mark ? byId('mmCancel') : null), done: () => !MD.mark },
    { title: 'Готово', finish: true, target: () => [[tile(), 'итог']],
      text: 'Вы обвели камень всеми формами и взяли все признаки: движение, наличие, цвет. Копировали и удаляли, видели заготовки и другие виды.' },
  ];

  window.TRAINER_LESSONS.forms = {
    title: 'Все формы и признаки', frame: [960, 580], steps,
    clips: { yes: 'на ролике: камень В СКИПЕ', no: 'на ролике: скип ПУСТОЙ' },
  };
})();
