#!/usr/bin/env python3
"""BoatWatch: compare your logged wind with the NWS marine zone forecast.

What it does, automatically:
  1. Reads your BoatLog CSV files (wind_*.csv, anchor_*.csv) and any GPX tracks.
  2. Averages wind into hourly values and corrects to the 10 m height the
     forecast uses.
  3. Works out whether each hour was in open water or tucked in a cove, by
     measuring the open-water fetch upwind of you against the real coastline.
  4. Finds the NWS coastal marine zone you were in (or the closest one).
  5. Downloads every archived Coastal Waters Forecast for that zone and
     matches each hour to what was forecast, at every lead time.
  6. Writes tables showing how trustworthy the forecast is, and, if you keep a
     trips.csv with ratings, which forecasts usually mean a bad trip.

Install once:   pip install pandas shapely pyproj pyshp requests
Run:            python bw-tool-forecast-check.py BoatLog
                python bw-tool-forecast-check.py BoatLog --trips trips.csv --height 3.5

trips.csv (optional), one row per trip:
    date,rating,turned_back,notes
    2026-07-18,4,n,nice morning, bumpy ride home
    2026-07-25,1,y,turned back at Perry Island
  rating: 1 (miserable) to 5 (perfect). zone column optional (e.g. PKZ726).

Data sources (internet needed only when you run it; results are cached):
  Forecast archive: Iowa Environmental Mesonet NWS text archive
  Marine zones:     NWS coastal marine zone shapefile
  Coastline:        OpenStreetMap coastline through the Overpass API
"""
import argparse, csv, glob, io, json, math, os, re, sys, time, zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests
import shapefile  # pyshp
from pyproj import Transformer
from shapely.geometry import LineString, Point, shape
from shapely.strtree import STRtree

# ---------------------------------------------------------------- settings
ANEMOMETER_HEIGHT_M = 3.0   # height of the WS3900 sensor above the water
SEA_ROUGHNESS_M = 0.0002    # typical open-water roughness for the height correction
MIN_SAMPLES_PER_HOUR = 10   # hours with fewer wind readings are skipped
POSITION_MAX_GAP_MIN = 20   # a GPS fix this close in time counts for a wind reading
MAX_SOG_KT = None           # e.g. 2.0 to use only anchored/drifting hours
FETCH_MAX_KM = 20.0         # rays stop here; more fetch than this counts as fully open
OPEN_FETCH_KM = 5.0         # upwind fetch at or above this = open water
SHELTER_FETCH_KM = 1.0      # upwind fetch below this = sheltered (cove)
ZONE_MAX_DIST_KM = 30.0     # nearest zone must be within this
BAD_TRIP_RATING = 2         # ratings at or below this count as a bad trip
DECISION_HOUR = 6           # trips are judged on the last forecast issued before this local hour
TRIP_DAY_HOURS = (6, 18)    # the part of the trip day the forecast is judged on

ZONE_SHAPEFILE_URL = "https://www.weather.gov/source/gis/Shapefiles/WSOM/mz16ap26.zip"
IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/afos/retrieve.py"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "BoatWatch forecast check (personal use)"

# Coastal Waters Forecast products by NWS office. Others default to CWF + office.
CWF_PILS = {"AFC": ["CWFAER", "CWFALU"],
            "AJK": ["CWFAJK", "CWFAEG", "CWFYAK"],
            "AFG": ["CWFWCZ", "CWFNSB"]}
TZ_OFFSETS = {"AKST": -9, "AKDT": -8, "HST": -10, "PST": -8, "PDT": -7, "MST": -7, "MDT": -6,
              "CST": -6, "CDT": -5, "EST": -5, "EDT": -4, "UTC": 0, "GMT": 0, "CHST": 10, "SST": -11}
WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
COMPASS = {"N": 0, "NNE": 22.5, "NE": 45, "ENE": 67.5, "E": 90, "ESE": 112.5, "SE": 135, "SSE": 157.5,
           "S": 180, "SSW": 202.5, "SW": 225, "WSW": 247.5, "W": 270, "WNW": 292.5, "NW": 315, "NNW": 337.5}

CACHE = os.path.expanduser("~/.boatwatch_cache")
session = requests.Session()
session.headers["User-Agent"] = USER_AGENT


def say(*a):
    print(*a, flush=True)


def cached_get(name, url, params=None, data=None, max_age_days=None):
    """Download once and keep a copy, so reruns work offline and go easy on the servers."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and (max_age_days is None or
                                 time.time() - os.path.getmtime(path) < max_age_days * 86400):
        with open(path, "rb") as f:
            return f.read()
    for attempt in range(3):
        try:
            if data is not None:
                r = session.post(url, data=data, timeout=300)
            else:
                r = session.get(url, params=params, timeout=120)
            r.raise_for_status()
            break
        except requests.RequestException as e:
            if attempt == 2:
                raise
            say("  download problem (%s), retrying..." % e)
            time.sleep(10 * (attempt + 1))
    with open(path, "wb") as f:
        f.write(r.content)
    time.sleep(1)  # be polite
    return r.content


# ---------------------------------------------------------------- your logs
def pick(cols, *names):
    for n in names:
        if n in cols:
            return n
    return None


def read_logs(folder):
    """Return (wind DataFrame, position DataFrame) with UTC times."""
    files = sorted(glob.glob(os.path.join(folder, "**", "*.csv"), recursive=True)) + \
        sorted(glob.glob(os.path.join(folder, "**", "*.gpx"), recursive=True))
    winds, fixes = [], []
    warned = False
    for f in files:
        if f.lower().endswith(".gpx"):
            fixes.append(read_gpx(f))
            continue
        try:
            df = pd.read_csv(f)
        except Exception as e:
            say("  skipped %s: %s" % (os.path.basename(f), e))
            continue
        cols = set(df.columns)
        if "unix" in cols:
            t = pd.to_datetime(df["unix"], unit="s", utc=True)
        elif "time_utc" in cols:
            t = pd.to_datetime(df["time_utc"], utc=True)
        else:
            continue  # not a BoatLog file (trips.csv, etc.)
        lat, lon = pick(cols, "lat", "latitude"), pick(cols, "lon", "longitude")
        if lat and lon:
            fixes.append(pd.DataFrame({"t": t, "lat": pd.to_numeric(df[lat], errors="coerce"),
                                       "lon": pd.to_numeric(df[lon], errors="coerce")}))
        spd = pick(cols, "true_kt", "true_wind_kt", "wind_kt")
        if spd:
            if spd == "wind_kt" and not warned:
                say("  note: %s has no true wind columns, using apparent wind" % os.path.basename(f))
                warned = True
            gust = pick(cols, "true_gust_kt", "gust_kt")
            d = pick(cols, "true_dir", "true_wind_dir")
            sog = pick(cols, "sog_kt", "speed_kt")
            winds.append(pd.DataFrame({
                "t": t,
                "kt": pd.to_numeric(df[spd], errors="coerce"),
                "gust": pd.to_numeric(df[gust], errors="coerce") if gust else float("nan"),
                "dir": pd.to_numeric(df[d], errors="coerce") if d else float("nan"),
                "sog": pd.to_numeric(df[sog], errors="coerce") if sog else float("nan")}))
    wind = pd.concat(winds).dropna(subset=["kt"]).sort_values("t") if winds else pd.DataFrame()
    pos = pd.concat(fixes).dropna().sort_values("t") if fixes else pd.DataFrame(columns=["t", "lat", "lon"])
    return wind, pos


def read_gpx(path):
    rows = []
    for el in ET.parse(path).getroot().iter():
        if el.tag.endswith("trkpt") or el.tag.endswith("rtept"):
            tt = [c.text for c in el if c.tag.endswith("time")]
            if tt:
                rows.append((pd.to_datetime(tt[0], utc=True), float(el.get("lat")), float(el.get("lon"))))
    return pd.DataFrame(rows, columns=["t", "lat", "lon"])


def hourly(wind, pos):
    """Hourly mean wind, peak gust, vector-mean direction and median position."""
    if len(pos):
        wind = pd.merge_asof(wind, pos.rename(columns={"t": "tp"}).assign(t=pos["t"]),
                             on="t", direction="nearest",
                             tolerance=pd.Timedelta(minutes=POSITION_MAX_GAP_MIN))
    else:
        wind = wind.assign(lat=float("nan"), lon=float("nan"))
    if MAX_SOG_KT is not None:
        wind = wind[~(wind["sog"] > MAX_SOG_KT)]
    rad = wind["dir"].map(math.radians)
    wind = wind.assign(u=wind["kt"] * rad.map(math.sin), v=wind["kt"] * rad.map(math.cos),
                       hour=wind["t"].dt.floor("h"))
    g = wind.groupby("hour")
    h = pd.DataFrame({
        "n": g["kt"].size(), "obs_kt": g["kt"].mean(), "obs_gust_kt": g["gust"].max(),
        "u": g["u"].mean(), "v": g["v"].mean(), "sog_kt": g["sog"].mean(),
        "lat": g["lat"].median(), "lon": g["lon"].median()}).reset_index()
    h["obs_dir"] = [(math.degrees(math.atan2(u, v)) % 360) if pd.notna(u) and (u or v) else float("nan")
                    for u, v in zip(h["u"], h["v"])]
    h = h[h["n"] >= MIN_SAMPLES_PER_HOUR].drop(columns=["u", "v"])
    k = math.log(10 / SEA_ROUGHNESS_M) / math.log(ANEMOMETER_HEIGHT_M / SEA_ROUGHNESS_M)
    h["obs_kt_10m"] = h["obs_kt"] * k
    h["obs_gust_kt_10m"] = h["obs_gust_kt"] * k
    return h.reset_index(drop=True), k


# ---------------------------------------------------------------- exposure
class Coast:
    """OpenStreetMap coastline around your tracks, for measuring fetch."""

    def __init__(self, lat_min, lat_max, lon_min, lon_max):
        lat0, lon0 = (lat_min + lat_max) / 2, (lon_min + lon_max) / 2
        utm = 32600 + int((lon0 + 180) // 6) + 1 if lat0 >= 0 else 32700 + int((lon0 + 180) // 6) + 1
        self.fwd = Transformer.from_crs(4326, utm, always_xy=True)
        m_lat = FETCH_MAX_KM / 111.0 + 0.05
        m_lon = m_lat / max(0.2, math.cos(math.radians(lat0)))
        box = [round(lat_min - m_lat, 2), round(lon_min - m_lon, 2),
               round(lat_max + m_lat, 2), round(lon_max + m_lon, 2)]
        lines = fetch_coastline(*box)
        self.lines = [LineString([self.fwd.transform(lo, la) for la, lo in ln]) for ln in lines if len(ln) > 1]
        self.tree = STRtree(self.lines) if self.lines else None
        say("  coastline: %d segments" % len(self.lines))

    def fetch_km(self, lat, lon, az):
        """Open water distance from the boat toward compass bearing az (degrees)."""
        x, y = self.fwd.transform(lon, lat)
        far = FETCH_MAX_KM * 1000
        ray = LineString([(x, y), (x + far * math.sin(math.radians(az)), y + far * math.cos(math.radians(az)))])
        best = far
        if self.tree is not None:
            for i in self.tree.query(ray):
                hit = ray.intersection(self.lines[i])
                if not hit.is_empty:
                    best = min(best, Point(x, y).distance(hit))
        return best / 1000

    def exposure(self, lat, lon, wind_from):
        rays = {az: self.fetch_km(lat, lon, az) for az in range(0, 360, 10)}
        enclosed = sum(1 for v in rays.values() if v < 2.0) / len(rays)
        if wind_from is None or math.isnan(wind_from):
            upwind = sorted(rays.values())[len(rays) // 2]  # median in all directions
        else:
            base = int(round(wind_from / 10.0)) * 10
            upwind = sum(rays[(base + d) % 360] for d in (-20, -10, 0, 10, 20)) / 5
        cls = "open" if upwind >= OPEN_FETCH_KM else ("sheltered" if upwind < SHELTER_FETCH_KM else "partial")
        return cls, round(upwind, 2), round(min(rays.values()), 2), round(enclosed, 2)


def fetch_coastline(s, w, n, e):
    q = '[out:json][timeout:300];way["natural"="coastline"](%s,%s,%s,%s);out geom;' % (s, w, n, e)
    raw = cached_get("coast_%s_%s_%s_%s.json" % (s, w, n, e), OVERPASS_URL, data={"data": q})
    data = json.loads(raw)
    return [[(p["lat"], p["lon"]) for p in el.get("geometry", [])] for el in data.get("elements", [])]


# ---------------------------------------------------------------- zones
class Zones:
    def __init__(self):
        raw = cached_get(os.path.basename(ZONE_SHAPEFILE_URL), ZONE_SHAPEFILE_URL)
        z = zipfile.ZipFile(io.BytesIO(raw))
        base = [n[:-4] for n in z.namelist() if n.lower().endswith(".shp")][0]
        r = shapefile.Reader(shp=io.BytesIO(z.read(base + ".shp")), dbf=io.BytesIO(z.read(base + ".dbf")),
                             shx=io.BytesIO(z.read(base + ".shx")))
        names = [f[0].upper() for f in r.fields[1:]]
        self.items = []
        for sr in r.iterShapeRecords():
            rec = dict(zip(names, sr.record))
            zid = str(rec.get("ID", "")).strip().upper()
            if len(zid) == 5 and zid[:2].isalpha():  # some files store PK724 instead of PKZ724
                zid = zid[:2] + "Z" + zid[2:]
            self.items.append((zid, str(rec.get("WFO", "")).strip().upper(),
                               str(rec.get("NAME", "")).strip(), shape(sr.shape.__geo_interface__)))
        self.tree = STRtree([g for *_, g in self.items])

    def find(self, lat, lon):
        """(zone id, office, name, km outside the zone or 0 if inside)."""
        p = Point(lon, lat)
        for i in self.tree.query(p):
            zid, wfo, name, g = self.items[i]
            if g.contains(p):
                return zid, wfo, name, 0.0
        i = self.tree.nearest(p)
        zid, wfo, name, g = self.items[i]
        # rough km from degrees, fine for "how close is it"
        d = g.distance(p) * 111.0 * math.sqrt((1 + math.cos(math.radians(lat)) ** 2) / 2)
        if d > ZONE_MAX_DIST_KM:
            return None, None, None, round(d, 1)
        return zid, wfo, name, round(d, 1)


# ---------------------------------------------------------------- forecasts
def products(pil, start, end):
    """All issuances of a text product between two UTC datetimes (cached by month)."""
    out = []
    m = datetime(start.year, start.month, 1, tzinfo=timezone.utc)
    while m <= end:
        nxt = (m + timedelta(days=32)).replace(day=1)
        live = nxt > datetime.now(timezone.utc) - timedelta(days=2)
        raw = cached_get("%s_%s.txt" % (pil, m.strftime("%Y%m")), IEM_URL,
                         params={"pil": pil, "sdate": m.strftime("%Y-%m-%dT00:00Z"),
                                 "edate": nxt.strftime("%Y-%m-%dT00:00Z"), "fmt": "text", "limit": 9999},
                         max_age_days=0.25 if live else None)
        out += split_products(raw.decode("latin-1"))
        m = nxt
    return out


def split_products(text):
    text = text.replace("\r", "").replace("\x01", "\n").replace("\x03", "\n")
    parts = re.split(r"(?m)^(?=[A-Z]{4}\d{2} [A-Z]{4} \d{6})", text)
    return [p for p in parts if re.match(r"[A-Z]{4}\d{2} [A-Z]{4} \d{6}", p)]


ISSUE_RE = re.compile(r"(?m)^(\d{3,4}) (AM|PM) ([A-Z]{3,4}) [A-Z]{3} ([A-Z]{3}) (\d{1,2}) (\d{4})")
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def issue_time(text):
    """(UTC datetime, hours offset) from a line like '334 PM AKDT Thu Jul 16 2026'."""
    m = ISSUE_RE.search(text.upper())
    if not m or m.group(3) not in TZ_OFFSETS:
        return None, None
    hhmm, ampm, tz, mon, day, year = m.groups()
    hh, mm = int(hhmm[:-2]), int(hhmm[-2:])
    hh = hh % 12 + (12 if ampm == "PM" else 0)
    off = TZ_OFFSETS[tz]
    local = datetime(int(year), MONTHS.index(mon) + 1, int(day), hh, mm)
    return (local - timedelta(hours=off)).replace(tzinfo=timezone.utc), off


def expand_ugc(line):
    """'PKZ724>726-171245-' -> {'PKZ724','PKZ725','PKZ726'}."""
    zones, prefix = set(), None
    for tok in line.strip().strip("-").split("-"):
        for piece in [tok]:
            m = re.fullmatch(r"([A-Z]{2}Z)?(\d{3})(?:>(\d{3}))?", piece)
            if not m:
                continue
            if m.group(1):
                prefix = m.group(1)
            if prefix is None:
                continue
            a = int(m.group(2))
            b = int(m.group(3)) if m.group(3) else a
            zones.update("%s%03d" % (prefix, i) for i in range(a, b + 1))
    return zones


def zone_blocks(product):
    """Yield (zones, block text) for every zone section of a product."""
    lines = product.replace("\r", "").split("\n")
    i = 0
    while i < len(lines):
        if re.match(r"^[A-Z]{2}Z\d{3}[->]", lines[i]):
            ugc = lines[i]
            while ugc.rstrip().endswith(">") or not re.search(r"-\d{6}-\s*$", ugc):
                i += 1  # UGC line can wrap
                if i >= len(lines):
                    break
                ugc += lines[i]
            body = []
            i += 1
            while i < len(lines) and not lines[i].startswith("$$"):
                body.append(lines[i])
                i += 1
            yield expand_ugc(ugc), "\n".join(body)
        i += 1


PERIOD_RE = re.compile(r"(?:^|\s)\.([A-Z][A-Z ]*?)\.\.\.")


def period_window(name, issue_local):
    """Local start/end of a forecast period such as TONIGHT or SAT THROUGH MON."""
    name = re.sub(r"\s+", " ", name.strip().upper())
    pieces = re.split(r" THROUGH | AND ", name)
    spans = [one_period(p, issue_local) for p in pieces]
    if any(s is None for s in spans):
        return None
    for i in range(1, len(spans)):  # each piece comes after the one before it
        while spans[i][0] < spans[i - 1][0]:
            spans[i] = (spans[i][0] + timedelta(days=7), spans[i][1] + timedelta(days=7))
        while spans[i][0] - spans[i - 1][1] > timedelta(days=6):
            spans[i - 1] = (spans[i - 1][0] + timedelta(days=7), spans[i - 1][1] + timedelta(days=7))
    return min(s[0] for s in spans), max(s[1] for s in spans)


def one_period(p, issue):
    d0 = issue.replace(hour=0, minute=0, second=0, microsecond=0)
    six, eighteen = timedelta(hours=6), timedelta(hours=18)
    if p in ("TODAY", "THIS AFTERNOON", "REST OF TODAY", "THIS MORNING", "REST OF THIS AFTERNOON"):
        return max(issue, d0 + six), d0 + eighteen
    if p in ("TONIGHT", "REST OF TONIGHT", "THIS EVENING", "OVERNIGHT", "LATE TONIGHT"):
        if issue.hour < 6:
            return issue, d0 + six
        return max(issue, d0 + eighteen), d0 + timedelta(days=1) + six
    night = p.endswith(" NIGHT")
    wd = p.replace(" NIGHT", "")[:3]
    if wd not in WEEKDAYS:
        return None
    ahead = (WEEKDAYS.index(wd) - issue.weekday()) % 7 or 7
    if ahead == 7 and issue.hour < 6 and not night:  # issued before dawn, same weekday = today
        ahead = 0
    d = d0 + timedelta(days=ahead)
    return (d + eighteen, d + timedelta(days=1) + six) if night else (d + six, d + eighteen)


def parse_wind(text):
    """Forecast wind from a period's text: low, high, typical, gust, direction, seas."""
    t = re.sub(r"\s+", " ", text)
    sea_nums = re.findall(r"(\d+) ft", t.split("Seas", 1)[1]) if "Seas" in t else []
    seas_hi = max(int(x) for x in sea_nums) if sea_nums else None
    w = t.split("Seas", 1)[0]
    gusts = [int(x) for x in re.findall(r"[Gg]usts? (?:up )?(?:to )?(\d+) kt", w)]
    w = re.sub(r"[Gg]usts? (?:up )?(?:to )?\d+ kt", "", w)
    lo, hi, mids = [], [], []
    for a in re.findall(r"less than (\d+) kt", w):
        lo.append(0); hi.append(int(a)); mids.append(int(a) / 2)
    w2 = re.sub(r"less than \d+ kt", "", w)
    for a, b in re.findall(r"(\d+) to (\d+) kt", w2):
        lo.append(int(a)); hi.append(int(b)); mids.append((int(a) + int(b)) / 2)
    w2 = re.sub(r"\d+ to \d+ kt", "", w2)
    for a in re.findall(r"(\d+) kt", w2):
        lo.append(int(a)); hi.append(int(a)); mids.append(int(a))
    m = re.search(r"\b(N|NE|E|SE|S|SW|W|NW|NNE|ENE|ESE|SSE|SSW|WSW|WNW|NNW|Variable)\b wind", w)
    if not hi:
        return None
    return {"fcst_lo_kt": min(lo), "fcst_hi_kt": max(hi), "fcst_mid_kt": round(sum(mids) / len(mids), 1),
            "fcst_gust_kt": max(gusts) if gusts else None,
            "fcst_dir": m.group(1).upper() if m else None, "fcst_seas_ft": seas_hi,
            "fcst_text": w.strip()[:120]}


def forecast_table(zone_ids, wfos, start, end):
    """Every forecast period for the given zones issued in the date range."""
    rows = []
    pils = sorted({p for w in wfos for p in CWF_PILS.get(w, ["CWF" + w])})
    for pil in pils:
        say("  forecasts %s ..." % pil)
        try:
            prods = products(pil, start - timedelta(days=7), end)
        except requests.RequestException as e:
            say("  could not download %s: %s" % (pil, e))
            continue
        for prod in prods:
            for zones, body in zone_blocks(prod):
                hit = zones & zone_ids
                if not hit:
                    continue
                issued, off = issue_time(body)
                if issued is None:
                    issued, off = issue_time(prod)
                if issued is None:
                    continue
                issue_local = (issued + timedelta(hours=off)).replace(tzinfo=None)
                head = PERIOD_RE.split(body)
                pre = head[0].upper()
                advisory = next((a for a in ("STORM WARNING", "GALE WARNING", "SMALL CRAFT ADVISORY")
                                 if a in pre), "")
                for k in range(1, len(head) - 1, 2):
                    win = period_window(head[k], issue_local)
                    wnd = parse_wind(head[k + 1])
                    if not win or not wnd:
                        continue
                    pfx = head[k + 1].upper()
                    # a headline advisory covers the near-term periods, not the whole week
                    head_adv = advisory if win[0] < issue_local + timedelta(hours=24) else ""
                    adv = head_adv or next((a for a in ("STORM WARNING", "GALE WARNING", "SMALL CRAFT ADVISORY")
                                            if a in pfx), "")
                    for z in hit:
                        rows.append(dict(zone=z, issued_utc=issued, period=head[k].strip(),
                                         start_utc=(win[0] - timedelta(hours=off)).replace(tzinfo=timezone.utc),
                                         end_utc=(win[1] - timedelta(hours=off)).replace(tzinfo=timezone.utc),
                                         utc_offset=off, advisory=adv, **wnd))
    df = pd.DataFrame(rows)
    if len(df):
        df = df.drop_duplicates(subset=["zone", "issued_utc", "period"], keep="last")
    return df


# ---------------------------------------------------------------- analysis
def match(h, fc):
    """Pair each logged hour with every forecast that covered it (one row per issuance)."""
    out = []
    for zone, hz in h.dropna(subset=["zone"]).groupby("zone"):
        fz = fc[fc["zone"] == zone]
        for _, r in hz.iterrows():
            mid = r["hour"] + pd.Timedelta(minutes=30)
            f = fz[(fz["start_utc"] <= mid) & (fz["end_utc"] > mid) & (fz["issued_utc"] <= r["hour"])]
            for _, x in f.iterrows():
                d = r.to_dict()
                d.update(x.drop(labels=["zone"]).to_dict())
                d["lead_h"] = round((r["hour"] - x["issued_utc"]).total_seconds() / 3600, 1)
                out.append(d)
    p = pd.DataFrame(out)
    if len(p):
        p["error_kt"] = (p["obs_kt_10m"] - p["fcst_mid_kt"]).round(1)
        p["over_hi"] = p["obs_kt_10m"] > p["fcst_hi_kt"]
        p["over_hi_5"] = p["obs_kt_10m"] >= p["fcst_hi_kt"] + 5
        p["lead_bin"] = pd.cut(p["lead_h"], [-1, 12, 24, 48, 999],
                               labels=["0-12 h", "12-24 h", "24-48 h", "48 h+"])
        p["fcst_bin"] = pd.cut(p["fcst_hi_kt"], [-1, 10, 15, 20, 25, 99],
                               labels=["10 or less", "15", "20", "25", "30+"])
    return p


def stats(df, by):
    g = df.groupby(by, observed=True)
    return pd.DataFrame({
        "hours": g.size(),
        "avg_forecast_kt": g["fcst_mid_kt"].mean().round(1),
        "avg_observed_kt": g["obs_kt_10m"].mean().round(1),
        "bias_kt": g["error_kt"].mean().round(1),
        "typical_miss_kt": g["error_kt"].apply(lambda e: e.abs().mean()).round(1),
        "pct_above_forecast_high": (g["over_hi"].mean() * 100).round(0),
        "pct_5kt_above_high": (g["over_hi_5"].mean() * 100).round(0),
        "avg_peak_gust_kt": g["obs_gust_kt_10m"].mean().round(1)}).reset_index()


def trip_table(trips_path, h, fc):
    t = pd.read_csv(trips_path)
    t.columns = [c.strip().lower() for c in t.columns]
    rows = []
    for _, r in t.iterrows():
        day = pd.Timestamp(str(r["date"])).date()
        zone = str(r.get("zone", "") or "").strip().upper()
        if not zone or zone == "NAN":
            hz = h[h["local_date"] == day]["zone"].dropna()
            zone = hz.mode().iloc[0] if len(hz) else None
        if not zone:
            rows.append(dict(date=day, note="no zone (no GPS log that day and none in trips.csv)"))
            continue
        fz = fc[fc["zone"] == zone]
        if not len(fz):
            rows.append(dict(date=day, zone=zone, note="no forecasts found"))
            continue
        off = int(fz["utc_offset"].iloc[0])
        decide = datetime(day.year, day.month, day.day, DECISION_HOUR) - timedelta(hours=off)
        decide = decide.replace(tzinfo=timezone.utc)
        s = datetime(day.year, day.month, day.day, TRIP_DAY_HOURS[0]) - timedelta(hours=off)
        e = datetime(day.year, day.month, day.day, TRIP_DAY_HOURS[1]) - timedelta(hours=off)
        s, e = s.replace(tzinfo=timezone.utc), e.replace(tzinfo=timezone.utc)
        f = fz[fz["issued_utc"] <= decide]
        if not len(f):
            rows.append(dict(date=day, zone=zone, note="no forecast before decision time"))
            continue
        latest = f["issued_utc"].max()
        f = f[(f["issued_utc"] == latest) & (f["start_utc"] < e) & (f["end_utc"] > s)]
        if not len(f):
            rows.append(dict(date=day, zone=zone, note="forecast did not cover the trip day"))
            continue
        tb = str(r.get("turned_back", "")).strip().lower() in ("y", "yes", "1", "true")
        rating = pd.to_numeric(r.get("rating"), errors="coerce")
        obs = h[(h["local_date"] == day) & (h["zone"] == zone)]
        rows.append(dict(date=day, zone=zone, rating=rating, turned_back=tb,
                         bad=tb or (pd.notna(rating) and rating <= BAD_TRIP_RATING),
                         forecast_issued=latest, fcst_hi_kt=f["fcst_hi_kt"].max(),
                         fcst_dir=f["fcst_dir"].dropna().iloc[0] if f["fcst_dir"].notna().any() else None,
                         fcst_seas_ft=f["fcst_seas_ft"].max(), advisory=",".join(sorted(set(f["advisory"]) - {""})),
                         obs_max_hourly_kt=round(obs["obs_kt_10m"].max(), 1) if len(obs) else None,
                         obs_open_water_kt=round(obs[obs["exposure"] == "open"]["obs_kt_10m"].mean(), 1)
                         if (obs["exposure"] == "open").any() else None,
                         notes=r.get("notes", "")))
    return pd.DataFrame(rows)


def main():
    global ANEMOMETER_HEIGHT_M
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", help="folder with your BoatLog CSV files (and any GPX tracks)")
    ap.add_argument("--trips", help="optional trips.csv with ratings")
    ap.add_argument("--out", default="forecast_check", help="folder for the results")
    ap.add_argument("--height", type=float, default=ANEMOMETER_HEIGHT_M, help="anemometer height in metres")
    ap.add_argument("--no-coast", action="store_true", help="skip the open water / cove check")
    a = ap.parse_args()
    ANEMOMETER_HEIGHT_M = a.height
    os.makedirs(a.out, exist_ok=True)

    say("Reading logs...")
    wind, pos = read_logs(a.logs)
    if not len(wind):
        sys.exit("No wind readings found in %s" % a.logs)
    h, k = hourly(wind, pos)
    say("  %d wind readings, %d GPS fixes -> %d usable hours (height factor x%.2f)"
        % (len(wind), len(pos), len(h), k))
    if not h["lat"].notna().any():
        sys.exit("None of the wind hours have a GPS position. Run the anchor alarm, add lat/lon to "
                 "the wind log, or drop a GPX track from the chartplotter into the folder.")
    h = h.dropna(subset=["lat"]).reset_index(drop=True)

    say("Checking exposure (open water or cove)...")
    if a.no_coast:
        h["exposure"], h["upwind_fetch_km"], h["nearest_shore_km"], h["enclosed"] = "unknown", None, None, None
    else:
        try:
            coast = Coast(h["lat"].min(), h["lat"].max(), h["lon"].min(), h["lon"].max())
            ex = [coast.exposure(r.lat, r.lon, r.obs_dir) for r in h.itertuples()]
            h["exposure"], h["upwind_fetch_km"], h["nearest_shore_km"], h["enclosed"] = zip(*ex)
        except Exception as e:
            say("  coastline check failed (%s); continuing without it" % e)
            h["exposure"], h["upwind_fetch_km"], h["nearest_shore_km"], h["enclosed"] = "unknown", None, None, None

    say("Finding marine zones...")
    zones = Zones()
    found = [zones.find(r.lat, r.lon) for r in h.itertuples()]
    h["zone"], h["wfo"], h["zone_name"], h["km_outside_zone"] = zip(*found)
    used = h.dropna(subset=["zone"])
    for (z, n), c in used.groupby(["zone", "zone_name"]).size().items():
        say("  %s %s: %d hours" % (z, n, c))

    say("Downloading forecast archive...")
    fc = forecast_table(set(used["zone"]), set(used["wfo"]),
                        h["hour"].min().to_pydatetime(), h["hour"].max().to_pydatetime())
    say("  %d forecast periods" % len(fc))
    if not len(fc):
        sys.exit("No forecasts found for those zones and dates.")
    off = fc["utc_offset"].mode().iloc[0]
    h["local_time"] = (h["hour"] + pd.Timedelta(hours=off)).dt.tz_localize(None)
    h["local_date"] = h["local_time"].dt.date

    pairs = match(h, fc)
    if not len(pairs):
        sys.exit("No logged hours fell inside a forecast period.")
    latest = pairs.sort_values("lead_h").groupby("hour", as_index=False).first()

    h.to_csv(os.path.join(a.out, "hours.csv"), index=False)
    fc.to_csv(os.path.join(a.out, "forecasts.csv"), index=False)
    pairs.to_csv(os.path.join(a.out, "hour_vs_every_forecast.csv"), index=False)
    latest.to_csv(os.path.join(a.out, "hour_vs_latest_forecast.csv"), index=False)

    rep = []
    def section(title, df, note=""):
        rep.append("\n== %s ==%s\n%s" % (title, ("\n" + note) if note else "",
                                          df.to_string(index=False) if len(df) else "(no data)"))
    rep.append("BoatWatch forecast check, %s to %s" % (h["local_time"].min(), h["local_time"].max()))
    rep.append("Observed wind is hourly average, corrected from %.1f m to 10 m (x%.2f)." % (ANEMOMETER_HEIGHT_M, k))
    rep.append("bias = observed minus forecast (positive: windier than forecast). "
               "pct_above_forecast_high = how often it beat the top of the forecast.")
    section("Latest forecast vs what you saw, by exposure", stats(latest, "exposure"),
            "Open water is the fair test of the forecast. Sheltered hours show what your coves knock off.")
    op = latest[latest["exposure"].isin(["open", "unknown"])]
    op_pairs = pairs[pairs["exposure"].isin(["open", "unknown"])]
    section("Open water: by forecast wind (top of range)", stats(op, "fcst_bin"))
    section("Open water: by lead time (does the 2-day forecast hold up?)", stats(op_pairs, "lead_bin"))
    section("Open water: by forecast direction", stats(op, "fcst_dir"))
    section("Open water: by zone", stats(op, "zone"))
    op = op.assign(time_of_day=pd.cut(op["local_time"].dt.hour, [-1, 5, 11, 17, 23],
                                      labels=["night", "morning", "afternoon", "evening"]))
    section("Open water: by time of day", stats(op, "time_of_day"))
    sh = latest[latest["exposure"].isin(["open", "partial", "sheltered"])]
    if len(sh):
        ratio = sh.groupby("exposure").apply(lambda d: round(d["obs_kt_10m"].sum() / max(d["fcst_mid_kt"].sum(), 1), 2),
                                             include_groups=False)
        section("Observed as a share of forecast", ratio.rename("observed/forecast").reset_index())

    if a.trips:
        tt = trip_table(a.trips, h, fc)
        tt.to_csv(os.path.join(a.out, "trips_vs_forecast.csv"), index=False)
        ok = tt.dropna(subset=["fcst_hi_kt"]) if "fcst_hi_kt" in tt else tt.iloc[0:0]
        if len(ok):
            ok = ok.assign(fcst_bin=pd.cut(ok["fcst_hi_kt"], [-1, 10, 15, 20, 25, 99],
                                           labels=["10 or less", "15", "20", "25", "30+"]))
            g = ok.groupby("fcst_bin", observed=True)
            tbl = pd.DataFrame({"trips": g.size(), "avg_rating": g["rating"].mean().round(1),
                                "pct_bad_or_turned_back": (g["bad"].mean() * 100).round(0)}).reset_index()
            section("Trips: forecast (issued before %d:00 the day of) vs how it went" % DECISION_HOUR, tbl,
                    "A bad trip = rating %d or less, or turned back." % BAD_TRIP_RATING)
            hit = tbl[(tbl["pct_bad_or_turned_back"] >= 50) & (tbl["trips"] >= 2)]
            if len(hit):
                rep.append("\nRule of thumb so far: forecasts in the '%s kt' bin or above were bad trips "
                           "at least half the time (%d trips rated in total)." % (hit["fcst_bin"].iloc[0], len(ok)))
            else:
                rep.append("\nNo forecast bin has 2+ trips with a 50%%+ bad rate yet (%d trips rated)." % len(ok))
            for adv, d in ok.groupby(ok["advisory"].replace("", "none")):
                rep.append("  advisory %-22s %d trips, %.0f%% bad" % (adv, len(d), d["bad"].mean() * 100))
    text = "\n".join(rep)
    with open(os.path.join(a.out, "summary.txt"), "w") as f:
        f.write(text + "\n")
    say(text)
    say("\nResults are in %s/" % a.out)


if __name__ == "__main__":
    main()
