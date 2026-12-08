"""Build phone-tablet/bw-tablet-setup.py from phone-tablet/bw-phone-setup.py.

The tablet installer is the tablet part of the phone installer and nothing else:
the same tablet scripts, icons, buttons and version. Run from the repository folder
after changing the phone installer:
    python dev/build_tablet.py
bw-tablet-setup.py is generated: edit bw-phone-setup.py, not the tablet file.
"""
import ast, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PH = os.path.join(ROOT, "phone-tablet")
src = open(os.path.join(PH, "bw-phone-setup.py"), encoding="utf-8").read()
tree = ast.parse(src)


def segment(node):
    return ast.get_source_segment(src, node)


keep_vars = ("VERSION", "H", "SC", "ID", "TABLET", "TABLET_DASH", "SB")
keep_funcs = ("btn", "icon", "storage", "tablet")
parts = {}
for node in tree.body:
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        name = node.targets[0].id
        if name in keep_vars:
            parts[name] = segment(node)
        elif name == "ICONS":
            icons = ast.literal_eval(node.value)
            parts[name] = "ICONS = " + repr({k: v for k, v in icons.items() if k.startswith("Tablet-")})
    elif isinstance(node, ast.FunctionDef) and node.name in keep_funcs:
        parts[node.name] = segment(node)
missing = [n for n in keep_vars + keep_funcs + ("ICONS",) if n not in parts]
if missing:
    raise SystemExit("Not found in bw-phone-setup.py: " + ", ".join(missing))

out = [
    "# BOATWATCH_TABLET_SETUP: installs the BoatWatch tablet monitor.",
    "#   Tablet:  python bw-tablet-setup.py",
    "# Built from bw-phone-setup.py by dev/build_tablet.py. Same version as the phone installer.",
    "# Safe to run again to update.",
    "import os, subprocess, time, base64",
]
out += [parts[n] for n in ("VERSION", "H", "SC", "ID", "TABLET", "TABLET_DASH", "ICONS", "SB")]
out += [""] + [parts[n] + "\n" for n in keep_funcs]
out += ["storage()", "tablet()", ""]
text = "\n".join(out)
compile(text, "bw-tablet-setup.py", "exec")
open(os.path.join(PH, "bw-tablet-setup.py"), "w", encoding="utf-8").write(text)
print("Built phone-tablet/bw-tablet-setup.py (%d KB)" % (len(text) // 1024))
