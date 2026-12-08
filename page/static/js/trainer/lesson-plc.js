// Урок «ПЛК и сценарии»: куда и как программа пишет результат. Лента уже размечена заранее (это урок про вкладку «ПЛК · сценарии · группы»),
// ученик читает про три блока (подключения, сценарии, вычисления), собирает сценарий из «секунд в минуте» и пишет его в тестовый контроллер.
// Тестовый контроллер живёт на учебном движке (motion_trainer.TestPlc): ни в какой настоящий ПЛК запись не уходит.
(() => {
  const UI = window.TRAINER_UI, { byId, cam, tile, saved } = UI;
  const FW = 960, FH = 640;
  const REF = [[390, 16], [784, 22], [885, 626], [237, 620]];       // четыре угла ленты на учебном кадре (как в уроке «Лента»)
  const read = 15;                                                  // секунд на чтение каждого блока

  const tabBtn = (t) => document.querySelector('[data-md-tab="' + t + '"]');
  const onTab = (t) => MD.tab === t;
  const heading = (text) => [...document.querySelectorAll('#mdBody .md-h')].find((h) => h.textContent.includes(text)) || null;
  const scens = () => (MV.cfg && MV.cfg.scenarios) || [];
  const scen = () => scens()[0] || null;
  const group = () => { const c = cam(); return c ? (c.groups || []).find((g) => g.type === 'worktimer') || null : null; };
  const wait = (ctx, n) => 'читайте, ещё ' + Math.max(0, Math.ceil(n - ctx.sinceStep)) + ' с';
  const plcTab = () => (!onTab('plc') ? [[tabBtn('plc'), 'вкладка «ПЛК · сценарии · группы»']] : null);

  // что лежит в тестовом контроллере: опрашиваем учебный движок, пока открыта страница урока
  let plc = { registers: [], writes: 0 };
  function poll() {
    fetch('/api/trainer/motion/plc').then((r) => (r.ok ? r.json() : null)).then((j) => { if (j && Array.isArray(j.registers)) plc = j; }).catch(() => {});
  }
  const written = () => {
    const s = scen();
    if (!s || !s.out) return null;
    const r = plc.registers.find((q) => q.kind === s.out.kind && q.address === s.out.address);
    return r ? r.value : null;
  };

  // лента и «секунды в минуте» ставятся заранее: разметку ленты этот урок не учит
  function seed() {
    const t = setInterval(() => {
      const c = cam();
      if (!c || typeof mdEdit !== 'function' || typeof blOrder !== 'function' || typeof blAddSeconds !== 'function') return;
      clearInterval(t);
      if (c.zones.some((z) => z.type === 'belt')) return;
      mdEdit(() => {
        c.frame_size = [FW, FH];
        const z = { id: 'belt1', name: 'Лента 1', type: 'belt', enabled: true, metric: 'flow', shape: 'quad', cols: 12, rows: 16, off_cells: [], base: {}, points: blOrder(REF), out: null };
        c.zones.push(z);
        blAddSeconds(c, z);
      }, true);
      setInterval(poll, 1500);
    }, 300);
  }

  const reading = (title, text, why, el, label) => ({
    title, text, why,
    target: () => plcTab() || [[el(), label]],
    done: (ctx) => onTab('plc') && ctx.sinceStep >= read, status: (ctx) => (onTab('plc') ? wait(ctx, read) : 'откройте вкладку «ПЛК · сценарии · группы»'), pause: 500,
  });

  const steps = [
    {
      title: 'Что будем делать',
      text: 'Лента уже размечена, и программа считает по ней «секунды в минуте». Теперь отправим это число в контроллер: сначала разберёмся, из каких блоков состоит вкладка с ПЛК.',
      why: 'Это запись с завода вместо камеры, а контроллер тестовый: он только принимает числа и показывает, что записано. В настоящий ПЛК тренажёр ничего не пишет.',
      target: () => [[tile(), 'учебная камера: лента']],
    },
    UI.openPanel(),
    {
      title: 'Вкладка «ПЛК · сценарии · группы»', text: 'Откройте вкладку «ПЛК · сценарии · группы».',
      why: 'Всё, что программа отдаёт наружу, настраивается здесь: подключения к контроллерам, сценарии записи и вычисления.',
      target: () => [[tabBtn('plc'), 'вкладка']], point: () => tabBtn('plc'), done: () => onTab('plc'),
    },
    reading('Блок 1: подключения (ПЛК)', 'Вверху «Подключения»: контроллеры, в которые программа пишет. Здесь тестовый ПЛК. Ниже «Значения»: числа, которые можно отправить; их перетаскивают на контроллер.',
      'Контроллер, это адрес в сети и номера регистров. Программа сама ходит по Modbus и кладёт числа в нужные регистры раз в секунду.', () => heading('Подключения'), 'ПЛК и значения'),
    reading('Блок 2: сценарии записи', 'Ниже «Сценарии записи». Сценарий берёт окна, зоны или вычисления, считает по правилу («хоть одно», «все», «сколько») и отдаёт одно значение для ПЛК.',
      'Сценарий отвечает на вопрос «что именно пишем»: например, «есть ли жом хоть в одном окне» или «сколько секунд лента была занята».', () => heading('Сценарии записи'), 'сценарии'),
    reading('Блок 3: вычисления', 'Внизу «Вычисления». Вычисление складывает окна одной камеры: сколько активно, уровень, «секунды в минуте» для ленты. Его результат потом берёт сценарий.',
      'Вычисление, это промежуточное число. У ленты оно уже есть: «секунд в минуте». Сценарий возьмёт его как источник.', () => heading('Вычисления'), 'вычисления'),
    {
      title: 'Создайте сценарий', text: 'Нажмите плюс рядом с «Сценарии записи».',
      why: 'Новый сценарий появится в списке, откроем его и выберем источник.',
      target: () => plcTab() || (scen() ? [[tile(), 'сценарий создан']] : [[document.querySelector('[data-md="s"][data-f="add"]'), 'нажмите «+»']]),
      point: () => (!onTab('plc') ? tabBtn('plc') : scen() ? null : document.querySelector('[data-md="s"][data-f="add"]')), done: () => !!scen() && saved(),
    },
    {
      title: 'Источник: секунды ленты', text: 'Раскройте сценарий и в «Источники» отметьте «секунд в минуте» ленты.',
      why: 'Источник, это то, что считает сценарий. Здесь мы берём вычисление ленты, а не отдельное окно: оно уже складывает клетки в число.',
      target: () => {
        const g = group(), box = g ? document.querySelector('#mdBody .md-sr input[data-f="src"][value="g:rtsp_train/' + g.id + '"]') : null;
        return box ? [[box.closest('label') || box, 'отметьте «секунд в минуте»']] : [[document.querySelector('#mdBody .md-sr__head'), 'раскройте сценарий']];
      },
      done: () => { const s = scen(), g = group(); return !!(s && g && s.sources.some((x) => x.group === g.id)) && saved(); },
    },
    {
      title: 'Дайте имя', text: 'Назовите сценарий понятно, например «Лента секунды».',
      why: 'По имени сценарий находят в списке значений и в журнале; безымянные «Сценарий 1», «Сценарий 2» потом не различить.',
      target: () => [[document.querySelector('#mdBody .md-sr input[data-f="name"]') || document.querySelector('#mdBody .md-sr__head'), 'название']],
      done: () => { const s = scen(); return !!(s && s.name && s.name.trim().length >= 3 && !/^Сценарий \d+$/.test(s.name.trim())) && saved(); },
      status: () => 'название ещё стандартное',
    },
    {
      title: 'Перетащите на ПЛК', text: 'В «Значения» найдите плитку своего сценария и перетащите на тестовый ПЛК. Откроется выбор регистра: выберите любой и подтвердите.',
      why: 'Перенос на контроллер назначает значению регистр. После этого программа сама пишет число в этот регистр раз в секунду.',
      target: () => plcTab() || [[heading('Значения'), 'плитка сценария'], [document.querySelector('#mdBody [data-drop="1"]') || document.querySelector('#mdBody .pb-block'), 'тестовый ПЛК']],
      done: () => { const s = scen(); return !!(s && s.out && s.out.address != null) && saved(); },
      status: () => 'у сценария ещё нет регистра',
    },
    {
      title: 'Значение улетает в ПЛК', clip: 'move', text: 'Лента едет. Подождите около 20 секунд: число «секунд в минуте» растёт и записывается в ваш регистр тестового контроллера.',
      why: 'Так работает запись: вычисление считает, сценарий отдаёт, программа кладёт число в регистр. На заводе его читает SCADA или программа ПЛК.',
      target: () => [[tile(), 'жом едет'], [heading('Подключения'), 'смотрите статус записи']],
      done: (ctx) => ctx.sinceClip > 20 && (written() || 0) > 0,
      status: (ctx) => (written() == null ? 'в регистре ещё пусто' : 'в тестовом ПЛК: ' + (scen() && scen().out ? (scen().out.kind === 'coil' ? 'coil ' : 'рег. ') + scen().out.address : '') + ' = ' + written() + (ctx.sinceClip <= 20 ? ' · подождите ' + Math.ceil(20 - ctx.sinceClip) + ' с' : '')),
    },
    {
      title: 'Готово', finish: true,
      text: 'Вы собрали сценарий из вычисления ленты, назвали его и записали значение в тестовый контроллер. На заводе порядок тот же, только контроллер настоящий.',
      why: 'Запомните цепочку: окна и зоны, потом вычисление, потом сценарий, потом регистр контроллера. Адрес регистра согласуйте с тем, кто программирует ПЛК.',
      target: () => [[tile(), 'итог']],
    },
  ];

  window.TRAINER_LESSONS.plc = {
    title: 'ПЛК и сценарии', frame: [FW, FH], aspect: FW + ' / ' + FH, steps, start: seed,
    clips: { empty: 'на ролике: лента ПУСТАЯ', still: 'на ролике: жом ЛЕЖИТ (снимок)', move: 'на ролике: жом ИДЁТ' },
  };
})();
