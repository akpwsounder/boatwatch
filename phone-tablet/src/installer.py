# BOATWATCH_SETUP: installs BoatWatch on the phone.
#   Phone:   python bw-phone-setup.py
#   Tablets: use bw-tablet-setup.py (this file still accepts "tablet" too)
# Safe to run again to update: your old files are saved to a backup folder first.
import os, re, sys, glob, shutil, time, base64, subprocess
VERSION = None   # filled in by build/build.py from src/VERSION
H = os.path.expanduser("~")
SC = os.path.join(H, ".shortcuts")
TK = os.path.join(SC, "tasks")
ID = os.path.join(SC, "icons")
FILES = {}      # filled in by build/build.py: the scripts in src/phone/, by file name
EXTRA = {}      # filled in by build/build.py: src/phone/extra/ (restore.sh, RESTORE.txt)
WEB = {}        # filled in by build/build.py: src/phone/web/ (dashboard page, style, script, guide), put in ~/bw-web
TABLET = None   # filled in by build/build.py: src/tablet/tablet_watch.py
TABLET_DASH = None   # filled in by build/build.py: src/tablet/tablet_dash.py
ICONS = {}      # filled in by build/build.py: src/icons/*.png, base64
SB = "#!/data/data/com.termux/files/usr/bin/bash\n"
WD = "pgrep -f watchdog.py >/dev/null || (nohup python ~/watchdog.py >/dev/null 2>&1 &)\n"
DASH = "pgrep -f dash.py >/dev/null || (nohup python ~/dash.py >/dev/null 2>&1 &)\n"
STOP_TAIL = ("if ! pgrep -f 'wind.py|anchor.py' >/dev/null; then\n"
             "  pkill -f watchdog.py\n  termux-notification-remove watchdogalarm\n"
             "  rm -f ~/.alarm_volume_set ~/.alarm_watchdog\n"
             "  pgrep -f dash.py >/dev/null || termux-wake-unlock\n"   # keep the phone awake while the dashboard runs
             "fi\n")

def btn(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(SB + body)
    os.chmod(path, 0o755)

def icon(name, task=False):
    data = base64.b64decode(ICONS[name])
    os.makedirs(os.path.join(ID, "tasks"), exist_ok=True)
    open(os.path.join(ID, name + ".png"), "wb").write(data)
    if task:
        open(os.path.join(ID, "tasks", name + ".png"), "wb").write(data)

def save_old():
    bk = os.path.join(H, "backup_before_setup_" + time.strftime("%Y%m%d_%H%M%S"))
    found = glob.glob(os.path.join(H, "*.py")) + glob.glob(os.path.join(H, "*.sh"))
    if found or os.path.isdir(SC):
        os.makedirs(bk, exist_ok=True)
        for p in found:
            shutil.copy2(p, bk)
        if os.path.isdir(SC):
            shutil.copytree(SC, os.path.join(bk, "shortcuts"), dirs_exist_ok=True)
        if os.path.isdir(os.path.join(H, "bw-web")):
            shutil.copytree(os.path.join(H, "bw-web"), os.path.join(bk, "bw-web"), dirs_exist_ok=True)
        print("Previous files saved in", bk)

def storage():
    if not os.path.isdir(os.path.join(H, "storage", "shared")):
        print("Asking for storage access (for logs and backups). Tap Allow on the pop-up.")
        subprocess.run(["termux-setup-storage"])
        time.sleep(4)

def phone():
    save_old()
    for n, t in list(FILES.items()) + list(EXTRA.items()):
        open(os.path.join(H, n), "w").write(t)
    os.chmod(os.path.join(H, "restore.sh"), 0o755)
    os.makedirs(os.path.join(H, "bw-web"), exist_ok=True)
    for n, t in WEB.items():
        open(os.path.join(H, "bw-web", n), "w").write(t)
    print("Installed %d scripts" % len(FILES))
    # Alarms stopped by hand (like the pkill line before an update) leave their heartbeat files.
    # Clear them so the watchdog doesn't report those alarms as crashed.
    def alive(n):
        return subprocess.run(["pgrep", "-f", n], capture_output=True).returncode == 0
    if not alive("wind.py") and not alive("anchor.py"):
        for f in (".hb_wind", ".hb_anchor", ".alarm_wind", ".alarm_anchor", ".alarm_watchdog"):
            try:
                os.remove(os.path.join(H, f))
            except OSError:
                pass
        if alive("watchdog.py"):
            subprocess.run(["pkill", "-f", "watchdog.py"])
            subprocess.run(["termux-notification-remove", "watchdogalarm"])
            print("Stopped the watchdog (no alarms running)")
    limits = {("10", "5"), ("15", "10"), ("20", "15"), ("25", "20"), ("30", "25")}
    for p in glob.glob(os.path.join(SC, "Wind-*")):
        m = re.search(r"python ~/wind.py (\S+) (\S+)", open(p).read())
        if m and not os.path.basename(p).startswith("Wind-Test"):
            limits.add((m.group(1), m.group(2)))
        if os.path.basename(p) != "Wind-Stop":
            os.remove(p)
    # Main buttons
    btn(os.path.join(TK, "Boat-Watch"),
        "for i in $(seq 1 20); do [ -e ~/.bw_shutting_down ] || break; sleep 0.5; done\n"   # let a Shut down finish first
        "rm -f ~/.bw_shutting_down\n"
        "termux-wake-lock\n" + DASH +
        "for i in 1 2 3 4 5 6 7 8 9 10; do curl -s -o /dev/null localhost:8081/status && break; sleep 0.5; done\n"
        "termux-open-url http://localhost:8081\n")
    icon("Boat-Watch", task=True)
    btn(os.path.join(TK, "Silence-All"), "touch ~/wind_ack ~/anchor_ack ~/watchdog_ack\ntermux-toast 'Silenced what was sounding. Other alarms stay on'\n")
    icon("Silence-All", task=True)
    # Drop-Anchor: one tap as the anchor goes down. Marks the GPS position with a wide
    # temporary radius; set the real radius in the dashboard after backing down.
    btn(os.path.join(TK, "Drop-Anchor"), "termux-wake-lock\n" + DASH +
        "for i in 1 2 3 4 5 6 7 8 9 10; do curl -s -o /dev/null localhost:8081/status && break; sleep 0.5; done\n"
        "r=$(curl -s -d action=drop localhost:8081/control)\n"
        "if echo \"$r\" | grep -q '\"confirm\"'; then\n"
        "  a=$(termux-dialog confirm -t 'Drop anchor here?' -i 'An anchor alarm is already running. Move the anchor to the boat'\\''s current position?')\n"
        "  echo \"$a\" | grep -q '\"yes\"' || { termux-toast 'Anchor not moved'; exit 0; }\n"
        "  r=$(curl -s -d action=drop -d force=1 localhost:8081/control)\n"
        "fi\n"
        "termux-vibrate -d 300\n"
        "termux-toast -g bottom \"$(echo \"$r\" | sed 's/.*\"msg\": *\"//; s/\"}$//')\"\n")
    icon("Drop-Anchor", task=True)
    # Anchor-Fit: after backing down, sets the radius to the boat's distance plus the fit margin
    btn(os.path.join(TK, "Anchor-Fit"), "python ~/radius.py fit\n")
    icon("Anchor-Fit", task=True)
    # Optional buttons
    for g, s in sorted(limits, key=lambda x: (float(x[0]), float(x[1]))):
        btn(os.path.join(SC, "Wind-%s-%s" % (g, s)), "pkill -f wind.py\ntermux-wake-lock\n" + WD + DASH +
            "python ~/fixip.py --quiet\npython ~/wind.py %s %s\n" % (g, s))
        if "Wind-%s-%s" % (g, s) in ICONS:
            icon("Wind-%s-%s" % (g, s))
    btn(os.path.join(SC, "Wind-Test-0-0"), "pkill -f wind.py\ntermux-wake-lock\n" + WD + DASH +
        "python ~/fixip.py --quiet\npython ~/wind.py 0 0\n")
    btn(os.path.join(SC, "Wind-Monitor"), "pkill -f wind.py\nrm -f ~/.hb_wind\n"
        "pgrep -f anchor.py >/dev/null || { pkill -f watchdog.py; termux-notification-remove watchdogalarm; }\n"
        + DASH + "termux-wake-lock\npython ~/fixip.py --quiet\npython ~/wind.py monitor\n")
    btn(os.path.join(SC, "Wind-Stop"), "pkill -f wind.py\nrm -f ~/.hb_wind ~/.resume_wind ~/.wind_limits ~/.alarm_wind\n"
        "termux-notification-remove windalarm\ntermux-notification-remove windstatus\n"
        "termux-notification-remove wxadvisory\ntermux-notification-remove winddata\nrm -f ~/.wx_state\n"
        "cd ~ && python -c \"import boatstatus; boatstatus.clear('wind')\"\n" + STOP_TAIL + "echo Wind alarm stopped\n")
    btn(os.path.join(SC, "Anchor-Set"), "pkill -f anchor.py\ntermux-wake-lock\n" + WD + DASH + "python ~/anchor.py\n")
    btn(os.path.join(SC, "Anchor-Stop"), "pkill -f anchor.py\nrm -f ~/.anchor_radius ~/.anchor_pos ~/.hb_anchor ~/.resume_anchor ~/.alarm_anchor\n"
        "termux-notification-remove anchoralarm\ntermux-notification-remove anchorstatus\n"
        "cd ~ && python -c \"import boatstatus; boatstatus.clear('anchor')\"\n" + STOP_TAIL + "echo Anchor alarm stopped\n")
    btn(os.path.join(SC, "Boat-Dashboard"), "termux-wake-lock\npkill -f dash.py\n(sleep 2; termux-open-url http://localhost:8081) &\npython ~/dash.py\n")
    btn(os.path.join(SC, "Fix-IP"), "python ~/fixip.py\necho\nread -p 'Press Enter to close' x\n")
    btn(os.path.join(SC, "Compass-Cal"), "python ~/compass_cal.py\n")
    btn(os.path.join(TK, "Radius+5"), "python ~/radius.py 5\n")
    btn(os.path.join(TK, "Radius-5"), "python ~/radius.py -5\n")
    btn(os.path.join(TK, "Radius-Set"), "python ~/radius.py set\n")
    btn(os.path.join(TK, "Radius-Fit"), "python ~/radius.py fit\n")
    btn(os.path.join(TK, "Wind-Set"), "python ~/windlimit.py\n")
    btn(os.path.join(TK, "Backup"), 'd=~/storage/shared/BoatBackup\nmkdir -p "$d"\n'
        'f="$d/boatwatch-$(date +%Y-%m-%d_%H%M).tar.gz"\n'
        'cd ~ && tar -czf "$f" *.py .shortcuts $(ls -d bw-web .bw_settings.json .compass_offset .console_ip .house_wifi .anchor_last 2>/dev/null) '
        '&& cp ~/restore.sh ~/RESTORE.txt "$d"/ && termux-toast "Backup saved" || termux-toast "Backup failed"\n')
    for n in ("Wind-Monitor", "Wind-Test-0-0", "Wind-Stop", "Anchor-Set", "Anchor-Stop", "Boat-Dashboard", "Fix-IP", "Compass-Cal"):
        icon(n)
    for n in ("Radius+5", "Radius-5", "Radius-Set", "Radius-Fit", "Wind-Set", "Backup"):
        icon(n, task=True)
    for old in [os.path.join(TK, "Fix-IP"), os.path.join(TK, "Compass-Cal"), os.path.join(TK, "Check-IP"),
                os.path.join(SC, "Radius-Set"), os.path.join(SC, "Boat-Help"),
                os.path.join(H, ".termux", "boot", "boatwatch")]:
        if os.path.exists(old):
            os.remove(old)
    print()
    print("BoatWatch is installed (version %s)." % VERSION)
    print("Add four buttons to your home screen: long-press > Widgets > Termux:Widget,")
    print("open tasks/ and choose Boat-Watch, then again for Silence-All, Drop-Anchor and Anchor-Fit.")
    print("Tap Boat-Watch to open the dashboard, then the three lines (Setup and tools) > Run system check.")

def tablet():
    open(os.path.join(H, "tablet_watch.py"), "w").write(TABLET)
    btn(os.path.join(SC, "Tablet-Watch"), "pkill -f tablet_watch.py\ntermux-wake-lock\npython ~/tablet_watch.py\n")
    btn(os.path.join(SC, "Tablet-Stop"), "pkill -f tablet_watch.py\ntermux-notification-remove tabletstatus\n"
        "termux-wake-unlock\necho Tablet monitor stopped\n")
    open(os.path.join(H, "tablet_dash.py"), "w").write(TABLET_DASH)
    btn(os.path.join(SC, "Tablet-Dashboard"), "python ~/tablet_dash.py\n")
    for n in ("Tablet-Watch", "Tablet-Stop", "Tablet-Dashboard"):
        icon(n)
    print("BoatWatch tablet monitor installed (version %s)." % VERSION)
    print("Join the phone's hotspot, then add Tablet-Watch and Tablet-Dashboard to the home screen.")

storage()
if len(sys.argv) > 1 and sys.argv[1] == "tablet":
    tablet()
else:
    phone()
