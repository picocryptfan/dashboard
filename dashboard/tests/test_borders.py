"""Which region a place is in (borders.py): near borders, on islands and at sea."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import borders  # noqa: E402
import regions  # noqa: E402
import run_tests  # noqa: E402


def test_places():
    for lat, lon, want in ((43.65, -79.38, "Ontario"), (45.42, -75.69, "Ontario"), (45.43, -75.73, "Quebec"), (45.50, -73.57, "Quebec"), (49.28, -123.12, "British Columbia"), (48.43, -123.37, "British Columbia"),
                           (49.90, -97.14, "Manitoba"), (60.72, -135.05, "Yukon"), (47.61, -122.33, "Washington"), (42.33, -83.05, "Michigan"), (42.30, -83.02, "Ontario"), (40.71, -74.01, "New York"),
                           (40.73, -74.08, "New Jersey"), (38.90, -77.04, "District of Columbia"), (21.31, -157.86, "Hawaii"), (48.86, 2.35, "France"), (43.735, 7.42, "Monaco"), (47.14, 9.52, "Liechtenstein"),
                           (41.33, 19.82, "Albania"), (42.66, 21.17, "Kosovo"), (59.91, 10.75, "Norway"), (35.90, 14.51, "Malta"), (54.60, -5.93, "United Kingdom"), (53.35, -6.26, "Ireland"), (62.01, -6.77, "Faroe Islands"),
                           (64.84, -147.72, "Alaska")):
        assert borders.region_at(lat, lon) == want, (lat, lon, want, borders.region_at(lat, lon))


def test_at_sea():
    """The nearest shore counts; far out, and where the list has no region, there is none."""
    for lat, lon, want in ((43.45, -79.30, ("Ontario",)), (59.0, -93.9, ("Manitoba",)), (49.35, -123.9, ("British Columbia",)), (37.75, -122.9, ("California",)), (58.6, 4.6, ("Norway",)), (43.0, -45.0, (None,)), (35.7, 139.7, (None,)), (-33.9, 151.2, (None,)),
                           (25.39, -100.12, (None,)), (32.52, -117.02, (None,)), (32.72, -117.16, ("California",)), (35.77, -5.80, (None,)), (36.14, -5.45, ("Spain",)), (69.0, -50.0, (None,)), (59.93, 30.33, (None,)), (36.80, 10.18, (None,)), (25.9, -97.5, ("Texas",))):
        assert borders.region_at(lat, lon) in want, (lat, lon, borders.region_at(lat, lon))


def test_all_there():
    """Every region has a border, inside the box it is looked up by, and finding one is quick."""
    all_ = borders.outlines()
    for group in regions.groups().values():
        for name, (_c, (s, w, n, e), _coast) in group.items():
            p, _box = max(all_[name], key=lambda x: len(x[0]))
            lon, lat = p.mean(axis=0)
            assert s <= lat <= n and w <= lon <= e, name
    t = time.perf_counter()
    for i in range(20):
        borders.region_at(60 + i / 10, -65 - i)
    assert (time.perf_counter() - t) / 20 < 0.05, (time.perf_counter() - t) / 20


if __name__ == "__main__":
    run_tests.run_all(globals(), "borders")
