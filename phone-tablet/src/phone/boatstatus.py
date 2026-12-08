import os, subprocess, threading, time
HOME = os.path.expanduser("~")
NAMES = ["wind", "anchor"]

def _path(name):
    return os.path.join(HOME, "." + name + "_status")

VOL_MARK = os.path.join(HOME, ".alarm_volume_set")

def session_volume(level):
    """Set the alarm volume once per session. Volume-button changes are kept after that,
    until both alarms are stopped."""
    if os.path.exists(VOL_MARK):
        return
    try:
        subprocess.run(["termux-volume", "alarm", str(level)], timeout=30)
        open(VOL_MARK, "w").close()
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


DASH_CHECK_SEC = 60   # how often the wind and anchor alarms check that the dashboard server is up

def _dash_running():
    return subprocess.run(["pgrep", "-f", "dash.py"], capture_output=True).returncode == 0

def _dash_keeper():
    missing = 0
    while True:
        time.sleep(DASH_CHECK_SEC)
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
