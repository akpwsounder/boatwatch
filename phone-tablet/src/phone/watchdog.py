import subprocess, json, time, os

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
BAND_TIMER = ["am", "start", "-a", "android.intent.action.SET_TIMER", "--ei",
              "android.intent.extra.alarm.LENGTH", "2", "--ez", "android.intent.extra.alarm.SKIP_UI", "true"]

def run(*cmd, timeout=30):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        print("command failed:", cmd[0], e, flush=True)
        return ""

def alarm_state(reason):
    """Shares the sounding alarm with the dashboard and the tablet. None clears it."""
    try:
        if reason:
            open(STATE, "w").write(reason)
        elif os.path.exists(STATE):
            os.remove(STATE)
    except OSError:
        pass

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
        alarm_state(None)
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
        alarm_state(reason)
        print(time.strftime("%I:%M:%S %p").lstrip("0"), reason, flush=True)
        if rounds == 0:
            run(*BAND_TIMER)
        alarming = True
        run("termux-notification", "--id", "watchdogalarm", "--title", "BOATWATCH PROBLEM",
            "--content", reason, "--priority", "max", "--vibrate", "500,1000,500", "--sound",
            "--button1", "Silence", "--button1-action", "touch " + ACK)
        run("termux-vibrate", "-d", "1500", "-f")
        run("termux-tts-speak", "-s", "ALARM", "BoatWatch problem. " + reason)
        rounds += 1
        if rounds >= ALARM_ROUNDS:
            rounds = 0
            pause_until = time.time() + REPEAT_MIN * 60
            alarm_state(None)
        continue
    if not active:
        alarm_state(None)
    if not active and alarming:
        run("termux-notification-remove", "watchdogalarm")
        alarming = False
        rounds = 0
    time.sleep(CHECK_SEC)
