"""Tracks: recording in pieces and legs, dividing at stops, cutting, joining, keeping on the map, and reading other programs' files."""
import os
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

TMP = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import datalayers  # noqa: E402
import nav  # noqa: E402
import store  # noqa: E402
import tracks  # noqa: E402

nav.TRACKS = TMP
T0 = 1_800_000_000


def ride(minutes=10, kmh=36, lat=43.8, lon=-79.35, t=T0, step=2):
    """Straight north at a steady speed."""
    n = int(minutes * 60 / step)
    return [(lat + kmh / 3.6 * step * i / 111195, lon, 20.0, t + i * step) for i in range(n + 1)]


def leg(pts, name="", keep=None, note=""):
    return {"name": name, "note": note, "keep": keep, "pts": pts}


def test_figures():
    f = tracks.figures(ride())
    assert abs(f["km"] - 6) < 0.02 and f["s"] == 600 and abs(f["avg"] - 36) < 0.3 and abs(f["top"] - 36) < 0.5, f
    assert tracks.figures([(46, -63, None, None), (43.41, -63, None, None)])["avg"] is None
    hills = [(46 + i / 1000, -63, e, T0 + i * 60) for i, e in enumerate((0, 2, 0, 3, 50, 48, 51, 10, 40))]
    assert 75 < tracks.climb(hills) < 85, tracks.climb(hills)
    assert tracks.lasted(45) == "45 s" and tracks.lasted(600) == "10 min" and tracks.lasted(3900) == "1 h 05 min"
    assert "average 36" in tracks.told(f)


def test_divided_at_stops():
    a = ride(5)
    end = a[-1]
    stop = [(end[0] + 0.00003 * (i % 2), end[1], 20.0, end[3] + 60 * i) for i in range(1, 11)]
    b = ride(5, lat=end[0], t=stop[-1][3] + 5)
    parts = tracks.divide(leg(a + stop + b))
    assert len(parts) == 2, [len(p["pts"]) for p in parts]
    pause = parts[1]["pts"][0][3] - parts[0]["pts"][-1][3]
    assert 540 < pause < 680, pause
    assert len(tracks.divide(leg(ride(20, kmh=4)))) == 1            # a slow walk is no stop
    assert len(tracks.divide(leg([p[:3] + (None,) for p in a]))) == 1
    many = []
    t, lat = T0, 43.4
    for _ in range(120):                                            # a delivery round
        r = ride(1, lat=lat, t=t)
        many += r
        lat, t = r[-1][0], r[-1][3] + 300
    assert 1 <= len(tracks.divide(leg(many))) <= tracks.MOST_LEGS


def test_changes_and_undo():
    doc = {"name": "T", "path": f"{TMP}/x.gpx", "notes": [], "legs": [leg(ride())]}
    tracks.name_legs(doc)
    old = tracks.snapshot(doc)
    assert not tracks.cut(doc, 0, 0) and not tracks.cut(doc, 0, 300) and tracks.cut(doc, 0, 100)
    assert [x["name"] for x in doc["legs"]] == ["Leg 1", "Leg 2"] and doc["legs"][0]["pts"][-1] == doc["legs"][1]["pts"][0]
    doc["legs"][1].update(name="Back road", keep="road", note="Muddy & <wet>")
    assert len(old["legs"]) == 1 and old["legs"][0]["keep"] is None                 # the state before is untouched
    assert tracks.join(doc, 0) and not tracks.join(doc, 0)
    assert len(doc["legs"][0]["pts"]) == 301 and doc["legs"][0]["keep"] == "road" and doc["legs"][0]["note"] == "Muddy & <wet>"


def test_saved_and_read_again():
    folder = f"{TMP}/save"
    os.makedirs(folder)
    pts = ride(3)
    doc = {"name": "Sunday & <rain>", "path": f"{folder}/a.gpx", "legs": [leg(pts[:50], "Out"), leg(pts[49:], "Woods “loop”", "trail", "two\nlines é")],
           "notes": [{"lat": 43.8, "lon": -79.35, "text": "Gate & key", "ts": T0}]}
    assert tracks.save(doc, f"{folder}/.originals")
    got = tracks.load(doc["path"])
    assert got["name"] == doc["name"] and got["notes"] == doc["notes"] and [(x["name"], x["keep"], x["note"]) for x in got["legs"]] == \
        [("Out", None, ""), ("Woods “loop”", "trail", "two\nlines é")]
    assert all(abs(a[0] - b[0]) < 1e-6 and a[3] == b[3] for a, b in zip(got["legs"][1]["pts"], pts[49:]))
    first = open(doc["path"]).read()
    del doc["legs"][0]
    assert tracks.save(doc, f"{folder}/.originals") and len(tracks.load(doc["path"])["legs"]) == 1
    doc["name"] = "again"
    assert tracks.save(doc, f"{folder}/.originals") and open(f"{folder}/.originals/a.gpx").read() == first      # as it was first recorded
    assert not tracks.save({**doc, "path": f"{TMP}/no such folder/a.gpx"})

    kept = tracks.gather(folder, f"{TMP}/kept.json")
    assert len(kept) == 1 and kept[0]["keep"] == "trail" and kept[0]["name"].startswith("Woods") and len(kept[0]["pts"]) == 2        # straight: two points do
    assert tracks.kept(f"{TMP}/kept.json")[0]["note"] == "two\nlines é" and tracks.kept(f"{TMP}/none.json") == []
    old, tracks.kept = tracks.kept, lambda: kept
    try:
        said = datalayers.mine_at((pts[60][0] + pts[70][0]) / 2, -79.35, 15)
        assert said and said[0].startswith("Your trail: Woods") and datalayers.mine_at(43.7, -79.95, 15) == []
    finally:
        tracks.kept = old


def test_other_programs_files():
    p = f"{TMP}/other.gpx"
    for body, legs in (('<gpx xmlns="http://www.topografix.com/GPX/1/0"><rte><name>R</name><rtept lat="46" lon="-63"/><rtept lat="43.5" lon="-63"/></rte></gpx>', 1),
                       ('<gpx><trk><trkseg><trkpt lat="46" lon="-63"><ele>x</ele></trkpt><trkpt lat="a" lon="-63"/></trkseg></trk></gpx>', None),
                       ('<gpx><trk><trkseg><trkpt lat="46" lon="-63"><time>nonsense</time></trkpt><trkpt lat="43.5" lon="-63"/></trkseg></trk></gpx>', 1),
                       ("<gpx>", None), ("", None), ("not xml", None)):
        with open(p, "w") as f:
            f.write(body)
        d = tracks.load(p)
        assert (d and len(d["legs"])) == legs, (body, d)
    assert tracks.load(f"{TMP}/missing.gpx") is None and tracks.finish(f"{TMP}/missing.gpx") is None
    assert not tracks.ours(p) and tracks.ours(f"{tracks.FOLDER}/x.gpx")


def test_recording():
    """Legs, a pause and a note while recording; the file is whole after every point, as if the power had failed."""
    n = nav.Nav.__new__(nav.Nav)
    n.trip, n.trip_fix, n.last_trip_save, n.recording = {"km": 0.0, "odo": 0.0, "moving_s": 0.0, "max_kmh": 0.0}, None, 1e12, False
    clock, real = [float(T0)], time.time
    time.time = lambda: clock[0]
    try:
        assert n.start_recording() and not n.new_leg()

        def go(count, lat):
            for i in range(count):
                clock[0] += 5
                n.on_fix(lat + i * 0.0005, -79.35, 11, 12.0)
                ET.parse(n.track_file)
        go(20, 43.80)
        assert n.new_leg() and not n.new_leg()
        go(20, 43.81)
        n.add_note(43.805, -79.35, "Bridge out")
        n.pause(True)
        before = len(n.track)
        go(5, 44.00)
        assert len(n.track) == before and n.paused
        n.pause(False)
        go(20, 44.10)
        clock[0] += 900                     # no GPS for a quarter of an hour
        go(20, 44.30)
        km, pieces = n.track_km(), len(n.track_pieces())
        path, _count = n.stop_recording()
        assert 3.5 < km < 5.5, km           # neither the pause nor the gap count
        assert pieces == 3 and not n.track
    finally:
        time.time = real
    doc = tracks.finish(path)
    assert [x["name"] for x in doc["legs"]] == ["Leg 1", "Leg 2", "Leg 3", "Leg 4"], [x["name"] for x in doc["legs"]]
    assert doc["notes"][0]["text"] == "Bridge out" and not doc["name"].startswith("track-")
    assert abs(sum(tracks.figures(x["pts"])["km"] for x in doc["legs"]) - km) < 0.05


def test_long_tracks_are_quick():
    pts = [(46 + i * 1e-5, -79.35 + (i % 700) * 1e-5, 10.0, T0 + i) for i in range(36_000)]        # ten hours
    doc = {"name": "L", "path": f"{TMP}/long.gpx", "notes": [], "legs": [leg(pts, "L", "trail")]}
    t = time.process_time()
    assert tracks.save(doc, TMP) and len(tracks.load(doc["path"])["legs"][0]["pts"]) == 36_000
    tracks.divide(doc["legs"][0]), tracks.figures(pts), tracks.thin(pts)
    assert time.process_time() - t < 12, time.process_time() - t


if __name__ == "__main__":
    assert not store.READONLY
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t = time.time()
            fn()
            print(f"ok  {name}  {time.time() - t:.1f} s", flush=True)
    print("track tests: all passed")
    os._exit(0)
