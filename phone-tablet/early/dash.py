import http.server, json, os, glob, csv, time, sys
sys.path.insert(0, os.path.expanduser("~"))
import boatlog

PORT = 8081
HOURS = 12   # how much history the dashboard shows

def read_rows(kind, cols, newest_only=False, since=None):
    cutoff = since if since is not None else time.time() - HOURS * 3600
    rows = []
    files = [p for p in glob.glob(os.path.join(boatlog._dir(), kind + "_*.csv"))
             if os.path.getmtime(p) >= cutoff]
    if newest_only and files:
        files = [max(files, key=os.path.getmtime)]
    for p in files:
        try:
            with open(p, newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        t = int(r["unix"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    if t < cutoff:
                        continue
                    row = [t]
                    for c in cols:
                        v = r.get(c)
                        try:
                            row.append(float(v))
                        except (TypeError, ValueError):
                            row.append(None)
                    rows.append(row)
        except OSError:
            pass
    rows.sort(key=lambda x: x[0])
    return rows

def data():
    # Show only the current anchoring: the newest anchor log (one per Anchor-Set),
    # and wind from the time that anchor was set. With no anchor log, the last HOURS of wind.
    anchor = read_rows("anchor", ["lat", "lon", "accuracy_ft", "dist_ft",
                                  "anchor_lat", "anchor_lon", "radius_ft"], newest_only=True)
    since = anchor[0][0] if anchor else None
    return {
        "now": int(time.time()),
        "wind": read_rows("wind", ["wind_kt", "gust_kt", "wind_dir"], since=since),
        "anchor": anchor,
    }

PAGE = r'''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Boat Watch</title>
<style>
:root{color-scheme:dark;--bg:#0b1118;--panel:#121a24;--ink:#e8eef5;--mute:#93a3b5;--grid:#243345;--alarm:#ff6b5a;--gust:#338ced;--wind:#00a888;--hov:#f2c94c}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.4 system-ui,-apple-system,sans-serif}
header{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;padding:12px}
.tile{background:var(--panel);border-radius:10px;padding:10px 12px}
.tile b{display:block;font-size:clamp(22px,6vw,30px);font-weight:600;line-height:1.15;white-space:nowrap}
.tile span{color:var(--mute);font-size:13px}
.warn,.warn b{color:var(--alarm)}
main{padding:0 12px 16px;display:grid;gap:12px}
@media(min-width:900px){main{grid-template-columns:minmax(0,1.15fr) minmax(0,1fr)}}
.card{background:var(--panel);border-radius:10px;padding:10px}
h2{font-size:14px;font-weight:600;margin:2px 4px 8px;color:var(--mute)}
.plot{position:relative;aspect-ratio:1;width:100%;max-height:80vh}
.ts{position:relative;height:170px;margin-bottom:10px;touch-action:pan-y}
svg.f{position:absolute;inset:0;width:100%;height:100%}
svg text{fill:var(--mute);font-size:11px}
.legend{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--mute);margin:6px 4px 0;flex-wrap:wrap}
.ramp{height:8px;width:120px;border-radius:4px}
.sw{display:inline-block;width:16px;height:3px;border-radius:2px;vertical-align:middle;margin-right:4px}
#readout{font-size:13px;margin:8px 4px 0;min-height:1.4em;color:var(--ink)}
</style></head><body>
<header>
 <div class="tile" id="kW"><span>Wind / gust</span><b id="tWind">--</b><span id="tDir">waiting for station</span></div>
 <div class="tile" id="kD"><span>From anchor</span><b id="tDist">--</b><span id="tRad">waiting for GPS</span></div>
 <div class="tile"><span>Max gust</span><b id="tMaxG">--</b><span id="tMaxGt"></span></div>
 <div class="tile"><span>Farthest swing</span><b id="tMaxD">--</b><span id="tMaxDt"></span></div>
 <div class="tile" id="kA"><span>Last update</span><b id="tAge">--</b><span id="tAgeSub"></span></div>
</header>
<main>
 <section class="card"><h2>Swing track, colored by gust, north up</h2>
  <div class="plot"><svg class="f" id="plot"></svg></div>
  <div class="legend"><span>Gust 0</span><div class="ramp" id="ramp"></div><span>25+ kt</span><span><span class="sw" style="background:var(--alarm)"></span>alarm radius</span></div>
  <div id="readout">Tap or drag on a chart to see any moment of the night.</div>
 </section>
 <section class="card">
  <h2>Wind and gust, kt</h2><div class="ts"><svg class="f" id="tsW"></svg></div>
  <div class="legend" style="margin-top:-4px;margin-bottom:12px"><span><span class="sw" style="background:var(--gust)"></span>gust</span><span><span class="sw" style="background:var(--wind)"></span>sustained</span></div>
  <h2>Distance from anchor, ft</h2><div class="ts"><svg class="f" id="tsD"></svg></div>
 </section>
</main>
<script>
{
const $ = id => document.getElementById(id);
const RAMP = ['#1b64be','#257de0','#338ced','#519ced','#84b9f3','#b6d5f8','#e6f1fe'];
const GMAX = 25, FTDEG = 364320, GAP = 300;
let D = {wind: [], anchor: [], now: 0}, hoverT = null, fetchedAt = Date.now();
const S = {};
$('ramp').style.background = 'linear-gradient(90deg,' + RAMP.join(',') + ')';
const pad = n => String(n).padStart(2, '0');
const hm = t => { const d = new Date(t * 1000); return pad(d.getHours()) + ':' + pad(d.getMinutes()); };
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
function trueDir(w) {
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

function drawPlot() {
  const s = $('plot'), W = s.clientWidth, H = s.clientHeight;
  if (!W) return;
  const A = D.anchor;
  if (!A.length) { S.plot = null; s.innerHTML = `<text x="${W/2}" y="${H/2}" text-anchor="middle">Waiting for anchor alarm data</text>`; return; }
  const last = A[A.length - 1], alat = last[5], alon = last[6], rad = last[7] || 0;
  const k = Math.cos(alat * Math.PI / 180) * FTDEG;
  const xy = r => [(r[2] - alon) * k, (r[1] - alat) * FTDEG];
  let ext = Math.max(rad * 1.15, 50);
  for (const r of A) { const p = xy(r); ext = Math.max(ext, Math.hypot(p[0], p[1]) * 1.08); }
  const cx = W / 2, cy = H / 2, sc = (Math.min(W, H) / 2 - 16) / ext;
  const X = x => (cx + x * sc).toFixed(1), Y = y => (cy - y * sc).toFixed(1);
  let h = `<line x1="${cx}" y1="${cy - ext*sc}" x2="${cx}" y2="${cy + ext*sc}" stroke="var(--grid)"/><line x1="${cx - ext*sc}" y1="${cy}" x2="${cx + ext*sc}" y2="${cy}" stroke="var(--grid)"/>`;
  const step = niceStep(ext / 3);
  for (let r = step; r <= ext; r += step)
    h += `<circle cx="${cx}" cy="${cy}" r="${(r*sc).toFixed(1)}" fill="none" stroke="var(--grid)"/><text x="${cx + 4}" y="${(cy - r*sc - 4).toFixed(1)}">${Math.round(r)} ft</text>`;
  h += `<text x="${cx}" y="10" text-anchor="middle" style="fill:var(--ink)">N</text>`;
  if (rad) h += `<circle cx="${cx}" cy="${cy}" r="${(rad*sc).toFixed(1)}" fill="none" stroke="var(--alarm)" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  for (let i = 1; i < A.length; i++) {
    if (A[i][0] - A[i-1][0] > GAP) continue;
    const a = xy(A[i-1]), b = xy(A[i]), w = nearest(D.wind, A[i][0], 120);
    h += `<line x1="${X(a[0])}" y1="${Y(a[1])}" x2="${X(b[0])}" y2="${Y(b[1])}" stroke="${col(w && w[2])}" stroke-width="2" stroke-linecap="round"/>`;
  }
  h += `<circle cx="${cx}" cy="${cy}" r="5" fill="var(--ink)"/><text x="${cx}" y="${cy + 18}" text-anchor="middle">anchor</text>`;
  const c = xy(last);
  h += `<circle cx="${X(c[0])}" cy="${Y(c[1])}" r="7" fill="var(--ink)" stroke="var(--bg)" stroke-width="2"/>`;
  const td = trueDir(D.wind[D.wind.length - 1]);
  if (td != null) {
    const ax = W - 34, ay = 40;
    h += `<g transform="translate(${ax},${ay}) rotate(${td + 180})"><line y1="18" y2="-12" stroke="var(--ink)" stroke-width="2"/><path d="M0,-20 L-6,-9 L6,-9Z" fill="var(--ink)"/></g><text x="${ax}" y="${ay + 36}" text-anchor="middle">wind (est.)</text>`;
  }
  h += `<g id="pHov"></g>`;
  s.innerHTML = h;
  S.plot = {X, Y, xy};
}

function drawTS(id, series, hline) {
  const s = $(id), W = s.clientWidth, H = s.clientHeight;
  if (!W) return;
  const L = 36, R = 8, T = 8, B = 20;
  let t0 = Infinity, t1 = -Infinity, ymax = 1;
  for (const se of series) for (const r of se.rows) {
    t0 = Math.min(t0, r[0]); t1 = Math.max(t1, r[0]);
    if (r[se.i] != null) ymax = Math.max(ymax, r[se.i]);
  }
  if (!isFinite(t0)) { S[id] = null; s.innerHTML = `<text x="${W/2}" y="${H/2}" text-anchor="middle">No data yet</text>`; return; }
  if (hline) ymax = Math.max(ymax, hline);
  const ys = niceStep(ymax * 1.1 / 4); ymax = Math.ceil(ymax * 1.1 / ys) * ys;
  const X = t => L + (t - t0) / ((t1 - t0) || 1) * (W - L - R), Y = v => T + (1 - v / ymax) * (H - T - B);
  let h = '';
  for (let v = 0; v <= ymax + 1e-9; v += ys)
    h += `<line x1="${L}" x2="${W - R}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--grid)"/><text x="${L - 6}" y="${(Y(v) + 4).toFixed(1)}" text-anchor="end">${Math.round(v)}</text>`;
  const span = t1 - t0, n = W < 420 ? 3 : 5;
  for (let j = 0; j <= n; j++) { const t = t0 + span * j / n; h += `<text x="${X(t).toFixed(1)}" y="${H - 4}" text-anchor="${j == 0 ? 'start' : j == n ? 'end' : 'middle'}">${hm(t)}</text>`; }
  if (hline) h += `<line x1="${L}" x2="${W - R}" y1="${Y(hline).toFixed(1)}" y2="${Y(hline).toFixed(1)}" stroke="var(--alarm)" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  for (const se of series) {
    let d = '', prev = null;
    for (const r of se.rows) {
      if (r[se.i] == null) { prev = null; continue; }
      d += (prev == null || r[0] - prev > GAP ? 'M' : 'L') + X(r[0]).toFixed(1) + ',' + Y(r[se.i]).toFixed(1);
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
    if (a && S.plot) { const p = S.plot.xy(a); ph.innerHTML = `<circle cx="${S.plot.X(p[0])}" cy="${S.plot.Y(p[1])}" r="9" fill="none" stroke="var(--hov)" stroke-width="2.5"/>`; }
    else ph.innerHTML = '';
  }
  for (const id of ['tsW', 'tsD']) {
    const st = S[id], g = $(id).querySelector('.hov');
    if (!st || !g) continue;
    if (t == null) { g.innerHTML = ''; continue; }
    let h = `<line x1="${st.X(t).toFixed(1)}" x2="${st.X(t).toFixed(1)}" y1="0" y2="${$(id).clientHeight - 20}" stroke="var(--hov)" stroke-width="1"/>`;
    for (const se of st.series) {
      const r = nearest(se.rows, t, 120);
      if (r && r[se.i] != null) h += `<circle cx="${st.X(r[0]).toFixed(1)}" cy="${st.Y(r[se.i]).toFixed(1)}" r="4" fill="${se.c}" stroke="var(--panel)" stroke-width="2"/>`;
    }
    g.innerHTML = h;
  }
  const ro = $('readout');
  if (t == null) { ro.textContent = 'Tap or drag on a chart to see any moment of the night.'; return; }
  let txt = hm(t) + '  ';
  if (w) { const td = trueDir(w); txt += `wind ${r0(w[1])} kt, gust ${r0(w[2])} kt` + (td != null ? ` from ${compass(td)} (est.)` : w[3] != null ? `, ${relText(w[3])}` : '') + '.  '; }
  if (a) txt += `${r0(a[4])} ft from anchor.`;
  ro.textContent = txt;
}

function tiles() {
  const lw = D.wind[D.wind.length - 1], la = D.anchor[D.anchor.length - 1];
  if (lw) {
    $('tWind').textContent = `${r0(lw[1])} / ${r0(lw[2])} kt`;
    const td = trueDir(lw);
    $('tDir').textContent = lw[3] == null ? '' : td != null
      ? `from ${compass(td)} (est. ${Math.round(td)}°), ${relText(lw[3])}`
      : relText(lw[3]) + ' (true direction needs swing)';
    let m = null; for (const r of D.wind) if (r[2] != null && (!m || r[2] > m[2])) m = r;
    if (m) { $('tMaxG').textContent = `${r0(m[2])} kt`; $('tMaxGt').textContent = 'at ' + hm(m[0]); }
  }
  if (la) {
    $('tDist').textContent = `${r0(la[4])} ft`;
    $('tRad').textContent = `limit ${r0(la[7])} ft, GPS +/- ${r0(la[3])} ft`;
    $('kD').classList.toggle('warn', la[7] && la[4] > la[7]);
    let m = null; for (const r of D.anchor) if (!m || r[4] > m[4]) m = r;
    $('tMaxD').textContent = `${r0(m[4])} ft`; $('tMaxDt').textContent = 'at ' + hm(m[0]);
  }
  ages();
}
function ages() {
  const now = D.now + (Date.now() - fetchedAt) / 1000;
  const lw = D.wind[D.wind.length - 1], la = D.anchor[D.anchor.length - 1];
  const aw = lw ? now - lw[0] : null, aa = la ? now - la[0] : null;
  const fmt = s => s == null ? 'none' : s < 90 ? Math.round(s) + ' s' : Math.round(s / 60) + ' min';
  const newest = [aw, aa].filter(v => v != null);
  $('tAge').textContent = newest.length ? fmt(Math.min(...newest)) + ' ago' : '--';
  $('tAgeSub').textContent = `wind ${fmt(aw)}, GPS ${fmt(aa)}`;
  $('kA').classList.toggle('warn', (aw != null && aw > 120) || (aa != null && aa > 120));
}
function drawAll() {
  drawPlot();
  drawTS('tsW', [{rows: D.wind, i: 1, c: 'var(--wind)'}, {rows: D.wind, i: 2, c: 'var(--gust)'}]);
  const la = D.anchor[D.anchor.length - 1];
  drawTS('tsD', [{rows: D.anchor, i: 4, c: 'var(--ink)'}], la ? la[7] : null);
  setHover(hoverT);
}
async function load() {
  try {
    const r = await fetch('/data', {cache: 'no-store'});
    D = await r.json(); fetchedAt = Date.now();
    tiles(); drawAll();
  } catch (e) {
    $('tAgeSub').textContent = 'dashboard server not reachable';
    $('kA').classList.add('warn');
  }
}
const ro = new ResizeObserver(() => drawAll());
for (const id of ['plot', 'tsW', 'tsD']) ro.observe($(id));
load();
setInterval(load, 10000);
setInterval(ages, 1000);
}
</script></body></html>'''

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/data"):
            body = json.dumps(data(), separators=(",", ":")).encode()
            ctype = "application/json"
        else:
            body = PAGE.encode()
            ctype = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass

print("Dashboard at http://localhost:%d" % PORT, flush=True)
http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
