import sys, os, subprocess
p = os.path.expanduser("~/.anchor_radius")
try:
    r = float(open(p).read())
except Exception:
    subprocess.run(["termux-toast", "Anchor alarm is not running"])
    sys.exit()
r = max(5, r + float(sys.argv[1]))
open(p, "w").write(str(r))
subprocess.run(["termux-toast", "Anchor radius now %d ft" % r])
