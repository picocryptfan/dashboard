#!/usr/bin/env python3
"""Columns that stand one below the other on an upright screen, and exactly as before when it is turned back. Needs a screen: tests/offscreen.sh"""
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
    upright.screen_is_upright = lambda: up[0]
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
                test(win)
                result.append("ok")
            finally:
                app.quit()
        GLib.timeout_add(300, go)
    app.connect("activate", start)
    app.run([])
    assert result == ["ok"]
    print("upright: columns below each other, and back as they were")


main()
