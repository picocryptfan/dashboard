"""The azimuth map: every place in the right direction and distance, land where land is, night where it is night, and places found by name."""
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import cairo
import numpy as np

import azimuth as az
import radio
from geo import destination, dist_bearing

HOME = (43.638, -79.381)
CENTRES = [HOME, (-34.6, -58.4), (78.0, 16.0), (0.0, 179.9), (-29.5, 28.3), (35.0, 105.0)]
SIZE = 400


def where(at, reach, lat, lon):
    """Dots on the picture."""
    x, y = az.project(lat, lon, at)
    k = (SIZE / 2 - az.RIM) / reach
    return SIZE / 2 + float(x) * k, SIZE / 2 - float(y) * k


def test_projection():
    random.seed(1)
    for at in CENTRES:
        for _ in range(200):
            b, km = random.uniform(0, 360), random.uniform(1, az.ALL - 50)
            lat, lon = destination(*at, b, km)
            x, y = az.project(lat, lon, at)
            assert abs(math.hypot(x, y) - km) < 1, (at, b, km)
            assert abs((math.degrees(math.atan2(x, y)) - b + 540) % 360 - 180) < 0.1, (at, b, km)


def test_figures():
    f = az.figures(HOME, (51.5, -0.12), -16.5)
    d, b = dist_bearing(*HOME, 51.5, -0.12)
    assert f["km"] == d and f["true"] == b and abs(f["magnetic"] - (b + 16.5) % 360) < 1e-6
    assert abs(f["km"] + f["long_km"] - 40030) < 5 and abs((f["long"] - f["true"]) % 360 - 180) < 1e-9
    assert [az.steps(r) for r in (100, 200, 800, 2500, 8000, az.ALL)] == [20, 50, 200, 500, 2000, 5000]


def drawn(paint):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SIZE, SIZE)
    paint(surf)
    return dots(surf)


def dots(surf):
    surf.flush()
    return np.frombuffer(surf.get_data(), np.uint8).reshape(SIZE, -1, 4)[:, :SIZE].copy()


def test_land_and_sea():
    """Also from places whose far end of the world is on land: there the outlines turn inside out."""
    land = {"Ottawa": (45.6, -76.5), "Siberia": (62, 100), "Brazil": (-10, -52), "Congo": (0, 23), "Australia": (-25, 133), "Antarctica": (-82, 40), "Kansas": (38.5, -98.5), "China": (33, 103)}
    sea = {"Atlantic": (35, -45), "Pacific": (0, -140), "Indian Ocean": (-25, 80), "Arctic": (86, -160), "Tasman Sea": (-38, 162)}
    az.labels = az.net = lambda *a: None        # they would lie over it
    for at in CENTRES:
        a = dots(az.draw(at, az.ALL, SIZE, 1.0, False, None, None))
        for places, want in ((land, True), (sea, False)):
            for name, p in places.items():
                x, y = where(at, az.ALL, *p)
                if math.hypot(x - SIZE / 2, y - SIZE / 2) > SIZE / 2 - az.RIM - 6:
                    continue                    # at the rim everything is drawn out into slivers
                spot = a[int(y) - 3:int(y) + 4, int(x) - 3:int(x) + 4, :3].astype(int)
                is_land = np.count_nonzero(spot[..., 2] > spot[..., 0] - 20) > spot.shape[0] * spot.shape[1] / 2       # more red than blue
                assert is_land == want, f"{name} seen from {at}"


def test_night():
    random.seed(2)
    for at in CENTRES:
        for ts in (1798260000, 1798300000, 1782000000, 1789900000):         # winter, summer, close to the equinox
            def paint(surf):
                cr = cairo.Context(surf)
                cr.translate(SIZE / 2, SIZE / 2)
                az.shade(cr, at, ts, (SIZE / 2 - az.RIM) / az.ALL, False)
            a = drawn(paint)
            dec, sun = radio.sun_position(ts)
            for _ in range(150):
                lat, lon = destination(*at, random.uniform(0, 360), random.uniform(0, 0.97 * az.ALL))
                up = radio.sun_elevation(lat, lon, dec, sun)
                x, y = where(at, az.ALL, lat, lon)
                if abs(up) > 4:
                    assert (a[int(y), int(x), 3] > 20) == (up < 0), (at, ts, lat, lon, up)


def test_finding():
    def first(text):
        return az.find(text)[0]
    assert first("Paris")[1] == "France" and first("tokyo")[0] == "Tokyo" and first("São Paulo")[1] == first("sao paulo")[1] == "Brazil"
    assert first("JA1ABC")[1] == "Callsign from Japan" and first("VE7XYZ")[2] == az.AREAS["British Columbia"] and first("EA8/G4ABC")[1].endswith("Canary Islands")
    name, what, at = first("jo21")
    assert name == "JO21" and "Netherlands" in what and abs(at[0] - 51.5) < 0.1 and abs(at[1] - 5) < 0.1
    assert first("45.42, -75.70")[2] == (45.42, -75.70)
    assert az.find("x") == [] and az.find("qqqqqqq") == []
    # every callsign area has a place
    from callsigns import COUNTRY
    w = az.World.get()
    assert not {c for c in COUNTRY.values() if az.fold(c) not in w.names} - {"British overseas", "United Nations"}


def test_countries():
    w = az.World.get()
    for name, p in {"Lesotho": (-29.5, 28.3), "South Africa": (-29, 24), "Canada": (45.42, -75.7), "Italy": (43, 12.5), "Japan": (36, 138), "": (30, -40)}.items():
        assert w.country_at(*p) == name, (name, w.country_at(*p))


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
    print("azimuth tests: all passed")
