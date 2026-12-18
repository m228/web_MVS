// ---------- раскладка ----------
function newTile() {
  return { serial: null, kind: null, connected: false, photo: false, video: false, light: false, zoomFactor: 1, live: true, hidden: false, markupOff: false,
    view: null, stopped: false, liveSince: 0, previewUrl: '', previewSerial: '', previewAt: 0, previewNext: 0, el: null };
}

// n — сколько камер на экране. Ячейки с камерами не пропадают: не поместились — прокруткой
function setLayout(n) {
  state.layout = n;
  while (state.tiles.length > n && !state.tiles[state.tiles.length - 1].serial) state.tiles.pop();
  while (state.tiles.length < n) state.tiles.push(newTile());
  if (state.focused >= state.tiles.length) state.focused = 0;

  wallRender();
  updateToolbar();
  log.info('Раскладка изменена', { layout: n });
  saveMultiLayoutSoon();
}

function getTileEl(index) {
  return document.querySelector(`.multi-tile[data-tile="${index}"]`);
}

// создаём DOM ячейки один раз; индекс читаем из data-tile (он стабилен,
// т.к. ячейки убираются только с конца)
function createTileEl() {
  const el = document.createElement('div');
  el.className = 'multi-tile';
  el.innerHTML = `
    <div class="multi-tile__head">
      <span class="mw-grip" data-tile-grip draggable="true" title="Перетащите на другую камеру, чтобы поменять местами">⠿</span>
      <select class="multi-tile__serial" data-tile-serial title="Камера в ячейке"></select>
      <div class="multi-tile__right">
        <div class="multi-tile__right-row">
          <span class="multi-tile__badge" data-tile-badge></span>
          <span class="tile-cv-badge" data-tile-cv hidden title="КЗ — компьютерное зрение">КЗ</span>
        </div>
        <div class="tile-view-seg" data-tile-viewseg hidden role="tablist" aria-label="Что показывать в окне">
          <button type="button" class="tile-view-seg__btn is-active" data-view="cam" title="Живой поток камеры">Камера</button>
          <button type="button" class="tile-view-seg__btn" data-view="kz" title="Снимки КЗ с разметкой (лента слева)">КЗ</button>
        </div>
      </div>
    </div>
    <div class="multi-tile__body">
    <div class="tile-lv-strip" data-tile-lvstrip hidden><div class="tile-lv-strip__list" data-tile-lvlist></div></div>
    <div class="multi-tile__screen" data-tile-screen>
      <button type="button" class="tile-lv-back" data-tile-lvback hidden title="Вернуться к живой картинке"></button>
      <div class="multi-tile__tools">
        <button type="button" class="tile-region-btn mw-wide-btn" data-tile-wide aria-pressed="false" hidden>${WALL_ARROWS}</button>
        <button type="button" class="tile-region-btn mw-loupe-btn" data-tile-loupe title="Крупный просмотр поверх страницы" aria-label="Крупный просмотр" hidden>${WALL_LOUPE}</button>
        <button type="button" class="tile-region-btn" data-tile-region title="Зум областью — выделите рамку" aria-label="Зум областью" hidden>${REGION_SVG}</button>
        <button type="button" class="tile-region-btn tile-mask-btn" data-tile-mask title="Скрыть разметку КЗ (зоны, палки, подписи) — останется чистая картинка" aria-label="Скрыть разметку" hidden>${MARK_SVG}</button>
      </div>
      <img class="multi-tile__frame hidden" alt="Кадр камеры" data-tile-frame />
      <img class="multi-tile__shot hidden" alt="Снимок уровня" data-tile-shot />
      <div class="multi-tile__placeholder" data-tile-placeholder>НЕТ КАМЕРЫ</div>
      <canvas class="tile-motion-layer" data-tile-motion></canvas>
      <div class="mw-mode" data-tile-mode hidden><u></u><button type="button" data-m="live" title="Живой поток (не больше четырёх одновременно)">Живая</button><button type="button" data-m="shot" title="Картинка обновляется раз в 5 секунд">5 с</button><button type="button" data-m="off" title="Показывать только данные КЗ">Анализ</button></div>
      <svg class="mw-ring" viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="15.9"/><circle cx="18" cy="18" r="15.9"/></svg>
      <div class="tile-marquee-layer" data-tile-marquee hidden>
        <div class="tile-marquee-box" data-tile-marquee-box hidden></div>
      </div>
    </div>
    </div>
    <div class="multi-tile__status">
      <span title="Кадров в секунду. RTSP: показ в приложении / приходит от камеры; «—» — картинка скрыта, «выкл» — приложение камеру не берёт">FPS<strong data-metric="fps">0.00</strong></span>
      <span>Кадры<strong data-metric="images">0</strong></span>
      <span title="Поток JPEG в браузер, не битрейт камеры">Мбит/с ↗<strong data-metric="bandwidth">0.0</strong></span>
      <span>Разрешение<strong data-metric="resolution">0 × 0</strong></span>
      <span>Ошибки<strong data-metric="errors">0</strong></span>
      <span>Фото<strong data-metric="photo_count">0</strong></span>
      <span>Видео<strong data-metric="video_time">—</strong></span>
      <div class="multi-tile__rec">
        <span class="rec-icon" data-rec-light title="Подсветка">${LIGHT_SVG}</span>
        <span class="rec-icon" data-rec-zoom title="Зум">${ZOOM_SVG}</span>
        <span class="rec-icon" data-rec-photo title="Сохранение фото">${PHOTO_SVG}</span>
        <span class="rec-icon" data-rec-video title="Запись видео">${VIDEO_SVG}</span>
      </div>
    </div>
  `;

  const idx = () => Number(el.dataset.tile);

  el.addEventListener('click', () => setFocus(idx()));
  el.addEventListener('dragover', (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    el.classList.add('is-drop');
  });
  el.addEventListener('dragleave', () => el.classList.remove('is-drop'));
  el.addEventListener('drop', (event) => {
    event.preventDefault();
    el.classList.remove('is-drop');
    const from = event.dataTransfer.getData('text/x-tile');
    if (from !== '') { wallSwap(Number(from), idx()); return; }
    const serial = event.dataTransfer.getData('text/plain');
    if (serial) assignSource(idx(), serial);
  });
  el.querySelector('[data-tile-grip]').addEventListener('dragstart', (event) => {
    event.dataTransfer.setData('text/x-tile', String(idx()));
    event.dataTransfer.setDragImage(el, 20, 20);
  });
  el.querySelector('[data-tile-wide]').addEventListener('click', (event) => { event.stopPropagation(); wallExpand(idx()); });
  el.querySelector('[data-tile-loupe]').addEventListener('click', (event) => { event.stopPropagation(); wallOpenOver(idx()); });
  const slider = el.querySelector('[data-tile-mode]');
  slider.addEventListener('click', (event) => {
    event.stopPropagation();
    const m = event.target.closest('[data-m]')?.dataset.m;
    if (m) { setFocus(idx()); wallSetMode(idx(), m); }
  });
  el.addEventListener('mouseenter', () => wallSlide(slider));
  el.querySelector('[data-tile-frame]').addEventListener('load', () => drawMotionTile(idx()));
  el.querySelector('[data-tile-screen]').addEventListener('dblclick', (event) => {
    if (!event.defaultPrevented && !WALL.over && !event.target.closest('button') && state.tiles[idx()]?.serial) wallOpenOver(idx());
  });

  const select = el.querySelector('[data-tile-serial]');
  select.addEventListener('change', () => assignSource(idx(), select.value || null));
  select.addEventListener('click', (event) => event.stopPropagation());

  // зум областью (рамкой) в ячейке
  const regionBtn = el.querySelector('[data-tile-region]');
  regionBtn.addEventListener('click', (event) => {
    event.stopPropagation();
    setFocus(idx());
    onTileRegionClick(idx());
  });
  // «разметка»: спрятать рисунок КЗ (окружности, палки, подписи, Δ), чтобы посмотреть на чистую картинку
  el.querySelector('[data-tile-mask]').addEventListener('click', (event) => {
    event.stopPropagation();
    setFocus(idx());
    const t = state.tiles[idx()];
    if (!t) return;
    t.markupOff = !t.markupOff;
    drawMotionTile(idx());
  });
  // снимок уровня из ленты слева показан вместо живой картинки — кнопка возвращает поток (15-level.js)
  el.querySelector('[data-tile-lvback]').addEventListener('click', (event) => {
    event.stopPropagation();
    lvTileLive(idx());
  });
  // переключатель «Камера | КЗ» под значком КЗ: КЗ — снимки с разметкой (последний), Камера — живой поток (15-level.js)
  el.querySelector('[data-tile-viewseg]').addEventListener('click', (event) => {
    event.stopPropagation();
    const b = event.target.closest('[data-view]');
    if (!b) return;
    setFocus(idx());
    if (b.dataset.view === 'kz') lvTileShowLast(idx()); else lvTileLive(idx());
  });
  el.querySelector('[data-tile-shot]').addEventListener('load', () => drawMotionTile(idx()));
  const marquee = el.querySelector('[data-tile-marquee]');
  marquee.addEventListener('mousedown', (event) => {
    const tile = state.tiles[idx()];
    if (!tile || !tile.regionMode) return;
    event.preventDefault();
    event.stopPropagation();
    const p = tileLayerXY(marquee, event);
    tileDrag = { index: idx(), x0: p.x, y0: p.y, x1: p.x, y1: p.y };
    updateTileMarqueeBox();
  });

  return el;
}

function renderGrid() {
  const grid = document.getElementById('multiGrid');
  if (!grid) return;

  // у живых ячеек DOM (и их <img> с потоком) сохраняем — создаём только новым
  state.tiles.forEach((tile) => {
    if (!tile.el) tile.el = createTileEl();
  });
  state.tiles.forEach((tile, index) => { tile.el.dataset.tile = String(index); });
  wallPlace(grid);

  refreshTileSelects();
  renderAllTiles();
  highlightFocus();
  wallPaint();
}

function refreshTileSelects() {
  state.tiles.forEach((tile, index) => {
    const el = getTileEl(index);
    if (!el) return;
    const select = el.querySelector('[data-tile-serial]');
    if (!select) return;

    const options = ['<option value="">— камера —</option>'].concat(
      state.cameras.map((cam) =>
        `<option value="${escapeHtml(cam.serial)}">${escapeHtml(cam.label)}</option>`          // тип камеры виден в «Источниках»
      )
    );
    select.innerHTML = options.join('');
    select.value = tile.serial || '';
    const cam = wallSource(tile);
    select.title = cam ? [cam.label, cam.model].filter(Boolean).join(' · ') : 'Камера в ячейке';
  });
}

function renderTile(index) {
  const tile = state.tiles[index];
  const el = getTileEl(index);
  if (!tile || !el) return;

  const source = tile.serial ? getSource(tile.serial) : null;
  const badge = el.querySelector('[data-tile-badge]');
  const placeholder = el.querySelector('[data-tile-placeholder]');
  const frame = el.querySelector('[data-tile-frame]');
  const select = el.querySelector('[data-tile-serial]');

  if (select) select.value = tile.serial || '';
  // скрытая ячейка кадров в браузер не получает — «нет кадров» для неё не тревога
  const stalled = tile.connected && !tile.hidden && tile.live === false;
  if (badge) {
    // «переподключение…» приоритетнее «нет кадров»: это не зависшая камера,
    // а идущее восстановление связи (бэкенд сам переоткрывает поток)
    // состояние — цветной точкой, словами в подсказке: шапка не должна закрывать картинку
    const view = wallMode(tile);
    const [state_, text] = view === 'shot' ? ['shot', 'картинка раз в 5 с'] : view === 'off' ? ['off', 'только анализ'] : tile.connected
      ? (tile.reconnecting ? ['bad', 'переподключение…'] : (stalled ? ['bad', 'нет кадров'] : ['live', 'в эфире']))
      : (source ? ['idle', tile.stopped ? 'отключена' : 'готова'] : ['', '']);
    badge.dataset.state = state_;
    badge.title = text;
    badge.setAttribute('aria-label', text);
  }

  el.classList.toggle('is-live', tile.connected && !stalled);
  el.classList.toggle('is-stalled', stalled);
  el.classList.toggle('is-empty', !source);

  const recPhoto = el.querySelector('[data-rec-photo]');
  const recVideo = el.querySelector('[data-rec-video]');
  if (recPhoto) {
    recPhoto.classList.toggle('is-active', !!tile.photo);
    // фото включено, но файлы не пишутся — значок краснеет, причина в подсказке
    const bad = !!tile.photo && tile.photoHealth === 'stalled';
    recPhoto.classList.toggle('is-error', bad);
    recPhoto.title = bad ? `Фото не пишется: ${tile.photoError || 'причина неизвестна'}` : 'Сохранение фото';
  }
  if (recVideo) recVideo.classList.toggle('is-active', !!tile.video);

  // индикаторы подсветки и зума (только для RTSP-камеры в эфире)
  const isRtsp = source && source.kind === 'rtsp';
  const recLight = el.querySelector('[data-rec-light]');
  const recZoom = el.querySelector('[data-rec-zoom]');
  const zoomOn = isRtsp && Number(tile.zoomFactor) > 1;
  if (recLight) recLight.classList.toggle('is-active', isRtsp && !!tile.light && tile.connected);
  if (recZoom) recZoom.classList.toggle('is-active', zoomOn && tile.connected);

  if (!tile.connected) { tile.hidden = false; tile.markupOff = false; }
  const mode = wallMode(tile);
  if (placeholder && mode !== 'off') {
    placeholder.dataset.tone = tile.stopped && source ? 'bad' : 'wait';
    delete placeholder.dataset.detail;
  }
  if (mode === 'live') {
    if (placeholder) placeholder.classList.add('hidden');
    if (frame) frame.classList.remove('hidden');
  } else if (mode === 'shot' && tile.previewUrl && tile.previewSerial === tile.serial) {
    if (frame) { if (frame.getAttribute('src') !== tile.previewUrl) frame.src = tile.previewUrl; frame.classList.remove('hidden'); }
    if (placeholder) placeholder.classList.add('hidden');
    tile.regionMode = false;
  } else {
    if (frame) { frame.classList.add('hidden'); if (frame.getAttribute('src')) frame.src = ''; }
    if (placeholder) {
      if (mode !== 'off') placeholder.textContent = mode === 'shot' ? 'ЖДУ КАДР…' : source && tile.stopped ? 'ОТКЛЮЧЕНА' : !source ? 'НЕТ КАМЕРЫ' : 'НЕТ ДАННЫХ';
      placeholder.classList.remove('hidden');
    }
    tile.regionMode = false;
  }
  el.dataset.mode = mode || '';
  el.classList.toggle('is-view-hidden', !!tile.hidden);

  applyTileRegionUI(index); // кнопка «зум областью» и слой рамки
  if (typeof drawMotionTile === 'function') drawMotionTile(index); // скрытая картинка: зоны КЗ остаются на чёрном экране
}

function renderAllTiles() {
  state.tiles.forEach((_, index) => renderTile(index));
}

// ---------- назначение источника на ячейку ----------
function assignSource(index, serial) {
  serial = serial || null;
  const source = serial ? getSource(serial) : null;

  if (source) {
    state.tiles.forEach((tile, i) => {
      if (i !== index && tile.serial === serial) {
        if (tile.connected) stopStream(serial, tile.kind);
        tile.serial = null; tile.kind = null;
        tile.connected = false; tile.photo = false; tile.video = false;
        renderTile(i);
      }
    });
  }

  const tile = state.tiles[index];
  if (tile.serial && tile.serial !== serial && tile.connected) {
    stopStream(tile.serial, tile.kind);
    tile.connected = false; tile.photo = false; tile.video = false;
  }

  if (tile.serial !== serial) { wallDropPreview(tile); tile.view = (serial && WALL.modes[serial]) || null; tile.stopped = false; }
  tile.serial = serial;
  tile.kind = source ? source.kind : null;
  wallRender();
  setFocus(index);
  log.info('Камера назначена на ячейку', { tile: index, serial });
  saveMultiLayoutSoon();
}

// ---------- фокус ----------
function setFocus(index) {
  state.focused = index;
  highlightFocus();
  updateToolbar();
  if (AS.ready) saveView({ focus: index });   // во время восстановления фокус прыгает по ячейкам — это не выбор человека
}

function highlightFocus() {
  document.querySelectorAll('.multi-tile').forEach((el) => {
    el.classList.toggle('is-focused', Number(el.dataset.tile) === state.focused);
  });
}

