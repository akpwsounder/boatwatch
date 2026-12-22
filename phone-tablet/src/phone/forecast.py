"""BoatWatch Forecasts tab, the phone's side of it.

The Forecasts page (web/forecast.html and forecast.js) does the downloading itself, in the
browser, while the phone has service. It sends what it downloaded here to keep, so the page
still shows it with no service, on the phone and on the tablets.

This file also turns the wind log into hourly readings, which the page compares with what
each weather model forecast for those hours, to find the model that has been closest.
"""
import csv, glob, json, math, os, time
import boatlog, nav, settings

FOLDER = os.path.expanduser("~/bw-forecast")
FILE = os.path.join(FOLDER, "forecasts.json")
ROUTE_FILE = os.path.join(FOLDER, "route.json")     # the Route tab's route, weather and summary
MAX_BYTES = 8 * 1024 * 1024
MIN_SAMPLES = 10          # an hour needs this many wind readings (the station sends about 225)
SEA_ROUGHNESS_M = 0.0002  # open water, for scaling readings up to the 10 m that forecasts use
POS_GAP_S = 1800          # an anchor log position this close in time counts for a reading


def load(file=FILE):
    """What the page saved last, as bytes of JSON ({} if nothing yet)."""
    try:
        with open(file, "rb") as f:
            return f.read()
    except OSError:
        return b"{}"


def save(body, file=FILE):
    """Keep what the page sends. Returns a message."""
    if len(body) > MAX_BYTES:
        return "Too much forecast data to keep (%d KB). Remove some points and try again." % (len(body) // 1024)
    try:
        d = json.loads(body)
        if not isinstance(d, dict):
            raise ValueError
    except ValueError:
        return "Forecast data was damaged on the way, not saved. Try again."
    os.makedirs(FOLDER, exist_ok=True)
    tmp = file + ".tmp"
    with open(tmp, "wb") as f:
        f.write(body)
    os.replace(tmp, file)
    return "Saved"


def height_factor(h):
    """Wind at 10 m from wind at h m over open water (log wind profile)."""
    return math.log(10 / SEA_ROUGHNESS_M) / math.log(max(h, 0.1) / SEA_ROUGHNESS_M)


def _num(r, k):
    try:
        v = float(r.get(k))
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _anchor_positions(cutoff):
    """[(unix, lat, lon)] from the anchor logs, oldest first, for readings logged before
    wind logs carried a position."""
    out = []
    for p in glob.glob(os.path.join(boatlog._dir(), "anchor_*.csv")):
        if os.path.getmtime(p) < cutoff:
            continue
        try:
            with open(p, newline="") as f:
                for r in csv.DictReader(f):
                    t, la, lo = _num(r, "unix"), _num(r, "lat"), _num(r, "lon")
                    if t and la is not None and lo is not None and t >= cutoff - POS_GAP_S:
                        out.append((t, la, lo))
        except OSError:
            pass
    out.sort()
    return out


def _nearest(track, t):
    import bisect
    if not track:
        return None
    i = bisect.bisect_left(track, (t,))
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(track) and abs(track[j][0] - t) <= POS_GAP_S:
            if best is None or abs(track[j][0] - t) < abs(best[0] - t):
                best = track[j]
    return best and (best[1], best[2])


def hourly(samples, height_m):
    """Hourly readings from [(unix, lat, lon, kt, gust, dir)]: mean wind, top gust and mean
    direction for each clock hour, scaled to 10 m. Returns [[hour start, lat, lon, kt, gust, dir, n]]."""
    k = height_factor(height_m)
    hours = {}
    for t, la, lo, kt, g, d in samples:
        hours.setdefault(int(t // 3600 * 3600), []).append((la, lo, kt, g, d))
    out = []
    for h in sorted(hours):
        s = hours[h]
        if len(s) < MIN_SAMPLES:
            continue
        la = sum(x[0] for x in s) / len(s)
        lo = sum(x[1] for x in s) / len(s)
        kt = sum(x[2] for x in s) / len(s)
        gs = [x[3] for x in s if x[3] is not None]
        ds = [(x[2], x[4]) for x in s if x[4] is not None and x[2] > 0]
        d = None
        if ds:   # direction averaged as vectors, weighted by speed
            sx = sum(w * math.sin(math.radians(a)) for w, a in ds)
            cy = sum(w * math.cos(math.radians(a)) for w, a in ds)
            d = round(math.degrees(math.atan2(sx, cy)) % 360) if (sx or cy) else None
        out.append([h, round(la, 4), round(lo, 4), round(kt * k, 1),
                    round(max(gs) * k, 1) if gs else None, d, len(s)])
    return out


def obs(days=None):
    """Hourly wind readings from the last `days` of wind logs, for scoring the models."""
    days = days or settings.get("fc_score_days")
    h_m = settings.get("fc_sensor_height_m")
    cutoff = time.time() - days * 86400
    spot = None
    if (settings.get("fc_spot") or "").strip():
        try:
            spot = nav.parse_position(settings.get("fc_spot"))
        except Exception:
            spot = None
    track = None
    samples, house, nopos = [], 0, 0
    for p in glob.glob(os.path.join(boatlog._dir(), "wind_*.csv")):
        if os.path.getmtime(p) < cutoff:
            continue
        try:
            with open(p, newline="") as f:
                for r in csv.DictReader(f):
                    t = _num(r, "unix")
                    if not t or t < cutoff:
                        continue
                    if _num(r, "heading_src") == 3:          # on the house Wi-Fi: not on the water
                        house += 1
                        continue
                    kt = _num(r, "true_kt")
                    g = _num(r, "true_gust_kt")
                    d = _num(r, "true_dir")
                    if kt is None:                           # no true wind: the measured wind
                        kt, g = _num(r, "wind_kt"), _num(r, "gust_kt")
                    if kt is None:
                        continue
                    la, lo = _num(r, "lat"), _num(r, "lon")
                    if la is None or lo is None:
                        if track is None:
                            track = _anchor_positions(cutoff)
                        pos = _nearest(track, t) or spot
                        if not pos:
                            nopos += 1
                            continue
                        la, lo = pos
                    samples.append((t, la, lo, kt, g, d))
        except OSError:
            pass
    samples.sort()
    g = nav.read_gps(6 * 3600)
    return {"hours": hourly(samples, h_m), "days": days, "height_m": h_m,
            "factor": round(height_factor(h_m), 3), "skipped_house": house, "skipped_no_position": nopos,
            "here": {"lat": g["lat"], "lon": g["lon"], "t": int(g.get("t", 0))} if g else None,
            "device": "phone"}
