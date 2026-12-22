# Built by build/build.py from phone-tablet/src/phone/imagery.py, version 2026-12-21m
"""BoatWatch satellite imagery: saves the State of Alaska's 50 cm imagery around chosen
anchorages while there's service, and serves it to the dashboard with no service.

Runs on the phone (imported by dash.py) and on BoatWatch Pi (build/build.py copies it to
pi/bw-pi-imagery.py). Tiles are kept in ~/bw-imagery, one small file each.

It also keeps NOAA's charted depths, rocks and obstructions (second half of this file).

The imagery is only a picture behind the swing track. Nothing here is used by the alarms.
Imagery (c) 2020 Maxar Technologies Inc., Alaska Geospatial Office, USGS. Non-commercial use.
Tiles are downloaded area by area for each boat's own use: don't put them in the public repo.
"""
import array, gzip, http.client, json, math, os, queue, re, shutil, threading, time
import urllib.parse, urllib.request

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
    if a == "chart":
        return chart_start()
    if a == "chart_stop":
        _chart_cancel.set()
        return "Stopping"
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
    if path.startswith("/img/chart"):
        return chart_web(path)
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


# ---- Chart depths, rocks and obstructions ----------------------------------------------------
# From NOAA's electronic charts (ENC Direct to GIS, public domain, not certified for navigation).
# One download covers the whole area, so it all shows with no service. It's a picture only, like the
# imagery: the alarms never use it. A download replaces the old data only if every layer came
# through complete, so rocks can't quietly go missing.
CHART_SOURCE = "https://encdirect.noaa.gov/arcgis/rest/services/encdirect"
CHART_CREDIT = "Depths and rocks: NOAA electronic charts"
CHART_FOLDER = os.path.expanduser("~/bw-chart")
CHART_BOX = (59.2, -149.8, 61.4, -145.0)       # Prince William Sound, Resurrection Bay, north Gulf
CHART_PAGE = 1000                              # most features NOAA sends at a time
CHART_IDS = 100                                # and when asking for them by number
# More detailed charts first: where one exists, it's used instead of the wider one under it
CHART_BANDS = (("enc_harbour", "Harbor"), ("enc_approach", "Approach"))
CHART_LAYERS = (("Depth_Contour_line", "contour"), ("Sounding_point", "sounding"),
                ("Underwater_Awash_Rock_point", "rock"), ("Obstruction_point", "obstruction"),
                ("Wreck_point", "wreck"), ("Pile_point", "pile"), ("Land_Area_point", "islet"),
                ("Obstruction_area", "obstruction"), ("Wreck_area", "wreck"), ("Obstruction_line", "obstruction"))
CHART_FIELDS = ("VALDCO", "Z", "VALSOU", "WATLEV", "OBJNAM", "INFORM", "CATOBS", "CATWRK", "DRVAL1", "DRVAL2")
# For the Route tab: depth areas and everything solid, painted onto a grid of about 145 ft squares
ROUTE_LAYERS = (("Depth_Area", "depth"), ("Dredged_Area", "depth"), ("Land_Area", "land"), ("Land_Area_line", "land"),
                ("Shoreline_Construction_area", "land"), ("Shoreline_Construction_line", "land"),
                ("Floating_Dock_area", "land"), ("Floating_Dock_line", "land"), ("Marine_Farm_Culture_area", "land"))
ROUTE_MUST = ("Depth_Area", "Land_Area")        # no route grid without these; the rest may be missing from a chart set
ROUTE_LAT, ROUTE_LON = 0.0004, 0.0008           # size of a square in degrees
ROUTE_PAGE = 200                                # these shapes are big, so fewer at a time
NO_DEPTH = 255
SAME_ROCK_M = 60           # a wider chart's rock this close to one on the detailed chart is the same rock

_chart_job = {"state": "idle"}
_chart_cancel = threading.Event()
_chart_meta = [None]


def feet(m):
    """Charted meters back to feet. NOAA cuts its feet and fathoms down to 0.1 m, so this puts back
    at most that much and otherwise rounds to the shallow side."""
    return None if m is None else math.floor(m * 3.28084 + 0.35)


def chart_cell(lat, lon):
    return int(math.floor(lat * 10 + 1e-9)), int(math.floor((lon + 180) * 5 + 1e-9))


def _inside(lat, lon, rings):
    """Whether a position is inside a polygon (even-odd, so holes count as outside)."""
    hit = False
    for r in rings:
        for i in range(len(r) - 1):
            (x1, y1), (x2, y2) = r[i][:2], r[i + 1][:2]
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


class _Cover:
    """Where a set of charts exists."""
    def __init__(self, polys):
        self.polys = [(min(p[0] for r in g for p in r), min(p[1] for r in g for p in r),
                       max(p[0] for r in g for p in r), max(p[1] for r in g for p in r), g) for g in polys if g]

    def __contains__(self, at):
        lat, lon = at
        return any(w <= lon <= e and s <= lat <= n and _inside(lat, lon, g) for w, s, e, n, g in self.polys)


def _chart_get(path, job, **q):
    q["f"] = "json"
    url = CHART_SOURCE + path + "?" + urllib.parse.urlencode(q)
    err = None
    for i in range(TRIES):
        if _chart_cancel.is_set():
            raise OSError("stopped")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                job["bytes"] += len(b)
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
            j = json.loads(b)
            if "error" in j:
                raise OSError("NOAA's chart server answered: %s" % j["error"].get("message"))
            return j
        except (OSError, ValueError, http.client.HTTPException, EOFError) as e:
            err = e
            _chart_cancel.wait(1 + 3 * i)
    raise OSError("no answer from NOAA's chart server (%s)" % (getattr(err, "reason", None) or err))


def _chart_layer(service, layer, job, size=CHART_PAGE, **more):
    """Every feature of one layer in our area, a page at a time."""
    s, w, n, e = CHART_BOX
    info = _chart_get("/%s/MapServer/%d" % (service, layer), job)
    names = [f["name"] for f in info["fields"]]
    oid = next(f["name"] for f in info["fields"] if f["type"] == "esriFieldTypeOID")
    q = {"where": "1=1", "geometry": "%s,%s,%s,%s" % (w, s, e, n), "geometryType": "esriGeometryEnvelope",
         "inSR": 4326, "spatialRel": "esriSpatialRelIntersects"}
    path = "/%s/MapServer/%d/query" % (service, layer)
    total, got = _chart_get(path, job, returnCountOnly="true", **q)["count"], 0
    fields = ",".join(f for f in CHART_FIELDS + ("CATCOV",) if f in names) or oid
    while got < total:
        page = _chart_get(path, job, outSR=4326, geometryPrecision=5, outFields=fields, orderByFields=oid,
                          resultOffset=got, resultRecordCount=size, **dict(q, **more)).get("features") or []
        if not page:
            break
        got += len(page)
        yield from page
    if not got and total:                      # NOAA sends nothing page by page for some layers: ask by number
        ids = _chart_get(path, job, returnIdsOnly="true", **q).get("objectIds") or []
        for i in range(0, len(ids), CHART_IDS):
            page = _chart_get(path, job, outSR=4326, geometryPrecision=5, outFields=fields,
                              objectIds=",".join(map(str, ids[i:i + CHART_IDS])), **more).get("features") or []
            got += len(page)
            yield from page
    if got != total:
        raise OSError("NOAA sent %d of %d features in layer %s" % (got, total, info.get("name", layer)))


class _Grid:
    """What the chart promises about every square, for finding a route. Two numbers each, in feet at low tide:
    low:  the least depth the chart allows for there (255: no detailed chart, or not surveyed)
    top:  the most that can be there if it's shallow. 0 land or dries, 1 a rock or obstruction of unknown
          depth, 2 to 60 a charted shallow spot, 255 nothing shallow known.
    Every square a shape touches counts as that shape, so errors go to the safe side."""
    def __init__(self):
        s, w, n, e = CHART_BOX
        self.s, self.w = s, w
        self.rows, self.cols = int(round((n - s) / ROUTE_LAT)), int(round((e - w) / ROUTE_LON))
        self.low = bytearray(b"\xff") * (self.rows * self.cols)
        self.top = bytearray(b"\xff") * (self.rows * self.cols)

    def _spans(self, rings):
        """(first, last + 1) index of each run of squares whose middle is inside the shape."""
        rows, cols, s, w = self.rows, self.cols, self.s, self.w
        hits = {}
        for g in rings:
            x1, y1 = (g[0] - w) / ROUTE_LON - 0.5, (g[1] - s) / ROUTE_LAT - 0.5
            for i in range(2, len(g), 2):
                x2, y2 = (g[i] - w) / ROUTE_LON - 0.5, (g[i + 1] - s) / ROUTE_LAT - 0.5
                a, b = math.ceil(min(y1, y2)), math.ceil(max(y1, y2))
                if a < b:
                    k = (x2 - x1) / (y2 - y1)
                    for y in range(max(a, 0), min(b, rows)):
                        hits.setdefault(y, []).append(x1 + (y - y1) * k)
                x1, y1 = x2, y2
        for y, xs in hits.items():
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                a, b = max(0, math.ceil(xs[i])), min(cols, math.ceil(xs[i + 1]))
                if a < b:
                    yield y * cols + a, y * cols + b

    def paint(self, rings, low, top):
        for a, b in self._spans(rings):
            self.low[a:b] = bytes((low,)) * (b - a)
            self.top[a:b] = bytes((top,)) * (b - a)

    def edge(self, rings, low, top):
        """Every square the outline passes through, keeping the shallower of what's there and this."""
        for g in rings:
            x1, y1 = (g[0] - self.w) / ROUTE_LON, (g[1] - self.s) / ROUTE_LAT
            self._mark(int(y1 // 1), int(x1 // 1), low, top)
            for i in range(2, len(g), 2):
                x2, y2 = (g[i] - self.w) / ROUTE_LON, (g[i + 1] - self.s) / ROUTE_LAT
                n = int(max(abs(x2 - x1), abs(y2 - y1)) * 3) + 1
                for k in range(1, n + 1):
                    self._mark(int((y1 + (y2 - y1) * k / n) // 1), int((x1 + (x2 - x1) * k / n) // 1), low, top)
                x1, y1 = x2, y2

    def _mark(self, y, x, low, top):
        if 0 <= y < self.rows and 0 <= x < self.cols:
            i = y * self.cols + x
            if self.low[i] > low:
                self.low[i] = low
            if self.top[i] > top:
                self.top[i] = top

    def danger(self, lat, lon, ft):
        """A rock, wreck, obstruction or shallow sounding. ft None: depth unknown."""
        self._mark(int((lat - self.s) / ROUTE_LAT // 1), int((lon - self.w) / ROUTE_LON // 1), 255, 1 if ft is None else min(254, max(1, ft)))

    def danger_area(self, rings, ft, closed):
        top = 1 if ft is None else min(254, max(1, ft))
        if closed:
            for a, b in self._spans(rings):
                self.top[a:b] = bytes(v if v < top else top for v in self.top[a:b])
        self.edge(rings, 255, top)


def _flat(parts):
    """A shape's rings as arrays of lon, lat, lon, lat... (far smaller in memory than lists)."""
    return [array.array("d", (v for p in r for v in p[:2])) for r in parts if len(r) > 1]


def _route_grid(job, layers, outlines, dangers, areas):
    """Wider charts first, then the detailed charts over them, then everything known to be shallow."""
    grid = _Grid()
    for band in ("Approach", "Harbor"):
        shapes = {"depth": [], "land": []}
        for service, name, layer, suffix, kind in layers:
            if name != band:
                continue
            for f in _chart_layer(service, layer, job, size=ROUTE_PAGE, maxAllowableOffset=0.0001):
                g, a = f.get("geometry") or {}, f["attributes"]
                parts = _flat(g.get("rings") or g.get("paths") or [])
                if parts and kind == "land":
                    shapes["land"].append((parts, "rings" in g))
                elif parts:
                    low, top = feet(a.get("DRVAL1")), feet(a.get("DRVAL2"))
                    low = max(0, min(254, low or 0))
                    shapes["depth"].append((low, NO_DEPTH if top is None or top > 60 else max(0, top), parts))
            job["done"] += 1
        if band == "Approach" and not (shapes["depth"] and shapes["land"]):
            raise OSError("NOAA sent no depth areas or land, so nothing was changed")
        if band == "Harbor":
            for g in outlines:
                grid.paint(_flat(g), NO_DEPTH, NO_DEPTH)
        shapes["depth"].sort(key=lambda x: -x[0])          # shallower ones last, so they win where charts overlap
        for low, top, parts in shapes["depth"]:
            grid.paint(parts, low, top)
        for low, top, parts in shapes["depth"]:
            grid.edge(parts, low, top)
        for parts, closed in shapes["land"]:
            if closed:
                grid.paint(parts, 0, 0)
            grid.edge(parts, 0, 0)
    for la, lo, ft in dangers:
        grid.danger(la, lo, ft)
    for parts, ft, closed in areas:
        grid.danger_area(parts, ft, closed)
    return grid


def _chart_words(a):
    out = []
    for k in ("OBJNAM", "CATOBS", "CATWRK", "INFORM"):
        v = str(a.get(k) or "").replace("(test)", "").strip()
        if v and v not in out:
            out.append(v)
    return ". ".join(out)[:120]


def _chart_build(job):
    """Download every layer and sort it into small squares. Returns (squares, facts about it)."""
    cells, n = {}, {"contour": 0, "sounding": 0, "hazard": 0}
    put = lambda c, k, v: cells.setdefault(c, {}).setdefault(k, []).append(v)
    ix = lambda v: int(round(v * 1e5))
    layers = []
    for service, name in CHART_BANDS:
        have = {x["name"]: x["id"] for x in _chart_get("/%s/MapServer" % service, job)["layers"]}
        for suffix, kind in CHART_LAYERS:
            if name + "." + suffix not in have:
                raise OSError("NOAA's charts no longer have a layer called %s, so nothing was changed" % suffix)
            layers.append((service, name, have[name + "." + suffix], suffix, kind))
    route = []
    for service, name in CHART_BANDS:
        have = {x["name"]: x["id"] for x in _chart_get("/%s/MapServer" % service, job)["layers"]}
        for suffix, kind in ROUTE_LAYERS:
            if name + "." + suffix in have:
                route.append((service, name, have[name + "." + suffix], suffix, kind))
            elif suffix in ROUTE_MUST:
                raise OSError("NOAA's charts no longer have a layer called %s, so nothing was changed" % suffix)
    dangers, danger_areas = [], []
    cover = {}
    have = {x["name"]: x["id"] for x in _chart_get("/enc_coverage/MapServer", job)["layers"]}
    for _, name in CHART_BANDS:
        cover[name] = [f["geometry"]["rings"] for f in _chart_layer("enc_coverage", have[name + ".Coverage_area"], job, maxAllowableOffset=0.0005)
                       if "no coverage" not in str(f["attributes"].get("CATCOV")).lower()]
    if not cover["Approach"]:
        raise OSError("NOAA sent no chart outlines, so nothing was changed")
    detailed = _Cover(cover["Harbor"])
    near = {}                                  # hazards on the detailed charts, by position
    job["total"] = len(layers) + len(route) + 1
    areas_n = 0
    for step, (service, band, layer, suffix, kind) in enumerate(layers):
        job["done"] = step
        wide = band == "Approach"
        more = {"maxAllowableOffset": 0.00003} if suffix.endswith("_line") or suffix.endswith("_area") else {}
        for f in _chart_layer(service, layer, job, **more):
            a, g = f["attributes"], f.get("geometry") or {}
            if kind == "contour":
                ft = feet(a.get("VALDCO"))
                n["contour"] += 1
                for path in g.get("paths") or []:
                    run, at = None, None
                    for p, q in zip(path, path[1:]):
                        mla, mlo = (p[1] + q[1]) / 2, (p[0] + q[0]) / 2
                        c = None if wide and (mla, mlo) in detailed else chart_cell(mla, mlo)
                        if c != at:
                            run, at = None, c
                            if c is not None:
                                run = array.array("i", (ix(p[1]), ix(p[0])))
                                put(c, "c", (ft, run))
                        if run is not None:
                            run.extend((ix(q[1]), ix(q[0])))
            elif kind == "sounding":
                if a.get("Z") is not None and not (wide and (g["y"], g["x"]) in detailed):
                    put(chart_cell(g["y"], g["x"]), "s", (ix(g["y"]), ix(g["x"]), feet(a["Z"])))
                    n["sounding"] += 1
                    if feet(a["Z"]) < 60:
                        dangers.append((g["y"], g["x"], feet(a["Z"])))
            elif "x" in g:
                la, lo = g["y"], g["x"]
                k = (int(la * 1000), int(lo * 500))
                if not wide:
                    near.setdefault(k, []).append((la, lo))
                elif (la, lo) in detailed and any(
                        math.hypot((la - b) * 111200, (lo - c) * 111200 * math.cos(math.radians(la))) < SAME_ROCK_M
                        for i in (-1, 0, 1) for j in (-1, 0, 1) for b, c in near.get((k[0] + i, k[1] + j), ())):
                    continue
                put(chart_cell(la, lo), "h", (ix(la), ix(lo), kind, a.get("WATLEV"), feet(a.get("VALSOU")), _chart_words(a)))
                n["hazard"] += 1
                dangers.append((la, lo, feet(a.get("VALSOU"))))
            else:
                rings = g.get("rings") or g.get("paths") or []
                pts = [p for r in rings for p in r]
                if not pts or (wide and all((p[1], p[0]) in detailed for p in pts)):
                    continue
                danger_areas.append((_flat(rings), feet(a.get("VALSOU")), "rings" in g))
                areas_n += 1
                n["hazard"] += 1
                item = (areas_n, kind, a.get("WATLEV"), feet(a.get("VALSOU")), _chart_words(a), 1 if "rings" in g else 0,
                        [[v for p in r for v in (ix(p[1]), ix(p[0]))] for r in rings])
                i0, j0 = chart_cell(min(p[1] for p in pts), min(p[0] for p in pts))
                i1, j1 = chart_cell(max(p[1] for p in pts), max(p[0] for p in pts))
                for i in range(i0, i1 + 1):
                    for j in range(j0, j1 + 1):
                        put((i, j), "a", item)
    if not n["sounding"] or not n["contour"] or not n["hazard"]:
        raise OSError("NOAA sent no depths or rocks, so nothing was changed")
    job["done"] = len(layers)
    grid = _route_grid(job, route, cover["Harbor"], dangers, danger_areas)
    return cells, grid, {"v": 2, "grid": {"s": grid.s, "w": grid.w, "dlat": ROUTE_LAT, "dlon": ROUTE_LON, "rows": grid.rows, "cols": grid.cols}, "date": int(time.time()), "contours": n["contour"], "soundings": n["sounding"],
                   "hazards": n["hazard"], "cover": cover["Harbor"] + cover["Approach"], "credit": CHART_CREDIT}


def _chart_run(job):
    new, old = CHART_FOLDER + ".new", CHART_FOLDER + ".old"
    try:
        shutil.rmtree(new, ignore_errors=True)
        cells, grid, meta = _chart_build(job)
        os.makedirs(new)
        with gzip.open(os.path.join(new, "grid.gz"), "wb", compresslevel=6) as f:
            f.write(grid.low)
            f.write(grid.top)
        del grid
        for (i, j), c in cells.items():
            if "c" in c:
                c["c"] = [[ft] + run.tolist() for ft, run in c["c"]]
            with open(os.path.join(new, "%d_%d" % (i, j)), "w", encoding="utf-8") as f:
                json.dump(c, f, separators=(",", ":"))
        meta["size"] = sum(os.path.getsize(os.path.join(new, x)) for x in os.listdir(new))
        with open(os.path.join(new, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, separators=(",", ":"))
        shutil.rmtree(old, ignore_errors=True)
        if os.path.isdir(CHART_FOLDER):
            os.replace(CHART_FOLDER, old)
        os.replace(new, CHART_FOLDER)
        shutil.rmtree(old, ignore_errors=True)
        _chart_meta[0] = None
        msg, state = "Chart saved: {:,} depths, {:,} rocks and obstructions. It shows with no service, and the Route tab can use it.".format(
            meta["soundings"], meta["hazards"]), "done"
    except Exception as e:
        kept = " The chart you had is still there." if os.path.isdir(CHART_FOLDER) else ""
        if _chart_cancel.is_set():
            msg, state = "Stopped." + kept, "stopped"
        else:
            msg, state = "Chart not downloaded: %s.%s" % (e, kept), "error"
        shutil.rmtree(new, ignore_errors=True)
    job.update(state=state, msg=msg)


def chart_start():
    global _chart_job
    with _lock:
        if _chart_job["state"] == "running":
            return "Already downloading the chart"
        if shutil.disk_usage(os.path.expanduser("~")).free < KEEP_FREE + 100_000_000:
            return "Not enough free storage: needs about 300 MB free."
        _chart_cancel.clear()
        _chart_job = {"state": "running", "done": 0, "total": len(CHART_BANDS) * (len(CHART_LAYERS) + len(ROUTE_LAYERS)) + 1, "bytes": 0, "msg": ""}
        threading.Thread(target=_chart_run, args=(_chart_job,), daemon=True).start()
    return "Downloading depths and rocks"


def chart_info():
    if _chart_meta[0] is None:
        try:
            with open(os.path.join(CHART_FOLDER, "meta.json"), encoding="utf-8") as f:
                _chart_meta[0] = json.load(f)
        except (OSError, ValueError):
            return {"job": dict(_chart_job)}
    return dict(_chart_meta[0], job=dict(_chart_job))


def chart_web(path):
    """/img/chart (what's saved, progress) and /img/chart/<row>/<column> (one square)."""
    if path == "/img/chart/grid":              # for the Route tab
        try:
            with open(os.path.join(CHART_FOLDER, "grid.gz"), "rb") as f:
                return 200, f.read(), "application/octet-stream", "max-age=604800"
        except OSError:
            return 404, b"", "text/plain", "no-store"
    m = re.fullmatch(r"/img/chart/(\d{1,4})/(\d{1,4})", path)
    if not m:
        return 200, json.dumps(chart_info(), separators=(",", ":")).encode(), "application/json", "no-store"
    try:
        with open(os.path.join(CHART_FOLDER, "%d_%d" % tuple(map(int, m.groups()))), "rb") as f:
            return 200, f.read(), "application/json", "max-age=604800"
    except OSError:
        return 200, b"{}", "application/json", "no-store"


# The dashboard's imagery script (phone/web/imagery.js)
PAGE_JS = '// Saved satellite imagery behind a map. Used by the dashboard\'s swing track (phone and Pi).\n// Tiles are <img> elements in their own layer, moved rather than remade on each redraw, so\n// they don\'t flicker every time new readings come in.\nwindow.BWImagery = (function () {\n  let info = { areas: [], zooms: [14, 18], credit: \'\' };\n  const lonOf = (x, z) => x / 2 ** z * 360 - 180;\n  const latOf = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 2 ** z))) * 180 / Math.PI;\n  const colOf = (lon, z) => (lon + 180) / 360 * 2 ** z;\n  const rowOf = (lat, z) => (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z;\n  // at: [lat, lon] of the anchor, so the device can note which saved areas are in use\n  async function load(at) {\n    try {\n      const r = await fetch(\'/img/areas\' + (at ? \'?lat=\' + at[0] + \'&lon=\' + at[1] : \'\'), { cache: \'no-store\' });\n      if (r.ok) info = await r.json();\n    } catch (e) {}\n    return info;\n  }\n  const covers = (lat, lon) => info.areas.some(a => a.got > 0 && a.bytes > 0\n    && lat >= a.bounds[0] && lat <= a.bounds[2] && lon >= a.bounds[1] && lon <= a.bounds[3]);\n  // view: {s, w, n, e} in degrees, X(lon) and Y(lat) give screen pixels, wide is the width in pixels.\n  // live: where nothing is saved, show the state\'s imagery straight from its server (needs service).\n  function draw(layer, view, live) {\n    const have = layer._tiles = layer._tiles || new Map(), want = new Set();\n    live = live && info.source;\n    if (view) {\n      const dpr = Math.min(window.devicePixelRatio || 1, 2);\n      const exact = Math.log2(view.wide * dpr / 256 * 360 / (view.e - view.w));\n      const z = Math.max(live ? 8 : info.zooms[0], Math.min(info.zooms[1], Math.round(exact)));\n      const near = info.areas.filter(a => view.s < a.bounds[2] && view.n > a.bounds[0] && view.w < a.bounds[3] && view.e > a.bounds[1]);\n      const top = Math.max(0, ...near.map(a => a.maxz || info.zooms[1]));   // finest level saved around here\n      // coarser sets underneath fill in while the sharp one loads, or where it\'s missing\n      const levels = [...new Set([z - 2, Math.min(z, top || z), z])].filter(q => q >= (live ? 8 : info.zooms[0])).map(q => [q, live]);\n      if (live && z < info.zooms[0]) levels.push([info.zooms[0], false]);   // zoomed out: saved areas still show with no service\n      for (const [q, live] of levels) for (const v of live ? [view] : near.map(a => ({ s: Math.max(view.s, a.bounds[0]), w: Math.max(view.w, a.bounds[1]), n: Math.min(view.n, a.bounds[2]), e: Math.min(view.e, a.bounds[3]) }))) {\n        const x0 = Math.floor(colOf(v.w, q)), x1 = Math.floor(colOf(v.e, q));\n        const y0 = Math.floor(rowOf(v.n, q)), y1 = Math.floor(rowOf(v.s, q));\n        if ((x1 - x0 + 1) * (y1 - y0 + 1) > 150 || want.size > 400) continue;\n        for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {\n          const w = lonOf(x, q), e = lonOf(x + 1, q), n = latOf(y, q), s = latOf(y + 1, q);\n          const saved = q >= info.zooms[0] && near.some(a => q <= (a.maxz || info.zooms[1]) && (a.complete || !live)\n            && s < a.bounds[2] && n > a.bounds[0] && w < a.bounds[3] && e > a.bounds[1]);\n          if (!saved && !live) continue;\n          const key = q + \'/\' + x + \'/\' + y; want.add(key);\n          let im = have.get(key);\n          if (!im) {\n            im = new Image(); im.alt = \'\'; im.draggable = false;\n            im.onload = () => { im.style.visibility = \'visible\'; layer.parentNode.classList.add(\'has-sat\'); };\n            im.style.visibility = \'hidden\';\n            im.src = saved ? \'/img/t/\' + key : info.source.replace(\'{z}\', q).replace(\'{y}\', y).replace(\'{x}\', x);\n            have.set(key, im); layer.appendChild(im);\n          }\n          im.style.zIndex = q >= z ? 3 : q === z - 2 ? 1 : 2;\n          const l = view.X(w), t = view.Y(n);\n          im.style.left = l + \'px\'; im.style.top = t + \'px\';\n          im.style.width = (view.X(e) - l + 0.6) + \'px\'; im.style.height = (view.Y(s) - t + 0.6) + \'px\';   // overlap hides seams\n        }\n      }\n    }\n    for (const [k, im] of have) if (!want.has(k)) { im.remove(); have.delete(k); }\n    if (!have.size) layer.parentNode.classList.remove(\'has-sat\');\n  }\n  return { load, covers, draw, get credit() { return info.credit; } };\n})();\n\n// Charted depths, rocks and obstructions (NOAA), drawn as SVG over the imagery on the Map tab and the\n// swing track. The device keeps them in squares 0.1 degree by 0.2; this loads the ones in view.\nwindow.BWChart = (function () {\n  let meta = null;\n  const cells = new Map();                       // \'row/column\' -> its contents, or null while loading\n  const HAZ = \'#ff6b6b\', DEEP = 60;              // hazards with more water than this over them are drawn faint\n  async function load() {\n    try {\n      const r = await fetch(\'/img/chart\', { cache: \'no-store\' });\n      if (r.ok) { const m = await r.json(); if (!meta || m.date !== meta.date) cells.clear(); meta = m; }\n    } catch (e) {}\n    return meta;\n  }\n  const ready = () => !!(meta && meta.date);\n  function keys(v) {\n    const out = [], a = Math.floor(v.s * 10 + 1e-9), b = Math.floor(v.n * 10 + 1e-9), c = Math.floor((v.w + 180) * 5 + 1e-9), d = Math.floor((v.e + 180) * 5 + 1e-9);\n    if ((b - a + 1) * (d - c + 1) > 40) return out;\n    for (let i = a; i <= b; i++) for (let j = c; j <= d; j++) out.push(i + \'/\' + j);\n    return out;\n  }\n  // Loads the squares a view needs, then calls again() so the page can redraw. True when all are here.\n  function need(v, again) {\n    if (!ready()) return false;\n    let all = true;\n    for (const k of keys(v)) {\n      if (cells.get(k)) continue;\n      all = false;\n      if (cells.has(k)) continue;\n      cells.set(k, null);\n      fetch(\'/img/chart/\' + k + \'?v=\' + meta.date).then(r => r.ok ? r.json() : Promise.reject()).then(c => { cells.set(k, c); again(); })\n        .catch(() => setTimeout(() => cells.delete(k), 5000));\n    }\n    return all;\n  }\n  const inView = v => keys(v).map(k => cells.get(k)).filter(Boolean);\n  const x5 = s => s.replace(/[&<>"]/g, c => ({ \'&\': \'&amp;\', \'<\': \'&lt;\', \'>\': \'&gt;\', \'"\': \'&quot;\' }[c]));\n  // v: {s, w, n, e} in degrees; X(lon), Y(lat) give drawing units; px: drawing units per screen pixel; nm: width shown\n  function svg(v, X, Y, px, nm) {\n    if (!ready() || nm > 10) return \'\';\n    const f = n => (+n).toFixed(px < 0.02 ? 5 : 2), cs = inView(v), lines = { a: \'\', b: \'\', c: \'\', d: \'\' };\n    const labels = new Map(), words = (x, y, t, size, fill, anchor) => \'<text x="\' + f(x) + \'" y="\' + f(y) + \'" text-anchor="\' + (anchor || \'middle\') + \'" style="font-size:\' + f(size * px) + \'px;fill:\' + fill + \'!important;paint-order:stroke;stroke:#0b1118;stroke-width:\' + f(3 * px) + \'px;stroke-linejoin:round">\' + t + \'</text>\';\n    const bin = (x, y, size) => Math.floor(x / px / size) + \',\' + Math.floor(y / px / size);\n    let h = \'\', all = \'\', txt = \'\';\n    for (const c of cs) for (const l of c.c || []) {\n      let d = \'\', len = 0, ox, oy, mid = null; const n = (l.length - 1) / 2;\n      for (let i = 0; i < n; i++) {\n        const x = X(l[2 + 2 * i] / 1e5), y = Y(l[1 + 2 * i] / 1e5);\n        d += (i ? \'L\' : \'M\') + f(x) + \' \' + f(y);\n        if (i) len += Math.hypot(x - ox, y - oy);\n        if (i === n >> 1) mid = [x, y];\n        ox = x; oy = y;\n      }\n      all += d; lines[l[0] <= 0 ? \'a\' : l[0] <= 30 ? \'b\' : l[0] <= 60 ? \'c\' : \'d\'] += d;\n      if (mid && l[0] > 0 && len > 70 * px) { const k = bin(mid[0], mid[1], 90); if (!labels.has(k)) labels.set(k, [mid, l[0]]); }\n    }\n    const path = (d, col, w, o) => d ? \'<path d="\' + d + \'" fill="none" stroke="\' + col + \'" stroke-width="\' + f(w * px) + \'" stroke-opacity="\' + (o || 1) + \'" stroke-linejoin="round"/>\' : \'\';\n    h += path(all, \'#0b1118\', 3.4, 0.5) + path(lines.d, \'#6f9fd0\', 1) + path(lines.c, \'#6fb8f0\', 1.3) + path(lines.b, \'#8fe0ff\', 1.8) + path(lines.a, \'#d8c07a\', 1.4);\n    // Foul ground and other hazard areas\n    const seen = new Set();\n    for (const c of cs) for (const a of c.a || []) {\n      if (seen.has(a[0])) continue; seen.add(a[0]);\n      const deep = a[3] != null && a[3] > DEEP, o = deep ? 0.4 : 1;\n      const d = a[6].map(r => { let s = \'\'; for (let i = 0; i < r.length; i += 2) s += (i ? \'L\' : \'M\') + f(X(r[i + 1] / 1e5)) + \' \' + f(Y(r[i] / 1e5)); return s + (a[5] ? \'Z\' : \'\'); }).join(\'\');\n      h += \'<path d="\' + d + \'" fill="\' + (a[5] ? HAZ : \'none\') + \'" fill-rule="evenodd" fill-opacity="\' + 0.2 * o + \'" stroke="\' + HAZ + \'" stroke-opacity="\' + o + \'" stroke-width="\' + f(1.4 * px) + \'" stroke-dasharray="\' + f(4 * px) + \' \' + f(3 * px) + \'"/>\';\n    }\n    // Depths. Where they\'d overlap, the shallowest one is shown.\n    if (nm <= 5) {\n      const best = new Map();\n      for (const c of cs) for (const s of c.s || []) { const x = X(s[1] / 1e5), y = Y(s[0] / 1e5), k = bin(x, y, 34), o = best.get(k); if (!o || s[2] < o[2]) best.set(k, [x, y, s[2]]); }\n      for (const [x, y, d] of best.values()) txt += words(x, y + 4 * px, d, 12, d <= 12 ? \'#ffd479\' : \'#fff\');\n    }\n    for (const [m, d] of labels.values()) txt += words(m[0], m[1] + 3 * px, d, 10, \'#a9dcff\');\n    // Rocks, wrecks and obstructions, over everything else\n    const r = (nm < 1.5 ? 6 : nm < 4 ? 4.5 : 3) * px, did = new Set(); let dark = \'\', red = \'\', dim = \'\';\n    for (const c of cs) for (const z of c.h || []) {\n      const x = X(z[1] / 1e5), y = Y(z[0] / 1e5), deep = z[4] != null && z[4] > DEEP;\n      if (nm > 3) { const k = bin(x, y, 8); if (did.has(k)) continue; did.add(k); }\n      const M = (a, b) => \'M\' + f(x + a * r) + \' \' + f(y + b * r), l = (a, b) => \'l\' + f(a * r) + \' \' + f(b * r), ring = M(-1.35, 0) + \'a\' + f(1.35 * r) + \' \' + f(1.35 * r) + \' 0 1 0 \' + f(2.7 * r) + \' 0a\' + f(1.35 * r) + \' \' + f(1.35 * r) + \' 0 1 0 \' + f(-2.7 * r) + \' 0\';\n      const plus = M(-1, 0) + l(2, 0) + M(0, -1) + l(0, 2), up = z[3] === 1 || z[3] === 2;\n      const d = z[2] === \'wreck\' ? M(-1.4, 0) + l(2.8, 0) + M(0, -1) + l(0, 2) + M(-0.7, -0.6) + l(0, 1.2) + M(0.7, -0.6) + l(0, 1.2)\n        : z[2] === \'islet\' || up ? M(0, -1) + l(1, 1.7) + l(-2, 0) + \'Z\' : z[2] === \'pile\' ? M(-0.6, -0.6) + l(1.2, 0) + l(0, 1.2) + l(-1.2, 0) + \'Z\'\n        : z[2] === \'obstruction\' ? ring + M(-0.5, 0) + l(1, 0) : z[3] === 3 ? plus : plus + M(-0.7, -0.7) + l(1.4, 1.4) + M(-0.7, 0.7) + l(1.4, -1.4);\n      dark += d; if (deep) dim += d; else red += d;\n      if (z[4] != null && nm < 2 && !deep) txt += words(x + 1.6 * r, y + 4 * px, z[4], 11, HAZ, \'start\');\n    }\n    return \'<g class="chart" pointer-events="none">\' + h + path(dark, \'#0b1118\', 4.5, 0.75) + path(dim, HAZ, 1.5, 0.5) + path(red, HAZ, 2) + txt + \'</g>\';\n  }\n  const LEVEL = { 1: \'partly above water\', 2: \'always above water\', 3: \'always underwater\', 4: \'covers and uncovers with the tide\', 5: \'awash at low tide\', 6: \'floods at times\', 7: \'floating\' };\n  function say(kind, level, ft, more, area) {\n    const what = { rock: \'Rock\', wreck: \'Wreck\', pile: \'Piling\', islet: \'Islet or rock above water\', obstruction: area ? \'Foul ground or obstruction area\' : \'Obstruction\' }[kind];\n    more = (more || \'\').split(\'. \').filter(t => t && !/^(foul area|foul ground)$/i.test(t)).join(\'. \');\n    return what + (kind !== \'islet\' && LEVEL[level] && !(area && level === 3) ? \', \' + LEVEL[level] : \'\') + (ft != null && ft > 0 ? \', \' + ft + \' ft over it at low tide\' : level === 3 && ft == null ? \', depth unknown\' : \'\') + (more ? \'. \' + more : \'\');\n  }\n  const FT = 364812;\n  function gap(a, lat, lon, k) {               // ft from a position to a hazard area (0 inside), and where\n    let best = [Infinity, 0, 0], inside = false;\n    for (const r of a[6]) for (let i = 0; i + 3 < r.length; i += 2) {\n      const x1 = (r[i + 1] / 1e5 - lon) * k, y1 = (r[i] / 1e5 - lat) * FT, x2 = (r[i + 3] / 1e5 - lon) * k, y2 = (r[i + 2] / 1e5 - lat) * FT;\n      const L = (x2 - x1) ** 2 + (y2 - y1) ** 2, t = L ? Math.max(0, Math.min(1, -(x1 * (x2 - x1) + y1 * (y2 - y1)) / L)) : 0, x = x1 + t * (x2 - x1), y = y1 + t * (y2 - y1), d = Math.hypot(x, y);\n      if (d < best[0]) best = [d, x, y];\n      if (a[5] && (y1 > 0) !== (y2 > 0) && 0 < (x2 - x1) * -y1 / (y2 - y1) + x1) inside = !inside;\n    }\n    return inside ? [0, 0, 0] : best;\n  }\n  // The closest charted hazard within `reach` ft that has 60 ft or less over it (or an unknown depth)\n  function nearest(lat, lon, reach) {\n    const k = FT * Math.cos(lat * Math.PI / 180), v = { s: lat - reach / FT, n: lat + reach / FT, w: lon - reach / k, e: lon + reach / k };\n    let b = null;\n    const tryit = (d, x, y, text) => { if (d <= reach && (!b || d < b.ft)) b = { ft: d, bearing: (Math.atan2(x, y) * 180 / Math.PI + 360) % 360, text }; };\n    for (const c of inView(v)) {\n      for (const z of c.h || []) if (!(z[4] > DEEP)) { const x = (z[1] / 1e5 - lon) * k, y = (z[0] / 1e5 - lat) * FT; tryit(Math.hypot(x, y), x, y, say(z[2], z[3], z[4], z[5])); }\n      for (const a of c.a || []) if (!(a[3] > DEEP)) { const g = gap(a, lat, lon, k); tryit(g[0], g[1], g[2], say(a[1], a[2], a[3], a[4], true)); }\n    }\n    return b;\n  }\n  // Whether NOAA has a chart detailed enough to show rocks at a position\n  function covered(lat, lon) {\n    return !!(meta && meta.cover && meta.cover.some(g => {\n      let hit = false;\n      for (const r of g) for (let i = 0; i + 1 < r.length; i++) {\n        const [x1, y1] = r[i], [x2, y2] = r[i + 1];\n        if ((y1 > lat) !== (y2 > lat) && lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1) hit = !hit;\n      }\n      return hit;\n    }));\n  }\n  return { load, ready, need, svg, nearest, covered, keys, get info() { return meta; } };\n})();\n'
