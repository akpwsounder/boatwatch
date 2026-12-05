import subprocess, json, math, time

def heading():
    out = subprocess.run(["termux-sensor", "-s", "Rotation Vector", "-n", "2"],
                         capture_output=True, text=True, timeout=20).stdout
    vals = None
    for block in out.replace("}\n{", "}\x00{").split("\x00"):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        for k, v in d.items():
            if "Game" not in k and v.get("values"):
                vals = v["values"]
    if not vals:
        return None
    x, y, z = vals[0], vals[1], vals[2]
    w = vals[3] if len(vals) > 3 else math.sqrt(max(0.0, 1 - x*x - y*y - z*z))
    r01 = 2*x*y - 2*z*w
    r11 = 1 - 2*x*x - 2*z*z
    r22 = 1 - 2*x*x - 2*y*y
    top = (math.degrees(math.atan2(r01, r11)) + 360) % 360  # direction the top of the phone points
    tilt = math.degrees(math.acos(max(-1, min(1, abs(r22)))))
    return top, tilt

while True:
    h = heading()
    if h:
        print("Top of phone points to %3d deg magnetic   (tilt from flat: %2d deg)" % h, flush=True)
    else:
        print("No reading", flush=True)
    time.sleep(2)
