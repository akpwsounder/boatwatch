import json, time, os
import boatstatus, settings
from boatstatus import run

# Watches the other alarms and the phone's power. Sounds an alarm if:
#  - the wind or anchor alarm was started but has stopped running (crashed or killed by Android)
#  - the battery is low (20% unless changed in Settings) and the phone is not charging
H = os.path.expanduser("~")
HB = {"Wind alarm": (os.path.join(H, ".hb_wind"), "wind_hb_sec"),      # heartbeat file, setting for its max age
      "Anchor alarm": (os.path.join(H, ".hb_anchor"), "anchor_hb_sec")}
HB_SELF = os.path.join(H, ".hb_watchdog")
ACK = os.path.join(H, "watchdog_ack")
STATE = os.path.join(H, ".alarm_watchdog")
# Alarm timing and volume are in settings.py, changeable from the dashboard (Setup and tools > Settings).

def battery():
    try:
        return json.loads(run("termux-battery-status"))
    except ValueError:
        return None

def max_age(age_setting):
    """How long a heartbeat may be quiet before that alarm counts as stopped. The anchor alarm
    checks in once per GPS check, so it always gets at least one full check (wait between
    checks, GPS request and last known fix) plus a minute, whatever the setting says."""
    limit = settings.get(age_setting)
    if age_setting == "anchor_hb_sec":
        limit = max(limit, settings.get("anchor_check_sec") + settings.get("gps_wait_sec") + 15 + 60)
    return limit

def problems(unplugged_since):
    """List of (key, message). Battery alarms only when the phone is not actually charging."""
    found = []
    watching = False
    for name, (path, age_setting) in HB.items():
        if os.path.exists(path):
            watching = True
            if time.time() - os.path.getmtime(path) > max_age(age_setting):
                found.append(("stopped " + name, "%s has stopped running. Tap its button to restart it" % name))
    if not watching:
        return found, None
    b = battery()
    if b:
        pct = b.get("percentage")
        charging = b.get("plugged", "UNPLUGGED") != "UNPLUGGED" and b.get("status") != "DISCHARGING"
        if pct is not None and pct < settings.get("low_battery_pct") and not charging:
            found.append(("low battery", "Battery low, %s percent, and not charging" % pct))
    return found, unplugged_since

acked = {}            # problem key -> time silenced; stays quiet until it clears or watchdog_remind_min passes
pause_until = 0
rounds = 0
alarming = False
unplugged_since = None
print("Watchdog running", flush=True)
while True:
    open(HB_SELF, "w").close()
    found, unplugged_since = problems(unplugged_since)
    keys = {k for k, _ in found}
    if os.path.exists(ACK):
        os.remove(ACK)
        boatstatus.alarm_state(STATE, None)
        for k in keys:
            acked[k] = time.time()
        rounds = 0
        run("termux-notification-remove", "watchdogalarm")
        print("Silenced:", ", ".join(sorted(keys)) or "nothing", flush=True)
    now = time.time()
    for k in list(acked):
        if k not in keys or now - acked[k] > settings.get("watchdog_remind_min") * 60:
            del acked[k]
    active = [msg for k, msg in found if k not in acked]
    if active and now >= pause_until:
        reason = ". ".join(active)
        boatstatus.alarm_state(STATE, reason)
        print(time.strftime("%I:%M:%S %p").lstrip("0"), reason, flush=True)
        alarming = True
        boatstatus.sound_alarm("watchdogalarm", "BOATWATCH PROBLEM", "BoatWatch problem.", reason, ACK, rounds == 0)
        rounds += 1
        if rounds >= settings.get("watchdog_rounds"):
            rounds = 0
            pause_until = time.time() + settings.get("watchdog_repeat_min") * 60
            boatstatus.alarm_state(STATE, None)
        continue
    if not active:
        boatstatus.alarm_state(STATE, None)
    if not active and alarming:
        run("termux-notification-remove", "watchdogalarm")
        alarming = False
        rounds = 0
    time.sleep(settings.get("watchdog_check_sec"))
