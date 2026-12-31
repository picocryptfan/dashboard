"""The legend of the map (maplegend.py): every sample can be drawn and shows something, and only what the map can show now is listed."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cairo  # noqa: E402

import maplegend as M  # noqa: E402

ALL = {k: True for k in ("waypoints", "rings", "hazards", "ships", "aircraft", "harbours", "airports", "radio", "tides", "aprs", "mesh", "sondes", "lanes",
                         "protected", "crown", "hunting", "fishing", "atv", "snow")}


def picture(draw):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, M.WIDE, M.HIGH)
    cr = cairo.Context(s)
    cr.translate(M.WIDE / 2, M.HIGH / 2)
    draw(cr)
    s.flush()
    return bytes(s.get_data())


for base in ("marine", "street", "topo", "satellite", "online"):
    for dark in (False, True):
        for tab, entries in M.tabs(ALL, base, dark).items():
            names = [name for _d, name, _m in entries]
            assert len(names) == len(set(names)), f"{base}, {tab}: a name twice"
            assert 1 <= len(entries) <= 24, (base, tab, len(entries))
            seen = {}
            for draw, name, more in entries:
                p = picture(draw)
                assert any(p), f"{base}, {tab}: {name} shows nothing"
                assert p not in seen, f"{base}, {tab}: {name} looks like {seen.get(p)}"
                seen[p] = name
                assert len(name) <= 30 and len(more) <= 37, f"{base}, {tab}: too long for the panel: {name} / {more}"
                assert not more.endswith("."), more
print("every sample drawn, none twice")

names = lambda layers, base: [n for _d, n, _m in M.added(layers, base)]  # noqa: E731
assert names({}, "marine") == ["Your route", "The track you record"]
assert "Aircraft" not in names({"aircraft": False}, "street") and "Aircraft" in names({"aircraft": True}, "street")
sea, land = names(ALL, "marine"), names(ALL, "street")
assert "Shipping lane" in sea and "Shipping lane" not in land, "the sea charts show marine things, the roads those of the road"
assert not {"ATV trail", "Snowmobile trail", "Hunting zone", "Hazard, closed road"} & set(sea)
assert list(M.tabs(ALL, "online")) == ["Dashboard"], "somebody else's map: we don't know its signs"
assert "Contour lines" in [n for _d, n, _m in M.tabs(ALL, "topo")["Ground"]] and "Contour lines" not in [n for _d, n, _m in M.tabs(ALL, "street")["Ground"]]
print("only what this map can show")
