import http.server, urllib.parse, subprocess, threading, time, os, sys

GUST_KT = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0
SUSTAINED_KT = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0
PORT = 8080
VOLUME = 10        # alarm volume, 0 to 15
ALARM_ROUNDS = 6   # rounds per alarm burst, about 10 seconds each
REPEAT_MIN = 5     # pause between bursts while still windy
SNOOZE_MIN = 15    # quiet time after you tap Silence
STALE_MIN = 5      # alarm if the station stops sending data
ACK = os.path.expanduser("~/wind_ack")

state = {"gust": None, "wind": None, "last": None, "max_gust": None}
lock = threading.Lock()

def run(*cmd):
    try:
        subprocess.run(cmd, timeout=30)
    except Exception as e:
        print("command failed:", cmd, e, flush=True)

def bg(*cmd):
    threading.Thread(target=run, args=cmd, daemon=True).start()

def fmt(v):
    return "-" if v is None else "%d" % round(v)

def kt(fields, name):
    v = fields.get(name)
    try:
        return float(v) * 0.868976
    except (TypeError, ValueError):
        return None

import boatstatus, boatlog
def show_status(title, content):
    threading.Thread(target=boatstatus.update, args=("wind", title, content), daemon=True).start()

def handle(fields):
    g = kt(fields, "windgustmph")
    w = kt(fields, "windspeedmph")
    with lock:
        state["gust"], state["wind"], state["last"] = g, w, time.time()
        if g is not None and (state["max_gust"] is None or g > state["max_gust"]):
            state["max_gust"] = g
        mg = state["max_gust"]
    boatlog.log("wind", ["wind_kt", "gust_kt", "wind_dir", "temp_f", "baro_inhg", "humidity"],
                [boatlog.num(w), boatlog.num(g), fields.get("winddir", ""), fields.get("tempf", ""),
                 fields.get("baromrelin", ""), fields.get("humidity", "")])
    print(time.strftime("%H:%M:%S"), "wind", fmt(w), "kt, gust", fmt(g), "kt", flush=True)
    show_status("Wind %s G%s kt" % (fmt(w), fmt(g)),
                "Max gust %s kt. Alarm at %d/%d. Updated %s"
                % (fmt(mg), GUST_KT, SUSTAINED_KT, time.strftime("%H:%M")))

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
        if os.path.exists(ACK):
            os.remove(ACK)
            quiet_until = time.time() + SNOOZE_MIN * 60
            rounds = 0
            run("termux-notification-remove", "windalarm")
            print("Silenced for %d minutes" % SNOOZE_MIN, flush=True)
            continue
        with lock:
            gust, wind, last = state["gust"], state["wind"], state["last"]
        reasons = []
        if last is not None:
            if time.time() - last > STALE_MIN * 60:
                reasons.append("No data from weather station")
            else:
                if gust is not None and gust >= GUST_KT:
                    reasons.append("Gust %d knots" % round(gust))
                if wind is not None and wind >= SUSTAINED_KT:
                    reasons.append("Sustained wind %d knots" % round(wind))
        if not reasons:
            if alarming:
                run("termux-notification-remove", "windalarm")
                alarming = False
            rounds = 0
            continue
        if time.time() < quiet_until:
            continue
        reason = ". ".join(reasons)
        if rounds == 0:
            run("am", "start", "-a", "android.intent.action.SET_TIMER", "--ei", "android.intent.extra.alarm.LENGTH", "2", "--ez", "android.intent.extra.alarm.SKIP_UI", "true")
        alarming = True
        run("termux-notification", "--id", "windalarm", "--title", "WIND ALARM",
            "--content", reason, "--priority", "max", "--vibrate", "500,1000,500", "--sound",
            "--button1", "Silence", "--button1-action", "touch " + ACK)
        run("termux-volume", "alarm", str(VOLUME))
        run("termux-vibrate", "-d", "1500", "-f")
        run("termux-tts-speak", "-s", "ALARM", "Wind alarm. " + reason)
        rounds += 1
        if rounds >= ALARM_ROUNDS:
            rounds = 0
            quiet_until = time.time() + REPEAT_MIN * 60
            print("Pausing %d minutes" % REPEAT_MIN, flush=True)

threading.Thread(target=alarm_loop, daemon=True).start()
show_status("Wind waiting", "Waiting for station data. Alarm at %d/%d"
            % (GUST_KT, SUSTAINED_KT))
print("Listening on port %d. Alarm at %.0f kt gust or %.0f kt sustained"
      % (PORT, GUST_KT, SUSTAINED_KT), flush=True)
http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
