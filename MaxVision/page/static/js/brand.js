// static/js/brand.js — шапка MaxVision, общая для всех страниц: глаз-затвор слева, кнопка темы по центру (её оживляет
// theme.js), логотип Maximum Automation справа, фирменный фон. Разметка живёт здесь, в страницах — пустой <header data-brand>.
(() => {
  const header = document.querySelector('header[data-brand]');
  if (!header || document.documentElement.classList.contains('embedded')) return;   // встроенный вид (SCADA): без шапки и фона
  header.innerHTML = `
  <a class="mv-brand" href="/" title="На главную">
    <span class="mv-tile"><svg class="mv-eye" viewBox="-110 -110 220 220" aria-hidden="true"></svg></span>
    <svg class="mv-word" viewBox="0 1 833 100" role="img" aria-label="MAX.Vision"><g transform="translate(-7.14 100) scale(0.14 -0.14)" fill="currentColor"><path d="M50 677Q50 687 56.5 693.5Q63 700 73 700H167Q191.52 700 201.4 682L456.0 295Q540.36 424 710.6 682Q721.24 700 745 700H839Q849 700 855.5 693.5Q862 687 862 677V23Q862 13 855.0 6.5Q848 0 839 0H745Q735 0 728.5 6.5Q722 13 722 23V463Q722 472 718.5799999999999 473.5Q715.16 475 710.6 468Q642.2 365 467.4 98Q462.08 91 456.0 91.0Q449.92 91 444.6 98Q269.8 365 201.4 468Q196.84 475 193.42000000000002 473.5Q190 472 190 462V23Q190 13 183.5 6.5Q177 0 167 0H74Q64 0 57.0 6.5Q50 13 50 23Z"/><path transform="translate(672 0)" d="M50,23 L50,560 Q50,618 91,659 Q132,700 190,700 L610,700 Q668,700 709,659 Q750,618 750,560 L750,23 Q750,13 743.5,6.5 Q737,0 727,0 L633,0 Q623,0 616.5,6.5 Q610,13 610,23 L610,117 Q610,127 603.5,133.5 Q597,140 587,140 L300,140 L210,280 L587,280 Q597,280 603.5,286.5 Q610,293 610,303 L610,537 Q610,547 603.5,553.5 Q597,560 587,560 L213,560 Q203,560 196.5,553.5 Q190,547 190,537 L190,23 Q190,13 183.5,6.5 Q177,0 167,0 L73,0 Q63,0 56.5,6.5 Q50,13 50,23 Z"/><path transform="translate(1327 0)" d="M54 19 288 331Q302 351 288 369L54 681Q48 689 50.5 694.5Q53 700 63 700H191Q215 700 229 681L376 485Q381 478 390.0 478.0Q399 478 404 485L551 681Q565 700 588 700H716Q726 700 729.0 694.5Q732 689 726 681Q570 473 491 369Q479 350 491 331L726 19Q732 12 729.0 6.0Q726 0 716 0H588Q565 0 551 19L404 215Q399 222 390.0 222.0Q381 222 376 215L229 19Q215 0 191 0H63Q53 0 50.5 6.0Q48 12 54 19Z"/></g><circle cx="305" cy="90" r="10" fill="#FF0000"/><path transform="translate(315.86 100) scale(0.14 -0.14)" d="M51 677Q48 687 54 693Q59 700 68 700H168Q191 700 198 677L338 163Q345 140 368 140H432Q455 140 462 163L602 677Q609 700 632 700H732Q741 700 746 693Q752 687 749 677L571 23Q566 0 541 0H259Q234 0 229 23Z" fill="currentColor"/><path transform="translate(430.14 100) scale(0.14 -0.14)" d="M190 23Q190 13 183.5 6.5Q177 0 167 0H73Q63 0 56.5 6.5Q50 13 50 23V677Q50 687 56.5 693.5Q63 700 73 700H167Q177 700 183.5 693.5Q190 687 190 677Z" fill="currentColor"/><path transform="translate(464.43 100) scale(0.14 -0.14)" d="M50 560Q50 618 91.0 659.0Q132 700 190 700H656Q666 700 673.0 693.0Q680 686 680 677V583Q680 573 673.0 566.5Q666 560 656 560H213Q203 560 196.5 553.0Q190 546 190 537V444Q190 434 196.5 427.0Q203 420 213 420H610Q668 420 708.5 379.0Q749 338 749 280V140Q749 82 708.5 41.0Q668 0 610 0Q533 0 347.0 0.5Q161 1 73 1Q63 1 56.5 7.5Q50 14 50 24V117Q50 127 56.5 133.5Q63 140 73 140H586Q596 140 603.0 147.0Q610 154 610 164V257Q610 266 603.0 273.0Q596 280 586 280H190Q132 280 91.0 321.0Q50 362 50 420Z" fill="currentColor"/><path transform="translate(578.57 100) scale(0.14 -0.14)" d="M190 23Q190 13 183.5 6.5Q177 0 167 0H73Q63 0 56.5 6.5Q50 13 50 23V677Q50 687 56.5 693.5Q63 700 73 700H167Q177 700 183.5 693.5Q190 687 190 677Z" fill="currentColor"/><path transform="translate(612.86 100) scale(0.14 -0.14)" d="M50 140V560Q50 618 91.0 659.0Q132 700 190 700H610Q668 700 709.0 659.0Q750 618 750 560V140Q750 82 709.0 41.0Q668 0 610 0H190Q132 0 91.0 41.0Q50 82 50 140ZM213 140H587Q597 140 603.5 146.5Q610 153 610 163V537Q610 547 603.5 553.5Q597 560 587 560H213Q203 560 196.5 553.5Q190 547 190 537V163Q190 153 196.5 146.5Q203 140 213 140Z" fill="currentColor"/><path transform="translate(727.14 100) scale(0.14 -0.14)" d="M50 23V677Q50 686 57.0 693.0Q64 700 74 700H167Q190 700 206 682L595 232Q599 228 605 229Q610 231 610 237V677Q610 686 617.0 693.0Q624 700 633 700H727Q737 700 743.5 693.0Q750 686 750 677V23Q750 14 743.5 7.0Q737 0 727 0H633Q609 0 595 18Q455 178 206 468Q199 475 194.5 473.5Q190 472 190 462V23Q190 14 183.5 7.0Q177 0 167 0H74Q64 0 57.0 7.0Q50 14 50 23Z" fill="currentColor"/></svg>
  </a>
  <div class="mv-center">
    <button type="button" class="mv-orb" title="Сменить тему" aria-label="Сменить тему">
      <svg viewBox="0 0 40 40">
        <mask id="mvOrbMask"><rect width="40" height="40" fill="#fff"/><circle class="mv-orb__bite" cx="20" cy="20" r="10" fill="#000"/></mask>
        <g class="mv-orb__rays"><path d="M20 3v4.500M20 32.500v4.500M3 20h4.500M32.500 20h4.500M8 8l3.200 3.200M28.800 28.800L32 32M8 32l3.200-3.200M28.800 11.200L32 8"/></g>
        <g class="mv-orb__body"><circle class="mv-orb__disc" cx="20" cy="20" r="10" mask="url(#mvOrbMask)"/>
        <g class="mv-orb__craters"><circle cx="16.500" cy="17" r="2.300"/><circle cx="23.500" cy="23.500" r="2.900"/><circle cx="23.800" cy="15" r="1.400"/></g></g>
        <g class="mv-orb__stars"><circle cx="31" cy="10" r="1.500"/><circle cx="34" cy="21" r=".900"/><circle cx="10" cy="9" r=".800"/><circle cx="29" cy="31" r="1"/></g>
      </svg>
    </button>
  </div>
  <a class="mv-company" href="https://max-automation.ru/" target="_blank" rel="noopener" title="Maximum Automation">
    <img data-theme-logo data-logo-light="/static/icon/Logo_Black.png" data-logo-dark="/static/icon/Logo_White.png" src="/static/icon/Logo_Black.png" alt="Maximum Automation" />
  </a>
`;

  const bg = document.createElement('div');
  bg.className = 'mv-bg';
  bg.setAttribute('aria-hidden', 'true');
  bg.innerHTML = '<i></i><i></i><i></i><b></b><svg viewBox="-110 -110 220 220"><g transform="translate(0 0) scale(1)"><mask id="mvbgap" maskUnits="userSpaceOnUse" x="-130" y="-130" width="260" height="260"><rect x="-130" y="-130" width="260" height="260" fill="#fff"/><g fill="none" stroke="#000" stroke-width="5.5" stroke-linejoin="round"><polygon points="0,-40 34.2,-93.97 98.48,-17.36 34.64,-20"/><polygon points="34.64,-20 98.48,-17.36 64.28,76.6 34.64,20"/><polygon points="34.64,20 64.28,76.6 -34.2,93.97 0,40"/><polygon points="0,40 -34.2,93.97 -98.48,17.36 -34.64,20"/><polygon points="-34.64,20 -98.48,17.36 -64.28,-76.6 -34.64,-20"/><polygon points="-34.64,-20 -64.28,-76.6 34.2,-93.97 -0,-40"/></g></mask><g mask="url(#mvbgap)"><polygon points="0,-40 34.2,-93.97 98.48,-17.36 34.64,-20" fill="#FF0000" /><polygon points="34.64,-20 98.48,-17.36 64.28,76.6 34.64,20" fill="#0080F8" /><polygon points="34.64,20 64.28,76.6 -34.2,93.97 0,40" fill="#D6D6D6" /><polygon points="0,40 -34.2,93.97 -98.48,17.36 -34.64,20" fill="#FF0000" /><polygon points="-34.64,20 -98.48,17.36 -64.28,-76.6 -34.64,-20" fill="#0080F8" /><polygon points="-34.64,-20 -64.28,-76.6 34.2,-93.97 -0,-40" fill="#D6D6D6" /></g><polygon points="0,-31 26.85,-15.5 26.85,15.5 0,31 -26.85,15.5 -26.85,-15.5" fill="#FFFFFF" /><circle r="9" fill="none"/></g></svg>';
  document.body.prepend(bg);

  // ── глаз: геометрия и тайминг утверждённого «Закрута» ──
  const R = 100, PHI = 20 * Math.PI / 180, GAP = 5.5, OPEN = 40, MIN = 7, PUNCH = .055;
  const T_CLOSE = .09, T_HOLD = .09, T_OPEN = .20;
  const COLORS = ['#FF0000', '#0080F8', '#D6D6D6', '#FF0000', '#0080F8', '#D6D6D6'];
  const svg = header.querySelector('.mv-eye');
  const P = (a) => a.map((p) => p[0].toFixed(2) + ',' + p[1].toFixed(2)).join(' ');
  svg.innerHTML = '<g class="rot"><mask id="mvAp" maskUnits="userSpaceOnUse" x="-130" y="-130" width="260" height="260">'
    + '<rect x="-130" y="-130" width="260" height="260" fill="#fff"/><g class="cuts" fill="none" stroke="#000" stroke-width="' + GAP
    + '" stroke-linejoin="round">' + '<polygon/>'.repeat(6) + '</g></mask><g class="segs" mask="url(#mvAp)">' + '<polygon/>'.repeat(6)
    + '</g><polygon class="pup" fill="#fff"/></g><circle class="dot" fill="#0B0B0F"/>';
  const q = (s) => svg.querySelector(s), cuts = svg.querySelectorAll('.cuts polygon'), segs = svg.querySelectorAll('.segs polygon');
  let turn = 0, busy = false;

  function draw(k, rot) {
    const r0 = OPEN + (MIN - OPEN) * k, s = 1 - PUNCH * k;
    const pt = (r, a) => [s * r * Math.cos(a), s * r * Math.sin(a)];
    for (let i = 0; i < 6; i++) {
      const a0 = (-90 + 60 * i) * Math.PI / 180, a1 = a0 + Math.PI / 3;
      const pts = P([pt(r0, a0), pt(R, a0 + PHI), pt(R, a1 + PHI), pt(r0, a1)]);
      cuts[i].setAttribute('points', pts); segs[i].setAttribute('points', pts);
    }
    const pr = r0 * .775;
    q('.pup').setAttribute('points', P([0, 1, 2, 3, 4, 5].map((i) => pt(pr, (-90 + 60 * i) * Math.PI / 180))));
    q('.dot').setAttribute('r', (s * pr * .27).toFixed(2));
    q('.rot').setAttribute('transform', 'rotate(' + rot.toFixed(2) + ')');
  }

  function clack() {
    if (busy) return;
    busy = true;
    const t0 = performance.now(), base = turn;
    const step = (now) => {
      const t = (now - t0) / 1000, o = T_CLOSE + T_HOLD;
      if (t >= o + T_OPEN) { turn = (base + 60) % 360; draw(0, turn); busy = false; return; }
      let k = 1, rot = base;
      if (t < T_CLOSE) k = Math.pow(Math.max(0, t) / T_CLOSE, 2.2);
      else if (t >= o) {
        const x = (t - o) / T_OPEN, p = 1 + 2.25 * Math.pow(x - 1, 3) + 1.25 * Math.pow(x - 1, 2);
        k = 1 - p; rot = base + 60 * p;
      }
      draw(k, rot);
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  segs.forEach((p, i) => p.setAttribute('fill', COLORS[i]));
  draw(0, 0);

  // наведение — клац молча; клик — клац со щелчком и переход на главную
  const brand = header.querySelector('.mv-brand');
  const click = new Audio('/static/sound/click.wav');
  click.preload = 'auto';
  brand.addEventListener('mouseenter', clack);
  brand.addEventListener('focus', clack);
  brand.addEventListener('click', (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;     // «открыть в новой вкладке» — как обычная ссылка
    e.preventDefault();
    click.currentTime = 0;
    click.play().catch(() => {});                                             // звук запрещён браузером — переход всё равно будет
    clack();
    if (location.pathname !== '/') setTimeout(() => { location.href = '/'; }, 420);
  });
})();
