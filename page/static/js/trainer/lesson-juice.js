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
  // стакан, у которого кружок «съезжает» после добавления: учим двигать готовую разметку; сдвиг меньше NEAR, чтобы стакан ещё находился
  const SKEW_NO = 4, SKEW = [24, 20], FIXED = 10;
  const WORD = ['чистый', 'мутный', 'грязный', 'пусто'];       // слова как в основной вкладке «Сок»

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
  // лишние кружки по порядку отметки: { i — индекс, dup — на стакане уже есть другой кружок, иначе мимо всех центров }
  function extras(centers, fs) {
    const taken = new Set(), out = [];
    centers.forEach((c, i) => {
      const p = [c[0] * 1200 / fs[0], c[1] * 440 / fs[1]];
      const d = REF.map((r) => Math.hypot(p[0] - r[0], p[1] - r[1])), k = d.indexOf(Math.min(...d));
      if (d[k] > NEAR) out.push({ i, dup: false });
      else if (taken.has(k)) out.push({ i, dup: true });
      else taken.add(k);
    });
    return out;
  }
  const why = (e) => (e.dup ? 'на этом стакане уже есть кружок' : 'он не попал в центр стакана');
  function problem(centers, fs) {
    const ex = extras(centers, fs)[0];
    if (ex) return 'лишний кружок ' + (ex.i + 1) + ': ' + why(ex);
    return centers.length < REF.length ? 'отмечено стаканов: ' + centers.length + ' из ' + REF.length : '';
  }
  const markFs = () => { const m = MD.mark; return [m.fw || 1200, m.fh || 440]; };
  const markProblem = () => { const m = MD.mark; return m ? problem(m.pts, markFs()) : 'окно разметки закрыто'; };
  const cupsFs = () => (cam() && cam().frame_size) || [1200, 440];
  const cupsProblem = () => problem(cups().map((z) => z.center), cupsFs());
  // лишний кружок в окне разметки и после добавления (на вкладке «Сок»)
  const markExtra = () => (marking() ? extras(MD.mark.pts, markFs())[0] || null : null);
  const cupsExtra = () => extras(cups().map((z) => z.center), cupsFs())[0] || null;
  const markHint = (e) => 'Вы отметили лишний кружок ' + (e.i + 1) + ': ' + why(e) + '. ' + (e.i === MD.mark.pts.length - 1
    ? 'Уберите его правой кнопкой или кнопкой «Отменить»'
    : 'Правой кнопкой или «Отменить» убирайте последние кружки до кружка ' + (e.i + 1) + ' включительно и поставьте заново');
  const cupsHint = (e) => 'Вы отметили лишний кружок ' + (e.i + 1) + ': ' + why(e) + '. Нажмите ✕ в подсвеченной строке и оставьте семь';
  // подсветка лишнего: в окне разметки — поле с картинкой, после добавления — строка и её ✕
  function extraTarget() {
    const m = markExtra(), c = cupsExtra();
    if (m) return [[byId('mmStage'), 'лишний кружок ' + (m.i + 1) + ': уберите']];
    if (!c) return null;
    if (MD.tab !== 'juice') return [[juiceTab(), 'вкладка «Сок»']];
    const row = byId('jc-r-' + CAM + '-' + cups()[c.i].id);
    return [[row && row.querySelector('[data-f="del"]'), 'нажмите ✕: лишний кружок ' + (c.i + 1)], [row, 'строка лишнего кружка'], [tile(), '']];
  }
  const extraPoint = () => {
    if (markExtra()) return byId('mmUndo');
    const c = cupsExtra();
    if (!c) return null;
    if (MD.tab !== 'juice') return juiceTab();
    const row = byId('jc-r-' + CAM + '-' + cups()[c.i].id);
    return row && row.querySelector('[data-f="del"]');
  };
  // кружок «лишний» на кадре камеры (только после добавления)
  function extraMark() {
    const c = cam(), e = cupsExtra();
    if (!c || !e) return [];
    const z = cups()[e.i];
    const ring = [...Array(20)].map((_x, k) => [z.center[0] + z.radius * 1.5 * Math.cos(k * Math.PI / 10), z.center[1] + z.radius * 1.5 * Math.sin(k * Math.PI / 10)]);
    const pts = window.TRAINER_UI.onScreen(ring, c);
    return pts ? [{ pts, kind: KIND[2], text: 'лишний', small: true }] : [];
  }
  const added = () => cups().length > 0 && !cupsProblem();
  // зона стакана с номером no (слева направо), в каком бы порядке его ни отметили
  const cup = (no) => {
    const fs = (cam() && cam().frame_size) || [1200, 440], r = REF[no - 1];
    return cups().find((z) => Math.hypot(z.center[0] * 1200 / fs[0] - r[0], z.center[1] * 440 / fs[1] - r[1]) <= NEAR) || null;
  };
  const rowOf = (no) => { const z = cup(no); return z ? byId('jc-r-' + CAM + '-' + z.id) : null; };
  const buttonOf = (no, f) => { const row = rowOf(no); return row ? row.querySelector('[data-f="' + f + '"]') : null; };
  let skewed = false;
  const skewZone = () => cup(SKEW_NO);
  // на стакане 4 кружок сдвигаем один раз, сразу после того как ученик добавил стаканы
  function skew() {
    const z = skewZone(), c = cam();
    if (skewed || !z || !c || typeof mdEdit !== 'function') return;
    skewed = true;
    const fs = c.frame_size || [1200, 440], r = REF[SKEW_NO - 1];
    mdEdit(() => { z.center = [Math.round((r[0] + SKEW[0]) * fs[0] / 1200), Math.round((r[1] + SKEW[1]) * fs[1] / 440)]; }, true);
  }
  // на сколько кружок стакана 4 отстоит от его середины (в пикселях кадра 1200×440)
  const skewOff = () => {
    const z = skewZone(), fs = (cam() && cam().frame_size) || [1200, 440], r = REF[SKEW_NO - 1];
    return z ? Math.hypot(z.center[0] * 1200 / fs[0] - r[0], z.center[1] * 440 / fs[1] - r[1]) : null;
  };
  const skewFixed = () => { const d = skewOff(); return d !== null && d <= FIXED && saved(); };
  const skewRow = () => { const z = skewZone(); return z ? document.querySelector('#motionMarkModal [data-mm-edit="' + z.id + '"]') : null; };
  const juiceTab = () => document.querySelector('[data-md-tab="juice"]');
  const kindTab = () => document.querySelector('[data-mm-kind="juice"]');
  const marking = () => !!(MD.mark && MD.mark.kind === 'juice');

  const hasClean = () => { const c = cam(); return !!(c && Array.isArray(c.clarity_clean) && c.clarity_clean[0] < 32 && saved()); };
  const hasDirty = () => { const c = cam(); return !!(c && Array.isArray(c.clarity_shift) && c.clarity_shift[0] > 20 && saved()); };
  const matched = () => REF.filter((_, i) => state(cup(i + 1)) === TRUE[i]).length;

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
      text: 'Семь стаканов с соком. Сами отметим стаканы, потом снимем два эталона и проверим, как программа отличает прозрачный сок от мутного и грязного.',
      why: 'Это запись с завода вместо камеры. Настоящие настройки и ПЛК тренажёр не трогает.',
      target: () => [[tile(), 'учебная камера: стаканы']],
    },
    {
      title: 'Откройте панель КЗ', text: 'Нажмите кнопку КЗ в меню камеры.',
      why: 'В этой панели эталоны, настройки стаканов и графики.',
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
        if (cups().length) return extraTarget() || [[tile(), 'стаканы добавлены']];
        if (!marking()) return !MD.mark ? [[byId('mdMark'), 'нажмите']] : [[kindTab(), '«Цветомер»']];
        const ex = extraTarget();
        if (ex) return ex;
        const n = MD.mark.pts.length;
        return n >= 7 && !markProblem() ? [[byId('mmStage'), 'все семь на месте']] : [[byId('mmStage'), n ? 'отмечено ' + n + ' из 7' : 'кликайте в середину стаканов']];
      },
      point: () => {
        if (cups().length) return extraPoint();
        if (!marking()) return !MD.mark ? byId('mdMark') : kindTab();
        if (markExtra()) return extraPoint();
        const n = MD.mark.pts.length;
        if (n >= 7) return markProblem() ? byId('mmUndo') : null;
        const [x, y] = REF[n];
        return { path: [[x + 90, y + 110], [x, y]], lead: true };
      },
      done: () => (cups().length ? !cupsProblem() : marking() && MD.mark.pts.length === 7 && !markProblem()),
      watch: extraMark,
      status: () => {
        const c = cupsExtra(), m = markExtra();
        return cups().length ? (c ? cupsHint(c) : cupsProblem() || 'все семь на месте') : m ? markHint(m) : markProblem();
      },
    },
    {
      title: 'Добавьте стаканы', text: 'Нажмите «Добавить стаканы: 7».',
      why: 'Пока не нажато, кружки не сохранены.',
      target: () => (cups().length ? extraTarget() || [[tile(), 'на камере появились кружки']] : extraTarget() || [[byId('mmOk'), 'нажмите']]),
      point: () => (cups().length ? extraPoint() : extraPoint() || byId('mmOk')), watch: extraMark, done: () => { if (added() && saved()) { skew(); return true; } return false; },
      status: () => {
        const c = cupsExtra(), m = markExtra();
        if (!cups().length) return m ? markHint(m) : 'стаканы ещё не добавлены';
        return c ? cupsHint(c) : cupsProblem() ? cupsProblem() + '. Удалите лишние на вкладке «Сок» и разметьте заново' : 'сохраняется…';
      },
    },
    {
      title: 'Кружок съехал', text: 'Посмотрите на стакан 4: кружок стоит не по центру, а правее и ниже. При быстрой разметке так бывает. Удалять стакан не нужно: готовый кружок можно подвинуть.',
      why: 'Программа смотрит цвет только внутри кружка. Если он залезет на борт или на соседний стакан, мутность будет неверной.',
      target: () => [[tile(), 'стакан 4: кружок мимо центра']], watch: () => shown({ [SKEW_NO]: [1, 'СЪЕХАЛ'] }),
      done: (ctx) => ctx.sinceStep >= read && !!skewZone(), status: wait, pause: 500,
    },
    {
      title: 'Откройте правку стакана', text: 'Нажмите «Разметить», потом «Цветомер», и в списке «Размечено» нажмите «Стакан 4».',
      why: 'Положение кружка правят в том же окне, где его ставили: стакан открывается на правку, остальные настройки не меняются.',
      target: () => {
        if (!MD.mark) return [[byId('mdMark'), 'нажмите']];
        if (!marking()) return [[kindTab(), '«Цветомер»']];
        return [[skewRow(), 'стакан 4']];
      },
      point: () => (!MD.mark ? byId('mdMark') : !marking() ? kindTab() : MD.mark.edit ? null : skewRow()),
      done: () => !!(MD.mark && MD.mark.edit && skewZone() && MD.mark.edit === skewZone().id),
    },
    {
      title: 'Подвиньте кружок', text: 'Возьмите жёлтую точку в центре кружка и перетащите на середину стакана 4. Потом нажмите «Сохранить».',
      why: 'Правится только положение: эталоны и настройки стакана остаются. Двигать можно на любом стакане, когда сдвинулся свет или камера.',
      target: () => (MD.mark && MD.mark.edit ? [[byId('mmStage'), 'перетащите точку на середину стакана']] : [[tile(), 'кружок исправлен']]),
      point: () => {
        const m = MD.mark;
        if (!m || !m.edit || !m.pts || !m.pts[0]) return null;
        const r = REF[SKEW_NO - 1], fw = m.fw || 1200, fh = m.fh || 440, [x, y] = m.pts[0];
        const gx = r[0] * fw / 1200, gy = r[1] * fh / 440;
        return Math.hypot(x - gx, y - gy) <= FIXED ? byId('mmOk') : { path: [[x * 1200 / fw, y * 440 / fh], [r[0], r[1]]], lead: true };
      },
      done: skewFixed,
      status: () => {
        const d = skewOff(), m = MD.mark;
        if (m && m.edit && m.pts && m.pts[0]) {
          const r = REF[SKEW_NO - 1], fw = m.fw || 1200, fh = m.fh || 440;
          if (Math.hypot(m.pts[0][0] - r[0] * fw / 1200, m.pts[0][1] - r[1] * fh / 440) <= FIXED) return 'точка на месте: нажмите «Сохранить»';
        }
        return d !== null && d > FIXED ? 'кружок стакана 4 ещё не по центру' : 'сохраняется…';
      },
    },
    {
      title: 'Откройте вкладку «Сок»', text: 'Во вкладке «Сок» по строке на каждый стакан.',
      why: 'Здесь по стакану видна мутность от 0 до 100, эталоны и настройки.',
      target: () => [[juiceTab(), 'вкладка «Сок»']], point: juiceTab, done: () => MD.tab === 'juice' && cups().length > 0,
    },
    {
      title: 'Прозрачный сок', text: 'Смотрите на стакан 2: сок в нём прозрачный. Это «чистый»: дно и стенки видны насквозь.',
      why: 'У прозрачного сока ровный цвет без мути. По нему программа получает точку «чисто» на шкале мутности.',
      target: () => [[tile(), 'стакан 2: прозрачный']], watch: () => shown({ 2: [0, 'ЧИСТЫЙ'] }),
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
      why: 'Настройки здесь только для знакомства, менять в уроке ничего не надо. Шестерёнка открывает положение кружка и отбор точек. Запись в ПЛК настраивается не здесь, а во вкладке «ПЛК · сценарии · группы».',
      target: () => {
        const z = cup(CLEAN_NO), row = rowOf(CLEAN_NO);
        return z && row ? [[row.querySelector('.jc-v'), 'мутность 0–100'], [buttonOf(CLEAN_NO, 'clean'), '«чистый»', 'below'], [buttonOf(CLEAN_NO, 'dirty'), '«грязный»', 'below'], [buttonOf(CLEAN_NO, 'gear'), 'настройки', 'below']] : [[juiceTab(), 'вкладка «Сок»']];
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
      text: 'Вы разметили стаканы, поправили съехавший кружок, задали два эталона и проверили решение. На настоящей камере порядок тот же.',
      why: 'Запомните: кружок внутри стакана; «чистый» и «грязный» снимают с заведомо таких стаканов; поменялся свет — эталоны снимают заново.',
      target: () => [[tile(), 'итог']], watch: () => marks(),
    },
  ];

  window.TRAINER_LESSONS.juice = { title: 'Стаканы сока', frame: [1200, 440], aspect: '1200 / 520', clips: { main: 'на ролике: семь стаканов с соком' }, steps };
})();
