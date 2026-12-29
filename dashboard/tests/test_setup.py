"""Choosing regions and what of them fits (cm_setup.py), and the provinces in mapareas.py: in a throwaway home."""
import os
import sys
import tempfile

os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import cm_setup  # noqa: E402
import mapareas  # noqa: E402
import packs  # noqa: E402
import regions  # noqa: E402

rows = cm_setup.bundle(["Ontario", "Maine"])
assert [r[0] for r in rows] == list(cm_setup.ORDER) and all(r[4] == (["Ontario"] if r[0] in regions.OPEN else ["Ontario", "Maine"]) for r in rows), rows
assert not cm_setup.bundle(["Alberta"])[-1][0] == "charts" and "charts" not in [r[0] for r in cm_setup.bundle(["Alberta"])]
for limit in (0, 1e8, 2e9, 2e10, 1e12):
    fits = cm_setup.fitting(rows, limit)
    assert sum(r[1] for r in rows if r[0] in fits) <= limit
assert cm_setup.fitting(rows, 1e12) == set(cm_setup.ORDER) and "topo" not in cm_setup.fitting(rows, 5e9)
# nothing is chosen in a new home: the downloads for Canada must not start on somebody's region
assert mapareas.home("topo") == [] and mapareas.home("charts") == [] and mapareas.missing([(43.64, -79.38)])
pe = regions.region("Manitoba")
assert not packs.have(pe, "topo") and not packs.have(pe, "charts") and not packs.have(pe, "addresses")
mapareas.choose("Manitoba", "topo")
mapareas.choose("Manitoba", "topo")
assert mapareas.chosen() == {"topo": ["Manitoba"]} and packs.have(pe, "topo") and not packs.have(pe, "charts")
assert mapareas.missing([(43.8, -79.45)]) != mapareas.missing([(50.0, -97.0)])
alberta = regions.region("Alberta")["box"]
mapareas.regional.get = lambda name, default: {"BOXES": [alberta], "SHEETS": alberta}.get(name, default)          # an area of one's own (regional.py)
assert mapareas.own() == [] and not packs.have(regions.region("Alberta"), "topo"), "only if it is switched on"
mapareas.write_json(mapareas.CHOSEN, {"regional": True})
assert mapareas.own("CHARTS") == []
for n in ("Alberta",):
    r = regions.region(n)
    assert packs.have(r, "topo") and packs.have(r, "charts") and packs.have(r, "addresses"), n
assert not packs.have(regions.region("British Columbia"), "topo")
assert set(regions.SHEETS) == set(regions.CANADA)
print("all fine")
