import time, os, threading, sys
import boatstatus, boatlog, nav, settings
from boatstatus import run
from nav import parse_position, ddm, dist_m

# Alarm timing and volume are in settings.py, changeable from the dashboard (Setup and tools > Settings).
ACK = os.path.expanduser("~/anchor_ack")
RADIUS_FILE = os.path.expanduser("~/.anchor_radius")
TEMP_FILE = os.path.expanduser("~/.anchor_radius_temp")   # Drop-Anchor: radius not set yet
RESUME = os.path.expanduser("~/.resume_anchor")   # for auto-resume after a restart
LAST = os.path.expanduser("~/.anchor_last")   # last anchor spot and radius, kept after Stop and restarts
HB = os.path.expanduser("~/.hb_anchor")    # heartbeat for the watchdog
STATE = os.path.expanduser("~/.alarm_anchor")  # sounding alarm, for dashboard and tablet
FT = 3.28084

def good(acc_m):
    """A GPS fix accurate enough to use (accuracy in meters)."""
    return acc_m <= settings.get("anchor_max_acc_ft") / FT

def get_fix():
    g = nav.gps_fix()
    if not g:
        return None
    nav.write_gps(g)                     # shares speed and course with the wind alarm
    return g["lat"], g["lon"], g["acc"]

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

def status(title, content):
    threading.Thread(target=boatstatus.update, args=("anchor", title, content), daemon=True).start()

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
if "--dropped" in sys.argv:              # Drop-Anchor: wide temporary radius until it's set
    open(TEMP_FILE, "w").close()
elif os.path.exists(TEMP_FILE):
    os.remove(TEMP_FILE)
open(RADIUS_FILE, "w").write(str(radius_ft))
if lat is None:
    open(POS_FILE, "w").write("wait")   # no spot yet, so the old track is not shown
print("Checking GPS...", flush=True)
fix = None
g = nav.read_gps(20)                # a fresh fix the wind alarm already has
if g and good(g["acc"]):
    fix = g["lat"], g["lon"], g["acc"]
for i in range(0 if fix else 4):
    open(HB, "w").close()
    f = get_fix()
    if f and good(f[2]):
        fix = f
        break
if lat is None:
    while not fix:
        open(HB, "w").close()
        f = get_fix()
        if f and good(f[2]):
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
boatstatus.session_volume(settings.get("alarm_volume"))
boatstatus.keep_dash_running()
outside = 0
last_good = time.time()
poor_acc_ft = None       # accuracy of the latest fix, when it was too poor to use
quiet_until = 0
rounds = 0
alarming = False
last_sounded = 0         # when this alarm last sounded, so Silence-All leaves it on if it wasn't
max_d = 0
first_fix = fix
status("Anchor waiting", "Waiting for GPS. Radius %d ft" % radius_ft)

def check_ack(quiet_until, rounds):
    """Silence tapped: quiet for the anchor_snooze_min setting. Checked before and after each GPS read,
    because a read with no signal can take up to a minute."""
    if os.path.exists(ACK):
        os.remove(ACK)
        if not boatstatus.silence_counts(alarming, last_sounded):
            print("Silence ignored: the anchor alarm wasn't sounding, so it stays on", flush=True)
            return quiet_until, rounds
        boatstatus.alarm_state(STATE, None)
        run("termux-notification-remove", "anchoralarm")
        snooze = settings.get("anchor_snooze_min")
        print("Silenced for %d minutes" % snooze, flush=True)
        return time.time() + snooze * 60, 0
    return quiet_until, rounds

while True:
    open(HB, "w").close()
    quiet_until, rounds = check_ack(quiet_until, rounds)
    try:
        r = float(open(RADIUS_FILE).read())
        if r != radius_ft:
            radius_ft = r
            if os.path.exists(TEMP_FILE):      # a radius was set after Drop-Anchor
                os.remove(TEMP_FILE)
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
    if fix and not good(fix[2]):
        poor_acc_ft = fix[2] * FT
        print(time.strftime("%I:%M:%S %p").lstrip("0"), "GPS too inaccurate to use: +/- %d ft" % poor_acc_ft, flush=True)
        status("Anchor: GPS poor, +/- %d ft" % poor_acc_ft,
               "Position not trusted (limit %d ft). Last good fix %d min ago. Radius %d ft"
               % (settings.get("anchor_max_acc_ft"), (now - last_good) // 60, radius_ft))
    elif not fix:
        poor_acc_ft = None
    if fix and good(fix[2]):
        last_good = now
        poor_acc_ft = None
        d_ft = dist_m(lat, lon, fix[0], fix[1]) * FT
        max_d = max(max_d, d_ft)
        outside = outside + 1 if d_ft > radius_ft else 0
        boatlog.log("anchor", ["lat", "lon", "accuracy_ft", "dist_ft", "anchor_lat", "anchor_lon", "radius_ft"],
                    [round(fix[0], 6), round(fix[1], 6), boatlog.num(fix[2] * FT), boatlog.num(d_ft),
                     round(lat, 6), round(lon, 6), radius_ft])
        print(time.strftime("%I:%M:%S %p").lstrip("0"), "%d ft from anchor, GPS +/- %d ft"
              % (d_ft, fix[2] * FT), flush=True)
        status(("Anchor %d ft (TEMPORARY limit %d, set the radius)" if os.path.exists(TEMP_FILE)
                else "Anchor %d ft (limit %d)") % (d_ft, radius_ft),
               "Max %d ft. GPS +/- %d ft. Updated %s"
               % (max_d, fix[2] * FT, time.strftime("%I:%M %p").lstrip("0")))
        if outside >= settings.get("anchor_confirm"):
            reason = "Dragging. %d feet from anchor" % d_ft
    elif now - last_good > settings.get("anchor_gps_lost_min") * 60:
        if poor_acc_ft is not None:      # fixes are coming in, just not accurate enough to trust
            reason = "GPS signal lost. Accuracy poor, plus or minus %d feet" % poor_acc_ft
        else:
            reason = "GPS signal lost"
    if reason and now >= quiet_until:
        boatstatus.alarm_state(STATE, reason)
        alarming = True
        boatstatus.sound_alarm("anchoralarm", "ANCHOR ALARM", "Anchor alarm.", reason, ACK, rounds == 0)
        last_sounded = time.time()
        rounds += 1
        if rounds >= settings.get("anchor_rounds"):
            rounds = 0
            quiet_until = time.time() + settings.get("anchor_repeat_min") * 60
            boatstatus.alarm_state(STATE, None)
        continue
    if not reason:
        boatstatus.alarm_state(STATE, None)
    if not reason and alarming:
        run("termux-notification-remove", "anchoralarm")
        alarming = False
        rounds = 0
    time.sleep(settings.get("anchor_check_sec"))
