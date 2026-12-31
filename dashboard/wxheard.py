"""The weather of the map where no saved forecast from the internet reaches: what the radio heard, region by region (marine_radio.py, navtex_wx.py).

The layer (wxlayer.py) asks this instead of the internet forecast. Wherever that one knows something it is used as it is; the rest of a region gets the one value that was
said for all of it. So the wind and the waves go on moving when the saved days are over, and rain or snow falls where the forecast has it. Nothing is made up in between."""
import math

import cairo
import numpy as np

import wxgrid

KMH = 1.852
RAIN, SNOW = 1.0, 0.15          # mm/h and cm/h: enough to see it fall. How much there will be isn't said, and the map says so


def mask(rings, lats, lons):
    """Which of these places (rows of lats, columns of lons, evenly spaced on the screen) lie in the region: 1, or 0 outside."""
    h, w = len(lats), len(lons)
    if h < 2 or w < 2:
        return np.zeros((h, w), bool)
    step = (lons[-1] - lons[0]) / (w - 1)
    y_of = [_merc(a) for a in lats]
    down = (y_of[-1] - y_of[0]) / (h - 1)
    surf = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    cr = cairo.Context(surf)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    for ring in rings:
        for i, (la, lo) in enumerate(ring):
            (cr.line_to if i else cr.move_to)((lo - lons[0]) / step + 0.5, (_merc(la) - y_of[0]) / down + 0.5)
        cr.close_path()
    cr.fill()
    surf.flush()
    return np.ndarray((h, w), np.uint8, surf.get_data(), strides=(surf.get_stride(), 1)) > 127


def _merc(lat):
    return math.asinh(math.tan(math.radians(max(-85.0, min(85.0, lat)))))


class Heard:
    """The internet forecast, and the radio's regions where that has nothing. on_map(kind, t): page_vhf.vhf_on_map; news(): something that changes with what was heard."""

    def __init__(self, forecast, on_map, news):
        self.net, self.on_map, self.news, self.now = forecast, on_map, news, None
        self.used = False               # whether what is on the screen now has the radio's part in it

    @property
    def areas(self):
        """Always the same object until one of the two changes: the layer keeps its picture as long."""
        a, b = getattr(self.net, "areas", None), self.news()
        if not self.now or self.now[0] is not a or self.now[1] is not b:
            self.now = a, b
        return self.now

    def __getattr__(self, name):
        return getattr(self.net, name)

    def _fill(self, out, kind, lats, lons, t, value):
        """The value of each region into the places that have none yet."""
        regions = [(a, v) for a in self.on_map(kind, t) if (v := value(a)) is not None]
        if not regions:
            return out
        n = len(regions[0][1])
        out = [np.full((len(lats), len(lons)), np.nan) for _ in range(n)] if out is None else [np.array(o, float) for o in out]
        empty = ~np.isfinite(out[0])
        if not empty.any():
            return out
        north, south, west, east = max(lats), min(lats), min(lons), max(lons)
        for a, v in regions:
            las, los = [p[0] for r in a["rings"] for p in r], [p[1] for r in a["rings"] for p in r]
            if min(las) > north or max(las) < south or min(los) > east or max(los) < west:
                continue
            here = mask(a["rings"], lats, lons) & empty
            if here.any():
                self.used = True
                for o, x in zip(out, v):
                    o[here] = x
                empty &= ~here
        return out

    def sample(self, kind, lats, lons, t):
        out = self.net.sample(kind, lats, lons, t)
        self.used = False

        def value(a):
            v = a["value"]
            if kind in ("rain", "snow"):
                snow = SNOW if v["snow"] else 0.0
                return (snow if kind == "snow" else snow / wxgrid.SNOW_WATER + (RAIN if v["rain"] else 0.0),)
            if kind == "waves":
                return (v["to"],)
            return (max(v["to"], v.get("gust") or 0 if kind == "gust" else 0) * KMH,)
        v = self._fill(None if out is None else [out], kind, lats, lons, t, value)
        return None if v is None else v[0]

    def flow(self, what, lats, lons, t):
        """Waves go the way of the wind that was said for the same region: their own direction isn't in these forecasts."""
        out = self.net.flow(what, lats, lons, t)
        wind = {(a["zone"], a["part"]): a["value"] for a in self.on_map("wind", t)} if what == "waves" else {}

        def value(a):
            w = a["value"] if what == "wind" else wind.get((a["zone"], a["part"])) or next((v for (z, _p), v in wind.items() if z == a["zone"]), None)
            if not w or w.get("dir") is None:
                return None                     # variable or light: nothing drifts there
            speed = w["to"] * KMH if what == "wind" else 5.62 * 4 * math.sqrt(max(a["value"]["to"], 0.1))      # waves of this height are about so long
            way = math.radians(w["dir"] + 180)
            return speed * math.sin(way), speed * math.cos(way)
        return self._fill(out, what, lats, lons, t, value)
