"""In which units things are shown and said. What is stored and reckoned with stays in metres, km and m/s.

far:    "km" or "mi", for distances and speeds on land
height: "m" or "ft"
sea:    "nm" (nautical miles and knots on the marine map) or "same" (as on land)"""
FAR, HEIGHT, SEA = "km", "ft", "nm"
MILE, FOOT, NM = 1609.344, 0.3048, 1852.0


def use(state):
    global FAR, HEIGHT, SEA
    u = state.get("units") or {}
    FAR = u.get("far") if u.get("far") in ("km", "mi") else "km"
    HEIGHT = u.get("height") if u.get("height") in ("m", "ft") else "ft"
    SEA = u.get("sea") if u.get("sea") in ("nm", "same") else "nm"


def words():
    """For the programs of others: ["km" or "mi", "m" or "ft", and "nm" when the sea has units of its own]."""
    return [FAR, HEIGHT] + (["nm"] if SEA == "nm" else [])


def speed(mps, sea=False):
    """(number, "km/h")"""
    if sea and SEA == "nm":
        return mps * 3600 / NM, "kn"
    return (mps * 3600 / MILE, "mph") if FAR == "mi" else (mps * 3.6, "km/h")


def land(km):
    """km or km/h as the bare number for the unit that is set; its name is FAR, or speed_unit()."""
    return km * 1000 / MILE if FAR == "mi" else km


def fast(kmh):
    """Short, for the screen: "52 km/h", "4.5 mph"."""
    v, u = speed(kmh / 3.6)
    return f"{v:.1f} {u}" if 0 < v < 9.5 else f"{v:.0f} {u}"


def speed_unit(sea=False):
    return speed(0, sea)[1]


def height(m, near=1):
    """"1,250 ft"; near: rounded to so many."""
    v = m / FOOT if HEIGHT == "ft" else m
    return f"{round(v / near) * near:,.0f} {HEIGHT}"


def depth(m):
    """"4 ft", "6.5 ft", "1.2 m": for a boat's draft and the water under it."""
    return f"{depth_number(m)} {HEIGHT}"


def chart_depth(m):
    """The same for what is on the chart, where the numbers are metres: "6.6 ft (2 m)"."""
    return f"{depth(m)} ({m:.3g} m)" if HEIGHT == "ft" and m else depth(m)


def say_depth(m):
    """For the voice: "4 feet", "1.2 metres"."""
    n = depth_number(m)
    return f"{n} {('foot' if n == '1' else 'feet') if HEIGHT == 'ft' else 'metre' if n == '1' else 'metres'}"


def depth_number(m):
    return f"{m / FOOT if HEIGHT == 'ft' else m:.1f}".removesuffix(".0")


def read_depth(text, most=40):
    """Metres of what was typed: "4", "4 ft", "1,2 m"; a bare number is in the unit that is set. None for nothing, ValueError for anything else."""
    t = text.strip().lower().replace(",", ".")
    if not t:
        return None
    foot = HEIGHT == "ft"
    for end, yes in (("feet", True), ("ft", True), ("'", True), ("metres", False), ("meters", False), ("m", False)):
        if t.endswith(end):
            t, foot = t.removesuffix(end).strip(), yes
            break
    v = float(t) * (FOOT if foot else 1)
    if not 0 <= v < most:
        raise ValueError("not a depth of a boat")
    return round(v, 3)


def say_speed(mps):
    v, u = speed(mps)
    return f"{v:.0f} {'miles' if u == 'mph' else 'kilometres'} an hour"


def say_height(m):
    v = m / FOOT if HEIGHT == "ft" else m
    return f"{round(v / 10) * 10:.0f} {'feet' if HEIGHT == 'ft' else 'metres'}"


def far(m):
    """Short, for the screen: "350 m", "2.4 km", "500 ft", "3.1 mi"."""
    if FAR == "mi":
        mi = m / MILE
        return f"{max(0, int(round(m / FOOT / 50) * 50))} ft" if mi < 0.19 else f"{mi:.1f} mi" if mi < 9.5 else f"{mi:,.0f} mi"
    if m < 950:
        return f"{int(round(m / 10) * 10)} m"
    return f"{m / 1000:.1f} km" if m < 9500 else f"{m / 1000:,.0f} km"


def ruler(per_px, sea=False, least=84):
    """The marks of a ruler along the map: (metres from one number to the next, what the numbers count up by, "km", small marks between)."""
    unit, small = ((NM, "nm"), (1.0, "m")) if sea and SEA == "nm" else ((MILE, "mi"), (FOOT, "ft")) if FAR == "mi" else ((1000.0, "km"), (1.0, "m"))
    room = per_px * least
    size, name = unit if room > unit[0] * (0.05 if unit[1] == "nm" else 0.2) else small
    if unit[1] == "km" and room <= 500:
        size, name = small
    n, parts = next((round(k * 10.0 ** e, 2), p) for e in range(-1, 6) for k, p in ((1, 5), (2, 4), (5, 5)) if k * 10.0 ** e * size >= room or (e, k) == (5, 5))
    return n * size, n, name, parts


def say_far(m):
    """The way a person says it."""
    if FAR == "mi":
        mi = m / MILE
        if mi < 0.19:
            return f"{max(50, int(round(m / FOOT / 100) * 100) or 50)} feet"
        if mi < 0.95:
            return {1: "a quarter mile", 2: "half a mile", 3: "three quarters of a mile", 4: "1 mile"}[max(1, min(4, round(mi * 4)))]
        k = round(mi * 2) / 2 if mi < 9.5 else round(mi)
        return "1 mile" if k == 1 else f"{k:g} miles"
    if m < 950:
        step = 50 if m < 300 else 100
        return f"{int(round(m / step) * step)} metres"
    km = m / 1000
    if km < 9.5:
        k = round(km * 2) / 2
        return "1 kilometre" if k == 1 else f"{k:g} kilometres"
    return f"{round(km):.0f} kilometres"


def in_text(t):
    """The router writes its directions in kilometres and metres: "Continue for 43 kilometers." """
    import re
    if FAR != "mi":
        return t
    return re.sub(r"(\d+(?:\.\d+)?) (kilomet(?:er|re)s?|met(?:er|re)s?)\b", lambda m: say_far(float(m[1]) * (1000 if m[2].startswith("k") else 1)), t)
