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
