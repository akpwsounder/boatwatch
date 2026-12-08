import os, socket, struct, fcntl, subprocess, json, urllib.request
import concurrent.futures as cf

# Tablet-Dashboard: finds the boat phone (hotspot or house Wi-Fi), then opens its dashboard.
# Checks the saved address first and scans the network only if the phone is not there.
H = os.path.expanduser("~")
IPF = os.path.join(H, ".phone_ip")
PORT = 8081

def toast(msg):
    print(msg, flush=True)
    try:
        subprocess.run(["termux-toast", "-g", "middle", msg], timeout=15)
    except Exception:
        pass

def my_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for name in ("wlan0", "wlan1", "swlan0"):
        try:
            res = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name.encode()))
            return socket.inet_ntoa(res[20:24])
        except OSError:
            pass
    return None

def is_phone(ip):
    try:
        with urllib.request.urlopen("http://%s:%d/status" % (ip, PORT), timeout=3) as r:
            json.loads(r.read())
            return ip
    except Exception:
        return None

def port_open(ip):
    try:
        with socket.create_connection((ip, PORT), timeout=0.6):
            return ip
    except OSError:
        return None

def find_phone(me):
    try:
        ip = open(IPF).read().strip()
        if ip and is_phone(ip):
            return ip
    except OSError:
        pass
    base = me.rsplit(".", 1)[0]
    ips = ["%s.%d" % (base, n) for n in range(1, 255) if "%s.%d" % (base, n) != me]
    with cf.ThreadPoolExecutor(64) as ex:
        for ip in ex.map(port_open, ips):
            if ip and is_phone(ip):
                open(IPF, "w").write(ip)
                return ip
    return None

me = my_ip()
if not me:
    toast("Tablet not on Wi-Fi. Join the boat hotspot or the house Wi-Fi, then try again")
else:
    toast("Looking for the boat phone...")
    ip = find_phone(me)
    if ip:
        subprocess.run(["termux-open-url", "http://%s:%d" % (ip, PORT)])
    else:
        toast("Boat phone not found on this network (tablet %s). Is the tablet on the same Wi-Fi "
              "as the phone, and is the dashboard or an alarm running on the phone?" % me)
