import http.server, urllib.parse, subprocess, threading, time, os, sys
import boatstatus, boatlog, nav, weather

MONITOR = len(sys.argv) > 1 and sys.argv[1] == "monitor"   # readings and dashboard only, no alarms
GUST_KT = 1e9 if MONITOR else (float(sys.argv[1]) if len(sys.argv) > 1 else 15.0)
SUSTAINED_KT = 1e9 if MONITOR else (float(sys.argv[2]) if len(sys.argv) > 2 else 10.0)
LIMITS = "Monitor only, no alarm" if MONITOR else "Alarm at %g/%g" % (GUST_KT, SUSTAINED_KT)
LIMITS_FILE = os.path.expanduser("~/.wind_limits")   # Wind-Set changes limits here while running
open(LIMITS_FILE, "w").write("monitor" if MONITOR else "%g %g" % (GUST_KT, SUSTAINED_KT))

def read_limits():
    global GUST_KT, SUSTAINED_KT, LIMITS
    if MONITOR:
        return
    try:
        g, s = [float(x) for x in open(LIMITS_FILE).read().split()]
    except (OSError, ValueError):
        return
    if (g, s) != (GUST_KT, SUSTAINED_KT):
        GUST_KT, SUSTAINED_KT = g, s
        LIMITS = "Alarm at %g/%g" % (g, s)
        print("Limits changed: %g kt gust, %g kt sustained" % (g, s), flush=True)
PORT = 8080
VOLUME = 10        # alarm volume, 0 to 15
ALARM_ROUNDS = 6   # rounds per alarm burst, about 10 seconds each
REPEAT_MIN = 5     # pause between bursts while still windy
SNOOZE_MIN = 15    # quiet time after you tap Silence
STALE_MIN = 5      # alarm if the station stops sending data
ACK = os.path.expanduser("~/wind_ack")
HB = os.path.expanduser("~/.hb_wind")      # heartbeat for the watchdog
STATE = os.path.expanduser("~/.alarm_wind")  # sounding alarm, for dashboard and tablet
BAND_TIMER = ["am", "start", "-a", "android.intent.action.SET_TIMER", "--ei",
              "android.intent.extra.alarm.LENGTH", "2", "--ez", "android.intent.extra.alarm.SKIP_UI", "true"]

state = {"gust": None, "wind": None, "last": None, "max_gust": None}
lock = threading.Lock()
navs = nav.Nav().start()

def run(*cmd):
    try:
        subprocess.run(cmd, timeout=30)
    except Exception as e:
        print("command failed:", cmd[0], e, flush=True)

def alarm_state(reason):
    """Shares the sounding alarm with the dashboard and the tablet. None clears it."""
    try:
        if reason:
            open(STATE, "w").write(reason)
        elif os.path.exists(STATE):
            os.remove(STATE)
    except OSError:
        pass

def fmt(v):
    return "-" if v is None else "%d" % round(v)

def num(fields, name):
    try:
        return float(fields.get(name))
    except (TypeError, ValueError):
        return None

def show_status(title, content):
    threading.Thread(target=boatstatus.update, args=("wind", title, content), daemon=True).start()

def handle(fields):
    w = num(fields, "windspeedmph")
    g = num(fields, "windgustmph")
    w = None if w is None else w * 0.868976
    g = None if g is None else g * 0.868976
    awa = num(fields, "winddir")            # sensor north is the bow, so this is bow-relative
    tw = navs.true_wind(awa, w, g)
    with lock:
        state["gust"], state["wind"], state["last"] = g, w, time.time()
        if g is not None and (state["max_gust"] is None or g > state["max_gust"]):
            state["max_gust"] = g
        mg = state["max_gust"]
    boatlog.log("wind", ["wind_kt", "gust_kt", "wind_dir", "temp_f", "baro_inhg", "humidity",
                         "heading_true", "true_dir", "true_kt", "true_gust_kt", "sog_kt", "cog", "heading_src",
                         "baro_abs_inhg", "temp_in_f", "humidity_in", "rain_rate_in"],
                [boatlog.num(w), boatlog.num(g), fields.get("winddir", ""), fields.get("tempf", ""),
                 fields.get("baromrelin", ""), fields.get("humidity", ""),
                 boatlog.num(tw and tw["heading"], 0), boatlog.num(tw and tw["dir"], 0),
                 boatlog.num(tw and tw["speed"]), boatlog.num(tw and tw["gust"]),
                 boatlog.num(tw and tw["sog"]), boatlog.num(tw and tw["cog"], 0),
                 "" if not tw else {"gps": 2, "house": 3}.get(tw.get("src"), 1),
                 fields.get("baromabsin", ""), fields.get("tempinf", ""),
                 fields.get("humidityin", ""), fields.get("rainratein", "")])
    title = "Wind %s G%s kt" % (fmt(w), fmt(g))
    if tw:
        title += " " + nav.compass(tw["dir"])
    extra = ""
    if tw and tw["sog"]:
        extra = " True %s G%s kt at %.1f kt SOG%s." % (fmt(tw["speed"]), fmt(tw["gust"]), tw["sog"],
                                                        ", turning" if tw.get("turning") else "")
    if tw and tw.get("src") == "house":
        extra += " House Wi-Fi, bow fixed at %d°." % nav.HOUSE_HEADING
    if tw and not tw["calibrated"]:
        extra += " Compass not calibrated."
    print(time.strftime("%I:%M:%S %p").lstrip("0"), "wind", fmt(w), "kt, gust", fmt(g), "kt",
          ("from %s (%d)" % (nav.compass(tw["dir"]), tw["dir"])) if tw else "", flush=True)
    show_status(title, "Max gust %s kt. %s. Updated %s.%s"
                % (fmt(mg), LIMITS, time.strftime("%I:%M %p").lstrip("0"), extra))

class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n).decode(errors="ignore")
        handle({k: v[0] for k, v in urllib.parse.parse_qs(body).items()})
        self.send_response(200); self.end_headers()
    def do_GET(self):
        q = urllib.parse.urlparse(self.path).query
        handle({k: v[0] for k, v in urllib.parse.parse_qs(q).items()})
        self.send_response(200); self.end_headers()
    def log_message(self, *args):
        pass

def alarm_loop():
    quiet_until = 0
    rounds = 0
    alarming = False
    while True:
        time.sleep(3)
        if not MONITOR:
            open(HB, "w").close()
        read_limits()
        if os.path.exists(ACK):
            os.remove(ACK)
            alarm_state(None)
            quiet_until = time.time() + SNOOZE_MIN * 60
            rounds = 0
            run("termux-notification-remove", "windalarm")
            print("Silenced for %d minutes" % SNOOZE_MIN, flush=True)
            continue
        with lock:
            gust, wind, last = state["gust"], state["wind"], state["last"]
        reasons = []
        if last is not None and not MONITOR:
            if time.time() - last > STALE_MIN * 60:
                reasons.append("No data from weather station")
            else:
                if gust is not None and gust >= GUST_KT:
                    reasons.append("Gust %d knots" % round(gust))
                if wind is not None and wind >= SUSTAINED_KT:
                    reasons.append("Sustained wind %d knots" % round(wind))
        if not reasons:
            alarm_state(None)
            if alarming:
                run("termux-notification-remove", "windalarm")
                alarming = False
            rounds = 0
            continue
        if time.time() < quiet_until:
            continue
        reason = ". ".join(reasons)
        alarm_state(reason)
        if rounds == 0:
            run(*BAND_TIMER)
        alarming = True
        run("termux-notification", "--id", "windalarm", "--title", "WIND ALARM",
            "--content", reason, "--priority", "max", "--vibrate", "500,1000,500", "--sound",
            "--button1", "Silence", "--button1-action", "touch " + ACK)
        run("termux-vibrate", "-d", "1500", "-f")
        run("termux-tts-speak", "-s", "ALARM", "Wind alarm. " + reason)
        rounds += 1
        if rounds >= ALARM_ROUNDS:
            rounds = 0
            quiet_until = time.time() + REPEAT_MIN * 60
            alarm_state(None)
            print("Pausing %d minutes" % REPEAT_MIN, flush=True)


WX_CHECK_SEC = 60       # how often to check the weather advisories
WX_REPEAT_MIN = 60      # the same advisory sounds again at most this often
WX_SPEAK = {            # advisories also spoken once on the alarm channel; the rest only notify
    "press_fall": "Weather advisory. Pressure falling fast. Strong wind likely.",
    "press_fall2": "Weather advisory. Pressure falling very fast. Gale possible.",
    "spray": "Weather advisory. Freezing spray possible.",
}

def wx_loop():
    """Pressure, fog, freezing spray and cabin advisories. Heads-ups, not alarms."""
    sounded, shown = {}, None
    while True:
        time.sleep(WX_CHECK_SEC)
        try:
            s = weather.analyze(weather.load(4))
            weather.save(s)
        except Exception as e:
            print("weather check failed:", e, flush=True)
            continue
        adv = s["advisories"]
        if not adv:
            if shown:
                run("termux-notification-remove", "wxadvisory")
                shown = None
            continue
        text = " ".join(a[2] for a in adv)
        now = time.time()
        new = [a for a in adv if now - sounded.get(a[0], 0) > WX_REPEAT_MIN * 60]
        base = ["termux-notification", "--id", "wxadvisory", "--title", "Weather advisory",
                "--content", text, "--priority", "high"]
        if new:
            for a in new:
                sounded[a[0]] = now
            print(time.strftime("%I:%M:%S %p").lstrip("0"), "weather advisory:", text, flush=True)
            run("termux-notification-remove", "wxadvisory")
            run(*(base + ["--sound"]))
            speak = [WX_SPEAK[a[0]] for a in new if a[0] in WX_SPEAK]
            if speak:
                run("termux-tts-speak", "-s", "ALARM", speak[0])
        elif text != shown:
            run(*(base + ["--alert-once"]))
        shown = text

boatstatus.session_volume(VOLUME)
threading.Thread(target=alarm_loop, daemon=True).start()
threading.Thread(target=wx_loop, daemon=True).start()
boatstatus.keep_dash_running()
show_status("Wind waiting", "Waiting for station data. %s" % LIMITS)
print("Listening on port %d. %s" % (PORT, LIMITS), flush=True)
http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
