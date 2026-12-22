// Shared by the Forecasts and Map tabs: small helpers and the map of the sound (shoreline, satellite
// imagery, points, boat). Each page's own script sets PAGE.tap (what a tap does) and PAGE.extra
// (more to draw), then calls mapInput().
'use strict';
const $ = id => document.getElementById(id);
const PAGE = { view: 'bwFcView', satKey: 'bwFcSat2', sat: false };   // where this page remembers its map position and whether satellite is on (sat: to start with)
const TOWNS = [['Whittier', 60.773, -148.683], ['Valdez', 61.131, -146.348], ['Cordova', 60.543, -145.757],
  ['Seward', 60.104, -149.442], ['Chenega', 60.066, -148.012], ['Tatitlek', 60.865, -146.678]];

let B = { points: [] };   // everything the Forecasts tab keeps on the device
let SEL = null;           // selected point id
let HERE = null;          // the boat
let IMG = { areas: [], job: { state: 'idle' }, sizes: [], tile_bytes: 15000, zooms: [14, 18], standard: 17, credit: '' };
let H24 = false;
try { H24 = localStorage.getItem('bwClock') === '24'; } catch (e) {}

// ---------------------------------------------------------------- small helpers
function toast(msg, bad) {
  const t = $('toast'); t.textContent = msg; t.className = 'show' + (bad ? ' bad' : '');
  clearTimeout(toast.h); toast.h = setTimeout(() => t.className = bad ? 'bad' : '', 4000);
}
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const r1 = v => v == null || isNaN(v) ? null : Math.round(v * 10) / 10;
const now = () => Date.now() / 1000;
function hm(t) {
  const d = new Date(t * 1000);
  if (H24) return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  let h = d.getHours() % 12 || 12, m = d.getMinutes();
  return h + (m ? ':' + String(m).padStart(2, '0') : '') + (d.getHours() < 12 ? ' AM' : ' PM');
}
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const dayhm = t => DAYS[new Date(t * 1000).getDay()] + ' ' + hm(t);
const mdate = t => { const d = new Date(t * 1000); return MONS[d.getMonth()] + ' ' + d.getDate(); };
function ago(t) {
  const s = now() - t;
  if (s < 3600) return Math.max(1, Math.round(s / 60)) + ' min ago';
  if (s < 48 * 3600) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' days ago';
}
const COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
const card = d => d == null ? '' : COMPASS[Math.round(((d % 360) + 360) % 360 / 22.5) % 16];
function ddm(v, pos, neg) {
  const a = Math.abs(v), d = Math.floor(a);
  return d + '° ' + ((a - d) * 60).toFixed(2) + "' " + (v >= 0 ? pos : neg);
}
const angDiff = (a, b) => { const d = Math.abs(a - b) % 360; return d > 180 ? 360 - d : d; };

async function getJSON(url, opts = {}) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), opts.timeout || 30000);
  try {
    const r = await fetch(url, { signal: ac.signal, cache: 'no-store', headers: opts.headers || {} });
    let j = null;
    try { j = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error((j && (j.reason || j.detail || j.title)) || ('HTTP ' + r.status));
    return j;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('timed out');
    if (e instanceof TypeError) throw new Error('no connection');
    throw e;
  } finally { clearTimeout(timer); }
}

// ---------------------------------------------------------------- the map
const MAP = window.PWS_MAP;
const KX = Math.cos(MAP.lat0 * Math.PI / 180);
const proj = (lat, lon) => [(lon - MAP.W) * KX * 60, (MAP.N - lat) * 60];
const unproj = (x, y) => [MAP.N - y / 60, x / (KX * 60) + MAP.W];
const VIEWS = { sound: [59.72, 61.25, -148.95, -145.45], gulf: [MAP.S, MAP.N, MAP.W, MAP.E] };
let VB = null;   // [x, y, w, h] in nautical miles
let FSAT = false, SAVED_ONLY = false;

function fitView(name) {
  const [s, n, w, e] = VIEWS[name];
  const [x0, y0] = proj(n, w), [x1, y1] = proj(s, e);
  const box = $('mapbox').getBoundingClientRect(), asp = box.height / box.width || 0.75;
  let vw = x1 - x0, vh = y1 - y0;
  if (vh / vw > asp) vw = vh / asp; else vh = vw * asp;
  VB = [(x0 + x1) / 2 - vw / 2, (y0 + y1) / 2 - vh / 2, vw, vh];
  saveView(); drawMap();
}
function goTo(b) {   // fit [south, west, north, east] with a little room around it
  VIEWS.go = [b[0], b[2], b[1], b[3]]; fitView('go'); zoom(1.08);
}
function zoom(f, cx, cy) {
  const [x, y, w, h] = VB;
  cx = cx == null ? x + w / 2 : cx; cy = cy == null ? y + h / 2 : cy;
  const nw = Math.min(Math.max(w * f, 0.15), MAP.w * 1.6), k = nw / w;
  VB = [cx - (cx - x) * k, cy - (cy - y) * k, w * k, h * k];
  saveView(); drawMap();
}
function saveView() { try { localStorage.setItem(PAGE.view, JSON.stringify(VB)); } catch (e) {} }

function drawMap() {
  const svg = $('map'), box = $('mapbox').getBoundingClientRect();
  if (!box.width) return;
  const asp = box.height / box.width;
  VB[3] = VB[2] * asp;
  const px = VB[2] / box.width;          // nautical miles per screen pixel
  svg.setAttribute('viewBox', VB.join(' '));
  let h = '<path class="land" d="' + MAP.d + '" stroke-width="' + (px * 0.8) + '"/>';
  for (const [n, la, lo] of TOWNS) {
    const [x, y] = proj(la, lo);
    h += '<circle class="town" cx="' + x + '" cy="' + y + '" r="' + (px * 2.5) + '"/><text class="townl" x="' + (x + px * 5) + '" y="' + (y - px * 4) + '" style="font-size:' + (px * 11) + 'px">' + n + '</text>';
  }
  for (const a of IMG.areas) {   // saved satellite imagery
    const [x, y] = proj(a.bounds[2], a.bounds[1]), [x2, y2] = proj(a.bounds[0], a.bounds[3]);
    h += '<rect x="' + x + '" y="' + y + '" width="' + (x2 - x) + '" height="' + (y2 - y) + '" fill="#5fd39a" fill-opacity=".15" stroke="#5fd39a" stroke-width="' + px + '"/>';
  }
  const here = HERE;
  if (here) {
    const [x, y] = proj(here.lat, here.lon);
    h += '<path class="boat" d="M' + x + ' ' + (y - px * 9) + 'L' + (x + px * 6) + ' ' + (y + px * 7) + 'L' + (x - px * 6) + ' ' + (y + px * 7) + 'Z" stroke-width="' + px + '"/>';
  }
  if (PAGE.under) h += PAGE.under(px);
  B.points.forEach((p, i) => {
    const [x, y] = proj(p.lat, p.lon);
    h += '<g class="pin' + (p.id === SEL ? ' sel' : '') + '"><circle cx="' + x + '" cy="' + y + '" r="' + (px * 11) + '" stroke-width="' + (px * 2) + '"/>'
       + '<text x="' + x + '" y="' + y + '" style="font-size:' + (px * 12) + 'px">' + (i + 1) + '</text></g>';
  });
  if (PAGE.extra) h += PAGE.extra(px);
  svg.innerHTML = h;
  if (PAGE.chart) PAGE.chart(px);
  // Satellite imagery once zoomed in: saved areas, and the rest straight from the state's server while there's service
  const on = FSAT && VB[2] < 25, W = box.width;
  $('mapbox').classList.toggle('deep', on && VB[2] < 5);   // the drawn shoreline is too coarse this close
  const [n, w] = unproj(VB[0], VB[1]), [s, e] = unproj(VB[0] + VB[2], VB[1] + VB[3]);
  BWImagery.draw($('fsat'), on ? { s, w, n, e, wide: W, X: lo => (proj(0, lo)[0] - VB[0]) / px, Y: la => (proj(la, 0)[1] - VB[1]) / px } : null, !SAVED_ONLY);
  satLabel(on, s, w, n, e);
  $('zSat').classList.toggle('on', FSAT);
  $('satHint').textContent = !FSAT ? '' : on ? IMG.credit + '. Not for navigation.' : 'Zoom in to see satellite imagery.';
}
// Says whether the imagery in view is saved on the device or only streaming while there's service
function satLabel(on, s, w, n, e) {
  const b = $('satBadge'); b.hidden = !on; if (!on) return;
  const near = IMG.areas.filter(a => a.complete && s < a.bounds[2] && n > a.bounds[0] && w < a.bounds[3] && e > a.bounds[1]);
  const all = near.some(a => s >= a.bounds[0] && n <= a.bounds[2] && w >= a.bounds[1] && e <= a.bounds[3]);
  b.className = 'badge' + (all ? ' ok' : near.length ? ' part' : '');
  b.textContent = all ? 'Satellite saved: works with no service' : SAVED_ONLY ? (near.length ? 'Showing saved satellite only' : 'No satellite saved here')
    : near.length ? 'Satellite: green square is saved, the rest is live' : 'Satellite live, not saved: needs service';
}
function toMap(ev) {
  const r = $('mapbox').getBoundingClientRect();
  return [VB[0] + (ev.clientX - r.left) / r.width * VB[2], VB[1] + (ev.clientY - r.top) / r.height * VB[3]];
}
function mapInput() {
  try { const v = JSON.parse(localStorage.getItem(PAGE.view)); if (Array.isArray(v) && v.length === 4) VB = v; } catch (e) {}
  $('zIn').onclick = () => zoom(0.6); $('zOut').onclick = () => zoom(1.6); $('zSound').onclick = () => fitView('sound');
  FSAT = PAGE.sat;
  try { const v = localStorage.getItem(PAGE.satKey); if (v) FSAT = v === '1'; } catch (e) {}
  $('zSat').onclick = () => { FSAT = !FSAT; try { localStorage.setItem(PAGE.satKey, FSAT ? '1' : '0'); } catch (e) {} drawMap(); };
  const box = $('mapbox'), ptrs = new Map();
  let start = null, moved = false, pinch = null, held = null;   // held: a point being dragged (Route tab)
  box.addEventListener('pointerdown', ev => {
    box.setPointerCapture(ev.pointerId);
    ptrs.set(ev.pointerId, [ev.clientX, ev.clientY]);
    if (ptrs.size === 1) { start = { x: ev.clientX, y: ev.clientY, vb: VB.slice(), t: Date.now() }; moved = false; held = PAGE.grab ? PAGE.grab(...toMap(ev)) : null; }
    if (ptrs.size === 2) {
      const [a, b] = [...ptrs.values()];
      pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), vb: VB.slice() }; moved = true; held = null;
    }
  });
  box.addEventListener('pointermove', ev => {
    if (!ptrs.has(ev.pointerId)) return;
    ptrs.set(ev.pointerId, [ev.clientX, ev.clientY]);
    const r = box.getBoundingClientRect();
    if (pinch && ptrs.size === 2) {
      const [a, b] = [...ptrs.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]) || 1;
      const cx = pinch.vb[0] + (((a[0] + b[0]) / 2) - r.left) / r.width * pinch.vb[2];
      const cy = pinch.vb[1] + (((a[1] + b[1]) / 2) - r.top) / r.height * pinch.vb[3];
      VB = pinch.vb.slice(); zoom(pinch.d / d, cx, cy); return;
    }
    if (!start) return;
    const dx = ev.clientX - start.x, dy = ev.clientY - start.y;
    if (Math.hypot(dx, dy) > 8) moved = true;
    if (moved && held) { held.move(...unproj(...toMap(ev))); drawMap(); return; }
    if (moved) { VB = [start.vb[0] - dx / r.width * start.vb[2], start.vb[1] - dy / r.height * start.vb[3], start.vb[2], start.vb[3]]; drawMap(); }
  });
  const end = ev => {
    if (!ptrs.has(ev.pointerId)) return;
    ptrs.delete(ev.pointerId);
    if (ptrs.size < 2) pinch = null;
    if (ptrs.size) return;
    if (start && !moved) tapMap(ev); else if (held && start) held.drop(); else saveView();
    start = null; held = null;
  };
  box.addEventListener('pointerup', end);
  box.addEventListener('pointercancel', ev => { ptrs.delete(ev.pointerId); if (held && moved) held.drop(); start = null; pinch = null; held = null; });
  box.addEventListener('wheel', ev => { ev.preventDefault(); const [x, y] = toMap(ev); zoom(ev.deltaY > 0 ? 1.25 : 0.8, x, y); }, { passive: false });
}
function tapMap(ev) {
  const [x, y] = toMap(ev), px = VB[2] / $('mapbox').getBoundingClientRect().width;
  const hit = B.points.find(p => { const [a, b] = proj(p.lat, p.lon); return Math.hypot(a - x, b - y) < px * 18; });
  const [lat, lon] = unproj(x, y);
  if (PAGE.tap) PAGE.tap(lat, lon, hit);
}

// ---------------------------------------------------------------- the planned route, on the Route and Forecasts maps
// R: the route found ({pts: [[lat, lon]], nm, checks}). The Route page leaves it out to mean its own.
const apart = (a, b) => Math.hypot((a[0] - b[0]) * 60, (a[1] - b[1]) * 60 * Math.cos((a[0] + b[0]) * Math.PI / 360));
const bearing = (a, b) => (Math.atan2((b[1] - a[1]) * Math.cos((a[0] + b[0]) * Math.PI / 360), b[0] - a[0]) * 180 / Math.PI + 360) % 360;
function along(nm, R = RT.route) {         // position and course some miles into the route
  const p = R.pts; let d = 0;
  for (let i = 1; i < p.length; i++) {
    const L = apart(p[i - 1], p[i]);
    if (d + L >= nm - 1e-9 && L > 0 || i === p.length - 1) { const f = L ? Math.min(1, Math.max(0, (nm - d) / L)) : 0; return { lat: p[i - 1][0] + (p[i][0] - p[i - 1][0]) * f, lon: p[i - 1][1] + (p[i][1] - p[i - 1][1]) * f, crs: bearing(p[i - 1], p[i]) }; }
    d += L;
  }
}
function slice(a, b, R = RT.route) {       // the bit of the route between two distances
  const p = R.pts, s = along(a, R), e = along(b, R), out = [[s.lat, s.lon]]; let d = 0;
  for (let i = 1; i < p.length; i++) { d += apart(p[i - 1], p[i]); if (d > a && d < b) out.push(p[i]); }
  out.push([e.lat, e.lon]); return out;
}
const line = (pts, col, w, px, more) => '<path d="M' + pts.map(p => proj(p[0], p[1]).map(v => v.toFixed(4)).join(' ')).join('L') + '" fill="none" stroke="' + col + '" stroke-width="' + w * px + '" stroke-linejoin="round" stroke-linecap="round" ' + (more || '') + '/>';
const RED = ['land', 'shallow', 'nochart'];      // kinds of chart check drawn in red; the rest are yellow
function routeBase(R, stops, px) {              // stretches to look at, and a dark edge for the line. Dashed until a route is found.
  if (!R) return stops.length > 1 ? line(stops.map(s => [s.lat, s.lon]), '#93a3b5', 2, px, 'stroke-dasharray="' + px * 5 + ' ' + px * 6 + '"') : '';
  let h = '';
  for (const m of R.checks || []) { const mid = (m.a + m.b) / 2, half = Math.max((m.b - m.a) / 2, px * 5); h += line(slice(Math.max(0, mid - half), Math.min(R.nm, mid + half), R), RED.includes(m.kind) ? '#ff4d3d' : '#f2c94c', 13, px, 'stroke-opacity=".6"'); }
  return h + line(R.pts, '#0b1118', 6, px);
}
