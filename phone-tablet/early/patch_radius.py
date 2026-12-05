import os
p = os.path.expanduser("~/anchor.py")
s = open(p).read()
reps = [
    ('ACK = os.path.expanduser("~/anchor_ack")\n',
     'ACK = os.path.expanduser("~/anchor_ack")\nRADIUS_FILE = os.path.expanduser("~/.anchor_radius")\n'),
    ('outside = 0\nlast_good = time.time()\n',
     'open(RADIUS_FILE, "w").write(str(radius_ft))\noutside = 0\nlast_good = time.time()\n'),
    ('    fix = get_fix()\n    now = time.time()\n',
     '    try:\n        radius_ft = float(open(RADIUS_FILE).read())\n    except (OSError, ValueError):\n        pass\n    fix = get_fix()\n    now = time.time()\n'),
]
for old, new in reps:
    if new in s:
        continue
    if old in s:
        s = s.replace(old, new, 1)
    else:
        print("NOT FOUND:", old.strip().splitlines()[0])
open(p, "w").write(s)
print("Updated anchor.py")
