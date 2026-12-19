// Список образцов хранится в зоне. Медианные профили рассчитывает Motion при сохранении.
function sgList(z) {
  const legacy = sample => sample ? [{enabled:true, sample}] : [];
  return z.sugar.gallery || {empty:legacy(z.empty), white:legacy(z.sugar.white)};
}
const sgActive = rows => rows.filter(r => r.enabled);
const sgKey = z => JSON.stringify([z.points, sgList(z)]);
function sgApply(z, gallery) {
  z.sugar.gallery = gallery;
  // До ответа Motion интерфейсу достаточно показать последний включённый образец.
  const last = rows => sgActive(rows).at(-1)?.sample;
  z.empty = last(gallery.empty);
  z.sugar.white = last(gallery.white);
}

function sgAccept(rows, ref) {
  if (rows.length >= 10) throw Error('Уже 10 снимков. Удалите один, чтобы добавить новый.');
  if (ref.photo && rows.some(r => r.sample.photo === ref.photo)) throw Error('Этот снимок уже есть.');
  const active = sgActive(rows);
  if (active.length >= 2 && active.every(({sample}) =>
      sample.g.reduce((sum, v, i) => sum + Math.abs(v - ref.g[i]), 0) / sample.g.length > 25) &&
      !confirm('Яркость снимка сильно отличается от других эталонов. Всё равно добавить?')) return false;
  rows.push({enabled:true, sample:ref});
  return true;
}

async function sgUpload(camera, points, frame_size, kind, file) {
  if (!['image/jpeg','image/png'].includes(file.type) || file.size > 20000000)
    throw Error('Выберите JPG или PNG до 20 МБ');
  const photo = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(Error('Не удалось прочитать файл'));
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.readAsDataURL(file);
  });
  const result = await mvJson('/api/motion/window_sample', {camera, points, frame_size,
    what:'sugar_file_' + kind, photo, photo_ts:file.lastModified / 1000});
  if (!result?.[kind]) throw Error(result?.detail || result?.error || 'Нет ответа Motion');
  return result[kind];
}

function sgOpen(cam, z, uploadKind) {
  if (mvReadOnly()) return;
  const draft = structuredClone(sgList(z)), initial = sgKey(z);
  const dlg = document.createElement('dialog');
  dlg.className = 'sg-editor';
  dlg.setAttribute('aria-label', 'Эталоны сахара');
  dlg.innerHTML = `<header><strong>Эталоны · ${escapeHtml(cam.name)} · ${escapeHtml(z.name)}</strong>
    <button class="btn-secondary" data-close>Закрыть</button></header>
    <p>Загрузите полные кадры этой камеры без обрезки и разметки. JPG или PNG до 20 МБ. Для белого сахара выбирайте полный лоток без жёлтых комков.</p>
    <div data-rows></div><p role="status"></p>
    <footer><span>Время у загруженных фото берётся из даты изменения файла.</span>
    <button class="btn-primary" data-save>Сохранить</button></footer>`;
  document.body.append(dlg);
  const status = dlg.querySelector('[role=status]'), save = dlg.querySelector('[data-save]');
  let busy = false, changed = false;
  function paint() {
    dlg.querySelector('[data-rows]').innerHTML = ['empty','white'].map(kind => {
      const rows = draft[kind], title = kind === 'empty' ? 'Пустой лоток' : 'Белый сахар';
      return `<section data-kind="${kind}"><header><b>${title} · ${rows.length}/10 · включено ${sgActive(rows).length}</b>
        <button class="btn-secondary" data-upload ${rows.length===10?'disabled':''}>Загрузить фото</button>
        <input hidden type="file" accept="image/jpeg,image/png" multiple></header>
        <div class="sg-pics">${rows.map(({sample:s,enabled}, i) => `<article data-index="${i}" class="${enabled?'':'is-off'}">
          <button data-sg-zoom ${s.thumb?'':'disabled'}>${s.thumb?`<img alt="${title}" src="data:image/jpeg;base64,${escapeHtml(s.thumb)}">`:'Без фото'}</button>
          <time>${s.ts?mdWhen(s.ts):'Без даты'}</time><div>
          <label><input type="checkbox" ${enabled?'checked':''}> В расчёте</label>
          <button data-delete aria-label="Удалить эталон" title="Удалить">×</button></div></article>`).join('')}</div></section>`;
    }).join('');
    save.disabled = !changed || busy;
  }
  function close() {
    if (!busy && (!changed || confirm('Закрыть без сохранения изменений?'))) dlg.close();
  }
  dlg.oncancel = e => { e.preventDefault(); close(); };
  dlg.onclose = () => dlg.remove();
  dlg.onclick = e => {
    const b = e.target.closest('button');
    if (!b || busy) return;
    if (b.hasAttribute('data-close')) return close();
    if (b === save) {
      const now = mvCam(cam.id)?.zones.find(q => q.id === z.id);
      if (mvReadOnly() || !now?.sugar || sgKey(now) !== initial) {
        status.textContent = 'Зона изменилась. Откройте галерею заново.'; return;
      }
      if (!sgActive(draft.empty).length && !confirm('Нет включённых фото пустого лотка. Останется только цвет. Сохранить?')) return;
      mdEdit(() => sgApply(now, draft), true);
      dlg.close(); return;
    }
    const group = b.closest('section');
    if (b.hasAttribute('data-upload')) { group.querySelector('input[type=file]').click(); return; }
    const card = b.closest('article');
    if (b.hasAttribute('data-delete') && confirm('Удалить этот эталон?')) {
      draft[group.dataset.kind].splice(Number(card.dataset.index), 1);
      changed = true; status.textContent = ''; paint();
    } else if (b.hasAttribute('data-sg-zoom')) {
      const zoom = document.createElement('dialog');
      zoom.className = 'sg-zoom';
      zoom.append(b.querySelector('img').cloneNode());
      dlg.append(zoom); zoom.onclick = () => zoom.close(); zoom.onclose = () => zoom.remove(); zoom.showModal();
    }
  };
  dlg.onchange = async e => {
    const t = e.target, kind = t.closest('section').dataset.kind, rows = draft[kind];
    if (t.type === 'checkbox') {
      rows[Number(t.closest('article').dataset.index)].enabled = t.checked;
      changed = true; status.textContent = ''; paint(); return;
    }
    if (!t.files?.length || busy) return;
    const files = Array.from(t.files);
    t.value = '';
    if (rows.length + files.length > 10) { status.textContent = 'Можно добавить ещё ' + (10-rows.length) + ' фото.'; return; }
    busy = true;
    dlg.querySelector('[data-rows]').inert = true;
    save.disabled = true;
    let added = 0;
    const errors = [];
    for (const [i,file] of files.entries()) {
      status.textContent = 'Загрузка ' + (i+1) + ' из ' + files.length;
      try {
        const sample = await sgUpload(cam.id, z.points, cam.frame_size, kind, file);
        if (sgAccept(rows, sample)) added++;
      } catch (err) { errors.push(file.name + ' — ' + err.message); }
    }
    busy = false; changed ||= added > 0;
    dlg.querySelector('[data-rows]').inert = false;
    paint();
    status.textContent = ['Добавлено ' + added + ' из ' + files.length, ...errors].join(' · ');
  };
  paint(); dlg.showModal();
  if (uploadKind) dlg.querySelector('[data-kind="'+uploadKind+'"] input[type=file]').click();
}
