import os, glob, csv, json, math, time
import boatlog

# Weather advisories from the WS3900's pressure, temperature, humidity and rain readings.
# These are heads-ups, not alarms: they show on the dashboard and as a phone notification.
# Set any threshold to None to turn that advisory off.
PRESS_FALL_MB = 4.0        # falling this much in 3 hours: strong wind likely
PRESS_FALL_FAST_MB = 6.0   # falling this much in 3 hours: gale or storm possible
PRESS_RISE_MB = 4.0        # rising this much in 3 hours: gusty wind often follows a front
FOG_SPREAD_F = 4.0         # temperature minus dew point at or below this, and shrinking: fog possible
FOG_LIKELY_SPREAD_F = 2.0  # spread at or below this with humidity 97%+: fog or drizzle likely
FOG_MAX_WIND_KT = 10.0     # fog advisories only in lighter wind than this
SPRAY_TEMP_F = 28.0        # freezing spray possible at or below this air temperature...
SPRAY_WIND_KT = 17.0       # ...with sustained wind at or above this
CABIN_LOW_F = None         # cabin (console) temperature warning, like 35.0; None = off

MB_PER_INHG = 33.8639
COLS = ["wind_kt", "baro_inhg", "temp_f", "humidity", "temp_in_f", "humidity_in", "rain_rate_in"]
STATE = os.path.expanduser("~/.wx_state")   # written by wind.py, read by the dashboard


def dew_point_f(temp_f, rh):
    """Dew point in F from temperature (F) and relative humidity (%)."""
    if temp_f is None or not rh or rh <= 0:
        return None
    t = (temp_f - 32) / 1.8
    a, b = 17.625, 243.04
    g = math.log(min(rh, 100) / 100.0) + a * t / (b + t)
    return (b * g / (a - g)) * 1.8 + 32


def load(hours):
    """Weather rows from the wind logs: [unix, wind_kt, baro_mb, temp_f, rh, temp_in, rh_in, rain]."""
    cutoff = time.time() - hours * 3600
    rows = []
    for p in glob.glob(os.path.join(boatlog._dir(), "wind_*.csv")):
        try:
            if os.path.getmtime(p) < cutoff:
                continue
            with open(p, newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        t = int(r["unix"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    if t < cutoff:
                        continue
                    row = [t]
                    for c in COLS:
                        try:
                            row.append(float(r.get(c)))
                        except (TypeError, ValueError):
                            row.append(None)
                    if row[2] is not None:
                        row[2] *= MB_PER_INHG
                    rows.append(row)
        except OSError:
            pass
    rows.sort(key=lambda x: x[0])
    return rows


def _avg(rows, i, t0, t1):
    v = [r[i] for r in rows if t0 <= r[0] <= t1 and r[i] is not None]
    return sum(v) / len(v) if v else None


def analyze(rows, now=None):
    """Current weather picture and the list of advisories, as a dict."""
    now = now or time.time()
    w = lambda i, back, span=600: _avg(rows, i, now - back - span, now - back)
    wind, p_now = w(1, 0), w(2, 0)
    temp, rh, t_in, rh_in = w(3, 0), w(4, 0), w(5, 0), w(6, 0)
    rain = next((r[7] for r in reversed(rows) if r[7] is not None and r[0] > now - 600), None)
    # Pressure 3 hours and 1 hour ago, averaged over 10 minutes around that time
    p_3h = _avg(rows, 2, now - 3 * 3600 - 300, now - 3 * 3600 + 300)
    p_1h = _avg(rows, 2, now - 3600 - 300, now - 3600 + 300)
    ch3 = None if p_now is None or p_3h is None else p_now - p_3h
    ch1 = None if p_now is None or p_1h is None else p_now - p_1h
    dew = dew_point_f(temp, rh)
    spread = None if dew is None else temp - dew
    t1, rh1 = w(3, 3600), w(4, 3600)
    dew1 = dew_point_f(t1, rh1)
    spread_1h = None if dew1 is None else t1 - dew1

    adv = []   # [key, kind, text]
    if ch3 is not None:
        if PRESS_FALL_FAST_MB and ch3 <= -PRESS_FALL_FAST_MB:
            adv.append(["press_fall2", "pressure", "Pressure falling very fast, %.1f mb in 3 h. Gale or storm possible." % -ch3])
        elif PRESS_FALL_MB and ch3 <= -PRESS_FALL_MB:
            adv.append(["press_fall", "pressure", "Pressure falling fast, %.1f mb in 3 h. Strong wind likely in the next 6 to 12 h." % -ch3])
        elif PRESS_RISE_MB and ch3 >= PRESS_RISE_MB:
            adv.append(["press_rise", "pressure", "Pressure rising fast, +%.1f mb in 3 h. Gusty wind often follows a front." % ch3])
    calm = wind is None or wind < FOG_MAX_WIND_KT
    if spread is not None and calm:
        if FOG_LIKELY_SPREAD_F and spread <= FOG_LIKELY_SPREAD_F and (rh or 0) >= 97:
            adv.append(["fog2", "fog", "Fog or drizzle likely. Air %.0f°F, dew point %.0f°F, humidity %.0f%%." % (temp, dew, rh)])
        elif FOG_SPREAD_F and spread <= FOG_SPREAD_F and spread_1h is not None and spread < spread_1h - 0.5:
            adv.append(["fog", "fog", "Fog possible. Temperature is %.0f°F above the dew point and closing." % spread])
    if SPRAY_TEMP_F is not None and temp is not None and wind is not None and temp <= SPRAY_TEMP_F and wind >= SPRAY_WIND_KT:
        adv.append(["spray", "spray", "Freezing spray possible. Air %.0f°F, wind %.0f kt." % (temp, wind)])
    if CABIN_LOW_F is not None and t_in is not None and t_in <= CABIN_LOW_F:
        adv.append(["cabin", "cabin", "Cabin (console) temperature %.0f°F. Water lines could freeze." % t_in])

    r = lambda v, n=1: None if v is None else round(v, n)
    return {"t": int(now), "baro_mb": r(p_now), "change_3h": r(ch3), "change_1h": r(ch1),
            "have_3h": p_3h is not None, "temp_f": r(temp), "dew_f": r(dew), "spread_f": r(spread),
            "humidity": r(rh, 0), "rain_rate": rain, "temp_in_f": r(t_in), "humidity_in": r(rh_in, 0),
            "advisories": adv}


def save(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE)


def read(max_age=300):
    try:
        s = json.load(open(STATE))
        return s if time.time() - s.get("t", 0) <= max_age else None
    except Exception:
        return None


def chart_rows(hours=12, step=120):
    """One row every `step` seconds for the dashboard's pressure chart: [unix, baro_mb, temp_f, dew_f]."""
    out, last = [], 0
    for r in load(hours):
        if r[0] - last < step or r[2] is None:
            continue
        last = r[0]
        d = dew_point_f(r[3], r[4])
        out.append([r[0], round(r[2], 1), r[3], None if d is None else round(d, 1)])
    return out
