import sys, os, subprocess, json
p = os.path.expanduser("~/.anchor_radius")

def toast(msg):
    subprocess.run(["termux-toast", msg])

try:
    r = float(open(p).read())
except Exception:
    toast("Anchor alarm is not running")
    sys.exit()

if sys.argv[1] == "set":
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
