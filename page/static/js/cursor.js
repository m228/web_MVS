// static/js/cursor.js — своя мышка MaxVision: белая на светлой теме, тёмная на тёмных, по краю бежит трёхцветный перелив.
// Подменяет только стрелку, «руку» и текстовый курсор. Где программе нужен точный системный курсор (перекрестие при
// рисовании зон, «взять», изменение размера, ожидание) — остаётся системный. Выключается на главной («Своя мышка»).
(() => {
  const KEY = 'mv-cursor';                                    // 'off' — системная мышка
  const SIZE = 52;
  const SHAPES = {
    arrow: { hot: [9.6, 4.6], d: 'M9 5.8C9 4.2 10.8 3.5 11.9 4.6L22.9 15.3C24.1 16.5 23.3 18.4 21.6 18.5C18.2 18.7 15.2 19.9 12.4 22.1C11 23.2 9 22.3 9 20.5Z' },
    hand: { hot: [12.6, 5], d: 'M10.8 6.6C10.8 4.2 14.5 4.2 14.5 6.6V12.3C15.2 10.7 17.8 10.8 18.1 12.7C19 11.3 21.4 11.6 21.7 13.5C22.8 12.2 25.6 12.7 25.6 15.2V18.6C25.6 23.1 22.2 26.2 17.5 26.2C13.7 26.2 11.7 24.8 9.6 21.9L6.7 17.8C5.3 15.7 7.7 13.9 9.5 15.5L10.8 16.8Z' },
    text: { hot: [16, 16], d: 'M11.5 6H14.8L16 7.2L17.2 6H20.5V9H17.7V23H20.5V26H17.2L16 24.8L14.8 26H11.5V23H14.3V9H11.5Z' },
  };
  const LOOK = {
    light: { body: '#ffffff', edge: '#0b0b0f', third: '#aeb4c2' },
    dark: { body: '#12131a', edge: 'rgba(255,255,255,.75)', third: '#f2f3f7' },
  };
  const TEXT_FIELDS = 'textarea, input:not([type]), input[type=text], input[type=number], input[type=password], input[type=search], input[type=url], input[type=email], [contenteditable=""], [contenteditable=true]';

  const fine = window.matchMedia('(pointer: fine)').matches;
  const enabled = () => { try { return localStorage.getItem(KEY) !== 'off'; } catch (e) { return true; } };
  let on = false, el = null, shape = 'arrow', x = -200, y = -200, hidden = null, checkedAt = 0;

  function draw() {
    const c = LOOK[document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark'], s = SHAPES[shape];
    el.innerHTML = `<svg viewBox="0 0 32 32" width="${SIZE}" height="${SIZE}"><defs>
      <linearGradient id="mvCurGrad" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="13" y2="13" spreadMethod="repeat">
      <stop offset="0" stop-color="#ff1f2d"/><stop offset=".333" stop-color="#0080f8"/><stop offset=".666" stop-color="${c.third}"/><stop offset="1" stop-color="#ff1f2d"/>
      <animateTransform attributeName="gradientTransform" type="translate" from="0 0" to="13 13" dur="1.8s" repeatCount="indefinite"/></linearGradient></defs>
      <g stroke-linejoin="round"><path d="${s.d}" fill="none" stroke="${c.edge}" stroke-width="4"/>
      <path d="${s.d}" fill="${c.body}" stroke="url(#mvCurGrad)" stroke-width="2.7"/></g></svg>`;
    place();
  }

  function place() {
    const k = SIZE / 32, [hx, hy] = SHAPES[shape].hot;
    el.style.transform = `translate3d(${x - hx * k}px,${y - hy * k}px,0)`;
  }

  function release() {
    if (hidden) hidden.classList.remove('mv-nocur');
    hidden = null;
  }

  // какой курсор хотел показать сам интерфейс: снимаем своё скрытие и читаем стиль элемента под мышкой
  function examine(target) {
    release();
    checkedAt = performance.now();
    if (!(target instanceof Element) || target.tagName === 'IFRAME') { el.classList.remove('seen'); return; }
    const wanted = getComputedStyle(target).cursor;
    const isText = wanted === 'text' || (wanted === 'auto' && target.matches(TEXT_FIELDS));
    const next = isText ? 'text' : wanted === 'pointer' ? 'hand' : (wanted === 'auto' || wanted === 'default') ? 'arrow' : null;
    if (!next) { el.classList.remove('seen'); return; }       // crosshair, grab, resize, wait… — системный
    target.classList.add('mv-nocur');
    hidden = target;
    el.classList.add('seen');
    if (next !== shape) { shape = next; draw(); }
  }

  function move(e) {
    if (e.pointerType && e.pointerType !== 'mouse') { release(); el.classList.remove('seen'); return; }
    x = e.clientX; y = e.clientY;
    // программа сама меняет курсор над холстом и во время перетаскивания — перепроверяем не только при смене элемента
    if (e.target !== hidden || !hidden.classList.contains('mv-nocur') || performance.now() - checkedAt > 120) examine(e.target);
    place();
  }

  function recheck(e) {
    const target = e.target;
    setTimeout(() => { if (on) examine(target); }, 0);
  }

  function away() { if (!on) return; release(); el.classList.remove('seen'); }

  function down(e) {
    el.classList.add('down');
    recheck(e);
    if (e.pointerType !== 'mouse' || !el.classList.contains('seen')) return;
    const ring = document.createElement('span');
    ring.className = 'mv-click';
    ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px';
    el.parentNode.appendChild(ring);
    ring.addEventListener('animationend', () => ring.remove());
  }
  const up = (e) => { el.classList.remove('down'); recheck(e); };

  // в полноэкранном режиме видно только содержимое полноэкранного блока — мышку переносим внутрь
  function fullscreen() {
    const box = document.fullscreenElement;
    if (box && /^(VIDEO|IMG|CANVAS|IFRAME)$/.test(box.tagName)) away();
    else (box || document.body).appendChild(el);
  }

  const LISTEN = [[window, 'pointermove', move], [window, 'pointerdown', down], [window, 'pointerup', up], [window, 'blur', away],
    [document.documentElement, 'pointerleave', away], [document, 'fullscreenchange', fullscreen]];

  function set(value) {
    try { localStorage.setItem(KEY, value ? 'on' : 'off'); } catch (e) { console.warn('настройка мышки не сохранена', e); }
    apply(value);
  }

  function apply(value) {
    value = value && fine && !document.documentElement.classList.contains('embedded');
    if (value === on) return;
    on = value;
    if (on) {
      el = document.createElement('div');
      el.className = 'mv-cursor';
      document.body.appendChild(el);
      draw();
      LISTEN.forEach(([t, name, fn]) => t.addEventListener(name, fn, { capture: true, passive: true }));
    } else {
      LISTEN.forEach(([t, name, fn]) => t.removeEventListener(name, fn, { capture: true }));
      release();
      el.remove(); el = null;
    }
  }

  new MutationObserver(() => { if (on) draw(); }).observe(document.documentElement, { attributeFilter: ['data-theme'] });
  window.MvCursor = { set, enabled, available: fine };
  apply(enabled());
})();
