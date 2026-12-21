# Built by build/build.py from phone-tablet/src/phone/imagery.py, version 2026-12-21b
"""BoatWatch satellite imagery: saves the State of Alaska's 50 cm imagery around chosen
anchorages while there's service, and serves it to the dashboard with no service.

Runs on the phone (imported by dash.py) and on BoatWatch Pi (build/build.py copies it to
pi/bw-pi-imagery.py). Tiles are kept in ~/bw-imagery, one small file each.

The imagery is only a picture behind the swing track. Nothing here is used by the alarms.
Imagery (c) 2020 Maxar Technologies Inc., Alaska Geospatial Office, USGS. Non-commercial use.
Tiles are downloaded area by area for each boat's own use: don't put them in the public repo.
"""
import http.client, json, math, os, queue, re, shutil, threading, time, urllib.parse

SOURCE = "https://geoportal.alaska.gov/arcgis/rest/services/ahri_2020_rgb_cache/MapServer/tile/%d/%d/%d"  # zoom, row, column
CREDIT = "Imagery © 2020 Maxar, Alaska Geospatial Office, USGS"
FOLDER = os.path.expanduser("~/bw-imagery")
ZOOMS = (14, 15, 16, 17, 18)   # about 15 ft per pixel down to 1 ft; the service has nothing finer here
SIZES_NM = (1, 2, 4)           # widths offered, nautical miles across
WORKERS = 2                    # downloads at a time: easy on the state's server
TRIES = 3
GIVE_UP = 8                    # failures in a row before stopping (no service)
GUESS_BYTES = 15000            # per tile, for the estimate before anything is saved
AGENT = "BoatWatch (non-commercial anchor alarm; github.com/akpwsounder/boatwatch)"

_lock = threading.RLock()
_job = {"state": "idle"}
_cancel = threading.Event()


def _areas_file():
    return os.path.join(FOLDER, "areas.json")


def areas():
    try:
        with open(_areas_file(), encoding="utf-8") as f:
            a = json.load(f)
        return a if isinstance(a, list) else []
    except (OSError, ValueError):
        return []


def _write_areas(a):
    os.makedirs(FOLDER, exist_ok=True)
    tmp = _areas_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(a, f)
    os.replace(tmp, _areas_file())


def _update_area(ident, **changes):
    with _lock:
        a = areas()
        for x in a:
            if x["id"] == ident:
                x.update(changes)
        _write_areas(a)


def tile_at(lat, lon, z):
    """Web map tile (column, row) holding a position."""
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return int(x), int(y)


def box(lat, lon, nm):
    """(south, west, north, east) of a square nm nautical miles across."""
    d = nm / 2 / 60
    e = d / math.cos(math.radians(lat))
    return lat - d, lon - e, lat + d, lon + e


def plan(bounds):
    """Every tile (z, x, y) needed for an area, coarse ones first."""
    s, w, n, e = bounds
    out = []
    for z in ZOOMS:
        x0, y0 = tile_at(n, w, z)
        x1, y1 = tile_at(s, e, z)
        out += [(z, x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    return out


def _path(z, x, y):
    return os.path.join(FOLDER, str(z), str(x), str(y))


def tile(z, x, y):
    try:
        with open(_path(z, x, y), "rb") as f:
            return f.read()
    except OSError:
        return b""


def _kind(b):
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


class _Source:
    """One connection to the imagery server, kept open between tiles."""
    def __init__(self):
        self.conn = None

    def get(self, z, x, y):
        """Tile contents, or b"" where the state has no imagery (open water). Raises OSError."""
        u = urllib.parse.urlsplit(SOURCE % (z, y, x))   # the service wants row, then column
        if self.conn is None:
            C = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
            self.conn = C(u.netloc, timeout=20)
        try:
            self.conn.request("GET", u.path, headers={"User-Agent": AGENT})
            r = self.conn.getresponse()
            body = r.read()
        except (OSError, http.client.HTTPException) as e:
            self.close()
            raise OSError("no answer from the imagery server (%s)" % (e or type(e).__name__))
        if r.status == 404:
            return b""
        if r.status != 200 or not _kind(body):
            self.close()
            raise OSError("the imagery server answered %d" % r.status)
        return body

    def close(self):
        if self.conn:
            self.conn.close()
        self.conn = None


def _fetch_all(job, tiles):
    todo = queue.Queue()
    for t in tiles:
        todo.put(t)
    bad_run = [0]

    def work():
        src = _Source()
        while not _cancel.is_set():
            try:
                t = todo.get_nowait()
            except queue.Empty:
                break
            p = _path(*t)
            if os.path.exists(p):            # already here, from this area or one next to it
                with _lock:
                    job["done"] += 1
                    job["bytes"] += os.path.getsize(p)
                continue
            err = None
            for i in range(TRIES):
                try:
                    body, err = src.get(*t), None
                    break
                except OSError as e:
                    err = e
                    if _cancel.wait(1 + 2 * i):
                        break
            if err is None:
                try:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with open(p + ".tmp", "wb") as f:   # empty file = no imagery there, don't ask again
                        f.write(body)
                    os.replace(p + ".tmp", p)
                except OSError as e:
                    with _lock:
                        job["error"] = "could not write to storage: %s" % (e.strerror or e)
                    _cancel.set()
                    break
            with _lock:
                if err is None:
                    job["done"] += 1
                    job["bytes"] += len(body)
                    bad_run[0] = 0
                else:
                    job["failed"] += 1
                    bad_run[0] += 1
                    if bad_run[0] >= GIVE_UP:
                        job["error"] = str(err)
                        _cancel.set()
        src.close()

    th = [threading.Thread(target=work, daemon=True) for _ in range(WORKERS)]
    for t in th:
        t.start()
    for t in th:
        t.join()


def _run(job, bounds):
    try:
        tiles = plan(bounds)
        _fetch_all(job, tiles)
        got = sum(1 for t in tiles if os.path.exists(_path(*t)))
        size = sum(os.path.getsize(_path(*t)) for t in tiles if os.path.exists(_path(*t)))
        empty = size == 0
        complete = got == len(tiles)
        _update_area(job["id"], got=got, bytes=size, complete=complete, saved=int(time.time()))
        mb = "%.0f MB" % (size / 1e6)
        if complete and empty:
            msg, state = "The state has no imagery at %s." % job["name"], "error"
        elif complete:
            msg, state = "%s saved, %s. It shows with no service." % (job["name"], mb), "done"
        elif job.get("error"):
            msg, state = "Stopped: %s. What was downloaded is kept. Tap Finish when you have service." % job["error"], "error"
        elif _cancel.is_set():
            msg, state = "Stopped. What was downloaded is kept. Tap Finish to get the rest.", "stopped"
        else:
            msg, state = "%d tiles didn't download. Tap Finish to try them again." % (len(tiles) - got), "error"
    except Exception as e:      # never leave the job looking like it's still running
        msg, state = "Stopped: %s" % e, "error"
    with _lock:
        job.update(state=state, msg=msg)


def _begin(area):
    global _job
    bounds = area["bounds"]
    total = len(plan(bounds))
    os.makedirs(FOLDER, exist_ok=True)
    need = total * GUESS_BYTES * 2 + 200_000_000
    if shutil.disk_usage(FOLDER).free < need:
        return "Not enough free storage: needs about %d MB free." % (need // 1_000_000)
    _cancel.clear()
    _job = {"state": "running", "id": area["id"], "name": area["name"], "total": total,
            "done": 0, "failed": 0, "bytes": 0, "msg": ""}
    threading.Thread(target=_run, args=(_job, bounds), daemon=True).start()
    return "Saving imagery for %s" % area["name"]


def command(f):
    """Buttons on the Forecasts tab. Returns a message."""
    a = f.get("action")
    if a == "stop":
        _cancel.set()
        return "Stopping"
    with _lock:
        if _job["state"] == "running":
            return "Already saving %s. Wait for it to finish, or stop it." % _job["name"]
        if a == "save":
            lat, lon, nm = float(f["lat"]), float(f["lon"]), float(f["nm"])
            if nm not in SIZES_NM or not (50 <= lat <= 72 and -180 <= lon <= -129):
                return "The imagery only covers Alaska."
            area = {"id": "a%x" % int(time.time() * 1000), "name": str(f.get("name") or "Anchorage")[:40],
                    "lat": lat, "lon": lon, "nm": nm, "bounds": [round(v, 6) for v in box(lat, lon, nm)],
                    "got": 0, "bytes": 0, "complete": False, "saved": int(time.time())}
            area["tiles"] = len(plan(area["bounds"]))
            msg = _begin(area)
            if _job.get("id") == area["id"]:
                _write_areas(areas() + [area])
            return msg
        area = next((x for x in areas() if x["id"] == f.get("id")), None)
        if not area:
            return "That area is already gone"
        if a == "finish":
            return _begin(area)
        if a == "delete":
            rest = [x for x in areas() if x["id"] != area["id"]]
            keep = {t for x in rest for t in plan(x["bounds"])}   # shared with an area next to it
            for t in plan(area["bounds"]):
                if t not in keep:
                    try:
                        os.remove(_path(*t))
                    except OSError:
                        pass
            _write_areas(rest)
            return "Removed %s" % area["name"]
    return "Unknown action"


def listing():
    with _lock:
        return {"areas": areas(), "job": dict(_job), "zooms": [ZOOMS[0], ZOOMS[-1]], "sizes": SIZES_NM,
                "tile_bytes": GUESS_BYTES, "credit": CREDIT}


def web_get(path):
    """Answers /img/... requests: (status, contents, content type, cache header)."""
    m = re.fullmatch(r"/img/t/(\d{1,2})/(\d{1,7})/(\d{1,7})", path)
    if m:
        b = tile(*map(int, m.groups()))
        if b:
            return 200, b, _kind(b) or "application/octet-stream", "max-age=604800"
        return 404, b"", "text/plain", "no-store"
    if path == "/img/areas":
        return 200, json.dumps(listing()).encode(), "application/json", "no-store"
    return 404, b"", "text/plain", "no-store"


def web_post(raw):
    f = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode(errors="ignore")).items()}
    try:
        return {"msg": command(f)}
    except (KeyError, ValueError):
        return {"msg": "Could not read that area. Try again."}
    except OSError as e:
        return {"msg": "Could not do that: %s" % (e.strerror or e)}


# The dashboard's imagery script (phone/web/imagery.js)
PAGE_JS = "// Saved satellite imagery behind a map. Used by the dashboard's swing track (phone and Pi).\n// Tiles are <img> elements in their own layer, moved rather than remade on each redraw, so\n// they don't flicker every time new readings come in.\nwindow.BWImagery = (function () {\n  let info = { areas: [], zooms: [14, 18], credit: '' };\n  const lonOf = (x, z) => x / 2 ** z * 360 - 180;\n  const latOf = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 2 ** z))) * 180 / Math.PI;\n  const colOf = (lon, z) => (lon + 180) / 360 * 2 ** z;\n  const rowOf = (lat, z) => (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z;\n  async function load() {\n    try {\n      const r = await fetch('/img/areas', { cache: 'no-store' });\n      if (r.ok) info = await r.json();\n    } catch (e) {}\n    return info;\n  }\n  const covers = (lat, lon) => info.areas.some(a => a.got > 0 && a.bytes > 0\n    && lat >= a.bounds[0] && lat <= a.bounds[2] && lon >= a.bounds[1] && lon <= a.bounds[3]);\n  // view: {s, w, n, e} in degrees, X(lon) and Y(lat) give screen pixels, wide is the width in pixels\n  function draw(layer, view) {\n    const have = layer._tiles = layer._tiles || new Map(), want = new Set();\n    if (view) {\n      const dpr = Math.min(window.devicePixelRatio || 1, 2);\n      const exact = Math.log2(view.wide * dpr / 256 * 360 / (view.e - view.w));\n      const z = Math.max(info.zooms[0], Math.min(info.zooms[1], Math.round(exact)));\n      // a coarser set underneath fills in while the sharp one loads, or where it's missing\n      for (const q of new Set([Math.max(info.zooms[0], z - 2), z])) {\n        const x0 = Math.floor(colOf(view.w, q)), x1 = Math.floor(colOf(view.e, q));\n        const y0 = Math.floor(rowOf(view.n, q)), y1 = Math.floor(rowOf(view.s, q));\n        if ((x1 - x0 + 1) * (y1 - y0 + 1) > 150) continue;\n        for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {\n          const w = lonOf(x, q), e = lonOf(x + 1, q), n = latOf(y, q), s = latOf(y + 1, q);\n          if (!info.areas.some(a => s < a.bounds[2] && n > a.bounds[0] && w < a.bounds[3] && e > a.bounds[1])) continue;\n          const key = q + '/' + x + '/' + y; want.add(key);\n          let im = have.get(key);\n          if (!im) {\n            im = new Image(); im.alt = ''; im.draggable = false; im.style.zIndex = q === z ? 2 : 1;\n            im.onload = () => { im.style.visibility = 'visible'; };\n            im.style.visibility = 'hidden'; im.src = '/img/t/' + key;\n            have.set(key, im); layer.appendChild(im);\n          }\n          im.style.zIndex = q === z ? 2 : 1;\n          const l = view.X(w), t = view.Y(n);\n          im.style.left = l + 'px'; im.style.top = t + 'px';\n          im.style.width = (view.X(e) - l + 0.6) + 'px'; im.style.height = (view.Y(s) - t + 0.6) + 'px';   // overlap hides seams\n        }\n      }\n    }\n    for (const [k, im] of have) if (!want.has(k)) { im.remove(); have.delete(k); }\n  }\n  return { load, covers, draw, get credit() { return info.credit; } };\n})();\n"
