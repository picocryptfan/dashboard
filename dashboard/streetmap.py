"""What the tiles of the road map know and the address search doesn't: the shape of the streets, so where two of them meet, the
house numbers along them, and the numbers of the exits. Offline; takes some tenths of a second, so never on the main thread."""
import difflib
import functools
import math
import re
import threading

import vector

_store, _lock = None, threading.Lock()


def _tiles():
    global _store
    with _lock:
        if _store is None:
            _store = vector.VectorStore()
    return _store


def _tile(lat, lon, z):
    n = 1 << z
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def _deg(x, y, n):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n)))), x / n * 360 - 180


def _features(layer, z, tiles, points):
    """(properties, [(lat, lon), …]) of the points or lines of a layer in these tiles."""
    st, n = _tiles(), 1 << z
    for x, y in tiles:
        raw = st.raw(z, x, y)
        found = vector.decode_tile(raw).get(layer) if raw else None
        if not found:
            continue
        la = vector.Layer(found)
        for kind, p, geom in la.features():
            if (kind == 1) == points:
                for path in vector.geom_paths(geom):
                    if points and not (0 <= path[0][0] < la.extent and 0 <= path[0][1] < la.extent):
                        continue                    # it is in the next tile too
                    yield p, [_deg(x + a / la.extent, y + b / la.extent, n) for a, b in path]


def _around(at, km, z):
    (x0, y1), (x1, y0) = _tile(at[0] - km / 111.2, at[1] - _dlon(at, km), z), _tile(at[0] + km / 111.2, at[1] + _dlon(at, km), z)
    return [(x, y) for x in range(int(x0), int(x1) + 1) for y in range(int(y0), int(y1) + 1)]


def _dlon(at, km):
    return km / (111.2 * max(0.2, math.cos(math.radians(at[0]))))


def _m(p, o):
    """Metres east and north of o."""
    return (p[1] - o[1]) * 111_200 * math.cos(math.radians(o[0])), (p[0] - o[0]) * 111_200


def _off(p, line, o):
    """Metres from p to a line, all in degrees."""
    x, y = _m(p, o)
    best, a = 1e9, None
    for q in line:
        b = _m(q, o)
        if a:
            dx, dy = b[0] - a[0], b[1] - a[1]
            t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
            best = min(best, math.hypot(x - a[0] - t * dx, y - a[1] - t * dy))
        a = b
    return best


def _box(line):
    la, lo = [p[0] for p in line], [p[1] for p in line]
    return min(la), max(la), min(lo), max(lo)


def _close(a, b, o, m):
    """Whether two boxes come within m metres: a quick look before the exact one."""
    y, x = m / 111_200, m / (111_200 * max(0.2, math.cos(math.radians(o[0]))))
    return a[0] - y <= b[1] and b[0] - y <= a[1] and a[2] - x <= b[3] and b[2] - x <= a[3]


@functools.lru_cache(4)
def _streets(at, km):
    return [(p.get("name") or "", line) for p, line in _features("transportation_name", 14, _around(at, km, 14), False) if p.get("name")]


# ------------------------------------------------------------------ house numbers
def house(number, core, at, km=5):
    """The house with this number on the street that passes at (a point on or near it). core: tells the words of a street that count.
    -> (lat, lon, the number that was found: another one if this isn't on the map), or None when there is none near it."""
    roads, no = _streets(at, km), int(re.match(r"\d+", number)[0])
    near = [(_off(at, line, at), n) for n, line in roads]
    want = min((x for x in near if x[0] < 400 and core(x[1]) == core.want), default=None) if hasattr(core, "want") else None
    if not want:
        return None
    ours = [line for n, line in roads if core(n) == core.want]
    # only what hangs together: the next town has a Main Street too
    rest = sorted(((line, _box(line)) for line in ours), key=lambda x: _off(at, x[0], at))
    part = [rest.pop(0)]
    new = part[:]
    while new and rest:                     # each piece is compared once
        line, box = new.pop()
        for x in rest[:]:
            if _close(box, x[1], at, 200) and (any(_off(e, line, at) < 200 for e in (x[0][0], x[0][-1])) or any(_off(e, x[0], at) < 200 for e in (line[0], line[-1]))):
                part.append(x)
                new.append(x)
                rest.remove(x)
    others = [(line, _box(line)) for n, line in roads if core(n) != core.want]
    tiles = {(int(x), int(y)) for line, _b in part for q in line for x, y in [_tile(*q, 14)]}
    best = None
    for p, q in _features("housenumber", 14, tiles, True):
        for one in re.findall(r"\d+", str(p.get("housenumber") or ""))[:1]:
            apart = abs(int(one) - no)
            if apart > max(60, no * 0.08) or best and (apart, (int(one) - no) % 2) > best[0][:2]:
                continue
            here = _box(q)
            d = min((_off(q[0], line, at) for line, b in part if _close(here, b, at, 90)), default=1e9)
            key = (apart, (int(one) - no) % 2, d)
            if d < 90 and (not best or key < best[0]) and not any(_close(here, b, at, d) and _off(q[0], line, at) < d - 3 for line, b in others):
                best = key, q[0], int(one)
    return (*best[1], best[2]) if best else None


# ------------------------------------------------------------------ corners
def corner(a, b, core, at, km=12):
    """Where two streets meet, the nearest to at -> (lat, lon, name, name), or None."""
    roads = _streets(at, km)
    names = {n: core(n) for n, _ in roads}

    def meant(said):
        want = core(said)
        same = {n for n, c in names.items() if c == want} or {n for n, c in names.items() if want < c}
        if not same:
            near = max(names, key=lambda n: difflib.SequenceMatcher(None, " ".join(sorted(want)), " ".join(sorted(names[n]))).ratio(), default=None)
            if near and difflib.SequenceMatcher(None, " ".join(sorted(want)), " ".join(sorted(names[near]))).ratio() >= 0.8:
                same = {n for n, c in names.items() if c == names[near]}
        return [(n, line) for n, line in roads if n in same]
    best = None
    ones, twos = meant(a), meant(b)
    for n1, l1 in ones:
        for n2, l2 in twos:
            if n1 == n2 or not _close(_box(l1), _box(l2), at, 25):
                continue
            for q, line in [(q, l2) for q in l1] + [(q, l1) for q in l2]:
                d = _off(q, line, at)
                if d < 25:
                    far = math.hypot(*_m(q, at))
                    if not best or far < best[0]:
                        best = far, q, n1, n2
    return (*best[1], best[2], best[3]) if best else None


# ------------------------------------------------------------------ exits
def ramp_end(at):
    """Where the ramp that begins at this exit comes to a road: the point to drive to, for the exit itself is on the highway."""
    ramps, seen = [], set()
    for p, line in _features("transportation", 14, _around(at, 1.8, 14), False):
        if p.get("ramp") and len(line) > 1:
            ramps.append(line)
    here, gone = at, 0.0
    while gone < 1800:
        near = [(min(math.hypot(*_m(e, here)) for e in line), i) for i, line in enumerate(ramps) if i not in seen] if gone else \
               [(_off(here, line, at), i) for i, line in enumerate(ramps)]
        near = [x for x in near if x[0] < (12 if gone else 60)]
        if not near:
            break
        ways = []
        for d, i in near:
            line = ramps[i]
            if math.hypot(*_m(line[-1], here)) < math.hypot(*_m(line[0], here)) and gone:
                continue                    # it comes towards us: the ramp up, on the other side
            ways.append((d, i, line[-1] if gone or math.hypot(*_m(line[-1], here)) > 15 else line[0]))
        seen.update(i for _d, i in near)
        if not ways:
            break
        _d, _i, end = min(ways)
        gone += max(1, math.hypot(*_m(end, here)))
        here = end
    return here if gone else None


def exits(number, here, road=None, km=350):
    """[(lat, lon, number as signed, highway, name, km)] of the exits with this number, the nearest first. road: "20", the highway's number."""
    want = re.sub(r"\W", "", str(number)).upper()
    out = []
    for p, q in _features("transportation_name", 10, _around(here, km, 10), True):
        ref = str(p.get("ref") or "")
        if p.get("subclass") == "junction" and any(re.fullmatch(want + r"[A-Z]*", re.sub(r"\W", "", x).upper()) for x in ref.split(";")):
            out.append((*q[0], ref, None, p.get("name") or "", math.hypot(*_m(q[0], here)) / 1000))
    done = []
    for e in sorted(out, key=lambda e: e[5]):
        near = {}
        for p, line in _features("transportation_name", 14, _around(e[:2], 0.6, 14), False):
            if p.get("class") in ("motorway", "trunk") and p.get("ref"):
                d = _off(e[:2], line, e[:2])
                for x in re.split(r"[;/]", str(p["ref"])):
                    near[x.strip()] = min(d, near.get(x.strip(), 1e9))
        way = min(near, key=near.get) if near else ""
        way = next((x for x, d in near.items() if road and re.sub(r"\D", "", x) == str(road) and d < 250), way)
        if not road or any(re.sub(r"\D", "", x) == str(road) for x, d in near.items() if d < 250):
            done.append((*e[:3], way, *e[4:]))
        if len(done) >= 12:
            break
    return done
