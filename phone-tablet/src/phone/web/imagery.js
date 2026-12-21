// Saved satellite imagery behind a map. Used by the dashboard's swing track (phone and Pi).
// Tiles are <img> elements in their own layer, moved rather than remade on each redraw, so
// they don't flicker every time new readings come in.
window.BWImagery = (function () {
  let info = { areas: [], zooms: [14, 18], credit: '' };
  const lonOf = (x, z) => x / 2 ** z * 360 - 180;
  const latOf = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 2 ** z))) * 180 / Math.PI;
  const colOf = (lon, z) => (lon + 180) / 360 * 2 ** z;
  const rowOf = (lat, z) => (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z;
  async function load() {
    try {
      const r = await fetch('/img/areas', { cache: 'no-store' });
      if (r.ok) info = await r.json();
    } catch (e) {}
    return info;
  }
  const covers = (lat, lon) => info.areas.some(a => a.got > 0 && a.bytes > 0
    && lat >= a.bounds[0] && lat <= a.bounds[2] && lon >= a.bounds[1] && lon <= a.bounds[3]);
  // view: {s, w, n, e} in degrees, X(lon) and Y(lat) give screen pixels, wide is the width in pixels
  function draw(layer, view) {
    const have = layer._tiles = layer._tiles || new Map(), want = new Set();
    if (view) {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const exact = Math.log2(view.wide * dpr / 256 * 360 / (view.e - view.w));
      const z = Math.max(info.zooms[0], Math.min(info.zooms[1], Math.round(exact)));
      // a coarser set underneath fills in while the sharp one loads, or where it's missing
      for (const q of new Set([Math.max(info.zooms[0], z - 2), z])) {
        const x0 = Math.floor(colOf(view.w, q)), x1 = Math.floor(colOf(view.e, q));
        const y0 = Math.floor(rowOf(view.n, q)), y1 = Math.floor(rowOf(view.s, q));
        if ((x1 - x0 + 1) * (y1 - y0 + 1) > 150) continue;
        for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
          const w = lonOf(x, q), e = lonOf(x + 1, q), n = latOf(y, q), s = latOf(y + 1, q);
          if (!info.areas.some(a => s < a.bounds[2] && n > a.bounds[0] && w < a.bounds[3] && e > a.bounds[1])) continue;
          const key = q + '/' + x + '/' + y; want.add(key);
          let im = have.get(key);
          if (!im) {
            im = new Image(); im.alt = ''; im.draggable = false; im.style.zIndex = q === z ? 2 : 1;
            im.onload = () => { im.style.visibility = 'visible'; };
            im.style.visibility = 'hidden'; im.src = '/img/t/' + key;
            have.set(key, im); layer.appendChild(im);
          }
          im.style.zIndex = q === z ? 2 : 1;
          const l = view.X(w), t = view.Y(n);
          im.style.left = l + 'px'; im.style.top = t + 'px';
          im.style.width = (view.X(e) - l + 0.6) + 'px'; im.style.height = (view.Y(s) - t + 0.6) + 'px';   // overlap hides seams
        }
      }
    }
    for (const [k, im] of have) if (!want.has(k)) { im.remove(); have.delete(k); }
  }
  return { load, covers, draw, get credit() { return info.credit; } };
})();
