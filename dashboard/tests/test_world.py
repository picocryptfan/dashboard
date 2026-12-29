"""The request form (missing.py) and the weather outside Canada (wx_world.py), without internet."""
import os
import sys
import tempfile
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine  # noqa: E402
import missing  # noqa: E402
import wx_world as w  # noqa: E402

missing.store.READONLY = False
missing.FILE = f"{tempfile.mkdtemp()}/m.json"
w.KNOWN = f"{tempfile.mkdtemp()}/k.json"
r = missing.keep("data", "Other regions, Maine", "  House numbers\nof Portland ", "https://example.org/a.csv")
assert missing.kept() == [r]
missing.PROJECT = ""
assert missing.address(r) is None
missing.PROJECT = "https://github.com/someone/dashboard/"
u = urllib.parse.urlsplit(missing.address(r))
q = urllib.parse.parse_qs(u.query)
assert u.path == "/someone/dashboard/issues/new" and q["title"] == ["Missing: House numbers of Portland (Other regions, Maine)"], q
assert "https://example.org/a.csv" in q["body"][0]
assert len(missing.address(missing.keep("map", "", "ä" * 5000))) < 14000
missing.done(r)
assert r not in missing.kept() and len(missing.kept()) == 1

SEA = """Expires:299901011100;;737144
FZUS51 KGYX 262202

ANZ151-271100-
Penobscot Bay-
502 PM EST Sat Dec 26 2026

...SMALL CRAFT ADVISORY IN EFFECT THROUGH SUNDAY MORNING...
...STORM WATCH IN EFFECT FROM MONDAY AFTERNOON THROUGH LATE MONDAY
NIGHT...

.TONIGHT...SW winds 15 to 20 kt. Seas 3 to 5 ft. Wave Detail: S
5 ft at 10 seconds.
.SUN...W winds around 5 kt.
.SUN NIGHT...E winds.
.MON...NE winds 25 to 30 kt.

$$
"""
w.feeds.http = lambda *_a, **_k: SEA.encode()
m = w.american_marine("ANZ151", "Penobscot Bay")
assert m["warnings"] == ["Small craft advisory in effect through Sunday morning", "Storm watch in effect from Monday afternoon through late Monday night"], m["warnings"]
assert [x["period"] for x in m["regular"]] == ["Tonight", "Sunday", "Sunday night"] and m["regular"][0]["wind"].endswith("S 5 ft at 10 seconds."), m
assert m["extended"] == [{"part": "", "name": "Monday", "text": "NE winds 25 to 30 kt."}] and m["said"].startswith("502 PM")
w.feeds.http = lambda *_a, **_k: SEA.replace("299901011100", "202001011100").encode()
assert w.american_marine("ANZ151", "x") is None                 # an old one
assert w.compass(0) == "N" and w.compass(359) == "N" and w.compass(225) == "SW" and w.number("15 to 25 km/h") == 25 and w.number(None) is None
assert w.few("a; b; c", 2) == "a, b and 1 more"


def no(*_a, **_k):
    raise AssertionError("asked for a place in Canada")


w.feeds.http = no
assert w.gather(43.64, -79.38, "CA") is None
assert w.american(53.35, -6.26) is None and w.country_at(64.5, -18.0) == "Iceland" and w.country_at(-33.9, 151.2) is None
assert os.path.exists(engine.basemap("low") + ".shp")
engine.BASEMAP_DIR = "/nowhere"                                 # somebody who has fetched nothing yet
r = engine.Renderer()
assert r.level(14) == "low" and r.shape("low").polygons(43, -71, 44, -70)
print("all fine")
