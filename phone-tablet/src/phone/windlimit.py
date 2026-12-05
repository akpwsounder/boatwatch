import subprocess, json, os, re

# Wind-Set: type new wind alarm limits. Changes a running wind alarm, or starts one.
LF = os.path.expanduser("~/.wind_limits")

def toast(msg):
    subprocess.run(["termux-toast", msg])

try:
    cur = open(LF).read().strip()
except OSError:
    cur = ""
running = subprocess.run(["pgrep", "-f", "wind.py"], capture_output=True).returncode == 0
hint = cur if running and cur and cur != "monitor" else "15 10"
try:
    out = subprocess.run(["termux-dialog", "text", "-t", "Wind alarm: gust, then sustained (kt)", "-i", hint],
                         capture_output=True, text=True, timeout=120).stdout
    d = json.loads(out)
except Exception:
    d = {}
if d.get("code") != -1:
    raise SystemExit
nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", d.get("text", ""))]
if len(nums) != 2:
    toast("Enter two numbers, like 18 12")
    raise SystemExit
g, s = nums
if running and cur and cur != "monitor":
    open(LF, "w").write("%g %g" % (g, s))
    toast("Wind alarm now %g kt gust or %g kt sustained" % (g, s))
else:
    subprocess.run(["pkill", "-f", "wind.py"])
    if subprocess.run(["pgrep", "-f", "watchdog.py"], capture_output=True).returncode != 0:
        subprocess.Popen(["nohup", "python", os.path.expanduser("~/watchdog.py")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    subprocess.Popen(["bash", "-c",
        "rm -f ~/.hb_wind; termux-wake-lock; "
        "python ~/fixip.py --quiet; nohup python ~/wind.py %g %g > ~/wind_custom.log 2>&1 &" % (g, s)])
    toast("Starting wind alarm: %g kt gust or %g kt sustained" % (g, s))
