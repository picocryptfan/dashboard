"""Signals that stand out in the spectrum, and signals of one's own that were saved under a name.

No GTK here. The finder looks at the rows of the waterfall and says where something rises from the noise for more than a moment; that costs
next to nothing, so it can go on all the time. What it is, sigid.py works out when somebody asks."""
import base64
import collections
import json
import os
import re
import shutil
import time

import numpy as np
from scipy import ndimage

import store

OWN = os.environ.get("TD_OWN_SIGNALS") or os.path.expanduser("~/.config/truck-dashboard-signals")
BACK_S = 12                 # so far back it looks
LONG_S = 1.5                # a signal is there at least so long, or comes again
MOST = 8                    # marks at a time


class Finder:
    """add() takes the newest row of the waterfall; marks is what stands out: [{"hz", "width", "db"}], the strongest first."""

    def __init__(self):
        self.rows, self.marks, self.at = collections.deque(maxlen=150), [], 0.0

    def clear(self):
        self.rows.clear()
        self.marks, self.at = [], 0.0

    def add(self, row, lo, hi, now=None):
        now = time.monotonic() if now is None else now
        if self.rows and (len(self.rows[-1][1]) != len(row) or now < self.rows[-1][0]):
            self.clear()
        self.rows.append((now, np.asarray(row, np.float32)))
        while now - self.rows[0][0] > BACK_S:
            self.rows.popleft()
        if now - self.at >= 0.5:
            self.at = now
            self.marks = self.settle(stands_out(np.array([r for _t, r in self.rows]), np.array([t for t, _r in self.rows]), lo, hi), (hi - lo) / len(row))

    def settle(self, new, step):
        """A mark that is still there doesn't tremble."""
        for m in new:
            old = next((o for o in self.marks if abs(o["hz"] - m["hz"]) < max(1.6 * step, 0.3 * m["width"])), None)
            if old:
                m["hz"] = old["hz"]
        return new


def stands_out(rows, times, lo, hi):
    if len(rows) < 3 or times[-1] - times[0] < LONG_S:
        return []
    n = rows.shape[1]
    usual = np.median(rows, 0)
    floor = ndimage.percentile_filter(usual, 25, size=max(31, n // 4), mode="nearest")
    over = rows - floor
    quiet = over[over < np.percentile(over, 70)]
    need = max(8.0, 5.0 * 1.48 * float(np.median(np.abs(quiet - np.median(quiet)))) + float(np.median(quiet)))
    up = over > need
    count = up.sum(0)
    first, last = up.argmax(0), len(rows) - 1 - up[::-1].argmax(0)
    there = (count >= max(2, 0.1 * len(rows))) & (times[last] - times[first] >= LONG_S)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], ndimage.binary_closing(np.pad(there, 2), np.ones(3))[2:-2].astype(int), [0]])))
    step, out = (hi - lo) / n, []
    for a, b in zip(edges[::2], edges[1::2]):
        part = over[:, a:b]
        level = np.array([v[u].mean() if u.any() else 0 for v, u in zip(part.T, up[:, a:b].T)])       # while it is on
        strong = np.flatnonzero(level > level.max() - 12) + a
        weight = 10 ** (level[strong - a] / 10)
        out.append({"hz": float(lo + ((strong + 0.5) * weight).sum() / weight.sum() * step), "width": float(len(strong) * step), "db": float(level.max())})
    return sorted(out, key=lambda m: -m["db"])[:MOST]


# ---------------------------------------------------------------------------- signals of one's own
_own = [None, []]


def own():
    """The saved ones in the form of the library's (sigid.library), with a number below zero, and "prints" to compare by ear."""
    try:
        files = sorted(e.path for e in os.scandir(OWN) if e.name.endswith(".json"))
        made = [(f, os.stat(f).st_mtime_ns) for f in files]
    except OSError:
        return []
    if made != _own[0]:
        _own[:] = made, [s for s in map(load, files) if s]
    return _own[1]


KINDS = {"fsk": "FSK", "psk": "PSK", "ofdm": "OFDM", "am": "AM", "fm": "FM", "cw": "CW", "ssb": "USB", "chirp": "FMCW", "pulse": "Pulse"}


def load(path):
    try:
        with open(path) as f:
            d = json.load(f)
        m, stem = d.get("m") or {}, path[:-5]
        kind = KINDS.get(m.get("kind"))
        return {"id": -int(d["made"]), "name": str(d["name"]), "text": str(d.get("note") or ""), "url": "", "freqs": [(d["hz"], d["hz"])] if d.get("hz") else [],
                "widths": [float(m["width"])] if m.get("width") else [], "kinds": [kind] if kind else [], "modes": [d["mode"]] if d.get("mode") else [], "places": [],
                "cats": ["Mine"], "repeats": [m["repeat"]] if m.get("repeat") else [], "said": {"speed": [m["speed"]] if m.get("speed") else [], "shift": [m["shift"]] if m.get("shift") else []},
                "picture": f"{stem}.png" if os.path.exists(f"{stem}.png") else "", "sound": f"{stem}.ogg" if os.path.exists(f"{stem}.ogg") else "", "path": path,
                "prints": {k: np.frombuffer(base64.b64decode(v), "<f4") for k, v in (d.get("print") or {}).items()}}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save(name, note, hz, m, kept=None, folder=None):
    """kept: the folder in which sigid.identify left picture, sound and fingerprint of what was received."""
    folder = folder or OWN
    name = re.sub(r"\s+", " ", name).strip()[:60]
    if not name or store.READONLY and folder == OWN:
        return None
    os.makedirs(folder, exist_ok=True)
    made = int(time.time() * 1000)
    d = {"made": made, "name": name, "note": note.strip()[:1000], "hz": hz, "m": m}
    stem = f"{folder}/{made}"
    if kept:
        for ext in ("png", "ogg"):
            if os.path.exists(f"{kept}/signal.{ext}"):
                shutil.copy(f"{kept}/signal.{ext}", f"{stem}.{ext}")
        with np.load(f"{kept}/signal.npz") if os.path.exists(f"{kept}/signal.npz") else contextless() as z:
            if z is not None:
                d["mode"] = str(z["mode"])
                d["print"] = {k: base64.b64encode(np.asarray(z[k], "<f4").tobytes()).decode() for k in z.files if k != "mode"}
    with open(stem + ".part", "w") as f:
        json.dump(d, f)
    os.replace(stem + ".part", stem + ".json")
    return stem + ".json"


class contextless:
    def __enter__(self):
        return None

    def __exit__(self, *_):
        return False


def forget(s):
    for ext in ("json", "png", "ogg"):
        try:
            os.unlink(s["path"][:-4] + ext)
        except OSError:
            pass


def named(hz, width=0):
    """The saved signal on this frequency, or None: by frequency only."""
    near = [(abs(s["freqs"][0][0] - hz), s) for s in own() if s["freqs"]]
    near = [(d, s) for d, s in near if d <= max(1500, width / 2, (s["widths"] or [0])[0] / 2)]
    return min(near, key=lambda x: x[0])[1] if near else None
