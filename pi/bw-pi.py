#!/usr/bin/env python3
"""BoatWatch Pi: wind alarm, anchor alarm, 12 V buzzer, Silence button and dashboard.

Wind comes from the Ecowitt WS3900 (Customized server, Ecowitt protocol).
Position, course, speed and heading come from the boat's NMEA 2000 network
through a Waveshare 2-CH CAN HAT+ (its CAN_0 channel), which shows up as can0.
  Reads:
  PGN 129025  position (the GPS puck)
  PGN 129026  course and speed over ground
  PGN 127250  heading (the Simrad Precision-9), which turns the wind sensor's
              boat-relative direction into a true direction
  PGN 127258  magnetic variation (usually from the GPS)
  PGN 127251  rate of turn, and PGN 127257 pitch and roll (the Precision-9)
  Sends (so the chartplotter can show them; turn off with "Send to plotter"):
  PGN 130306  apparent wind speed and angle off the bow, every second
  PGN 130311  outside air temperature, humidity and pressure, every 2 seconds
  PGN 130314  barometric pressure (finer steps), every 2 seconds
  PGN 128777  rode out from the drum counter, every second (windlass status)
  It joins the network as a proper device: claims an address (PGN 60928),
  answers the plotter's questions about what it is (PGN 126996, 126464) and
  sends a heartbeat (PGN 126993). The WS3900 only reports every 16 seconds,
  so the wind it sends only changes that often. Never use it for an
  autopilot's wind steering mode.
Dashboard for the phone and tablets: http://192.168.50.1:8080/

Physical button: short press = silence, hold 3 s = set anchor here
(2 short chirps = anchor set, 4 chirps = no GPS fix yet).

Rode counter (optional): two M12 Hall-effect sensors side by side on the drum
winch, with 4 magnets on the drum's side plate, read through an optocoupler
board on GPIO5 and GPIO6. The order they trigger in says which way the drum
turns. Each pulse pays out a different length as the drum empties, so rode
out comes from a model of the drum and the rode wound on it (set below), the
same approach as Lone Star's own line counter. Optional calibration marks on
the rode fine-tune it, and "Rope length" corrects for stretch.

Shore alerts (optional): a Meshtastic radio on USB sends alarm messages to a
second Meshtastic radio you carry ashore. No internet needed.

Map tab and satellite imagery (optional): need bw-pi-map.html and bw-pi-imagery.py in the same
folder. Save areas on the Map tab while the Pi itself has internet; they show behind the anchor circle.

Forecasts tab (http://192.168.50.1:8080/forecast): needs bw-pi-forecast.html in the same
folder as this script. The page downloads forecasts in the phone or tablet's browser while
it has service and keeps them here, and scores the weather models against the wind log.

Route tab (optional): needs bw-pi-route.html in the same folder. Finds a route by water from the
depths downloaded on the Map tab (needs bw-pi-imagery.py), with the weather along it.

Battery (optional): a Victron Smart Battery Sense on the battery switch common
post. The Pi reads its Bluetooth "Instant Readout" broadcast, so no pairing and
no wiring to the Pi. Needs: pip install victron-ble, plus BATTERY_MAC and
BATTERY_KEY below (from VictronConnect: Product info > Instant readout details).
"""
import collections, glob, importlib.util, json, math, os, queue, socket, struct, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from gpiozero import Button, DigitalOutputDevice

# ---- Settings you can change ----
DEFAULT_RADIUS_FT = 300.0  # radius right after setting the anchor, until you tap Fit
FIT_MARGIN_FT = 25.0       # Fit radius = current distance from anchor + this
WIND_STALE_S = 120         # alarm if no weather data for this long (wind alarm on)
GPS_STALE_S = 60           # alarm if no GPS fix for this long (anchor alarm on)
HEADING_STALE_S = 10       # heading counts as lost after this long without a reading
TRUE_WIND_WINDOW_S = 16    # boat motion is averaged over this long before each WS3900 report
TURN_LIMIT_DEG = 25        # heading change in that window that marks true wind as approximate
TURN_RATE_LIMIT = 6        # degrees per second of turn that marks it approximate
ROLL_LIMIT_DEG = 20        # roll or pitch that marks it approximate
STOPPED_KT = 0.5           # below this boat speed, true wind = measured wind (at anchor)
LOG_DIR = os.path.expanduser("~/bw-pi/logs")   # one wind log file per day
PORT = 8080
RELAY_PIN = 26             # GPIO26, physical pin 37 (GPIO17 belongs to the CAN HAT)
BUTTON_PIN = 27            # GPIO27, physical pin 13
RODE_PIN_A = 5             # GPIO5, physical pin 29: the sensor a magnet reaches first when paying out
RODE_PIN_B = 6             # GPIO6, physical pin 31: the second sensor
RODE_MAGNETS = 4           # magnets on the drum side plate, evenly spaced
# The drum: Lone Star GX3, from its fit-up drawing (inches). Check with a tape if you can.
DRUM_CORE_IN = 0.98        # rope winds on the 25 mm stainless spool shaft
DRUM_WIDTH_IN = 10.1       # inside width between the side plates: 10.6 in outside (GX3 drawing) less two 6 mm plates
DRUM_FLANGE_IN = 11.8      # side plate diameter (300 mm)
# The rode, in the order it pays out (outermost on the drum first): name, feet, diameter in inches
RODE = [("chain", 30.0, 0.375),     # 3/8 chain
        ("nylon", 27.0, 0.375),     # 3/8 nylon
        ("spectra", 800.0, 0.197)]  # 5 mm Spectra
CHAIN_BULK = 2.6           # chain takes up about as much room as a rope this many times its size
ROPE_PACKING = 1.0         # 1.0 = rope stacks square on the drum; lower if it packs tighter
BOAT_LENGTH_FT = 25.0      # used by "Radius from rode"
AUTO_DROP_FT = 10.0        # with Auto drop on, the anchor is set here when this much rode is out
SETTINGS_FILE = os.path.expanduser("~/bw-pi/settings.json")

MPH_TO_KT = 0.868976
FT_PER_DEG = 364812.0      # feet per degree of latitude
GPS_COURSE_MIN_KT = 3.0    # boat speed needed to trim the heading from GPS course
CAN_PORT = "can0"          # the CAN HAT's CAN_0 channel
MAG_VARIATION = 16.0       # degrees, east positive; used only if no device on the network sends it
SOURCE_SWITCH_S = 5        # use another device's GPS or heading if the current one goes quiet this long
N2K_ADDRESS = 200          # preferred network address; moves to a free one if another device has it
SEND_STALE_S = 60          # stop sending wind or weather if the WS3900 hasn't reported for this long
VERSION = "bw-pi.py 22"
MESH_PORT = None           # Meshtastic radio's port; None = find the RAK radio automatically
MESH_REPEAT_MIN = 5        # repeat shore alerts this often while an alarm is still sounding
MESH_STATUS_MIN = 60       # "all OK" message to shore this often; 0 turns it off

# Forecasts tab
FC_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bw-pi-forecast.html")
MAP_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bw-pi-map.html")
ROUTE_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bw-pi-route.html")
ROUTE_FILE = os.path.expanduser("~/bw-pi/route.json")    # the Route tab's route, weather and summary
FC_FILE = os.path.expanduser("~/bw-pi/forecasts.json")   # what the Forecasts page downloaded
FC_SCORE_DAYS = 7          # days of wind log used to score the models
SENSOR_HEIGHT_M = 3.0      # WS3900 height above the water; forecasts are for 10 m
FC_MAX_BYTES = 8 * 1024 * 1024


def load_imagery():
    """Satellite imagery (bw-pi-imagery.py next to this script). Everything else works without it."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bw-pi-imagery.py")
    try:
        spec = importlib.util.spec_from_file_location("bw_pi_imagery", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as e:
        print("Running without satellite imagery:", e)
        return None


imagery = load_imagery()

# Victron Smart Battery Sense (optional). Leave BATTERY_MAC empty to skip it.
BATTERY_MAC = ""           # like "C1:23:45:67:89:AB", from VictronConnect
BATTERY_KEY = ""           # 32-character "Encryption data key", from VictronConnect
BATTERY_STALE_S = 300      # show "no reading" after this long without a broadcast
LOW_VOLTS = 0              # low battery alarm below this, like 12.0; 0 = no alarm
LOW_VOLTS_MIN = 3          # voltage must stay low this many minutes (ignores windlass/cranking dips)

# Saved settings: survive reboots and power cuts
settings = {"wind_on": True, "gust": 15.0, "sustained": 10.0,
            "anchor": None, "radius": DEFAULT_RADIUS_FT,
            "compass_offset": 0.0, "n2k_send": True,
            "rode_count": 0, "rode_cal": [], "rode_calibrating": False,
            "rode_reverse": False, "rode_auto_drop": True, "rode_extra_ft": 0.0}
# Live readings: not saved
state = {"wind_kt": None, "gust_kt": None, "wind_dir": None, "wind_time": 0.0,
         "lat": None, "lon": None, "gps_time": 0.0, "distance_ft": None,
         "track": None, "speed_kt": None,
         "raw_heading": None, "heading": None, "compass_time": 0.0,
         "true_wind_kt": None, "true_gust_kt": None, "true_wind_dir": None, "true_wind_note": None,
         "variation": None, "variation_from": None, "variation_time": 0.0,
         "n2k_up": False, "n2k_time": 0.0, "n2k_sources": {},
         "air_c": None, "humidity": None, "pressure_hpa": None,
         "n2k_addr": None, "n2k_sent_time": 0.0, "n2k_send_error": None,
         "volts": None, "batt_temp_c": None, "batt_time": 0.0, "batt_low_since": None,
         "rode_switches": {"A": False, "B": False}, "rode_path": [], "rode_edges": 0,
         "rode_time": 0.0, "rode_motion": 0,
         "rode_speed": 0.0, "rode_dirty": False,
         "alarms": [], "sounding": False}
silenced = set()
lock = threading.Lock()
alarm = None  # the relay, set up in main()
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


def compass_heading(raw_heading):
    """True heading from the network, plus any trim set from the dashboard."""
    return (raw_heading + settings["compass_offset"]) % 360


def update_heading():
    if state["raw_heading"] is None or time.monotonic() - state["compass_time"] > HEADING_STALE_S:
        state["heading"] = None
        return
    state["heading"] = compass_heading(state["raw_heading"])


# ---- Dynamic true wind ----
# Recent boat motion from NMEA 2000, kept for the last minute:
# (time, speed kt, course) from the GPS, (time, heading) and (time, turn rate deg/s, roll, pitch)
motion = {"sog": collections.deque(maxlen=2000), "hdg": collections.deque(maxlen=2000),
          "turn": collections.deque(maxlen=2000), "attitude": collections.deque(maxlen=2000)}


def circular_mean(angles):
    x = sum(math.sin(math.radians(a)) for a in angles)
    y = sum(math.cos(math.radians(a)) for a in angles)
    return math.degrees(math.atan2(x, y)) % 360


def angle_spread(angles, mean):
    return max(abs((a - mean + 180) % 360 - 180) for a in angles) * 2


def true_wind(app_kt, gust_kt, app_dir, heading, sog, cog):
    """Measured (apparent) wind plus the boat's own motion = true wind over the ground.
    app_dir is where the wind comes from, in degrees off the bow. Returns (speed, gust, from)."""
    frm = math.radians(heading + app_dir)
    ve, vn = sog * math.sin(math.radians(cog)), sog * math.cos(math.radians(cog))   # boat velocity

    def one(speed):
        e, n = -speed * math.sin(frm) + ve, -speed * math.cos(frm) + vn   # air moving, over the ground
        return math.hypot(e, n), math.degrees(math.atan2(-e, -n)) % 360

    speed, direction = one(app_kt)
    gust = one(gust_kt)[0] if gust_kt is not None else None
    return speed, gust, direction


def update_true_wind(now):
    """Work out true wind for the WS3900 report that just came in. Called with the lock held."""
    s = state
    s["true_wind_kt"] = s["true_gust_kt"] = s["true_wind_dir"] = s["true_wind_note"] = None
    if s["wind_kt"] is None or s["wind_dir"] is None:
        return
    start = now - TRUE_WIND_WINDOW_S
    hdgs = [h for t, h in motion["hdg"] if t >= start]
    if not hdgs:
        s["true_wind_note"] = "no heading"
        return
    heading = (circular_mean(hdgs) + settings["compass_offset"]) % 360
    notes = []
    # Boat velocity: vector average of GPS speed and course over the same window
    vel = [(v, c) for t, v, c in motion["sog"] if t >= start and v is not None and c is not None]
    if vel:
        ve = sum(v * math.sin(math.radians(c)) for v, c in vel) / len(vel)
        vn = sum(v * math.cos(math.radians(c)) for v, c in vel) / len(vel)
        sog, cog = math.hypot(ve, vn), math.degrees(math.atan2(ve, vn)) % 360
    elif now - s["gps_time"] < GPS_STALE_S:
        sog, cog = 0.0, 0.0   # position but no course/speed message: treat as stopped
    else:
        sog, cog = 0.0, 0.0
        notes.append("no GPS speed")
    if sog < STOPPED_KT:
        sog = 0.0
    else:
        if angle_spread(hdgs, heading) > TURN_LIMIT_DEG or any(
                abs(r) > TURN_RATE_LIMIT for t, r, _, _ in motion["turn"] if t >= start and r is not None):
            notes.append("turning")
    if any((r is not None and abs(r) > ROLL_LIMIT_DEG) or (p is not None and abs(p) > ROLL_LIMIT_DEG)
           for t, _, r, p in motion["attitude"] if t >= start):
        notes.append("rolling")
    speed, gust, direction = true_wind(s["wind_kt"], s["gust_kt"], s["wind_dir"], heading, sog, cog)
    s["true_wind_kt"], s["true_gust_kt"], s["true_wind_dir"] = speed, gust, direction
    s["true_wind_note"] = ", ".join(notes) or None
    s["true_wind_sog"], s["true_wind_cog"], s["true_wind_hdg"] = sog, cog, heading


LOG_FIELDS = ["time", "wind_kt", "gust_kt", "wind_dir_bow", "heading", "sog_kt", "cog",
              "true_wind_kt", "true_gust_kt", "true_wind_dir", "true_wind_note",
              "lat", "lon", "air_c", "humidity", "pressure_hpa", "rode_ft"]


def log_report():
    """Add this WS3900 report to today's wind log. Called with the lock held."""
    s = state
    row = [time.strftime("%Y-%m-%d %H:%M:%S"), s["wind_kt"], s["gust_kt"], s["wind_dir"],
           s.get("true_wind_hdg"), s.get("true_wind_sog"), s.get("true_wind_cog"),
           s["true_wind_kt"], s["true_gust_kt"], s["true_wind_dir"], s["true_wind_note"],
           s["lat"], s["lon"], s["air_c"], s["humidity"], s["pressure_hpa"], rode_feet()]
    cells = ["" if v is None else ("%.6f" % v if k in ("lat", "lon") else
             "%.1f" % v if isinstance(v, float) else str(v)) for k, v in zip(LOG_FIELDS, row)]
    path = os.path.join(LOG_DIR, "wind-%s.csv" % time.strftime("%Y-%m-%d"))
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a") as f:
            if new:
                f.write(",".join(LOG_FIELDS) + "\n")
            f.write(",".join(c.replace(",", ";") for c in cells) + "\n")
    except OSError as e:
        print("Can't write the wind log:", e)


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
            out.append(("nogps", "No GPS fix. Is the NMEA 2000 network on?"))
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


# ---- Rode counter ----
rode_table = []   # feet out after each pulse, from the drum model: rode_table[n] = feet at count n


def build_rode_table():
    """Unwind the modelled drum one pulse at a time, outermost rode first.
    The rode wound on the drum fills its cross-section (width x radius) layer by layer;
    each pulse pays out the angle between magnets times the radius of the outer layer."""
    global rode_table
    segs = [list(r) for r in RODE]
    segs[-1][1] += settings["rode_extra_ft"]          # stretch correction goes on the innermost rope
    area = lambda name, d: (CHAIN_BULK * d) ** 2 if name == "chain" else ROPE_PACKING * d * d
    pieces = [(feet * 12.0, area(name, d), d) for name, feet, d in segs if feet > 0]   # inches, in^2 per inch
    r0, width = DRUM_CORE_IN / 2, DRUM_WIDTH_IN
    filled = sum(length * a for length, a, _ in pieces)
    r2 = r0 * r0 + filled / (math.pi * width)           # outer radius squared, full drum
    full_in = 2 * math.sqrt(r2)
    state["rode_model_note"] = (
        "full drum works out to %.1f in across but the side plates are %.1f in: check the drum "
        "measurements near the top of bw-pi.py" % (full_in, DRUM_FLANGE_IN)) if full_in > DRUM_FLANGE_IN else None
    step = 2 * math.pi / RODE_MAGNETS / 20               # 20 small steps per pulse
    out, table, i, left = 0.0, [0.0], 0, pieces[0][0] if pieces else 0
    while i < len(pieces):
        for _ in range(20):
            if i >= len(pieces):
                break
            length, a, d = pieces[i]
            radius = max(math.sqrt(max(r2, r0 * r0)) - d / 2, r0)
            dl = min(radius * step, left)
            out += dl
            left -= dl
            r2 -= dl * a / (math.pi * width)
            if left <= 1e-6:
                i += 1
                left = pieces[i][0] if i < len(pieces) else 0
        table.append(out / 12.0)
    rode_table = table


def model_feet(count):
    if not rode_table:
        build_rode_table()
    if count <= 0:   # overcount: past full, at the first pulse's length
        return count * (rode_table[1] if len(rode_table) > 1 else 0.5)
    if count >= len(rode_table):
        return rode_table[-1]
    return rode_table[count]


def rode_feet(count=None):
    """Feet of rode out: the drum model, fine-tuned by any calibration marks.
    Negative means past full (overcount): the rode wound back on tighter than modelled."""
    count = settings["rode_count"] if count is None else count
    feet = model_feet(count)
    cal = sorted((c, f) for c, f in settings["rode_cal"] if c > 0 and model_feet(c) > 0)
    if not cal or count <= 0:
        return feet
    ratios = [(c, f / model_feet(c)) for c, f in cal]   # how far the model was off at each mark
    if count <= ratios[0][0]:
        ratio = ratios[0][1]
    elif count >= ratios[-1][0]:
        ratio = ratios[-1][1]
    else:
        for (c0, r0), (c1, r1) in zip(ratios, ratios[1:]):
            if count <= c1:
                ratio = r0 + (count - c0) * (r1 - r0) / (c1 - c0)
                break
    return feet * ratio


def on_rode(sensor, closed):
    """A rode sensor turned on or off. Called with the lock held.
    The two switches sit close enough that a magnet closes both at once in the middle of its pass,
    so a magnet going by while paying out reads A, A+B, B, then neither. A magnet that backs off
    before reaching B (A, then neither) doesn't count."""
    state["rode_switches"][sensor] = closed
    state["rode_edges"] += 1
    now_state = (state["rode_switches"]["A"], state["rode_switches"]["B"])
    path = state["rode_path"]
    if now_state == (False, False):
        if path == [(True, False), (True, True), (False, True)]:
            step = 1
        elif path == [(False, True), (True, True), (True, False)]:
            step = -1
        else:
            step = 0
        state["rode_path"] = []
        if step:
            if settings["rode_reverse"]:
                step = -step
            rode_step(step, time.monotonic())
        return
    if not path or path[-1] != now_state:
        if len(path) >= 2 and path[-2] == now_state:   # stepped back: undo the last state
            path.pop()
        else:
            path.append(now_state)
            del path[:-3]


def rode_step(step, now):
    before = rode_feet()
    settings["rode_count"] += step
    after = rode_feet()
    if state["rode_time"]:
        dt = now - state["rode_time"]
        if dt > 0:
            state["rode_speed"] = abs(after - before) / dt
    state["rode_time"], state["rode_motion"], state["rode_dirty"] = now, step, True
    if (step > 0 and settings["rode_auto_drop"] and not settings["anchor"] and not settings["rode_calibrating"]
            and before < AUTO_DROP_FT <= after):
        ok, msg = set_anchor_here()
        print("Auto drop:", msg)
        chirp(2 if ok else 4)


def rode_command(action, value):
    """Rode counter buttons. Called with the lock held."""
    if action == "rode_zero":
        over = rode_feet()
        settings["rode_count"] = 0
        msg = "Reset to full" + (" (it read %.0f ft)" % over if abs(over) >= 1 else "")
    elif action == "rode_extra":
        settings["rode_extra_ft"] += float(value)
        build_rode_table()
        msg = "Rope length now %.0f ft (stretch correction %+.0f ft)" % (
            RODE[-1][1] + settings["rode_extra_ft"], settings["rode_extra_ft"])
    elif action == "rode_cal_start":
        settings.update(rode_count=0, rode_cal=[], rode_calibrating=True)
        msg = "Calibrating from 0 ft. Pay out to each mark and tap Mark"
    elif action == "rode_mark":
        if not settings["rode_calibrating"]:
            return "Tap Calibrate rode first"
        feet, count = float(value), settings["rode_count"]
        if count <= 0:
            return "No drum turns counted yet. Pay out some rode first"
        cal = [p for p in settings["rode_cal"] if p[0] != count and p[1] != feet]
        cal.append([count, feet])
        settings["rode_cal"] = sorted(cal)
        msg = "Mark %.0f ft saved (%d marks)" % (feet, len(cal))
    elif action == "rode_cal_done":
        if not settings["rode_cal"]:
            return "Mark at least one point first"
        settings["rode_calibrating"] = False
        msg = "Rode calibrated with %d marks" % len(settings["rode_cal"])
    elif action == "rode_reverse":
        settings["rode_reverse"] = not settings["rode_reverse"]
        msg = "Rode count direction reversed"
    elif action == "rode_auto":
        settings["rode_auto_drop"] = not settings["rode_auto_drop"]
        msg = "Auto drop %s" % ("on" if settings["rode_auto_drop"] else "off")
    else:
        return "Unknown command"
    save_settings()
    state["rode_dirty"] = False
    return msg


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
    if action.startswith("rode"):
        return rode_command(action, value)
    if action == "n2k_send":
        settings["n2k_send"] = not settings["n2k_send"]
        save_settings()
        return "Sending wind and weather to the plotter: %s" % ("on" if settings["n2k_send"] else "off")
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
    elif action == "radius_rode":
        if not state["rode_time"] and not settings["rode_count"]:
            return "No rode counted. Is the rode counter connected?"
        settings["radius"] = round(rode_feet() + BOAT_LENGTH_FT + FIT_MARGIN_FT)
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
    """Heading trim from the dashboard. Called with the lock held."""
    if action == "compass_clear":
        settings["compass_offset"] = 0.0
        msg = "Heading trim cleared"
        save_settings()
        update_heading()
        return msg
    if state["raw_heading"] is None or time.monotonic() - state["compass_time"] > HEADING_STALE_S:
        return "No heading from the NMEA 2000 network. Run System check"
    else:
        if action == "compass_gps":
            if state["speed_kt"] is None or state["speed_kt"] < GPS_COURSE_MIN_KT or state["track"] is None:
                return "Go at least %.0f kt in a straight line first" % GPS_COURSE_MIN_KT
            true_heading = state["track"]
        else:  # compass_set: heading typed in by hand
            true_heading = float(value) % 360
        settings["compass_offset"] = 0.0
        trim = (true_heading - compass_heading(state["raw_heading"]) + 180) % 360 - 180
        settings["compass_offset"] = trim
        msg = "Heading set to %.0f° (trim %+.0f°)" % (true_heading, trim)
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
        compass_age = now - state["compass_time"]
        n2k_up, n2k_age, n2k_seen = state["n2k_up"], now - state["n2k_time"], state["n2k_time"] > 0
        sources = dict(state["n2k_sources"])
        variation, var_from = state["variation"], state["variation_from"]
        addr, sent_age, send_err = state["n2k_addr"], now - state["n2k_sent_time"], state["n2k_send_error"]
        sent_ever = state["n2k_sent_time"] > 0
        batt_age, batt_seen = now - state["batt_time"], state["batt_time"] > 0
    if not n2k_up:
        n2k_words = "CAN HAT not found. Check the config.txt lines (build guide step C4)"
    elif not n2k_seen:
        n2k_words = "adapter OK, no data. Network powered? CAN-H and CAN-L the right way round?"
    else:
        n2k_words = "data %.0f s ago" % n2k_age
    if "gps" in sources:
        gps_words = "device %d, last fix %.0f s ago" % (sources["gps"], gps_age)
    else:
        gps_words = "no position on the network since start"
    if "heading" in sources and compass_age < HEADING_STALE_S:
        hdg_words = "device %d, variation %s" % (sources["heading"], var_words(variation, var_from))
    else:
        hdg_words = "no heading on the network (optional)"
    if not BATTERY_MAC:
        batt_words = "not set up (optional)"
    elif not batt_seen:
        batt_words = "nothing heard since start. Switch on? MAC and key right?"
    else:
        batt_words = "last reading %.0f s ago" % batt_age
    return [
        ["Weather station", wind_age < WIND_STALE_S, "last report %.0f s ago" % wind_age],
        ["NMEA 2000", n2k_up and n2k_seen and n2k_age < 10, n2k_words],
        ["GPS", "gps" in sources and gps_age < GPS_STALE_S, gps_words],
        ["Heading", compass_age < HEADING_STALE_S, hdg_words],
        ["Rode counter", not settings["rode_calibrating"],
         "%.0f ft out; sensors A %s, B %s; %d changes seen; %s" % (
             rode_feet(), "on" if state["rode_switches"]["A"] else "off",
             "on" if state["rode_switches"]["B"] else "off", state["rode_edges"],
             ("calibrating, %d marks so far" % len(settings["rode_cal"])) if settings["rode_calibrating"] else
             ("fine-tuned with %d marks" % len(settings["rode_cal"])) if settings["rode_cal"] else
             "drum model only") + ("; " + state["rode_model_note"] if state.get("rode_model_note") else "")],
        ["Sending to plotter", (not settings["n2k_send"]) or (sent_ever and sent_age < 10 and not send_err),
         send_words(addr, sent_ever, sent_age, send_err, n2k_seen)],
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
        d["rode_ft"] = rode_feet()
        d["rode_extra_ft"] = settings["rode_extra_ft"]
        d["rode_cal_n"] = len(settings["rode_cal"])
        d["rode_moving"] = state["rode_motion"] if now - state["rode_time"] < 3 else 0
    return d



# ---- Forecasts tab: keep what the page downloaded, and hourly readings for scoring models
def fc_save(body, file=FC_FILE):
    if len(body) > FC_MAX_BYTES:
        return "Too much forecast data to keep (%d KB). Remove some points and try again." % (len(body) // 1024)
    try:
        if not isinstance(json.loads(body), dict):
            raise ValueError
    except ValueError:
        return "Forecast data was damaged on the way, not saved. Try again."
    os.makedirs(os.path.dirname(file), exist_ok=True)
    with open(file + ".tmp", "wb") as f:
        f.write(body)
    os.replace(file + ".tmp", file)
    return "Saved"


def fc_data(file=FC_FILE):
    try:
        with open(file, "rb") as f:
            return f.read()
    except OSError:
        return b"{}"


def height_factor(h):
    """Wind at 10 m from wind at h m over open water (log wind profile, roughness 0.2 mm)."""
    return math.log(10 / 0.0002) / math.log(max(h, 0.1) / 0.0002)


def fc_obs(days=None):
    """Hourly wind from the wind log: mean wind, top gust, mean direction, scaled to 10 m.
    Readings marked approximate (turning, rolling) or with no position are left out."""
    days = days or FC_SCORE_DAYS
    cutoff = time.time() - days * 86400
    k = height_factor(SENSOR_HEIGHT_M)
    hours, skipped = {}, 0
    for p in sorted(glob.glob(os.path.join(LOG_DIR, "wind-*.csv"))):
        if os.path.getmtime(p) < cutoff:
            continue
        try:
            with open(p) as f:
                head = f.readline().strip().split(",")
                for line in f:
                    r = dict(zip(head, line.rstrip("\n").split(",")))
                    try:
                        t = time.mktime(time.strptime(r["time"], "%Y-%m-%d %H:%M:%S"))
                    except (KeyError, ValueError):
                        continue
                    if t < cutoff or r.get("true_wind_note"):
                        continue
                    def num(key):
                        try:
                            return float(r.get(key) or "x")
                        except ValueError:
                            return None
                    kt, g, d = num("true_wind_kt"), num("true_gust_kt"), num("true_wind_dir")
                    if kt is None:
                        kt, g = num("wind_kt"), num("gust_kt")
                    la, lo = num("lat"), num("lon")
                    if kt is None or la is None or lo is None:
                        skipped += 1
                        continue
                    hours.setdefault(int(t // 3600 * 3600), []).append((la, lo, kt, g, d))
        except OSError:
            pass
    out = []
    for h in sorted(hours):
        s = hours[h]
        if len(s) < 10:
            continue
        gs = [x[3] for x in s if x[3] is not None]
        ds = [(x[2], x[4]) for x in s if x[4] is not None and x[2] > 0]
        d = None
        if ds:
            sx = sum(w * math.sin(math.radians(a)) for w, a in ds)
            cy = sum(w * math.cos(math.radians(a)) for w, a in ds)
            d = round(math.degrees(math.atan2(sx, cy)) % 360) if (sx or cy) else None
        out.append([h, round(sum(x[0] for x in s) / len(s), 4), round(sum(x[1] for x in s) / len(s), 4),
                    round(sum(x[2] for x in s) / len(s) * k, 1), round(max(gs) * k, 1) if gs else None, d, len(s)])
    with lock:
        here = {"lat": state["lat"], "lon": state["lon"]} if state["lat"] is not None else None
    return {"hours": out, "days": days, "height_m": SENSOR_HEIGHT_M, "factor": round(k, 3),
            "skipped_house": 0, "skipped_no_position": skipped, "here": here, "device": "pi"}


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, ctype="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path in ("/fc/save", "/rt/save"):  # the Forecasts or Route page keeping what it downloaded
            try:
                msg = fc_save(raw, ROUTE_FILE if self.path == "/rt/save" else FC_FILE)
            except OSError as e:
                msg = "Could not save: %s" % e
            self.reply(json.dumps({"msg": msg}).encode())
            return
        if self.path.startswith("/img/cmd"):
            self.reply(json.dumps(imagery.web_post(raw) if imagery else {"msg": "bw-pi-imagery.py is missing"}).encode())
            return
        body = raw.decode(errors="ignore")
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
                state["air_c"] = (float(f["tempf"]) - 32) * 5 / 9 if "tempf" in f else None
                state["humidity"] = float(f["humidity"]) if "humidity" in f else None
                baro = f.get("baromrelin", f.get("baromabsin"))
                state["pressure_hpa"] = float(baro) * 33.8639 if baro else None
                update_heading()
                update_true_wind(state["wind_time"])
                log_report()
            except (KeyError, ValueError):
                pass
        self.reply(b"")

    def do_GET(self):
        if self.path.startswith("/img/"):   # saved satellite imagery
            code, body, ctype, cache = imagery.web_get(self.path) if imagery else (404, b"", "text/plain", "no-store")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/imagery.js":
            self.reply((imagery.PAGE_JS if imagery else "").encode(), "text/javascript; charset=utf-8")
            return
        if self.path.startswith("/json"):
            self.reply(json.dumps(status()).encode())
        elif self.path.startswith("/check"):
            self.reply(json.dumps(system_check()).encode())
        elif self.path.startswith("/forecast") or self.path in ("/map", "/route"):
            page = {"/map": MAP_PAGE, "/route": ROUTE_PAGE}.get(self.path, FC_PAGE)
            try:
                with open(page, "rb") as f:
                    self.reply(f.read(), "text/html; charset=utf-8")
            except OSError:
                self.reply(b"This page is missing. Download " + os.path.basename(page).encode() + b" into the same folder as bw-pi.py "
                           b"(build guide step D1).", "text/plain; charset=utf-8")
        elif self.path == "/rt/data":
            self.reply(fc_data(ROUTE_FILE))
        elif self.path.startswith("/fc/data"):
            self.reply(fc_data())
        elif self.path.startswith("/fc/obs"):
            q = parse_qs(self.path.partition("?")[2])
            try:
                days = int(q["days"][0])
            except (KeyError, ValueError):
                days = None
            self.reply(json.dumps(fc_obs(days), separators=(",", ":")).encode())
        else:
            self.reply(PAGE.encode(), "text/html")

    def log_message(self, *args):  # keep the log quiet
        pass


def send_words(addr, sent_ever, sent_age, send_err, n2k_seen=True):
    if not settings["n2k_send"]:
        return "off"
    if send_err and not n2k_seen:
        return "no network to send to"
    if send_err:
        return "can't send: %s. Is ListenOnly still in the can0 setup (step C4)?" % send_err
    if addr is None:
        return "waiting for the adapter"
    if not sent_ever:
        return "address %d, waiting for the WS3900" % addr
    return "address %d, last sent %.0f s ago" % (addr, sent_age)


def var_words(variation, var_from):
    if variation is None:
        return "unknown"
    return "%.1f° %s (%s)" % (abs(variation), "E" if variation >= 0 else "W", var_from)


# ---- NMEA 2000 ----
PGN_POSITION, PGN_COG_SOG, PGN_HEADING, PGN_VARIATION = 129025, 129026, 127250, 127258
PGN_TURN_RATE, PGN_ATTITUDE = 127251, 127257
RAD = 0.0001 * 180 / math.pi   # NMEA 2000 angles are in units of 0.0001 radian


def frame_pgn(can_id):
    """Split a 29-bit NMEA 2000 CAN id into (pgn, source address)."""
    can_id &= 0x1FFFFFFF
    pf = (can_id >> 16) & 0xFF
    ps = (can_id >> 8) & 0xFF
    dp = (can_id >> 24) & 0x3
    pgn = (dp << 16) | (pf << 8) | (ps if pf >= 240 else 0)
    return pgn, can_id & 0xFF


def u16(data, i):
    v = struct.unpack_from("<H", data, i)[0]
    return None if v >= 0xFFFD else v   # 0xFFFF = not available, 0xFFFE/0xFFFD = error/reserved


def s16(data, i):
    v = struct.unpack_from("<h", data, i)[0]
    return None if v >= 0x7FFD else v


def s32(data, i):
    v = struct.unpack_from("<i", data, i)[0]
    return None if v >= 0x7FFFFFFD else v


def decode(pgn, data):
    """Turn one single-frame message into a dict of readings, or None."""
    if len(data) < 8:
        return None
    if pgn == PGN_POSITION:
        lat, lon = s32(data, 0), s32(data, 4)
        if lat is None or lon is None or (lat == 0 and lon == 0):
            return None
        return {"lat": lat * 1e-7, "lon": lon * 1e-7}
    if pgn == PGN_COG_SOG:
        cog, sog = u16(data, 2), u16(data, 4)
        return {"cog": None if cog is None else cog * RAD,
                "cog_magnetic": (data[1] & 0x03) == 1,
                "sog_kt": None if sog is None else sog * 0.01 * 1.943844}
    if pgn == PGN_HEADING:
        hdg = u16(data, 1)
        if hdg is None:
            return None
        dev, var = s16(data, 3), s16(data, 5)
        return {"heading": hdg * RAD, "magnetic": (data[7] & 0x03) == 1,
                "deviation": None if dev is None else dev * RAD,
                "variation": None if var is None else var * RAD}
    if pgn == PGN_TURN_RATE:
        rate = struct.unpack_from("<i", data, 1)[0]
        if rate >= 0x7FFFFFFD:
            return None
        return {"turn": math.degrees(rate * 3.125e-08)}   # degrees per second
    if pgn == PGN_ATTITUDE:
        pitch, roll = s16(data, 3), s16(data, 5)
        if pitch is None and roll is None:
            return None
        return {"pitch": None if pitch is None else pitch * RAD, "roll": None if roll is None else roll * RAD}
    if pgn == PGN_VARIATION:
        var = s16(data, 4)
        return None if var is None else {"variation": var * RAD}
    return None


def take_source(kind, src, now):
    """Stick with one device per reading, switching only if it goes quiet."""
    sources, times = state["n2k_sources"], state.setdefault("n2k_source_times", {})
    if kind in sources and sources[kind] != src and now - times.get(kind, 0) < SOURCE_SWITCH_S:
        return False
    sources[kind], times[kind] = src, now
    return True


def current_variation(now):
    """Variation sent on the network in the last 10 minutes, else the setting."""
    if state["variation"] is not None and now - state["variation_time"] < 600:
        return state["variation"]
    state["variation"], state["variation_from"] = MAG_VARIATION, "setting"
    return MAG_VARIATION


def handle(pgn, src, data):
    """Apply one NMEA 2000 message. Called with the lock held."""
    r = decode(pgn, data)
    if r is None:
        return
    now = time.monotonic()
    if pgn == PGN_POSITION and take_source("gps", src, now):
        state["lat"], state["lon"] = r["lat"], r["lon"]
        state["gps_time"] = now
        update_distance()
    elif pgn == PGN_COG_SOG and take_source("gps_cog", src, now):
        cog = r["cog"]
        if cog is not None and r["cog_magnetic"]:
            cog = (cog + current_variation(now)) % 360
        state["track"], state["speed_kt"] = cog, r["sog_kt"]
        motion["sog"].append((now, r["sog_kt"], cog))
    elif pgn == PGN_TURN_RATE and state["n2k_sources"].get("heading", src) == src:
        motion["turn"].append((now, r["turn"], None, None))
    elif pgn == PGN_ATTITUDE and state["n2k_sources"].get("heading", src) == src:
        motion["attitude"].append((now, None, r["roll"], r["pitch"]))
    elif pgn == PGN_VARIATION:
        state["variation"], state["variation_from"] = r["variation"], "device %d" % src
        state["variation_time"] = now
    elif pgn == PGN_HEADING and take_source("heading", src, now):
        hdg = r["heading"]
        if r["magnetic"]:
            if r["variation"] is not None:
                state["variation"], state["variation_from"] = r["variation"], "device %d" % src
                state["variation_time"] = now
            hdg += (r["deviation"] or 0) + current_variation(now)
        state["raw_heading"] = hdg % 360
        state["compass_time"] = now
        motion["hdg"].append((now, state["raw_heading"]))
        update_heading()


# ---- Sending onto NMEA 2000 ----
PGN_ISO_ACK, PGN_ISO_REQUEST, PGN_ADDRESS_CLAIM = 59392, 59904, 60928
PGN_PGN_LIST, PGN_HEARTBEAT, PGN_PRODUCT_INFO = 126464, 126993, 126996
PGN_WIND, PGN_ENVIRONMENT, PGN_PRESSURE, PGN_WINDLASS = 130306, 130311, 130314, 128777
SENT_PGNS = [PGN_ISO_ACK, PGN_ADDRESS_CLAIM, PGN_PGN_LIST, PGN_HEARTBEAT, PGN_PRODUCT_INFO,
             PGN_WIND, PGN_ENVIRONMENT, PGN_PRESSURE, PGN_WINDLASS]
READ_PGNS = [PGN_ISO_REQUEST, PGN_ADDRESS_CLAIM, PGN_POSITION, PGN_COG_SOG, PGN_HEADING, PGN_VARIATION,
             PGN_TURN_RATE, PGN_ATTITUDE]
can_sock = None      # the open CAN socket, shared with the sender
claim_time = 0.0     # when the address was last claimed
fast_seq = 0         # sequence number for multi-frame messages


def unique_number():
    """A number that stays the same on this Pi, for the device's NMEA 2000 name."""
    try:
        with open("/etc/machine-id") as f:
            return int(f.read().strip()[:8], 16) & 0x1FFFFF
    except (OSError, ValueError):
        return 0x0B0A7


def device_name():
    """64-bit NMEA 2000 NAME: a weather device (class 85, function 130), marine, self-addressing."""
    return (unique_number()            # bits 0-20  unique number
            | 2046 << 21               # bits 21-31 manufacturer code (unregistered / open source)
            | 0 << 32                  # bits 32-39 device instance
            | 130 << 40                # bits 40-47 device function: atmospheric
            | 85 << 49                 # bits 49-55 device class: external environment
            | 0 << 56                  # bits 56-59 system instance
            | 4 << 60                  # bits 60-62 industry group: marine
            | 1 << 63)                 # bit 63     can pick its own address


NAME = device_name()


def make_id(pgn, src, priority=6, dest=255):
    """29-bit CAN id for a message from src. dest is used only by addressed messages."""
    pf = (pgn >> 8) & 0xFF
    if pf < 240:
        pgn = (pgn & 0x3FF00) | dest
    return (priority << 26) | (pgn << 8) | src | 0x80000000   # top bit = extended id


def raw_send(can_id, data):
    """Put one frame on the network. Never raises: a full queue or a listen-only adapter is noted."""
    sock = can_sock
    if sock is None:
        return False
    try:
        sock.send(struct.pack("=IB3x8s", can_id, len(data), bytes(data).ljust(8, b"\xff")),
                  socket.MSG_DONTWAIT)   # never wait: a stuck network mustn't hold up the alarms
        state["n2k_send_error"] = None
        return True
    except OSError as e:
        state["n2k_send_error"] = e.strerror or str(e)
        return False


def send(pgn, data, priority=6, dest=255):
    """Send a message from our address. Called with the lock held."""
    if state["n2k_addr"] is None:
        return False
    return raw_send(make_id(pgn, state["n2k_addr"], priority, dest), data)


def send_fast(pgn, data, priority=6, dest=255):
    """Send a message longer than 8 bytes as an NMEA 2000 fast packet."""
    global fast_seq
    fast_seq = (fast_seq + 1) & 7
    head = fast_seq << 5
    frames = [bytes([head, len(data)]) + data[:6]]
    rest, n = data[6:], 1
    while rest:
        frames.append(bytes([head | n]) + rest[:7])
        rest, n = rest[7:], n + 1
    for fr in frames:
        send(pgn, fr, priority, dest)


def claim_address():
    """Announce our name and address. Called with the lock held."""
    global claim_time
    if state["n2k_addr"] is None:
        state["n2k_addr"] = N2K_ADDRESS
    raw_send(make_id(PGN_ADDRESS_CLAIM, state["n2k_addr"]), NAME.to_bytes(8, "little"))
    claim_time = time.monotonic()


def on_address_claim(src, data):
    """Another device claimed an address. Lower name wins; the loser moves. Lock held."""
    mine = state["n2k_addr"]
    if mine is None or src != mine or len(data) < 8:
        return
    theirs = int.from_bytes(data[:8], "little")
    if theirs == NAME:
        return
    if theirs < NAME:   # they win: move to the next address
        state["n2k_addr"] = mine + 1 if mine < 251 else 128
        print("NMEA 2000 address %d taken, moving to %d" % (mine, state["n2k_addr"]))
    claim_address()


def text32(s):
    return s.encode("ascii", "replace")[:32].ljust(32, b" ")


def product_info():
    return (struct.pack("<HH", 2100, 2046) + text32("BoatWatch Pi") + text32(VERSION)
            + text32("WS3900 wind, 16 s updates") + text32(str(unique_number())) + bytes([0, 0]))


def pgn_list(code, pgns):
    return bytes([code]) + b"".join(p.to_bytes(3, "little") for p in pgns)


def on_request(src, dest, data):
    """Answer the plotter's questions about us. Lock held."""
    if state["n2k_addr"] is None or dest not in (255, state["n2k_addr"]) or len(data) < 3:
        return
    asked = int.from_bytes(data[:3], "little")
    if asked == PGN_ADDRESS_CLAIM:
        claim_address()
    elif asked == PGN_PRODUCT_INFO:
        send_fast(PGN_PRODUCT_INFO, product_info(), dest=src)
    elif asked == PGN_PGN_LIST:
        send_fast(PGN_PGN_LIST, pgn_list(0, SENT_PGNS), dest=src)
        send_fast(PGN_PGN_LIST, pgn_list(1, READ_PGNS), dest=src)
    elif dest != 255:   # asked us directly for something we don't send: say no
        send(PGN_ISO_ACK, bytes([1, 0xFF, 0xFF, 0xFF, 0xFF]) + asked.to_bytes(3, "little"), dest=src)


def wind_message(sid, wind_kt, wind_dir):
    """PGN 130306: apparent wind, speed in 0.01 m/s, angle off the bow in 0.0001 rad."""
    speed = round(wind_kt / 1.943844 * 100)
    angle = round(math.radians(wind_dir % 360) * 10000)
    return struct.pack("<BHHBH", sid, min(speed, 0xFFFC), min(angle, 62831), 0xF8 | 2, 0xFFFF)


def environment_message(sid, air_c, humidity, pressure_hpa):
    """PGN 130311: outside temperature (0.01 K), humidity (0.004 %), pressure (1 hPa)."""
    temp = 0xFFFF if air_c is None else round((air_c + 273.15) * 100)
    hum = 0x7FFF if humidity is None else round(humidity / 0.004)
    pres = 0xFFFF if pressure_hpa is None else round(pressure_hpa)
    return struct.pack("<BBHhH", sid, 1 | (1 << 6), temp, hum, pres)


def pressure_message(sid, pressure_hpa):
    """PGN 130314: atmospheric pressure in 0.1 Pa."""
    return struct.pack("<BBBiB", sid, 0, 0, round(pressure_hpa * 1000), 0xFF)


def windlass_message(sid, rode_ft, motion, speed_ftps):
    """PGN 128777 Anchor Windlass Operating Status: rode out in 0.1 m, line speed in 0.01 m/s.
    Motion: 0 stopped, 1 paying out, 2 coming in. Docked when no rode is out."""
    moving = {1: 1, -1: 2}.get(motion, 0)
    rode = min(round(rode_ft * 0.3048 * 10), 0xFFFC)
    speed = min(round(speed_ftps * 0.3048 * 100), 0xFFFC) if moving else 0
    docked = 1 if rode == 0 else 0
    return struct.pack("<BBBHHB", sid, 0, moving | (3 << 2) | 0xF0, rode, speed, docked)   # no events flagged


def n2k_send_loop():
    """Send wind every second and weather every 2 seconds while the adapter is up."""
    sid, tick, beat = 0, 0, 0
    while True:
        time.sleep(1)
        with lock:
            now = time.monotonic()
            if can_sock is None or state["n2k_addr"] is None or now - claim_time < 0.25:
                continue
            tick += 1
            if tick % 60 == 1:   # heartbeat every minute
                send(PGN_HEARTBEAT, struct.pack("<HBB", 60000, beat, 0xC0) + b"\xff" * 4, priority=7)
                beat = (beat + 1) % 253
            if not settings["n2k_send"]:
                continue
            sid = (sid + 1) % 253
            if state["rode_time"] or settings["rode_count"] or settings["rode_cal"]:   # a counter is fitted
                motion = state["rode_motion"] if now - state["rode_time"] < 3 else 0
                send(PGN_WINDLASS, windlass_message(sid, rode_feet(), motion, state["rode_speed"]), priority=3)
            if now - state["wind_time"] > SEND_STALE_S or state["wind_kt"] is None:
                continue
            if send(PGN_WIND, wind_message(sid, state["wind_kt"], state["wind_dir"] or 0), priority=2):
                state["n2k_sent_time"] = now
            if tick % 2 == 0 and (state["air_c"] is not None or state["pressure_hpa"] is not None):
                send(PGN_ENVIRONMENT, environment_message(sid, state["air_c"], state["humidity"],
                                                         state["pressure_hpa"]), priority=5)
                if state["pressure_hpa"] is not None:
                    send(PGN_PRESSURE, pressure_message(sid, state["pressure_hpa"]), priority=5)


def n2k_loop():
    """Listen to the NMEA 2000 network on can0. Keeps retrying if the adapter is missing."""
    frame = struct.Struct("=IB3x8s")   # Linux SocketCAN frame: id, length, data
    warned = False
    while True:
        try:
            sock = socket.socket(socket.PF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
            sock.bind((CAN_PORT,))
            sock.settimeout(5)
            global can_sock
            with lock:
                state["n2k_up"] = True
                can_sock = sock
                claim_address()
            print("NMEA 2000 adapter connected on", CAN_PORT)
            warned = False
            while True:
                try:
                    raw = sock.recv(16)
                except socket.timeout:
                    continue
                can_id, length, data = frame.unpack(raw)
                if not can_id & 0x80000000:   # NMEA 2000 uses extended (29-bit) ids only
                    continue
                pgn, src = frame_pgn(can_id)
                dest = (can_id >> 8) & 0xFF
                with lock:
                    state["n2k_time"] = time.monotonic()
                    if pgn == PGN_ADDRESS_CLAIM:
                        on_address_claim(src, data[:length])
                    elif pgn == PGN_ISO_REQUEST:
                        on_request(src, dest, data[:length])
                    else:
                        handle(pgn, src, data[:length])
        except OSError as e:
            with lock:
                state["n2k_up"] = False
                can_sock = None
            if not warned:
                print("NMEA 2000 adapter not available, retrying every 10 s:", e)
                warned = True
            time.sleep(10)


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

    def rode(sensor, closed):
        def edge():
            with lock:
                on_rode(sensor, closed)
        return edge

    rode_a = Button(RODE_PIN_A, pull_up=True, bounce_time=0.005)
    rode_b = Button(RODE_PIN_B, pull_up=True, bounce_time=0.005)
    rode_a.when_pressed, rode_a.when_released = rode("A", True), rode("A", False)
    rode_b.when_pressed, rode_b.when_released = rode("B", True), rode("B", False)
    threading.Thread(target=n2k_loop, daemon=True).start()
    threading.Thread(target=n2k_send_loop, daemon=True).start()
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
            update_heading()  # drops the heading once it goes stale
            if state["rode_dirty"] and now - state["rode_time"] > 5:   # save the count once the drum stops
                save_settings()
                state["rode_dirty"] = False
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
#tabs a{flex:1;text-align:center;padding:12px 4px;border-radius:10px 10px 0 0;background:#1a1a1a;color:#9ab;font-weight:bold;text-decoration:none}#tabs a.on{background:#222;color:#eee;border-top:3px solid #1565c0}
#mapwrap{position:relative;width:min(100%,360px);aspect-ratio:1;margin:8px auto}#mapwrap svg{position:absolute;inset:0;width:100%;height:100%;margin:0}
#sat{position:absolute;inset:0;overflow:hidden;border-radius:10px;filter:brightness(1.5)}#sat img{position:absolute;max-width:none}
table{width:100%;border-collapse:collapse}td{padding:6px;border-bottom:1px solid #333}
</style></head><body>
<div id="tabs" style="display:flex;gap:4px;margin:-4px 0 10px"><a href="/">BoatWatch Pi</a><a href="/forecast">Forecasts</a><a href="/route">Route</a><a href="/map">Map</a><a href="/setup" aria-label="Setup and tools" style="flex:0 0 46px">&#9776;</a></div>
<div id="banner">Connecting...</div>
<button id="silence" onclick="cmd('silence')">SILENCE</button>
<div id="msg"></div>
<div id="mainpart">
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
<div id="mapwrap"><div id="sat"></div><svg id="map" width="220" height="220" viewBox="0 0 220 220"></svg></div>
<div class="dim" id="satnote" style="font-size:12px;text-align:center"></div>
<div class="dim" id="chartnote" style="font-size:12px;text-align:center"></div>
<div class="row" style="margin-bottom:8px"><button id="chartbtn" style="display:none" onclick="chartOn=!chartOn;try{localStorage.setItem('bwChart',chartOn?'1':'0')}catch(e){}load()">Depths and rocks</button><button id="satbtn" style="display:none" onclick="satOn=!satOn;try{localStorage.setItem('bwSat',satOn?'1':'0')}catch(e){}load()">Imagery</button></div>
<div class="row">
 <button onclick="cmd('anchor_set')">Set anchor here</button>
 <button onclick="cmd('radius_fit')">Fit radius</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="cmd('radius_add','-5')">&minus;5 ft</button>
 <button onclick="cmd('radius_add','5')">+5 ft</button>
 <button onclick="ask('radius_set','Radius in feet')">Set radius</button>
 <button class="stop" onclick="if(confirm('Turn off the anchor alarm?'))cmd('anchor_stop')">Anchor off</button>
</div>
<h2>Rode</h2>
<div><span class="big" id="rode">--</span> ft out <span class="dim" id="rodeinfo"></span></div>
<div class="row" style="margin-top:8px">
 <button onclick="cmd('radius_rode')">Radius from rode</button>
 <button onclick="if(confirm('Is the anchor fully up? This sets rode out to 0.'))cmd('rode_zero')">Reset to full</button>
</div>
<div id="battbox" style="display:none">
<h2>Battery</h2>
<div><span class="big" id="volts">--</span> V <span class="dim">at the battery switch</span></div>
<div class="dim" id="battinfo"></div>
</div>
<h2>Heading</h2>
<div><span class="big" id="hdg">--</span>&deg; true <span class="dim" id="acc"></span></div>
<div class="row" style="margin-top:8px">
 <button onclick="cmd('compass_gps')">Trim from GPS course</button>
 <button onclick="ask('compass_set','Boat heading in degrees true')">Enter heading</button>
 <button onclick="if(confirm('Clear the heading trim?'))cmd('compass_clear')">Clear trim</button>
</div>
</div><div id="setuppart">
<h2>Setup and tools</h2>
<div class="row">
 <button onclick="cmd('test')">Test alarm</button>
 <button onclick="check()">System check</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="cmd('mesh_test')">Test shore radio</button>
 <button id="n2ksend" onclick="cmd('n2k_send')">Send to plotter</button>
</div><div class="row" style="margin-top:8px">
 <button onclick="if(confirm('Anchor fully up? This starts a new rode calibration.'))cmd('rode_cal_start')">Calibrate rode</button>
 <button onclick="ask('rode_mark','Feet of rode out at this mark, like 30')">Mark</button>
 <button onclick="cmd('rode_cal_done')">Done calibrating</button>
</div><div class="row" style="margin-top:8px">
 <button id="rodeauto" onclick="cmd('rode_auto')">Auto drop</button>
 <button onclick="if(confirm('Reverse which way the rode counts?'))cmd('rode_reverse')">Reverse rode count</button>
 <button onclick="ask('rode_extra','Feet to add to the rope length for stretch, like 10 (or -5 to take off)')">Rope length</button>
</div>
<table id="check"></table>
</div>
<script>
var onSetup=location.pathname.indexOf('/setup')==0;
document.getElementById(onSetup?'mainpart':'setuppart').style.display='none';
document.querySelector('#tabs a[href="'+(onSetup?'/setup':'/')+'"]').className='on';
</script>
<script src="/imagery.js"></script>
<script>
var satOn=true;try{satOn=localStorage.getItem('bwSat')!='0'}catch(e){}
function sat(lat,lon,ftpx){ // ftpx: feet per screen pixel, anchor in the middle
 if(!window.BWImagery)return;
 var have=lat!=null&&BWImagery.covers(lat,lon),on=have&&satOn,b=document.getElementById('satbtn'),w=document.getElementById('mapwrap').clientWidth;
 b.style.display=have?'':'none';b.className=on?'on':'';
 document.getElementById('satnote').textContent=on?BWImagery.credit+'. Can be 16 ft or more off from GPS. Not for navigation.':'';
 var k=364812*Math.cos((lat||0)*Math.PI/180),h=w/2*ftpx;
 BWImagery.draw(document.getElementById('sat'),on?{w:lon-h/k,e:lon+h/k,n:lat+h/364812,s:lat-h/364812,wide:w,
  X:function(x){return w/2+(x-lon)*k/ftpx},Y:function(y){return w/2-(y-lat)*364812/ftpx}}:null)}
var chartOn=true;try{chartOn=localStorage.getItem('bwChart')!='0'}catch(e){}
function chart(lat,lon,kk,rad){ // charted depths, rocks and obstructions; kk: drawing units per foot, anchor in the middle
 var have=lat!=null&&window.BWChart&&BWChart.ready(),on=have&&chartOn,b=document.getElementById('chartbtn'),n=document.getElementById('chartnote');
 b.style.display=have?'':'none';b.className=on?'on':'';n.textContent='';if(!on)return'';
 var F=364812,k=F*Math.cos(lat*Math.PI/180),h=110/kk,R=Math.max(2000,rad*2,h),big={s:lat-R/F,n:lat+R/F,w:lon-R/k,e:lon+R/k};
 var all=BWChart.need(big,function(){}),z=all&&BWChart.nearest(lat,lon,Math.max(2000,rad*2));
 n.textContent=(!BWChart.covered(lat,lon)?'NOAA has no detailed chart here, so rocks may be missing. ':!all?'Loading the chart. ':
  z?'Nearest charted hazard: '+(z.ft<1?'right at the anchor':Math.round(z.ft/10)*10+' ft at '+Math.round(z.bearing)+'\\u00b0 true from the anchor')+(z.ft<=rad?', inside the alarm circle':'')+'. '+z.text+'. ':'No charted rocks or obstructions within '+Math.round(Math.max(2000,rad*2))+' ft of the anchor. ')+
  'Depths in feet at low tide, NOAA charts. Not every rock is charted. Not for navigation.';
 return BWChart.svg({s:lat-h/F,n:lat+h/F,w:lon-h/k,e:lon+h/k},function(x){return 110+(x-lon)*k*kk},function(y){return 110-(y-lat)*F*kk},220/document.getElementById('mapwrap').clientWidth,h*2/6076)}
var anchorAt=null;function loadSat(){BWImagery.load(anchorAt);if(window.BWChart)BWChart.load()}
if(window.BWImagery){loadSat();setTimeout(loadSat,8000);setInterval(loadSat,300000)}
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
 document.getElementById('truewind').textContent=d.true_wind_kt==null?
  (d.true_wind_note=='no heading'?'True wind: needs heading from NMEA 2000':''):
  'True wind '+f0(d.true_wind_kt)+' kt, gusts '+f0(d.true_gust_kt)+' kt, from '+f0(d.true_wind_dir)+'\\u00b0'+
  (d.true_wind_note?' (approximate: '+d.true_wind_note+')':'');
 document.getElementById('hdg').textContent=f0(d.heading);
 document.getElementById('n2ksend').textContent='Send to plotter: '+(d.n2k_send?'on':'off');
 document.getElementById('n2ksend').className=d.n2k_send?'on':'';
 document.getElementById('acc').textContent=d.heading==null?'(no heading on NMEA 2000)':
  'from NMEA 2000'+(d.compass_offset?', trim '+(d.compass_offset>0?'+':'')+Math.round(d.compass_offset)+'\\u00b0':'');
 document.getElementById('rode').textContent=f0(d.rode_ft);
 document.getElementById('rodeinfo').textContent=(d.rode_calibrating?'(CALIBRATING, '+d.rode_cal_n+' marks)':
  d.rode_ft<-0.5?'(OVERCOUNT: past full)':'')+(d.rode_moving>0?' paying out':d.rode_moving<0?' coming in':'');
 document.getElementById('rodeauto').textContent='Auto drop: '+(d.rode_auto_drop?'on':'off');
 document.getElementById('rodeauto').className=d.rode_auto_drop?'on':'';
 battery(d);
 var key=d.gust+'/'+d.sustained;
 document.getElementById('windlim').textContent=d.wind_on?'Alarm at gusts '+d.gust+' or sustained '+d.sustained+' kt':'Wind alarm off';
 document.querySelectorAll('[data-w]').forEach(e=>e.className=(d.wind_on&&e.dataset.w==key)?'on':'');
 var m=document.getElementById('map');anchorAt=d.anchor;
 if(!d.anchor){document.getElementById('anchor').textContent='Anchor alarm off. Hold the button 3 s or tap Set anchor here.';m.innerHTML='';sat(null);chart(null);return}
 document.getElementById('anchor').innerHTML='<span class="big">'+f0(d.distance_ft)+'</span> ft from anchor, radius <span class="big">'+f0(d.radius)+'</span> ft';
 var s='<circle cx="110" cy="110" r="4" fill="#9ab"/>';
 var kk=95/Math.max(d.radius,1);
 if(d.lat!=null){var ft=364812,dx=(d.lon-d.anchor[1])*Math.cos(d.lat*Math.PI/180)*ft,dy=(d.lat-d.anchor[0])*ft,
  k=kk=95/Math.max(d.radius,Math.hypot(dx,dy)*1.1);
  s='<circle cx="110" cy="110" r="'+d.radius*k+'" fill="none" stroke="#1565c0" stroke-width="2"/>'+s+
   '<circle cx="'+(110+dx*k)+'" cy="'+(110-dy*k)+'" r="7" fill="'+(d.distance_ft>d.radius?'#e53935':'#43a047')+'"/>'}
 sat(d.anchor[0],d.anchor[1],220/document.getElementById('mapwrap').clientWidth/kk);
 m.innerHTML=chart(d.anchor[0],d.anchor[1],kk,d.radius)+s}).catch(e=>{var b=document.getElementById('banner');b.textContent='Lost connection to BoatWatch Pi';b.className='alarm'})}
load();setInterval(load,3000);
</script></body></html>"""


if __name__ == "__main__":
    main()
