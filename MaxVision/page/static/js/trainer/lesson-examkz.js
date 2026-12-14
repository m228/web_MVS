// Практика КЗ: готовая зона шахты, учебный ПЛК и допуск пары валов.
(() => {
  const { cam, saved, CAM } = window.TRAINER_UI;
  const H = window.TRAINER_SHAFTS;
  const POINTS = [[391, 234], [583, 221], [583, 266], [397, 282]];
  const REGISTER = 100;
  const zone = (id) => cam()?.zones.find((z) => z.id === id);
  const pulp = (id, name, motion) => ({
    id, name, type: 'motion', enabled: true, points: POINTS.map((p) => p.slice()),
    motion, metric: 'flow', on: 2, off: 1, fill_metric: 'lum',
    fill_on: motion ? 200 : 145, fill_off: 130, out: null,
  });
  const live = () => {
    const result = MV.states[CAM]?.result;
    return result?.alive && result.zones.find((z) => z.id === 'pulp');
  };
  const stateDone = (ctx, full) => {
    const z = zone('pulp'), measured = live();
    return ctx.sinceClip >= 4 && saved() && z?.fill_metric === 'lum' &&
      z.fill_on > z.fill_off && measured?.fill != null &&
      Boolean(measured.fill) === full && (!full || !measured.bit);
  };

  function preparePulp() {
    if (!cam() || typeof mdEdit !== 'function') return false;
    if (!zone('pulp')) {
      mdEdit(() => {
        cam().frame_size = [960, 480];
        cam().zones.push(pulp('pulp', 'Окно шахты', true));
      }, true);
    }
    return saved() && !!zone('pulp');
  }

  let pending = false, written = false, plcAttempt = 0;
  function resetPlcCheck() {
    ++plcAttempt;
    pending = written = false;
  }
  function preparePlc() {
    resetPlcCheck();
    if (!zone('signal')) mdEdit(() => cam().zones.push(pulp('signal', 'Наличие жома', false)), true);
  }
  function plcDone(expected) {
    const out = zone('signal')?.out;
    if (!saved() || out?.kind !== 'holding' || out.address !== REGISTER) return false;
    if (written) return true;
    if (!pending) {
      pending = true;
      const attempt = plcAttempt;
      fetch('/api/trainer/motion/plc').then((r) => r.ok ? r.json() : null).then((data) => {
        if (attempt === plcAttempt) written = !!data?.registers?.some((r) =>
          r.kind === 'holding' && r.address === REGISTER && r.value === expected);
      }).catch(() => {}).finally(() => { if (attempt === plcAttempt) pending = false; });
    }
    return false;
  }

  function prepareShafts() {
    if (H.rods(H.DOWN).length) return;
    mdEdit(() => {
      for (const id of H.CAMS) {
        const c = H.cam(id);
        c.frame_size = [1280, 720];
        if (id === H.DOWN) c.zones = [];
        const [min, max] = H.RADIUS[id];
        H.AXES[id].forEach((center, i) => c.zones.push({
          id: 'rod' + (i + 1), name: 'Вал ' + (i + 1), type: 'cycle', enabled: true,
          points: [], center, radius: (min + max) / 2,
          tip_hsv: [[19, 39, 130, 255, 215, 255]], tip_lead: true,
        }));
      }
      MV.cfg.shafts.pairs.lnv.tol_angle = 0;
    }, true);
  }

  window.TRAINER_LESSONS.examkz = {
    title: 'Экзамен: КЗ и мультипросмотр', exam: true, linear: true, practiceVersion: '_v2', hold: 1,
    clips: { empty: 'Шахта пуста', still: 'Жом стоит', shafts: 'Учебные валы' },
    steps: [
      { title: 'Практическая часть', text: 'Три задания: шахта жома, запись в учебный ПЛК и допуск пары валов.', done: preparePulp },
      { title: '1 из 3. Наличие жома', clip: 'still',
        text: 'Жом стоит в окне, но зона считает шахту пустой. В зоне «Окно шахты» исправьте порог «есть» по яркости. Порог «нет» уже настроен.',
        done: (ctx) => stateDone(ctx, true) },
      { title: '1 из 3. Проверка на пустой шахте', clip: 'empty',
        text: 'Проверяем, что пустая шахта распознаётся как пустая.',
        done: (ctx) => stateDone(ctx, false) },
      { title: '2 из 3. Запись в ПЛК', clip: 'still', enter: preparePlc,
        text: 'На вкладке «ПЛК · сценарии · группы» назначьте значение «Наличие жома» на регистр Holding 100 учебного ПЛК.',
        done: () => plcDone(1) },
      { title: '2 из 3. Проверка записи', clip: 'empty', enter: resetPlcCheck,
        text: 'Проверяем, что при опустошении шахты в тот же регистр приходит 0.',
        done: () => plcDone(0) },
      { title: '3 из 3. Допуск пары валов', clip: 'shafts', enter: prepareShafts,
        text: 'У пары «НЛВ–ВЛВ» на вкладке «Валы» выключена тревога по углу. Установите допуск 12°.',
        done: () => saved() && H.pairCfg('lnv')?.tol_angle === 12 },
      { title: 'Практика сдана', text: 'Шахта различает пустое окно и неподвижный жом, учебный ПЛК получил сигнал, допуск пары валов сохранён.', finish: true },
    ],
  };
})();
