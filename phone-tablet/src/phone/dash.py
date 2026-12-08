import http.server, json, os, glob, csv, time, sys, subprocess, urllib.parse, threading
sys.path.insert(0, os.path.expanduser("~"))
import boatlog, nav, weather

PORT = 8081
HOURS = 12   # how much history the dashboard shows

def read_rows(kind, cols, newest_only=False, since=None):
    cutoff = since if since is not None else time.time() - HOURS * 3600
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

def log_rows(kind, cols, after=None):
    """Rows from the last HOURS of `kind` logs: [unix, col1, col2, ...], oldest first.
    With `after`, only rows logged after that unix time."""
    cutoff = time.time() - HOURS * 3600
    cols = tuple(cols)
    out, seen = [], set()
    with _log_lock:
        for p in glob.glob(os.path.join(boatlog._dir(), kind + "_*.csv")):
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_mtime < cutoff:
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
            if rows and rows[0][0] < cutoff:
                rows = c["rows"] = [r for r in rows if r[0] >= cutoff]
            out.extend(rows if after is None else [r for r in rows if r[0] > after])
        for key in [k for k in _logs if k[1] == cols and k not in seen
                    and os.path.basename(k[0]).startswith(kind + "_")]:
            del _logs[key]                               # file is now older than HOURS
    out.sort(key=lambda x: x[0])
    return out

H = os.path.expanduser("~")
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
            "anchor_pos": anchor_pos() if anchor_on() else None,
            "last_anchor": last_anchor(),
            "compass": dict(zip(("offset", "calibrated"), nav.read_offset())),
            "house": nav.read_house()}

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
    if a == "house_set":
        s = nav.wifi_ssid()
        if not s:
            return ("Could not read the Wi-Fi name. Connect the phone to the house Wi-Fi, "
                    "and check Termux:API has location allowed and location is on.")
        nav.save_house(s)
        return "House Wi-Fi set to %s. On it, the bow is taken as %d° and the compass is ignored (within a minute)." % (s, nav.HOUSE_HEADING)
    if a == "house_clear":
        nav.save_house(None)
        return "House Wi-Fi cleared. The compass is always used."
    if a in ("compass_true", "compass_gps"):
        hs = []
        for i in range(4):
            h = nav.magnetic_heading()
            if h and h[1] <= nav.MAX_TILT:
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
        w = log_rows("wind", ["wind_kt"])
        age = time.time() - w[-1][0] if w else 1e9
        if age < 60:
            add("Weather station", "ok", "Last reading %d s ago" % age)
        elif age < 1e8:
            ago = "%d min" % (age // 60) if age < 5400 else "%.1f hours" % (age / 3600)
            add("Weather station", "fail", "Last reading %s ago. Tap Fix-IP, check the console is powered and on the hotspot." % ago)
        else:
            add("Weather station", "fail", "No readings in the last %d hours. Tap Fix-IP, check the console is powered and on the hotspot." % HOURS)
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
        add("Compass", "info", "On the house Wi-Fi (%s): bow fixed at %d°, compass ignored" % (house, nav.HOUSE_HEADING))
    elif not h:
        add("Compass", "fail", "Not reading")
    elif h[1] > nav.MAX_TILT:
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
        return "Alarms silenced"
    if a == "radius_fit":
        if not anchor_on() or readf(".anchor_radius") is None:
            return "Anchor alarm is not running"
        d = boatlog.recent_anchor_dist(60)
        if d is None:
            return "No recent GPS distance from the anchor. Try again in a minute."
        new = d + 25
        open(os.path.join(H, ".anchor_radius"), "w").write(str(new))
        return "Anchor radius now %d ft: boat is %d ft from the anchor, plus 25 ft" % (new, d)
    if a == "radius":
        r = readf(".anchor_radius")
        if r is None or not anchor_on():
            return "Anchor alarm is not running. Set it on the phone."
        new = float(f["set"]) if f.get("set") else float(r) + float(f.get("d", 0))
        new = max(5, new)
        open(os.path.join(H, ".anchor_radius"), "w").write(str(new))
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

def data(wxh=HOURS, after_w=None, after_a=None, wx_t=None):
    # Every chart covers the last HOURS across all log files, so trends carry through
    # stops, restarts and Monitor. The page picks out the current anchor spot for the swing plot.
    # A page that already has the data sends the time of its newest rows (after_w, after_a)
    # and gets only what is new; it sends wx_t to skip weather rows it already has.
    live = anchor_on()
    pos = anchor_pos() if live else None
    wx_t2, wx = wx_rows(wxh)
    return {
        "now": int(time.time()),
        "hours": HOURS,
        "full": after_w is None,
        "wind": log_rows("wind", WIND_COLS, after_w),
        "anchor": log_rows("anchor", ANCHOR_COLS, after_a),
        "anchor_live": live,
        "anchor_at": [pos["lat"], pos["lon"]] if pos else None,
        "wx": None if wx_t == wx_t2 else wx,
        "wx_t": wx_t2,
        "wx_step": WX_STEP.get(wxh, WX_STEP[HOURS]),
    }

_wx = {}
WX_STEP = {12: 120, 24: 240, 48: 480}   # chart window (hours) -> seconds between points

def wx_rows(hours=HOURS):
    """Pressure, air temperature and dew point for the last HOURS, one point every 2 minutes."""
    hours = hours if hours in WX_STEP else HOURS
    c = _wx.get(hours)
    if not c or time.time() - c[0] > 60:
        c = _wx[hours] = (time.time(), weather.chart_rows(hours, WX_STEP[hours]))
    return "%d-%d" % (hours, c[0]), c[1]

PAGE = r'''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BoatWatch</title>
<style>
:root{color-scheme:dark;--bg:#0b1118;--panel:#121a24;--ink:#e8eef5;--mute:#93a3b5;--grid:#243345;--alarm:#ff6b5a;--gust:#338ced;--wind:#00a888;--hov:#f2c94c}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.4 system-ui,-apple-system,sans-serif}
header{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;padding:12px}
.tile{background:var(--panel);border-radius:10px;padding:10px 12px}
.tile b{display:block;font-size:clamp(22px,6vw,30px);font-weight:600;line-height:1.15;white-space:nowrap}
.tile span{color:var(--mute);font-size:13px}
.warn,.warn b{color:var(--alarm)}
main{padding:0 12px 16px;display:grid;gap:14px;align-items:start}
@media(min-width:900px){main{grid-template-columns:minmax(0,1.15fr) minmax(0,1fr)}}
.card{background:var(--panel);border-radius:10px;padding:10px}
h2{font-size:14px;font-weight:600;margin:2px 4px 8px;color:var(--mute)}
.plot{position:relative;aspect-ratio:1;width:100%;max-height:80vh}
.ts{position:relative;height:170px;margin-bottom:10px;touch-action:pan-y}
svg.f{position:absolute;inset:0;width:100%;height:100%}
svg text{fill:var(--mute);font-size:11px}
.legend{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--mute);margin:6px 4px 0;flex-wrap:wrap}
.ramp{height:8px;width:120px;border-radius:4px}
.sw{display:inline-block;width:16px;height:3px;border-radius:2px;vertical-align:middle;margin-right:4px}
#readout{font-size:13px;margin:8px 4px 0;min-height:1.4em;color:var(--ink)}
.ctl{margin:0 12px 12px}.row{display:flex;flex-wrap:wrap;gap:8px;margin:4px 0 10px}
.ctl button{min-height:44px;padding:0 14px;border-radius:8px;border:1px solid var(--grid);background:#1b2633;color:var(--ink);font:inherit;font-size:15px}
.ctl button.on{border-color:var(--gust);background:#163a5f}.ctl button.stop{color:var(--alarm)}
.ctl button.big{width:100%;font-weight:600;font-size:17px}
.ctl input{width:84px;min-height:44px;border-radius:8px;border:1px solid var(--grid);background:#0b1118;color:var(--ink);font:inherit;font-size:16px;padding:0 10px}
.banner{background:#5a1a14;border:1px solid var(--alarm);color:#fff;border-radius:10px;padding:10px 12px;margin-bottom:10px;font-weight:600}
.ctlmsg{font-size:13px;color:var(--mute);min-height:1.4em}
.top{display:grid;gap:8px;margin:8px 12px 12px}.toprow{display:flex;gap:8px;align-items:stretch}
.topbtns{display:flex;flex-direction:column;gap:8px}.topbtns button{flex:1}
.stopask{background:#2a1512;border:1px solid var(--alarm);border-radius:10px;padding:10px 12px;font-weight:600}
.stopask .row{margin:8px 0 0}.ctl button.stopyes{background:#8b1e14;border-color:var(--alarm);color:#fff;font-weight:600}
.ctl.in{margin:0}.grp{border-top:4px solid var(--mute);padding-top:8px}
.g-wind{border-top-color:var(--wind)}.g-anchor{border-top-color:#b48cf2}.g-wx{border-top-color:var(--hov)}.g-tools{border-top-color:var(--grid)}
.gh{font-size:18px;font-weight:700;margin:2px 4px 10px;color:var(--ink)}
.tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-bottom:10px}.grp .tile,.top .tile{background:#0f1620}
.grp > h2{margin-top:12px}
.ainfo{background:#0f1620;border-radius:8px;padding:10px 12px;margin:4px 0 10px}
.ast{font-weight:600}.ast.on{color:#3fb950}.ast.off{color:var(--mute)}.ast.snd{color:var(--alarm)}
.apos{font-size:clamp(17px,4.6vw,21px);font-family:ui-monospace,Menlo,monospace;margin-top:4px}
.adist{color:var(--mute);font-size:13px;margin-top:2px}
.wxban{background:#4a3a0a;border:1px solid var(--hov);color:#fff;border-radius:10px;padding:10px 12px;margin-bottom:10px;font-weight:600}
.wxgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px;margin:0 0 12px}
.wxgrid div{background:#0f1620;border-radius:8px;padding:8px 10px}
.wxgrid b{display:block;font-size:22px;font-weight:600;white-space:nowrap}
.wxgrid span{color:var(--mute);font-size:13px}
.wxgrid .warn b{color:var(--hov)}
</style></head><body>
<section class="top ctl">
 <div class="toprow"><div class="tile" id="kA" style="flex:1"><span>Last update</span><b id="tAge">--</b><span id="tAgeSub"></span></div>
  <div class="topbtns"><button id="bClock" aria-label="Switch between AM/PM and 24-hour times">AM/PM</button><button class="stop" id="bStopAll">Stop all alarms</button></div></div>
 <div id="stopAsk" class="stopask" hidden><span>Stop the wind and anchor alarms?</span>
  <div class="row"><button class="stopyes" id="bStopYes">Yes, stop all</button><button id="bStopNo">Cancel</button></div></div>
 <div class="ctlmsg" aria-live="polite"></div>
 <div id="banner" class="banner" hidden></div>
 <div id="wxBanner" class="wxban" hidden></div>
 <button id="bSil" class="big">Silence all alarms</button>
</section>
<main>
<section class="card grp g-wind">
 <h1 class="gh">Wind</h1>
 <div class="tiles">
 <div class="tile" id="kW"><span>Wind / gust</span><b id="tWind">--</b><span id="tDir">waiting for station</span></div>
 <div class="tile"><span>Max gust</span><b id="tMaxG">--</b><span id="tMaxGt"></span></div>
 </div>
 <div class="ctl in">
 <h2>Wind alarm <span id="curLim"></span></h2>
 <div class="row" id="windBtns"></div>
 <div class="row"><input id="ig" inputmode="decimal" placeholder="gust"><input id="is" inputmode="decimal" placeholder="sustained"><button id="bWind">Set</button></div>
 <div class="ctlmsg" aria-live="polite"></div>
 </div>
  <h2>Wind and gust, kt, last 12 h</h2><div class="ts"><svg class="f" id="tsW"></svg></div>
  <div class="legend" style="margin-top:-4px"><span><span class="sw" style="background:var(--gust)"></span>gust</span><span><span class="sw" style="background:var(--wind)"></span>sustained</span></div>
</section>
<section class="card grp g-anchor">
 <h1 class="gh">Anchor</h1>
 <div class="tiles">
 <div class="tile" id="kD"><span>From anchor</span><b id="tDist">--</b><span id="tRad">waiting for GPS</span></div>
 <div class="tile"><span>Farthest swing</span><b id="tMaxD">--</b><span id="tMaxDt"></span></div>
 </div>
 <div class="ctl in">
 <div id="anchorInfo" class="ainfo"></div>
 <h2>Set anchor</h2>
 <div class="row"><input id="aRad" inputmode="decimal" placeholder="radius ft"><button id="bHere">Anchor here</button></div>
 <div class="row"><input id="aPos" style="width:230px" placeholder="60 40.195 N 148 2.935 W"><button id="bPos">Anchor at position</button></div>
 <div class="row" id="lastRow" hidden><button id="bLast">Anchor at last spot</button><span id="lastTxt" style="color:var(--mute);font-size:14px"></span></div>
 <h2>Anchor radius <span id="curRad"></span></h2>
 <div class="row"><button data-d="-5">−5 ft</button><button data-d="5">+5 ft</button><button id="bFit">Fit to boat +25</button><input id="ir" inputmode="decimal" placeholder="ft"><button id="bRad">Set</button><button class="stop" id="bStopA">Stop anchor alarm</button></div>
 <div class="ctlmsg" aria-live="polite"></div>
 </div>
  <h2>Swing track, colored by gust, north up</h2>
  <div class="ctl row" style="margin:0 0 6px;align-items:center"><button id="zFit">Fit track</button><button id="zOut" aria-label="Zoom out">−</button><button id="zIn" aria-label="Zoom in">+</button><span id="zTxt" style="color:var(--mute);font-size:14px"></span></div>
  <div class="plot"><svg class="f" id="plot"></svg></div>
  <div class="legend"><span>Gust 0</span><div class="ramp" id="ramp"></div><span>25+ kt</span><span><span class="sw" style="background:var(--alarm)"></span>alarm radius</span></div>
  <div id="readout">Tap or drag on a chart to see any moment of the night.</div>
  <h2>Distance from anchor, ft, last 12 h</h2><div class="ts"><svg class="f" id="tsD"></svg></div>
</section>
<section class="card grp g-wx"><h1 class="gh">Weather</h1>
  <div class="wxgrid">
   <div id="kP"><span>Pressure</span><b id="wP">--</b><span id="wPt">waiting for station</span></div>
   <div id="kT"><span>Air / dew point</span><b id="wT">--</b><span id="wTs"></span></div>
   <div><span>Humidity</span><b id="wH">--</b><span id="wR"></span></div>
   <div id="kC"><span>Cabin (console)</span><b id="wC">--</b><span id="wCh"></span></div>
  </div>
  <div class="ctl row" id="wxhBtns" style="margin:8px 0 2px;align-items:center"><span style="color:var(--mute);font-size:14px">Weather charts:</span><button data-h="12">12 h</button><button data-h="24">24 h</button><button data-h="48">48 h</button></div>
  <h2>Pressure, mb, last <span class="wxh">12</span> h</h2><div class="ts"><svg class="f" id="tsP"></svg></div>
  <h2>Air and dew point, °F, last <span class="wxh">12</span> h</h2><div class="ts"><svg class="f" id="tsT"></svg></div>
  <div class="legend" style="margin-top:-4px"><span><span class="sw" style="background:var(--ink)"></span>air</span><span><span class="sw" style="background:var(--gust)"></span>dew point</span><span>Lines close together: fog likely</span></div>
 </section>
<section class="card grp g-tools ctl in">
 <details><summary style="min-height:44px;line-height:44px;cursor:pointer;color:var(--mute)">Setup and tools</summary>
  <div class="ctlmsg" aria-live="polite"></div>
  <div class="row"><button id="bFix">Fix-IP</button><button id="bBak">Backup</button><button id="bTest">Test alarm</button></div>
  <h2>Calibrate compass <span id="curCal"></span></h2>
  <div class="row"><input id="cTrue" inputmode="decimal" placeholder="bow °T"><button id="bCalT">Calibrate</button><button id="bCalG">Use GPS course</button></div>
  <h2>House Wi-Fi <span id="curHouse"></span></h2>
  <div class="row"><button id="bHouse">Use current Wi-Fi</button><button id="bHouseX">Clear</button></div>
  <h2>System check</h2>
  <div class="row"><button id="bChk">Run system check</button></div>
  <div id="chk"></div>
 </details>
 <p style="margin:6px 4px 2px;font-size:14px"><a href="/help" style="color:#7cc4ff">Guide and checklists</a></p>
</section>
</main>
<script>
{
const $ = id => document.getElementById(id);
const RAMP = ['#1b64be','#257de0','#338ced','#519ced','#84b9f3','#b6d5f8','#e6f1fe'];
const GMAX = 25, FTDEG = 364320, GAP = 300;
let D = {wind: [], anchor: [], now: 0}, hoverT = null, fetchedAt = Date.now();
let downSince = null, fails = 0;   // dashboard server not answering
const S = {};
$('ramp').style.background = 'linear-gradient(90deg,' + RAMP.join(',') + ')';
const pad = n => String(n).padStart(2, '0');
// Clock style for every time on the page, remembered on this device (AM/PM unless switched)
let H24 = false;
try { H24 = localStorage.getItem('bwClock') === '24'; } catch (e) {}
const hm = t => { const d = new Date(t * 1000), h = d.getHours();
  return H24 ? pad(h) + ':' + pad(d.getMinutes()) : (h % 12 || 12) + ':' + pad(d.getMinutes()) + (h < 12 ? ' AM' : ' PM'); };
const dayhm = t => ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'][new Date(t * 1000).getDay()] + ' ' + hm(t);
const r0 = v => v == null ? '--' : String(Math.round(v));
const compass = d => ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'][Math.round((((d % 360) + 360) % 360) / 22.5) % 16];
const col = g => g == null ? '#4a5a6e' : RAMP[Math.round(Math.max(0, Math.min(1, g / GMAX)) * (RAMP.length - 1))];
function nearest(a, t, maxGap) {
  if (!a.length) return null;
  let lo = 0, hi = a.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (a[m][0] < t) lo = m; else hi = m; }
  const r = Math.abs(a[lo][0] - t) <= Math.abs(a[hi][0] - t) ? a[lo] : a[hi];
  return Math.abs(r[0] - t) <= maxGap ? r : null;
}
// The sensor's north points at the bow, so wind_dir is relative to the boat.
// At anchor the bow points roughly at the anchor, so heading = bearing from boat to anchor.
// Compass-based true direction (logged by the wind alarm) when available, otherwise the anchor estimate.
function trueSrc(w) { return w && w[4] != null ? (w[8] === 2 ? 'GPS course' : w[8] === 3 ? 'house 90°' : 'compass') : 'est.'; }
function trueDir(w) {
  if (w && w[4] != null) return w[4];
  if (!w || w[3] == null) return null;
  const a = nearest(D.anchor, w[0], 120);
  if (!a || a[4] < Math.max(30, 2 * (a[3] || 0))) return null;
  const dN = (a[5] - a[1]) * FTDEG, dE = (a[6] - a[2]) * Math.cos(a[1] * Math.PI / 180) * FTDEG;
  const hdg = (Math.atan2(dE, dN) * 180 / Math.PI + 360) % 360;
  return (hdg + w[3]) % 360;
}
function relText(rel) {
  rel = ((rel % 360) + 360) % 360;
  if (rel <= 10 || rel >= 350) return 'on the bow';
  if (rel >= 170 && rel <= 190) return 'astern';
  return rel < 180 ? Math.round(rel) + '° to starboard' : Math.round(360 - rel) + '° to port';
}
function niceStep(v) { const p = 10 ** Math.floor(Math.log10(v)), m = v / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p; }

// Swing plot zoom: "circle" fits the alarm circle, "track" fits only the boat's path. Remembered on this device.
let ZM = {fit: 'circle', mult: 1};
try { const z = JSON.parse(localStorage.getItem('bwZoom')); if (z && z.mult > 0) ZM = z; } catch (e) {}
function setZoom(z) {
  ZM = Object.assign(ZM, z); ZM.mult = Math.min(16, Math.max(0.25, ZM.mult));
  try { localStorage.setItem('bwZoom', JSON.stringify(ZM)); } catch (e) {}
  zoomBtns(); drawPlot();
}
function zoomBtns() {
  $('zFit').textContent = ZM.fit === 'track' ? 'Full circle' : 'Fit track';
  $('zFit').classList.toggle('on', ZM.fit === 'track');
  $('zTxt').textContent = (ZM.fit === 'track' ? 'Track' : 'Circle') + (ZM.mult === 1 ? '' : ', ' + (ZM.mult > 1 ? ZM.mult + 'x in' : (1 / ZM.mult) + 'x out'));
}
// Rows logged at exactly the latest anchor position (within 3 ft, rounding only), so a restart with
// Anchor at last spot continues the track, and any new Anchor-Set starts a fresh one.
function spotRows() {
  const A = D.anchor, n = A.length;
  if (!n || (D.anchor_live && !D.anchor_at)) return [];   // Anchor here still waiting for its first fix
  // The running alarm's anchor position when there is one, so a new anchoring never shows the old track
  const ref = D.anchor_at || [A[n - 1][5], A[n - 1][6]], k = Math.cos(ref[0] * Math.PI / 180) * FTDEG;
  return A.filter(r => r[5] != null && Math.hypot((r[6] - ref[1]) * k, (r[5] - ref[0]) * FTDEG) <= 3);
}
function lastSpot() { if (!D.anchor_live) return null; const sp = spotRows(); return sp[sp.length - 1] || null; }
function drawPlot() {
  const s = $('plot'), W = s.clientWidth, H = s.clientHeight;
  if (!W) return;
  const A = D.anchor_live ? spotRows() : [];   // cleared when the anchor alarm is off
  if (!A.length) { S.plot = null; s.innerHTML = `<text x="${W/2}" y="${H/2}" text-anchor="middle">${D.anchor_live ? 'Anchor alarm on, waiting for GPS' : 'No anchor alarm running'}</text>`; return; }
  const last = A[A.length - 1], alat = last[5], alon = last[6], rad = last[7] || 0;
  const k = Math.cos(alat * Math.PI / 180) * FTDEG;
  const xy = r => [(r[2] - alon) * k, (r[1] - alat) * FTDEG];
  let ext, mx = 0, my = 0;   // mx, my: plot center in ft from the anchor
  if (ZM.fit === 'track') {  // box around the boat's path and the anchor, centered on it
    let x0 = 0, x1 = 0, y0 = 0, y1 = 0;
    for (const r of A) { const p = xy(r); x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]); y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]); }
    mx = (x0 + x1) / 2; my = (y0 + y1) / 2;
    ext = Math.max(15, Math.max(x1 - x0, y1 - y0) / 2 * 1.15);
  } else {
    ext = Math.max(rad * 1.15, 50);
    for (const r of A) { const p = xy(r); ext = Math.max(ext, Math.hypot(p[0], p[1]) * 1.08); }
  }
  ext /= ZM.mult;
  const sc = (Math.min(W, H) / 2 - 16) / ext, cx = W / 2 - mx * sc, cy = H / 2 + my * sc;   // cx, cy: the anchor on screen
  const X = x => (cx + x * sc).toFixed(1), Y = y => (cy - y * sc).toFixed(1);
  let h = `<line x1="${cx}" y1="0" x2="${cx}" y2="${H}" stroke="var(--grid)"/><line x1="0" y1="${cy}" x2="${W}" y2="${cy}" stroke="var(--grid)"/>`;
  const step = niceStep(ext / 3);
  for (let r = step; r <= ext + Math.hypot(mx, my); r += step)
    h += `<circle cx="${cx}" cy="${cy}" r="${(r*sc).toFixed(1)}" fill="none" stroke="var(--grid)"/><text x="${cx + 4}" y="${(cy - r*sc - 4).toFixed(1)}">${Math.round(r)} ft</text>`;
  h += `<text x="12" y="14" style="fill:var(--ink)">N ↑</text>`;
  if (rad) h += `<circle cx="${cx}" cy="${cy}" r="${(rad*sc).toFixed(1)}" fill="none" stroke="var(--alarm)" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  for (let i = 1; i < A.length; i++) {
    if (A[i][0] - A[i-1][0] > GAP) continue;
    const a = xy(A[i-1]), b = xy(A[i]), w = nearest(D.wind, A[i][0], 120);
    h += `<line x1="${X(a[0])}" y1="${Y(a[1])}" x2="${X(b[0])}" y2="${Y(b[1])}" stroke="${col(w && w[2])}" stroke-width="2" stroke-linecap="round"/>`;
  }
  h += `<circle cx="${cx}" cy="${cy}" r="5" fill="var(--ink)"/><text x="${cx}" y="${cy + 18}" text-anchor="middle">anchor</text>`;
  const c = xy(last);
  // Boat: a small hull pointing where the bow points. Compass heading when the wind alarm logged one,
  // otherwise estimated as pointing at the anchor (a boat at anchor lies bow to the rode).
  const lw = nearest(D.wind, last[0], 120);
  let bow = lw && lw[9] != null ? lw[9] : null, est = false;
  if (bow == null && Math.hypot(c[0], c[1]) >= 10) { bow = (Math.atan2(-c[0], -c[1]) * 180 / Math.PI + 360) % 360; est = true; }
  if (bow == null) h += `<circle cx="${X(c[0])}" cy="${Y(c[1])}" r="7" fill="var(--ink)" stroke="var(--bg)" stroke-width="2"/>`;
  else h += `<g transform="translate(${X(c[0])},${Y(c[1])}) rotate(${bow.toFixed(0)})"><path d="M0,-20 C5,-14 8,-6 8,2 L7,13 L-7,13 L-8,2 C-8,-6 -5,-14 0,-20Z" fill="var(--ink)" stroke="var(--bg)" stroke-width="2.5"${est ? ' fill-opacity="0.75"' : ''}/></g>`
    + `<text x="12" y="30" style="fill:var(--mute)">bow ${Math.round(bow)}° ${est ? '(est., toward anchor)' : '(' + trueSrc(lw) + ')'}</text>`;
  const td = trueDir(D.wind[D.wind.length - 1]);
  if (td != null) {
    const ax = W - 34, ay = 40;
    h += `<g transform="translate(${ax},${ay}) rotate(${td + 180})"><line y1="18" y2="-12" stroke="var(--ink)" stroke-width="2"/><path d="M0,-20 L-6,-9 L6,-9Z" fill="var(--ink)"/></g><text x="${W - 6}" y="${ay + 36}" text-anchor="end">wind (${trueSrc(D.wind[D.wind.length - 1])})</text>`;
  }
  h += `<g id="pHov"></g>`;
  s.innerHTML = h;
  S.plot = {X, Y, xy};
}

function drawTS(id, series, hline, auto) {
  const s = $(id), W = s.clientWidth, H = s.clientHeight;
  if (!W) return;
  const L = 36, R = 8, T = 8, B = 20;
  let t0 = Infinity, t1 = -Infinity, ymax = auto ? -Infinity : 1, ymin = Infinity;
  for (const se of series) for (const r of se.rows) {
    t0 = Math.min(t0, r[0]); t1 = Math.max(t1, r[0]);
    if (r[se.i] != null) { ymax = Math.max(ymax, r[se.i]); ymin = Math.min(ymin, r[se.i]); }
  }
  if (!isFinite(t0)) { S[id] = null; s.innerHTML = `<text x="${W/2}" y="${H/2}" text-anchor="middle">No data yet</text>`; return; }
  if (hline) ymax = Math.max(ymax, hline);
  let ys, y0 = 0;
  if (auto && isFinite(ymin)) {
    const span = Math.max(ymax - ymin, 4), mid = (ymax + ymin) / 2;
    ys = niceStep(span * 1.2 / 4); y0 = Math.floor((mid - span * 0.6) / ys) * ys; ymax = Math.ceil((mid + span * 0.6) / ys) * ys;
  } else { ys = niceStep(ymax * 1.1 / 4); ymax = Math.ceil(ymax * 1.1 / ys) * ys; }
  const X = t => L + (t - t0) / ((t1 - t0) || 1) * (W - L - R), Y = v => T + (1 - (v - y0) / ((ymax - y0) || 1)) * (H - T - B);
  let h = '';
  for (let v = y0; v <= ymax + 1e-9; v += ys)
    h += `<line x1="${L}" x2="${W - R}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--grid)"/><text x="${L - 6}" y="${(Y(v) + 4).toFixed(1)}" text-anchor="end">${Math.round(v)}</text>`;
  const span = t1 - t0, n = W < 420 ? 3 : 5;
  for (let j = 0; j <= n; j++) { const t = t0 + span * j / n; h += `<text x="${X(t).toFixed(1)}" y="${H - 4}" text-anchor="${j == 0 ? 'start' : j == n ? 'end' : 'middle'}">${span > 20 * 3600 ? dayhm(t) : hm(t)}</text>`; }
  if (hline) h += `<line x1="${L}" x2="${W - R}" y1="${Y(hline).toFixed(1)}" y2="${Y(hline).toFixed(1)}" stroke="var(--alarm)" stroke-width="1.5" stroke-dasharray="6 5"/>`;
  for (const se of series) {
    let d = '', prev = null;
    for (const r of se.rows) {
      if (r[se.i] == null) { prev = null; continue; }
      d += (prev == null || r[0] - prev > (se.gap || GAP) ? 'M' : 'L') + X(r[0]).toFixed(1) + ',' + Y(r[se.i]).toFixed(1);
      prev = r[0];
    }
    h += `<path d="${d}" fill="none" stroke="${se.c}" stroke-width="2" stroke-linejoin="round"/>`;
  }
  h += `<g class="hov"></g>`;
  s.innerHTML = h;
  S[id] = {X, Y, t0, t1, L, R, W, series};
  const pick = e => {
    const st = S[id]; if (!st) return;
    const x = e.clientX - s.getBoundingClientRect().left;
    setHover(Math.max(st.t0, Math.min(st.t1, st.t0 + (x - st.L) / (st.W - st.L - st.R) * (st.t1 - st.t0))));
  };
  s.onpointerdown = pick; s.onpointermove = pick;
  s.onpointerleave = e => { if (e.pointerType === 'mouse') setHover(null); };
}

function setHover(t) {
  hoverT = t;
  const ph = document.getElementById('pHov');
  const a = t == null ? null : nearest(D.anchor, t, 120), w = t == null ? null : nearest(D.wind, t, 120);
  if (ph) {
    const sa = t == null ? null : nearest(spotRows(), t, 120);
    if (sa && S.plot) { const p = S.plot.xy(sa); ph.innerHTML = `<circle cx="${S.plot.X(p[0])}" cy="${S.plot.Y(p[1])}" r="9" fill="none" stroke="var(--hov)" stroke-width="2.5"/>`; }
    else ph.innerHTML = '';
  }
  for (const id of ['tsW', 'tsD', 'tsP', 'tsT']) {
    const st = S[id], g = $(id).querySelector('.hov');
    if (!st || !g) continue;
    if (t == null || t < st.t0 - 120 || t > st.t1 + 120) { g.innerHTML = ''; continue; }
    let h = `<line x1="${st.X(t).toFixed(1)}" x2="${st.X(t).toFixed(1)}" y1="0" y2="${$(id).clientHeight - 20}" stroke="var(--hov)" stroke-width="1"/>`;
    const vals = [];
    for (const se of st.series) {
      const r = nearest(se.rows, t, se.tol || 120);
      if (r && r[se.i] != null) {
        h += `<circle cx="${st.X(r[0]).toFixed(1)}" cy="${st.Y(r[se.i]).toFixed(1)}" r="4" fill="${se.c}" stroke="var(--panel)" stroke-width="2"/>`;
        if (se.name != null) vals.push((se.name ? se.name + ' ' : '') + r[se.i].toFixed(se.dp || 0) + (se.unit || ''));
      }
    }
    // Pop-up with the day, time and values, kept inside the chart
    const l1 = dayhm(t), l2 = vals.join(' · '), cw = $(id).clientWidth;
    const bw = Math.max(l1.length, l2.length) * 7 + 16, bh = l2 ? 38 : 22;
    const bx = Math.max(st.L, Math.min(cw - st.R - bw, st.X(t) - bw / 2));
    h += `<rect x="${bx.toFixed(1)}" y="2" width="${bw}" height="${bh}" rx="6" fill="#0b1118" stroke="var(--hov)" stroke-opacity="0.6"/>`
      + `<text x="${(bx + 8).toFixed(1)}" y="16" style="fill:var(--ink);font-size:12px">${l1}</text>`
      + (l2 ? `<text x="${(bx + 8).toFixed(1)}" y="32" style="fill:var(--ink);font-size:12px;font-weight:600">${l2}</text>` : '');
    g.innerHTML = h;
  }
  const ro = $('readout');
  if (t == null) { ro.textContent = 'Tap or drag on a chart to see any moment of the night.'; return; }
  let txt = hm(t) + '  ';
  if (w) { const td = trueDir(w); txt += `wind ${r0(w[1])} kt, gust ${r0(w[2])} kt` + (td != null ? ` from ${compass(td)} (${trueSrc(w)})` : w[3] != null ? `, ${relText(w[3])}` : '') + '.  '; }
  if (a) txt += `${r0(a[4])} ft from anchor.  `;
  const p = nearest(D.wx || [], t, Math.max(300, D.wx_step || 0));
  if (p) txt += `${p[1].toFixed(1)} mb, air ${r0(p[2])}°F, dew point ${r0(p[3])}°F.`;
  ro.textContent = txt;
}

function tiles() {
  const lw = D.wind[D.wind.length - 1], la = lastSpot();
  if (lw) {
    $('tWind').textContent = `${r0(lw[1])} / ${r0(lw[2])} kt`;
    const td = trueDir(lw);
    $('tDir').textContent = lw[3] == null ? '' : td != null
      ? `from ${compass(td)} (${trueSrc(lw)} ${Math.round(td)}°), ${relText(lw[3])}` + (lw[7] != null && lw[7] >= 0.7 ? `. True ${r0(lw[5])} / ${r0(lw[6])} kt at ${lw[7].toFixed(1)} kt` : '')
      : relText(lw[3]) + ' (true direction needs swing)';
    // Anchor alarm on: since this anchor spot was set. Off: the last 12 hours.
    const sp = D.anchor_live ? spotRows() : [], t0 = sp.length ? sp[0][0] : 0;
    let m = null; for (const r of D.wind) if (r[0] >= t0 && r[2] != null && (!m || r[2] > m[2])) m = r;
    $('tMaxG').textContent = m ? `${r0(m[2])} kt` : '--';
    $('tMaxGt').textContent = m ? 'at ' + hm(m[0]) + (sp.length ? ', since anchoring' : ', last 12 h') : '';
  }
  if (!la) {
    $('tDist').textContent = '--'; $('tRad').textContent = D.anchor_live ? 'waiting for GPS' : 'anchor alarm off'; $('kD').classList.remove('warn');
  } else {
    $('tDist').textContent = `${r0(la[4])} ft`;
    $('tRad').textContent = `limit ${r0(la[7])} ft, GPS +/- ${r0(la[3])} ft`;
    $('kD').classList.toggle('warn', la[7] && la[4] > la[7]);
  }
  { let m = null; if (D.anchor_live) for (const r of spotRows()) if (r[4] != null && (!m || r[4] > m[4])) m = r;
    $('tMaxD').textContent = m ? `${r0(m[4])} ft` : '--'; $('tMaxDt').textContent = m ? 'at ' + hm(m[0]) : ''; }
  ages();
}
let WIND_ON = true;   // wind alarm or monitor running, from /status
function ages() {
  if (downSince) {
    $('tAge').textContent = 'Server down';
    $('tAgeSub').textContent = 'Dashboard server not answering since ' + hm(downSince) + '. Restarts on its own within 2 min, or tap Boat-Watch';
    $('kA').classList.add('warn');
    return;
  }
  const now = D.now + (Date.now() - fetchedAt) / 1000;
  const lw = D.wind[D.wind.length - 1], la = lastSpot();
  const aw = lw ? now - lw[0] : null, aa = la ? now - la[0] : null;
  const fmt = s => s == null ? 'none' : s < 90 ? Math.round(s) + ' s' : Math.round(s / 60) + ' min';
  // Only data that a running alarm or monitor needs counts: wind when the wind alarm or
  // monitor is on, GPS when the anchor alarm is on. Data nothing is using can be old.
  const useW = WIND_ON, useA = D.anchor_live;
  const used = [useW ? aw : null, useA ? aa : null].filter(v => v != null);
  const newest = used.length ? used : [aw, aa].filter(v => v != null);
  $('tAge').textContent = newest.length ? fmt(Math.min(...newest)) + ' ago' : '--';
  $('tAgeSub').textContent = `wind ${fmt(aw)}${useW ? '' : ' (off)'}, GPS ${fmt(aa)}${useA ? '' : ' (off)'}`;
  $('kA').classList.toggle('warn', (useW && aw != null && aw > 120) || (useA && aa != null && aa > 120));
}
function drawAll() {
  drawPlot();
  drawTS('tsW', [{rows: D.wind, i: 1, c: 'var(--wind)', name: 'wind', unit: ' kt'}, {rows: D.wind, i: 2, c: 'var(--gust)', name: 'gust', unit: ' kt'}]);
  const la = D.anchor[D.anchor.length - 1];
  drawTS('tsD', [{rows: D.anchor, i: 4, c: 'var(--ink)', name: '', unit: ' ft from anchor'}], la ? la[7] : null);
  const ws = D.wx_step || 120, wo = {gap: Math.max(GAP, ws * 3), tol: ws};
  drawTS('tsP', [Object.assign({rows: D.wx || [], i: 1, c: 'var(--hov)', name: '', unit: ' mb', dp: 1}, wo)], null, true);
  drawTS('tsT', [Object.assign({rows: D.wx || [], i: 2, c: 'var(--ink)', name: 'air', unit: '°F'}, wo), Object.assign({rows: D.wx || [], i: 3, c: 'var(--gust)', name: 'dew', unit: '°F'}, wo)], null, true);
  setHover(hoverT);
}
// Weather chart window, remembered on this device
let WXH = 12;
try { const v = parseInt(localStorage.getItem('bwWxh')); if ([12, 24, 48].includes(v)) WXH = v; } catch (e) {}
function wxhBtns() {
  document.querySelectorAll('#wxhBtns [data-h]').forEach(b => b.classList.toggle('on', +b.dataset.h === WXH));
  document.querySelectorAll('.wxh').forEach(e => { e.textContent = WXH; });
}
// The first load gets the last 12 hours. After that the page asks only for rows newer than
// the ones it has, and redraws only when something changed (or once a minute, as old rows age out).
let haveData = false, drawnAt = 0;
async function load() {
  try {
    const last = rows => rows.length ? rows[rows.length - 1][0] : 0;
    let url = '/data?wxh=' + WXH;
    if (haveData) url += '&after_w=' + last(D.wind) + '&after_a=' + last(D.anchor) + '&wx_t=' + encodeURIComponent(D.wx_t || '');
    const r = await fetch(url, {cache: 'no-store'});
    const N = await r.json(); fetchedAt = Date.now();
    fails = 0; downSince = null;
    let changed = N.full || N.wind.length || N.anchor.length || N.wx
      || N.anchor_live !== D.anchor_live || JSON.stringify(N.anchor_at) !== JSON.stringify(D.anchor_at);
    if (N.full) D = N;
    else {
      const keep = N.now - N.hours * 3600, recent = r => r[0] >= keep;
      const wind = D.wind.filter(recent).concat(N.wind), anchor = D.anchor.filter(recent).concat(N.anchor);
      const wx = N.wx || D.wx;
      D = Object.assign(N, {wind, anchor, wx});
    }
    haveData = true;
    if (changed || Date.now() - drawnAt > 60000) { tiles(); drawAll(); drawnAt = Date.now(); }
    else ages();
  } catch (e) {
    fails++;
    if (fails >= 2 && !downSince) downSince = fetchedAt / 1000;   // last time it answered
    ages();
  }
}
const ro = new ResizeObserver(() => drawAll());
for (const id of ['plot', 'tsW', 'tsD', 'tsP', 'tsT']) ro.observe($(id));
const clockBtn = () => { $('bClock').textContent = H24 ? '24 h clock' : 'AM/PM clock'; };
clockBtn();
$('bClock').onclick = () => {
  H24 = !H24; try { localStorage.setItem('bwClock', H24 ? '24' : '12'); } catch (e) {}
  clockBtn(); tiles(); drawAll();
};
wxhBtns();
$('wxhBtns').onclick = e => {
  const b = e.target.closest('[data-h]'); if (!b) return;
  WXH = +b.dataset.h; try { localStorage.setItem('bwWxh', WXH); } catch (e) {}
  wxhBtns(); load();
};
load();
setInterval(load, 5000);
const LIMS = [[10,5],[15,10],[20,15],[25,20],[30,25]];
$('windBtns').innerHTML = LIMS.map(([g,s]) => `<button data-g="${g}" data-s="${s}">${g} / ${s}</button>`).join('')
  + '<button data-mon="1">Monitor</button><button class="stop" id="bStopW">Stop wind</button>';
// Messages show in the section whose button was tapped last
let msgSec = null;
document.addEventListener('click', e => { const sc = e.target.closest('section'); if (sc && sc.querySelector('.ctlmsg')) msgSec = sc; }, true);
const msg = t => {
  const tgt = (msgSec || document).querySelector('.ctlmsg');
  document.querySelectorAll('.ctlmsg').forEach(e => { e.textContent = e === tgt ? t : ''; });
};
async function act(p) {
  try {
    const r = await fetch('/control', {method: 'POST', body: new URLSearchParams(p)});
    const j = await r.json();
    if (j.confirm) { if (confirm(j.confirm)) act(Object.assign({}, p, {force: 1})); return; }
    msg(j.msg); setTimeout(stat, 1500);
  } catch (e) { msg('Could not reach the phone'); }
}
$('bSil').onclick = () => act({action: 'silence'});
$('windBtns').onclick = e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.id === 'bStopW') { if (confirm('Stop the wind alarm?')) act({action: 'stop_wind'}); return; }
  if (b.dataset.mon) { act({action: 'monitor'}); return; }
  act({action: 'wind', g: b.dataset.g, s: b.dataset.s});
};
$('bWind').onclick = () => {
  const g = parseFloat($('ig').value), s = parseFloat($('is').value);
  if (!(g >= 0 && s >= 0)) { msg('Enter gust and sustained, like 18 and 12'); return; }
  act({action: 'wind', g, s});
};
document.querySelectorAll('[data-d]').forEach(b => b.onclick = () => act({action: 'radius', d: b.dataset.d}));
$('bFit').onclick = () => busy('Fitting radius to the boat...', {action: 'radius_fit'});
$('bRad').onclick = () => { const r = parseFloat($('ir').value); if (r > 0) act({action: 'radius', set: r}); else msg('Enter a radius in feet'); };
$('bStopA').onclick = () => { if (confirm('Stop the anchor alarm?')) act({action: 'stop_anchor'}); };
const busy = (t, p) => { msg(t); act(p); };
$('bHere').onclick = () => { const r = parseFloat($('aRad').value); if (r > 0) busy('Starting anchor alarm...', {action: 'anchor', mode: 'here', r}); else msg('Enter the alarm radius in feet first'); };
$('bPos').onclick = () => { const r = parseFloat($('aRad').value); if (!(r > 0)) { msg('Enter the alarm radius in feet first'); return; } busy('Starting anchor alarm...', {action: 'anchor', pos: $('aPos').value, r}); };
let LAST = null;
$('bLast').onclick = () => {
  if (!LAST) { msg('No saved anchor spot yet'); return; }
  const typed = parseFloat($('aRad').value), r = typed > 0 ? typed : LAST.radius;
  const when = new Date(LAST.t * 1000).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hour12: !H24});
  const far = LAST.dist_ft == null ? '' : '\nBoat is ' + LAST.dist_ft + ' ft from it now.';
  if (confirm('Restart the anchor alarm at the last spot?\n' + LAST.text + '\nRadius ' + Math.round(r) + ' ft, set ' + when + '.' + far))
    busy('Starting anchor alarm...', {action: 'anchor_last', r});
};
$('zFit').onclick = () => setZoom({fit: ZM.fit === 'track' ? 'circle' : 'track', mult: 1});
$('zIn').onclick = () => setZoom({mult: ZM.mult * 2});
$('zOut').onclick = () => setZoom({mult: ZM.mult / 2});
zoomBtns();
$('bFix').onclick = () => busy('Checking the console, a few seconds...', {action: 'fixip'});
$('bBak').onclick = () => busy('Saving backup...', {action: 'backup'});
$('bTest').onclick = () => busy('Playing test alarm...', {action: 'test_alarm'});
// Stop all alarms: needs a second tap on Yes. The question goes away by itself after 10 seconds.
let stopTimer = null;
const stopAsk = show => {
  $('stopAsk').hidden = !show; $('bStopAll').disabled = show;
  clearTimeout(stopTimer); if (show) stopTimer = setTimeout(() => stopAsk(false), 10000);
};
$('bStopAll').onclick = () => stopAsk(true);
$('bStopNo').onclick = () => { stopAsk(false); msg(''); };
$('bStopYes').onclick = () => { stopAsk(false); busy('Stopping...', {action: 'stop_all'}); };
$('bCalT').onclick = () => { const h = parseFloat($('cTrue').value); if (h >= 0 && h <= 360) busy('Reading compass, keep the phone still...', {action: 'compass_true', h}); else msg("Enter the bow's true heading, 0 to 360"); };
$('bCalG').onclick = () => busy('Reading compass and GPS, up to a minute...', {action: 'compass_gps'});
$('bHouse').onclick = () => busy('Reading the Wi-Fi name...', {action: 'house_set'});
$('bHouseX').onclick = () => busy('Clearing...', {action: 'house_clear'});
const DOT = {ok: '#3fb950', warn: '#f2c230', fail: '#ff6b5a', info: '#93a3b5'};
$('bChk').onclick = async () => {
  $('chk').textContent = 'Checking, up to 30 seconds...';
  try {
    const items = await (await fetch('/check', {cache: 'no-store'})).json();
    $('chk').innerHTML = '';
    for (const it of items) {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;gap:10px;padding:6px 0;border-top:1px solid var(--grid);font-size:14px';
      const dot = document.createElement('span');
      dot.style.cssText = 'flex:none;width:10px;height:10px;border-radius:5px;margin-top:6px;background:' + (DOT[it.state] || DOT.info);
      const tx = document.createElement('div');
      const b = document.createElement('b'); b.textContent = it.name + ': ';
      tx.append(b, document.createTextNode(it.text));
      row.append(dot, tx); $('chk').append(row);
    }
  } catch (e) { $('chk').textContent = 'Could not run the check'; }
};
function anchorInfo(st) {
  const el = $('anchorInfo'), div = (cls, txt) => { const e = document.createElement('div'); e.className = cls; e.textContent = txt; el.append(e); };
  el.innerHTML = '';
  if (st.radius == null) { div('ast off', '● Anchor alarm OFF'); return; }
  const snd = st.alarms && st.alarms.Anchor;
  if (snd) div('ast snd', '● ANCHOR ALARM SOUNDING: ' + snd);
  else div('ast on', '● Anchor alarm ON, radius ' + Math.round(parseFloat(st.radius)) + ' ft');
  div('apos', st.anchor_pos ? st.anchor_pos.text : 'Anchor position: waiting for GPS');
  const la = lastSpot();
  if (la && la[4] != null) div('adist', 'Boat ' + r0(la[4]) + ' ft from the anchor, updated ' + hm(la[0]));
}
// 3-hour pressure change (mb) to a plain-language outlook. Falls first, then rises.
const PRESS_LEVELS = [
  [-6,   'Falling very fast. Gale or storm possible within hours. Add scope or move to shelter'],
  [-4,   'Falling fast. Strong wind likely in 6 to 12 h. Check scope and your swing room'],
  [-3,   'Falling steadily. A low or front is coming. Wind likely to build within 12 h'],
  [-1.5, 'Falling. Weather changing. Wind may build in 12 to 24 h. Check the forecast'],
  [-0.5, 'Falling slowly. Small change for now. Watch the trend'],
  [0.5,  'Steady. Current weather likely to hold'],
  [1.5,  'Rising slowly. Settling, often improving'],
  [4,    'Rising. Clearing behind a front. Wind may shift and stay gusty for a while'],
  [1e9,  'Rising fast. Front just passed. Strong gusts and a wind shift are common'],
];
function pressText(c, c1) {
  let txt = PRESS_LEVELS[PRESS_LEVELS.length - 1][1];
  for (const [lim, t] of PRESS_LEVELS) if (c < 0 ? c <= lim : c < lim) { txt = t; break; }
  const sg = v => (v > 0 ? '+' : '') + v.toFixed(1);
  let head = sg(c) + ' mb in 3 h';
  if (c1 != null) {
    head += ', ' + sg(c1) + ' last hour';
    // last hour running ahead of the 3-hour pace, in the same direction
    if (Math.abs(c) >= 0.5 && Math.sign(c1) === Math.sign(c) && Math.abs(c1) * 3 >= Math.abs(c) + 1.5) head += ', speeding up';
  }
  return head + '. ' + txt + '.';
}
function weatherTiles(wx) {
  const adv = wx ? wx.advisories : [];
  $('wxBanner').hidden = !adv.length;
  $('wxBanner').textContent = adv.map(a => 'WEATHER: ' + a[2]).join('  ·  ');
  const set = (id, v) => { $(id).textContent = v; };
  if (!wx || wx.baro_mb == null) {
    set('wP', '--'); set('wPt', wx ? 'no pressure in station data yet' : 'wind alarm or monitor not running');
    set('wT', '--'); set('wTs', ''); set('wH', '--'); set('wR', ''); set('wC', '--'); set('wCh', '');
    return;
  }
  const kinds = new Set(adv.map(a => a[1]));
  set('wP', wx.baro_mb.toFixed(1) + ' mb');
  const c = wx.change_3h;
  set('wPt', c == null ? (wx.baro_mb / 33.8639).toFixed(2) + ' inHg. Trend after 3 h of readings' : pressText(c, wx.change_1h));
  $('kP').classList.toggle('warn', kinds.has('pressure'));
  set('wT', wx.temp_f == null ? '--' : r0(wx.temp_f) + ' / ' + r0(wx.dew_f) + '°F');
  set('wTs', wx.spread_f == null ? '' : 'spread ' + wx.spread_f.toFixed(1) + '°F' + (wx.spread_f <= 4 ? ', fog possible' : ''));
  $('kT').classList.toggle('warn', kinds.has('fog') || kinds.has('spray'));
  set('wH', wx.humidity == null ? '--' : wx.humidity + '%');
  set('wR', wx.rain_rate == null ? '' : wx.rain_rate > 0 ? 'raining ' + wx.rain_rate + ' in/h' : 'no rain');
  set('wC', wx.temp_in_f == null ? '--' : r0(wx.temp_in_f) + '°F');
  set('wCh', wx.humidity_in == null ? '' : 'humidity ' + wx.humidity_in + '%');
  $('kC').classList.toggle('warn', kinds.has('cabin'));
}
async function stat() {
  try {
    const st = await (await fetch('/status', {cache: 'no-store'})).json();
    WIND_ON = st.limits != null;
    const al = Object.entries(st.alarms);
    $('banner').hidden = !al.length;
    $('banner').textContent = al.map(([k, v]) => k.toUpperCase() + ' ALARM: ' + v).join('  ·  ');
    $('curLim').textContent = st.limits == null ? '(off)' : st.limits === 'monitor' ? '(monitor only)' : '(' + st.limits.replace(' ', ' / ') + ' kt)';
    $('curRad').textContent = st.radius == null ? '(anchor alarm off)' : '(' + Math.round(parseFloat(st.radius)) + ' ft)';
    document.querySelectorAll('#windBtns [data-g]').forEach(b => b.classList.toggle('on', st.limits === b.dataset.g + ' ' + b.dataset.s));
    document.querySelector('#windBtns [data-mon]').classList.toggle('on', st.limits === 'monitor');
    weatherTiles(st.weather);
    anchorInfo(st);
    LAST = st.last_anchor;
    $('lastRow').hidden = !LAST;
    if (LAST) $('lastTxt').textContent = LAST.text + ', ' + Math.round(LAST.radius) + ' ft'
      + (LAST.dist_ft == null ? '' : ', boat ' + LAST.dist_ft + ' ft away');
    $('curHouse').textContent = st.house ? '(' + st.house + ', bow 90°)' : '(not set)';
    if (st.compass) $('curCal').textContent = st.compass.calibrated ? '(offset ' + (st.compass.offset >= 0 ? '+' : '') + Math.round(st.compass.offset) + '°)' : '(not calibrated)';
  } catch (e) {}
}
stat();
setInterval(stat, 5000);
setInterval(ages, 1000);
}
</script></body></html>'''

HELP = r'''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BoatWatch Guide</title>
<style>
:root{color-scheme:dark;--bg:#0b1118;--panel:#121a24;--ink:#e8eef5;--mute:#93a3b5;--line:#243345;--acc:#7cc4ff;--alarm:#ff6b5a}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,sans-serif}
.wrap{max-width:760px;margin:0 auto;padding:14px 14px 40px}
h1{font-size:26px;line-height:1.15;margin:6px 0 4px}
.sub{color:var(--mute);margin:0 0 12px}
nav{display:flex;gap:8px;overflow-x:auto;padding-bottom:6px;margin-bottom:6px}
nav a{flex:none;background:var(--panel);color:var(--acc);text-decoration:none;padding:8px 12px;border-radius:18px;font-size:14px}
section{background:var(--panel);border-radius:10px;padding:12px 14px;margin:12px 0}
h2{font-size:18px;margin:2px 0 8px}
ol,ul{margin:0;padding-left:22px}li{margin:5px 0}
b{color:#fff}.m{color:var(--mute)}.a{color:var(--alarm)}
table{width:100%;border-collapse:collapse;font-size:15px}
td{border-top:1px solid var(--line);padding:7px 6px;vertical-align:top}
td:first-child{white-space:nowrap;font-weight:600;padding-left:0}
code{background:#0b1118;padding:1px 5px;border-radius:4px;font-size:14px;overflow-wrap:anywhere}
html{scroll-padding-top:10px}
</style></head><body><div class="wrap">
<h1>BoatWatch guide</h1>
<p class="sub">Wind and anchor alarms, Ecowitt WS3900 and Termux. Works offline. <a href="/" style="color:var(--acc)">Open dashboard</a></p>
<nav><a href="#night">Nightly setup</a><a href="#tablet">Tablet</a><a href="#compass">Compass</a><a href="#weather">Weather</a><a href="#buttons">Buttons</a><a href="#alarm">When it alarms</a><a href="#scope">Scope</a><a href="#fix">Troubleshooting</a><a href="#settings">Settings</a></nav>

<section id="night"><h2>Nightly setup</h2><ol>
<li>Console on <b>12V USB power</b> (its Wi-Fi is off on batteries). Phone on the charger, lying <b>flat, top toward the bow</b>.</li>
<li>Phone <b>hotspot on</b>. Tap <b>Boat-Watch</b> to open this dashboard.</li>
<li>First time each trip: <b>Setup and tools → Fix-IP</b>, then <b>Run system check</b>. Fix anything red.</li>
<li>Wind: tap <b>15 / 10</b>, or <b>10 / 5</b> on a glass-calm night at short scope.</li>
<li>Anchor: enter the <b>radius</b> (rode out + boat length + about 50 ft). Tap <b>Anchor here</b> while the boat is over the anchor as you drop it, or type the drop position from the chartplotter and tap <b>Anchor at position</b>. After a restart or a Stop, <b>Anchor at last spot</b> brings back the last position and radius (a radius typed in the box replaces the saved one).</li>
<li>Check the status tiles and swing plot, then sleep. <b>Fit track</b> zooms the plot to just the boat's path, and + and − zoom in steps. Run <b>Anchor Pro</b> too as a second drag check.</li>
<li>Morning: <b>Stop all alarms</b> (top of the page, then Yes), or tap Monitor for the run home.</li>
</ol></section>

<section id="tablet"><h2>Tablets</h2><ul>
<li>Tablets are silent monitors and remote controls. The phone and watch band are the only alarms.</li>
<li>Tablet joins the phone's hotspot. Tap <b>Tablet-Watch</b>: its notification mirrors the phone's wind and anchor status, shows <b>ALARM</b> when one is sounding on the phone, and has a <b>Silence alarms</b> button. Shows "Not connected" if it can't reach the phone.</li>
<li><b>Tablet-Dashboard</b> opens this dashboard with its control buttons. Any number of tablets can be used at once.</li>
<li>Dashboard controls: silence all, change wind limits or switch to monitor, change the anchor radius, stop alarms. A new anchor position is set on the phone.</li>
</ul></section>

<section id="compass"><h2>Compass and true wind</h2><ul>
<li>The wind sensor's north points at the bow, so it measures wind relative to the boat. The phone's compass adds the boat's heading to give the true direction.</li>
<li>Phone must lie <b>flat</b>, top toward the bow, in the same spot every time. Tilted more than 25° and the compass is ignored.</li>
<li>Calibrate once on the boat with <b>Compass-Cal</b>: motor straight at 4+ kt in calm water and accept the GPS course, or type the bow's true heading from the plotter. Redo it if you move the phone's spot.</li>
<li>Underway, GPS speed and course turn the apparent wind into true wind speed (shown when moving 0.7 kt or more).</li>
<li>Above 5 kt, the boat's GPS course replaces the compass as heading. True wind is averaged over 60 seconds while moving and held during turns, so allow about a minute after a course change.</li>
<li>Alarms always use the measured wind, which is what the boat feels.</li>
<li><b>At the house:</b> in Setup and tools, tap <b>Use current Wi-Fi</b> under House Wi-Fi while the phone is on the house network. Whenever the phone is on that Wi-Fi, the bow is taken as pointing 90° (due east) and the compass is ignored. Shown as "house 90°". Back on the hotspot, the compass takes over within a minute.</li>
<li>Expect 10 to 20° error in the aluminum hull. Without a compass reading, the dashboard falls back to the anchor estimate, marked "est."</li>
</ul></section>

<section id="weather"><h2>Weather advisories</h2><ul>
<li>BoatWatch also reads the console's pressure, temperature, humidity and rain. These are <b>heads-ups, not alarms</b>: a yellow banner on the dashboard and a phone notification. Silence doesn't affect them.</li>
<li><b>Pressure falling 4 mb or more in 3 hours</b>: strong wind likely in the next 6 to 12 hours. <b>6 mb or more</b>: gale or storm possible. Both are also spoken once, at alarm volume, so they can wake you. Time to add scope or plan a move.</li>
<li><b>Pressure rising 4 mb or more in 3 hours</b>: a front has often just passed. Expect gusty wind and a wind shift.</li>
<li><b>Fog</b>: when air temperature gets within 4°F of the dew point and is closing, in wind under 10 kt. Within 2°F with humidity 97% or more: fog or drizzle likely. Humidity sensors are slow near 100%, so treat it as a hint.</li>
<li><b>Freezing spray</b>: air 28°F or colder with sustained wind of 17 kt or more. Also spoken once.</li>
<li><b>Pressure tile</b>, change over 3 hours: under 0.5 mb steady. Falling 0.5 to 1.5 slowly, 1.5 to 3 falling (wind may build in 12 to 24 h), 3 to 4 steadily (wind likely within 12 h), 4 to 6 fast (strong wind in 6 to 12 h), 6 or more very fast (gale possible). Rising 0.5 to 1.5 slowly (settling), 1.5 to 4 rising (clearing, gusty shift), 4 or more fast (strong gusts behind a front). "Speeding up" means the last hour fell or rose faster than the 3-hour pace. The number itself matters less than the change: 1013 mb is average, the 990s or lower is a deep low.</li>
<li>The <b>12 h / 24 h / 48 h</b> buttons above the weather charts change how far back pressure and air/dew point go. Use 24 or 48 h to spot a slow, steady fall that looks mild over 3 hours. Gaps are times no wind script was running.</li>
<li>The pressure trend needs 3 hours of readings, from the wind alarm or Monitor. Each advisory sounds at most once an hour. Change the levels at the top of <code>weather.py</code>.</li>
</ul></section>

<section id="buttons"><h2>Home screen buttons</h2><p class="m" style="margin:0 0 8px">Only <b>Boat-Watch</b> and <b>Silence-All</b> are needed. The rest are optional shortcuts for things the dashboard also does.</p><table>
<tr><td>Boat-Watch</td><td>Opens this dashboard and keeps the phone awake for the alarms.</td></tr>
<tr><td>Compass-Cal</td><td>Calibrates the phone compass to the bow. Once per mounting spot.</td></tr>
<tr><td>Fix-IP</td><td>Points the console at the phone's current IP and shows the result in a Termux window. Safe to tap anytime. Wind buttons also run it first.</td></tr>
<tr><td>Wind-10-5</td><td>Alarm at 10 kt gust or 5 kt sustained. For calm nights at 2:1 to 2.5:1 scope.</td></tr>
<tr><td>Wind-15-10</td><td>Alarm at 15 kt gust or 10 kt sustained. Buttons are gust first, then sustained. Starting any wind button replaces the one running.</td></tr>
<tr><td>Wind-20-15</td><td>Next step up, after letting out more scope.</td></tr>
<tr><td>Wind-25-20, 30-25</td><td>Rough nights.</td></tr>
<tr><td>Wind-Test-0-0</td><td>Alarms on any reading, even calm. For testing the whole chain.</td></tr>
<tr><td>Wind-Set</td><td>Type any wind limits, gust then sustained, like <code>18 12</code>. Changes the running wind alarm, or starts one.</td></tr>
<tr><td>Wind-Monitor</td><td>Wind readings, true wind and dashboard with no wind alarms. For underway. Shows the last 3 hours when no anchor alarm is running.</td></tr>
<tr><td>Wind-Stop</td><td>Stops the wind alarm. The watchdog stops when both alarms are stopped.</td></tr>
<tr><td>Anchor-Set</td><td>Starts or resets the anchor alarm. Press Enter at the position prompt to use the phone's current spot.</td></tr>
<tr><td>Silence-All</td><td>Quiets every alarm that is sounding: wind 15 min, anchor 10 min, watchdog until the problem clears. Dismiss the band timer on the band.</td></tr>
<tr><td>Radius-Set</td><td>Type an exact anchor radius in feet for the running anchor alarm.</td></tr>
<tr><td>Radius-Fit</td><td>After letting out more scope: sets the radius to the boat's current distance from the anchor plus 25 ft. Same as <b>Fit to boat +25</b> in the dashboard.</td></tr>
<tr><td>Radius+5, Radius-5</td><td>Change the running anchor radius by 5 ft.</td></tr>
<tr><td>Anchor-Stop</td><td>Stops the anchor alarm.</td></tr>
<tr><td>Boat-Dashboard</td><td>Live wind, swing track and charts. View only.</td></tr>
<tr><td>Boat-Help</td><td>This page.</td></tr>
<tr><td>Backup</td><td>Saves all scripts and buttons to the BoatBackup folder. Copy the newest file off the phone.</td></tr>
<tr><td>Watchdog</td><td>Starts by itself with the alarms. Alarms if an alarm stops running, or the battery is under 20% and not charging.</td></tr>
</table>
<p class="m" style="margin:10px 0 0"><b>Volume:</b> alarms start at 10 of 15. Press the volume buttons <b>while an alarm is speaking</b> to turn it down or off. That setting stays until both alarms are stopped. Vibration and the band still alert at zero volume. An alarm sounds for about 1 minute, then pauses (wind 5 min, anchor 2 min) and repeats while the problem continues. <b>Silence</b> in the notification quiets it (wind 15 min, anchor 10 min).</p></section>

<section id="alarm"><h2>When it alarms</h2>
<p><b>Wind 10/15</b></p><ol>
<li>Check Anchor Pro and the dashboard: holding, or moving?</li>
<li>PFD and headlamp on. Let out rode to <b>5:1, 7:1 if swing room allows</b>. Add the nylon snubber.</li>
<li>Tap <b>Wind-20-15</b>. Once the boat settles back on the new scope, tap <b>Fit to boat +25</b> for the anchor radius, and widen Anchor Pro.</li>
</ol>
<p><b>Wind 20/15, already at 7:1</b></p><ol>
<li>Holding: anchor watch, check every 15 to 30 min, tap <b>Wind-25-20</b>.</li>
<li>Motor gently into the worst gusts to ease the load. A kellet helps the light rode.</li>
<li>Engine ready, plotter on with track, backup cove picked. Move at first light if it stays bad.</li>
</ol>
<p><b class="a">Anchor dragging</b></p><ol>
<li>Start the engine, pull the anchor, reset with more scope, or move to the backup cove.</li>
<li>Run <b>Anchor-Set</b> again with the new position.</li>
</ol>
<p><b>GPS signal lost</b>: move the phone toward a window or the windshield.</p>
<p><b>BoatWatch problem</b>: an alarm stopped running (tap its button again), or the battery is under 20% and not charging (check the 12V USB connection). Silence quiets that problem until it clears, with a reminder after an hour if it is still there. <b>Silence-All</b> quiets every alarm at once.</p>
<p><b>No data from weather station</b>: see Troubleshooting.</p></section>

<section id="scope"><h2>Scope guide</h2><ul>
<li>Figure scope from <b>high-tide depth plus bow height</b>, not the depth at drop.</li>
<li>Calm, good holding, anchor backed down hard: <b>3:1</b>, 4:1 if room allows.</li>
<li>Glass calm, no current, good holding: 2:1 to 2.5:1 only with <b>Wind-10-5</b> and a tight radius (rode + boat length + 30 ft). If it alarms, go to at least 3:1 and switch to Wind-15-10.</li>
<li>Alarm at 10 kt sustained or 15 kt gusts: <b>5:1 to 7:1</b>.</li>
<li>20 to 25 kt gusts: anchor watch, more scope, consider moving at first light.</li>
<li>If wind of 10 to 15 kt is forecast, let out more at dusk instead of waiting for the alarm.</li>
</ul></section>

<section id="fix"><h2>Troubleshooting</h2><table>
<tr><td>Stuck or "timed out"</td><td>Stop both alarms, kill extra Termux sessions, Settings, Apps, Termux:API, <b>Force stop</b>. Start the alarms again.</td></tr>
<tr><td>No station data</td><td>Console on 12V power and joined to the hotspot? Tap <b>Fix-IP</b>. It finds the console and points it at the phone's current IP.</td></tr>
<tr><td>Fix-IP can't find the console</td><td>Check the console's Wi-Fi icon. If it lost the network, set it up again from its setup page (below).</td></tr>
<tr><td>Change console settings by hand</td><td><b>WS View Plus</b> app works on the hotspot with no internet. Or hold the console's <b>TEMP</b> button, join its setup hotspot, open <code>192.168.4.1</code>. Weather services, Customized: protocol <b>Ecowitt</b>, server = phone IP, path <code>/data/report/</code>, port <code>8080</code>, shortest interval.</td></tr>
<tr><td>Phone restarted</td><td>Alarms do not restart by themselves. Unlock, <b>turn the hotspot back on</b>, tap Boat-Watch, then Fix-IP. Start wind again, and tap <b>Anchor at last spot</b> to put the anchor alarm back where it was.</td></tr>
<tr><td>Alarm won't stop</td><td>Tap Silence, or the Stop button. Last resort: Termux notification, <b>Exit</b>.</td></tr>
<tr><td>Dashboard old or blank</td><td>Tap Boat-Dashboard again. Charts show the last 12 hours from the logs, even with alarms stopped.</td></tr>
<tr><td class="a">Never tap</td><td><b>Release wakelock</b> in the Termux notification while alarms run. The phone may sleep and stop them.</td></tr>
</table></section>

<section id="settings"><h2>Settings that must stay on</h2><ul>
<li>Termux and Termux:API: Battery <b>Unrestricted</b>, not in sleeping apps.</li>
<li>Termux:API: Location <b>Allow all the time</b>, precise on. Notifications on.</li>
<li>Device care, Auto optimization: <b>Auto restart off</b>.</li>
<li>Hotspot timeout: <b>Never</b>.</li>
<li>Logs: My Files, Internal storage, <b>BoatLog</b>. Scripts live in Termux home: wind.py, anchor.py, dash.py, nav.py, weather.py, compass_cal.py, boatstatus.py, boatlog.py, radius.py, fixip.py.</li>
<li>Updating a script: a file opened with Termux lands in <code>~/downloads</code>, sometimes renamed like <code>dash (1).py</code>. Check with <code>ls ~/downloads</code> before copying.</li>
</ul></section>
</div></body></html>'''

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/help"):
            body = HELP.encode()
            ctype = "text/html; charset=utf-8"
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
            body = json.dumps(data(qnum("wxh", HOURS), qnum("after_w"), qnum("after_a"),
                                   q.get("wx_t", [None])[0]), separators=(",", ":")).encode()
            ctype = "application/json"
        else:
            body = PAGE.encode()
            ctype = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        f = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode(errors="ignore")).items()}
        try:
            m = control(f)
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
