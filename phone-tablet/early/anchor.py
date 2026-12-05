import subprocess, json, math, time, os, threading

VOLUME = 10        # alarm volume, 0 to 15
CHECK_SEC = 15     # seconds between GPS checks
CONFIRM = 2        # readings outside the circle before alarming
MAX_ACC_M = 50     # ignore GPS fixes worse than this (meters)
GPS_LOST_MIN = 3   # alarm if no good GPS fix for this long
ALARM_ROUNDS = 6   # rounds per alarm burst
REPEAT_MIN = 2     # pause between bursts
SNOOZE_MIN = 10    # quiet time after you tap Silence
ACK = os.path.expanduser("~/anchor_ack")
FT = 3.28084

def run(*cmd, timeout=30):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        print("command failed:", cmd[0], e, flush=True)
        return ""

def bg(*cmd):
    threading.Thread(target=run, args=cmd, daemon=True).start()

def get_fix():
    out = run("termux-location", "-p", "gps", "-r", "once", timeout=60)
    try:
        d = json.loads(out)
        return d["latitude"], d["longitude"], d.get("accuracy", 999)
    except Exception:
        return None

def parse_coord(s, is_lon):
    u = s.strip().upper()
    if is_lon:
        neg = "E" not in u          # West assumed unless you type E
    else:
        neg = u.startswith("-") or "S" in u
    for ch in "NSEW°'\"-,":
        u = u.replace(ch, " ")
    parts = [float(p) for p in u.split()]
    val = sum(p / 60 ** i for i, p in enumerate(parts[:3]))
    return -val if neg else val

def dist_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))

def ask(prompt, parse):
    while True:
        try:
            return parse(input(prompt))
        except Exception:
            print("Could not read that, try again.")

def status(title, content):
    bg("termux-notification", "--id", "anchorstatus", "--title", title,
       "--content", content, "--ongoing", "--alert-once", "--priority", "low")

def alarm_round(reason):
    run("termux-notification", "--id", "anchoralarm", "--title", "ANCHOR ALARM",
        "--content", reason, "--priority", "max",
        "--button1", "Silence", "--button1-action", "touch " + ACK)
    run("termux-volume", "alarm", str(VOLUME))
    run("termux-vibrate", "-d", "1500", "-f")
    run("termux-tts-speak", "-s", "ALARM", "Anchor alarm. " + reason)

print("ANCHOR ALARM SETUP")
print("Coordinates like 60 46.123 (degrees minutes) or 60.76872 work.")
lat_in = input("Anchor latitude, or just press Enter to use current GPS: ").strip()
if lat_in:
    lat = parse_coord(lat_in, False)
    lon = ask("Anchor longitude (West assumed), e.g. 147 54.210: ",
              lambda s: parse_coord(s, True))
else:
    print("Getting GPS fix...", flush=True)
    fix = None
    while not fix or fix[2] > MAX_ACC_M:
        fix = get_fix()
        if fix:
            print("Accuracy %d ft" % (fix[2] * FT), flush=True)
    lat, lon = fix[0], fix[1]
radius_ft = ask("Alarm radius in feet: ", float)
print("Anchor at %.5f, %.5f. Radius %d ft." % (lat, lon, radius_ft), flush=True)

outside = 0
last_good = time.time()
quiet_until = 0
rounds = 0
alarming = False
max_d = 0
status("Anchor alarm running", "Waiting for GPS. Radius %d ft" % radius_ft)

while True:
    if os.path.exists(ACK):
        os.remove(ACK)
        quiet_until = time.time() + SNOOZE_MIN * 60
        rounds = 0
        run("termux-notification-remove", "anchoralarm")
        print("Silenced for %d minutes" % SNOOZE_MIN, flush=True)
    fix = get_fix()
    now = time.time()
    reason = None
    if fix and fix[2] <= MAX_ACC_M:
        last_good = now
        d_ft = dist_m(lat, lon, fix[0], fix[1]) * FT
        max_d = max(max_d, d_ft)
        outside = outside + 1 if d_ft > radius_ft else 0
        print(time.strftime("%H:%M:%S"), "%d ft from anchor, GPS +/- %d ft"
              % (d_ft, fix[2] * FT), flush=True)
        status("%d ft from anchor (limit %d)" % (d_ft, radius_ft),
               "Max %d ft. GPS +/- %d ft. Updated %s"
               % (max_d, fix[2] * FT, time.strftime("%H:%M")))
        if outside >= CONFIRM:
            reason = "Dragging. %d feet from anchor" % d_ft
    elif now - last_good > GPS_LOST_MIN * 60:
        reason = "GPS signal lost"
    if reason and now >= quiet_until:
        alarming = True
        alarm_round(reason)
        rounds += 1
        if rounds >= ALARM_ROUNDS:
            rounds = 0
            quiet_until = time.time() + REPEAT_MIN * 60
        continue
    if not reason and alarming:
        run("termux-notification-remove", "anchoralarm")
        alarming = False
        rounds = 0
    time.sleep(CHECK_SEC)
