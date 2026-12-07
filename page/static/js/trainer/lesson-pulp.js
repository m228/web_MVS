// Урок «Шахта жома: три состояния»: окно шахты (запись 15.08, кадр увеличен), в нём то тёмное зернистое пустое, то светлое волокнистое с жомом.
// Наличие по яркости и движение в одной зоне: жом есть и идёт, жома нет, жом есть и стоит. Пороги обучаются по записям.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  const FW = 960, FH = 480;
  // эталон: стекло окна шахты в пикселях учебного кадра (960×480); рамку вокруг стекла и красную лампу над ним захватывать не надо
  const REF = [[391, 234], [583, 221], [583, 266], [397, 282]];
  const inside = (p, x, y) => {
    let hit = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      if ((p[i][1] > y) !== (p[j][1] > y) && x < (p[j][0] - p[i][0]) * (y - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0]) hit = !hit;
    }
    return hit;
  };
  // cover — какая доля стекла внутри зоны, pure — какая доля зоны лежит на стекле
  function problem(pts) {
    if (!pts || pts.length < 3) return 'нужно хотя бы три точки';
    let ref = 0, own = 0, both = 0;
    for (let x = 2; x < FW; x += 3) {
      for (let y = 2; y < FH; y += 3) {
        const r = inside(REF, x, y), o = inside(pts, x, y);
        if (r) ref += 1;
        if (!o) continue;
        own += 1;
        if (r) both += 1;
      }
    }
    if (!own) return 'зона пустая';
    if (both / ref < 0.6) return 'в зону попала малая часть окна: обведите всё стекло';
    if (both / own < 0.55) return 'в зоне много лишнего вокруг стекла: рамку и лампу захватывать не надо';
    return '';
  }

  const zone = () => { const c = cam(); return c ? c.zones.find((z) => z.type === 'motion' || z.type === 'presence') || null : null; };
  const key = () => (zone() ? UI.CAM + '-' + zone().id : '');
  const toRef = (pts, fs) => pts.map((p) => [p[0] * FW / fs[0], p[1] * FH / fs[1]]);
  const zoneProblem = () => { const z = zone(), c = cam(); return z ? problem(toRef(z.points, c.frame_size || [FW, FH])) : 'зона ещё не добавлена'; };
  const mark = () => (MD.mark && MD.mark.kind === 'zone' ? MD.mark : null);
  const markProblem = () => { const m = mark(); return !m ? 'окно разметки закрыто' : !m.closed ? 'точек: ' + m.pts.length : problem(toRef(m.pts, [m.fw || FW, m.fh || FH])); };

  const row = () => document.querySelector('[data-zt="' + key() + '"]');
  const isOpen = () => !!(MD.openAll || MD.open[key()]);
  const measure = (k) => document.querySelector('#motionMarkModal [data-mm-m="' + k + '"]');
  const learn = () => (zone() ? mdBrGet(cam(), zone()) : null);
  const recorded = (ph) => { const L = learn(); return !!(L && mdBrDone(L, ph)); };
  const lbtn = (ph) => byId('md-bb-' + ph + '-' + key());
  const resultBox = () => byId('md-br-' + key());
  const result = () => { const L = learn(), z = zone(); return L && L.yes && L.no && !L.phase ? mdBrCalc(L.yes, L.no, z.fill_metric) : null; };
  const applied = () => { const r = result(), z = zone(); return !!(r && r.ok && r.grade !== 'bad' && z.fill_on === r.on && z.fill_off === r.off && saved()); };
  const live = () => {
    const st = MV.states[UI.CAM], r = st && st.result, z = zone();
    return r && r.alive && z ? (r.zones || []).find((q) => q.id === z.id) || null : null;
  };
  const there = () => { const z = live(); return z && z.fill != null ? !!z.fill : null; };
  // три состояния окна: 0 пусто, 1 жом стоит, 2 жом идёт
  const state3 = () => { const z = live(); return z && z.fill != null ? (!z.fill ? 0 : z.bit ? 2 : 1) : null; };
  const NAME3 = ['ПУСТО', 'ЖОМ СТОИТ', 'ЖОМ ИДЁТ'];
  // обучение движения: стоит / идёт
  const mlearn = () => (zone() ? MDL.z[key()] : null);
  const mrec = (ph) => { const L = mlearn(); return !!(L && mdLearnDone(L, ph)); };
  const mbtn = (ph) => byId('md-lb-' + ph + '-' + key());
  const mresult = () => { const L = mlearn(), z = zone(); return L && L.still && L.move && !L.phase ? mdLearnCalc(L.still[z.metric], L.move[z.metric]) : null; };
  const mbox = () => byId('md-lr-' + key());
  const minres = (f) => document.querySelector('[id="md-lr-' + key() + '"] [data-f="' + f + '"]');
  const mapplied = () => { const r = mresult(), z = zone(); return !!(r && r.ok && r.grade === 'good' && z.on === r.on && z.off === r.off && saved()); };

  // сплошной контур: бегущий пунктир значит «движется», а тут вопрос только «есть или нет»
  const mark2 = (yes, text) => { const z = zone(), pts = z && UI.onScreen(z.points, cam()); return pts ? [{ pts, kind: yes ? 'is-clear' : 'is-still', icon: '', text }] : []; };
  const watchClip = (ph) => () => mark2(ph === 'yes', ph === 'yes' ? 'ЖОМ ЕСТЬ' : 'ОКНО ПУСТОЕ');
  const watchBit = () => { const s = state3(), z = zone(), pts = z && s != null ? UI.onScreen(z.points, cam()) : null;
    return pts ? [{ pts, kind: s === 2 ? 'is-move' : s === 1 ? 'is-still' : 'is-clear', icon: s === 2 ? 'go' : s === 1 ? 'stop' : '', text: NAME3[s] }] : []; };
  const watchMove = (ph) => () => { const z = zone(), pts = z && UI.onScreen(z.points, cam()); return pts ? [{ pts, kind: ph === 'move' ? 'is-move' : 'is-still', icon: ph === 'move' ? 'go' : 'stop', text: ph === 'move' ? 'ЖОМ ИДЁТ' : 'ЖОМ СТОИТ' }] : []; };

  const recStep = (ph, title, text, why) => ({
    title, text, why, clip: ph,
    target: () => {
      const b = lbtn(ph);
      if (!b) return [[row(), 'раскройте зону']];
      const c = [tile(), ph === 'yes' ? 'смотрите: жом в окне' : 'смотрите: окно пустое'];
      const L = learn();
      return L && L.phase === ph ? [[b, 'идёт запись'], c, [resultBox(), '']] : [[b, recorded(ph) ? 'записано' : 'нажмите'], c];
    },
    watch: watchClip(ph),
    point: () => { const b = lbtn(ph), L = learn(); return !b ? row() : (L && L.phase === ph) || recorded(ph) ? null : b; },
    done: () => recorded(ph),
    status: () => { const L = learn(); return L && L.phase === ph ? 'идёт запись, значений: ' + L[ph].length : recorded(ph) ? 'записано' : 'запись ещё не начата'; },
  });

  const lightCheck = () => [[row(), 'и в строке зоны'], [tile(), 'смотрите на камеру']];
  const checkStep = (ph, want, title, text) => ({
    title, text, clip: ph, why: 'Пороги всегда проверяют на живой картинке: цифры могут быть хорошими, а решение нет.',
    target: lightCheck, watch: watchBit, done: (ctx) => ctx.sinceClip > 12 && state3() === want, pause: 3000,
    status: (ctx) => (state3() == null ? 'жду решение зоны…' : 'зона сейчас: ' + NAME3[state3()] + (ctx.sinceClip <= 12 ? ' · подождите ' + Math.ceil(12 - ctx.sinceClip) + ' с' : '')),
  });
  const moveStep = (ph, title, text, why) => ({
    title, text, why, clip: ph,
    target: () => {
      const b = mbtn(ph);
      if (!b) return [[row(), 'раскройте зону']];
      const L = mlearn(), c = [tile(), ph === 'still' ? 'смотрите: жом лежит' : 'смотрите: жом идёт'];
      return L && L.phase === ph ? [[b, 'идёт запись'], c, [mbox(), '']] : [[b, mrec(ph) ? 'записано' : 'нажмите'], c];
    },
    watch: watchMove(ph),
    point: () => { const b = mbtn(ph), L = mlearn(); return !b ? row() : (L && L.phase === ph) || mrec(ph) ? null : b; },
    done: () => mrec(ph),
    status: () => { const L = mlearn(); return L && L.phase === ph ? 'идёт запись, значений: ' + (L[ph].diff || []).length : mrec(ph) ? 'записано' : 'запись ещё не начата'; },
  });

  const steps = [
    UI.intro('Шахта жома: в окошко шахты видно, есть там жом, и идёт он или лежит. Это три состояния: жом есть и идёт, жома нет, жом есть и стоит. Одна зона научится различать все три. Кадр увеличен: это одно окно шахты.', 'учебная камера: окно шахты'),
    UI.openPanel(),
    UI.openMark('zone', 'Зона', 'Зона говорит программе, куда смотреть.', () => !!zone()),
    {
      title: 'Что считать: наличие и движение', text: '«Движение» уже включено. Включите ещё «Наличие»: нужны оба.',
      why: 'Наличие отвечает на вопрос «есть жом или пусто», движение на вопрос «идёт или лежит». Вместе они дают три состояния окна: пусто, жом стоит, жом идёт.',
      target: () => (zone() ? [[tile(), 'зона добавлена']] : !mark() ? [[byId('mdMark'), 'нажмите']] : [[measure('presence'), 'включите'], [measure('motion'), 'движение остаётся']]),
      point: () => { const m = mark(); return zone() ? null : !m ? byId('mdMark') : !m.mm.has('presence') ? measure('presence') : null; },
      done: () => !!zone() || !!(mark() && mark().mm.has('presence') && mark().mm.has('motion')),
    },
    {
      title: 'Признак — яркость', text: 'В блоке «Наличие» выберите признак «яркость».',
      why: 'Пустое окно тёмное и зернистое, жом светлый и волокнистый. «Сравнить с пустым» тоже годится, а здесь учимся обучать пороги по двум состояниям.',
      target: () => (zone() ? [[tile(), 'зона добавлена']] : mark() ? [[byId('mmSign'), 'выберите «яркость»']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => (zone() ? null : mark() ? (mark().sign === 'lum' ? null : byId('mmSign')) : byId('mdMark')),
      done: () => !!zone() || !!(mark() && mark().sign === 'lum'),
    },
    {
      title: 'Обведите окно шахты', text: 'Кликайте по четырём углам стекла окна (там, где видно зерно или жом), потом «Замкнуть». Рамку и красную лампу не захватывайте.',
      why: 'Яркость считается по всему, что внутри зоны. Светлая рамка и лампа смажут разницу между «есть» и «нет».',
      example: REF,
      target: () => {
        if (zone()) return [[tile(), 'зона добавлена']];
        const m = mark();
        if (!m) return [[byId('mdMark'), 'нажмите']];
        if (!m.closed) return m.pts.length >= 4 ? [[byId('mmStage'), 'ставьте точки'], [byId('mmClose'), 'когда обвели — сюда']] : [[byId('mmStage'), 'обведите стекло окна']];
        return markProblem() ? [[byId('mmCancel'), 'разметить заново']] : [[byId('mmStage'), 'зона годится']];
      },
      point: () => {
        if (zone()) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        if (!m.closed) return !m.pts.length ? { path: REF } : m.pts.length >= 4 ? byId('mmClose') : null;
        return markProblem() ? byId('mmCancel') : null;
      },
      done: () => (zone() ? !zoneProblem() : !!(mark() && mark().closed && !markProblem())),
      status: () => (zone() ? zoneProblem() || 'зона годится' : markProblem() || 'зона годится'),
    },
    {
      title: 'Добавьте зону', text: 'Нажмите «Добавить зону». Название можно не менять.', why: 'Пока не нажато, зона не сохранена.',
      target: () => (zone() ? [[tile(), 'зона на камере']] : [[byId('mmOk'), 'нажмите']]), point: () => (zone() ? null : byId('mmOk')),
      done: () => !!zone() && zone().motion !== false && zone().fill_metric === 'lum' && !zoneProblem() && saved(),
      status: () => { const z = zone(); return !z ? 'ещё не добавлена' : z.motion === false || z.fill_metric !== 'lum' ? 'нужны «Наличие» с признаком «яркость» и «Движение»: удалите зону и разметьте заново' : zoneProblem() || 'сохраняется…'; },
    },
    {
      title: 'Раскройте зону', text: 'Нажмите на строку зоны в панели.', why: 'Внутри два блока: «Наличие» (пороги яркости) и «Движение» (пороги движения), у каждого свои кнопки обучения.',
      target: () => [[row(), 'нажмите на строку зоны']], point: row, done: isOpen,
    },
    recStep('yes', 'Обучение: «есть»', 'В окне сейчас жом. Нажмите «есть ▶» и дождитесь конца записи (30 с).', 'Программа запоминает, насколько яркая зона с жомом.'),
    recStep('no', 'Обучение: «нет»', 'Теперь окно пустое. Нажмите «нет ▶» и дождитесь конца записи.', 'Второй уровень — тёмное пустое окно. Порог встанет между двумя уровнями.'),
    {
      title: 'Примените пороги', text: 'Посмотрите значения «есть» и «нет» и нажмите «Применить».',
      why: 'Если значения перекрываются, этим признаком состояния не различить: меняют зону, свет или признак. Камере шахты нужна ручная экспозиция, иначе яркость плавает.',
      target: () => {
        const r = result();
        if (!r) return [[row(), 'раскройте зону']];
        return applied() ? [[resultBox(), 'пороги стоят']] : [[resultBox(), r.ok ? 'проверьте и нажмите «Применить»' : 'значения перекрываются: сбросьте и запишите заново']];
      },
      point: () => { const r = result(), b = resultBox(); return !r || !b || applied() ? null : b.querySelector(r.ok ? '[data-f="bapply"]' : '[data-f="breset"]'); },
      done: applied, pause: 2500,
      status: () => (!result() ? 'нет двух записей — вернитесь на шаги назад' : applied() ? 'пороги стоят' : 'пороги ещё не применены'),
    },
    moveStep('still', 'Движение: «стоит»', 'Теперь движение. Жом в окне лежит неподвижно. В блоке «Движение» нажмите «стоит ▶» и дождитесь конца записи.', 'Даже у неподвижной картинки значение не ноль: шум камеры. Программа запоминает этот уровень покоя.'),
    moveStep('move', 'Движение: «идёт»', 'Жом пошёл. Нажмите «движется ▶» и дождитесь конца записи.', 'Второй уровень — сигнал движения. Порог встанет между покоем и движением.'),
    {
      title: 'Примените пороги движения', text: 'Посмотрите «запас» и нажмите «Применить» в блоке движения.',
      why: 'Запас — во сколько раз движение выше покоя. От 3 годится. Пока не нажато «Применить», пороги не действуют.',
      target: () => { const r = mresult(); if (!r) return [[row(), 'раскройте зону']]; return mapplied() ? [[mbox(), 'пороги стоят']] : [[mbox(), r.ok && r.grade === 'good' ? 'проверьте запас и нажмите «Применить»' : 'запас мал: сбросьте и запишите заново']]; },
      point: () => { const r = mresult(); if (!r || mapplied()) return null; return minres(r.ok && r.grade === 'good' ? 'lapply' : 'lreset'); },
      done: mapplied, pause: 2500,
      status: () => (!mresult() ? 'нет двух записей движения: вернитесь на шаги назад' : mapplied() ? 'пороги стоят' : 'пороги движения ещё не применены'),
    },
    checkStep('no', 0, 'Проверка: пусто', 'Окно пустое. Под зоной и в строке зоны должно быть «пусто». Ничего нажимать не надо.'),
    checkStep('still', 1, 'Проверка: жом стоит', 'В окне жом, но он лежит. Должно стать «жом стоит».'),
    checkStep('move', 2, 'Проверка: жом идёт', 'Жом пошёл. Должно стать «жом идёт».'),
    {
      title: 'Готово', finish: true, target: lightCheck, watch: watchBit,
      text: 'Одна зона различает три состояния окна: пусто, жом стоит, жом идёт. На настоящей камере шахты порядок тот же.',
      why: 'Запомните: наличие по яркости, движение по разности кадров, у каждого свои пороги; экспозиция камеры ручная; поменялся свет, переобучить.',
    },
  ];

  window.TRAINER_LESSONS.pulp = {
    title: 'Шахта жома: три состояния', frame: [FW, FH], steps,
    clips: { yes: 'на ролике: жом В ОКНЕ', no: 'на ролике: окно ПУСТОЕ', still: 'на ролике: жом ЛЕЖИТ', move: 'на ролике: жом ИДЁТ' },
    start: () => { MDB.dur = 30; },                    // в уроке запись по 30 с вместо минуты
  };
})();
