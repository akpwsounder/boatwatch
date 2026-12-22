// BoatWatch route finder. Finds the shortest way by water between points, and checks any route against
// NOAA's chart, using the depth grid the boat device makes with "Download depths and rocks" (imagery.py).
// No AI and no internet: the same points and settings always give the same route.
// BWRouteCore does the work and has no page in it, so it can run in the background (a web worker).
function BWRouteCore(G) {
  'use strict';
  // G: {s, w, dlat, dlon, rows, cols, low, top}. low: least depth the chart allows for, ft (255: no
  // detailed chart or not surveyed). top: 0 land or dries, 1 rock of unknown depth, 2 to 254 shallow spot
  // of that depth, 255 nothing shallow known.
  const { s, w, dlat, dlon, rows, cols, low, top } = G, NM = dlat * 60, FT = NM * 6076.12;   // one square, about 0.024 nm or 146 ft
  const END_NM = 0.3;          // close to a stop the grid is too coarse for a harbor or beach, so it may cross there, flagged
  const KX = Math.cos((s + rows * dlat / 2) * Math.PI / 180) * dlon / dlat;                   // squares are this wide for their height
  const DANGER = 1, NOCHART = 2, UNSURE = 4, NEAR = 8, EDGY = 16;
  const COST = new Float32Array(32);
  for (let k = 0; k < 32; k++) COST[k] = k & 3 ? 300 : (k & UNSURE ? (k & NEAR ? 25 : 12) : k & NEAR ? 12 : 1) + (k & EDGY ? 0.3 : 0);
  const Y = lat => (lat - s) / dlat, X = lon => (lon - w) / dlon, LAT = y => s + y * dlat, LON = x => w + x * dlon;
  const inGrid = p => Y(p[0]) >= 0 && Y(p[0]) < rows && X(p[1]) >= 0 && X(p[1]) < cols;
  const apart = (a, b) => Math.hypot((a[0] - b[0]) * 60, (a[1] - b[1]) * 60 * Math.cos((a[0] + b[0]) * Math.PI / 360));

  // The part of the grid around some positions, with every square sorted by how safe it is
  function area(pts, padNm, min, offFt) {
    const pad = padNm / NM, ys = pts.map(p => Y(p[0])), xs = pts.map(p => X(p[1]));
    const r0 = Math.max(0, Math.floor(Math.min(...ys) - pad)), r1 = Math.min(rows, Math.ceil(Math.max(...ys) + pad) + 1);
    const c0 = Math.max(0, Math.floor(Math.min(...xs) - pad / KX)), c1 = Math.min(cols, Math.ceil(Math.max(...xs) + pad / KX) + 1);
    const R = r1 - r0, C = c1 - c0;
    if (R <= 0 || C <= 0) return null;
    const N = R * C, dist = new Uint8Array(N), code = new Uint8Array(N);
    for (let r = 0; r < R; r++) for (let c = 0, i = r * C, g = (r + r0) * cols + c0; c < C; c++, i++, g++) {
      dist[i] = top[g] < min ? 0 : 255;
      code[i] = (top[g] < min ? DANGER : 0) | (low[g] === 255 ? NOCHART : low[g] < min ? UNSURE : 0);
    }
    // Distance to the nearest land or danger, in fifths of a square
    for (let r = 0; r < R; r++) for (let c = 0; c < C; c++) {
      const i = r * C + c; let d = dist[i]; if (!d) continue;
      if (c) d = Math.min(d, dist[i - 1] + 5);
      if (r) { d = Math.min(d, dist[i - C] + 5); if (c) d = Math.min(d, dist[i - C - 1] + 7); if (c + 1 < C) d = Math.min(d, dist[i - C + 1] + 7); }
      dist[i] = d;
    }
    for (let r = R - 1; r >= 0; r--) for (let c = C - 1; c >= 0; c--) {
      const i = r * C + c; let d = dist[i]; if (!d) continue;
      if (c + 1 < C) d = Math.min(d, dist[i + 1] + 5);
      if (r + 1 < R) { d = Math.min(d, dist[i + C] + 5); if (c + 1 < C) d = Math.min(d, dist[i + C + 1] + 7); if (c) d = Math.min(d, dist[i + C - 1] + 7); }
      dist[i] = d;
    }
    const off = offFt / FT * 5 + (offFt ? 2.5 : 0), edgy = Math.min(254, off * 2 + 5);     // half a square more, since positions are only known to the square
    for (let i = 0; i < N; i++) if (dist[i]) code[i] |= dist[i] <= off ? NEAR : dist[i] <= edgy ? EDGY : 0;
    return { r0, c0, R, C, code };
  }

  function search(A, a, b) {
    const { r0, c0, R, C, code } = A, N = R * C, END = END_NM / NM;
    const ay = Y(a[0]) - r0, ax = X(a[1]) - c0, by = Y(b[0]) - r0, bx = X(b[1]) - c0;
    const from = Math.floor(ay) * C + Math.floor(ax), to = Math.floor(by) * C + Math.floor(bx), ty = Math.floor(by), tx = Math.floor(bx);
    const nearEnd = (y, x) => Math.hypot(y + 0.5 - ay, (x + 0.5 - ax) * KX) <= END || Math.hypot(y + 0.5 - by, (x + 0.5 - bx) * KX) <= END;
    const price = (y, x) => { const k = code[y * C + x]; return k & 3 && !nearEnd(y, x) ? Infinity : COST[k]; };
    const g = new Float32Array(N).fill(Infinity), via = new Int8Array(N).fill(-1), done = new Uint8Array(N);
    const DY = [1, -1, 0, 0, 1, 1, -1, -1], DX = [0, 0, 1, -1, 1, -1, 1, -1], DG = Math.hypot(1, KX), LEN = [1, 1, KX, KX, DG, DG, DG, DG];
    const h = (y, x) => { const p = Math.abs(y - ty), q = Math.abs(x - tx), m = Math.min(p, q); return m * DG + (p - m) + (q - m) * KX; };
    // A heap of squares to look at next, cheapest first
    let cap = 1 << 16, n = 0, hk = new Float32Array(cap), hi = new Int32Array(cap);
    const push = (k, i) => {
      if (n === cap) { cap *= 2; const a1 = new Float32Array(cap), a2 = new Int32Array(cap); a1.set(hk); a2.set(hi); hk = a1; hi = a2; }
      let c = n++; while (c) { const p = (c - 1) >> 1; if (hk[p] <= k) break; hk[c] = hk[p]; hi[c] = hi[p]; c = p; } hk[c] = k; hi[c] = i;
    };
    const pop = () => {
      const out = hi[0], k = hk[--n], i = hi[n]; let c = 0;
      for (;;) { let q = 2 * c + 1; if (q >= n) break; if (q + 1 < n && hk[q + 1] < hk[q]) q++; if (hk[q] >= k) break; hk[c] = hk[q]; hi[c] = hi[q]; c = q; }
      hk[c] = k; hi[c] = i; return out;
    };
    g[from] = 0; push(h(Math.floor(ay), Math.floor(ax)), from);
    while (n) {
      const i = pop(); if (done[i]) continue; done[i] = 1; if (i === to) break;
      const y = Math.floor(i / C), x = i - y * C, here = price(y, x);
      for (let d = 0; d < 8; d++) {
        const yy = y + DY[d], xx = x + DX[d]; if (yy < 0 || xx < 0 || yy >= R || xx >= C) continue;
        const j = yy * C + xx; if (done[j]) continue;
        const p = price(yy, xx); if (p === Infinity) continue;
        if (d > 3 && (price(y, xx) === Infinity || price(yy, x) === Infinity)) continue;       // no squeezing between two corners
        const v = g[i] + (here + p) / 2 * LEN[d];
        if (v < g[j]) { g[j] = v; via[j] = d; push(v + h(yy, xx), j); }
      }
    }
    if (from !== to && via[to] < 0) return null;
    const cells = []; for (let i = to; ; ) { const y = Math.floor(i / C), x = i - y * C; cells.push([y + 0.5, x + 0.5]); if (i === from) break; i -= DY[via[i]] * C + DX[via[i]]; }
    cells.reverse(); cells[0] = [ay, ax]; cells[cells.length - 1] = [by, bx]; if (cells.length < 2) cells.push([by, bx]);

    // Straighten: skip corners wherever the straight line is no riskier than the squares it replaces
    let risk = 0;                // how much of the last line looked at is flagged
    const line = (p, q) => {
      const L = Math.hypot(q[0] - p[0], (q[1] - p[1]) * KX), m = Math.max(1, Math.ceil(Math.max(Math.abs(q[0] - p[0]), Math.abs(q[1] - p[1])) * 3)); let t = 0; risk = 0;
      for (let k = 0; k < m; k++) { const f = (k + 0.5) / m, c = price(Math.floor(p[0] + (q[0] - p[0]) * f), Math.floor(p[1] + (q[1] - p[1]) * f)); if (c === Infinity) return c; t += c; if (c > 2) risk++; }
      risk *= L / m; return t / m * L;
    };
    const flagged = [0], sum = [0]; for (let i = 1; i < cells.length; i++) { const c = line(cells[i - 1], cells[i]); sum.push(sum[i - 1] + (c === Infinity ? 1e6 : c)); flagged.push(flagged[i - 1] + risk); }
    const ok = (i, j) => line(cells[i], cells[j]) <= (sum[j] - sum[i]) * 1.001 + 0.01 && risk <= flagged[j] - flagged[i] + 1e-6, out = [cells[0]];
    for (let i = 0; i < cells.length - 1; ) {
      let good = i + 1, step = 2;
      while (i + step < cells.length && ok(i, i + step)) { good = i + step; step *= 2; }
      let bad = Math.min(i + step, cells.length); while (bad - good > 1) { const m = (good + bad) >> 1; if (ok(i, m)) good = m; else bad = m; }
      out.push(cells[good]); i = good;
    }
    return out.map(p => [LAT(p[0] + r0), LON(p[1] + c0)]);
  }

  // Every stretch of a route that needs a look: land or danger on it, no chart, depth not certain, or close to danger
  function check(pts, min, offFt) {
    const A = area(pts, 0.5 + offFt / 6076, min, offFt), marks = []; let nm = 0;
    const kind = p => {
      if (!A || !inGrid(p)) return ['nochart'];
      const y = Math.floor(Y(p[0])), x = Math.floor(X(p[1])), i = y * cols + x, k = A.code[(y - A.r0) * A.C + x - A.c0];
      return k & DANGER ? [top[i] === 0 ? 'land' : 'shallow', top[i]] : k & NOCHART ? ['nochart'] : k & UNSURE ? ['unsure', low[i]] : k & NEAR ? ['near'] : null;
    };
    for (let i = 1; i < pts.length; i++) {
      const p = pts[i - 1], q = pts[i], L = apart(p, q), m = Math.max(1, Math.ceil(L / NM * 3));
      for (let k = 0; k < m; k++) {
        const f = (k + 0.5) / m, at = [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f], z = kind(at), a = nm + L * k / m, b = nm + L * (k + 1) / m;
        if (!z) continue;
        const last = [...marks].reverse().find(t => t.kind === z[0]);
        if (last && a - last.b < 0.15) { last.b = b; if (z[1] != null) last.ft = Math.min(last.ft, z[1]); } else marks.push({ kind: z[0], ft: z[1] == null ? null : z[1], a, b, at });
      }
      nm += L;
    }
    // Clipping one square's corner isn't worth a warning, except for land, danger or no chart
    return marks.filter(m => m.b - m.a > 0.03 || (m.kind !== 'unsure' && m.kind !== 'near')).sort((x, y) => x.a - y.a);
  }

  // Right at the start and end the grid is too coarse for a harbor or beach: one note each instead of several
  function ends(marks, nm) {
    const out = marks.filter(m => m.b > END_NM + 0.1 && m.a < nm - END_NM - 0.1);
    for (const [first, set] of [[true, marks.filter(m => m.b <= END_NM + 0.1)], [false, marks.filter(m => m.b > END_NM + 0.1 && m.a >= nm - END_NM - 0.1)]])
      if (set.length) out.push({ kind: 'end', first, a: Math.min(...set.map(m => m.a)), b: Math.max(...set.map(m => m.b)), ft: null, at: set[0].at, hard: set.some(m => m.kind === 'land' || m.kind === 'shallow' || m.kind === 'nochart') });
    return out.sort((x, y) => x.a - y.a);
  }

  // stops: [[lat, lon], ...]. auto: find a way by water between them; otherwise straight lines.
  return function route(o) {
    const { stops, auto, min, off } = o; let pts = [stops[0]];
    if (auto) for (let i = 1; i < stops.length; i++) {
      const a = stops[i - 1], b = stops[i];
      for (const p of [a, b]) if (!inGrid(p)) return { error: 'Point ' + (stops.indexOf(p) + 1) + ' is outside the area with downloaded depths.' };
      let leg = null;
      for (const pad of [Math.max(5, apart(a, b) * 0.4), Math.max(20, apart(a, b) * 1.2), 400]) {          // a small area first, since it's much faster
        const A = area([a, b], pad, min, off); leg = search(A, a, b) || leg;
        // A way hugging the edge of a small area, or through flagged water, may have a better one outside it
        if (!leg) continue;
        let L = 0; for (let k = 1; k < leg.length; k++) L += apart(leg[k - 1], leg[k]);
        if (check(leg, min, off).every(m => m.b < 0.8 || m.a > L - 0.8 || (m.kind === 'near' && m.b - m.a < 0.5))) break;
      }
      if (!leg) return { error: 'No way by water found from point ' + i + ' to point ' + (i + 1) + ' with ' + min + ' ft of depth. Check both are on the water, try a smaller minimum depth, or turn Auto route off and tap the route yourself.' };
      pts = pts.concat(leg.slice(1));
    } else pts = stops.slice();
    let nm = 0; for (let i = 1; i < pts.length; i++) nm += apart(pts[i - 1], pts[i]);
    return { pts: pts.map(p => [Math.round(p[0] * 1e5) / 1e5, Math.round(p[1] * 1e5) / 1e5]), nm, checks: ends(check(pts, min, off), nm) };
  };
}

// The page's side: loads the grid once, runs the search in the background so the page doesn't freeze
if (typeof window !== 'undefined') window.BWRouter = (function () {
  let worker = null, date = null, id = 0; const wait = new Map();
  const main = () => {
    let run = null;
    onmessage = e => {
      const m = e.data;
      try {
        if (m.grid) { m.grid.low = new Uint8Array(m.buf, 0, m.grid.rows * m.grid.cols); m.grid.top = new Uint8Array(m.buf, m.grid.rows * m.grid.cols); run = BWRouteCore(m.grid); return; }
        postMessage({ id: m.id, r: run(m.ask) });
      } catch (x) { postMessage({ id: m.id, r: { error: 'The route finder stopped: ' + x.message } }); }
    };
  };
  async function ready(meta) {
    if (!meta || !meta.date || !meta.grid) return false;
    if (worker && date === meta.date) return true;
    const r = await fetch('/img/chart/grid?v=' + meta.date); if (!r.ok) throw new Error('the saved depths could not be read');
    const buf = await new Response(r.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
    if (buf.byteLength !== 2 * meta.grid.rows * meta.grid.cols) throw new Error('the saved depths are damaged. Download them again');
    if (worker) worker.terminate();
    worker = new Worker(URL.createObjectURL(new Blob([BWRouteCore.toString() + ';(' + main.toString() + ')()'], { type: 'text/javascript' })));
    worker.onmessage = e => { const f = wait.get(e.data.id); wait.delete(e.data.id); if (f) f(e.data.r); };
    worker.onerror = () => { for (const f of wait.values()) f({ error: 'The route finder ran out of memory. Close other apps and try again.' }); wait.clear(); worker = null; };
    worker.postMessage({ grid: meta.grid, buf }, [buf]); date = meta.date;
    return true;
  }
  const route = ask => new Promise(done => { wait.set(++id, done); worker.postMessage({ id, ask }); });
  return { ready, route };
})();
if (typeof module !== 'undefined') module.exports = BWRouteCore;
