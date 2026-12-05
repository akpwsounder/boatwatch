import os
H = os.path.expanduser("~")
T = '"am", "start", "-a", "android.intent.action.SET_TIMER", "--ei", "android.intent.extra.alarm.LENGTH", "2", "--ez", "android.intent.extra.alarm.SKIP_UI", "true"'
patches = {
    "wind.py": ('        reason = ". ".join(reasons)\n        alarming = True\n',
                '        reason = ". ".join(reasons)\n        if rounds == 0:\n            run(' + T + ')\n        alarming = True\n'),
    "anchor.py": ('    if reason and now >= quiet_until:\n        alarming = True\n',
                  '    if reason and now >= quiet_until:\n        if rounds == 0:\n            run(' + T + ')\n        alarming = True\n'),
}
for fname, (old, new) in patches.items():
    p = os.path.join(H, fname)
    s = open(p).read()
    if new in s:
        print("Already done:", fname)
        continue
    if old in s:
        open(p, "w").write(s.replace(old, new, 1))
        print("Updated", fname)
    else:
        print("NOT FOUND in", fname)
