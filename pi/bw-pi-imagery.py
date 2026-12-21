# Built by build/build.py from phone-tablet/src/phone/imagery.py, version 2026-12-21f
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
STANDARD = 17                  # 2 ft per pixel, about the detail of the 50 cm photos. Level 18 (1 ft) looks a
                               # little smoother close in but takes 4 times the space.
KEEP_FREE = 200_000_000        # never fill the last 200 MB of storage
SIZES_NM = (1, 2, 4)           # widths offered, nautical miles across
WORKERS = 2                    # downloads at a time: easy on the state's server
TRIES = 3
GIVE_UP = 8                    # failures in a row before stopping (no service)
GUESS_BYTES = 15000            # per tile, for the estimate before anything is saved
AGENT = "BoatWatch (non-commercial anchor alarm; github.com/akpwsounder/boatwatch)"

_lock = threading.RLock()
_job = {"state": "idle"}
_cancel = threading.Event()
_total = [None]                # bytes of imagery on the device, worked out when something changes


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


def plan(bounds, maxz=ZOOMS[-1]):
    """Every tile (z, x, y) needed for an area, coarse ones first."""
    s, w, n, e = bounds
    out = []
    for z in ZOOMS:
        if z > maxz:
            break
        x0, y0 = tile_at(n, w, z)
        x1, y1 = tile_at(s, e, z)
        out += [(z, x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    return out


def _area_tiles(a):
    return plan(a["bounds"], a.get("maxz", ZOOMS[-1]))


def _walk():
    """Every tile file on the device: ((z, x, y), path)."""
    for z in ZOOMS:
        for folder, _, names in os.walk(os.path.join(FOLDER, str(z))):
            x = os.path.basename(folder)
            for n in names:
                p = os.path.join(folder, n)
                yield ((z, int(x), int(n)) if n.isdigit() and x.isdigit() else None), p


def _prune():
    """Delete every tile no saved area needs (areas next to each other share tiles)."""
    keep = {t for a in areas() for t in _area_tiles(a)}
    for t, p in list(_walk()):
        if t not in keep:
            try:
                os.remove(p)
            except OSError:
                pass
    _total[0] = None


def _size(tiles):
    n = 0
    for t in tiles:
        try:
            n += os.path.getsize(_path(*t))
        except OSError:
            pass
    return n


def total_bytes():
    if _total[0] is None:
        _total[0] = sum(os.path.getsize(p) for _, p in list(_walk()) if os.path.exists(p))
    return _total[0]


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


def _run(job, tiles):
    try:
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
    _total[0] = None
    with _lock:
        job.update(state=state, msg=msg)


def _begin(area):
    global _job
    tiles = _area_tiles(area)
    total = len(tiles)
    os.makedirs(FOLDER, exist_ok=True)
    need = total * GUESS_BYTES * 2 + KEEP_FREE
    if shutil.disk_usage(FOLDER).free < need:
        return "Not enough free storage: needs about %d MB free." % (need // 1_000_000)
    _cancel.clear()
    _job = {"state": "running", "id": area["id"], "name": area["name"], "total": total,
            "done": 0, "failed": 0, "bytes": 0, "msg": ""}
    threading.Thread(target=_run, args=(_job, tiles), daemon=True).start()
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
            area["maxz"] = ZOOMS[-1] if f.get("fine") == "1" else STANDARD
            area["tiles"] = len(_area_tiles(area))
            msg = _begin(area)
            if _job.get("id") == area["id"]:
                _write_areas(areas() + [area])
            return msg
        if a == "cleanup":          # areas not saved or used at anchor for this many days, except kept ones
            old = stale(int(f["days"]))
            ids = set(f.get("ids", "").split(","))      # only the ones the page listed when it asked
            gone = [x for x in old if x["id"] in ids]
            _write_areas([x for x in areas() if x["id"] not in {g["id"] for g in gone}])
            before = total_bytes()
            _prune()
            return "Removed %d area%s, %d MB freed" % (len(gone), "" if len(gone) == 1 else "s", (before - total_bytes()) / 1e6)
        area = next((x for x in areas() if x["id"] == f.get("id")), None)
        if not area:
            return "That area is already gone"
        if a == "finish":
            return _begin(area)
        if a == "rename":
            name = f.get("name", "").strip()[:40]
            if name:
                _update_area(area["id"], name=name)
            return "Renamed to %s" % name if name else "Type a name first"
        if a == "keep":
            _update_area(area["id"], keep=not area.get("keep"))
            return "%s %s" % (area["name"], "can be cleaned up" if area.get("keep") else "is kept: cleanup skips it")
        if a == "slim":
            _update_area(area["id"], maxz=STANDARD)
            _prune()
            area["maxz"] = STANDARD
            tiles = _area_tiles(area)
            got = sum(1 for t in tiles if os.path.exists(_path(*t)))
            size = _size(tiles)
            _update_area(area["id"], tiles=len(tiles), got=got, complete=got == len(tiles), bytes=size)
            return "%s is now %d MB (was %d MB)" % (area["name"], size / 1e6, area["bytes"] / 1e6)
        if a == "delete":
            _write_areas([x for x in areas() if x["id"] != area["id"]])
            _prune()
            return "Removed %s" % area["name"]
    return "Unknown action"


def _last(a):
    """When an area last mattered: saved, or the boat anchored in it."""
    return max(a.get("saved", 0), a.get("used", 0))


def stale(days):
    cut = time.time() - days * 86400
    return [a for a in areas() if not a.get("keep") and _last(a) < cut]


def mark_used(lat, lon):
    """The dashboard is showing the anchor here: note the date on the areas covering it."""
    now = int(time.time())
    with _lock:
        for a in areas():
            s, w, n, e = a["bounds"]
            if s <= lat <= n and w <= lon <= e and now - a.get("used", 0) > 86400:
                _update_area(a["id"], used=now)


def listing():
    try:
        free = shutil.disk_usage(FOLDER if os.path.isdir(FOLDER) else os.path.expanduser("~")).free
    except OSError:
        free = None
    with _lock:
        return {"areas": areas(), "job": dict(_job), "zooms": [ZOOMS[0], ZOOMS[-1]], "sizes": SIZES_NM,
                "standard": STANDARD, "total": total_bytes() if _job["state"] != "running" else None, "free": free,
                "source": SOURCE.replace("%d", "{z}", 1).replace("%d", "{y}", 1).replace("%d", "{x}", 1),
                "tile_bytes": GUESS_BYTES, "credit": CREDIT}


def web_get(path):
    """Answers /img/... requests: (status, contents, content type, cache header)."""
    m = re.fullmatch(r"/img/t/(\d{1,2})/(\d{1,7})/(\d{1,7})", path)
    if m:
        b = tile(*map(int, m.groups()))
        if b:
            return 200, b, _kind(b) or "application/octet-stream", "max-age=604800"
        return 404, b"", "text/plain", "no-store"
    path, _, query = path.partition("?")
    if path == "/img/areas":
        q = urllib.parse.parse_qs(query)
        try:
            mark_used(float(q["lat"][0]), float(q["lon"][0]))
        except (KeyError, ValueError, OSError):
            pass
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
PAGE_JS = "// Saved satellite imagery behind a map. Used by the dashboard's swing track (phone and Pi).\n// Tiles are <img> elements in their own layer, moved rather than remade on each redraw, so\n// they don't flicker every time new readings come in.\nwindow.BWImagery = (function () {\n  let info = { areas: [], zooms: [14, 18], credit: '' };\n  const lonOf = (x, z) => x / 2 ** z * 360 - 180;\n  const latOf = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 2 ** z))) * 180 / Math.PI;\n  const colOf = (lon, z) => (lon + 180) / 360 * 2 ** z;\n  const rowOf = (lat, z) => (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z;\n  // at: [lat, lon] of the anchor, so the device can note which saved areas are in use\n  async function load(at) {\n    try {\n      const r = await fetch('/img/areas' + (at ? '?lat=' + at[0] + '&lon=' + at[1] : ''), { cache: 'no-store' });\n      if (r.ok) info = await r.json();\n    } catch (e) {}\n    return info;\n  }\n  const covers = (lat, lon) => info.areas.some(a => a.got > 0 && a.bytes > 0\n    && lat >= a.bounds[0] && lat <= a.bounds[2] && lon >= a.bounds[1] && lon <= a.bounds[3]);\n  // view: {s, w, n, e} in degrees, X(lon) and Y(lat) give screen pixels, wide is the width in pixels.\n  // live: where nothing is saved, show the state's imagery straight from its server (needs service).\n  function draw(layer, view, live) {\n    const have = layer._tiles = layer._tiles || new Map(), want = new Set();\n    live = live && info.source;\n    if (view) {\n      const dpr = Math.min(window.devicePixelRatio || 1, 2);\n      const exact = Math.log2(view.wide * dpr / 256 * 360 / (view.e - view.w));\n      const z = Math.max(live ? 8 : info.zooms[0], Math.min(info.zooms[1], Math.round(exact)));\n      const near = info.areas.filter(a => view.s < a.bounds[2] && view.n > a.bounds[0] && view.w < a.bounds[3] && view.e > a.bounds[1]);\n      const top = Math.max(0, ...near.map(a => a.maxz || info.zooms[1]));   // finest level saved around here\n      // coarser sets underneath fill in while the sharp one loads, or where it's missing\n      const levels = [...new Set([z - 2, Math.min(z, top || z), z])].filter(q => q >= (live ? 8 : info.zooms[0])).map(q => [q, live]);\n      if (live && z < info.zooms[0]) levels.push([info.zooms[0], false]);   // zoomed out: saved areas still show with no service\n      for (const [q, live] of levels) for (const v of live ? [view] : near.map(a => ({ s: Math.max(view.s, a.bounds[0]), w: Math.max(view.w, a.bounds[1]), n: Math.min(view.n, a.bounds[2]), e: Math.min(view.e, a.bounds[3]) }))) {\n        const x0 = Math.floor(colOf(v.w, q)), x1 = Math.floor(colOf(v.e, q));\n        const y0 = Math.floor(rowOf(v.n, q)), y1 = Math.floor(rowOf(v.s, q));\n        if ((x1 - x0 + 1) * (y1 - y0 + 1) > 150 || want.size > 400) continue;\n        for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {\n          const w = lonOf(x, q), e = lonOf(x + 1, q), n = latOf(y, q), s = latOf(y + 1, q);\n          const saved = q >= info.zooms[0] && near.some(a => q <= (a.maxz || info.zooms[1]) && (a.complete || !live)\n            && s < a.bounds[2] && n > a.bounds[0] && w < a.bounds[3] && e > a.bounds[1]);\n          if (!saved && !live) continue;\n          const key = q + '/' + x + '/' + y; want.add(key);\n          let im = have.get(key);\n          if (!im) {\n            im = new Image(); im.alt = ''; im.draggable = false;\n            im.onload = () => { im.style.visibility = 'visible'; layer.parentNode.classList.add('has-sat'); };\n            im.style.visibility = 'hidden';\n            im.src = saved ? '/img/t/' + key : info.source.replace('{z}', q).replace('{y}', y).replace('{x}', x);\n            have.set(key, im); layer.appendChild(im);\n          }\n          im.style.zIndex = q >= z ? 3 : q === z - 2 ? 1 : 2;\n          const l = view.X(w), t = view.Y(n);\n          im.style.left = l + 'px'; im.style.top = t + 'px';\n          im.style.width = (view.X(e) - l + 0.6) + 'px'; im.style.height = (view.Y(s) - t + 0.6) + 'px';   // overlap hides seams\n        }\n      }\n    }\n    for (const [k, im] of have) if (!want.has(k)) { im.remove(); have.delete(k); }\n    if (!have.size) layer.parentNode.classList.remove('has-sat');\n  }\n  return { load, covers, draw, get credit() { return info.credit; } };\n})();\n"
