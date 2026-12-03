// static/js/newyear.js — новогоднее оформление: задний фон (ёлка, Дед Мороз, Снегурочка, снеговики, снег), ёлка на
// кнопке темы и гирлянды вокруг ячеек мультипросмотра. Подключает js/theme.js; пока у <html> нет атрибута data-ny,
// ничего не рисуется и циклы не крутятся.
(() => {
  const root = document.documentElement;
  const SHOWN_KEY = 'ma-ny-shown';
  const FRAME_MS = 50;                              // 20 кадров/с: на заводских ПК рядом идут камеры и анализ
  const SYNC_MS = 600;
  const SCALE = .7;                                 // гирлянда в программе мельче, чем нарисована
  const PAD = 34, GROW_MS = 4200, TURN = 96, AMP = 14;
  const BULB = ['#ff4d5e', '#ffd25a', '#52e08a', '#5ab8ff', '#ff8ad8'];
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');

  let scene = null, snow = null, flakes = [], garlands = [], raf = 0, syncTimer = 0, last = 0, tileNo = 0, dirty = true;
  const still = () => reduced.matches;              // в Windows выключены эффекты анимации
  const tileInfo = new WeakMap();                   // ячейка → {no, grown, g}

  function rng(seed) { return () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }; }

  /* ═════════════ гирлянда ═════════════ */
  function outline(w, h, R) {
    const x = PAD, y = PAD, segs = [], P = Math.PI;
    const line = (ax, ay, bx, by) => segs.push({ l: Math.hypot(bx - ax, by - ay), f: (t) => [ax + (bx - ax) * t, ay + (by - ay) * t] });
    const arc = (cx, cy, a, b) => segs.push({ l: R * Math.abs(b - a), f: (t) => [cx + R * Math.cos(a + (b - a) * t), cy + R * Math.sin(a + (b - a) * t)] });
    line(x + w / 2, y + h, x + w - R, y + h); arc(x + w - R, y + h - R, P / 2, 0); line(x + w, y + h - R, x + w, y + R); arc(x + w - R, y + R, 0, -P / 2);
    line(x + w - R, y, x + R, y); arc(x + R, y + R, -P / 2, -P); line(x, y + R, x, y + h - R); arc(x + R, y + h - R, P, P / 2); line(x + R, y + h, x + w / 2, y + h);
    const total = segs.reduce((a, s) => a + s.l, 0);
    const at = (d) => {
      d = ((d % total) + total) % total;
      for (const s of segs) { if (d <= s.l) return s.f(d / s.l); d -= s.l; }
      return segs[0].f(0);
    };
    return { total, at, frame: (d) => { const p = at(d), q = at(d + 1.5), o = at(d - 1.5); return { p, a: Math.atan2(q[1] - o[1], q[0] - o[0]) }; } };
  }
  function needle(c, x, y, a, len, col) { c.strokeStyle = col; c.lineWidth = 1.3; c.beginPath(); c.moveTo(x, y); c.lineTo(x + Math.cos(a) * len, y + Math.sin(a) * len); c.stroke(); }
  function ball(c, x, y, r, col) {
    c.fillStyle = '#d8b45a'; c.fillRect(x - 2, y - r - 3, 4, 4);
    const g = c.createRadialGradient(x - r * .35, y - r * .4, 1, x, y, r); g.addColorStop(0, '#fff'); g.addColorStop(.25, col); g.addColorStop(1, '#1b0a10');
    c.fillStyle = g; c.beginPath(); c.arc(x, y, r, 0, 7); c.fill();
  }
  function star(c, x, y, r) {
    c.fillStyle = '#ffd86b'; c.shadowColor = '#ffc83c'; c.shadowBlur = 14; c.beginPath();
    for (let k = 0; k < 10; k++) { const a = -Math.PI / 2 + k * Math.PI / 5, q = k % 2 ? r * .45 : r; c[k ? 'lineTo' : 'moveTo'](x + Math.cos(a) * q, y + Math.sin(a) * q); }
    c.closePath(); c.fill(); c.shadowBlur = 0;
  }
  function cone(c, x, y, r) {
    for (let row = 0; row < 5; row++) {
      const wd = [3, 5, 6, 5, 3][row];
      for (let k = -1; k <= 1; k++) { c.fillStyle = `hsl(26 48% ${24 + r() * 22}%)`; c.beginPath(); c.ellipse(x + k * wd * .8, y - 8 + row * 4.4, 3.4, 2.8, 0, 0, 7); c.fill(); }
    }
    c.fillStyle = 'rgba(240,248,255,.9)'; c.beginPath(); c.ellipse(x, y - 9, 4, 1.8, 0, 0, 7); c.fill();
  }
  function mandarin(c, x, y, r, seed) {
    const g = c.createRadialGradient(x - r * .35, y - r * .4, 1, x, y, r); g.addColorStop(0, '#ffd27a'); g.addColorStop(.45, '#ff9318'); g.addColorStop(1, '#b84a00');
    c.fillStyle = g; c.beginPath(); c.ellipse(x, y, r, r * .9, 0, 0, 7); c.fill();
    const q = rng(seed); c.fillStyle = 'rgba(150,60,0,.45)';
    for (let k = 0; k < 22; k++) { const a = q() * 6.28, d = Math.sqrt(q()) * r * .8; c.fillRect(x + Math.cos(a) * d, y + Math.sin(a) * d * .9, 1, 1); }
    c.fillStyle = '#4a6b1f'; c.beginPath(); c.arc(x, y - r * .72, 2.2, 0, 7); c.fill();
  }
  function leaf(c, x, y, a, len) {
    c.save(); c.translate(x, y); c.rotate(a); c.fillStyle = '#2f9150';
    c.beginPath(); c.moveTo(0, 0); c.quadraticCurveTo(len * .5, -len * .45, len, 0); c.quadraticCurveTo(len * .5, len * .45, 0, 0); c.fill();
    c.strokeStyle = '#b8e6a6'; c.lineWidth = .8; c.beginPath(); c.moveTo(1, 0); c.lineTo(len * .8, 0); c.stroke(); c.restore();
  }
  function mandarins(c, x, y, m) {                  // гроздь на углу: m = 1 слева, -1 справа
    leaf(c, x, y - 6, m > 0 ? -2.7 : -.45, 17); leaf(c, x, y - 6, m > 0 ? .5 : 2.65, 15);
    mandarin(c, x + m * 9, y + 7, 9, 31); mandarin(c, x - m * 3, y - 1, 11.5, 17);
    leaf(c, x - m * 3, y - 10, -1.57 - m * .7, 13);
  }
  function bow(c, x, y, tilt) {
    c.save(); c.translate(x, y); c.rotate(tilt);
    const g = c.createLinearGradient(0, -12, 0, 18); g.addColorStop(0, '#ff5364'); g.addColorStop(1, '#8f0f22');
    c.fillStyle = g; c.strokeStyle = '#ffd77a'; c.lineWidth = 1;
    for (const m of [1, -1]) {
      c.beginPath(); c.moveTo(m * 2, 2); c.quadraticCurveTo(m * 13, 10, m * 9, 24); c.lineTo(m * 6, 19); c.lineTo(m * 2, 23); c.quadraticCurveTo(m * 5, 11, 0, 3); c.fill(); c.stroke();
      c.beginPath(); c.moveTo(0, 0); c.bezierCurveTo(m * 7, -14, m * 23, -13, m * 19, -2); c.bezierCurveTo(m * 16, 9, m * 6, 8, 0, 0); c.fill(); c.stroke();
    }
    c.beginPath(); c.arc(0, 0, 4.5, 0, 7); c.fill(); c.stroke(); c.restore();
  }
  // лента обвивает ветки: рисуется только передняя половина витка, сдвиг фазы даёт вращение
  function ribbon(c, g, phase) {
    const turns = Math.round(g.total / TURN);
    const pt = (q) => { const a = q.d / g.total * Math.PI * 2 * turns - phase, k = Math.sin(a) * AMP; return [q.x + q.nx * k, q.y + q.ny * k, Math.cos(a)]; };
    for (let n = 1; n < g.way.length; n++) {
      const q = g.way[n]; if (Math.abs(q.d) > g.len) continue;
      const b = pt(q), face = b[2]; if (face <= 0) continue;
      const a = pt(g.way[n - 1]);
      c.beginPath(); c.moveTo(a[0], a[1]); c.lineTo(b[0], b[1]);
      c.strokeStyle = `hsl(42 90% ${34 + face * 24}%)`; c.lineWidth = 2 + face * 4; c.stroke();
      c.strokeStyle = `rgba(255,246,204,${face * face * .85})`; c.lineWidth = .6 + face * 1.2; c.stroke();
    }
  }

  // три слоя поверх ячейки: ветки, лента с огнями (перерисовывается), украшения. k — масштаб рисунка
  function build(tile, no, k, animate) {
    const w = tile.offsetWidth / k, h = tile.offsetHeight / k, dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cvs = [0, 1, 2].map(() => {
      const cv = document.createElement('canvas');
      cv.className = 'ny-g';
      cv.width = Math.round((w + PAD * 2) * k * dpr); cv.height = Math.round((h + PAD * 2) * k * dpr);
      Object.assign(cv.style, { width: (w + PAD * 2) * k + 'px', height: (h + PAD * 2) * k + 'px', left: -(PAD * k + 1) + 'px', top: -(PAD * k + 1) + 'px' });
      return cv;
    });
    const [base, light, top] = cvs.map((cv) => { const c = cv.getContext('2d'); c.setTransform(dpr * k, 0, 0, dpr * k, 0, 0); c.lineCap = 'round'; return c; });
    const R = 18 / k, o = outline(w, h, R), half = o.total / 2, items = [], decor = [], bulbs = [], r = rng(911 + no * 53);
    for (const dir of [1, -1]) {
      for (let s = 0; s < half; s += 2.6) {         // хвоя в три слоя и редкий иней
        const f = o.frame(dir * s), fwd = dir > 0 ? f.a : f.a + Math.PI, [x, y] = f.p, n = [];
        for (const side of [1, -1]) {
          n.push([fwd + side * (.8 + r() * .65), 12 + r() * 7, `hsl(${150 + r() * 18} 55% ${11 + r() * 10}%)`]);
          n.push([fwd + side * (.45 + r() * .75), 8 + r() * 8, `hsl(${132 + r() * 26} ${45 + r() * 18}% ${24 + r() * 17}%)`]);
          if (r() < .35) n.push([fwd + side * (.2 + r() * .6), 5 + r() * 6, `hsl(${108 + r() * 30} 48% ${44 + r() * 14}%)`]);
        }
        if (r() < .09) n.push([fwd + (r() - .5) * 2.2, 11, 'rgba(232,244,255,.85)']);
        items.push({ s, draw: () => n.forEach((v) => needle(base, x, y, ...v)) });
      }
      for (let s = 26; s < half - 24; s += 34) {
        const [x, y] = o.at(dir * s), i = Math.round(s / 34);
        bulbs.push({ s, d: dir * s, x: x + (r() - .5) * 9, y: y + (r() - .5) * 9, col: BULB[(i + no) % BULB.length] });
      }
      for (let s = 88, i = 0; s < half - 60; s += 118 + r() * 26, i++) {
        const [x, y] = o.at(dir * s), rr = 8 + r() * 2.5, col = ['#d92d3f', '#e0a722', '#cfe3f5'][(i + (dir > 0 ? 0 : 1)) % 3];
        decor.push({ s: s + 14, draw: () => { if (i % 3 === 2) cone(top, x, y, r); else ball(top, x, y + 3, rr, col); } });
      }
    }
    // углы по очереди: у одной камеры мандарины, у соседней банты
    for (const m of [1, -1]) {
      const x = m > 0 ? PAD + 9 : PAD + w - 9;
      for (const upper of [true, false]) {
        const y = upper ? PAD + 5 : PAD + h - 7;
        decor.push({
          s: Math.min(upper ? half - w / 2 + R : w / 2, half),
          draw: () => { if (no % 2) bow(top, x, y, -.5 * m * (upper ? 1 : -1)); else mandarins(top, x - m * 5, y - (upper ? 2 : -1), m); },
        });
      }
    }
    const apex = o.at(half);
    decor.push({ s: half, draw: () => star(top, apex[0], apex[1], 17) });
    items.sort((a, b) => a.s - b.s); decor.sort((a, b) => a.s - b.s);
    const way = [];
    for (let d = -half; d <= half; d += 4) { const f = o.frame(d); way.push({ d, x: f.p[0], y: f.p[1], nx: -Math.sin(f.a), ny: Math.cos(f.a) }); }
    tile.append(...cvs);
    return { tile, cvs, light, w: w + PAD * 2, h: h + PAD * 2, items, decor, bulbs, way, total: o.total, half,
      next: 0, nextD: 0, len: 0, t0: performance.now() + (no % 4) * 260, grow: animate ? GROW_MS : 0 };
  }

  function step(g, now) {
    const k = g.grow && !still() ? Math.min(1, Math.max(0, (now - g.t0) / g.grow)) : 1;
    g.len = g.half * (1 - (1 - k) * (1 - k)) + (k === 1 ? 1 : 0);
    while (g.next < g.items.length && g.items[g.next].s <= g.len) g.items[g.next++].draw();
    while (g.nextD < g.decor.length && g.decor[g.nextD].s <= g.len) g.decor[g.nextD++].draw();
    const c = g.light, spin = still() ? 0 : now / 1000;
    c.clearRect(0, 0, g.w, g.h);
    ribbon(c, g, spin * 1.5);
    for (const b of g.bulbs) {
      if (b.s > g.len) continue;
      const v = still() ? .8 : .5 + .5 * Math.sin(b.d / g.total * Math.PI * 8 - spin * 2.4);   // волна света по кругу
      c.fillStyle = b.col;
      c.globalAlpha = .08 + v * .16; c.beginPath(); c.arc(b.x, b.y, 12, 0, 7); c.fill();
      c.globalAlpha = .1 + v * .18; c.beginPath(); c.arc(b.x, b.y, 7, 0, 7); c.fill();
      c.globalAlpha = .5 + v * .5; c.beginPath(); c.arc(b.x, b.y, 3.6, 0, 7); c.fill();
      c.globalAlpha = v; c.fillStyle = '#fff'; c.beginPath(); c.arc(b.x - .8, b.y - .8, 1.3, 0, 7); c.fill();
    }
    c.globalAlpha = 1;
  }

  function drop(info) { if (info.g) { info.g.cvs.forEach((cv) => cv.remove()); info.g = null; } }

  // ячейки появляются, переезжают и меняют размер без событий для нас — сверяемся по таймеру
  function syncTiles() {
    const list = [];
    document.querySelectorAll('.multi-tile').forEach((tile) => {
      let info = tileInfo.get(tile);
      if (!info) { info = { no: tileNo++, grown: false, g: null, key: '' }; tileInfo.set(tile, info); }
      const hidden = tile.closest('.multi-grid.is-over, .multi-grid.is-dense, .mw-gallery') || tile.offsetWidth < 90 || tile.offsetHeight < 70;
      if (hidden) { drop(info); return; }
      const key = tile.offsetWidth + 'x' + tile.offsetHeight;
      if (!info.g || info.key !== key || !info.g.cvs[0].isConnected) {
        drop(info);
        info.g = build(tile, info.no, SCALE, !info.grown);
        info.grown = true; info.key = key; dirty = true;
      }
      list.push(info.g);
    });
    garlands = list;
  }

  /* ═════════════ задний фон ═════════════ */
  const DRIFT = `<svg class="ny-drift" viewBox="0 0 1000 92" preserveAspectRatio="none">
    <path fill="#8fb1d3" opacity=".6" d="M0 40C90 8 170 20 260 46S450 66 560 44 760 6 860 30 960 44 1000 28V92H0Z"/>
    <path fill="#dcecfb" d="M0 62C80 38 150 48 240 66S420 86 540 68 720 44 830 60 940 66 1000 52V92H0Z"/></svg>`;

  const HEROES = `<svg class="ny-heroes ny-art" viewBox="0 0 220 220" preserveAspectRatio="xMidYMax meet">
    <g class="rise" style="--d:2.5s"><g class="sway">
      <path d="M22 62L16 208" stroke="#cfe8ff" stroke-width="5" stroke-linecap="round"/>
      <path class="tw" fill="#9fe0ff" stroke="#fff" d="M23 38l5 12 12 5-12 5-5 12-5-12-12-5 12-5z"/>
      <path fill="#c2182f" d="M70 86C50 100 38 160 30 206H130C122 160 110 100 90 86Z"/>
      <path fill="#f4faff" d="M73 92H87L90 200H70Z"/><rect x="27" y="196" width="106" height="15" rx="7" fill="#f4faff"/>
      <path fill="#e0b447" d="M49 138H111L113 148H47Z"/><rect x="72" y="135" width="16" height="16" rx="3" fill="#ffe08a" stroke="#9a7418" stroke-width="2"/>
      <path d="M62 98Q36 112 25 128" stroke="#c2182f" stroke-width="17" stroke-linecap="round" fill="none"/><circle cx="23" cy="129" r="9" fill="#2a63b0"/>
      <path d="M99 98Q122 114 124 137" stroke="#c2182f" stroke-width="17" stroke-linecap="round" fill="none"/><circle cx="125" cy="144" r="9" fill="#2a63b0"/>
      <circle cx="80" cy="68" r="19" fill="#ffd0b0"/>
      <path fill="#f4faff" d="M60 70Q54 96 66 112Q70 126 80 136Q90 126 94 112Q106 96 100 70Q92 84 80 78Q68 84 60 70Z"/>
      <path fill="#f4faff" d="M66 77Q73 70 80 76Q87 70 94 77Q87 84 80 80Q73 84 66 77Z"/>
      <circle cx="73" cy="63" r="2.4" fill="#23324a"/><circle cx="87" cy="63" r="2.4" fill="#23324a"/><circle cx="80" cy="70" r="4.5" fill="#f0917c"/>
      <path fill="#c2182f" d="M58 52Q60 22 80 20Q102 22 102 52Z"/><rect x="55" y="46" width="50" height="12" rx="6" fill="#f4faff"/>
    </g></g>
    <g class="rise" style="--d:2.9s">
      <path fill="#63b8ee" d="M158 112C146 128 134 170 126 208H212C204 170 192 128 180 112Z"/>
      <path fill="#f4faff" d="M165 116H173L176 202H162Z"/><rect x="123" y="199" width="92" height="13" rx="6" fill="#f4faff"/>
      <path d="M156 122Q140 136 138 154" stroke="#63b8ee" stroke-width="13" stroke-linecap="round" fill="none"/><circle cx="138" cy="159" r="7" fill="#f4faff"/>
      <path d="M182 122Q197 134 200 152" stroke="#63b8ee" stroke-width="13" stroke-linecap="round" fill="none"/><circle cx="201" cy="157" r="7" fill="#f4faff"/>
      <circle cx="169" cy="95" r="17" fill="#ffd8bd"/>
      <path fill="#f3c552" d="M152 96Q150 74 169 74Q188 74 186 96Q180 82 169 83Q158 82 152 96Z"/>
      <path d="M184 94Q196 112 188 130Q185 138 190 148" stroke="#f3c552" stroke-width="8" stroke-linecap="round" fill="none"/>
      <path fill="#8fd2ff" stroke="#fff" stroke-width="2.5" d="M149 80Q150 58 169 50Q188 58 189 80Q169 70 149 80Z"/><circle class="tw" cx="169" cy="62" r="3.5" fill="#fff"/>
      <circle cx="163" cy="95" r="2.2" fill="#23324a"/><circle cx="175" cy="95" r="2.2" fill="#23324a"/>
      <path d="M164 103Q169 107 174 103" stroke="#c2455a" stroke-width="2" fill="none" stroke-linecap="round"/>
      <rect x="156" y="109" width="26" height="8" rx="4" fill="#f4faff"/>
    </g></svg>`;

  function bigTree() {
    const lamps = [[96, 84], [124, 82], [84, 128], [110, 138], [139, 127], [66, 180], [96, 192], [128, 192], [156, 178], [48, 229], [78, 243], [110, 248], [142, 242], [173, 228], [111, 60]]
      .map(([x, y], i) => {
        const col = BULB[i % BULB.length];
        return `<g class="p" style="--d:${(1.45 + i * .07).toFixed(2)}s"><g class="tw" style="--t:${-(i % 4) * .7}s"><circle cx="${x}" cy="${y}" r="12" fill="${col}" opacity=".22"/><circle cx="${x}" cy="${y}" r="6.5" fill="${col}"/><circle cx="${x - 2}" cy="${y - 2}" r="1.8" fill="#fff"/></g></g>`;
      }).join('');
    return `<svg class="ny-tree-big ny-art" viewBox="0 0 220 290" preserveAspectRatio="xMidYMax meet">
      <defs><linearGradient id="nyFir" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#3fb874"/><stop offset="1" stop-color="#0a4a30"/></linearGradient></defs>
      <rect class="p" x="97" y="244" width="26" height="36" rx="3" fill="#6d421f"/>
      <g fill="url(#nyFir)" stroke="#0a3f29" stroke-width="2" stroke-linejoin="round">
        <path class="p" style="--d:.2s" d="M110 150L206 250Q186 244 170 257Q150 242 132 258Q110 244 88 258Q70 242 50 257Q34 244 14 250Z"/>
        <path class="p" style="--d:.45s" d="M110 108L190 197Q172 192 158 204Q140 190 126 205Q110 192 94 205Q80 190 62 204Q48 192 30 197Z"/>
        <path class="p" style="--d:.7s" d="M110 68L172 143Q156 139 144 150Q126 137 110 151Q94 137 76 150Q64 139 48 143Z"/>
        <path class="p" style="--d:.95s" d="M110 30L153 92Q139 89 130 98Q120 88 110 99Q100 88 90 98Q81 89 67 92Z"/>
      </g>
      <g fill="none" stroke="#ffd77a" stroke-width="2.5" stroke-linecap="round">
        <path class="p" style="--d:1.2s" d="M88 74Q112 94 138 76"/><path class="p" style="--d:1.3s" d="M68 123Q112 152 154 123"/><path class="p" style="--d:1.4s" d="M50 175Q112 212 172 174"/><path class="p" style="--d:1.5s" d="M34 226Q112 270 188 224"/>
      </g>${lamps}
      <g class="p" style="--d:2.3s"><path class="tw" fill="#ffd86b" stroke="#fff3c4" stroke-width="2" d="M110 2l8 17 18 2-13.5 12.5 4 18L110 42l-16.5 9.5 4-18L84 21l18-2z"/></g>
      <g class="p" style="--d:1.9s"><rect x="24" y="254" width="42" height="30" rx="3" fill="#d92d3f"/><path d="M45 254v30M24 267h42" stroke="#ffd77a" stroke-width="5"/><path d="M45 254q-14-16-14-4t14 4q14-16 14-4t-14 4" fill="#ffd77a"/></g>
      <g class="p" style="--d:2.1s"><rect x="150" y="260" width="34" height="26" rx="3" fill="#3478d9"/><path d="M167 260v26M150 271h34" stroke="#eef6ff" stroke-width="4"/></g>
      <g class="p" style="--d:2.2s"><circle cx="139" cy="278" r="10" fill="#ff9318"/><circle cx="124" cy="282" r="8" fill="#ffa42e"/><path d="M139 268q8-6 12-1-7 5-12 1" fill="#2f9150"/></g></svg>`;
  }

  // [слева %, снизу vh, высота vh, шарф, ведро вместо цилиндра, задержка]
  const MEN = [[25, 3, 25, '#d92d3f', false, 3.3], [38, 9, 14, '#2f9150', true, 3.5], [55, 4, 20, '#e0a722', false, 3.7], [63, 12, 12, '#8a4fd0', true, 3.9]];
  const snowmen = () => MEN.map(([left, bottom, height, scarf, bucket, d]) => {
    const hat = bucket
      ? '<path d="M31 26h38l-6-22H37z" fill="#3478d9"/><rect x="27" y="24" width="46" height="5" rx="2" fill="#245aa8"/>'
      : '<rect x="35" y="3" width="30" height="24" rx="2" fill="#20293a"/><rect x="26" y="24" width="48" height="5" rx="2" fill="#20293a"/><rect x="35" y="18" width="30" height="5" fill="#d92d3f"/>';
    return `<svg class="ny-man ny-art" viewBox="0 0 100 140" style="left:${left}%;bottom:${bottom}vh;height:${height}vh"><g class="p" style="--d:${d}s">
      <path d="M30 74L6 58M13 63L8 70M70 74L94 56M87 61L93 68" stroke="#7a4a24" stroke-width="3.5" stroke-linecap="round" fill="none"/>
      <circle cx="50" cy="108" r="31" fill="#f2f9ff"/><circle cx="50" cy="72" r="23" fill="#fbfdff"/><circle cx="50" cy="42" r="18" fill="#fff"/>
      <path d="M32 56Q50 66 68 56L69 64Q50 75 31 64Z" fill="${scarf}"/><path d="M62 63l9 22-9 3-7-22z" fill="${scarf}"/>
      <circle cx="43" cy="38" r="2.6" fill="#20293a"/><circle cx="57" cy="38" r="2.6" fill="#20293a"/><path d="M50 44l20 4-20 4z" fill="#ff8a1f"/>
      <circle cx="50" cy="78" r="2.6" fill="#20293a"/><circle cx="50" cy="95" r="2.6" fill="#20293a"/><circle cx="50" cy="108" r="2.6" fill="#20293a"/>${hat}</g></svg>`;
  }).join('');

  // дальние ёлочки: [слева %, снизу vh, высота vh]
  const firs = () => [[19, 11, 27], [32, 13, 17], [47, 10, 33], [71, 12, 22]].map(([left, bottom, height]) =>
    `<svg class="ny-fir" viewBox="0 0 60 100" style="left:${left}%;bottom:${bottom}vh;height:${height}vh;width:${height * .6}vh"><path fill="#4aa586" d="M30 0L48 30H40L54 56H44L60 84H34V100H26V84H0L16 56H6L20 30H12Z"/></svg>`).join('');

  const ORB_TREE = `<svg class="ny-orb-tree" viewBox="0 0 110 130" aria-hidden="true">
    <rect x="48" y="108" width="14" height="17" rx="2" fill="#7a4a24"/>
    <g fill="#269458" stroke="#0a4a2e" stroke-width="1.5" stroke-linejoin="round">
      <path d="M55 58L106 112Q93 108 84 115Q72 108 62 116Q55 110 47 116Q37 108 26 115Q17 108 4 112Z"/><path d="M55 36L94 86Q83 82 75 89Q65 82 55 90Q45 82 35 89Q27 82 16 86Z"/><path d="M55 15L82 59Q72 56 66 62Q55 55 44 62Q38 56 28 59Z"/></g>
    <g fill="none" stroke="#ffd77a" stroke-width="2" stroke-linecap="round"><path d="M40 47Q55 58 72 49"/><path d="M29 72Q55 88 82 71"/><path d="M18 99Q55 118 94 95"/></g>
    <circle class="tw" cx="50" cy="42" r="4" fill="#ff4d5e"/><circle class="tw" style="--t:-.8s" cx="66" cy="55" r="4" fill="#5ab8ff"/><circle class="tw" style="--t:-1.6s" cx="43" cy="68" r="4.5" fill="#ffd25a"/><circle class="tw" cx="71" cy="78" r="4.5" fill="#ff4d5e"/><circle class="tw" style="--t:-.8s" cx="31" cy="101" r="5" fill="#ff4d5e"/><circle class="tw" style="--t:-1.6s" cx="57" cy="103" r="5" fill="#5ab8ff"/><circle class="tw" cx="82" cy="102" r="5" fill="#ffd25a"/>
    <path fill="#ffd86b" stroke="#fff3c4" d="M55 1l4 9 10 1-7.5 6.5 2.5 10-9-5.5-9 5.5 2.5-10L41 11l10-1z"/></svg>`;
  const HAT = '<svg class="ny-hat" viewBox="0 0 48 40" aria-hidden="true"><path d="M5 31C9 13 22 2 33 7c6 3 9 9 10 15l-6-4 1 13z" fill="#d92d3f"/><rect x="2" y="28" width="40" height="10" rx="5" fill="#f6faff"/><circle cx="43" cy="23" r="5" fill="#f6faff"/></svg>';

  function decorateHeader() {
    const orb = document.querySelector('.mv-orb');
    if (!orb || orb.querySelector('.ny-orb-tree')) return;
    orb.insertAdjacentHTML('beforeend', ORB_TREE);
    document.querySelector('.mv-tile')?.insertAdjacentHTML('beforeend', HAT);
  }

  function sizeSnow() {
    snow.width = window.innerWidth; snow.height = window.innerHeight;
    const r = rng(5);
    const n = Math.min(260, Math.round(snow.width * snow.height / 8000));
    flakes = Array.from({ length: n }, () => ({ x: r() * snow.width, y: r() * snow.height, r: .8 + r() * 2.6, p: r() * 6.28 }));
    dirty = true;
  }

  function stepSnow(now, dt) {
    const c = snow.getContext('2d');
    c.clearRect(0, 0, snow.width, snow.height);
    c.fillStyle = '#eef6ff';
    for (const f of flakes) {
      if (!still()) {
        f.y += dt * (.012 + f.r * .012); f.x += Math.sin(now / 1400 + f.p) * .35;
        if (f.y > snow.height + 4) { f.y = -4; f.x = Math.random() * snow.width; }
      }
      c.globalAlpha = .25 + f.r * .2; c.beginPath(); c.arc(f.x, f.y, f.r, 0, 7); c.fill();
    }
    c.globalAlpha = 1;
  }

  function loop(now) {
    raf = requestAnimationFrame(loop);
    if (now - last < FRAME_MS) return;
    const dt = Math.min(now - last, 120); last = now;
    if (still() && !dirty) return;                  // без анимации перерисовываем только после изменений
    dirty = false;
    stepSnow(now, dt);
    for (const g of garlands) {
      const box = g.tile.getBoundingClientRect();
      if (still() || (box.bottom > -40 && box.top < window.innerHeight + 40)) step(g, now);   // за экраном не рисуем
    }
  }

  function mount() {
    if (scene) return;
    // появление показываем при включении темы и один раз за вкладку, а не на каждом переходе между страницами
    let fresh = true;
    try { fresh = sessionStorage.getItem(SHOWN_KEY) !== '1'; sessionStorage.setItem(SHOWN_KEY, '1'); } catch (e) { /* покажем */ }
    decorateHeader();
    scene = document.createElement('div');
    scene.id = 'nyScene';
    scene.setAttribute('aria-hidden', 'true');
    scene.innerHTML = firs() + DRIFT + HEROES + bigTree() + snowmen() + '<canvas></canvas>';
    if (fresh) scene.classList.add('in');
    document.body.prepend(scene);
    snow = scene.querySelector('canvas');
    sizeSnow();
    window.addEventListener('resize', sizeSnow);
    if (!fresh) document.querySelectorAll('.multi-tile').forEach((t) => tileInfo.set(t, { no: tileNo++, grown: true, g: null, key: '' }));
    syncTiles();
    syncTimer = setInterval(syncTiles, SYNC_MS);
    raf = requestAnimationFrame(loop);
  }

  function unmount() {
    if (!scene) return;
    cancelAnimationFrame(raf); clearInterval(syncTimer);
    window.removeEventListener('resize', sizeSnow);
    document.querySelectorAll('.multi-tile').forEach((tile) => {
      const info = tileInfo.get(tile);
      if (info) { drop(info); info.grown = false; }  // при следующем включении гирлянда вырастет заново
    });
    garlands = [];
    scene.remove(); scene = null;
    try { sessionStorage.removeItem(SHOWN_KEY); } catch (e) { /* не страшно */ }
  }

  const update = () => (root.hasAttribute('data-ny') && !root.classList.contains('embedded') ? mount() : unmount());
  function start() {
    new MutationObserver(update).observe(root, { attributeFilter: ['data-ny'] });
    update();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
