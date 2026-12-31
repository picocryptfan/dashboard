"""The sheet over the waterfall: opened and closed by its key, by Close, and by a touch beside it that must not tune the radio.
Only on the invisible screen, with a made-up finger: tests/offscreen.sh python3 tests/test_sheet.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, ".."), HERE]
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from cm_sheet import WIDE, Sheet  # noqa: E402
from finger import Finger, NotHere  # noqa: E402

Adw.init()
tuned = []
under = Gtk.Box(hexpand=True, vexpand=True)
tap = Gtk.GestureClick()
tap.connect("released", lambda *_: tuned.append(1))
under.add_controller(tap)
sheet, key, other = Sheet(under), Gtk.Button(label="Settings"), Gtk.Button(label="Other")
one, two = Gtk.Label(label="one"), Gtk.Label(label="two")
key.connect("clicked", lambda b: sheet.show("Settings", one, b))
stack = Gtk.Stack(vexpand=True)
stack.add_named(sheet, "radio")
stack.add_named(Gtk.Label(label="another page"), "other")
page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
page.append(stack)
page.append(key)
win = Gtk.Window(child=page, decorated=False)          # the finger counts from the corner of the screen
win.maximize()
win.present()
try:
    finger = Finger()
except NotHere as e:
    print("sheet: not tried,", e)
    sys.exit(0)


def run(seconds):
    loop = GLib.MainLoop()
    GLib.timeout_add(int(seconds * 1000), loop.quit)
    loop.run()


def until(true, what):
    for _ in range(120):
        if true():
            return
        run(0.05)
    raise AssertionError(what)


until(lambda: sheet.get_width() > 800, "the window never came")
run(0.4)
w, h = sheet.get_width(), sheet.get_height()
low = h + key.get_height() / 2
finger.tap(w * 0.3, h * 0.5)
until(lambda: tuned, "the picture itself takes a touch")
run(0.6)

finger.tap(w * 0.5, low)                        # its key
until(lambda: sheet.open and sheet.slide.get_child_revealed(), "the key opens it")
assert key.has_css_class("main")
ok, r = sheet.slide.compute_bounds(sheet)
assert abs(r.size.width - WIDE) <= 2 and abs(r.origin.x + r.size.width - w) <= 1 and abs(r.size.height - h) <= 1, (r.origin.x, r.size.width, r.size.height, w, h)
run(0.6)
n = len(tuned)
finger.tap(w - WIDE / 2, h * 0.7)               # on the sheet itself, where nothing is
run(0.6)
assert sheet.open and len(tuned) == n, "a touch on the sheet reached the picture"
finger.tap(w * 0.3, h * 0.5)                    # beside it
until(lambda: not sheet.open, "a touch beside it closes it")
run(0.6)
assert len(tuned) == n, "that touch also tuned the radio"
assert not key.has_css_class("main") and not sheet.slide.get_visible(), "it is gone altogether"
finger.tap(w * 0.3, h * 0.5)
until(lambda: len(tuned) == n + 1, "the next touch is the picture's again")
run(0.6)

finger.tap(w * 0.5, low)
until(lambda: sheet.open, "open again")
run(0.6)
finger.tap(w * 0.5, low)
until(lambda: not sheet.open, "the same key closes it")
run(0.6)
finger.tap(w * 0.5, low)
until(lambda: sheet.open and sheet.slide.get_child_revealed(), "open a third time")
run(0.6)
finger.tap(w - 25, 25)
until(lambda: not sheet.open, "Close closes it")

sheet.show("Settings", one, key)
sheet.show("Other", two, other)
assert sheet.inside.get_first_child() is two and two.get_next_sibling() is None and not key.has_css_class("main") and other.has_css_class("main"), "never two at once"
stack.set_visible_child_name("other")           # another page
until(lambda: not sheet.open, "it doesn't wait open on a page that is left")
print("sheet: all passed")
