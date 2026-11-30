// static/js/home/web.js — паутина на фоне главной: точки плывут, близкие соединяются нитями, мышка притягивает и
// подсвечивает соседей. 30 кадров/с; на скрытой вкладке браузер кадры не выдаёт. Выключается кнопкой «Паутина».
window.MvWeb = (() => {
  const canvas = document.getElementById('mvWeb');
  if (!canvas) return null;
  const KEY = 'mv-web';
  const ctx = canvas.getContext('2d');
  const FRAME = 1000 / 30, AREA = 9000, MAX = 190, LINK = 135, REACH = 230;
  const mouse = { x: -1e4, y: -1e4 };
  let dots = [], w = 0, h = 0, last = 0, request = 0;
  let thread, glow, base;

  const enabled = () => { try { return localStorage.getItem(KEY) !== 'off'; } catch (e) { return true; } };

  function colors() {
    const theme = document.documentElement.getAttribute('data-theme');
    [thread, glow, base] = theme === 'light' ? ['37,99,235', '230,20,40', 0.30]
      : theme === 'navy' ? ['120,180,255', '0,160,255', 0.36] : ['190,195,215', '0,128,248', 0.30];
  }

  function seed() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    w = window.innerWidth; h = window.innerHeight;
    canvas.width = w * dpr; canvas.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const count = Math.min(MAX, Math.round(w * h / AREA));
    dots = Array.from({ length: count }, () => ({ x: Math.random() * w, y: Math.random() * h,
      vx: (Math.random() - 0.5) * 0.7, vy: (Math.random() - 0.5) * 0.7, m: 0 }));
  }

  function line(a, b, rgb, alpha, width) {
    ctx.strokeStyle = `rgba(${rgb},${alpha.toFixed(3)})`;
    ctx.lineWidth = width;
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
  }

  function frame(now) {
    request = requestAnimationFrame(frame);
    if (now - last < FRAME - 2) return;
    last = now;
    ctx.clearRect(0, 0, w, h);
    const near = [];
    for (const d of dots) {
      d.x += d.vx; d.y += d.vy;
      if (d.x < 0 || d.x > w) d.vx *= -1;
      if (d.y < 0 || d.y > h) d.vy *= -1;
      const dx = mouse.x - d.x, dy = mouse.y - d.y, dist = Math.hypot(dx, dy);
      d.m = Math.max(0, 1 - dist / REACH);
      if (d.m > 0) {                                      // лёгкое притяжение к курсору, но не в одну точку
        near.push(d);
        if (dist > 70) { d.x += dx * 0.006; d.y += dy * 0.006; }
      }
    }
    for (let i = 0; i < dots.length; i++) {
      const a = dots[i];
      for (let j = i + 1; j < dots.length; j++) {
        const b = dots[j], dist = Math.hypot(a.x - b.x, a.y - b.y);
        if (dist > LINK) continue;
        const k = 1 - dist / LINK, m = Math.min(a.m, b.m);
        line(a, b, m > 0.05 ? glow : thread, k * (base + m), 1 + m);
      }
    }
    for (const d of near) line(mouse, d, glow, d.m * 0.85, 1.2);
    for (const d of dots) {
      ctx.fillStyle = `rgba(${d.m > 0.05 ? glow : thread},${(base + 0.25 + d.m * 0.5).toFixed(3)})`;
      ctx.beginPath(); ctx.arc(d.x, d.y, 1.6 + d.m * 2, 0, 7); ctx.fill();
    }
  }

  function run(on) {
    cancelAnimationFrame(request);
    request = 0;
    ctx.clearRect(0, 0, w, h);
    if (on) { seed(); request = requestAnimationFrame(frame); }
  }

  window.addEventListener('pointermove', (e) => { mouse.x = e.clientX; mouse.y = e.clientY; }, { passive: true });
  document.documentElement.addEventListener('pointerleave', () => { mouse.x = mouse.y = -1e4; });
  window.addEventListener('resize', () => { if (request) seed(); });
  new MutationObserver(colors).observe(document.documentElement, { attributeFilter: ['data-theme'] });
  colors();
  run(enabled());

  return {
    enabled,
    set(on) {
      try { localStorage.setItem(KEY, on ? 'on' : 'off'); } catch (e) { console.warn('настройка паутины не сохранена', e); }
      run(on);
    },
  };
})();
