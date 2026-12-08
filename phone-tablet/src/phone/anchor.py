import subprocess, json, math, time, os, threading, re, sys
import boatstatus, boatlog, nav

VOLUME = 10        # alarm volume, 0 to 15
CHECK_SEC = 15     # seconds between GPS checks
CONFIRM = 2        # readings outside the circle before alarming
MAX_ACC_M = 50     # ignore GPS fixes worse than this (meters)
GPS_LOST_MIN = 3   # alarm if no good GPS fix for this long
ALARM_ROUNDS = 6   # rounds per alarm burst
REPEAT_MIN = 2     # pause between bursts
SNOOZE_MIN = 10    # quiet time after you tap Silence
ACK = os.path.expanduser("~/anchor_ack")
RADIUS_FILE = os.path.expanduser("~/.anchor_radius")
RESUME = os.path.expanduser("~/.resume_anchor")   # for auto-resume after a restart
LAST = os.path.expanduser("~/.anchor_last")   # last anchor spot and radius, kept after Stop and restarts
HB = os.path.expanduser("~/.hb_anchor")    # heartbeat for the watchdog
STATE = os.path.expanduser("~/.alarm_anchor")  # sounding alarm, for dashboard and tablet
FT = 3.28084
BAND_TIMER = ["am", "start", "-a", "android.intent.action.SET_TIMER", "--ei",
              "android.intent.extra.alarm.LENGTH", "2", "--ez", "android.intent.extra.alarm.SKIP_UI", "true"]

def run(*cmd, timeout=30):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        print("command failed:", cmd[0], e, flush=True)
        return ""

def get_fix():
    g = nav.gps_fix()
    if not g:
        return None
    nav.write_gps(g)                     # shares speed and course with the wind alarm
    return g["lat"], g["lon"], g["acc"]

def parse_position(s):
    u = s.upper()
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", u)]
    a = [abs(n) for n in nums]
    if len(a) == 2:
        lat, lon = a
    elif len(a) == 4 and a[1] < 60 and a[3] < 60:
        lat, lon = a[0] + a[1] / 60, a[2] + a[3] / 60
    elif len(a) == 6 and max(a[1], a[2], a[4], a[5]) < 60:
        lat = a[0] + a[1] / 60 + a[2] / 3600
        lon = a[3] + a[4] / 60 + a[5] / 3600
    else:
        raise ValueError
    if lat > 90 or lon > 180:
        raise ValueError
    if "S" in u or nums[0] < 0:
        lat = -lat
    if "E" not in u:
        lon = -lon     # West assumed unless you type E
    return lat, lon

def ddm(v, pos, neg):
    h = pos if v >= 0 else neg
    v = abs(v)
    d = int(v)
    return "%d°%06.3f' %s" % (d, (v - d) * 60, h)

def dist_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))

def save_last(lat, lon, radius_ft):
    """Remembers this anchor spot so the dashboard can restart the alarm here later."""
    try:
        tmp = LAST + ".tmp"
        open(tmp, "w").write("%.7f %.7f %g %d" % (lat, lon, radius_ft, time.time()))
        os.replace(tmp, LAST)
    except OSError:
        pass

def read_last():
    try:
        a = open(LAST).read().split()
        return float(a[0]), float(a[1]), float(a[2]), float(a[3])
    except (OSError, ValueError, IndexError):
        return None

def alarm_state(reason):
    """Shares the sounding alarm with the dashboard and the tablet. None clears it."""
    try:
        if reason:
            open(STATE, "w").write(reason)
        elif os.path.exists(STATE):
            os.remove(STATE)
    except OSError:
        pass

def status(title, content):
    threading.Thread(target=boatstatus.update, args=("anchor", title, content), daemon=True).start()

def alarm_round(reason):
    run("termux-notification", "--id", "anchoralarm", "--title", "ANCHOR ALARM",
        "--content", reason, "--priority", "max", "--vibrate", "500,1000,500", "--sound",
        "--button1", "Silence", "--button1-action", "touch " + ACK)
    run("termux-vibrate", "-d", "1500", "-f")
    run("termux-tts-speak", "-s", "ALARM", "Anchor alarm. " + reason)

def arg(name):
    if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv):
        return sys.argv[sys.argv.index(name) + 1]
    return None

# Started from the dashboard: python anchor.py --radius 250 (--here | --lat 60.1 --lon -147.2)
resumed = False
if arg("--radius"):
    radius_ft = float(arg("--radius"))
    if "--here" in sys.argv:
        lat = lon = None
    else:
        lat, lon = float(arg("--lat")), float(arg("--lon"))
    resumed = True
    print("Anchor alarm started from the dashboard", flush=True)
if not resumed:
  print("ANCHOR ALARM SETUP")
  print("Enter the anchor position on one line, for example:")
  print("  61 13.066 N 149 44.596 W")
  print("Or just press Enter to use your current GPS position.")
  last = read_last()
  if last:
      print("Or type L for the last anchor spot: %s %s, radius %d ft, set %s."
            % (ddm(last[0], "N", "S"), ddm(last[1], "E", "W"), last[2],
               time.strftime("%b %d %I:%M %p", time.localtime(last[3])).replace(" 0", " ")))
  while True:
      s = input("Anchor position: ").strip()
      if not s:
          lat = lon = None
          break
      if last and s.lower() in ("l", "last"):
          lat, lon = last[0], last[1]
          break
      try:
          lat, lon = parse_position(s)
          break
      except Exception:
          print("Could not read that. Example: 61 13.066 149 44.596")
  while True:
      try:
          r = input("Alarm radius in feet%s: " % (" (Enter for %d)" % last[2] if last else "")).strip()
          radius_ft = last[2] if (last and not r) else float(r)
          break
      except ValueError:
          print("Enter a number, like 250")

POS_FILE = os.path.expanduser("~/.anchor_pos")
open(HB, "w").close()               # the dashboard shows the alarm as on while it waits for GPS
open(RADIUS_FILE, "w").write(str(radius_ft))
if lat is None:
    open(POS_FILE, "w").write("wait")   # no spot yet, so the old track is not shown
print("Checking GPS...", flush=True)
fix = None
g = nav.read_gps(20)                # a fresh fix the wind alarm already has
if g and g["acc"] <= MAX_ACC_M:
    fix = g["lat"], g["lon"], g["acc"]
for i in range(0 if fix else 4):
    open(HB, "w").close()
    f = get_fix()
    if f and f[2] <= MAX_ACC_M:
        fix = f
        break
if lat is None:
    while not fix:
        open(HB, "w").close()
        f = get_fix()
        if f and f[2] <= MAX_ACC_M:
            fix = f
    lat, lon = fix[0], fix[1]
elif fix and not resumed:
    d = dist_m(lat, lon, fix[0], fix[1]) * FT
    if d > 5280:
        ans = input("That is %.1f miles from where you are now. Use it anyway? (y/n): "
                    % (d / 5280))
        if not ans.strip().lower().startswith("y"):
            print("Cancelled. Tap Anchor-Set to start over.")
            sys.exit()
elif not resumed:
    print("No GPS fix yet, so the position could not be checked.")
print("Anchor at %s %s. Radius %d ft."
      % (ddm(lat, "N", "S"), ddm(lon, "E", "W"), radius_ft), flush=True)

open(RADIUS_FILE, "w").write(str(radius_ft))
open(POS_FILE, "w").write("%.7f %.7f" % (lat, lon))   # for the dashboard
save_last(lat, lon, radius_ft)
boatstatus.session_volume(VOLUME)
boatstatus.keep_dash_running()
outside = 0
last_good = time.time()
quiet_until = 0
rounds = 0
alarming = False
max_d = 0
first_fix = fix
status("Anchor waiting", "Waiting for GPS. Radius %d ft" % radius_ft)

def check_ack(quiet_until, rounds):
    """Silence tapped: quiet for SNOOZE_MIN. Checked before and after each GPS read,
    because a read with no signal can take up to a minute."""
    if os.path.exists(ACK):
        os.remove(ACK)
        alarm_state(None)
        run("termux-notification-remove", "anchoralarm")
        print("Silenced for %d minutes" % SNOOZE_MIN, flush=True)
        return time.time() + SNOOZE_MIN * 60, 0
    return quiet_until, rounds

while True:
    open(HB, "w").close()
    quiet_until, rounds = check_ack(quiet_until, rounds)
    try:
        r = float(open(RADIUS_FILE).read())
        if r != radius_ft:
            radius_ft = r
            save_last(lat, lon, radius_ft)   # keep the latest radius with the last spot
    except (OSError, ValueError):
        pass
    if first_fix:                    # the startup fix, so distance and swing show right away
        fix, first_fix = first_fix, None
    else:
        fix = get_fix()
    quiet_until, rounds = check_ack(quiet_until, rounds)
    now = time.time()
    reason = None
    if fix and fix[2] <= MAX_ACC_M:
        last_good = now
        d_ft = dist_m(lat, lon, fix[0], fix[1]) * FT
        max_d = max(max_d, d_ft)
        outside = outside + 1 if d_ft > radius_ft else 0
        boatlog.log("anchor", ["lat", "lon", "accuracy_ft", "dist_ft", "anchor_lat", "anchor_lon", "radius_ft"],
                    [round(fix[0], 6), round(fix[1], 6), boatlog.num(fix[2] * FT), boatlog.num(d_ft),
                     round(lat, 6), round(lon, 6), radius_ft])
        print(time.strftime("%I:%M:%S %p").lstrip("0"), "%d ft from anchor, GPS +/- %d ft"
              % (d_ft, fix[2] * FT), flush=True)
        status("Anchor %d ft (limit %d)" % (d_ft, radius_ft),
               "Max %d ft. GPS +/- %d ft. Updated %s"
               % (max_d, fix[2] * FT, time.strftime("%I:%M %p").lstrip("0")))
        if outside >= CONFIRM:
            reason = "Dragging. %d feet from anchor" % d_ft
    elif now - last_good > GPS_LOST_MIN * 60:
        reason = "GPS signal lost"
    if reason and now >= quiet_until:
        alarm_state(reason)
        if rounds == 0:
            run(*BAND_TIMER)
        alarming = True
        alarm_round(reason)
        rounds += 1
        if rounds >= ALARM_ROUNDS:
            rounds = 0
            quiet_until = time.time() + REPEAT_MIN * 60
            alarm_state(None)
        continue
    if not reason:
        alarm_state(None)
    if not reason and alarming:
        run("termux-notification-remove", "anchoralarm")
        alarming = False
        rounds = 0
    time.sleep(CHECK_SEC)
