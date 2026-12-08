// Урок «Микроскоп»: одна настоящая варка по пробам. Страница та же, что на заводе, а данные — из учебного набора (trainer_micro.py).
// «Время варки» внизу экрана двигает пробу: страница видит только то, что к этому времени уже снято, как на живой варке.
window.TRAINER_MICRO = (() => {
  const S = { pack: 'a', k: 0, n: 0, meta: null, fast: 0, auto: false, timer: 0, listeners: [] };
  const STEP_MS = 1000, TURBO_MS = 300;      // урок: проба в секунду сама, «ускорить» — втрое быстрее (в экзамене по-прежнему кнопка запускает ход)
  const $ = (id) => document.getElementById(id);
  const fmtSv = (v) => (v == null ? '—' : Number(v).toFixed(1).replace('.', ','));
  const clock = (t) => { const d = new Date(t * 1000), p = (n) => String(n).padStart(2, '0'); return p(d.getHours()) + ':' + p(d.getMinutes()); };

  async function load(pack) {
    S.pack = pack;
    S.meta = await fetch('/api/trainer/micro/meta?pack=' + pack).then((r) => r.json()).catch(() => null);
    S.n = S.meta && S.meta.n ? S.meta.n : 0;
    return S.n > 0;
  }

  // страница читает учебную варку по cookie: какая варка и какая проба на ползунке
  function setK(k, quiet) {
    k = Math.max(0, Math.min(S.n - 1, k));
    const changed = k !== S.k;
    S.k = k;
    document.cookie = 'trmk=' + S.pack + ':' + k + '; path=/; SameSite=Strict';
    paintBar();
    if (changed || !quiet) refreshPage();
    S.listeners.forEach((f) => f(k));
  }

  // страница сама опрашивает раз в несколько секунд; чтобы ответ был сразу, подталкиваем её
  function refreshPage() {
    try { if (typeof poll === 'function') poll(); } catch (e) { /* страница ещё грузится */ }
    try { if (typeof cvRefresh === 'function') cvRefresh(); } catch (e) { /* то же */ }
    try { if (typeof cvLoadTrend === 'function') cvLoadTrend(); } catch (e) { /* то же */ }
    const cam = $('microCamStream');         // вместо живой камеры — кадр выбранной пробы
    if (cam) {
      cam.src = '/api/camera/stream?k=' + S.k + '&pack=' + S.pack;
      cam.hidden = false;
      const ph = $('camPlaceholder');
      if (ph) ph.classList.add('hidden');
    }
  }

  let bar = null;
  function build() {
    bar = document.createElement('div');
    bar.className = 'tr-clock';
    bar.innerHTML = '<b>Время варки</b><button type="button" data-c="prev" title="Проба назад" aria-label="Назад">‹</button>' +
      '<input type="range" min="0" max="0" value="0" aria-label="Время варки"><button type="button" data-c="next" title="Следующая проба" aria-label="Вперёд">›</button>' +
      '<button type="button" data-c="fast" title="Идти по пробам само">⏵ ускоренно</button><span class="tr-clock__txt"></span>';
    document.body.appendChild(bar);
    const slider = bar.querySelector('input');
    slider.addEventListener('input', () => setK(Number(slider.value)));
    bar.addEventListener('click', (e) => {
      const b = e.target.closest('[data-c]');
      if (!b) return;
      if (b.dataset.c === 'prev') setK(S.k - 1);
      else if (b.dataset.c === 'next') setK(S.k + 1);
      else toggleFast();
    });
  }

  function toggleFast(on) {
    S.fast = on === undefined ? !S.fast : on;
    clearInterval(S.timer);
    if (S.auto) {                                  // ход идёт всегда; кнопка только меняет скорость
      S.timer = setInterval(() => { if (S.k >= S.n - 1) clearInterval(S.timer); else setK(S.k + 1); }, S.fast ? TURBO_MS : STEP_MS);
    } else if (S.fast) S.timer = setInterval(() => { if (S.k >= S.n - 1) toggleFast(false); else setK(S.k + 1); }, 1400);
    paintBar();
  }

  function paintBar() {
    if (!bar || !S.meta) return;
    const slider = bar.querySelector('input');
    slider.max = String(S.n - 1);
    slider.value = String(S.k);
    bar.querySelector('[data-c="fast"]').textContent = S.auto ? (S.fast ? '⏵ обычно' : '⏵ ускорить') : (S.fast ? '⏸ стоп' : '⏵ ускоренно');
    bar.querySelector('.tr-clock__txt').textContent = 'проба ' + (S.k + 1) + ' из ' + S.n + ' · ' + clock(S.meta.t[S.k]) + ' · СВ ' + fmtSv(S.meta.sv[S.k]);
  }

  async function start(pack, auto) {
    S.auto = !!auto;
    clearInterval(S.timer);
    S.fast = 0;
    if (!bar) build();
    const ok = await load(pack || 'a');
    if (!ok) { bar.querySelector('.tr-clock__txt').textContent = 'учебная варка не скачана: меню тренажёра → «Скачать»'; return false; }
    setK(0);
    if (S.auto) toggleFast(false);                 // сразу пошла, неторопливо
    return true;
  }

  return { S, start, setK, toggleFast, onMove: (f) => S.listeners.push(f), probe: () => (S.meta ? S.meta.probes[S.k] : null) };
})();

window.TRAINER_LESSONS = Object.assign(window.TRAINER_LESSONS || {}, (() => {
  const M = window.TRAINER_MICRO, byId = (id) => document.getElementById(id);
  const vis = (el) => (el && el.getClientRects().length ? el : null);
  // состояние настоящей страницы микроскопа (глобальные переменные 02-cv.js): те же, что в обычной работе
  const winCv = () => typeof cvWinOn !== 'undefined' && cvWinOn;
  const viewTs = () => (typeof cvView !== 'undefined' && cvView ? cvView.ts : null);
  const pinned = () => typeof cvViewPinned !== 'undefined' && cvViewPinned;
  const ptab = (n) => document.querySelector('.micro-ptab[data-ptab="' + n + '"]');
  const ptabOn = (n) => { const b = ptab(n); return !!b && b.classList.contains('is-active'); };
  // галочка спрятана, видна подпись-строка: подсвечиваем и ведём мышку к строке; состояние читаем с самой галочки
  const hetBox = () => [...document.querySelectorAll('#cvTrendBlock input[value="het_avg"]')].find((e) => !e.closest('[hidden]')) || null;
  const hetRow = () => { const b = hetBox(); return b ? vis(b.closest('label')) : null; };
  const hetOn = () => { const b = hetBox(); return !!b && b.checked; };
  const reportOn = () => { const p = byId('teleStripReport'); return !!p && !p.hidden; };
  const reportDone = () => { const o = byId('repOut'); return !!o && /Мука на финише/.test(o.textContent); };
  const atEnd = () => M.S.n > 0 && M.S.k >= M.S.n - 1;
  const outlierTs = () => (M.S.meta ? M.S.meta.probes[M.S.meta.outlier] : null);
  // самая неоднородная проба из тех, что уже на графике (по той же линии, что рисует страница)
  const worstTs = () => {
    const d = typeof cvTrendData !== 'undefined' ? cvTrendData : null, s = d && d.series && d.series.het_avg;
    if (!s) return null;
    let b = -1;
    s.forEach((v, i) => { if (v != null && (b < 0 || v > s[b])) b = i; });
    return b < 0 ? null : d.ts[b];
  };
  const sv = () => (M.S.meta ? M.S.meta.sv[M.S.k] : null);
  const tipOn = () => { const e = byId('cvTrendTip'); return !!e && !e.hidden && !!e.textContent.trim(); };
  const volBtn = (txt) => [...document.querySelectorAll('#cvVolNav button')].find((b) => b.textContent.trim() === txt) || null;
  const volOn = (txt) => { const b = volBtn(txt); return !!b && b.classList.contains('is-active'); };
  const clockBtn = (c) => document.querySelector('.tr-clock [data-c="' + c + '"]');

  const steps = [
    {
      title: 'Что будем делать', text: 'Перед вами настоящая варка по пробам: от заводки до готовности. Варка уже пошла сама, по пробе в секунду. Внизу «Время варки»: им можно двигать вручную, а «ускорить» гонит быстрее. Нажмите «Далее».',
      why: 'Страница та же, что на заводе, но данные записаны. Видно только то, что к выбранному времени уже снято, как на живой варке. Ничего настоящего урок не меняет.',
      target: () => [[vis(document.querySelector('.tr-clock')), 'время варки']],
    },
    {
      title: 'Откройте «Комп. зрение»', text: 'Над картинкой нажмите «Комп. зрение».',
      why: '«Камера» — то, что видит микроскоп: сырая картинка. «Комп. зрение» — то же фото, но программа обвела каждый кристалл и посчитала размер.',
      target: () => [[byId('winCvBtn'), 'нажмите']], point: () => byId('winCvBtn'), done: winCv,
    },
    {
      title: 'Что значат контуры', text: 'Контур — цвет размера: малые, средние, большие кристаллы и брак (сростки, иглы, кривые). Наведите мышку на любой кристалл: появится его размер и форма. Потом «Далее».',
      why: 'Из этих контуров считаются все цифры варки: средний размер, рассев, мука, брак. Если контуры легли неверно, неверны и цифры.',
      target: () => [[byId('cvOverlay'), 'кристаллы с контурами']],
    },
    {
      title: 'Пустите варку', text: 'Подождите, пока СВ дойдёт до 83 или выше (проба 21), или нажмите «ускорить» внизу. Можно двигать ползунок рукой.',
      why: 'СВ (содержание сухих веществ) растёт, пока сироп уваривают, а кристаллы растут. По стадиям и СВ видно, на каком этапе варка.',
      target: () => [[vis(document.querySelector('.tr-clock')), 'время варки']], point: () => (M.S.fast ? null : clockBtn('fast')),
      hold: 0, done: () => M.S.k >= 20, status: () => 'проба ' + (M.S.k + 1) + ', СВ ' + (sv() == null ? '—' : sv()) + ', нужно СВ 83 и выше',
    },
    {
      title: 'Лента проб', text: 'Под картинкой лента проб. Нажмите на любую старую пробу: окно покажет её кадр, а не последний.',
      why: 'Так сравнивают, как кристаллы выглядели раньше. Пока вы смотрите старую пробу, окно не прыгает на новую.',
      target: () => [[vis(byId('cvStrip')), 'лента проб']], point: () => { const t = byId('cvStrip'); return t && t.querySelector('img') ? t.querySelector('img') : null; },
      done: () => pinned() && viewTs() && viewTs() !== M.probe(), status: () => 'выберите пробу не последнюю (последняя подсвечена)',
    },
    {
      title: 'Откройте тренды', text: 'Справа сверху нажмите вкладку «Тренды».',
      why: 'Одна проба — это один кадр. Решения принимают по тренду: куда идёт линия.',
      target: () => [[ptab('trend'), 'нажмите']], point: () => ptab('trend'), done: () => ptabOn('trend'),
    },
    {
      title: 'Что значит точка', text: 'Одна точка на графике — одна проба. Наведите мышку на любую точку: появится подсказка, какая это проба и что в ней.',
      why: 'Линия собрана из проб по порядку времени. Наведение ничего не меняет, только показывает. Нажатие (клик) открывает кадр этой пробы в окне слева.',
      target: () => [[vis(byId('cvTrend')), 'наведите на точку']], done: tipOn, status: () => (tipOn() ? 'подсказка видна' : 'наведите мышку на линию'),
    },
    {
      title: 'Тренд по варкам', text: 'Над графиком «по варкам ‹ ›» переключает варки, «Последнее» растягивает график на последнюю. Здесь одна варка. Нажмите «Далее».',
      why: 'Тренд показывает, как менялись цифры за варку: от заводки до готовности. Смотрят на направление линии, а не на одну точку: одна проба может быть случайной.',
      target: () => [[vis(byId('cvTrendBoilBox')), 'варки'], [vis(byId('cvTrendToday')), 'последнее']],
    },
    {
      title: 'Включите неоднородность', text: 'В списке линий поставьте галочку «неоднородность».',
      why: 'Неоднородность — разброс размеров относительно среднего, в %. Чем меньше, тем ровнее кристаллы. Растёт — появились мелкие кристаллы или сростки, значит варка идёт хуже.',
      target: () => [[hetRow(), 'строка «неоднородность»']], point: hetRow, done: hetOn,
    },
    {
      title: 'Доведите варку до конца', text: 'Дождитесь последней пробы (54 из 54): можно нажать «ускорить» или сдвинуть ползунок вправо до упора.',
      why: 'Дальше будем разбирать варку целиком, а она видна только тогда, когда снята.',
      target: () => [[vis(document.querySelector('.tr-clock')), 'время варки']], point: () => (M.S.fast ? null : clockBtn('fast')),
      hold: 0, done: atEnd, status: () => 'проба ' + (M.S.k + 1) + ' из ' + M.S.n,
    },
    {
      title: 'Самая неоднородная проба', text: 'На графике найдите самую высокую точку розовой линии «неоднородность» и нажмите на неё.',
      why: 'Это проба, где размеры кристаллов сильнее всего разные. Нажатие на график открывает кадр этой пробы: посмотрите, почему так.',
      target: () => [[vis(byId('cvTrend')), 'график']], done: () => hetOn() && !!worstTs() && viewTs() === worstTs(),
      status: () => (hetOn() ? 'нужна самая высокая точка этой линии' : 'сначала включите «неоднородность»'),
    },
    {
      title: 'Проба-выскочка', text: 'Теперь посмотрите на фиолетовую линию «средний размер». В конце одна точка резко выскочила вверх. Нажмите на неё.',
      why: 'В такой пробе кристаллов вдвое меньше, а крупные попали в кадр случайно. Одна проба — не вывод: смотрят, куда идёт линия в целом.',
      target: () => [[vis(byId('cvTrend')), 'график']], done: () => !!outlierTs() && viewTs() === outlierTs(),
      status: () => 'выбранная проба: ' + (viewTs() || '—'),
    },
    {
      title: 'Откройте «Рассев»', text: 'Справа сверху откройте вкладку «Рассев».',
      why: 'Рассев — какая доля кристаллов какого размера, как лабораторный рассев по ситам. По нему видно, ровная ли варка.',
      target: () => [[ptab('sieve'), 'нажмите']], point: () => ptab('sieve'), done: () => ptabOn('sieve'),
    },
    {
      title: 'Мука', text: 'Вверху блока «Мука <90 мкм»: доля самых мелких кристаллов по объёму. Рядом в скобках разброс по пробам. Нажмите «Далее».',
      why: 'Мука портит готовый сахар, поэтому её смотрят на финише варки: чем меньше, тем лучше. Считается по последним пробам, где СВ близко к конечному.',
      target: () => [[vis(byId('cvVolGrid')), 'мука']],
    },
    {
      title: 'По варке и по пробе', text: 'Нажмите «по пробе»: рассев покажет одну пробу, ту, что открыта в окне. «по варке» вернёт общий рассев.',
      why: 'По варке: средний рассев конца варки, по нему судят о результате. По пробе: рассев одного кадра, им объясняют скачки на тренде. Сначала смотрите варку, потом пробу.',
      target: () => [[volBtn('по пробе'), 'нажмите']], point: () => (volOn('по пробе') ? null : volBtn('по пробе')), done: () => volOn('по пробе'),
    },
    {
      title: 'Таблица рассева', text: 'Ниже таблица «Рассев, %»: строки — размер по 0,05 мм, колонки — доля по числу и по площади. Найдите, где сидит основная масса. Прочитали? Нажмите «Далее».',
      why: 'Главное здесь не сам размер, а однородность: хорошо, когда масса собрана около одного размера. Плохо, когда много и мелких, и крупных одновременно. Галочка «скрыть» оставляет только мелочь.',
      target: () => [[vis(document.querySelector('.micro-ppane[data-ppane="sieve"] .micro-sieve-card')), 'рассев по ситам']],
    },
    {
      title: 'Отчёт по варке', text: 'Внизу откройте вкладку «Отчёт».',
      why: 'Отчёт собирает варку в одну строку: сколько длилась, сколько проб, средний размер, мука, брак. По нему сравнивают варки между собой.',
      target: () => [[byId('teleReportBtn'), 'нажмите']], point: () => byId('teleReportBtn'), done: reportOn,
    },
    {
      title: 'Сформируйте отчёт', text: 'Нажмите «Сформировать». Период оставьте как есть.',
      why: 'Отчёт строится за выбранный период по всем варкам в журнале. Здесь в журнале одна варка, та, что вы только что прошли.',
      target: () => [[vis(byId('repGoBtn')), 'нажмите']], point: () => vis(byId('repGoBtn')), done: reportDone,
    },
    {
      title: 'Прочитайте отчёт', text: 'Найдите «Мука на финише», «Размер на финише» и «Однородность». Прочитали? Нажмите «Далее».',
      why: 'Мука на финише: доля мелочи к концу варки, у этой 1,3 % (порог 10, чем меньше, тем лучше). Размер на финише: 214 мкм при цели 200–300. Однородность здесь тоже разброс размера: чем меньше, тем ровнее кристаллы.',
      target: () => [[vis(byId('repOut')), 'отчёт по варке']],
    },
    {
      title: 'Готово', finish: true, target: () => [[vis(byId('repOut')), 'отчёт по варке']],
      text: 'Вы прошли варку от заводки до готовности: окно распознавания, ленту проб, тренды (точка — проба), неоднородность, выскочку, муку, рассев по ситам и отчёт.',
      why: 'Запомните: одна проба не вывод, смотрите тренд; неоднородность и мука главные цифры качества; отчёт сравнивает варки.',
    },
  ];
  return { micro: { title: 'Микроскоп', noEngine: true, clips: {}, hold: 5, start: () => M.start('a', true), steps } };
})());

// Экзамен по микроскопу: варка C, без подсказок, назад и выхода нет. Семь оценённых ответов, одна ошибка допустима.
// Верные ответы считаются по данным самой варки (тренд, отчёт и список проб из учебного набора), а не записаны руками.
// В варке два смазанных кадра (учебная расфокусировка, см. scripts/make_micro_pack.py) и «странный конец»: СВ почти встал.
window.TRAINER_LESSONS.exam = (() => {
  const M = window.TRAINER_MICRO, byId = (id) => document.getElementById(id);
  const winCv = () => typeof cvWinOn !== 'undefined' && cvWinOn;
  const viewTs = () => (typeof cvView !== 'undefined' && cvView ? cvView.ts : null);
  const viewSv = () => (typeof cvView !== 'undefined' && cvView ? Number(cvView.sv) : NaN);
  const pinned = () => typeof cvViewPinned !== 'undefined' && cvViewPinned;
  const atEnd = () => M.S.n > 0 && M.S.k >= M.S.n - 1;
  const reportDone = () => { const o = byId('repOut'); return !!o && /Мука на финише/.test(o.textContent); };
  const pct = (v) => Number(v).toFixed(1).replace('.', ',') + ' %';
  const LIMIT = 7;

  const E = { ans: {}, truth: null, q1: [] };      // ans: что ответили (true — верно); truth: верные ответы из данных
  const answered = (k) => k in E.ans;
  const errors = () => Object.values(E.ans).filter((v) => !v).length;
  const passed = () => Object.keys(E.ans).length === LIMIT && errors() <= 1;

  // «странный конец»: прирост СВ за последние 8 проб против предыдущих 8 (по данным ползунка)
  const svTail = (sv) => {
    const n = sv.length, gain = (a, b) => sv[b] - sv[a];
    return { last: gain(n - 8, n - 1), prev: gain(n - 16, n - 9), at: sv[n - 1] };
  };

  async function loadTruth() {
    const last = M.S.n - 1, q = '&pack=c&k=' + last;
    const tr = await fetch('/api/trainer/cv/trend?series=het_avg' + q).then((r) => r.json());
    const h = tr.series.het_avg;
    let w = 0;
    h.forEach((v, i) => { if (v != null && (h[w] == null || v > h[w])) w = i; });
    const rep = await fetch('/api/trainer/cv/report?x=1' + q).then((r) => r.json());
    const fines = rep.totals.fines_avg.median, size = rep.totals.fin_um.median;
    const opts = [{ t: pct(fines), ok: true }, { t: pct(fines * 5) }, { t: pct(fines * 10) }];
    opts.sort(() => Math.random() - 0.5);
    E.q1 = opts;
    const t = svTail(M.S.meta.sv);
    E.truth = {
      worst: tr.ts[w], outlier: M.S.meta.probes[M.S.meta.outlier], size: size >= 200 && size <= 300,
      bad: M.S.meta.bad_focus || [],
      stalled: t.last < 1 && t.prev > 1.5,       // СВ перестал расти в конце
      svAt: t.at,
    };
  }

  // проба, оставшаяся выбранной с прошлого задания, не считается ответом: нужен новый выбор уже на этом шаге
  const base = {}, picked = {};
  const fresh = (key) => {
    const ts = pinned() && viewTs();
    if (!(key in base)) base[key] = ts;
    if (ts && ts !== base[key]) picked[key] = true;
    return picked[key] && ts ? ts : null;
  };
  const probeAsk = (key, right) => ({
    extra: () => {
      if (answered(key)) return '';
      const ts = fresh(key);
      return '<span class="tr-pick">' + (ts ? 'выбрана проба ' + ts.slice(11).replace(/_/g, ':') : 'проба не выбрана') + '</span><button type="button" data-ex="go"' + (ts ? '' : ' disabled') + '>Это мой ответ</button>';
    },
    onExtra: () => { const ts = fresh(key); if (ts && !answered(key) && E.truth) E.ans[key] = !!right(ts); },
    done: () => answered(key),
  });
  const choiceAsk = (key, opts) => ({
    extra: () => (answered(key) ? '' : opts().map((o, i) => '<button type="button" data-ex="' + i + '">' + o.t + '</button>').join('')),
    onExtra: (i) => { const o = opts()[Number(i)]; if (o && !answered(key)) E.ans[key] = !!o.ok; },
    done: () => answered(key),
  });
  const yesNo = (truth) => () => (E.truth ? [{ t: 'Да', ok: truth() }, { t: 'Нет', ok: !truth() }] : []);

  const steps = [
    {
      title: 'Экзамен', text: 'Это варка, которой вы не видели. Подсказок не будет, назад и выхода нет. Из семи ответов можно ошибиться один раз. Готовы? Нажмите «Далее».',
    },
    { title: 'Задание 1 из 6', text: 'Доведите варку до последней пробы.', done: atEnd },
    { title: 'Задание 2 из 6', text: 'Откройте окно распознавания (кнопка «Комп. зрение» над картинкой) и выберите в ленте проб любую пробу с СВ не ниже 86.', done: () => winCv() && pinned() && viewSv() >= 86 },
    { title: 'Задание 3 из 6', text: 'Найдите самую неоднородную пробу варки: выберите её на тренде и нажмите «Это мой ответ».', ...probeAsk('worst', (ts) => ts === E.truth.worst) },
    { title: 'Задание 4 из 6', text: 'Найдите пробу, которая резко выбивается по среднему размеру: выберите её на тренде и нажмите «Это мой ответ».', ...probeAsk('outlier', (ts) => ts === E.truth.outlier) },
    { title: 'Задание 5 из 6', text: 'В варке есть пробы, снятые не в фокусе: кадр смазан. Найдите такую в ленте проб (с окном распознавания) и нажмите «Это мой ответ».', ...probeAsk('focus', (ts) => E.truth.bad.includes(ts)) },
    { title: 'Вопрос 1 из 4', text: 'Можно ли верить среднему размеру и муке по такой смазанной пробе?', ...choiceAsk('trust', yesNo(() => false)) },
    { title: 'Вопрос 2 из 4', text: 'Посмотрите на СВ в последних восьми пробах. Что с ним?', ...choiceAsk('svend', () => (E.truth ? [{ t: 'Растёт так же быстро, как раньше', ok: !E.truth.stalled }, { t: 'Почти встал на одном значении', ok: E.truth.stalled }, { t: 'Падает', ok: false }] : [])) },
    { title: 'Задание 6 из 6', text: 'Сформируйте отчёт по варке.', done: reportDone },
    { title: 'Вопрос 3 из 4', text: 'Чему равна «Мука на финише» в отчёте?', ...choiceAsk('fines', () => E.q1) },
    { title: 'Вопрос 4 из 4', text: 'Размер на финише попал в цель 200–300 мкм?', ...choiceAsk('size', yesNo(() => E.truth.size)) },
    {
      finish: true, passed, title: () => (passed() ? 'Экзамен сдан' : 'Экзамен не сдан'),
      text: () => 'Ошибок: ' + errors() + ' из ' + LIMIT + ' оценённых ответов (допустима одна). ' + (passed() ? 'Отметка «пройден» поставлена.' : 'Начните экзамен заново из списка уроков.'),
    },
  ];
  return { title: 'Экзамен', noEngine: true, exam: true, clips: {}, steps, start: async () => { if (await M.start('c')) await loadTruth(); } };
})();
