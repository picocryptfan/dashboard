#!/usr/bin/env python3
"""Columns that stand one below the other on an upright screen, what a phone does with rows and grids, and exactly as before when it is turned back.
Needs a screen: tests/offscreen.sh"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

import upright
from upright import Column, Columns


def order(box):
    return [c.get_name() for c in upright._children(box)]


def test(win):
    a, b, c = Column(300, Gtk.Label(label="a")), Gtk.Box(name="b"), Gtk.Box(name="c", width_request=40)
    a.set_name("a")
    row = Columns(a, b, c, spacing=32, homogeneous=True, order=(1, 0), heights={2: 200}, indent={1: 20})
    said, up = [], [False]
    upright.shape = lambda: (up[0], False)
    win.set_child(row)
    upright.follow(win, said.append)
    look = upright._guarded

    def sideways():
        assert row.get_orientation() == Gtk.Orientation.HORIZONTAL and row.get_spacing() == 32 and row.get_homogeneous()
        assert order(row) == ["a", "b", "c"] and a.inner.get_maximum_size() == 300 and a.inner.get_size_request()[0] == 300
        assert c.get_size_request() == (40, -1) and b.get_margin_start() == 0 and not win.has_css_class("upright")

    sideways()
    assert said == [False], said
    for _ in range(2):
        up[0] = True
        turn()
        assert row.get_orientation() == Gtk.Orientation.VERTICAL and row.get_spacing() == 18 and not row.get_homogeneous()
        assert order(row) == ["b", "a", "c"], order(row)
        assert a.inner.get_size_request()[0] == -1 and c.get_size_request() == (-1, 200) and b.get_margin_start() == 20 and win.has_css_class("upright")
        late = Columns(Gtk.Label(), Gtk.Label())            # a page that is only built now
        b.append(late)
        assert late.get_orientation() == Gtk.Orientation.VERTICAL
        b.remove(late)
        up[0] = False
        turn()
        sideways()
    assert said == [False, True, False, True, False], said
    assert look


def test_phone(win):
    """What a phone does with rows, grids, keys and widths, and that all of it goes back."""
    def key(name, wide=90):
        return Gtk.Button(name=name, width_request=wide)
    is_phone = [False]
    upright.shape = lambda: (is_phone[0], is_phone[0])
    pair = Columns(key("p"), key("q"), spacing=20, phone_only=True, narrow=5)
    gap = Gtk.Box(name="gap", hexpand=True)
    flow = upright.Flow(key("a", 200), gap, key("b", 200), key("c", 200), spacing=8)
    side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True)
    for n in range(9):
        side.append(key(str(n)))
    pushed = upright.SideList(side)
    grid = Gtk.Grid()
    for i in range(6):
        grid.attach(key(f"g{i}"), i % 3, i // 3, 1, 1)
    upright.regrid(grid, 3, 2)
    many = Adw.ToggleGroup()
    for n in range(6):
        many.add(Adw.Toggle(name=str(n), label="A long name"))
    rowed = upright.SideList(many)
    word, two_lines = upright.soft(Gtk.Label(label="Two words")), upright.soft(Gtk.Label(label="Two lines, always"))
    two_lines.set_wrap(True)
    sized, gone, only = upright.widths(Gtk.Box(), 420, -1), upright.not_on_phones(Gtk.Box()), upright.not_on_tablets(Gtk.Box())
    one, two = Gtk.Box(name="one"), Gtk.Box(name="two")
    mover = upright.moves(Gtk.Box(name="mover"), one, two, ((400, -1), (-1, 340)))
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for w in (pair, flow, pushed, rowed, grid, two_lines, word, sized, gone, only, one, two):
        page.append(w)
    win.set_child(page)
    said = []
    upright.follow(win, said.append)

    def tablet():
        assert pair.get_orientation() == Gtk.Orientation.HORIZONTAL and pair.get_spacing() == 20
        assert order(flow) == ["a", "gap", "b", "c"] and flow.measure(Gtk.Orientation.HORIZONTAL, -1)[0] == 624
        assert side.get_orientation() == Gtk.Orientation.VERTICAL and side.get_homogeneous() and pushed.get_policy()[0] == Gtk.PolicyType.NEVER
        assert [grid.get_child_at(x, y).get_name() for y in (0, 1) for x in (0, 1, 2)] == [f"g{i}" for i in range(6)]
        (a, b), (c, d) = rowed.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], many.measure(Gtk.Orientation.HORIZONTAL, -1)[:2]
        assert a == c and b == d and a < b, ("on a tablet it asks for as much as the keys alone", a, b, c, d)
        assert two_lines.get_wrap() and not word.get_wrap() and sized.get_size_request()[0] == 420 and gone.get_visible() and not only.get_visible()
        assert mover.get_parent() is one and mover.get_size_request() == (400, -1)
    tablet()
    for _ in range(2):
        is_phone[0] = True
        turn()
        assert pair.get_orientation() == Gtk.Orientation.VERTICAL and pair.get_spacing() == 5
        assert flow.measure(Gtk.Orientation.HORIZONTAL, -1)[0] == 200 and not gap.get_parent(), "a row that is wider than a phone"
        assert side.get_orientation() == Gtk.Orientation.HORIZONTAL and pushed.measure(Gtk.Orientation.HORIZONTAL, -1)[0] < 90
        assert [grid.get_child_at(x, y).get_name() for y in (0, 1, 2) for x in (0, 1)] == [f"g{i}" for i in range(6)]
        assert word.get_wrap() and sized.get_size_request()[0] == -1 and not gone.get_visible() and only.get_visible()
        assert mover.get_parent() is two and mover.get_size_request() == (-1, 340)
        is_phone[0] = False
        turn()
        tablet()


def until(true, then, said, tries=80):
    """Goes on as soon as it is true; on a busy device that takes longer. After eight seconds it isn't going to be."""
    if true():
        then()
    elif tries:
        GLib.timeout_add(100, lambda: until(true, then, said, tries - 1) and False)
    else:
        print("not true after 8 s:", said(), flush=True)
        Gtk.Window.get_toplevels()[0].get_application().quit()


def test_see(win, done):
    """A tap whose answer stands further down: a phone pushes the page up to it, and only then."""
    def at(y, high):
        w = Gtk.Box(height_request=high)
        page.append(w)
        return w
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    first, last = at(0, 300), at(300, 2000)
    scroll = Gtk.ScrolledWindow(child=page)
    win.set_child(scroll)
    a = scroll.get_vadjustment()

    def step(is_phone, w, want, then):
        def go():
            upright.phone = is_phone
            upright.see(w)
            GLib.timeout_add(250, lambda: until(lambda: abs(a.get_value() - want) < 1, then, lambda: (is_phone, a.get_value(), want)) and False)
            return False
        GLib.timeout_add(200, go)
    inner = Gtk.Box(height_request=40, margin_top=900)
    last.append(inner)
    inner.set_valign(Gtk.Align.START)

    def chosen():
        """A row of keys to be pushed sideways shows the chosen one, whoever chose it."""
        upright.phone = True
        keys = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for n in range(30):
            keys.append(Gtk.ToggleButton(label=f"Key {n}", width_request=100))
        group = Adw.ToggleGroup()
        for n in range(30):
            group.add(Adw.Toggle(name=str(n), label=f"Toggle {n}"))
        row, other = upright.SideList(keys), upright.SideList(group)
        both = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        both.append(row)
        both.append(other)
        win.set_child(both)
        sides = [r.get_hadjustment() for r in (row, other)]
        GLib.timeout_add(200, lambda: (keys.get_last_child().set_active(True), group.set_active_name("29")) and False)
        until(lambda: all(a.get_upper() > a.get_page_size() + 200 and a.get_value() > a.get_upper() - a.get_page_size() - 60 for a in sides), early,
              lambda: [(a.get_value(), a.get_upper(), a.get_page_size()) for a in sides])

    def early():
        """The first look comes before the row has its width, as on a busy device."""
        keys = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for n in range(30):
            keys.append(Gtk.ToggleButton(label=f"Key {n}", width_request=100, active=n == 29))
        row = upright.SideList(keys)
        looks, real = [], row.to_chosen

        def first():
            """It finds the key where it will be, but can't move there yet."""
            looks.append(1)
            if len(looks) > 1:
                return real()
            a, to = row.get_hadjustment(), Gtk.Adjustment.set_value
            Gtk.Adjustment.set_value = lambda *_: None
            try:
                real()
            finally:
                Gtk.Adjustment.set_value = to
            assert not row.placed
            a.set_page_size(a.get_page_size() - 1)              # the width comes: "changed"
            return False
        row.to_chosen = first
        win.set_child(row)
        a = row.get_hadjustment()
        until(lambda: len(looks) > 1 and a.get_value() > a.get_upper() - a.get_page_size() - 60, end, lambda: (looks, a.get_value(), a.get_upper()))

    def end():
        upright.phone = False
        done()
    step(False, inner, 0, lambda: step(True, first, 0, lambda: step(True, inner, 1192, chosen)))


def turn():
    """As when the screen says it has another shape."""
    m = next(iter(Gtk.Window.get_toplevels()[0].get_display().get_monitors()))
    m.notify("geometry")


def main():
    app = Adw.Application(application_id="ca.test.upright")
    result = []

    def start(app):
        win = Gtk.ApplicationWindow(application=app)
        win.present()

        def go():
            try:
                test_phone(win)
                test(win)
                test_see(win, lambda: (result.append("ok"), app.quit()))
            except BaseException:
                app.quit()
                raise
        GLib.timeout_add(300, go)
    app.connect("activate", start)
    app.run([])
    assert result == ["ok"]
    print("upright and phone: below each other, and back as they were")


main()
