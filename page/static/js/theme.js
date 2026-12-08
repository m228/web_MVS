// static/js/theme.js — темы и одна кнопка в шапке: клик включает следующую. Новая тема расходится кругом от кнопки
// вместе с лучами (View Transitions; старый браузер просто меняет цвета). Подключается в <head> без defer, чтобы тема
// стояла до первой отрисовки.
// Новогодняя (ny) включается сама по дате компьютера с 18 декабря по 14 января. Это тёмно-синяя тема плюс атрибут
// data-ny (оформление — newyear.css и js/newyear.js). Выбор кнопкой сильнее календаря и держится до ближайшей границы
// сезона: так тему можно включить принудительно в любой день и так же выключить в праздники.
(function () {
  const STORAGE_KEY = 'ma-app-theme';          // обычная (не новогодняя) тема пользователя
  const PICK_KEY = 'ma-app-theme-pick';        // выбор кнопкой: {theme, period}
  const THEMES = [
    { id: 'light', label: 'светлая' },
    { id: 'navy', label: 'тёмно-синяя' },
    { id: 'dark', label: 'тёмная' },
    { id: 'ny', label: 'новогодняя' },
  ];
  const RAYS_MS = 1100;
  const DATE_CHECK_MS = 60000;                 // страницы на заводе не перезагружают неделями
  const root = document.documentElement;
  const embedded = new URLSearchParams(location.search).get('embed') === '1';   // вид внутри SCADA без праздников
  let running = false;

  function normalizeTheme(theme) {
    return THEMES.some((item) => item.id === theme) ? theme : 'dark';   // тёмная — первичная, пока человек не выбрал другую
  }

  function isSeason(date) {
    const m = date.getMonth() + 1, d = date.getDate();
    return (m === 12 && d >= 18) || (m === 1 && d <= 14);
  }

  // имя текущего отрезка «сезон / не сезон»: сменилось — ручной выбор больше не действует
  function periodKey(date) {
    const y = date.getFullYear();
    if (!isSeason(date)) return 'off' + y;
    return 'ny' + (date.getMonth() === 11 ? y : y - 1);
  }

  function read(key) {
    try { return localStorage.getItem(key); } catch (error) { return null; }
  }

  function getUsualTheme() {
    const theme = normalizeTheme(read(STORAGE_KEY));
    return theme === 'ny' ? 'dark' : theme;
  }

  function resolveTheme(date = new Date()) {
    if (embedded) return getUsualTheme();
    try {
      const pick = JSON.parse(read(PICK_KEY));
      if (pick && pick.period === periodKey(date)) return normalizeTheme(pick.theme);
    } catch (error) { /* испорченная запись — решает календарь */ }
    return isSeason(date) ? 'ny' : getUsualTheme();
  }

  function saveChoice(theme) {
    try {
      localStorage.setItem(PICK_KEY, JSON.stringify({ theme, period: periodKey(new Date()) }));
      if (theme !== 'ny') localStorage.setItem(STORAGE_KEY, theme);
    } catch (error) {
      console.warn('Не удалось сохранить тему интерфейса', error);
    }
  }

  function getCurrentTheme() {
    if (root.hasAttribute('data-ny')) return 'ny';
    return normalizeTheme(root.getAttribute('data-theme') || resolveTheme());
  }

  function nextTheme(theme) {
    return THEMES[(THEMES.findIndex((item) => item.id === theme) + 1) % THEMES.length].id;
  }

  const label = (id) => THEMES.find((item) => item.id === id).label;

  function syncControls(theme = getCurrentTheme()) {
    document.querySelectorAll('.mv-orb').forEach((button) => {
      button.title = `Тема: ${label(theme)}. Нажми — будет ${label(nextTheme(theme))}`;
    });
    const useDarkLogo = theme !== 'light';
    document.querySelectorAll('[data-theme-logo]').forEach((img) => {
      const src = useDarkLogo ? img.dataset.logoDark : img.dataset.logoLight;
      if (src) img.src = src;
    });
  }

  // только показывает тему; запоминает выбор saveChoice
  function applyTheme(theme) {
    const safeTheme = normalizeTheme(theme);
    const base = safeTheme === 'ny' ? 'navy' : safeTheme;

    root.toggleAttribute('data-ny', safeTheme === 'ny');
    root.setAttribute('data-theme', base);
    root.style.colorScheme = base === 'light' ? 'light' : 'dark';

    syncControls(safeTheme);
    return safeTheme;
  }

  // новая тема «расцветает» кругом от элемента from, сверху расходятся лучи
  function changeTheme(theme, from) {
    if (running || getCurrentTheme() === theme) return;
    saveChoice(theme);
    if (!document.startViewTransition || !from || document.hidden) { applyTheme(theme); return; }
    const r = from.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    const rays = document.createElement('div');
    rays.className = 'mv-rays ' + theme;
    rays.style.left = x + 'px';
    rays.style.top = y + 'px';
    rays.style.setProperty('--rays-ms', RAYS_MS * 1.25 + 'ms');
    running = true;
    root.classList.add('mv-theming');
    const transition = document.startViewTransition(() => { applyTheme(theme); document.body.appendChild(rays); });
    transition.ready.then(() => {
      root.animate({ clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
        { duration: RAYS_MS, easing: 'cubic-bezier(.55,.05,.3,1)', pseudoElement: '::view-transition-new(root)' });
      // переход длится, пока идут анимации псевдоэлементов: держим его до конца лучей
      root.animate({ opacity: [1, 1] }, { duration: RAYS_MS * 1.25, pseudoElement: '::view-transition-group(mv-rays)' });
    }).catch(() => {});                                          // эффект пропущен браузером — тема всё равно сменена
    transition.finished.finally(() => { rays.remove(); root.classList.remove('mv-theming'); running = false; });
  }

  function followCalendar() {
    const theme = resolveTheme();
    if (!running && theme !== getCurrentTheme()) applyTheme(theme);
  }

  function initThemeControls() {
    syncControls(applyTheme(resolveTheme()));
    document.querySelectorAll('.mv-orb').forEach((button) => {
      button.addEventListener('click', () => changeTheme(nextTheme(getCurrentTheme()), button));
    });
  }

  function loadHoliday() {
    const css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = '/static/newyear.css';
    const js = document.createElement('script');
    js.src = '/static/js/newyear.js';
    document.head.append(css, js);
  }

  applyTheme(resolveTheme());
  if (!embedded) loadHoliday();

  if (document.readyState === 'complete') initThemeControls();
  else document.addEventListener('DOMContentLoaded', initThemeControls);   // к этому моменту brand.js уже собрал шапку
  setInterval(followCalendar, DATE_CHECK_MS);

  window.AppTheme = {
    applyTheme,
    changeTheme,
    getCurrentTheme,
    resolveTheme,
    themes: THEMES.slice(),
  };
})();
