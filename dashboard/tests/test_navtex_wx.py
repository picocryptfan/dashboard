#!/usr/bin/env python3
"""The forecast in a NAVTEX message becomes regions on the map, and the wind goes on moving in them when the saved forecast is over."""
import os
import sys
from datetime import datetime, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import marine_radio  # noqa: E402
import navtex_wx  # noqa: E402
import run_tests  # noqa: E402
import wxheard  # noqa: E402

AT = datetime(2026, 12, 30, 12, 20, tzinfo=timezone.utc).timestamp()
MESSAGE = """NAVTEX FOR EXAMPLE RADIO VAB AT 4:00 AM PST WED 30 DEC 2026.

VLD 30/12Z-01/09Z,
WND(KT), VIS(NM) ABV 1 UNL IND, FOG IMPL VIS LESS THAN 1.

SYNOPSIS:
30/12Z DPN LOW 985 MB NR HAIDA GWAII.

HECATE STRAIT, BOWIE:
WNG: STORM.
WND: SE25. 30/18Z SE45-55 WITH G65 OVER NORTHERN
SECTIONS. 31/06Z SW25 XCPT W35 OVER WESTERN SECTIONS. 31/18Z LGT.
VIS: 30/18Z-31/03Z 0-1 SN/PTH-FG. 31/03Z-31/09Z 2-6 RA. 31/09Z-31/12Z 2-6 RISK TSTM.

JUAN DE FUCA STRAIT-W:
WNG: NIL.
WND: VRB10-15. 31/00Z W2_. 31/12Z W15.

NOWHERE SOUND:
WNG: NIL.
WND: N20.



WAVES(M) VLD 30/15Z-01/09Z.

HECATE STRAIT:
1-2 30/21Z 4-6. 01/00Z 2-3.


END
"""


def utc(day, hour, month=12, year=2026):
    return datetime.fromtimestamp(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


def by_zone(text=MESSAGE, at=AT):
    begins, until, reports = navtex_wx.read(text, at)
    return begins, until, {(r["zone"], r["part"]): r for r in reports}


def test_it_is_read():
    begins, until, r = by_zone()
    assert begins == utc(30, 12).timestamp() and until == utc(1, 9, 1, 2027).timestamp(), "over the end of the year"
    assert set(r) == {("Hecate Strait", ""), ("Bowie", ""), ("Juan de Fuca Strait", "western half")}, set(r)
    h = r["Hecate Strait", ""]
    assert h["warnings"] == ["storm warning"] and h["gust"] == 65 and h["sure"]
    assert [(t, v.get("kn"), v["to"], v["dir"]) for t, v in h["wind"]] == [(utc(30, 12), 25, 25, 135), (utc(30, 18), 45, 55, 135), (utc(31, 6), 25, 25, 225), (utc(31, 18), 5, 10, None)]
    assert "WESTERN SECTIONS" in h["wind"][2][1]["but"], "what is different in a part of it is kept in words"
    assert h["seas"] == [(utc(30, 15), {"m": 1.0, "to": 2.0}), (utc(30, 21), {"m": 4.0, "to": 6.0}), (utc(1, 0, 1, 2027), {"m": 2.0, "to": 3.0})]
    assert not r["Bowie", ""]["seas"], "no waves were given for it"


def test_what_falls_and_when():
    sky = by_zone()[2]["Hecate Strait", ""]["sky"]
    said = {h: navtex_wx.falls(sky, utc(d, h)) for d, h in ((30, 17), (30, 20), (31, 5), (31, 10))}
    assert said[17] is None and said[20]["snow"] and not said[20]["rain"] and said[5]["rain"] and not said[5]["snow"]
    assert said[10] is None, "a risk of a thunderstorm isn't rain"


def test_nothing_is_guessed():
    r = by_zone()[2]["Juan de Fuca Strait", "western half"]
    assert "unclear" in r["wind"][1][1] and not r["sure"]
    assert marine_radio.at(r["wind"], utc(31, 1)) is None and marine_radio.at(r["wind"], utc(31, 13))["to"] == 15, "not the wind from before either"
    assert ("Hecate Strait", "") in by_zone(MESSAGE.replace("HECATE STRAIT, BOWIE", "HEC_TE STRAIT, BOWIE"))[2], "one letter is missing, only one region fits"
    assert ("Hecate Strait", "") not in by_zone(MESSAGE.replace("HECATE", "_____E"))[2]
    assert navtex_wx.read(MESSAGE.replace("VLD 30/12Z", "VLD 3_/12Z", 1), AT) is None, "without its hours it is of no use"
    assert navtex_wx.read("LIGHT BUOY UNLIT.\nCANCEL THIS MSG 31/12Z.", AT) is None
    wrong = by_zone(MESSAGE.replace("31/06Z SW25", "30/06Z SW25"))[2]["Hecate Strait", ""]["wind"]
    assert "unclear" in wrong[2][1], "an hour before the one before: a digit came through wrong"


class Net:
    """An internet forecast that knows only the southern rows, and nothing at all once it is over."""
    areas, over = [], False

    def sample(self, kind, lats, lons, t):
        out = np.full((len(lats), len(lons)), 7.0)
        out[np.array(lats) > 53] = np.nan
        return None if self.over else out

    def flow(self, what, lats, lons, t):
        return None if self.over else [self.sample(what, lats, lons, t)] * 2


BOX = [[(52.0, -132.0), (54.0, -132.0), (54.0, -130.0), (52.0, -130.0)]]


def heard(**value):
    said = {"wind": {"kn": 20, "to": 30, "dir": 270}, "gust": {"kn": 20, "to": 30, "dir": 270, "gust": 40}, "waves": {"m": 2, "to": 4}, "rain": {"rain": True, "snow": False},
            "snow": None, **value}
    casts = [[]]
    h = wxheard.Heard(Net(), lambda kind, t: [{"zone": "Box", "part": "", "rings": BOX, "value": said[kind]}] if said[kind] else [], lambda: casts[0])
    h.casts = casts
    return h


LATS, LONS = np.linspace(55, 51, 41), np.linspace(-133, -129, 41)


def test_the_radio_takes_over():
    h = heard()
    v = h.sample("wind", LATS, LONS, 0)
    row = {round(float(la), 1): i for i, la in enumerate(LATS)}
    mid, edge = 20, 2
    assert v[row[52.5], mid] == 7, "the saved forecast comes first"
    assert abs(v[row[53.5], mid] - 30 * 1.852) < 1e-6 and h.used, "where it ends, the region has what the radio heard"
    assert np.isnan(v[row[53.5], edge]) and np.isnan(v[row[54.5], mid]), "and outside of the region there is nothing"
    h.net.over = True
    v = h.sample("gust", LATS, LONS, 0)
    assert abs(v[row[52.5], mid] - 40 * 1.852) < 1e-6
    east, north = h.flow("wind", LATS, LONS, 0)
    assert east[row[52.5], mid] > 50 and abs(north[row[52.5], mid]) < 1e-6, "from the west: it moves east"
    east, north = h.flow("waves", LATS, LONS, 0)
    assert east[row[52.5], mid] > 10, "the waves go with the wind"
    assert h.sample("rain", LATS, LONS, 0)[row[52.5], mid] == wxheard.RAIN and h.sample("snow", LATS, LONS, 0) is None


def test_nothing_heard_changes_nothing():
    h = heard(wind=None)
    v = h.sample("wind", LATS, LONS, 0)
    assert not h.used and np.isnan(v[0]).all() and (v[-1] == 7).all()
    h.net.over = True
    assert h.sample("wind", LATS, LONS, 0) is None and h.flow("wind", LATS, LONS, 0) is None
    light = heard(wind={"kn": 5, "to": 10, "dir": None})
    light.net.over = True
    assert light.flow("wind", LATS, LONS, 0) is None and np.nanmax(light.sample("wind", LATS, LONS, 0)) > 18, "coloured, but nothing drifts"


def test_the_picture_is_only_made_anew_when_something_changed():
    h = heard()
    a = h.areas
    assert h.areas is a
    h.casts[0] = []
    assert h.areas is not a


if __name__ == "__main__":
    run_tests.run_all(globals(), "forecast by NAVTEX")
