"""What a sign on the sea chart means, for the finger that touches it: buoys, lights, rocks, areas. Taking them out of the server's answer, keeping them for
places without internet, and the words. Everything made up, in the way both servers write."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import govpace          # noqa: E402
import rocks            # noqa: E402
import seamarks as sm   # noqa: E402
from geo import tile_x, tile_y         # noqa: E402
from run_tests import run_all           # noqa: E402

DIR = tempfile.TemporaryDirectory()
govpace.FILE, sm.FILE, rocks.FILE = (os.path.join(DIR.name, x) for x in ("pace.json", "marks.db", "rocks.db"))
LAT, LON = 43.6, -79.4
PX = 5.0                                # metres a dot of the map: about 1 : 18,000


def ca(kind, lat=LAT, lon=LON, scale=8000, cell="CA500001.000", rcid=1, geometry=None, **more):
    return {"layerId": 6, "attributes": {"objectType": kind, "cellName": cell, "compilationScale": str(scale), "rcid": str(rcid), **more},
            "geometry": geometry or {"x": lon, "y": lat}}


def us(kind, lat, lon, rcid=1, geometry=None, **more):
    return ca(kind, lat, lon, 10000, "US5XX01M.000", rcid, geometry, **{k.replace("_", " "): v for k, v in more.items()})


BUOY = [ca("LIGHTS", rcid=2, COLOUR="green", LITCHR="flashing", SIGGRP="(1)", SIGPER="4", OBJNAM="T1", SCAMIN="45000"),
        ca("BOYLAT", rcid=1, COLOUR="green", CATLAM="port-hand lateral mark", BOYSHP="spar (spindle)", OBJNAM="T1", STATUS="permanent", SCAMIN="45000")]


def test_things_at_one_place_belong_together():
    m, = sm.read(BUOY)
    assert [t["kind"] for t in m["things"]] == ["BOYLAT", "LIGHTS"], "the buoy carries its light, whatever comes first"
    title, lines = sm.words(m)
    assert title == "Green spar buoy: T1", title
    assert lines == ["Keep it on your left when you come in from the sea or go upstream", "Light: green, a flash every 4 s"], lines
    assert len(sm.read([*BUOY, ca("BOYLAT", LAT + 0.001, rcid=3)])) == 2, "100 metres on is another one"


def test_the_american_way_of_writing():
    m, = sm.read([us("BOYLAT", 37.8, -122.4, Colour="red,green,red", Category_of_lateral_mark="preferred channel to port lateral mark", Object_name="Pier Buoy",
                     **{"Buoy_shape": "conical (nun, ogival)"}),])
    title, lines = sm.words(m)
    assert title == "Red-green-red pointed buoy: Pier Buoy", title
    assert lines == ["Two channels part here. For the main one keep it on your right, coming in from the sea"], lines
    m, = sm.read([ca("BCNLAT", 37.8, -122.4, 10000, "US5XX01M.000", **{"Beacon shape ": "beacon tower", "Colour": "red", "Category of lateral mark": "starboard-hand lateral mark"})])
    assert sm.words(m) == ("Red tower", ["Keep it on your right when you come in from the sea or go upstream"]), sm.words(m)


def test_what_marks_mean():
    def says(kind, **a):
        return sm.words(sm.read([ca(kind, **a)])[0])[1]
    assert says("BOYCAR", CATCAM="north cardinal mark") == ["The safe water is north of it"]
    assert says("BOYISD") == ["Stands on a danger, with safe water all around it"]
    assert "Safe water all around" in says("BOYSAW")[0]
    assert says("BOYSPP", CATSPM="anchorage mark") == ["Edge of an anchorage"]
    assert says("BOYSPP", CATSPM="outfall mark") == ["Marks an outfall"], says("BOYSPP", CATSPM="outfall mark")
    assert says("BOYSPP", CATSPM="unknown") == [] and says("BOYSPP") == [], "nothing is made up where the chart says nothing"


def test_lights_in_words():
    for a, words in (({"LITCHR": "flashing", "SIGGRP": "(2)", "SIGPER": "6", "COLOUR": "red"}, "Light: red, 2 flashes every 6 s"),
                     ({"LITCHR": "fixed", "COLOUR": "white"}, "Light: white, steady"),
                     ({"LITCHR": "isophase", "SIGPER": "4", "COLOUR": "red"}, "Light: red, 2 s on, 2 s off"),
                     ({"LITCHR": "quick-flashing", "COLOUR": "yellow"}, "Light: yellow, quick flashes"),
                     ({"LITCHR": "flashing", "SIGPER": "10", "COLOUR": "white", "HEIGHT": "12.50", "VALNMR": "9.0"}, "Light: white, a flash every 10 s, 12.5 m high, seen for 9 nautical miles"),
                     ({"LITCHR": "fixed", "COLOUR": "red", "SECTR1": "10.0", "SECTR2": "95"}, "Light: red, steady, from 10° to 95°"),
                     ({}, "Light: no more is known"), ({"SIGPER": "none", "LITCHR": "flashing"}, "Light: flashes")):
        assert sm.light(a) == words, (a, sm.light(a))
    many = [ca("LIGHTS", rcid=i, LITCHR="fixed", COLOUR="red", SECTR1=str(i * 10), SECTR2=str(i * 10 + 10)) for i in range(6)]
    assert sm.words(sm.read(many)[0])[1][-1] == "And 3 more lights in other directions"


def test_answers_that_are_no_good():
    bad = [{}, {"attributes": None, "geometry": None}, {"attributes": {"objectType": "BOYLAT"}}, ca("BOYLAT", geometry={"x": "east", "y": 1}), ca("BOYLAT", scale="none"),
           ca("LNDARE"), ca("BOYLAT", geometry={"rings": []})]
    assert sm.read(bad) == [], sm.read(bad)
    assert sm.explain(bad[:3], LAT, LON, 100, PX) == []


def test_kept_for_places_without_internet():
    if os.path.exists(sm.FILE):
        os.remove(sm.FILE)
    x, y = tile_x(LON, sm.Z), tile_y(LAT, sm.Z)
    assert sm.near(LAT, LON, 100, PX) == [] and sm.saved([(x, y)]) == set() and not os.path.exists(sm.FILE), "looking makes no file"
    sm.keep(BUOY, x, y, x, y)
    assert sm.saved([(x, y), (x + 1, y)]) == {(x, y)} and sm.saved([(x, y)], who="US") == set()
    assert sm.saved([(x, y)], now=__import__("time").time() + sm.OLD + 9) == set(), "a year later they are asked for again"
    assert [m["things"][0]["kind"] for m in sm.near(LAT, LON, 100, PX)] == ["BOYLAT"]
    assert sm.near(LAT + 0.01, LON, 100, PX) == [], "a kilometre away"
    assert sm.near(LAT, LON, 100, 60) == [], "not drawn on a map this far out"
    sm.keep([us("BOYSPP", LAT, LON + 0.0002)], x, y, x, y, "US")
    assert len(sm.near(LAT, LON, 100, PX)) == 2, "the American answer leaves the Canadian ones alone"
    sm.keep([], x, y, x, y)
    assert [m["id"][:2] for m in sm.near(LAT, LON, 100, PX)] == ["US"], "one that the chart no longer has is gone"
    title, lines, kind, at = sm.offline(LAT, LON, PX)[0]
    assert kind == "BOYSPP" and at == (LAT, LON + 0.0002), (title, at)
    with open(sm.FILE, "wb") as f:
        f.write(b"no database" * 99)
    assert sm.near(LAT, LON, 100, PX) == [] and sm.saved([(x, y)]) == set(), "a broken file is as good as none"
    try:
        sm.keep(BUOY, x, y, x, y)
        raise AssertionError("not saved, and nobody was told")
    except OSError:
        pass
    os.remove(sm.FILE)


def test_one_buoy_on_two_charts_comes_once():
    two = [*BUOY, ca("BOYLAT", LAT + 0.0001, scale=40000, cell="CA300001.000", rcid=9, COLOUR="green")]
    got = sm.sort_out(sm.read(two), LAT, LON, 100, PX)
    assert len(got) == 1 and got[0]["scale"] == 8000, got


def square(size):
    k = size / 111_195
    return {"rings": [[[LON - k, LAT - k], [LON + k, LAT - k], [LON + k, LAT + k], [LON - k, LAT + k], [LON - k, LAT - k]]]}


def test_everything_under_the_finger():
    line = {"paths": [[[LON - 0.01, LAT + 0.0003], [LON + 0.01, LAT + 0.0003]]]}
    far = {"paths": [[[LON - 0.01, LAT + 0.01], [LON + 0.01, LAT + 0.01]]]}
    got = sm.explain([ca("DEPARE", geometry=square(500), DRVAL1="5", DRVAL2="10"), ca("DEPARE", geometry=square(900), scale=40000, DRVAL1="0", DRVAL2="20"),
                      ca("SBDARE", NATSUR="mud,sand"), ca("CBLSUB", geometry=line, CATCBL="power line"), ca("PIPSOL", geometry=far), ca("SOUNDG", Depth="8.4"),
                      ca("RESARE", geometry=square(300), OBJNAM="Swimming area"), *BUOY], LAT, LON, 100, PX)
    assert [e[2] for e in got] == ["BOYLAT", "SOUNDG", "CBLSUB", "RESARE", "SBDARE", "DEPARE"], [e[2] for e in got]
    assert got[1][0] == "Depth 8.4 m" and got[2][:2] == ("Cable on the bottom", ["Don't anchor", "Power line"]) and got[3][0] == "Restricted area: Swimming area"
    assert got[-1][0] == "Between 5 and 10 m deep here", "the more detailed chart counts"


def test_dangers_say_how_deep():
    def one(**a):
        return sm.explain([ca("UWTROC", **a)], LAT, LON, 100, PX)[0]
    assert one(VALSOU="1.8")[:2] == ("Rock", ["Keep clear", "1.8 m of water over it at low water"])
    assert one(VALSOU="-0.6")[1][1] == "Stands 0.6 m above low water"
    assert one(WATLEV="awash")[1][1] == "Just awash at low water"
    assert one()[1][1] == "How deep is not known", "never left out"
    assert sm.explain([ca("SOUNDG", Depth="-1.2")], LAT, LON, 100, PX)[0][0] == "Dries: 1.2 m above low water"


def test_american_depths_and_areas():
    got = sm.explain([us("DEPARE", LAT, LON, geometry=square(500), Depth_range_value_1="5.4", Depth_range_value_2="9.1"), us("DEPCNT", LAT, LON, Value_of_depth_contour="5.4"),
                      us("RESARE", LAT, LON, geometry=square(300), Restriction="entry restricted,anchoring restricted", Information="Look for the sign", Object_name="Basin"),
                      us("NAVLNE", LAT, LON, Orientation="55.8"), us("UWTROC", LAT, LON, Value_of_sounding="-1.5", Scale_minimum="21999")], LAT, LON, 100, PX)
    assert [e[:2] for e in got] == [("Rock", ["Keep clear", "Stands 1.5 m above low water"]), ("Leading line", ["Two marks in one line show it", "Course 56° true"]),
                                    ("Restricted area: Basin", ["Entry restricted, anchoring restricted", "Look for the sign"]), ("Depth line, 5.4 m", []),
                                    ("Between 5.4 and 9.1 m deep here", [])], [e[:2] for e in got]


def test_a_long_note_ends_at_a_word():
    note = sm.explain([us("CTNARE", LAT, LON, geometry=square(300), Information="Most features are omitted " * 20)], LAT, LON, 100, PX)[0][1][0]
    assert len(note) <= 170 and note.endswith((" Most …", " features …", " are …", " omitted …")), note


def test_an_area_counts_only_from_inside():
    here = [ca("RESARE", geometry=square(300))]
    assert sm.explain(here, LAT, LON, 10, PX) and not sm.explain(here, LAT + 0.01, LON, 100, PX)


def test_every_kind_has_a_sample_or_none_but_never_an_error():
    import maplegend
    for kind in (*sm.BODY, *sm.CARRIED, *sm.THINGS, *sm.AREAS, "SOUNDG", "DEPCNT", "SBDARE", "DEPARE"):
        for title in ("", "Green spar buoy: T1", "Red can buoy"):
            maplegend.of_kind(kind, title)


if __name__ == "__main__":
    run_all(globals(), "sea marks")
