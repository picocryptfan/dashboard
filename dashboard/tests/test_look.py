"""The look: no emojis or picture characters anywhere, and every icon and font the program names is there."""
import ast
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
import icons  # noqa: E402

HAVE = {f[:-len("-symbolic.svg")] for f in os.listdir(f"{icons.FOLDER}/Truck/symbolic")}
NAMED = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*(-fill)?")
bad = []


def picture(c):
    """Plain arrows (← ↑ → ↓) are text; dingbats, symbols and emojis are not."""
    n = ord(c)
    return n >= 0x1F000 or 0x2194 <= n <= 0x21FF or 0x2300 <= n <= 0x2BFF or n in (0xFE0F, 0x3030, 0x303D)


def icon_args(call):
    """The parts of a call that name an icon."""
    fn = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
    pos = {"sym": 0, "icon_button": 0, "IconLabel": 0, "set_icon": 0, "button": 3, "face": 2, "ibtn": 4}.get(fn)
    if fn == "draw" and isinstance(call.func, ast.Attribute) and getattr(call.func.value, "id", "") == "icons":
        pos = 1
    if pos is not None and len(call.args) > pos:
        yield call.args[pos]
    for k in call.keywords:
        if k.arg == "icon" or (k.arg == "left" and fn == "row"):
            yield k.value


def words(node):
    if isinstance(node, ast.IfExp):
        yield from words(node.body)
        yield from words(node.orelse)
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value


used = set()
for path in sorted(glob.glob(f"{ROOT}/*.py")):
    name, text = os.path.basename(path), open(path).read()
    for i, line in enumerate(text.splitlines(), 1):
        if any(map(picture, line)):
            bad.append(f"{name}:{i} has a picture character: {line.strip()[:80]}")
        if "-symbolic" in line and name != "icons.py":
            bad.append(f"{name}:{i} names a system icon, use a short name: {line.strip()[:80]}")
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call):
            for arg in icon_args(node):
                for w in words(arg):
                    used.add(w)
                    if w not in HAVE:
                        bad.append(f"{name}:{node.lineno} there is no icon called {w!r}")

sys.argv = ["test"]
import page_map  # noqa: E402
import places  # noqa: E402
import voicenav  # noqa: E402
tables = {"map": page_map.KIND_ICONS.values(), "turns": voicenav.ARROWS.values(), "places": [v[2] for v in places.KINDS.values()]}
import gridsquare  # noqa: E402
tables["pages"] = [p[2] for p in gridsquare.PAGES]
for where, names in tables.items():
    bad += [f"{where}: there is no icon called {n!r}" for n in names if n not in HAVE]
    used |= set(names)

import cairo  # noqa: E402
surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 32)
for n in sorted(HAVE):                      # each one can be drawn on the map, inside its square
    cr = cairo.Context(surf)
    cr.set_operator(cairo.OPERATOR_CLEAR); cr.paint(); cr.set_operator(cairo.OPERATOR_OVER)
    icons.draw(cr, n, 16, 16, 24)
    surf.flush()
    if not any(surf.get_data()):
        bad.append(f"icon {n} draws nothing")

from gi.repository import PangoCairo  # noqa: E402
faces = {f.get_face_name() for fam in PangoCairo.FontMap.get_default().list_families() if fam.get_name() == icons.FONT
         for f in fam.list_faces()}
if icons.FONT != "Barlow" or not {"Regular", "Medium", "SemiBold", "Bold"} <= faces:
    bad.append(f"the font isn't complete: {icons.FONT} {sorted(faces)}")

print("\n".join(bad) or f"look: no picture characters, {len(used)} icons in use and all there, font {icons.FONT}: all OK")
sys.exit(bool(bad))
