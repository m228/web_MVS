// Урок «Валы»: две оси, радиус поиска палки, проверка угла, скорости и разности двух валов.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  const AXES = [[413, 279], [907, 289]];         // оси левого и правого вала на кадре учебного ролика 1280×720
  const NEAR = 22;                               // на сколько пикселей можно промахнуться мимо оси
  const RADIUS = [190, 250];                     // круг должен доставать до концов палки и не уходить далеко за них
  const NAMES = ['левый', 'правый'];

  const rods = () => { const c = cam(); return c ? c.zones.filter((z) => z.type === 'cycle') : []; };
  const sync = () => { const c = cam(); return c ? (c.groups || []).find((g) => g.type === 'mirror') || null : null; };
  const scale = (p, fs) => [p[0] * 1280 / fs[0], p[1] * 720 / fs[1]];
  const near = (p, a) => Math.hypot(p[0] - a[0], p[1] - a[1]) <= NEAR;
  const mark = () => (MD.mark && MD.mark.rods ? MD.mark : null);
  const radiusOk = (px) => px >= RADIUS[0] && px <= RADIUS[1];
  const markProblem = () => {
    const m = mark();
    if (!m) return 'окно разметки закрыто';
    const pts = m.pts.map((p) => scale(p, [m.fw || 1280, m.fh || 720]));
    const bad = pts.findIndex((p, i) => !AXES[i] || !near(p, AXES[i]));
    if (bad >= 0) return 'точка ' + (bad + 1) + ' мимо оси (сначала левый вал, потом правый) — уберите правой кнопкой';
    if (pts.length < 2) return 'осей отмечено: ' + pts.length + ' из 2';
    return radiusOk((m.rodPct || 17) * 12.8) ? '' : 'радиус не тот: круг должен чуть выходить за концы палки (около 17 %)';
  };
  const zonesProblem = () => {
    const z = rods(), c = cam();
    if (z.length < 2) return 'валы ещё не добавлены';
    const fs = c.frame_size || [1280, 720];
    if (!AXES.every((a) => z.some((r) => near(scale(r.center, fs), a)))) return 'центры не на осях';
    return z.every((r) => radiusOk(r.radius * 1280 / fs[0])) ? '' : 'радиус круга не тот';
  };
  const added = () => !zonesProblem() && !!sync();

  // зона вала по месту на кадре: 0 — левый
  const rod = (i) => rods().slice().sort((a, b) => a.center[0] - b.center[0])[i] || null;
  const result = () => { const st = MV.states[UI.CAM], r = st && st.result; return r && r.alive ? r : null; };
  const live = (i) => { const r = result(), z = rod(i); return r && z ? (r.zones || []).find((q) => q.id === z.id) || null : null; };
  const turning = (i) => { const z = live(i); return !!(z && z.valid && Math.abs(Number(z.rpm) || 0) > 0.3); };
  const delta = () => { const r = result(), g = r && (r.groups || [])[0]; return g && g.valid ? Number(g.delta) : null; };
  const num = (v, d) => Number(v).toFixed(d).replace('.', ',');

  const marks = () => [0, 1].map((i) => {
    const z = rod(i), c = cam();
    if (!z) return null;
    const ring = [...Array(36)].map((_x, k) => [z.center[0] + z.radius * Math.cos(k * Math.PI / 18), z.center[1] + z.radius * Math.sin(k * Math.PI / 18)]);
    const pts = UI.onScreen(ring, c), v = live(i);
    if (!pts) return null;
    const ok = !!(v && v.valid), rpm = ok && v.rpm != null ? Number(v.rpm) : null;
    return { pts, kind: ok ? 'is-clear' : 'is-still', small: true,
      text: NAMES[i] + (ok ? (rpm == null || Math.abs(rpm) < 0.3 ? ': считаю скорость…' : ': ' + num(Math.abs(rpm), 1) + ' об/мин ' + (rpm > 0 ? '↻' : '↺')) : ': палка не видна') };
  }).filter(Boolean);

  const rodsTab = () => document.querySelector('[data-md-tab="shafts"]');

  const steps = [
    UI.intro('Два вала диффузии, на каждом палка с цветными концами. Научим программу мерить угол, скорость и расхождение валов.', 'учебная камера: валы'),
    UI.openPanel(),
    UI.openMark('rods', 'Валы', 'У валов своя разметка: ось и круг, внутри которого программа ищет палку.', () => rods().length > 0),
    {
      title: 'Отметьте две оси',
      text: 'Кликните по красной точке в середине палки на левом валу, потом на правом. Ошиблись — правой кнопкой уберите точку.',
      why: 'От оси программа считает угол палки. Если центр сбит, угол и разность валов будут врать.',
      example: { dots: AXES, r: 14 },
      target: () => (rods().length ? [[tile(), 'валы добавлены']] : mark() ? [[byId('mmStage'), 'сначала левая ось, потом правая']] : [[byId('mdMark'), 'снова откройте разметку']]),
      point: () => {
        if (rods().length) return null;
        const m = mark();
        if (!m) return byId('mdMark');
        const n = m.pts.length;
        if (n >= 2) return markProblem() ? byId('mmUndo') : null;
        return n && !near(scale(m.pts[0], [m.fw || 1280, m.fh || 720]), AXES[0]) ? byId('mmUndo') : UI.tap(AXES[n]);
      },
      done: () => rods().length > 0 || markProblem() === '',
      status: () => (rods().length ? 'валы добавлены' : markProblem()),
    },
    {
      title: 'Добавьте валы', text: 'Круги должны накрывать палки целиком. Нажмите «Добавить валы».',
      why: 'Программа сама заведёт две зоны и проверку «валы идут зеркально».',
      target: () => (rods().length ? [[tile(), 'круги на камере']] : [[byId('mmOk'), 'нажмите'], [byId('mmRodBox'), 'радиус круга']]),
      point: () => (rods().length ? null : byId('mmOk')), done: () => added() && saved(),
      status: () => (!rods().length ? 'ещё не добавлены' : zonesProblem() ? zonesProblem() + '. Удалите палки на вкладке «Зоны · тренды» и разметьте заново' : 'сохраняется…'),
    },
    {
      title: 'Проверка: палки и скорость',
      text: 'Под каждым валом написана скорость и направление. Подождите, пока скорость посчитается.',
      why: 'Зелёный круг — палка найдена. Если пишет «не видна», дело в свете, радиусе или цвете палки (цвета берут пипеткой на вкладке «Валы»).',
      target: () => [[tile(), 'смотрите на оба вала']], watch: marks,
      done: (ctx) => ctx.sinceClip > 20 && turning(0) && turning(1), pause: 6000,
      status: (ctx) => (turning(0) && turning(1) ? 'оба вала видны и крутятся' + (ctx.sinceClip <= 20 ? ' · посмотрите ещё ' + Math.ceil(20 - ctx.sinceClip) + ' с' : '') : 'жду оба вала…'),
    },
    {
      title: 'Разность валов',
      text: 'Откройте вкладку «Валы»: там разность скоростей и углов. Здесь валы идут зеркально, расхождение всего несколько градусов.',
      why: 'Расхождение валов — главный сигнал: если оно растёт, один вал отстаёт или встал.',
      target: () => (MD.tab !== 'shafts' ? [[rodsTab(), 'вкладка «Валы»']] : [[rodsTab(), 'разность и графики'], [tile(), '']]),
      point: () => (MD.tab !== 'shafts' ? rodsTab() : null), watch: marks,
      done: () => MD.tab === 'shafts', pause: 8000,
      status: () => (delta() == null ? 'откройте вкладку «Валы»' : 'расхождение углов: ' + num(delta(), 1) + '°'),
    },
    {
      title: 'Готово', finish: true,
      text: 'Вы отметили оси, добавили валы и проверили скорость и расхождение. На настоящей камере порядок тот же.',
      why: 'Запомните: центр точно на оси; круг чуть дальше концов палки; сначала левый вал; смотрите, чтобы палка находилась и днём, и ночью.',
      target: () => [[tile(), 'итог']], watch: marks,
    },
  ];

  window.TRAINER_LESSONS.shafts = { title: 'Валы', frame: [1280, 720], aspect: '1280 / 720', clips: { main: 'на ролике: два вала с палками' }, steps };
})();
