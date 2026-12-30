"""A screen that is held upright: 800 points wide on the first device this was made for. What stands side by side on a page stands one below the other then (Columns), and the
frame around it gets narrower. On its side nothing is different: the boxes are then exactly those they were built as.

Below PHONE points of width it is a phone: the same columns, and a frame of its own (cm_phone.py)."""
import sys

from gi.repository import Adw, Gdk, GLib, Gtk

NARROW = 1000                   # points; a wider screen has room for the columns, whichever way it is held
PHONE = 600
LIST = 300                      # so high at least is a list on a phone, where the page itself can be pushed up
now = phone = False


def shape():
    """(held upright, a phone)"""
    m = next(iter(Gdk.Display.get_default().get_monitors()), None)
    g = m.get_geometry() if m else None
    return (g.width < NARROW and g.height > g.width, g.width < PHONE) if g else (False, False)


def see(w):
    """After a tap: what it opened stands further down on a phone, so the page is pushed up to it. Nothing happens on a tablet, or when it is on the screen already."""
    def go():
        page, s = None, w.get_parent()
        while s:                                # the outermost one is the page; the others are lists on it
            page, s = s if isinstance(s, Gtk.ScrolledWindow) else page, s.get_parent()
        ok, r = w.compute_bounds(page.get_child()) if page else (False, None)
        if ok:
            a = page.get_vadjustment()
            top, high = a.get_value(), a.get_page_size()
            if r.origin.y < 0 or r.origin.y + min(r.size.height, high / 2) > high:
                a.set_value(top + r.origin.y - 8)
        return False
    if phone:
        GLib.timeout_add(60, go)                # it has its place by then


class Columns(Gtk.Box):
    """Columns side by side. Upright: order: which one stands on top, by their numbers from the left; heights: {number: at least so high}, for what would otherwise get too
    little; indent: {number: margin on the left}, for one that has none because it never stood at the edge."""
    __gtype_name__ = "TdColumns"

    def __init__(self, *children, spacing=32, homogeneous=False, order=(), heights=None, indent=None, phone_only=False, narrow=18, **kw):
        super().__init__(spacing=spacing, homogeneous=homogeneous, **kw)
        for c in children:
            self.append(c)
        self.wide, self.order, self.heights, self.indent, self.is_up = (spacing, homogeneous), order, heights or {}, indent or {}, (False, False)
        self.phone_only = phone_only            # there is room for these on an upright tablet
        self.narrow = narrow                    # so far apart at most, one below the other
        self.connect("notify::root", lambda *_: self.get_root() and self.turn(now))      # also on a page nobody sees yet: its width counts too

    def turn(self, up):
        up = up and (phone or not self.phone_only)
        if (up, phone) == self.is_up or not up and not self.is_up[0]:
            return
        if up and not self.is_up[0]:
            self.first = list(_children(self))
            self.sizes = [c.get_size_request() for c in self.first]
        self.is_up = up, phone
        if up:
            for n, i in enumerate(self.order):
                self.reorder_child_after(self.first[i], self.first[self.order[n - 1]] if n else None)
        elif self.order:
            for n, c in enumerate(self.first):
                self.reorder_child_after(c, self.first[n - 1] if n else None)
        self.set_orientation(Gtk.Orientation.VERTICAL if up else Gtk.Orientation.HORIZONTAL)
        self.set_homogeneous(self.wide[1] and not up)
        self.set_spacing(min(self.narrow, self.wide[0]) if up else self.wide[0])
        for i, c in enumerate(self.first):
            if isinstance(c, Column):
                c.turn(up)
            if i in self.heights:
                c.set_size_request(-1 if up else self.sizes[i][0], (min(self.heights[i], 440) if phone else self.heights[i]) if up else self.sizes[i][1])
            elif c.compute_expand(Gtk.Orientation.VERTICAL):
                c.set_size_request(-1 if up and phone else self.sizes[i][0], LIST if up and phone else self.sizes[i][1])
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


def by_shape(w, turn):
    """turn(w): now, when it gets its place, and whenever the screen's shape changes. It is kept with the widget, so it goes with it."""
    w.td_turn = turn
    turn(w)
    w.connect("notify::root", lambda w, _p: w.get_root() and w.td_turn(w))
    return w


def moves(w, wide, narrow, sizes=None):
    """It lies in the box `wide`; on a phone in the box `narrow`, at the end of what is there. sizes: ((width, height) wide, narrow)."""
    def turn(w):
        old, new = w.get_parent(), narrow if phone else wide
        if old is not new:                      # a new place calls this again
            if old:
                old.remove(w)
            new.append(w)
        if sizes:
            w.set_size_request(*sizes[phone])
    return by_shape(w, turn)


def widths(w, wide, narrow, high=-1):
    """A width of its own on a phone; -1: as wide as what is in it."""
    return by_shape(w, lambda w: w.set_size_request(narrow if phone else wide, high))


def not_on_phones(w):
    return by_shape(w, lambda w: w.set_visible(not phone))


def not_on_tablets(w):
    return by_shape(w, lambda w: w.set_visible(phone))


def across(wide, narrow):
    """So many things stand beside each other in a grid that is being filled."""
    return narrow if phone else wide


def regrid(grid, wide, narrow):
    """A grid that is filled only once: with so many columns on a phone."""
    def turn(grid):
        n = across(wide, narrow)
        if n == grid.td_across:
            return
        grid.td_across = n
        all_ = sorted(_children(grid), key=lambda c: grid.query_child(c)[1::-1])           # as one reads them
        for c in all_:
            grid.remove(c)
        for i, c in enumerate(all_):
            grid.attach(c, i % n, i // n, 1, 1)
    grid.td_across = wide
    return by_shape(grid, turn)


def soft(label):
    """What is written on a key goes on in a second line on a phone, before the key gets wider than the screen."""
    label.td_was = None

    def turn(label):
        if phone and label.td_was is None:
            label.td_was = label.get_wrap(), label.get_natural_wrap_mode()
            label.set_wrap(True)
            label.set_natural_wrap_mode(Gtk.NaturalWrapMode.NONE)
        elif not phone and label.td_was:            # only what was changed here goes back: some keys have two lines on the tablet as well
            label.set_wrap(label.td_was[0])
            label.set_natural_wrap_mode(label.td_was[1])
            label.td_was = None
    return by_shape(label, turn)


class Flow(Gtk.Box):
    """A row of keys and the like that goes on in the next line where a phone's screen ends."""
    __gtype_name__ = "TdFlow"

    def __init__(self, *children, spacing=8, cls=None, **kw):
        super().__init__(spacing=spacing, css_classes=cls.split() if cls else [], **kw)
        for c in children:
            self.append(c)
        self.lines, self.last = None, None
        self.connect("notify::root", lambda *_: self.get_root() and self.turn())

    def turn(self):
        if phone == bool(self.lines):
            return
        if phone:
            self.last = list(_children(self))
            lines = Adw.WrapBox(child_spacing=self.get_spacing(), line_spacing=8, hexpand=True)
            for c in self.last:
                self.remove(c)
                if c.get_first_child() or not isinstance(c, Gtk.Box):      # an empty box only keeps the others apart
                    lines.append(c)
            self.append(lines)
            self.lines = lines
        else:
            for c in self.last:
                if c.get_parent():
                    self.lines.remove(c)
            self.remove(self.lines)
            self.lines = None
            for c in self.last:
                self.append(c)


class SideList(Gtk.ScrolledWindow):
    """A column of keys at the left of a page; on a phone a row above it, to be pushed sideways. What is a row on the tablet too stays as it is there."""
    __gtype_name__ = "TdSideList"

    def __init__(self, box):
        self.box, self.even, self.way = box, isinstance(box, Gtk.Box) and box.get_homogeneous(), box.get_orientation()
        super().__init__(child=Gtk.Viewport(child=box), hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.NEVER)
        self.watched, self.waits, self.placed = set(), False, False
        self.connect("notify::root", lambda *_: self.get_root() and self.turn())
        self.connect("map", lambda *_: phone and self.watch())
        self.get_hadjustment().connect("changed", lambda _a: self.placed or self.soon())            # on a slow device the row gets its width only after the first look

    def watch(self):
        """The chosen key is on the screen, also when something else than a finger chose it."""
        self.placed = False
        for w in _all(self.box):
            if isinstance(w, Gtk.ToggleButton) or w.get_css_name() == "toggle":
                if w not in self.watched:
                    self.watched.add(w)
                    w.connect("state-flags-changed", lambda w, old: self.soon() if (w.get_state_flags() ^ old) & Gtk.StateFlags.CHECKED else None)
        self.soon()

    def soon(self):
        if phone and not self.waits:
            self.waits = True
            GLib.timeout_add(80, self.to_chosen)

    def to_chosen(self):
        self.waits = False
        self.placed = self.get_width() > 0
        for w in self.watched:
            if phone and w.get_state_flags() & Gtk.StateFlags.CHECKED and w.get_mapped():
                ok, r = w.compute_bounds(self.get_child())
                a, wide = self.get_hadjustment(), self.get_width()
                if ok and (r.origin.x < 0 or r.origin.x + r.size.width > wide):
                    was, to = a.get_value(), a.get_value() + r.origin.x - max(0, (wide - r.size.width) / 2)
                    a.set_value(to)
                    self.placed = a.get_value() != was or abs(to - was) < 1         # it can't move before it knows how wide it is
        return False

    def turn(self):
        self.box.set_orientation(Gtk.Orientation.HORIZONTAL if phone else self.way)
        if self.even:
            self.box.set_homogeneous(not phone)
        self.get_child().set_hscroll_policy(Gtk.ScrollablePolicy.NATURAL if phone else Gtk.ScrollablePolicy.MINIMUM)      # a tablet's keys get as narrow as they have to
        self.set_propagate_natural_width(not phone)
        self.set_propagate_natural_height(True)
        self.set_policy(Gtk.PolicyType.EXTERNAL if phone else Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)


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
        global now, phone
        new = shape()
        if new == look.last:
            return
        (now, phone), look.last = new, new
        for on, name in ((now, "upright"), (phone, "phone")):
            (win.add_css_class if on else win.remove_css_class)(name)
        turned(now)
        for w in list(_all(win)):
            if isinstance(w, Columns):
                w.turn(now)
            elif isinstance(w, (SideList, Flow)):
                w.turn()
            elif getattr(w, "td_turn", None):
                w.td_turn(w)
    look.last = None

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
