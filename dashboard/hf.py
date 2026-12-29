"""Which shortwave band reaches where, and when: predictions worked out on the tablet itself, without internet.

The method is the International Telecommunication Union's (Recommendation ITU-R P.533, with the noise of P.372), run
by ~/.local/share/hfpredict (built from their own code). It is about the usual conditions of a month at a certain
sunspot number. What the ionosphere does today comes in through that number: ionosondes measure how high a frequency
still comes back from straight above them, and live_sunspots() finds the number that fits them best.
"""
import calendar
import math
import os
import subprocess
import time

import numpy as np

import store
from geo import destination, km_apart

HOME = os.path.expanduser("~/.local/share/hfpredict/")
PROGRAM, DATA = HOME + "hfpredict", HOME + "data/"
SUNSPOTS = HOME + "sunspots.json"           # NOAA's forecast of the smoothed number, by month
BANDS = [("80 m", 3.6), ("60 m", 5.36), ("40 m", 7.1), ("30 m", 10.12), ("20 m", 14.1), ("17 m", 18.1), ("15 m", 21.1),
         ("12 m", 24.93), ("10 m", 28.3)]
WIDTH = 2500                                # Hz: the bandwidth these signal-to-noise ratios (dB) are for
MODES = {"FT8": -20, "JS8": -18, "CW": -8, "Voice": 8}      # what each needs to be read
ANTENNAS = {"Dipole": 0, "Vertical": -2, "Mobile whip": -9}     # dBi, about; the other side has a dipole or so
NOISE = {"Quiet": 3, "Country": 2, "Town": 1, "City": 0}
NEAR = 250                                  # km: "nearby" is this far away


def available():
    return os.access(PROGRAM, os.X_OK) and os.path.exists(DATA + "ionos01.bin")


def ask(questions, timeout=90):
    """Run the program. questions: (month, sunspots, from, to, watts, gain, snr, noise, hours, frequencies), hours in
    whole UTC hours. -> for each a dict {(hour, MHz): (chance %, snr, muf, muf90, muf10, foF2, elevation)}."""
    lines = []
    for month, ssn, a, b, watts, gain, snr, noise, hours, mhz in questions:
        if km_apart(*a, *b) < 50:           # straight up and down again
            b = destination(*a, 0, 50)[:2]
        # its hour 0 is 01:00
        flags = "".join("1" if (h + 1) % 24 in hours else "0" for h in range(24))
        lines.append(f"{month} {round(ssn)} {a[0]:.3f} {a[1]:.3f} {b[0]:.3f} {b[1]:.3f} {watts} {gain / 2} {WIDTH} {snr} {noise} "
                     f"{flags} " + " ".join(f"{f:.3f}" for f in mhz))
    r = subprocess.run(["nice", "-n", "10", PROGRAM, DATA], input="\n".join(lines) + "\n", capture_output=True, text=True,
                       timeout=timeout)
    out, now = [], {}
    for line in r.stdout.splitlines():
        if not line:
            out.append(now)
            now = {}
        elif not line.startswith("error"):
            v = line.split()
            now[(int(v[0]) + 1) % 24, float(v[1])] = tuple(map(float, v[2:]))
    if len(out) != len(lines):
        raise OSError("the prediction program stopped early")
    return out


def predicted_sunspots(when=None):
    """The smoothed sunspot number NOAA expects for this month."""
    t = time.gmtime(when)
    table = store.read_json(SUNSPOTS, {})
    return table.get(f"{t.tm_year}-{t.tm_mon:02d}") or 70


def live_sunspots(stations, here, now=None):
    """(number, how many stations): the sunspot number with which the model fits what the ionosondes measure now, those
    near `here` counting most; or None. stations: as in radio.PropData."""
    now = now or time.time()
    good = []
    for s in stations:
        try:
            t = calendar.timegm(time.strptime(s["time"][:19], "%Y-%m-%dT%H:%M:%S"))
            f = float(s["fof2"])
        except (KeyError, TypeError, ValueError):
            continue
        if now - t < 3 * 3600 and 1 < f < 20:
            good.append((s["lat"], s["lon"], f, time.gmtime(t)))
    if len(good) < 3:
        return None
    q = [(t.tm_mon, n, (la, lo), destination(la, lo, 0, 100)[:2], 100, 0, 0, 2, {(t.tm_hour + (t.tm_min >= 30)) % 24}, [7.0])
         for la, lo, _f, t in good for n in (1, 100)]
    model = [next(iter(a.values()))[5] if a else None for a in ask(q)]
    top = bottom = used = 0
    for i, (la, lo, f, _t) in enumerate(good):
        low, high = model[2 * i], model[2 * i + 1]
        if not low or not high or high - low < 0.2 or not 0.4 < f / low < 3:       # nonsense, or a disturbed station
            continue
        k = math.exp(-km_apart(*here, la, lo) / 2500) + 0.02
        slope = (high - low) / 99
        top += k * slope * (f - low)
        bottom += k * slope * slope
        used += 1
    if used < 3:
        return None
    return min(160, max(1, 1 + top / bottom)), used


def day(here, there, ssn, watts=100, gain=0, mode="FT8", noise=2, start=None):
    """The next 24 hours: (times, chance in % by hour and band, highest usable frequency by hour)."""
    start = int((start or time.time()) // 3600) * 3600
    times = [start + 3600 * i for i in range(24)]
    r = ask([(time.gmtime(start + 43200).tm_mon, ssn, here, there, watts, gain, MODES[mode], noise, set(range(24)),
              [f for _, f in BANDS])])[0]
    grid = np.zeros((24, len(BANDS)))
    muf = np.zeros(24)
    for i, t in enumerate(times):
        h = time.gmtime(t).tm_hour
        for j, (_, f) in enumerate(BANDS):
            v = r.get((h, round(f, 3)))
            if v:
                grid[i, j], muf[i] = v[0], v[2]
    return times, grid, muf


def overhead(here, ssn, start=None):
    """The highest frequency (MHz) that comes back from straight above (foF2), for the next 24 hours."""
    start = int((start or time.time()) // 3600) * 3600
    r = ask([(time.gmtime(start + 43200).tm_mon, ssn, here, here, 100, 0, 0, 2, set(range(24)), [5.0])])[0]
    return [r[time.gmtime(start + 3600 * i).tm_hour, 5.0][5] for i in range(24)]


STEP = 5
LATS, LONS = np.arange(-70, 81, STEP), np.arange(-180, 180, STEP)


def reach(here, mhz, ssn, watts=100, gain=0, mode="FT8", noise=2, when=None):
    """How likely this frequency reaches every place on earth in this hour: % on the grid LATS x LONS."""
    t = time.gmtime((when or time.time()) + 1800)
    q = [(t.tm_mon, ssn, here, (float(la), float(lo)), watts, gain, MODES[mode], noise, {t.tm_hour}, [mhz])
         for la in LATS for lo in LONS]
    return np.array([next(iter(a.values()))[0] if a else 0.0 for a in ask(q)]).reshape(len(LATS), len(LONS))


def say(grid, times):
    """What to do, in words: [(band, chance)] now, the best first, and [(band, time)] that open later."""
    now = sorted(((n, float(grid[0, j])) for j, (n, _) in enumerate(BANDS) if grid[0, j] >= 30), key=lambda b: -b[1])
    later = []
    for j, (n, _) in enumerate(BANDS):
        if grid[0, j] < 30:
            i = next((i for i in range(1, 24) if grid[i, j] >= 50), None)
            if i:
                later.append((n, times[i]))
    return now, sorted(later, key=lambda b: b[1])
