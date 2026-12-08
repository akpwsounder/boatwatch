"""BoatWatch settings: alarm timing, volume, compass and weather advisory levels.

Every setting is listed once below, with its default, the allowed range and what it does.
Change them in the dashboard (Setup and tools > Settings). Changes are saved in
~/.bw_settings.json and only settings that differ from the default are stored there, so a
new BoatWatch version can improve a default you never changed.

The alarms look values up as they run (settings.get), so a change takes effect within a
few seconds without restarting anything.
"""
import json, os

FILE = os.path.expanduser("~/.bw_settings.json")

# (key, default, lowest, highest, step, unit, group, label, what it does)
SETTINGS = [
    ("alarm_volume", 10, 0, 15, 1, "of 15", "Alarms",
     "Alarm volume", "Set when the first alarm script starts. Volume buttons during an alarm still work and are kept until all alarms stop. A change here applies the next time alarms start."),

    ("wind_rounds", 6, 1, 30, 1, "rounds", "Wind alarm",
     "Rounds per burst", "How many times it sounds in a row, about 10 seconds each, before pausing."),
    ("wind_repeat_min", 5, 1, 60, 1, "min", "Wind alarm",
     "Pause between bursts", "Quiet time between bursts while it's still too windy."),
    ("wind_snooze_min", 15, 1, 120, 1, "min", "Wind alarm",
     "Silence lasts", "Quiet time after you tap Silence."),
    ("wind_stale_min", 5, 1, 60, 1, "min", "Wind alarm",
     "No data alarm after", "Alarm if the weather station stops sending for this long."),

    ("anchor_check_sec", 15, 5, 120, 1, "s", "Anchor alarm",
     "GPS check every", "Time between GPS checks. Shorter catches a drag sooner but uses more battery."),
    ("anchor_confirm", 2, 1, 10, 1, "checks", "Anchor alarm",
     "Checks outside before alarming", "How many GPS checks in a row must be outside the circle. 2 ignores a single GPS jump."),
    ("anchor_max_acc_ft", 165, 30, 500, 1, "ft", "Anchor alarm",
     "Ignore GPS fixes worse than", "Fixes less accurate than this are not used for the distance."),
    ("anchor_gps_lost_min", 3, 1, 30, 1, "min", "Anchor alarm",
     "GPS lost alarm after", "Alarm if there's no good GPS fix for this long."),
    ("anchor_rounds", 6, 1, 30, 1, "rounds", "Anchor alarm",
     "Rounds per burst", "How many times it sounds in a row before pausing."),
    ("anchor_repeat_min", 2, 1, 60, 1, "min", "Anchor alarm",
     "Pause between bursts", "Quiet time between bursts while still dragging."),
    ("anchor_snooze_min", 10, 1, 120, 1, "min", "Anchor alarm",
     "Silence lasts", "Quiet time after you tap Silence."),
    ("fit_margin_ft", 25, 0, 200, 1, "ft", "Anchor alarm",
     "Fit to boat adds", "Fit to boat sets the radius to the boat's distance from the anchor plus this."),

    ("low_battery_pct", 20, 5, 80, 1, "%", "Watchdog",
     "Low battery alarm below", "Alarm when the battery is under this and the phone isn't charging."),
    ("watchdog_rounds", 6, 1, 30, 1, "rounds", "Watchdog",
     "Rounds per burst", "How many times it sounds in a row before pausing."),
    ("watchdog_repeat_min", 5, 1, 60, 1, "min", "Watchdog",
     "Pause between bursts", "Quiet time between bursts while the problem is still there."),
    ("watchdog_remind_min", 60, 5, 480, 1, "min", "Watchdog",
     "Reminder after Silence", "A silenced problem that's still there alarms again after this long."),

    ("declination", 16.0, -60, 60, 0.5, "° east", "Compass",
     "Magnetic declination", "Used until you calibrate the compass. Negative for west. About 16° east in Prince William Sound."),
    ("gps_heading_kt", 5.0, 1, 30, 0.5, "kt", "Compass",
     "Use GPS course above", "Faster than this, the GPS course is used as the bow heading instead of the compass."),

    ("press_fall_mb", 4.0, 1, 15, 0.5, "mb in 3 h", "Weather advisories",
     "Pressure falling fast", "Advisory when pressure falls this much in 3 hours: strong wind likely."),
    ("press_fall_fast_mb", 6.0, 2, 20, 0.5, "mb in 3 h", "Weather advisories",
     "Pressure falling very fast", "Advisory when pressure falls this much in 3 hours: gale possible."),
    ("press_rise_mb", 4.0, 1, 15, 0.5, "mb in 3 h", "Weather advisories",
     "Pressure rising fast", "Advisory when pressure rises this much in 3 hours: gusty wind often follows."),
    ("spray_temp_f", 28.0, -20, 40, 1, "°F", "Weather advisories",
     "Freezing spray at or below", "Freezing spray advisory at or below this air temperature..."),
    ("spray_wind_kt", 17.0, 5, 50, 1, "kt", "Weather advisories",
     "...with wind at or above", "...and sustained wind at or above this."),
    ("wx_repeat_min", 60, 10, 480, 5, "min", "Weather advisories",
     "Repeat the same advisory after", "The same advisory sounds again at most this often."),
]
DEFAULTS = {s[0]: s[1] for s in SETTINGS}
_spec = {s[0]: s for s in SETTINGS}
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
        _cache["values"] = {k: v for k, v in saved.items() if k in DEFAULTS}
        _cache["mtime"] = m
    return _cache["values"]


def get(key):
    """Current value of a setting: your saved change, or the default."""
    v = _load().get(key, DEFAULTS[key])
    try:
        v = float(v)
    except (TypeError, ValueError):
        return DEFAULTS[key]
    return int(v) if isinstance(DEFAULTS[key], int) and v == int(v) else v


def listing():
    """Every setting with its current value, for the dashboard."""
    return [{"key": k, "value": get(k), "default": d, "min": lo, "max": hi, "step": st,
             "unit": unit, "group": grp, "label": label, "help": help}
            for k, d, lo, hi, st, unit, grp, label, help in SETTINGS]


def save(changes):
    """Checks and saves {key: value}. Returns a list of problems; nothing is saved if any."""
    vals, problems = dict(_load()), []
    for k, v in changes.items():
        if k not in _spec:
            continue
        _, d, lo, hi, st, unit, grp, label, _h = _spec[k]
        try:
            x = float(v)
        except (TypeError, ValueError):
            problems.append("%s: not a number" % label)
            continue
        if not lo <= x <= hi:
            problems.append("%s: must be from %g to %g %s" % (label, lo, hi, unit))
            continue
        x = int(x) if isinstance(d, int) and x == int(x) else x
        if x == d:
            vals.pop(k, None)
        else:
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
