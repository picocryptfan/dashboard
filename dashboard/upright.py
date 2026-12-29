"""A screen that is held upright: 800 points wide on the first device this was made for. What stands side by side on a page stands one below the other then (Columns), and the
frame around it gets narrower. On its side nothing is different: the boxes are then exactly those they were built as."""
import sys

from gi.repository import Adw, Gdk, Gtk

NARROW = 1000                   # points; a wider screen has room for the columns, whichever way it is held
now = False


def screen_is_upright():
    m = next(iter(Gdk.Display.get_default().get_monitors()), None)
    g = m.get_geometry() if m else None
    return bool(g) and g.width < NARROW and g.height > g.width


class Columns(Gtk.Box):
    """Columns side by side. Upright: order: which one stands on top, by their numbers from the left; heights: {number: at least so high}, for what would otherwise get too
    little; indent: {number: margin on the left}, for one that has none because it never stood at the edge."""
    __gtype_name__ = "TdColumns"

    def __init__(self, *children, spacing=32, homogeneous=False, order=(), heights=None, indent=None, **kw):
        super().__init__(spacing=spacing, homogeneous=homogeneous, **kw)
        for c in children:
            self.append(c)
        self.wide, self.order, self.heights, self.indent, self.is_up = (spacing, homogeneous), order, heights or {}, indent or {}, False
        self.connect("notify::root", lambda *_: self.get_root() and self.turn(now))      # also on a page nobody sees yet: its width counts too

    def turn(self, up):
        if up == self.is_up:
            return
        self.is_up = up
        if up:
            self.first = list(_children(self))
            self.sizes = [c.get_size_request() for c in self.first]
            for n, i in enumerate(self.order):
                self.reorder_child_after(self.first[i], self.first[self.order[n - 1]] if n else None)
        elif self.order:
            for n, c in enumerate(self.first):
                self.reorder_child_after(c, self.first[n - 1] if n else None)
        self.set_orientation(Gtk.Orientation.VERTICAL if up else Gtk.Orientation.HORIZONTAL)
        self.set_homogeneous(self.wide[1] and not up)
        self.set_spacing(min(18, self.wide[0]) if up else self.wide[0])
        for i, c in enumerate(self.first):
            if isinstance(c, Column):
                c.turn(up)
            if i in self.heights:
                c.set_size_request(-1 if up else self.sizes[i][0], self.heights[i] if up else self.sizes[i][1])
            if i in self.indent:
                c.set_margin_start(self.indent[i] if up else 0)


class Column(Adw.Bin):
    """Exactly this wide, however long the texts in it are; upright as wide as the page."""
    __gtype_name__ = "TdColumn"

    def __init__(self, width, child):
        self.width, self.inner = width, Adw.Clamp(child=child, maximum_size=width, tightening_threshold=width, width_request=width, hexpand=False)
        super().__init__(child=self.inner, hexpand=False)

    def turn(self, up):
        self.inner.set_maximum_size(4000 if up else self.width)
        self.inner.set_tightening_threshold(4000 if up else self.width)
        self.inner.set_size_request(-1 if up else self.width, -1)


def _children(w):
    c = w.get_first_child()
    while c:
        yield c
        c = c.get_next_sibling()


def _all(w):
    yield w
    for c in _children(w):
        yield from _all(c)


def follow(win, turned):
    """Turns the pages of this window with the screen. turned(up): for the frame; called now, and at every change."""
    def look(*_):
        global now
        up = screen_is_upright()
        if up == now and look.asked:
            return
        now, look.asked = up, True
        (win.add_css_class if up else win.remove_css_class)("upright")
        turned(up)
        for w in list(_all(win)):
            if isinstance(w, Columns):
                w.turn(up)
    look.asked = False

    def watch(*_):
        for m in monitors:
            if m not in seen:
                seen.append(m)
                m.connect("notify::geometry", lambda *_: _guarded(look))
        _guarded(look)
    seen, monitors = [], Gdk.Display.get_default().get_monitors()
    monitors.connect("items-changed", watch)
    watch()


def _guarded(fn):
    try:
        fn()
    except Exception:
        sys.excepthook(*sys.exc_info())
