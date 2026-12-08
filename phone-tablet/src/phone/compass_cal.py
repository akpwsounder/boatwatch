import subprocess, json, time, os, sys
sys.path.insert(0, os.path.expanduser("~"))
import nav, settings

# One-time compass calibration. Phone flat, top toward the bow, in its usual spot.
def dialog(kind, title, hint=""):
    args = ["termux-dialog", kind, "-t", title]
    if hint:
        args += ["-i", hint]
    if kind == "text":
        args.insert(2, "-n")
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=300).stdout
        return json.loads(out)
    except Exception:
        return {}

def tell(title, msg):
    dialog("confirm", title, msg)

def wrap(a):
    return (a + 180) % 360 - 180

subprocess.run(["termux-toast", "Reading compass, keep the phone still..."])
hs = []
for i in range(6):
    h = nav.magnetic_heading()
    if h and h[1] <= settings.get("compass_max_tilt"):
        hs.append(h[0])
    time.sleep(1)
if len(hs) < 3:
    tell("Compass not reading", "Lay the phone flat with its top toward the bow and try again.")
    sys.exit()
mag = nav.circ_mean(hs)
old, was_cal = nav.read_offset()

g = nav.gps_fix()
if g and g.get("speed_kt") and g["speed_kt"] >= 4 and g.get("bearing") is not None:
    off = wrap(g["bearing"] - mag)
    ans = dialog("confirm", "Calibrate from GPS course?",
                 "GPS course %d° at %.1f kt, compass %d° magnetic. Offset %+d°. Only accurate if you are "
                 "motoring in a straight line with little current. Save it?"
                 % (g["bearing"], g["speed_kt"], mag, off))
    if ans.get("text") == "yes":
        nav.save_offset(off)
        tell("Compass calibrated", "Offset %+d° saved (was %+d°)." % (off, old))
        sys.exit()

ans = dialog("text", "Bow's TRUE heading now, in degrees",
             "From the chartplotter, a range or a known bearing")
try:
    true_h = float(ans.get("text", ""))
    if ans.get("code") != -1 or not 0 <= true_h <= 360:
        raise ValueError
except ValueError:
    tell("No change", "Compass offset is still %+d°%s." % (old, "" if was_cal else " (not calibrated)"))
    sys.exit()
off = wrap(true_h - mag)
nav.save_offset(off)
tell("Compass calibrated", "Compass reads %d° magnetic, bow is %d° true. Offset %+d° saved." % (mag, true_h, off))
