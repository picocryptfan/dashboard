"""Which radio does what. Every task has its own choice, and it is worked out at the moment something is tapped, from what is plugged in
then: with one radio it does everything it can, with several the user says who does what. "rig" is a transceiver connected through Hamlib;
it is tuned and heard on itself, so it can listen, but it gives no raw signal for a spectrum, ships or decoders. "cx1", "cx2" are the radios
of connectors (connectors.py): `connected` holds their names, and for now they are tuned like the transceiver."""
import sdr_jobs

NAMES = {**sdr_jobs.DEVICES, "rig": "Transceiver"}
SDR = tuple(sdr_jobs.DEVICES)               # best first
TASKS = {                                   # task: (its name, who can do it, for "auto" in this order)
    "listen": ("Channels you tap", SDR + ("rig",)),
    "bands": ("Amateur bands", ("rig",) + SDR),
    "look": ("Spectrum, scan, identify", SDR),
    "follow": ("Ships, aircraft, APRS, decoders", SDR),
    "marine": ("Marine forecast by radio", SDR),
    "coast": ("NAVTEX and weather fax", SDR)}
connected = {}                              # {"cx1": name}: every one on the list, there or not
senders = set()                             # those of them that can send
silent = set()                              # those that are there and don't give their sound to this device
flat = set()                                # those that give the bare sound of their FM detector (soundfeed.py)
FLAT_JOBS = ("ships", "aprs")               # what can be read out of that
LENT = ("coast", "marine")                  # what a connected radio does by lending its sound
ASKS = ("listen", "bands")                  # where "ask me each time" makes sense: a finger is there
MODES = {"fm": ("FM",), "am": ("AM",), "wbfm": ("WFM", "FM"), "usb": ("USB",), "lsb": ("LSB",)}       # ours -> Hamlib's
JOB_HZ = {"ships": 162e6, "aprs": 144.39e6, "aircraft": 1090e6, "sensors": 433.92e6, "acars": 131e6, "vdl2": 136.9e6}
MARINE_HZ = 161.75e6                        # the Coast Guard's broadcast is within 0.3 MHz of it
ANTENNAS = [("all", "Any"), ("hf", "Shortwave"), ("vhf", "VHF and UHF"), ("own", "Own range")]
REACH = {"hf": (0, 30), "vhf": (30, 6000)}  # MHz
OWN = {"rtlsdr": [(24, 1766)], "hackrf": [(1, 6000)], "malachite": [(0.01, 380), (404, 2000)]}        # what the radio itself has, MHz
MALACHITE_JOBS = ("ships", "aprs", "sonde", "digital")          # its raw signal is too narrow for the others


def named(r):
    return NAMES.get(r) or connected.get(r) or "radio"


def the(r):
    return "the transceiver" if r == "rig" else f"the {named(r)}"


def The(r):
    return "T" + the(r)[1:]


def who(task):
    """Who can do it, for "auto" in this order. A receiver plays what is tapped, and a transceiver takes the amateur bands."""
    if task in LENT:
        return TASKS[task][1] + tuple(connected)
    if task == "follow":
        return TASKS[task][1] + tuple(r for r in connected if r in flat)
    if task not in ASKS:
        return TASKS[task][1]
    first = tuple(r for r in connected if r in senders) if task == "bands" else ()
    return first + TASKS[task][1] + tuple(r for r in connected if r not in first)


def choice(settings, task):
    """"auto", "ask" or a radio. Until December 2026 there was one choice for all receivers: it goes on for those that have none."""
    c = (settings.get("radios") or {}).get(task) or settings.get("sdr_device") or "auto"
    return c if c == "auto" or c in who(task) or c == "ask" and task in ASKS else "auto"


def antenna(settings, r):
    """(kind, (lowest, highest) MHz or None) of the antenna on this radio, as the user set it."""
    a = (settings.get("antennas") or {}).get(r) or {}
    kind = a.get("kind", "all")
    if kind == "own":
        lo, hi = a.get("lo") or 0, a.get("hi") or 0
        return kind, (lo, hi) if 0 <= lo < hi else None
    return kind, REACH.get(kind)


def reach(settings, r, own=None):
    """[(lowest, highest)] MHz this radio hears with its antenna; None: not known, so everything. own: what a transceiver says of itself."""
    has, ant = own or OWN.get(r), antenna(settings, r)[1]
    if not ant:
        return has
    return [(max(lo, ant[0]), min(hi, ant[1])) for lo, hi in has or [ant] if max(lo, ant[0]) < min(hi, ant[1])]


def hears(ranges, hz):
    return ranges is None or any(lo <= hz / 1e6 <= hi for lo, hi in ranges)


def options(task):
    return [("auto", "Auto")] + [(r, named(r)) for r in who(task)] + ([("ask", "Ask")] if task in ASKS else [])


def receivers(there):
    """Those of this device's own: only they make rounds. A connected radio stays where a person put it."""
    return {r: there[r] for r in there if r in SDR} if isinstance(there, dict) else {r for r in there if r in SDR}


def able(task, there, hz=None, job=None):
    """The radios that are there and can do it, best first. there: {radio: reach()}, or only their names."""
    return [r for r in who(task) if r in there and not cannot(r, hz, job, there, task)]


def cannot(radio, hz=None, job=None, there=(), task=None):
    """None, or why not."""
    if task in LENT and radio in silent:
        return f"{The(radio)} doesn't give its sound to this device."
    if radio == "malachite" and job and job not in MALACHITE_JOBS:
        return "The Malachite can't do that: it hears too narrow a range."
    if task == "follow" and radio in connected and job not in FLAT_JOBS:
        return f"{The(radio)} can only show ships and APRS here: the rest needs a receiver's raw signal."
    hz = hz or JOB_HZ.get(job)
    why = sdr_jobs.can_receive(radio, hz) if hz and radio in SDR else None
    if not why and hz and isinstance(there, dict) and not hears(there.get(radio), hz):
        why = f"{hz / 1e6:.3f} MHz is outside the range set for {the(radio)} (Radios page)."
    return why


def pick(task, want, there, hz=None, job=None, others=True):
    """(radio or None, what to tell the user or None). others: another one takes over when the chosen one isn't there or can't."""
    can = able(task, there, hz, job)
    if want in can:
        return want, None
    if want in ("auto", "ask"):
        if can:
            return can[0], None
        why = next((w for w in (cannot(r, hz, job, there, task) for r in who(task) if r in there) if w), None)
        return None, why or (sdr_jobs.NO_DEVICE[None] if task not in ASKS else "No radio is plugged in that could do this.")
    why = (cannot(want, hz, job, there, task) if want in there else None) or (sdr_jobs.NO_DEVICE[want] if want in SDR else f"{The(want)} isn't connected.")
    if others and can:
        return can[0], f"{The(want)} {'ca' if want in there else 'is'}n't {'do this' if want in there else 'there'}: {the(can[0])} takes over."
    return None, why
