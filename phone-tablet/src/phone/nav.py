import subprocess, json, math, time, threading, os, collections, re

# Compass heading and true wind for a phone lying flat with its top toward the bow.
OFFSET_FILE = os.path.expanduser("~/.compass_offset")
GPS_FILE = os.path.expanduser("~/.gps_latest")
DEFAULT_OFFSET = 16.0   # rough magnetic declination for Prince William Sound, used until calibrated
MAX_TILT = 25           # ignore compass readings when the phone is tilted more than this
MIN_SOG = 0.7           # knots; slower than this counts as stopped (GPS noise)
KT = 1.943844           # m/s to knots
GPS_HEADING_SOG = 5.0   # knots; faster than this, use GPS course as heading instead of the compass
SMOOTH_SEC = 60         # average true wind over this many seconds when moving
TURN_DEG = 15           # course change between GPS fixes that counts as turning
TURN_HOLD = 20          # seconds to hold the last value after a turn
HOUSE_FILE = os.path.expanduser("~/.house_wifi")   # house Wi-Fi name, set from the dashboard
HOUSE_HEADING = 90.0    # on the house Wi-Fi the bow is taken as pointing due east, compass ignored
HOUSE_CHECK_SEC = 60    # how often to check which Wi-Fi the phone is on

def _run(cmd, timeout):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""

def magnetic_heading():
    """(heading the top of the phone points, magnetic degrees; tilt from flat) or None."""
    out = _run(["termux-sensor", "-s", "Rotation Vector", "-n", "2"], 20)
    vals = None
    for block in out.replace("}\n{", "}\x00{").split("\x00"):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        for k, v in d.items():
            if "Game" not in k and isinstance(v, dict) and v.get("values"):
                vals = v["values"]
    if not vals or len(vals) < 3:
        return None
    x, y, z = vals[0], vals[1], vals[2]
    w = vals[3] if len(vals) > 3 else math.sqrt(max(0.0, 1 - x*x - y*y - z*z))
    r01 = 2*x*y - 2*z*w
    r11 = 1 - 2*x*x - 2*z*z
    r22 = 1 - 2*x*x - 2*y*y
    top = (math.degrees(math.atan2(r01, r11)) + 360) % 360
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, abs(r22)))))
    return top, tilt

def wifi_ssid():
    """Name of the Wi-Fi network the phone is connected to, or None (hotspot, no Wi-Fi)."""
    try:
        d = json.loads(_run(["termux-wifi-connectioninfo"], 15))
    except ValueError:
        return None
    ssid = (d.get("ssid") or "").strip().strip('"')
    if d.get("supplicant_state") != "COMPLETED" or not ssid or ssid == "<unknown ssid>":
        return None
    return ssid

def read_house():
    try:
        return open(HOUSE_FILE).read().strip() or None
    except OSError:
        return None

def save_house(ssid):
    if ssid:
        open(HOUSE_FILE, "w").write(ssid)
    elif os.path.exists(HOUSE_FILE):
        os.remove(HOUSE_FILE)

def at_house():
    h = read_house()
    if not h:
        return False
    s = wifi_ssid()
    return bool(s) and s.lower() == h.lower()

def read_offset():
    try:
        return float(open(OFFSET_FILE).read()), True
    except (OSError, ValueError):
        return DEFAULT_OFFSET, False

def save_offset(off):
    open(OFFSET_FILE, "w").write("%.1f" % off)

LAST_FIX_SEC = 30   # a "last known" GPS fix this recent counts when a new request gets no answer

def _fix(out):
    try:
        d = json.loads(out)
        spd = d.get("speed")
        return {"t": time.time(), "lat": d["latitude"], "lon": d["longitude"],
                "acc": d.get("accuracy") or 10,
                "speed_kt": None if spd is None else spd * KT,
                "bearing": d.get("bearing")}, d
    except Exception:
        return None, None

def gps_fix():
    g, d = _fix(_run(["termux-location", "-p", "gps", "-r", "once"], 45))
    if g:
        return g
    # Android sometimes leaves a single GPS request unanswered even with a good signal.
    # Its last known fix is fine when it is recent.
    g, d = _fix(_run(["termux-location", "-p", "gps", "-r", "last"], 15))
    if g and d.get("elapsedMs") is not None and d["elapsedMs"] <= LAST_FIX_SEC * 1000:
        return g
    return None

def write_gps(g):
    try:
        tmp = GPS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(g, f)
        os.replace(tmp, GPS_FILE)
    except OSError:
        pass

def read_gps(max_age=45):
    try:
        g = json.load(open(GPS_FILE))
        return g if time.time() - g.get("t", 0) <= max_age else None
    except Exception:
        return None

def combine(heading, awa, aws, sog, cog):
    """True wind (from-direction, speed) from bow-relative apparent wind and boat motion."""
    th = math.radians(heading + awa + 180)          # direction the apparent air is moving
    vx, vy = aws * math.sin(th), aws * math.cos(th)
    if sog:
        vx += sog * math.sin(math.radians(cog))
        vy += sog * math.cos(math.radians(cog))
    return (math.degrees(math.atan2(-vx, -vy)) + 360) % 360, math.hypot(vx, vy)

def parse_position(s):
    u = s.upper()
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", u)]
    a = [abs(n) for n in nums]
    if len(a) == 2:
        lat, lon = a
    elif len(a) == 4 and a[1] < 60 and a[3] < 60:
        lat, lon = a[0] + a[1] / 60, a[2] + a[3] / 60
    elif len(a) == 6 and max(a[1], a[2], a[4], a[5]) < 60:
        lat = a[0] + a[1] / 60 + a[2] / 3600
        lon = a[3] + a[4] / 60 + a[5] / 3600
    else:
        raise ValueError
    if lat > 90 or lon > 180:
        raise ValueError
    if "S" in u or nums[0] < 0:
        lat = -lat
    if "E" not in u:
        lon = -lon     # West assumed unless you type E
    return lat, lon

def ddm(v, pos, neg):
    h = pos if v >= 0 else neg
    v = abs(v)
    d = int(v)
    return "%d°%06.3f' %s" % (d, (v - d) * 60, h)

def dist_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))

def compass(d):
    return ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW",
            "W", "WNW", "NW", "NNW"][int(round((d % 360) / 22.5)) % 16]

def wrap(a):
    return (a + 180) % 360 - 180

def circ_mean(degs):
    s = sum(math.sin(math.radians(d)) for d in degs)
    c = sum(math.cos(math.radians(d)) for d in degs)
    return (math.degrees(math.atan2(s, c)) + 360) % 360

class Nav:
    """Samples compass and GPS in the background every 10 seconds."""
    def __init__(self):
        self.heading = None      # true heading of the bow
        self.htime = 0
        self.gps = None
        self.calibrated = False
        self.hist = collections.deque()
        self.last = None
        self.prev_cog = None
        self.turn_until = 0
        self.house = False       # on the house Wi-Fi: fixed heading, compass ignored

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()
        return self

    def _loop(self):
        threading.Thread(target=self._gps_loop, daemon=True).start()
        next_house = 0
        while True:                     # compass every 5 seconds, never waits on GPS
            if time.time() >= next_house:
                was, self.house = self.house, at_house()
                next_house = time.time() + HOUSE_CHECK_SEC
                if self.house != was:
                    print("House Wi-Fi: bow fixed at %d°, compass ignored" % HOUSE_HEADING if self.house
                          else "Off the house Wi-Fi: using the compass", flush=True)
            if self.house:
                self.heading, self.htime = HOUSE_HEADING, time.time()
                time.sleep(5)
                continue
            h = magnetic_heading()
            if h and h[1] <= MAX_TILT:
                off, self.calibrated = read_offset()
                self.heading = (h[0] + off) % 360
                self.htime = time.time()
            time.sleep(5)

    def _gps_loop(self):
        while True:
            g = read_gps(45)            # the anchor alarm keeps this fresh when it runs
            if g is None:
                g = gps_fix()
                if g:
                    write_gps(g)
            if g and g.get("speed_kt") and g["speed_kt"] >= 2 and g.get("bearing") is not None:
                if self.prev_cog is not None and abs(wrap(g["bearing"] - self.prev_cog)) > TURN_DEG:
                    self.turn_until = time.time() + TURN_HOLD
                self.prev_cog = g["bearing"]
            self.gps = g
            time.sleep(10)

    def true_wind(self, awa, aws, gust):
        if awa is None or aws is None:
            return None
        now = time.time()
        sog, cog = 0.0, 0.0
        g = self.gps
        if g and g.get("speed_kt") is not None and g["speed_kt"] >= MIN_SOG and g.get("bearing") is not None:
            sog, cog = g["speed_kt"], g["bearing"]
        if self.house:                                # at the house: fixed bow, not moving
            sog, cog = 0.0, 0.0
            hdg, src, cal = HOUSE_HEADING, "house", True
        elif sog >= GPS_HEADING_SOG:
            hdg, src, cal = cog, "gps", True          # at speed the boat goes where it points
        elif self.heading is not None and now - self.htime <= 60:
            hdg, src, cal = self.heading, "compass", self.calibrated
        else:
            return None
        d, s = combine(hdg, awa, aws, sog, cog)
        gs = combine(hdg, awa, gust, sog, cog)[1] if gust is not None else None
        res = {"heading": hdg, "dir": d, "speed": s, "gust": gs, "sog": sog,
               "cog": cog if sog else None, "calibrated": cal, "src": src, "turning": False}
        if sog < MIN_SOG:                              # stopped: no smoothing needed
            self.hist.clear()
            self.last = res
            return res
        if now < self.turn_until:                      # turning: readings don't line up, hold last value
            self.hist.clear()
            if self.last:
                held = dict(self.last, sog=sog, cog=cog, turning=True)
                return held
            return None
        self.hist.append((now, -s * math.sin(math.radians(d)), -s * math.cos(math.radians(d)), gs))
        while self.hist and now - self.hist[0][0] > SMOOTH_SEC:
            self.hist.popleft()
        vx = sum(h[1] for h in self.hist) / len(self.hist)
        vy = sum(h[2] for h in self.hist) / len(self.hist)
        gl = [h[3] for h in self.hist if h[3] is not None]
        res["dir"] = (math.degrees(math.atan2(-vx, -vy)) + 360) % 360
        res["speed"] = math.hypot(vx, vy)
        res["gust"] = sum(gl) / len(gl) if gl else None
        self.last = res
        return res
