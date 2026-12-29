"""Hazards: marking, warnings on the way, routes, tides over a shallow place, and reading the reports. No internet."""
import json
import math
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hazards  # noqa: E402
import reports  # noqa: E402
from geo import destination, dist_bearing  # noqa: E402
from hazards import DAY, Hazards  # noqa: E402

NOW = 1798222000.0
AT = (43.70, -79.45)
DIR = tempfile.mkdtemp()


def new(n=[0]):
    n[0] += 1
    return Hazards(f"{DIR}/{n[0]}.json")


def drive(hz, start, course, km, kmh=80, mode="car", step=0.05, now=NOW):
    """[(kind, km driven, metres away)] of the warnings on a straight drive."""
    out, at = [], 0.0
    while at < km:
        p = destination(*start, course, at)[:2]
        out += [(h["kind"], round(at, 2), d) for h, d in hz.update(now + at / kmh * 3600, *p, kmh, course, mode)]
        at += step
    return out


def test_warns_once_and_again():
    hz = new()
    hz.add("closed", *AT, now=NOW)
    start = destination(*AT, 180, 6)[:2]
    assert drive(hz, AT, 0, 1) == []                    # just marked, still there: nobody needs a warning
    got = drive(hz, start, 0, 12)
    assert len(got) == 1 and 1900 < got[0][2] <= 2000, got
    assert drive(hz, start, 0, 12) == got               # another day, the same way: warned again


def test_only_what_matters():
    hz = new()
    for k in ("rock", "closed", "fire"):
        hz.add(k, *AT, now=NOW)
    hz.told.clear()
    start = destination(*AT, 180, 20)[:2]
    assert {k for k, *_ in drive(hz, start, 0, 25)} == {"closed", "fire"}
    hz.told.clear()
    assert {k for k, *_ in drive(hz, start, 0, 25, 12, "boat")} == {"rock", "fire"}
    hz.told.clear()
    side = destination(*AT, 90, 1.5)[:2]                # 1.5 km beside it, going past and away
    assert [k for k, *_ in drive(hz, side, 0, 5)] == []
    assert [h["kind"] for h, _ in hz.update(NOW, *destination(*AT, 90, 0.1)[:2], 0, None, "car")] == ["closed", "fire"]  # standing beside it


def test_old_marks_are_silent_but_stay():
    hz = new()
    h = hz.add("flood", *AT, now=NOW)
    hz.told.clear()
    later = NOW + 4 * DAY
    assert hazards.to_check(h, later) and hz.update(later, *AT, 0) == [] and h in hz.all()
    hz.still_there(h, later)
    assert len(hz.update(later, *AT, 0)) == 1
    assert "until" not in hz.add("shallow", *AT, now=NOW)        # doesn't go away by itself
    again = Hazards(hz.path)
    assert again.mine == hz.mine and len(again.mine) == 2
    again.remove(again.mine[0])
    assert len(Hazards(hz.path).mine) == 1


def test_big_and_long_ones():
    hz = new()
    f = hz.add("fire", *AT, now=NOW, radius_m=5000)
    assert hazards.distance_m(f, *AT) == 0 and abs(hazards.distance_m(f, *destination(*AT, 0, 12)[:2]) - 7000) < 60
    road = {"id": "q1", "kind": "closed", "pts": [list(AT), list(destination(*AT, 90, 3)[:2])], "source": "quebec"}
    assert abs(hazards.distance_m(road, *destination(*destination(*AT, 90, 1.5)[:2], 0, 1)[:2]) - 1000) < 20
    hz.set_reports("quebec", {"at": NOW, "items": [road]}, NOW)
    hz.told.clear()
    here = destination(*AT, 180, 1)[:2]
    assert {h["id"] for h, _ in hz.update(NOW, *here, 0)} == {"q1", f["id"]}
    hz.told.clear()                                     # without internet for a week: still on the map, but silent
    assert "q1" not in {h["id"] for h, _ in hz.update(NOW + 7 * DAY, *here, 0)} and "q1" in {h["id"] for h in hz.all()}


def test_on_route_and_around():
    hz = new()
    a, b = destination(*AT, 270, 10)[:2], destination(*AT, 90, 10)[:2]
    shape = [destination(*a, 90, i / 5)[:2] for i in range(101)]
    on = hz.add("closed", *AT, now=NOW)
    hz.add("closed", *destination(*AT, 0, 1)[:2], now=NOW)
    hz.add("closed", *destination(*AT, 0, 300)[:2], now=NOW)
    got = hz.on_route(shape, NOW)
    assert [h["id"] for h, _ in got] == [on["id"]] and abs(got[0][1] - 10) < 0.3, got
    # a long closed stretch with bends that the route follows for 3 km, and a closed road that it only crosses
    bend = [list(destination(*destination(*AT, 90, 2 + i / 4)[:2], 0, 0.02 * (i % 2))[:2]) for i in range(13)]
    follow = {"id": "q8", "kind": "closed", "pts": bend + [list(destination(*bend[-1], 0, 9)[:2])], "source": "quebec", "blocks": True}
    cross = {"id": "q9", "kind": "closed", "pts": [list(destination(*AT, d, 4)[:2]) for d in (0, 180)], "source": "quebec", "blocks": True}
    hz.set_reports("quebec", {"at": NOW, "items": [follow, cross]}, NOW)
    got = hz.on_route(shape, NOW)
    assert [h["id"] for h, _ in got] == [on["id"], "q8"] and abs(got[1][1] - 12) < 0.4, got
    assert len(hazards.along(follow)) == 5 and hazards.along(on) == [tuple(on["pts"][0])]
    hz.set_reports("quebec", {"at": NOW, "items": []}, NOW)
    near = hz.closed_places(a, b, NOW)
    assert [h["id"] for h in near] == ["m1", "m2"]
    truck = {"id": "q2", "kind": "roadwork", "pts": [list(AT)], "source": "quebec", "blocks": False, "trucks": True}
    hz.set_reports("quebec", {"at": NOW, "items": [truck]}, NOW)
    car, heavy = ({h["id"] for h in hz.closed_places(a, b, NOW, heavy=x)} for x in (False, True))
    assert "q2" not in car and "q2" in heavy, (car, heavy)


def test_tide_over_a_shallow_entrance():
    ev = [(NOW + 6 * 3600 * i, 0.2 if i % 2 else 2.0) for i in range(-1, 6)]
    assert abs(hazards.tide_at(ev, NOW) - 2.0) < 1e-6 and abs(hazards.tide_at(ev, NOW + 3 * 3600) - 1.1) < 1e-6
    assert hazards.tide_at(ev, NOW + 99 * 3600) is None
    w = hazards.enough_water(ev, 0.6, 1.7, NOW)         # needs a tide of 1.1 m: half of the time
    assert len(w) == 3 and w[0][0] == NOW and abs((w[0][1] - NOW) / 3600 - 3) < 0.2, w
    assert hazards.enough_water(ev, 5, 1.7, NOW) == [(int(NOW), int(NOW) + 24 * 3600)] and hazards.enough_water(ev, 0, 3, NOW) == []


def test_quebec():
    f = lambda i, what, why, **g: {"properties": {"identifiant": i, "entrave": what, "cause": why, "numeroRoute": "117",       # noqa: E731
                                                  "localisation": "ici", "municipalite": "Orillia", "detour": "",
                                                  "enVigueurDepuis": "2026-12-25T11:17:00"}, "geometry": g or None}
    line = {"type": "LineString", "coordinates": [[-80.75, 48.8], [-80.65, 48.9]]}
    r = reports.quebec_roads(json.dumps({"features": [
        f(1, "Fermeture", "Inondation", **line), f(2, "Fermeture", "Bris", **line), f(3, "Circulation en alternance", "Inspection", **line),
        f(4, "Circulation interdite aux véhicules lourds", "Conditions", **line), f(5, "Fermeture", "Bris")]}))
    assert [(h["kind"], h["blocks"], h["trucks"], h["quiet"]) for h in r] == [
        ("flood", True, False, False), ("closed", True, False, False), ("roadwork", False, False, True), ("roadwork", False, True, True)]
    assert r[0]["pts"][0] == [48.8, -80.75] and r[0]["name"] == "Route 117 · Road closed" and "flooding" in r[0]["note"]


def test_british_columbia():
    e = lambda i, kind, state, note, g: {"id": f"drivebc.ca/RIDE-{i}", "event_type": kind, "description": note, "updated": "2026-11-06T07:38:50-07:00", "geography": g,      # noqa: E731
                                         "roads": [{"name": "Highway 1", "state": state}]}
    line, spot = {"type": "LineString", "coordinates": [[-122.1, 51.2], [-122.2, 51.3]]}, {"type": "Point", "coordinates": [-123.1, 49.3]}
    r = reports.columbia_roads(json.dumps({"events": [
        e(1, "INCIDENT", "CLOSED", "Washout near Hope. Last update: November 6th, 2026 at 7:38am PCT. Detour.", line), e(2, "CONSTRUCTION", "ALL_LANES_OPEN", "Paving", spot),
        e(3, "ROAD_CONDITION", "ALL_LANES_OPEN", "Slippery", line), e(4, "ROAD_CONDITION", "CLOSED", "Avalanche", spot), e(5, "INCIDENT", "CLOSED", "", None)]}))
    assert [(h["id"], h["kind"], h["blocks"], h["quiet"], len(h["pts"])) for h in r] == [
        ("bcRIDE-1", "flood", True, False, 2), ("bcRIDE-2", "roadwork", False, True, 1), ("bcRIDE-4", "closed", True, False, 1)], r
    assert r[0]["pts"][0] == [51.2, -122.1] and r[0]["note"] == "Washout near Hope. Detour." and r[0]["name"] == "Highway 1 · Closed" and r[0]["ts"] == 1793975930


def test_only_what_is_near():
    old, reports.regional.get = reports.regional.get, lambda name, default: default
    try:
        toronto, vancouver, calgary = (43.65, -79.38), (49.28, -123.12), (51.05, -114.07)
        assert 95 in reports.waters([toronto]) and 250 not in reports.waters([toronto]) and 250 in reports.waters([vancouver]) and reports.waters([]) == [] and {95, 250} <= set(reports.waters([toronto, vancouver]))
        bc, qc = (reports.regions.CANADA[n][1] for n in ("British Columbia", "Quebec"))
        assert reports.close(bc, [calgary], 400) and not reports.close(bc, [toronto], 400) and reports.close(qc, [toronto], 400) and not reports.close(qc, [vancouver], 400)
        assert set(reports.OPEN) | set(reports.PROVINCES) <= set(reports.SOURCES)
    finally:
        reports.regional.get = old


def test_provinces():
    r = reports.road_events(json.dumps([
        {"ID": 7, "RoadwayName": "Route 2", "EventType": "closures", "Description": "Closed due to flooding", "Latitude": 43.6, "Longitude": -79.35,
         "IsFullClosure": True, "LastUpdated": 1798220000},
        {"ID": 8, "RoadwayName": "Route 1", "EventType": "roadwork", "Description": "One lane", "Latitude": 43.7, "Longitude": -79.25,
         "LatitudeSecondary": 43.8, "LongitudeSecondary": -79.35, "IsFullClosure": False}, {"ID": 9}]), "pe")
    assert [(h["id"], h["kind"], h["blocks"], len(h["pts"])) for h in r] == [("pe7", "flood", True, 1), ("pe8", "roadwork", False, 2)]


def test_fires():
    head = "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight\n"
    row = "{},{},330,0.4,0.4,2026-12-25,{},N,{},2.0NRT,280,5.1,N\n".format
    one = head + row(44.4, -82.25, 512, "nominal") + row(44.41, -82.26, 512, "high") + row(44.8, -82.25, 1702, "nominal")
    two = head + row(44.405, -82.255, 600, "nominal") + row(48.0, -82.25, 600, "low")
    r = sorted(reports.satellite_fires([one, two]), key=lambda h: h["pts"][0][0])
    assert len(r) == 2 and r[0]["note"].startswith("3 hot spots") and r[1]["note"].startswith("1 hot spot ") and r[0]["radius_m"] < 2000, r
    assert r[1]["ts"] == 1798218120 and reports.satellite_fires([head]) == []
    r = reports.reported_fires(json.dumps({"features": [{"attributes": {
        "Agency": "nb", "Fire_Name": "12", "Latitude": 43.9, "Longitude": -82.35, "Start_Date": 1798000000000, "Hectares__Ha_": 314.16,
        "Stage_of_Control": s}} for s in ("OC", "EX", "UC")]}))
    assert len(r) == 2 and r[0]["radius_m"] == 1000 and "out of control" in r[0]["note"] and r[1]["quiet"] and not r[0]["quiet"]


def test_many_fires_are_quick():
    head = "latitude,longitude,acq_date,acq_time,confidence\n"
    rows = "".join(f"{50 + i % 200 * 0.004:.4f},{-75 + i // 200 * 0.006:.4f},2026-07-01,512,nominal\n" for i in range(40_000))
    t = time.process_time()                     # its own work, not what else is going on beside it
    r = reports.satellite_fires([head + rows])
    used = time.process_time() - t
    assert used < 6 and 20 < len(r) < 400 and all(h["radius_m"] < 25_000 for h in r), (used, len(r))


def message(no, title, where, text, date="2026-12-25 18:46 UTC"):
    return (f'<tr><td class="h5"> <a href="/public/rest/messages/en/message/1"> {no} <br><img/></a><div>{where}</div></td><td>{date}</td>'
            f'<td>{title}</td><td>Toronto Harbour</td><td>4201(NAD83), \n 4202(NAD83)</td><td>{text}</td></tr>')


def page(*msgs, total=None):
    return f"<p>from {total or len(msgs):,} total results.</p><table title='displayed in a detailed view'>{''.join(msgs)}</table><i>from {total or len(msgs):,} total</i>"


def test_reference_marks():
    """"Elevation +4.344 metres above chart datum" is the height of a mark on land, never the depth of a shoal."""
    a, b, c = "43° 30.000'N  081° 12.000'W", "43° 36.000'N 081° 12.000'W", "43° 36.000'N 081° 00.000'W"
    mark = "All depths are referenced to CHS benchmark 04P9201. Elevation +4.344 metres above chart datum."
    m, *_ = reports.ship_warnings(page(
        message("NW-M-1-26", "Waterway information", f"Pt 1: {a} Pt 2: {b} Pt 3: {c}", f"Shallower depths have been identified in an area. {mark}"),
        message("NW-M-2-26", "Shallow Depth Confirmed", f"{a} {b}", "The following shallower depths have been found. - 5.5M - 5.6M Note: All depths are referenced to CHS benchmark 2011N9000. "
                "Elevation +3.722m above chart datum."),
        message("NW-M-3-26", "Shallow Depth Confirmed", f"{a} {b}", f"Shallower depths located at: Latitude Longitude Depth 43 30.000N 081 12.000W 5.1 43 36.000N 081 12.000W 6.2 {mark}"),
        message("NW-M-4-26", "Shoaling", a, "Shoaling up to 1.3m: All depths are referenced to CHS benchmark HAR (6168-19736). Elevation +2.521m above chart datum.")))
    assert [[h.get("depth_m") for h in hs] for hs in m.values()] == [[None], [5.5, 5.6], [5.1, 6.2], [1.3]], m
    assert m["NW-M-1-26"][0]["kind"] == "shallow" and "4.344" in m["NW-M-1-26"][0]["note"]          # the words stay as they were sent


def test_depth_of_each_place():
    """Every place keeps its own depth. One that isn't said stays unknown, and an unknown one warns."""
    a, b, c = "43° 30.000'N  081° 12.000'W", "43° 36.000'N 081° 12.000'W", "43° 36.000'N 081° 00.000'W"

    def row(lat, lon, d):
        return f"<table><tr><th>Latitude</th><th>Longitude</th><th>Depth (m)</th></tr><tr><td>{lat}</td><td>{lon}</td><td>&nbsp;{d}</td></tr></table>"
    m, *_ = reports.ship_warnings(page(
        # an area around measured places, the last of which is its middle: never deeper than the least of them
        message("NW-M-1-26", "Waterway information", f"{a} (8.7 metres) {b} (16.6 metres) Pt 1: {a} Pt 2: {b} Pt 3: {c}", "Shallower depths located at Latitude Longitude 8.7 16.6 9 9 9"),
        # one table for each place, inside the table of the message
        message("NW-M-2-26", "Shallow Depth Reported", f"{a} {b}", "Shallower depths at:" + row("43 30.000N", "081 12.000W", 8.8) + row("43 36.000N", "081 12.000W", 1.1)),
        # the text has more places than the list
        message("NW-M-3-26", "Waterway information", c, "Shallower depths located at Latitude Longitude Depth 43 30.00N 081 12.00W 3.4 43-36.00N 081-12.00W 0.5"),
        message("NW-M-4-26", "Shoal Reported", a, "Shoal reported in 43 30.000N 081 12.000W at 131900 UTC."),
        # the second depth can't be told: unknown, not the first one's
        message("NW-M-5-26", "Shallow Depth Reported", f"{a} {b}", "Shallower depths at 43 30.000N 081 12.000W 7.5 and near 43 36.000N 081 12.000W by the wharf")))
    assert [[h.get("depth_m") for h in hs] for hs in m.values()] == [[8.7, 8.7], [8.8, 1.1], [3.4, 0.5], [None], [7.5, None]], m
    assert [[h["quiet"] for h in hs] for hs in m.values()] == [[True] * 2, [True, False], [False, False], [False], [True, False]], m


def test_ship_warnings():
    a, b, c = "43° 30.000'N  081° 12.000'W", "43° 36.000'N 081° 12.000'W", "43° 36.000'N 081° 00.000'W"
    m, gone, total = reports.ship_warnings(page(
        message("NW-M-1-26", "Aids to Navigation", a, "<p>Unlit</p> Aids: Old Cow Reef light buoy SAC LL 357.5 Cancels NW-M-0009-26"),
        message("NW-M-2-26", "Shallow Depth Confirmed", f"{a}<br>{b}", "<table><tr><td>x</td><td>2m 7.5m</td></tr></table>"),
        message("NW-M-3-26", "Closing Harbour", f"{a} Pt 1: {a} Pt 2: {b} Pt 3: {c}", "Closed.", "2026-12-17 19:29 UTC To 2027-05-09 04:00 UTC"),
        message("NW-M-4-26", "Obstruction - Cement block", f"{a} (Advertised Position) {b} (Reported Position)", "Cement &amp; steel"),
        message("NW-M-5-26", "Ice Boom Installed", f"Polyline Pt 1: {a} Pt 2: {b} Polyline Pt 1: {b} Pt 2: {c}", "Booms"),
        message("NW-M-6-26", "MCTS VHF Services", "", "Channel 27 off the air"),
        message("NW-M-7-26", "Obstruction", a, "Submerged engine approximately 2.4 metres in length"),
        message("NW-M-8-26", "Waterway information", f"{a} (8.7 metres) {b} (2.1 metres)", "Shallower depths located at Latitude Longitude Depth 8.7 2.1"),
        message("NW-M-10-26", "Shallow Depth Confirmed", f"{a}<br>{b}<br>{c}",
                "Depths confirmed at: Latitude Longitude Depth (metres) 43 30.000N 43 36.000N 43 36.000N 081 12.000W 081 12.000W 081 00.000W 15.6 3 16.5"),
        message("NW-M-9-26", "Seasonal Buoy Program", f"{a} Pt 1: {a} Pt 2: 45° 36.000'N 081° 12.000'W Pt 3: {c}", "Lifting of buoys")))
    (engine,), (s1, s2), (program,) = m.pop("NW-M-7-26"), m.pop("NW-M-8-26"), m.pop("NW-M-9-26")
    assert "depth_m" not in engine and not engine["quiet"] and engine["name"] == "Obstruction", engine
    assert (s1["kind"], s1["depth_m"], s1["quiet"], s2["depth_m"], s2["quiet"]) == ("shallow", 8.7, True, 2.1, False) and "Latitude" not in s1["note"], s1
    assert [(h["depth_m"], h["quiet"]) for h in m.pop("NW-M-10-26")] == [(15.6, True), (3, False), (16.5, True)]
    assert program["wide"] and program["quiet"]
    assert total == 10 and gone == {"NW-M-0009-26"} and list(m) == [f"NW-M-{i}-26" for i in range(1, 7)], (total, gone, list(m))
    (aid,), (d1, d2), (shut,), (block,), booms, nowhere = m.values()
    assert aid["name"] == "Old Cow Reef light buoy SAC: unlit" and aid["quiet"] and aid["pts"] == [[43.5, -81.20]] and "Cancels" not in aid["note"], aid
    assert (d1["depth_m"], d1["quiet"], d2["depth_m"], d2["quiet"]) == (2, False, 7.5, True) and d1["no"] == d2["no"] and d1["id"] != d2["id"]
    assert shut["kind"] == "danger" and shut["area"] and len(shut["pts"]) == 3 and shut["end"] == 1809835200, shut
    assert block["kind"] == "rock" and block["pts"] == [[43.6, -81.20]] and "Cement & steel" in block["note"]
    assert [len(h["pts"]) for h in booms] == [2, 2] and not booms[0].get("area") and booms[0]["quiet"] and nowhere == []
    # near the harbour: the shallow place and the closed area warn a boat, once each; a car hears nothing
    hz = new()
    items = [{**h, "source": "coastguard"} for hs in m.values() for h in hs]
    hz.set_reports("coastguard", {"at": NOW, "items": items}, NOW)
    assert hz.update(NOW, 43.55, -81.15, 0, None, "car") == []
    assert hazards.distance_m(shut, 43.59, -81.18) == 0 and hazards.distance_m(shut, 43.51, -81.02) > 3000
    got = hz.update(NOW, 43.502, -81.20, 0, None, "boat")
    assert sorted(h["no"] for h, _ in got) == ["NW-M-2-26", "NW-M-3-26"] and hz.update(NOW + 1, 43.503, -81.20, 0, None, "boat") == [], got
    late = shut["end"] + 5
    hz.set_reports("coastguard", {"at": late, "items": items}, late)
    assert shut["id"] not in {h["id"] for h in hz.all()}


def test_ship_warnings_are_read_sparingly():
    at = "43° 30.000'N 081° 12.000'W"
    msg = [message(f"NW-M-{i}-26", "Works", at, "Dredging") for i in range(100, 0, -1)]
    asked = []

    def site(msgs):
        def page_of(n):
            asked.append(n)
            return page(*msgs[(n - 1) * 40:n * 40], total=len(msgs))
        return page_of
    d = reports.coastguard({}, site(msg))                               # the first time: everything
    assert asked == [1, 2, 3] and len(d["items"]) == 100 and time.time() - d["whole"] < 5
    asked.clear()
    more = [message("NW-M-101-26", "Works", at, "New. Cancels NW-M-50-26")] + [m for m in msg if "NW-M-50-26" not in m]
    d = reports.coastguard(d, site(more))                               # later: until it meets what it has
    assert asked == [1, 2] and len(d["items"]) == 100 and "NW-M-50-26" not in d["numbers"] and "NW-M-101-26" in d["numbers"], (asked, len(d["items"]))
    asked.clear()

    def breaks(n):
        if n == 2:
            raise TimeoutError
        return site(more)(n)
    d2 = reports.coastguard({**d, "whole": 0}, breaks)                  # it stops in the middle: nothing is lost
    assert len(d2["items"]) == 100 and d2["trouble"] and d2["whole"] == 0
    try:
        reports.coastguard(d, lambda n: "<html>changed</html>")
        raise AssertionError("a page that looks different must count as a failure")
    except ValueError:
        pass
    assert reports.due("coastguard", {}, NOW) and not reports.due("coastguard", {"at": NOW - 3600}, NOW)
    assert not reports.due("coastguard", {"at": 0, "trouble": "x", "tried": NOW - 60}, NOW) and reports.due("coastguard", {"trouble": "x", "tried": NOW - 1900}, NOW)


if __name__ == "__main__":
    assert math.isclose(dist_bearing(*AT, *destination(*AT, 45, 7)[:2])[0], 7, rel_tol=0.01)
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
    print("hazard tests: all passed")
