// BoatWatch Map tab: browse the sound, with satellite imagery saved on the boat device, and save or
// clean up areas. The dashed square in the middle is what Save this area would save.
PAGE.view = 'bwMapView'; PAGE.satKey = 'bwMapSat'; PAGE.sat = true;
// ---------------------------------------------------------------- satellite imagery
// The boat device downloads the imagery itself; this page only asks it to and shows progress.
let imgTimer = null;
async function loadImagery() {
  try {
    const r = await fetch('/img/areas', { cache: 'no-store' });
    if (!r.ok) return;
    const i = await BWImagery.load(); if (!i.job) return; IMG = i; $('imCard').hidden = false;
  } catch (e) { if (IMG.job.state !== 'running') return; }
  renderImagery(); drawMap();
  clearTimeout(imgTimer);
  if (IMG.job.state === 'running') imgTimer = setTimeout(loadImagery, 1500);
}
// ---------------------------------------------------------------- charted depths, rocks and obstructions
let CHART = true, chartKey = '', chartTimer = null;
try { CHART = localStorage.getItem('bwMapChart') !== '0'; } catch (e) {}
PAGE.chart = px => {   // its own layer over the map, only redrawn when the zoom or the squares in view change
  const el = $('chart'), on = CHART && BWChart.ready(), zoomed = VB[2] <= 10;
  el.setAttribute('viewBox', VB.join(' ')); $('bChart').classList.toggle('on', CHART);
  const [la, lo] = middle(), bare = on && zoomed && !BWChart.covered(la, lo);
  $('chartHint').innerHTML = !CHART ? '' : !BWChart.ready() ? 'Depths and rocks: not downloaded yet, see below the map.' : !zoomed ? 'Zoom in to see depths and rocks.'
    : bare ? '<b style="color:var(--hov)">NOAA has no detailed chart here, so rocks may be missing.</b>'
    : '<b>Depths in feet at low tide (MLLW).</b> Red: <b>+</b> rock underwater, <b>✱</b> covers and uncovers or awash, <b>△</b> above water, <b>⊖</b> obstruction, shaded: foul ground. Tap one for details.';
  if (!on || !zoomed) { el.innerHTML = ''; chartKey = ''; return; }
  const [n, w] = unproj(VB[0], VB[1]), [s, e] = unproj(VB[0] + VB[2], VB[1] + VB[3]), v = { s, w, n, e };
  const all = BWChart.need(v, drawMap), key = px + '|' + BWChart.keys(v).join() + '|' + all + '|' + BWChart.info.date;
  if (all && key === chartKey) return;
  chartKey = key; el.innerHTML = BWChart.svg(v, x => proj(0, x)[0], y => proj(y, 0)[1], px, VB[2]);
};
async function loadChart() {
  const was = BWChart.info && BWChart.info.date, i = await BWChart.load();
  if (!i || !i.job) return;
  $('chCard').hidden = false; const job = i.job, run = job.state === 'running';
  $('bGetChart').textContent = i.date ? 'Update depths and rocks' : 'Download depths and rocks'; $('bGetChart').disabled = run; $('bStopChart').hidden = !run;
  $('chProg').innerHTML = run ? 'Downloading: part ' + Math.min(job.done + 1, job.total) + ' of ' + job.total + ' (' + (job.bytes / 1e6).toFixed(1) + ' MB so far)'
    : job.msg ? (job.state === 'error' ? '<span class="bad">' + esc(job.msg) + '</span>' : esc(job.msg)) : '';
  $('chInfo').textContent = i.date ? 'Downloaded ' + mdate(i.date) + ': ' + i.soundings.toLocaleString() + ' depths, ' + i.hazards.toLocaleString() + ' rocks and obstructions, ' + mb(i.size) + ' on the boat device. NOAA updates its charts weekly, so update before a trip.'
    : 'One download covers Prince William Sound, Resurrection Bay and the north Gulf. Then it shows everywhere with no service. It takes several minutes, so stay in service until it finishes.';
  if (i.date !== was) { chartKey = ''; drawMap(); }
  clearTimeout(chartTimer); if (run) chartTimer = setTimeout(loadChart, 2000);
}
async function imgCmd(o) {
  try {
    const r = await fetch('/img/cmd', { method: 'POST', body: new URLSearchParams(o) });
    toast((await r.json()).msg);
  } catch (e) { toast('The boat device did not answer', true); }
  loadImagery();
}
function imgTiles(lat, nm, maxz) {   // tiles for a square nm across, close enough for an estimate
  let n = 0;
  for (let z = IMG.zooms[0]; z <= maxz; z++) n += (nm / 60 / Math.cos(lat * Math.PI / 180) / 360 * 2 ** z + 1) ** 2;
  return Math.round(n);
}
const mb = b => b < 1e6 ? '<1 MB' : Math.round(b / 1e6) + ' MB';
function renderImagery() {
  if ($('imCard').hidden) return;
  const z = $('imSize'), sz = z.value || '2', job = IMG.job, run = job.state === 'running';
  z.innerHTML = IMG.sizes.map(s => '<option value="' + s + '">' + s + ' nm across</option>').join(''); z.value = sz;
  const fine = $('imFine').value === '1', n = imgTiles(60.5, +z.value, fine ? IMG.zooms[1] : IMG.standard);
  $('imEst').textContent = 'About ' + n.toLocaleString() + ' small pictures, roughly ' + mb(n * IMG.tile_bytes) + ' of data and storage. ' + (fine ? 'Finest looks a little smoother close in, but adds little real detail.' : 'Standard is about as detailed as the photos really are.') + ' Stay in service until it finishes.';
  $('bImg').disabled = run; $('bImgStop').hidden = !run;
  $('imProg').innerHTML = run ? 'Saving ' + esc(job.name) + ': ' + Math.floor(100 * job.done / job.total) + '% (' + mb(job.bytes) + ')'
    : job.msg ? (job.state === 'error' ? '<span class="bad">' + esc(job.msg) + '</span>' : esc(job.msg)) : '';
  if (!$('imList').contains(document.activeElement) || document.activeElement.tagName !== 'INPUT') $('imList').innerHTML = IMG.areas.slice().sort((a, b) => lastUse(b) - lastUse(a)).map(a => {
    const now_ = run && job.id === a.id, dis = run ? ' disabled' : '', big = (a.maxz || IMG.zooms[1]) > IMG.standard;
    return '<div class="st" data-id="' + a.id + '" style="flex-wrap:wrap"><span style="flex:1 1 150px">' + '<input value="' + esc(a.name) + '" aria-label="Name" style="width:100%"><span class="note" style="margin:0">' + a.nm + ' nm across, '
      + (now_ ? 'saving' : (a.complete ? '' : 'not finished, ') + mb(a.bytes)) + (big ? ', finest detail' : '') + '<br>Saved ' + mdate(a.saved) + (a.used ? ', anchored there ' + mdate(a.used) : ', not anchored there yet') + '</span></span>'
      + '<button data-act="go">Go</button>'
      + (a.complete || now_ ? '' : '<button data-act="finish"' + dis + '>Finish</button>')
      + (big && !now_ ? '<button data-act="slim"' + dis + '>Shrink</button>' : '')
      + '<button data-act="keep" class="' + (a.keep ? 'on' : '') + '"' + dis + '>' + (a.keep ? 'Kept' : 'Keep') + '</button>'
      + '<button data-act="delete" class="stop" aria-label="Remove ' + esc(a.name) + '"' + dis + '>✕</button></div>';
  }).join('') || '<div class="note">No imagery saved yet.</div>';
  $('imTools').hidden = !IMG.areas.length; $('bClean').disabled = run;
  if (IMG.total != null) $('imTotal').textContent = 'All imagery: ' + mb(IMG.total) + '.' + (IMG.free ? ' Free storage on the boat device: ' + (IMG.free / 1e9).toFixed(1) + ' GB.' : '');
  $('imCredit').textContent = IMG.credit + '. Non-commercial use. Not for navigation.';
}
const lastUse = a => Math.max(a.saved || 0, a.used || 0);
function cleanImagery() {
  const days = +$('imAge').value, old = IMG.areas.filter(a => !a.keep && lastUse(a) < now() - days * 86400);
  if (!old.length) { toast('Nothing to clean up: every area was saved, used or marked Keep more recently than that'); return; }
  if (confirm('Remove ' + old.length + ' area' + (old.length > 1 ? 's' : '') + ' (about ' + mb(old.reduce((s, a) => s + a.bytes, 0)) + ')?\n\n' + old.map(a => a.name).join('\n')))
    imgCmd({ action: 'cleanup', days, ids: old.map(a => a.id).join(',') });
}
const middle = () => unproj(VB[0] + VB[2] / 2, VB[1] + VB[3] / 2);
function square() {   // the area that would be saved: [south, west, north, east]
  const [la, lo] = middle(), d = (+$('imSize').value || 2) / 120, e = d / Math.cos(la * Math.PI / 180);
  return [la - d, lo - e, la + d, lo + e];
}
PAGE.extra = px => {
  let h = '';
  for (const a of IMG.areas) {
    const [x, y] = proj(a.bounds[2], a.bounds[1]);
    if (VB[2] < 40) h += '<text class="townl" x="' + (x + px * 4) + '" y="' + (y - px * 5) + '" style="font-size:' + (px * 12) + 'px;fill:#8ff0c0">' + esc(a.name) + '</text>';
  }
  const b = square(), [x, y] = proj(b[2], b[1]), [x2, y2] = proj(b[0], b[3]);
  if (VB[2] < 40) h += '<rect x="' + x + '" y="' + y + '" width="' + (x2 - x) + '" height="' + (y2 - y) + '" fill="none" stroke="#f2c94c" stroke-width="' + (px * 1.5) + '" stroke-dasharray="' + (px * 6) + ' ' + (px * 4) + '"/>'
    + '<path d="M' + ((x + x2) / 2 - px * 8) + ' ' + ((y + y2) / 2) + 'h' + (px * 16) + 'M' + ((x + x2) / 2) + ' ' + ((y + y2) / 2 - px * 8) + 'v' + (px * 16) + '" stroke="#f2c94c" stroke-width="' + (px * 1.5) + '"/>';
  return h;
};
// Tap a saved area while zoomed out to go to it; tap anywhere else to center the map there
PAGE.tap = (lat, lon) => {
  if (CHART && BWChart.ready() && VB[2] <= 10) {   // a rock or obstruction within a fingertip
    const reach = VB[2] * 6076 / $('mapbox').getBoundingClientRect().width * 20, z = BWChart.nearest(lat, lon, reach);
    if (z) { toast(z.text); return; }
  }
  const a = IMG.areas.find(a => lat >= a.bounds[0] && lat <= a.bounds[2] && lon >= a.bounds[1] && lon <= a.bounds[3]);
  if (a && VB[2] > a.nm * 2) { goTo(a.bounds); return; }
  const [x, y] = proj(lat, lon); VB[0] = x - VB[2] / 2; VB[1] = y - VB[3] / 2; saveView(); drawMap();
};
function saveHere() {
  const [lat, lon] = middle(), b = square();
  if (VB[2] >= 40) { toast('Zoom in first, so you can see the yellow square to save', true); return; }
  const p = B.points.find(p => p.lat > b[0] && p.lat < b[2] && p.lon > b[1] && p.lon < b[3]);
  let n = 1; while (IMG.areas.some(a => a.name === 'Area ' + n)) n++;
  imgCmd({ action: 'save', lat, lon, name: $('imName').value.trim() || (p ? p.name : 'Area ' + n), nm: $('imSize').value, fine: $('imFine').value });
  $('imName').value = '';
}
(async function start() {
  mapInput();
  $('bSaved').onclick = () => { SAVED_ONLY = !SAVED_ONLY; $('bSaved').classList.toggle('on', SAVED_ONLY); if (SAVED_ONLY) FSAT = true; drawMap(); };
  $('bChart').onclick = () => { CHART = !CHART; try { localStorage.setItem('bwMapChart', CHART ? '1' : '0'); } catch (e) {} drawMap(); };
  $('bGetChart').onclick = async () => { await imgCmd({ action: 'chart' }); loadChart(); }; $('bStopChart').onclick = async () => { await imgCmd({ action: 'chart_stop' }); loadChart(); };
  $('bImg').onclick = saveHere; $('bImgStop').onclick = () => imgCmd({ action: 'stop' });
  $('imSize').onchange = () => { renderImagery(); drawMap(); }; $('imFine').onchange = renderImagery; $('bClean').onclick = cleanImagery;
  $('bBoat').onclick = () => { if (!HERE) toast('No recent GPS position on the boat device', true); else goTo([HERE.lat - 0.008, HERE.lon - 0.016, HERE.lat + 0.008, HERE.lon + 0.016]); };
  $('imList').onclick = ev => {
    const row = ev.target.closest('.st'), act = ev.target.dataset.act; if (!row || !act) return;
    const a = IMG.areas.find(x => x.id === row.dataset.id);
    if (act === 'go') { goTo(a.bounds); $('mapbox').scrollIntoView({ behavior: 'smooth', block: 'center' }); return; }
    if (act === 'delete' && !confirm('Remove the saved imagery for ' + a.name + '?')) return;
    imgCmd({ action: act, id: a.id });
  };
  $('imList').onchange = ev => { const row = ev.target.closest('.st'); ev.target.blur(); if (row) imgCmd({ action: 'rename', id: row.dataset.id, name: ev.target.value }); };
  let rt; window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(drawMap, 150); });
  try { const b = await getJSON('/fc/data', { timeout: 15000 }); if (Array.isArray(b.points)) B.points = b.points; } catch (e) {}
  if (!VB) fitView('sound');
  await loadImagery(); await loadChart(); drawMap();
  try { HERE = (await getJSON('/fc/obs?days=1', { timeout: 20000 })).here; drawMap(); } catch (e) {}
})();
