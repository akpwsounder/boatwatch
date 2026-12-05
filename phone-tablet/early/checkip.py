import subprocess, re, os
saved = os.path.expanduser("~/.console_target_ip")
out = subprocess.run(["ip", "-4", "addr"], capture_output=True, text=True).stdout
ip = None
for line in out.splitlines():
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/\d+.*\b(swlan0|ap0|wlan1)\b", line)
    if m:
        ip = m.group(1)
def show(title, msg):
    subprocess.run(["termux-dialog", "confirm", "-t", title, "-i", msg], capture_output=True)
if not ip:
    show("Hotspot not found", "Turn on the hotspot, then try again.")
elif not os.path.exists(saved):
    open(saved, "w").write(ip)
    show("Saved", "Hotspot IP %s saved as the console's target. Make sure the console's Customized server is set to it." % ip)
else:
    old = open(saved).read().strip()
    if old == ip:
        show("All good", "Hotspot IP %s matches the console setting." % ip)
    else:
        open(saved, "w").write(ip)
        show("IP CHANGED", "Hotspot IP is now %s (console was set to %s). Update the console's Customized server IP, or no wind data will arrive." % (ip, old))
