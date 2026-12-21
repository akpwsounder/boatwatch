"""Shared by the wind alarm, anchor alarm and watchdog: the status notification, alarm
volume, sounding an alarm, and keeping the dashboard server running."""
import os, subprocess, threading, time, json
import settings
HOME = os.path.expanduser("~")

# Starts a 2 second Clock timer, which rings the phone and buzzes a Galaxy watch or band.
BAND_TIMER = ["am", "start", "-a", "android.intent.action.SET_TIMER", "--ei",
              "android.intent.extra.alarm.LENGTH", "2", "--ez", "android.intent.extra.alarm.SKIP_UI", "true"]

def run(*cmd, timeout=30):
    """Runs a Termux command. Returns what it printed, or "" if it failed."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        print("command failed:", cmd[0], e, flush=True)
        return ""

def alarm_state(path, reason):
    """Shares a sounding alarm with the dashboard and the tablets through a file. None clears it."""
    try:
        if reason:
            open(path, "w").write(reason)
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass

def sound_alarm(nid, title, spoken, reason, ack, first_round):
    """One round of an alarm, about 10 seconds: a notification with a Silence button (which
    creates the `ack` file), forced vibration and the reason spoken on the alarm channel.
    The first round of a burst also buzzes the watch band."""
    if first_round:
        run(*BAND_TIMER)
    run("termux-notification", "--id", nid, "--title", title,
        "--content", reason, "--priority", "max", "--vibrate", "500,1000,500", "--sound",
        "--button1", "Silence", "--button1-action", "touch " + ack)
    run("termux-vibrate", "-d", "1500", "-f")
    session_volume(settings.get("alarm_volume"))   # undo anything that raised it, before speaking
    run("termux-tts-speak", "-s", "ALARM", spoken + " " + reason)

RECENT_SEC = 300

def silence_counts(alarming, last_sounded):
    """Silence-All reaches every alarm, but only quiets one that is alarming or sounded in the
    last 5 minutes (a gust can pass before you reach the phone). Otherwise silencing a gust
    would also mute dragging, or an alarm started later."""
    return alarming or time.time() - last_sounded < RECENT_SEC

NAMES = ["wind", "anchor"]

def _path(name):
    return os.path.join(HOME, "." + name + "_status")

VOL_MARK = os.path.join(HOME, ".alarm_volume_set")

def _alarm_volume_now():
    try:
        for s in json.loads(run("termux-volume", timeout=20)):
            if s.get("stream") == "alarm":
                return int(s["volume"])
    except Exception:
        pass
    return None

def session_volume(level):
    """Sets the alarm volume when the first alarm starts, and checks it again at the start
    of every alarm burst:
      - the Alarm volume setting was changed: use the new setting
      - something else raised the volume (like the Clock timer that buzzes the band): put it back
      - you turned it down with the volume buttons during an alarm: keep yours
    Cleared when all alarms are stopped, so the next start uses the setting again."""
    try:
        mark = json.load(open(VOL_MARK))
    except Exception:
        mark = None
    now = _alarm_volume_now()
    if mark is None or mark.get("setting") != level:
        target = level
    elif now is not None and now > mark.get("set", level):
        target = mark["set"]              # raised by something else
    elif now is not None and now < mark.get("set", level):
        mark["set"] = now                 # turned down by hand: keep it
        target = None
    else:
        target = None
    try:
        if target is not None:
            subprocess.run(["termux-volume", "alarm", str(target)], timeout=30)
            mark = {"setting": level, "set": target}
        with open(VOL_MARK, "w") as f:
            json.dump(mark, f)
    except Exception as e:
        print("volume set failed:", e, flush=True)

def update(name, title, content):
    tmp = _path(name) + ".tmp"
    with open(tmp, "w") as f:
        f.write(title + "\n" + content)
    os.replace(tmp, _path(name))
    refresh()

def clear(name):
    try:
        os.remove(_path(name))
    except FileNotFoundError:
        pass
    refresh()

def refresh():
    titles, contents = [], []
    for n in NAMES:
        try:
            with open(_path(n)) as f:
                t, _, c = f.read().partition("\n")
            titles.append(t)
            contents.append(c)
        except FileNotFoundError:
            pass
    try:
        if titles:
            subprocess.run(["termux-notification", "--id", "boatstatus",
                            "--title", " | ".join(titles), "--content", "\n".join(contents),
                            "--ongoing", "--alert-once", "--priority", "low"], timeout=30)
        else:
            subprocess.run(["termux-notification-remove", "boatstatus"], timeout=30)
    except Exception as e:
        print("status update failed:", e, flush=True)



def _dash_running():
    return subprocess.run(["pgrep", "-f", "dash.py"], capture_output=True).returncode == 0

def _dash_keeper():
    missing = 0
    while True:
        time.sleep(settings.get("dash_check_sec"))   # how often to check the dashboard server is up
        try:
            if _dash_running():
                missing = 0
                continue
            missing += 1
            if missing < 2:   # gone on two checks in a row, so a restart by hand isn't interrupted
                continue
            missing = 0
            if subprocess.run(["pgrep", "-f", "dash.py"], capture_output=True).returncode == 0:
                continue
            log = open(os.path.join(HOME, "dash.log"), "a")
            log.write(time.strftime("%Y-%m-%d %H:%M:%S") + " dashboard server was not running, restarted\n")
            log.flush()
            subprocess.Popen(["python", os.path.join(HOME, "dash.py")], stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
            print(time.strftime("%I:%M:%S %p").lstrip("0"), "dashboard server restarted", flush=True)
        except Exception as e:
            print("dashboard check failed:", e, flush=True)

def keep_dash_running():
    """Restart the dashboard server (dash.py) if Android or a crash stops it."""
    threading.Thread(target=_dash_keeper, daemon=True).start()
