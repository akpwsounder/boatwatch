import socket, subprocess, re, sys, os
import concurrent.futures as cf

# Points the Ecowitt console's Customized upload at this phone's current IP,
# using Ecowitt's local TCP API (port 45000). Uses the hotspot address when the
# hotspot is on (boat), otherwise the phone's regular Wi-Fi address (home network).
# Works with a hotspot named like the home network: same steps in both places. Reads the settings first and only writes
# if they parse exactly, so an unexpected format changes nothing.
API_PORT = 45000
MY_PORT = 8080
MY_PATH = "/data/report/"
QUIET = "--quiet" in sys.argv
SAVED = os.path.expanduser("~/.console_ip")

def toast(msg):
    print(msg, flush=True)
    try:
        subprocess.run(["termux-toast", "-g", "middle", msg], timeout=15)
    except Exception:
        pass

def fail(msg):
    toast("Fix-IP: " + msg)
    sys.exit(1)

def run_out(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""

HOTSPOT_IFACES = ("swlan0", "ap0", "wlan1", "softap0")
WIFI_IFACES = ("wlan0",)

def iface_ip(names):
    # Ask the kernel directly for an interface's address (no extra packages needed).
    import fcntl, struct
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for name in names:
        try:
            res = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name.encode()))
            return socket.inet_ntoa(res[20:24])
        except OSError:
            pass
    out = run_out(["ip", "-4", "addr"])
    for line in out.splitlines():
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/\d+.*\b(%s)\b" % "|".join(names), line)
        if m:
            return m.group(1)
    return None

def my_ip():
    # Hotspot first (boat). If it is off, the phone's own Wi-Fi (home network).
    ip = iface_ip(HOTSPOT_IFACES)
    if ip:
        return ip, "hotspot"
    ip = iface_ip(WIFI_IFACES)
    if ip:
        return ip, "Wi-Fi"
    return None, None

def has_api(ip):
    try:
        with socket.create_connection((ip, API_PORT), timeout=0.6):
            return ip
    except OSError:
        return None

def find_console(me):
    cands = []
    try:
        cands.append(open(SAVED).read().strip())
    except OSError:
        pass
    out = run_out(["ip", "neigh"])
    cands += re.findall(r"^(\d+\.\d+\.\d+\.\d+) ", out, re.M)
    for ip in cands:
        if ip and ip != me and has_api(ip):
            return ip
    base = me.rsplit(".", 1)[0]
    ips = ["%s.%d" % (base, n) for n in range(1, 255) if "%s.%d" % (base, n) != me]
    with cf.ThreadPoolExecutor(64) as ex:
        for r in ex.map(has_api, ips):
            if r:
                return r
    return None

def packet(cmd, payload=b""):
    body = bytes([cmd, len(payload) + 3]) + payload
    return b"\xff\xff" + body + bytes([sum(body) & 0xFF])

def call(ip, cmd, payload=b""):
    with socket.create_connection((ip, API_PORT), timeout=3) as s:
        s.settimeout(3)
        s.sendall(packet(cmd, payload))
        data = b""
        while True:
            chunk = s.recv(1024)
            if not chunk:
                break
            data += chunk
            if len(data) >= 4 and len(data) >= 2 + data[3]:
                break
    if len(data) < 5 or data[:2] != b"\xff\xff" or data[2] != cmd:
        raise IOError("unexpected reply")
    size = data[3]
    body, chk = data[2:2 + size - 1], data[2 + size - 1]
    if sum(body) & 0xFF != chk:
        raise IOError("bad checksum")
    return data[4:2 + size - 1]

def read_strings(p, n):
    i, out = 0, []
    for _ in range(n):
        k = p[i]
        out.append(p[i + 1:i + 1 + k].decode(errors="replace"))
        i += 1 + k
    return out, i

def parse_cust(p):
    (cid, pw, server), i = read_strings(p, 3)
    if i + 6 != len(p):
        raise ValueError("unexpected settings format")
    return {"id": cid, "pw": pw, "server": server,
            "port": int.from_bytes(p[i:i + 2], "big"),
            "interval": int.from_bytes(p[i + 2:i + 4], "big"),
            "type": p[i + 4], "active": p[i + 5]}

def build_cust(c):
    b = b""
    for k in ("id", "pw", "server"):
        s = c[k].encode()
        b += bytes([len(s)]) + s
    return b + c["port"].to_bytes(2, "big") + c["interval"].to_bytes(2, "big") + bytes([c["type"], c["active"]])

def parse_paths(p):
    paths, i = read_strings(p, 2)
    if i != len(p):
        raise ValueError("unexpected path format")
    return paths

def build_paths(eco, wu):
    e, w = eco.encode(), wu.encode()
    return bytes([len(e)]) + e + bytes([len(w)]) + w

me, net = my_ip()
if not me:
    fail("no network. On the boat turn the hotspot on, at home join the home Wi-Fi, then try again")
print("Phone is on the %s at %s (tablets find it on their own)" % (net, me), flush=True)
console = find_console(me)
if not console:
    fail("console not found on the %s at %s (is it powered and connected?)" % (net, me))
open(SAVED, "w").write(console)

try:
    c = parse_cust(call(console, 0x2A))
    paths = parse_paths(call(console, 0x51))
except Exception as e:
    fail("could not read console settings (%s), nothing changed" % e)

changed = []
if (c["server"], c["port"], c["type"], c["active"]) != (me, MY_PORT, 0, 1):
    new = dict(c, server=me, port=MY_PORT, type=0, active=1)
    if call(console, 0x2B, build_cust(new))[:1] != b"\x00":
        fail("console refused the new server setting")
    changed.append("server %s -> %s" % (c["server"] or "blank", me))
if paths[0] != MY_PATH:
    if call(console, 0x52, build_paths(MY_PATH, paths[1]))[:1] != b"\x00":
        fail("console refused the new path")
    changed.append("path set to " + MY_PATH)

check = parse_cust(call(console, 0x2A))
if check["server"] != me:
    fail("update did not stick, console still sends to " + check["server"])
if changed:
    toast("Fix-IP (%s): console updated (%s). Data should arrive within a minute." % (net, ", ".join(changed)))
elif not QUIET:
    toast("Fix-IP (%s): console already sends to %s:%d, all good" % (net, me, MY_PORT))
else:
    print("Console already sends to %s:%d" % (me, MY_PORT), flush=True)
