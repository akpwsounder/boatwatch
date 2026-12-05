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
    r02 = 2*x*z + 2*y*w
    r12 = 2*y*z - 2*x*w
    r22 = 1 - 2*x*x - 2*y*y
    back = (math.degrees(math.atan2(-r02, -r12)) + 360) % 360  # camera side, phone upright
    tilt = math.degrees(math.acos(max(-1, min(1, abs(r22)))))
    return back, tilt

while True:
    h = heading()
    if h:
        print("Camera side points to %3d deg magnetic   (phone tilt from flat: %2d deg)" % h, flush=True)
    else:
        print("No reading", flush=True)
    time.sleep(2)
