"""Shortwave predictions and space weather, without internet."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import numpy as np  # noqa: E402

import hf  # noqa: E402
import page_prop  # noqa: E402
import radio  # noqa: E402
from engine import View  # noqa: E402

HOME = (43.64, -79.38)
LONDON = (51.5, -0.1)
NOON = 1798221600 // 86400 * 86400 + 14 * 3600          # 25 December 2026, 14 UTC


def test_day_and_night():
    """Known facts of radio: over the winter Atlantic 20 m works by day and 80 m by night, and more sunspots open 10 m."""
    names = [b for b, _ in hf.BANDS]
    times, g, muf = hf.day(HOME, LONDON, 70, start=NOON)
    assert times[0] == NOON and g.shape == (24, len(hf.BANDS))
    assert g[0, names.index("20 m")] > 70 > 20 > g[0, names.index("80 m")]
    night = 12                                          # 02 UTC
    assert g[night, names.index("80 m")] > 70 and g[night, names.index("20 m")] < 10
    assert muf[0] > 2 * muf[night]
    assert hf.day(HOME, LONDON, 150, start=NOON)[1][0, -1] > hf.day(HOME, LONDON, 10, start=NOON)[1][0, -1] + 20
    voice = hf.day(HOME, LONDON, 70, mode="Voice", start=NOON)[1]
    whip = hf.day(HOME, LONDON, 70, watts=5, gain=-9, start=NOON)[1]
    assert voice.sum() < g.sum() and whip.sum() < g.sum()


def test_hours_are_utc():
    """The highest frequency is reached when it is about noon in the middle of the way."""
    for there in (LONDON, (35.7, 139.7), (-33.9, 151.0)):
        times, _, muf = hf.day(there, (there[0] + 3, there[1]), 70, start=NOON)
        noon = (12 - there[1] / 15) % 24                # UTC hour of noon there
        best = time.gmtime(times[int(muf.argmax())]).tm_hour
        assert min((best - noon) % 24, (noon - best) % 24) <= 4, (there, best, noon)


def test_nearby_and_overhead():
    near = hf.day(HOME, HOME, 70, mode="Voice", start=NOON)
    up = hf.overhead(HOME, 70, start=NOON)
    assert len(up) == 24 and 4 < up[0] < 12 and up[14] < up[0]
    assert near[1][0, 2] > 50                           # 40 m to the neighbours at midday
    assert near[1][:, -1].max() < 5                     # never on 10 m


def test_live_sunspots():
    """Ionosondes that measure what the model says for 40 sunspots give 40 back; too few or old ones give nothing."""
    places = [(42.6, -71.5), (50.0, 14.6), (30.4, -86.7), (37.9, -75.5), (54.6, 13.4)]
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(NOON))
    st = [{"lat": a, "lon": b, "fof2": hf.overhead((a, b), 40, start=NOON)[0], "time": stamp} for a, b in places]
    n, used = hf.live_sunspots(st, HOME, now=NOON + 600)
    assert used == 5 and abs(n - 40) < 4, n
    assert hf.live_sunspots(st[:2], HOME, now=NOON) is None
    assert hf.live_sunspots(st, HOME, now=NOON + 5 * 3600) is None
    st.append({"lat": 45.0, "lon": -70.0, "fof2": None, "time": stamp})
    st.append({"lat": 45.0, "lon": -70.0, "fof2": 19.0, "time": stamp})     # a broken one near us changes nothing
    assert abs(hf.live_sunspots(st, HOME, now=NOON)[0] - 40) < 4


def test_words():
    grid = np.zeros((24, len(hf.BANDS)))
    grid[0, 2], grid[0, 4], grid[5, 6] = 80, 90, 70
    now, later = hf.say(grid, list(range(24)))
    assert [b for b, _ in now] == ["20 m", "40 m"] and later == [("15 m", 5)]


def test_map_layer():
    layer = page_prop.ReachLayer()
    data = np.zeros((len(hf.LATS), len(hf.LONS)))
    data[hf.LATS.tolist().index(50), hf.LONS.tolist().index(5)] = 100
    layer.set(data)
    assert layer.at(np.array([50.0]), np.array([5.0]))[0, 0] == 100
    assert abs(layer.at(np.array([50.0]), np.array([7.5]))[0, 0] - 50) < 1e-6
    data[:, 0] = 60                                     # across the date line
    assert abs(layer.at(np.array([0.0]), np.array([177.5]))[0, 0] - 30) < 1e-6
    got = []
    layer.draw(None, View(50, 5, 3, 800, 500), got.append)
    assert len(got) == 1
    assert layer.table[0, 3] == 0 and layer.table[100, 3] > 140


def test_space_weather():
    files = {
        "products/noaa-planetary-k-index-forecast.json": json.dumps([
            {"time_tag": "2026-12-25T12:00:00", "kp": 5.33, "observed": "observed", "noaa_scale": "G1"},
            {"time_tag": "2026-12-26T00:00:00", "kp": 3.0, "observed": "predicted", "noaa_scale": None}]),
        "products/noaa-scales.json": json.dumps({"0": {"R": {"Scale": "2"}, "S": {"Scale": "0"}, "G": {"Scale": None}}}),
        "products/summary/solar-wind-speed.json": '[{"proton_speed": 581, "time_tag": "2026-12-25T19:03:00Z"}]',
        "products/summary/solar-wind-mag-field.json": '[{"bt": 4, "bz_gsm": -3, "time_tag": "2026-12-25T19:03:00Z"}]',
        "json/goes/primary/xray-flares-latest.json": '[{"current_class": "B4.2", "max_class": "M1.0", "max_time": "2026-12-25T16:17:00Z"}]',
        "text/drap_global_frequencies.txt": "# a table\n#\n    -178 -174 -170\n   ----\n 89 | 0.0 0.0 0.0\n 87 | 0.0 12.5 0.0\n"}
    s = radio.space_weather(lambda n: files[n].encode())
    assert s["kp"][0] == [1798200000, 5.33, "observed"] and s["scales"] == {"R": "2", "S": "0", "G": None}
    assert s["wind"] == 581 and s["bz"] == -3 and s["flare_max"] == "M1.0" and s["flare_at"] == 1798215420
    assert s["drap"]["mhz"][1][1] == 12.5 and s["drap"]["lat"] == [89, 87] and len(s["drap"]["lon"]) == 3
    now = time.time()
    assert radio.k_index({"space": s, "space_fetched": now, "solar": {"kindex": "2"}}) == 5.33
    assert radio.k_index({"space": s, "space_fetched": now - 86400, "solar": {"kindex": "2"}}) == 2     # too old: HamQSL's
    assert radio.k_index({}) is None
    assert radio.absorption_table("  -178 -174\n 89 | 0.0 0.0\n") is None


if __name__ == "__main__":
    if not hf.available():
        print("propagation tests: not tried, the prediction program isn't installed (hfpredict/install.sh)")
        raise SystemExit(0)
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
    print("propagation tests: all passed")
