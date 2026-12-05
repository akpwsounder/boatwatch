import os, subprocess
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
