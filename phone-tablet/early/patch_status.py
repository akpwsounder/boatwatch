import os
H = os.path.expanduser("~")
patches = {
    "wind.py": [
        ('''def show_status(title, content):
    bg("termux-notification", "--id", "windstatus", "--title", title,
       "--content", content, "--ongoing", "--alert-once", "--priority", "low")''',
         '''import boatstatus
def show_status(title, content):
    threading.Thread(target=boatstatus.update, args=("wind", title, content), daemon=True).start()'''),
        ('"Wind %s kt, gust %s kt"', '"Wind %s G%s kt"'),
        ('show_status("Wind alarm running",', 'show_status("Wind waiting",'),
    ],
    "anchor.py": [
        ('''def status(title, content):
    bg("termux-notification", "--id", "anchorstatus", "--title", title,
       "--content", content, "--ongoing", "--alert-once", "--priority", "low")''',
         '''import boatstatus
def status(title, content):
    threading.Thread(target=boatstatus.update, args=("anchor", title, content), daemon=True).start()'''),
        ('"%d ft from anchor (limit %d)"', '"Anchor %d ft (limit %d)"'),
        ('status("Anchor alarm running",', 'status("Anchor waiting",'),
    ],
}
for fname, reps in patches.items():
    p = os.path.join(H, fname)
    s = open(p).read()
    for old, new in reps:
        if old in s:
            s = s.replace(old, new)
        elif new in s:
            pass
        else:
            print("NOT FOUND in", fname, ":", old.splitlines()[0])
    open(p, "w").write(s)
    print("Updated", fname)
