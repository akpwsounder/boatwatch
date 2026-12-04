"""Write the scripts packed inside phone-tablet/boatwatch_setup.py out to phone-tablet/src/.

Run from the repository folder after replacing the installer:
    python dev/extract.py
src/ is generated: edit the installer, not these copies.
"""
import ast, os, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PH = os.path.join(ROOT, "phone-tablet")
tree = ast.parse(open(os.path.join(PH, "boatwatch_setup.py"), encoding="utf-8").read())
vals = {}
for node in tree.body:
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        name = node.targets[0].id
        if name in ("VERSION", "FILES", "EXTRA", "TABLET", "TABLET_DASH"):
            vals[name] = ast.literal_eval(node.value)
out = os.path.join(PH, "src")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(os.path.join(out, "phone"))
for fname, text in vals.get("FILES", {}).items():
    open(os.path.join(out, "phone", fname), "w", encoding="utf-8").write(text)
if isinstance(vals.get("EXTRA"), dict):
    os.makedirs(os.path.join(out, "phone", "extra"))
    for fname, text in vals["EXTRA"].items():
        if isinstance(text, str):
            open(os.path.join(out, "phone", "extra", os.path.basename(fname)), "w", encoding="utf-8").write(text)
for key, fname in (("TABLET", "tablet_watch.py"), ("TABLET_DASH", "tablet_dash.py")):
    if isinstance(vals.get(key), str):
        os.makedirs(os.path.join(out, "tablet"), exist_ok=True)
        open(os.path.join(out, "tablet", fname), "w", encoding="utf-8").write(vals[key])
open(os.path.join(out, "VERSION"), "w").write(vals.get("VERSION", "unknown") + "\n")
print("Extracted version", vals.get("VERSION"), "to phone-tablet/src/")
