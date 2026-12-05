import os
H = os.path.expanduser("~")
patches = {
    "wind.py": [
        ("import boatstatus\n", "import boatstatus, boatlog\n"),
        ('''    print(time.strftime("%H:%M:%S"), "wind", fmt(w), "kt, gust", fmt(g), "kt", flush=True)''',
         '''    boatlog.log("wind", ["wind_kt", "gust_kt", "wind_dir", "temp_f", "baro_inhg", "humidity"],
                [boatlog.num(w), boatlog.num(g), fields.get("winddir", ""), fields.get("tempf", ""),
                 fields.get("baromrelin", ""), fields.get("humidity", "")])
    print(time.strftime("%H:%M:%S"), "wind", fmt(w), "kt, gust", fmt(g), "kt", flush=True)'''),
    ],
    "anchor.py": [
        ("import boatstatus\n", "import boatstatus, boatlog\n"),
        ('''        print(time.strftime("%H:%M:%S"), "%d ft from anchor, GPS +/- %d ft"''',
         '''        boatlog.log("anchor", ["lat", "lon", "accuracy_ft", "dist_ft", "anchor_lat", "anchor_lon", "radius_ft"],
                    [round(fix[0], 6), round(fix[1], 6), boatlog.num(fix[2] * FT), boatlog.num(d_ft),
                     round(lat, 6), round(lon, 6), radius_ft])
        print(time.strftime("%H:%M:%S"), "%d ft from anchor, GPS +/- %d ft"'''),
    ],
}
for fname, reps in patches.items():
    p = os.path.join(H, fname)
    s = open(p).read()
    for old, new in reps:
        if new in s:
            continue
        if old in s:
            s = s.replace(old, new, 1)
        else:
            print("NOT FOUND in", fname, ":", old.strip().splitlines()[0])
    open(p, "w").write(s)
    print("Updated", fname)
