// Страница микроскопа — компьютерное зрение (CV): рассев, оверлей, лента проб, тренд
// Часть бывшего microscope.js (IIFE снят: файлы microscope/01..04 делят общую глобальную область, порядок <script> важен).
"use strict";

  // ================= Компьютерное зрение (CV) =================
  // Вкладка «CV» + переключатель окна камера/распознавание. Данные с /api/cv/*.
  const CV_GROUPS = ["small", "medium", "large", "reject"];
  const CV_SERIES_COLOR = { small: "#1d9e75", medium: "#378add", large: "#ba7517", reject: "#e24b4a", mean: "#7f77dd", median: "#d16fb8", het_avg: "#ff4d94", het_area: "#ffa3c4", sv: "#f2c94c",
    temp: "#ff8a4c", vac: "#4fd1e8", level: "#8aa4c8", current: "#a3d95b", cook_time: "#b9a98f", seed_age: "#ffb347", seed_qty: "#f78fb3", seed_slurry: "#ffa6c9", seed_mu: "#c08be0", fines_avg: "#e8c547", fines_flat: "#ff5c5c",
    fsv0: "#fff0a8", fsv1: "#f5d861", fsv2: "#e8b93c", fsv3: "#c98a1e", fsv4: "#1d9e75", fsv5: "#2bb3a3", fsv6: "#378add", fsv7: "#5b6fe0", fsv8: "#7f77dd", fsv9: "#a46fd6", fsv10: "#d16fb8", fsv11: "#e0708a", fsv12: "#ba7517" };   // fsv0–12 — фракции рассева в режиме «Рассев» тренда
  let cvWinOn = false;          // окно показывает CV (true) или камеру (false)
  let cvLastResult = null;      // последняя проба (result.json)
  let cvPrevResult = null;      // предыдущая проба (для Δ к прошлой)
  let cvSamples = [];           // лента проб (новые сверху): [{ts, stage, summary, frames, fracture}]
  let cvView = null;            // проба, показанная в окне CV (по умолчанию — последняя)
  let cvViewPinned = false;     // выбрана старая проба из ленты — окно не прыгает на свежую
  let cvGalIdx = 0;             // индекс кадра показанной пробы
  let cvCurObjects = [];        // объекты текущего кадра окна CV (для наведения: bbox/size/area)
  let cvTrendData = null;       // {from, to, t[], ts[], stage[], series} — загруженный участок журнала
  let cvTrendView = null;       // {start, end} видимое окно, epoch-секунды
  let cvTrendHover = null;       // индекс пробы под линией-курсором тренда
  let cvTrendGeom = null;        // геометрия последней отрисовки тренда (для привязки курсора)
  let cvLastModel = null;        // имя детектора из /api/cv/health (для телеметрии)

  function cvSerialQ() { return camSerial ? "serial=" + encodeURIComponent(camSerial) : ""; }

  // --- переключатель окна ---
  function applyWinMode() {
    const seg = document.querySelector(".micro-win-seg");
    if (seg) seg.classList.toggle("cv", cvWinOn);
    const card = document.querySelector(".micro-cam-card");
    if (card) card.classList.toggle("cv-win", cvWinOn);   // CSS прячет камеру/плейсхолдер в режиме CV
    const camBtn = $("winCamBtn"), cvBtn = $("winCvBtn");
    if (camBtn) camBtn.classList.toggle("is-active", !cvWinOn);
    if (cvBtn) cvBtn.classList.toggle("is-active", cvWinOn);
    const stream = $("microCamStream"), ov = $("cvOverlay"), ph = $("camPlaceholder"), ovph = $("cvOverlayPh");
    if (cvWinOn) {
      const hasOv = ov && ov.getAttribute("src");
      if (ov) ov.hidden = !hasOv;
      if (ovph) ovph.hidden = !!hasOv;
    } else {
      if (ov) ov.hidden = true;
      if (ovph) ovph.hidden = true;
      // вернуть камеру: показать стрим, если он запущен, иначе плейсхолдер
      if (stream && stream.getAttribute("src")) { stream.hidden = false; if (ph) ph.hidden = true; }
      else if (ph) ph.hidden = false;
    }
    cvDrawOverlay();     // холст с контурами следует за картинкой (и прячется вместе с ней)
  }
  function wireWindow() {
    const camBtn = $("winCamBtn"), cvBtn = $("winCvBtn");
    if (camBtn) camBtn.addEventListener("click", () => { cvWinOn = false; applyWinMode(); });
    if (cvBtn) cvBtn.addEventListener("click", () => { cvWinOn = true; applyWinMode(); cvRefresh(); });
  }

  // --- настройки CV ---
  function cvFillSettings(cv) {
    if (!cv) return;
    const g = cv.groups || {}, sh = cv.shape || {};
    const set = (id, v) => { const e = $(id); if (e != null && v != null) e.value = v; };
    if ($("cvEnable")) $("cvEnable").checked = !!cv.enabled;
    set("cvSmallMax", g.small_max_um); set("cvMediumMax", g.medium_max_um);
    set("cvUmPerPx", cv.um_per_px); set("cvTiles", cv.tiles);
    set("cvMinCirc", sh.min_circularity); set("cvMinSol", sh.min_solidity);
    set("cvMaxAspect", sh.max_aspect); set("cvConf", cv.conf); set("cvConfBig", cv.conf_big != null ? cv.conf_big : 0); set("cvConfBigK", cv.conf_big_k != null ? cv.conf_big_k : 4);
    set("cvKeepBoils", cv.keep_boils != null ? cv.keep_boils : 10); set("cvArchiveGb", cv.archive_max_gb != null ? cv.archive_max_gb : 30); if ($("cvFramePng")) $("cvFramePng").checked = (cv.frame_format || "png") === "png"; set("cvSuspect", sh.suspect_aspect); set("cvShapeMin", sh.min_um != null ? sh.min_um : 100); set("cvSmoothK", sh.smooth_k != null ? sh.smooth_k : 5); set("cvRejectSv", cv.reject_to_sv != null ? cv.reject_to_sv : 85);
    const bz = cv.boil_zip || {};                                       // архив варок в ZIP (boil_archive)
    if ($("cvZipOn")) $("cvZipOn").checked = !!bz.enabled;
    if ($("cvZipDir")) $("cvZipDir").value = bz.dir || "";
    set("cvZipGb", bz.max_gb != null ? bz.max_gb : 50); set("cvZipQ", bz.early_jpeg_quality != null ? bz.early_jpeg_quality : 90);
    cvLoadZips();
    const st = cv.seed_target || {};                                    // цели маточника: порог муки и коридор размера (отчёт, сравнение)
    set("cvSeedFines", st.fines_max != null ? st.fines_max : 8); set("cvSeedMin", st.size_min_um != null ? st.size_min_um : 200); set("cvSeedMax", st.size_max_um != null ? st.size_max_um : 300);
    set("cvClusterGap", cv.cluster_gap_px); set("cvEdgeMargin", cv.edge_margin_px); set("cvMaskSmooth", cv.mask_smooth === false ? 0 : cv.mask_smooth_pct);
    if ($("cvSeamMerge")) $("cvSeamMerge").checked = cv.seam_merge !== false;
    if ($("cvSeamRefine")) $("cvSeamRefine").checked = cv.seam_refine !== false;
    if ($("cvSeamInSieve")) $("cvSeamInSieve").checked = cv.seam_in_sieve !== false;
    if ($("cvBubble")) $("cvBubble").checked = cv.bubble_filter !== false;
    if ($("cvRejectAlways")) $("cvRejectAlways").checked = !!cv.reject_always;
    const vo = cv.volume || {};
    cvVolFill(vo);   // поля блока «Объём и мука»
    set("pcCvFrames", cv.frames_per_probe); set("pcCvGap", cv.gap_sec); set("pcCvTimeout", cv.dwell_timeout_sec);   // поля на вкладке «Цикл»
    cvTrendStyle = cv.trend_style || {}; cvApplyStyleToRows(); cvBuildStylePanel(); cvDrawTrend();   // вид линий тренда из конфига
    updateTriggerFields();
  }
  function cvCollectPatch() {
    const num = (id) => { const e = $(id); return e && e.value !== "" ? parseFloat(e.value) : undefined; };
    return {
      groups: { small_max_um: num("cvSmallMax"), medium_max_um: num("cvMediumMax") },
      shape: { min_circularity: num("cvMinCirc"), min_solidity: num("cvMinSol"), max_aspect: num("cvMaxAspect"), suspect_aspect: num("cvSuspect"), min_um: num("cvShapeMin"), smooth_k: num("cvSmoothK") },
      um_per_px: num("cvUmPerPx"), tiles: num("cvTiles"), conf: num("cvConf"), conf_big: num("cvConfBig"), conf_big_k: num("cvConfBigK"),
      reject_to_sv: num("cvRejectSv"), keep_boils: num("cvKeepBoils"), archive_max_gb: num("cvArchiveGb"), frame_format: $("cvFramePng") ? ($("cvFramePng").checked ? "png" : "jpg") : undefined, cluster_gap_px: num("cvClusterGap"), edge_margin_px: num("cvEdgeMargin"), mask_smooth: num("cvMaskSmooth") === undefined ? undefined : num("cvMaskSmooth") > 0, mask_smooth_pct: num("cvMaskSmooth") > 0 ? num("cvMaskSmooth") : undefined,
      seam_merge: $("cvSeamMerge") ? $("cvSeamMerge").checked : undefined,
      seam_refine: $("cvSeamRefine") ? $("cvSeamRefine").checked : undefined,
      seam_in_sieve: $("cvSeamInSieve") ? $("cvSeamInSieve").checked : undefined,
      bubble_filter: $("cvBubble") ? $("cvBubble").checked : undefined, reject_always: $("cvRejectAlways") ? $("cvRejectAlways").checked : undefined,
      seed_target: $("cvSeedFines") ? { fines_max: num("cvSeedFines"), size_min_um: num("cvSeedMin"), size_max_um: num("cvSeedMax") } : undefined,
      boil_zip: $("cvZipOn") ? { enabled: $("cvZipOn").checked, dir: ($("cvZipDir").value || "").trim(), max_gb: num("cvZipGb"), early_jpeg_quality: num("cvZipQ") } : undefined,
    };
  }
  // готовые ZIP варок: последние 5 — «16.10 12:18–13:51 · 4,8 ГБ» ссылкой на скачивание
  async function cvLoadZips() {
    const box = $("cvZipList"); if (!box) return;
    let r = null;
    try { r = await (await fetch("/api/cv/boil-zips")).json(); } catch (e) { }
    const files = (r && r.files) || [];
    const lbl = (s) => { const m = String(s || "").match(/(?:\d{4}-(\d\d)-(\d\d)_)?(\d\d)-(\d\d)$/); return m ? (m[1] ? m[2] + "." + m[1] + " " : "") + m[3] + ":" + m[4] : s; };
    const gb = (b) => (b >= 1e9 ? (b / 1e9).toFixed(1) + " ГБ" : Math.max(1, Math.round(b / 1e6)) + " МБ").replace(".", ",");
    box.title = r ? "Папка: " + r.dir : "";
    cvSetHtml(box, files.slice(0, 5).map((f) => '<a href="/api/cv/boil-zips/file?name=' + encodeURIComponent(f.name) + '" download title="' + f.name + '">' +
      lbl(f.from) + "–" + lbl(f.to) + "</a> <span>" + gb(f.size) + "</span>").join("<br>") + (files.length > 5 ? "<br><span>ещё " + (files.length - 5) + " — в папке</span>" : ""));
  }
  async function cvPostSettings(patch) {
    try {
      await fetch("/api/cv/settings", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch),
      });
    } catch (e) { /* CV необязателен */ }
  }

  function cvSetStatus(text, cls) {
    ["cvStatus", "cvStatus2"].forEach((id) => {
      const el = $(id); if (el) { el.textContent = text; el.className = "micro-cv-status" + (cls ? " " + cls : ""); }
    });
  }
  // статус сервиса + статус последнего разбора (чтобы отказ был виден, а не молчал).
  // Возвращает состояние разбора (running/ok/…): по нему кнопка «Разобрать пробу» ждёт конца.
  const CV_FAIL = ["no_camera", "no_frames", "overexposed", "black", "sidecar_offline", "error"];
  // версия CV-сервиса внизу шапки: номер релиза, «старый» (сервис без версии — нужен UpdaterCV), «нет связи»
  function setVerCv(text, cls, title) {
    const e = $("verCv"); if (!e) return;
    e.textContent = text; e.className = "micro-ver" + (cls ? " " + cls : "");
    if (title) e.title = title;
  }
  async function cvHealth() {
    try {
      const h = await api("/api/cv/health");
      if (!h.enabled) setVerCv("CV сервис: выключен", "");
      else if (!h.online) setVerCv("CV сервис: нет связи", "is-off");
      else if (h.service && h.service.version) setVerCv("CV сервис v" + h.service.version, "is-ok");
      else setVerCv("CV сервис: старый (без версии)", "is-warn", "Сервис не отдаёт версию — это сборка до 1.7.24. Нарезка на нём прежняя (швы режут кристаллы). Запусти UpdaterCV.bat и перезапусти cv_service\\run.bat");
      const a = h.analysis || {};
      const tail = a.message ? " · " + a.message + (a.ts && a.state !== "running" ? " (" + a.ts + ")" : "") : "";
      const failed = CV_FAIL.includes(a.state);
      if (!h.enabled) { cvSetStatus("сервис: выключен" + tail, "off"); return a.state; }
      if (h.online) {
        const d = (h.service && h.service.detector) || {};
        cvLastModel = d.name || null;
        // на чём считает модель: имя видеокарты или CPU (старый сервис без device_name — по полю device: "cpu" / номер GPU)
        const dev = d.device_name || (d.device == null ? "" : String(d.device) === "cpu" ? "CPU" : "GPU");
        cvSetStatus("сервис: онлайн · " + (d.name || "?") + (dev ? " · " + dev : "") + tail, failed ? "off" : "ok");
      } else { cvSetStatus("сервис: НЕ отвечает (" + (h.service_url || "") + ")" + tail, "off"); }
      return a.state;
    } catch (e) { cvSetStatus("сервис: —", ""); return null; }
  }

  // переключатель нижней секции: телеметрия платы ↔ распознавание
  function wireTeleToggle() {
    const seg = document.querySelector(".micro-tele-seg");
    const btns = { plate: $("telePlateBtn"), plc: $("telePlcBtn"), cv: $("teleCvBtn"), trend: $("teleTrendBtn"), cfg: $("teleCfgBtn"), report: $("teleReportBtn"), compare: $("teleCompareBtn"), video: $("teleVideoBtn") };
    const panes = { plate: $("teleStripPlate"), plc: $("teleStripPlc"), cv: $("teleStripCv"), trend: $("teleStripTrend"), cfg: $("teleStripCfg"), report: $("teleStripReport"), compare: $("teleStripCompare"), video: $("teleStripVideo") };
    if (!btns.plate || !btns.cv) return;
    function set(mode) {
      if (seg) ["plc", "cv", "trend", "cfg", "report", "compare", "video"].forEach((k) => seg.classList.toggle(k, mode === k));
      Object.keys(btns).forEach((k) => {
        if (btns[k]) btns[k].classList.toggle("is-active", k === mode);
        if (panes[k]) panes[k].hidden = k !== mode;
      });
      const pw = $("projWrap"); if (pw) pw.hidden = mode !== "cv" && mode !== "trend";    // название проекта — только на «Распознавании» и «Трендах»
      if (mode === "plc") { if (window.PlcSource) window.PlcSource.mount($("plcSourceMicro")); }    // «Вакуум-аппарат (ПЛК)» — рисуется при первом открытии
      else if (mode !== "plate") cvRefresh();
      if (mode === "trend") setTimeout(cvDrawTrend, 30);     // canvas берёт ширину у показанной вкладки
      if (mode === "compare" && typeof cmpShown === "function") cmpShown();      // журнал изменений и группы — при первом открытии (08-compare.js)
    }
    Object.keys(btns).forEach((k) => { if (btns[k]) btns[k].addEventListener("click", () => set(k)); });
    cvWireProject();
  }
  // название проекта для скриншотов: пишем, Enter — остаётся красивой подписью; двойной клик — снова правка (Esc — отмена). Хранится в браузере
  function cvWireProject() {
    const inp = $("projInput"), lbl = $("projName"); if (!inp || !lbl) return;
    const KEY = "microProjectName";
    const show = (name) => { lbl.textContent = name; lbl.hidden = !name; inp.hidden = !!name; };
    let saved = ""; try { saved = (localStorage.getItem(KEY) || "").trim(); } catch (e) { }
    inp.value = saved; show(saved);
    const fit = () => { inp.style.width = (inp.value ? Math.max(inp.value.length, 6) : 24) + 2 + "ch"; };      // поле по ширине текста (пустое — под подсказку, 24 знака)
    inp.addEventListener("input", fit); fit();
    const commit = () => {
      const v = inp.value.trim(); if (!v) return;
      try { localStorage.setItem(KEY, v); } catch (e) { }
      saved = v; show(v);
    };
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); commit(); }
      else if (e.key === "Escape" && saved) { inp.value = saved; show(saved); }
    });
    lbl.addEventListener("dblclick", () => { show(""); inp.value = saved; fit(); inp.focus(); inp.select(); });
  }
  function isTeleCvVisible() {
    return ["teleStripCv", "teleStripTrend", "teleStripCfg"].some((id) => { const e = $(id); return e && !e.hidden; })
      || Object.keys(CV_PULT_BLOCKS).some((k) => { const p = cvPultPane(k); return p && !p.classList.contains("hidden"); });
  }

  // вкладки пульта «Рассев» и «Тренды»: блок из нижней полосы переезжает в пульт — рядом с картинкой, без прокрутки вниз.
  // Переносим сам узел, а не копию: кнопки, листалки, зум тренда, id и состояние те же. Другая вкладка пульта — блок
  // возвращается вниз; пока он в пульте, внизу на его месте заглушка (#<id>Home), клик по ней — вернуть.
  const CV_PULT_BLOCKS = { sieve: "cvVol", trend: "cvTrendBlock" };
  const cvPultPane = (k) => document.querySelector('.micro-ppane[data-ppane="' + k + '"]');
  function cvPultBlocksSync(key) {
    let moved = false;
    Object.entries(CV_PULT_BLOCKS).forEach(([k, id]) => {
      const blk = $(id), home = $(id + "Home"), pane = cvPultPane(k);
      if (!blk || !home || !pane) return;
      const toPult = k === key;
      if (toPult === (blk.parentNode === pane)) return;
      if (toPult) pane.appendChild(blk); else home.after(blk);
      home.hidden = !toPult;
      moved = true;
    });
    if (!moved) return;
    cvRefresh();
    cvPlaceSievePill(true);              // ползунок фазы и canvas берут размеры на новом месте
    setTimeout(cvDrawTrend, 30);
  }
  function wirePultBlocks() {
    Object.values(CV_PULT_BLOCKS).forEach((id) => {
      const home = $(id + "Home");
      if (home) home.addEventListener("click", () => document.querySelector('.micro-ptab[data-ptab="cam"]')?.click());
    });
  }

  // модель пробы: в плитке имя и imgsz прогона, в подсказке — хеш, обучение и параметры распознавания.
  // Старые пробы без паспорта — как раньше: текущая модель сайдкара.
  function cvRenderModel(r, s) {
    const b = $("cvModel"); if (!b) return;
    const tile = b.closest(".micro-tile") || b;
    const dt = r && r.detector;
    if (!dt || !dt.name) {
      b.textContent = (s && s.model) || (cvLastModel || "—");
      tile.title = r ? "Модель в пробе не записана" + (cvLastModel ? " — показана текущая модель сайдкара" : "") : "";
      return;
    }
    const num = (v) => String(v).replace(".", ",");
    const nm = String(dt.name).replace(/^yolo:/, "");
    b.textContent = nm + (dt.imgsz ? " · " + dt.imgsz : "");
    const td = dt.train_date ? String(dt.train_date).slice(0, 10).split("-").reverse().join(".") : "";
    const inf = (r && r.infer) || {};
    const run = [dt.imgsz ? "imgsz " + dt.imgsz : "", inf.conf != null ? "conf " + num(inf.conf) : "",
      inf.iou != null ? "iou " + num(inf.iou) : "", inf.tiles != null ? "частей " + inf.tiles : "",
      inf.overlap != null ? "перекрытие " + num(inf.overlap) : "", inf.seam_refine ? "доводка швов" : ""].filter(Boolean);
    tile.title = [nm + (dt.sha ? " · sha " + dt.sha : ""),
      (td || dt.train_imgsz) ? "обучена" + (td ? " " + td : "") + (dt.train_imgsz ? " при " + dt.train_imgsz : "") : "",
      run.length ? "распознавание: " + run.join(", ") : ""].filter(Boolean).join("\n");
  }

  // --- рассев + статистика ---
  function cvRenderScatter() {
    const r = cvView || cvLastResult, s = r && r.summary;   // рассев — по пробе, показанной в окне
    const cnt = $("cvCount");
    // телеметрия распознавания (тайминги сайдкара + модель)
    const setTe = (id, v) => { const e = $(id); if (e) e.textContent = v; };
    const tm = (r && r.timing) || {};
    setTe("cvTimeTotal", tm.total_ms != null ? (Math.round(tm.total_ms) + " мс") : "—");
    setTe("cvTilesN", tm.tiles != null ? (tm.tiles + (tm.grid ? " (" + tm.grid + ")" : "")) : "—");
    setTe("cvInferNms", tm.infer_ms != null ? (Math.round(tm.infer_ms) + " / " + Math.round(tm.nms_ms || 0) + " мс") : "—");
    const ex = (s && s.size_um) || {}, um = (v) => (v == null ? "—" : String(Math.round(v)));
    setTe("cvSizeMin", um(ex.min)); setTe("cvSizeMax", um(ex.max)); setTe("cvAggMax", um(s && s.agg_max));
    cvGoTile("cvSizeMaxTile", s && s.max_at); cvGoTile("cvAggMaxTile", s && s.agg_max_at);
    setTe("cvLenMax", um(ex.len_max));
    setTe("cvCountTele", s ? Math.round(s.count || 0) : "—");
    setTe("cvFramesN", r && r.frames ? r.frames.length : "—");
    cvRenderModel(r, s);
    if (!s) { if (cnt) cnt.textContent = "нет пробы"; return; }
    if (cnt) cnt.textContent = "N=" + Math.round(s.count || 0);
    const groups = s.groups || {}, pct = s.groups_pct || {};
    const total = CV_GROUPS.reduce((a, g) => a + (groups[g] || 0), 0) || 1;
    document.querySelectorAll("#cvBars .micro-cv-row").forEach((row) => {
      const g = row.dataset.g;
      const i = row.querySelector("i"), b = row.querySelector("b"), em = row.querySelector("em");
      const v = Math.round(groups[g] || 0), p = pct[g] != null ? pct[g] : Math.round(100 * v / total);
      if (i) i.style.width = Math.max(0, Math.min(100, (100 * v / total))) + "%";
      if (b) b.textContent = v;
      if (em) em.textContent = p + "%";
    });
    cvRenderReasons(s, r && r.sv);
    cvRenderVolume(s);
    const sz = s.size_um || {};
    const setT = (id, v) => { const e = $(id); if (e) e.textContent = v; };
    setT("cvMean", sz.mean != null ? sz.mean + " мкм" : "—");
    setT("cvDensity", s.density_per_mm2 != null ? s.density_per_mm2 + " /мм²" : "—");
    setT("cvCvpct", sz.cv_pct != null ? sz.cv_pct + " %" : "—");
    setT("cvQuality", s.quality === "low" ? "низкое" : (s.quality || "—"));
    // Δ к прошлой пробе по среднему размеру
    const prevMean = !cvViewPinned && cvPrevResult && cvPrevResult.summary && cvPrevResult.summary.size_um
      ? cvPrevResult.summary.size_um.mean : null;
    const dEl = $("cvDelta");
    if (dEl) {
      if (prevMean != null && sz.mean != null) {
        const d = Math.round((sz.mean - prevMean) * 10) / 10;
        dEl.textContent = (d > 0 ? "+" : "") + d + " мкм";
        dEl.style.color = d > 0 ? "var(--success)" : (d < 0 ? "var(--danger)" : "");
      } else { dEl.textContent = "—"; dEl.style.color = ""; }
    }
  }

  // --- объём и мука: M1/M2/M3 + площадь, % от общего объёма кадров пробы ---
  // «Среднее» = (M1 + M2 + M3) / 3 по тем моделям, где значение есть; нет ни одной — null
  const cvAvg3 = (o) => { const v = o ? ["m1", "m2", "m3"].map((k) => o[k]).filter((x) => x != null) : []; return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
  // запись в DOM только при изменении: страница обновляется раз в несколько секунд, и пересборка тех же узлов даёт заметный «дёрг»
  function cvSetHtml(el, html) { if (el && el.__h !== html) { el.innerHTML = html; el.__h = html; } }
  function cvSetText(el, t) { if (el && el.textContent !== t) el.textContent = t; }
  const fmtPct = (v) => (v == null ? "—" : (v >= 10 ? v.toFixed(1) : v.toFixed(2)) + " %");
  // расчётный порог муки по диаметру: круг той же площади, что квадрат side × side мм → 2000·side/√π, мкм
  // Один и тот же порог в двух единицах: сторона квадрата s мм (площадь s²) ↔ шар того же диаметра объёмом V мм³.
  // d = 2·s/√π; V = π/6·d³ — поэтому «0,2 мм» и «0,006 мм³» делят кристаллы одинаково.
  const cvSideToVol = (s) => Math.PI / 6 * Math.pow(2 * s / Math.sqrt(Math.PI), 3);
  const cvVolToSide = (v) => Math.sqrt(Math.PI) / 2 * Math.cbrt(6 * v / Math.PI);
  const cvFmtNum = (x) => String(Number(x.toPrecision(3)));
  // критерий «по объёму»: шар объёмом V мм³ → d = 1000·(6V/π)^(1/3), мкм
  let cvCrit = "side";   // чем меряем муку: side — сторона, мм; volume — объём, мм³
  function cvFinesDiam() {
    const v = parseFloat(($("cvFinesMm") || {}).value);
    if (!(v > 0)) return null;
    return cvCrit === "volume" ? 1000 * Math.cbrt(6 * v / Math.PI) : 2000 * v / Math.sqrt(Math.PI);
  }
  function cvFinesCalcText() {
    const side = parseFloat(($("cvFinesMm") || {}).value), d = cvFinesDiam();
    if (!(side > 0) || d == null) return "—";
    const f = (x, p) => String(Number(x.toPrecision(p))).replace(".", ",");
    if (cvCrit === "volume") return "Сейчас: объём " + f(side, 3) + " мм³ ↔ шар диаметром ≈ " + Math.round(d) + " мкм (то же, что сторона " + f(cvVolToSide(side), 3) + " мм). Объём кристалла меньше — мука.";
    return "Сейчас: " + f(side, 3) + " × " + f(side, 3) + " мм = " + f(side * side, 3) + " мм² (" + Math.round(side * side * 1e6) +
      " мкм²) → диаметр 2 · " + f(side * 1000, 4) + " / √π ≈ " + Math.round(d) + " мкм. Мельче — мука.";
  }
  // пояснение под таблицей: что стоит за процентами. Суммы в summary.volume сложены по кадрам пробы — делим на число кадров
  function cvRenderVolNote(s, vp, cfg, finesOff) {
    const box = $("cvVolNote"); if (!box) return;
    const vol = (s && s.volume) || {}, n = vol.n || {}, frames = Math.max(1, Math.round(s && s.frames ? s.frames : ((cvView || cvLastResult || {}).frames || []).length || 1));
    if (!n.total) { cvSetHtml(box, ""); return; }
    const per = (x) => Math.round((x || 0) / frames * 10) / 10;
    const pc = (v) => (v == null ? "—" : (v >= 10 ? v.toFixed(1) : v.toFixed(2)).replace(".", ",") + " %");
    const mm3 = (um3) => String(Number((um3 / 1e9 / frames).toPrecision(2))).replace(".", ",");
    const m3 = (vp.m3 || {}), nn = vp.n || {};
    const rows = [];
    if (finesOff) {
      rows.push("<div><b>Мука</b> пока не считается: СВ ниже " + (cfg.fines_from_sv != null ? cfg.fines_from_sv : "") + " — кристаллы ещё растут, это неактуально.</div>");
    } else {
      rows.push("<div><b>Мука:</b> " + per(n.fines) + " из " + per(n.total) + " кристаллов на кадре — <b>" + pc(nn.fines) + " по числу</b>, но всего <b>" + pc(cvAvg3({ m1: (vp.m1 || {}).fines, m2: (vp.m2 || {}).fines, m3: m3.fines })) +
        " по объёму</b> (среднее M1–M3) и " + pc((vp.area || {}).fines) + " по площади. Мелких много штук, а вещества в них мало.</div>");
    }
    rows.push("<div><b>Общий объём</b> кристаллов на кадре: " + mm3((vol.m3 || {}).total || 0) + " мм³ (призма), " + mm3((vol.m1 || {}).total || 0) + " (шар), " + mm3((vol.m2 || {}).total || 0) + " (сфероид).</div>");
    cvSetHtml(box, rows.join(""));
  }
  // --- рассев по ситам: фракции снизу вверх b0 (дно) … b6 (>1,2 мм); строки рисуем сверху вниз как в лабораторной таблице ---
  // строки: [фракция(и), индекс края снизу]; края сит — SIEVE_MM × масштаб фазы (0,2 / 0,5 / 0,7 / 0,8 / 1,0 мм при 100 %)
  const CV_SIEVE_EDGES = [0.2, 0.5, 0.7, 0.8, 1.0];
  const CV_SIEVE_BINS = [[5, 6], 4, 3, 2, 1, 0];
  // рассев в процентах: фракции по 0,05 мм от 0 до 1 мм + «больше 1 мм» (21 строка), одна шкала для всех фаз; доля по объёму — как раньше
  const CV_FINE_N = 21, CV_FINES_ROWS = 4;      // CV_FINES_ROWS — первые 4 фракции (до 0,20 мм) = диапазон муки (порог ≈ 0,2 мм)
  const cvFineLabel = (k) => {
    const f = (x) => x.toFixed(2).replace(".", ",");
    return k >= CV_FINE_N - 1 ? "> 1,0" : f(k * 0.05) + " – " + f((k + 1) * 0.05);
  };
  // показывать ли отдельные модели M1–M3 (по умолчанию скрыты: «Среднее» и «Площадь» понятнее)
  let cvShowModels = false;
  try { cvShowModels = localStorage.getItem("microCvShowModels") === "1"; } catch (e) { }
  let cvSieveLast = null, cvSieveSize = null, cvSieveScale = 1, cvSievePhase = "boil";     // cvSievePhase: boil | p1 | g1 | p2 | g2 — какая плитка рассева выбрана
  // строки таблицы рассева: диапазон МУКИ (0–0,20 мм) — по 0,05 мм, оранжевые; крупнее — по 0,1 мм (те же 21 фракция, сложенные парами).
  // Галочка «скрыть крупнее 0,20» оставляет только муку и одну итоговую строку «≥ 0,20» — чтобы доли по-прежнему давали 100 %.
  const CV_SIEVE_ROWS = (() => {
    const f = (x) => x.toFixed(2).replace(".", ",");
    const rows = [];
    for (let k = 0; k < CV_FINES_ROWS; k++) rows.push({ label: cvFineLabel(k), idx: [k], fines: true });
    for (let k = CV_FINES_ROWS; k + 1 < CV_FINE_N - 1; k += 2) rows.push({ label: f(k * 0.05) + " – " + f((k + 2) * 0.05), idx: [k, k + 1], fines: false });
    rows.push({ label: "> 1,0", idx: [CV_FINE_N - 1], fines: false });
    return rows;
  })();
  const CV_SIEVE_REST = { label: "≥ 0,20", idx: Array.from({ length: CV_FINE_N - CV_FINES_ROWS }, (_, n) => CV_FINES_ROWS + n), fines: false, rest: true };
  let cvSieveOnlyFines = false;
  try { cvSieveOnlyFines = localStorage.getItem("microCvSieveOnlyFines") === "1"; } catch (e) { }
  function cvRenderSieve(sv, scale, size) {      // sv = {m1:[21], m2:[21], m3:[21], area:[21]} в %: объём по трём моделям и площадь; scale не нужен (шкала одна); нет данных — прочерки
    cvSieveLast = sv; cvSieveScale = scale || 1;
    if (size !== undefined) cvSieveSize = size;     // перерисовка по кнопке M1–M3 размер не передаёт — берём прежний
    cvFillSieve($("cvSieveGrid"), sv, cvSieveSize);
  }
  // size — средний размер кристалла, мкм: {m1, m2, m3, area} (по варке/фазе — blk.msize, по пробе — volume_pct.mean_um / msize журнала).
  // Под таблицей черта и строка «Средний размер»: в столбце модели — с весом её объёма, «Площадь» — с весом площади, «Среднее» — среднее M1–M3
  const CV_SIZE_TIP = "Средний размер кристалла (диаметр), мкм — средний кристалл «по массе», как средний размер по ситам в лаборатории. " +
    "M1–M3 — с весом объёма модели, «Площадь» — с весом площади, «Среднее» — среднее M1–M3. Только хорошие кристаллы (брак отсеян). " +
    "В тренде «средний размер» — по штукам, поэтому там он меньше";
  const CV_HET_TIP = "Неоднородность размера, % = 100 · σ / средний размер. σ — стандартное отклонение диаметра, средний — тот же «по массе», что строкой выше " +
    "(вес — объём модели / площадь). Считается по всей массе кристаллов пробы, фазы или варки (а не средним из кадров). Только хорошие кристаллы. Меньше — ровнее";
  const cvSz = (msize, het) => (msize ? Object.assign({}, msize, { het: het || null }) : null);      // размер + неоднородность одним объектом для таблицы рассева
  function cvFillSieve(g, sv, size) {            // таблица рассева в элемент g — одна и для вкладки «Распознавание», и для режима «Рассев» тренда
    if (!g) return;
    const one = (m, k) => (sv && sv[m] && sv[m][k] != null ? sv[m][k] : null);
    const sum = (m, idx) => { let s = null; idx.forEach((k) => { const v = one(m, k); if (v != null) s = (s || 0) + v; }); return s; };
    const cols = cvShowModels ? ["avg", "area", "m1", "m2", "m3"] : ["avg", "area"];
    const val = (c, idx) => (c === "avg" ? cvAvg3({ m1: sum("m1", idx), m2: sum("m2", idx), m3: sum("m3", idx) }) : sum(c, idx));
    const rows = cvSieveOnlyFines ? [...CV_SIEVE_ROWS.slice(0, CV_FINES_ROWS), CV_SIEVE_REST] : CV_SIEVE_ROWS;
    const mx = {}; cols.forEach((c) => { let m = 0; rows.forEach((r) => { const v = val(c, r.idx); if (v != null && v > m) m = v; }); mx[c] = m; });
    g.style.gridTemplateColumns = "auto repeat(" + cols.length + ", minmax(0, 1fr))";
    let html = '<span>размер, мм</span><b title="Доля по объёму (объём ~ масса): среднее трёх моделей M1–M3">Среднее</b><b title="Доля по площади кристаллов на кадре">Площадь</b>' +
      (cvShowModels ? "<b>M1 шар</b><b>M2 сфер.</b><b>M3 призма</b>" : "");
    rows.forEach((r) => {
      const fn = r.fines && !cvSieveOnlyFines ? " is-fines" : "";     // 0–0,20 мм — это и есть «мука»: в полной таблице выделяем цветом, а когда «скрыть» (осталась одна мука) — обычный цвет
      html += '<span class="' + fn.trim() + '">' + r.label + "</span>";
      cols.forEach((c) => {
        const v = val(c, r.idx), bar = v != null && mx[c] > 0 ? Math.round(100 * v / mx[c]) : 0;
        html += '<em class="' + (v == null || v < 0.05 ? "is-zero" : "") + fn + '"><span class="bar"><i style="width:' + bar + '%"></i></span><span class="num">' + fmtPct(v) + "</span></em>";   // полоска слева, число справа — не заходят друг на друга
      });
    });
    html += '<i class="micro-sieve__sep" aria-hidden="true"></i><span class="micro-sieve__size" title="' + CV_SIZE_TIP + '">средний размер, мкм</span>';
    cols.forEach((c) => {
      const v = size ? (c === "avg" ? cvAvg3(size) : size[c]) : null;
      html += '<em class="micro-sieve__size">' + (v == null ? "—" : String(Math.round(v))) + "</em>";
    });
    // неоднородность — строкой ниже среднего размера: σ / средний, %, с теми же весами (масса / площадь)
    html += '<span class="micro-sieve__size" title="' + CV_HET_TIP + '">неоднородность, %</span>';
    cols.forEach((c) => {
      const h = size && size.het ? (c === "avg" ? cvAvg3(size.het) : size.het[c]) : null;
      html += '<em class="micro-sieve__size">' + (h == null ? "—" : h.toFixed(1).replace(".", ",")) + "</em>";
    });
    html += '<small class="micro-sieve__note">Неоднородность = разброс размера (σ), делённый на средний размер. Чем меньше — тем ровнее кристалл; ≈ 20 % значит, что основная масса лежит в пределах ±20 % от среднего.</small>';
    cvSetHtml(g, html);
  }
  function cvApplyModels() {              // скрыть/показать M1–M3 в обеих таблицах («Объём и мука» и рассев)
    const box = $("cvVol"), btn = $("cvVolModelsBtn");
    if (box) box.classList.toggle("micro-vol--lite", !cvShowModels);
    if (btn) btn.classList.toggle("is-on", cvShowModels);
    cvRenderSieve(cvSieveLast, cvSieveScale);
  }
  // --- по варке: журнал проб нарезан на варки (/api/cv/boils), листаем стрелками ---
  // cvVolMode: boil — итог варки по пробам её конца (последние ~2 СВ, блок b.tail, как во вкладке «Отчёт»); probe — одна проба из окна CV
  let cvBoils = [], cvBoilSel = null, cvBoilTs = 0, cvVolMode = "boil";
  let cvBoilsEnd = false;        // старше загруженных варок в журнале больше нет (листание вглубь подгружает по CV_BOIL_PAGE)
  const CV_BOIL_PAGE = 6;
  try { cvVolMode = localStorage.getItem("microCvVolMode") === "probe" ? "probe" : "boil"; } catch (e) { cvVolMode = "boil"; }      // старый «финиш» (tail) — теперь это и есть «по варке»
  // по умолчанию показываем ПРЕДЫДУЩУЮ (законченную) варку: идущая ещё не дошла до финиша, мука у неё неактуальна
  function cvBoilIdx() {
    if (!cvBoils.length) return -1;
    if (cvBoilSel) { const i = cvBoils.findIndex((b) => b.id === cvBoilSel); if (i >= 0) return i; }
    const k = cvBoils.findIndex((b) => b.finished);
    return k >= 0 ? k : 0;
  }
  function cvBoilName(i) {
    const b = cvBoils[i]; if (!b.finished) return "идёт сейчас";
    const k = cvBoils.slice(0, i).filter((x) => x.finished).length;
    if (k === 0) return "предыдущая варка";
    const n = k + 1, m10 = n % 10, m100 = n % 100;
    return n + ((m10 >= 2 && m10 <= 4 && (m100 < 10 || m100 >= 20)) ? " варки назад" : " варок назад");
  }
  function cvBoilSpan(b) {
    const d = (ts) => cvTsLabel(ts, true).slice(0, 11);       // «05.10 16:27»
    return d(b.ts_from) + "–" + cvTsLabel(b.ts_to).slice(0, 5);
  }
  async function cvLoadBoils(force) {
    if (!force && Date.now() - cvBoilTs < 15000) return;
    cvBoilTs = Date.now();
    try {
      const q = cvSerialQ();
      const r = await api("/api/cv/boils?" + (q ? q + "&" : "") + "limit=" + CV_BOIL_PAGE);
      const fresh = (r && r.boils) || [];
      // обновляем свежую страницу, а уже подгруженные более старые варки оставляем (иначе каждые 15 с листание сбрасывалось бы на 6 варок)
      const keep = fresh.length ? cvBoils.filter((b) => b.t_to < fresh[fresh.length - 1].t_from) : [];
      cvBoils = fresh.concat(keep);
      if (fresh.length < CV_BOIL_PAGE && !keep.length) cvBoilsEnd = true;
    } catch (e) { }
    cvTrendBoilUpdate();
    if (cvVolMode !== "probe") cvRenderBoil();
    cvTrendSieveRender();
  }
  async function cvLoadMoreBoils() {      // подгрузить следующую (более старую) страницу варок; false — больше нет
    if (cvBoilsEnd) return false;
    try {
      const q = cvSerialQ();
      const r = await api("/api/cv/boils?" + (q ? q + "&" : "") + "limit=" + CV_BOIL_PAGE + "&offset=" + cvBoils.length);
      const have = new Set(cvBoils.map((b) => b.id)), more = ((r && r.boils) || []).filter((b) => !have.has(b.id));
      if (!more.length) { cvBoilsEnd = true; return false; }
      cvBoils = cvBoils.concat(more);
      if (more.length < CV_BOIL_PAGE) cvBoilsEnd = true;
      return true;
    } catch (e) { return false; }
  }
  const CV_PHASES = ["p1", "g1", "p2", "g2"];                 // семейства настроек (масштаб сит / свой порог): подкачка 2 и далее = p2, рост 2 и далее = g2
  const CV_PHASE_SCALE = { p1: 20, g1: 40, p2: 40, g2: 80 };
  // Фаз в варке может быть сколько угодно (cv_volume.PHASE_RE): p<N> подкачка N, s<N> стабилизация N, g<N> рост N, clr / gbp / gzp.
  const CV_PHASE_WORD = { p: "подкачка", s: "стабилизация", g: "рост" }, CV_PHASE_SPECIAL = { clr: "расчистка", gbp: "рост БП", gzp: "рост ЗП" };
  function cvPhaseTitle(k) {                                    // p3 → «подкачка 3», clr → «расчистка»; пусто — не фаза
    if (!k) return "";
    if (CV_PHASE_SPECIAL[k]) return CV_PHASE_SPECIAL[k];
    return CV_PHASE_WORD[k[0]] && /^[1-9][0-9]?$/.test(k.slice(1)) ? CV_PHASE_WORD[k[0]] + " " + k.slice(1) : "";
  }
  // короткая подпись плитки фазы: «стаб. 1», «подк. 3», «рост 1» — плиток может быть много (по числу подкачек), в одну строку; полное имя — в подсказке
  function cvPhaseShort(k) { return cvPhaseTitle(k).replace("стабилизация", "стаб.").replace("подкачка", "подк."); }
  function cvPhaseFamily(k) {                                   // как cv_volume.phase_family: p1 / g1 / p2 / g2, у стабилизации — нет (общие сита)
    if (!k || k[0] === "s") return null;
    if (k === "p1" || k === "g1") return k;
    return k[0] === "p" || k === "clr" ? "p2" : "g2";
  }
  function cvPhaseScale(cfg, k) { const f = cvPhaseFamily(k); return f ? ((cfg || {})["phase_scale_" + f] || CV_PHASE_SCALE[f]) / 100 : 1; }
  function cvBoilPhases(b) {                                    // фазы варки в порядке появления (по времени первой пробы)
    return Object.keys((b && b.phases) || {}).filter((k) => cvPhaseTitle(k)).sort((a, c) => String(b.phases[a].ts_from).localeCompare(String(b.phases[c].ts_from)));
  }
  // плитки рассева: «варка» (итог по концу варки) + по одной на каждую фазу, которая в этой варке была; новая появляется, когда
  // началась новая стадия. Только для режимов по варке (в режиме «по пробе» плиток нет — у пробы свои сита по её фазе).
  let cvSieveSig = "";          // какие сегменты сейчас нарисованы (варка + фазы): пока набор тот же, DOM не пересоздаём — иначе ползунок «улетает» и возвращается
  // «СВ 82,0 – 84,5»: в каком диапазоне СВ сняты пробы рассева (у фазы — её пробы, у «варки» — пробы финиша)
  function cvFmtDur(s) {                 // 2520 → «42 мин», 8040 → «2 ч 14 мин»
    if (s == null) return "";
    const m = Math.round(s / 60); if (m < 60) return Math.max(m, 0) + " мин";
    return Math.floor(m / 60) + " ч" + (m % 60 ? " " + (m % 60) + " мин" : "");
  }
  function cvSvRange(blk, durS) {        // «СВ 84,5 – 86,1 · 42 мин · 5 проб»
    const f = (v) => v.toFixed(1).replace(".", ",");
    const sv = blk && blk.sv_from != null && blk.sv_to != null ? "СВ " + f(blk.sv_from) + (blk.sv_to - blk.sv_from >= 0.05 ? " – " + f(blk.sv_to) : "") : "";
    const d = durS != null ? cvFmtDur(durS) : "";
    const n = blk && blk.probes ? blk.probes : 0, m10 = n % 10, m100 = n % 100;
    const p = n ? n + ((m10 === 1 && m100 !== 11) ? " проба" : (m10 >= 2 && m10 <= 4 && (m100 < 10 || m100 >= 20)) ? " пробы" : " проб") : "";
    return [sv, d, p].filter(Boolean).join(" · ");
  }
  function cvShowSv(t) { const e = $("cvSieveSv"); if (e && e.textContent !== t) e.textContent = t; }
  function cvRenderSieveTiles(b) {
    const box = $("cvSieveTiles"); if (!box) return;
    if (cvVolMode === "probe") { box.hidden = true; return; }
    // «варка» — всегда; плитка фазы — только если такая фаза в ВЫБРАННОЙ варке была (идущая варка — новая появляется со стадией,
    // прошлые варки — какие были). Фазы, которых не было, не показываем вовсе.
    const have = cvBoilPhases(b);
    box.hidden = false;
    if (cvSievePhase !== "boil" && !have.includes(cvSievePhase)) cvSievePhase = "boil";
    const keys = ["boil", ...have], sig = keys.join(",");
    const titleOf = (k) => (k === "boil" ? "Рассев и мука по варке: пробы её конца (последние ~2 СВ)"
      : cvPhaseTitle(k) + ": рассев и мука только по пробам этой фазы (" + (b.phases[k].n || b.phases[k].probes) + " проб), сита и порог муки в её масштабе");
    let rebuilt = false;
    if (sig !== cvSieveSig || !$("cvSievePill")) {                 // набор сегментов изменился (другая варка / началась новая фаза) — перестроить
      box.innerHTML = '<span class="micro-sieve__pill" id="cvSievePill" aria-hidden="true"></span>';       // скользящий ползунок под активным сегментом
      keys.forEach((k) => {
        const bt = document.createElement("button");
        bt.type = "button"; bt.dataset.k = k; bt.className = "micro-sieve__tile"; bt.textContent = k === "boil" ? "варка" : cvPhaseShort(k);
        bt.addEventListener("click", () => { cvSievePhase = k; cvRenderBoil(); });
        box.appendChild(bt);
      });
      cvSieveSig = sig; rebuilt = true;
    }
    box.querySelectorAll("button").forEach((bt) => {              // обновляем на месте: подсветка и подсказки (проб стало больше)
      bt.classList.toggle("is-active", bt.dataset.k === cvSievePhase);
      const tt = titleOf(bt.dataset.k); if (bt.title !== tt) bt.title = tt;
    });
    cvPlaceSievePill(rebuilt);
  }
  function cvPlaceSievePill(instant) {
    const box = $("cvSieveTiles"), pill = $("cvSievePill"); if (!box || !pill) return;
    const act = box.querySelector("button.is-active"); if (!act) { pill.style.opacity = 0; return; }
    if (instant) pill.style.transition = "none";                  // новый ползунок встаёт сразу на место, без пролёта из нуля
    const L = act.offsetLeft + "px", W = act.offsetWidth + "px";
    if (pill.style.opacity !== "1") pill.style.opacity = 1;
    if (pill.style.left !== L) pill.style.left = L;
    if (pill.style.width !== W) pill.style.width = W;
    if (instant) { void pill.offsetWidth; pill.style.transition = ""; }
  }
  // 95% интервал муки по пробам (t-оценка, cv_store._vol_block) — мелко и серым рядом со средним; меньше 3 проб — интервала нет
  const CV_CI_TIP = "95% интервал муки по пробам: разница двух варок меньше интервала — шум, а не процесс";
  function cvCi(blk, dec) {               // «3,0–3,9» (dec — десятичный знак) или ""
    const lo = blk ? cvAvg3(blk.fines_lo) : null, hi = blk ? cvAvg3(blk.fines_hi) : null;
    if (lo == null || hi == null) return "";
    const f = (v) => (v >= 10 ? v.toFixed(0) : v.toFixed(1)).replace(".", dec);
    return f(lo) + "–" + f(hi);
  }
  function cvPutAvgCi(blk) {              // ячейка «Среднее» муки: значение и интервал второй строкой (innerHTML сверяем сами — ячейку пишет и режим «по пробе»)
    const el = document.querySelector("#cvVolGrid [data-v='avg.fines']"); if (!el) return;
    const ci = cvCi(blk, "."), h = fmtPct(blk ? cvAvg3(blk.fines) : null) + (ci ? '<small class="micro-ci">' + ci + "</small>" : "");
    if (el.innerHTML !== h) el.innerHTML = h;
    const t = ci ? CV_CI_TIP : ""; if (el.title !== t) el.title = t;
  }
  function cvRenderBoil() {
    const i = cvBoilIdx(), b = i >= 0 ? cvBoils[i] : null;
    const lbl = $("cvBoilLbl"), older = $("cvBoilOlder"), newer = $("cvBoilNewer"), st = $("cvVolState"), box = $("cvVolNote");
    if (older) older.disabled = !(i >= 0 && (i < cvBoils.length - 1 || !cvBoilsEnd));
    if (newer) newer.disabled = !(i > 0);
    const cells = (kind) => document.querySelectorAll("#cvVolGrid [data-v$='." + kind + "']");
    const put = (kind, src) => cells(kind).forEach((el) => { const m = el.dataset.v.split(".")[0]; cvSetText(el, fmtPct(src ? (m === "avg" ? cvAvg3(src) : src[m]) : null)); });
    cvRenderSieveTiles(b);
    const ph = b && cvSievePhase !== "boil" && b.phases && b.phases[cvSievePhase] ? cvSievePhase : "boil";
    if (b && ph === "boil") cvSievePhase = "boil";
    const pscale = ph !== "boil" ? cvPhaseScale(b.cfg, ph) : 1;
    const blk = b ? (ph !== "boil" ? b.phases[ph] : (b.tail || b)) : null;            // по варке — пробы последних ~2 СВ
    cvRenderSieve(blk ? blk.fsieve : null, 1, cvSz(blk && blk.msize, blk && blk.het));
    cvShowSv(cvSvRange(blk, ph !== "boil" ? blk.dur_s : (b ? b.dur_s : null)));
    if (!b) {
      cvSetText(lbl, "варок пока нет");
      put("fines", null); cvPutAvgCi(null); if (st) st.textContent = "";
      cvSetHtml(box, "<div>Журнал проб пуст — варки появятся, когда пойдут пробы.</div>");
      return;
    }
    if (lbl) { cvSetText(lbl, cvBoilName(i) + " · " + cvBoilSpan(b)); lbl.title = "Варка " + cvBoilSpan(b) + " · проб " + b.n; }
    put("fines", blk.fines); cvPutAvgCi(blk);
    const pc = (v) => (v == null ? "—" : (v >= 10 ? v.toFixed(1) : v.toFixed(2)).replace(".", ",") + " %");
    const ciTxt = cvCi(blk, ","), ci = ciTxt ? ' <span class="micro-ci" title="' + CV_CI_TIP + '">(' + ciTxt + ")</span>" : "";
    const cfg = b.cfg || {};
    const fd0 = cfg.fines_um != null ? cfg.fines_um : cvFinesDiam(), fd = fd0 != null ? fd0 * pscale : fd0;
    cvSetText($("cvVolLblFines"), "Мука <" + (fd != null ? Math.round(fd) : "") + " мкм");
    // крайние кристаллы: самый мелкий / крупный (диаметр) и самый длинный (длина) — по варке или по фазе
    const exLine = (e, what) => (e && (e.max != null || e.min != null || e.len_max != null)
      ? "<div><b>Кристаллы " + what + ":</b> крупнейший " + (e.max != null ? Math.round(e.max) : "—") + " мкм, мельчайший " + (e.min != null ? Math.round(e.min) : "—") +
        " мкм, самый длинный " + (e.len_max != null ? Math.round(e.len_max) : "—") + " мкм <i>(хорошие, без брака и сростков)</i>.</div>" : "");
    if (ph !== "boil") {          // фаза: подробный текст про фазу вместо итогов варки
      const P = blk.probes != null ? blk.probes : blk.n;
      cvSetHtml(box, "<div><b>" + cvPhaseTitle(ph) + ":</b> все пробы фазы — " + P + " (" + cvTsLabel(blk.ts_from).slice(6, 11) + "–" + cvTsLabel(blk.ts_to).slice(6, 11) + "), хороших кристаллов " + (blk.good_n || 0) +
        ". Мука: <b>" + pc(cvAvg3(blk.fines)) + "</b>" + ci + " объёма (среднее M1–M3).</div>" + exLine(blk.size, "фазы"));
      return;
    }
    cvSetText($("cvFinesCalc"), cvFinesCalcText());
    const hasVol = b.vtot && b.vtot.m3 != null;
    const svr = (b.sv_min != null ? String(b.sv_min).replace(".", ",") + "…" + String(b.sv_max).replace(".", ",") : "—");
    cvSetText(st, b.finished ? "" : "варка идёт");
    const rows = ["<div><b>" + cvBoilName(i) + ":</b> " + cvBoilSpan(b) + " · проб " + b.n + " · СВ " + svr + ".</div>"];
    if (!hasVol) {
      rows.push("<div>Объёма по этой варке нет: её пробы сняты до расчёта объёма или кадры уже стёрты ротацией (хранится последних проб " + 50 + ").</div>");
    } else if (!b.counted) {
      rows.push("<div><b>Мука</b> по варке не считалась: СВ не дошёл до " + (cfg.fines_from_sv != null ? cfg.fines_from_sv : "порога") + " (максимум " + (b.sv_max != null ? String(b.sv_max).replace(".", ",") : "—") + "). Порог — поле «Мука с СВ».</div>");
    } else {
      // среднее и из чего оно собрано: сколько проб и сколько хороших кристаллов (брак отсеян)
      const P = blk.probes != null ? blk.probes : b.counted, G = blk.good_n || 0, R = blk.rej_n || 0;
      const f1 = (v) => String(v).replace(".", ","), sv = blk.sv_from != null ? "СВ " + f1(blk.sv_from) + "–" + f1(blk.sv_to) : "";
      rows.push("<div><b>Мука: " + pc(cvAvg3(blk.fines)) + "</b>" + ci + " <b>объёма</b> (среднее M1–M3) — среднее по пробам конца варки (последние ~2 СВ)" +
        ": собрано из <b>" + P + " проб</b>" + (sv ? " (" + sv + ")" : "") + (G ? ", всего <b>" + G + " хороших кристаллов</b>, брака отсеяно " + R : "") + "; по числу " + pc(blk.fines.n) + ", по площади " + pc(blk.fines.area) + ".</div>");
      if (G && G < 500) rows.push("<div>Хороших кристаллов мало (" + G + "): для надёжной оценки нужно хотя бы 500 (Faria 2003). Добавь проб или сократи паузу между ними.</div>");
      if (!G) rows.push("<div>Число кристаллов в этих пробах не записано (старые пробы) — у новых оно будет.</div>");
    }
    rows.push(exLine(b.size, "варки"));
    if (hasVol) {
      rows.push("<div><b>Объём</b> кристаллов на кадре в среднем: " + String(Number(b.vtot.m3.toPrecision(2))).replace(".", ",") + " мм³ (призма).</div>");
    }
    cvSetHtml(box, rows.join(""));
  }
  function wireBoilNav() {
    const hb = $("cvSieveHide");                                      // «скрыть крупнее 0,20»: остаётся только диапазон муки
    if (hb) {
      hb.checked = cvSieveOnlyFines;
      hb.addEventListener("change", () => { cvSieveOnlyFines = hb.checked; try { localStorage.setItem("microCvSieveOnlyFines", cvSieveOnlyFines ? "1" : "0"); } catch (e) { } cvRenderSieve(cvSieveLast, cvSieveScale); });
    }
    const mb = $("cvVolModelsBtn");
    if (mb) mb.addEventListener("click", () => { cvShowModels = !cvShowModels; try { localStorage.setItem("microCvShowModels", cvShowModels ? "1" : "0"); } catch (e) { } cvApplyModels(); });
    cvApplyModels();
    const setMode = (m) => {
      cvVolMode = m;
      try { localStorage.setItem("microCvVolMode", m); } catch (e) { }
      document.querySelectorAll("#cvVolNav [data-vmode]").forEach((b) => b.classList.toggle("is-active", b.dataset.vmode === m));
      const bx = $("cvBoilBox"); if (bx) bx.hidden = m === "probe";
      const aw = $("cvVolAutoWrap"); if (aw) aw.hidden = m !== "probe";
      if (m !== "probe") { cvRenderBoil(); cvLoadBoils(true); } else cvRenderScatter();
    };
    document.querySelectorAll("#cvVolNav [data-vmode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.vmode)));
    const va = $("cvVolAuto"); if (va) va.addEventListener("change", () => cvSetFollow(va.checked));
    const step = async (d) => {
      const i = cvBoilIdx(), j = i + d; if (i < 0 || j < 0) return;
      if (j >= cvBoils.length && !(await cvLoadMoreBoils())) { cvRenderBoil(); return; }
      if (j >= cvBoils.length) return;
      cvBoilSel = cvBoils[j].id; cvRenderBoil();
    };
    const o = $("cvBoilOlder"), n = $("cvBoilNewer");
    if (o) o.addEventListener("click", () => step(+1));
    if (n) n.addEventListener("click", () => step(-1));
    setMode(cvVolMode);
  }
  function cvRenderVolume(s) {
    if (cvVolMode !== "probe") { cvRenderBoil(); return; }
    const vp = (s && s.volume_pct) || {}, cfg = (s && s.volume_cfg) || {};
    cvRenderSieve(vp.sieve_fine, 1, cvSz(vp.mean_um, vp.het_pct));                    // мелкий рассев пробы — шкала общая для всех фаз
    cvRenderSieveTiles(null);
    cvShowSv("");
    document.querySelectorAll("#cvVolGrid [data-v]").forEach((el) => {
      const [model, kind] = el.dataset.v.split(".");
      el.textContent = fmtPct(model === "avg" ? cvAvg3({ m1: (vp.m1 || {})[kind], m2: (vp.m2 || {})[kind], m3: (vp.m3 || {})[kind] }) : (vp[model] ? vp[model][kind] : null));
      if (el.title) el.title = "";                    // у одной пробы интервала нет (подсказка — от режима «по варке»)
    });
    // мука не считается, пока СВ ниже «Мука с СВ» (кристаллы растут — неактуально): тогда прочерк и пояснение
    const finesOff = !!(s && s.volume && s.volume.fines_off);
    const st = $("cvVolState");
    if (st) st.textContent = finesOff ? "мука — с СВ " + (cfg.fines_from_sv != null ? cfg.fines_from_sv : "") : "";
    const lbl = $("cvVolLblFines"), fd = cfg.fines_um != null ? cfg.fines_um : cvFinesDiam();
    const side = cfg.fines_side_mm != null ? cfg.fines_side_mm : ($("cvFinesMm") || {}).value;
    if (lbl) {
      lbl.textContent = "Мука <" + (fd != null ? Math.round(fd) : "") + " мкм";
      lbl.title = "Площадь меньше " + side + " × " + side + " мм — это диаметр круга той же площади меньше " + (fd != null ? Math.round(fd) : "") + " мкм (расчётный порог)";
    }
    const calc = $("cvFinesCalc"); if (calc) calc.textContent = cvFinesCalcText();
    cvRenderVolNote(s, vp, cfg, finesOff);
  }
  // --- поля «Объём и мука»: критерий муки (сторона мм / объём мм³), три порога по подстадиям, применение по ✓ ---
  let cvVolCfg = {};
  const CV_VOL_SUB = { p1: "cvFinesP1", g1: "cvFinesG1", p2: "cvFinesP2", g2: "cvFinesG2" };         // свой порог муки фазы (пусто — авто)
  const CV_VOL_SCALE = { p1: "cvScaleP1", g1: "cvScaleG1", p2: "cvScaleP2", g2: "cvScaleG2" };       // масштаб сит и порога фазы, %
  const cvVolKey = (g) => (cvCrit === "volume" ? "fines_vol_" : "fines_side_") + g;
  const cvVolMain = () => (cvCrit === "volume" ? "fines_vol_mm3" : "fines_side_mm");
  const cvNum = (id) => { const e = $(id); return e && e.value !== "" ? parseFloat(e.value) : NaN; };
  function cvVolFill(vo) { cvVolCfg = vo || {}; cvCrit = cvVolCfg.fines_mode === "volume" ? "volume" : "side"; cvVolRender(true); }
  // fillShared — перезаписать и общие поля (СВ, k, масштабы); при переключении критерия их не трогаем
  function cvVolRender(fillShared) {
    const set = (id, v) => { const e = $(id); if (e) e.value = v == null || v === 0 ? "" : v; };
    if (fillShared) {
      const dv = (k, d) => (cvVolCfg[k] != null ? cvVolCfg[k] : d);          // нет в конфиге — дефолт сервера (cv_volume.DEFAULTS)
      set("cvKThick", dv("k_thick", 0.88));
      const sv = $("cvFinesSv"); if (sv) sv.value = dv("fines_from_sv", 88);
      CV_PHASES.forEach((p) => set(CV_VOL_SCALE[p], dv("phase_scale_" + p, CV_PHASE_SCALE[p])));
    }
    const vol = cvCrit === "volume", m = $("cvFinesMm");
    set("cvFinesMm", cvVolCfg[cvVolMain()] != null ? cvVolCfg[cvVolMain()] : (vol ? 0.006 : 0.2));
    CV_PHASES.forEach((g) => set(CV_VOL_SUB[g], cvVolCfg[cvVolKey(g)]));
    if (fillShared) {                                                       // плавный порог муки по времени с заводки
      const on = $("cvCurveOn"); if (on) on.checked = !!cvVolCfg.fines_curve_on;
      const ct = $("cvCurve"); if (ct) ct.value = cvCurveText(cvVolCfg.fines_curve);
    }
    [m, ...Object.values(CV_VOL_SUB).map($)].forEach((e) => { if (e) { e.step = vol ? "0.0005" : "0.01"; e.min = e === m ? (vol ? "0.0001" : "0.01") : "0"; } });
    const lbl = $("cvFinesLbl"); if (lbl) lbl.textContent = vol ? "Мука, мм³" : "Мука, мм";
    const vb = $("cvVol"); if (vb) vb.classList.toggle("is-crit-volume", vol);
    document.querySelectorAll("#cvFinesModeSeg button").forEach((b) => b.classList.toggle("is-active", b.dataset.mode === cvCrit));
    const c = $("cvFinesCalc"); if (c) c.textContent = cvFinesCalcText();
    cvVolMarkDirty();
  }
  // изменено ли что-то относительно сохранённого (в любом из полей) — тогда показываем ✓/✕
  function cvVolDirty() {
    const eq = (a, b) => (isNaN(a) && isNaN(b)) || Math.abs(a - b) < 1e-9;
    const eqU = (a, b) => eq(a, b) || (a > 0 && b > 0 && Math.abs(a - b) / Math.max(a, b) < 0.02);       // пороги в другой единице — с допуском на округление
    const cfg = cvVolCfg, saved = (k, d) => (cfg[k] != null ? Number(cfg[k]) : d);
    // Переключатель «по стороне / по объёму» — просмотр: сохранённые пороги переводим в показанную единицу и сравниваем в ней,
    // поэтому одно лишь переключение единицы изменением не считается (✓ не появляется); ✓ — только когда поменялось число.
    const savedMode = cfg.fines_mode === "volume" ? "volume" : "side";
    const unit = (v) => (v > 0 && savedMode !== cvCrit ? (cvCrit === "volume" ? cvSideToVol(v) : cvVolToSide(v)) : v);
    const sKey = (g) => (savedMode === "volume" ? "fines_vol_" : "fines_side_") + g;
    const rows = [["cvKThick", saved("k_thick", 0.88), eq], ["cvFinesSv", saved("fines_from_sv", 88), eq],
      ["cvFinesMm", unit(saved(savedMode === "volume" ? "fines_vol_mm3" : "fines_side_mm", savedMode === "volume" ? 0.006 : 0.2)), eqU]];
    CV_PHASES.forEach((g) => {
      rows.push([CV_VOL_SUB[g], unit(saved(sKey(g), 0)), eqU]);
      rows.push([CV_VOL_SCALE[g], saved("phase_scale_" + g, CV_PHASE_SCALE[g]), eq]);
    });
    const subIds = Object.values(CV_VOL_SUB);
    let dirty = false;
    const curveTyped = () => { const v = ($("cvCurve") || {}).value, p = cvCurveParse(v); return p ? cvCurveText(p) : "?" + v; };
    const onDirty = !!($("cvCurveOn") || {}).checked !== !!cfg.fines_curve_on, ptsDirty = curveTyped() !== cvCurveText(cfg.fines_curve);
    if ($("cvCurveOn")) $("cvCurveOn").classList.toggle("is-dirty", onDirty);
    if ($("cvCurve")) $("cvCurve").classList.toggle("is-dirty", ptsDirty);
    dirty = onDirty || ptsDirty;
    rows.forEach(([id, sv, cmp]) => {
      let v = cvNum(id); if (isNaN(v) && subIds.includes(id)) v = 0;
      const d = !cmp(v, sv); if ($(id)) $(id).classList.toggle("is-dirty", d); dirty = dirty || d;
    });
    return dirty;
  }
  // «≈ 0,006 мм³» / «≈ 0,2 мм» — тот же общий порог в другой единице, пока вводишь
  function cvFinesEqUpdate() {
    const e = $("cvFinesEq"); if (!e) return;
    const v = cvNum("cvFinesMm");
    e.textContent = v > 0 ? "≈ " + (cvCrit === "volume" ? cvFmtNum(cvVolToSide(v)) + " мм" : cvFmtNum(cvSideToVol(v)) + " мм³") : "";
  }
  // расчётные колонки таблицы фаз: сито 0,2 мм после масштаба и порог муки, который реально применится (свой или общий × масштаб)
  function cvPhaseTableUpdate() {
    const vol = cvCrit === "volume", general = cvNum("cvFinesMm"), f = (x) => String(Number(x.toPrecision(3))).replace(".", ",");
    CV_PHASES.forEach((p) => {
      const tr = document.querySelector('.micro-phase__table tr[data-ph="' + p + '"]'); if (!tr) return;
      const sc = (cvNum(CV_VOL_SCALE[p]) > 0 ? cvNum(CV_VOL_SCALE[p]) : CV_PHASE_SCALE[p]) / 100, own = cvNum(CV_VOL_SUB[p]);
      const edge = tr.querySelector('[data-c="edge"]'), fines = tr.querySelector('[data-c="fines"]'), ownEl = $(CV_VOL_SUB[p]);
      if (edge) edge.textContent = f(0.2 * sc);
      // порог: свой — как задан; иначе общий × масштаб (по диаметру: в режиме объёма объём × масштаб³)
      const eff = own > 0 ? own : (general > 0 ? (vol ? general * sc * sc * sc : general * sc) : NaN);
      if (fines) fines.textContent = isNaN(eff) ? "—" : f(eff);
      if (ownEl) ownEl.placeholder = isNaN(eff) || own > 0 ? "авто" : f(eff);
    });
    const h = $("cvPhOwnHead"); if (h) h.textContent = vol ? "свой, мм³" : "свой, мм";
    const h2 = $("cvPhEffHead"); if (h2) h2.textContent = vol ? "мука <, мм³" : "мука <, мм";
  }
  function cvCurveSync() {            // плавный порог включён: «свой» порог и «мука <» в таблице фаз не действуют (остаются только сита), точки доступны
    const on = !!($("cvCurveOn") || {}).checked, vb = $("cvVol");
    if (vb) vb.classList.toggle("is-curve", on);
    const ct = $("cvCurve"); if (ct) ct.disabled = !on;
  }
  function cvVolMarkDirty() { cvCurveSync(); cvPhaseTableUpdate(); cvFinesEqUpdate(); const box = $("cvVolApply"); if (box && !box.classList.contains("is-busy")) box.hidden = !cvVolDirty(); }
  // плавный порог муки: «минута:мкм» через запятую ↔ [[мин, мкм], …] (как cv_volume.parse_fines_curve)
  const CV_CURVE_DEFAULT = [[0, 20], [81, 203]];                 // линейно от 10 % до общего порога 203 мкм к 81-й минуте (как cv_volume.FINES_CURVE_DEFAULT)
  const cvCurveText = (c) => (Array.isArray(c) && c.length >= 2 ? c : CV_CURVE_DEFAULT).map((p) => p[0] + ":" + p[1]).join(", ");
  function cvCurveParse(text) {
    const pts = []; const re = /(\d+(?:\.\d+)?)\s*[:=]\s*(\d+(?:\.\d+)?)/g; let m;
    while ((m = re.exec(text || ""))) pts.push([parseFloat(m[1]), parseFloat(m[2])]);
    if (pts.length < 2 || pts.some((p) => p[1] <= 0) || pts.some((p, i) => i && p[0] <= pts[i - 1][0])) return null;
    return pts;
  }
  function cvVolPayload() {
    const k = cvNum("cvKThick"), fs = cvNum("cvFinesSv"), fm = cvNum("cvFinesMm");
    if (!(fm > 0) || !(k > 0) || !(fs >= 0)) return null;
    const vo = { fines_mode: cvCrit, fines_from_sv: fs, k_thick: k, [cvVolMain()]: fm };
    const cOn = !!($("cvCurveOn") || {}).checked, cPts = cvCurveParse(($("cvCurve") || {}).value);
    if (cOn && !cPts) { const e = $("cvCurve"); if (e) e.classList.add("is-dirty"); return null; }     // плавный порог включён, а точки не разобрались — не сохраняем
    vo.fines_curve_on = cOn; vo.fines_curve = cPts || CV_CURVE_DEFAULT;
    for (const g of CV_PHASES) {
      const v = cvNum(CV_VOL_SUB[g]); vo[cvVolKey(g)] = v > 0 ? v : 0;
      const sc = cvNum(CV_VOL_SCALE[g]); vo["phase_scale_" + g] = sc > 0 ? sc : CV_PHASE_SCALE[g];
    }
    return vo;
  }
  // пересчёт журнала по кадрам идёт на сервере в фоне — ждём окончания, не блокируя страницу
  async function cvWaitRecompute(msg) {
    for (let i = 0; i < 600; i++) {
      await new Promise((r) => setTimeout(r, 700));
      try { const st = await (await fetch("/api/cv/recompute_state")).json(); if (!st.running) return; } catch (e) { return; }
      if (msg && i === 2) msg.textContent = "пересчёт проб…";
    }
  }
  function wireVolNoteBtn() {
    const btn = $("cvVolNoteBtn"), box = $("cvVolNote"); if (!btn || !box) return;
    let shown = true; try { shown = localStorage.getItem("microCvVolNote") !== "0"; } catch (e) { }
    const apply = () => { box.hidden = !shown; btn.classList.toggle("is-on", shown); };
    btn.addEventListener("click", () => { shown = !shown; try { localStorage.setItem("microCvVolNote", shown ? "1" : "0"); } catch (e) { } apply(); });
    apply();
    // глазок у «Фазы варки»: таблица порогов и сит скрыта, пока не нажмёшь (по умолчанию скрыта); выбор запоминается
    const eye = $("cvPhaseEye"), tbl = $("cvPhaseBody");
    if (eye && tbl) {
      let open = false; try { open = localStorage.getItem("microCvPhaseOpen") === "1"; } catch (e) { }
      const show = () => { tbl.hidden = !open; eye.classList.toggle("is-on", open); eye.setAttribute("aria-pressed", open ? "true" : "false"); };
      eye.addEventListener("click", () => { open = !open; try { localStorage.setItem("microCvPhaseOpen", open ? "1" : "0"); } catch (e) { } show(); });
      show();
    }
  }
  function wireVolumeFields() {
    wireVolNoteBtn();
    const ids = ["cvFinesMm", "cvKThick", "cvFinesSv", ...Object.values(CV_VOL_SUB), ...Object.values(CV_VOL_SCALE)];
    ids.forEach((id) => { const e = $(id); if (e) e.addEventListener("input", () => { const c = $("cvFinesCalc"); if (c) c.textContent = cvFinesCalcText(); cvVolMarkDirty(); }); });
    ["cvCurveOn", "cvCurve"].forEach((id) => { const e = $(id); if (e) e.addEventListener(id === "cvCurveOn" ? "change" : "input", () => { cvCurveSync(); cvVolMarkDirty(); }); });
    document.querySelectorAll("#cvFinesModeSeg button").forEach((b) => b.addEventListener("click", () => {
      if (b.dataset.mode === cvCrit) return;
      // значения не теряем, а переводим в другую единицу (порог тот же): мм ↔ мм³
      const conv = b.dataset.mode === "volume" ? cvSideToVol : cvVolToSide;
      const ids = ["cvFinesMm", ...Object.values(CV_VOL_SUB)];
      const old = ids.map((id) => cvNum(id));
      cvCrit = b.dataset.mode; cvVolRender(false);
      ids.forEach((id, i) => { const e = $(id); if (e && old[i] > 0) e.value = String(Number(conv(old[i]).toPrecision(4))); });
      const c = $("cvFinesCalc"); if (c) c.textContent = cvFinesCalcText();
      cvVolMarkDirty(); cvFinesEqUpdate();
    }));
    const ok = $("cvVolOk"), no = $("cvVolNo"), box = $("cvVolApply"), msg = $("cvVolMsg");
    if (no) no.addEventListener("click", () => { cvCrit = cvVolCfg.fines_mode === "volume" ? "volume" : "side"; cvVolRender(true); });
    // применить поля: сохранить на сервер, дождаться фонового пересчёта журнала, перерисовать варки
    let applying = false;
    async function applyVol() {
      if (!cvSettingsLoaded || applying) return;
      const vo = cvVolPayload(); if (!vo) { if (msg) msg.textContent = "проверь значения"; return; }
      applying = true;
      box.classList.add("is-busy"); box.hidden = false; if (msg) msg.textContent = "применяю…";
      try {
        const r = await fetch("/api/cv/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ volume: vo }) });
        const d = await r.json();
        cvVolCfg = Object.assign({}, cvVolCfg, vo);
        if (d && d.recompute) await cvWaitRecompute(msg);
        cvLoadBoils(true); cvRefresh();
      } catch (e) { if (msg) msg.textContent = "не применилось: " + e.message; }
      box.classList.remove("is-busy"); if (msg && msg.textContent === "применяю…" || (msg && msg.textContent === "пересчёт проб…")) msg.textContent = "";
      applying = false; cvVolMarkDirty();       // поля НЕ перерисовываем: пока шло применение, ты мог ввести ещё — не затираем набранное
    }
    if (ok) ok.addEventListener("click", applyVol);
    // таблица фаз (сита, % и свой порог) — как остальные поля: набрал → появилась ✓ → нажал ✓ (или Enter в поле). Само ничего не применяется:
    // ни по таймеру, ни при уходе из поля, ни от стрелок ▲▼
    [...Object.values(CV_VOL_SCALE), ...Object.values(CV_VOL_SUB)].forEach((id) => {
      const e = $(id); if (!e) return;
      e.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); if (cvVolDirty()) applyVol(); } });
    });
  }

  // --- оверлей поверх чистого кадра: слои по группам, подсветка формы кристалла под мышкой ---
  const CV_GROUP_NAMES = { small: "малая", medium: "средняя", large: "большая", reject: "брак", suspect: "вытянутый (не брак)", cut: "обрезан краем кадра или швом нарезки — не в рассеве", bubble: "пузырь воздуха (ровный круг) — не кристалл, не в рассеве" };
  const CV_GROUP_COLOR = { small: "#1d9e75", medium: "#378add", large: "#ba7517", reject: "#e24b4a", suspect: "#6ad1f5", cut: "#9aa3ad", bubble: "#e0b04a" };
  const CV_LAYERS_KEY = "microCvLayers";
  let cvLayers = { small: true, medium: true, large: true, reject: true, suspect: true, cut: true, bubble: true, sizes: false, conf: false, frac: true, detail: true, hint: true };
  // порог уверенности из поля вкладки CV: кристаллы с conf ниже него скрываем (живой предпросмотр «а если поднять?»)
  function cvConfThr() { const e = $("cvConf"); const v = e && e.value !== "" ? parseFloat(e.value) : NaN; return isNaN(v) ? 0 : v; }
  // скрыт порогом уверенности: общий порог или (крупный объект) порог для крупных — как в разборе (cv_analyzer, conf_big)
  // граница «крупного» для защиты — как в разборе (cv_analyzer._drop_big_unsure): k × медиана уверенных целых объектов кадра, не меньше 150 мкм
  function cvBigLimit(big, k) {
    const whole = cvCurObjects.filter((o) => o.group !== "cut" && o.size_um != null);
    let base = whole.filter((o) => o.conf != null && o.conf >= big).map((o) => o.size_um);
    if (!base.length) base = whole.map((o) => o.size_um);
    if (!base.length) return Infinity;
    base.sort((a, b) => a - b);
    const m = base.length % 2 ? base[(base.length - 1) / 2] : (base[base.length / 2 - 1] + base[base.length / 2]) / 2;
    return Math.max(k * m, 150);
  }
  function cvConfHidden(o) {
    if (o.conf == null) return false;
    if (o.conf < cvConfThr()) return true;
    const n = (id) => { const e = $(id); const v = e && e.value !== "" ? parseFloat(e.value) : NaN; return isNaN(v) ? 0 : v; };
    const big = n("cvConfBig");
    return big > 0 && o.size_um != null && o.conf < big && o.size_um >= cvBigLimit(big, n("cvConfBigK") || 4);
  }
  let cvCurClean = false;       // текущий кадр чистый (контуры рисуем сами); false — старая проба с «впечёнными»
  let cvHoverObj = null;        // кристалл под мышкой (подсвечиваем форму)
  let cvFocus = null;           // {key: "ts#кадр", i} — кристалл, на который перешли с плитки (подсвечен до движения мыши по кадру)

  // где внутри <img> лежит сама картинка (object-fit: contain даёт поля по бокам/сверху)
  function cvImgGeom() {
    const ov = $("cvOverlay"); if (!ov || !ov.naturalWidth || !ov.clientWidth) return null;
    const bw = ov.clientWidth, bh = ov.clientHeight;
    const sc = Math.min(bw / ov.naturalWidth, bh / ov.naturalHeight);
    return { sc, ox: (bw - ov.naturalWidth * sc) / 2, oy: (bh - ov.naturalHeight * sc) / 2, bw, bh };
  }
  // Классификация кристалла по ТЕКУЩИМ порогам вкладки «CV» (поменял порог — оверлей сразу перекрасился,
  // без повторного прогона модели; сохранённый рассев пробы обновится при следующем разборе).
  // Причина дефекта определяется ВСЕГДА (и подписывается красным), в «% брака» идёт с порога по СВ — это
  // решает сервер при разборе. Правила зеркалят cv_analyzer._defect; размер-брак (tiny/huge) берём от сервера.
  const CV_REASONS = {
    needle: { name: "игла", cause: "раффиноза — приходит с сырьём (старая, подмороженная свёкла)", todo: "уваркой не убрать; снизить пересыщение, смотреть качество и хранение свёклы" },
    aggregate: { name: "сросток", cause: "высокое пересыщение, плохое перемешивание, много центров при заводке", todo: "вести по СВ и t, усилить циркуляцию, не переуваривать" },
    crooked: { name: "кривой", cause: "высокий фон несахаров, низкая чистота утфеля", todo: "поднять чистоту сиропа; держать стабильные t и циркуляцию" },
    tiny: { name: "мелочь (<0,25 мм)", cause: "слишком много центров при заводке", todo: "проверить дозировку затравки и СВ заводки" },
    huge: { name: "слишком крупный (>1,2 мм)", cause: "возможно сросток", todo: "проверить кристалл на срастание" },
  };
  // причины брака красятся по-разному (в «брак» идут вместе); в cv_analyzer.DEFECT_COLORS — те же цвета для миниатюры
  const CV_REASON_COLOR = { aggregate: "#ec5fa6", needle: "#ff7a2f", crooked: "#9a6cf0" };   // розовый / оранжевый / фиолетовый
  const CV_NOTCH_MAX = 5;
  function cvClassify(o) {
    if (o.group === "cut") return { layer: "cut", reason: null };
    if (o.group === "bubble") return { layer: "bubble", reason: null };
    const tM = (() => { const e = $("cvShapeMin"); const v = e && e.value !== "" ? parseFloat(e.value) : NaN; return isNaN(v) ? 0 : v; })();   // «Форму судить от, мкм»
    const judge = !(tM > 0 && o.size_um < tM);       // мельче порога форму не судим: ни сростка, ни иглы, ни кривого
    if (o.members > 1 && judge) return { layer: "reject", reason: "aggregate" };   // склеен из нескольких масок
    const thr = (id) => { const e = $(id); return e && e.value !== "" ? parseFloat(e.value) : null; };
    const tC = thr("cvMinCirc"), tS = thr("cvMinSol"), tA = thr("cvMaxAspect"), tU = thr("cvSuspect"), gS = thr("cvSmallMax"), gM = thr("cvMediumMax");
    if (o.circularity == null || [tC, tS, tA, gS, gM].some((v) => v == null || isNaN(v)))
      return { layer: o.defect ? "reject" : (o.suspect ? "suspect" : o.group), reason: o.defect || null };
    const n = o.notches || 0;
    let reason = null;
    if (!judge) reason = (o.defect === "tiny" || o.defect === "huge") ? o.defect : null;
    else if (o.aspect > tA) reason = "needle";
    else if (n >= 1 && n <= CV_NOTCH_MAX && (n >= 2 || o.solidity < tS)) reason = "aggregate";
    else if (n > CV_NOTCH_MAX || o.solidity < tS || o.circularity < tC) reason = "crooked";
    else if (o.defect === "tiny" || o.defect === "huge") reason = o.defect;
    if (reason) return { layer: "reject", reason };
    if (tU != null && !isNaN(tU) && o.aspect > tU) return { layer: "suspect", reason: null, suspect: true };
    return { layer: o.size_um < gS ? "small" : (o.size_um < gM ? "medium" : "large"), reason: null };
  }
  function cvGroupOf(o) { return cvClassify(o).layer; }
  // цвет контура: у брака — по причине (мелочь/крупный остаются красными), у остальных — цвет группы
  function cvColorOf(o) {
    const c = cvClassify(o);
    return (c.layer === "reject" && CV_REASON_COLOR[c.reason]) || CV_GROUP_COLOR[c.layer] || "#ccc";
  }
  function cvDrawOverlay() {
    const cv = $("cvOverlayCanvas"), ov = $("cvOverlay"); if (!cv || !ov) return;
    // верх картинки в карточке — к нему привязаны листалка кадров и кнопка fullscreen (над
    // картинкой в режиме CV стоит ряд слоёв, его высота зависит от ширины окна)
    const card = document.querySelector(".micro-cam-card");
    if (card && !ov.hidden && ov.offsetTop) card.style.setProperty("--cv-img-top", ov.offsetTop + "px");
    const g = cvCurClean && !ov.hidden ? cvImgGeom() : null;
    if (!g) { cv.hidden = true; return; }
    cv.hidden = false;
    const dpr = window.devicePixelRatio || 1;
    cv.style.left = ov.offsetLeft + "px"; cv.style.top = ov.offsetTop + "px";
    cv.style.width = g.bw + "px"; cv.style.height = g.bh + "px";
    if (cv.width !== Math.round(g.bw * dpr) || cv.height !== Math.round(g.bh * dpr)) {
      cv.width = Math.round(g.bw * dpr); cv.height = Math.round(g.bh * dpr);
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, g.bw, g.bh);
    const path = (poly) => {
      ctx.beginPath();
      poly.forEach((p, i) => { const x = g.ox + p[0] * g.sc, y = g.oy + p[1] * g.sc; if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
      ctx.closePath();
    };
    ctx.lineJoin = "round";
    let hiddenByConf = 0;
    cvCurObjects.forEach((o) => {
      if (!o.poly || o.poly.length < 3) return;
      if (cvConfHidden(o)) { hiddenByConf++; return; }
      if (o === cvHoverObj) return;
      const gr = cvGroupOf(o); if (!cvLayers[gr]) return;
      ctx.strokeStyle = cvColorOf(o); ctx.lineWidth = 1.5;
      ctx.setLineDash(gr === "suspect" ? [5, 3] : []);
      path(o.poly); ctx.stroke(); ctx.setLineDash([]);
      if (cvLayers.sizes && gr !== "reject" && gr !== "cut" && gr !== "bubble") {
        ctx.fillStyle = CV_GROUP_COLOR[gr]; ctx.font = "10px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(String(Math.round(o.size_um)), g.ox + o.cx * g.sc, g.oy + o.cy * g.sc);
      }
      if (cvLayers.conf && o.conf != null) {         // уверенность модели на кристалле; сомнительные — красным
        ctx.fillStyle = o.conf < 0.5 ? "#ff8a80" : "#e7eefb"; ctx.font = "10px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(o.conf.toFixed(2), g.ox + o.cx * g.sc, g.oy + o.cy * g.sc + (cvLayers.sizes ? 11 : 0));
      }
    });
    const cn = $("cvConfHidden"); if (cn) cn.textContent = hiddenByConf ? "скрыто по порогу conf: " + hiddenByConf : "";
    // зоны разломов (подтверждённые по серии кадров); в режиме правки — ещё кандидаты и рисуемая зона
    if (cvLayers.frac || cvFracEdit.on) {
      const fr = (cvView && cvView.fracture) || {};
      if (cvFracEdit.on) (fr.candidates || []).forEach((z) => {
        if (!z.poly || z.poly.length < 3) return;
        ctx.strokeStyle = "#ffa21a"; ctx.lineWidth = 2; ctx.setLineDash([3, 4]);
        path(z.poly); ctx.stroke(); ctx.setLineDash([]);
        ctx.fillStyle = "#ffa21a"; ctx.font = "bold 11px sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
        ctx.fillText("кандидат " + (z.conf != null ? z.conf.toFixed(2) : ""), g.ox + z.bbox[0] * g.sc, g.oy + z.bbox[1] * g.sc - 3);
      });
      (fr.zones || []).forEach((z) => {
        if (!z.poly || z.poly.length < 3) return;
        const manual = z.src === "manual" || z.src === "promoted";
        ctx.strokeStyle = manual ? "#ff2d95" : "#ff3b30"; ctx.lineWidth = 2.5; ctx.setLineDash(manual ? [] : [7, 4]);
        path(z.poly); ctx.stroke(); ctx.setLineDash([]);
        if (cvFracEdit.on) {
          ctx.globalAlpha = 0.14; ctx.fillStyle = ctx.strokeStyle; path(z.poly); ctx.fill(); ctx.globalAlpha = 1;
          ctx.fillStyle = ctx.strokeStyle; ctx.font = "bold 11px sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
          ctx.fillText((z.src === "manual" ? "мой разлом" : z.src === "promoted" ? "принят" : "разлом " + (z.conf != null ? z.conf.toFixed(2) : "")) + " · клик — удалить",
            g.ox + z.bbox[0] * g.sc, g.oy + z.bbox[1] * g.sc - 3);
        }
      });
      if (cvFracEdit.on && cvFracEdit.pts.length) {                       // зона, которую рисуют сейчас
        ctx.strokeStyle = "#2dd4bf"; ctx.fillStyle = "#2dd4bf"; ctx.lineWidth = 2;
        ctx.beginPath();
        cvFracEdit.pts.forEach((p, i) => { const x = g.ox + p[0] * g.sc, y = g.oy + p[1] * g.sc; if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
        if (cvFracEdit.mouse) ctx.lineTo(g.ox + cvFracEdit.mouse[0] * g.sc, g.oy + cvFracEdit.mouse[1] * g.sc);
        ctx.stroke();
        cvFracEdit.pts.forEach((p) => { ctx.beginPath(); ctx.arc(g.ox + p[0] * g.sc, g.oy + p[1] * g.sc, 4, 0, Math.PI * 2); ctx.fill(); });
      }
    }
    // кристалл под мышкой — поверх всего: заливка формы + жирный контур
    const h = cvHoverObj;
    if (h && h.poly && h.poly.length >= 3) {
      const col = cvColorOf(h) || "#fff";
      path(h.poly);
      ctx.globalAlpha = 0.3; ctx.fillStyle = col; ctx.fill(); ctx.globalAlpha = 1;
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 4; ctx.stroke();
      ctx.strokeStyle = col; ctx.lineWidth = 2.5; ctx.stroke();
    }
  }
  function cvPointInPoly(poly, x, y) {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const xi = poly[i][0], yi = poly[i][1], xj = poly[j][0], yj = poly[j][1];
      if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }
  function wireLayers() {
    try { Object.assign(cvLayers, JSON.parse(localStorage.getItem(CV_LAYERS_KEY) || "{}")); } catch (e) { }
    document.querySelectorAll("#cvLayers input, #cvOpts input").forEach((c) => {
      if (c.value in cvLayers) c.checked = !!cvLayers[c.value];
      c.addEventListener("change", () => {
        cvLayers[c.value] = c.checked;
        try { localStorage.setItem(CV_LAYERS_KEY, JSON.stringify(cvLayers)); } catch (e) { }
        cvDrawOverlay();
      });
    });
    // пороги на вкладке «CV» → оверлей перекрашивается сразу
    ["cvMinCirc", "cvMinSol", "cvMaxAspect", "cvSuspect", "cvSmallMax", "cvMediumMax", "cvConf", "cvConfBig", "cvConfBigK"].forEach((id) => {
      const e = $(id); if (e) e.addEventListener("input", cvDrawOverlay);
    });
    const ov = $("cvOverlay");
    if (ov) {
      ov.addEventListener("load", cvDrawOverlay);
      if (window.ResizeObserver) new ResizeObserver(cvDrawOverlay).observe(ov);
    }
    window.addEventListener("resize", cvDrawOverlay);
    document.addEventListener("fullscreenchange", () => setTimeout(cvDrawOverlay, 60));
  }

  // причины брака и вытянутые под рассевом: счётчики всегда; в «брак» они идут с порога по СВ
  function cvRenderReasons(s, probeSv) {
    const box = $("cvReasons"); if (!box) return;
    const rs = s.reasons || {};
    const rows = ["needle", "aggregate", "crooked", "tiny", "huge"].filter((k) => k in rs && (rs[k] > 0 || k === "needle" || k === "aggregate" || k === "crooked"));
    let html = "";
    if (s.reject_active === false)
      html += '<div class="note">СВ ' + (probeSv != null ? probeSv : (s.sv != null ? s.sv : "—")) + ' — выше «Брак до СВ»: брак не считается, дефектные кристаллы в расчёт не берутся (только хорошие)</div>';
    rows.forEach((k) => {
      const n = Math.round((rs[k] || 0) * 10) / 10;
      html += '<div class="rs' + (n ? "" : " is-zero") + '" title="' + CV_REASONS[k].cause + ' — ' + CV_REASONS[k].todo + '"><i style="background:' + (CV_REASON_COLOR[k] || "#e24b4a") + '"></i><span>' + CV_REASONS[k].name + '</span><b>' + n + '</b></div>';
    });
    const su = Math.round((s.suspect || 0) * 10) / 10;
    html += '<div class="rs' + (su ? "" : " is-zero") + '" title="Вытянутые 1,6–3,0: не брак, но рост доли — предупреждение"><i style="background:#6ad1f5"></i><span>вытянутые (не брак)</span><b>' + su + '</b></div>';
    box.innerHTML = html;
  }

  // --- лента проб слева от окна (новая сверху) + кадры выбранной пробы ---
  function cvOverlaySrc(ts, idx) {
    // проба неизменна → без анти-кэша: браузер кэширует, картинка не перегружается каждые 5 с
    return "/api/cv/overlay?" + [cvSerialQ(), "ts=" + encodeURIComponent(ts), "idx=" + idx].filter(Boolean).join("&");
  }
  function cvThumbSrc(ts) {
    return "/api/cv/thumb?" + [cvSerialQ(), "ts=" + encodeURIComponent(ts)].filter(Boolean).join("&");
  }
  // «2026-10-03_22_47_43» → «22:47:43» (withDate: «03.10 22:47:43»)
  function cvTsLabel(ts, withDate) {
    const m = String(ts || "").match(/^(\d{4})-(\d{2})-(\d{2})_(\d{2})_(\d{2})_(\d{2})$/);
    if (!m) return String(ts || "");
    const t = m[4] + ":" + m[5] + ":" + m[6];
    return withDate ? m[3] + "." + m[2] + " " + t : t;
  }
  // подпись пробы при наведении: когда, стадия варки, сколько кристаллов, средний размер
  function cvSampleTitle(s) {
    const sm = s.summary || {}, sz = sm.size_um || {}, fr = s.fracture || {};
    const parts = [cvTsLabel(s.ts, true)];
    if (s.stage != null) parts.push("стадия " + s.stage);
    if (s.sv != null) parts.push("СВ " + s.sv);
    if (sm.count != null) parts.push(Math.round(sm.count) + " крист.");
    if (sz.mean != null) parts.push("ср. " + sz.mean + " мкм");
    if (s.frames) parts.push("кадров " + s.frames);
    if (fr.has_fracture) parts.push("разлом");
    const ap = s.approach;                     // подвод пробы: аналоговый датчик (1271), энкодер, расчётная, зазор строки таблицы
    if (ap && ap.ai != null) {
      const n = (v) => (v == null ? "—" : Math.round(v));
      parts.push("подвод: аналог (ср. из 3) " + n(ap.ai) + ", энкодер " + n(ap.enc) + ", расч. " + n(ap.calc) + " мкм; зазор " + n(ap.sp_row) + (ap.row != null ? " (строка " + ap.row + ")" : "") + (ap.timeout ? " · не доехал" : ""));
    }
    return parts.join(" · ");
  }
  function cvRenderStrip() {
    const wrap = $("cvStrip"); if (!wrap) return;
    // НЕ перестраиваем ленту целиком: новые пробы вставляются сверху, исчезнувшие (ротация) убираются,
    // остальные элементы остаются на месте — браузер сохраняет позицию прокрутки, и то, что ты
    // рассматриваешь, просто сдвигается ниже, а не «улетает».
    const have = new Map([...wrap.querySelectorAll(".micro-cv-strip__item")].map((b) => [b.dataset.ts, b]));
    const want = new Set(cvSamples.map((s) => s.ts));
    have.forEach((b, ts) => { if (!want.has(ts)) { b.remove(); have.delete(ts); } });
    let prevEl = null;                         // вставляем по порядку: новая проба — над предыдущей
    cvSamples.forEach((s) => {
      let b = have.get(s.ts);
      if (!b) {
        b = document.createElement("button");
        b.type = "button"; b.className = "micro-cv-strip__item"; b.dataset.ts = s.ts;
        b.title = cvSampleTitle(s);
        const im = document.createElement("img"); im.alt = ""; im.loading = "lazy"; im.src = cvThumbSrc(s.ts);      // миниатюры подгружаются по мере прокрутки
        const cap = document.createElement("span");
        // строки: время · стадия; ниже СВ (Brix) пробы и справа от него аналоговый датчик подвода, мкм (среднее по 3 замерам) — при каких значениях сделана проба
        cap.textContent = cvTsLabel(s.ts).slice(0, 5) + (s.stage != null ? " · ст." + s.stage : "")
          + (s.sv != null || (s.approach && s.approach.ai != null)
            ? "\n" + [s.sv != null ? "СВ " + String(Number(s.sv).toFixed(1)).replace(".", ",") : null,
                      s.approach && s.approach.ai != null ? Math.round(s.approach.ai) : null].filter((v) => v != null).join(" · ")
            : "");
        b.appendChild(im); b.appendChild(cap);
        b.addEventListener("click", () => cvSelectProbe(s.ts));
        wrap.insertBefore(b, prevEl ? prevEl.nextSibling : wrap.firstChild);
      }
      b.classList.toggle("has-frac", !!(s.fracture && s.fracture.has_fracture));     // проба с разломом — красная полоска снизу
      prevEl = b;
    });
    wrap.hidden = !cvSamples.length;
    const cur = cvView && cvView.ts;
    wrap.querySelectorAll(".micro-cv-strip__item").forEach((b) => b.classList.toggle("is-active", b.dataset.ts === cur));
  }
  // выбрать пробу из ленты → показать её в окне «Комп. зрение». Выбранная проба ЗАКРЕПЛЯЕТСЯ: новые
  // пробы в окно сами не прыгают (они появляются в ленте сверху). Вернуть слежение — кнопка «авто».
  async function cvSelectProbe(ts) {
    const latest = cvLastResult && cvLastResult.ts;
    let r = (ts === latest) ? cvLastResult : null;
    if (!r) {
      try { r = await api("/api/cv/result?" + [cvSerialQ(), "ts=" + encodeURIComponent(ts)].filter(Boolean).join("&")); }
      catch (e) { r = null; }
    }
    if (!r || r.empty) return;
    cvView = r; cvViewPinned = true;
    cvGalIdx = 0; cvWinOn = true;              // переключаем верхнее окно в «Комп. зрение»
    cvRenderScatter(); cvRenderStrip(); cvShowFrame();
  }
  // плитка «самый крупный / самый большой сросток»: клик — кадр пробы с этим кристаллом и его подсветка.
  // at = [номер кадра, номер объекта в objects_N.json]; у старых проб места нет — плитка не кликается
  function cvGoTile(id, at) {
    const e = $(id); if (!e) return;
    e.classList.toggle("is-go", !!at);
    e.onclick = at ? () => cvFocusObject(at[0], at[1]) : null;
  }
  function cvFocusObject(idx, i) {
    const pos = cvViewFrames().findIndex((f, k) => (f.idx != null ? f.idx : k) === idx);
    if (pos < 0 || !cvView) return;
    cvFocus = { key: cvView.ts + "#" + idx, i: i };
    cvGalIdx = pos; cvWinOn = true;
    const ov = $("cvOverlay");
    if (ov && ov.dataset.key === cvFocus.key && cvCurObjects.length) { cvHoverObj = cvCurObjects[i] || null; }
    cvShowFrame();
  }
  function cvViewFrames() { return ((cvView && cvView.frames) || []).filter((f) => f.overlay); }
  function cvShowFrame() {
    const ov = $("cvOverlay"); if (!ov) return;
    const pager = $("cvPager"), posEl = $("cvGalPos");
    cvSyncFollowBtn();
    const frames = cvViewFrames();
    if (!frames.length) { if (pager) pager.hidden = true; if (cvWinOn) applyWinMode(); return; }
    cvGalIdx = Math.max(0, Math.min(cvGalIdx, frames.length - 1));
    const ts = cvView.ts, idx = frames[cvGalIdx].idx != null ? frames[cvGalIdx].idx : cvGalIdx;
    const key = ts + "#" + idx;
    cvCurClean = frames[cvGalIdx].clean === true;
    if (ov.dataset.key !== key) {              // кадр сменился — грузим; иначе картинку не дёргаем
      ov.dataset.key = key;
      cvGalNote(true, "");                     // сообщение прошлого кадра («✓ сохранено») не тащим на новый
      ov.src = cvOverlaySrc(ts, idx);
      cvLoadObjects(ts, idx);                  // объекты кадра для наведения (размер/форма)
    }
    if (posEl) posEl.textContent = cvTsLabel(ts) + " · " + (cvGalIdx + 1) + "/" + frames.length;
    if (pager) pager.hidden = false;
    if (cvWinOn) applyWinMode();
    cvDrawOverlay();
  }
  // объекты кадра для наведения и отрисовки (bbox/size_um/форма/контур)
  function cvLoadObjects(ts, idx) {
    cvCurObjects = []; cvHoverObj = null; cvDrawOverlay();
    const q = [cvSerialQ(), "ts=" + encodeURIComponent(ts), "idx=" + idx].filter(Boolean).join("&");
    const key = ts + "#" + idx;
    api("/api/cv/objects?" + q).then((r) => {
      if ($("cvOverlay").dataset.key !== key) return;       // успели переключить кадр
      cvCurObjects = (r && r.objects) || [];
      if (cvFocus && cvFocus.key === key) cvHoverObj = cvCurObjects[cvFocus.i] || null;    // переход с плитки — подсветить кристалл
      cvDrawOverlay();
    }).catch(() => {});
  }
  // наведение на кристалл в окне CV → подсветка его формы + тултип с размером/формой
  function wireHoverTip() {
    const ov = $("cvOverlay"), tip = $("cvHoverTip"), card = document.querySelector(".micro-cam-card");
    if (!ov || !tip || !card) return;
    const setHover = (o) => { if (o !== cvHoverObj) { cvHoverObj = o; cvDrawOverlay(); } };
    ov.addEventListener("mousemove", (e) => {
      const g = cvImgGeom();
      if (!cvWinOn || !cvCurObjects.length || !g || cvFracEdit.on) { tip.hidden = true; setHover(null); return; }
      const r = ov.getBoundingClientRect();
      const ix = (e.clientX - r.left - g.ox) / g.sc, iy = (e.clientY - r.top - g.oy) / g.sc;
      // самый маленький объект под курсором (кристаллы могут лежать друг на друге): по контуру,
      // а у старых проб без контура — по прямоугольнику. Скрытые слои не ловим.
      let best = null, bestArea = Infinity;
      for (const o of cvCurObjects) {
        const b = o.bbox; if (!b) continue;
        if (ix < b[0] || ix > b[0] + b[2] || iy < b[1] || iy > b[1] + b[3]) continue;
        if (cvCurClean && !cvLayers[cvGroupOf(o)]) continue;
        if (cvConfHidden(o)) continue;
        if (o.poly && o.poly.length >= 3 && !cvPointInPoly(o.poly, ix, iy)) continue;
        const a = b[2] * b[3];
        if (a < bestArea) { bestArea = a; best = o; }
      }
      setHover(best);
      if (!best) { tip.hidden = true; return; }
      const cls = cvClassify(best), gr = CV_GROUP_NAMES[cls.layer] || best.group;
      const rs = cls.reason && CV_REASONS[cls.reason];
      const grp = best.members > 1 ? " · сросток из " + best.members + " кристаллов (маски соприкасаются)"
        : (best.seam_merged ? " · склеен из " + best.seam_merged + " частей по шву нарезки" : "");
      // «подсказка» — как появился и что делать (включается отдельно от «подробно»)
      const why = rs ? '<span class="why"><b>Как появился:</b> ' + rs.cause + '.<br><b>Что делать:</b> ' + rs.todo + '.</span>'
        : (cls.layer === "suspect" ? '<span class="why">Вытянутый, но не игла. Следи за долей таких: рост — сигнал про глюкозу/раффинозу.</span>' : "");
      const tag = rs ? ' · <b style="color:' + cvColorOf(best) + '">' + rs.name + '</b>'
        : (cls.layer === "suspect" ? ' · <b style="color:#6ad1f5">вытянутый</b>' : "");
      // форма: округлость / выпуклость / вытянутость; значение за текущим порогом (поля вкладки
      // «CV») подсвечиваем — видно, из-за чего кристалл ушёл в брак и куда двигать порог
      const thr = (id) => { const e = $(id); return e && e.value !== "" ? parseFloat(e.value) : null; };
      const mark = (v, bad) => bad ? '<span class="is-bad">' + v + "</span>" : v;
      const tC = thr("cvMinCirc"), tS = thr("cvMinSol"), tA = thr("cvMaxAspect");
      const shape = best.circularity == null ? "" : "<br>округл. " + mark(best.circularity.toFixed(2), tC != null && best.circularity < tC) +
        " · выпукл. " + mark(best.solidity.toFixed(2), tS != null && best.solidity < tS) +
        " · вытянут. " + mark(best.aspect.toFixed(1), tA != null && best.aspect > tA) +
        (best.conf != null ? "<br>уверенность модели (conf) " + mark(best.conf.toFixed(2), best.conf < 0.5) : "");
      // объём по модели «призма» (M3), мм³ = мкм³ / 1e9 (в мкм³ числа слишком большие); у кристалла мельче порога мелочи — пометка
      const fu = cvFinesDiam(), kt = parseFloat(($("cvKThick") || {}).value);
      // у проб, снятых до объёма, в objects его нет — считаем по той же формуле: площадь · k · ширина
      const v3 = best.vol_um3 ? best.vol_um3.m3 : (kt > 0 ? Math.PI / 4 * best.size_um * best.size_um * kt * best.width_um : null);
      const vol = v3 == null ? "" : "<br>V <b>" + Number((v3 / 1e9).toPrecision(2)) + " мм³</b> (призма)" +
        (fu > 0 && best.size_um < fu && cls.reason !== "aggregate" ? " · мука" : "");
      const head = "Ø <b>" + best.size_um + " мкм</b> · S <b>" + Math.round(best.area_um2) + " мкм²</b>";
      // «подробно» выключено — коротко: только размер и площадь; включено — форма, причина, что делать, уверенность
      tip.innerHTML = head + tag
        + (cvLayers.detail === false ? "" : "<br>" + best.length_um + "×" + best.width_um + " мкм · " + gr + grp + vol + shape)
        + (cvLayers.hint === false ? "" : why);
      // позиция: справа-снизу от курсора; у правого/нижнего края карточки — слева/сверху, чтобы
      // подсказка не уезжала за край и не обрезалась. Размер меряем при left=0 (иначе у края
      // блок сжимается и переносит строки).
      const cardR = card.getBoundingClientRect();
      const cx = e.clientX - cardR.left, cy = e.clientY - cardR.top;
      tip.hidden = false;
      tip.style.transform = "none";
      tip.style.left = "0px"; tip.style.top = "0px";
      const tw = tip.offsetWidth, th = tip.offsetHeight, gap = 12, pad = 4;
      let x = cx + gap, y = cy + gap;
      if (x + tw > cardR.width - pad) x = cx - gap - tw;
      if (y + th > cardR.height - pad) y = cy - gap - th;
      tip.style.left = Math.max(pad, x) + "px";
      tip.style.top = Math.max(pad, y) + "px";
    });
    ov.addEventListener("mouseleave", () => { tip.hidden = true; setHover(null); });
  }
  // --- правка разломов на кадре пробы: удалить зону / принять кандидата / нарисовать свою (всё запоминается на сервере) ---
  const cvFracEdit = { on: false, pts: [], mouse: null, busy: false };
  function wireFracEdit() {
    const ov = $("cvOverlay"), btn = $("cvFracEditBtn"), msg = $("cvToLabelMsg");
    if (!ov || !btn) return;
    const say = (t, okFlag) => cvGalNote(okFlag !== false && /^сохранено|^правка разломов/.test(t || ""), t);
    const toImg = (e) => {
      const g = cvImgGeom(); if (!g) return null;
      const r = ov.getBoundingClientRect();
      return [Math.round((e.clientX - r.left - g.ox) / g.sc), Math.round((e.clientY - r.top - g.oy) / g.sc), g];
    };
    const frameIdx = () => { const fr = cvViewFrames()[cvGalIdx]; return fr && fr.idx != null ? fr.idx : cvGalIdx; };
    const setOn = (on) => {
      cvFracEdit.on = on; cvFracEdit.pts = []; cvFracEdit.mouse = null;
      btn.classList.toggle("is-on", on); ov.style.cursor = on ? "crosshair" : "";
      cvDrawOverlay();
    };
    async function send(body) {
      if (!cvView || cvFracEdit.busy) return;
      cvFracEdit.busy = true;
      try {
        const q = cvSerialQ();
        const r = await fetch("/api/cv/fracture/edit", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(Object.assign({ ts: cvView.ts, idx: frameIdx(), serial: q ? decodeURIComponent(q.split("=")[1]) : null }, body)) });
        if (!r.ok) throw new Error(await r.text());
        const d = await r.json();
        cvView.fracture = d.fracture;                                     // зоны пробы обновились — перерисовать
        const s = cvSamples.find((x) => x.ts === cvView.ts); if (s) s.fracture = d.fracture.summary;
        cvRenderStrip(); fracRender();
        say("сохранено: зон " + (d.fracture.zones || []).length + ", кадр ушёл в калибровку разломов");
      } catch (err) { say("не сохранилось: " + err.message); }
      cvFracEdit.busy = false; cvFracEdit.pts = []; cvDrawOverlay();
    }
    const finish = () => {
      if (cvFracEdit.pts.length >= 3) send({ add: [{ poly: cvFracEdit.pts.slice() }] });
      else { cvFracEdit.pts = []; cvDrawOverlay(); }
    };
    btn.addEventListener("click", () => setOn(!cvFracEdit.on));
    ov.addEventListener("click", (e) => {
      if (!cvFracEdit.on) return;
      const t = toImg(e); if (!t) return;
      const [x, y, g] = t, fr = (cvView && cvView.fracture) || {};
      const pts = cvFracEdit.pts;
      if (pts.length) {                                              // рисуем: замкнуть у первой точки или добавить точку
        if (pts.length >= 3 && Math.hypot(x - pts[0][0], y - pts[0][1]) * g.sc < 10) { finish(); return; }
        pts.push([x, y]); cvDrawOverlay(); return;
      }
      (fr.zones || []).forEach((z, i) => { if (!z.id) { z.id = "a" + i; z.src = z.src || "auto"; } });        // пробы до правки: id как на сервере
      (fr.candidates || []).forEach((z, i) => { if (!z.id) { z.id = "c" + i; z.src = z.src || "candidate"; } });
      const hit = (zs) => zs.filter((z) => z.poly && cvPointInPoly(z.poly, x, y)).sort((a, b) => (a.area || 0) - (b.area || 0))[0];
      const z = hit(fr.zones || []), c = hit(fr.candidates || []);
      if (z) send({ remove: [z.id] });
      else if (c) send({ promote: [c.id] });
      else { pts.push([x, y]); cvDrawOverlay(); }
    });
    ov.addEventListener("dblclick", () => { if (cvFracEdit.on && cvFracEdit.pts.length) { cvFracEdit.pts.pop(); finish(); } });
    ov.addEventListener("contextmenu", (e) => {
      if (!cvFracEdit.on) return;
      e.preventDefault();
      if (cvFracEdit.pts.length) { cvFracEdit.pts.pop(); cvDrawOverlay(); }
    });
    ov.addEventListener("mousemove", (e) => {
      if (!cvFracEdit.on || !cvFracEdit.pts.length) return;
      const t = toImg(e); if (t) { cvFracEdit.mouse = [t[0], t[1]]; cvDrawOverlay(); }
    });
    document.addEventListener("keydown", (e) => {
      if (!cvFracEdit.on) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "Enter" && cvFracEdit.pts.length) { e.preventDefault(); finish(); }
      else if (e.key === "Escape") { if (cvFracEdit.pts.length) { cvFracEdit.pts = []; cvDrawOverlay(); } else setOn(false); }
      else if (e.key === "Backspace" && cvFracEdit.pts.length) { e.preventDefault(); cvFracEdit.pts.pop(); cvDrawOverlay(); }
    });
  }
  // Сообщение рядом с кнопками галереи («В разметку», правка разломов): успех — зелёная ✓ (подробности в подсказке), ошибка — текст;
  // всё исчезает, когда листаешь на другой кадр.
  function cvGalNote(okFlag, text) {
    const m = $("cvToLabelMsg"); if (!m) return;
    m.classList.toggle("is-ok", !!okFlag && !!text); m.classList.toggle("is-bad", !okFlag && !!text);
    m.textContent = okFlag && text ? "✓" : (text || ""); m.title = text || "";
    clearTimeout(m._t);
    if (!okFlag && text) m._t = setTimeout(() => cvGalNote(true, ""), 8000);        // ошибку убираем сами, успех — только при смене кадра
  }
  // листалка кадров выбранной пробы (‹ › поверх окна «Комп. зрение»)
  function cvViewFrame(idx) {
    cvGalIdx = idx;
    cvViewPinned = true;            // смотрю кадры этой пробы — не уводить на свежую
    cvWinOn = true;
    cvShowFrame();                  // ставит overlay.src и (т.к. cvWinOn) applyWinMode
  }
  function cvSyncFollowBtn() {
    const b = $("cvFollowBtn"); if (b) b.classList.toggle("is-on", !cvViewPinned);
    ["cvVolAuto", "cvTrAuto"].forEach((id) => { const c = $(id); if (c) c.checked = !cvViewPinned; });
  }
  // «авто» = следить за самой свежей пробой. Кнопка «авто» в окне CV и галочки «авто» у «по пробе» («Объём и мука», рассев тренда) —
  // одно состояние: окно может стоять на «Камере», а цифры «по пробе» меняются с каждой новой пробой
  function cvSetFollow(on) {
    cvViewPinned = !on;
    if (on && cvLastResult) {                     // включили слежение — сразу к самой свежей пробе
      cvView = cvLastResult; cvGalIdx = 0;
      cvRenderScatter(); cvRenderStrip(); cvShowFrame();
    }
    cvSyncFollowBtn();
    cvTrFollowLatest();
  }
  function wireGallery() {
    // «В разметку»: чистый кадр без контуров → PNG в папку to_label на этой машине (Shift — все кадры пробы)
    const tl = $("cvToLabelBtn"), tm = $("cvToLabelMsg");
    if (tl) tl.addEventListener("click", async (e) => {
      const fr = cvViewFrames()[cvGalIdx];
      if (!cvView || !fr) { cvGalNote(false, "нет кадра"); return; }
      const q = [cvSerialQ(), "ts=" + encodeURIComponent(cvView.ts), "idx=" + (fr.idx != null ? fr.idx : cvGalIdx), "all=" + (e.shiftKey ? 1 : 0)].filter(Boolean).join("&");
      let msg, saved = false;
      try {
        const r = await api("/api/cv/export_frame?" + q), ok = (r.saved || []).filter((x) => x.ok), bad = (r.saved || []).find((x) => !x.ok);
        saved = ok.length > 0;
        msg = saved ? "сохранено " + ok.length + " PNG → " + r.dir : (bad ? bad.error : "не удалось");
      } catch (err) { msg = "ошибка: " + err.message; }
      cvGalNote(saved, msg);
    });
    const fb = $("cvFollowBtn");
    if (fb) fb.addEventListener("click", () => cvSetFollow(cvViewPinned));
    const prev = $("cvGalPrev"), next = $("cvGalNext");
    if (prev) prev.addEventListener("click", () => { if (cvGalIdx > 0) cvViewFrame(cvGalIdx - 1); });
    if (next) next.addEventListener("click", () => { if (cvGalIdx < cvViewFrames().length - 1) cvViewFrame(cvGalIdx + 1); });
  }

  // --- тренд по РЕАЛЬНОМУ времени (как в SCADA): выбор даты, сдвиг за пределы загруженного, масштаб ---
  // Данные берутся из журнала проб по дням (cv_history) — он не стирается ротацией кадров.
  // вид линий тренда (цвет и толщина по сериям) — хранится в конфиге: cv.trend_style = { серия: { color, width } }, пусто — по умолчанию
  let cvTrendStyle = {};
  const cvLineColor = (name, def) => (cvTrendStyle[name] && cvTrendStyle[name].color) || def;
  const cvLineWidth = (name, def) => (cvTrendStyle[name] && Number(cvTrendStyle[name].width)) || def;
  function cvApplyStyleToRows() {          // кружок у строки серии — цвет линии
    document.querySelectorAll("#cvSeries .micro-srow").forEach((row) => {
      const name = row.querySelector("input").value, dot = row.querySelector("i");
      if (!dot) return;
      if (name === "stage") { dot.style.background = cvLineColor(name, "var(--text)"); return; }   // у «стадии» по умолчанию цвет текста
      dot.style.background = cvLineColor(name, CV_SERIES_COLOR[name] || "#888");
    });
  }
  function cvBuildStylePanel() {
    const box = $("cvTrendStylePanel"); if (!box) return;
    const hex = (c) => (/^#[0-9a-f]{6}$/i.test(c || "") ? c : "#888888");
    // те же две группы, что в списке серий: «Кристаллы» и «Тренды с ВА»; в строке — кружок цвета, название, ползунок толщины и число
    let html = '<div class="micro-tstyle__hd"><b>Вид линий</b><button type="button" id="cvStyleReset">Сбросить всё</button></div><div class="micro-tstyle__cols">';
    document.querySelectorAll("#cvSeries .micro-trend__col").forEach((col) => {
      html += '<div class="micro-tstyle__col"><div class="micro-tstyle__title">' + col.querySelector(".micro-srow-sep").textContent + "</div>";
      col.querySelectorAll(".micro-srow").forEach((row) => {
        const name = row.querySelector("input").value, label = row.querySelector("span").textContent;
        const def = name === "stage" ? "#e6e8ec" : (CV_SERIES_COLOR[name] || "#888888"), st = cvTrendStyle[name] || {};
        const w = Number(st.width) || (name === "stage" ? 1.5 : 2);
        html += '<div class="micro-tstyle__row" data-s="' + name + '"><input type="color" value="' + hex(st.color || def) + '" title="Цвет линии «' + label + '»" />' +
          '<span class="lbl">' + label + '</span><input type="range" min="1" max="8" step="0.5" value="' + w + '" title="Толщина линии «' + label + '»" /><em>' + w + "</em></div>";
      });
      html += "</div>";
    });
    box.innerHTML = html + "</div>";
    let timer = null;
    const save = () => { clearTimeout(timer); timer = setTimeout(() => cvPostSettings({ trend_style: cvTrendStyle }), 400); };
    box.querySelectorAll(".micro-tstyle__row").forEach((row) => {
      const name = row.dataset.s, col = row.querySelector("input[type=color]"), wid = row.querySelector("input[type=range]"), val = row.querySelector("em");
      const upd = () => { cvTrendStyle[name] = { color: col.value, width: Number(wid.value) }; val.textContent = wid.value; cvApplyStyleToRows(); cvDrawTrend(); save(); };
      col.addEventListener("input", upd); wid.addEventListener("input", upd);
    });
    const rs = $("cvStyleReset");
    if (rs) rs.addEventListener("click", () => {
      Object.keys(cvTrendStyle).forEach((k) => { cvTrendStyle[k] = { color: null, width: null }; });
      cvPostSettings({ trend_style: cvTrendStyle }); cvBuildStylePanel(); cvApplyStyleToRows(); cvDrawTrend();
    });
  }
  const CV_TREND_KEY = "microCvTrendSeries7";   // 3: добавлены «стадия» и «СВ»; 5: в список попадают и скрытые режимом серии; 6: рассев разбит на 9 линий (fsv0–8); 7: крупные по 0,1 мм — 13 линий (fsv0–12) — прежние номера fsv не переносим
  const CV_TREND_KEY_OLD = "microCvTrendSeries6";   // из прошлого ключа переносим всё, кроме fsv
  const CV_PCT_SERIES = ["small", "medium", "large", "reject", "het_avg", "het_area", "sv", "fsv0", "fsv1", "fsv2", "fsv3", "fsv4", "fsv5", "fsv6", "fsv7", "fsv8", "fsv9", "fsv10", "fsv11", "fsv12"];   // шкала слева, % (СВ тоже в % — те же 0–100)
  const CV_UM_SERIES = ["mean", "median"];                        // шкала справа, мкм
  // режим варки из ПЛК (рисуется пунктиром). Уровень — в %, на общей шкале 0–100; остальные — каждая на своей шкале
  // по видимому участку, но не уже «минимального размаха» (иначе шум на 0,2 °C выглядел бы бурей)
  const CV_REGIME = ["temp", "vac", "level", "current", "cook_time", "seed_age", "seed_qty", "seed_slurry", "seed_mu", "fines_avg", "fines_flat"];   // fines_avg — мука, среднее M1–M3: сплошной, но на общей шкале 0–100 % (как мелкая/средняя/крупная): 30 % всегда на одной высоте при любом приближении
  const CV_SOLID = ["fines_avg", "fines_flat"];   // мука (плавная и плоская): сплошные линии на шкале 0–100 %, пропуск данных внутри варки линию не рвёт
  const CV_AUTO_SPAN = { temp: 10, vac: 0.5, current: 5, cook_time: 60, seed_age: 60, seed_qty: 1, seed_slurry: 1, seed_mu: 1 };
  // единица затравки (общая — м³; сларри и МУ — как выбрано на вкладке «ПЛК»: кг / л / %): подпись строки тренда и подсказки
  const CV_SEEDS = { seed_qty: "затравка", seed_slurry: "затравка сларри", seed_mu: "затравка МУ" };   // виды затравки из ПЛК, у каждого своя единица
  const cvSeedUnits = { seed_qty: "м³", seed_slurry: "кг", seed_mu: "кг" };
  (async () => {
    try {
      const c = ((await (await fetch("/api/plc/source", { cache: "no-store" })).json()) || {}).config || {};
      Object.entries(c.seed_fields || {}).forEach(([k, f]) => { cvSeedUnits[k] = (c.seed_units || {})[f.unit] || "кг"; });
      Object.entries(cvSeedUnits).forEach(([k, u]) => {
        const row = document.querySelector('#cvSeries input[value="' + k + '"]');
        if (row) row.closest(".micro-srow").dataset.unit = u;
      });
    } catch (e) { }
  })();               // у муки своей авто-шкалы нет: по видимому участку она «растягивалась», и при приближении 30 % рисовалось у самого верха
  const CV_MIN_SERIES = ["cook_time", "seed_age"];                // в журнале секунды, показываем минуты
  const CV_MAX_SPAN = 400 * 86400, CV_MIN_SPAN = 60;
  let cvTrendDay = null;         // выбранная дата «YYYY-MM-DD»
  let cvTrendDays = [];          // дни, за которые есть пробы
  let cvTrendBoil = null;        // id варки (из /api/cv/boils), на которую растянут график; null — смотрим по дню
  let cvTrendBoilFit = false;    // график ещё стоит «по варке» (двигали/масштабировали — перестаём подгонять под идущую варку)
  let cvTrendFollow = true;      // вид сам подгоняется под выбранный день (пока не двигали/масштабировали)
  let cvTrendFetchTimer = null;
  let cvTrendSeq = 0;

  let cvTrendMode = "crystals";  // что рисует тренд: crystals — кристаллы и режим варки, sieve — фракции рассева (+ СВ и стадия)
  try { if (localStorage.getItem("microCvTrendMode") === "sieve") cvTrendMode = "sieve"; } catch (e) { }
  function cvSelectedSeries() {      // отмеченные серии только видимых колонок: у режима своя колонка, «Тренды с ВА» общая
    return [...document.querySelectorAll("#cvSeries input:checked")].filter((c) => !c.closest(".micro-trend__col").hidden).map((c) => c.value);
  }
  const cvPad2 = (n) => String(n).padStart(2, "0");
  function cvDayStr(d) { return d.getFullYear() + "-" + cvPad2(d.getMonth() + 1) + "-" + cvPad2(d.getDate()); }
  function cvDayRange(day) {                     // «2026-10-04» → [epoch 00:00, epoch 24:00) в местном времени
    const p = day.split("-").map(Number), a = new Date(p[0], p[1] - 1, p[2], 0, 0, 0).getTime() / 1000;
    return [a, a + 86400];
  }
  function cvFmtT(t, withSec) {                  // epoch → «04.10 07:44[:55]»
    const d = new Date(t * 1000);
    return cvPad2(d.getDate()) + "." + cvPad2(d.getMonth() + 1) + " " + cvPad2(d.getHours()) + ":" + cvPad2(d.getMinutes()) +
      (withSec ? ":" + cvPad2(d.getSeconds()) : "");
  }
  async function cvTrendFetch(a, b) {            // загрузить пробы [a,b] (epoch, сек)
    const seq = ++cvTrendSeq;
    const q = [cvSerialQ(), "series=small,medium,large,reject,mean,median,het_avg,het_area,count,stage,sv,fsv0,fsv1,fsv2,fsv3,fsv4,fsv5,fsv6,fsv7,fsv8,fsv9,fsv10,fsv11,fsv12," + CV_REGIME.join(","), "from=" + Math.floor(a), "to=" + Math.ceil(b), "limit=5000"].filter(Boolean).join("&");
    const d = await api("/api/cv/trend?" + q);
    if (seq !== cvTrendSeq) return false;        // пока грузили, запросили другое — это устарело
    CV_MIN_SERIES.forEach((k) => { if (d.series && d.series[k]) d.series[k] = d.series[k].map((x) => (x == null ? null : x / 60)); });
    cvTrendData = d; return true;
  }
  // подгон вида под выбранный день: от первой до последней пробы, с полями
  function cvTrendFit() {
    const d = cvTrendData; if (!d || !d.t || !d.t.length) { const r = cvDayRange(cvTrendDay); cvTrendView = { start: r[0], end: r[1] }; return; }
    const lo = d.t[0], hi = d.t[d.t.length - 1];
    const pad = Math.max(120, (hi - lo) * 0.04);
    cvTrendView = { start: lo - pad, end: hi + pad };
  }
  async function cvLoadTrend(refreshDays) {
    try {
      // список дней — только при плановом обновлении; при смене даты он не нужен (быстрее отклик)
      if (refreshDays !== false || !cvTrendDays.length) {
        const days = ((await api("/api/cv/trend/days" + (cvSerialQ() ? "?" + cvSerialQ() : ""))).days) || [];
        cvTrendDays = days.map((x) => x.date);
      }
      if (!cvTrendDay) cvTrendDay = cvTrendDays.length ? cvTrendDays[cvTrendDays.length - 1] : cvDayStr(new Date());
      const di = $("cvTrendDate"); if (di && di.value !== cvTrendDay) di.value = cvTrendDay;
      if (cvTrendBoil && cvTrendBoilFit) {                                   // график растянут на варку: идущая подтягивается по мере новых проб
        const b = cvBoils.find((x) => x.id === cvTrendBoil);
        if (b && !b.finished) await cvTrendShowBoil(cvTrendBoil);
        return;
      }
      if (cvTrendFollow) {
        const r = cvDayRange(cvTrendDay);
        if (await cvTrendFetch(r[0], r[1])) { cvTrendFit(); cvDrawTrend(); }
      } else cvTrendEnsure(0);
    } catch (e) { /* нет данных */ }
  }
  // загружен ли нужный участок; нет — подгрузить с запасом в один экран по бокам
  function cvTrendEnsure(delay) {
    clearTimeout(cvTrendFetchTimer);
    cvTrendFetchTimer = setTimeout(async () => {
      if (cvTrendFollow) return;           // «вся дата»: данные ведёт cvLoadTrend, отложенную подгрузку не шлём
      const v = cvTrendView, d = cvTrendData; if (!v) return;
      if (d && d.from != null && d.from <= v.start && d.to >= v.end) return;
      const span = v.end - v.start;
      try { if (await cvTrendFetch(v.start - span, v.end + span) && !cvTrendFollow) cvDrawTrend(); } catch (e) { }
    }, delay);
  }
  function cvTrendSetDay(day, fit) {
    cvTrendDay = day; cvTrendFollow = true; cvTrendHover = null; cvTrendBoil = null; cvTrendBoilFit = false; cvTrendBoilUpdate();
    clearTimeout(cvTrendFetchTimer);
    const di = $("cvTrendDate"); if (di) di.value = day;
    cvLoadTrend(false);
  }
  // --- тренд «по варке»: график растягивается ровно на выбранную варку (с небольшими полями по краям), стрелки листают варки ---
  function cvTrendBoilUpdate() {
    const lbl = $("cvTrendBoilLbl"), older = $("cvTrendBoilOlder"), newer = $("cvTrendBoilNewer"); if (!lbl) return;
    const i = cvTrendBoil ? cvBoils.findIndex((x) => x.id === cvTrendBoil) : -1;
    const t = i >= 0 ? cvBoilName(i) + " · " + cvBoilSpan(cvBoils[i]) : "по варкам";
    if (lbl.textContent !== t) lbl.textContent = t;
    lbl.classList.toggle("is-on", i >= 0);
    if (older) older.disabled = !cvBoils.length || (i >= 0 && i >= cvBoils.length - 1 && cvBoilsEnd);
    if (newer) newer.disabled = !(i > 0);
  }
  async function cvTrendShowBoil(id) {
    const b = cvBoils.find((x) => x.id === id); if (!b) return;
    cvTrendBoil = id; cvTrendBoilFit = true; cvTrendFollow = false; cvTrendHover = null; clearTimeout(cvTrendFetchTimer);
    const dur = Math.max(60, b.t_to - b.t_from), pad = Math.max(120, dur * 0.04);       // поля ~4 %, чтобы варка не упиралась в края
    const start = b.t_from - pad, end = b.t_to + pad;
    try {
      if (await cvTrendFetch(start - pad, end + pad)) {                                 // данные с запасом по бокам — сдвиг мышкой не упрётся в пустоту
        if (!cvTrendBoilFit || cvTrendBoil !== id) return;                              // пока грузили, график уже двигали / выбрали другую варку
        cvTrendView = { start, end };
        cvTrendDay = cvDayStr(new Date(b.t_from * 1000));
        const di = $("cvTrendDate"); if (di) di.value = cvTrendDay;
        cvDrawTrend();
      }
    } catch (e) { /* нет данных */ }
    cvTrendBoilUpdate();
  }
  // открыть варку на «Трендах» по id (= ts её первой пробы, как «начало» в отчёте): старые страницы варок подгружаем, пока не найдём; false — такой варки нет
  async function cvOpenBoil(id) {
    if (!cvBoils.length) await cvLoadBoils(true);
    for (let n = 0; n < 200 && !cvBoils.some((b) => b.id === id); n++) if (!(await cvLoadMoreBoils())) break;
    if (!cvBoils.some((b) => b.id === id)) return false;
    await cvTrendShowBoil(id);
    return true;
  }
  async function cvTrendStepBoil(dir) {                  // dir +1 — старее, -1 — новее; «по варкам» ещё не включён — начинаем с самой свежей
    if (!cvBoils.length) await cvLoadBoils(true);
    if (!cvBoils.length) return;
    const i = cvTrendBoil ? cvBoils.findIndex((x) => x.id === cvTrendBoil) : -1;
    const j = i < 0 ? 0 : i + dir;
    if (j < 0) return;
    if (j >= cvBoils.length && !(await cvLoadMoreBoils())) { cvTrendBoilUpdate(); return; }
    if (j >= cvBoils.length) return;
    await cvTrendShowBoil(cvBoils[j].id);
  }
  function cvNiceStep(span) {                    // шаг подписей оси времени ≈ 6–8 меток на экран
    const steps = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800, 2592000];
    return steps.find((s) => span / s <= 8) || steps[steps.length - 1];
  }
  function cvNiceMax(v) {
    const p = Math.pow(10, Math.floor(Math.log10(Math.max(v, 1)))), m = [1, 2, 2.5, 5, 10].find((x) => x * p >= v) || 10;
    return m * p;
  }
  // режим автомата под графиком (журнал режима, /api/cv/trend → modes): зелёный — «Автомат» идёт, оранжевый — выключен (проб нет), синий — ручной, красный — авария
  const CV_MODE_COLOR = { auto: "#34d399", off: "#f59e0b", manual: "#60a5fa", fault: "#ef4444" };
  const CV_MODE_NAME = { auto: "Автомат включён", off: "Автомат выключен — проб нет", manual: "Ручной режим", fault: "Авария автомата" };
  function cvModeSegments(m, start, end) {           // отрезки режима в окне: состояние на левом краю (before) и дальше по переключениям
    const ev = ((m && m.events) || []).filter((e) => e.kind !== "setting"), out = [];
    let cur = m && m.before ? { state: m.before.state, a: start } : null;
    for (const e of ev) { if (cur) { cur.b = e.t; out.push(cur); } cur = { state: e.state, a: e.t }; }
    if (cur) { cur.b = Math.min(end, Date.now() / 1000); if (cur.b > cur.a) out.push(cur); }
    return out;
  }
  function cvDrawTrend() {
    const cv = $("cvTrend"); if (!cv) return;
    const ctx = cv.getContext("2d");
    const W = cv.width = cv.clientWidth || 620, H = cv.height = cv.clientHeight || 360;   // высота из CSS: в пульте тренд ниже, чем внизу
    ctx.clearRect(0, 0, W, H);
    const muted = getCss("--muted", "#8a94a6"), border = getCss("--border", "rgba(131,151,179,.28)");
    const d = cvTrendData, v = cvTrendView;
    cvTrendGeom = null;
    if (!d || !v) return;
    const t = d.t || [], series = d.series || {};
    const span = v.end - v.start;
    const sel = cvSelectedSeries();
    const showUm = sel.some((s) => CV_UM_SERIES.includes(s));
    const modes = d.modes, laneOn = !!(modes && (modes.before || (modes.events || []).some((e) => e.kind !== "setting")));
    const pad = { l: 34, r: showUm ? 42 : 10, t: 12, b: laneOn ? 42 : 34 };      // под осью — полоса режима автомата
    const plotW = W - pad.l - pad.r, plotH = H - pad.t - pad.b;
    const xAt = (tt) => pad.l + plotW * (tt - v.start) / span;
    cvTrendGeom = { padL: pad.l, plotW, start: v.start, span };
    // видимые точки (с запасом на одну соседнюю — линия уходит за край)
    let i0 = 0, i1 = t.length;
    while (i0 < t.length && t[i0] < v.start) i0++;
    while (i1 > i0 && t[i1 - 1] > v.end) i1--;
    const a = Math.max(0, i0 - 1), b = Math.min(t.length, i1 + 1);
    // шкала мкм справа — по видимым точкам выбранных серий
    let umMax = 10;
    for (let i = i0; i < i1; i++) for (const s of CV_UM_SERIES) if (sel.includes(s) && series[s] && series[s][i] != null) umMax = Math.max(umMax, series[s][i]);
    umMax = cvNiceMax(umMax * 1.05);
    // стадия — на своей шкале (0…max видимой, не меньше 10), чтобы ступеньки были читаемы
    let stageMax = 10;
    if (series.stage) for (let i = i0; i < i1; i++) if (series.stage[i] != null) stageMax = Math.max(stageMax, series.stage[i] + 1);
    const scaleOf = (name) => (name === "stage" ? stageMax : (CV_UM_SERIES.includes(name) ? umMax : 100));
    const colorOf = (name) => cvLineColor(name, name === "stage" ? getCss("--text", "#fff") : (CV_SERIES_COLOR[name] || "#888"));
    const yAt = (val, mx) => pad.t + plotH * (1 - Math.max(0, Math.min(1, val / mx)));
    // режим варки со своей шкалой: диапазон по видимым точкам (не уже CV_AUTO_SPAN) + 8 % полей
    const auto = {};
    for (const s of CV_REGIME) {
      if (!CV_AUTO_SPAN[s] || !sel.includes(s) || !series[s]) continue;
      let lo = Infinity, hi = -Infinity;
      for (let i = i0; i < i1; i++) { const x = series[s][i]; if (x != null) { lo = Math.min(lo, x); hi = Math.max(hi, x); } }
      if (lo === Infinity) continue;
      if (hi - lo < CV_AUTO_SPAN[s]) { const c = (hi + lo) / 2; lo = c - CV_AUTO_SPAN[s] / 2; hi = c + CV_AUTO_SPAN[s] / 2; }
      const p = (hi - lo) * 0.08; auto[s] = { lo: lo - p, hi: hi + p };
    }
    const yOf = (name, val, mx) => (auto[name]
      ? pad.t + plotH * (1 - Math.max(0, Math.min(1, (val - auto[name].lo) / (auto[name].hi - auto[name].lo))))
      : yAt(val, mx));
    // сетка: горизонтали + подписи слева (%) и справа (мкм)
    ctx.font = "10px monospace"; ctx.lineWidth = 1;
    for (let k = 0; k <= 4; k++) {
      const y = pad.t + plotH * k / 4;
      ctx.strokeStyle = border; ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.fillStyle = muted; ctx.textAlign = "right"; ctx.fillText(String(100 - k * 25), pad.l - 4, y + 3);
      if (showUm) { ctx.textAlign = "left"; ctx.fillText(String(Math.round(umMax * (4 - k) / 4)), W - pad.r + 4, y + 3); }
    }
    ctx.textAlign = "left"; ctx.fillStyle = muted;
    ctx.fillText("%", 4, pad.t + 4); if (showUm) ctx.fillText("мкм", W - pad.r + 4, pad.t - 2);
    // ось времени: вертикальные линии и подписи «ЧЧ:ММ», при смене суток — ещё и дата
    const step = cvNiceStep(span);
    const off = new Date(v.start * 1000).getTimezoneOffset() * 60;           // метки по МЕСТНОМУ времени
    let tick = Math.ceil((v.start - off) / step) * step + off, lastDay = null;
    ctx.textAlign = "center";
    for (; tick <= v.end; tick += step) {
      const x = xAt(tick), dt = new Date(tick * 1000), day = cvDayStr(dt);
      ctx.strokeStyle = border; ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + plotH); ctx.stroke();
      ctx.fillStyle = muted;
      ctx.fillText(cvPad2(dt.getHours()) + ":" + cvPad2(dt.getMinutes()), x, H - pad.b + 13);
      if (day !== lastDay) { ctx.fillText(cvPad2(dt.getDate()) + "." + cvPad2(dt.getMonth() + 1), x, H - pad.b + 25); lastDay = day; }
    }
    if (laneOn) {                                                       // полоса режима автомата + засечки: запуск приложения, правки настроек цикла
      const y0 = pad.t + plotH + 3;
      cvModeSegments(modes, v.start, v.end).forEach((sg) => {
        const x0 = xAt(Math.max(sg.a, v.start)), x1 = xAt(Math.min(sg.b, v.end));
        ctx.fillStyle = CV_MODE_COLOR[sg.state] || muted; ctx.fillRect(x0, y0, Math.max(1.5, x1 - x0), 5);
      });
      (modes.events || []).filter((e) => e.kind !== "mode" && e.t >= v.start && e.t <= v.end).forEach((e) => {
        ctx.fillStyle = e.kind === "start" ? getCss("--text", "#fff") : getCss("--accent", "#2563eb"); ctx.fillRect(xAt(e.t) - 1, y0 - 2, 2, 9);
      });
    }
    if (!t.length || i1 <= i0) {
      ctx.fillStyle = muted; ctx.font = "12px sans-serif"; ctx.textAlign = "center";
      ctx.fillText("нет проб за этот период", pad.l + plotW / 2, pad.t + plotH / 2);
    }
    // линии идут КУСКАМИ — по одной варке. Разрыв между соседними пробами, если:
    //  • пауза больше обычной (≥ 5 обычных интервалов, но не меньше 10 мин) — сигналов нет, варка кончилась;
    //  • стадия упала (напр. 9 → 3) — началась новая варка.
    // «Обычный» интервал берём по ВСЕМ загруженным пробам, а не по видимым: при сдвиге в окне остаются
    // две точки из разных варок, и интервал по ним самим тянул линию через всю паузу.
    const dts = []; for (let i = 1; i < t.length; i++) dts.push(t[i] - t[i - 1]);
    dts.sort((x, y) => x - y);
    const gap = Math.max(600, (dts.length ? dts[Math.floor(dts.length / 2)] : 0) * 5);
    const stg = d.stage || [];
    // новая варка — как в журнале (cv_store._is_new_boil): стадия откатилась на заводку (было ≥ 6, стало ≤ 4); откат 7 → 5 внутри варки — это подкачка, линию не рвём
    const brewBreak = (i) => i > 0 && (t[i] - t[i - 1] > gap || (d.boil ? d.boil[i] !== d.boil[i - 1] : (stg[i] != null && stg[i - 1] != null && stg[i - 1] >= 6 && stg[i] <= 4)));   // граница варки приходит с сервера (boil)
    const drawSeries = (name) => {
      const arr = series[name]; if (!arr) return;
      const col = colorOf(name); const mx = scaleOf(name); const isStage = name === "stage";
      ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineWidth = cvLineWidth(name, isStage ? 1.5 : 2); ctx.beginPath();
      let started = false, prevY = 0, lastI = -1;
      // граница варки между прошлой нарисованной точкой и этой (точки с пропуском данных между ними не соседние — brewBreak(i) один не видит)
      const brewBetween = (from, to) => { for (let k = from + 1; k <= to; k++) if (brewBreak(k)) return true; return false; };
      for (let i = a; i < b; i++) {
        const val = arr[i]; if (val == null) { if (!CV_SOLID.includes(name)) started = false; continue; }     // мука: пропуск данных не рвёт линию внутри варки
        const x = xAt(t[i]), y = yOf(name, val, mx);
        const cut = lastI >= 0 && brewBetween(lastI, i); lastI = i;       // между варками линию рвём, внутри варки — соединяем
        if (started && !cut) { if (isStage) ctx.lineTo(x, prevY); ctx.lineTo(x, y); } else ctx.moveTo(x, y);   // стадия — ступенькой
        started = true; prevY = y;
      }
      if (CV_REGIME.includes(name) && !CV_SOLID.includes(name)) ctx.setLineDash([6, 4]);          // режим варки — пунктиром
      ctx.stroke(); ctx.setLineDash([]);
      if (isStage) {                                                   // на каждом переходе (и на первой видимой пробе): цифра стадии и справа от неё название
        // название — по самой стадии (её ступеньке), а не по смене регистра подстадии: подстадия в ПЛК переключается на пробу раньше
        // стадии, и «рост» садился на ступеньку 20 (УНВ). Подстадию берём, только если она этой же стадии (72 → «рост 1» у стадии 7)
        const sub = d.substage || [];
        const nameAt = (i, st) => {
          for (let k = i; k < i1 && arr[k] === st && (k === i || !brewBreak(k)); k++) {
            const c = Math.round(Number(sub[k])); if (sub[k] != null && Math.floor(c / 10) === Number(st)) return substageName(c);
          }
          return SUBSTAGE_STAGES[st] || (STAGE_NAMES[st] ? STAGE_NAMES[st].toLowerCase() : null);
        };
        const marks = []; let last = null;
        for (let i = i0; i < i1; i++) {
          const val = arr[i]; if (val == null) continue;
          if (val !== last || brewBreak(i)) marks.push({ i, val, x: xAt(t[i]), y: yAt(val, mx) - 4 });
          last = val;
        }
        ctx.textBaseline = "bottom";
        ctx.font = "bold 11px sans-serif"; ctx.textAlign = "center";
        const placed = marks.map((m) => {                             // сначала все цифры: подпись не должна лечь на соседнюю цифру
          m.nw = ctx.measureText(String(m.val)).width; ctx.fillText(String(m.val), m.x, m.y);
          return [m.x - m.nw / 2, m.y - 11, m.x + m.nw / 2, m.y];
        });
        ctx.font = "10px sans-serif"; ctx.textAlign = "left"; ctx.globalAlpha = 0.85;
        marks.forEach((m) => {                                         // название справа от цифры; не влезает в график справа — слева; налезает на другую подпись — пропускаем
          const nm = nameAt(m.i, m.val); if (!nm) return;
          const w = ctx.measureText(nm).width, x0 = m.x + m.nw / 2 + 4 + w <= pad.l + plotW ? m.x + m.nw / 2 + 4 : m.x - m.nw / 2 - 4 - w;
          const box = [x0 - 2, m.y - 11, x0 + w + 2, m.y];
          if (!placed.some((p) => box[0] < p[2] && box[2] > p[0] && box[1] < p[3] && box[3] > p[1])) { ctx.fillText(nm, x0, m.y); placed.push(box); }
        });
        ctx.globalAlpha = 1; ctx.textBaseline = "alphabetic";
        return;
      }
      if (i1 - i0 <= 120) for (let i = i0; i < i1; i++) {          // точки-пробы, пока их немного
        const val = arr[i]; if (val == null) continue;
        ctx.beginPath(); ctx.arc(xAt(t[i]), yOf(name, val, mx), 2.2, 0, Math.PI * 2); ctx.fill();
      }
    };
    ctx.save(); ctx.beginPath(); ctx.rect(pad.l, pad.t - 2, plotW, plotH + 4); ctx.clip();
    sel.filter((s) => CV_PCT_SERIES.includes(s)).forEach(drawSeries);
    sel.filter((s) => CV_UM_SERIES.includes(s)).forEach(drawSeries);
    sel.filter((s) => CV_REGIME.includes(s)).forEach(drawSeries);
    if (sel.includes("stage")) drawSeries("stage");           // стадия — поверх остальных
    // линия-курсор: стоит на ближайшей к мышке пробе
    const hi = cvTrendHover;
    if (hi != null && hi >= 0 && hi < t.length && t[hi] >= v.start && t[hi] <= v.end) {
      const x = xAt(t[hi]);
      ctx.strokeStyle = muted; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + plotH); ctx.stroke(); ctx.setLineDash([]);
      sel.forEach((name) => {
        const val = series[name] && series[name][hi]; if (val == null) return;
        ctx.fillStyle = colorOf(name);
        ctx.beginPath(); ctx.arc(x, yOf(name, val, scaleOf(name)), 4, 0, Math.PI * 2); ctx.fill();
      });
    }
    // проба, чей рассев сейчас в таблице (режим «Рассев» → «по пробе»): сплошная линия цвета акцента
    const sp = cvTrendMode === "sieve" && cvTrSieveSrc === "probe" ? cvTrProbe : null;
    if (sp && sp.t >= v.start && sp.t <= v.end) {
      const x = xAt(sp.t);
      ctx.strokeStyle = getCss("--accent", "#2563eb"); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + plotH); ctx.stroke();
    }
    ctx.restore();
    cvTrendUpdateRows(); cvTrendUpdateSpan(); cvTrendSieveRender();
  }
  // --- режим «Рассев»: переключатель, и под графиком — рассев варки, выбранной на тренде (плитки «варка» + фазы, как в «Распознавании») ---
  let cvTrSievePhase = "boil", cvTrSieveSig = "";
  // откуда рассев: boil — варка, выбранная на тренде; probe — одна проба (клик по графику), рассев из журнала — есть и у старых проб без кадров
  let cvTrSieveSrc = "boil", cvTrProbe = null;
  try { cvTrSieveSrc = localStorage.getItem("microCvTrSieveSrc") === "probe" ? "probe" : "boil"; } catch (e) { }
  function cvTrSieveSetSrc(src) {
    cvTrSieveSrc = src;
    try { localStorage.setItem("microCvTrSieveSrc", src); } catch (e) { }
    if (src === "probe" && !cvViewPinned) cvTrFollowLatest();          // «авто» — самая свежая проба
    else if (src === "probe" && !cvTrProbe && cvTrendData && cvTrendView) {      // проба ещё не выбрана — берём последнюю видимую на графике
      const d = cvTrendData; let i = d.t.length - 1;
      while (i >= 0 && d.t[i] > cvTrendView.end) i--;
      if (i >= 0 && d.t[i] >= cvTrendView.start) cvTrLoadProbe(d.ts[i]);
    }
    cvTrSieveSig = ""; cvDrawTrend();
  }
  let cvTrAsked = null;                  // последняя запрошенная проба: не просим ту же снова (нет в журнале — не долбим сервер)
  function cvTrFollowLatest() {          // «по пробе» + «авто»: в таблице самая свежая проба (нет пробы в окне CV — последняя на тренде)
    if (cvTrSieveSrc !== "probe" || cvViewPinned) return;
    const d = cvTrendData, ts = (cvLastResult && cvLastResult.ts) || (d && d.ts && d.ts.length ? d.ts[d.ts.length - 1] : null);
    if (ts && ts !== cvTrAsked && (!cvTrProbe || cvTrProbe.ts !== ts)) cvTrLoadProbe(ts);
  }
  async function cvTrLoadProbe(ts) {
    cvTrAsked = ts;
    let p = null;
    try { const r = await api("/api/cv/probe_sieve?" + [cvSerialQ(), "ts=" + encodeURIComponent(ts)].filter(Boolean).join("&")); p = r && !r.empty ? r : null; } catch (e) { }
    cvTrProbe = p; cvTrSieveSig = ""; cvDrawTrend();
  }
  function cvTrProbeLabel(p) {           // «18.10 17:08:37 · СВ 86,1 · стадия 7 · рост 2»
    return [cvFmtT(p.t, true), p.sv != null ? "СВ " + String(p.sv).replace(".", ",") : "", p.stage != null ? "стадия " + p.stage : "", cvPhaseTitle(p.phase),
      p.fsieve ? "" : "рассев не считался — СВ ниже «Мука с СВ»"].filter(Boolean).join(" · ");
  }
  function cvTrendSieveBoil() {          // варка рассева: растянутая на тренде; иначе та, что пересекает видимое окно (новые первыми); иначе самая свежая
    if (cvTrendBoil) { const b = cvBoils.find((x) => x.id === cvTrendBoil); if (b) return b; }
    const v = cvTrendView;
    return (v && cvBoils.find((b) => b.t_from <= v.end && b.t_to >= v.start)) || cvBoils[0] || null;
  }
  function cvTrendSieveRender() {
    const card = $("cvTrSieveCard"); if (!card) return;
    card.hidden = cvTrendMode !== "sieve";
    if (card.hidden) return;
    const probe = cvTrSieveSrc === "probe";
    const b = probe ? null : cvTrendSieveBoil(), have = cvBoilPhases(b);
    if (!probe && cvTrSievePhase !== "boil" && !have.includes(cvTrSievePhase)) cvTrSievePhase = "boil";
    const sig = [cvTrSieveSrc, probe ? (cvTrProbe ? cvTrProbe.ts : "-") : (b ? b.id + ":" + b.n : "-"), cvTrSievePhase, cvShowModels, cvSieveOnlyFines, have.join(",")].join("|");
    if (sig === cvTrSieveSig) return;                      // та же варка/проба и фаза — не перерисовываем на каждое движение мыши
    cvTrSieveSig = sig;
    document.querySelectorAll("#cvTrSieveSrc button").forEach((bt) => bt.classList.toggle("is-active", bt.dataset.src === cvTrSieveSrc));
    const tw = $("cvTrAutoWrap"); if (tw) tw.hidden = !probe;
    const box = $("cvTrSieveTiles");
    box.innerHTML = ""; box.hidden = probe;              // у одной пробы фаз нет — вместо плиток её время и СВ
    if (probe) {
      cvFillSieve($("cvTrSieveGrid"), cvTrProbe ? cvTrProbe.fsieve : null, cvTrProbe ? cvSz(cvTrProbe.msize, cvTrProbe.het) : null);
      cvShowTrSv(cvTrProbe ? cvTrProbeLabel(cvTrProbe) : "кликни пробу на графике");
      return;
    }
    ["boil", ...have].forEach((k) => {
      const bt = document.createElement("button");
      bt.type = "button"; bt.className = "micro-sieve__tile" + (k === cvTrSievePhase ? " is-active" : "");
      bt.textContent = k === "boil" ? "варка" : cvPhaseShort(k);
      bt.title = k === "boil" ? "Рассев по варке: пробы её конца (последние ~2 СВ)" : cvPhaseTitle(k) + ": рассев только по пробам этой фазы";
      bt.addEventListener("click", () => { cvTrSievePhase = k; cvTrendSieveRender(); });
      box.appendChild(bt);
    });
    const blk = b ? (cvTrSievePhase !== "boil" ? b.phases[cvTrSievePhase] : (b.tail || b)) : null;
    cvFillSieve($("cvTrSieveGrid"), blk ? blk.fsieve : null, cvSz(blk && blk.msize, blk && blk.het));
    cvShowTrSv(b ? cvBoilName(cvBoils.indexOf(b)) + " · " + cvSvRange(blk, cvTrSievePhase !== "boil" ? blk.dur_s : b.dur_s) : "варок пока нет");
  }
  function cvShowTrSv(t) { const e = $("cvTrSieveSv"); if (e && e.textContent !== t) e.textContent = t; }
  function cvTrendSetMode(m) {
    cvTrendMode = m;
    try { localStorage.setItem("microCvTrendMode", m); } catch (e) { }
    document.querySelectorAll("#cvTrendModeSeg button").forEach((b) => b.classList.toggle("is-active", b.dataset.m === m));
    document.querySelectorAll("#cvSeries .micro-trend__col").forEach((c) => { c.hidden = c.dataset.m !== "both" && c.dataset.m !== m; });
    cvTrSieveSig = "";
    if (!cvBoils.length) cvLoadBoils(true);
    cvDrawTrend(); cvTrendSieveRender();
  }
  // значения в строках серий: под курсором, а без него — по последней видимой пробе
  function cvTrendUpdateRows() {
    const d = cvTrendData, v = cvTrendView; if (!d || !v) return;
    let i = cvTrendHover;
    if (i == null) { i = d.t.length - 1; while (i >= 0 && d.t[i] > v.end) i--; if (i >= 0 && d.t[i] < v.start) i = -1; }
    document.querySelectorAll("#cvSeries .micro-srow").forEach((row) => {
      const name = row.querySelector("input").value, val = i >= 0 && d.series[name] ? d.series[name][i] : null;
      const unit = row.dataset.unit || "", k = Math.pow(10, Number(row.dataset.dec) || 1);     // data-dec: знаков после запятой (по умолчанию 1)
      row.querySelector("b").textContent = val == null ? "—" : (Math.round(val * k) / k) + (unit === "%" ? "%" : " " + unit);
    });
  }
  function cvTrendUpdateSpan() {
    const el = $("cvTrendSpan"), v = cvTrendView, d = cvTrendData; if (!el || !v) return;
    const s = v.end - v.start;
    const len = s >= 86400 * 2 ? Math.round(s / 86400) + " дн" : (s >= 3600 ? (Math.round(s / 360) / 10) + " ч" : Math.round(s / 60) + " мин");
    const n = d && d.t ? d.t.filter((x) => x >= v.start && x <= v.end).length : 0;
    el.textContent = cvFmtT(v.start) + " — " + cvFmtT(v.end) + " · " + len + " · проб " + n;
  }
  function getCss(name, fallback) {
    try { const v = getComputedStyle(document.documentElement).getPropertyValue(name); return v ? v.trim() : fallback; }
    catch (e) { return fallback; }
  }
  // тултип линии-курсора: компактный — заголовок, плитки значений, фракции, режим автомата. Набор плиток настраивается кнопкой ⚙ (хранится в браузере)
  const CV_TIP_KEY = "microCvTipOff";
  const CV_TIP_FIELDS = [
    { k: "sv", n: "СВ" }, { k: "count", n: "кристаллов" }, { k: "mean", n: "среднее" }, { k: "median", n: "медиана" },
    { k: "temp", n: "температура" }, { k: "vac", n: "разряжение" }, { k: "level", n: "уровень" }, { k: "current", n: "ток мешалки" },
    { k: "cook_time", n: "время варки" }, { k: "seed_age", n: "с заводки" }, { k: "seed_qty", n: "затравка" },
    { k: "fines_avg", n: "средняя мука" }, { k: "fines_flat", n: "мука без порога" },
    { k: "fthr", n: "порог муки (в заголовке)" }, { k: "groups", n: "фракции: малая/средняя/большая/брак" }, { k: "mode", n: "режим автомата и события" }];
  let cvTipOff = (() => { try { const a = JSON.parse(localStorage.getItem(CV_TIP_KEY) || "[]"); return new Set(Array.isArray(a) ? a : []); } catch (e) { return new Set(); } })();
  let cvTrendMouseY = 40;
  function cvTrendTipShow(i, x, msg) {
    const tip = $("cvTrendTip"), cv = $("cvTrend"); if (!tip || !cv || !cvTrendData) return;
    const d = cvTrendData, s = d.series || {}, on = (k) => !cvTipOff.has(k);
    const val = (name) => (s[name] && s[name][i] != null ? Math.round(s[name][i] * 10) / 10 : null);
    const rv = (k, n) => (s[k] && s[k][i] != null ? Math.round(s[k][i] * n) / n : null);
    const stage = d.stage && d.stage[i];
    const subN = substageName(d.substage && d.substage[i]);
    // порог муки этой пробы (по её подстадии: подкачка / рост 1 / рост 2 — как задано в полях «Объём и мука»), в текущей единице
    const fu = d.fines_um && d.fines_um[i];
    const fines = on("fthr") && fu > 0 ? '<span class="tip-sub">мука &lt; ' + (cvCrit === "volume" ? cvFmtNum(cvSideToVol(fu * Math.sqrt(Math.PI) / 2000)) + " мм³" : cvFmtNum(fu * Math.sqrt(Math.PI) / 2000) + " мм").replace(".", ",") + "</span>" : "";
    const head = '<div class="tip-hd"><b>' + cvFmtT(d.t[i], true) + "</b>" + (stage != null ? "<span>стадия " + stage + (subN ? " · " + subN : "") + "</span>" : "") + fines + "</div>";
    // плитки: подпись мелко сверху, значение крупнее; пустые не показываем
    const T = {
      sv: ["СВ", val("sv"), ""], count: ["крист.", val("count") != null ? Math.round(val("count")) : null, ""], mean: ["среднее", val("mean"), "мкм"], median: ["медиана", val("median"), "мкм"],
      temp: ["t", rv("temp", 10), "°C"], vac: ["разр.", rv("vac", 1000), "бар"], level: ["уровень", rv("level", 10), "%"], current: ["ток", rv("current", 10), "А"],
      cook_time: ["варка", rv("cook_time", 1), "мин"], seed_age: ["с заводки", rv("seed_age", 1), "мин"], seed_qty: ["затравка", rv("seed_qty", 1000), cvSeedUnits.seed_qty],
      fines_avg: ["ср. мука", rv("fines_avg", 100), "%"], fines_flat: ["мука б/п", rv("fines_flat", 100), "%"]
    };
    const tiles = CV_TIP_FIELDS.filter((f) => T[f.k] && on(f.k) && T[f.k][1] != null)
      .map((f) => '<div class="tip-t"><i>' + T[f.k][0] + "</i><b>" + String(T[f.k][1]).replace(".", ",") + (T[f.k][2] ? "<u>" + T[f.k][2] + "</u>" : "") + "</b></div>").join("");
    const names = { small: "малая", medium: "средняя", large: "большая", reject: "брак" };
    const groups = on("groups") ? CV_GROUPS.map((g) => val(g) == null ? "" :
      '<span><span class="dot" style="background:' + CV_SERIES_COLOR[g] + '"></span>' + names[g] + " " + String(val(g)).replace(".", ",") + "%</span>").filter(Boolean).join("") : "";
    const fsv = cvTrendMode !== "sieve" ? "" : ["0–0,05", "0,05–0,10", "0,10–0,15", "0,15–0,20", "0,20–0,30", "0,30–0,40", "0,40–0,50", "0,50–0,60", "0,60–0,70", "0,70–0,80", "0,80–0,90", "0,90–1,0", "&gt; 1,0"].map((n, k) => val("fsv" + k) == null ? "" :
      '<span><span class="dot" style="background:' + CV_SERIES_COLOR["fsv" + k] + '"></span>' + n + " · " + String(val("fsv" + k)).replace(".", ",") + "%</span>").filter(Boolean).join("");
    // режим автомата на момент пробы и события рядом (±20 мин): запуск приложения, переключения, правки настроек цикла
    let modeLine = "";
    if (d.modes && on("mode")) {
      const tt = d.t[i], sg = cvModeSegments(d.modes, (cvTrendView && cvTrendView.start) || tt, tt + 1).find((x) => tt >= x.a && tt <= x.b);
      const near = (d.modes.events || []).filter((e) => Math.abs(e.t - tt) <= 1200).slice(0, 3).map((e) => cvFmtT(e.t) + " " + String(e.text).replace(/</g, "&lt;"));
      modeLine = (sg ? '<span><span class="dot" style="background:' + CV_MODE_COLOR[sg.state] + '"></span>' + CV_MODE_NAME[sg.state] + "</span>" : "") + near.map((t) => '<span class="tip-ev">' + t + "</span>").join("");
    }
    tip.innerHTML = head + (tiles ? '<div class="tip-grid">' + tiles + "</div>" : "") + (fsv ? '<div class="tip-chips tip-chips--sv">' + fsv + "</div>" : (groups ? '<div class="tip-chips">' + groups + "</div>" : ""))
      + (modeLine ? '<div class="tip-chips tip-chips--mode">' + modeLine + "</div>" : "") + (msg ? '<div class="tip-msg">' + msg + "</div>" : "");
    tip.hidden = false;
    const w = tip.offsetWidth, h = tip.offsetHeight, W = cv.clientWidth, H = cv.clientHeight;
    tip.style.left = (x + 14 + w > W ? Math.max(0, x - 14 - w) : x + 14) + "px";
    tip.style.top = Math.max(4, Math.min(cvTrendMouseY + 14, H - h - 4)) + "px";        // у курсора по высоте, у нижнего края — прижимаем
  }
  // ⚙ у тренда: какие поля показывать в подсказке
  function wireTrendTipSettings() {
    const b = $("cvTrendTipBtn"), p = $("cvTrendTipPanel"); if (!b || !p) return;
    p.innerHTML = '<div class="micro-tstyle__hd"><span>Что показывать в подсказке</span><button type="button" id="cvTrendTipReset">все</button></div><div class="micro-tstyle__cols">'
      + CV_TIP_FIELDS.map((f) => '<label class="micro-tipf"><input type="checkbox" value="' + f.k + '"' + (cvTipOff.has(f.k) ? "" : " checked") + " /> " + f.n + "</label>").join("") + "</div>";
    const save = () => {
      cvTipOff = new Set([...p.querySelectorAll("input:not(:checked)")].map((c) => c.value));
      try { localStorage.setItem(CV_TIP_KEY, JSON.stringify([...cvTipOff])); } catch (e) { }
    };
    p.addEventListener("change", save);
    $("cvTrendTipReset").addEventListener("click", () => { p.querySelectorAll("input").forEach((c) => { c.checked = true; }); save(); });
    b.addEventListener("click", () => { p.hidden = !p.hidden; b.classList.toggle("is-on", !p.hidden); });
  }
  function wireTrend() {
    // выбранные серии запоминаем в браузере
    try {
      const cur = JSON.parse(localStorage.getItem(CV_TREND_KEY) || "null"), saved = cur || JSON.parse(localStorage.getItem(CV_TREND_KEY_OLD) || "null");
      if (Array.isArray(saved)) document.querySelectorAll("#cvSeries input").forEach((c) => { if (cur || !c.value.startsWith("fsv")) c.checked = saved.includes(c.value); });
      if (!localStorage.getItem("microCvFlatSeen")) {        // новая серия «мука без порога»: один раз включаем и тем, у кого выбор серий уже сохранён
        localStorage.setItem("microCvFlatSeen", "1");
        const f = document.querySelector('#cvSeries input[value="fines_flat"]'); if (f) f.checked = true;
      }
    } catch (e) { }
    document.querySelectorAll("#cvTrendModeSeg button").forEach((b) => b.addEventListener("click", () => cvTrendSetMode(b.dataset.m)));
    document.querySelectorAll("#cvTrSieveSrc button").forEach((b) => b.addEventListener("click", () => cvTrSieveSetSrc(b.dataset.src)));
    const ta = $("cvTrAuto"); if (ta) ta.addEventListener("change", () => cvSetFollow(ta.checked));
    cvSyncFollowBtn();
    cvTrendSetMode(cvTrendMode);
    document.querySelectorAll("#cvSeries input").forEach((c) => c.addEventListener("change", () => {
      try { localStorage.setItem(CV_TREND_KEY, JSON.stringify([...document.querySelectorAll("#cvSeries input:checked")].map((c) => c.value))); } catch (e) { }
      cvDrawTrend();
    }));
    // дата: поле, «‹ ›» по дням с пробами, «Сегодня»
    const di = $("cvTrendDate");
    if (di) di.addEventListener("change", () => { if (di.value) cvTrendSetDay(di.value); });
    const stepDay = (dir) => {
      const cur = cvTrendDay || cvDayStr(new Date());
      const cand = dir < 0 ? cvTrendDays.filter((x) => x < cur).pop() : cvTrendDays.find((x) => x > cur);
      if (cand) cvTrendSetDay(cand);
    };
    // выгрузка проб в CSV (для разбора и обучения): всё, а с Shift — только выбранный день
    wireTrendTipSettings();
    const sb = $("cvTrendStyleBtn"), sp = $("cvTrendStylePanel");
    if (sb && sp) sb.addEventListener("click", () => { sp.hidden = !sp.hidden; sb.classList.toggle("is-on", !sp.hidden); });
    const csv = $("cvTrendCsv");
    if (csv) csv.addEventListener("click", (e) => {
      const q = [cvSerialQ()];
      if (e.shiftKey && cvTrendDay) { const r = cvDayRange(cvTrendDay); q.push("from=" + r[0], "to=" + r[1]); }
      const a = document.createElement("a");
      a.href = "/api/cv/trend/export?" + q.filter(Boolean).join("&");
      a.download = ""; document.body.appendChild(a); a.click(); a.remove();
    });
    const prev = $("cvTrendPrev"), next = $("cvTrendNext"), today = $("cvTrendToday");
    if (prev) prev.addEventListener("click", () => stepDay(-1));
    if (next) next.addEventListener("click", () => stepDay(1));
    // «Последнее» — график растягивается на последнюю варку (идущую или предыдущую); ‹ › — листать варки
    if (today) today.addEventListener("click", async () => {
      if (!cvBoils.length) await cvLoadBoils(true);
      if (cvBoils.length) cvTrendShowBoil(cvBoils[0].id);
      else cvTrendSetDay(cvTrendDays.length ? cvTrendDays[cvTrendDays.length - 1] : cvDayStr(new Date()));
    });
    const bo = $("cvTrendBoilOlder"), bn = $("cvTrendBoilNewer");
    if (bo) bo.addEventListener("click", () => cvTrendStepBoil(1));
    if (bn) bn.addEventListener("click", () => cvTrendStepBoil(-1));

    const cv = $("cvTrend"); if (!cv) return;
    const tip = $("cvTrendTip");
    let drag = null;
    const hoverOff = () => { if (cvTrendHover != null) { cvTrendHover = null; cvDrawTrend(); } if (tip) tip.hidden = true; };
    const nearest = (clientX) => {                       // ближайшая по X проба; -1 — нет проб в окне
      const d = cvTrendData, g = cvTrendGeom; if (!d || !g || !d.t.length) return -1;
      const tt = g.start + (clientX - cv.getBoundingClientRect().left - g.padL) / g.plotW * g.span;
      let lo = 0, hi = d.t.length - 1;
      while (hi - lo > 1) { const m = (lo + hi) >> 1; if (d.t[m] < tt) lo = m; else hi = m; }
      const i = Math.abs(d.t[lo] - tt) <= Math.abs(d.t[hi] - tt) ? lo : hi;
      // липнем только к пробе рядом с мышкой (≤ 40 px): в паузе между варками тултип не показываем
      const px = Math.abs(d.t[i] - tt) / g.span * g.plotW;
      return d.t[i] >= g.start && d.t[i] <= g.start + g.span && px <= 40 ? i : -1;
    };
    const xOf = (i) => cvTrendGeom.padL + cvTrendGeom.plotW * (cvTrendData.t[i] - cvTrendGeom.start) / cvTrendGeom.span;
    cv.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, view: Object.assign({}, cvTrendView), moved: false }; cv.setPointerCapture(e.pointerId); });
    cv.addEventListener("pointermove", (e) => {
      if (!cvTrendData || !cvTrendGeom) return;
      cvTrendMouseY = e.clientY - cv.getBoundingClientRect().top;
      if (!drag) {                                       // наведение: линия «притягивается» к ближайшей пробе
        const i = nearest(e.clientX);
        if (i < 0) { hoverOff(); return; }
        if (i !== cvTrendHover) { cvTrendHover = i; cvDrawTrend(); }
        cvTrendTipShow(i, xOf(i));
        return;
      }
      if (Math.abs(e.clientX - drag.x) > 3) drag.moved = true;
      if (!drag.moved) return;
      if (tip) tip.hidden = true;
      // сдвиг по времени — без ограничений: можно уйти в любые даты
      const span = drag.view.end - drag.view.start;
      const dt = (e.clientX - drag.x) / cvTrendGeom.plotW * span;
      cvTrendFollow = false; cvTrendBoilFit = false; cvTrendHover = null;
      cvTrendView = { start: drag.view.start - dt, end: drag.view.end - dt };
      cvDrawTrend(); cvTrendEnsure(150);
    });
    cv.addEventListener("pointerup", async (e) => {
      const d0 = drag; drag = null;
      if (!d0) return;
      if (d0.moved) { cvTrendEnsure(0); return; }
      // клик без сдвига по пробе → открыть её в окне CV (если кадры ещё не стёрты ротацией)
      const i = nearest(e.clientX); if (i < 0) return;
      const ts = cvTrendData.ts[i];
      if (cvTrendMode === "sieve" && cvTrSieveSrc === "probe") {         // «по пробе»: её рассев — в таблицу под графиком, «авто» выкл
        cvViewPinned = true; cvSyncFollowBtn(); cvTrLoadProbe(ts);
      }
      try {
        const r = await api("/api/cv/result?" + [cvSerialQ(), "ts=" + encodeURIComponent(ts)].filter(Boolean).join("&"));
        if (r && !r.empty) cvSelectProbe(ts);
        else cvTrendTipShow(i, xOf(i), "кадры этой пробы уже стёрты (хранятся последние 50)");
      } catch (err) { }
    });
    cv.addEventListener("pointerleave", () => { if (!drag) hoverOff(); });
    cv.addEventListener("wheel", (e) => {
      const v = cvTrendView, g = cvTrendGeom; if (!v || !g) return; e.preventDefault();
      const frac = (e.clientX - cv.getBoundingClientRect().left - g.padL) / g.plotW;
      const span = v.end - v.start, center = v.start + Math.max(0, Math.min(1, frac)) * span;
      const k = e.deltaY > 0 ? 1.25 : 0.8;
      const ns = Math.max(CV_MIN_SPAN, Math.min(CV_MAX_SPAN, span * k));
      cvTrendFollow = false; cvTrendBoilFit = false; cvTrendHover = null;
      cvTrendView = { start: center - (center - v.start) * ns / span, end: center + (v.end - center) * ns / span };
      cvDrawTrend(); cvTrendEnsure(200);
    }, { passive: false });
    // двойной клик — вся выбранная дата
    cv.addEventListener("dblclick", () => cvTrendSetDay(cvTrendDay || cvDayStr(new Date())));
    window.addEventListener("resize", cvDrawTrend);
  }

  // --- общий рефреш данных CV ---
  async function cvRefresh() {
    try {
      const q = cvSerialQ() ? "?" + cvSerialQ() : "";
      const [last, prev, smp] = await Promise.all([
        api("/api/cv/last" + q).catch(() => null),
        api("/api/cv/prev" + q).catch(() => null),
        api("/api/cv/samples" + (q ? q + "&" : "?") + "archive=1").catch(() => null),      // вся лента архива: сколько проб — по «Варок в архиве»
      ]);
      cvLastResult = last && !last.empty ? last : null;
      cvPrevResult = prev && !prev.empty ? prev : null;
      cvSamples = (smp && smp.samples) || [];
      // старая проба не закреплена → окно следует за самой свежей
      if (!cvViewPinned || !cvView) {
        if (!cvView || !cvLastResult || cvView.ts !== cvLastResult.ts) cvGalIdx = 0;
        cvView = cvLastResult; cvViewPinned = false;
      }
      cvRenderScatter();
      cvLoadBoils(false);
      cvRenderStrip();
      cvShowFrame();
      cvLoadTrend();
      cvTrFollowLatest();
    } catch (e) { /* CV необязателен */ }
  }

  function cvModelRefresh() {
    const el = $("cvModelInfo"); if (!el) return;
    api("/api/cv/model").then((m) => {
      if (!m || m.error) { el.textContent = "сервис офлайн"; return; }
      const names = m.names ? Object.values(m.names).join(",") : "";
      el.textContent = (m.name || "—") + (m.seg ? " · seg" : "") + " · " + (m.device === "cpu" ? "CPU" : "GPU") + (names ? " · [" + names + "]" : "");
    }).catch(() => { el.textContent = "—"; });
  }
  // проверка модели по эталону (model_check): одна строка статуса + кнопка. Автозапуск после смены модели/порога делает сервер в перерыве между варками
  const mcFmt = (v, d) => (v === null || v === undefined ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d).replace(".", ","));
  const mcWhen = (t) => { const d = new Date(t * 1000), p = (n) => String(n).padStart(2, "0"); return p(d.getDate()) + "." + p(d.getMonth() + 1) + " " + p(d.getHours()) + ":" + p(d.getMinutes()); };
  let mcRunning = false;
  async function mcRefresh() {
    const el = $("mcText"), btn = $("mcRunBtn"); if (!el || !btn) return;
    let s = null;
    try { s = await api("/api/cv/model_check"); } catch (e) { }
    if (!s) return;
    const set = (txt, cls) => { el.textContent = txt; el.className = "micro-mcheck__txt" + (cls ? " " + cls : ""); };
    mcRunning = !!(s.state && s.state.running);
    btn.textContent = mcRunning ? "Остановить" : "Проверить модель";
    btn.disabled = !mcRunning && (!s.ref.present || !s.online);
    if (mcRunning) { set("Проверка модели: идёт, кадр " + s.state.done + " из " + s.state.total + (s.state.by === "auto" ? " (запущена сама, настройки изменились)" : ""), ""); return; }
    if (!s.online) { set("Проверка модели: сервис распознавания не отвечает", "warn"); return; }
    if (!s.ref.present) { set("Проверка модели: эталона нет — положи папку ref_set рядом с базой (" + s.ref.dir + ")", "warn"); return; }
    if (s.state && s.state.error) { set("Проверка модели не удалась: " + s.state.error, "off"); return; }
    const l = s.last;
    if (!l) { set("Модель ещё не проверялась" + (s.current_tag ? " (" + s.current_tag + ")" : "") + " — проверится сама в перерыве между варками", "warn"); return; }
    const z = l.zone || {};
    const nums = "мука " + mcFmt(z.fines_rel, 0) + " %, размер " + mcFmt(z.size_rel, 1) + " %, найдено " + (z.found === null || z.found === undefined ? "—" : Math.round(z.found)) + " %";
    const verdict = l.ok ? "в допуске" : "вне допуска: " + ((l.verdict && l.verdict.reasons) || []).join("; ");
    const stale = s.stale ? " · настройки изменились — проверка устарела, повторится в перерыве между варками" : "";
    set("Проверена " + mcWhen(l.t) + " (" + (l.tag || "—") + "): " + nums + " — " + verdict + stale, !l.ok ? "off" : s.stale ? "warn" : "ok");
  }
  function wireModelCheck() {
    const btn = $("mcRunBtn"); if (!btn) return;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const r = await fetch(mcRunning ? "/api/cv/model_check/cancel" : "/api/cv/model_check/run", { method: "POST" }).then((x) => x.json());
        const why = { boil: "идёт варка — проверка запустится сама после неё", no_ref: "нет эталонной папки ref_set", sidecar_offline: "сервис распознавания не отвечает", running: "уже идёт" };
        if (r && r.started === false && why[r.reason]) { const el = $("mcText"); if (el) { el.textContent = "Проверка модели: " + why[r.reason]; el.className = "micro-mcheck__txt warn"; } btn.disabled = false; return; }
      } catch (e) { }
      setTimeout(mcRefresh, 600);
    });
    mcRefresh();
  }
  // плашка «варка идёт не как обычные» (boil_anomaly.live): только когда ≥ 3 проб подряд вышли за коридор обычных варок при их СВ; иначе скрыта
  async function anomRefresh() {
    const bar = $("anomBar"); if (!bar) return;
    let a = null;
    try { a = await api("/api/cv/anomaly/live"); } catch (e) { }
    if (!a || a.state !== "anomaly" || !(a.items || []).length) { bar.hidden = true; return; }
    const f = (v, d) => Number(v).toFixed(d).replace(".", ",").replace(/^-/, "−");
    const txt = a.items.map((i) => i.name + " " + f(i.value, i.nd) + " " + i.unit + " — " + (i.word || (i.dir === "high" ? "выше" : "ниже")) + " обычного (" + (i.q1 === i.q3 ? f(i.q1, i.nd) : f(i.q1, i.nd) + (i.q1 < 0 ? " … " : "–") + f(i.q3, i.nd)) + ")").join("; ");
    bar.textContent = "Варка идёт не как обычные: " + txt + " · при СВ " + f(a.items[0].sv, 1) + ", " + a.n + " пробы подряд";
    bar.title = "Сравнение с " + a.n_ref + " прошлыми варками той же модели и порога" + (a.since_change ? " (после последнего изменения в журнале)" : "") + ". Тревога — только при заметном выходе за обычное.";
    bar.hidden = false;
  }
  function wireModelUpload() {
    const btn = $("cvModelBtn"), file = $("cvModelFile"), hint = $("cvModelHint");
    if (!btn || !file) return;
    btn.addEventListener("click", () => file.click());
    file.addEventListener("change", async () => {
      const f = file.files && file.files[0]; if (!f) return;
      if (hint) hint.textContent = "загрузка " + f.name + " (" + Math.round(f.size / 1e6) + "МБ)…";
      try {
        const buf = await f.arrayBuffer();
        const r = await fetch("/api/cv/model/upload?name=" + encodeURIComponent(f.name),
          { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: buf });
        const j = await r.json();
        if (j && j.detector) { if (hint) hint.textContent = "загружена: " + (j.detector.name || "ok"); cvModelRefresh(); cvHealth(); }
        else if (hint) hint.textContent = "ошибка: " + ((j && j.error) || "не удалось");
      } catch (e) { if (hint) hint.textContent = "ошибка загрузки"; }
      file.value = "";
      setTimeout(() => { if (hint) hint.textContent = ""; }, 6000);
    });
  }

  // настройки CV: повторяем, пока сервер не отдаст (иначе поля пустые, а «Сохранить пороги» ломает конфиг)
  function cvLoadSettings() {
    api("/api/cv/settings").then((c) => {
      if (!c || !c.groups) throw new Error("настройки CV ещё не готовы");
      cvFillSettings(c); cvSettingsLoaded = true; cvLoadTries = 0; lockSaves(false);
    }).catch(() => {
      cvSettingsLoaded = false; lockSaves(true);
      if (++cvLoadTries < 90) setTimeout(cvLoadSettings, 2000);
    });
  }
  function wireCV() {
    wireWindow();
    wireTeleToggle();
    wirePultBlocks();
    wireGallery();
    wireTrend();
    wireModelUpload();
    wireModelCheck();
    anomRefresh(); setInterval(anomRefresh, 20000);
    wireHoverTip();
    wireFracEdit();
    wireLayers();
    wireVolumeFields();
    wireBoilNav();
    cvModelRefresh();
    const en = $("cvEnable");
    if (en) en.addEventListener("change", () => { updateTriggerFields(); cvPostSettings({ enabled: en.checked }).then(cvHealth); });
    const save = $("cvSaveBtn");
    if (save) save.addEventListener("click", async () => {
      if (!cvSettingsLoaded) return;
      await cvPostSettings(cvCollectPatch());
      const h = $("cvSaveHint"); if (h) { h.textContent = "сохранено"; setTimeout(() => (h.textContent = ""), 1500); }
      cvRenderScatter();
    });
    const an = $("cvAnalyzeBtn");
    if (an) an.addEventListener("click", async () => {
      an.disabled = true;
      try { await api("/api/cv/analyze"); } catch (e) { }
      // ждём конца разбора по статусу (а не вслепую): пока running — опрашиваем, максимум 60 с
      const t0 = Date.now();
      const tick = async () => {
        const st = await cvHealth();
        if (st === "running" && Date.now() - t0 < 60000) { setTimeout(tick, 700); return; }
        cvRefresh(); an.disabled = false;
      };
      setTimeout(tick, 300);
    });
    // подтянуть настройки + первичные данные
    cvLoadSettings();
    cvHealth();
    cvRefresh();
    setInterval(() => {
      cvHealth(); if (cvWinOn || isCvPaneVisible() || isTeleCvVisible()) cvRefresh();
      if (isCvPaneVisible() || mcRunning) mcRefresh();
      const mi = $("cvModelInfo");                       // модель не подтянулась при старте — пробуем снова
      if (mi && (mi.textContent === "—" || mi.textContent === "сервис офлайн")) cvModelRefresh();
    }, 5000);
  }
  function isCvPaneVisible() {
    const p = $("teleStripCfg");
    return !!p && !p.hidden;
  }

