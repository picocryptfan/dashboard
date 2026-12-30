"""snug.py: what fits is left alone, what doesn't is drawn smaller as a whole, and a tap still lands where it is seen (tests/offscreen.sh)."""
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from snug import LEAST, Snug  # noqa: E402

app = Gtk.Application(application_id="local.snugtest")
bad = []


def start(a):
    b = Gtk.Button(label="x", valign=Gtk.Align.END, halign=Gtk.Align.END)
    b.set_size_request(100, 50)
    page = Gtk.Box()
    page.append(b)
    b.set_hexpand(True)
    s = Snug(page)
    win = Gtk.Window(application=a, child=s, decorated=False, default_width=600, default_height=400)
    win.present()
    frames = [0]
    win.add_tick_callback(lambda *_: (frames.__setitem__(0, frames[0] + 1), win.queue_draw(), True)[-1])
    sizes = [((300, 300), 1.0), ((300, 460), 400 / 460), ((700, 300), 600 / 700), ((660, 500), 0.8), ((-1, -1), 1.0)]

    def step(i=0, since=0, tries=600):
        """After ten drawn frames it has to be right. Seconds say nothing: on a busy computer the invisible screen may draw none at all for three of them."""
        if i:
            want = sizes[i - 1][1]
            ok, r = b.compute_bounds(win)
            hit = win.pick(r.get_x() + r.get_width() / 2, r.get_y() + r.get_height() / 2, Gtk.PickFlags.DEFAULT)
            fits = r.get_x() + r.get_width() <= win.get_width() + 1 and r.get_y() + r.get_height() <= win.get_height() + 1
            if abs(s.scale - want) > 0.01 or not (fits and hit and (hit is b or hit.is_ancestor(b))) or (win.get_width(), win.get_height()) != (600, 400):
                if frames[0] < since + 10 and tries:
                    GLib.timeout_add(50, step, i, since, tries - 1)
                    return False
                bad.append((sizes[i - 1], s.scale, fits, hit, win.get_width(), win.get_height()))
        if i == len(sizes):
            a.quit()
            return False
        page.set_size_request(*sizes[i][0])
        GLib.timeout_add(100, step, i + 1, frames[0])
        return False
    GLib.timeout_add(600, step)


app.connect("activate", start)
app.run()
assert not bad, bad
assert LEAST > 0.6
print("snug: all passed", flush=True)
