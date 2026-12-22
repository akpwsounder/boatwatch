// BoatWatch Forecasts tab.
// While there's service, the page downloads model forecasts (Open-Meteo), wave forecasts,
// NWS point forecasts and NWS marine zone forecasts straight from the internet, then sends
// them to the boat device (phone or BoatWatch Pi) to keep. With no service it shows what the
// device kept. The device answers /fc/data (what it kept), /fc/save (keep this) and
// /fc/obs (hourly Ecowitt readings, used with the stations to score the models).
'use strict';
let VAR = 'ws';        // ws (wind) or wg (gusts) on the wind chart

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
// The route from the Route tab, drawn under the points. Read again whenever this page comes back into view.
let ROUTE = { stops: [], route: null }, routeText = '';
async function loadRoute() {
  try {
    const d = await getJSON('/rt/data', { timeout: 15000 }), t = JSON.stringify([d.stops, d.route, d.dep, d.kt]);
    if (t === routeText) return;
    routeText = t; ROUTE = { stops: Array.isArray(d.stops) ? d.stops : [], route: d.route && d.route.pts && d.route.pts.length > 1 ? d.route : null, dep: d.dep, kt: d.kt };
  } catch (e) { return; }
  renderRoute(); drawMap();
}
const stopName = i => /^Point \d+$/.test(ROUTE.stops[i].name) ? (i === 0 ? 'Route start' : i === ROUTE.stops.length - 1 ? 'Route end' : 'Route stop ' + i) : ROUTE.stops[i].name;
PAGE.under = px => {
  const S = ROUTE.stops; if (S.length < 2) return '';
  const right = x => x > VB[0] + VB[2] * 0.65;       // near the right edge: name on the left
  let h = routeBase(ROUTE.route, S, px); if (ROUTE.route) h += line(ROUTE.route.pts, '#e8eef5', 3, px);
  S.forEach((s, i) => { const [x, y] = proj(s.lat, s.lon); h += '<circle cx="' + x + '" cy="' + y + '" r="' + px * 6 + '" fill="#0b1118" stroke="#e8eef5" stroke-width="' + px * 2.5 + '"/>' + (B.points.some(p => apart([p.lat, p.lon], [s.lat, s.lon]) < px * 14) ? '' : '<text class="rlab" x="' + (x + px * (right(x) ? -10 : 10)) + '" y="' + (y + px * 4) + '" text-anchor="' + (right(x) ? 'end' : 'start') + '" style="font-size:' + px * 12 + 'px;stroke-width:' + px * 3 + 'px">' + esc(stopName(i)) + '</text>'); });
  return h;
};
function renderRoute() {
  const S = ROUTE.stops, R = ROUTE.route; $('rtBox').hidden = S.length < 2; if (S.length < 2) return;
  const red = R && (R.checks || []).some(m => RED.includes(m.kind));
  $('rtNote').innerHTML = '<b>Route:</b> ' + esc(stopName(0)) + ' to ' + esc(stopName(S.length - 1)) + (R ? ', ' + Math.round(R.nm) + ' nm' : ', not worked out yet') + (R && ROUTE.kt > 0 && ROUTE.dep > now() ? '. Leave ' + dayhm(ROUTE.dep) + ' at ' + ROUTE.kt + ' kt' : '') + '. ' + (red ? '<b style="color:var(--alarm)">Red stretches cross land, shallow or uncharted water.</b> ' : '') + 'Change it on the <a href="/route" style="color:#7cc4ff">Route</a> tab.';
}
function addStops() {        // forecast points at the route's stops, so this tab's charts cover it too
  const want = ROUTE.stops.map((s, i) => ({ s, name: stopName(i) })).filter(o => !B.points.some(p => apart([p.lat, p.lon], [o.s.lat, o.s.lon]) < 0.3)), room = MAX_POINTS - B.points.length;
  if (!want.length) { toast('Every route stop already has a point'); return; }
  if (!room) { toast('Up to ' + MAX_POINTS + ' points. Remove one first.', true); return; }
  const add = want.slice(0, room).map((o, i) => ({ id: 'p' + Date.now().toString(36) + i, name: o.name, lat: Math.round(o.s.lat * 1e4) / 1e4, lon: Math.round(o.s.lon * 1e4) / 1e4, added: Math.round(now()) }));
  B.points.push(...add); SEL = add[0].id; keep(true); render();
  toast('Added ' + add.length + ' point' + (add.length > 1 ? 's' : '') + (want.length > room ? ' (no room for the rest)' : '') + '. Tap Download to get the forecast.');
}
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
  $('bRtFit').onclick = () => { const p = ROUTE.route ? ROUTE.route.pts : ROUTE.stops.map(s => [s.lat, s.lon]), la = p.map(q => q[0]), lo = p.map(q => q[1]); goTo([Math.min(...la) - 0.03, Math.min(...lo) - 0.06, Math.max(...la) + 0.03, Math.max(...lo) + 0.06]); };
  $('bRtAdd').onclick = addStops;
  document.addEventListener('visibilitychange', () => { if (!document.hidden) loadRoute(); }); window.addEventListener('pageshow', ev => { if (ev.persisted) loadRoute(); });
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
  render(); loadRoute(); BWImagery.load().then(i => { if (i.job) IMG = i; drawMap(); });
  try { const o = await getJSON('/fc/obs?days=1', { timeout: 20000 }); HERE = o.here; drawMap(); } catch (e) {}
})();
