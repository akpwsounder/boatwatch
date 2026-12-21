// BoatWatch Forecasts tab.
// While there's service, the page downloads model forecasts (Open-Meteo), wave forecasts,
// NWS point forecasts and NWS marine zone forecasts straight from the internet, then sends
// them to the boat device (phone or BoatWatch Pi) to keep. With no service it shows what the
// device kept. The device answers /fc/data (what it kept), /fc/save (keep this) and
// /fc/obs (hourly Ecowitt readings, used to score the models).
'use strict';
const $ = id => document.getElementById(id);
const OM = 'https://api.open-meteo.com/v1/forecast';
const OM_MARINE = 'https://marine-api.open-meteo.com/v1/marine';
const OM_PAST = 'https://previous-runs-api.open-meteo.com/v1/forecast';
const NWS = 'https://api.weather.gov';
// Models that cover Prince William Sound. Order is only the order they're listed in.
const MODELS = [
  ['ecmwf_ifs', 'ECMWF IFS 9 km'],
  ['ecmwf_aifs025_single', 'ECMWF AIFS (AI)'],
  ['gfs_global', 'GFS (NOAA)'],
  ['ncep_rrfs_north_america', 'RRFS 3 km (NOAA)'],
  ['icon_global', 'ICON (Germany)'],
  ['gem_regional', 'GEM Regional (Canada)'],
  ['ukmo_global_deterministic_10km', 'UK Met Office'],
];
const MNAME = Object.fromEntries(MODELS);
const DEFAULT_MODEL = 'ecmwf_ifs';
const DEFAULT_ZONES = [711, 712, 715, 716, 720, 721, 722, 723, 724, 725, 726];
const CWF_OFFICES = ['AER', 'ALU'];   // Coastal Waters Forecasts from Anchorage
const MAX_POINTS = 12;
const HOURS = 72;                     // the 3-day window
const MIN_SCORE_HOURS = 24;           // hours of readings needed before a model is picked
const KMH_TO_KT = 1 / 1.852, M_TO_FT = 3.28084;
const C_MAIN = '#338ced', C_NWS = '#e76624';
const TOWNS = [['Whittier', 60.773, -148.683], ['Valdez', 61.131, -146.348], ['Cordova', 60.543, -145.757],
  ['Seward', 60.104, -149.442], ['Chenega', 60.066, -148.012], ['Tatitlek', 60.865, -146.678]];

let B = {};            // everything kept on the device
let SEL = null;        // selected point id
let VAR = 'ws';        // ws (wind) or wg (gusts) on the wind chart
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
const nwsJSON = url => getJSON(url, { headers: { Accept: 'application/geo+json' } });

// A few downloads at a time
async function pool(tasks, n = 3) {
  const out = new Array(tasks.length); let i = 0;
  async function run() { while (i < tasks.length) { const k = i++; try { out[k] = await tasks[k](); } catch (e) { out[k] = e; } } }
  await Promise.all(Array.from({ length: Math.min(n, tasks.length) }, run));
  return out;
}

// ---------------------------------------------------------------- keeping data on the device
function defaults(b) {
  b = b && typeof b === 'object' ? b : {};
  b.v = 1;
  b.points = Array.isArray(b.points) ? b.points : [];
  b.zones_wanted = Array.isArray(b.zones_wanted) && b.zones_wanted.length ? b.zones_wanted : DEFAULT_ZONES.slice();
  b.om = b.om || {}; b.waves = b.waves || {}; b.nws = b.nws || {};
  b.zones = b.zones || null; b.score = b.score || null; b.fetched = b.fetched || null;
  return b;
}
async function load() {
  try { B = defaults(await getJSON('/fc/data', { timeout: 15000 })); }
  catch (e) { B = defaults({}); toast('Could not read saved forecasts from the boat device: ' + e.message, true); }
}
async function keep(quiet) {
  B.saved = Math.round(now());
  try {
    const r = await fetch('/fc/save', { method: 'POST', body: JSON.stringify(B), headers: { 'Content-Type': 'application/json' } });
    const j = await r.json();
    if (j.msg !== 'Saved') throw new Error(j.msg);
    if (!quiet) toast('Saved on the boat device');
    return true;
  } catch (e) { toast('Not saved on the boat device: ' + e.message, true); return false; }
}

// ---------------------------------------------------------------- downloading
let busy = false;
const progLines = [];
function prog(line, bad) {
  progLines.push(bad ? '<span class="bad">' + esc(line) + '</span>' : esc(line));
  $('prog').innerHTML = progLines.join('\n');
}

async function download() {
  if (busy) return;
  busy = true; $('bDl').disabled = true; progLines.length = 0; $('prog').innerHTML = '';
  let good = 0;
  try {
    const pts = B.points;
    prog('Downloading the NWS marine zone forecasts...');
    try { B.zones = await getZones(B.zones_wanted); good++; prog('  ' + Object.keys(B.zones.text).length + ' zones'); }
    catch (e) { prog('  Zones failed: ' + e.message, true); }

    if (pts.length) {
      prog('Downloading ' + MODELS.length + ' models for ' + pts.length + ' point' + (pts.length > 1 ? 's' : '') + '...');
      const res = await pool(MODELS.map(([m]) => () => getModel(m, pts)));
      const om = {}; let ok = 0;
      res.forEach((r, i) => {
        const m = MODELS[i][0];
        if (r instanceof Error) { prog('  ' + MNAME[m] + ': ' + r.message, true); return; }
        ok++; pts.forEach((p, k) => { (om[p.id] = om[p.id] || {})[m] = r[k]; });
      });
      if (ok) { B.om = om; B.fetched = Math.round(now()); good++; prog('  ' + ok + ' of ' + MODELS.length + ' models'); }

      prog('Downloading wave forecasts...');
      try { const w = await getWaves(pts); B.waves = {}; pts.forEach((p, k) => B.waves[p.id] = w[k]); good++; }
      catch (e) { prog('  Waves failed: ' + e.message, true); }

      prog('Downloading NWS point forecasts...');
      const nr = await pool(pts.map(p => () => getNwsPoint(p)), 2);
      const nws = {}; let nok = 0;
      nr.forEach((r, k) => {
        if (r instanceof Error) { nws[pts[k].id] = { err: r.message }; prog('  ' + pts[k].name + ': ' + r.message, true); }
        else { nws[pts[k].id] = r; nok++; }
      });
      B.nws = nws; if (nok) good++;
    } else prog('No points on the map yet, so no point forecasts. Tap the water to add one.');

    prog('Scoring the models against your Ecowitt readings...');
    try { B.score = await scoreModels(); good++; prog('  ' + B.score.msg); }
    catch (e) { prog('  Scoring failed: ' + e.message, true); }
  } finally {
    if (good) { if (await keep(true)) prog('Saved on the boat device. It will show with no service.'); }
    else prog('Nothing downloaded. Check the phone has service, then try again.', true);
    busy = false; $('bDl').disabled = false; render();
  }
}

function compact(h, keys) {
  const o = { t: h.time };
  for (const [k, src] of keys) o[k] = (h[src] || []).map(r1);
  return o;
}

async function getModel(model, pts) {
  const q = new URLSearchParams({
    latitude: pts.map(p => p.lat.toFixed(4)).join(','), longitude: pts.map(p => p.lon.toFixed(4)).join(','),
    hourly: 'wind_speed_10m,wind_gusts_10m,wind_direction_10m', wind_speed_unit: 'kn',
    forecast_days: '4', timeformat: 'unixtime', timezone: 'GMT', models: model });
  let j = await getJSON(OM + '?' + q);
  j = Array.isArray(j) ? j : [j];
  return j.map(x => {
    const s = compact(x.hourly, [['ws', 'wind_speed_10m'], ['wg', 'wind_gusts_10m'], ['wd', 'wind_direction_10m']]);
    s.wd = s.wd.map(v => v == null ? null : Math.round(v));
    return s;
  });
}

async function getWaves(pts) {
  const q = new URLSearchParams({
    latitude: pts.map(p => p.lat.toFixed(4)).join(','), longitude: pts.map(p => p.lon.toFixed(4)).join(','),
    hourly: 'wave_height,wave_period,wave_direction', length_unit: 'imperial',
    forecast_days: '4', timeformat: 'unixtime', timezone: 'GMT' });
  let j = await getJSON(OM_MARINE + '?' + q);
  j = Array.isArray(j) ? j : [j];
  return j.map(x => compact(x.hourly, [['h', 'wave_height'], ['p', 'wave_period'], ['d', 'wave_direction']]));
}

// NWS gridded forecast: values with time ranges like 2026-12-21T18:00:00+00:00/PT3H
function isoDur(s) {
  const m = /P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?/.exec(s) || [];
  return (+(m[1] || 0)) * 86400 + (+(m[2] || 0)) * 3600 + (+(m[3] || 0)) * 60;
}
function gridHours(layer, conv) {
  const out = {};
  if (!layer || !layer.values) return out;
  for (const v of layer.values) {
    const [a, d] = v.validTime.split('/');
    const t0 = Math.floor(Date.parse(a) / 1000 / 3600) * 3600, n = Math.max(1, isoDur(d) / 3600);
    for (let i = 0; i < n; i++) out[t0 + i * 3600] = v.value == null ? null : conv(v.value);
  }
  return out;
}
function unitConv(layer) {
  const u = (layer && layer.uom) || '';
  if (/km_h/.test(u)) return v => v * KMH_TO_KT;
  if (/m_s/.test(u)) return v => v * 1.943844;
  if (/:m$/.test(u)) return v => v * M_TO_FT;
  return v => v;
}
async function getNwsPoint(p) {
  const pt = await nwsJSON(NWS + '/points/' + p.lat.toFixed(4) + ',' + p.lon.toFixed(4));
  const url = pt.properties && pt.properties.forecastGridData;
  if (!url) throw new Error('no NWS point forecast here');
  const g = (await nwsJSON(url)).properties;
  const ws = gridHours(g.windSpeed, unitConv(g.windSpeed)), wg = gridHours(g.windGust, unitConv(g.windGust));
  const wd = gridHours(g.windDirection, v => v), wv = gridHours(g.waveHeight, unitConv(g.waveHeight));
  const t = Object.keys(ws).map(Number).filter(x => x >= now() - 3600).sort((a, b) => a - b).slice(0, 96);
  if (!t.length) throw new Error('NWS has no wind forecast for this spot');
  return { t, ws: t.map(x => r1(ws[x])), wg: t.map(x => r1(wg[x])), wd: t.map(x => wd[x] == null ? null : Math.round(wd[x])),
           h: t.map(x => r1(wv[x])), updated: g.updateTime || null };
}

// Coastal Waters Forecast: one product for many zones, split here by zone.
function ugcZones(line) {
  const out = []; let pre = '';
  for (const tok of line.split('-')) {
    let m = /^([A-Z]{2}Z)(\d{3})(?:>(\d{3}))?$/.exec(tok);
    if (m) { pre = m[1]; for (let z = +m[2]; z <= +(m[3] || m[2]); z++) out.push(z); continue; }
    m = /^(\d{3})(?:>(\d{3}))?$/.exec(tok);
    if (m && pre) for (let z = +m[1]; z <= +(m[2] || m[1]); z++) out.push(z);
  }
  return out;
}
function splitCwf(text) {
  const out = {};
  const segs = text.split(/\n\$\$/);
  for (const seg of segs) {
    const lines = seg.replace(/\r/g, '').split('\n');
    let i = lines.findIndex(l => /^[A-Z]{2}Z\d{3}/.test(l.trim()));
    if (i < 0) continue;
    let ugc = '';
    while (i < lines.length && /^[A-Z0-9>\-]+$/.test(lines[i].trim()) && lines[i].trim()) { ugc += lines[i].trim(); i++; }
    const body = lines.slice(i).join('\n').trim();
    const name = (body.split('\n')[0] || '').replace(/-$/, '').trim();
    for (const z of ugcZones(ugc)) out[z] = { name, text: body };
  }
  return out;
}
async function getZones(wanted) {
  const text = {}, names = {}; let issued = null, missing = wanted.slice();
  for (const off of CWF_OFFICES) {
    if (!missing.length) break;
    let list;
    try { list = await nwsJSON(NWS + '/products/types/CWF/locations/' + off); } catch (e) { if (off === CWF_OFFICES[0]) throw e; continue; }
    const g = (list['@graph'] || [])[0];
    if (!g) continue;
    const prod = await nwsJSON(NWS + '/products/' + g.id);
    const parts = splitCwf(prod.productText || '');
    for (const z of missing) if (parts[z]) { text[z] = parts[z].text; names[z] = parts[z].name; }
    if (Object.keys(parts).length) issued = issued || prod.issuanceTime;
    missing = missing.filter(z => !text[z]);
  }
  if (!Object.keys(text).length) throw new Error('none of those zones were in the latest Coastal Waters Forecast');
  return { issued: issued ? Math.round(Date.parse(issued) / 1000) : null, text, names, missing, fetched: Math.round(now()) };
}

// ---------------------------------------------------------------- scoring the models
// Each model's forecasts from 1, 2 and 3 days ahead (Open-Meteo keeps them) are compared with
// the hourly readings from the Ecowitt. The model with the smallest error is picked.
function clusters(hours) {
  const g = {};
  for (const h of hours) {
    const k = (Math.round(h[1] * 10) / 10) + ',' + (Math.round(h[2] * 5) / 5);
    (g[k] = g[k] || []).push(h);
  }
  return Object.values(g).sort((a, b) => b.length - a.length).slice(0, 4).map(hs => ({
    lat: hs.reduce((s, h) => s + h[1], 0) / hs.length, lon: hs.reduce((s, h) => s + h[2], 0) / hs.length, hours: hs }));
}
async function getPast(model, cl, days) {
  const v = [];
  for (const L of [1, 2, 3]) v.push('wind_speed_10m_previous_day' + L, 'wind_gusts_10m_previous_day' + L);
  v.push('wind_direction_10m_previous_day1');
  const q = new URLSearchParams({
    latitude: cl.map(c => c.lat.toFixed(4)).join(','), longitude: cl.map(c => c.lon.toFixed(4)).join(','),
    hourly: v.join(','), wind_speed_unit: 'kn', past_days: String(Math.min(92, days + 1)), forecast_days: '1',
    timeformat: 'unixtime', timezone: 'GMT', models: model });
  let j = await getJSON(OM_PAST + '?' + q);
  return Array.isArray(j) ? j : [j];
}
function scoreOne(cl, past) {
  const acc = { n: [0, 0, 0], e: [0, 0, 0], bias: 0, nb: 0, ge: 0, ng: 0, de: 0, nd: 0 };
  cl.forEach((c, ci) => {
    const h = past[ci] && past[ci].hourly; if (!h) return;
    const idx = {}; h.time.forEach((t, i) => idx[t] = i);
    for (const [t, , , kt, gust, dir] of c.hours) {
      const a = idx[t], b = idx[t + 3600];
      if (a == null || b == null) continue;
      for (const L of [1, 2, 3]) {
        const s = h['wind_speed_10m_previous_day' + L]; if (!s) continue;
        if (s[a] == null || s[b] == null) continue;
        const f = (s[a] + s[b]) / 2, err = kt - f;
        acc.n[L - 1]++; acc.e[L - 1] += Math.abs(err); acc.bias += err; acc.nb++;
        const g = h['wind_gusts_10m_previous_day' + L];
        if (g && g[b] != null && gust != null) { acc.ge += Math.abs(gust - g[b]); acc.ng++; }
        if (L === 1 && dir != null && kt >= 6) {
          const d = h.wind_direction_10m_previous_day1;
          if (d && d[a] != null) { acc.de += angDiff(dir, d[a]); acc.nd++; }
        }
      }
    }
  });
  const mae = acc.e.map((e, i) => acc.n[i] ? e / acc.n[i] : null);
  const have = mae.filter(x => x != null);
  const m = have.length ? have.reduce((s, x) => s + x, 0) / have.length : null;
  const g = acc.ng ? acc.ge / acc.ng : null;
  return { n: acc.n[0], n3: acc.n[2], mae: mae.map(r1), err: r1(m), bias: acc.nb ? r1(acc.bias / acc.nb) : null,
           gust: r1(g), dir: acc.nd ? Math.round(acc.de / acc.nd) : null,
           score: m == null ? null : m + 0.5 * (g == null ? m : g) };
}
async function scoreModels() {
  const ob = await getJSON('/fc/obs', { timeout: 60000 });
  const hours = ob.hours || [];
  const base = { at: Math.round(now()), days: ob.days, hours: hours.length, factor: ob.factor, height_m: ob.height_m,
                 skipped_house: ob.skipped_house || 0, skipped_no_position: ob.skipped_no_position || 0,
                 from: hours.length ? hours[0][0] : null, to: hours.length ? hours[hours.length - 1][0] : null, rows: [], best: null };
  if (hours.length < MIN_SCORE_HOURS)
    return Object.assign(base, { msg: 'Only ' + hours.length + ' hours of readings in the last ' + ob.days + ' days, need ' + MIN_SCORE_HOURS + '. Using ' + MNAME[DEFAULT_MODEL] + ' until then.' });
  const cl = clusters(hours);
  const res = await pool(MODELS.map(([m]) => () => getPast(m, cl, ob.days)));
  res.forEach((r, i) => {
    const m = MODELS[i][0];
    if (r instanceof Error) { base.rows.push({ model: m, fail: r.message }); return; }
    base.rows.push(Object.assign({ model: m }, scoreOne(cl, r)));
  });
  const ranked = base.rows.filter(r => r.score != null && r.n >= MIN_SCORE_HOURS).sort((a, b) => a.score - b.score);
  base.rows.sort((a, b) => (a.score == null) - (b.score == null) || (a.score || 0) - (b.score || 0));
  base.best = ranked.length ? ranked[0].model : null;
  base.msg = base.best ? 'Closest: ' + MNAME[base.best] + ', off by ' + ranked[0].err + ' kt on average over ' + ranked[0].n + ' hours'
                       : 'No model had ' + MIN_SCORE_HOURS + ' matching hours. Using ' + MNAME[DEFAULT_MODEL] + '.';
  return base;
}

// ---------------------------------------------------------------- the map
const MAP = window.PWS_MAP;
const KX = Math.cos(MAP.lat0 * Math.PI / 180);
const proj = (lat, lon) => [(lon - MAP.W) * KX * 60, (MAP.N - lat) * 60];
const unproj = (x, y) => [MAP.N - y / 60, x / (KX * 60) + MAP.W];
const VIEWS = { sound: [59.72, 61.25, -148.95, -145.45], gulf: [MAP.S, MAP.N, MAP.W, MAP.E] };
let VB = null;   // [x, y, w, h] in nautical miles

function fitView(name) {
  const [s, n, w, e] = VIEWS[name];
  const [x0, y0] = proj(n, w), [x1, y1] = proj(s, e);
  const box = $('mapbox').getBoundingClientRect(), asp = box.height / box.width || 0.75;
  let vw = x1 - x0, vh = y1 - y0;
  if (vh / vw > asp) vw = vh / asp; else vh = vw * asp;
  VB = [(x0 + x1) / 2 - vw / 2, (y0 + y1) / 2 - vh / 2, vw, vh];
  try { localStorage.setItem('bwFcView', JSON.stringify(VB)); } catch (e) {}
  drawMap();
}
function zoom(f, cx, cy) {
  const [x, y, w, h] = VB;
  cx = cx == null ? x + w / 2 : cx; cy = cy == null ? y + h / 2 : cy;
  const nw = Math.min(Math.max(w * f, 4), MAP.w * 1.6), k = nw / w;
  VB = [cx - (cx - x) * k, cy - (cy - y) * k, w * k, h * k];
  saveView(); drawMap();
}
function saveView() { try { localStorage.setItem('bwFcView', JSON.stringify(VB)); } catch (e) {} }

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
  B.points.forEach((p, i) => {
    const [x, y] = proj(p.lat, p.lon);
    h += '<g class="pin' + (p.id === SEL ? ' sel' : '') + '"><circle cx="' + x + '" cy="' + y + '" r="' + (px * 11) + '" stroke-width="' + (px * 2) + '"/>'
       + '<text x="' + x + '" y="' + y + '" style="font-size:' + (px * 12) + 'px">' + (i + 1) + '</text></g>';
  });
  svg.innerHTML = h;
}
function toMap(ev) {
  const r = $('mapbox').getBoundingClientRect();
  return [VB[0] + (ev.clientX - r.left) / r.width * VB[2], VB[1] + (ev.clientY - r.top) / r.height * VB[3]];
}
function mapInput() {
  const box = $('mapbox'), ptrs = new Map();
  let start = null, moved = false, pinch = null;
  box.addEventListener('pointerdown', ev => {
    box.setPointerCapture(ev.pointerId);
    ptrs.set(ev.pointerId, [ev.clientX, ev.clientY]);
    if (ptrs.size === 1) { start = { x: ev.clientX, y: ev.clientY, vb: VB.slice(), t: Date.now() }; moved = false; }
    if (ptrs.size === 2) {
      const [a, b] = [...ptrs.values()];
      pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), vb: VB.slice() }; moved = true;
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
    if (moved) { VB = [start.vb[0] - dx / r.width * start.vb[2], start.vb[1] - dy / r.height * start.vb[3], start.vb[2], start.vb[3]]; drawMap(); }
  });
  const end = ev => {
    if (!ptrs.has(ev.pointerId)) return;
    ptrs.delete(ev.pointerId);
    if (ptrs.size < 2) pinch = null;
    if (ptrs.size) return;
    if (start && !moved) tapMap(ev); else saveView();
    start = null;
  };
  box.addEventListener('pointerup', end);
  box.addEventListener('pointercancel', ev => { ptrs.delete(ev.pointerId); start = null; pinch = null; });
  box.addEventListener('wheel', ev => { ev.preventDefault(); const [x, y] = toMap(ev); zoom(ev.deltaY > 0 ? 1.25 : 0.8, x, y); }, { passive: false });
}
function tapMap(ev) {
  const [x, y] = toMap(ev), px = VB[2] / $('mapbox').getBoundingClientRect().width;
  const hit = B.points.find(p => { const [a, b] = proj(p.lat, p.lon); return Math.hypot(a - x, b - y) < px * 18; });
  if (hit) { select(hit.id); return; }
  const [lat, lon] = unproj(x, y);
  addPoint(lat, lon);
}
function addPoint(lat, lon, name) {
  if (B.points.length >= MAX_POINTS) { toast('Up to ' + MAX_POINTS + ' points. Remove one first.', true); return; }
  let n = 1; while (B.points.some(p => p.name === 'Point ' + n)) n++;
  const p = { id: 'p' + Date.now().toString(36), name: name || 'Point ' + n, lat: Math.round(lat * 1e4) / 1e4, lon: Math.round(lon * 1e4) / 1e4, added: Math.round(now()) };
  B.points.push(p); SEL = p.id;
  keep(true); $('imWhere').value = ''; render();
  toast('Added ' + p.name + '. Tap Download to get its forecast.');
}
function select(id) { SEL = id; $('imWhere').value = id; render(); $('ptCard').scrollIntoView({ behavior: 'smooth', block: 'start' }); }

function renderPoints() {
  $('plist').innerHTML = B.points.map((p, i) =>
    '<div class="prow' + (p.id === SEL ? ' sel' : '') + '" data-id="' + p.id + '"><span class="num">' + (i + 1) + '</span>'
    + '<input value="' + esc(p.name) + '" aria-label="Name of point ' + (i + 1) + '"><button data-act="show">Show</button><button data-act="del" class="stop" aria-label="Remove">✕</button></div>'
    + '<div class="pos" style="margin:-2px 0 2px 34px">' + ddm(p.lat, 'N', 'S') + '  ' + ddm(p.lon, 'E', 'W') + (B.om[p.id] ? '' : ' · not downloaded yet') + '</div>').join('')
    || '<div class="note">No points yet.</div>';
}

// ---------------------------------------------------------------- charts
function niceStep(max, n) {
  const raw = max / n, p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p;
  return Math.max(1, (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * p);
}
// series: [{name, color, dash, width, pts:[[t, v]]}], band: [[t, lo, hi]]
function lineChart(svg, t0, t1, series, band, unit) {
  const r = svg.getBoundingClientRect(), W = r.width, Hh = r.height;
  if (!W) return null;
  const L = 34, R = 8, T = 8, Bm = 34, pw = W - L - R, ph = Hh - T - Bm;
  let vmax = 0;
  for (const s of series) for (const [, v] of s.pts) if (v != null) vmax = Math.max(vmax, v);
  for (const [, , hi] of band) if (hi != null) vmax = Math.max(vmax, hi);
  vmax = Math.max(vmax, unit === 'ft' ? 2 : 10);
  const step = niceStep(vmax, 4), top = Math.ceil(vmax / step) * step;
  const X = t => L + (t - t0) / (t1 - t0) * pw, Y = v => T + ph - v / top * ph;
  let h = '';
  for (let v = 0; v <= top + 1e-9; v += step)
    h += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(v) + '" y2="' + Y(v) + '" stroke="var(--grid)" stroke-width="1"/>'
       + '<text x="' + (L - 6) + '" y="' + (Y(v) + 4) + '" text-anchor="end">' + v + '</text>';
  // midnight lines and 6-hour labels in local time
  const d = new Date(t0 * 1000); d.setMinutes(0, 0, 0);
  for (let t = d.getTime() / 1000; t <= t1; t += 3600) {
    const hr = new Date(t * 1000).getHours();
    if (t < t0) continue;
    if (hr === 0) h += '<line x1="' + X(t) + '" x2="' + X(t) + '" y1="' + T + '" y2="' + (T + ph) + '" stroke="var(--mute)" stroke-width="1" opacity=".5"/>'
       + '<text x="' + (X(t) + 3) + '" y="' + (Hh - 4) + '" style="fill:var(--ink)">' + DAYS[new Date(t * 1000).getDay()] + '</text>';
    if (hr % 6 === 0 && (W > 420 || hr % 12 === 0)) h += '<text x="' + X(t) + '" y="' + (T + ph + 14) + '" text-anchor="middle">' + (H24 ? String(hr).padStart(2, '0') : (hr % 12 || 12) + (hr < 12 ? 'a' : 'p')) + '</text>';
  }
  if (band.length > 1) {
    const up = band.filter(b => b[2] != null), lo = up.slice().reverse();
    h += '<path d="M' + up.map(b => X(b[0]) + ' ' + Y(b[2])).join('L') + 'L' + lo.map(b => X(b[0]) + ' ' + Y(b[1])).join('L') + 'Z" fill="var(--mute)" opacity=".2"/>';
  }
  for (const s of series) {
    let path = '', pen = false;
    for (const [t, v] of s.pts) {
      if (t < t0 || t > t1) continue;
      if (v == null) { pen = false; continue; }
      path += (pen ? 'L' : 'M') + X(t).toFixed(1) + ' ' + Y(v).toFixed(1); pen = true;
    }
    h += '<path d="' + path + '" fill="none" stroke="' + s.color + '" stroke-width="' + (s.width || 2) + '" stroke-linejoin="round" stroke-linecap="round"' + (s.dash ? ' stroke-dasharray="' + s.dash + '"' : '') + '/>';
  }
  h += '<g class="hov"></g>';
  svg.innerHTML = h;
  return { X, Y, L, R, W, T, ph, t0, t1, pw };
}
// Tap or drag to read an hour
function attachHover(svg, geo, readout, tipEl) {
  if (!geo) return;
  const at = ev => {
    const r = svg.getBoundingClientRect();
    let t = geo.t0 + (ev.clientX - r.left - geo.L) / geo.pw * (geo.t1 - geo.t0);
    t = Math.round(t / 3600) * 3600; t = Math.min(Math.max(t, Math.ceil(geo.t0 / 3600) * 3600), geo.t1);
    const g = svg.querySelector('.hov'), x = geo.X(t);
    const res = readout(t);
    g.innerHTML = '<line class="xh" x1="' + x + '" x2="' + x + '" y1="' + geo.T + '" y2="' + (geo.T + geo.ph) + '"/>'
      + res.dots.filter(d => d[0] != null).map(([v, c]) => '<circle cx="' + x + '" cy="' + geo.Y(v) + '" r="4.5" fill="' + c + '" stroke="var(--panel)" stroke-width="2"/>').join('');
    tipEl.innerHTML = res.text;
  };
  svg.onpointerdown = ev => { svg.setPointerCapture(ev.pointerId); at(ev); };
  svg.onpointermove = ev => { if (ev.buttons || ev.pointerType === 'mouse') at(ev); };
}

function seriesAt(s, key, t) {
  if (!s || !s.t) return null;
  const i = s.t.indexOf(t);
  return i < 0 ? null : s[key][i];
}

function mainModel(pid) {
  let m = null;
  try { m = localStorage.getItem('bwFcModel'); } catch (e) {}
  if (m && m !== 'auto' && B.om[pid] && B.om[pid][m]) return m;
  const best = B.score && B.score.best;
  if (best && B.om[pid] && B.om[pid][best]) return best;
  if (B.om[pid] && B.om[pid][DEFAULT_MODEL]) return DEFAULT_MODEL;
  return B.om[pid] ? Object.keys(B.om[pid])[0] : null;
}

function renderPoint() {
  const p = B.points.find(x => x.id === SEL);
  $('ptCard').hidden = !p;
  if (!p) return;
  $('ptTitle').textContent = (B.points.indexOf(p) + 1) + '. ' + p.name;
  const om = B.om[p.id], nws = B.nws[p.id], wv = B.waves[p.id];
  let saved = 'auto'; try { saved = localStorage.getItem('bwFcModel') || 'auto'; } catch (e) {}
  const best = B.score && B.score.best;
  $('mSel').innerHTML = '<option value="auto">' + (best ? 'Best: ' + MNAME[best] : 'Best (not scored yet: ' + MNAME[DEFAULT_MODEL] + ')') + '</option>'
    + MODELS.map(([m, n]) => '<option value="' + m + '"' + (m === saved ? ' selected' : '') + (om && om[m] ? '' : ' disabled') + '>' + n + '</option>').join('');
  if (saved === 'auto') $('mSel').value = 'auto';
  document.querySelectorAll('#wgBtns button').forEach(b => b.classList.toggle('on', b.dataset.v === VAR));
  if (!om) {
    ['chW', 'chV'].forEach(id => $(id).innerHTML = '');
    $('lgW').innerHTML = ''; $('lgV').innerHTML = ''; $('ptTable').innerHTML = '';
    $('tipW').textContent = 'Not downloaded yet. Tap Download forecasts while you have service.'; $('tipV').textContent = '';
    $('ptNote').textContent = ''; return;
  }
  const m = mainModel(p.id), ms = om[m];
  const t0 = Math.floor(now() / 3600) * 3600, t1 = t0 + HOURS * 3600;
  const hours = []; for (let t = t0; t <= t1; t += 3600) hours.push(t);
  const nm = Object.keys(om);
  const band = hours.map(t => {
    const vs = nm.map(k => seriesAt(om[k], VAR, t)).filter(v => v != null);
    return [t, vs.length > 1 ? Math.min(...vs) : null, vs.length > 1 ? Math.max(...vs) : null];
  });
  const mainPts = hours.map(t => [t, seriesAt(ms, VAR, t)]);
  const nwsOk = nws && !nws.err;
  const nwsPts = nwsOk ? hours.map(t => [t, seriesAt(nws, VAR, t)]) : [];
  const series = [{ name: MNAME[m], color: C_MAIN, pts: mainPts, width: 2.5 }];
  if (nwsOk && nwsPts.some(x => x[1] != null)) series.push({ name: 'NWS', color: C_NWS, pts: nwsPts, dash: '6 4' });
  $('chTitle').textContent = (VAR === 'ws' ? 'Wind' : 'Gusts') + ', kt, next 3 days';
  const geo = lineChart($('chW'), t0, t1, series, band, 'kt');
  const lastT = ms && ms.t.length ? ms.t[ms.t.length - 1] : t0;
  $('lgW').innerHTML = '<span><span class="sw" style="background:' + C_MAIN + '"></span>' + esc(MNAME[m]) + '</span>'
    + (series.length > 1 ? '<span><span class="sw" style="background:' + C_NWS + '"></span>NWS point forecast (dashed)</span>' : '')
    + (nm.length > 1 ? '<span><span class="sw" style="background:var(--mute);opacity:.45;height:8px"></span>range of all ' + nm.length + ' models</span>' : '');
  attachHover($('chW'), geo, t => {
    const v = seriesAt(ms, VAR, t), g = seriesAt(ms, 'wg', t), w = seriesAt(ms, 'ws', t), d = seriesAt(ms, 'wd', t);
    const nv = nwsOk ? seriesAt(nws, VAR, t) : null, b = band.find(x => x[0] === t);
    let s = '<b>' + dayhm(t) + '</b>: ' + esc(MNAME[m]) + ' ' + (w == null ? '--' : Math.round(w)) + ' kt, gusts ' + (g == null ? '--' : Math.round(g)) + (d == null ? '' : ', from ' + card(d));
    if (nv != null) s += ' · NWS ' + Math.round(nv) + ' kt';
    if (b && b[1] != null) s += ' · models ' + Math.round(b[1]) + ' to ' + Math.round(b[2]);
    return { text: s, dots: [[v, C_MAIN], [nv, C_NWS]] };
  }, $('tipW'));
  $('tipW').innerHTML = lastT < t1 ? 'This model\'s forecast ends ' + dayhm(lastT) + '. Tap or drag on a chart to read any hour.' : 'Tap or drag on a chart to read any hour.';

  // Waves
  const wPts = hours.map(t => [t, seriesAt(wv, 'h', t)]);
  const nwPts = nwsOk ? hours.map(t => [t, seriesAt(nws, 'h', t)]) : [];
  const ws2 = [];
  if (wPts.some(x => x[1] != null)) ws2.push({ color: C_MAIN, pts: wPts });
  if (nwPts.some(x => x[1] != null)) ws2.push({ color: C_NWS, pts: nwPts, dash: '6 4' });
  if (ws2.length) {
    const g2 = lineChart($('chV'), t0, t1, ws2, [], 'ft');
    $('lgV').innerHTML = (wPts.some(x => x[1] != null) ? '<span><span class="sw" style="background:' + C_MAIN + '"></span>Wave model</span>' : '')
      + (nwPts.some(x => x[1] != null) ? '<span><span class="sw" style="background:' + C_NWS + '"></span>NWS (dashed)</span>' : '');
    attachHover($('chV'), g2, t => {
      const h = seriesAt(wv, 'h', t), pr = seriesAt(wv, 'p', t), nh = nwsOk ? seriesAt(nws, 'h', t) : null;
      return { text: '<b>' + dayhm(t) + '</b>: ' + (h == null ? '' : 'waves ' + h.toFixed(1) + ' ft' + (pr == null ? '' : ' at ' + Math.round(pr) + ' s')) + (nh == null ? '' : ' · NWS ' + nh.toFixed(1) + ' ft'),
               dots: [[h, C_MAIN], [nh, C_NWS]] };
    }, $('tipV'));
    $('tipV').textContent = '';
  } else { $('chV').innerHTML = ''; $('lgV').innerHTML = ''; $('tipV').textContent = 'No wave forecast for this spot. The wave models are coarse and leave out most of the sound\'s inside waters.'; }

  // Table
  let tb = '<table class="t"><tr><th>Time</th><th>Wind</th><th>Gust</th><th>From</th><th>NWS</th><th>Waves</th></tr>';
  for (let t = t0; t <= t1; t += 3 * 3600) {
    const w = seriesAt(ms, 'ws', t), g = seriesAt(ms, 'wg', t), d = seriesAt(ms, 'wd', t);
    const nw = nwsOk ? seriesAt(nws, 'ws', t) : null, nwg = nwsOk ? seriesAt(nws, 'wg', t) : null;
    const h = seriesAt(wv, 'h', t) != null ? seriesAt(wv, 'h', t) : (nwsOk ? seriesAt(nws, 'h', t) : null);
    tb += '<tr><td>' + dayhm(t) + '</td><td>' + (w == null ? '' : Math.round(w)) + '</td><td>' + (g == null ? '' : Math.round(g)) + '</td><td>' + card(d)
        + '</td><td>' + (nw == null ? '' : Math.round(nw) + (nwg ? ' G' + Math.round(nwg) : '')) + '</td><td>' + (h == null ? '' : h.toFixed(1)) + '</td></tr>';
  }
  $('ptTable').innerHTML = tb + '</table><div class="note">Wind and gusts in knots from ' + esc(MNAME[m]) + '. NWS is its point forecast, wind G gust. Waves in feet.</div>';
  const notes = [];
  if (B.fetched) notes.push('Downloaded ' + dayhm(B.fetched) + ' (' + ago(B.fetched) + ').');
  if (nws && nws.err) notes.push('NWS point forecast: ' + nws.err + '.');
  if (B.score && B.score.best && m === B.score.best) {
    const row = B.score.rows.find(r => r.model === m);
    if (row && row.bias != null && Math.abs(row.bias) >= 1)
      notes.push('Lately this model has read ' + Math.abs(row.bias) + ' kt ' + (row.bias > 0 ? 'light' : 'heavy') + ' compared with your Ecowitt.');
  }
  $('ptNote').textContent = notes.join(' ');
}

// ---------------------------------------------------------------- best model, zones, age
function renderBest() {
  const s = B.score;
  if (!s) { $('bestBox').innerHTML = '<div class="note">Not scored yet. Scoring runs with each Download and uses your Ecowitt readings from the last few days.</div>'; return; }
  let h = '';
  if (s.best) {
    const b = s.rows.find(r => r.model === s.best);
    h += '<div class="bestname">' + esc(MNAME[s.best]) + '</div><div class="note">Off by ' + b.err + ' kt on average, 1 to 3 days ahead, over ' + b.n + ' hours of your readings'
      + (s.from ? ' (' + mdate(s.from) + ' to ' + mdate(s.to) + ')' : '') + '. '
      + (b.bias != null && Math.abs(b.bias) >= 1 ? 'It has read ' + Math.abs(b.bias) + ' kt ' + (b.bias > 0 ? 'lighter' : 'heavier') + ' than you measured. ' : '')
      + 'Scored ' + ago(s.at) + '.</div>';
  } else h += '<div class="bestname">' + esc(MNAME[DEFAULT_MODEL]) + '</div><div class="note">' + esc(s.msg) + '</div>';
  if (s.rows.length) {
    h += '<table class="t"><tr><th>Model</th><th>Avg error</th><th>1 / 2 / 3 days</th><th>Gust</th><th>Bias</th><th>Hours</th></tr>';
    for (const r of s.rows) {
      if (r.fail) { h += '<tr><td>' + esc(MNAME[r.model]) + '</td><td colspan="5" style="text-align:left;white-space:normal;color:var(--mute)">No past forecasts: ' + esc(r.fail.slice(0, 80)) + '</td></tr>'; continue; }
      const f = v => v == null ? '--' : v;
      h += '<tr class="' + (r.model === s.best ? 'win' : '') + '"><td>' + esc(MNAME[r.model]) + '</td><td>' + f(r.err) + ' kt</td><td>' + r.mae.map(f).join(' / ')
        + '</td><td>' + f(r.gust) + '</td><td>' + (r.bias == null ? '--' : (r.bias > 0 ? '+' : '') + r.bias) + '</td><td>' + r.n + '</td></tr>';
    }
    h += '</table>';
  }
  h += '<div class="note">Error is the average difference in knots between the forecast wind and your hourly average, for forecasts made 1, 2 and 3 days ahead. '
    + 'Bias + means the model read lighter than you measured. Gust is the same for gusts. The pick weighs wind most and gusts half. '
    + 'Your readings are scaled from ' + s.height_m + ' m to the 10 m that forecasts use (x' + s.factor + ').'
    + (s.skipped_house ? ' Readings on the house Wi-Fi are left out.' : '')
    + (s.skipped_no_position ? ' ' + s.skipped_no_position + ' readings had no position and were left out (see Settings > Forecasts).' : '')
    + ' Readings from a sheltered cove run lighter than open water, so the pick fits where the boat has been.</div>';
  $('bestBox').innerHTML = h;
}

let ZSEL = null;
try { ZSEL = +localStorage.getItem('bwFcZone') || null; } catch (e) {}
function renderZones() {
  const z = B.zones;
  $('zList').value = B.zones_wanted.join(', ');
  if (!z) { $('zBtns').innerHTML = ''; $('zIssued').textContent = 'Not downloaded yet.'; $('zText').hidden = true; return; }
  const have = B.zones_wanted.filter(n => z.text[n]);
  if (!have.includes(ZSEL)) ZSEL = have[0] || null;
  $('zBtns').innerHTML = have.map(n => '<button data-z="' + n + '" class="' + (n === ZSEL ? 'on' : '') + '">' + n + '</button>').join('');
  $('zIssued').innerHTML = (ZSEL ? '<b>PKZ' + ZSEL + ' ' + esc(z.names[ZSEL] || '') + '</b><br>' : '') + 'Issued ' + (z.issued ? dayhm(z.issued) + ' (' + ago(z.issued) + ')' : 'time unknown')
    + (z.missing && z.missing.length ? '. Not in the forecast: ' + z.missing.join(', ') : '');
  $('zText').hidden = !ZSEL;
  $('zText').textContent = ZSEL ? z.text[ZSEL] : '';
}

function renderAge() {
  const t = B.fetched || (B.zones && B.zones.fetched);
  const el = $('age');
  if (!t) { el.className = 'age none'; el.textContent = 'Nothing downloaded yet'; return; }
  const old = now() - t > 12 * 3600;
  el.className = 'age' + (old ? ' old' : '');
  el.textContent = 'Downloaded ' + dayhm(t) + ', ' + ago(t);
  $('ageSub').textContent = old ? 'Over 12 hours old. The models update every 6 to 12 hours, so download again when you have service.'
    : 'Kept on the boat device: this shows with no service. Download again before you lose service to get the newest runs.';
}

let HERE = null;
function render() {
  renderAge(); renderBest(); renderPoints(); drawMap(); renderPoint(); renderZones(); renderImagery();
}

// ---------------------------------------------------------------- satellite imagery
// The boat device downloads the imagery itself; this page only asks it to and shows progress.
let IMG = { areas: [], job: { state: 'idle' }, sizes: [], tile_bytes: 15000, zooms: [14, 18] }, imgTimer = null;
async function loadImagery() {
  try {
    const r = await fetch('/img/areas', { cache: 'no-store' });
    if (!r.ok) return;
    IMG = await r.json(); $('imCard').hidden = false;
  } catch (e) { if (IMG.job.state !== 'running') return; }
  renderImagery(); drawMap();
  clearTimeout(imgTimer);
  if (IMG.job.state === 'running') imgTimer = setTimeout(loadImagery, 1500);
}
async function imgCmd(o) {
  try {
    const r = await fetch('/img/cmd', { method: 'POST', body: new URLSearchParams(o) });
    toast((await r.json()).msg);
  } catch (e) { toast('The boat device did not answer', true); }
  loadImagery();
}
function imgTiles(lat, nm) {   // tiles for a square nm across, close enough for an estimate
  let n = 0;
  for (let z = IMG.zooms[0]; z <= IMG.zooms[1]; z++) n += (nm / 60 / Math.cos(lat * Math.PI / 180) / 360 * 2 ** z + 1) ** 2;
  return Math.round(n);
}
const mb = b => b < 1e6 ? '<1 MB' : Math.round(b / 1e6) + ' MB';
function renderImagery() {
  if ($('imCard').hidden) return;
  const w = $('imWhere'), z = $('imSize'), was = w.value || SEL, sz = z.value || '2', job = IMG.job, run = job.state === 'running';
  w.innerHTML = B.points.map((p, i) => '<option value="' + p.id + '">' + (i + 1) + '. ' + esc(p.name) + '</option>').join('') + '<option value="boat">Boat position</option>';
  if ([...w.options].some(o => o.value === was)) w.value = was;
  z.innerHTML = IMG.sizes.map(s => '<option value="' + s + '">' + s + ' nm across</option>').join(''); z.value = sz;
  const n = imgTiles(60.5, +z.value);
  $('imEst').textContent = 'About ' + n.toLocaleString() + ' small pictures, roughly ' + mb(n * IMG.tile_bytes) + '. Uses that much data. Keep the phone in service until it finishes.';
  $('bImg').disabled = run; $('bImgStop').hidden = !run;
  $('imProg').innerHTML = run ? 'Saving ' + esc(job.name) + ': ' + Math.floor(100 * job.done / job.total) + '% (' + mb(job.bytes) + ')'
    : job.msg ? (job.state === 'error' ? '<span class="bad">' + esc(job.msg) + '</span>' : esc(job.msg)) : '';
  $('imList').innerHTML = IMG.areas.map(a => {
    const now_ = run && job.id === a.id;
    return '<div class="prow" style="margin:6px 0" data-id="' + a.id + '"><span style="flex:1">' + esc(a.name) + '<br><span class="note" style="margin:0">' + a.nm + ' nm across, '
      + (now_ ? 'saving' : a.complete ? mb(a.bytes) : 'not finished') + '</span></span>'
      + (a.complete || now_ ? '' : '<button data-act="finish"' + (run ? ' disabled' : '') + '>Finish</button>')
      + '<button data-act="delete" class="stop" aria-label="Remove ' + esc(a.name) + '"' + (run ? ' disabled' : '') + '>✕</button></div>';
  }).join('') || '<div class="note">No imagery saved yet.</div>';
  $('imCredit').textContent = IMG.credit + '. Non-commercial use. Not for navigation.';
}
async function saveImagery() {
  let p = B.points.find(x => x.id === $('imWhere').value);
  if (!p) {
    try { HERE = (await getJSON('/fc/obs?days=1', { timeout: 20000 })).here || HERE; } catch (e) {}
    if (!HERE) { toast('No recent GPS position on the boat device', true); return; }
    p = { name: 'Boat ' + mdate(now()), lat: HERE.lat, lon: HERE.lon };
  }
  imgCmd({ action: 'save', lat: p.lat, lon: p.lon, name: p.name, nm: $('imSize').value });
}

// ---------------------------------------------------------------- buttons
function wire() {
  $('bDl').onclick = download;
  $('bImg').onclick = saveImagery; $('bImgStop').onclick = () => imgCmd({ action: 'stop' });
  $('imSize').onchange = renderImagery;
  $('imList').onclick = ev => {
    const row = ev.target.closest('.prow'), act = ev.target.dataset.act; if (!row || !act) return;
    const a = IMG.areas.find(x => x.id === row.dataset.id);
    if (act === 'delete' && !confirm('Remove the saved imagery for ' + a.name + '?')) return;
    imgCmd({ action: act, id: a.id });
  };
  $('zIn').onclick = () => zoom(0.6); $('zOut').onclick = () => zoom(1.6);
  $('zSound').onclick = () => fitView('sound'); $('zGulf').onclick = () => fitView('gulf');
  $('bBoat').onclick = async () => {
    try { const o = await getJSON('/fc/obs?days=1', { timeout: 20000 }); HERE = o.here; } catch (e) {}
    if (!HERE) { toast('No recent GPS position on the boat device', true); return; }
    addPoint(HERE.lat, HERE.lon, 'Boat ' + mdate(now()));
  };
  $('plist').addEventListener('click', ev => {
    const row = ev.target.closest('.prow'); if (!row) return;
    const act = ev.target.dataset.act, id = row.dataset.id;
    if (act === 'show') select(id);
    if (act === 'del') {
      const p = B.points.find(x => x.id === id);
      if (!confirm('Remove ' + p.name + '?')) return;
      B.points = B.points.filter(x => x.id !== id);
      delete B.om[id]; delete B.nws[id]; delete B.waves[id];
      if (SEL === id) SEL = B.points.length ? B.points[0].id : null;
      keep(true); render();
    }
  });
  $('plist').addEventListener('change', ev => {
    const row = ev.target.closest('.prow'); if (!row || ev.target.tagName !== 'INPUT') return;
    const p = B.points.find(x => x.id === row.dataset.id);
    p.name = ev.target.value.trim().slice(0, 40) || p.name; keep(true); renderPoint(); drawMap();
  });
  $('mSel').onchange = () => { try { localStorage.setItem('bwFcModel', $('mSel').value); } catch (e) {} renderPoint(); };
  $('wgBtns').onclick = ev => { const b = ev.target.closest('button'); if (!b) return; VAR = b.dataset.v; renderPoint(); };
  $('zBtns').onclick = ev => { const b = ev.target.closest('button'); if (!b) return; ZSEL = +b.dataset.z; try { localStorage.setItem('bwFcZone', ZSEL); } catch (e) {} renderZones(); };
  $('bZones').onclick = () => {
    const z = [...new Set(($('zList').value.match(/\d{3}/g) || []).map(Number))];
    if (!z.length) { toast('Type zone numbers like 724, 725', true); return; }
    B.zones_wanted = z; keep(); renderZones();
  };
  let rt; window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => { drawMap(); renderPoint(); }, 150); });
}

(async function start() {
  wire(); mapInput();
  try { const v = JSON.parse(localStorage.getItem('bwFcView')); if (Array.isArray(v) && v.length === 4) VB = v; } catch (e) {}
  await load();
  if (!VB) fitView('sound');
  SEL = B.points.length ? B.points[0].id : null;
  render(); loadImagery();
  try { const o = await getJSON('/fc/obs?days=1', { timeout: 20000 }); HERE = o.here; drawMap(); } catch (e) {}
})();
