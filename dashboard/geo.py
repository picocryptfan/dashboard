"""Geodesy helpers: Maidenhead grid, distance/bearing, formatting."""
import bisect
import math

def to_grid(lat, lon, n=8):
    lat = min(max(lat, -90.0), 89.999999) + 90.0
    lon = ((lon + 180.0) % 360.0)
    s = chr(65 + int(lon // 20)) + chr(65 + int(lat // 10))
    lon %= 20; lat %= 10
    s += str(int(lon // 2)) + str(int(lat // 1))
    lon %= 2; lat %= 1
    s += chr(97 + int(lon * 12)) + chr(97 + int(lat * 24))
    lon %= 1 / 12; lat %= 1 / 24
    s += str(int(lon * 120)) + str(int(lat * 240))
    return s[:n]


def from_grid(g):
    """Return (south, west, north, east) for a 2/4/6/8 char locator, or None."""
    g = g.strip().replace(" ", "")
    if len(g) not in (2, 4, 6, 8):
        return None
    g = g[:2].upper() + g[2:4] + g[4:6].lower() + g[6:8]
    try:
        if not ("A" <= g[0] <= "R" and "A" <= g[1] <= "R"):
            return None
        lon = (ord(g[0]) - 65) * 20.0 - 180.0
        lat = (ord(g[1]) - 65) * 10.0 - 90.0
        w, h = 20.0, 10.0
        if len(g) >= 4:
            if not (g[2].isdigit() and g[3].isdigit()):
                return None
            lon += int(g[2]) * 2.0; lat += int(g[3]) * 1.0; w, h = 2.0, 1.0
        if len(g) >= 6:
            if not ("a" <= g[4] <= "x" and "a" <= g[5] <= "x"):
                return None
            lon += (ord(g[4]) - 97) / 12.0; lat += (ord(g[5]) - 97) / 24.0
            w, h = 1 / 12, 1 / 24
        if len(g) == 8:
            if not (g[6].isdigit() and g[7].isdigit()):
                return None
            lon += int(g[6]) / 120.0; lat += int(g[7]) / 240.0
            w, h = 1 / 120, 1 / 240
    except (IndexError, ValueError):
        return None
    return lat, lon, lat + h, lon + w


def dist_bearing(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    d = 2 * 6371.0088 * math.asin(min(1, math.sqrt(a)))
    b = math.degrees(math.atan2(math.sin(dl) * math.cos(p2),
                                math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)))
    return d, (b + 360) % 360


def km_apart(lat1, lon1, lat2, lon2):
    return dist_bearing(lat1, lon1, lat2, lon2)[0]


def tile_x(lon, z):
    return int((lon + 180) / 360 * (1 << z))


def tile_y(lat, z):
    return int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * (1 << z))


def fmt_latlon(lat, lon, places=5):
    return f"{abs(lat):.{places}f}°{'N' if lat >= 0 else 'S'}  {abs(lon):.{places}f}°{'E' if lon >= 0 else 'W'}"


COMPASS = "N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split()


def destination(lat, lon, bearing, km):
    """Point at distance km along bearing from (lat, lon)."""
    R = 6371.0088
    p1, l1, b = math.radians(lat), math.radians(lon), math.radians(bearing)
    d = km / R
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), (math.degrees(l2) + 540) % 360 - 180


def compass_point(b):
    return COMPASS[int((b + 11.25) // 22.5) % 16]


def fmt_dm(lat, lon):
    """Degrees + decimal minutes (marine / VHF radio style)."""
    def one(v, pos, neg):
        deg, minutes = divmod(round(abs(v) * 60, 3), 60)     # round first, or 59.9996' prints as 60.000'
        return f"{deg:.0f}°{minutes:06.3f}'{pos if v >= 0 else neg}"
    return f"{one(lat, 'N', 'S')}  {one(lon, 'E', 'W')}"


def on_path(pts, me, lo=0, hi=None, slack_m=15, t0=0.0):
    """Where `me` is along a line of (lat, lon) points, looking only at segments lo..hi-1
    (and only from fraction t0 of the first one).
    Returns (metres off the line, segment index, fraction along that segment).

    Where the line passes the same place more than once (loops, out-and-back roads) the first pass within
    slack_m of the closest one wins, so progress never jumps ahead to the way back."""
    hi = len(pts) - 1 if hi is None else min(hi, len(pts) - 1)
    ky = 111195.0
    kx = ky * math.cos(math.radians(me[0]))
    found = []
    for i in range(lo, max(hi, lo + 1)):
        ax, ay = (pts[i][1] - me[1]) * kx, (pts[i][0] - me[0]) * ky
        if i + 1 >= len(pts):
            found.append((math.hypot(ax, ay), i, 0.0))
            break
        dx, dy = (pts[i + 1][1] - pts[i][1]) * kx, (pts[i + 1][0] - pts[i][0]) * ky
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(t0 if i == lo else 0.0, min(1.0, -(ax * dx + ay * dy) / L2))
        found.append((math.hypot(ax + t * dx, ay + t * dy), i, t))
    limit = min(found)[0] + slack_m
    first = next(k for k, f in enumerate(found) if f[0] <= limit)
    for best in found[first:]:         # along that first pass to the segment we are beside
        if best[2] < 1.0:
            break
        i = best[1] + 1 - lo
        if i >= len(found) or found[i][0] > limit:
            break
    return best


def ahead_on_path(pts, cum, me, far, window=400):
    """on_path() for someone who has already got `far` metres along (cum = metres at each point): looks only
    onwards from there, less 15 m for GPS wander. Going back the way we came shows as getting off the line."""
    floor = max(0.0, far - 15)
    lo = max(0, min(bisect.bisect_right(cum, floor) - 1, len(pts) - 2))
    seg = cum[lo + 1] - cum[lo]
    return on_path(pts, me, lo, lo + window, t0=min(1.0, (floor - cum[lo]) / seg) if seg > 0 else 0.0)


def tile_center(z, x, y):
    """(lat, lon) of the middle of a tile."""
    n = 1 << z
    lon = (x + 0.5) / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 0.5) / n))))
    return lat, lon


def tile_bbox_3857(z, x, y):
    """(west, south, east, north) of a tile in metres, as map servers (WMS) want it."""
    r = 6378137 * math.pi
    size = 2 * r / (1 << z)
    return -r + x * size, r - (y + 1) * size, -r + (x + 1) * size, r - y * size
