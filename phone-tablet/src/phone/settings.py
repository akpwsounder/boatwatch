"""BoatWatch settings: every adjustable number in one list.

Change them in the dashboard (Setup and tools > Settings). Changes are saved in
~/.bw_settings.json, and only settings that differ from the default are stored there, so a
new BoatWatch version can improve a default you never changed.

The scripts look values up as they run (settings.get), so a change takes effect within a
few seconds without restarting anything.

Each setting has a level:
    normal     safe to change
    advanced   shown, but locked in the dashboard until you confirm; a bad value can stop
               an alarm from working properly
    fixed      shown for reference only; can't be changed here, because other devices or the
               weather station depend on it
"""
import json, os, re

FILE = os.path.expanduser("~/.bw_settings.json")
SETTINGS = []

# Power modes: one choice at the top of Settings sets all of these at once. Balanced is the
# normal default. Any of them can still be changed on its own after picking a mode.
MODES = [("saver", "Max battery life"), ("balanced", "Balanced"), ("fast", "Fast updates")]
PROFILES = {
    #                        saver  balanced  fast
    "anchor_check_sec":     (30,    15,       5),     # GPS check for the anchor alarm
    "anchor_confirm":       (3,     4,        12),    # checks outside: 90 s, 60 s, 60 s
    "nav_gps_sec":          (30,    10,       5),     # GPS for true wind when no anchor alarm
    "compass_sec":          (15,    5,        2),
    "refresh_sec":          (15,    5,        2),     # dashboard, while the screen is on
    "watchdog_check_sec":   (60,    30,       15),
    "wx_check_sec":         (900,   300,      60),
    "dash_check_sec":       (300,   60,       30),
}


def S(key, default, lo=None, hi=None, step=1, unit="", group="", label="", help="",
      level="normal", kind="number"):
    """kind: number; off_or_number (blank means off); pairs (like "10/5, 15/10"); text; choice."""
    SETTINGS.append({"key": key, "default": default, "min": lo, "max": hi, "step": step, "unit": unit,
                     "group": group, "label": label, "help": help, "level": level, "kind": kind})


# ---- Power
S("power_mode", "balanced", group="Power", label="Power mode", kind="choice",
  help="Max battery life checks GPS every 30 s and alarms after about 90 s outside the circle; the dashboard, compass and watchdog check less often. "
       "Balanced checks GPS every 15 s and alarms after about a minute. Fast updates checks GPS every 5 s, still alarms after about a minute, "
       "and refreshes everything quickly, using the most battery. Every alarm works in all three modes.")

# ---- Alarms
S("alarm_volume", 10, 0, 15, 1, "of 15", "Alarms", "Alarm volume",
  "Set when the first alarm script starts. Volume buttons during an alarm still work and are kept until all alarms stop. A change here applies the next time alarms start.")

# ---- Wind alarm
S("wind_presets", "10/5, 15/10, 20/15, 25/20, 30/25", unit="gust/sustained kt", group="Wind alarm",
  label="Wind limit buttons", help="The quick wind limit buttons on the dashboard, gust/sustained in knots, separated by commas. Up to 8.",
  kind="pairs")
S("wind_rounds", 3, 1, 30, 1, "rounds", "Wind alarm", "Rounds per burst",
  "One round is the notification, vibration and spoken reason, about 10 seconds. 3 rounds is about 30 seconds of alarm, then it pauses.")
S("wind_repeat_min", 5, 1, 60, 1, "min", "Wind alarm", "Pause between bursts",
  "Quiet time between bursts while it's still too windy.")
S("wind_snooze_min", 15, 1, 120, 1, "min", "Wind alarm", "Silence lasts", "Quiet time after you tap Silence.")
S("wind_stale_min", 5, 1, 60, 1, "min", "Wind alarm", "No data alarm after",
  "Alarm if the weather station sends nothing for this long, counted from the last reading or from when the alarm was started. With Monitor it's a quiet notification instead, once readings stop.")

# ---- Anchor alarm
S("anchor_check_sec", 15, 5, 120, 1, "s", "Anchor alarm", "GPS check every",
  "Time between GPS checks. Shorter shows the boat's position sooner but uses more battery. Set by the power mode.")
S("anchor_confirm", 4, 1, 20, 1, "checks", "Anchor alarm", "Checks outside before alarming",
  "How many GPS checks in a row must be outside the circle before it alarms. Checks times the GPS check time is about how long the boat is outside: 4 checks every 15 s is about a minute.")
S("anchor_max_acc_ft", 50, 30, 500, 1, "ft", "Anchor alarm", "Ignore GPS fixes worse than",
  "Fixes less accurate than this are not used for the distance. If every fix stays worse than this for the GPS lost time, it sounds the GPS signal lost alarm and says the accuracy, so you know the position can't be trusted.")
S("anchor_gps_lost_min", 5, 1, 30, 1, "min", "Anchor alarm", "GPS lost alarm after",
  "Alarm if there's no GPS fix at all, or only fixes worse than the accuracy limit, for this long.")
S("anchor_rounds", 3, 1, 30, 1, "rounds", "Anchor alarm", "Rounds per burst",
  "One round is the notification, vibration and spoken reason, about 10 seconds. 3 rounds is about 30 seconds of alarm, then it pauses.")
S("anchor_repeat_min", 5, 1, 60, 1, "min", "Anchor alarm", "Pause between bursts",
  "Quiet time between bursts while still dragging.")
S("anchor_snooze_min", 15, 1, 120, 1, "min", "Anchor alarm", "Silence lasts", "Quiet time after you tap Silence.")
S("drop_radius_ft", 1000, 50, 3000, 10, "ft", "Anchor alarm", "Drop-Anchor temporary radius",
  "Drop-Anchor marks the anchor spot without asking for a radius. The alarm uses this wide radius until you set the real one (Fit to boat, a typed radius or the radius buttons), so you're covered if you forget.")
S("fit_margin_ft", 25, 0, 200, 1, "ft", "Anchor alarm", "Fit to boat adds",
  "Fit to boat sets the radius to the boat's distance from the anchor plus this.")
S("radius_step_ft", 10, 1, 50, 1, "ft", "Anchor alarm", "Radius buttons step",
  "How much the radius − and + buttons on the dashboard change the radius.")

# ---- Watchdog
S("low_battery_pct", 10, 5, 80, 1, "%", "Watchdog", "Low battery alarm below",
  "Alarm when the battery is under this and the phone isn't charging.")
S("watchdog_rounds", 3, 1, 30, 1, "rounds", "Watchdog", "Rounds per burst",
  "One round is the notification, vibration and spoken reason, about 10 seconds. 3 rounds is about 30 seconds of alarm, then it pauses.")
S("watchdog_repeat_min", 5, 1, 60, 1, "min", "Watchdog", "Pause between bursts",
  "Quiet time between bursts while the problem is still there.")
S("watchdog_remind_min", 15, 5, 480, 1, "min", "Watchdog", "Silence lasts",
  "Quiet time after you tap Silence. A problem that's still there alarms again after this long.")

# ---- Compass
S("declination", 16.0, -60, 60, 0.5, "° east", "Compass", "Magnetic declination",
  "Used until you calibrate the compass. Negative for west. About 16° east in Prince William Sound.")
S("gps_heading_kt", 5.0, 1, 30, 0.5, "kt", "Compass", "Use GPS course above",
  "Faster than this, the GPS course is used as the bow heading instead of the compass.")
S("compass_sec", 5, 1, 60, 1, "s", "Compass", "Read the compass every",
  "How often the phone's compass is read for the bow heading. Set by the power mode.")
S("nav_gps_sec", 10, 5, 120, 1, "s", "Compass", "GPS for true wind every",
  "How often GPS speed and course are read for true wind when the anchor alarm isn't running (it shares the anchor alarm's fixes when it is). Set by the power mode.")
S("compass_max_tilt", 25, 5, 60, 1, "°", "Compass", "Ignore compass when tilted over",
  "Compass readings are skipped when the phone is tilted more than this from flat.")
S("house_heading", 90, 0, 359, 1, "°", "Compass", "Bow heading on house Wi-Fi",
  "On the house Wi-Fi (set in Setup and tools), the bow is taken as pointing this way and the compass is ignored. Checked when the alarms start, and again if you change the house Wi-Fi.")

# ---- Weather advisories
S("press_fall_mb", 4.0, 1, 15, 0.5, "mb in 3 h", "Weather advisories", "Pressure falling fast",
  "Advisory when pressure falls this much in 3 hours: strong wind likely.")
S("press_fall_fast_mb", 6.0, 2, 20, 0.5, "mb in 3 h", "Weather advisories", "Pressure falling very fast",
  "Advisory when pressure falls this much in 3 hours: gale possible.")
S("press_rise_mb", 4.0, 1, 15, 0.5, "mb in 3 h", "Weather advisories", "Pressure rising fast",
  "Advisory when pressure rises this much in 3 hours: gusty wind often follows.")
S("spray_temp_f", 28.0, -20, 40, 1, "°F", "Weather advisories", "Freezing spray at or below",
  "Freezing spray advisory at or below this air temperature...")
S("spray_wind_kt", 17.0, 5, 50, 1, "kt", "Weather advisories", "...with wind at or above",
  "...and sustained wind at or above this.")
S("fog_spread_f", 4.0, 0.5, 10, 0.5, "°F", "Weather advisories", "Fog possible when spread under",
  "Fog advisory when air temperature minus dew point is at or below this and shrinking.")
S("fog_likely_spread_f", 2.0, 0.5, 10, 0.5, "°F", "Weather advisories", "Fog likely when spread under",
  "Fog or drizzle likely when the spread is at or below this with humidity 97% or more.")
S("fog_max_wind_kt", 10.0, 2, 40, 1, "kt", "Weather advisories", "Fog advisories only below",
  "Fog advisories are skipped in wind at or above this.")
S("cabin_low_f", None, -20, 60, 1, "°F", "Weather advisories", "Cold cabin advisory at or below",
  "Advisory when the console's indoor temperature is at or below this. Leave blank for off.",
  kind="off_or_number")
S("wx_repeat_min", 60, 10, 480, 5, "min", "Weather advisories", "Repeat the same advisory after",
  "The same advisory sounds again at most this often.")

# ---- Forecasts (the Forecasts tab's model scoring)
S("fc_score_days", 7, 2, 30, 1, "days", "Forecasts", "Score the models on the last",
  "Days of your wind readings used to find the model that has been closest. Readings taken on the house Wi-Fi are left out.")
S("fc_sensor_height_m", 3.0, 0.5, 20, 0.1, "m", "Forecasts", "Wind sensor height above the water",
  "Forecasts are for 10 m up. Your readings are scaled up from this height before they are compared (about x1.13 from 3 m).")
S("fc_spot", "", group="Forecasts", label="Position for readings with no GPS",
  help="Used for wind readings logged with no GPS position (older logs, or no anchor alarm running), like 60 46.30 N 148 41.00 W. Leave blank to skip those readings.",
  kind="text")

# ---- Dashboard
S("stopall_timeout_sec", 10, 5, 60, 1, "s", "Dashboard", "Stop all question closes after",
  "The Yes / Cancel question after Stop all alarms goes away by itself after this long.")

# ---- Advanced: locked in the dashboard until confirmed
S("wind_hb_sec", 180, 60, 900, 10, "s", "Advanced", "Wind alarm counts as stopped after",
  "The wind alarm checks in every few seconds. If it hasn't for this long, it has crashed or Android closed it, and the watchdog alarms.", level="advanced")
S("anchor_hb_sec", 240, 120, 900, 10, "s", "Advanced", "Anchor alarm counts as stopped after",
  "The anchor alarm only checks in once per GPS check, and a GPS check can take up to a minute, so it gets longer than the wind alarm. The watchdog always allows at least the GPS check time plus the GPS waits plus a minute, so this can't cause false alarms.",
  level="advanced")
S("watchdog_check_sec", 30, 10, 300, 5, "s", "Advanced", "Watchdog checks every",
  "How often the watchdog checks the alarms and battery. Set by the power mode.", level="advanced")
S("gps_wait_sec", 60, 15, 120, 5, "s", "Advanced", "GPS request wait",
  "Each GPS check asks Android for a new fix and waits this long for an answer. Too short and checks fail in poor signal; too long and a stuck request delays the next check.", level="advanced")
S("last_fix_sec", 30, 5, 120, 5, "s", "Advanced", "Last known fix good for",
  "If a new fix gets no answer, Android's last known fix is used instead, but only if it's this recent. Longer accepts an older position, which can hide a drag.", level="advanced")
S("min_sog_kt", 0.7, 0.2, 3, 0.1, "kt", "Advanced", "Counts as stopped below",
  "GPS shows a little speed even when you're still. Below this, the boat counts as stopped, so true wind isn't skewed by that noise. Only used for true wind, not the anchor alarm.", level="advanced")
S("true_wind_smooth_sec", 60, 10, 300, 5, "s", "Advanced", "True wind averaged over",
  "Underway, true wind is averaged over this long.", level="advanced")
S("turn_deg", 15, 5, 90, 1, "°", "Advanced", "Counts as turning over",
  "A course change this big between GPS fixes counts as a turn; true wind holds its last value.",
  level="advanced")
S("turn_hold_sec", 20, 5, 120, 5, "s", "Advanced", "Hold true wind after a turn for", "", level="advanced")
S("dash_check_sec", 60, 30, 600, 10, "s", "Advanced", "Check the dashboard server every",
  "The dashboard page comes from a small program on the phone, separate from the alarms. If Android closes it, the alarms keep working but no screen can show the dashboard. While an alarm runs, it checks this often and restarts it after two failed checks. Set by the power mode.", level="advanced")
S("wx_check_sec", 300, 30, 1800, 10, "s", "Advanced", "Announce weather advisories at most every",
  "How often a new weather advisory can be announced. The pressure and humidity readings on the dashboard still update every minute. These change slowly, so every 5 minutes is plenty. Set by the power mode.", level="advanced")
S("refresh_sec", 5, 2, 60, 1, "s", "Advanced", "Dashboard refreshes every",
  "How often each screen asks the phone for new readings, while the screen is on. Faster uses more battery. Set by the power mode.", level="advanced")

# ---- Fixed: shown for reference, never changed here
S("station_port", 8080, group="Fixed", label="Weather station port",
  help="The console sends readings to this port. Fix-IP sets the console to match.", level="fixed")
S("station_path", "/data/report/", group="Fixed", label="Weather station path",
  help="The address path the console sends readings to.", level="fixed", kind="text")
S("dashboard_port", 8081, group="Fixed", label="Dashboard port",
  help="Tablets and the Boat-Watch button open the dashboard on this port.", level="fixed")
S("console_api_port", 45000, group="Fixed", label="Console settings port",
  help="Fix-IP talks to the Ecowitt console on this port.", level="fixed")

DEFAULTS = {s["key"]: s["default"] for s in SETTINGS}
_spec = {s["key"]: s for s in SETTINGS}
for _k, _v in PROFILES.items():                       # keep the table and the list in step
    assert DEFAULTS[_k] == _v[1], "%s: Balanced must equal the default" % _k
    for _x in _v:
        assert _spec[_k]["min"] <= _x <= _spec[_k]["max"], "%s: mode value %s out of range" % (_k, _x)
_cache = {"mtime": None, "values": {}}


def _load():
    """Saved changes, re-read only when the file changes."""
    try:
        m = os.path.getmtime(FILE)
    except OSError:
        m = None
    if m != _cache["mtime"]:
        try:
            with open(FILE) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        _cache["values"] = {k: v for k, v in saved.items()
                            if k in DEFAULTS and _spec[k]["level"] != "fixed"}
        _cache["mtime"] = m
    return _cache["values"]


def _parse(spec, v):
    """(value, problem) for a typed value. Raises nothing."""
    kind, lo, hi, label, unit = spec["kind"], spec["min"], spec["max"], spec["label"], spec["unit"]
    if kind == "pairs":
        found = re.findall(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", str(v))
        if not found or len(found) > 8:
            return None, "%s: %s: type 1 to 8 pairs like 15/10, separated by commas" % (spec["group"], label)
        return ", ".join("%g/%g" % (float(g), float(s)) for g, s in found), None
    if kind == "text":
        return str(v), None
    if kind == "choice":
        v = str(v)
        return (v, None) if v in dict(MODES) else (None, "%s: %s: pick one of the choices" % (spec["group"], label))
    if kind == "off_or_number" and (v is None or str(v).strip().lower() in ("", "off", "none")):
        return None, None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None, "%s: %s: not a number" % (spec["group"], label)
    if not lo <= x <= hi:
        return None, ("%s: %s: must be from %g to %g %s" % (spec["group"], label, lo, hi, "" if unit.startswith("of ") else unit)).strip()
    return (int(x) if x == int(x) and float(spec["step"]).is_integer() else x), None


def mode():
    m = _load().get("power_mode", DEFAULTS["power_mode"])
    return m if m in dict(MODES) else DEFAULTS["power_mode"]


def base(key):
    """What a setting is when you haven't changed it: its power mode value, or its default."""
    if key in PROFILES:
        return PROFILES[key][[m for m, _ in MODES].index(mode())]
    return DEFAULTS[key]


def get(key):
    """Current value of a setting: your saved change, or the power mode value, or the default.
    Fixed settings always give their default."""
    spec = _spec[key]
    vals = _load()
    if key not in vals:
        return base(key)
    v, problem = _parse(spec, vals[key])
    return base(key) if problem else v


def pairs(key):
    """A pairs setting as a list of (gust, sustained) numbers."""
    return [tuple(float(x) for x in p.split("/")) for p in get(key).split(", ")]


def listing():
    """Every setting with its current value, for the dashboard. `default` is what it is when
    unchanged (the power mode's value for the ones a mode sets); `modes` lists those values."""
    out = []
    for s in SETTINGS:
        d = dict(s, value=get(s["key"]), default=base(s["key"]), standard=s["default"])
        if s["key"] in PROFILES:
            d["modes"] = dict(zip([m for m, _ in MODES], PROFILES[s["key"]]))
        if s["kind"] == "choice":
            d["choices"] = MODES
            d["custom"] = [k for k in PROFILES if k in _load()]   # mode values changed by hand
        out.append(d)
    return out


def save(changes):
    """Checks and saves {key: value}. Returns a list of problems; nothing is saved if any.
    Fixed settings are ignored."""
    vals, problems = dict(_load()), []
    new_mode = changes.get("power_mode")
    switching = new_mode in dict(MODES) and new_mode != mode()
    before = {k: get(k) for k in PROFILES}
    if switching:
        for k in PROFILES:                  # a new power mode sets its values afresh
            vals.pop(k, None)
        if new_mode == DEFAULTS["power_mode"]:
            vals.pop("power_mode", None)
        else:
            vals["power_mode"] = new_mode
    m_index = [m for m, _ in MODES].index(vals.get("power_mode", DEFAULTS["power_mode"]))
    for k, v in changes.items():
        spec = _spec.get(k)
        if not spec or spec["level"] == "fixed":
            continue
        x, problem = _parse(spec, v)
        if switching and k in PROFILES and not problem and x == before[k]:
            continue                        # box not touched: the new mode's value applies
        unchanged = PROFILES[k][m_index] if k in PROFILES else spec["default"]
        if problem:
            problems.append(problem)
        elif x == unchanged:
            vals.pop(k, None)
        elif k != "power_mode":
            vals[k] = x
    if problems:
        return problems
    tmp = FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(vals, f, indent=1, sort_keys=True)
    os.replace(tmp, FILE)
    _cache["mtime"] = None
    return []


def reset():
    """Back to every default."""
    try:
        os.remove(FILE)
    except OSError:
        pass
    _cache["mtime"] = None
    _cache["values"] = {}
