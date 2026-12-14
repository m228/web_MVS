// Урок «Уровнемер», вид «стрелка»: линейка по четырём углам, зона хода указателя, проверка значения.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  // эталон в пикселях кадра учебного ролика (640×680): рейка с красными метками и место, где ходит красный указатель
  const RULER = [[200, 612], [272, 614], [326, 49], [254, 47]];          // низ-лево, низ-право, верх-право, верх-лево
  const TRACK = [[338, 60], [438, 60], [438, 612], [338, 612]];
  const CORNER = 30;                                                      // на сколько пикселей можно промахнуться углом линейки

  const zone = () => { const c = cam(); return c ? c.zones.find((z) => z.type === 'gate') || null : null; };
  const scale = (pts, fs) => pts.map((p) => [p[0] * 640 / fs[0], p[1] * 680 / fs[1]]);
  const inside = (p, x, y) => {
    let hit = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      if ((p[i][1] > y) !== (p[j][1] > y) && x < (p[j][0] - p[i][0]) * (y - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0]) hit = !hit;
    }
    return hit;
  };
  // линейка годится, если её углы стоят у углов рейки или она в целом ложится на рейку (два клика по диагонали тоже допустимы)
  function rulerProblem(r) {
    if (RULER.every((c) => r.some((p) => Math.hypot(p[0] - c[0], p[1] - c[1]) <= CORNER))) return '';
    let ref = 0, own = 0, both = 0;
    for (let x = 4; x < 640; x += 6) {
      for (let y = 4; y < 680; y += 6) {
        const a = inside(RULER, x, y), b = inside(r, x, y);
        if (a) ref += 1;
        if (b) own += 1;
        if (a && b) both += 1;
      }
    }
    return ref && own && both / ref >= 0.7 && both / own >= 0.5 ? '' : 'линейка не лежит на рейке: уберите точки (правая кнопка) и отметьте заново';
  }
  const trackProblem = (pts) => {
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    return x1 > 448 ? 'справа захвачен красный бантик на трубе: программа может принять его за указатель'
      : x0 < 300 ? 'зона заехала на рейку: её красные метки не указатель'
        : x0 > 370 || x1 < 395 ? 'зона мимо указателя — обведите полосу, по которой ходит красная стрелка'
          : y0 > 180 || y1 < 560 ? 'зона короткая: она нужна на весь ход указателя, почти на всю высоту рейки' : '';
  };
  const mark = () => (MD.mark && MD.mark.gauge ? MD.mark : null);
  const markFs = (m) => [m.fw || 640, m.fh || 680];
  const markRuler = () => { const m = mark(); return m && m.ruler ? rulerProblem(scale(m.ruler, markFs(m))) : null; };
  const markTrack = () => { const m = mark(); return m && m.ruler && m.pts.length >= (m.gs === 'poly' ? 3 : 2) ? trackProblem(scale(ggShape(m.pts), markFs(m))) : null; };
  const zoneProblem = () => {
    const z = zone(), c = cam();
    if (!z) return 'уровнемер ещё не добавлен';
    const fs = c.frame_size || [640, 680];
    return rulerProblem(scale(z.ruler, fs)) || trackProblem(scale(z.points, fs));
  };
  const added = () => !!zone() && !zoneProblem();

  const live = () => {
    const st = MV.states[UI.CAM], r = st && st.result, z = zone();
    return r && r.alive && z ? (r.zones || []).find((q) => q.id === z.id) || null : null;
  };
  const pct = () => { const z = live(); return z && z.valid ? Number(z.pct) : null; };
  const marks = () => {
    const z = zone(), pts = z && UI.onScreen(z.points, cam());
    if (!pts) return [];
    const v = pct();
    return [{ pts, kind: v == null ? 'is-still' : 'is-clear', text: v == null ? 'НЕТ ДАННЫХ' : 'УРОВЕНЬ ' + ggFmt(v) }];
  };
  const card = () => { const z = zone(), v = z && byId('md-zv-' + UI.CAM + '-' + z.id); return v ? v.closest('.md-gauge') : null; };
  const calRow = () => { const z = zone(); return z ? byId('md-ggc-' + UI.CAM + '-' + z.id) : null; };
  const field = (f) => { const c = card(); return c ? c.querySelector('[data-f="' + f + '"]') : null; };
  const read = 7;                                                         // секунд на чтение: «Далее» откроется не раньше
  const wait = (ctx) => 'читайте, ещё ' + Math.max(0, Math.ceil(read - ctx.sinceStep)) + ' с';
  const kindBtn = () => document.querySelector('#mmGauge [data-ggk="gate"]');

  const steps = [
    UI.intro('Шибер: по рейке с красными метками ходит красный указатель. Научим программу показывать положение в процентах.', 'учебная камера: шибер'),
    UI.openPanel(),
    UI.openMark('gauge', 'Уровень', 'Уровнемер читает по картинке число от 0 до 100 %.', () => !!zone()),
    {
      title: 'Выберите вид «Стрелка»', text: 'Слева под видом разметки — переключатель. Вид «Стрелка» размечается в два шага: сначала линейка (рейка с метками), потом указатель. «Столбик» здесь не нужен.',
      why: 'Шибер — это неподвижная рейка и красный указатель, который ходит рядом с ней, поэтому берём «Стрелку». «Столбик» нужен для другого: когда уровень виден цветом внутри трубки.',
      target: () => (mark() ? [[kindBtn(), 'нажмите «Стрелка»']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => (mark() ? kindBtn() : byId('mdMark')), done: () => !!zone() || !!(mark() && mark().gk === 'gate'),
    },
    {
      title: 'Шаг 1: отметьте линейку', text: 'Кликните по четырём углам рейки с красными метками: два нижних и два верхних. Мышка показывает порядок. Можно и двумя кликами по диагонали и «Дальше», но по углам точнее.',
      why: 'Низ линейки — это 0 %, верх — 100 %. Рейка на кадре наклонена, поэтому четыре угла точнее прямоугольника.',
      example: RULER,
      target: () => (zone() ? [[tile(), 'уровнемер добавлен']] : mark() ? [[byId('mmStage'), 'четыре угла рейки']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => {
        if (zone()) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        if (m.ruler) return markRuler() ? byId('mmUndo') : null;
        const n = m.pts.length;
        return n < 4 ? UI.tap(RULER[n]) : byId('mmUndo');
      },
      done: () => !!zone() || markRuler() === '',
      status: () => { const m = mark(); return !m ? 'окно разметки закрыто' : m.ruler ? markRuler() || 'линейка годится' : 'углов: ' + m.pts.length + ' из 4'; },
    },
    {
      title: 'Форма зоны', text: 'Под видом разметки выберите «Ломаная».',
      why: 'Зону хода указателя можно обвести прямоугольником (два клика) или ломаной (от трёх точек). Ломаная годится всегда, в том числе когда рейка наклонена, поэтому учимся ей.',
      target: () => (zone() ? [[tile(), 'уровнемер добавлен']] : mark() ? [[byId('mmGShape'), 'выберите «Ломаная»']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => (zone() ? null : mark() ? (mark().gs === 'poly' ? null : document.querySelector('#mmGShape [data-ggs="poly"]')) : byId('mdMark')),
      done: () => !!zone() || !!(mark() && mark().ruler && mark().gs === 'poly'),
    },
    {
      title: 'Шаг 2: обведите ход указателя',
      text: 'Четыре клика по углам узкой полосы справа от рейки, где ходит красная стрелка, на всю её высоту. Красный бантик на трубе не захватывайте.',
      why: 'Программа ищет красное пятно только в этой зоне. Всё красное внутри неё она может принять за указатель.',
      example: TRACK,
      target: () => (zone() ? [[tile(), 'уровнемер добавлен']] : mark() ? [[byId('mmStage'), 'полоса хода указателя']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => {
        if (zone()) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        if (m.pts.length >= 3) return markTrack() ? byId('mmUndo') : null;
        return UI.tap(TRACK[m.pts.length]);
      },
      done: () => !!zone() || (!!mark() && mark().pts.length >= 3 && markTrack() === ''),
      status: () => { const m = mark(); return !m ? 'окно разметки закрыто' : m.pts.length < 3 ? 'точек: ' + m.pts.length + ' (нужно от трёх)' : markTrack() || 'зона годится'; },
    },
    {
      title: 'Сохраните', text: 'Нажмите «Готово».', why: 'Пока не нажато, разметка не сохранена.',
      target: () => (zone() ? [[tile(), 'уровнемер на камере']] : [[byId('mmOk'), 'нажмите «Готово»']]),
      point: () => (zone() ? null : byId('mmOk')), done: () => added() && saved(),
      status: () => (!zone() ? 'ещё не сохранено' : zoneProblem() ? zoneProblem() + '. Удалите уровнемер (✕ в карточке) и разметьте заново' : 'сохраняется…'),
    },
    {
      title: 'Проверка значения', text: 'Под зоной на камере и в карточке уровнемера появились проценты. Сравните с рейкой: на какой высоте стоит стрелка.',
      why: 'Это главное, что проверяет человек: совпадает ли число с тем, что видно глазами. Значение — медиана последних кадров, поэтому чуть запаздывает.',
      target: () => (card() ? [[card(), 'значение в карточке'], [tile(), 'сравните с рейкой']] : [[tile(), 'смотрите на камеру']]),
      watch: marks, done: (ctx) => ctx.sinceClip > 15 && pct() != null, pause: 6000,
      status: (ctx) => (pct() == null ? 'жду значение…' : 'уровень ' + ggFmt(pct()) + (ctx.sinceClip <= 15 ? ' · посмотрите ещё ' + Math.ceil(15 - ctx.sinceClip) + ' с' : '')),
    },
    {
      title: 'Если 0 или 100 не там', text: 'Кнопки «это 0 %» и «это 100 %» подгоняют линейку под настоящий ход: их нажимают, когда задвижка стоит в крайнем положении. Здесь нажимать не нужно.',
      why: 'Метки на рейке не всегда совпадают с настоящими крайними положениями механизма.',
      target: () => (calRow() ? [[calRow(), 'подгонка по крайним положениям'], [tile(), '']] : [[tile(), '']]), watch: marks,
    },
    {
      title: 'Пятно и кадры: чтобы значение не прыгало',
      text: 'В карточке уровнемера найдите «пятно от» и «кадров». Ничего менять не нужно, только посмотрите.',
      why: 'Пятно — красное скопление точек указателя на кадре; программа ищет его в вашей зоне. «Пятно от» — минимум точек: пятно мельче (блик, красная мелочь) не считается указателем. «Кадров» — значение берётся как медиана стольких последних кадров: одиночный сбой не прыгает в показание, но число чуть запаздывает (примерно на половину этих кадров).',
      target: () => (card() ? [[field('ggarea'), 'пятно: красный указатель, минимум точек'], [field('ggsmooth'), 'кадров: по скольким последним считаем'], [tile(), '']] : [[tile(), '']]),
      point: () => field('ggarea'), watch: marks,
      done: (ctx) => ctx.sinceStep >= read, status: wait, pause: 500,
    },
    {
      title: 'Удержание: если пятно пропало',
      text: 'Рядом поле «держать, с». Тоже только смотрим.',
      why: 'Пятно может пропасть: человек закрыл рейку, пар, пропала картинка. Тогда программа столько секунд держит последнее значение (в карточке жёлтое «держу …»), а потом пишет «нет данных» (−1). Так показание не обнуляется на пару секунд потери, но и старое число не висит вечно.',
      target: () => (card() ? [[field('gghold'), 'держать: сколько секунд хранить последнее значение'], [tile(), '']] : [[tile(), '']]),
      point: () => field('gghold'), watch: marks,
      done: (ctx) => ctx.sinceStep >= read, status: wait, pause: 500,
    },
    {
      title: 'Готово', finish: true,
      text: 'Вы разметили линейку и ход указателя и проверили значение. На настоящей камере порядок тот же.',
      why: 'Запомните: линейка — по четырём углам рейки; в зоне указателя ничего красного, кроме самого указателя; проверяйте число глазами; «пятно от», «кадров» и «держать» гасят блики и короткие пропажи.',
      target: () => [[tile(), 'итог']], watch: marks,
    },
  ];

  window.TRAINER_LESSONS.gauge = { title: 'Шибер: указатель', frame: [640, 680], clips: { main: 'на ролике: шибер и рейка' }, steps };
})();
