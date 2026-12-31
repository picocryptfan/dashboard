"""Scheduled frequencies: what is on the air, when, and which radio fetches it. One list for all radios: a receiver of this device makes its rounds by it
(rounds.py), a connected radio leaves its frequency for a while and comes back (visits.py), and a transceiver gets suggestions (tips.py).
Nothing here touches a radio."""
import coast
import radios

KINDS = [("marine", "Marine forecast, read out"), ("navtex", "NAVTEX, warnings in writing"), ("aprs", "APRS stations"), ("ships", "Ships"), ("aircraft", "Aircraft"),
         ("sensors", "Weather sensors"), ("voice", "Shortwave forecast, read out"), ("js8", "JS8 stations"), ("ft8", "FT8 stations"), ("wwv", "Radio conditions, WWV")]
NAMES = dict(KINDS)
FOLLOW = ("aprs", "ships", "aircraft", "sensors")
SHORTWAVE = ("voice", "js8", "ft8", "wwv")                  # suggested for a transceiver
_MIN, _HOURS = [(0, "Off"), (15, "15 min"), (30, "30 min"), (60, "1 h"), (180, "3 h")], [(0, "Off"), (180, "3 h"), (360, "6 h"), (720, "12 h")]
CHOICES = {"marine": _HOURS, "navtex": [(0, "Off"), (720, "Twice a day"), (240, "Every 4 h")], **{k: _MIN for k in FOLLOW}, **{k: [(0, "Off"), (1, "On")] for k in SHORTWAVE}}
USUAL = {"marine": 360, "navtex": 720, "ships": 15, "aprs": 0, "aircraft": 0, "sensors": 0, **{k: 1 for k in SHORTWAVE}}         # minutes, until the user chose
USUAL_AWAY = {**USUAL, "ships": 0}                          # a radio that somebody talks with isn't sent away every quarter of an hour unasked
STAY_S = {"marine": 15 * 60, "navtex": 10 * 60, "ships": 120, "aprs": 180, "aircraft": 40, "sensors": 90}
BELOW = 1000                                                # Hz: NAVTEX is heard so far below, in USB
TIPS = {"voice": "marine"}                                  # what tips.py calls it


def line(settings, kind):
    return ((settings.get("schedule") or {}).get("lines") or {}).get(kind) or {}


def every(settings, kind, r=None):
    """Minutes between two times; 0: never. r: the radio that would do it."""
    m = line(settings, kind).get("every")
    return m if isinstance(m, int) else (USUAL_AWAY if r in radios.connected else USUAL)[kind]


def choose(settings, kind, **some):
    settings.setdefault("schedule", {}).setdefault("lines", {}).setdefault(kind, {}).update(some)


def moved(settings):
    """What was chosen under Rounds, Suggestions and for a radio's visits until January 2027 becomes one list. True if there was something."""
    if (settings.get("schedule") or {}).get("lines") is not None:
        return False
    lines = settings.setdefault("schedule", {})["lines"] = {}
    for kind, m in (settings.get("rounds_every") or {}).items():
        if kind in USUAL:
            lines.setdefault(kind, {})["every"] = m
    for v in (settings.get("visits") or {}).values():
        for kind in ("marine", "navtex"):
            if isinstance(v.get(kind), int):
                lines.setdefault(kind, {}).setdefault("every", v[kind])
    for kind in SHORTWAVE:
        on = (settings.get("tips") or {}).get(TIPS.get(kind, kind))
        if on is not None:
            lines.setdefault(kind, {})["every"] = int(bool(on))
    return True


def frequency(settings, kind):
    """In Hz, where one number says it."""
    return {"marine": int(radios.MARINE_HZ), "navtex": coast.navtex_hz(settings)}.get(kind) or (int(radios.JOB_HZ[kind]) if kind in radios.JOB_HZ else None)


def who(kind):
    """The radios that could, there or not."""
    return ("rig",) if kind in SHORTWAVE else radios.who({"marine": "marine", "navtex": "coast"}.get(kind, "follow"))


def able(settings, kind, there):
    """{radio: None, or why it can't} of those that are there."""
    if kind in SHORTWAVE:
        return {r: None for r in there if r == "rig"}
    task, job = {"marine": ("marine", None), "navtex": ("coast", None)}.get(kind, ("follow", kind))
    return {r: radios.cannot(r, frequency(settings, kind), job, there, task) for r in who(kind) if r in there}


def doer(settings, kind, there):
    """(radio or None, why it is this one or why none): the user's choice, then who stands in for it, else the recommended one."""
    those = able(settings, kind, there)
    can = [r for r, why in those.items() if not why]
    s = line(settings, kind)
    first, other = s.get("radio", "auto"), s.get("other", "auto")
    best = radios.recommend(settings, can, frequency(settings, kind) or 0)
    if first == "auto" or first not in who(kind):
        return best if can else (None, next(iter(those.values()), None) or "No radio that is connected can do this.")
    if first in can:
        return first, "your choice"
    gone = those.get(first) or f"{radios.The(first)} isn't connected."
    if other == "none":
        return None, gone
    if other != "auto" and other in who(kind):
        return (other, f"{gone} This one stands in.") if other in can else (None, f"{gone} {those.get(other) or radios.The(other) + " isn't connected either."}")
    return (best[0], f"{gone} This one stands in.") if can else (None, gone)


def slots(settings, kind, now, here, hours=12, each=None):
    """[(start, end, name, Hz)] of what has its times in a list, what is on now too. each: minutes between two that are taken."""
    if kind == "navtex":
        out, hz, each = [], coast.navtex_hz(settings), each or every(settings, kind)
        for _km, letter, khz, name, _lang, _next in [n for n in coast.navtex_near(here, now) if n[2] * 1000 == hz][:2] if here else ():
            t = coast.next_navtex(letter, now - STAY_S[kind])
            while t < now + hours * 3600:
                if each <= 240 or t // 14400 % 3 == 0:
                    out.append((t, t + STAY_S[kind], f"NAVTEX from {name}", hz))
                t += 14400
        return sorted(out)
    import tips                                             # it asks this module in turn
    return [(t["start"], t["end"], t["name"], t["hz"]) for t in tips.coming(now, here, [TIPS.get(kind, kind)], True, hours)]


def coming(settings, kind, now, here, last=0, r=None, hours=12):
    """[{id, kind, name, hz, start, end}], the soonest first. last: when it was last done or tried; r: who does it."""
    m = every(settings, kind, r)
    if not m:
        return []
    if kind in STAY_S and kind != "navtex":
        start = max(now, last + m * 60)
        return [{"id": f"{kind} {int(last)}", "kind": kind, "name": {"marine": "the marine forecast", "aprs": "APRS stations", "ships": "ships"}.get(kind, kind), "hz": frequency(settings, kind),
                 "start": start, "end": start + STAY_S[kind]}] if start < now + hours * 3600 else []
    return [{"id": f"{kind} {name} {int(a)}", "kind": kind, "name": name, "hz": hz, "start": a, "end": b} for a, b, name, hz in slots(settings, kind, now, here, hours, m)]


def in_range(settings, here):
    """The kinds that are on the air here at all, as far as the lists know. Without a position the usual channels are tried."""
    from geo import km_apart
    out = [k for k in FOLLOW]
    if not here or any(km_apart(*here, la, lo) < 200 for _n, _ch, la, lo in coast.STEADY):
        out.append("marine")
    if here and any(n[2] * 1000 == coast.navtex_hz(settings) for n in coast.navtex_near(here)):
        out.append("navtex")
    return out + [k for k in SHORTWAVE if k != "voice" or here and slots(settings, "voice", 0, here, 24)]


def overview(settings, there, now, here, last, parked=None, hours=12):
    """[{kind, name, hz, every, radio, why, next, state}] for the page. parked: {kind: radio} that a receiver rests on all the time.
    state: "off", "parked", "none" (no radio), "far" (not on the air here), "due"."""
    out, near = [], in_range(settings, here)
    for kind, name in KINDS:
        r, why = doer(settings, kind, there)
        m, first = every(settings, kind, r), None
        state = "parked" if kind in (parked or {}) else "off" if not m else "far" if kind not in near else "none" if not r else "due"
        if state in ("due", "none"):
            first = next(iter(coming(settings, kind, now, here, last.get(kind, 0), r, hours)), None)
        out.append({"kind": kind, "name": name, "hz": first["hz"] if first else frequency(settings, kind), "every": m, "radio": (parked or {}).get(kind) or r, "why": why, "next": first, "state": state})
    return out
