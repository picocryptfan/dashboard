"""What the cm_ files work out by themselves: countries of callsigns, words for a Mayday, heights and times on a trail, its drawings."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import callsigns
import cm_trail
import look
import wxlayer
from cm_map import first_things_first
from cm_tablet import ChartTablet


def test_countries():
    for call, want in {"W1AW": "United States", "G4ABC": "England", "DL1XYZ": "Germany", "JA1ABC": "Japan", "VE3ABC/P": "Ontario", "VE6ABC": "Alberta"}.items():
        assert want in (callsigns.country(call) or ""), (call, callsigns.country(call))
    for bad in ("", "CQ", "123", "???"):
        assert not callsigns.country(bad), bad


def test_mayday():
    full = ChartTablet.mayday_words("Sea Gull", "VC1234", "316001234")
    assert full.startswith("Mayday, Mayday, Mayday. This is, Sea Gull, Sea Gull, Sea Gull, call sign VC1234, MMSI 316001234.")
    none = ChartTablet.mayday_words("", "", "")
    assert "three times" in none and "call sign" not in none and "MMSI" not in none


def test_heights():
    p = {"d": [0, 1, 2, 3, 4], "e": [10, 30, 20, 50, 50], "min": 10, "max": 50}
    assert cm_trail.ahead(p, 0) == (50, 10)
    assert cm_trail.ahead(p, 2) == (30, 0)
    assert cm_trail.ahead(p, 9) == (0, 0)
    assert abs(cm_trail.way_time(9, 0, 4.5) - 2) < 1e-9
    assert abs(cm_trail.way_time(9, 600, 4.5) - 3) < 1e-9       # an hour more for 600 m up
    assert cm_trail.way_time(90, 600, 90) < 1.1                 # by car the hill hardly counts


def test_warnings_first():
    """What is wrong with a route comes right after its length: there is only room for a few lines."""
    bad, tide = "<span foreground='#fa0'><b>Close to 2 rocks</b></span>", "With the tide at Toronto: enough water 10:00–14:00"
    got = first_things_first(["Elevation 246 ft", "Water route <b>5.1 nmi</b>", "9.8 ft of water or more on the chart", bad, tide, "<span alpha='70%'>Not for navigation</span>"])
    assert got == ["Water route <b>5.1 nmi</b>", bad, tide, "9.8 ft of water or more on the chart", "<span alpha='70%'>Not for navigation</span>"], got
    assert first_things_first(["Elevation 246 ft", "Route <b>12 km</b>, about <b>15 min</b>", bad]) == ["Route <b>12 km</b>, about <b>15 min</b>", bad, "Elevation 246 ft"]
    assert first_things_first(["Elevation 246 ft", "Open until 17:00"]) == ["Elevation 246 ft", "Open until 17:00"]


def test_drawings():
    """They draw something, by day and by night, in small and large windows, without an error."""
    p = {"d": [0, 1, 2, 3], "e": [-1.0, 30, 20, 850], "min": -1.0, "max": 850}
    for look.now in ("day", "night"):
        for w, h in ((200, 60), (880, 120)):
            for draw in (lambda cr: cm_trail.paint(cr, w, h, p), lambda cr: cm_trail.paint(cr, w, h, p, 1.5), lambda cr: cm_trail.paint(cr, w, h, p, 99),
                         lambda cr: cm_trail.paint_hours_ahead(cr, w, h, 48), *(lambda cr, k=k: cm_trail.paint_legend(cr, w, 28, k, True) for k in wxlayer.KINDS)):
                s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
                draw(cairo.Context(s))
                assert any(s.get_data()), (look.now, w)
    look.now = "night"


if __name__ == "__main__":
    test_countries()
    test_mayday()
    test_heights()
    test_drawings()
    print("chart: ok")
