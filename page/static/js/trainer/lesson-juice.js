// Урок «Стаканы сока»: круги на семи стаканах, эталоны «чистый» и «грязный», проверка по всем стаканам.
// Разметка эталона — по ролику 19.11: стаканы 2, 3, 4, 7 прозрачные, 1 и 5 мутные, 6 грязный (разметка Макса).
(() => {
  const CAM = 'rtsp_train';
  const REF = [[127, 222], [272, 218], [421, 212], [573, 203], [737, 193], [888, 180], [1040, 170]];   // центры стаканов на кадре 1200×440
  const TRUE = [1, 0, 0, 0, 1, 2, 0];                    // 0 прозрачный, 1 мутный, 2 грязный
  const NEAR = 34;                                       // дальше от центра — кружок уже захватывает борт стакана
  // на каких стаканах снимаем эталоны. «Чистый» — со стакана 2: он средний по яркости среди прозрачных, с самого тёмного (3)
  // остальные прозрачные выглядели бы мутными
  const CLEAN_NO = 2, DIRTY_NO = 6;
  const KIND = ['is-clear', 'is-turbid', 'is-dirty', 'is-still'];
  const WORD = ['прозрачный', 'мутный', 'грязный', 'пусто'];

  const byId = (id) => document.getElementById(id);
  const cam = () => (typeof mvCam === 'function' ? mvCam(CAM) : null);
  const cups = () => { const c = cam(); return c ? c.zones.filter((z) => z.type === 'clarity') : []; };
  const saved = () => !MV.dirty;
  const tile = () => document.querySelector('[data-tile-screen]');
  const state = (z) => {
    const st = MV.states[CAM], r = st && st.result;
    const lz = r && r.alive && z ? (r.zones || []).find((q) => q.id === z.id) : null;
    return lz && lz.valid ? mvClarityLevel(lz) : null;
  };

  // центры (в пикселях кадра fs) -> что не так; пусто — все семь на месте
  function problem(centers, fs) {
    const pts = centers.map((p) => [p[0] * 1200 / fs[0], p[1] * 440 / fs[1]]);
    const near = (p, r) => Math.hypot(p[0] - r[0], p[1] - r[1]) <= NEAR;
    const bad = pts.findIndex((p) => !REF.some((r) => near(p, r)));
    if (bad >= 0) return 'кружок ' + (bad + 1) + ' мимо центра стакана';
    if (REF.some((r) => pts.filter((p) => near(p, r)).length > 1)) return 'на одном стакане два кружка';
    return pts.length < REF.length ? 'отмечено стаканов: ' + pts.length + ' из ' + REF.length : '';
  }
  const markProblem = () => { const m = MD.mark; return m ? problem(m.pts, [m.fw || 1200, m.fh || 440]) : 'окно разметки закрыто'; };
  const cupsProblem = () => problem(cups().map((z) => z.center), (cam() && cam().frame_size) || [1200, 440]);
  const added = () => cups().length > 0 && !cupsProblem();
  // зона стакана с номером no (слева направо), в каком бы порядке его ни отметили
  const cup = (no) => {
    const fs = (cam() && cam().frame_size) || [1200, 440], r = REF[no - 1];
    return cups().find((z) => Math.hypot(z.center[0] * 1200 / fs[0] - r[0], z.center[1] * 440 / fs[1] - r[1]) <= NEAR) || null;
  };
  const rowOf = (no) => { const z = cup(no); return z ? byId('jc-r-' + CAM + '-' + z.id) : null; };
  const buttonOf = (no, f) => { const row = rowOf(no); return row ? row.querySelector('[data-f="' + f + '"]') : null; };
  const juiceTab = () => document.querySelector('[data-md-tab="juice"]');
  const kindTab = () => document.querySelector('[data-mm-kind="juice"]');
  const marking = () => !!(MD.mark && MD.mark.kind === 'juice');

  const hasClean = () => { const c = cam(); return !!(c && Array.isArray(c.clarity_clean) && c.clarity_clean[0] < 32 && saved()); };
  const hasDirty = () => { const c = cam(); return !!(c && Array.isArray(c.clarity_shift) && c.clarity_shift[0] > 20 && saved()); };
  const matched = () => REF.filter((_, i) => state(cup(i + 1)) === TRUE[i]).length;

  // кружок стакана поверх камеры и слово под ним
  function marks(only) {
    const c = cam();
    if (!c) return [];
    return REF.map((_, i) => {
      const z = cup(i + 1);
      if (!z || (only && !only.includes(i + 1))) return null;
      const ring = [...Array(20)].map((_x, k) => [z.center[0] + z.radius * 1.5 * Math.cos(k * Math.PI / 10), z.center[1] + z.radius * 1.5 * Math.sin(k * Math.PI / 10)]);
      const pts = window.TRAINER_UI.onScreen(ring, c);
      if (!pts) return null;
      const s = only ? (i + 1 === DIRTY_NO ? 2 : 0) : state(z);
      if (s == null) return null;
      return { pts, kind: KIND[s], text: only ? 'стакан ' + (i + 1) : WORD[s], small: true, row: i % 2 };     // через один ниже — соседние не налезают
    }).filter(Boolean);
  }

  const lightRef = (no, f, label) => () => {
    if (MD.tab !== 'juice') return [[juiceTab(), 'вкладка «Сок»']];
    return [[buttonOf(no, f), label], [tile(), 'это стакан ' + no]];
  };
  const pointRef = (no, f) => () => (MD.tab !== 'juice' ? juiceTab() : buttonOf(no, f));

  const steps = [
    {
      title: 'Что будем делать',
      text: 'Семь стаканов с соком. Научим программу различать прозрачный, мутный и грязный. Нажмите «Далее».',
      why: 'Это запись с завода вместо камеры. Настоящие настройки и ПЛК тренажёр не трогает.',
      target: () => [[tile(), 'учебная камера: стаканы']],
    },
    {
      title: 'Откройте панель КЗ', text: 'Нажмите кнопку КЗ в меню камеры.',
      why: 'В этой панели разметка, эталоны и графики.',
      target: () => [[byId('multiMotionBtn'), 'кнопка КЗ']], point: () => byId('multiMotionBtn'), done: () => MV.dockOpen,
    },
    {
      title: 'Откройте разметку стаканов', text: 'Нажмите «Разметить», потом слева вверху «Цветомер».',
      why: 'У цветомера своя разметка: не многоугольник, а кружок на каждом стакане.',
      target: () => (!MD.mark ? [[byId('mdMark'), 'нажмите']] : [[kindTab(), '«Цветомер»']]),
      point: () => (!MD.mark ? byId('mdMark') : kindTab()), done: () => marking() || cups().length > 0,
    },
    {
      title: 'Отметьте семь стаканов',
      text: 'Кликните в середину каждого стакана, по порядку слева направо. Ошиблись — правой кнопкой уберите последний.',
      why: 'Программа смотрит только на цвет внутри кружка. Борт стакана и пена исказят цвет.',
      example: { dots: REF, r: 28 },
      target: () => {
        if (cups().length) return [[tile(), 'стаканы добавлены']];
        if (!marking()) return !MD.mark ? [[byId('mdMark'), 'нажмите']] : [[kindTab(), '«Цветомер»']];
        const n = MD.mark.pts.length;
        return n >= 7 && !markProblem() ? [[byId('mmStage'), 'все семь на месте']] : [[byId('mmStage'), n ? 'отмечено ' + n + ' из 7' : 'кликайте в середину стаканов']];
      },
      point: () => {
        if (cups().length) return null;
        if (!marking()) return !MD.mark ? byId('mdMark') : kindTab();
        const n = MD.mark.pts.length;
        if (n >= 7) return markProblem() ? byId('mmUndo') : null;
        const [x, y] = REF[n];
        return { path: [[x + 90, y + 110], [x, y]], lead: true };
      },
      done: () => (cups().length ? !cupsProblem() : marking() && MD.mark.pts.length === 7 && !markProblem()),
      status: () => (cups().length ? cupsProblem() || 'все семь на месте' : markProblem()),
    },
    {
      title: 'Добавьте стаканы', text: 'Нажмите «Добавить стаканы: 7».',
      why: 'Пока не нажато, кружки не сохранены.',
      target: () => (cups().length ? [[tile(), 'на камере появились кружки']] : [[byId('mmOk'), 'нажмите']]),
      point: () => (cups().length ? null : byId('mmOk')), done: () => added() && saved(),
      status: () => (!cups().length ? 'стаканы ещё не добавлены' : cupsProblem() ? cupsProblem() + '. Удалите лишние на вкладке «Сок» и разметьте заново' : 'сохраняется…'),
    },
    {
      title: 'Эталон «чистый»',
      text: 'В стакане 2 прозрачный сок. В его строке нажмите первую кнопку — «чистый».',
      why: 'Программа запоминает цвет прозрачного сока за последние 30 секунд. Один эталон на все стаканы, поэтому берите заведомо прозрачный.',
      target: lightRef(CLEAN_NO, 'clean', 'нажмите «чистый»'), point: pointRef(CLEAN_NO, 'clean'),
      watch: () => marks([CLEAN_NO]), done: hasClean, pause: 2000,
      status: () => {
        const c = cam();
        if (c && Array.isArray(c.clarity_clean) && c.clarity_clean[0] >= 32) return 'это цвет не прозрачного сока: нажмите «чистый» именно у стакана 2';
        return 'эталон «чистый» ещё не снят';
      },
    },
    {
      title: 'Эталон «грязный»',
      text: 'Стакан 6 совсем грязный. В его строке нажмите вторую кнопку — «грязный».',
      why: 'Между «чистым» и «грязным» программа строит шкалу мутности от 10 до 90. Всё остальное она оценит по этой шкале.',
      target: lightRef(DIRTY_NO, 'dirty', 'нажмите «грязный»'), point: pointRef(DIRTY_NO, 'dirty'),
      watch: () => marks([DIRTY_NO]), done: hasDirty, pause: 2000,
      status: () => {
        const c = cam();
        if (c && Array.isArray(c.clarity_shift) && c.clarity_shift[0] <= 20) return 'этот стакан слишком похож на чистый: нажмите «грязный» именно у стакана 6';
        return 'эталон «грязный» ещё не снят';
      },
    },
    {
      title: 'Проверка по всем стаканам',
      text: 'Под каждым стаканом написано, что решила программа. Подождите: она сглаживает цвет и не меняет решение сразу.',
      why: 'Так проверяют настройку: сравнить слова программы с тем, что видите сами. Здесь 1 и 5 мутные, 6 грязный, остальные прозрачные.',
      target: () => (MD.tab !== 'juice' ? [[juiceTab(), 'вкладка «Сок»']] : [[tile(), 'смотрите на подписи под стаканами']]),
      watch: () => marks(), done: (ctx) => ctx.sinceClip > 25 && matched() >= 6, pause: 5000,
      status: (ctx) => 'совпало с эталоном: ' + matched() + ' из 7' + (ctx.sinceClip <= 25 ? ' · подождите ' + Math.ceil(25 - ctx.sinceClip) + ' с' : ''),
    },
    {
      title: 'Готово', finish: true,
      text: 'Вы разметили стаканы, задали два эталона и проверили решение. На настоящей камере порядок тот же.',
      why: 'Запомните: кружок внутри стакана; «чистый» и «грязный» снимают с заведомо таких стаканов; поменялся свет — эталоны снимают заново.',
      target: () => [[tile(), 'итог']], watch: () => marks(),
    },
  ];

  window.TRAINER_LESSONS.juice = { title: 'Стаканы сока', frame: [1200, 440], aspect: '1200 / 520', clips: { main: 'на ролике: семь стаканов с соком' }, steps };
})();
