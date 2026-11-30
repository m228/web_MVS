// static/js/theme.js — три темы и одна кнопка в шапке: клик включает следующую. Новая тема расходится кругом от кнопки
// вместе с лучами (View Transitions; старый браузер просто меняет цвета). Подключается в <head> без defer, чтобы тема
// стояла до первой отрисовки.
(function () {
  const STORAGE_KEY = 'ma-app-theme';
  const THEMES = [
    { id: 'light', label: 'светлая' },
    { id: 'navy', label: 'тёмно-синяя' },
    { id: 'dark', label: 'тёмная' },
  ];
  const RAYS_MS = 1100;
  const root = document.documentElement;
  let running = false;

  function normalizeTheme(theme) {
    return THEMES.some((item) => item.id === theme) ? theme : 'light';
  }

  function getSavedTheme() {
    try {
      return normalizeTheme(localStorage.getItem(STORAGE_KEY));
    } catch (error) {
      return 'light';
    }
  }

  function getCurrentTheme() {
    return normalizeTheme(root.getAttribute('data-theme') || getSavedTheme());
  }

  function nextTheme(theme) {
    return THEMES[(THEMES.findIndex((item) => item.id === theme) + 1) % THEMES.length].id;
  }

  const label = (id) => THEMES.find((item) => item.id === id).label;

  function syncControls(theme = getCurrentTheme()) {
    document.querySelectorAll('.mv-orb').forEach((button) => {
      button.title = `Тема: ${label(theme)}. Нажми — будет ${label(nextTheme(theme))}`;
    });
    const useDarkLogo = theme === 'navy' || theme === 'dark';
    document.querySelectorAll('[data-theme-logo]').forEach((img) => {
      const src = useDarkLogo ? img.dataset.logoDark : img.dataset.logoLight;
      if (src) img.src = src;
    });
  }

  function applyTheme(theme) {
    const safeTheme = normalizeTheme(theme);

    root.setAttribute('data-theme', safeTheme);
    root.style.colorScheme = safeTheme === 'light' ? 'light' : 'dark';

    try {
      localStorage.setItem(STORAGE_KEY, safeTheme);
    } catch (error) {
      console.warn('Не удалось сохранить тему интерфейса', error);
    }

    syncControls(safeTheme);
    return safeTheme;
  }

  // новая тема «расцветает» кругом от элемента from, сверху расходятся лучи
  function changeTheme(theme, from) {
    if (running || getCurrentTheme() === theme) return;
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

  function initThemeControls() {
    syncControls(applyTheme(getSavedTheme()));
    document.querySelectorAll('.mv-orb').forEach((button) => {
      button.addEventListener('click', () => changeTheme(nextTheme(getCurrentTheme()), button));
    });
  }

  applyTheme(getSavedTheme());

  if (document.readyState === 'complete') initThemeControls();
  else document.addEventListener('DOMContentLoaded', initThemeControls);   // к этому моменту brand.js уже собрал шапку

  window.AppTheme = {
    applyTheme,
    changeTheme,
    getCurrentTheme,
    themes: THEMES.slice(),
  };
})();
