#!/usr/bin/env python3
"""BoatWatch Pi: wind alarm, anchor alarm, 12 V buzzer and Silence button.

Wind comes from the Ecowitt WS3900 (Customized server, Ecowitt protocol).
Position comes from the USB GPS through gpsd.
Status page: http://<pi address>:8080/
"""
import json, math, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from gpiozero import Button, DigitalOutputDevice
from gps import gps, WATCH_ENABLE, WATCH_NEWSTYLE

# ---- Settings you can change ----
GUST_LIMIT_KT = 15.0       # alarm when a gust reaches this
SUSTAINED_LIMIT_KT = 10.0  # alarm when sustained wind reaches this
ANCHOR_RADIUS_FT = 150.0   # alarm when the boat is farther than this from the anchor point
WIND_STALE_S = 120         # alarm if no weather data for this long
GPS_STALE_S = 60           # alarm if no GPS fix for this long while anchored
PORT = 8080
RELAY_PIN = 17             # GPIO17, physical pin 11
BUTTON_PIN = 27            # GPIO27, physical pin 13

MPH_TO_KT = 0.868976
state = {"wind_kt": None, "gust_kt": None, "wind_dir": None, "wind_time": 0,
         "lat": None, "lon": None, "gps_time": 0,
         "anchor": None, "distance_ft": None, "alarms": [], "silenced": False}
lock = threading.Lock()


def distance_ft(lat1, lon1, lat2, lon2):
    """Great-circle distance between two points, in feet."""
    r = 20902231  # Earth radius in feet
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def check_alarms(now):
    """Return a list of alarm reasons for the current state."""
    s, reasons = state, []
    if now - s["wind_time"] > WIND_STALE_S:
        reasons.append("No wind data")
    else:
        if s["gust_kt"] is not None and s["gust_kt"] >= GUST_LIMIT_KT:
            reasons.append("Gust %.0f kt" % s["gust_kt"])
        if s["wind_kt"] is not None and s["wind_kt"] >= SUSTAINED_LIMIT_KT:
            reasons.append("Wind %.0f kt" % s["wind_kt"])
    if s["anchor"]:
        if now - s["gps_time"] > GPS_STALE_S:
            reasons.append("No GPS fix")
        elif s["distance_ft"] is not None and s["distance_ft"] > ANCHOR_RADIUS_FT:
            reasons.append("Anchor drag %.0f ft" % s["distance_ft"])
    return reasons


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # the WS3900 posts here
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        f = {k: v[0] for k, v in parse_qs(body).items()}
        with lock:
            try:
                state["wind_kt"] = float(f["windspeedmph"]) * MPH_TO_KT
                state["gust_kt"] = float(f["windgustmph"]) * MPH_TO_KT
                state["wind_dir"] = int(float(f.get("winddir", 0)))
                state["wind_time"] = time.monotonic()
            except (KeyError, ValueError):
                pass
        self.send_response(200)
        self.end_headers()

    def do_GET(self):  # status page for the phone and tablets
        with lock:
            data = dict(state)
        if self.path.startswith("/json"):
            out, ctype = json.dumps(data).encode(), "application/json"
        else:
            def fmt(v, unit):
                return "--" if v is None else "%.0f %s" % (v, unit)
            color = "#c62828" if data["alarms"] else "#2e7d32"
            out = ("<html><head><meta name='viewport' content='width=device-width'>"
                   "<meta http-equiv='refresh' content='5'><title>BoatWatch</title></head>"
                   "<body style='font-family:sans-serif;font-size:1.4em;margin:1em'>"
                   "<h2 style='color:%s'>%s</h2>"
                   "<p>Wind %s, gusts %s, from %s&deg; (boat relative)</p>"
                   "<p>Anchor: %s</p></body></html>") % (
                color, ", ".join(data["alarms"]) or "All clear",
                fmt(data["wind_kt"], "kt"), fmt(data["gust_kt"], "kt"),
                "--" if data["wind_dir"] is None else data["wind_dir"],
                ("%s from anchor, limit %.0f ft" % (fmt(data["distance_ft"], "ft"), ANCHOR_RADIUS_FT))
                if data["anchor"] else "not set (hold Silence 3 s to set)")
            out, ctype = out.encode(), "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):  # keep the log quiet
        pass


def gps_loop():
    while True:
        try:
            session = gps(mode=WATCH_ENABLE | WATCH_NEWSTYLE)
            for report in session:
                if report.get("class") == "TPV" and report.get("mode", 0) >= 2:
                    with lock:
                        state["lat"], state["lon"] = report.get("lat"), report.get("lon")
                        state["gps_time"] = time.monotonic()
                        if state["anchor"]:
                            a = state["anchor"]
                            state["distance_ft"] = distance_ft(a[0], a[1], state["lat"], state["lon"])
        except Exception as e:
            print("GPS error, retrying:", e)
            time.sleep(5)


def main():
    alarm = DigitalOutputDevice(RELAY_PIN)
    button = Button(BUTTON_PIN, hold_time=3)

    def silence():
        with lock:
            if state["alarms"]:
                state["silenced"] = True
        alarm.off()

    def set_anchor():
        with lock:
            if state["lat"] is not None:
                state["anchor"] = (state["lat"], state["lon"])
                state["distance_ft"] = 0.0
                print("Anchor set at %.5f, %.5f" % state["anchor"])
            else:
                print("Can't set anchor: no GPS fix yet")

    button.when_pressed = silence
    button.when_held = set_anchor
    threading.Thread(target=gps_loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["wind_time"] = time.monotonic()  # give the console time to report after startup
    print("BoatWatch running on port %d" % PORT)

    sounding = False
    while True:
        with lock:
            state["alarms"] = check_alarms(time.monotonic())
            if not state["alarms"]:
                state["silenced"] = False  # re-arm once everything is clear
            should_sound = bool(state["alarms"]) and not state["silenced"]
        if should_sound and not sounding:
            print("ALARM:", ", ".join(state["alarms"]))
            alarm.blink(on_time=1, off_time=1)
        elif not should_sound and sounding:
            alarm.off()
        sounding = should_sound
        time.sleep(1)


if __name__ == "__main__":
    main()
