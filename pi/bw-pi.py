#!/usr/bin/env python3
"""BoatWatch Pi: wind alarm, anchor alarm, 12 V buzzer, Silence button and dashboard.

Wind comes from the Ecowitt WS3900 (Customized server, Ecowitt protocol).
Position comes from the USB GPS through gpsd.
Dashboard for the phone and tablets: http://192.168.50.1:8080/

Physical button: short press = silence, hold 3 s = set anchor here
(2 short chirps = anchor set, 4 chirps = no GPS fix yet).

Compass (optional): Adafruit BNO085 on I2C gives boat heading, which turns
the wind sensor's boat-relative direction into a true direction.

Shore alerts (optional): a Meshtastic radio on USB sends alarm messages to a
second Meshtastic radio you carry ashore. No internet needed.

Battery (optional): a Victron Smart Battery Sense on the battery switch common
post. The Pi reads its Bluetooth "Instant Readout" broadcast, so no pairing and
no wiring to the Pi. Needs: pip install victron-ble, plus BATTERY_MAC and
BATTERY_KEY below (from VictronConnect: Product info > Instant readout details).
"""
import glob, json, math, os, queue, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from gpiozero import Button, DigitalOutputDevice
from gps import gps, WATCH_ENABLE, WATCH_NEWSTYLE

# ---- Settings you can change ----
DEFAULT_RADIUS_FT = 300.0  # radius right after setting the anchor, until you tap Fit
FIT_MARGIN_FT = 25.0       # Fit radius = current distance from anchor + this
WIND_STALE_S = 120         # alarm if no weather data for this long (wind alarm on)
GPS_STALE_S = 60           # alarm if no GPS fix for this long (anchor alarm on)
PORT = 8080
RELAY_PIN = 17             # GPIO17, physical pin 11
BUTTON_PIN = 27            # GPIO27, physical pin 13
SETTINGS_FILE = os.path.expanduser("~/bw-pi/settings.json")

MPH_TO_KT = 0.868976
FT_PER_DEG = 364812.0      # feet per degree of latitude
GPS_COURSE_MIN_KT = 3.0    # boat speed needed to set the compass from GPS course
MESH_PORT = None           # Meshtastic radio's port; None = find the RAK radio automatically
MESH_REPEAT_MIN = 5        # repeat shore alerts this often while an alarm is still sounding
MESH_STATUS_MIN = 60       # "all OK" message to shore this often; 0 turns it off

# Victron Smart Battery Sense (optional). Leave BATTERY_MAC empty to skip it.
BATTERY_MAC = ""           # like "C1:23:45:67:89:AB", from VictronConnect
BATTERY_KEY = ""           # 32-character "Encryption data key", from VictronConnect
BATTERY_STALE_S = 300      # show "no reading" after this long without a broadcast
LOW_VOLTS = 0              # low battery alarm below this, like 12.0; 0 = no alarm
LOW_VOLTS_MIN = 3          # voltage must stay low this many minutes (ignores windlass/cranking dips)

# Saved settings: survive reboots and power cuts
settings = {"wind_on": True, "gust": 15.0, "sustained": 10.0,
            "anchor": None, "radius": DEFAULT_RADIUS_FT,
            "compass_offset": 0.0, "compass_reversed": False}
# Live readings: not saved
state = {"wind_kt": None, "gust_kt": None, "wind_dir": None, "wind_time": 0.0,
         "lat": None, "lon": None, "gps_time": 0.0, "distance_ft": None,
         "track": None, "speed_kt": None,
         "raw_yaw": None, "heading": None, "true_wind_dir": None,
         "compass_accuracy": None, "compass_time": 0.0,
         "volts": None, "batt_temp_c": None, "batt_time": 0.0, "batt_low_since": None,
         "alarms": [], "sounding": False}
silenced = set()
lock = threading.Lock()
alarm = None  # the relay, set up in main()
compass = None  # the BNO085, set up in compass_loop()
mesh = None  # the Meshtastic radio, set up in mesh_loop()
mesh_queue = queue.Queue(maxsize=10)


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            settings.update(json.load(f))
    except (OSError, ValueError):
        pass


def save_settings():
    """Write settings safely: a power cut mid-write leaves the old file intact."""
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(settings, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, SETTINGS_FILE)


def distance_ft(lat1, lon1, lat2, lon2):
    """Great-circle distance between two points, in feet."""
    r = 20902231  # Earth radius in feet
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def update_distance():
    a = settings["anchor"]
    if a and state["lat"] is not None:
        state["distance_ft"] = distance_ft(a[0], a[1], state["lat"], state["lon"])
    else:
        state["distance_ft"] = None


def compass_heading(raw_yaw):
    """Turn the sensor's raw yaw into a true heading using the saved offset."""
    h = raw_yaw if settings["compass_reversed"] else -raw_yaw
    return (h + settings["compass_offset"]) % 360


def update_heading():
    if state["raw_yaw"] is None:
        state["heading"] = state["true_wind_dir"] = None
        return
    state["heading"] = compass_heading(state["raw_yaw"])
    if state["wind_dir"] is not None:
        state["true_wind_dir"] = (state["heading"] + state["wind_dir"]) % 360
    else:
        state["true_wind_dir"] = None


def battery_fresh(now):
    return state["volts"] is not None and now - state["batt_time"] < BATTERY_STALE_S


def check_alarms(now):
    """Return a list of (kind, message) for everything that should alarm."""
    s, out = state, []
    if settings["wind_on"]:
        if now - s["wind_time"] > WIND_STALE_S:
            out.append(("nodata", "No wind data"))
        elif (s["gust_kt"] or 0) >= settings["gust"] or (s["wind_kt"] or 0) >= settings["sustained"]:
            out.append(("wind", "Wind %.0f kt, gusts %.0f kt" % (s["wind_kt"], s["gust_kt"])))
    if settings["anchor"]:
        if now - s["gps_time"] > GPS_STALE_S:
            out.append(("nogps", "No GPS fix"))
        elif s["distance_ft"] is not None and s["distance_ft"] > settings["radius"]:
            out.append(("drag", "Anchor drag: %.0f ft from anchor" % s["distance_ft"]))
    if LOW_VOLTS and battery_fresh(now) and s["volts"] < LOW_VOLTS:
        if s["batt_low_since"] is None:
            s["batt_low_since"] = now
        elif now - s["batt_low_since"] >= LOW_VOLTS_MIN * 60:
            out.append(("battery", "Battery low: %.2f V" % s["volts"]))
    else:
        s["batt_low_since"] = None
    return out


def chirp(n):
    """Short beeps to confirm a button action (skipped while an alarm sounds)."""
    if not state["sounding"]:
        alarm.blink(on_time=0.15, off_time=0.15, n=n, background=True)


def set_anchor_here():
    """Called with the lock held. Returns a message for the user."""
    if state["lat"] is None or time.monotonic() - state["gps_time"] > GPS_STALE_S:
        return False, "No GPS fix yet, anchor not set"
    settings["anchor"] = [state["lat"], state["lon"]]
    settings["radius"] = DEFAULT_RADIUS_FT
    update_distance()
    save_settings()
    return True, "Anchor set. Radius %.0f ft until you tap Fit" % DEFAULT_RADIUS_FT


def command(action, value):
    """Run a dashboard command. Called with the lock held. Returns a message."""
    if action == "silence":
        silenced.update(kind for kind, _ in state["alarms"])
        return "Alarms silenced"
    if action == "wind":
        g, s = [float(x) for x in value.split("/")]
        settings.update(wind_on=True, gust=g, sustained=s)
        save_settings()
        return "Wind alarm: gusts %.0f, sustained %.0f kt" % (g, s)
    if action == "wind_off":
        settings["wind_on"] = False
        save_settings()
        return "Wind alarm off (still shown)"
    if action == "anchor_set":
        ok, msg = set_anchor_here()
        return msg
    if action == "anchor_stop":
        settings["anchor"] = None
        update_distance()
        save_settings()
        return "Anchor alarm off"
    if action.startswith("compass"):
        return compass_command(action, value)
    if not settings["anchor"] and action.startswith("radius"):
        return "Set the anchor first"
    if action == "radius_add":
        settings["radius"] = max(5.0, settings["radius"] + float(value))
    elif action == "radius_set":
        settings["radius"] = max(5.0, float(value))
    elif action == "radius_fit":
        if state["distance_ft"] is None:
            return "No GPS fix yet"
        settings["radius"] = round(state["distance_ft"] + FIT_MARGIN_FT)
    elif action == "test":
        if state["sounding"]:
            return "An alarm is already sounding"
        alarm.blink(on_time=0.5, off_time=0.5, n=3, background=True)
        return "Test alarm"
    elif action == "mesh_test":
        if mesh is None:
            return "Shore radio not connected. Run System check"
        mesh_send("BoatWatch Pi test message", bell=True)
        return "Test message sent to the shore radio"
    else:
        return "Unknown command"
    save_settings()
    return "Radius %.0f ft" % settings["radius"]


def compass_command(action, value):
    """Compass setup from the dashboard. Called with the lock held."""
    if state["raw_yaw"] is None or time.monotonic() - state["compass_time"] > 10:
        return "Compass not reading. Check its cable and run System check"
    if action == "compass_reverse":
        settings["compass_reversed"] = not settings["compass_reversed"]
        msg = "Compass direction reversed. Set the heading again"
    elif action == "compass_save":
        if compass is None:
            return "Compass not connected"
        try:
            compass.save_calibration_data()
        except Exception as e:
            return "Could not save calibration: %s" % e
        return "Compass calibration saved in the sensor"
    else:
        if action == "compass_gps":
            if state["speed_kt"] is None or state["speed_kt"] < GPS_COURSE_MIN_KT or state["track"] is None:
                return "Go at least %.0f kt in a straight line first" % GPS_COURSE_MIN_KT
            true_heading = state["track"]
        else:  # compass_set: heading typed in by hand
            true_heading = float(value) % 360
        settings["compass_offset"] = 0.0
        settings["compass_offset"] = (true_heading - compass_heading(state["raw_yaw"])) % 360
        msg = "Heading set to %.0f°" % true_heading
    save_settings()
    update_heading()
    return msg


def mesh_send(text, bell=False):
    """Queue a message for the shore radio. Dropped if the queue is full."""
    try:
        mesh_queue.put_nowait(("\a" if bell else "") + text)
    except queue.Full:
        pass


def mesh_port():
    if MESH_PORT:
        return MESH_PORT
    found = [p for p in glob.glob("/dev/serial/by-id/*") if "RAK" in p or "Meshtastic" in p]
    return found[0] if found else None


def mesh_loop():
    """Send queued messages through the Meshtastic radio, if one is connected."""
    global mesh
    try:
        import meshtastic.serial_interface
    except ImportError:
        print("Meshtastic library not installed; running without shore alerts")
        return
    while True:
        port = mesh_port()
        if port is None:
            time.sleep(60)
            continue
        try:
            mesh = meshtastic.serial_interface.SerialInterface(devPath=port)
            print("Shore radio connected on", port)
            while True:
                mesh.sendText(mesh_queue.get())
                time.sleep(2)  # be gentle with the radio
        except BaseException as e:  # the library can exit on errors; just retry
            mesh = None
            print("Shore radio problem, retrying in 60 s:", e)
            time.sleep(60)


def battery_loop():
    """Listen for the Smart Battery Sense's Bluetooth broadcast, if one is set up."""
    if not BATTERY_MAC or not BATTERY_KEY:
        return
    try:
        import asyncio
        from bleak import BleakScanner
        from victron_ble.devices import detect_device_type
    except ImportError:
        print("victron-ble not installed; running without the battery sensor")
        return
    mac = BATTERY_MAC.strip().upper()
    parser = None

    def heard(device, adv):
        nonlocal parser
        if device.address.upper() != mac:
            return
        data = adv.manufacturer_data.get(0x02E1)  # Victron's Bluetooth company id
        if not data or not data.startswith(b"\x10"):  # 0x10 = Instant Readout data
            return
        try:
            if parser is None:
                parser = detect_device_type(data)(BATTERY_KEY.strip())
            reading = parser.parse(data)
            volts = reading.get_voltage()
            temp = reading.get_temperature()
        except Exception as e:  # usually a wrong key
            print("Battery sensor data not readable (check BATTERY_KEY):", e)
            return
        if volts is None:
            return
        with lock:
            state["volts"] = volts
            state["batt_temp_c"] = temp
            state["batt_time"] = time.monotonic()

    async def listen():
        async with BleakScanner(detection_callback=heard):
            while True:
                await asyncio.sleep(3600)

    while True:
        try:
            asyncio.run(listen())
        except Exception as e:
            print("Bluetooth problem, retrying in 30 s:", e)
            time.sleep(30)


def status_line():
    """Short status for the hourly shore message. Called with the lock held."""
    s = state
    parts = ["BoatWatch Pi OK"]
    if s["wind_kt"] is not None:
        parts.append("wind %.0f g%.0f kt" % (s["wind_kt"], s["gust_kt"]))
    if settings["anchor"] and s["distance_ft"] is not None:
        parts.append("anchor %.0f/%.0f ft" % (s["distance_ft"], settings["radius"]))
    if battery_fresh(time.monotonic()):
        parts.append("batt %.1f V" % s["volts"])
    return ". ".join(parts)


def system_check():
    now = time.monotonic()

    def run(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return "not available"
    with lock:
        wind_age, gps_age = now - state["wind_time"], now - state["gps_time"]
        compass_age, accuracy = now - state["compass_time"], state["compass_accuracy"]
        batt_age, batt_seen = now - state["batt_time"], state["batt_time"] > 0
    accuracy_words = {0: "unreliable", 1: "low", 2: "medium", 3: "high"}
    if not BATTERY_MAC:
        batt_words = "not set up (optional)"
    elif not batt_seen:
        batt_words = "nothing heard since start. Switch on? MAC and key right?"
    else:
        batt_words = "last reading %.0f s ago" % batt_age
    return [
        ["Weather station", wind_age < WIND_STALE_S, "last report %.0f s ago" % wind_age],
        ["GPS", gps_age < GPS_STALE_S, "last fix %.0f s ago" % gps_age if state["gps_time"] else "no fix since start"],
        ["Compass", compass_age < 10,
         ("reading, accuracy %s" % accuracy_words.get(accuracy, "unknown")) if state["compass_time"]
         else "not detected (optional)"],
        ["Battery sensor", batt_seen and batt_age < BATTERY_STALE_S, batt_words],
        ["Shore radio", mesh is not None, "connected" if mesh is not None else "not connected (optional)"],
        ["Power", run(["vcgencmd", "get_throttled"]) == "throttled=0x0", run(["vcgencmd", "get_throttled"])],
        ["Temperature", True, run(["vcgencmd", "measure_temp"])],
        ["Uptime", True, run(["uptime", "-p"])],
    ]


def status():
    with lock:
        now = time.monotonic()
        d = dict(settings)
        d.update(state)
        d["alarms"] = [m for _, m in state["alarms"]]
        d["active"] = [m for k, m in state["alarms"] if k not in silenced]  # not yet silenced
        d["sounding"] = bool(d["active"])
        d["silenced"] = bool(state["alarms"]) and not d["sounding"]
        d["wind_age"] = round(now - state["wind_time"])
        d["batt_setup"] = bool(BATTERY_MAC)
        d["batt_fresh"] = battery_fresh(now)
        d["batt_age"] = round(now - state["batt_time"]) if state["batt_time"] else None
        d["low_volts"] = LOW_VOLTS
    return d


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, ctype="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        f = {k: v[0] for k, v in parse_qs(body).items()}
        if self.path.startswith("/cmd"):  # dashboard buttons
            with lock:
                try:
                    msg = command(f.get("a", ""), f.get("v", "0"))
                except ValueError:
                    msg = "Didn't understand that number"
            self.reply(json.dumps({"msg": msg}).encode())
            return
        with lock:  # anything else is the WS3900 posting weather
            try:
                state["wind_kt"] = float(f["windspeedmph"]) * MPH_TO_KT
                state["gust_kt"] = float(f["windgustmph"]) * MPH_TO_KT
                state["wind_dir"] = int(float(f.get("winddir", 0)))
                state["wind_time"] = time.monotonic()
                update_heading()
            except (KeyError, ValueError):
                pass
        self.reply(b"")

    def do_GET(self):
        if self.path.startswith("/json"):
            self.reply(json.dumps(status()).encode())
        elif self.path.startswith("/check"):
            self.reply(json.dumps(system_check()).encode())
        else:
            self.reply(PAGE.encode(), "text/html")

    def log_message(self, *args):  # keep the log quiet
        pass


def gps_loop():
    while True:
        try:
            for report in gps(mode=WATCH_ENABLE | WATCH_NEWSTYLE):
                if report.get("class") == "TPV" and report.get("mode", 0) >= 2:
                    with lock:
                        state["lat"], state["lon"] = report.get("lat"), report.get("lon")
                        state["gps_time"] = time.monotonic()
                        state["track"] = report.get("track")
                        speed = report.get("speed")  # metres per second
                        state["speed_kt"] = None if speed is None else speed * 1.943844
                        update_distance()
        except Exception as e:
            print("GPS error, retrying:", e)
            time.sleep(5)


def quaternion_to_yaw(i, j, k, real):
    """Yaw angle in degrees from the sensor's rotation quaternion."""
    return math.degrees(math.atan2(2 * (real * k + i * j), 1 - 2 * (j * j + k * k)))


def compass_loop():
    """Read the BNO085 compass if one is connected. Runs quietly without one."""
    global compass
    try:
        import board, busio
        from adafruit_bno08x import BNO_REPORT_ROTATION_VECTOR
        from adafruit_bno08x.i2c import BNO08X_I2C
    except ImportError:
        print("Compass library not installed; running without a compass")
        return
    while True:
        try:
            i2c = busio.I2C(board.SCL, board.SDA, frequency=400000)
            compass = BNO08X_I2C(i2c)
            compass.enable_feature(BNO_REPORT_ROTATION_VECTOR)
            print("Compass connected")
            while True:
                yaw = quaternion_to_yaw(*compass.quaternion)
                try:
                    accuracy = compass.calibration_status
                except Exception:
                    accuracy = None
                with lock:
                    state["raw_yaw"] = yaw
                    state["compass_accuracy"] = accuracy
                    state["compass_time"] = time.monotonic()
                    update_heading()
                time.sleep(0.5)
        except Exception as e:
            compass = None
            print("Compass not responding, retrying in 30 s:", e)
            time.sleep(30)


def main():
    global alarm
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    load_settings()
    alarm = DigitalOutputDevice(RELAY_PIN)
    button = Button(BUTTON_PIN, hold_time=3)

    def pressed():
        with lock:
            command("silence", "")

    def held():
        with lock:
            ok, msg = set_anchor_here()
        print(msg)
        chirp(2 if ok else 4)

    button.when_pressed = pressed
    button.when_held = held
    threading.Thread(target=gps_loop, daemon=True).start()
    threading.Thread(target=compass_loop, daemon=True).start()
    threading.Thread(target=mesh_loop, daemon=True).start()
    threading.Thread(target=battery_loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["wind_time"] = state["gps_time"] = time.monotonic()  # grace period after startup
    print("BoatWatch Pi running on port %d" % PORT)

    announced = set()  # alarm kinds already sent to the shore radio
    last_mesh = last_status = time.monotonic()
    while True:
        with lock:
            now = time.monotonic()
            state["alarms"] = check_alarms(now)
            kinds = {kind for kind, _ in state["alarms"]}
            silenced.intersection_update(kinds)  # a cleared alarm re-arms
            should_sound = bool(kinds - silenced)
            was_sounding, state["sounding"] = state["sounding"], should_sound
            active = [m for k, m in state["alarms"] if k not in silenced]
            new_kinds = (kinds - silenced) - announced
            if active and (new_kinds or now - last_mesh > MESH_REPEAT_MIN * 60):
                mesh_send("BoatWatch Pi ALARM: " + ". ".join(active), bell=True)
                announced |= kinds - silenced
                last_mesh = now
            elif not kinds and announced:
                mesh_send("BoatWatch Pi: all clear")
                announced = set()
            announced &= kinds
            if MESH_STATUS_MIN and now - last_status > MESH_STATUS_MIN * 60:
                if not active:
                    mesh_send(status_line())
                last_status = now
        if should_sound and not was_sounding:
            print("ALARM:", ", ".join(m for _, m in state["alarms"]))
            alarm.blink(on_time=1, off_time=1)
        elif was_sounding and not should_sound:
            alarm.off()
        time.sleep(1)


PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>BoatWatch Pi</title>
<style>
body{font-family:sans-serif;margin:0;padding:12px;background:#111;color:#eee;font-size:17px}
h2{font-size:15px;color:#9ab;margin:18px 0 6px;text-transform:uppercase;letter-spacing:1px}
#banner{padding:14px;border-radius:10px;font-size:22px;font-weight:bold;text-align:center;background:#1b5e20}
#banner.alarm{background:#b71c1c}#banner.quiet{background:#e65100}
.big{font-size:30px;font-weight:bold}.row{display:flex;gap:8px;flex-wrap:wrap}
.dim{color:#9ab;font-size:15px}.low{color:#ff8a65}
button{flex:1;min-width:64px;padding:14px 6px;font-size:17px;border:0;border-radius:10px;background:#333;color:#eee}
button.on{background:#1565c0;font-weight:bold}button.stop{background:#4a2020}
#silence{width:100%;margin-top:10px;padding:20px;font-size:24px;background:#c62828;font-weight:bold}
#msg{min-height:22px;color:#fc6;margin-top:8px}svg{display:block;margin:8px auto}
table{width:100%;border-collapse:collapse}td{padding:6px;border-bottom:1px solid #333}
</style></head><body>
<div id="banner">Connecting...</div>
<button id="silence" onclick="cmd('silence')">SILENCE</button>
<div id="msg"></div>
<h2>Wind</h2>
<div><span class="big" id="wind">--</span> kt, gusts <span class="big" id="gust">--</span> kt
 from <span id="dir">--</span>&deg; (boat relative)</div>
<div id="truewind"></div>
<div id="windlim"></div>
<div class="row">
 <button data-w="10/5" onclick="cmd('wind','10/5')">10/5</button>
 <button data-w="15/10" onclick="cmd('wind','15/10')">15/10</button>
 <button data-w="20/15" onclick="cmd('wind','20/15')">20/15</button>
 <button data-w="25/20" onclick="cmd('wind','25/20')">25/20</button>
 <button data-w="30/25" onclick="cmd('wind','30/25')">30/25</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="ask('wind','Gust / sustained limits in knots, like 18/12')">Custom</button>
 <button class="stop" onclick="cmd('wind_off')">Wind alarm off</button>
</div>
<h2>Anchor</h2>
<div id="anchor">--</div>
<svg id="map" width="220" height="220" viewBox="0 0 220 220"></svg>
<div class="row">
 <button onclick="cmd('anchor_set')">Set anchor here</button>
 <button onclick="cmd('radius_fit')">Fit radius</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="cmd('radius_add','-5')">&minus;5 ft</button>
 <button onclick="cmd('radius_add','5')">+5 ft</button>
 <button onclick="ask('radius_set','Radius in feet')">Set radius</button>
 <button class="stop" onclick="if(confirm('Turn off the anchor alarm?'))cmd('anchor_stop')">Anchor off</button>
</div>
<div id="battbox" style="display:none">
<h2>Battery</h2>
<div><span class="big" id="volts">--</span> V <span class="dim">at the battery switch</span></div>
<div class="dim" id="battinfo"></div>
</div>
<h2>Compass</h2>
<div><span class="big" id="hdg">--</span>&deg; heading <span id="acc"></span></div>
<div class="row" style="margin-top:8px">
 <button onclick="cmd('compass_gps')">Set from GPS course</button>
 <button onclick="ask('compass_set','Boat heading in degrees true, from the chartplotter')">Enter heading</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="if(confirm('Reverse the compass direction?'))cmd('compass_reverse')">Reverse direction</button>
 <button onclick="cmd('compass_save')">Save calibration</button>
</div>
<h2>Setup and tools</h2>
<div class="row">
 <button onclick="cmd('test')">Test alarm</button>
 <button onclick="check()">System check</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="cmd('mesh_test')">Test shore radio</button>
</div>
<table id="check"></table>
<script>
function post(a,v){return fetch('/cmd',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
 body:'a='+a+'&v='+encodeURIComponent(v||'')}).then(r=>r.json())}
function cmd(a,v){post(a,v).then(r=>{document.getElementById('msg').textContent=r.msg;load()})}
function ask(a,q){var v=prompt(q);if(v)cmd(a,v)}
function f0(x){return x==null?'--':Math.round(x)}
function check(){fetch('/check').then(r=>r.json()).then(rows=>{document.getElementById('check').innerHTML=
 rows.map(r=>'<tr><td>'+(r[1]?'&#x2705;':'&#x274C;')+' '+r[0]+'</td><td>'+r[2]+'</td></tr>').join('')})}
function battery(d){
 document.getElementById('battbox').style.display=d.batt_setup?'':'none';
 if(!d.batt_setup)return;
 var v=document.getElementById('volts'),info=document.getElementById('battinfo');
 if(d.batt_fresh){
  v.textContent=d.volts.toFixed(2);
  v.className='big'+(d.low_volts&&d.volts<d.low_volts?' low':'');
  info.textContent='Sensor '+Math.round(d.batt_temp_c*9/5+32)+'\\u00b0F, updated '+d.batt_age+' s ago'+
   (d.low_volts?'. Alarm below '+d.low_volts+' V':'');
 }else{
  v.textContent='--';v.className='big';
  info.textContent=d.batt_age==null?'No reading yet. Is the battery switch on?':
   'No reading for '+Math.round(d.batt_age/60)+' min. Battery switch off?';
 }}
function load(){fetch('/json').then(r=>r.json()).then(d=>{
 var b=document.getElementById('banner');
 b.textContent=d.alarms.length?d.alarms.join(' | ')+(d.silenced?' (silenced)':''):'All clear';
 b.className=d.alarms.length?(d.silenced?'quiet':'alarm'):'';
 document.getElementById('wind').textContent=f0(d.wind_kt);
 document.getElementById('gust').textContent=f0(d.gust_kt);
 document.getElementById('dir').textContent=f0(d.wind_dir);
 document.getElementById('truewind').textContent=d.true_wind_dir==null?'':'True wind from '+f0(d.true_wind_dir)+'\\u00b0';
 document.getElementById('hdg').textContent=f0(d.heading);
 document.getElementById('acc').textContent=d.heading==null?'(no compass)':(d.compass_accuracy==null?'':'(accuracy '+['unreliable','low','medium','high'][d.compass_accuracy]+')');
 battery(d);
 var key=d.gust+'/'+d.sustained;
 document.getElementById('windlim').textContent=d.wind_on?'Alarm at gusts '+d.gust+' or sustained '+d.sustained+' kt':'Wind alarm off';
 document.querySelectorAll('[data-w]').forEach(e=>e.className=(d.wind_on&&e.dataset.w==key)?'on':'');
 var m=document.getElementById('map');
 if(!d.anchor){document.getElementById('anchor').textContent='Anchor alarm off. Hold the button 3 s or tap Set anchor here.';m.innerHTML='';return}
 document.getElementById('anchor').innerHTML='<span class="big">'+f0(d.distance_ft)+'</span> ft from anchor, radius <span class="big">'+f0(d.radius)+'</span> ft';
 var s='<circle cx="110" cy="110" r="4" fill="#9ab"/>';
 if(d.lat!=null){var ft=364812,dx=(d.lon-d.anchor[1])*Math.cos(d.lat*Math.PI/180)*ft,dy=(d.lat-d.anchor[0])*ft,
  k=95/Math.max(d.radius,Math.hypot(dx,dy)*1.1);
  s='<circle cx="110" cy="110" r="'+d.radius*k+'" fill="none" stroke="#1565c0" stroke-width="2"/>'+s+
   '<circle cx="'+(110+dx*k)+'" cy="'+(110-dy*k)+'" r="7" fill="'+(d.distance_ft>d.radius?'#e53935':'#43a047')+'"/>'}
 m.innerHTML=s}).catch(e=>{var b=document.getElementById('banner');b.textContent='Lost connection to BoatWatch Pi';b.className='alarm'})}
load();setInterval(load,3000);
</script></body></html>"""


if __name__ == "__main__":
    main()
