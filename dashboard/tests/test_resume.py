"""What is under way comes back after a restart: directions, recordings, trip times. Run: python3 tests/test_resume.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import awake      # noqa: E402
import going      # noqa: E402
import nav        # noqa: E402
import voicenav   # noqa: E402
from run_tests import run_all  # noqa: E402

LAT, K = 43.4, 1 / 111195


class Voice:
    said = ()

    def say(self, text, urgent=False):
        self.said = (*self.said, text)


def route(km=20):
    """Straight north: the first half fast, the second slow."""
    shape = [(LAT + i * 100 * K, -79.25) for i in range(km * 10 + 1)]
    mid = len(shape) // 2
    steps = [{"text": "Drive north.", "km": km / 2, "s": 360, "pt": shape[0], "i": 0, "type": 1},
             {"text": "Turn left.", "km": km / 2, "s": 1080, "pt": shape[mid], "i": mid, "type": 15},
             {"text": "You have arrived.", "km": 0, "s": 0, "pt": shape[-1], "i": len(shape) - 1, "type": 4}]
    return {"shape": shape, "steps": steps, "km": km, "s": 1440, "dest": shape[-1], "legs": [], "costing": "auto"}




def test_route_comes_back_the_same():
    with tempfile.TemporaryDirectory() as d:
        k = going.Keep(d, on=True)
        r = route()
        r.update(profile=object(), at_leg=2, legs=[{"from": (43.4, -79.25), "to": (43.5, -79.25), "km": 11.1, "brg": 0.0}])
        k.put("route", going.route_to_keep(r))
        k.put("now", {"ts": 1.0, "guide": {"said": {1: ["far"]}}})
        k.wait()
        back = going.route_again(going.Keep(d, on=True).read("route"))
        assert back["shape"] == r["shape"] and back["dest"] == r["dest"] and back["legs"] == r["legs"] and back["steps"] == r["steps"]
        assert "profile" not in back and "at_leg" not in back
        k.put("now", None)
        k.wait()
        assert going.Keep(d, on=True).read("now") is None


def test_a_broken_file_is_no_file():
    with tempfile.TemporaryDirectory() as d:
        k = going.Keep(d, on=True)
        with open(k.path("now"), "w") as f:
            f.write('{"ts": 12')
        assert k.read("now") is None


def test_guide_goes_on_without_repeating_itself():
    r = route()
    a = voicenav.Guide(r, Voice())
    for i in range(0, 95):
        a.update(r["shape"][i], 27)
    b = voicenav.Guide(r, Voice())
    b.go_on(a.far, {str(k): sorted(v) for k, v in a.said.items()}, a.reroutes)
    o = b.update(r["shape"][95], 27)
    assert o["text"] == a.update(r["shape"][95], 27)["text"]
    assert not any("Drive north" in s for s in b.sp.said), b.sp.said


def test_time_left_follows_the_steps():
    g = voicenav.Guide(route(), Voice())
    assert abs(g.left_s(0) - 1440) < 1
    assert abs(g.left_s(5000) - 1260) < 3
    assert abs(g.left_s(10000) - 1080) < 3
    assert g.left_s(g.total_m()) < 1


def test_trip_whole_time_stays_and_pace_is_learned():
    r, now = route(200), 1000.0
    r["s"] = 7200
    t = voicenav.Trip("road", 200)
    left_s, left_km = 7200.0, 200.0
    first = t.step(now, left_km, 27, left_s)
    assert abs(first["whole_s"] - 7200) < 5
    for _ in range(3600):                       # 20 % slower than reckoned
        now, left_s, left_km = now + 1, left_s - 1 / 1.2, left_km - 200 / 7200 / 1.2
        o = t.step(now, left_km, 23, left_s)
    assert abs(o["whole_s"] - 8640) < 200, o
    before = t.driven
    for _ in range(1800):                       # half an hour for lunch
        now += 1
        rest = t.step(now, left_km, 0, left_s)
    assert t.driven == before and abs(rest["left_s"] - o["left_s"]) < 0.05 * o["left_s"]


def test_trip_after_a_new_route_and_a_restart():
    t = voicenav.Trip("road", 100)
    t.step(0, 100, 25, 3600)
    t.step(20, 99.5, 25, 3580)
    t.replaced(60, 70)                          # 40 km done, 70 from here
    assert abs(t.step(40, 70, 25, 2500)["whole_km"] - 110) < 0.01
    again = voicenav.Trip("road", 70, t.kept())
    assert abs(again.step(5000, 70, 25, 2500)["whole_km"] - 110) < 0.01 and again.driven == t.driven


def test_screen_stays_on_only_while_needed():
    asked = []

    def desktop(k, method, args, done):
        asked.append((k, method))
        done(7 if method == "Inhibit" else 0)
    a = awake.Awake(desktop)
    a.want("Directions", True)
    a.want("Directions", True)
    assert sorted(asked) == [("screen", "Inhibit"), ("sleep", "Inhibit")]
    a.want("Recording a track", False)
    assert asked[2:] == [("screen", "UnInhibit")]
    a.want(None, False)
    assert asked[3:] == [("sleep", "UnInhibit")] and not a.have


def test_boat_uses_its_usual_speed():
    t = voicenav.Trip("marine", 18.52)
    o = t.step(0, 18.52, 0)
    assert o["guess"] and abs(o["left_s"] - 7200) < 1
    for i in range(1, 1200):
        o = t.step(i, 18.52, 10 / 1.943844)
    assert not o["guess"] and abs(o["left_s"] - 3600) < 40


def test_new_route_goes_on_along_the_old_one():
    old = route()
    short = {"shape": [(LAT + 20 * 100 * K, -79.24), (LAT + 60 * 100 * K, -79.24), (LAT + 79 * 100 * K, -79.25), old["shape"][80]], "km": 7.0, "s": 300,
             "steps": [{"text": "Drive north on the side road.", "km": 6, "s": 260, "i": 0, "pt": (0, 0)}, {"text": "Turn right.", "km": 1, "s": 40, "i": 2, "pt": (0, 0)},
                       {"text": "You have arrived.", "km": 0, "s": 0, "i": 3, "pt": (0, 0)}]}
    short["shape"].insert(-1, short["shape"][-1])           # the router ends with the same point twice
    short["steps"][-1]["i"] = 4
    r = voicenav.joined(short, old, 80)
    assert [s["text"] for s in r["steps"]] == ["Drive north on the side road.", "Turn right.", "Turn left.", "You have arrived."]
    assert r["shape"][r["steps"][2]["i"]] == old["shape"][100] and r["steps"][-1]["i"] == len(r["shape"]) - 1
    assert abs(r["km"] - 19) < 0.05 and abs(r["s"] - (300 + 72 + 1080)) < 2, (r["km"], r["s"])
    assert abs(sum(s["s"] for s in r["steps"]) - r["s"]) < 1
    assert r["dest"] == old["dest"]


def test_no_new_route_that_turns_round_where_they_meet():
    old = route()
    short = {"shape": [(LAT + 95 * 100 * K, -79.24), (LAT + 81 * 100 * K, -79.25), old["shape"][80]], "km": 2.0, "s": 90,
             "steps": [{"text": "Drive south.", "km": 2, "s": 90, "i": 0}, {"text": "You have arrived.", "km": 0, "s": 0, "i": 2}]}
    assert voicenav.joined(short, old, 80) is None



def test_a_highway_exit_is_told_three_times():
    said = []

    class Voice:
        def say(self, text, urgent=False):
            said.append(text)
    g = voicenav.Guide(route(), Voice())
    at = g.step_pos(g.r["steps"][1])
    heard = []
    for m in range(int(at) - 2600, int(at), 30):
        i = min(int(m // 100), len(g.shape) - 2)
        f = m / 100 - i
        a, b = g.shape[i], g.shape[i + 1]
        n = len(said)
        g.update((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), 30)
        heard += [round(at - m) for _ in said[n:] if m > at - 2500]
    assert len(heard) == 3 and heard[0] > 1900 and 550 < heard[1] < 700 and 250 < heard[2] < 320, (heard, said)


GPX = ('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Dashboard" xmlns="http://www.topografix.com/GPX/1/1">\n'
       '<trk><name>Leg 1</name><trkseg>\n%s</trkseg></trk>\n<trk><name>Leg 2</name><trkseg>\n%s</trkseg></trk>\n</gpx>\n')


def dot(i):
    t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_790_000_000 + i * 10))
    return f'<trkpt lat="{46 + i * 0.001:.7f}" lon="-79.2500000"><ele>5.0</ele><time>{t}</time></trkpt>\n'


def test_recording_is_read_from_its_file():
    with tempfile.TemporaryDirectory() as d:
        path = f"{d}/a.gpx"
        with open(path, "w") as f:
            f.write(GPX % (dot(0) + dot(1) + dot(2), dot(2) + dot(3)))
        pts, breaks, leg, leg_at, whole = nav.recorded(path)
        assert len(pts) == 4 and not breaks and leg == 2 and whole is None and leg_at == 3, (len(pts), breaks, leg, leg_at)


def test_recording_cut_off_by_a_power_cut():
    whole_text = GPX % (dot(0) + dot(1) + dot(2), dot(2) + dot(3) + dot(4))
    for cut in range(whole_text.index("<trkpt") + 5, len(whole_text), 7):
        with tempfile.TemporaryDirectory() as d:
            path = f"{d}/a.gpx"
            with open(path, "w") as f:
                f.write(whole_text[:cut])
            got = nav.recorded(path)
            assert got, f"nothing read when cut at {cut}: …{whole_text[cut - 40:cut]!r}"
            assert len(got[0]) >= max(0, whole_text[:cut].count("</trkpt>\n") - 1), cut


def test_recording_goes_on_in_the_same_file():
    with tempfile.TemporaryDirectory() as d:
        path = f"{d}/a.gpx"
        with open(path, "w") as f:
            f.write((GPX % (dot(0) + dot(1), dot(1) + dot(2)))[:-12])
        n = nav.Nav(None)
        assert n.record_on(path, since=1_790_000_000)
        assert n.recording and len(n.track) == 3 and n.leg_n == 2
        assert nav.recorded(path)[4] is None, "the file was not repaired"
        n.recording = False


if __name__ == "__main__":
    run_all(globals(), "resume")
