import http.server, json, os, glob, csv, time, sys, subprocess, urllib.parse, threading
sys.path.insert(0, os.path.expanduser("~"))
import boatlog, nav, weather, settings, forecast, imagery

PORT = 8081
WX_HOURS = 12   # weather charts open at 12 hours (12, 24 or 48 with the buttons)
CHART_HOURS = (12, 24, 48)   # wind, distance and swing charts: 12, 24 or 48 hours, picked on each screen
MAX_HOURS = 48               # logs kept in memory for the charts

def read_rows(kind, cols, newest_only=False, since=None):
    cutoff = since if since is not None else time.time() - MAX_HOURS * 3600
    rows = []
    files = [p for p in glob.glob(os.path.join(boatlog._dir(), kind + "_*.csv"))
             if os.path.getmtime(p) >= cutoff]
    if newest_only and files:
        files = [max(files, key=os.path.getmtime)]
    for p in files:
        try:
            with open(p, newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        t = int(r["unix"])
                    except (KeyError, ValueError, TypeError):
                        continue
                    if t < cutoff:
                        continue
                    row = [t]
                    for c in cols:
                        v = r.get(c)
                        try:
                            row.append(float(v))
                        except (TypeError, ValueError):
                            row.append(None)
                    rows.append(row)
        except OSError:
            pass
    rows.sort(key=lambda x: x[0])
    return rows

# The dashboard asks for data every 5 seconds from every screen showing it. Reading 12 hours
# of logs each time kept the phone busy all night, so each log file is read once, then only
# the lines added since the last read.
_logs = {}                  # (file, columns) -> {"pos": bytes read, "idx": column positions, "rows": [...]}
_log_lock = threading.Lock()

def log_rows(kind, cols, after=None, hours=12):
    """Rows from the last `hours` of `kind` logs: [unix, col1, col2, ...], oldest first.
    With `after`, only rows logged after that unix time."""
    keep = time.time() - MAX_HOURS * 3600      # the cache holds the longest chart window
    cutoff = max(keep, time.time() - hours * 3600, (after or 0) + 1)
    cols = tuple(cols)
    out, seen = [], set()
    with _log_lock:
        for p in glob.glob(os.path.join(boatlog._dir(), kind + "_*.csv")):
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_mtime < keep:
                continue
            key = (p, cols)
            seen.add(key)
            c = _logs.get(key)
            if c is None or st.st_size < c["pos"]:       # new file, or a file that was replaced
                c = _logs[key] = {"pos": 0, "idx": None, "rows": []}
            if st.st_size > c["pos"]:
                try:
                    with open(p, "rb") as f:
                        f.seek(c["pos"])
                        chunk = f.read()
                except OSError:
                    chunk = b""
                end = chunk.rfind(b"\n") + 1           # a line still being written waits for the next read
                c["pos"] += end
                for r in csv.reader(chunk[:end].decode("utf-8", "replace").splitlines()):
                    if c["idx"] is None:                 # first line is the header
                        c["idx"] = [r.index(n) if n in r else None for n in ("unix",) + cols]
                        continue
                    row = []
                    for i in c["idx"]:
                        try:
                            row.append(float(r[i]))
                        except (TypeError, ValueError, IndexError):
                            row.append(None)
                    if row[0] is None:
                        continue
                    row[0] = int(row[0])
                    c["rows"].append(row)
            rows = c["rows"]
            if rows and rows[0][0] < keep:
                rows = c["rows"] = [r for r in rows if r[0] >= keep]
            if rows and rows[-1][0] >= cutoff:
                out.extend(r for r in rows if r[0] >= cutoff)
        for key in [k for k in _logs if k[1] == cols and k not in seen
                    and os.path.basename(k[0]).startswith(kind + "_")]:
            del _logs[key]                               # file is now older than the history shown
    out.sort(key=lambda x: x[0])
    return out

H = os.path.expanduser("~")

# The dashboard page, its style and script, and the guide are files in ~/bw-web/
# (src/phone/web/ in the code), put there by the installer.
_here = os.path.dirname(os.path.abspath(__file__))
WEB = next((d for d in (os.path.join(_here, "bw-web"), os.path.join(_here, "web")) if os.path.isdir(d)),
           os.path.join(_here, "bw-web"))
WEB_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
             ".js": "text/javascript; charset=utf-8"}

def web_file(name):
    """(contents, content type) of a file in the web folder. Only plain file names are served."""
    name = os.path.basename(name)
    ctype = WEB_TYPES.get(os.path.splitext(name)[1])
    try:
        if not ctype:
            raise OSError
        with open(os.path.join(WEB, name), "rb") as f:
            return f.read(), ctype
    except OSError:
        return ("Not found: %s. Run the BoatWatch installer again." % name).encode(), "text/plain; charset=utf-8"

ALARM_FILES = {"Wind": ".alarm_wind", "Anchor": ".alarm_anchor", "Watchdog": ".alarm_watchdog"}

def readf(name):
    try:
        return open(os.path.join(H, name)).read().strip()
    except OSError:
        return None

_running = {}

def running(name):
    """Whether a script is running. Checked at most every 3 seconds, since every screen
    showing the dashboard asks for the status every 5 seconds."""
    t, r = _running.get(name, (0, None))
    if time.time() - t > 3:
        r = subprocess.run(["pgrep", "-f", name], capture_output=True).returncode == 0
        _running[name] = (time.time(), r)
    return r

def status():
    alarms = {k: readf(f) for k, f in ALARM_FILES.items() if readf(f)}
    lines = []
    for n in ("wind", "anchor"):
        s = readf("." + n + "_status")
        if s and running(n + ".py"):
            t, _, c = s.partition("\n")
            lines.append([t, c])
    guarding = running("anchor.py") or (running("wind.py") and readf(".wind_limits") not in (None, "monitor"))
    if guarding and not running("watchdog.py"):
        ensure_watchdog()
    return {"now": int(time.time()), "alarms": alarms, "status": lines,
            "weather": weather.read() if running("wind.py") else None,
            "limits": readf(".wind_limits") if running("wind.py") else None,
            "radius": readf(".anchor_radius") if anchor_on() else None,
            "radius_temp": anchor_on() and os.path.exists(os.path.join(H, ".anchor_radius_temp")),
            "anchor_pos": anchor_pos() if anchor_on() else None,
            "last_anchor": last_anchor(),
            "compass": dict(zip(("offset", "calibrated"), nav.read_offset())),
            "house": nav.read_house()}

def clear_temp():
    """A radius was set: it's no longer the Drop-Anchor temporary one."""
    try:
        os.remove(os.path.join(H, ".anchor_radius_temp"))
    except OSError:
        pass

def anchor_on():
    """The anchor alarm is running: it has an anchor position and its heartbeat is fresh.
    Doesn't depend on GPS rows (those stop when the fix is poor) or on matching process names."""
    try:
        return readf(".anchor_pos") is not None and time.time() - os.path.getmtime(os.path.join(H, ".hb_anchor")) <= 240
    except OSError:
        return False

def anchor_pos():
    """Anchor position of the running anchor alarm, from ~/.anchor_pos or the anchor log."""
    if readf(".anchor_pos") == "wait":   # Anchor here, still waiting for the first GPS fix
        return None
    try:
        lat, lon = [float(x) for x in readf(".anchor_pos").split()]
    except Exception:
        rows = read_rows("anchor", ["anchor_lat", "anchor_lon"], newest_only=True)
        if not rows or rows[-1][1] is None or rows[-1][2] is None:
            return None
        lat, lon = rows[-1][1], rows[-1][2]
    return {"lat": lat, "lon": lon, "text": nav.ddm(lat, "N", "S") + "   " + nav.ddm(lon, "E", "W")}

def last_anchor():
    """Last anchor spot and radius, saved by the anchor alarm. Kept after Stop and phone restarts."""
    try:
        lat, lon, r, t = [float(x) for x in readf(".anchor_last").split()[:4]]
    except Exception:
        return None
    d = {"lat": lat, "lon": lon, "radius": r, "t": int(t),
         "text": nav.ddm(lat, "N", "S") + "   " + nav.ddm(lon, "E", "W"), "dist_ft": None}
    g = nav.read_gps(900)
    if g:
        d["dist_ft"] = round(nav.dist_m(lat, lon, g["lat"], g["lon"]) * 3.28084)
    return d

def ensure_watchdog():
    if not running("watchdog.py"):
        subprocess.Popen(["nohup", "python", os.path.join(H, "watchdog.py")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

def start_wind(args):
    subprocess.run(["pkill", "-f", "wind.py"])
    try:
        os.remove(os.path.join(H, ".hb_wind"))
    except OSError:
        pass
    if args == "monitor":
        if not running("anchor.py"):
            subprocess.run(["pkill", "-f", "watchdog.py"])
            subprocess.run(["termux-notification-remove", "watchdogalarm"])
    else:
        ensure_watchdog()
    subprocess.Popen(["bash", "-c", "termux-wake-lock; python ~/fixip.py --quiet; "
                      "nohup python ~/wind.py %s > ~/wind_custom.log 2>&1 &" % args], start_new_session=True)

def start_anchor(args):
    subprocess.run(["pkill", "-f", "anchor.py"])
    ensure_watchdog()
    subprocess.Popen(["bash", "-c", "termux-wake-lock; nohup python ~/anchor.py %s > ~/anchor_run.log 2>&1 &" % args],
                     start_new_session=True)

def sh(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except Exception as e:
        return 1, str(e)

def local_ip():
    import socket, fcntl, struct
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for name in ("swlan0", "ap0", "softap0", "wlan1", "wlan0"):
        try:
            res = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name.encode()))
            return name, socket.inet_ntoa(res[20:24])
        except OSError:
            pass
    return None, None

def control2(f):
    """Dashboard actions beyond the basic controls. Returns a message, or a dict with a question."""
    a = f.get("action")
    if a == "settings_save":
        problems = settings.save({k: v for k, v in f.items() if k in settings.DEFAULTS})
        return ("Not saved. " + " ".join(p + "." for p in problems)) if problems else "Settings saved. The alarms use them within a few seconds."
    if a == "settings_reset":
        settings.reset()
        return "All settings are back to their defaults"
    if a == "anchor":
        r = float(f.get("r", 0))
        if r <= 0:
            return "Enter an alarm radius in feet"
        if f.get("mode") == "here":
            start_anchor("--radius %g --here" % r)
            return "Anchor alarm starting at the boat's current GPS position, radius %d ft" % r
        try:
            lat, lon = nav.parse_position(f.get("pos", ""))
        except Exception:
            return "Could not read that position. Example: 61 13.066 N 149 44.596 W"
        g = nav.read_gps(900)
        if g and not f.get("force"):
            miles = nav.dist_m(lat, lon, g["lat"], g["lon"]) / 1609.34
            if miles > 1:
                return {"msg": "", "confirm": "%s %s is %.1f miles from the boat. Use it anyway?"
                        % (nav.ddm(lat, "N", "S"), nav.ddm(lon, "E", "W"), miles)}
        start_anchor("--radius %g --lat %.7f --lon %.7f" % (r, lat, lon))
        return "Anchor alarm starting at %s %s, radius %d ft" % (nav.ddm(lat, "N", "S"), nav.ddm(lon, "E", "W"), r)
    if a == "drop":
        # Drop-Anchor: mark the boat's GPS position now, with a wide temporary radius
        # until the real radius is set after backing down
        if anchor_on() and not f.get("force"):
            return {"msg": "", "confirm": "An anchor alarm is already running. Drop the anchor here instead, at the boat's current position?"}
        r = settings.get("drop_radius_ft")
        start_anchor("--radius %g --here --dropped" % r)
        return ("Anchor dropped at the boat's current position. Temporary radius %d ft: after you've let out rode "
                "and backed down, open the dashboard and tap Fit to boat or type the radius." % r)
    if a == "anchor_last":
        la = last_anchor()
        if not la:
            return "No saved anchor spot yet"
        r = float(f.get("r") or 0) or la["radius"]
        if la["dist_ft"] is not None and la["dist_ft"] > 5280 and not f.get("force"):
            return {"msg": "", "confirm": "The last spot is %.1f miles from the boat. Use it anyway?"
                    % (la["dist_ft"] / 5280)}
        start_anchor("--radius %g --lat %.7f --lon %.7f" % (r, la["lat"], la["lon"]))
        return "Anchor alarm restarting at the last spot, %s, radius %d ft" % (la["text"], r)
    if a == "fixip":
        code, out = sh(["python", os.path.join(H, "fixip.py")], 90)
        lines = [l for l in out.strip().splitlines() if l.strip()]
        return lines[-1] if lines else "Fix-IP gave no answer"
    if a == "backup":
        code, out = sh(["bash", os.path.join(H, ".shortcuts", "tasks", "Backup")], 120)
        return "Backup saved to the BoatBackup folder" if code == 0 else "Backup failed"
    if a == "test_alarm":
        sh(["termux-vibrate", "-d", "1000", "-f"], 15)
        sh(["termux-tts-speak", "-s", "ALARM", "BoatWatch test alarm"], 30)
        return "Test played on the alarm channel. If you heard nothing, check alarm volume and Do Not Disturb."
    if a == "stop_all":
        for b in ("Wind-Stop", "Anchor-Stop"):
            sh(["bash", os.path.join(H, ".shortcuts", b)], 60)
        return "Wind and anchor alarms stopped"
    if a == "shutdown":
        # Everything off, this dashboard too. Runs a moment later on its own, so this
        # answer reaches the page first. The next Boat-Watch tap is a fresh start.
        open(os.path.join(H, ".bw_shutting_down"), "w").close()   # Boat-Watch waits for this to go
        subprocess.Popen(["bash", "-c",
            "sleep 1; bash ~/.shortcuts/Wind-Stop; bash ~/.shortcuts/Anchor-Stop; "
            "pkill -f 'w[a]tchdog.py'; pkill -f 'tablet_w[a]tch.py'; "   # [a] so these don't match this command itself
            "for n in boatstatus windalarm anchoralarm watchdogalarm wxadvisory winddata; do termux-notification-remove $n; done; "
            "rm -f ~/.alarm_wind ~/.alarm_anchor ~/.alarm_watchdog ~/.alarm_volume_set; "
            "termux-wake-unlock; pkill -f 'd[a]sh.py'; sleep 1; rm -f ~/.bw_shutting_down"], start_new_session=True)
        return "BoatWatch is shutting down: all alarms, the watchdog and this dashboard. Tap Boat-Watch to start it again."
    if a == "house_set":
        s = nav.wifi_ssid()
        if not s:
            return ("Could not read the Wi-Fi name. Connect the phone to the house Wi-Fi, "
                    "and check Termux:API has location allowed and location is on.")
        nav.save_house(s)
        return "House Wi-Fi set to %s. On it, the bow is taken as %d° and the compass is ignored (within a minute)." % (s, settings.get("house_heading"))
    if a == "house_clear":
        nav.save_house(None)
        return "House Wi-Fi cleared. The compass is always used."
    if a in ("compass_true", "compass_gps"):
        hs = []
        for i in range(4):
            h = nav.magnetic_heading()
            if h and h[1] <= settings.get("compass_max_tilt"):
                hs.append(h[0])
        if len(hs) < 2:
            return "Compass not reading. Lay the phone flat, top toward the bow, and try again."
        mag = nav.circ_mean(hs)
        if a == "compass_true":
            true_h = float(f.get("h", -1))
            if not 0 <= true_h <= 360:
                return "Enter the bow's true heading, 0 to 360"
        else:
            g = nav.read_gps(30) or nav.gps_fix()
            if not g or (g.get("speed_kt") or 0) < 4 or g.get("bearing") is None:
                return "Need to be motoring straight at 4 kt or more for a GPS calibration"
            true_h = g["bearing"]
        off = nav.wrap(true_h - mag)
        nav.save_offset(off)
        return "Compass calibrated: reads %d° magnetic, bow %d° true, offset %+d°" % (mag, true_h, off)
    return None

def check():
    items = []
    def add(name, state, text):
        items.append({"name": name, "state": state, "text": text})
    code, out = sh(["termux-battery-status"], 15)
    try:
        b = json.loads(out)
    except ValueError:
        b = None
    add("Termux:API", "ok" if b else "fail",
        "Responding" if b else "Not responding. Install Termux:API from F-Droid, or force stop it in Settings and try again.")
    if b:
        pct = b.get("percentage")
        charging = b.get("plugged", "UNPLUGGED") != "UNPLUGGED" and b.get("status") != "DISCHARGING"
        add("Battery", "ok" if charging or (pct or 0) >= 40 else "warn",
            "%s%%, %s" % (pct, "charging" if charging else "not charging"))
    iface, ip = local_ip()
    if not ip:
        add("Network", "fail", "No Wi-Fi or hotspot. Turn on the phone's hotspot.")
    elif iface == "wlan0":
        add("Network", "warn", "On Wi-Fi at %s, not the phone's own hotspot. Fine at home, use the hotspot on the boat." % ip)
    else:
        add("Network", "ok", "Hotspot on, phone at %s" % ip)
    if running("wind.py"):
        # Time of the last reading actually logged from the station. (The wind script's status
        # file also changes when it starts, so it can look fresh with no station connected.)
        w = log_rows("wind", ["wind_kt"], hours=MAX_HOURS)
        age = time.time() - w[-1][0] if w else 1e9
        if age < 60:
            add("Weather station", "ok", "Last reading %d s ago" % age)
        elif age < 1e8:
            ago = "%d min" % (age // 60) if age < 5400 else "%.1f hours" % (age / 3600)
            add("Weather station", "fail", "Last reading %s ago. Tap Fix-IP, check the console is powered and on the hotspot." % ago)
        else:
            add("Weather station", "fail", "No readings in the last %d hours. Tap Fix-IP, check the console is powered and on the hotspot." % MAX_HOURS)
        s = weather.read()
        if s and s.get("baro_mb") is not None and s.get("humidity") is not None:
            add("Pressure and humidity", "ok", "%.1f mb, %.0f°F, humidity %.0f%%%s" % (
                s["baro_mb"], s["temp_f"], s["humidity"],
                "" if s.get("have_3h") else ". 3-hour pressure trend starts after 3 hours of readings"))
        elif age < 60:
            add("Pressure and humidity", "warn", "Not in the station data yet. Checked once a minute, try again shortly.")
    else:
        add("Weather station", "info", "Wind alarm or monitor not running")
    g = nav.read_gps(120)
    if not g:
        code, out = sh(["termux-location", "-p", "gps", "-r", "once"], 30)
        try:
            d = json.loads(out)
            g = {"acc": d.get("accuracy") or 10}
        except ValueError:
            g = None
    add("GPS", "ok" if g else "fail",
        "Fix, accuracy +/- %d ft" % (g["acc"] * 3.28) if g else
        "No fix. Allow Termux:API location 'all the time' with precise on, and move near a window.")
    house = nav.read_house()
    h = nav.magnetic_heading()
    off, cal = nav.read_offset()
    if house and nav.at_house():
        add("Compass", "info", "On the house Wi-Fi (%s): bow fixed at %d°, compass ignored" % (house, settings.get("house_heading")))
    elif not h:
        add("Compass", "fail", "Not reading")
    elif h[1] > settings.get("compass_max_tilt"):
        add("Compass", "warn", "Phone tilted %d°. Lay it flat, top toward the bow." % h[1])
    else:
        add("Compass", "ok" if cal else "warn",
            "Bow %d° true. " % ((h[0] + off) % 360) + ("Calibrated, offset %+d°" % off if cal else "Not calibrated yet, see Calibrate compass"))
    for n, label in (("wind.py", "Wind alarm"), ("anchor.py", "Anchor alarm"), ("watchdog.py", "Watchdog")):
        add(label, "ok" if running(n) else "info", "Running" if running(n) else "Not running")
    shared = os.path.isdir(os.path.join(H, "storage", "shared"))
    add("Logs and backups", "ok" if shared else "warn",
        "Saved to phone storage (BoatLog, BoatBackup)" if shared else "Run termux-setup-storage in Termux and tap Allow")
    return items

def control(f):
    m = control2(f)
    if m is not None:
        return m
    a = f.get("action")
    if a == "silence":
        for n in ("wind_ack", "anchor_ack", "watchdog_ack"):
            open(os.path.join(H, n), "w").close()
        return "Silenced what was sounding. Other alarms stay on"
    if a == "radius_fit":
        if not anchor_on() or readf(".anchor_radius") is None:
            return "Anchor alarm is not running"
        d = boatlog.recent_anchor_dist(60)
        if d is None:
            return "No recent GPS distance from the anchor. Try again in a minute."
        new = d + settings.get("fit_margin_ft")
        open(os.path.join(H, ".anchor_radius"), "w").write(str(new))
        clear_temp()
        return "Anchor radius now %d ft: boat is %d ft from the anchor, plus %d ft" % (new, d, settings.get("fit_margin_ft"))
    if a == "radius":
        r = readf(".anchor_radius")
        if r is None or not anchor_on():
            return "Anchor alarm is not running. Set it on the phone."
        new = float(f["set"]) if f.get("set") else float(r) + float(f.get("d", 0))
        new = max(5, new)
        open(os.path.join(H, ".anchor_radius"), "w").write(str(new))
        clear_temp()
        return "Anchor radius now %d ft" % new
    if a == "wind":
        g, s = float(f["g"]), float(f["s"])
        if running("wind.py") and readf(".wind_limits") not in (None, "monitor"):
            open(os.path.join(H, ".wind_limits"), "w").write("%g %g" % (g, s))
            return "Wind alarm now %g kt gust or %g kt sustained" % (g, s)
        start_wind("%g %g" % (g, s))
        return "Starting wind alarm at %g kt gust or %g kt sustained" % (g, s)
    if a == "monitor":
        start_wind("monitor")
        return "Wind monitor only, no wind alarm"
    if a in ("stop_wind", "stop_anchor"):
        subprocess.Popen(["bash", os.path.join(H, ".shortcuts", "Wind-Stop" if a == "stop_wind" else "Anchor-Stop")])
        return "Wind alarm stopped" if a == "stop_wind" else "Anchor alarm stopped"
    return "Unknown action"

WIND_COLS = ["wind_kt", "gust_kt", "wind_dir", "true_dir", "true_kt", "true_gust_kt", "sog_kt", "heading_src", "heading_true"]
ANCHOR_COLS = ["lat", "lon", "accuracy_ft", "dist_ft", "anchor_lat", "anchor_lon", "radius_ft"]

def data(wxh=WX_HOURS, after_w=None, after_a=None, wx_t=None, hours=12):
    # Every chart covers the last `hours` (12, 24 or 48, picked on each screen) across all log files, so trends carry through
    # stops, restarts and Monitor. The page picks out the current anchor spot for the swing plot.
    # A page that already has the data sends the time of its newest rows (after_w, after_a)
    # and gets only what is new; it sends wx_t to skip weather rows it already has.
    live = anchor_on()
    pos = anchor_pos() if live else None
    wx_t2, wx = wx_rows(wxh)
    return {
        "now": int(time.time()),
        "hours": hours,
        "full": after_w is None,
        "wind": log_rows("wind", WIND_COLS, after_w, hours),
        "anchor": log_rows("anchor", ANCHOR_COLS, after_a, hours),
        "anchor_live": live,
        "anchor_at": [pos["lat"], pos["lon"]] if pos else None,
        "wx": None if wx_t == wx_t2 else wx,
        "wx_t": wx_t2,
        "wx_step": WX_STEP.get(wxh, WX_STEP[WX_HOURS]),
    }

_wx = {}
WX_STEP = {12: 120, 24: 240, 48: 480}   # chart window (hours) -> seconds between points

def wx_rows(wxh=WX_HOURS):
    """Pressure, air temperature and dew point for the last wxh hours, one point every 2 to 8 minutes."""
    wxh = wxh if wxh in WX_STEP else WX_HOURS
    c = _wx.get(wxh)
    if not c or time.time() - c[0] > 60:
        c = _wx[wxh] = (time.time(), weather.chart_rows(wxh, WX_STEP[wxh]))
    return "%d-%d" % (wxh, c[0]), c[1]





class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/img/"):      # saved satellite imagery
            code, body, ctype, cache = imagery.web_get(self.path)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/help"):
            body, ctype = web_file("help.html")
        elif self.path == "/map":
            body, ctype = web_file("map.html")
        elif self.path.startswith("/forecast"):
            body, ctype = web_file("forecast.html")
        elif self.path == "/route":
            body, ctype = web_file("route.html")
        elif self.path == "/rt/data":
            body, ctype = forecast.load(forecast.ROUTE_FILE), "application/json"
        elif self.path.startswith("/fc/data"):
            body, ctype = forecast.load(), "application/json"
        elif self.path.startswith("/fc/obs"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                days = int(q["days"][0])
            except (KeyError, ValueError):
                days = None
            body, ctype = json.dumps(forecast.obs(days), separators=(",", ":")).encode(), "application/json"
        elif self.path.startswith("/web/"):
            body, ctype = web_file(urllib.parse.urlparse(self.path).path[5:])
        elif self.path.startswith("/settings"):
            body = json.dumps(settings.listing()).encode()
            ctype = "application/json"
        elif self.path.startswith("/check"):
            body = json.dumps(check()).encode()
            ctype = "application/json"
        elif self.path.startswith("/status"):
            body = json.dumps(status()).encode()
            ctype = "application/json"
        elif self.path.startswith("/data"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            def qnum(k, default=None):
                try:
                    return int(q[k][0])
                except (KeyError, ValueError):
                    return default
            h = qnum("h", 12)
            body = json.dumps(data(qnum("wxh", WX_HOURS), qnum("after_w"), qnum("after_a"),
                                   q.get("wx_t", [None])[0], h if h in CHART_HOURS else 12),
                              separators=(",", ":")).encode()
            ctype = "application/json"
        else:
            body, ctype = web_file("dash.html")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n)
        try:
            if self.path.startswith("/fc/save"):   # the Forecasts page keeping what it downloaded
                m = forecast.save(raw)
            elif self.path == "/rt/save":           # the Route page keeping its route, weather and summary
                m = forecast.save(raw, forecast.ROUTE_FILE)
            elif self.path.startswith("/img/cmd"):
                m = imagery.web_post(raw)
            else:
                m = control({k: v[0] for k, v in urllib.parse.parse_qs(raw.decode(errors="ignore")).items()})
        except Exception as e:
            m = "Could not do that: %s" % e
        body = json.dumps(m if isinstance(m, dict) else {"msg": m}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass

if not running("wind.py"):   # always open with readings: start Monitor if no wind alarm is running
    try:
        start_wind("monitor")
        print("Started Monitor (readings, no wind alarm)", flush=True)
    except Exception as e:
        print("Could not start Monitor:", e, flush=True)
print("Dashboard at http://localhost:%d" % PORT, flush=True)
http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
