#!/usr/bin/env python3
"""Reads NAVTEX texts and weather fax charts from sound: 16-bit mono on its input, from a receiver or from a radio's own sound. Works offline.
What it received lies in ~/.cache/gridsquare/coast-radio: a .json for each text, a .png and a .json for each chart; now.json says what goes on.

usage: ... | python3 -I sea_decode.py navtex|fax HZ RATE [FOLDER]          a file "begin" in the folder: take the chart now, from the middle"""
import json
import math
import os
import re
import sys
import time

import numpy as np
from scipy import signal

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import store                            # noqa: E402
FOLDER = os.path.expanduser("~/.cache/gridsquare/coast-radio")
EACH_S = 1                      # how often now.json is written
KEEP = {"navtex": (1, 2000), "fax": (0.5, 200)}          # so much of the days that were chosen, and how many at most: a chart is a big picture


class Even:
    """Sound at any rate -> at a rate the readers take."""
    def __init__(self, rate):
        self.rate = rate if rate in (8000, 12000, 24000, 48000) else 12000
        g = math.gcd(self.rate, rate)
        self.up, self.down = self.rate // g, rate // g
        self.edge = self.down * max(1, math.ceil(20 * max(1, rate / self.rate) / self.down))        # samples in front and behind that only feed the filter
        self.x = np.zeros(self.edge)

    def __call__(self, x):
        if self.up == self.down:
            return x
        self.x = np.concatenate([self.x, x])
        n = (len(self.x) - 2 * self.edge) // self.down * self.down
        if n <= 0:
            return np.zeros(0)
        y = signal.resample_poly(self.x[:n + 2 * self.edge], self.up, self.down)
        a = self.edge // self.down * self.up
        self.x = self.x[n:]
        return y[a:a + n // self.down * self.up]


def write_json(path, d):
    with open(path + ".part", "w", encoding="utf8") as f:
        json.dump(d, f)
    os.replace(path + ".part", path)


def listing(folder=FOLDER):
    """[{kind, path, at, ...}], the newest first."""
    out = []
    for f in os.listdir(folder) if os.path.isdir(folder) else ():
        if re.fullmatch(r"\d{8}-\d{6}-(navtex|fax)(-\d)?\.json", f):
            try:
                with open(f"{folder}/{f}", encoding="utf8") as h:
                    out.append({**json.load(h), "path": f"{folder}/{f[:-5]}"})
            except (OSError, ValueError):
                pass
    return sorted(out, key=lambda m: -m.get("at", 0))


def tidy(folder, now, days=None):
    days = days or store.report_days()
    for kind, (part, most) in KEEP.items():
        age = days * part * 86400
        for i, m in enumerate(m for m in listing(folder) if m["kind"] == kind):
            if i >= most or now - m["at"] > age:
                for end in (".json", ".png"):
                    if os.path.exists(m["path"] + end):
                        os.remove(m["path"] + end)


def keep(m, folder, picture=None):
    """A text that came again under the same number replaces the one before, if it is no worse."""
    if m["kind"] == "navtex" and m["station"] and m["number"] not in ("", "00"):
        for old in listing(folder):
            if old["kind"] == "navtex" and all(old.get(k) == m[k] for k in ("station", "subject", "number", "hz")) and m["at"] - old["at"] < 3 * 86400:
                if (old["whole"], -old["unclear"]) > (m["whole"], -m["unclear"]):
                    old_path = old.pop("path")
                    write_json(old_path + ".json", {**old, "again": m["at"]})
                    return None
                os.remove(old["path"] + ".json")
    base = f"{folder}/{time.strftime('%Y%m%d-%H%M%S', time.gmtime(m['at']))}-{m['kind']}"
    n = 1
    while os.path.exists(base + (f"-{n}" if n > 1 else "") + ".json"):
        n += 1
    base += f"-{n}" if n > 1 else ""
    if picture is not None:
        save(picture, base + ".png")
    write_json(base + ".json", m)
    return base


def save(grey, path):
    from PIL import Image
    Image.fromarray(grey).save(path + ".part", "PNG")
    os.replace(path + ".part", path)


def run(kind, hz, rate, folder, source):
    import navtex
    import wxfax
    os.makedirs(folder, exist_ok=True)
    even = Even(rate)
    reader = (navtex.Reader if kind == "navtex" else wxfax.Reader)(even.rate, hz)
    begin, shown, drawn = f"{folder}/begin", 0.0, 0
    level = 0.0
    tidy(folder, time.time())

    def ended(got):
        for m in got:
            if kind == "navtex":
                keep({"kind": "navtex", **m}, folder)
            else:
                page = wxfax.picture(m)
                keep({"kind": "fax", "at": m.at, "hz": hz, "whole": m.whole, "edge": m.edge, "lines": len(page)}, folder, page)

    def tell(state="", **more):
        write_json(f"{folder}/now.json", {"kind": kind, "hz": hz, "pid": os.getpid(), "at": time.time(), "state": state, "level": round(level, 1), **more})
    try:
        while data := source.read(rate // 5 * 2):
            x = np.frombuffer(data[:len(data) // 2 * 2], "<i2") / 32768
            level = 20 * math.log10(max(1e-6, float(np.sqrt(np.mean(x ** 2))))) if len(x) else level
            if kind == "fax" and os.path.exists(begin):
                os.remove(begin)
                ended(reader.end())
                reader.begin()
                drawn = 0
            ended(reader.feed(even(x)))
            if time.monotonic() - shown < EACH_S:
                continue
            shown = time.monotonic()
            if kind == "navtex":
                m = reader.now
                tell("message" if m else "signal" if reader.f0 else "waiting", station=m["station"] if m else "", subject=m["subject"] if m else "", number=m["number"] if m else "",
                     text=navtex.tidy(m["text"] if m else reader.text)[-1500:])
            else:
                n = len(reader.chart.rows) if reader.chart else 0
                if n and (n >= drawn + 20 or n < drawn):
                    drawn = n
                    save(wxfax.picture(reader.chart, lean=0)[::2, ::2], f"{folder}/now.png")
                tell({"chart": "chart", "phasing": "beginning"}.get(reader.phase, "waiting"), lines=n)
    finally:
        ended(reader.end(False) if kind == "navtex" else reader.end())              # what was half received is kept, and says so
        tell("off")


if __name__ == "__main__":
    import signal as sig
    sig.signal(sig.SIGTERM, lambda *_: sys.exit(0))
    run(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else FOLDER, sys.stdin.buffer)
