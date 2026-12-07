// Урок «Что считать и какой формой»: окно разметки целиком — наличие, цвет, движение, форма, «сейчас пусто», пипетка, правка.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  // эталон в пикселях кадра учебного ролика (960×580): прямоугольник по куче камня и точка на самом камне
  const BOX = [[270, 290], [830, 520]];
  const STONE = [560, 380];

  const zone = () => { const c = cam(); return c ? c.zones.find((z) => z.type === 'motion' || z.type === 'presence') || null : null; };
  const mark = () => (MD.mark && MD.mark.kind === 'zone' ? MD.mark : null);
  const q = (sel) => document.querySelector('#motionMarkModal ' + sel);
  const reopen = () => [[byId('mdMark'), 'снова откройте разметку']];
  const toRef = (pts, fs) => pts.map((p) => [p[0] * 960 / fs[0], p[1] * 580 / fs[1]]);
  // прямоугольник годится, если накрывает точку на камне и не растянут на весь кадр
  function boxProblem(pts, fs) {
    const [a, b] = toRef(pts, fs), x0 = Math.min(a[0], b[0]), x1 = Math.max(a[0], b[0]), y0 = Math.min(a[1], b[1]), y1 = Math.max(a[1], b[1]);
    return !(x0 < STONE[0] && STONE[0] < x1 && y0 < STONE[1] && STONE[1] < y1) ? 'камень не попал в прямоугольник'
      : y0 < 190 ? 'прямоугольник захватывает балку над камнем' : x1 - x0 < 250 || y1 - y0 < 110 ? 'прямоугольник слишком мал' : '';
  }
  const markProblem = () => { const m = mark(); return !m ? 'окно разметки закрыто' : !m.closed ? 'точек: ' + m.pts.length + ' из 2' : boxProblem(m.pts, [m.fw || 960, m.fh || 580]); };

  const live = () => {
    const st = MV.states[UI.CAM], r = st && st.result, z = zone();
    return r && r.alive && z ? (r.zones || []).find((v) => v.id === z.id) || null : null;
  };
  const there = () => { const z = live(); return z && z.fill != null ? !!z.fill : null; };
  const row = () => { const z = zone(); return z ? document.querySelector('[data-zt="' + UI.CAM + '-' + z.id + '"]') : null; };
  const watchBit = () => {
    const z = zone(), v = there(), pts = z && v != null && UI.onScreen(z.points, cam());
    return pts ? [{ pts, kind: v ? 'is-clear' : 'is-still', icon: '', text: v ? 'ОКНО: ЕСТЬ' : 'ОКНО: ПУСТО' }] : [];
  };

  // шаг «нажмите кнопку в окне разметки»
  const press = (o) => ({
    title: o.title, text: o.text, why: o.why, clip: o.clip,
    target: () => (mark() ? [[q(o.sel), o.label]] : reopen()),
    point: () => (mark() ? (o.done(mark()) ? null : q(o.sel)) : byId('mdMark')),
    done: () => !!zone() || !!(mark() && o.done(mark())),
  });

  const checkStep = (clip, title, text, want) => ({
    title, text, clip, why: 'Проверяют оба состояния: и «есть», и «пусто».',
    target: () => (row() ? [[row(), 'и в строке зоны'], [tile(), 'смотрите на камеру']] : [[tile(), 'смотрите на камеру']]),
    watch: watchBit, done: (ctx) => ctx.sinceClip > 15 && there() === want, pause: 3500,
    status: (ctx) => (there() == null ? 'жду решение…' : 'окно сейчас: ' + (there() ? 'ЕСТЬ' : 'ПУСТО') + (ctx.sinceClip <= 15 ? ' · подождите ' + Math.ceil(15 - ctx.sinceClip) + ' с' : '')),
  });

  let before = '';
  const steps = [
    UI.intro('Разберём окно разметки: что можно считать в окне, какой формой его обвести и как потом поправить.', 'учебная камера: скип печи'),
    UI.openPanel(),
    UI.openMark('zone', 'Зона', 'Слева вверху четыре вида: зона, цветомер, валы, уровень. Зона — самый общий.', () => !!zone()),
    press({ title: 'Что считать', text: '«Движение» уже включено. Включите ещё «Наличие».', sel: '[data-mm-m="presence"]', label: 'включите',
      why: 'Наличие — есть ли что-то в окне. Движение — идёт или стоит. Цвет — сколько в окне нужного цвета. Галочки можно сочетать: наличие с движением дают 0 пусто, 1 стоит, 2 движется.',
      done: (m) => m.mm.has('presence') && m.mm.has('motion') }),
    press({ title: 'Форма', text: 'Выберите «2 точки» — прямоугольник по двум углам.', sel: '[data-mm-shape="rect"]', label: 'нажмите',
      why: 'Есть круг, прямоугольник (с Shift — квадрат), четыре угла и ломаная. Берите самую простую, которая накрывает нужное.',
      done: (m) => m.shape === 'rect' }),
    {
      title: 'Обведите место камня', clip: 'no',
      text: 'Два клика по диагонали: левый верхний и правый нижний угол того места, где лежит камень. Скип сейчас пустой.',
      why: 'Всё, что вне фигуры, на решение не влияет. Точки потом можно подтянуть мышью.',
      example: [BOX[0], [BOX[1][0], BOX[0][1]], BOX[1], [BOX[0][0], BOX[1][1]]],
      target: () => (zone() ? [[tile(), 'зона добавлена']] : !mark() ? reopen() : markProblem() && mark().closed ? [[byId('mmCancel'), 'разметить заново']] : [[byId('mmStage'), 'два угла']]),
      point: () => {
        if (zone()) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        if (m.closed) return markProblem() ? byId('mmCancel') : null;
        return UI.tap(BOX[m.pts.length]);
      },
      done: () => !!zone() || markProblem() === '',
      status: () => (zone() ? 'зона добавлена' : markProblem() || 'прямоугольник годится'),
    },
    press({ title: '«Сейчас пусто»', clip: 'no', text: 'В скипе пусто. Нажмите «сейчас пусто» и подтвердите.', sel: '#mmEmpty', label: 'нажмите',
      why: 'Программа запоминает, как окно выглядит без материала. Всё, что заметно отличается от этого вида, — наличие. Общий свет вокруг она вычитает.',
      done: (m) => !!m.empty }),
    press({ title: 'Добавьте цвет', clip: 'yes', text: 'Камень появился. Включите «Цвет».', sel: '[data-mm-m="color"]', label: 'включите',
      why: 'Цвет считается долей площади окна и уходит в ПЛК отдельным регистром.',
      done: (m) => m.mm.has('color') }),
    {
      title: 'Возьмите цвет пипеткой', clip: 'yes', text: 'Нажмите «пипетка» и кликните по камню на кадре.',
      why: 'Образцов можно взять несколько: светлую и тёмную сторону камня. Допуск говорит, насколько цвет может отличаться. Под кадром сразу видна доля цвета, розовым залито засчитанное: двигайте допуск и смотрите.',
      target: () => (zone() ? [[tile(), 'зона добавлена']] : !mark() ? reopen() : mark().pip ? [[byId('mmStage'), 'кликните по камню']] : [[byId('mmPip'), 'пипетка']]),
      point: () => { const m = mark(); return zone() ? null : !m ? byId('mdMark') : m.samples.length ? null : m.pip ? UI.tap(STONE) : byId('mmPip'); },
      done: () => !!zone() || !!(mark() && mark().samples.length),
      status: () => (mark() ? 'образцов: ' + mark().samples.length : zone() ? 'зона добавлена' : 'окно разметки закрыто'),
    },
    {
      title: 'Добавьте зону', text: 'Внизу окна видно, что уйдёт в ПЛК. Нажмите «Добавить зону».', why: 'Пока не нажато, зона не сохранена.',
      target: () => (zone() ? [[tile(), 'зона на камере']] : mark() ? [[byId('mmOk'), 'нажмите'], [byId('mmResult'), 'это уйдёт в ПЛК']] : reopen()),
      point: () => (zone() ? null : mark() ? byId('mmOk') : byId('mdMark')),
      done: () => !!zone() && !!zone().color && zone().fill_metric === 'empty' && !!zone().empty && saved(),
      status: () => { const z = zone(); return !z ? 'ещё не добавлена' : !z.color || !z.empty ? 'в зоне нет цвета или пустого вида: удалите её и разметьте заново' : saved() ? 'зона сохранена' : 'сохраняется…'; },
    },
    checkStep('yes', 'Проверка: камень есть', 'В скипе камень. Под зоной должно быть «есть».', true),
    checkStep('no', 'Проверка: пусто', 'Скип пустой. Должно стать «пусто».', false),
    {
      title: 'Правка готовой зоны', clip: 'no', text: 'Нажмите «Разметить» и выберите свою зону в списке «Размечено».',
      why: 'Готовое не надо удалять и рисовать заново: его правят в том же окне.',
      target: () => (!mark() ? [[byId('mdMark'), 'нажмите']] : [[q('[data-mm-edit]'), 'ваша зона']]),
      point: () => (!mark() ? byId('mdMark') : mark().edit ? null : q('[data-mm-edit]')),
      done: () => { const m = mark(); if (m && m.edit && !before) before = JSON.stringify(zone().points); return !!(m && m.edit); },
    },
    {
      title: 'Подвиньте и сохраните',
      text: 'Потяните фигуру мышью за середину, чуть в сторону. Нажмите «сейчас пусто» (окно сдвинулось — нужен новый пустой вид), потом «Сохранить».',
      why: 'Пороги, название и адреса ПЛК при правке остаются. Пустой вид привязан к месту окна, поэтому после переноса снимается заново.',
      target: () => { const m = mark(); return !m ? [[tile(), 'зона на камере']] : !m.moved ? [[byId('mmStage'), 'тяните за середину']] : !m.empty ? [[byId('mmEmpty'), 'нажмите']] : [[byId('mmOk'), '«Сохранить»']]; },
      point: () => { const m = mark(); return !m || !m.moved ? null : !m.empty ? byId('mmEmpty') : byId('mmOk'); },
      done: () => !MD.mark && !!zone() && JSON.stringify(zone().points) !== before && !!zone().empty && saved(),
      status: () => { const m = mark(); return !m ? (zone() && JSON.stringify(zone().points) !== before ? 'сохранено' : 'откройте зону на правку и подвиньте') : !m.moved ? 'фигура ещё на месте' : !m.empty ? 'нужен новый пустой вид' : 'нажмите «Сохранить»'; },
    },
    {
      title: 'Готово', finish: true, target: () => [[tile(), 'итог']], watch: watchBit,
      text: 'Вы собрали окно из трёх измерений, обвели его, сняли пустой вид и цвет и поправили готовое.',
      why: 'Запомните: сначала «что считать», потом форма; «сейчас пусто» — только когда точно пусто; готовое правят, а не рисуют заново.',
    },
  ];

  window.TRAINER_LESSONS.shapes = {
    title: 'Что считать и какой формой', frame: [960, 580], steps,
    clips: { yes: 'на ролике: камень В СКИПЕ', no: 'на ролике: скип ПУСТОЙ' },
  };
})();
