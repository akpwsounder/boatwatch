import json, os, socket, subprocess, time, struct, fcntl
import urllib.request, urllib.parse
import concurrent.futures as cf

# Runs on a tablet. Silent: mirrors the boat phone's status in a notification,
# shows when an alarm is sounding on the phone, and has a Silence button.
# It never makes sound or vibrates. The phone and watch band are the alarms.
H = os.path.expanduser("~")
IPF = os.path.join(H, ".phone_ip")
ACK = os.path.join(H, "tablet_ack")
PORT = 8081
CHECK_SEC = 10

def run(*cmd, timeout=30):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        print("command failed:", cmd[0], e, flush=True)
        return ""

def my_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for name in ("wlan0", "wlan1", "swlan0"):
        try:
            res = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name.encode()))
            return socket.inet_ntoa(res[20:24])
        except OSError:
            pass
    return None

def get_status(ip):
    try:
        with urllib.request.urlopen("http://%s:%d/status" % (ip, PORT), timeout=4) as r:
            return json.loads(r.read())
    except Exception:
        return None

def post(ip, data):
    try:
        req = urllib.request.Request("http://%s:%d/control" % (ip, PORT),
                                     data=urllib.parse.urlencode(data).encode())
        with urllib.request.urlopen(req, timeout=4) as r:
            return json.loads(r.read()).get("msg")
    except Exception:
        return None

def port_open(ip):
    try:
        with socket.create_connection((ip, PORT), timeout=0.6):
            return ip
    except OSError:
        return None

def find_phone():
    try:
        ip = open(IPF).read().strip()
        if get_status(ip):
            return ip
    except OSError:
        pass
    me = my_ip()
    if not me:
        return None
    base = me.rsplit(".", 1)[0]
    ips = ["%s.%d" % (base, n) for n in range(1, 255) if "%s.%d" % (base, n) != me]
    with cf.ThreadPoolExecutor(64) as ex:
        for ip in ex.map(port_open, ips):
            if ip and get_status(ip):
                open(IPF, "w").write(ip)
                return ip
    return None

def show(title, content):
    run("termux-notification", "--id", "tabletstatus", "--title", title, "--content", content,
        "--ongoing", "--alert-once", "--priority", "low",
        "--button1", "Silence alarms", "--button1-action", "touch " + ACK)

ip = None
last = None
print("Tablet monitor running (silent)", flush=True)
while True:
    if os.path.exists(ACK):
        os.remove(ACK)
        m = post(ip, {"action": "silence"}) if ip else None
        run("termux-toast", m or "Could not reach the boat phone")
    st = get_status(ip) if ip else None
    if not st:
        ip = find_phone()
        st = get_status(ip) if ip else None
    if st:
        lines = st.get("status") or [["Boat phone connected", "No wind or anchor alarm running"]]
        alarms = st.get("alarms", {})
        title = " | ".join(t for t, _ in lines)
        content = "\n".join(c for _, c in lines)
        if alarms:
            title = "ALARM: " + "; ".join("%s %s" % (k, v) for k, v in alarms.items())
            content = "Sounding on the phone. Tap Silence alarms to quiet it.\n" + content
        content += "\nUpdated %s, phone %s" % (time.strftime("%I:%M %p").lstrip("0"), ip)
    else:
        title, content = "Not connected to the boat phone", "Check the hotspot and that an alarm or the dashboard is running on the phone. Retrying."
    if (title, content) != last:
        show(title, content)
        last = (title, content)
    time.sleep(CHECK_SEC)
