// Урок «Микроскоп»: одна настоящая варка по пробам. Страница та же, что на заводе, а данные — из учебного набора (trainer_micro.py).
// «Время варки» внизу экрана двигает пробу: страница видит только то, что к этому времени уже снято, как на живой варке.
window.TRAINER_MICRO = (() => {
  const S = { pack: 'a', k: 0, n: 0, meta: null, fast: 0, timer: 0, listeners: [] };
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
    if (S.fast) S.timer = setInterval(() => { if (S.k >= S.n - 1) toggleFast(false); else setK(S.k + 1); }, 1400);
    paintBar();
  }

  function paintBar() {
    if (!bar || !S.meta) return;
    const slider = bar.querySelector('input');
    slider.max = String(S.n - 1);
    slider.value = String(S.k);
    bar.querySelector('[data-c="fast"]').textContent = S.fast ? '⏸ стоп' : '⏵ ускоренно';
    bar.querySelector('.tr-clock__txt').textContent = 'проба ' + (S.k + 1) + ' из ' + S.n + ' · ' + clock(S.meta.t[S.k]) + ' · СВ ' + fmtSv(S.meta.sv[S.k]);
  }

  async function start(pack) {
    if (!bar) build();
    const ok = await load(pack || 'a');
    if (!ok) { bar.querySelector('.tr-clock__txt').textContent = 'учебная варка не скачана: меню тренажёра → «Скачать»'; return false; }
    setK(0);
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
  const clockBtn = (c) => document.querySelector('.tr-clock [data-c="' + c + '"]');

  const steps = [
    {
      title: 'Что будем делать', text: 'Перед вами настоящая варка по пробам: от заводки до готовности. Внизу экрана «Время варки»: им двигаете варку вперёд. Нажмите «Далее».',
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
      title: 'Пустите варку', text: 'Нажмите «ускоренно» внизу и подождите, пока СВ дойдёт до 83 или выше (проба 21). Можно двигать ползунок рукой.',
      why: 'СВ (содержание сухих веществ) растёт, пока сироп уваривают, а кристаллы растут. По стадиям и СВ видно, на каком этапе варка.',
      target: () => [[vis(document.querySelector('.tr-clock')), 'время варки']], point: () => (M.S.fast ? null : clockBtn('fast')),
      done: () => M.S.k >= 20, status: () => 'проба ' + (M.S.k + 1) + ', СВ ' + (sv() == null ? '—' : sv()) + ', нужно СВ 83 и выше',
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
      title: 'Включите неоднородность', text: 'В списке линий поставьте галочку «неоднородность».',
      why: 'Неоднородность — разброс размеров относительно среднего, в %. Чем меньше, тем ровнее кристаллы. Растёт — появились мелкие кристаллы или сростки, значит варка идёт хуже.',
      target: () => [[hetRow(), 'строка «неоднородность»']], point: hetRow, done: hetOn,
    },
    {
      title: 'Доведите варку до конца', text: 'Нажмите «ускоренно» и дождитесь последней пробы (54 из 54), или сдвиньте ползунок вправо до упора.',
      why: 'Дальше будем разбирать варку целиком, а она видна только тогда, когда снята.',
      target: () => [[vis(document.querySelector('.tr-clock')), 'время варки']], point: () => (M.S.fast ? null : clockBtn('fast')),
      done: atEnd, status: () => 'проба ' + (M.S.k + 1) + ' из ' + M.S.n,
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
      title: 'Мука и рассев', text: 'Справа сверху откройте вкладку «Рассев».',
      why: 'Рассев — какая доля кристаллов какого размера. «Мука» — самые мелкие кристаллы, они портят готовый продукт; её смотрят на финише варки.',
      target: () => [[ptab('sieve'), 'нажмите']], point: () => ptab('sieve'), done: () => ptabOn('sieve'),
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
      text: 'Вы прошли варку от заводки до готовности: окно распознавания, ленту проб, тренды, неоднородность, выскочку, муку и отчёт.',
      why: 'Запомните: одна проба не вывод, смотрите тренд; неоднородность и мука главные цифры качества; отчёт сравнивает варки.',
    },
  ];
  return { micro: { title: 'Микроскоп', noEngine: true, clips: {}, start: () => M.start('a'), steps } };
})());
