// Урок «Печь: первая зона»: одна зона на одном ролике — наличие, цвет и движение вместе, смена формы, зона нарочно криво и поправка мышью,
// «сейчас пусто», пипетка. Правка готовой зоны не нужна: тот же перенос работает прямо в окне разметки.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  // эталон в пикселях кадра учебного ролика (960×580): прямоугольник по куче камня и точка на самом камне
  const BOX = [[270, 290], [830, 520]];
  const BOX_LOW = [[270, 425], [830, 575]];             // «промахнулись»: прямоугольник ниже камня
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

  const steps = [
    UI.intro('Первая зона на печи. Покажем, что в одной зоне можно считать сразу наличие камня, его цвет и движение, как менять форму и как поправить зону, если промахнулись.', 'учебная камера: скип печи'),
    UI.openPanel(),
    UI.openMark('zone', 'Зона', 'Слева вверху четыре вида: зона, цветомер, валы, уровень. Зона — самый общий.', () => !!zone()),
    {
      title: 'Что считать: всё сразу', text: '«Движение» уже включено. Включите ещё «Наличие» и «Цвет»: все три горят.',
      why: 'Это одна зона, а не три. Наличие — есть ли что-то в окне. Цвет — сколько в окне нужного цвета. Движение — идёт или стоит. Их сочетают как нужно: для каждого на одну и ту же зону уйдёт свой результат.',
      target: () => (mark() ? [[q('[data-mm-m="presence"]'), 'включите'], [q('[data-mm-m="color"]'), 'включите']] : reopen()),
      point: () => { const m = mark(); return !m ? byId('mdMark') : !m.mm.has('presence') ? q('[data-mm-m="presence"]') : !m.mm.has('color') ? q('[data-mm-m="color"]') : null; },
      done: () => !!zone() || !!(mark() && mark().mm.has('presence') && mark().mm.has('color') && mark().mm.has('motion')),
    },
    press({ title: 'Форма: попробуйте круг', text: 'Нажмите «Круг». Форма меняется на той же зоне, ничего заново настраивать не надо.', sel: '[data-mm-shape="circle"]', label: 'нажмите',
      why: 'Есть круг, прямоугольник (с Shift — квадрат), четыре угла и ломаная. Берите самую простую, которая накрывает нужное.',
      done: (m) => m.shape === 'circle' }),
    press({ title: 'Вернём «2 точки»', text: 'Нажмите «2 точки»: прямоугольник по двум углам. Он подойдёт для кучи камня.', sel: '[data-mm-shape="rect"]', label: 'нажмите',
      why: 'Два клика по диагонали, быстро. Ломаная нужна, когда место неправильной формы.',
      done: (m) => m.shape === 'rect' }),
    {
      title: 'Обведите место камня (чуть ниже)', clip: 'no',
      text: 'Два клика по диагонали, но нарочно чуть ниже, чем лежит камень: так бывает, когда скип пустой и ориентироваться не на что.',
      why: 'Промахнуться не страшно: готовую фигуру можно подвинуть в этом же окне. Следом так и сделаем.',
      example: [BOX_LOW[0], [BOX_LOW[1][0], BOX_LOW[0][1]], BOX_LOW[1], [BOX_LOW[0][0], BOX_LOW[1][1]]],
      target: () => (zone() ? [[tile(), 'зона добавлена']] : !mark() ? reopen() : [[byId('mmStage'), 'два угла']]),
      point: () => {
        if (zone()) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        return m.closed ? null : UI.tap(BOX_LOW[m.pts.length]);
      },
      done: () => !!zone() || !!(mark() && mark().closed),
      status: () => (zone() ? 'зона добавлена' : mark() && mark().closed ? 'прямоугольник стоит' : 'точек: ' + (mark() ? mark().pts.length : 0) + ' из 2'),
    },
    {
      title: 'Подвиньте зону на камень', clip: 'no',
      text: 'Потяните фигуру мышью за середину вверх, чтобы она накрыла место камня. Углы можно подтянуть отдельно.',
      why: 'Зона не прибита к месту: её двигают целиком, а точки подтягивают по одной. Пока зона не добавлена, это можно делать сколько угодно.',
      example: [BOX[0], [BOX[1][0], BOX[0][1]], BOX[1], [BOX[0][0], BOX[1][1]]],
      target: () => (zone() ? [[tile(), 'зона добавлена']] : mark() ? [[byId('mmStage'), 'тяните за середину вверх']] : reopen()),
      point: () => null,
      done: () => !!zone() || !!(mark() && mark().closed && mark().moved && markProblem() === ''),
      status: () => (zone() ? 'зона добавлена' : !mark() ? 'окно разметки закрыто' : !mark().closed ? 'сначала обведите' : markProblem() || 'зона годится'),
    },
    press({ title: '«Сейчас пусто»', clip: 'no', text: 'В скипе пусто. Нажмите «сейчас пусто» и подтвердите.', sel: '#mmEmpty', label: 'нажмите',
      why: 'Программа запоминает, как окно выглядит без материала. Всё, что заметно отличается от этого вида, — наличие. Общий свет вокруг она вычитает. Окно сдвигали, поэтому пустой вид снимают уже на новом месте.',
      done: (m) => !!m.empty }),
    {
      title: 'Возьмите цвет пипеткой', clip: 'yes', text: 'Камень появился. Нажмите «пипетка» и кликните по камню на кадре.',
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
      title: 'Готово', finish: true, target: () => [[tile(), 'итог']], watch: watchBit,
      text: 'Вы собрали одну зону из трёх измерений, сменили форму, поправили промах и сняли пустой вид и цвет.',
      why: 'Запомните: сначала «что считать», потом форма; зону двигают и подтягивают, не удаляя; «сейчас пусто» — только когда точно пусто.',
    },
  ];

  window.TRAINER_LESSONS.shapes = {
    title: 'Печь: первая зона', frame: [960, 580], steps,
    clips: { yes: 'на ролике: камень В СКИПЕ', no: 'на ролике: скип ПУСТОЙ' },
  };
})();
