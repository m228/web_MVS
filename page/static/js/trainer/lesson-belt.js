// Урок «Лента»: лента с жомом по клеткам (зона type=belt, motion_service/motion_belt.py). Три ролика: пусто, жом стоит, жом идёт.
// «Жом стоит» собран из настоящего снимка ленты (на ролике кадр не меняется), «идёт» и «пусто» — записи с камеры ленты.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  const FW = 960, FH = 640;

  // эталон: четыре угла ленты в пикселях учебного кадра (борт слева и стенку справа захватывать не надо)
  const REF = [[390, 16], [784, 22], [885, 626], [237, 620]];
  const inside = (p, x, y) => {
    let hit = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      if ((p[i][1] > y) !== (p[j][1] > y) && x < (p[j][0] - p[i][0]) * (y - p[i][1]) / (p[j][1] - p[i][1]) + p[i][0]) hit = !hit;
    }
    return hit;
  };
  // cover — какая доля ленты внутри углов, pure — какая доля внутри углов лежит на ленте
  function quadProblem(pts) {
    if (!pts || pts.length !== 4) return 'нужны ровно четыре угла';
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
    if (!own) return 'углы стоят не по порядку: линии пересекаются';
    if (both / ref < 0.55) return 'в углах малая часть ленты: растяните их шире';
    if (both / own < 0.7) return 'в углах много лишнего: борт и стенку захватывать не надо';
    return '';
  }
  const toRef = (pts, fs) => pts.map((p) => [p[0] * FW / fs[0], p[1] * FH / fs[1]]);
  UI.belt = { REF, problem: quadProblem, toRef };       // тот же эталон ленты нужен экзамену по КЗ

  const zone = () => { const c = cam(); return c ? c.zones.find((z) => z.type === 'belt') || null : null; };
  const key = () => (zone() ? UI.CAM + '-' + zone().id : '');
  const mark = () => (MD.mark && MD.mark.kind === 'zone' ? MD.mark : null);
  const q = (sel) => document.querySelector('#motionMarkModal ' + sel);
  const zoneProblem = () => { const z = zone(), c = cam(); return z ? quadProblem(toRef(z.points, c.frame_size || [FW, FH])) : 'лента ещё не добавлена'; };
  const markProblem = () => { const m = mark(); return !m ? 'окно разметки закрыто' : m.pts.length < 4 ? 'углов: ' + m.pts.length + ' из 4' : quadProblem(toRef(m.pts, [m.fw || FW, m.fh || FH])); };

  const row = () => document.querySelector('[data-zt="' + key() + '"]');
  const isOpen = () => !!(MD.openAll || MD.open[key()]);
  const field = (f) => { const r = byId('md-zr-' + key()); return r ? r.querySelector('input[data-f="bl:' + f + '"]') : null; };
  const lbl = (f) => { const b = field(f); return b ? b.closest('.md-zone__row') || b : null; };
  const num = (f) => { const z = zone(); return z && z[f] != null ? Number(z[f]) : (typeof BL_DEF !== 'undefined' ? BL_DEF[f] : NaN); };
  const live = () => {
    const st = MV.states[UI.CAM], r = st && st.result, z = zone();
    return r && r.alive && z ? (r.zones || []).find((q) => q.id === z.id) || null : null;
  };
  const state = () => { const l = live(); return l && l.cells ? l.state || 0 : null; };       // пока клетки не пришли, состояния нет
  const secs = () => {
    const c = cam(), z = zone(), g = c && z ? blSecGroup(c, z) : null, st = MV.states[UI.CAM], res = st && st.result;
    const lg = g && res && res.alive ? (res.groups || []).find((q) => q.id === g.id) : null;
    return lg ? Math.round(lg.value * g.window_s / (g.scale || 60)) : null;
  };

  const group = () => { const c = cam(), z = zone(); return c && z ? blSecGroup(c, z) : null; };
  const scale = () => { const g = group(); return g ? Number(g.scale) : null; };
  const liveGroup = () => {
    const g = group(), st = MV.states[UI.CAM], res = st && st.result;
    return g && res && res.alive ? (res.groups || []).find((q) => q.id === g.id) || null : null;
  };
  // процент занятости за минуту: значение вычисления при шкале 100
  const pct = () => { const l = liveGroup(); return l && scale() === 100 ? Math.round(l.value) : null; };
  const gkey = () => { const g = group(); return g ? UI.CAM + '-' + g.id : ''; };
  const groupHead = () => document.querySelector('[data-zt="gr-' + gkey() + '"]');
  const groupOpen = () => !!MD.open['gr-' + gkey()];
  const groupEdit = () => document.querySelector('#md-gr-' + gkey() + ' [data-f="edit"]');
  const geScale = () => document.getElementById('geScale');       // поле возникает вместе с редактором вычисления
  const tabBtn = (t) => document.querySelector('[data-md-tab="' + t + '"]');
  const onTab = (t) => MD.tab === t;
  const editing = () => !!(MD.editGrp && geScale());
  const gOk = () => document.querySelector('#mdGe [data-f="ok"]');
  // шаг «поставьте шкалу want»: раскрыть вычисление, «Изменить», число, «Готово»
  const scaleStep = (want, title, text, why) => ({
    title, text, why, clip: 'move',
    target: () => {
      if (!group()) return [[row(), 'у ленты нет «секунд в минуте»']];
      if (!onTab('plc')) return [[tabBtn('plc'), 'вкладка «ПЛК · сценарии · группы»']];
      if (editing()) return [[geScale(), 'поставьте ' + want], [gOk(), 'потом «Готово»']];
      if (scale() === want) return [[groupHead(), 'шкала ' + want]];
      return groupOpen() ? [[groupEdit(), 'нажмите «Изменить»']] : [[groupHead(), 'раскройте вычисление']];
    },
    point: () => {
      if (!group()) return null;
      if (!onTab('plc')) return tabBtn('plc');
      if (editing()) return Number(geScale().value) === want ? gOk() : geScale();
      return scale() === want ? null : groupOpen() ? groupEdit() : groupHead();
    },
    done: () => scale() === want && saved() && !editing(),
    status: () => (!group() ? 'вычисления нет' : scale() === want ? (saved() && !editing() ? 'шкала ' + want : 'сохраняется…') : 'шкала сейчас ' + scale() + ', нужна ' + want),
  });

  // надпись у ленты: что программа решила сейчас
  const NAME = ['ПУСТО', 'ЖОМ СТОИТ', 'ЖОМ ИДЁТ'];
  const watchState = () => {
    const z = zone(), s = state(), pts = z && s != null ? UI.onScreen(z.points, cam()) : null;
    return pts ? [{ pts, kind: s === 2 ? 'is-move' : s === 1 ? 'is-still' : 'is-clear', icon: s === 2 ? 'go' : s === 1 ? 'stop' : '', text: NAME[s] }] : [];
  };
  const lightCheck = () => [[row(), 'и в строке ленты'], [tile(), 'смотрите на камеру']];
  const sinceMsg = (ctx, n) => (ctx.sinceClip <= n ? ' · подождите ' + Math.ceil(n - ctx.sinceClip) + ' с' : '');
  const stateStep = (clip, want, title, text, why) => ({
    title, text, why, clip, target: lightCheck, watch: watchState, pause: 2500,
    done: (ctx) => ctx.sinceClip > 12 && state() === want,
    status: (ctx) => (state() == null ? 'жду кадры учебной камеры…' : 'сейчас: ' + NAME[state()] + ' · занято ' + Math.round(live().fill_pct || 0) + ' %' + sinceMsg(ctx, 12)),
  });
  const fieldStep = (f, title, text, why, ok, hint) => ({
    title, text, why, clip: 'move',
    target: () => (isOpen() ? [[lbl(f), hint], [tile(), '']] : [[row(), 'раскройте ленту']]),
    point: () => (isOpen() ? lbl(f) : row()),
    done: () => !!zone() && ok(num(f)) && saved(),
    status: () => (!zone() ? 'лента ещё не добавлена' : ok(num(f)) ? (saved() ? 'значение подходит' : 'сохраняется…') : 'сейчас: ' + num(f)),
  });

  const steps = [
    UI.intro('Лента с жомом. Программа должна знать, есть ли на ленте жом и идёт ли он. Научим её это решать.', 'учебная камера: лента'),
    UI.openPanel(),
    UI.openMark('zone', 'Зона', 'Лента размечается во вкладке «Зона»: это самый общий вид разметки.', () => !!zone()),
    {
      title: 'Что считать', text: '«Движение» уже включено. Включите ещё «Наличие».',
      why: 'Нужно два ответа: есть ли на ленте жом и идёт ли он. Это наличие и движение вместе.',
      target: () => (zone() ? [[tile(), 'лента добавлена']] : mark() ? [[q('[data-mm-m="presence"]'), 'включите']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => (zone() ? null : mark() ? (mark().mm.has('presence') ? null : q('[data-mm-m="presence"]')) : byId('mdMark')),
      done: () => !!zone() || !!(mark() && mark().mm.has('presence') && mark().mm.has('motion')),
    },
    {
      title: 'Как считать: по клеткам', text: 'В блоке «Как считать» выберите «По клеткам», не «Окно целиком».',
      why: 'Окно целиком даёт один ответ на всё окно. Лента неровная: жом лежит кусками, блики и борт мешают. Если окно режется на клетки, каждая решает за себя, а общий ответ складывается из них.',
      target: () => (zone() ? [[tile(), 'лента добавлена']] : mark() ? [[q('[data-mm-area="cells"]'), 'нажмите «По клеткам»']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => (zone() ? null : mark() ? (mark().area === 'cells' ? null : q('[data-mm-area="cells"]')) : byId('mdMark')),
      done: () => !!zone() || !!(mark() && mark().area === 'cells'),
    },
    {
      title: 'Форма: 4 угла', text: 'Выберите форму «4 угла».',
      why: 'Лента на кадре идёт под углом, прямоугольник её не обведёт. Четыре угла ложатся по краям ленты, и клетки лягут по ней.',
      target: () => (zone() ? [[tile(), 'лента добавлена']] : mark() ? [[q('[data-mm-shape="quad"]'), 'нажмите «4 угла»']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => (zone() ? null : mark() ? (mark().shape === 'quad' ? null : q('[data-mm-shape="quad"]')) : byId('mdMark')),
      done: () => !!zone() || !!(mark() && mark().shape === 'quad'),
    },
    {
      title: 'Сколько клеток', text: 'Под «По клеткам» появились два числа: клеток поперёк и вдоль ленты. Их можно менять, сейчас оставьте 12 × 16 и нажмите «Далее».',
      why: 'Больше клеток точнее, но каждая мельче и шумнее. Меньше клеток грубее, зато спокойнее. Для широкой ленты с крупным жомом хватает 12 × 16.',
      target: () => (zone() ? [[tile(), 'лента добавлена']] : mark() ? [[byId('mmBelt'), 'клеток поперёк × вдоль']] : [[byId('mdMark'), 'снова откройте разметку']]),
    },
    {
      title: 'Отметьте углы ленты', clip: 'move',
      text: 'Кликните четыре угла ленты, в любом порядке. Борт слева и стенку не захватывайте. Мышка показывает углы.',
      why: 'Внутри углов лента делится на клетки (12 × 16). Всё снаружи на решение не влияет. Блик или борт внутри дают ложные «жом есть». Ошиблись: правый клик убирает точку.',
      example: REF,
      target: () => {
        if (zone()) return [[tile(), 'лента добавлена']];
        const m = mark();
        if (!m) return [[byId('mdMark'), 'снова откройте разметку и выберите «Ленту»']];
        if (m.pts.length < 4) return [[byId('mmStage'), m.pts.length ? 'ещё ' + (4 - m.pts.length) + ' угла' : 'кликните угол ленты']];
        return markProblem() ? [[byId('mmUndo'), 'уберите точку и поставьте заново']] : [[byId('mmStage'), 'углы годятся']];
      },
      point: () => {
        if (zone()) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        if (m.pts.length < 4) return { path: REF };       // четвёртый клик замыкает ленту сам
        return markProblem() ? byId('mmUndo') : null;
      },
      done: () => (zone() ? !zoneProblem() : !!(mark() && mark().pts.length === 4 && !markProblem())),
      status: () => (zone() ? zoneProblem() || 'лента годится' : markProblem() || 'углы годятся'),
    },
    {
      title: 'Добавьте ленту', text: 'Нажмите «Добавить зону». Название «Лента» менять не надо.',
      why: 'Пока не нажато, лента не сохранена. Вместе с лентой программа заводит «секунды в минуте».',
      target: () => (zone() ? [[tile(), 'лента на камере']] : [[byId('mmOk'), 'нажмите']]), point: () => (zone() ? null : byId('mmOk')),
      done: () => !!zone() && !zoneProblem() && saved(), status: () => (zone() ? zoneProblem() || 'сохраняется…' : 'ещё не добавлена'),
    },
    {
      title: 'Раскройте ленту', text: 'Нажмите на строку ленты в панели.', why: 'Внутри пороги и клетки ленты.',
      target: () => [[row(), 'нажмите на строку ленты']], point: row, done: isOpen,
    },
    fieldStep('fill_on_pct', 'Порог «жом есть»', 'В строке ленты найдите «жом есть от, %» и поставьте 20. Это доля занятых клеток, с которой лента считается «с жомом»: пустая лента на ролике даёт около 12 % (блики и пар), лента с жомом от 30 %, а 20 стоит между ними. Со стандартным порогом 10 % пустая лента ошибочно считалась бы «с жомом».',
      'Занято на пустой ленте около 12 %, на ленте с жомом от 30 %. Порог должен быть между: выше первого и ниже второго. Слишком низкий даст ложный «жом есть», слишком высокий пропустит редкий жом.',
      (v) => v >= 15 && v <= 25, 'поставьте 20'),
    stateStep('empty', 0, 'Лента пустая', 'Сейчас лента идёт пустая. Смотрите на клетки и строку ленты: «пусто», занято около 12 %: это блики и пар, порог 20 их отсекает. Ничего нажимать не надо.',
      'Пустая лента не должна давать «жом есть». Пар и блики дают небольшое число занятых клеток, поэтому у «занято» есть порог.'),
    stateStep('still', 1, 'Жом лежит', 'Теперь на ленте жом, но он не движется. Клетки станут жёлтыми, а состояние «жом стоит».',
      'Жом программа узнаёт по зерну: перепады яркости вдоль хода ленты. Движение определяется отдельно, по оптическому потоку.'),
    stateStep('move', 2, 'Жом идёт', 'Жом поехал. Клетки с идущим жомом зелёные.',
      'Клетка считается идущей, если в ней есть жом и поток. Занято может быть и 90 %, и 30 %: жом идёт кусками.'),
    fieldStep('stop_s', 'Когда лента «стоит»', 'Поставьте «стоит через, с» 5. Столько секунд жом должен не двигаться, чтобы программа сказала «лента стоит». Меньше: сигнал быстрее, но пауза между кусками жома даст ложную остановку. Больше: ложных остановок нет, но о настоящей узнаете позже. 5 секунд здесь для учебной ленты; на своей подбирают по паузам между кусками.',
      'Если жом дольше этого времени не движется, в ПЛК уйдёт «лента не движется». Пустая лента тоже считается: по картинке пустую идущую и пустую стоящую не различить.',
      (v) => v >= 3 && v <= 6, 'поставьте 5'),
    {
      title: 'Секунды в минуте', clip: 'move', text: 'Лента едет. Рядом с «занято» в строке ленты есть «с/мин». Подождите около 20 секунд: число вырастет.',
      why: 'Это сколько секунд за последнюю минуту жом был на ленте. Секунда весит долю занятых клеток. Пример: лента занята на 40 % всю минуту. Это 24 секунды из 60. Те же 40 % можно записать и процентами: 40. Дальше покажем оба способа.',
      target: () => (live() ? [[row(), 'смотрите «с/мин»'], [tile(), '']] : [[row(), 'раскройте ленту']]), watch: watchState, pause: 2500,
      done: (ctx) => ctx.sinceClip > 20 && (secs() || 0) >= 8,
      status: (ctx) => (secs() == null ? 'жду данные…' : 'сейчас: ' + secs() + ' с в минуте' + sinceMsg(ctx, 20)),
    },
    scaleStep(100, 'Проценты: шкала 100', 'Откройте вкладку «ПЛК · сценарии · группы»: внизу блок «Вычисления», в нём строка этой ленты «секунд в минуте». Раскройте её, нажмите «Изменить», поставьте «Шкала» 100 и «Готово».',
      'Шкала — на сколько делится окно в минуту. Шкала 60: ответ в секундах, 24 из 60. Шкала 100: ответ в процентах, те же 40 из 100. Считает программа одинаково, меняются только единицы, в которых число уйдёт в ПЛК.'),
    {
      title: 'Секунды и проценты рядом', clip: 'move',
      text: 'Подождите около 10 секунд. В строке вычисления теперь процент занятости за минуту; в статусе урока рядом то же число в секундах. Это одно и то же в двух единицах.',
      why: 'Проверьте на глаз: процент × 60 ÷ 100 даёт секунды. 40 % — это 24 с, 50 % — 30 с, 100 % — все 60 с. Процент удобен для графика, секунды — для «сколько проработала лента».',
      target: () => [[groupHead(), 'процент за минуту'], [tile(), '']], watch: watchState, pause: 2500,
      done: (ctx) => scale() === 100 && ctx.sinceClip > 10 && (pct() || 0) >= 15,
      status: (ctx) => (scale() !== 100 ? 'шкала не 100: вернитесь на шаг назад' : pct() == null ? 'жду данные…' : 'сейчас: ' + pct() + ' % за минуту = ' + secs() + ' с из 60' + sinceMsg(ctx, 10)),
    },
    scaleStep(60, 'Верните секунды: шкала 60', 'В блоке «Вычисления» снова «Изменить» у «секунд в минуте»: поставьте «Шкала» 60 и «Готово».',
      'В одном вычислении одна шкала. ПЛК получит либо секунды (60), либо проценты (100): выбирайте то, что ждёт его программа. Нужны оба числа: заведите два вычисления.'),
    {
      title: 'Вернитесь к зонам', text: 'Нажмите вкладку «Зоны · тренды»: дальше проверяем ленту на камере.',
      why: 'Секунды и проценты настроены. Пороги проверим на живой картинке.',
      target: () => [[tabBtn('zones'), 'вкладка «Зоны · тренды»']], point: () => tabBtn('zones'), done: () => onTab('zones'),
    },
    stateStep('empty', 0, 'Проверка: пусто', 'Лента опять пустая. С новыми порогами должно быть «пусто». Ничего нажимать не надо.', 'Пороги всегда проверяют на живой картинке, а не только по цифрам.'),
    stateStep('move', 2, 'Проверка: жом идёт', 'Лента поехала. Должно стать так же, как в начале урока.', 'Проверяют оба состояния: и «пусто», и «идёт».'),
    {
      title: 'Готово', finish: true, target: lightCheck, watch: watchState, clip: 'move',
      text: 'Вы отметили ленту, увидели три состояния, настроили пороги и сравнили секунды с процентами. На настоящей камере порядок тот же.',
      why: 'Запомните: в углах только лента; порог «жом есть» между пустой лентой и жомом; секунды в минуте — шкала 60, проценты за минуту — шкала 100; программа считает одно и то же, меняются только единицы для ПЛК.',
    },
  ];

  window.TRAINER_LESSONS.belt = {
    title: 'Лента', frame: [FW, FH], aspect: FW + ' / ' + FH, steps,
    clips: { empty: 'на ролике: лента ПУСТАЯ', still: 'на ролике: жом ЛЕЖИТ (снимок)', move: 'на ролике: жом ИДЁТ' },
  };
})();
