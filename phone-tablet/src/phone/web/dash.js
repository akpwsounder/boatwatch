{
const $ = id => document.getElementById(id);
// Current settings (from settings.py on the phone); these defaults are used until they load
const SET = {fit_margin_ft: 25, radius_step_ft: 5, stopall_timeout_sec: 10, refresh_sec: 5};
const RAMP = ['#1b64be','#257de0','#338ced','#519ced','#84b9f3','#b6d5f8','#e6f1fe'];
const GMAX = 25, FTDEG = 364320, GAP = 300;
let D = {wind: [], anchor: [], now: 0}, hoverT = null, fetchedAt = Date.now();
let downSince = null, fails = 0;   // dashboard server not answering
const S = {};
const pad = n => String(n).padStart(2, '0');
// Clock style for every time on the page, remembered on this device (AM/PM unless switched)
let H24 = false;
try { H24 = localStorage.getItem('bwClock') === '24'; } catch (e) {}
const hm = t => { const d = new Date(t * 1000), h = d.getHours();
  return H24 ? pad(h) + ':' + pad(d.getMinutes()) : (h % 12 || 12) + ':' + pad(d.getMinutes()) + (h < 12 ? ' AM' : ' PM'); };
const dayhm = t => ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'][new Date(t * 1000).getDay()] + ' ' + hm(t);
const r0 = v => v == null ? '--' : String(Math.round(v));
const compass = d => ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'][Math.round((((d % 360) + 360) % 360) / 22.5) % 16];
const col = g => g == null ? '#4a5a6e' : RAMP[Math.round(Math.max(0, Math.min(1, g / GMAX)) * (RAMP.length - 1))];
function nearest(a, t, maxGap) {
  if (!a.length) return null;
  let lo = 0, hi = a.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (a[m][0] < t) lo = m; else hi = m; }
  const r = Math.abs(a[lo][0] - t) <= Math.abs(a[hi][0] - t) ? a[lo] : a[hi];
  return Math.abs(r[0] - t) <= maxGap ? r : null;
}
// The sensor's north points at the bow, so wind_dir is relative to the boat.
// At anchor the bow points roughly at the anchor, so heading = bearing from boat to anchor.
// Compass-based true direction (logged by the wind alarm) when available, otherwise the anchor estimate.
function trueSrc(w) { return w && w[4] != null ? (w[8] === 2 ? 'GPS course' : w[8] === 3 ? 'house 90°' : 'compass') : 'est.'; }
function trueDir(w) {
  if (w && w[4] != null) return w[4];
  if (!w || w[3] == null) return null;
  const a = nearest(D.anchor, w[0], 120);
  if (!a || a[4] < Math.max(30, 2 * (a[3] || 0))) return null;
  const dN = (a[5] - a[1]) * FTDEG, dE = (a[6] - a[2]) * Math.cos(a[1] * Math.PI / 180) * FTDEG;
  const hdg = (Math.atan2(dE, dN) * 180 / Math.PI + 360) % 360;
  return (hdg + w[3]) % 360;
}
function relText(rel) {
  rel = ((rel % 360) + 360) % 360;
  if (rel <= 10 || rel >= 350) return 'on the bow';
  if (rel >= 170 && rel <= 190) return 'astern';
  return rel < 180 ? Math.round(rel) + '° to starboard' : Math.round(360 - rel) + '° to port';
}
function niceStep(v) { const p = 10 ** Math.floor(Math.log10(v)), m = v / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p; }

// Swing plot zoom: "circle" fits the alarm circle, "track" fits only the boat's path. Remembered on this device.
let ZM = {fit: 'circle', mult: 1};
try { const z = JSON.parse(localStorage.getItem('bwZoom')); if (z && z.mult > 0) ZM = z; } catch (e) {}
function setZoom(z) {
  ZM = Object.assign(ZM, z); ZM.mult = Math.min(16, Math.max(0.25, ZM.mult));
  try { localStorage.setItem('bwZoom', JSON.stringify(ZM)); } catch (e) {}
  zoomBtns(); drawPlot();
}
function zoomBtns() {
  $('zFit').textContent = ZM.fit === 'track' ? 'Full circle' : 'Fit track';
  $('zFit').classList.toggle('on', ZM.fit === 'track');
  $('zTxt').textContent = (ZM.fit === 'track' ? 'Track' : 'Circle') + (ZM.mult === 1 ? '' : ', ' + (ZM.mult > 1 ? ZM.mult + 'x in' : (1 / ZM.mult) + 'x out'));
}
// Rows logged at exactly the latest anchor position (within 3 ft, rounding only), so a restart with
// Anchor at last spot continues the track, and any new Anchor-Set starts a fresh one.
function spotRows() {
  const A = D.anchor, n = A.length;
  if (!n || (D.anchor_live && !D.anchor_at)) return [];   // Anchor here still waiting for its first fix
  // The running alarm's anchor position when there is one, so a new anchoring never shows the old track
  const ref = D.anchor_at || [A[n - 1][5], A[n - 1][6]], k = Math.cos(ref[0] * Math.PI / 180) * FTDEG;
  return A.filter(r => r[5] != null && Math.hypot((r[6] - ref[1]) * k, (r[5] - ref[0]) * FTDEG) <= 3);
}
function lastSpot() { if (!D.anchor_live) return null; const sp = spotRows(); return sp[sp.length - 1] || null; }
// Saved satellite imagery behind the swing track (saved from the Forecasts tab). On or off is remembered on this device.
let SAT = true;
try { SAT = localStorage.getItem('bwSat') !== '0'; } catch (e) {}
function drawSat(view, lat, lon) {
  const have = view && BWImagery.covers(lat, lon), on = !!have && SAT;
  $('zSat').hidden = !have; $('zSat').classList.toggle('on', on);
  $('plot').parentNode.classList.toggle('on-sat', on);
  $('satNote').hidden = !on;
  if (on) $('satNote').textContent = BWImagery.credit + '. Can be 16 ft or more off from GPS. Not for navigation.';
  BWImagery.draw($('sat'), on ? view : null);
  return on;
}
// Charted depths, rocks and obstructions behind the swing track (downloaded on the Map tab)
let CHART = true;
try { CHART = localStorage.getItem('bwChart') !== '0'; } catch (e) {}
function drawChart(view, lat, lon, rad) {
  const have = !!view && BWChart.ready(), on = have && CHART, note = $('chartNote');
  $('zChart').hidden = !have; $('zChart').classList.toggle('on', on); note.hidden = !on;
  if (!on) return '';
  const reach = Math.max(2000, rad * 2), k = Math.cos(lat * Math.PI / 180) * FTDEG;
  const all = BWChart.need({s: Math.min(view.s, lat - reach / FTDEG), n: Math.max(view.n, lat + reach / FTDEG), w: Math.min(view.w, lon - reach / k), e: Math.max(view.e, lon + reach / k)}, drawPlot);
  const near = all && BWChart.nearest(lat, lon, reach);
  note.innerHTML = (!BWChart.covered(lat, lon) ? '<b>NOAA has no detailed chart here, so rocks may be missing.</b> ' : !all ? 'Loading the chart. '
    : near ? '<b>Nearest charted hazard: ' + (near.ft < 1 ? 'right at the anchor' : Math.round(near.ft / 10) * 10 + ' ft ' + ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(near.bearing / 45) % 8] + ' of the anchor') + (rad && near.ft <= rad ? ', inside the alarm circle' : '') + '.</b> ' + esc(near.text) + '. '
    : 'No charted rocks or obstructions within ' + Math.round(reach) + ' ft of the anchor. ')
    + 'Depths in feet at low tide (MLLW), from NOAA charts. Charted spots can be a few hundred feet off, and not every rock is charted. Not for navigation.';
  return BWChart.svg(view, view.X, view.Y, 1, (view.n - view.s) * 60);
}
// Heatmap of where the boat has spent its time at this anchor spot, instead of the track lines. Remembered on this device.
// Only a picture made from the same logged positions as the track: the alarm doesn't use it.
const HEAT = [[59,15,112], [140,41,129], [222,73,104], [254,159,109], [252,253,191]];   // little time to most time
let HOT = false;
try { HOT = localStorage.getItem('bwHeat') === '1'; } catch (e) {}
function heatBtn() {
  $('zHeat').classList.toggle('on', HOT); $('zHeat').setAttribute('aria-pressed', HOT);
  $('plotH').textContent = HOT ? 'Swing heatmap, by time spent, north up' : 'Swing track, colored by gust, north up';
  $('ramp').style.background = 'linear-gradient(90deg,' + (HOT ? HEAT.map(c => 'rgb(' + c + ')') : RAMP).join(',') + ')';
  $('rampLo').textContent = HOT ? 'Less time' : 'Gust 0'; $('rampHi').textContent = HOT ? 'Most time' : '25+ kt';
  $('heatT').hidden = !HOT;
}
// Each stretch between two fixes counts for the time it took, so slow and fast GPS checks weigh the same.
// px: rows to screen position, sc: screen pixels per foot
function drawHeat(A, px, sc, W, H) {
  const el = $('heat'); el.hidden = !(HOT && A);
  if (el.hidden) { $('heatT').textContent = ''; return; }
  const Q = 2, w = Math.ceil(W / Q), h = Math.ceil(H / Q);   // one cell is 2 by 2 screen pixels
  let g = new Float32Array(w * h), secs = 0;
  const put = (x, y, t) => {   // shared between the 4 nearest cells
    x = x / Q - 0.5; y = y / Q - 0.5;
    const i = Math.floor(x), j = Math.floor(y), u = x - i, v = y - j;
    if (i < 0 || j < 0 || i + 1 >= w || j + 1 >= h) return;
    const o = j * w + i;
    g[o] += t * (1 - u) * (1 - v); g[o + 1] += t * u * (1 - v); g[o + w] += t * (1 - u) * v; g[o + w + 1] += t * u * v;
  };
  let p = px(A[0]);
  for (let i = 1; i < A.length; i++) {
    const q = px(A[i]), dt = A[i][0] - A[i - 1][0];
    if (dt > 0 && dt <= GAP) {
      const n = Math.min(200, Math.max(1, Math.ceil(Math.hypot(q[0] - p[0], q[1] - p[1]) / Q)));
      for (let m = 0; m < n; m++) { const f = (m + 0.5) / n; put(p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, dt / n); }
      secs += dt;
    }
    p = q;
  }
  if (!secs) put(p[0], p[1], 1);   // only one fix so far
  // Spread by about 8 ft, since a GPS fix is no better than that, and by at least 5 pixels so it can be seen zoomed out
  const rb = Math.max(1, Math.round(Math.min(Math.max(8 * sc, 5), W / 8) / Q));
  for (let pass = 0; pass < 3; pass++) { g = blur(g, w, h, rb, 1, w); g = blur(g, h, w, rb, w, 1); }
  let top = 0;
  for (const v of g) if (v > top) top = v;
  el.width = w; el.height = h;
  const c = el.getContext('2d'), im = c.createImageData(w, h), d = im.data;
  if (top > 0) for (let i = 0; i < g.length; i++) {
    const f = Math.sqrt(g[i] / top);   // square root, so places it only swung through still show
    if (f < 0.06) continue;
    const s = Math.min(f, 0.9999) * (HEAT.length - 1), k = Math.floor(s), u = s - k;
    for (let m = 0; m < 3; m++) d[i * 4 + m] = HEAT[k][m] + (HEAT[k + 1][m] - HEAT[k][m]) * u;
    d[i * 4 + 3] = 255 * Math.min(0.85, 0.25 + f * 1.2);
  }
  c.putImageData(im, 0, 0);
  const min = Math.round(secs / 60);
  $('heatT').textContent = (min < 60 ? min + ' min' : Math.floor(min / 60) + ' h ' + min % 60 + ' min') + ' logged, from the last ' + D.hours + ' h';
}
// Average over r cells each way along lines of n cells (step: between cells in a line, jump: between lines)
function blur(g, n, lines, r, step, jump) {
  const out = new Float32Array(g.length);
  for (let l = 0; l < lines; l++) {
    const o = l * jump; let sum = 0;
    for (let i = 0; i < Math.min(r, n); i++) sum += g[o + i * step];
    for (let i = 0; i < n; i++) {
      if (i + r < n) sum += g[o + (i + r) * step];
      if (i - r - 1 >= 0) sum -= g[o + (i - r - 1) * step];
      out[o + i * step] = Math.max(0, sum) / (2 * r + 1);
    }
  }
  return out;
}
function drawPlot() {
  const s = $('plot'), W = s.clientWidth, H = s.clientHeight;
  if (!W) return;
  const A = D.anchor_live ? spotRows() : [];   // cleared when the anchor alarm is off
  if (!A.length) { S.plot = null; drawSat(null); drawChart(null); drawHeat(null); s.innerHTML = `<text x="${W/2}" y="${H/2}" text-anchor="middle">${D.anchor_live ? 'Anchor alarm on, waiting for GPS' : 'No anchor alarm running'}</text>`; return; }
  const last = A[A.length - 1], alat = last[5], alon = last[6], rad = last[7] || 0;
  const k = Math.cos(alat * Math.PI / 180) * FTDEG;
  const xy = r => [(r[2] - alon) * k, (r[1] - alat) * FTDEG];
  let ext, mx = 0, my = 0;   // mx, my: plot center in ft from the anchor
  if (ZM.fit === 'track') {  // box around the boat's path and the anchor, centered on it
    let x0 = 0, x1 = 0, y0 = 0, y1 = 0;
    for (const r of A) { const p = xy(r); x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]); y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]); }
    mx = (x0 + x1) / 2; my = (y0 + y1) / 2;
    ext = Math.max(15, Math.max(x1 - x0, y1 - y0) / 2 * 1.15);
  } else {
    ext = Math.max(rad * 1.15, 50);
    for (const r of A) { const p = xy(r); ext = Math.max(ext, Math.hypot(p[0], p[1]) * 1.08); }
  }
  ext /= ZM.mult;
  const sc = (Math.min(W, H) / 2 - 16) / ext, cx = W / 2 - mx * sc, cy = H / 2 + my * sc;   // cx, cy: the anchor on screen
  const X = x => (cx + x * sc).toFixed(1), Y = y => (cy - y * sc).toFixed(1);
  let h = `<line x1="${cx}" y1="0" x2="${cx}" y2="${H}" stroke="var(--grid)"/><line x1="0" y1="${cy}" x2="${W}" y2="${cy}" stroke="var(--grid)"/>`;
  const view = {w: alon + (0 - cx) / sc / k, e: alon + (W - cx) / sc / k, n: alat + cy / sc / FTDEG, s: alat - (H - cy) / sc / FTDEG,
    wide: W, X: lo => cx + (lo - alon) * k * sc, Y: la => cy - (la - alat) * FTDEG * sc};
  const sat = drawSat(view, alat, alon);
  h += drawChart(view, alat, alon, rad);
  drawHeat(A, r => { const p = xy(r); return [cx + p[0] * sc, cy - p[1] * sc]; }, sc, W, H);
  const step = niceStep(ext / 3);
  for (let r = step; r <= ext + Math.hypot(mx, my); r += step)
    h += `<circle cx="${cx}" cy="${cy}" r="${(r*sc).toFixed(1)}" fill="none" stroke="var(--grid)"/><text x="${cx + 4}" y="${(cy - r*sc - 4).toFixed(1)}">${Math.round(r)} ft</text>`;
  h += `<text x="12" y="14" style="fill:var(--ink)">N ↑</text>`;
  if (rad) h += `<circle cx="${cx}" cy="${cy}" r="${(rad*sc).toFixed(1)}" fill="none" stroke="var(--alarm)" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  if (sat && !HOT) {   // dark edge under the track so it stands out on the imagery
    let d = '';
    A.forEach((r, i) => { const p = xy(r); d += (i && r[0] - A[i-1][0] <= GAP ? 'L' : 'M') + X(p[0]) + ' ' + Y(p[1]); });
    h += `<path d="${d}" fill="none" stroke="#0b1118" stroke-opacity="0.75" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>`;
  }
  for (let i = 1; i < A.length && !HOT; i++) {
    if (A[i][0] - A[i-1][0] > GAP) continue;
    const a = xy(A[i-1]), b = xy(A[i]), w = nearest(D.wind, A[i][0], 120);
    h += `<line x1="${X(a[0])}" y1="${Y(a[1])}" x2="${X(b[0])}" y2="${Y(b[1])}" stroke="${col(w && w[2])}" stroke-width="2" stroke-linecap="round"/>`;
  }
  h += `<circle cx="${cx}" cy="${cy}" r="5" fill="var(--ink)"/><text x="${cx}" y="${cy + 18}" text-anchor="middle">anchor</text>`;
  const c = xy(last);
  // Boat: a small hull pointing where the bow points. Compass heading when the wind alarm logged one,
  // otherwise estimated as pointing at the anchor (a boat at anchor lies bow to the rode).
  const lw = nearest(D.wind, last[0], 120);
  let bow = lw && lw[9] != null ? lw[9] : null, est = false;
  if (bow == null && Math.hypot(c[0], c[1]) >= 10) { bow = (Math.atan2(-c[0], -c[1]) * 180 / Math.PI + 360) % 360; est = true; }
  if (bow == null) h += `<circle cx="${X(c[0])}" cy="${Y(c[1])}" r="7" fill="var(--ink)" stroke="var(--bg)" stroke-width="2"/>`;
  else h += `<g transform="translate(${X(c[0])},${Y(c[1])}) rotate(${bow.toFixed(0)})"><path d="M0,-20 C5,-14 8,-6 8,2 L7,13 L-7,13 L-8,2 C-8,-6 -5,-14 0,-20Z" fill="var(--ink)" stroke="var(--bg)" stroke-width="2.5"${est ? ' fill-opacity="0.75"' : ''}/></g>`
    + `<text x="12" y="30" style="fill:var(--mute)">bow ${Math.round(bow)}° ${est ? '(est., toward anchor)' : '(' + trueSrc(lw) + ')'}</text>`;
  const td = trueDir(D.wind[D.wind.length - 1]);
  if (td != null) {
    const ax = W - 34, ay = 40;
    h += `<g transform="translate(${ax},${ay}) rotate(${td + 180})"><line y1="18" y2="-12" stroke="var(--ink)" stroke-width="2"/><path d="M0,-20 L-6,-9 L6,-9Z" fill="var(--ink)"/></g><text x="${W - 6}" y="${ay + 36}" text-anchor="end">wind (${trueSrc(D.wind[D.wind.length - 1])})</text>`;
  }
  h += `<g id="pHov"></g>`;
  s.innerHTML = h;
  S.plot = {X, Y, xy};
}

function drawTS(id, series, hline, auto) {
  const s = $(id), W = s.clientWidth, H = s.clientHeight;
  if (!W) return;
  const L = 36, R = 8, T = 8, B = 20;
  let t0 = Infinity, t1 = -Infinity, ymax = auto ? -Infinity : 1, ymin = Infinity;
  for (const se of series) for (const r of se.rows) {
    t0 = Math.min(t0, r[0]); t1 = Math.max(t1, r[0]);
    if (r[se.i] != null) { ymax = Math.max(ymax, r[se.i]); ymin = Math.min(ymin, r[se.i]); }
  }
  if (!isFinite(t0)) { S[id] = null; s.innerHTML = `<text x="${W/2}" y="${H/2}" text-anchor="middle">No data yet</text>`; return; }
  if (hline) ymax = Math.max(ymax, hline);
  let ys, y0 = 0;
  if (auto && isFinite(ymin)) {
    const span = Math.max(ymax - ymin, 4), mid = (ymax + ymin) / 2;
    ys = niceStep(span * 1.2 / 4); y0 = Math.floor((mid - span * 0.6) / ys) * ys; ymax = Math.ceil((mid + span * 0.6) / ys) * ys;
  } else { ys = Math.max(1, niceStep(ymax * 1.1 / 4)); ymax = Math.ceil(ymax * 1.1 / ys) * ys; }   // whole-number steps: light wind showed 0, 1, 1, 2, 2
  const X = t => L + (t - t0) / ((t1 - t0) || 1) * (W - L - R), Y = v => T + (1 - (v - y0) / ((ymax - y0) || 1)) * (H - T - B);
  let h = '';
  for (let v = y0; v <= ymax + 1e-9; v += ys)
    h += `<line x1="${L}" x2="${W - R}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--grid)"/><text x="${L - 6}" y="${(Y(v) + 4).toFixed(1)}" text-anchor="end">${ys < 1 ? v.toFixed(1) : Math.round(v)}</text>`;
  const span = t1 - t0, n = W < 420 ? 3 : 5;
  for (let j = 0; j <= n; j++) { const t = t0 + span * j / n; h += `<text x="${X(t).toFixed(1)}" y="${H - 4}" text-anchor="${j == 0 ? 'start' : j == n ? 'end' : 'middle'}">${span > 20 * 3600 ? dayhm(t) : hm(t)}</text>`; }
  if (hline) h += `<line x1="${L}" x2="${W - R}" y1="${Y(hline).toFixed(1)}" y2="${Y(hline).toFixed(1)}" stroke="var(--alarm)" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  for (const se of series) {
    let d = '', prev = null;
    for (const r of se.rows) {
      if (r[se.i] == null) { prev = null; continue; }
      d += (prev == null || r[0] - prev > (se.gap || GAP) ? 'M' : 'L') + X(r[0]).toFixed(1) + ',' + Y(r[se.i]).toFixed(1);
      prev = r[0];
    }
    h += `<path d="${d}" fill="none" stroke="${se.c}" stroke-width="2" stroke-linejoin="round"/>`;
  }
  h += `<g class="hov"></g>`;
  s.innerHTML = h;
  S[id] = {X, Y, t0, t1, L, R, W, series};
  const pick = e => {
    const st = S[id]; if (!st) return;
    const x = e.clientX - s.getBoundingClientRect().left;
    setHover(Math.max(st.t0, Math.min(st.t1, st.t0 + (x - st.L) / (st.W - st.L - st.R) * (st.t1 - st.t0))));
  };
  s.onpointerdown = pick; s.onpointermove = pick;
  s.onpointerleave = e => { if (e.pointerType === 'mouse') setHover(null); };
}

function setHover(t) {
  hoverT = t;
  const ph = document.getElementById('pHov');
  const a = t == null ? null : nearest(D.anchor, t, 120), w = t == null ? null : nearest(D.wind, t, 120);
  if (ph) {
    const sa = t == null ? null : nearest(spotRows(), t, 120);
    if (sa && S.plot) { const p = S.plot.xy(sa); ph.innerHTML = `<circle cx="${S.plot.X(p[0])}" cy="${S.plot.Y(p[1])}" r="9" fill="none" stroke="var(--hov)" stroke-width="2.5"/>`; }
    else ph.innerHTML = '';
  }
  for (const id of ['tsW', 'tsD', 'tsP', 'tsT']) {
    const st = S[id], g = $(id).querySelector('.hov');
    if (!st || !g) continue;
    if (t == null || t < st.t0 - 120 || t > st.t1 + 120) { g.innerHTML = ''; continue; }
    let h = `<line x1="${st.X(t).toFixed(1)}" x2="${st.X(t).toFixed(1)}" y1="0" y2="${$(id).clientHeight - 20}" stroke="var(--hov)" stroke-width="1"/>`;
    const vals = [];
    for (const se of st.series) {
      const r = nearest(se.rows, t, se.tol || 120);
      if (r && r[se.i] != null) {
        h += `<circle cx="${st.X(r[0]).toFixed(1)}" cy="${st.Y(r[se.i]).toFixed(1)}" r="4" fill="${se.c}" stroke="var(--panel)" stroke-width="2"/>`;
        if (se.name != null) vals.push((se.name ? se.name + ' ' : '') + r[se.i].toFixed(se.dp || 0) + (se.unit || ''));
      }
    }
    // Pop-up with the day, time and values, kept inside the chart
    const l1 = dayhm(t), l2 = vals.join(' · '), cw = $(id).clientWidth;
    const bw = Math.max(l1.length, l2.length) * 7 + 16, bh = l2 ? 38 : 22;
    const bx = Math.max(st.L, Math.min(cw - st.R - bw, st.X(t) - bw / 2));
    h += `<rect x="${bx.toFixed(1)}" y="2" width="${bw}" height="${bh}" rx="6" fill="#0b1118" stroke="var(--hov)" stroke-opacity="0.6"/>`
      + `<text x="${(bx + 8).toFixed(1)}" y="16" style="fill:var(--ink);font-size:12px">${l1}</text>`
      + (l2 ? `<text x="${(bx + 8).toFixed(1)}" y="32" style="fill:var(--ink);font-size:12px;font-weight:600">${l2}</text>` : '');
    g.innerHTML = h;
  }
  const ro = $('readout');
  if (t == null) { ro.textContent = 'Tap or drag on a chart to see any moment of the night.'; return; }
  let txt = hm(t) + '  ';
  if (w) { const td = trueDir(w); txt += `wind ${r0(w[1])} kt, gust ${r0(w[2])} kt` + (td != null ? ` from ${compass(td)} (${trueSrc(w)})` : w[3] != null ? `, ${relText(w[3])}` : '') + '.  '; }
  if (a) txt += `${r0(a[4])} ft from anchor.  `;
  const p = nearest(D.wx || [], t, Math.max(300, D.wx_step || 0));
  if (p) txt += `${p[1].toFixed(1)} mb, air ${r0(p[2])}°F, dew point ${r0(p[3])}°F.`;
  ro.textContent = txt;
}

function tiles() {
  const lw = D.wind[D.wind.length - 1], la = lastSpot();
  if (lw) {
    $('tWind').textContent = `${r0(lw[1])} / ${r0(lw[2])} kt`;
    const td = trueDir(lw);
    $('tDir').textContent = lw[3] == null ? '' : td != null
      ? `from ${compass(td)} (${trueSrc(lw)} ${Math.round(td)}°), ${relText(lw[3])}` + (lw[7] != null && lw[7] >= 0.7 ? `. True ${r0(lw[5])} / ${r0(lw[6])} kt at ${lw[7].toFixed(1)} kt` : '')
      : relText(lw[3]) + ' (true direction needs swing)';
    // Anchor alarm on: since this anchor spot was set. Off: the whole history shown.
    const sp = D.anchor_live ? spotRows() : [], t0 = sp.length ? sp[0][0] : 0;
    let m = null; for (const r of D.wind) if (r[0] >= t0 && r[2] != null && (!m || r[2] > m[2])) m = r;
    $('tMaxG').textContent = m ? `${r0(m[2])} kt` : '--';
    $('tMaxGt').textContent = m ? 'at ' + hm(m[0]) + (sp.length ? ', since anchoring' : ', last ' + D.hours + ' h') : '';
  }
  if (!la) {
    $('tDist').textContent = '--'; $('tRad').textContent = D.anchor_live ? 'waiting for GPS' : 'anchor alarm off'; $('kD').classList.remove('warn');
  } else {
    $('tDist').textContent = `${r0(la[4])} ft`;
    $('tRad').textContent = `limit ${r0(la[7])} ft, GPS +/- ${r0(la[3])} ft`;
    $('kD').classList.toggle('warn', la[7] && la[4] > la[7]);
  }
  { let m = null; if (D.anchor_live) for (const r of spotRows()) if (r[4] != null && (!m || r[4] > m[4])) m = r;
    $('tMaxD').textContent = m ? `${r0(m[4])} ft` : '--'; $('tMaxDt').textContent = m ? 'at ' + hm(m[0]) : ''; }
  ages();
}
let WIND_ON = true;   // wind alarm or monitor running, from /status
function ages() {
  if (downSince) {
    $('tAge').textContent = 'Server down';
    $('tAgeSub').textContent = 'Dashboard server not answering since ' + hm(downSince) + '. Restarts on its own within 2 min, or tap Boat-Watch';
    $('kA').classList.add('warn');
    return;
  }
  const now = D.now + (Date.now() - fetchedAt) / 1000;
  const lw = D.wind[D.wind.length - 1], la = lastSpot();
  const aw = lw ? now - lw[0] : null, aa = la ? now - la[0] : null;
  const fmt = s => s == null ? 'none' : s < 90 ? Math.round(s) + ' s' : Math.round(s / 60) + ' min';
  // Only data that a running alarm or monitor needs counts: wind when the wind alarm or
  // monitor is on, GPS when the anchor alarm is on. Data nothing is using can be old.
  const useW = WIND_ON, useA = D.anchor_live;
  const used = [useW ? aw : null, useA ? aa : null].filter(v => v != null);
  const newest = used.length ? used : [aw, aa].filter(v => v != null);
  $('tAge').textContent = newest.length ? fmt(Math.min(...newest)) + ' ago' : '--';
  $('tAgeSub').textContent = `wind ${fmt(aw)}${useW ? '' : ' (off)'}, GPS ${fmt(aa)}${useA ? '' : ' (off)'}`;
  const late = (useW && aw != null && aw > 120) || (useA && aa != null && aa > 120);
  $('kA').classList.toggle('warn', late);
  $('kA').classList.toggle('fresh', !late && used.length > 0);   // green: everything a running alarm needs is current
}
function drawAll() {
  drawPlot();
  drawTS('tsW', [{rows: D.wind, i: 1, c: 'var(--wind)', name: 'wind', unit: ' kt'}, {rows: D.wind, i: 2, c: 'var(--gust)', name: 'gust', unit: ' kt'}]);
  const la = D.anchor[D.anchor.length - 1];
  drawTS('tsD', [{rows: D.anchor, i: 4, c: 'var(--ink)', name: '', unit: ' ft from anchor'}], la ? la[7] : null);
  const ws = D.wx_step || 120, wo = {gap: Math.max(GAP, ws * 3), tol: ws};
  drawTS('tsP', [Object.assign({rows: D.wx || [], i: 1, c: 'var(--hov)', name: '', unit: ' mb', dp: 1}, wo)], null, true);
  drawTS('tsT', [Object.assign({rows: D.wx || [], i: 2, c: 'var(--ink)', name: 'air', unit: '°F'}, wo), Object.assign({rows: D.wx || [], i: 3, c: 'var(--gust)', name: 'dew', unit: '°F'}, wo)], null, true);
  setHover(hoverT);
}
// Weather chart window, remembered on this device
let WXH = 12, CH = 12;   // hours shown: weather charts, and wind/anchor charts (each remembered on this screen)
try { const v = parseInt(localStorage.getItem('bwWxh')); if ([12, 24, 48].includes(v)) WXH = v; } catch (e) {}
try { const v = parseInt(localStorage.getItem('bwCh')); if ([12, 24, 48].includes(v)) CH = v; } catch (e) {}
function chBtns() { document.querySelectorAll('#chBtns [data-h]').forEach(b => b.classList.toggle('on', +b.dataset.h === CH)); }
function wxhBtns() {
  document.querySelectorAll('#wxhBtns [data-h]').forEach(b => b.classList.toggle('on', +b.dataset.h === WXH));
  document.querySelectorAll('.wxh').forEach(e => { e.textContent = WXH; });
}
// The first load gets the whole history shown (12, 24 or 48 h). After that the page asks only for rows newer than
// the ones it has, and redraws only when something changed (or once a minute, as old rows age out).
let haveData = false, drawnAt = 0;
async function load() {
  try {
    const last = rows => rows.length ? rows[rows.length - 1][0] : 0;
    let url = '/data?wxh=' + WXH + '&h=' + CH;
    if (haveData) url += '&after_w=' + last(D.wind) + '&after_a=' + last(D.anchor) + '&wx_t=' + encodeURIComponent(D.wx_t || '');
    const r = await fetch(url, {cache: 'no-store'});
    const N = await r.json(); fetchedAt = Date.now();
    if (haveData && N.hours !== D.hours) { haveData = false; return load(); }   // chart hours changed
    fails = 0; downSince = null;
    let changed = N.full || N.wind.length || N.anchor.length || N.wx
      || N.anchor_live !== D.anchor_live || JSON.stringify(N.anchor_at) !== JSON.stringify(D.anchor_at);
    if (N.full) D = N;
    else {
      const keep = N.now - N.hours * 3600, recent = r => r[0] >= keep;
      const wind = D.wind.filter(recent).concat(N.wind), anchor = D.anchor.filter(recent).concat(N.anchor);
      const wx = N.wx || D.wx;
      D = Object.assign(N, {wind, anchor, wx});
    }
    haveData = true;
    document.querySelectorAll('.hrs').forEach(e => { e.textContent = D.hours; });
    if (changed || Date.now() - drawnAt > 60000) { tiles(); drawAll(); drawnAt = Date.now(); }
    else ages();
  } catch (e) {
    fails++;
    if (fails >= 2 && !downSince) downSince = fetchedAt / 1000;   // last time it answered
    ages();
  }
}
const ro = new ResizeObserver(() => drawAll());
for (const id of ['plot', 'tsW', 'tsD', 'tsP', 'tsT']) ro.observe($(id));
// Time format (Settings > This screen): kept on each screen, applies right away
$('selClock').value = H24 ? '24' : '12';
$('selClock').onchange = () => {
  H24 = $('selClock').value === '24'; try { localStorage.setItem('bwClock', H24 ? '24' : '12'); } catch (e) {}
  tiles(); drawAll();
  if (typeof toast === 'function') toast('Time format on this screen: ' + (H24 ? '24-hour' : 'AM/PM') + ' ✓');
};
wxhBtns(); chBtns();
$('chBtns').onclick = e => {
  const b = e.target.closest('[data-h]'); if (!b) return;
  CH = +b.dataset.h; try { localStorage.setItem('bwCh', CH); } catch (e) {}
  chBtns(); haveData = false; load();
};
$('wxhBtns').onclick = e => {
  const b = e.target.closest('[data-h]'); if (!b) return;
  WXH = +b.dataset.h; try { localStorage.setItem('bwWxh', WXH); } catch (e) {}
  wxhBtns(); load();
};
load();
// Asks the phone for new readings every refresh_sec (a setting, 5 s unless changed)
const every = (fn) => { const go = async () => { try { await fn(); } finally { setTimeout(go, SET.refresh_sec * 1000); } }; setTimeout(go, SET.refresh_sec * 1000); };
every(load);
$('windBtns').innerHTML = '<button data-g="10" data-s="5">10 / 5</button><button data-g="15" data-s="10">15 / 10</button><button data-g="20" data-s="15">20 / 15</button><button data-g="25" data-s="20">25 / 20</button><button data-g="30" data-s="25">30 / 25</button>'
  + '<button data-mon="1">Monitor</button><button class="stop" id="bStopW">Stop wind</button>';
// Messages show in the section whose button was tapped last
let msgSec = null;
document.addEventListener('click', e => { const sc = e.target.closest('section'); if (sc && sc.querySelector('.ctlmsg')) msgSec = sc; }, true);
const msg = t => {
  const tgt = (msgSec || document).querySelector('.ctlmsg');
  document.querySelectorAll('.ctlmsg').forEach(e => { e.textContent = e === tgt ? t : ''; });
};
async function act(p) {
  try {
    const r = await fetch('/control', {method: 'POST', body: new URLSearchParams(p)});
    const j = await r.json();
    if (j.confirm) { if (confirm(j.confirm)) act(Object.assign({}, p, {force: 1})); return; }
    msg(j.msg); setTimeout(stat, 1500);
    return j;
  } catch (e) { msg('Could not reach the phone'); }
}
$('bSil').onclick = () => act({action: 'silence'});
$('windBtns').onclick = e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.id === 'bStopW') { if (confirm('Stop the wind alarm?')) act({action: 'stop_wind'}); return; }
  if (b.dataset.mon) { act({action: 'monitor'}); return; }
  act({action: 'wind', g: b.dataset.g, s: b.dataset.s});
};
$('bWind').onclick = () => {
  const g = parseFloat($('ig').value), s = parseFloat($('is').value);
  if (!(g >= 0 && s >= 0)) { msg('Enter gust and sustained, like 18 and 12'); return; }
  act({action: 'wind', g, s});
};
document.querySelectorAll('[data-d]').forEach(b => b.onclick = () => act({action: 'radius', d: b.dataset.d}));
$('bFit').onclick = () => busy('Fitting radius to the boat...', {action: 'radius_fit'});
$('bRad').onclick = () => { const r = parseFloat($('ir').value); if (r > 0) act({action: 'radius', set: r}); else msg('Enter a radius in feet'); };
$('bStopA').onclick = () => { if (confirm('Stop the anchor alarm?')) act({action: 'stop_anchor'}); };
const busy = (t, p) => { msg(t); act(p); };
// Anchor here: with a radius typed, uses it; with the box empty, drops the anchor with the
// temporary Drop-Anchor radius, to set after backing down
$('bHere').onclick = () => { const r = parseFloat($('aRad').value); if (r > 0) busy('Starting anchor alarm...', {action: 'anchor', mode: 'here', r}); else busy('Dropping anchor...', {action: 'drop'}); };
$('bPos').onclick = () => { const r = parseFloat($('aRad').value); if (!(r > 0)) { msg('Enter the alarm radius in feet first'); return; } busy('Starting anchor alarm...', {action: 'anchor', pos: $('aPos').value, r}); };
let LAST = null;
$('bLast').onclick = () => {
  if (!LAST) { msg('No saved anchor spot yet'); return; }
  const typed = parseFloat($('aRad').value), r = typed > 0 ? typed : LAST.radius;
  const when = new Date(LAST.t * 1000).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hour12: !H24});
  const far = LAST.dist_ft == null ? '' : '\nBoat is ' + LAST.dist_ft + ' ft from it now.';
  if (confirm('Restart the anchor alarm at the last spot?\n' + LAST.text + '\nRadius ' + Math.round(r) + ' ft, set ' + when + '.' + far))
    busy('Starting anchor alarm...', {action: 'anchor_last', r});
};
$('zFit').onclick = () => setZoom({fit: ZM.fit === 'track' ? 'circle' : 'track', mult: 1});
$('zHeat').onclick = () => { HOT = !HOT; try { localStorage.setItem('bwHeat', HOT ? '1' : '0'); } catch (e) {} heatBtn(); drawPlot(); };
$('zChart').onclick = () => { CHART = !CHART; try { localStorage.setItem('bwChart', CHART ? '1' : '0'); } catch (e) {} drawPlot(); };
$('zSat').onclick = () => { SAT = !SAT; try { localStorage.setItem('bwSat', SAT ? '1' : '0'); } catch (e) {} drawPlot(); };
(function sat() { BWChart.load().then(drawPlot); BWImagery.load(D.anchor_live && D.anchor_at).then(drawPlot); setTimeout(sat, sat.n ? 300000 : 8000); sat.n = 1; })();   // looks for newly saved areas every 5 minutes
$('zIn').onclick = () => setZoom({mult: ZM.mult * 2});
$('zOut').onclick = () => setZoom({mult: ZM.mult / 2});
zoomBtns(); heatBtn();
$('bFix').onclick = () => busy('Checking the console, a few seconds...', {action: 'fixip'});
$('bBak').onclick = () => busy('Saving backup...', {action: 'backup'});
$('bTest').onclick = () => busy('Playing test alarm...', {action: 'test_alarm'});
// Settings: built from the list in settings.py, so a new setting shows up here by itself
// Settings: built from the list in settings.py, so a new setting shows up here by itself.
// Advanced settings are locked until confirmed; fixed ones are shown but can't be changed.
let SETS = [], advUnlocked = false;
const esc = v => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
async function loadSettings() {
  try { SETS = await (await fetch('/settings', {cache: 'no-store'})).json(); } catch (e) { return; }
  let h = '', grp = '';
  for (const s of SETS) {
    SET[s.key] = s.value;
    if (s.group !== grp) {
      if (grp) h += '</div>';
      grp = s.group;
      h += `<div class="setgrp lv-${s.level}"><h3>${grp}</h3>`;
      if (s.level === 'advanced') h += `<p class="advwarn">These can stop an alarm from working properly if set wrong. Change them only if you know why.</p>`
        + `<div class="row"><button id="bAdv">${advUnlocked ? 'Lock advanced settings' : 'Unlock advanced settings'}</button></div>`;
      if (s.level === 'fixed') h += `<p class="advwarn">For reference. These can't be changed here: the weather station, Fix-IP and the tablets depend on them.</p>`;
    }
    const chg = s.level !== 'fixed' && String(s.value) !== String(s.default);
    const locked = s.level === 'fixed' || (s.level === 'advanced' && !advUnlocked);
    const shown = s.value == null ? '' : s.value;
    const num = s.kind === 'number' || s.kind === 'off_or_number';
    const input = s.kind === 'choice'
      ? `<select data-k="${s.key}" data-lv="${s.level}" data-was="${esc(shown)}">` + s.choices.map(([v, t]) => `<option value="${v}"${v === s.value ? ' selected' : ''}>${t}</option>`).join('') + '</select>'
      : num
      ? `<input data-k="${s.key}" data-lv="${s.level}" data-was="${esc(shown)}" type="number" inputmode="decimal" min="${s.min}" max="${s.max}" step="${s.step}" value="${esc(shown)}"${s.kind === 'off_or_number' ? ' placeholder="off"' : ''}${locked ? ' disabled' : ''}>`
      : `<input class="wide" data-k="${s.key}" data-lv="${s.level}" data-was="${esc(shown)}" type="text" value="${esc(shown)}"${locked ? ' disabled' : ''}>`;
    const def = s.default == null ? 'off' : s.default;
    const modeNote = s.modes ? ' Max battery life ' + s.modes.saver + ', Balanced ' + s.modes.balanced + ', Fast ' + s.modes.fast + '.' : '';
    const custom = s.kind === 'choice' && s.custom.length
      ? ` <b class="custom">You changed ${s.custom.length} of this mode's settings by hand; they keep your values. Pick the mode again and save to reset them.</b>` : '';
    h += `<label class="set${chg && s.kind !== 'choice' ? ' chg' : ''}${s.kind === 'pairs' || s.kind === 'choice' || s.kind === 'text' ? ' wide' : ''}${s.kind === 'choice' ? ' mode' : ''}"><span class="sl">${s.label}</span>`
      + `<span class="si">${input} ${s.unit}</span>`
      + `<small>${s.help}${modeNote}${chg && s.kind !== 'choice' ? ' Unchanged: ' + def + '.' : ''}${custom}</small></label>`;
  }
  if (grp) h += '</div>';
  $('setBox').innerHTML = h;
  unsaved();
  const adv = $('bAdv');
  if (adv) adv.onclick = () => {
    if (!advUnlocked && !confirm('Unlock advanced settings?\n\nThese control how the watchdog, GPS and dashboard work. A wrong value can stop an alarm from going off or set off false alarms. Only change them if you know why.')) return;
    advUnlocked = !advUnlocked; loadSettings();
  };
  applySettings();
}
// Parts of the page that follow the settings
function applySettings() {
  $('bFit').textContent = 'Fit to boat +' + SET.fit_margin_ft;
  document.querySelectorAll('[data-d]').forEach(b => {
    const d = (+b.dataset.sign) * SET.radius_step_ft;
    b.dataset.d = d; b.textContent = (d < 0 ? '−' : '+') + Math.abs(d) + ' ft';
  });
  if (SET.wind_presets) {
    const lims = SET.wind_presets.split(',').map(p => p.trim().split('/').map(Number)).filter(p => p.length === 2);
    $('windBtns').innerHTML = lims.map(([g, s]) => `<button data-g="${g}" data-s="${s}">${g} / ${s}</button>`).join('')
      + '<button data-mon="1">Monitor</button><button class="stop" id="bStopW">Stop wind</button>';
  }
}
// Feedback: a pop-up at the bottom of the screen, plus a message right under the Save button
let toastTimer = null;
function toast(text, bad) {
  const t = $('toast'); t.textContent = text; t.className = 'show' + (bad ? ' bad' : '');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.className = ''; }, bad ? 9000 : 5000);
}
const setMsg = (text, bad) => { $('setMsg').textContent = text; $('setMsg').className = bad ? 'bad' : ''; toast(text, bad); };
const setLabel = i => { const s = SETS.find(x => x.key === i.dataset.k); return (s ? s.group + ': ' : '') + i.closest('.set').querySelector('.sl').textContent; };
// Checks one box as it's typed in: red with the reason if it's out of range
function checkInput(i) {
  const s = SETS.find(x => x.key === i.dataset.k);
  let why = '';
  if (s && (s.kind === 'number' || s.kind === 'off_or_number')) {
    const v = i.value.trim();
    if (v === '' ) { if (s.kind === 'number') why = 'needs a number'; }
    else if (isNaN(+v)) why = 'not a number';
    else if (+v < s.min || +v > s.max) why = `must be from ${s.min} to ${s.max}` + (/^of /.test(s.unit) ? '' : ' ' + s.unit);
  } else if (s && s.kind === 'pairs' && !/\d+(\.\d+)?\s*\/\s*\d+/.test(i.value)) why = 'type pairs like 15/10, separated by commas';
  const box = i.closest('.set');
  box.classList.toggle('bad', !!why);
  box.classList.toggle('edited', i.value !== i.dataset.was);
  let w = box.querySelector('.why');
  if (why) { if (!w) { w = document.createElement('em'); w.className = 'why'; box.appendChild(w); } w.textContent = 'Not saved: ' + why; }
  else if (w) w.remove();
  return why;
}
function unsaved() {
  const n = [...document.querySelectorAll('#setBox [data-k]')].filter(i => i.value !== i.dataset.was).length;
  $('bSetSave').textContent = n ? `Save ${n} change${n > 1 ? 's' : ''}` : 'Save settings';
  $('bSetSave').classList.toggle('on', n > 0);
  if (n) { $('setMsg').textContent = `${n} unsaved change${n > 1 ? 's' : ''}`; $('setMsg').className = ''; }
}
$('setBox').addEventListener('input', e => { if (e.target.dataset.k) { delete e.target.dataset.bymode; checkInput(e.target); unsaved(); } });
// Picking a power mode fills in that mode's values, so you can see what it changes before saving
$('setBox').addEventListener('change', e => {
  if (e.target.dataset.k !== 'power_mode') return;
  const m = e.target.value;
  for (const s of SETS) if (s.modes) {
    const i = document.querySelector(`#setBox [data-k="${s.key}"]`);
    if (i) { i.value = s.modes[m]; i.dataset.bymode = '1'; checkInput(i); }
  }
  checkInput(e.target); unsaved();
});
$('bSetSave').onclick = async () => {
  const p = {action: 'settings_save'}, changed = [], bad = [];
  let advChanged = false;
  document.querySelectorAll('#setBox [data-k]').forEach(i => {
    if (i.dataset.lv === 'fixed' || i.disabled) return;
    p[i.dataset.k] = i.value;
    if (i.value !== i.dataset.was) {
      const show = v => v === '' ? 'off' : (i.tagName === 'SELECT' ? [...i.options].find(o => o.value === v).text : v);
      changed.push(`${setLabel(i)} ${show(i.dataset.was)} → ${show(i.value)}`);
      if (i.dataset.lv === 'advanced' && !i.dataset.bymode) advChanged = true;
      const why = checkInput(i); if (why) bad.push(`${setLabel(i)}: ${why}`);
    }
  });
  if (bad.length) { setMsg('Not saved. ' + bad.join('. ') + '.', true); document.querySelector('#setBox .bad').scrollIntoView({block: 'center'}); return; }
  if (!changed.length) { setMsg('Nothing to save: no settings were changed.'); return; }
  if (advChanged && !confirm('You changed an advanced setting.\n\nThis might stop BoatWatch from working properly: alarms could go off late, not at all, or by mistake. If anything acts strangely, come back here and tap Reset all to defaults.\n\nSave anyway?')) return;
  let j;
  try { j = await (await fetch('/control', {method: 'POST', body: new URLSearchParams(p)})).json(); }
  catch (e) { setMsg('Not saved: could not reach the phone.', true); return; }
  if (/^Not saved/.test(j.msg)) { setMsg(j.msg, true); return; }   // keep what was typed
  const locked = [...document.querySelectorAll('#setBox [data-k]:disabled')].filter(i => i.dataset.bymode && i.value !== i.dataset.was).length;
  setMsg('Saved ✓ ' + changed.join('; ') + (locked ? `; plus ${locked} advanced timing value${locked > 1 ? 's' : ''} set by the power mode` : '') + '. The alarms use the new values within a few seconds.');
  loadSettings();
};
$('bSetReset').onclick = async () => {
  if (!confirm('Put every setting back to its default?')) return;
  advUnlocked = false;
  const j = await act({action: 'settings_reset'});
  if (j) setMsg('All settings are back to their defaults ✓');
  loadSettings();
};
loadSettings();
// Stop all alarms: needs a second tap on Yes. The question goes away by itself (stopall_timeout_sec).
let stopTimer = null;
const stopAsk = show => {
  $('stopAsk').hidden = !show; $('bStopAll').disabled = show;
  clearTimeout(stopTimer); if (show) stopTimer = setTimeout(() => stopAsk(false), SET.stopall_timeout_sec * 1000);
};
$('bStopAll').onclick = () => stopAsk(true);
$('bStopNo').onclick = () => { stopAsk(false); msg(''); };
$('bStopYes').onclick = () => { stopAsk(false); busy('Stopping...', {action: 'stop_all'}); };
// Shut down: two warnings, because nothing watches the boat afterward
$('bShutdown').onclick = async () => {
  if (!confirm('SHUT DOWN BOATWATCH?\n\nThis turns OFF the wind alarm, the anchor alarm, the watchdog and this dashboard.\n\nNothing will warn you if the wind picks up, the boat drags, or the phone battery runs low until you tap Boat-Watch again.')) return;
  if (!confirm('Are you sure? Only do this when you are tied up or not relying on BoatWatch.\n\nTap OK to shut everything down.')) return;
  const j = await act({action: 'shutdown'});
  if (j) toast('BoatWatch is shutting down. Tap Boat-Watch to start it again.', true);
};
$('bCalT').onclick = () => { const h = parseFloat($('cTrue').value); if (h >= 0 && h <= 360) busy('Reading compass, keep the phone still...', {action: 'compass_true', h}); else msg("Enter the bow's true heading, 0 to 360"); };
$('bCalG').onclick = () => busy('Reading compass and GPS, up to a minute...', {action: 'compass_gps'});
$('bHouse').onclick = () => busy('Reading the Wi-Fi name...', {action: 'house_set'});
$('bHouseX').onclick = () => busy('Clearing...', {action: 'house_clear'});
const DOT = {ok: '#3fb950', warn: '#f2c230', fail: '#ff6b5a', info: '#93a3b5'};
$('bChk').onclick = async () => {
  $('chk').textContent = 'Checking, up to 30 seconds...';
  try {
    const items = await (await fetch('/check', {cache: 'no-store'})).json();
    $('chk').innerHTML = '';
    for (const it of items) {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:10px;padding:6px 0;border-top:1px solid var(--grid);font-size:14px';
      const dot = document.createElement('span');
      dot.style.cssText = 'flex:none;width:10px;height:10px;border-radius:5px;margin-top:6px;background:' + (DOT[it.state] || DOT.info);
      const tx = document.createElement('div');
      const b = document.createElement('b'); b.textContent = it.name + ': ';
      tx.append(b, document.createTextNode(it.text));
      row.append(dot, tx); $('chk').append(row);
    }
  } catch (e) { $('chk').textContent = 'Could not run the check'; }
};
function anchorInfo(st) {
  const el = $('anchorInfo'), div = (cls, txt) => { const e = document.createElement('div'); e.className = cls; e.textContent = txt; el.append(e); };
  el.innerHTML = '';
  if (st.radius == null) { div('ast off', '● Anchor alarm OFF'); return; }
  const snd = st.alarms && st.alarms.Anchor;
  if (snd) div('ast snd', '● ANCHOR ALARM SOUNDING: ' + snd);
  else if (st.radius_temp) div('ast snd', '● Anchor dropped. Radius ' + Math.round(parseFloat(st.radius)) + ' ft is TEMPORARY: after backing down, tap Fit to boat or type the radius');
  else div('ast on', '● Anchor alarm ON, radius ' + Math.round(parseFloat(st.radius)) + ' ft');
  div('apos', st.anchor_pos ? st.anchor_pos.text : 'Anchor position: waiting for GPS');
  const la = lastSpot();
  if (la && la[4] != null) div('adist', 'Boat ' + r0(la[4]) + ' ft from the anchor, updated ' + hm(la[0]));
}
// 3-hour pressure change (mb) to a plain-language outlook. Falls first, then rises.
const PRESS_LEVELS = [
  [-6,   'Falling very fast. Gale or storm possible within hours. Add scope or move to shelter'],
  [-4,   'Falling fast. Strong wind likely in 6 to 12 h. Check scope and your swing room'],
  [-3,   'Falling steadily. A low or front is coming. Wind likely to build within 12 h'],
  [-1.5, 'Falling. Weather changing. Wind may build in 12 to 24 h. Check the forecast'],
  [-0.5, 'Falling slowly. Small change for now. Watch the trend'],
  [0.5,  'Steady. Current weather likely to hold'],
  [1.5,  'Rising slowly. Settling, often improving'],
  [4,    'Rising. Clearing behind a front. Wind may shift and stay gusty for a while'],
  [1e9,  'Rising fast. Front just passed. Strong gusts and a wind shift are common'],
];
function pressText(c, c1) {
  let txt = PRESS_LEVELS[PRESS_LEVELS.length - 1][1];
  for (const [lim, t] of PRESS_LEVELS) if (c < 0 ? c <= lim : c < lim) { txt = t; break; }
  const sg = v => (v > 0 ? '+' : '') + v.toFixed(1);
  let head = sg(c) + ' mb in 3 h';
  if (c1 != null) {
    head += ', ' + sg(c1) + ' last hour';
    // last hour running ahead of the 3-hour pace, in the same direction
    if (Math.abs(c) >= 0.5 && Math.sign(c1) === Math.sign(c) && Math.abs(c1) * 3 >= Math.abs(c) + 1.5) head += ', speeding up';
  }
  return head + '. ' + txt + '.';
}
function weatherTiles(wx) {
  const adv = wx ? wx.advisories : [];
  $('wxBanner').hidden = !adv.length;
  $('wxBanner').textContent = adv.map(a => 'WEATHER: ' + a[2]).join('  ·  ');
  const set = (id, v) => { $(id).textContent = v; };
  if (!wx || wx.baro_mb == null) {
    set('wP', '--'); set('wPt', wx ? 'no pressure in station data yet' : 'wind alarm or monitor not running');
    set('wT', '--'); set('wTs', ''); set('wH', '--'); set('wR', ''); set('wC', '--'); set('wCh', '');
    return;
  }
  const kinds = new Set(adv.map(a => a[1]));
  set('wP', wx.baro_mb.toFixed(1) + ' mb');
  const c = wx.change_3h;
  set('wPt', c == null ? (wx.baro_mb / 33.8639).toFixed(2) + ' inHg. Trend after 3 h of readings' : pressText(c, wx.change_1h));
  $('kP').classList.toggle('warn', kinds.has('pressure'));
  set('wT', wx.temp_f == null ? '--' : r0(wx.temp_f) + ' / ' + r0(wx.dew_f) + '°F');
  set('wTs', wx.spread_f == null ? '' : 'spread ' + wx.spread_f.toFixed(1) + '°F' + (wx.spread_f <= 4 ? ', fog possible' : ''));
  $('kT').classList.toggle('warn', kinds.has('fog') || kinds.has('spray'));
  set('wH', wx.humidity == null ? '--' : wx.humidity + '%');
  set('wR', wx.rain_rate == null ? '' : wx.rain_rate > 0 ? 'raining ' + wx.rain_rate + ' in/h' : 'no rain');
  set('wC', wx.temp_in_f == null ? '--' : r0(wx.temp_in_f) + '°F');
  set('wCh', wx.humidity_in == null ? '' : 'humidity ' + wx.humidity_in + '%');
  $('kC').classList.toggle('warn', kinds.has('cabin'));
}
async function stat() {
  try {
    const st = await (await fetch('/status', {cache: 'no-store'})).json();
    WIND_ON = st.limits != null;
    const al = Object.entries(st.alarms);
    $('banner').hidden = !al.length;
    $('banner').textContent = al.map(([k, v]) => k.toUpperCase() + ' ALARM: ' + v).join('  ·  ');
    $('curLim').textContent = st.limits == null ? '(off)' : st.limits === 'monitor' ? '(monitor only)' : '(' + st.limits.replace(' ', ' / ') + ' kt)';
    $('curRad').textContent = st.radius == null ? '(anchor alarm off)' : '(' + Math.round(parseFloat(st.radius)) + ' ft)';
    document.querySelectorAll('#windBtns [data-g]').forEach(b => b.classList.toggle('on', st.limits === b.dataset.g + ' ' + b.dataset.s));
    document.querySelector('#windBtns [data-mon]').classList.toggle('on', st.limits === 'monitor');
    weatherTiles(st.weather);
    anchorInfo(st);
    LAST = st.last_anchor;
    $('lastRow').hidden = !LAST;
    if (LAST) $('lastTxt').textContent = LAST.text + ', ' + Math.round(LAST.radius) + ' ft'
      + (LAST.dist_ft == null ? '' : ', boat ' + LAST.dist_ft + ' ft away');
    $('curHouse').textContent = st.house ? '(' + st.house + ', bow 90°)' : '(not set)';
    if (st.compass) $('curCal').textContent = st.compass.calibrated ? '(offset ' + (st.compass.offset >= 0 ? '+' : '') + Math.round(st.compass.offset) + '°)' : '(not calibrated)';
  } catch (e) {}
}
stat();
every(stat);
setInterval(ages, 1000);
}
