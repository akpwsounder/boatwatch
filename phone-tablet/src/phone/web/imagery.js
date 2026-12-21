// Saved satellite imagery behind a map. Used by the dashboard's swing track (phone and Pi).
// Tiles are <img> elements in their own layer, moved rather than remade on each redraw, so
// they don't flicker every time new readings come in.
window.BWImagery = (function () {
  let info = { areas: [], zooms: [14, 18], credit: '' };
  const lonOf = (x, z) => x / 2 ** z * 360 - 180;
  const latOf = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 2 ** z))) * 180 / Math.PI;
  const colOf = (lon, z) => (lon + 180) / 360 * 2 ** z;
  const rowOf = (lat, z) => (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z;
  // at: [lat, lon] of the anchor, so the device can note which saved areas are in use
  async function load(at) {
    try {
      const r = await fetch('/img/areas' + (at ? '?lat=' + at[0] + '&lon=' + at[1] : ''), { cache: 'no-store' });
      if (r.ok) info = await r.json();
    } catch (e) {}
    return info;
  }
  const covers = (lat, lon) => info.areas.some(a => a.got > 0 && a.bytes > 0
    && lat >= a.bounds[0] && lat <= a.bounds[2] && lon >= a.bounds[1] && lon <= a.bounds[3]);
  // view: {s, w, n, e} in degrees, X(lon) and Y(lat) give screen pixels, wide is the width in pixels.
  // live: where nothing is saved, show the state's imagery straight from its server (needs service).
  function draw(layer, view, live) {
    const have = layer._tiles = layer._tiles || new Map(), want = new Set();
    live = live && info.source;
    if (view) {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const exact = Math.log2(view.wide * dpr / 256 * 360 / (view.e - view.w));
      const z = Math.max(live ? 8 : info.zooms[0], Math.min(info.zooms[1], Math.round(exact)));
      const near = info.areas.filter(a => view.s < a.bounds[2] && view.n > a.bounds[0] && view.w < a.bounds[3] && view.e > a.bounds[1]);
      const top = Math.max(0, ...near.map(a => a.maxz || info.zooms[1]));   // finest level saved around here
      // coarser sets underneath fill in while the sharp one loads, or where it's missing
      const levels = [...new Set([z - 2, Math.min(z, top || z), z])].filter(q => q >= (live ? 8 : info.zooms[0])).map(q => [q, live]);
      if (live && z < info.zooms[0]) levels.push([info.zooms[0], false]);   // zoomed out: saved areas still show with no service
      for (const [q, live] of levels) for (const v of live ? [view] : near.map(a => ({ s: Math.max(view.s, a.bounds[0]), w: Math.max(view.w, a.bounds[1]), n: Math.min(view.n, a.bounds[2]), e: Math.min(view.e, a.bounds[3]) }))) {
        const x0 = Math.floor(colOf(v.w, q)), x1 = Math.floor(colOf(v.e, q));
        const y0 = Math.floor(rowOf(v.n, q)), y1 = Math.floor(rowOf(v.s, q));
        if ((x1 - x0 + 1) * (y1 - y0 + 1) > 150 || want.size > 400) continue;
        for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
          const w = lonOf(x, q), e = lonOf(x + 1, q), n = latOf(y, q), s = latOf(y + 1, q);
          const saved = q >= info.zooms[0] && near.some(a => q <= (a.maxz || info.zooms[1]) && (a.complete || !live)
            && s < a.bounds[2] && n > a.bounds[0] && w < a.bounds[3] && e > a.bounds[1]);
          if (!saved && !live) continue;
          const key = q + '/' + x + '/' + y; want.add(key);
          let im = have.get(key);
          if (!im) {
            im = new Image(); im.alt = ''; im.draggable = false;
            im.onload = () => { im.style.visibility = 'visible'; layer.parentNode.classList.add('has-sat'); };
            im.style.visibility = 'hidden';
            im.src = saved ? '/img/t/' + key : info.source.replace('{z}', q).replace('{y}', y).replace('{x}', x);
            have.set(key, im); layer.appendChild(im);
          }
          im.style.zIndex = q >= z ? 3 : q === z - 2 ? 1 : 2;
          const l = view.X(w), t = view.Y(n);
          im.style.left = l + 'px'; im.style.top = t + 'px';
          im.style.width = (view.X(e) - l + 0.6) + 'px'; im.style.height = (view.Y(s) - t + 0.6) + 'px';   // overlap hides seams
        }
      }
    }
    for (const [k, im] of have) if (!want.has(k)) { im.remove(); have.delete(k); }
    if (!have.size) layer.parentNode.classList.remove('has-sat');
  }
  return { load, covers, draw, get credit() { return info.credit; } };
})();

// Charted depths, rocks and obstructions (NOAA), drawn as SVG over the imagery on the Map tab and the
// swing track. The device keeps them in squares 0.1 degree by 0.2; this loads the ones in view.
window.BWChart = (function () {
  let meta = null;
  const cells = new Map();                       // 'row/column' -> its contents, or null while loading
  const HAZ = '#ff6b6b', DEEP = 60;              // hazards with more water than this over them are drawn faint
  async function load() {
    try {
      const r = await fetch('/img/chart', { cache: 'no-store' });
      if (r.ok) { const m = await r.json(); if (!meta || m.date !== meta.date) cells.clear(); meta = m; }
    } catch (e) {}
    return meta;
  }
  const ready = () => !!(meta && meta.date);
  function keys(v) {
    const out = [], a = Math.floor(v.s * 10 + 1e-9), b = Math.floor(v.n * 10 + 1e-9), c = Math.floor((v.w + 180) * 5 + 1e-9), d = Math.floor((v.e + 180) * 5 + 1e-9);
    if ((b - a + 1) * (d - c + 1) > 40) return out;
    for (let i = a; i <= b; i++) for (let j = c; j <= d; j++) out.push(i + '/' + j);
    return out;
  }
  // Loads the squares a view needs, then calls again() so the page can redraw. True when all are here.
  function need(v, again) {
    if (!ready()) return false;
    let all = true;
    for (const k of keys(v)) {
      if (cells.get(k)) continue;
      all = false;
      if (cells.has(k)) continue;
      cells.set(k, null);
      fetch('/img/chart/' + k + '?v=' + meta.date).then(r => r.ok ? r.json() : Promise.reject()).then(c => { cells.set(k, c); again(); })
        .catch(() => setTimeout(() => cells.delete(k), 5000));
    }
    return all;
  }
  const inView = v => keys(v).map(k => cells.get(k)).filter(Boolean);
  const x5 = s => s.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  // v: {s, w, n, e} in degrees; X(lon), Y(lat) give drawing units; px: drawing units per screen pixel; nm: width shown
  function svg(v, X, Y, px, nm) {
    if (!ready() || nm > 10) return '';
    const f = n => (+n).toFixed(px < 0.02 ? 5 : 2), cs = inView(v), lines = { a: '', b: '', c: '', d: '' };
    const labels = new Map(), words = (x, y, t, size, fill, anchor) => '<text x="' + f(x) + '" y="' + f(y) + '" text-anchor="' + (anchor || 'middle') + '" style="font-size:' + f(size * px) + 'px;fill:' + fill + '!important;paint-order:stroke;stroke:#0b1118;stroke-width:' + f(3 * px) + 'px;stroke-linejoin:round">' + t + '</text>';
    const bin = (x, y, size) => Math.floor(x / px / size) + ',' + Math.floor(y / px / size);
    let h = '', all = '', txt = '';
    for (const c of cs) for (const l of c.c || []) {
      let d = '', len = 0, ox, oy, mid = null; const n = (l.length - 1) / 2;
      for (let i = 0; i < n; i++) {
        const x = X(l[2 + 2 * i] / 1e5), y = Y(l[1 + 2 * i] / 1e5);
        d += (i ? 'L' : 'M') + f(x) + ' ' + f(y);
        if (i) len += Math.hypot(x - ox, y - oy);
        if (i === n >> 1) mid = [x, y];
        ox = x; oy = y;
      }
      all += d; lines[l[0] <= 0 ? 'a' : l[0] <= 30 ? 'b' : l[0] <= 60 ? 'c' : 'd'] += d;
      if (mid && l[0] > 0 && len > 70 * px) { const k = bin(mid[0], mid[1], 90); if (!labels.has(k)) labels.set(k, [mid, l[0]]); }
    }
    const path = (d, col, w, o) => d ? '<path d="' + d + '" fill="none" stroke="' + col + '" stroke-width="' + f(w * px) + '" stroke-opacity="' + (o || 1) + '" stroke-linejoin="round"/>' : '';
    h += path(all, '#0b1118', 3.4, 0.5) + path(lines.d, '#6f9fd0', 1) + path(lines.c, '#6fb8f0', 1.3) + path(lines.b, '#8fe0ff', 1.8) + path(lines.a, '#d8c07a', 1.4);
    // Foul ground and other hazard areas
    const seen = new Set();
    for (const c of cs) for (const a of c.a || []) {
      if (seen.has(a[0])) continue; seen.add(a[0]);
      const deep = a[3] != null && a[3] > DEEP, o = deep ? 0.4 : 1;
      const d = a[6].map(r => { let s = ''; for (let i = 0; i < r.length; i += 2) s += (i ? 'L' : 'M') + f(X(r[i + 1] / 1e5)) + ' ' + f(Y(r[i] / 1e5)); return s + (a[5] ? 'Z' : ''); }).join('');
      h += '<path d="' + d + '" fill="' + (a[5] ? HAZ : 'none') + '" fill-rule="evenodd" fill-opacity="' + 0.2 * o + '" stroke="' + HAZ + '" stroke-opacity="' + o + '" stroke-width="' + f(1.4 * px) + '" stroke-dasharray="' + f(4 * px) + ' ' + f(3 * px) + '"/>';
    }
    // Depths. Where they'd overlap, the shallowest one is shown.
    if (nm <= 5) {
      const best = new Map();
      for (const c of cs) for (const s of c.s || []) { const x = X(s[1] / 1e5), y = Y(s[0] / 1e5), k = bin(x, y, 34), o = best.get(k); if (!o || s[2] < o[2]) best.set(k, [x, y, s[2]]); }
      for (const [x, y, d] of best.values()) txt += words(x, y + 4 * px, d, 12, d <= 12 ? '#ffd479' : '#fff');
    }
    for (const [m, d] of labels.values()) txt += words(m[0], m[1] + 3 * px, d, 10, '#a9dcff');
    // Rocks, wrecks and obstructions, over everything else
    const r = (nm < 1.5 ? 6 : nm < 4 ? 4.5 : 3) * px, did = new Set(); let dark = '', red = '', dim = '';
    for (const c of cs) for (const z of c.h || []) {
      const x = X(z[1] / 1e5), y = Y(z[0] / 1e5), deep = z[4] != null && z[4] > DEEP;
      if (nm > 3) { const k = bin(x, y, 8); if (did.has(k)) continue; did.add(k); }
      const M = (a, b) => 'M' + f(x + a * r) + ' ' + f(y + b * r), l = (a, b) => 'l' + f(a * r) + ' ' + f(b * r), ring = M(-1.35, 0) + 'a' + f(1.35 * r) + ' ' + f(1.35 * r) + ' 0 1 0 ' + f(2.7 * r) + ' 0a' + f(1.35 * r) + ' ' + f(1.35 * r) + ' 0 1 0 ' + f(-2.7 * r) + ' 0';
      const plus = M(-1, 0) + l(2, 0) + M(0, -1) + l(0, 2), up = z[3] === 1 || z[3] === 2;
      const d = z[2] === 'wreck' ? M(-1.4, 0) + l(2.8, 0) + M(0, -1) + l(0, 2) + M(-0.7, -0.6) + l(0, 1.2) + M(0.7, -0.6) + l(0, 1.2)
        : z[2] === 'islet' || up ? M(0, -1) + l(1, 1.7) + l(-2, 0) + 'Z' : z[2] === 'pile' ? M(-0.6, -0.6) + l(1.2, 0) + l(0, 1.2) + l(-1.2, 0) + 'Z'
        : z[2] === 'obstruction' ? ring + M(-0.5, 0) + l(1, 0) : z[3] === 3 ? plus : plus + M(-0.7, -0.7) + l(1.4, 1.4) + M(-0.7, 0.7) + l(1.4, -1.4);
      dark += d; if (deep) dim += d; else red += d;
      if (z[4] != null && nm < 2 && !deep) txt += words(x + 1.6 * r, y + 4 * px, z[4], 11, HAZ, 'start');
    }
    return '<g class="chart" pointer-events="none">' + h + path(dark, '#0b1118', 4.5, 0.75) + path(dim, HAZ, 1.5, 0.5) + path(red, HAZ, 2) + txt + '</g>';
  }
  const LEVEL = { 1: 'partly above water', 2: 'always above water', 3: 'always underwater', 4: 'covers and uncovers with the tide', 5: 'awash at low tide', 6: 'floods at times', 7: 'floating' };
  function say(kind, level, ft, more, area) {
    const what = { rock: 'Rock', wreck: 'Wreck', pile: 'Piling', islet: 'Islet or rock above water', obstruction: area ? 'Foul ground or obstruction area' : 'Obstruction' }[kind];
    more = (more || '').split('. ').filter(t => t && !/^(foul area|foul ground)$/i.test(t)).join('. ');
    return what + (kind !== 'islet' && LEVEL[level] && !(area && level === 3) ? ', ' + LEVEL[level] : '') + (ft != null && ft > 0 ? ', ' + ft + ' ft over it at low tide' : level === 3 && ft == null ? ', depth unknown' : '') + (more ? '. ' + more : '');
  }
  const FT = 364812;
  function gap(a, lat, lon, k) {               // ft from a position to a hazard area (0 inside), and where
    let best = [Infinity, 0, 0], inside = false;
    for (const r of a[6]) for (let i = 0; i + 3 < r.length; i += 2) {
      const x1 = (r[i + 1] / 1e5 - lon) * k, y1 = (r[i] / 1e5 - lat) * FT, x2 = (r[i + 3] / 1e5 - lon) * k, y2 = (r[i + 2] / 1e5 - lat) * FT;
      const L = (x2 - x1) ** 2 + (y2 - y1) ** 2, t = L ? Math.max(0, Math.min(1, -(x1 * (x2 - x1) + y1 * (y2 - y1)) / L)) : 0, x = x1 + t * (x2 - x1), y = y1 + t * (y2 - y1), d = Math.hypot(x, y);
      if (d < best[0]) best = [d, x, y];
      if (a[5] && (y1 > 0) !== (y2 > 0) && 0 < (x2 - x1) * -y1 / (y2 - y1) + x1) inside = !inside;
    }
    return inside ? [0, 0, 0] : best;
  }
  // The closest charted hazard within `reach` ft that has 60 ft or less over it (or an unknown depth)
  function nearest(lat, lon, reach) {
    const k = FT * Math.cos(lat * Math.PI / 180), v = { s: lat - reach / FT, n: lat + reach / FT, w: lon - reach / k, e: lon + reach / k };
    let b = null;
    const tryit = (d, x, y, text) => { if (d <= reach && (!b || d < b.ft)) b = { ft: d, bearing: (Math.atan2(x, y) * 180 / Math.PI + 360) % 360, text }; };
    for (const c of inView(v)) {
      for (const z of c.h || []) if (!(z[4] > DEEP)) { const x = (z[1] / 1e5 - lon) * k, y = (z[0] / 1e5 - lat) * FT; tryit(Math.hypot(x, y), x, y, say(z[2], z[3], z[4], z[5])); }
      for (const a of c.a || []) if (!(a[3] > DEEP)) { const g = gap(a, lat, lon, k); tryit(g[0], g[1], g[2], say(a[1], a[2], a[3], a[4], true)); }
    }
    return b;
  }
  // Whether NOAA has a chart detailed enough to show rocks at a position
  function covered(lat, lon) {
    return !!(meta && meta.cover && meta.cover.some(g => {
      let hit = false;
      for (const r of g) for (let i = 0; i + 1 < r.length; i++) {
        const [x1, y1] = r[i], [x2, y2] = r[i + 1];
        if ((y1 > lat) !== (y2 > lat) && lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1) hit = !hit;
      }
      return hit;
    }));
  }
  return { load, ready, need, svg, nearest, covered, keys, get info() { return meta; } };
})();
