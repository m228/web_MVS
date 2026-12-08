// Экзамен «КЗ и мультипросмотр»: лента + тестовый ПЛК на учебной камере (ролики belt_*), без подсказок.
// А — практика (5 оценок): разметка ленты, порог «жом есть», «стоит через», сценарий в тестовый ПЛК, проверка на пустом ролике.
// Б — «найди пять ошибок» в готовой разметке (5 оценок): угол на борту, порог 3, стоит через 1, шкала 100, лишняя лента.
// В — вопросы без камеры (6 оценок): лента, ПЛК, сок, шибер. Вопрос про шахту жома и валы не написан (см. TODO ниже).
// Оценка одноразовая и считается по итоговому состоянию страницы КЗ, не по пути. Шаги ход по правильности не блокируют.
// Сдан при ошибках не больше TOL из LIMIT. Пересдача только целиком (location.reload()).
window.TRAINER_LESSONS.examkz = (() => {
  const UI = window.TRAINER_UI, { cam, saved } = UI;
  const FW = 960, FH = 640;
  const LIMIT = 16;        // оценок: А 5 + Б 5 + В 6
  const TOL = 2;           // допустимо ошибок
  const WAIT_SCEN = 25;    // с: кнопка «Проверить» у сценария включается, когда в регистре уже должно что-то быть

  // Общие куски ленты. При слиянии с lesson-belt.js берём TRAINER_UI.belt = { REF, problem, toRef }, пока их нет — локальные копии.
  // Локальная копия порогов quadProblem из урока «Лента» (cover ≥ 0,55, pure ≥ 0,7): при правке урока сверить.
  const BELT = UI.belt || {};
  const REF = BELT.REF || [[390, 16], [784, 22], [885, 626], [237, 620]];
  const toRef = BELT.toRef || ((pts, fs) => pts.map((p) => [p[0] * FW / fs[0], p[1] * FH / fs[1]]));
  const inside = (p, x, y) => {
    let hit = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      if ((p[i][1] > y) !== (p[j][1] > y) && x < (p[j][0] - p[i][0]) * (y - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0]) hit = !hit;
    }
    return hit;
  };
  // cover — доля ленты внутри углов, pure — доля внутри углов, лежащая на ленте; null — углы не по порядку
  function quadStats(pts) {
    let ref = 0, own = 0, both = 0;
    for (let x = 5; x < FW; x += 8) {
      for (let y = 5; y < FH; y += 8) {
        const r = inside(REF, x, y), o = inside(pts, x, y);
        if (r) ref += 1;
        if (!o) continue;
        own += 1;
        if (r) both += 1;
      }
    }
    return own ? { cover: both / ref, pure: both / own } : null;
  }
  const quadFine = (pts, pureMin) => {
    if (!pts || pts.length !== 4) return false;
    const s = quadStats(pts);
    return !!s && s.cover >= 0.55 && s.pure >= pureMin;
  };
  // А: как в уроке «Лента» (0,7). Б: строже (0,85): с одним съехавшим углом урочная проверка проходит (замер: угол на борту даёт pure 0,72–0,80)
  const A_PURE = 0.7, B_PURE = 0.85;
  const zoneQuadOk = (z, pureMin) => {
    const c = cam();
    return quadFine(toRef(z.points || [], (c && c.frame_size) || [FW, FH]), pureMin);
  };

  // ans: true/false по ключу; log: что ответили и что ждали (для экрана итога)
  const E = { ans: {}, log: {}, sh: {}, t: {} };
  const answered = (k) => k in E.ans;
  const errors = () => Object.values(E.ans).filter((v) => !v).length;
  const passed = () => Object.keys(E.ans).length === LIMIT && errors() <= TOL;
  const give = (k, ok, given, want) => { if (answered(k)) return; E.ans[k] = !!ok; E.log[k] = { given, want }; };
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // состояние страницы КЗ
  const belts = () => { const c = cam(); return c ? c.zones.filter((z) => z.type === 'belt') : []; };
  const bnum = (z, f) => (z[f] != null ? Number(z[f]) : (typeof BL_DEF !== 'undefined' ? BL_DEF[f] : NaN));
  const secGroups = () => { const c = cam(), ids = belts().map((z) => z.id); return c ? (c.groups || []).filter((g) => g.type === 'worktimer' && g.zones.length && g.zones.every((id) => ids.includes(id))) : []; };
  const scens = () => (MV.cfg && MV.cfg.scenarios) || [];
  const liveZone = () => {
    const st = MV.states[UI.CAM], r = st && st.result, z = belts()[0];
    return r && r.alive && z ? (r.zones || []).find((q) => q.id === z.id) || null : null;
  };
  const state = () => { const l = liveZone(); return l && l.cells ? l.state || 0 : null; };
  const NAME = ['ПУСТО', 'ЖОМ СТОИТ', 'ЖОМ ИДЁТ'];

  // тестовый ПЛК: опрашиваем учебный движок (как в уроке «ПЛК и сценарии»)
  let plc = { registers: [], writes: 0 };
  const poll = () => fetch('/api/trainer/motion/plc').then((r) => (r.ok ? r.json() : null)).then((j) => { if (j && Array.isArray(j.registers)) plc = j; }).catch(() => {});
  const regOf = (s) => (s && s.out ? plc.registers.find((q) => q.kind === s.out.kind && q.address === s.out.address) : null);

  // ---------- оценщики части А ----------
  function gradeZone() {
    const z = belts()[0];
    const ok = !!z && zoneQuadOk(z, A_PURE);
    give('a_zone', ok, !z ? 'зоны «лента» нет' : ok ? 'углы по ленте' : 'углы захватывают лишнее или лента обведена не вся', 'зона «лента» по четырём углам, только по ленте, без борта и стенки');
  }
  function gradeFill() {
    const z = belts()[0], v = z ? bnum(z, 'fill_on_pct') : NaN;
    give('a_fill', !!z && v >= 15 && v <= 25, z ? 'жом есть от ' + v + ' %' : 'ленты нет', 'порог между пустой лентой (до 5 %) и жомом (от 30 %): 15–25 %');
  }
  function gradeStop() {
    const z = belts()[0], v = z ? bnum(z, 'stop_s') : NaN;
    give('a_stop', !!z && v >= 3 && v <= 6, z ? 'стоит через ' + v + ' с' : 'ленты нет', 'около 5 секунд: 3–6 с');
  }
  const scenWant = 'сценарий из «секунд в минуте» ленты, шкала 100, регистр назначен, в нём от 1 до 100 после 20 с движения жома';
  function gradeScen() {
    const gs = secGroups();
    const s = scens().find((q) => q.out && q.out.address != null && (q.sources || []).some((x) => gs.some((g) => g.id === x.group)));
    if (!s) { give('a_scen', false, 'нет сценария с источником «секунд в минуте» и регистром', scenWant); return; }
    const g = gs.find((x) => s.sources.some((y) => y.group === x.id));
    if (Number(g.scale) !== 100) { give('a_scen', false, 'шкала ' + g.scale + ', а нужны проценты (100)', scenWant); return; }
    const r = regOf(s), v = r ? Number(r.value) : null;
    give('a_scen', v != null && v >= 1 && v <= 100, 'в регистре ' + (v == null ? 'пусто' : v), scenWant);
  }
  // проверка на пустом ролике: вызывается из done шага, оценка ставится один раз
  function gradeLive(ctx) {
    if (answered('a_live')) return true;
    const want = 'на пустом ролике «ПУСТО»';
    if (!belts().length) { give('a_live', false, 'ленты нет', want); return true; }
    if (ctx.sinceClip > 12 && state() != null) {
      const l = liveZone();
      give('a_live', state() === 0, NAME[state()] + ', занято ' + Math.round(l.fill_pct || 0) + ' %', want);
      return true;
    }
    if (ctx.sinceClip > 45) { give('a_live', false, 'нет кадров от лент', want); return true; }     // камера или движок не ответили: не зависаем
    return false;
  }

  // ---------- сид части Б ----------
  // Углы: верх-лево уехал на левый борт (по замеру pure ≈ 0,78 < 0,85). Дубль: полная копия ленты 1.
  const BAD_CORNER = [[20, 200], REF[1], REF[2], REF[3]];
  const seedB = { done: false };
  function seedRun() {
    if (seedB.done) return;
    const t = setInterval(() => {
      const c = cam();
      if (!c || typeof mdEdit !== 'function' || typeof blOrder !== 'function' || typeof blAddSeconds !== 'function') return;
      clearInterval(t);
      if (seedB.done) return;
      seedB.done = true;
      mdEdit(() => {
        c.frame_size = [FW, FH];
        const mk = (id, name) => ({ id, name, type: 'belt', enabled: true, metric: 'flow', shape: 'quad', cols: 12, rows: 16, off_cells: [], base: {}, points: blOrder(BAD_CORNER), out: null, fill_on_pct: 3, stop_s: 1 });
        const z1 = mk('belt1', 'Лента 1');
        c.zones.splice(0, c.zones.length, z1, mk('belt2', 'Лента 2'));
        c.groups = [];
        blAddSeconds(c, z1);
        c.groups[0].scale = 100;               // ошибка: ПЛК ждёт секунды 0–60
        if (MV.cfg) MV.cfg.scenarios = [];     // сценарии части А не оцениваются повторно
      }, true);
    }, 300);
  }
  function gradeB() {
    const bs = belts(), gs = secGroups();
    give('b_corner', bs.some((z) => zoneQuadOk(z, B_PURE)), 'углы ленты остались захватывать лишнее', 'все четыре угла по ленте, без борта и стенки');
    give('b_fill', bs.some((z) => bnum(z, 'fill_on_pct') >= 15 && bnum(z, 'fill_on_pct') <= 25), 'жом есть от ' + (bs[0] ? bnum(bs[0], 'fill_on_pct') : '–') + ' %', 'порог 15–25 %: пар и блики не должны давать «жом есть»');
    give('b_stop', bs.some((z) => bnum(z, 'stop_s') >= 3 && bnum(z, 'stop_s') <= 6), 'стоит через ' + (bs[0] ? bnum(bs[0], 'stop_s') : '–') + ' с', '3–6 с: пауза между кусками жома не должна давать «стоит»');
    give('b_scale', gs.length > 0 && gs.every((g) => Number(g.scale) === 60), gs.length ? 'шкала ' + gs.map((g) => g.scale).join(', ') : 'вычисления «секунд в минуте» нет', 'шкала 60: контроллер ждёт секунды 0–60');
    give('b_dup', bs.length === 1, 'лент в разметке: ' + bs.length, 'одна лента: лишнюю вторую зону поверх первой нужно удалить');
  }

  // ---------- кнопки и вопросы ----------
  const goBtn = (label, enabled) => '<button type="button" data-ex="go"' + (enabled === false ? ' disabled' : '') + '>' + label + '</button>';
  const warn = '<span class="tr-pick">Ответ принимается один раз, исправить нельзя.</span>';
  const check = (key, grade, enabled) => ({
    extra: () => (answered(key) ? '' : warn + goBtn('Готово, проверить', enabled ? enabled() : true)),
    onExtra: (i) => { if (i === 'go' && !answered(key) && (!enabled || enabled())) grade(); },
    done: () => answered(key),
  });

  const shuffle = (k, list) => (E.sh[k] || (E.sh[k] = list.map((o) => ({ ...o })).sort(() => Math.random() - 0.5)));
  const ask = (q) => ({
    extra: () => (answered(q.key) ? '' : shuffle(q.key, q.opts).map((o, i) => '<button type="button" data-ex="' + i + '">' + esc(o.t) + '</button>').join('')),
    onExtra: (i) => {
      const o = shuffle(q.key, q.opts)[Number(i)];
      if (o && !answered(q.key)) give(q.key, o.ok, o.t, q.opts.filter((x) => x.ok).map((x) => x.t).join(' / '));
    },
    done: () => answered(q.key),
  });

  // Части В. Вопрос 7 про шахту жома / валы не написан: формулировки их шагов у меня не были (уроки pulp, shafts*, правят другие сессии).
  // TODO: добавить c_pulp или c_shafts сюда и в WHAT/BACK, поднять LIMIT на 1 и пересчитать TOL.
  const QUIZ = [
    { key: 'c_fill', title: 'Вопрос 1 из 6', text: 'Лента пустая, но программа показывает «жом есть»: пар и блики занимают несколько клеток. Что менять?', opts: [
      { t: 'Поднять порог «жом есть от, %»', ok: true }, { t: 'Опустить порог «жом есть от, %»' }, { t: 'Поставить шкалу вычисления 100' }, { t: 'Растянуть углы ленты шире, на борт' }] },
    { key: 'c_stop', title: 'Вопрос 2 из 6', text: 'Жом идёт кусками, и в паузе между кусками программа говорит «лента стоит». Что менять?', opts: [
      { t: 'Увеличить «стоит через, с»', ok: true }, { t: 'Уменьшить «стоит через, с»' }, { t: 'Поднять порог «жом есть от, %»' }, { t: 'Сменить шкалу с 60 на 100' }] },
    { key: 'c_scale', title: 'Вопрос 3 из 6', text: 'Лента занята на 40 % всю минуту. Что уйдёт в ПЛК при шкале 60 и при шкале 100?', opts: [
      { t: '24 и 40', ok: true }, { t: '40 и 24' }, { t: '60 и 100' }, { t: '24 и 60' }] },
    { key: 'c_chain', title: 'Вопрос 4 из 6', text: 'Лента размечена, «секунды в минуте» считаются, но регистр тестового ПЛК пуст. Чего в цепочке «окна → вычисление → сценарий → регистр» не хватает?', opts: [
      { t: 'Сценария с этим вычислением в источниках и назначенного ему регистра', ok: true }, { t: 'Ещё одной ленты' }, { t: 'Эталонов «чистый» и «грязный»' }, { t: 'Больше клеток в ленте' }] },
    { key: 'c_juice', title: 'Вопрос 5 из 6', text: 'Урок «Сок»: кружок стакана 4 стоит не по центру и залезает на борт. Что это даст и что делать?', opts: [
      { t: 'Мутность будет неверной; кружок подвинуть на середину стакана, стакан не удалять', ok: true }, { t: 'Ничего: программа сама находит центр стакана' }, { t: 'Мутность станет точнее; ничего делать не нужно' }, { t: 'Удалить стакан и разметить все семь заново' }] },
    { key: 'c_gauge', title: 'Вопрос 6 из 6', text: 'Урок «Шибер»: в зону хода указателя попал красный бантик на трубе. Что будет?', opts: [
      { t: 'Программа может принять бантик за указатель; зону нужно обвести уже, без бантика', ok: true }, { t: 'Ничего: красную мелочь программа игнорирует всегда' }, { t: 'Значение всегда станет 100 %, зона от этого не зависит' }, { t: 'Программа остановится, пока бантик не уберут с трубы' }] },
  ];

  // ---------- экран итога ----------
  const L = {
    belt: { title: 'Лента', href: '/trainer/multi?lesson=belt' }, plc: { title: 'ПЛК и сценарии', href: '/trainer/multi?lesson=plc' },
    juice: { title: 'Стаканы сока', href: '/trainer/multi?lesson=juice' }, gauge: { title: 'Шибер: указатель', href: '/trainer/multi?lesson=gauge' },
  };
  // куда вернуться: урок и название шага (названия шагов взяты из lesson-*.js; тест проверяет их наличие)
  const BACK = {
    a_zone: ['belt', 'Отметьте углы ленты'], a_fill: ['belt', 'Порог «жом есть»'], a_stop: ['belt', 'Когда лента «стоит»'], a_scen: ['plc', 'Перетащите на ПЛК'], a_live: ['belt', 'Проверка: пусто'],
    b_corner: ['belt', 'Отметьте углы ленты'], b_fill: ['belt', 'Порог «жом есть»'], b_stop: ['belt', 'Когда лента «стоит»'], b_scale: ['belt', 'Проценты: шкала 100'], b_dup: ['belt', 'Добавьте ленту'],
    c_fill: ['belt', 'Порог «жом есть»'], c_stop: ['belt', 'Когда лента «стоит»'], c_scale: ['belt', 'Проценты: шкала 100'], c_chain: ['plc', 'Источник: секунды ленты'],
    c_juice: ['juice', 'Кружок съехал'], c_gauge: ['gauge', 'Шаг 2: обведите ход указателя'],
  };
  const WHAT = {
    a_zone: 'А. Разметка ленты', a_fill: 'А. Порог «жом есть»', a_stop: 'А. «Стоит через, с»', a_scen: 'А. Сценарий в тестовый ПЛК', a_live: 'А. Проверка на пустом ролике',
    b_corner: 'Б. Угол ленты на борту', b_fill: 'Б. Порог «жом есть» слишком низкий', b_stop: 'Б. «Стоит через» слишком мало', b_scale: 'Б. Шкала секунд в минуте', b_dup: 'Б. Лишняя вторая лента',
    c_fill: 'В1. Ложное «жом есть»', c_stop: 'В2. Ложная остановка', c_scale: 'В3. Секунды и проценты', c_chain: 'В4. Цепочка до регистра', c_juice: 'В5. Съехавший кружок стакана', c_gauge: 'В6. Бантик в зоне шибера',
  };
  const resultHtml = () => {
    const bad = Object.keys(WHAT).filter((k) => k in E.ans && !E.ans[k]);
    const rows = bad.map((k) => {
      const [id, step] = BACK[k];
      return '<div class="tr-miss"><b>' + esc(WHAT[k]) + '</b><br>Ваш ответ: ' + esc(E.log[k].given) + '<br>Ожидалось: ' + esc(E.log[k].want) +
        '<br>Вернитесь: <a href="' + L[id].href + '">урок «' + esc(L[id].title) + '», шаг «' + esc(step) + '»</a></div>';
    }).join('');
    return (rows || '<span class="tr-pick">Все ответы верны.</span>') + (passed() ? '' : '<button type="button" data-ex="retry">Пересдать экзамен</button>');
  };

  // ---------- шаги ----------
  const note = 'Ответ принимается один раз.';
  const steps = [
    {
      title: 'Экзамен', clip: 'move',
      text: 'Подсказок не будет, назад и выхода нет. Часть А: практика на учебной ленте. Часть Б: в готовой разметке пять ошибок, найдите и исправьте. Часть В: шесть вопросов. Всего 16 оценок, можно ошибиться два раза. Если не сдадите, в конце покажем ошибки и куда вернуться; пересдача целиком. Готовы? Нажмите «Далее».',
    },
    UI.openPanel(),
    { title: 'А1 из 5', clip: 'move', text: 'Разметьте ленту: зона по четырём углам по клеткам, только по ленте, без борта и стенки. Добавьте зону. Потом нажмите «Готово, проверить». ' + note, ...check('a_zone', gradeZone) },
    { title: 'А2 из 5', clip: 'move', text: 'Поставьте порог «жом есть от, %» так, чтобы пустая лента считалась пустой, а лента с жомом считалась с жомом. Значение сохраните и нажмите «Готово, проверить».', ...check('a_fill', gradeFill, () => saved()) },
    { title: 'А3 из 5', clip: 'move', text: 'Лента должна считаться стоящей, если жом не двигается около 5 секунд. Поставьте «стоит через, с», сохраните и нажмите «Готово, проверить».', ...check('a_stop', gradeStop, () => saved()) },
    {
      title: 'А4 из 5', clip: 'move', enter: () => { E.t.scen = Date.now(); },
      text: 'Запишите в регистр тестового ПЛК процент занятости ленты за минуту: сценарий из «секунд в минуте» этой ленты, регистр любой. Лента едет. Через ' + WAIT_SCEN + ' секунд после начала задания кнопка «Готово, проверить» включится.',
      ...check('a_scen', gradeScen, () => saved() && Date.now() - (E.t.scen || Date.now()) >= WAIT_SCEN * 1000),
    },
    {
      title: 'А5 из 5', clip: 'empty', text: 'Ролик переключился на пустую ленту. Подождите около 12 секунд: оценка поставится сама.',
      done: gradeLive, status: (ctx) => (state() == null ? 'жду кадры…' : 'ждём ' + Math.max(0, Math.ceil(12 - ctx.sinceClip)) + ' с'),
    },
    { title: 'Часть Б', clip: 'move', text: 'Загружена чужая разметка ленты. В ней пять ошибок: найдите и исправьте их, любым способом. Потом на следующем шаге нажмёте «Проверить». Нажмите «Далее».', enter: seedRun },
    { title: 'Б: исправьте и проверьте', clip: 'move', text: 'Исправьте пять ошибок в разметке. Исправления сохраните, потом нажмите «Проверить». ' + note, ...check('b_dup', gradeB, () => saved() && seedB.done) },
    ...QUIZ.map((q) => ({ title: q.title, text: q.text, ...ask(q) })),
    {
      finish: true, passed, title: () => (passed() ? 'Экзамен сдан' : 'Экзамен не сдан'),
      text: () => 'Ошибок: ' + errors() + ' из ' + LIMIT + ' оценок (допустимо ' + TOL + '). ' + (passed() ? 'Отметка «пройден» поставлена.' : 'Отметка не поставлена. Разберите ошибки ниже, повторите нужные уроки и пересдайте.'),
      extra: resultHtml,
      onExtra: (i) => { if (i === 'retry') location.reload(); },
    },
  ];

  return {
    title: 'Экзамен: КЗ и мультипросмотр', frame: [FW, FH], aspect: FW + ' / ' + FH, exam: true, steps,
    clips: { empty: 'на ролике: лента ПУСТАЯ', still: 'на ролике: жом ЛЕЖИТ (снимок)', move: 'на ролике: жом ИДЁТ' },
    start: () => { poll(); setInterval(poll, 1500); },
  };
})();
