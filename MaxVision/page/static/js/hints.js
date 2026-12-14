/* Режим подсказок («?»). Подключение: <script src="/static/js/hints.js" data-page="microscope" defer>
   и кнопка <button id="hintsBtn" class="hint-btn">. Тексты — /static/hints/<data-page>.json:
   { "items": [ { "sel": "css-селектор блока", "title": "...", "short": "1–3 предложения",
                  "more": ["пункт", ...], "ordered": true|false, "pos": "tr" | "in", "note": "для разработчика" } ] }
   «note» видна только в режиме разработчика (адрес с #hints-dev). Блок, которого нет на экране, пропускается.
   Ничего не пишет в приложение и на сервер: только читает JSON и рисует поверх страницы. */
(function () {
  'use strict';
  var script = document.currentScript;
  var PAGE = script && script.getAttribute('data-page');
  var btn = document.getElementById('hintsBtn');
  if (!PAGE || !btn) return;

  var items = null;        // загруженные подсказки
  var loading = null;
  var wantOn = false;
  var on = false;
  var layer, dim, spot, bar, card;
  var dots = [];
  var cur = null;          // показанная подсказка
  var pinned = false;
  var closeT = 0;
  var raf = 0;

  function el(tag, cls, parent) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (parent) parent.appendChild(n);
    return n;
  }
  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }
  function isDev() { return /hints-dev/.test(location.hash) || localStorage.getItem('hintsDev') === '1'; }

  function load(cb) {
    if (items) return cb();
    if (!loading) loading = fetch('/static/hints/' + PAGE + '.json', { cache: 'no-cache' })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (j) { items = (j.items || []).map(function (it, i) { it.n = i + 1; return it; }); })
      .catch(function (e) { console.warn('hints: не загрузились тексты', e); items = []; });
    loading.then(cb);
  }

  function build() {
    layer = el('div', 'hint-layer', document.body);
    dim = el('div', 'hint-dim', layer);
    spot = el('div', 'hint-spot', layer);
    bar = el('div', 'hint-bar', layer);
    bar.innerHTML = '<div><b>Режим подсказок</b><span>наведите на блок</span></div>';
    var x = el('button', null, bar); x.type = 'button'; x.textContent = 'Выйти'; x.onclick = exit;
    items.forEach(function (it) {
      var d = el('div', 'hint-dot', layer);
      d.textContent = it.n;
      d.style.display = 'none';
      d.addEventListener('mouseenter', function () { if (!pinned) show(it); });
      d.addEventListener('click', function (e) {
        e.stopPropagation();
        if (pinned && cur === it) { pinned = false; hide(); } else { show(it); pinned = true; }
      });
      it._dot = d;
    });
    card = el('div', 'hint-card', layer);
    card.addEventListener('mouseenter', function () { clearTimeout(closeT); });
    card.addEventListener('mouseleave', function () { if (!pinned) scheduleHide(); });
  }

  function target(it) {
    var e = document.querySelector(it.sel);
    if (!e || !e.getClientRects().length) return null;
    var r = e.getBoundingClientRect();
    if (r.width < 8 || r.height < 8 || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) return null;
    return { e: e, r: r };
  }

  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }

  function frame() {
    if (!on) return;
    items.forEach(function (it) {
      var t = target(it);
      it._t = t;
      if (!t) { it._dot.style.display = 'none'; return; }
      var x = it.pos === 'in' ? t.r.left + 10 : t.r.right - 14;
      var y = it.pos === 'in' ? t.r.top + 10 : t.r.top - 12;
      it._dot.style.display = '';
      it._dot.style.left = clamp(x, 6, innerWidth - 30) + 'px';
      it._dot.style.top = clamp(y, 6, innerHeight - 30) + 'px';
      it._dot.classList.toggle('is-cur', it === cur);
    });
    if (cur) {
      if (!cur._t) { hide(); } else { placeSpot(cur._t.r); placeCard(cur._t.r); }
    }
    raf = requestAnimationFrame(frame);
  }

  function placeSpot(r) {
    spot.style.left = (r.left - 3) + 'px'; spot.style.top = (r.top - 3) + 'px';
    spot.style.width = (r.width + 6) + 'px'; spot.style.height = (r.height + 6) + 'px';
  }
  function placeCard(r) {
    var m = 12, cw = card.offsetWidth, ch = card.offsetHeight;
    var x = r.right + m, y = r.top;
    if (x + cw > innerWidth - m) x = r.left - cw - m;                 // справа не влезло — слева
    if (x < m) { x = clamp(r.left, m, innerWidth - cw - m); y = r.bottom + m; }   // узко — под блоком
    if (y + ch > innerHeight - m) y = innerHeight - ch - m;
    if (y < m) y = m;
    card.style.left = x + 'px'; card.style.top = y + 'px';
  }

  function show(it) {
    clearTimeout(closeT);
    if (cur === it) return;
    cur = it;
    var more = '';
    if (it.more && it.more.length) {
      var tag = it.ordered ? 'ol' : 'ul';
      more = '<div class="hint-more"><' + tag + '>' + it.more.map(function (t) { return '<li>' + esc(t) + '</li>'; }).join('') + '</' + tag + '></div>' +
        '<button type="button" class="hint-link">Подробнее ▾</button>';
    }
    var note = (it.note && isDev()) ? '<div class="hint-note">⚠ ' + esc(it.note) + '</div>' : '';
    card.innerHTML = '<h4><i>' + it.n + '</i>' + esc(it.title) + '</h4><p>' + esc(it.short) + '</p>' + more + note;
    var lk = card.querySelector('.hint-link');
    if (lk) lk.onclick = function () {
      var m = card.querySelector('.hint-more'); m.classList.toggle('open');
      lk.textContent = m.classList.contains('open') ? 'Свернуть ▴' : 'Подробнее ▾';
    };
    layer.classList.add('has-spot');
    if (it._t) { placeSpot(it._t.r); placeCard(it._t.r); }
    card.classList.add('show');
  }
  function hide() {
    cur = null; pinned = false;
    card.classList.remove('show');
    layer.classList.remove('has-spot');
  }
  function scheduleHide() { clearTimeout(closeT); closeT = setTimeout(function () { if (!pinned) hide(); }, 200); }

  function onMove(e) {
    if (!on || pinned) return;
    var under = document.elementFromPoint(e.clientX, e.clientY);
    if (!under) return;
    if (card.contains(under) || (under.classList && under.classList.contains('hint-dot'))) return;
    var best = null, bestA = Infinity;
    items.forEach(function (it) {
      if (!it._t || !it._t.e.contains(under)) return;
      var a = it._t.r.width * it._t.r.height;
      if (a < bestA) { best = it; bestA = a; }
    });
    if (best) show(best); else if (cur) scheduleHide();
  }
  function onDown(e) {          // клик мимо карточки снимает закрепление
    if (!on || !pinned) return;
    if (card.contains(e.target) || (e.target.classList && e.target.classList.contains('hint-dot'))) return;
    pinned = false; hide();
  }
  function onKey(e) {
    if (e.key === 'Escape' && on) {
      e.preventDefault();
      if (pinned || cur) hide(); else exit();
      return;
    }
    if ((e.key === '?' || (e.key === '/' && e.shiftKey)) && !e.ctrlKey && !e.metaKey && !e.altKey) {
      var t = e.target, tag = t && t.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
      e.preventDefault(); toggle();
    }
  }

  function enter() {
    wantOn = true;
    btn.setAttribute('aria-pressed', 'true');
    load(function () {
      if (!wantOn || on) return;
      if (!items.length) { exit(); return; }
      if (!layer) build();
      on = true;
      layer.style.display = '';
      btn.classList.add('is-on'); btn.setAttribute('aria-pressed', 'true');
      document.addEventListener('mousemove', onMove, true);
      document.addEventListener('mousedown', onDown, true);
      raf = requestAnimationFrame(frame);
    });
  }
  function exit() {
    wantOn = false;
    btn.setAttribute('aria-pressed', 'false');
    if (!on) return;
    on = false; cancelAnimationFrame(raf);
    if (cur) hide();
    layer.style.display = 'none';
    btn.classList.remove('is-on'); btn.setAttribute('aria-pressed', 'false');
    document.removeEventListener('mousemove', onMove, true);
    document.removeEventListener('mousedown', onDown, true);
  }
  function toggle() { if (wantOn) exit(); else enter(); }

  // счётчик на кнопке: сколько подсказок есть на экране прямо сейчас (у каждой вкладки свои), чтобы о них знали
  function badge() {
    if (on || !items || document.hidden) return;
    var n = 0;
    items.forEach(function (it) { if (target(it)) n++; });
    if (n) btn.setAttribute('data-count', n); else btn.removeAttribute('data-count');
  }
  load(function () { badge(); setInterval(badge, 1000); });

  btn.addEventListener('click', toggle);
  document.addEventListener('keydown', onKey);
  document.addEventListener('fullscreenchange', exit);
  if (/hints-on/.test(location.hash)) enter();
})();
