// ---------- КЗ: блок «Цвет» зоны — обучение порогов «цвет тот / не тот» ----------
// Как «обучить» у яркости: оператор записывает, как выглядит окно, когда нужный цвет ЕСТЬ, и когда его НЕТ; пороги ▲ и ▼
// ставятся посередине между долями цвета в двух наборах. Применяет человек кнопкой. Записи лежат в браузере (localStorage).
const MD_CL_KEY = 'mdColorLearn';
const MD_CL_PH = { yes: 'есть', no: 'нет' };
const MD_CL_FLOOR = 2;           // разброс долей меньше 2 % считаем таким: иначе ровная картинка даёт «отличный запас» на копеечной разнице
const MDC = { dur: 60, z: mdClLoad() };   // z: «камера-зона» → { sig, yes: [..], no: [..], phase, until, lastTs }

function mdClLoad() {
  try {
    const d = JSON.parse(localStorage.getItem(MD_CL_KEY)) || {};
    Object.values(d).forEach((L) => { L.phase = null; });
    return d;
  } catch (err) { return {}; }
}
function mdClSave() {
  try { localStorage.setItem(MD_CL_KEY, JSON.stringify(MDC.z)); } catch (err) { /* не критично */ }
}

// записи годятся, только пока образцы, допуск и место окна те же: иначе доля цвета — другое число
const mdClSig = (z) => JSON.stringify([z.color.samples, z.color.tol, z.points]);
function mdClGet(cam, z) {
  const L = MDC.z[cam.id + '-' + z.id];
  return L && L.sig === mdClSig(z) ? L : null;
}

// yes / no — доли цвета (%) при «есть» и «нет». null — данных мало; ok=false — наборы перекрываются или перепутаны
function mdClCalc(yes, no) {
  if (!yes || !no || yes.length < MD_LEARN_MIN || no.length < MD_LEARN_MIN) return null;
  const my = mdPct(yes, 50), mn = mdPct(no, 50);
  if (my < mn) return { my, mn, ok: false, swapped: true };
  const low = mdPct(no, 95), high = mdPct(yes, 5);          // ближние друг к другу края наборов
  if (!(high > low)) return { my, mn, ok: false, swapped: false };
  const gap = high - low;
  let off = Math.round(low + 0.4 * gap), on = Math.round(low + 0.6 * gap);   // порог цвета целые проценты, как поле в карточке
  off = Math.max(0, Math.min(99, off));
  on = Math.max(off + 1, Math.min(100, on));
  const spread = Math.max(mdPct(yes, 95) - mdPct(yes, 5), mdPct(no, 95) - mdPct(no, 5), MD_CL_FLOOR);
  const ratio = gap / spread;
  return { my, mn, on, off, ok: true, grade: ratio >= 1 ? 'good' : ratio >= 0.3 ? 'weak' : 'bad' };
}

const mdClDone = (L, ph) => !!(L && L.phase !== ph && L[ph] && L[ph].length >= MD_LEARN_MIN);
function mdClBtnText(L, ph) {
  if (L && L.phase === ph) return '■ ' + Math.max(0, Math.ceil((L.until - Date.now()) / 1000)) + ' с';
  return (mdClDone(L, ph) ? '✓ ' : '') + MD_CL_PH[ph] + ' ▶';
}

// строка «обучить» и место под результат — в блоке «Цвет»
function mdColorLearnHtml(cam, z, a) {
  const k = escapeHtml(cam.id + '-' + z.id), L = mdClGet(cam, z);
  const btn = (ph) => {
    const rec = L && L.phase === ph;
    return `<button type="button" class="btn-secondary md-lbtn${rec ? ' is-rec' : ''}${mdClDone(L, ph) ? ' is-done' : ''}" ${a} data-f="c${ph}" id="md-cb-${ph}-${k}"` +
      ` title="${rec ? 'Остановить запись' : `Записать долю цвета, когда нужный цвет ${ph === 'yes' ? 'ЕСТЬ в окне' : 'ОТСУТСТВУЕТ'}. Начинайте, когда это состояние держится уже с полминуты, и держите его, пока идёт отсчёт`}">${mdClBtnText(L, ph)}</button>`;
  };
  return `<div class="md-zone__row md-learn"><span class="md-lbl" title="Запишите оба состояния — цвет есть и цвета нет, порядок любой. Программа поставит пороги посередине между ними. Образцы и допуск менять до записи: после правки записи сбрасываются">обучить</span>` +
    `${btn('yes')}${btn('no')}<select ${a} data-f="cdur" title="Сколько записывать каждое состояние">${mdSel(MD_LEARN_DURS, MDC.dur)}</select></div>` +
    `<div class="md-learn__res" id="md-cr-${k}">${mdClResHtml(cam, z, a)}</div>`;
}

function mdClResHtml(cam, z, a) {
  const L = mdClGet(cam, z);
  if (!L || (!L.yes && !L.no)) return '';
  if (L.phase) return `<span class="md-learn__msg">идёт запись «${MD_CL_PH[L.phase]}»: значений ${L[L.phase].length}…</span>`;
  const reset = `<button type="button" class="btn-secondary md-x md-learn__reset" ${a} data-f="creset" title="Забыть записи и начать заново">сбросить</button>`;
  const few = ['yes', 'no'].find((ph) => L[ph] && L[ph].length < MD_LEARN_MIN);
  if (few) {
    return `<span class="md-learn__msg md-learn--bad">«${MD_CL_PH[few]}»: записано всего ${L[few].length} значений (нужно ≥ ${MD_LEARN_MIN}) — камера молчала, шла медленно или панель была закрыта. Запишите ещё раз или дольше.</span>${reset}`;
  }
  const miss = ['yes', 'no'].filter((ph) => !L[ph]);
  if (miss.length) return `<span class="md-learn__msg">записано «${MD_CL_PH[miss[0] === 'yes' ? 'no' : 'yes']}». Теперь запишите «${MD_CL_PH[miss[0]]}».</span>${reset}`;
  const r = mdClCalc(L.yes, L.no);
  const vals = `есть ≈ ${Math.round(r.my)} % · нет ≈ ${Math.round(r.mn)} %`;
  if (!r.ok) {
    return `<span class="md-learn__msg md-learn--bad">${vals}: ` + (r.swapped
      ? 'при «есть» цвета меньше, чем при «нет». Перепутаны записи или образцы взяты не с того цвета.'
      : 'значения перекрываются, по этому цвету «есть» и «нет» не различить. Возьмите ещё образцы пипеткой, поменяйте допуск или проверьте свет.') + `</span>${reset}`;
  }
  const word = { good: 'годится', weak: 'слабо: возможны ложные срабатывания', bad: 'почти не различить' }[r.grade];
  const same = z.color.on === r.on && z.color.off === r.off;
  return `<div class="md-learn__line md-learn--${r.grade}"><span>${vals} — ${word}</span></div><div class="md-learn__line">` + (same
    ? `<span class="md-learn--good">✓ пороги стоят: ▲ ${r.on} %, ▼ ${r.off} %</span>`
    : `<span>порог ▲ <b>${r.on} %</b>, ▼ <b>${r.off} %</b></span>` +
      `<button type="button" class="btn-primary md-learn__apply" ${a} data-f="capply" title="Поставить эти пороги цвету зоны">Применить</button>`) + `${reset}</div>`;
}

// кнопки строки «обучить» блока «Цвет»; true — поле обработано здесь
function mdOnColorLearn(t, cam, z) {
  const f = t.dataset.f;
  if (!['cyes', 'cno', 'cdur', 'capply', 'creset'].includes(f) || !z.color) return false;
  const k = cam.id + '-' + z.id;
  if (f === 'cdur') { MDC.dur = Number(t.value) || 60; return true; }
  if (f === 'creset') { delete MDC.z[k]; mdClSave(); mdClRepaint(cam, z); return true; }
  if (f === 'cyes' || f === 'cno') {
    const ph = f.slice(1);
    let L = mdClGet(cam, z);
    if (!L) L = MDC.z[k] = { sig: mdClSig(z), yes: null, no: null, phase: null, until: 0, lastTs: 0 };
    if (L.phase === ph) L.phase = null;                    // повторное нажатие — стоп, что успели — оставляем
    else Object.assign(L, { phase: ph, until: Date.now() + MDC.dur * 1000, lastTs: 0, [ph]: [] });
    mdClSave();
    mdClRepaint(cam, z);
    return true;
  }
  const L = mdClGet(cam, z), r = L && mdClCalc(L.yes, L.no);
  if (r && r.ok) mdEdit(() => { z.color.on = r.on; z.color.off = r.off; }, true);
  return true;
}

function mdClRepaint(cam, z) {
  const k = cam.id + '-' + z.id, L = mdClGet(cam, z);
  ['yes', 'no'].forEach((ph) => {
    const b = mdEl('md-cb-' + ph + '-' + k);
    if (!b) return;
    b.textContent = mdClBtnText(L, ph);
    b.classList.toggle('is-rec', !!(L && L.phase === ph));
    b.classList.toggle('is-done', mdClDone(L, ph));
  });
  const res = mdEl('md-cr-' + k);
  if (res) res.innerHTML = mdClResHtml(cam, z, `data-md="z" data-cam="${escapeHtml(cam.id)}" data-i="${cam.zones.indexOf(z)}"`);
}

// каждый опрос состояния: идёт запись — берём новую долю цвета (только кадры в норме и только новые)
function mdColorLearnTick(cam, res) {
  cam.zones.forEach((z) => {
    const L = z.color && mdClGet(cam, z);
    if (!L || !L.phase) return;
    const zl = res && res.alive && !res.corrupt ? (res.zones || []).find((q) => q.id === z.id) : null;
    if (Date.now() >= L.until) L.phase = null;             // время вышло (панель была закрыта) — значение уже из чужого состояния
    else if (zl && zl.color_pct != null && !MV.dirty && res.ts && res.ts !== L.lastTs) {
      L.lastTs = res.ts;
      L[L.phase].push(Number(zl.color_pct) || 0);
    }
    mdClSave();
    mdClRepaint(cam, z);
  });
}
