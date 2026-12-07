// Урок «Стаканы сока»: показ, а не разметка. Семь кружков стоят заранее. Сначала смотрим, как выглядит прозрачный, мутный и грязный сок,
// потом снимаем два эталона, проходим по настройкам карточки (подсказки по наведению) и проверяем решение по всем стаканам.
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

  // семь кружков ставятся заранее: ученик разметку стаканов не рисует, а изучает результат
  function seed() {
    const t = setInterval(() => {
      const c = cam();
      if (!c || typeof mdEdit !== 'function' || typeof mdRodRadius !== 'function') return;
      clearInterval(t);
      if (cups().length) return;
      mdEdit(() => {
        const fs = [1200, 440];
        c.frame_size = fs;
        REF.forEach((p, i) => c.zones.push({
          id: 'j' + (i + 1), name: 'Стакан ' + (i + 1), enabled: true, type: 'clarity', metric: 'flow', points: [],
          on: 0, off: 0, invert: false, track_flow: false, smooth: 15, frames_to_on: 1, frames_to_off: 1, blur: 0, flicker_comp: false, out: null,
          center: p.slice(), radius: mdRodRadius(fs, 2),
          core: 0.7, glare_pct: 10, off_max: 1, clean: null, dirty: null, dirty_mode: 'shared',
          t_turb: JC_T_TURB, t_dirty: JC_T_DIRTY, hyst: 2, scale: 2,
        }));
      }, true);
    }, 300);
  }
  // подписи поверх выбранных стаканов: { номер: [0 прозрачный | 1 мутный | 2 грязный, слово] }
  function shown(map) {
    const c = cam();
    if (!c) return [];
    return Object.keys(map).map((no) => {
      const z = cup(Number(no));
      if (!z) return null;
      const ring = [...Array(20)].map((_x, k) => [z.center[0] + z.radius * 1.5 * Math.cos(k * Math.PI / 10), z.center[1] + z.radius * 1.5 * Math.sin(k * Math.PI / 10)]);
      const pts = window.TRAINER_UI.onScreen(ring, c);
      return pts ? { pts, kind: KIND[map[no][0]], text: map[no][1], small: true, row: Number(no) % 2 } : null;
    }).filter(Boolean);
  }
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

  const read = 6;                                      // секунд на чтение: «Далее» откроется не раньше
  const wait = (ctx) => 'читайте, ещё ' + Math.max(0, Math.ceil(read - ctx.sinceStep)) + ' с';
  const steps = [
    {
      title: 'Что будем делать',
      text: 'Семь стаканов с соком. Посмотрим, как программа отличает прозрачный сок от мутного и грязного, и снимем два эталона.',
      why: 'Это запись с завода вместо камеры. Кружки на стаканах уже стоят: разметку стаканов этот урок не показывает, его суть в эталонах и оценке.',
      target: () => [[tile(), 'учебная камера: стаканы']],
    },
    {
      title: 'Откройте панель КЗ', text: 'Нажмите кнопку КЗ в меню камеры.',
      why: 'В этой панели эталоны, настройки стаканов и графики.',
      target: () => [[byId('multiMotionBtn'), 'кнопка КЗ']], point: () => byId('multiMotionBtn'), done: () => MV.dockOpen,
    },
    {
      title: 'Откройте вкладку «Сок»', text: 'Во вкладке «Сок» по строке на каждый стакан.',
      why: 'Здесь по стакану видна мутность от 0 до 100, эталоны и настройки.',
      target: () => [[juiceTab(), 'вкладка «Сок»']], point: juiceTab, done: () => MD.tab === 'juice' && cups().length > 0,
    },
    {
      title: 'Окно разметки стаканов', text: 'Нажмите «Разметить», потом слева вверху «Цветомер». Кружки уже стоят: в этом уроке их рисовать не надо, только посмотреть окно.',
      why: 'Разметка стаканов — это не многоугольник, а кружок на каждом стакане: программа смотрит на цвет только внутри кружка. Борт стакана и пена исказили бы его.',
      target: () => (!MD.mark ? [[byId('mdMark'), 'нажмите']] : [[kindTab(), '«Цветомер»']]),
      point: () => (!MD.mark ? byId('mdMark') : kindTab()), done: () => marking(),
    },
    {
      title: 'Выберите стакан в списке', text: 'Слева в списке «Размечено» нажмите на любой стакан: откроется его правка.',
      why: 'У каждого стакана свой регистр ПЛК, поэтому настройки открываются по стакану.',
      target: () => (marking() ? [[document.querySelector('#motionMarkModal [data-mm-edit]'), 'нажмите на стакан']] : [[byId('mdMark'), 'нажмите «Разметить»']]),
      point: () => (marking() && !MD.mark.edit ? document.querySelector('#motionMarkModal [data-mm-edit]') : null), done: () => !!(MD.mark && MD.mark.edit),
    },
    {
      title: 'Куда писать в ПЛК', text: 'Внизу слева блок «В ПЛК»: здесь выбирают регистр, куда уйдёт мутность стакана (число 0–100). Здесь ничего менять не надо, только посмотрите.',
      why: 'Мутность каждого стакана уходит в свой регистр ПЛК: 0 — чисто, 100 — грязно; пустой стакан — 0, нет данных — 65535. Регистры подбирает тот, кто настраивает ПЛК.',
      target: () => (marking() ? [[byId('mmPlcBox'), 'куда писать в ПЛК'], [byId('mmStage'), 'кружки на стаканах']] : [[byId('mdMark'), 'нажмите «Разметить»']]),
      done: (ctx) => ctx.sinceStep >= read + 3 && marking(), status: (ctx) => 'читайте, ещё ' + Math.max(0, Math.ceil(read + 3 - ctx.sinceStep)) + ' с', pause: 500,
    },
    {
      title: 'Закройте окно', text: 'Нажмите «Отмена»: разметка и регистры не меняются.',
      why: 'Мы только смотрели. Значения и кружки остались как были.',
      target: () => (MD.mark ? [[byId('mmCancel'), 'нажмите «Отмена»']] : [[tile(), 'окно закрыто']]),
      point: () => (MD.mark ? byId('mmCancel') : null), done: () => !MD.mark,
    },
    {
      title: 'Прозрачный сок', text: 'Смотрите на стакан 2: сок в нём прозрачный. Это «чистый»: дно и стенки видны насквозь.',
      why: 'У прозрачного сока ровный цвет без мути. По нему программа получает точку «чисто» на шкале мутности.',
      target: () => [[tile(), 'стакан 2: прозрачный']], watch: () => shown({ 2: [0, 'ПРОЗРАЧНЫЙ'] }),
      done: (ctx) => ctx.sinceStep >= read, status: wait, pause: 500,
    },
    {
      title: 'Мутный и грязный сок', text: 'Теперь стаканы 1 и 5: сок мутный, свет проходит хуже. А в стакане 6 сок грязный, почти непрозрачный.',
      why: 'Между «чистым» и «грязным» лежит вся шкала. Чем мутнее сок, тем сильнее его цвет отличается от «чистого», по этому и считается число.',
      target: () => [[tile(), 'стаканы 1, 5 и 6']], watch: () => shown({ 1: [1, 'МУТНЫЙ'], 5: [1, 'МУТНЫЙ'], 6: [2, 'ГРЯЗНЫЙ'] }),
      done: (ctx) => ctx.sinceStep >= read, status: wait, pause: 500,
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
      title: 'Что есть в строке стакана', text: 'В строке стакана: число мутности, кнопки «чистый» и «грязный», шестерёнка с настройками. Наведите мышь на любой значок: появится подсказка.',
      why: 'Настройки здесь только для знакомства, менять в уроке ничего не надо. Шестерёнка открывает положение кружка, отбор точек и вывод в ПЛК.',
      target: () => {
        const z = cup(CLEAN_NO), row = rowOf(CLEAN_NO);
        return z && row ? [[row.querySelector('.jc-v'), 'мутность 0–100'], [buttonOf(CLEAN_NO, 'clean'), '«чистый»'], [buttonOf(CLEAN_NO, 'dirty'), '«грязный»'], [buttonOf(CLEAN_NO, 'gear'), 'настройки']] : [[juiceTab(), 'вкладка «Сок»']];
      },
      done: (ctx) => ctx.sinceStep >= read + 4, status: (ctx) => 'наведите мышь на значки, ещё ' + Math.max(0, Math.ceil(read + 4 - ctx.sinceStep)) + ' с', pause: 500,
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

  window.TRAINER_LESSONS.juice = { title: 'Стаканы сока', frame: [1200, 440], aspect: '1200 / 520', clips: { main: 'на ролике: семь стаканов с соком' }, steps, start: seed };
})();
