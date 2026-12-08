import json, time, os
import boatstatus
from boatstatus import run

# Watches the other alarms and the phone's power. Sounds an alarm if:
#  - the wind or anchor alarm was started but has stopped running (crashed or killed by Android)
#  - the battery is under 20% and the phone is not charging
H = os.path.expanduser("~")
HB = {"Wind alarm": (os.path.join(H, ".hb_wind"), 180),      # heartbeat file, max age in seconds
      "Anchor alarm": (os.path.join(H, ".hb_anchor"), 240)}
HB_SELF = os.path.join(H, ".hb_watchdog")
ACK = os.path.join(H, "watchdog_ack")
STATE = os.path.join(H, ".alarm_watchdog")
LOW_PCT = 20          # battery percent that triggers the alarm
REPEAT_MIN = 5        # pause between alarm bursts
CHECK_SEC = 30
VOLUME = 10
ALARM_ROUNDS = 6
REMIND_MIN = 60     # a silenced problem that is still there alarms again after this long

def battery():
    try:
        return json.loads(run("termux-battery-status"))
    except ValueError:
        return None

def problems(unplugged_since):
    """List of (key, message). Battery alarms only when the phone is not actually charging."""
    found = []
    watching = False
    for name, (path, max_age) in HB.items():
        if os.path.exists(path):
            watching = True
            if time.time() - os.path.getmtime(path) > max_age:
                found.append(("stopped " + name, "%s has stopped running. Tap its button to restart it" % name))
    if not watching:
        return found, None
    b = battery()
    if b:
        pct = b.get("percentage")
        charging = b.get("plugged", "UNPLUGGED") != "UNPLUGGED" and b.get("status") != "DISCHARGING"
        if pct is not None and pct < LOW_PCT and not charging:
            found.append(("low battery", "Battery low, %s percent, and not charging" % pct))
    return found, unplugged_since

acked = {}            # problem key -> time silenced; stays quiet until it clears or REMIND_MIN passes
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
        if k not in keys or now - acked[k] > REMIND_MIN * 60:
            del acked[k]
    active = [msg for k, msg in found if k not in acked]
    if active and now >= pause_until:
        reason = ". ".join(active)
        boatstatus.alarm_state(STATE, reason)
        print(time.strftime("%I:%M:%S %p").lstrip("0"), reason, flush=True)
        alarming = True
        boatstatus.sound_alarm("watchdogalarm", "BOATWATCH PROBLEM", "BoatWatch problem.", reason, ACK, rounds == 0)
        rounds += 1
        if rounds >= ALARM_ROUNDS:
            rounds = 0
            pause_until = time.time() + REPEAT_MIN * 60
            boatstatus.alarm_state(STATE, None)
        continue
    if not active:
        boatstatus.alarm_state(STATE, None)
    if not active and alarming:
        run("termux-notification-remove", "watchdogalarm")
        alarming = False
        rounds = 0
    time.sleep(CHECK_SEC)
