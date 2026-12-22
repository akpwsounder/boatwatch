"""Build both installers from the readable source in phone-tablet/src/.

    python build/build.py

phone-tablet/src/ is the real code. Edit the files there:
    src/VERSION              the version number, like 2026-12-08g
    src/installer.py         what the installer does (copies scripts, makes buttons)
    src/phone/*.py           the phone scripts (alarms, dashboard, ...)
    src/phone/settings.py    every adjustable setting, with its default and range
    src/phone/web/           the dashboard page (dash.html, dash.css, dash.js) and guide (help.html)
    src/phone/extra/         restore.sh and RESTORE.txt
    src/tablet/*.py          the tablet scripts
    src/icons/*.png          the home screen button icons

This packs them into the two files people download:
    phone-tablet/bw-phone-setup.py    everything, for the phone
    phone-tablet/bw-tablet-setup.py   only the tablet part
Never edit those two by hand: the next build overwrites them.
"""
import ast, base64, glob, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PH = os.path.join(ROOT, "phone-tablet")
SRC = os.path.join(PH, "src")


def read(*parts):
    with open(os.path.join(SRC, *parts), encoding="utf-8") as f:
        return f.read()


def files_in(folder, pattern="*"):
    """{file name: text} for the files in a src/ folder, sorted by name."""
    return {os.path.basename(p): read(folder, os.path.basename(p))
            for p in sorted(glob.glob(os.path.join(SRC, folder, pattern))) if os.path.isfile(p)}


def icons():
    out = {}
    for p in sorted(glob.glob(os.path.join(SRC, "icons", "*.png"))):
        with open(p, "rb") as f:
            out[os.path.basename(p)[:-4]] = base64.b64encode(f.read()).decode()
    return out


VERSION = read("VERSION").strip()
if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[a-z]?", VERSION):
    raise SystemExit("src/VERSION should look like 2026-12-08g, not %r" % VERSION)

DATA = {
    "VERSION": VERSION,
    "FILES": files_in("phone", "*.py"),
    "EXTRA": files_in(os.path.join("phone", "extra")),
    "WEB": files_in(os.path.join("phone", "web")),
    "TABLET": read("tablet", "tablet_watch.py"),
    "TABLET_DASH": read("tablet", "tablet_dash.py"),
    "ICONS": icons(),
}
for name, text in list(DATA["FILES"].items()) + [("tablet_watch.py", DATA["TABLET"]), ("tablet_dash.py", DATA["TABLET_DASH"])]:
    compile(text, name, "exec")      # stop here if a script has a syntax error


# ---- Phone installer: src/installer.py with each "filled in by build/build.py" line filled in
def fill(template, data):
    out, done = [], set()
    for line in template.split("\n"):
        m = re.match(r"(\w+) = .*# filled in by build/build\.py", line)
        if m and m.group(1) in data:
            line = "%s = %r" % (m.group(1), data[m.group(1)])
            done.add(m.group(1))
        out.append(line)
    missing = set(data) - done
    if missing:
        raise SystemExit("No 'filled in by build/build.py' line for: " + ", ".join(sorted(missing)))
    return "\n".join(out)


phone = fill(read("installer.py"), DATA)
compile(phone, "bw-phone-setup.py", "exec")
with open(os.path.join(PH, "bw-phone-setup.py"), "w", encoding="utf-8") as f:
    f.write(phone)
print("Built phone-tablet/bw-phone-setup.py, version %s (%d KB)" % (VERSION, len(phone) // 1024))


# ---- Tablet installer: just the tablet part of the phone installer
tree = ast.parse(phone)
keep_vars = ("VERSION", "H", "SC", "ID", "TABLET", "TABLET_DASH", "SB")
keep_funcs = ("btn", "icon", "storage", "tablet")
parts = {}
for node in tree.body:
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in keep_vars:
        parts[node.targets[0].id] = ast.get_source_segment(phone, node)
    elif isinstance(node, ast.FunctionDef) and node.name in keep_funcs:
        parts[node.name] = ast.get_source_segment(phone, node)
missing = [n for n in keep_vars + keep_funcs if n not in parts]
if missing:
    raise SystemExit("Not found in src/installer.py: " + ", ".join(missing))
parts["ICONS"] = "ICONS = %r" % {k: v for k, v in DATA["ICONS"].items() if k.startswith("Tablet-")}

out = [
    "# BOATWATCH_TABLET_SETUP: installs the BoatWatch tablet monitor.",
    "#   Tablet:  python bw-tablet-setup.py",
    "# Built from phone-tablet/src/ by build/build.py. Same version as the phone installer.",
    "# Safe to run again to update.",
    "import os, subprocess, time, base64",
]
out += [parts[n] for n in ("VERSION", "H", "SC", "ID", "TABLET", "TABLET_DASH", "ICONS", "SB")]
out += [""] + [parts[n] + "\n" for n in keep_funcs]
out += ["storage()", "tablet()", ""]
tab = "\n".join(out)
compile(tab, "bw-tablet-setup.py", "exec")
with open(os.path.join(PH, "bw-tablet-setup.py"), "w", encoding="utf-8") as f:
    f.write(tab)
print("Built phone-tablet/bw-tablet-setup.py, version %s (%d KB)" % (VERSION, len(tab) // 1024))


# ---- BoatWatch Pi's Forecasts page: the phone's page with its style and scripts inside it,
# so the Pi needs only one extra file next to bw-pi.py
web = DATA["WEB"]


def pi_page(name, out, scripts):
    page = web[name]
    page = page.replace('<link rel="stylesheet" href="/web/dash.css">', "<style>\n" + web["dash.css"] + "</style>")
    for js in scripts:
        tag = '<script src="/web/%s"></script>' % js
        if tag not in page:
            raise SystemExit(name + " no longer loads " + js)
        page = page.replace(tag, "<script>\n" + web[js].replace("</script", "<\\/script") + "\n</script>")
    page = page.replace(">BoatWatch</a>", ">BoatWatch Pi</a>").replace('<a href="/help">Guide</a>', "")   # the guide is for the phone version, so the menu holds only setup
    page = page.replace("<!DOCTYPE html>", "<!DOCTYPE html>\n<!-- BoatWatch Pi, built by build/build.py from phone-tablet/src/phone/web/%s, version %s -->" % (name, VERSION), 1)
    with open(os.path.join(ROOT, "pi", out), "w", encoding="utf-8") as f:
        f.write(page)
    print("Built pi/%s (%d KB)" % (out, len(page) // 1024))


pi_page("forecast.html", "bw-pi-forecast.html", ("pws-map.js", "imagery.js", "common.js", "wx.js", "forecast.js"))
pi_page("route.html", "bw-pi-route.html", ("pws-map.js", "imagery.js", "common.js", "wx.js", "router.js", "route.js"))
pi_page("map.html", "bw-pi-map.html", ("pws-map.js", "imagery.js", "common.js", "map.js"))


# ---- BoatWatch Pi's satellite imagery: the phone's imagery.py with the page script inside it
img = DATA["FILES"]["imagery.py"] + "\n\n# The dashboard's imagery script (phone/web/imagery.js)\nPAGE_JS = %r\n" % web["imagery.js"]
img = img.replace('"""BoatWatch satellite imagery:', '# Built by build/build.py from phone-tablet/src/phone/imagery.py, version %s\n"""BoatWatch satellite imagery:' % VERSION, 1)
compile(img, "bw-pi-imagery.py", "exec")
with open(os.path.join(ROOT, "pi", "bw-pi-imagery.py"), "w", encoding="utf-8") as f:
    f.write(img)
print("Built pi/bw-pi-imagery.py (%d KB)" % (len(img) // 1024))
