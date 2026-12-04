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

state = {"gust": None, "wind": None, "last": None}
lock = threading.Lock()

def run(*cmd):
    try:
        subprocess.run(cmd, timeout=30)
    except Exception as e:
        print("command failed:", cmd, e, flush=True)

def kt(fields, name):
    v = fields.get(name)
    try:
        return float(v) * 0.868976
    except (TypeError, ValueError):
        return None

def handle(fields):
    with lock:
        state["gust"] = kt(fields, "windgustmph")
        state["wind"] = kt(fields, "windspeedmph")
        state["last"] = time.time()
    g, w = state["gust"], state["wind"]
    print(time.strftime("%H:%M:%S"), "wind", None if w is None else round(w, 1),
          "kt, gust", None if g is None else round(g, 1), "kt", flush=True)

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
        alarming = True
        run("termux-notification", "--id", "windalarm", "--title", "WIND ALARM",
            "--content", reason, "--priority", "max",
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
print("Listening on port %d. Alarm at %.0f kt gust or %.0f kt sustained"
      % (PORT, GUST_KT, SUSTAINED_KT), flush=True)
http.server.ThreadingHTTPServer(("", PORT), Handler).serve_forever()
