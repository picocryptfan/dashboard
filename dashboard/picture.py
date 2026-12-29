"""Finished pictures that the graphics chip puts on the screen.

Drawing a full screen on the processor takes a tenth of a second or more on this tablet, moving a finished picture
takes nothing. So the map, the weather and everything on top are each drawn once and then only placed.
"""
import contextlib
import glob
import os
import time

import cairo
from gi.repository import Gdk, GLib, Graphene, Gsk

FORMATS = {cairo.FORMAT_ARGB32: Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, cairo.FORMAT_A8: Gdk.MemoryFormat.A8}


def rect(x, y, w, h):
    r = Graphene.Rect()
    r.init(x, y, w, h)
    return r


def point(x, y):
    p = Graphene.Point()
    p.init(x, y)
    return p


def texture(surf):
    """A cairo picture (or its GLib.Bytes, width, height, stride and format), handed to the graphics chip.
    Any thread may do this."""
    if isinstance(surf, tuple):
        data, w, h, stride, form = surf
    else:
        surf.flush()
        data, w, h, stride, form = (GLib.Bytes.new(bytes(surf.get_data())), surf.get_width(), surf.get_height(),
                                    surf.get_stride(), surf.get_format())
    return Gdk.MemoryTexture.new(w, h, FORMATS[form], data, stride)


def covers(have, v, spare=0):
    """Whether a picture of the View `have` fills the screen v, with `spare` px left on every side."""
    if have is None or have.zoom != v.zoom:
        return False
    x, y = v.to_px(have.lat, have.lon)
    return abs(x - v.w / 2) + spare <= (have.w - v.w) / 2 and abs(y - v.h / 2) + spare <= (have.h - v.h) / 2


def fills(have, v, grown=1.0):
    """The same for a picture of any zoom; grown: for a screen this many times larger."""
    if have is None:
        return False
    k = 2 ** (v.zoom - have.zoom)
    x, y = v.to_px(have.lat, have.lon)
    return abs(x - v.w / 2) <= (have.w * k - v.w * grown) / 2 and abs(y - v.h / 2) <= (have.h * k - v.h * grown) / 2


class Hurry:
    """While something moves on the screen the graphics chip isn't allowed to run slower than FAST. On its own it slows
    down between every two pictures and then finishes some too late: rain went at 45 pictures a second instead of 58, for
    the same electricity. (truck-graphics.conf lets this user's programs write the file; without that nothing happens.)"""
    FAST = 700                      # MHz

    def __init__(self):
        self.file = next(iter(sorted(glob.glob("/sys/class/drm/card*/gt_min_freq_mhz"))), None)
        self.usual = self.until = None
        if self.file and os.access(self.file, os.W_OK):
            try:
                with open(self.file.replace("_min_", "_RPn_")) as f:    # the slowest it can
                    self.usual = int(f.read())
                self.set(self.usual)                                    # in case we ended while something moved
            except (OSError, ValueError):
                self.usual = None

    def set(self, mhz):
        with contextlib.suppress(OSError), open(self.file, "w") as f:
            f.write(str(mhz))

    def __call__(self, seconds=3):
        """Something moves, or will in a moment."""
        if self.usual is None:
            return
        now = time.monotonic()
        if self.until is None:
            self.set(self.FAST)
            GLib.timeout_add(1000, self.check)
        self.until = max(self.until or 0, now + seconds)

    def check(self):
        if time.monotonic() < self.until:
            return True
        self.until = None
        self.set(self.usual)
        return False


class Picture:
    """A picture of the part of the map that `view` shows."""

    def __init__(self, surf, view, what=None):
        self.texture, self.view, self.what = texture(surf), view, what

    def place(self, snap, v):
        """Where it belongs on the map v now shows, stretched if that is zoomed differently."""
        k = 2 ** (v.zoom - self.view.zoom)
        x, y = v.to_px(self.view.lat, self.view.lon)
        x, y = x - self.view.w * k / 2, y - self.view.h * k / 2
        w, h = self.view.w, self.view.h
        dots = isinstance(self.what, dict) and self.what.get("scale")       # a map: how many of the screen's dots for one unit of size
        if dots:
            w, h = self.texture.get_width() / dots, self.texture.get_height() / dots
            if k == 1:                      # exactly on the screen's own dots, or the lettering would be blurred
                x, y = round(x * dots) / dots, round(y * dots) / dots
        snap.append_scaled_texture(self.texture, Gsk.ScalingFilter.LINEAR, rect(x, y, w * k, h * k))
