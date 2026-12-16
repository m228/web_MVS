function initCameraPage() {
  const form = document.getElementById('settingsForm');
  const serialElement = document.getElementById('cameraSerial');
  const cameraFrame = document.getElementById('cameraFrame');
  const cameraPlaceholder = document.getElementById('cameraPlaceholder');

  const metricFps = document.getElementById('metricFps');
  const metricImageNumber = document.getElementById('metricImageNumber');
  const metricBandwidth = document.getElementById('metricBandwidth');
  const metricResolution = document.getElementById('metricResolution');
  const metricErrors = document.getElementById('metricErrors');
  const metricPhotoCount = document.getElementById('metricPhotoCount');
  const metricVideoTime = document.getElementById('metricVideoTime');

  const configCard = document.getElementById('configCard');
  const configInfoBtn = document.getElementById('configInfoBtn');
  const configList = document.getElementById('configList');
  const configEmpty = document.getElementById('configEmpty');

  const params = new URLSearchParams(window.location.search);
  const serialNumber = params.get('serial_number');
  const interfaceId = params.get('interface_id') || '';
  const deviceHandle = params.get('device_handle') || '';

  const buttons = {
    start: document.getElementById('startBtn'),
    apply: document.getElementById('applyBtn'),
    stop: document.getElementById('stopBtn'),
    force_stop: document.getElementById('forceStopBtn'),
    photo: document.getElementById('photoBtn'),
    video: document.getElementById('videoBtn'),
    network_settings: document.getElementById('networkSettingsBtn'),
  };

  const photoCard = document.getElementById('photoCard');
  const photoOnBtn = document.getElementById('photoOn');
  const photoOffBtn = document.getElementById('photoOff');
  const photoIndicator = document.getElementById('photoIndicator');

  const videoCard = document.getElementById('videoCard');
  const videoOnBtn = document.getElementById('videoOn');
  const videoOffBtn = document.getElementById('videoOff');
  const videoIndicator = document.getElementById('videoIndicator');

  if (
    !form ||
    !serialElement ||
    !cameraFrame ||
    !cameraPlaceholder ||
    !buttons.start ||
    !buttons.apply ||
    !buttons.stop
  ) {
    window.AppLog?.error('camera', 'Не найдены обязательные элементы страницы камеры');
    return;
  }

  let isChange = false;
  let isConnected = false;
  let resumeStream = false;
  window.addEventListener('mvs-before-refresh', () => {
    if (resumeStream && serialNumber) {
      try { sessionStorage.setItem('mvsCameraResume', serialNumber); } catch (e) { /* хранилище отключено */ }
    }
  });
  let isLoading = false;
  let isSavePhoto = false;
  let isSaveVideo = false;
  let isStoppingStream = false;
  let statusTimer = null;
  let activeSliderWrap = null;
  let isLeavingPage = false;
  let forceStopTimer = null;
  let waitingSoftStop = false;
  let metricsTimer = null;
  let streamErrorHandled = false;
  // сторож подключения: если первый кадр не пришёл за это время — авто-откат,
  // чтобы UI не завис на «Подключить» (камера могла быть занята/недоступна)
  let connectTimer = null;
  const CONNECT_TIMEOUT_MS = 10000;
  // лимиты камеры (ширина/высота/смещения + шаг и предел сенсора) — нужны для ROI
  let cameraLimits = null;


  const photoPopup = UIHelpers.createPopupController(photoCard, buttons.photo);
  const videoPopup = UIHelpers.createPopupController(videoCard, buttons.video);
  const configPopup = UIHelpers.createPopupController(configCard, configInfoBtn);

  serialElement.textContent = serialNumber ? serialNumber : 'не выбран';
  if (interfaceId && serialElement.parentElement) {
    const ifaceLine = document.createElement('div');
    ifaceLine.className = 'status-code';
    ifaceLine.style.marginTop = '6px';
    ifaceLine.textContent = 'Интерфейс: ' + interfaceId;
    serialElement.parentElement.insertAdjacentElement('afterend', ifaceLine);
  }

  const log = {
    info: (message, payload) => window.AppLog?.info('camera', message, payload),
    success: (message, payload) => window.AppLog?.success('camera', message, payload),
    warn: (message, payload) => window.AppLog?.warn('camera', message, payload),
    error: (message, payload) => window.AppLog?.error('camera', message, payload),
    debug: (message, payload) => window.AppLog?.debug('camera', message, payload),
  };

  log.info('Страница камеры открыта', { serialNumber });

  function refreshModeUI() {
    updateModeIndicators();
    updateSaveButtonsState();
  }

  function setSaveState({ photo = isSavePhoto, video = isSaveVideo } = {}) {
    const prevPhoto = isSavePhoto;
    const prevVideo = isSaveVideo;

    isSavePhoto = photo;
    isSaveVideo = video;

    if (prevPhoto !== isSavePhoto) {
      log.info(isSavePhoto ? 'Сохранение фото включено' : 'Сохранение фото выключено');
    }

    if (prevVideo !== isSaveVideo) {
      log.info(isSaveVideo ? 'Сохранение видео включено' : 'Сохранение видео выключено');
    }

    refreshModeUI();
  }

  function setApplyVisualState() {
    const applyBtn = buttons.apply;
    if (!applyBtn) return;

    applyBtn.disabled = !isConnected || !isChange;
    applyBtn.classList.toggle('grey-btn', !isConnected || !isChange);

    // выделять ROI можно только по живому кадру (элемент берём через DOM:
    // функция вызывается и до инициализации const-ссылок ниже)
    const roiSelectBtn = document.getElementById('roiBtn');
    if (roiSelectBtn) {
      roiSelectBtn.disabled = !isConnected;
      roiSelectBtn.classList.toggle('grey-btn', !isConnected);
    }
  }

  function applyState(state) {
    for (const [name, config] of Object.entries(state)) {
      const button = buttons[name];
      if (!button) continue;

      button.classList.toggle('hidden', config.hidden ?? false);
      button.disabled = config.disabled ?? false;
    }

    setApplyVisualState();
  }

  function updateToolbarState() {
    const state = {
      start: { hidden: true, disabled: true },
      apply: { hidden: true, disabled: true },
      stop: { hidden: true, disabled: true },
      photo: { hidden: true, disabled: true },
      video: { hidden: true, disabled: true },
      network_settings: { hidden: false, disabled: !serialNumber },
    };

    if (!serialNumber) {
      state.start = { hidden: false, disabled: false };
      state.apply = { hidden: false, disabled: true };
      state.stop = { hidden: false, disabled: true };
      state.photo = { hidden: false, disabled: false };
      state.video = { hidden: false, disabled: false };
      applyState(state);
      return;
    }

    if (isLoading) {
      state.start = { hidden: false, disabled: true };
      // во время подключения показываем «Стоп» как отмену — чтобы не зависнуть
      state.stop = { hidden: false, disabled: false };
      state.network_settings = { hidden: false, disabled: true };
      applyState(state);
      return;
    }

    if (!isConnected) {
      state.start = { hidden: false, disabled: false };
      applyState(state);
      return;
    }

    state.apply = { hidden: false, disabled: !isChange };
    state.stop = { hidden: false, disabled: false };
    state.photo = { hidden: false, disabled: false };
    state.video = { hidden: false, disabled: false };

    applyState(state);
  }

  function showNoVideo() {
    cameraFrame.classList.remove('visible');
    cameraPlaceholder.classList.remove('hidden');
  }

  function showVideo() {
    cameraFrame.classList.add('visible');
    cameraPlaceholder.classList.add('hidden');
  }

  function updateModeIndicators() {
    if (photoIndicator) {
      photoIndicator.classList.toggle('hidden', !isSavePhoto);
    }

    if (videoIndicator) {
      videoIndicator.classList.toggle('hidden', !isSaveVideo);
    }
  }

  function updateSaveButtonsState() {
    if (photoOnBtn) photoOnBtn.disabled = isSavePhoto;
    if (photoOffBtn) photoOffBtn.disabled = !isSavePhoto;
    if (videoOnBtn) videoOnBtn.disabled = isSaveVideo;
    if (videoOffBtn) videoOffBtn.disabled = !isSaveVideo;
  }

  function markDirty() {
    if (!isConnected) return;

    if (!isChange) {
      log.debug('Параметры камеры изменены пользователем');
    }

    isChange = true;
    updateToolbarState();
  }

  function updateMetricsUI(data) {
    if (metricFps) metricFps.textContent = `${Number(data.fps ?? 0).toFixed(2)} fps`;
    if (metricImageNumber) metricImageNumber.textContent = data.image_number ?? 0;
    if (metricBandwidth) metricBandwidth.textContent = `${Number(data.bandwidth_mbps ?? 0).toFixed(1)} Mbps`;
    if (metricResolution) metricResolution.textContent = `${data.width ?? 0} × ${data.height ?? 0}`;
    if (metricErrors) metricErrors.textContent = data.errors ?? 0;
  }

  function resetMetricsUI() {
    updateMetricsUI({
      fps: 0,
      image_number: 0,
      bandwidth_mbps: 0,
      width: 0,
      height: 0,
      errors: 0,
    });
    if (metricPhotoCount) metricPhotoCount.textContent = '0';
    if (metricVideoTime) metricVideoTime.textContent = '—';
  }

  function stopMetricsPolling() {
    if (metricsTimer) {
      clearInterval(metricsTimer);
      metricsTimer = null;
    }
  }

  function startMetricsPolling() {
    stopMetricsPolling();
    metricsTimer = setInterval(syncMetrics, 1000);
  }

  async function syncMetrics() {
    if (!isConnected) return;

    const data = await CameraApi.getMetrics(serialNumber);
    if (!data) return;

    updateMetricsUI(data);
  }

  function resetCameraUI() {
    isConnected = false;
    isChange = false;
    isLoading = false;
    isStoppingStream = true;
    waitingSoftStop = false;

    setSaveState({ photo: false, video: false });

    cameraFrame.src = '';
    showNoVideo();

    photoPopup.close();
    videoPopup.close();
    configPopup.close();
    removeActiveSlider();
    // выделение ROI без кадра бессмысленно — выходим из режима
    if (typeof setRoiMode === 'function') setRoiMode(false);

    updateToolbarState();
    stopMetricsPolling();
    resetMetricsUI();
  }

  function setFieldValue(name, value) {
    if (value === undefined || value === null) return;

    const field = form.querySelector(`[name="${name}"]`);
    if (field) {
      field.value = value;
    }
  }

  function setFieldLimits(name, config) {
    if (!config) return;

    const field = form.querySelector(`[name="${name}"]`);
    if (!field) return;

    if (config.min !== undefined && config.min !== null) {
      field.min = config.min;
    }

    if (config.max !== undefined && config.max !== null) {
      field.max = config.max;
    }

    if (config.step !== undefined && config.step !== null) {
      field.step = config.step;
    }
  }

  function setText(id, value) {
    if (value === undefined || value === null) return;

    const el = document.getElementById(id);
    if (el) {
      el.textContent = value;
    }
  }

  function fillSelectOptions(name, config) {
    if (!config) return;

    const select = form.querySelector(`[name="${name}"]`);
    if (!select) return;

    select.innerHTML = '';

    if (Array.isArray(config.options)) {
      for (const optionValue of config.options) {
        const option = document.createElement('option');
        option.value = optionValue;
        option.textContent = optionValue;

        if (optionValue === config.value) {
          option.selected = true;
        }

        select.appendChild(option);
      }
    } else if (config.value !== undefined && config.value !== null) {
      const option = document.createElement('option');
      option.value = config.value;
      option.textContent = config.value;
      option.selected = true;
      select.appendChild(option);
    }
  }

  async function loadDataLimitToForm() {
    if (!serialNumber) return;

    log.info('Загрузка ограничений камеры', { serialNumber });

    const data = await CameraApi.getDataLimit(serialNumber);
    if (!data) {
      log.debug('data_limit пока недоступен (камера не подключалась)', { serialNumber });
      return;
    }

    // держим лимиты под рукой: по ним ROI мышкой округляет значения под шаг камеры
    cameraLimits = data;

    log.debug('Ограничения камеры загружены', data);

    setFieldValue('width', data.width?.value);
    setFieldValue('height', data.height?.value);
    setFieldValue('exposure_time', data.exposure_time?.value);

    setFieldLimits('width', data.width);
    setFieldLimits('height', data.height);
    setFieldLimits('offset_x', data.offset_x);
    setFieldLimits('offset_y', data.offset_y);
    setFieldLimits('exposure_time', data.exposure_time);

    fillSelectOptions('exposure_auto', data.exposure_auto);
    fillSelectOptions('pixel_format', data.pixel_format);

    setText('WidthMin', data.width?.min);
    setText('WidthMax', data.width?.max);

    setText('HeightMin', data.height?.min);
    setText('HeightMax', data.height?.max);

    setText('ExposureMin', data.exposure_time?.min);
    setText('ExposureMax', data.exposure_time?.max);

    // лимиты пришли — теперь видно, обрезан ли кадр (подсветка кнопки ROI)
    updateRoiBtn();
  }

  function buildQueryFromForm() {
    const formData = new FormData(form);
    const query = new URLSearchParams();

    query.set('serial_number', serialNumber);
    if (interfaceId) query.set('interface_id', interfaceId);
    if (deviceHandle) query.set('device_handle', deviceHandle);

    const fields = [
      ['width', 'width'],
      ['height', 'height'],
      ['offset_x', 'offset_x'],
      ['offset_y', 'offset_y'],
      ['fps', 'fps'],
      ['exposure_auto', 'exposure_auto'],
      ['exposure_time', 'exposure_time'],
      ['pixel_format', 'pixel_format'],
    ];

    for (const [formName, queryName] of fields) {
      const value = formData.get(formName);
      if (value !== '') {
        query.set(queryName, value);
      }
    }

    return query;
  }

  // ---------- ROI мышкой (аппаратная область интереса камеры) ----------
  // Отличие от «зума» RTSP: там мы кропаем картинку у себя, здесь камера физически
  // отдаёт меньше пикселей (Width/Height/OffsetX/OffsetY) — растёт fps и падают потери.
  // ROI на лету не меняется, поэтому после выделения поток перезапускается сам
  // (как по кнопке «Применить») — пользователю достаточно одной кнопки «ROI»:
  // клик — выделение, повторный клик (когда кадр уже обрезан) — полный кадр.

  const roiBtn = document.getElementById('roiBtn');
  const roiLayer = document.getElementById('roiMarqueeLayer');
  const roiBox = document.getElementById('roiMarqueeBox');
  let roiMode = false;
  let roiDrag = null;

  function setRoiMode(on) {
    roiMode = !!on && isConnected;
    if (roiLayer) roiLayer.hidden = !roiMode;
    if (roiBox) roiBox.hidden = true;
    if (!roiMode) roiDrag = null;
    updateRoiBtn();
  }

  // кадр обрезан, если размер меньше сенсора или есть смещение
  function isRoiCropped() {
    const sensor = sensorSize();
    if (!sensor.width || !sensor.height) return false;
    return formNumber('width') < sensor.width
      || formNumber('height') < sensor.height
      || formNumber('offset_x') > 0
      || formNumber('offset_y') > 0;
  }

  // кнопка горит, пока идёт выделение ИЛИ кадр обрезан (как «зум областью» в RTSP)
  function updateRoiBtn() {
    if (roiBtn) roiBtn.classList.toggle('is-region-active', roiMode || isRoiCropped());
  }

  // видимый прямоугольник кадра внутри <img> (object-fit: contain — по краям поля)
  function displayedFrameRect() {
    const nw = cameraFrame.naturalWidth;
    const nh = cameraFrame.naturalHeight;
    const bw = cameraFrame.clientWidth;
    const bh = cameraFrame.clientHeight;
    if (!nw || !nh || !bw || !bh) return null;

    const nr = nw / nh;
    const br = bw / bh;
    if (nr > br) {
      const dh = bw / nr;
      return { dw: bw, dh, ox: 0, oy: (bh - dh) / 2 };
    }
    const dw = bh * nr;
    return { dw, dh: bh, ox: (bw - dw) / 2, oy: 0 };
  }

  function roiLayerXY(event) {
    const rect = roiLayer.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  }

  function updateRoiBox() {
    if (!roiBox || !roiDrag) return;
    const { x0, y0, x1, y1 } = roiDrag;
    roiBox.hidden = false;
    roiBox.style.left = Math.min(x0, x1) + 'px';
    roiBox.style.top = Math.min(y0, y1) + 'px';
    roiBox.style.width = Math.abs(x1 - x0) + 'px';
    roiBox.style.height = Math.abs(y1 - y0) + 'px';
  }

  // округление под шаг камеры: значение, кратное step и не меньше min
  function snapDown(value, step, min) {
    const s = Number(step) > 0 ? Number(step) : 1;
    const snapped = Math.floor(Number(value) / s) * s;
    return Math.max(Number(min) || 0, snapped);
  }

  // предел сенсора: WidthMax/HeightMax (если камера их отдала), иначе — предел узла
  function sensorSize() {
    const limits = cameraLimits || {};
    return {
      width: Number(limits.sensor?.width_max) || Number(limits.width?.max) || 0,
      height: Number(limits.sensor?.height_max) || Number(limits.height?.max) || 0,
    };
  }

  function formNumber(name) {
    const field = form.querySelector(`[name="${name}"]`);
    return field ? Number(field.value) || 0 : 0;
  }

  // выделенная рамка -> новые Width/Height/OffsetX/OffsetY.
  // ВАЖНО: на экране мы видим ТЕКУЩИЙ ROI, а не весь сенсор, поэтому
  // новое_смещение = текущее_смещение + доля_рамки × текущий_размер.
  function applyRoiSelection() {
    const rect = displayedFrameRect();
    if (!rect || !roiDrag) { setRoiMode(false); return; }

    const { x0, y0, x1, y1 } = roiDrag;
    if (Math.abs(x1 - x0) < 12 || Math.abs(y1 - y0) < 12) { setRoiMode(false); return; }

    const { dw, dh, ox, oy } = rect;
    const clamp01 = (v) => Math.max(0, Math.min(1, v));
    const nx0 = clamp01((Math.min(x0, x1) - ox) / dw);
    const ny0 = clamp01((Math.min(y0, y1) - oy) / dh);
    const nx1 = clamp01((Math.max(x0, x1) - ox) / dw);
    const ny1 = clamp01((Math.max(y0, y1) - oy) / dh);

    // текущий ROI: размер берём из самого кадра (это ровно то, что отдаёт камера),
    // смещение — из полей формы (они синхронны с камерой после «Применить»)
    const curW = cameraFrame.naturalWidth;
    const curH = cameraFrame.naturalHeight;
    const curOx = formNumber('offset_x');
    const curOy = formNumber('offset_y');

    const limits = cameraLimits || {};
    const sensor = sensorSize();

    let width = snapDown((nx1 - nx0) * curW, limits.width?.step, limits.width?.min || 1);
    let height = snapDown((ny1 - ny0) * curH, limits.height?.step, limits.height?.min || 1);
    let offsetX = snapDown(curOx + nx0 * curW, limits.offset_x?.step, 0);
    let offsetY = snapDown(curOy + ny0 * curH, limits.offset_y?.step, 0);

    // не вылезаем за сенсор: сперва подрезаем смещение, затем размер
    if (sensor.width) {
      offsetX = Math.min(offsetX, Math.max(0, sensor.width - width));
      offsetX = snapDown(offsetX, limits.offset_x?.step, 0);
      width = snapDown(Math.min(width, sensor.width - offsetX), limits.width?.step, limits.width?.min || 1);
    }
    if (sensor.height) {
      offsetY = Math.min(offsetY, Math.max(0, sensor.height - height));
      offsetY = snapDown(offsetY, limits.offset_y?.step, 0);
      height = snapDown(Math.min(height, sensor.height - offsetY), limits.height?.step, limits.height?.min || 1);
    }

    setFieldValue('width', width);
    setFieldValue('height', height);
    setFieldValue('offset_x', offsetX);
    setFieldValue('offset_y', offsetY);
    markDirty();
    setRoiMode(false);

    log.success('ROI выделен, перезапускаю поток', { width, height, offsetX, offsetY });
    // ROI задаётся только при старте потока, поэтому применяем сразу — как зум в RTSP:
    // выделил и увидел результат, без второй кнопки
    applySettings();
  }

  // полный кадр сенсора: размер по максимуму, смещения в нули
  function resetRoi() {
    const sensor = sensorSize();
    if (!sensor.width || !sensor.height) {
      log.warn('Лимиты камеры неизвестны — подключитесь к камере, чтобы сбросить ROI');
      return;
    }
    const limits = cameraLimits || {};
    setFieldValue('offset_x', 0);
    setFieldValue('offset_y', 0);
    setFieldValue('width', snapDown(sensor.width, limits.width?.step, limits.width?.min || 1));
    setFieldValue('height', snapDown(sensor.height, limits.height?.step, limits.height?.min || 1));
    markDirty();
    setRoiMode(false);
    log.info('ROI сброшен до полного кадра, перезапускаю поток', sensor);
    applySettings();
  }

  // одна кнопка на всё, как «зум областью» у RTSP: кадр обрезан -> сброс,
  // иначе -> вход/выход из режима выделения
  if (roiBtn) {
    roiBtn.addEventListener('click', () => {
      if (!isConnected) {
        log.warn('ROI доступен только при запущенном потоке');
        return;
      }
      if (isRoiCropped()) resetRoi();
      else setRoiMode(!roiMode);
    });
  }

  if (roiLayer) {
    roiLayer.addEventListener('mousedown', (event) => {
      if (!roiMode) return;
      event.preventDefault();
      const p = roiLayerXY(event);
      roiDrag = { x0: p.x, y0: p.y, x1: p.x, y1: p.y };
      updateRoiBox();
    });
    window.addEventListener('mousemove', (event) => {
      if (!roiDrag) return;
      const p = roiLayerXY(event);
      roiDrag.x1 = p.x;
      roiDrag.y1 = p.y;
      updateRoiBox();
    });
    window.addEventListener('mouseup', () => {
      if (roiDrag) applyRoiSelection();
    });
  }

  function removeActiveSlider() {
    if (activeSliderWrap) {
      activeSliderWrap.remove();
      activeSliderWrap = null;
    }
  }

  function createSliderForInput(input) {
    if (!input) return;

    const min = input.min;
    const max = input.max;
    const step = input.step && input.step !== 'any' ? input.step : '1';

    if (min === '' || max === '') return;

    removeActiveSlider();

    const wrap = document.createElement('div');
    wrap.className = 'input-slider-wrap';

    const slider = document.createElement('input');
    slider.type = 'range';
    slider.min = min;
    slider.max = max;
    slider.step = step;
    slider.value = input.value || min;
    slider.className = 'input-slider';

    slider.addEventListener('input', () => {
      input.value = slider.value;
      markDirty();
    });

    input.addEventListener('input', () => {
      slider.value = input.value;
    });

    wrap.appendChild(slider);
    input.insertAdjacentElement('afterend', wrap);
    activeSliderWrap = wrap;
  }

  function initFieldSliders() {
    const sliderFields = [
      form.querySelector('[name="width"]'),
      form.querySelector('[name="height"]'),
      form.querySelector('[name="exposure_time"]'),
    ].filter(Boolean);

    sliderFields.forEach((field) => {
      field.addEventListener('focus', () => {
        createSliderForInput(field);
      });
    });
  }

  function stopStatusPolling() {
    if (statusTimer) {
      clearInterval(statusTimer);
      statusTimer = null;
    }
  }

  function startStatusPolling() {
    stopStatusPolling();
    statusTimer = setInterval(syncVideoPhotoStatus, 1000);
  }

  async function syncVideoPhotoStatus() {
    if (!isConnected) return;

    const data = await CameraApi.getVideoPhotoStatus(serialNumber);
    if (!data) return;

    setSaveState({
      video: Number(data.video) === 1,
      photo: !!data.photo,
    });

    if (metricPhotoCount) metricPhotoCount.textContent = data.photo_count ?? 0;
    if (metricVideoTime) {
      metricVideoTime.textContent = Number(data.video) === 1
        ? formatDuration(data.video_elapsed)
        : '—';
    }
  }

  // секунды -> «M:SS» (или «H:MM:SS» если больше часа)
  // formatDuration / showSavePath вынесены в ui.js (общие для camera/multi/rtsp)

  function startStream() {
    const query = buildQueryFromForm();

    log.info('Старт потока', Object.fromEntries(query.entries()));

    isStoppingStream = false;
    streamErrorHandled = false;
    isLoading = true;
    updateToolbarState();
    cameraFrame.src = '/api/camera/stream?' + query.toString();

    // сторож: не пришёл первый кадр за CONNECT_TIMEOUT_MS -> откат, чтобы не зависнуть
    clearConnectTimer();
    connectTimer = setTimeout(() => {
      if (isLoading && !isConnected) {
        log.warn('Первый кадр не пришёл за 10 c — откат подключения');
        cancelConnect();
      }
    }, CONNECT_TIMEOUT_MS);
  }

  function clearConnectTimer() {
    if (connectTimer) {
      clearTimeout(connectTimer);
      connectTimer = null;
    }
  }

  // отмена/откат зависшего подключения: гасим поток на сервере и сбрасываем UI
  async function cancelConnect() {
    clearConnectTimer();
    isStoppingStream = true;
    streamErrorHandled = true;
    cameraFrame.src = '';
    try { await stopStreamForce(); } catch (e) { /* сервер мог ещё не открыть поток */ }
    isLoading = false;
    isConnected = false;
    resetCameraUI();
    log.info('Подключение отменено, можно попробовать снова');
  }

  async function stopStreamOnly() {
    return await CameraApi.closeStream(serialNumber);
  }

  async function stopStreamForce() {
    return await CameraApi.closeStreamForce(serialNumber);
  }

  function showForceStopButton() {
    if (buttons.force_stop) {
      buttons.force_stop.classList.remove('hidden');
      buttons.force_stop.disabled = false;
    }
  }

  function hideForceStopButton() {
    if (buttons.force_stop) {
      buttons.force_stop.classList.add('hidden');
      buttons.force_stop.disabled = true;
    }
  }

  function clearForceStopTimer() {
    if (forceStopTimer) {
      clearTimeout(forceStopTimer);
      forceStopTimer = null;
    }
  }

  async function waitSoftStopResult() {
    const timeoutMs = 3000;
    const intervalMs = 200;
    const startedAt = Date.now();

    while (Date.now() - startedAt < timeoutMs) {
      const state = await CameraApi.getStreamState(serialNumber);

      if (state?.closed === true) {
        waitingSoftStop = false;
        hideForceStopButton();
        clearForceStopTimer();
        resetCameraUI();
        return true;
      }

      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }

    showForceStopButton();
    return false;
  }

  async function connectCamera() {
    log.info('Нажата кнопка "Подключить"');

    if (!serialNumber) {
      log.warn('Подключение отменено: камера не выбрана');
      alert('Камера не выбрана');
      return;
    }

    isConnected = false;
    isChange = false;
    startStream();
  }

  async function waitUntilStreamClosed(timeoutMs = 4000, intervalMs = 150) {
    const startedAt = Date.now();

    while (Date.now() - startedAt < timeoutMs) {
      const state = await CameraApi.getStreamState(serialNumber);

      if (state?.closed === true) {
        return true;
      }

      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }

    return false;
  }

  async function applySettings() {
    if (!serialNumber || !isConnected || !isChange) return;

    log.info('Применение новых настроек', Object.fromEntries(buildQueryFromForm().entries()));

    isConnected = false;
    isLoading = true;
    isStoppingStream = true;
    updateToolbarState();
    stopStatusPolling();

    await stopStreamOnly();

    const closed = await waitUntilStreamClosed();

    if (!closed) {
      log.warn('Поток не успел корректно закрыться перед применением настроек');
      isLoading = false;
      alert('Предыдущий поток не успел корректно закрыться');
      updateToolbarState();
      return;
    }

    cameraFrame.src = '';
    showNoVideo();
    startStream();
  }

  async function stopCamera() {
    resumeStream = false;
    // если ещё идёт подключение (кадр не пришёл) — это отмена, а не мягкая остановка
    if (isLoading && !isConnected) {
      log.info('Отмена подключения по кнопке');
      await cancelConnect();
      return;
    }

    log.info('Запрошена мягкая остановка потока');

    stopStatusPolling();
    hideForceStopButton();
    clearForceStopTimer();

    waitingSoftStop = true;
    isStoppingStream = true;

    const result = await stopStreamOnly();
    if (!result) {
      log.warn('Сервер не подтвердил мягкую остановку потока');
      waitingSoftStop = false;
      return;
    }

    forceStopTimer = setTimeout(() => {
      if (waitingSoftStop) {
        log.warn('Мягкая остановка зависла, показываю кнопку принудительной остановки');
        showForceStopButton();
      }
    }, 3000);

    const closed = await waitSoftStopResult();

    if (closed) {
      log.success('Поток остановлен мягко');
      updateToolbarState();
    }
  }

  async function forceStopCamera() {
    resumeStream = false;
    log.warn('Запрошена принудительная остановка потока');

    clearForceStopTimer();
    waitingSoftStop = false;
    isStoppingStream = true;

    await stopStreamForce();

    hideForceStopButton();
    resetCameraUI();
    updateToolbarState();
  }

  function openPhotoPopup() {
    photoPopup.toggle();
  }

  function openVideoPopup() {
    videoPopup.toggle();
  }

  // подписи и порядок строк текущего конфига
  const CONFIG_ROWS = [
    ['width', 'Ширина'],
    ['height', 'Высота'],
    ['offset_x', 'Смещение X'],
    ['offset_y', 'Смещение Y'],
    ['fps', 'FPS'],
    ['exposure_auto', 'Автоэкспозиция'],
    ['exposure_time', 'Время экспозиции, мкс'],
    ['pixel_format', 'Формат пикселей'],
  ];

  async function renderCurrentConfig() {
    if (!configList) return;
    const cfg = await CameraApi.getCurrentConfig(serialNumber);
    const hasData = cfg && Object.keys(cfg).length > 0;

    if (configEmpty) configEmpty.hidden = hasData;
    configList.innerHTML = '';
    if (!hasData) return;

    CONFIG_ROWS.forEach(([key, label]) => {
      if (cfg[key] === undefined || cfg[key] === null) return;
      const row = document.createElement('div');
      row.className = 'info-row';
      // значение приходит с бэкенда (GenICam nodemap) — вставляем через textContent,
      // а не innerHTML, чтобы исключить XSS при неожиданном содержимом
      const dt = document.createElement('dt');
      dt.className = 'info-row__label';
      dt.textContent = label;
      const dd = document.createElement('dd');
      dd.className = 'info-row__value';
      dd.textContent = String(cfg[key]);
      row.append(dt, dd);
      configList.appendChild(row);
    });
  }

  async function openConfigPopup() {
    configPopup.toggle();
    if (configPopup.isOpen()) await renderCurrentConfig();
  }

  // прочитать имя проекта из поля; пустое -> предупреждение и null (имя обязательно)
  function readProjectName(inputName) {
    const el = document.querySelector(`input[name="${inputName}"]`);
    const value = el ? el.value.trim() : '';
    if (!value) {
      log.warn('Не указано имя проекта');
      alert('Укажите имя проекта');
      return null;
    }
    return value;
  }

  // выставить число + единицу (сек/мин) по значению в секундах: минуты только если
  // есть селектор единиц (у фото на этой странице его нет — значение в секундах)
  function setIntervalField(inputName, unitName, seconds) {
    if (seconds == null || seconds === '') return;
    const input = document.querySelector(`input[name="${inputName}"]`);
    if (!input) return;
    let value = Number(seconds);
    const unitSel = unitName ? document.querySelector(`select[name="${unitName}"]`) : null;
    if (unitSel && value >= 60 && value % 60 === 0) {
      value = value / 60;
      unitSel.value = 'minutes';
    } else if (unitSel) {
      unitSel.value = 'seconds';
    }
    input.value = value;
  }

  // подтянуть сохранённые настройки (имя проекта + интервал/длительность) в модалки
  async function prefillSaveSettings() {
    if (!serialNumber) return;
    const s = await CameraApi.getSaveSettings(serialNumber);
    if (!s || s.error) return;
    const setVal = (name, val) => {
      const el = document.querySelector(`input[name="${name}"]`);
      if (el && val != null && val !== '') el.value = val;
    };
    setVal('photo_project', s.photo_project);
    setVal('video_project', s.video_project);
    setIntervalField('photo_interval', null, s.photo_interval);
    setIntervalField('video_duration', 'video_duration_unit', s.video_duration);
    // формат фото (png/jpg) — запоминаем между запусками
    const formatSelect = document.querySelector('select[name="photo_format"]');
    if (formatSelect && s.photo_format) formatSelect.value = s.photo_format;
  }

  // выбранный формат автосохранения фото (png по умолчанию)
  function readPhotoFormat() {
    const el = document.querySelector('select[name="photo_format"]');
    return el ? el.value : 'png';
  }

  // показать путь сохранения (папка + шаблон имени файла) из ответа сервера
  async function startPhotoSaving() {
    if (!isConnected) return;

    const project = readProjectName('photo_project');
    if (project === null) return;

    const interval = UIHelpers.getPositiveNumber(
      'input[name="photo_interval"]',
      'Не выбран интервал сохранения'
    );
    if (interval === null) return;

    const photoFormat = readPhotoFormat();
    log.info('Запуск сохранения фото', { interval, project, photoFormat });

    const data = await CameraApi.startPhotoSaving(serialNumber, interval, project, photoFormat);
    if (!data) {
      log.warn('Сервер не подтвердил запуск сохранения фото');
      return;
    }

    log.success('Сохранение фото включено сервером', data);
    showSavePath('photoSavePath', data);
    await syncVideoPhotoStatus();
  }

  async function stopPhotoSaving() {
    log.info('Отключение сохранения фото');

    const data = await CameraApi.stopPhotoSaving(serialNumber);
    if (!data) {
      log.warn('Сервер не подтвердил отключение сохранения фото');
      return;
    }

    log.success('Сохранение фото выключено сервером', data);
    showSavePath('photoSavePath', null);
    await syncVideoPhotoStatus();
  }

  async function startVideoSaving() {
    if (!isConnected) return;

    const project = readProjectName('video_project');
    if (project === null) return;

    const duration = UIHelpers.getPositiveNumber(
      'input[name="video_duration"]',
      'Не выбрана длительность записи'
    );
    if (duration === null) return;

    const unitSelect = document.querySelector('select[name="video_duration_unit"]');
    const unit = unitSelect ? unitSelect.value : 'minutes';
    const durationInSeconds = unit === 'minutes' ? duration * 60 : duration;

    log.info('Запуск записи видео', {
      duration,
      unit,
      durationInSeconds,
      project,
    });

    const data = await CameraApi.startVideoSaving(serialNumber, durationInSeconds, project);
    if (!data) {
      log.warn('Сервер не подтвердил запуск записи видео');
      return;
    }

    log.success('Запись видео включена сервером', data);
    showSavePath('videoSavePath', data);
    await syncVideoPhotoStatus();
  }

  async function stopVideoSaving() {
    if (!isConnected) return;

    log.info('Отключение записи видео');

    const data = await CameraApi.stopVideoSaving(serialNumber);
    if (!data) {
      log.warn('Сервер не подтвердил отключение записи видео');
      return;
    }

    log.success('Запись видео выключена сервером', data);
    showSavePath('videoSavePath', null);
    await syncVideoPhotoStatus();
  }

  function cleanupCameraPage() {
    stopStatusPolling();
    resetCameraUI();
  }

  function notifyBackendBeforeUnload() {
    if (!serialNumber) return;

    const url = '/api/camera/close_stream?serial_number=' + encodeURIComponent(serialNumber);

    try {
      navigator.sendBeacon(url);
    } catch (error) {
      fetch(url, {
        method: 'GET',
        keepalive: true,
      }).catch(() => {});
    }
  }

  function handlePageLeave() {
    if (isLeavingPage) return;

    log.debug('Пользователь покидает страницу камеры');

    isLeavingPage = true;
    isStoppingStream = true;
    cleanupCameraPage();
    notifyBackendBeforeUnload();
  }

  function openNetworkSettings() {
    if (!serialNumber) {
      log.warn('Открытие сетевых настроек отменено: serial_number отсутствует');
      alert('Не выбран серийный номер камеры');
      return;
    }

    log.info('Переход к сетевым настройкам', { serialNumber });

    const query = new URLSearchParams({
      serial_number: serialNumber,
      open_network_settings: '1',
    });

    window.location.href = '/?' + query.toString();
  }

  const actions = {
    start: connectCamera,
    apply: applySettings,
    stop: stopCamera,
    force_stop: forceStopCamera,
    photo: openPhotoPopup,
    video: openVideoPopup,
    network_settings: openNetworkSettings,
  };

  for (const [name, button] of Object.entries(buttons)) {
    if (!button || !actions[name]) continue;
    button.addEventListener('click', actions[name]);
  }

  if (photoOnBtn) photoOnBtn.addEventListener('click', startPhotoSaving);
  if (photoOffBtn) photoOffBtn.addEventListener('click', stopPhotoSaving);
  if (videoOnBtn) videoOnBtn.addEventListener('click', startVideoSaving);
  if (videoOffBtn) videoOffBtn.addEventListener('click', stopVideoSaving);

  if (configInfoBtn) {
    configInfoBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      openConfigPopup();
    });
  }
  if (configCard) {
    configCard.addEventListener('click', (event) => event.stopPropagation());
  }

  if (photoCard) {
    photoCard.addEventListener('click', (event) => event.stopPropagation());
  }

  if (videoCard) {
    videoCard.addEventListener('click', (event) => event.stopPropagation());
  }

  if (buttons.photo) {
    buttons.photo.addEventListener('click', (event) => event.stopPropagation());
  }

  if (buttons.video) {
    buttons.video.addEventListener('click', (event) => event.stopPropagation());
  }

  document.addEventListener('click', (event) => {
    const clickedInsideForm = event.target.closest('#settingsForm');
    const clickedSlider = event.target.closest('.input-slider-wrap');

    if (!clickedInsideForm && !clickedSlider) {
      removeActiveSlider();
    }
  });

  document.addEventListener('click', (event) => {
    const clickInsidePhoto = photoCard && photoCard.contains(event.target);
    const clickOnPhotoBtn = buttons.photo && buttons.photo.contains(event.target);

    const clickInsideVideo = videoCard && videoCard.contains(event.target);
    const clickOnVideoBtn = buttons.video && buttons.video.contains(event.target);

    if (!clickInsidePhoto && !clickOnPhotoBtn) {
      photoPopup.close();
    }

    if (!clickInsideVideo && !clickOnVideoBtn) {
      videoPopup.close();
    }

    const clickInsideConfig = configCard && configCard.contains(event.target);
    const clickOnConfigBtn = configInfoBtn && configInfoBtn.contains(event.target);
    if (!clickInsideConfig && !clickOnConfigBtn) {
      configPopup.close();
    }
  });

  window.addEventListener('resize', () => {
    if (photoPopup.isOpen()) photoPopup.open();
    if (videoPopup.isOpen()) videoPopup.open();
    if (configPopup.isOpen()) configPopup.open();
  });

  window.addEventListener(
    'scroll',
    () => {
      if (photoPopup.isOpen()) photoPopup.open();
      if (videoPopup.isOpen()) videoPopup.open();
      if (configPopup.isOpen()) configPopup.open();
    },
    true
  );

  const formFields = form.querySelectorAll('input, select');
  formFields.forEach((field) => {
    field.addEventListener('input', markDirty);
    field.addEventListener('change', markDirty);
  });

  cameraFrame.addEventListener('load', () => {
    log.success('Видеопоток успешно загружен');

    isLoading = false;
    isConnected = true;
    resumeStream = true;
    isChange = false;
    waitingSoftStop = false;
    isStoppingStream = false;
    streamErrorHandled = false;
    clearConnectTimer();
    hideForceStopButton();
    clearForceStopTimer();

    showVideo();
    updateToolbarState();
    syncVideoPhotoStatus();
    startStatusPolling();
    syncMetrics();
    startMetricsPolling();

    // подтянуть сохранённые имя проекта / интервал в модалки
    prefillSaveSettings();
    // кадр пришёл — обновим подсветку кнопки ROI под фактический размер
    updateRoiBtn();
  });

  cameraFrame.addEventListener('error', () => {
  clearConnectTimer();
  if (isStoppingStream || waitingSoftStop || streamErrorHandled || !cameraFrame.src) {
    return;
  }

  streamErrorHandled = true;
  log.error('Ошибка загрузки видеопотока');

  stopStatusPolling();
  resetCameraUI();
});

  window.addEventListener('beforeunload', handlePageLeave);
  window.addEventListener('pagehide', handlePageLeave);

  loadDataLimitToForm().then(() => {
    initFieldSliders();
    // авто-старт потока для встроенного видео-режима микроскопа (?cam=video&autostart=1):
    // левое окно микроскопа = только картинка, кнопка «Подключить» живёт в пульте
    const autostart = new URLSearchParams(location.search).get('autostart') === '1';
    let resume = false;
    try {
      resume = sessionStorage.getItem('mvsCameraResume') === serialNumber;
      sessionStorage.removeItem('mvsCameraResume');
    } catch (e) { /* хранилище отключено */ }
    if ((autostart || resume) && serialNumber) connectCamera();
  });

  showNoVideo();
  updateToolbarState();
  refreshModeUI();
}

window.addEventListener('DOMContentLoaded', initCameraPage);