const cameraPackChoices = [
  ['trends', 'Тренды и статистика зон'], ['metrics', 'Покадровые измерения'],
  ['events', 'Журнал событий'], ['sound', 'Уровень и события звука'],
  ['photos', 'Фотографии и разметка снимков'], ['audio', 'Аудиофайлы'], ['video', 'Видеоклипы']
];
const cameraPackSelections = new Map();

function renderCameraPack(body, serial) {
  const saved = cameraPackSelections.get(serial) || {hours: 24, groups: ['trends', 'events']};
  const form = document.createElement('form');
  form.className = 'camera-export';
  form.innerHTML = '<div class="camera-export__bar"><label>Период <select name="hours"><option value="1">Последний час</option><option value="6">Последние 6 часов</option><option value="24">Последние 24 часа</option><option value="0">За всё время</option></select></label>' +
    '<output aria-live="polite"></output></div>' +
    '<fieldset><legend>Состав ZIP</legend><div class="camera-export__grid"><label class="md-multi"><input type="checkbox" name="all"><span>Выбрать всё</span></label>' +
    cameraPackChoices.map(([key, title]) => '<label class="md-multi"><input type="checkbox" name="group" value="' + key + '"><span>' + title + '</span></label>').join('') +
    '</div></fieldset><div class="camera-export__bar"><button class="btn-primary" type="submit">Собрать экспорт</button> <a class="btn-secondary" hidden>Скачать ZIP</a><span role="status"></span></div>';
  body.replaceChildren(form);
  const fields = form.elements;
  const boxes = Array.from(form.querySelectorAll('[name=group]'));
  const button = form.querySelector('[type=submit]');
  const link = form.querySelector('a');
  const status = form.querySelector('[role=status]');
  const url = '/api/camera-pack/' + encodeURIComponent(serial);
  let busy = false;
  fields.hours.value = String(saved.hours);
  boxes.forEach(b => { b.checked = saved.groups.includes(b.value); });
  function sync() {
    const groups = boxes.filter(b => b.checked).map(b => b.value);
    fields.all.checked = groups.length === boxes.length;
    fields.all.indeterminate = groups.length > 0 && !fields.all.checked;
    button.disabled = busy || !groups.length;
    cameraPackSelections.set(serial, {groups, hours: Number(fields.hours.value)});
  }
  const output = form.querySelector('output');
  let timer, pending;
  function estimate() {
    clearTimeout(timer);
    if (pending) pending.abort();
    const selection = cameraPackSelections.get(serial);
    output.removeAttribute('title');
    output.textContent = selection.groups.length ? 'Оцениваем размер…' : '0 Б';
    if (!selection.groups.length) return;
    const controller = new AbortController();
    pending = controller;
    timer = setTimeout(async () => {
      if (!form.isConnected) return;
      try {
        const response = await fetch(url + '/estimate', {method: 'POST', signal: controller.signal,
          headers: {'Content-Type': 'application/json'}, body: JSON.stringify(selection)});
        const result = await response.json();
        if (!response.ok || !Number.isFinite(result.bytes)) throw Error();
        if (controller.signal.aborted) return;
        const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
        let size = result.bytes, index = 0;
        while (size >= 1024 && index < units.length - 1) { size /= 1024; index++; }
        output.textContent = '≈ ' + size.toLocaleString('ru-RU', {maximumFractionDigits: 1}) + ' ' + units[index] +
          (result.warnings?.length ? ' · частичная оценка' : '');
        output.title = (result.warnings || []).join(' · ') || 'Оценка размера ZIP';
      } catch {
        if (!controller.signal.aborted) output.textContent = 'Размер пока недоступен';
      }
    }, 350);
  }
  form.onchange = event => {
    if (event.target === fields.all) boxes.forEach(b => { b.checked = fields.all.checked; });
    sync();
    estimate();
  };
  async function update(options) {
    if (!form.isConnected) return;
    busy = true;
    sync();
    try {
      const response = await fetch(url, options);
      if (!response.ok) throw new Error('Сервер вернул ' + response.status);
      const s = await response.json();
      const running = s.state === 'running';
      busy = running;
      link.hidden = !s.file;
      if (s.file) link.href = url + '/file?name=' + encodeURIComponent(s.file);
      const msg = s.error || (s.file ? 'ZIP готов · ' + (s.size / 1048576).toFixed(1) + ' МБ' : s.step || '');
      status.textContent = [msg, ...(s.warnings || [])].join(' · ');
      if (running) setTimeout(() => update(), 1000);
    } catch (error) {
      status.textContent = String(error);
      busy = false;
    }
    sync();
  }
  form.onsubmit = event => {
    event.preventDefault();
    if (!busy) update({method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(cameraPackSelections.get(serial))});
  };
  update();
  estimate();
}
