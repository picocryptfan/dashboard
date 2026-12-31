"""Wind and waves on a boat's way, and the better time to leave (departure.py). A made-up forecast."""
import os
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
os.environ.setdefault("TD_TOUR", tempfile.gettempdir())
os.environ["TZ"] = "America/Toronto"
time.tzset()
import numpy as np  # noqa: E402

import departure  # noqa: E402
import run_tests  # noqa: E402
import units  # noqa: E402
import wxgrid  # noqa: E402

NOW = time.mktime((2027, 6, 1, 9, 20, 0, 0, 0, -1))
START = NOW - NOW % 3600
WAY = [(43.60, -79.30), (43.60, -78.80), (43.50, -78.30)]          # some 82 km


def forecast(wind, waves=None, hours=wxgrid.HOURS, middle=(44.0, -79.0)):
    """wind(h, lat, lon) in knots, waves in metres; h hours from START."""
    f = wxgrid.Forecast.__new__(wxgrid.Forecast)
    f.app = types.SimpleNamespace(state={"wx_model": "ca"})
    key = (*middle, 0, "ca")
    a = wxgrid.Area(key, START + 3600 * np.arange(hours), {}, START)
    h, la, lo = np.meshgrid(np.arange(hours), a.lats, a.lons, indexing="ij")
    kn = np.vectorize(wind, otypes=[float])(h, la, lo)
    a.data = {"east": (kn * departure.KN).astype(np.float32), "north": np.zeros_like(kn, np.float32), "gust": (kn * 1.5 * departure.KN).astype(np.float32)}
    if waves:
        a.data["waves"] = np.vectorize(waves, otypes=[float])(h, la, lo).astype(np.float32)
    f.areas = [a]
    return f


def test_when_it_gets_there():
    """The wind where the boat is at that hour: it rises in the east in the evening, long after the start."""
    f = forecast(lambda h, la, lo: 25 if lo > -78.6 and h >= 6 else 5)
    slow, fast = departure.advise(f, WAY, 5, NOW), departure.advise(f, WAY, 25, NOW)
    assert 20 < slow["now"]["wind"] <= 25.1 and slow["now"]["at"] > 50 and fast["now"]["wind"] < 6, (slow, fast)
    assert slow["now"]["waves"] is None and abs(slow["now"]["gust"] - 1.5 * slow["now"]["wind"]) < 0.5


def test_calmer():
    f = forecast(lambda h, la, lo: 24 if h < 20 else 8, lambda h, la, lo: 1.8 if h < 22 else 0.4)
    got = departure.advise(f, WAY, 10, NOW)
    c = got["calmer"]
    assert got["now"]["wind"] > 23 and got["now"]["waves"] > 1.7 and c["wind"] < 9 and c["waves"] < 0.5
    assert time.localtime(c["leave"])[2:5] == (2, 7, 0), time.localtime(c["leave"])              # the first hour of the next day when it is calm all the way
    night = departure.advise(forecast(lambda h, la, lo: 5 if h % 24 in (15, 16, 17) else 24), [WAY[0], (43.6, -79.25)], 10, NOW)
    assert night["calmer"] is None, "it is only calm at midnight"


def test_no_advice_without_need():
    assert departure.advise(forecast(lambda h, la, lo: 9 if h < 10 else 2), WAY, 10, NOW)["calmer"] is None            # it is calm enough now
    assert departure.advise(forecast(lambda h, la, lo: 22 if h < 10 else 19), WAY, 10, NOW)["calmer"] is None          # hardly any better


def test_known_in_part():
    f = forecast(lambda h, la, lo: 10, hours=6)
    got = departure.advise(f, WAY, 5, NOW)
    assert got["now"]["known"] < 0.7 and got["calmer"] is None
    assert departure.advise(forecast(lambda h, la, lo: 10, middle=(60.0, -120.0)), WAY, 5, NOW) is None
    f.areas = []
    assert departure.advise(f, WAY, 5, NOW) is None and departure.advise(forecast(lambda *_a: 5), WAY[:1], 5, NOW) is None


def test_words():
    import page_hazards
    page = page_hazards.HazardPage
    app = types.SimpleNamespace(speed=0, settings={}, forecast=forecast(lambda h, la, lo: 24 if h < 20 else 8, lambda h, la, lo: 1.8 if h < 22 else 0.4))
    app.boat_kn = lambda: page.boat_kn(app)
    real, unit = departure.time.time, units.HEIGHT
    departure.time.time, units.HEIGHT = lambda: NOW, "m"
    try:
        app.settings["cruise_kn"] = 10
        (line,) = page.sea_words(app, {"shape": WAY})
        now, calm = line.split(". ", 1)
        assert "Leaving now: wind up to 24 kn, gusts 36, waves 1.8 m" in now and "span" in now, now
        assert calm == "<b>Calmer from Wednesday 07:00</b>: wind up to 8 kn, gusts 12, waves 0.4 m", calm
        app.speed = 6.0
        assert "On the way" in page.sea_words(app, {"shape": WAY})[0]
        app.forecast.areas = []
        assert page.sea_words(app, {"shape": WAY}) == []
        assert page.boat_kn(types.SimpleNamespace(speed=None, settings={})) == 5 and page.boat_kn(types.SimpleNamespace(speed=1, settings={"cruise_kn": 7.5})) == 7.5
    finally:
        departure.time.time, units.HEIGHT = real, unit


def test_quick():
    f = forecast(lambda h, la, lo: 15, lambda h, la, lo: 1.0)
    took = []
    for _ in range(3):                          # the best of three: something else may be at work on the device just then
        t = time.perf_counter()
        departure.advise(f, WAY, 6, NOW)
        took.append(time.perf_counter() - t)
    assert min(took) < 0.4, f"it is worked out while the card opens: {took}"


if __name__ == "__main__":
    run_tests.run_all(globals(), "departure")
