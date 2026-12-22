import http.server, urllib.parse, threading, time, os, sys
import boatstatus, boatlog, nav, weather, settings
from boatstatus import run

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
# Alarm timing and volume are in settings.py, changeable from the dashboard (Setup and tools > Settings).
ACK = os.path.expanduser("~/wind_ack")
HB = os.path.expanduser("~/.hb_wind")      # heartbeat for the watchdog
STATE = os.path.expanduser("~/.alarm_wind")  # sounding alarm, for dashboard and tablet

state = {"gust": None, "wind": None, "last": None, "max_gust": None}
lock = threading.Lock()
navs = nav.Nav().start()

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
    pos = nav.read_gps(120)                 # position, so the Forecasts tab can score models where the boat was
    boatlog.log("wind", ["wind_kt", "gust_kt", "wind_dir", "temp_f", "baro_inhg", "humidity",
                         "heading_true", "true_dir", "true_kt", "true_gust_kt", "sog_kt", "cog", "heading_src",
                         "baro_abs_inhg", "temp_in_f", "humidity_in", "rain_rate_in", "lat", "lon"],
                [boatlog.num(w), boatlog.num(g), fields.get("winddir", ""), fields.get("tempf", ""),
                 fields.get("baromrelin", ""), fields.get("humidity", ""),
                 boatlog.num(tw and tw["heading"], 0), boatlog.num(tw and tw["dir"], 0),
                 boatlog.num(tw and tw["speed"]), boatlog.num(tw and tw["gust"]),
                 boatlog.num(tw and tw["sog"]), boatlog.num(tw and tw["cog"], 0),
                 "" if not tw else {"gps": 2, "house": 3}.get(tw.get("src"), 1),
                 fields.get("baromabsin", ""), fields.get("tempinf", ""),
                 fields.get("humidityin", ""), fields.get("rainratein", ""),
                 boatlog.num(pos and pos["lat"], 6), boatlog.num(pos and pos["lon"], 6)])
    title = "Wind %s G%s kt" % (fmt(w), fmt(g))
    if tw:
        title += " " + nav.compass(tw["dir"])
    extra = ""
    if tw and tw["sog"]:
        extra = " True %s G%s kt at %.1f kt SOG%s." % (fmt(tw["speed"]), fmt(tw["gust"]), tw["sog"],
                                                        ", turning" if tw.get("turning") else "")
    if tw and tw.get("src") == "house":
        extra += " House Wi-Fi, bow fixed at %d°." % settings.get("house_heading")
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

def monitor_notice(last, shown):
    """Monitor has no alarms, so when readings stop it shows one quiet notification, cleared when
    they come back. Only after at least one reading, so opening the dashboard away from the
    station (to plan a trip) doesn't bring it up. Returns whether it's showing."""
    late = last is not None and time.time() - last > settings.get("wind_stale_min") * 60
    if late and not shown:
        since = time.strftime("%I:%M %p", time.localtime(last)).lstrip("0")
        run("termux-notification", "--id", "winddata", "--title", "No wind data since " + since,
            "--content", "Monitor stopped getting readings from the weather station. Monitor has no alarms, so this won't sound.",
            "--priority", "low", "--alert-once")
        print(time.strftime("%I:%M:%S %p").lstrip("0"), "no wind data since", since, flush=True)
    elif shown and not late:
        run("termux-notification-remove", "winddata")
        print(time.strftime("%I:%M:%S %p").lstrip("0"), "wind data is back", flush=True)
    return late

def alarm_loop():
    started = time.time()     # no reading yet: the no data time counts from here
    notice = False
    quiet_until = 0
    rounds = 0
    alarming = False
    last_sounded = 0
    while True:
        time.sleep(3)
        if not MONITOR:
            open(HB, "w").close()
        read_limits()
        if os.path.exists(ACK):
            os.remove(ACK)
            if not boatstatus.silence_counts(alarming, last_sounded):
                print("Silence ignored: the wind alarm wasn't sounding, so it stays on", flush=True)
                continue
            boatstatus.alarm_state(STATE, None)
            quiet_until = time.time() + settings.get("wind_snooze_min") * 60
            rounds = 0
            run("termux-notification-remove", "windalarm")
            print("Silenced for %d minutes" % settings.get("wind_snooze_min"), flush=True)
            continue
        with lock:
            gust, wind, last = state["gust"], state["wind"], state["last"]
        if MONITOR:
            notice = monitor_notice(last, notice)
        reasons = []
        if not MONITOR:
            if time.time() - (started if last is None else last) > settings.get("wind_stale_min") * 60:
                reasons.append("No data from weather station")
            else:
                if gust is not None and gust >= GUST_KT:
                    reasons.append("Gust %d knots" % round(gust))
                if wind is not None and wind >= SUSTAINED_KT:
                    reasons.append("Sustained wind %d knots" % round(wind))
        if not reasons:
            boatstatus.alarm_state(STATE, None)
            if alarming:
                run("termux-notification-remove", "windalarm")
                alarming = False
            rounds = 0
            continue
        if time.time() < quiet_until:
            continue
        reason = ". ".join(reasons)
        boatstatus.alarm_state(STATE, reason)
        alarming = True
        boatstatus.sound_alarm("windalarm", "WIND ALARM", "Wind alarm.", reason, ACK, rounds == 0)
        last_sounded = time.time()
        rounds += 1
        if rounds >= settings.get("wind_rounds"):
            rounds = 0
            quiet_until = time.time() + settings.get("wind_repeat_min") * 60
            boatstatus.alarm_state(STATE, None)
            print("Pausing %d minutes" % settings.get("wind_repeat_min"), flush=True)


WX_SPEAK = {            # advisories also spoken once on the alarm channel; the rest only notify
    "press_fall": "Weather advisory. Pressure falling fast. Strong wind likely.",
    "press_fall2": "Weather advisory. Pressure falling very fast. Gale possible.",
    "spray": "Weather advisory. Freezing spray possible.",
}

def wx_loop():
    """Pressure, fog, freezing spray and cabin advisories. Heads-ups, not alarms.
    The readings the dashboard shows (pressure, trend, temperature, humidity) are updated
    every minute, starting soon after the station's first upload. New advisories are
    announced at most every wx_check_sec (a setting; 5 minutes unless changed)."""
    sounded, shown, next_adv = {}, None, 0
    time.sleep(20)
    while True:
        try:
            s = weather.analyze(weather.load(4))
            weather.save(s)
            if time.time() >= next_adv:
                next_adv = time.time() + settings.get("wx_check_sec")
                shown = advise(s["advisories"], sounded, shown)
        except Exception as e:
            print("weather check failed:", e, flush=True)
        time.sleep(60)

def advise(adv, sounded, shown):
    """Shows, updates or clears the advisory notification; speaks new ones. Returns what's shown."""
    if not adv:
        if shown:
            run("termux-notification-remove", "wxadvisory")
        return None
    text = " ".join(a[2] for a in adv)
    now = time.time()
    new = [a for a in adv if now - sounded.get(a[0], 0) > settings.get("wx_repeat_min") * 60]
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
    return text

run("termux-notification-remove", "winddata")   # left by a Monitor that was replaced or stopped
boatstatus.session_volume(settings.get("alarm_volume"))
threading.Thread(target=alarm_loop, daemon=True).start()
threading.Thread(target=wx_loop, daemon=True).start()
boatstatus.keep_dash_running()
show_status("Wind waiting", "Waiting for station data. %s" % LIMITS)
print("Listening on port %d. %s" % (PORT, LIMITS), flush=True)
http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
