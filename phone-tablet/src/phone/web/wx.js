// BoatWatch weather downloads and model scoring, shared by the Forecasts and Route tabs.
// Everything comes straight from the internet to this page: model and wave forecasts (Open-Meteo),
// NWS point and marine zone forecasts, and station readings to score the models.
'use strict';
const OM = 'https://api.open-meteo.com/v1/forecast';
const OM_MARINE = 'https://marine-api.open-meteo.com/v1/marine';
const OM_PAST = 'https://previous-runs-api.open-meteo.com/v1/forecast';
const NWS = 'https://api.weather.gov';
const SEA = 'sea';   // use the models' nearest square over water. Their default prefers land, which can be a mountainside here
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
const nwsJSON = url => getJSON(url, { headers: { Accept: 'application/geo+json' } });

// A few downloads at a time
async function pool(tasks, n = 3) {
  const out = new Array(tasks.length); let i = 0;
  async function run() { while (i < tasks.length) { const k = i++; try { out[k] = await tasks[k](); } catch (e) { out[k] = e; } } }
  await Promise.all(Array.from({ length: Math.min(n, tasks.length) }, run));
  return out;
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
    forecast_days: '8', timeformat: 'unixtime', timezone: 'GMT', models: model, cell_selection: SEA });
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
// The outlines of the marine zones, so a route can tell which ones it goes through
// One request per zone: NWS leaves the outlines out of its list of zones. Returns the shapes and the zones that failed.
async function getZoneShapes(zs) {
  const got = await pool(zs.map(z => () => getJSON(NWS + '/zones/forecast/PKZ' + z, { headers: { Accept: 'application/geo+json' }, timeout: 60000 }))), z = {}, missing = [];
  got.forEach((f, i) => {
    const g = f instanceof Error ? null : f && f.geometry;
    const polys = !g ? [] : g.type === 'Polygon' ? [g.coordinates] : g.type === 'MultiPolygon' ? g.coordinates : (g.geometries || []).flatMap(x => x.type === 'Polygon' ? [x.coordinates] : x.coordinates || []);
    if (!polys.length) { missing.push(zs[i]); return; }
    z[zs[i]] = polys.flat().map(r => r.map(p => [Math.round(p[0] * 500) / 500, Math.round(p[1] * 500) / 500]).filter((p, i, a) => !i || p[0] !== a[i - 1][0] || p[1] !== a[i - 1][1])).filter(r => r.length > 3);
  });
  if (missing.length === zs.length) throw new Error('no zone outlines');
  return { z, missing };
}
function inRings(lat, lon, rings) {
  let hit = false;
  for (const r of rings) for (let i = 0, k = r.length - 1; i < r.length; k = i++) if ((r[i][1] > lat) !== (r[k][1] > lat) && lon < (r[k][0] - r[i][0]) * (lat - r[i][1]) / (r[k][1] - r[i][1]) + r[i][0]) hit = !hit;
  return hit;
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
    timeformat: 'unixtime', timezone: 'GMT', models: model, cell_selection: SEA });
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

