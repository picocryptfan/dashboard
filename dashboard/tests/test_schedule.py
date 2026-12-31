"""The scheduled frequencies: when each is on the air, who fetches it, who stands in, and what the choices of before become. Made-up radios and stations."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import coast  # noqa: E402
import radios  # noqa: E402
import schedule  # noqa: E402
from run_tests import run_all  # noqa: E402

HERE, INLAND = (43.65, -79.38), (52.0, -106.0)
DAY = 1_798_416_000                             # midnight UTC
near = [(100, "A", 518, "First", "English", 0), (200, "G", 518, "Second", "English", 0), (300, "C", 518, "Third", "English", 0), (90, "D", 490, "Other", "French", 0)]
coast.navtex_near = lambda here, now=None: near if here and here != INLAND else []
VHF, ALL = [(100, 180)], None


def with_radios(fn):
    def go():
        radios.connected.update(cx1="Made-up", cx2="Other")
        radios.flat.add("cx1")
        try:
            fn()
        finally:
            radios.connected.clear(), radios.flat.clear(), radios.silent.clear()
    return go


@with_radios
def test_who_does_it():
    s = {}
    there = {"cx1": VHF, "rig": ALL}
    assert schedule.doer(s, "marine", there) == ("cx1", "the only one here that can") and schedule.doer(s, "ships", there)[0] == "cx1"
    assert schedule.doer(s, "navtex", there) == (None, "0.518 MHz is outside the range set for Made-up (Radios page).")
    assert schedule.doer(s, "aircraft", there)[0] is None and schedule.doer(s, "js8", there)[0] == "rig"
    there = {"cx1": ALL, "cx2": ALL, "rtlsdr": [(24, 1766)]}
    assert schedule.doer(s, "marine", there)[0] == "rtlsdr"
    schedule.choose(s, "marine", radio="cx2")
    assert schedule.doer(s, "marine", there) == ("cx2", "your choice")
    del there["cx2"]                            # it is away: the recommended one, then the one chosen for that, then nobody
    assert schedule.doer(s, "marine", there) == ("rtlsdr", "Other isn't connected. This one stands in.")
    schedule.choose(s, "marine", other="cx1")
    assert schedule.doer(s, "marine", there)[0] == "cx1"
    schedule.choose(s, "marine", other="none")
    assert schedule.doer(s, "marine", there) == (None, "Other isn't connected.")
    schedule.choose(s, "marine", other="hackrf")
    assert schedule.doer(s, "marine", there) == (None, "Other isn't connected. The HackRF isn't connected either."), schedule.doer(s, "marine", there)
    schedule.choose(s, "aprs", radio="cx9")
    assert schedule.doer(s, "aprs", there)[0] == "rtlsdr", "a radio that was taken off the list"
    assert schedule.doer(s, "aprs", {}) == (None, "No radio that is connected can do this.")
    radios.silent.add("cx1")
    assert "sound" in schedule.doer({}, "marine", {"cx1": ALL})[1]


@with_radios
def test_the_antenna_decides():
    s = {"antennas": {"cx1": {"kind": "marine"}, "rtlsdr": {"kind": "adsb"}}}
    there = {r: radios.reach(s, r) for r in ("cx1", "rtlsdr")}
    assert schedule.doer(s, "marine", there) == ("cx1", "its antenna is made for this")
    assert schedule.doer(s, "aircraft", there) == ("rtlsdr", "its antenna is made for this")
    assert schedule.doer(s, "aprs", there)[0] is None, "neither antenna hears 144.390"


@with_radios
def test_how_often():
    s = {}
    assert schedule.every(s, "ships", "rtlsdr") == 15 and schedule.every(s, "ships", "cx1") == 0, "nobody's transceiver leaves every quarter of an hour unasked"
    schedule.choose(s, "ships", every=30)
    assert schedule.every(s, "ships", "rtlsdr") == schedule.every(s, "ships", "cx1") == 30
    schedule.choose(s, "ships", every=0)
    assert schedule.every(s, "ships", "rtlsdr") == 0 and schedule.coming(s, "ships", DAY, HERE) == []


def test_when():
    s = {}
    got = schedule.coming(s, "marine", DAY, HERE, DAY - 3600)
    assert [(v["start"], v["end"] - v["start"], v["hz"]) for v in got] == [(DAY + 5 * 3600, 900, 161_750_000)]
    assert schedule.coming(s, "marine", DAY, HERE, 0)[0]["start"] == DAY and schedule.coming(s, "marine", DAY, HERE, DAY, hours=1) == []
    nav = schedule.coming(s, "navtex", DAY, HERE, hours=24)
    assert {v["name"] for v in nav} == {"NAVTEX from First", "NAVTEX from Second"} and len(nav) == 4, nav
    schedule.choose(s, "navtex", every=240)
    nav = schedule.coming(s, "navtex", DAY, HERE, hours=12)
    assert len(nav) == 6 and all(v["hz"] == 518_000 and v["end"] - v["start"] == 600 for v in nav) and nav == sorted(nav, key=lambda v: v["start"])
    assert len({v["id"] for v in nav}) == 6 and schedule.coming(s, "navtex", DAY, None) == []
    js8 = schedule.coming(s, "js8", DAY, None, hours=24)
    assert js8 and all(v["hz"] in (7_078_000, 14_078_000) for v in js8)


def test_what_is_on_the_air_here():
    assert "navtex" in schedule.in_range({}, HERE) and "marine" in schedule.in_range({}, HERE)
    inland = schedule.in_range({}, INLAND)
    assert "navtex" not in inland and "marine" not in inland and "aprs" in inland
    assert "marine" in schedule.in_range({}, None) and "navtex" not in schedule.in_range({}, None)


@with_radios
def test_the_page():
    s = {"schedule": {"lines": {"aprs": {"every": 30}}}}
    o = {x["kind"]: x for x in schedule.overview(s, {"cx1": VHF}, DAY, HERE, {"marine": DAY - 7200}, {"ships": "rtlsdr"})}
    assert o["ships"]["state"] == "parked" and o["ships"]["radio"] == "rtlsdr", "a receiver rests there, so nobody else has to go"
    assert o["marine"]["state"] == "due" and o["marine"]["next"]["start"] == DAY + 4 * 3600 and o["marine"]["radio"] == "cx1"
    assert o["aprs"]["state"] == "due" and o["aircraft"]["state"] == "off" and o["navtex"]["state"] == "none" and o["navtex"]["next"], o["navtex"]
    far = {x["kind"]: x["state"] for x in schedule.overview(s, {"cx1": ALL}, DAY, INLAND, {})}
    assert far["marine"] == far["navtex"] == "far"


def test_choices_of_before():
    s = {"rounds_every": {"ships": 60, "marine": 180}, "visits": {"x": {"marine": 720, "navtex": 240, "on": True}}, "tips": {"marine": False, "js8": True, "on": True}}
    assert schedule.moved(s) and not schedule.moved(s)
    assert s["schedule"]["lines"] == {"ships": {"every": 60}, "marine": {"every": 180}, "navtex": {"every": 240}, "voice": {"every": 0}, "js8": {"every": 1}}, s["schedule"]
    s = {}
    assert schedule.moved(s) and s == {"schedule": {"lines": {}}} and all(schedule.every(s, k, "rtlsdr") == m for k, m in schedule.USUAL.items())
    assert all(k in schedule.CHOICES and schedule.USUAL[k] in dict(schedule.CHOICES[k]) for k, _n in schedule.KINDS)


if __name__ == "__main__":
    run_all(globals(), "scheduled frequencies, the list")
