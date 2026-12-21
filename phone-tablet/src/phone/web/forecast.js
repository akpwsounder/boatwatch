// BoatWatch Forecasts tab.
// While there's service, the page downloads model forecasts (Open-Meteo), wave forecasts,
// NWS point forecasts and NWS marine zone forecasts straight from the internet, then sends
// them to the boat device (phone or BoatWatch Pi) to keep. With no service it shows what the
// device kept. The device answers /fc/data (what it kept), /fc/save (keep this) and
// /fc/obs (hourly Ecowitt readings, used with the stations to score the models).
'use strict';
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
  ['gem_global', 'GEM Global (Canada)'],
  ['ukmo_global_deterministic_10km', 'UK Met Office'],
];
const MNAME = Object.fromEntries(MODELS);
const DEFAULT_MODEL = 'ecmwf_ifs';
const DEFAULT_ZONES = [711, 712, 715, 716, 720, 721, 722, 723, 724, 725, 726];
const CWF_OFFICES = ['AER', 'ALU'];   // Coastal Waters Forecasts from Anchorage
const MAX_POINTS = 12;
const RANGES = [3, 5, 7];             // days to look ahead: 3 for a weekend, 5 or 7 for a longer trip
let RANGE = 3;                        // the one picked, remembered on each screen
try { const r = +localStorage.getItem('bwFcRange'); if (RANGES.includes(r)) RANGE = r; } catch (e) {}
const MIN_SCORE_HOURS = 24;           // hours of readings needed before a model is picked
const KMH_TO_KT = 1 / 1.852, M_TO_FT = 3.28084;
const C_MAIN = '#338ced', C_NWS = '#e76624';
let VAR = 'ws';        // ws (wind) or wg (gusts) on the wind chart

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
  b.zones = b.zones || null; b.score = b.score && b.score.v === 2 ? b.score : null; b.st_off = Array.isArray(b.st_off) ? b.st_off : DEFAULT_OFF.slice(); b.fetched = b.fetched || null;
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

    prog('Checking the models against buoys and weather stations...');
    try { B.score = await scoreModels(); good++; prog('  ' + B.score.stations.length + ' stations with wind readings'); }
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
    forecast_days: '8', timeformat: 'unixtime', timezone: 'GMT', models: model });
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
    forecast_days: '8', timeformat: 'unixtime', timezone: 'GMT' });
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
  const t = Object.keys(ws).map(Number).filter(x => x >= now() - 3600).sort((a, b) => a - b).slice(0, 170);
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
// Each model's forecasts from 1 to 7 days ahead (Open-Meteo keeps them) are compared with
// what buoys and weather stations measured over the last week (National Weather Service feed),
// and with the boat's own Ecowitt when it has enough hours. Only hours where every model had a
// forecast count, so no model gets an easier test than another.
// h: wind sensor height in meters where NDBC lists it (46061 and 46076 are taken as the same kind of
// buoy), used to scale readings to the forecasts' 10 m. null: not listed, readings used as they are.
const STATIONS = [
  { id: '46081', name: 'Western Sound buoy', lat: 60.802, lon: -148.283, h: 3.8 },
  { id: '46060', name: 'West Orca Bay buoy', lat: 60.571, lon: -146.795, h: 4.1 },
  { id: '46061', name: 'Seal Rocks buoy', lat: 60.231, lon: -146.840, h: 4 },
  { id: 'BLIA2', name: 'Bligh Reef Light', lat: 60.839, lon: -146.884, h: null },
  { id: '46076', name: 'Cape Cleare buoy', lat: 59.508, lon: -148.005, h: 4 },
  { id: 'MRKA2', name: 'Middle Rock Light, Valdez Narrows', lat: 61.08, lon: -146.65, h: null },
  { id: 'PILA2', name: 'Pilot Rock, Resurrection Bay', lat: 59.74, lon: -149.47, h: null },
  { id: 'MDXA2', name: 'Middleton Island', lat: 59.44, lon: -146.33, h: null },
];
const DEFAULT_OFF = ['MRKA2', 'PILA2', 'MDXA2'];   // local gap winds or outside the sound: tick them if they matter to a trip
const OBS_DAYS = 7;                   // about as far back as the NWS feed goes
const STRONG_KT = 15;
const LEADS = [1, 2, 3, 4, 5, 6, 7];
const heightFactor = h => h ? Math.log(10 / 0.0002) / Math.log(h / 0.0002) : 1;   // same as the phone uses for the Ecowitt

// Hourly wind at one station: [hour start, mean kt, top gust, how far into the hour the readings centered]
async function getStation(st) {
  const end = Math.floor(now() / 3600) * 3600, start = end - OBS_DAYS * 86400, k = heightFactor(st.h), hrs = {};
  const iso = t => new Date(t * 1000).toISOString().slice(0, 19) + 'Z';
  for (let a = start; a < end; a += 2.5 * 86400) {      // the feed gives at most 500 readings at a time
    const j = await nwsJSON(NWS + '/stations/' + st.id + '/observations?start=' + iso(a) + '&end=' + iso(Math.min(end, a + 2.5 * 86400)) + '&limit=500');
    for (const f of j.features || []) {
      const p = f.properties, v = p.windSpeed, t = Date.parse(p.timestamp) / 1000;
      if (!v || v.value == null || v.qualityControl === 'X' || t < start || t >= end) continue;
      const g = p.windGust && p.windGust.qualityControl !== 'X' ? p.windGust.value : null, hr = Math.floor(t / 3600) * 3600;
      const conv = unitConv({ uom: v.unitCode });
      (hrs[hr] = hrs[hr] || new Map()).set(t, [conv(v.value) * k, g == null ? null : conv(g) * k]);   // Map: the same reading twice counts once
    }
  }
  return Object.keys(hrs).map(Number).sort((a, b) => a - b).map(h => {
    const e = [...hrs[h]], gs = e.map(x => x[1][1]).filter(x => x != null);
    return [h, e.reduce((s, x) => s + x[1][0], 0) / e.length, gs.length ? Math.max(...gs) : null, e.reduce((s, x) => s + x[0] - h, 0) / e.length / 3600];
  });
}
async function getPast(model, sts, days) {
  const v = [];
  for (const L of LEADS) v.push('wind_speed_10m_previous_day' + L, 'wind_gusts_10m_previous_day' + L);
  const q = new URLSearchParams({
    latitude: sts.map(c => c.lat.toFixed(4)).join(','), longitude: sts.map(c => c.lon.toFixed(4)).join(','),
    hourly: v.join(','), wind_speed_unit: 'kn', past_days: String(Math.min(92, days + 1)), forecast_days: '1',
    timeformat: 'unixtime', timezone: 'GMT', models: model });
  const j = await getJSON(OM_PAST + '?' + q);
  return Array.isArray(j) ? j : [j];
}
// Errors for every model at one station. past: {model: hourly forecasts there}
// Returns {model: [day 1 ... day 7]}, each {n, e, b, g, sn, sb} or null: hours, average error, bias
// (+ = measured more than forecast), gust error, and the bias in hours that blew STRONG_KT or more.
function scoreStation(hours, past) {
  const out = {}; for (const m in past) out[m] = LEADS.map(() => null);
  for (const L of LEADS) {
    const F = {}, G = {};
    for (const m in past) {
      const h = past[m], s = h['wind_speed_10m_previous_day' + L], g = h['wind_gusts_10m_previous_day' + L], idx = {};
      if (!s) continue;
      h.time.forEach((t, i) => idx[t] = i);
      const f = hours.map(([t, , , frac]) => { const a = s[idx[t]], b = s[idx[t + 3600]]; return a == null || b == null ? null : a * (1 - frac) + b * frac; });
      if (f.filter(x => x != null).length < hours.length * 0.7) continue;     // no forecasts kept from this far ahead
      F[m] = f; G[m] = hours.map(([t]) => { const b = g && g[idx[t + 3600]]; return b == null ? null : b; });
    }
    const ms = Object.keys(F); if (!ms.length) continue;
    const use = hours.map((_, i) => i).filter(i => ms.every(m => F[m][i] != null));
    if (use.length < MIN_SCORE_HOURS) continue;
    const gm = ms.filter(m => G[m].filter(x => x != null).length >= hours.length * 0.7);
    const gu = use.filter(i => hours[i][2] != null && gm.every(m => G[m][i] != null));
    const st = use.filter(i => hours[i][1] >= STRONG_KT);
    const avg = (ix, fn) => ix.length ? ix.reduce((s, i) => s + fn(i), 0) / ix.length : null;
    for (const m of ms) out[m][L - 1] = {
      n: use.length, e: avg(use, i => Math.abs(hours[i][1] - F[m][i])), b: avg(use, i => hours[i][1] - F[m][i]),
      g: gm.includes(m) && gu.length >= MIN_SCORE_HOURS ? avg(gu, i => Math.abs(hours[i][2] - G[m][i])) : null,
      sn: st.length, sb: avg(st, i => hours[i][1] - F[m][i]) };
  }
  return out;
}
// The boat's own readings, as a station for the place it spent the most hours
async function boatStation() {
  const ob = await getJSON('/fc/obs', { timeout: 60000 }), g = {};
  for (const h of ob.hours || []) { const k = Math.round(h[1] * 10) + ',' + Math.round(h[2] * 5); (g[k] = g[k] || []).push(h); }
  const hs = Object.values(g).sort((a, b) => b.length - a.length)[0] || [];
  if (hs.length < MIN_SCORE_HOURS) return null;
  return { id: 'boat', name: 'Your Ecowitt', days: ob.days, lat: hs.reduce((s, h) => s + h[1], 0) / hs.length, lon: hs.reduce((s, h) => s + h[2], 0) / hs.length,
           hours: hs.map(h => [h[0], h[3], h[4], 0.5]) };
}
async function scoreModels() {
  const got = await pool(STATIONS.map(st => () => getStation(st))), miss = [], sts = [];
  got.forEach((h, i) => {
    if (h instanceof Error) miss.push({ id: STATIONS[i].id, name: STATIONS[i].name, why: h.message });
    else if (h.length < MIN_SCORE_HOURS) miss.push({ id: STATIONS[i].id, name: STATIONS[i].name, why: h.length ? 'only ' + h.length + ' hours of wind this week' : 'no wind readings this week' });
    else sts.push(Object.assign({ hours: h }, STATIONS[i]));
  });
  try { const b = await boatStation(); if (b) sts.push(b); } catch (e) {}
  if (!sts.length) throw new Error('no station had enough wind readings');
  const days = Math.max(OBS_DAYS, ...sts.map(s => s.days || 0));
  const res = await pool(MODELS.map(([m]) => () => getPast(m, sts, days))), fails = {};
  const stations = sts.map((st, k) => {
    const past = {};
    res.forEach((r, i) => { const m = MODELS[i][0]; if (r instanceof Error) fails[m] = r.message; else if (r[k] && r[k].hourly) past[m] = r[k].hourly; });
    return { id: st.id, name: st.name, lat: st.lat, lon: st.lon, n: st.hours.length, avg: r1(st.hours.reduce((s, h) => s + h[1], 0) / st.hours.length),
             max: Math.round(Math.max(...st.hours.map(h => h[1]))), m: scoreStation(st.hours, past) };
  });
  if (Object.keys(fails).length === MODELS.length) throw new Error('past forecasts did not download');
  return { v: 2, at: Math.round(now()), stations, miss, fails };
}
// Add up the ticked stations. Each counts the same. At each station a model's error is taken relative
// to the average model there, so a windy station doesn't drown out a calm one.
function summary(only) {
  const S = B.score, sts = S ? S.stations.filter(s => only ? s.id === only : !B.st_off.includes(s.id)) : [];
  const ds = LEADS.slice(0, RANGE).map(L => L - 1);      // only the days in the picked range count
  const mean = a => a.length ? a.reduce((s, x) => s + x, 0) / a.length : null;
  const rows = MODELS.map(([model]) => ({ model, day: ds.map(() => null), rel: ds.map(() => null) }));
  for (const L of ds) {
    const acc = {};
    for (const st of sts) {
      const c = MODELS.map(([m]) => [m, st.m[m] && st.m[m][L]]).filter(x => x[1]);
      const me = mean(c.map(x => x[1].e)), mg = mean(c.map(x => x[1].g).filter(x => x != null));
      for (const [m, x] of c) {
        const e = me ? x.e / me : 1;
        (acc[m] = acc[m] || []).push({ x, rel: (e + 0.5 * (x.g == null || !mg ? e : x.g / mg)) / 1.5 });
      }
    }
    for (const r of rows) if (acc[r.model]) { r.day[L] = mean(acc[r.model].map(a => a.x.e)); r.rel[L] = mean(acc[r.model].map(a => a.rel)); }
  }
  for (const r of rows) {
    const all = sts.flatMap(st => (st.m[r.model] || []).slice(0, RANGE).filter(Boolean)), have = r.rel.filter(x => x != null), sn = all.reduce((s, x) => s + x.sn, 0);
    r.days = have.length; r.score = mean(have); r.err = r1(mean(r.day.filter(x => x != null)));
    r.gust = r1(mean(all.map(x => x.g).filter(x => x != null))); r.bias = r1(mean(all.map(x => x.b)));
    r.strong = sn >= 6 ? r1(all.reduce((s, x) => s + (x.sb || 0) * x.sn, 0) / sn) : null;
  }
  const full = Math.max(0, ...rows.map(r => r.days));
  const need = Math.min(full, 6);     // ICON and UK Met Office keep 6 days of old forecasts, so 6 of 7 is enough
  const pick = f => rows.filter(r => f(r) != null).sort((a, b) => f(a) - f(b));
  const rank = pick(r => full && r.days >= need ? r.score : null);
  rows.sort((a, b) => (a.days < need) - (b.days < need) || (a.score == null) - (b.score == null) || (a.score || 0) - (b.score || 0));
  return { n: sts.length, full, rows, best: rank.length ? rank[0].model : null, err: rank.length ? rank[0].err : null,
           tie: rank.length > 1 && rank[1].score - rank[0].score < 0.05 ? rank[1].model : null,
           byDay: ds.map(L => pick(r => r.rel[L])[0] || null) };
}
const bestModel = () => summary().best;
function nearStation(p) {
  if (!B.score) return null;
  const d = B.score.stations.map(s => [Math.hypot((s.lat - p.lat) * 60, (s.lon - p.lon) * 60 * Math.cos(p.lat * Math.PI / 180)), s]).sort((a, b) => a[0] - b[0]);
  for (const [nm, s] of d) { const x = summary(s.id); if (x.best) return nm <= 40 ? { name: s.name, nm, best: x.best, err: x.err } : null; }
  return null;
}

// ---------------------------------------------------------------- the map (drawn by common.js)
PAGE.tap = (lat, lon, hit) => {
  if (hit) { select(hit.id); return; }
  const [x, y] = proj(lat, lon), px = VB[2] / $('mapbox').getBoundingClientRect().width;
  const st = allStations().map(s => { const [a, b] = proj(s.lat, s.lon); return [Math.hypot(a - x, b - y), s]; }).sort((a, b) => a[0] - b[0])[0];
  if (st && st[0] < px * 20) { showStation(st[1].id); return; }
  addPoint(lat, lon);
};
// The buoys and weather stations, plus the boat's own readings when it has enough
let STSEL = null;
const allStations = () => STATIONS.concat(((B.score && B.score.stations) || []).filter(s => s.id === 'boat'));
const stationData = id => ((B.score && B.score.stations) || []).find(s => s.id === id);
const stationMiss = id => ((B.score && B.score.miss) || []).find(s => s.id === id);
PAGE.extra = px => allStations().map(s => {
  const [x, y] = proj(s.lat, s.lon), r = px * (s.id === STSEL ? 11 : 8), use = !B.st_off.includes(s.id), none = !!stationMiss(s.id);
  return '<g class="stn' + (none ? ' none' : use ? ' use' : '') + '"><path d="M' + x + ' ' + (y - r) + 'L' + (x + r) + ' ' + y + 'L' + x + ' ' + (y + r) + 'L' + (x - r) + ' ' + y + 'Z" stroke-width="' + (px * 2) + '"/>'
    + (VB[2] < 160 ? '<text x="' + x + '" y="' + (y + px * 21) + '" text-anchor="middle" style="font-size:' + (px * 11) + 'px;stroke-width:' + (px * 3) + 'px">' + esc(s.name.split(',')[0]) + '</text>' : '') + '</g>';
}).join('');
const nmApart = (a, b) => Math.hypot((a.lat - b.lat) * 60, (a.lon - b.lon) * 60 * Math.cos(a.lat * Math.PI / 180));
function stationWords(id) {
  const d = stationData(id), m = stationMiss(id), s = allStations().find(x => x.id === id), p = B.points.find(x => x.id === SEL), x = d && summary(id);
  return (p ? Math.round(nmApart(s, p)) + ' nm from ' + p.name + '. ' : '')
    + (d ? d.n + ' hours this week, average ' + Math.round(d.avg) + ' kt, top ' + d.max + ' kt.' + (x.best ? ' Closest model here: ' + MNAME[x.best] + ', off by ' + x.err + ' kt.' : '')
      : m ? 'Not used: ' + m.why + '.' : 'Readings come with the next download.');
}
function showStation(id) { STSEL = id; renderStation(); drawMap(); }
function renderStation() {
  const s = allStations().find(x => x.id === STSEL), el = $('stInfo'); el.hidden = !s; if (!s) return;
  const use = !B.st_off.includes(s.id);
  el.innerHTML = '<b>' + esc(s.name) + '</b>' + (s.id === 'boat' ? '' : ' <span style="color:var(--mute)">' + s.id + '</span>') + '<br>' + esc(stationWords(s.id))
    + '<div class="row"><button data-s="toggle" class="' + (use ? 'on' : '') + '">' + (use ? 'Used for the model pick' : 'Not used. Tap to use it') + '</button><button data-s="close">Close</button></div>';
}
function useStation(id, use) { B.st_off = B.st_off.filter(x => x !== id); if (!use) B.st_off.push(id); keep(true); render(); }
function addPoint(lat, lon, name) {
  if (B.points.length >= MAX_POINTS) { toast('Up to ' + MAX_POINTS + ' points. Remove one first.', true); return; }
  let n = 1; while (B.points.some(p => p.name === 'Point ' + n)) n++;
  const p = { id: 'p' + Date.now().toString(36), name: name || 'Point ' + n, lat: Math.round(lat * 1e4) / 1e4, lon: Math.round(lon * 1e4) / 1e4, added: Math.round(now()) };
  B.points.push(p); SEL = p.id;
  keep(true); render();
  toast('Added ' + p.name + '. Tap Download to get its forecast.');
}
function select(id) { SEL = id; render(); $('ptCard').scrollIntoView({ behavior: 'smooth', block: 'start' }); }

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
    if (t1 - t0 > 80 * 3600 ? hr === 12 || (W > 700 && hr % 12 === 0) : hr % 6 === 0 && (W > 420 || hr % 12 === 0)) h += '<text x="' + X(t) + '" y="' + (T + ph + 14) + '" text-anchor="middle">' + (H24 ? String(hr).padStart(2, '0') : (hr % 12 || 12) + (hr < 12 ? 'a' : 'p')) + '</text>';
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
  const best = bestModel();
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
  const best = bestModel();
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
  const t0 = Math.floor(now() / 3600) * 3600, t1 = t0 + RANGE * 86400;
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
  $('chTitle').textContent = (VAR === 'ws' ? 'Wind' : 'Gusts') + ', kt, next ' + RANGE + ' days';
  const geo = lineChart($('chW'), t0, t1, series, band, 'kt');
  const lastT = ms ? Math.max(t0, ...ms.t.filter((t, i) => ms.ws[i] != null)) : t0;   // some models stop after 2 days
  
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
  const every = RANGE > 3 ? 6 : 3; $('ptTabTitle').textContent = 'Table, every ' + every + ' hours';
  for (let t = t0; t <= t1; t += every * 3600) {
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
  const near = nearStation(p);
  if (near) notes.push('Nearest station: ' + near.name + ', ' + Math.round(near.nm) + ' nm. Closest model there lately: ' + MNAME[near.best] + ', off by ' + near.err + ' kt.');
  const row = summary().rows.find(r => r.model === m);
  if (row && row.bias != null && Math.abs(row.bias) >= 1)
    notes.push('Lately this model has read ' + Math.abs(row.bias) + ' kt ' + (row.bias > 0 ? 'light' : 'heavy') + ' at the stations.');
  $('ptNote').textContent = notes.join(' ');
}

// ---------------------------------------------------------------- best model, zones, age
function renderBest() {
  $('bestTitle').textContent = 'Model for the next ' + RANGE + ' days';
  document.querySelectorAll('[data-range]').forEach(b => b.classList.toggle('on', +b.dataset.range === RANGE));
  const S = B.score;
  if (!S) { $('bestBox').innerHTML = '<div class="note">Not checked yet. Tap Download forecasts: it compares every model with the buoys and weather stations over the last 7 days.</div>'; return; }
  const s = summary(), f = v => v == null ? '--' : v.toFixed(1);
  let cur = 'auto'; try { cur = localStorage.getItem('bwFcModel') || 'auto'; } catch (e) {}
  let h = s.full < Math.min(RANGE, 6) ? '<div class="note"><b>Only ' + s.full + ' days ahead have been checked.</b> Tap Download forecasts to compare the models ' + RANGE + ' days ahead.</div>' : '';
  if (s.best) {
    h += '<div class="bestname">' + esc(MNAME[s.best]) + '</div><div class="note">Closest to ' + s.n + ' station' + (s.n > 1 ? 's' : '') + ' over the last 7 days, off by ' + s.err + ' kt on average.'
      + (s.tie ? ' ' + esc(MNAME[s.tie]) + ' is nearly as good.' : '') + ' Checked ' + ago(S.at) + '.</div><div class="days">'
      + s.byDay.map((r, i) => '<div><span>' + (i + 1) + (i ? ' days' : ' day') + ' ahead</span><b>' + (r ? esc(MNAME[r.model]) : '--') + '</b><span>' + (r ? 'off by ' + f(r.day[i]) + ' kt' : '') + '</span></div>').join('') + '</div>';
    h += '<div class="scroll"><table class="t"><tr><th>Tap to use</th><th>Bias</th><th>' + STRONG_KT + '+ kt</th>' + s.byDay.map((_, i) => '<th>' + (i + 1) + (i ? ' days' : ' day') + '</th>').join('') + '<th>Gust</th></tr>';
    const sg = v => v == null ? '--' : (v > 0 ? '+' : '') + v;
    for (const r of s.rows) {
      const nm = '<button class="use' + (cur === r.model ? ' on' : '') + '" data-use="' + r.model + '">' + esc(MNAME[r.model]) + '</button>';
      if (S.fails[r.model] || !r.days) { h += '<tr><td>' + nm + '</td><td colspan="' + (RANGE + 3) + '" style="text-align:left;white-space:normal;color:var(--mute)">No past forecasts' + (S.fails[r.model] ? ': ' + esc(S.fails[r.model].slice(0, 60)) : ' to check') + '</td></tr>'; continue; }
      h += '<tr class="' + (r.model === s.best ? 'win' : '') + '"><td>' + nm + '</td><td>' + sg(r.bias) + '</td><td>' + sg(r.strong) + '</td>' + r.day.map(d => '<td>' + f(d) + '</td>').join('') + '<td>' + f(r.gust) + '</td></tr>';
    }
    h += '</table></div>' + (cur !== 'auto' ? '<div class="row" style="margin-top:8px"><button data-use="auto">Go back to the best model</button></div>' : '');
  } else h += '<div class="note">Tick at least one station below. Using ' + esc(MNAME[DEFAULT_MODEL]) + ' until then.</div>';
  h += '<h2 style="margin-top:14px">Stations used</h2>';
  for (const st of allStations()) {
    const none = !!stationMiss(st.id);
    h += '<div class="st"><input type="checkbox" id="st' + st.id + '" data-st="' + st.id + '"' + (B.st_off.includes(st.id) ? '' : ' checked') + '><label for="st' + st.id + '"' + (none ? ' style="color:var(--mute)"' : '') + '>' + esc(st.name)
      + '<br><span class="note" style="margin:0">' + esc(stationWords(st.id)) + '</span></label><button data-at="' + st.id + '">Map</button></div>';
  }
  h += '<details><summary style="min-height:44px;line-height:44px;cursor:pointer;color:var(--mute)">What the numbers mean</summary><div class="note"><p><b>1 day, 2 days and so on:</b> how many knots the forecast was off, on average, when it was made that far ahead. Lower is better. It counts misses both ways, so it tells you the size of the miss, not the direction.</p>'
    + '<p><b>Gust:</b> the same, for gusts.</p>'
    + '<p><b>Bias:</b> the direction of the miss. <b>+3 means it blew 3 kt harder than forecast</b>, so expect more than the chart shows. −3 means it blew 3 kt less. Near 0 means the misses went both ways and evened out, not that the model was right.</p>'
    + '<p><b>' + STRONG_KT + '+ kt:</b> the bias for only the hours that really blew ' + STRONG_KT + ' kt or more. <b>+6 means that when it blew, it blew 6 kt harder than forecast.</b> Most models are + here, partly because these are the hours they missed. So don\'t add 6 to every forecast: read it as how badly this model can miss a blow, and leave that much room in a go or no-go. A model closer to 0 warns you better. -- means it hardly blew that hard this week.</p>'
    + '<p>Longer ranges are less sure. If a model is off by 6 kt at 6 days, a 10 kt forecast that far out could easily be 4 or 16. Use it to see a trend, then download again as the day gets closer.</p>'
    + '<p>The pick weighs wind most and gusts half, over the days you picked above. A model that doesn\'t look that far ahead can only win the days it has: RRFS and GEM Regional stop at about 2 days. ICON and UK Met Office have 6 of the 7 days, which is enough to be picked. '
    + 'Buoy readings are scaled from about 4 m to the 10 m that forecasts use; the lights and Middleton Island are used as reported. '
    + 'One week is a short test, and a model that did well in this weather may not in the next, so also look at how far apart the models are on the chart.</p></div></details>';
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

function render() {
  renderAge(); renderBest(); renderPoints(); renderStation(); drawMap(); renderPoint(); renderZones();
}

// ---------------------------------------------------------------- buttons
function wire() {
  document.querySelectorAll('[data-range]').forEach(b => b.onclick = () => {
    RANGE = +b.dataset.range; try { localStorage.setItem('bwFcRange', RANGE); } catch (e) {}
    render();
  });
  $('bDl').onclick = download;
  $('bestBox').addEventListener('click', ev => {
    const at = ev.target.dataset.at;
    if (at) { const s = allStations().find(x => x.id === at); goTo([s.lat - 0.2, s.lon - 0.4, s.lat + 0.2, s.lon + 0.4]); showStation(at); $('mapbox').scrollIntoView({ behavior: 'smooth', block: 'center' }); return; }
    const m = ev.target.dataset.use; if (!m) return;
    try { localStorage.setItem('bwFcModel', m); } catch (e) {}
    render(); toast(m === 'auto' ? 'Charts use the best model' : 'Charts now use ' + MNAME[m]);
  });
  $('bestBox').addEventListener('change', ev => { const id = ev.target.dataset.st; if (id) useStation(id, ev.target.checked); });
  $('stInfo').onclick = ev => {
    const a = ev.target.dataset.s;
    if (a === 'close') { STSEL = null; renderStation(); drawMap(); }
    if (a === 'toggle') useStation(STSEL, B.st_off.includes(STSEL));
  };
  $('zGulf').onclick = () => fitView('gulf');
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
  await load();
  if (!VB) fitView('sound');
  SEL = B.points.length ? B.points[0].id : null;
  render(); BWImagery.load().then(i => { if (i.job) IMG = i; drawMap(); });
  try { const o = await getJSON('/fc/obs?days=1', { timeout: 20000 }); HERE = o.here; drawMap(); } catch (e) {}
})();
