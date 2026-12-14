// static/js/home/widgets.js — блоки главной и плитки разделов меняются местами перетаскиванием мышкой. Порядок хранится
// на ПК программы (/api/ui/layout) и копией в браузере. Задаётся CSS-свойством order — узлы в DOM не переезжают,
// таблицы и журнал не перезапускаются.
(() => {
  const KEY = 'mv-dash-order';
  const GROUPS = [['nav', '.d-nav', '.d-tile'], ['grid', '.d-grid', '.d-card']];
  const BUSY = 'button, input, label, select, a.d-calm, .d-mini, ol, table';   // отсюда блок не тянется: свои действия и прокрутка
  const reset = document.getElementById('mvReset');
  if (!reset) return;

  const groups = GROUPS.map(([name, box, item]) => {
    const items = [...document.querySelectorAll(box + ' > ' + item)];
    items.forEach((el, i) => {
      el.dataset.home = i;
      el.style.order = i;
      el.setAttribute('draggable', 'false');
    });
    return { name, items };
  });

  function arrange(saved) {
    groups.forEach(({ name, items }) => {
      const order = saved?.[name] || [];
      // известные блоки — в сохранённом порядке, новые после обновления — следом, в стандартном
      [...items].sort((a, b) => {
        const x = order.indexOf(a.dataset.w), y = order.indexOf(b.dataset.w);
        return (x < 0 ? 100 + +a.dataset.home : x) - (y < 0 ? 100 + +b.dataset.home : y);
      }).forEach((el, i) => { el.style.order = i; });
    });
  }

  function local() {
    try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; }
  }

  let touched = false;
  function save(data) {
    touched = true;
    try { localStorage.setItem(KEY, JSON.stringify(data)); } catch (e) { console.warn('порядок блоков не сохранён в браузере', e); }
    fetch('/api/ui/layout', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
      .then((r) => r.json())
      .then((r) => { if (!r.ok) throw new Error('сервер не записал файл'); })
      .catch((e) => window.AppLog?.warn('home', 'Порядок блоков не сохранён на ПК программы', { error: e.message }));
  }

  const current = () => Object.fromEntries(groups.map((g) => [g.name,
    [...g.items].sort((a, b) => a.style.order - b.style.order).map((el) => el.dataset.w)]));

  arrange(local());                                         // сразу, чтобы блоки не прыгали после загрузки
  fetch('/api/ui/layout', { cache: 'no-store' }).then((r) => (r.ok ? r.json() : null)).then((saved) => {
    if (!saved || touched) return;
    arrange(saved);
    try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (e) { /* без копии в браузере */ }
  }).catch(() => {});

  // плавный переезд: запомнить, где блоки были, поменять порядок, доехать с прежнего места
  function move(items, change) {
    const before = new Map(items.map((el) => [el, el.getBoundingClientRect()]));
    change();
    items.forEach((el) => {
      const a = before.get(el), b = el.getBoundingClientRect();
      if (a.left === b.left && a.top === b.top) return;
      el.animate([{ transform: `translate(${a.left - b.left}px,${a.top - b.top}px)` }, { transform: 'none' }],
        { duration: 420, easing: 'cubic-bezier(.3,1.2,.4,1)' });
    });
  }

  let drag = null, swallow = false;
  function stop(drop) {
    if (!drag) return;
    const { el, over, group, started } = drag;
    drag = null;
    if (!started) return;
    swallow = true;
    setTimeout(() => { swallow = false; }, 0);              // клик после перетаскивания не должен открывать раздел
    move(group.items, () => {
      el.classList.remove('is-drag'); el.style.transform = '';
      document.body.classList.remove('mv-dragging');
      if (!over) return;
      over.classList.remove('is-over');
      if (drop) { [el.style.order, over.style.order] = [over.style.order, el.style.order]; save(current()); }
    });
  }

  groups.forEach((group) => group.items.forEach((el) => {
    el.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || e.pointerType !== 'mouse' || e.target.closest(BUSY)) return;
      drag = { el, group, x: e.clientX, y: e.clientY, sx: scrollX, sy: scrollY, over: null, started: false };
    });
    el.addEventListener('dragstart', (e) => e.preventDefault());
  }));

  window.addEventListener('pointermove', (e) => {
    if (!drag) return;
    if (!(e.buttons & 1)) { stop(false); return; }          // кнопку отпустили вне окна
    const dx = e.clientX - drag.x + scrollX - drag.sx, dy = e.clientY - drag.y + scrollY - drag.sy;
    if (!drag.started) {
      if (Math.hypot(dx, dy) < 7) return;
      drag.started = true;
      drag.el.classList.add('is-drag'); document.body.classList.add('mv-dragging');
      getSelection().removeAllRanges();
    }
    drag.el.style.transform = `translate(${dx}px,${dy}px) rotate(1.5deg) scale(1.03)`;
    if (e.clientY < 60) scrollBy(0, -14); else if (e.clientY > innerHeight - 60) scrollBy(0, 14);
    const hit = document.elementFromPoint(e.clientX, e.clientY);
    const over = drag.group.items.find((i) => i !== drag.el && i.contains(hit)) || null;
    if (over !== drag.over) {
      drag.over?.classList.remove('is-over'); over?.classList.add('is-over');
      drag.over = over;
    }
  });
  window.addEventListener('pointerup', () => stop(true));
  window.addEventListener('pointercancel', () => stop(false));
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape') stop(false); });
  window.addEventListener('click', (e) => { if (swallow) { e.preventDefault(); e.stopPropagation(); } }, true);

  reset.addEventListener('click', () => {
    groups.forEach((g) => move(g.items, () => g.items.forEach((el) => { el.style.order = el.dataset.home; })));
    save({});
  });
})();
