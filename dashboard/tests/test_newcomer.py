"""What somebody gets who has just installed this: the bridges and shipping lanes of Canada that come with the program, maps for where they are,
and no surprise on their phone's bill."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
HOME = tempfile.mkdtemp()
os.environ["HOME"] = HOME                       # nothing of the device's owner is there
os.environ.setdefault("TD_TOUR", HOME)
import numpy as np  # noqa: E402

import chart_fetch  # noqa: E402
import layers  # noqa: E402
import map_around  # noqa: E402
import mapareas  # noqa: E402
import marine  # noqa: E402
import run_tests  # noqa: E402
import sealanes  # noqa: E402
import store  # noqa: E402


def test_what_comes_along():
    assert marine.BRIDGES.startswith(ROOT) and len(np.load(marine.BRIDGES)) > 5000
    assert marine.bridges_in(49.28, -123.16, 49.33, -123.10), "no bridges at Vancouver"
    assert [l["key"] for l in layers.available()] == ["lanes"], "only what is really there is offered"
    assert {"lane", "zone"} <= {f["kind"] for f in sealanes.near(40, -90, 60, -40)}


def test_own_ones_first():
    os.makedirs(layers.DIR, exist_ok=True)
    own = os.path.join(layers.DIR, "lanes.sqlite")
    try:
        assert layers.file_of("lanes").startswith(ROOT) and layers.file_of("crown") == os.path.join(layers.DIR, "crown.sqlite")
        open(own, "w").close()
        assert layers.file_of("lanes") == own
    finally:
        os.remove(own)


def test_choice():
    assert mapareas.auto({}) == "off", "nothing comes by itself unless somebody wants it"
    assert mapareas.auto({"auto_maps": True}) == "wifi" and mapareas.auto({"auto_maps": False}) == "off" and mapareas.auto({"auto_maps": "all"}) == "all"
    old = mapareas.chosen
    mapareas.chosen = lambda: {"regional": True}
    try:
        assert mapareas.auto({"auto_maps": True}) == "all" and mapareas.auto({"auto_maps": "wifi"}) == "wifi"
    finally:
        mapareas.chosen = old


def test_phone_data():
    """Over a phone's hotspot nothing is fetched unless that was chosen, and then only on the charger."""
    run, battery_, how = map_around.subprocess.run, map_around.on_battery, map_around.how
    says = {"Connectivity": 4, "Metered": 1}
    map_around.subprocess.run = lambda a, **_k: type("R", (), {"stdout": f"u {says[a[-1]]}"})()
    try:
        got = {}
        for choice in ("wifi", "all"):
            for on_battery in (True, False):
                map_around.how, map_around.on_battery = (lambda c=choice: c), (lambda b=on_battery: b)
                got[choice, on_battery] = map_around.network()
        assert got == {("wifi", True): "paid", ("wifi", False): "paid", ("all", True): "paid", ("all", False): "good"}, got
        says["Metered"], map_around.how = 4, lambda: "wifi"
        assert map_around.network() == "good"
        says["Connectivity"] = 1
        assert map_around.network() == "none"

        kept = {}
        mapareas.read_json, mapareas.write_json = lambda _f, _d: dict(kept), lambda _f, d: kept.update(d)

        def waits():
            chart_fetch._net[0] = -1e9
            return chart_fetch.over_a_phone()
        says.update(Connectivity=4, Metered=1)
        assert waits(), "the charts wait for a real Wi-Fi: over a phone they would cost its data"
        mapareas.allow_phone()                  # but a person who starts them there was told so, and means it
        assert not waits() and mapareas.phone_allowed()
        kept["phone"] -= 13 * 3600
        assert waits(), "that doesn't hold for the next day"
        says["Metered"] = 4
        assert not waits()
    finally:
        map_around.subprocess.run, map_around.on_battery, map_around.how = run, battery_, how
        chart_fetch._net[:], mapareas.read_json, mapareas.write_json = (-1e9, False), store.read_json, store.write_json


def test_both_countries():
    """New areas: Canada's charts and depths there, in American waters what boat routes need, and elsewhere no questions."""
    got, old = [], (chart_fetch.follow_charts, chart_fetch.fetch_depths, mapareas.added, chart_fetch.status, chart_fetch.feeds.Online.known, sys.argv)
    chart_fetch.follow_charts = lambda *b: got.append(("charts", b[0]))
    chart_fetch.fetch_depths = lambda s, w, n, e, label, who="CA": got.append((who, s))
    chart_fetch.status = lambda _t: None
    sys.argv = ["chart_fetch.py"]
    try:
        chart_fetch.feeds.Online.known.set()
        for box, want in (((49.0, -125.0, 50.0, -123.5), {"charts", "CA", "US"}), ((37.0, -123.0, 38.0, -121.5), {"US"}), ((47.0, -52.9, 48.0, -52.0), {"charts", "CA"}), ((59.0, 10.0, 60.0, 11.5), set())):
            got.clear()
            mapareas.added = lambda _kind=None, box=box: [box]
            chart_fetch.main()
            assert {k for k, _s in got} == want, (box, got)
    finally:
        chart_fetch.follow_charts, chart_fetch.fetch_depths, mapareas.added, chart_fetch.status, _known, sys.argv = old


if __name__ == "__main__":
    run_tests.run_all(globals(), "newcomer")
