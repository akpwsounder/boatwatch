import sys, os, subprocess, json
sys.path.insert(0, os.path.expanduser("~"))
import boatlog
FIT_BUFFER = 25   # feet added to the boat's current distance for "fit"
p = os.path.expanduser("~/.anchor_radius")

def toast(msg):
    subprocess.run(["termux-toast", msg])

try:
    r = float(open(p).read())
except Exception:
    toast("Anchor alarm is not running")
    sys.exit()

if sys.argv[1] == "fit":
    d = boatlog.recent_anchor_dist(60)
    if d is None:
        toast("No recent GPS distance from the anchor. Try again in a minute.")
        sys.exit()
    new = d + FIT_BUFFER
elif sys.argv[1] == "set":
    try:
        out = subprocess.run(["termux-dialog", "text", "-n", "-t", "Anchor radius in feet",
                              "-i", "now %d ft" % r],
                             capture_output=True, text=True, timeout=120).stdout
        d = json.loads(out)
        if d.get("code") != -1:
            sys.exit()
        new = float(d["text"])
    except (ValueError, KeyError, json.JSONDecodeError, subprocess.TimeoutExpired):
        toast("No change, radius still %d ft" % r)
        sys.exit()
else:
    new = r + float(sys.argv[1])

new = max(5, new)
open(p, "w").write(str(new))
toast("Anchor radius now %d ft" % new)
