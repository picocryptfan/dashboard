"""Trip recorder: starts and stops by itself, loses little in a power cut, and the report finds what went wrong."""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import blackbox         # noqa: E402

T0 = 1_800_000_000


def at(m, s, speed=20, **more):
    """A position m metres north of the start."""
    return {"class": "TPV", "mode": 3, "lat": 43.7 + m / 111_195, "lon": -79.4, "speed": speed, "track": 0, "eph": 3.0, **more}, T0 + s


def drive(r, frm, to, s, step=20):
    for i, m in enumerate(range(frm, to, step)):
        fix, now = at(m, s + i)
        r.fix(fix, "good", "car", now)
    return s + i + 1


def stop(r):
    t = r.stop()
    if t:
        t.join()


def test_by_itself(d):
    r = blackbox.Recorder(d)
    for s in range(300):                    # parked: the position wanders a little
        fix, now = at(s % 7, s, 0.1)
        r.fix(fix, "good", "car", now)
    assert r.file is None and not os.listdir(d)
    r.note("page", T0 + 299, name="map")
    end = drive(r, 0, 20_000, 300)
    assert r.file
    for s in range(end, end + 1000):        # parked again
        fix, now = at(20_000 + s % 7, s, 0.1)
        r.fix(fix, "good", "car", now)
    for t in threading.enumerate():
        if t is not threading.current_thread() and not t.daemon:
            t.join()
    assert r.file is None and len(blackbox.trips(d)) == 1 and blackbox.trips(d)[0].endswith(".gz")
    e = blackbox.load(blackbox.trips(d)[0])
    assert e[0]["t"] < T0 + 300 and any(x["k"] == "page" for x in e)        # with the minute before it
    assert abs(float(blackbox.report(e)[0].split(", ")[1].split()[0]) - 20) < 0.2, blackbox.report(e)[0]
    assert not any("GPS" in x for x in blackbox.report(e))


def test_a_jump_starts_nothing(d):
    r = blackbox.Recorder(d)
    for s in range(100):
        fix, now = at(5000 if s == 50 else 0, s, 0.0)
        r.fix(fix, "doubtful" if s == 50 else "good", "car", now)
    assert r.file is None


def test_power_cut(d):
    r = blackbox.Recorder(d)
    drive(r, 0, 4000, 0)
    path = r.path
    with open(path, "a") as f:
        f.write('{"t": 18000')              # cut off in the middle of a line
    again = blackbox.Recorder(d)            # the next start packs it
    assert again.file is None and blackbox.trips(d) == [path + ".gz"]
    e = [x for x in blackbox.load(path + ".gz") if x["k"] == "fix"]
    assert e[-1]["t"] - e[0]["t"] > 185, e[-1]["t"] - e[0]["t"]              # of 200 s


def test_report(d):
    r = blackbox.Recorder(d)
    s = drive(r, 0, 2000, 0)
    r.note("warning", T0 + s, name="Flooded road", m=800, id="m1")
    r.note("problem", T0 + s, page="map")
    s = drive(r, 2600, 4000, s + 30)        # a tunnel
    fix, now = at(9000, s)                  # nonsense
    r.fix(fix, "doubtful", "car", now)
    drive(r, 4000, 5000, s + 1)
    stop(r)
    text = "\n".join(blackbox.report(blackbox.load(blackbox.trips(d)[0])))
    for words in ("no position for 31 s", "jumped", "Flooded road", "PROBLEM NOTED"):
        assert words in text, (words, text)


def test_off_keep_and_erase(d):
    r = blackbox.Recorder(d, on=False)
    drive(r, 0, 4000, 0)
    assert r.file is None and not os.listdir(d)
    r.on = True
    for i in range(blackbox.KEEP + 4):
        r.start(T0 + i * 100)
        stop(r)
    assert len(blackbox.trips(d)) == blackbox.KEEP
    r.start(T0 + 10_000)
    r.erase()
    assert os.listdir(d) == [os.path.basename(r.path)]
    stop(r)


def test_freezes(d):
    r = blackbox.Recorder(d)
    r.watch()
    r.start()
    for i in range(12):
        time.sleep(0.05)
        r.watch()
    time.sleep(0.8)                         # the screen stands still
    r.watch()
    time.sleep(0.3)
    r.watch()
    stop(r)
    got = [e for e in blackbox.load(blackbox.trips(d)[0]) if e["k"] in ("freeze", "tablet")]
    assert [e["k"] for e in got].count("freeze") == 1 and 0.7 < next(e["s"] for e in got if e["k"] == "freeze") < 1, got
    assert "test_freezes" in str(got) and any(e["k"] == "tablet" and e["mb"] for e in got)


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as t:
                f(t)
    print("trip recorder tests: all passed")
