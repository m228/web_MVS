// Вопросы теста, экран ответа и зачёт обеих частей экзамена.
window.TRAINER_QUIZ = (() => {
  const kz = [
    ['tour', 'Сопоставьте карточки с местами на экране мультипросмотра и КЗ.'],
    ['shapes', 'Вы разметили зону на скипе. Нужно видеть, какой процент зоны занимают пиксели цвета камня. Что настроить?', [
      'Включить «Цвет» и взять пипеткой образец цвета с камня', 'Обновить снимок пустого скипа', 'Поднять порог движения', 'Задать цвет рамки зоны']],
    ['shapes', 'Зона уже обведена, а скип сейчас пуст. Как запомнить пустой вид и сохранить новую зону?', [
      'Нажать «Сейчас пусто», подтвердить снимок и нажать «Добавить зону»', 'Нажать «Добавить зону» и закрыть окно', 'Взять пипеткой цвет пустого скипа и добавить зону', 'Обвести ещё одну пустую зону рядом']],
    ['pulp', 'Какие признаки помогут различить три состояния шахты: пуста, жом стоит и жом идёт?', [
      'Наличие по яркости и движение', 'Только движение', 'Только наличие по яркости', 'Цвет и размер зоны']],
    ['juice', 'Кружок стакана сока съехал и захватил борт. Как исправить измерение?', [
      'Сдвинуть кружок к центру стакана, чтобы он не захватывал борт', 'Расширить кружок на весь борт', 'Удалить все стаканы и выбрать один общий кружок', 'Повысить порог мутности, оставив кружок на борту']],
    ['gauge', 'В зону хода красного указателя попал красный бантик. Бантик даёт меньшее пятно, чем указатель. Как убрать ложное распознавание?', [
      'Убрать бантик или исключить его из зоны, сохранив весь ход указателя', 'Поднять «пятно от» выше размера бантика, сохранив распознавание указателя',
      'Уменьшить «пятно от», чтобы распознавались пятна меньшего размера', 'Увеличить «держать, с»'], [0, 1]],
    ['belt', 'На пустой ленте пар даёт ложное «жом есть», а при подаче жома короткие паузы дают ложное «стоит». Что изменить?', [
      'Поднять «жом есть от, %» и увеличить «стоит через, с»', 'Опустить «жом есть от, %» и увеличить «стоит через, с»',
      'Поднять «жом есть от, %» и уменьшить «стоит через, с»', 'Опустить оба значения']],
    ['plc', 'Вычисление «секунд в минуте» для ленты показало 3 секунды из 60. В регистр ПЛК нужно передавать это значение в процентах. Какую шкалу выбрать в вычислении и какое число придёт в регистр?', [
      'Шкала 100, в регистр придёт 5 (5%)', 'Шкала 60, в регистр придёт 3 (3 секунды)',
      'Шкала 100, в регистр придёт 3 (3%)', 'Шкала 60, в регистр придёт 5 (5 секунд)']],
    ['shafts2', 'Валы идут штатно, но из-за ракурса камер у пары постоянное смещение угла. Где задать ноль и порог тревоги?', [
      'На вкладке «Валы»: у пары снять «эталон = среднее за период» и задать «допуск угла»', 'В виджете «разность валов» переключить «авто» на «сырые»',
      'В настройках изображения обеих камер задать одинаковый масштаб', 'На вкладке «Валы» включить сторож автоподгонки вместо настройки пары']],
  ];
  const screens = {
    exam: { image: 'trainer-microscope-test.jpg', width: 1210, height: 971, alt: 'Экран учебного микроскопа',
      places: ['Камера', 'Галерея проб', 'Тренды', 'Рассев', 'Отчёт'] },
    examkz: { image: 'trainer-multi-test.jpg', width: 1389, height: 1200, alt: 'Экран мультипросмотра с открытой панелью КЗ',
      places: ['Блок управления камерой', 'Кнопка «КЗ»', 'Основное окно камер', 'Список источников',
        'Вкладка «Зоны · тренды»', 'Вкладка «ПЛК · сценарии · группы»', 'Кнопка «Разметить»'] },
  };
  const micro = [
    ['micro', 'Сопоставьте названия справа с местами на экране микроскопа.'],
    ['micro', 'Вы выбрали старую пробу в галерее. Поступила новая проба. Какой кадр сейчас показан?', [
      'Кадр выбранной старой пробы', 'Кадр самой свежей пробы', 'Кадр перед выбранной пробой', 'Изображение с камеры в прямом эфире']],
    ['micro', 'Как посмотреть размер отдельного кристалла на кадре с контурами?', [
      'Навести указатель на кристалл', 'Нажать «Сформировать» в отчёте', 'Нажать «по варке» в рассеве', 'Навести указатель на точку тренда']],
    ['micro', 'Что обозначают разные цвета контуров на кадре с распознаванием?', [
      'Группы размера кристаллов и брак', 'Время появления кристаллов', 'Номер кадра в галерее', 'Только цвет кристаллов на исходном кадре']],
    ['micro', 'Чем отличаются режимы рассева «по пробе» и «по варке»?', [
      'Выбранная проба и сводка по пробам конца варки', 'Две последние пробы и все пробы за смену',
      'Последняя проба и только первая проба варки', 'Два способа показа одной и той же пробы']],
    ['micro', 'Если в блоке указано «Мука <90 мкм», что показывает значение?', [
      'Долю кристаллов меньше 90 мкм по объёму', 'Долю кристаллов меньше 90 мкм по числу', 'Средний размер всех кристаллов', 'Долю брака по форме']],
    ['micro', 'Одна точка среднего размера резко выше соседних. Как проверить, был ли скачок реальным?', [
      'Открыть кадр пробы, проверить фокус и контуры, сравнить с соседними пробами', 'Принять показание, если точка стоит ближе к концу варки',
      'По одной точке сделать вывод о росте кристаллов', 'Переключить рассев на «по варке» и принять скачок, если видна мука']],
    ['micro', 'Нужна самая неоднородная проба. Максимумы «малая» и «неоднородность» пришлись на разные пробы. Какую выбрать?', [
      'Пробу с максимумом «неоднородность»', 'Пробу с максимумом «малая»', 'Любую из двух', 'Пробу с самым высоким СВ']],
    ['micro', 'В учебном отчёте размер на финише 245 мкм при цели 200–300 мкм, мука 4% при лимите 3%. Какие условия выполнены?', [
      'Размер в цели, мука выше лимита', 'Оба условия выполнены', 'Размер вне цели, мука в пределах лимита', 'Оба показателя вне заданных пределов']],
  ];
  const idToQuestions = { exam: micro, examkz: kz };
  const key = (part, id) => 'mvs_trainer_' + part + '_' + id + (part === 'practice' && id === 'examkz' ? '_v2' : '');
  const progress = (id, store = localStorage) => ({
    test: JSON.parse(store.getItem(key('test', id))),
    // Для микроскопа принимается прежний общий зачёт.
    practice: !!(store.getItem(key('practice', id)) || (id === 'exam' && store.getItem(key('done', id)))),
  });
  const passed = (id) => {
    const result = progress(id);
    return !!result.test?.passed && result.practice;
  };
  const practiceUrl = (id) => '/trainer/' + (id === 'exam' ? 'microscope' : 'multi') + '?lesson=' + id;
  const ready = (id, status) => !!status?.ready?.[id] && (id === 'exam' || !!status.online);
  const shuffled = (items) => {
    const result = items.slice();
    for (let i = result.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [result[i], result[j]] = [result[j], result[i]];
    }
    return result;
  };
  const same = (selected, correct) => selected.length === correct.length && correct.every((i) => selected.includes(i));
  const esc = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  function matching(box, submit, places, compact, review) {
    const board = box.querySelector('.tr-match');
    const screen = board.querySelector('.tr-match__screen');
    const wires = board.querySelector('.tr-match__wires');
    const slots = [...box.querySelectorAll('[data-slot]')];
    const cards = [...box.querySelectorAll('[data-place]')];
    const answers = review || Array(places.length).fill(null);
    let active = null;
    function drawWires() {
      const bounds = board.getBoundingClientRect();
      const below = cards[0].getBoundingClientRect().top >= screen.getBoundingClientRect().bottom;
      const lines = answers.flatMap((id, i) => {
        if (id === null) return [];
        const from = cards.find((card) => Number(card.dataset.place) === id).getBoundingClientRect();
        const to = slots[i].getBoundingClientRect();
        const x1 = from.left - bounds.left + (below ? from.width / 2 : 0);
        const y1 = from.top - bounds.top + (below ? 0 : from.height / 2);
        const x2 = to.left - bounds.left + to.width / 2;
        const y2 = to.top - bounds.top + to.height / 2;
        const dx = below ? 0 : (x2 - x1) / 2;
        const dy = below ? (y2 - y1) / 2 : 0;
        const line = document.createElementNS(wires.namespaceURI, 'path');
        line.setAttribute('d', `M ${x1} ${y1} C ${x1 + dx} ${y1 + dy} ${x2 - dx} ${y2 - dy} ${x2} ${y2}`);
        if (review) line.dataset.grade = id === i ? 'correct' : 'wrong';
        return [line];
      });
      wires.replaceChildren(...lines);
    }
    const resize = new ResizeObserver(drawWires);
    resize.observe(board);
    resize.observe(screen);
    resize.observe(board.querySelector('.tr-match__cards'));
    function select(id) {
      active = id;
      cards.forEach((card) => card.setAttribute('aria-pressed', Number(card.dataset.place) === id));
    }
    function showAssignments() {
      slots.forEach((button, i) => {
        const filled = answers[i] !== null;
        const label = filled ? (i + 1) + '. ' + places[answers[i]] : String(i + 1);
        button.textContent = compact ? i + 1 : label;
        button.setAttribute('aria-label', 'Место ' + label);
        button.title = label;
        button.toggleAttribute('data-filled', filled);
      });
      cards.forEach((card) => {
        const index = answers.indexOf(Number(card.dataset.place));
        if (index < 0) delete card.dataset.assigned;
        else card.dataset.assigned = index + 1;
      });
      drawWires();
    }
    if (review) {
      showAssignments();
      slots.forEach((button, i) => {
        const ok = answers[i] === i;
        button.dataset.grade = ok ? 'correct' : 'wrong';
        button.title += ok ? ' · верно' : ' · ошибка';
        button.setAttribute('aria-label', 'Место ' + button.title);
      });
      cards.forEach((card) => {
        const i = Number(card.dataset.place);
        card.dataset.grade = answers[i] === i ? 'correct' : 'wrong';
      });
      return { disconnect: () => resize.disconnect() };
    }
    function assign(slot, id) {
      if (id === null) return;
      const before = answers.indexOf(id);
      if (before >= 0) answers[before] = answers[slot];
      answers[slot] = id;
      select(null);
      submit.disabled = answers.includes(null);
      showAssignments();
    }
    cards.forEach((card) => {
      const id = Number(card.dataset.place);
      let ghost;
      function clearGhost() {
        ghost?.remove();
        ghost = null;
      }
      card.addEventListener('pointerdown', (event) => {
        if (event.isPrimary && event.button === 0) {
          card.setPointerCapture(event.pointerId);
          select(id);
        }
      });
      card.addEventListener('pointermove', (event) => {
        if (!card.hasPointerCapture(event.pointerId)) return;
        if (!ghost && document.elementFromPoint(event.clientX, event.clientY) !== card) {
          ghost = document.createElement('span');
          ghost.className = 'btn btn-primary tr-match__ghost';
          ghost.textContent = places[id];
          document.body.appendChild(ghost);
        }
        if (ghost) {
          ghost.style.left = event.clientX + 'px';
          ghost.style.top = event.clientY + 'px';
        }
      });
      card.addEventListener('pointerup', (event) => {
        if (!event.isPrimary || !card.hasPointerCapture(event.pointerId)) return;
        const target = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-slot]');
        if (target) assign(Number(target.dataset.slot), id);
      });
      card.addEventListener('lostpointercapture', clearGhost);
      card.addEventListener('click', (event) => { if (event.detail === 0) select(id); });
    });
    slots.forEach((button, i) => button.addEventListener('click', () => assign(i, active)));
    return { selected: () => answers.slice(), disconnect: () => resize.disconnect() };
  }

  function open(id) {
    if (!Object.hasOwn(idToQuestions, id)) return false;
    const qs = idToQuestions[id];
    const { image, width, height, alt, places } = screens[id];
    const root = document.getElementById('trainerQuiz');
    const name = window.TRAINER_SECTIONS.find((s) => s.id === id).title;
    document.body.classList.add('tr-testing');
    document.getElementById('trainerHero').hidden = true;
    document.getElementById('trainerPack').hidden = true;
    root.hidden = false;
    root.innerHTML = '<a href="/trainer">К списку уроков</a><h1>' + name +
      '</h1><p>Тестовая часть · для зачёта нужно 7 из 9</p><form></form><div hidden></div>';
    const form = root.querySelector('form');
    const summary = root.lastElementChild;
    const answers = [];
    const orders = qs.map(([, , options]) => shuffled((options || places).map((_, i) => i)));
    let match;
    function showQuestion(index, review = false) {
      const [lesson, question, options, correct = [0]] = qs[index];
      const level = ['Лёгкий', 'Средний', 'Сложный'][Math.floor(index / 3)];
      const answer = review ? answers[index] : null;
      const choices = options ? orders[index].map((i) => {
        const chosen = answer?.picks.includes(i);
        const grade = review && (correct.includes(i) ? 'correct' : chosen ? 'wrong' : '');
        const note = grade === 'correct' ? (chosen ? 'Ваш ответ · верно' : 'Верный вариант') : 'Ваш ответ · ошибка';
        return '<label' + (grade ? ' data-grade="' + grade + '"' : '') + '><input name="answer" type="' +
          (correct.length > 1 ? 'checkbox' : 'radio') + '" value="' + i + '"' + (chosen ? ' checked' : '') +
          '><span>' + esc(options[i]) + (grade ? '<small>' + note + '</small>' : '') + '</span></label>';
      }).join('') :
        (review ? '' : '<p>Перетащите карточку или выберите её и нажмите на место.</p>') +
        '<div class="tr-match"><div class="tr-match__screen tr-match__screen--' + id + '">' +
        '<img src="/static/img/' + image + '" width="' + width + '" height="' + height + '" alt="' + alt + '">' +
        places.map((_, i) => '<button type="button" data-slot="' + i + '" aria-label="Место ' + (i + 1) + '">' + (i + 1) + '</button>').join('') +
        '</div><div class="tr-match__cards">' + orders[index].map((i) =>
          '<button type="button" class="btn btn-secondary" aria-pressed="false" data-place="' + i + '">' + places[i] + '</button>').join('') +
        '</div><svg class="tr-match__wires" aria-hidden="true"></svg></div>';
      match?.disconnect();
      form.hidden = false;
      summary.hidden = true;
      form.innerHTML = '<p>Задание ' + (index + 1) + ' из ' + qs.length + ' · ' + level + '</p><fieldset' +
        (review ? ' disabled' : '') + '><legend tabindex="-1">' + esc(question) + '</legend>' +
        (!review && correct.length > 1 ? '<p>Выберите все подходящие варианты.</p>' : '') +
        (review ? '<p class="tr-quiz__grade" data-grade="' + (answer.ok ? 'correct">Верно' : 'wrong">Есть ошибка') + '</p>' : '') +
        '<div class="tr-quiz__choices">' + choices + '</div></fieldset>';
      root.scrollTop = 0;
      if (review || index > 0) form.querySelector('legend').focus({ preventScroll: true });
      if (review) {
        form.onsubmit = (event) => event.preventDefault();
        form.onchange = null;
        match = options ? null : matching(form, null, places, id === 'examkz', answer.picks);
        if (!options && !answer.ok) {
          form.insertAdjacentHTML('beforeend', '<p>Верное соответствие</p><ol>' + places.map((place) => '<li>' + esc(place) + '</li>').join('') + '</ol>');
        }
        if (!answer.ok) {
          const section = window.TRAINER_SECTIONS.find((s) => s.id === lesson);
          form.insertAdjacentHTML('beforeend', '<p><a href="/trainer/' + (section.page || 'multi') + '?lesson=' + lesson +
            (lesson === 'tour' ? '&amp;from=trainer' : '') + '">Урок «' + esc(section.title) + '»</a></p>');
        }
        form.insertAdjacentHTML('beforeend', '<div class="tm-btns">' +
          '<button type="button" class="btn btn-secondary" data-review-prev' + (index === 0 ? ' disabled' : '') + '>Назад</button>' +
          '<button type="button" class="btn btn-secondary" data-review-next' + (index === qs.length - 1 ? ' disabled' : '') + '>Далее</button>' +
          '<button type="button" class="btn btn-primary" data-review-end>К результату</button></div>');
        form.querySelector('[data-review-prev]').onclick = () => showQuestion(index - 1, true);
        form.querySelector('[data-review-next]').onclick = () => showQuestion(index + 1, true);
        form.querySelector('[data-review-end]').onclick = showSummary;
        return;
      }
      form.insertAdjacentHTML('beforeend', '<button type="submit" class="btn btn-primary" disabled>' +
        (index < qs.length - 1 ? 'Далее' : 'Проверить тест') + '</button>');
      const submit = form.querySelector('[type=submit]');
      const checked = () => [...form.querySelectorAll('input:checked')].map((input) => Number(input.value));
      match = options ? null : matching(form, submit, places, id === 'examkz');
      form.onchange = () => { submit.disabled = checked().length === 0; };
      form.onsubmit = (event) => {
        event.preventDefault();
        if (submit.disabled) return;
        const picks = match ? match.selected() : checked();
        const ok = options ? same(picks, correct) : picks.every((place, i) => place === i);
        answers.push({ ok, picks });
        if (answers.length === qs.length) result(); else showQuestion(answers.length);
      };
    }
    function showSummary() {
      match?.disconnect();
      match = null;
      form.hidden = true;
      summary.hidden = false;
      root.scrollTop = 0;
      summary.querySelector('h2').focus({ preventScroll: true });
    }
    async function result() {
      const score = answers.filter(({ ok }) => ok).length;
      const ok = score >= 7;
      const saved = progress(id);
      localStorage.setItem(key('test', id), JSON.stringify({ passed: ok || !!saved.test?.passed }));
      summary.innerHTML = '<h2 tabindex="-1">' + (ok ? 'Тест сдан' : 'Тест не сдан') + ' · ' + score + ' из 9</h2>' +
        (saved.test?.passed && !ok ? '<p>Предыдущий зачёт теста сохранён.</p>' : '') +
        '<div class="tr-quiz__questions" aria-label="Результаты по заданиям">' + answers.map(({ ok }, i) =>
          '<button type="button" class="btn btn-secondary" data-review="' + i + '" data-grade="' +
          (ok ? 'correct' : 'wrong') + '" aria-label="Задание ' + (i + 1) + ': ' + (ok ? 'верно' : 'есть ошибка') + '">' +
          (i + 1) + (ok ? ' ✓' : ' ×') + '</button>').join('') + '</div>' +
        '<div class="tm-btns"><button type="button" class="btn btn-secondary" data-review="0">Посмотреть ответы</button>' +
        '<a class="btn btn-secondary" href="/trainer?test=' + id +
        '">Пройти тест ещё раз</a><a class="btn btn-primary" id="quizPractice" href="/trainer">К экзаменам</a></div>';
      summary.querySelectorAll('[data-review]').forEach((button) => {
        button.onclick = () => showQuestion(Number(button.dataset.review), true);
      });
      showSummary();
      const status = await fetch('/api/trainer/status').then((r) => r.json()).catch(() => null);
      if (ready(id, status)) {
        const link = document.getElementById('quizPractice');
        link.href = practiceUrl(id);
        link.textContent = saved.practice ? 'Повторить практику' : 'К практике';
      }
    }
    showQuestion(0);
    return true;
  }
  return { progress, passed, ready, open };
})();
