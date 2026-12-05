import os, csv, time
START = time.strftime("%Y-%m-%d_%H%M%S")

def _dir():
    shared = os.path.expanduser("~/storage/shared")
    d = os.path.join(shared, "BoatLog") if os.path.isdir(shared) else os.path.expanduser("~/boatlog")
    os.makedirs(d, exist_ok=True)
    return d

def num(v, nd=1):
    return "" if v is None else round(v, nd)

def log(kind, header, row):
    try:
        path = os.path.join(_dir(), "%s_%s.csv" % (kind, START))
        new = not os.path.exists(path)
        with open(path, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "unix"] + header)
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), int(time.time())] + row)
    except Exception as e:
        print("log failed:", e, flush=True)


def recent_anchor_dist(window=60):
    """Largest distance from the anchor (ft) logged in the last `window` seconds, or None."""
    import glob
    files = glob.glob(os.path.join(_dir(), "anchor_*.csv"))
    if not files:
        return None
    newest = max(files, key=os.path.getmtime)
    cutoff = time.time() - window
    best = None
    try:
        with open(newest, newline="") as f:
            for r in csv.DictReader(f):
                try:
                    if int(r["unix"]) >= cutoff:
                        d = float(r["dist_ft"])
                        best = d if best is None else max(best, d)
                except (KeyError, ValueError):
                    pass
    except OSError:
        return None
    return best
