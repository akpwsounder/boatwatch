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
