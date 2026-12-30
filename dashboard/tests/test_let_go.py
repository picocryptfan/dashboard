"""Holding to talk ends with the finger, and also when the window, the page or the drawing goes: with made-up radios, nothing is sent."""
import itertools
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import cm_connect  # noqa: E402
import cm_ownpage  # noqa: E402
import page_sdr  # noqa: E402

Adw.init()


def run(seconds=0.3):
    loop = GLib.MainLoop()
    GLib.timeout_add(int(seconds * 1000), loop.quit)
    loop.run()


log, numbers = [], itertools.count(1)
radio = types.SimpleNamespace(status="running", out=[], sending=False, state={}, only_listen=False, can=(), found=types.SimpleNamespace(key="made-up", name="Made up"),
                              put=lambda m: log.append(("down", m["down"]) if "down" in m else ("shown", m.get("shown"))),
                              still=lambda n: log.append(("still", n)) or True, release=lambda n: log.append(("release", n)))
app = types.SimpleNamespace(testing=True, conn=types.SimpleNamespace(presses=numbers, hold=lambda r, said: next(numbers)))
cm_connect.HoldKey.show_state = lambda self: None               # what it looks like isn't asked here
cm_connect.HoldKey.say = lambda self, text: None
cm_ownpage.OwnPage.open = lambda self: None                     # no web view
key, page = cm_connect.HoldKey(app, radio), cm_ownpage.OwnPage(app, radio)
stack = Gtk.Stack()
stack.add_named(key, "key")
stack.add_named(page, "page")
win = Gtk.Window(child=stack, default_width=400, default_height=300)
win.present()
run()
active = []
Gtk.Window.is_active = lambda self: bool(active)                # what the compositor says is made up too


def turn(on):
    active[:] = [1] if on else []
    win.notify("is-active")


turn(True)
# our own key
key.down()
run(0.7)
assert ("still", key.press) in log and not any(x[0] == "release" for x in log), log
turn(True)                                                      # it stays the window in use: nothing ends
assert key.press is not None
n = key.press
turn(False)
assert key.press is None and log[-1] == ("release", n), log
had = len(log)
key.up()                                                        # the finger is lifted later: nothing twice
run(0.5)
assert len(log) == had, log[had:]
turn(True)
key.down()                                                      # and a new touch works
assert key.press is not None
stack.set_visible_child_name("page")
run()
assert key.press is None and log[-1][0] != "still", log[-3:]

# the radio's own page
log.clear()
page.finger(True)
run(0.7)
assert log.count(("down", True)) >= 2 and ("down", False) not in log, log
turn(False)
assert log[-1] == ("down", False) and not page.down
had = len(log)
page.finger(False)
run(0.5)
assert len(log) == had, log[had:]
turn(True)
page.finger(True)
stack.set_visible_child_name("key")
run()
assert log[-2:] == [("down", False), ("shown", False)], log[-3:]
turn(False)                                                     # a page that isn't shown has nothing to say
assert log[-1] == ("shown", False)


# the key of the Transmit page: this one would be the HackRF
class Made(page_sdr.SdrPage):
    def __init__(self):
        self.tx = self.ptt_timer = None
        self.ptt_on, self.log = False, []

    def tx_async(self, _fn, _label):
        self.tx = "made up"
        self.log.append("on")

    def tx_stop(self):
        self.tx = None
        self.log.append("off")


made = Made()
made.ptt_btn = made.ptt_key()
stack.add_named(made.ptt_btn, "ptt")
stack.set_visible_child_name("ptt")
turn(True)
run()
touch = types.SimpleNamespace(set_state=lambda s: None)
hold = page_sdr.PTT_HOLD_MS / 1000 + 0.2
made.on_ptt_down(touch)
run(hold)
assert made.log == ["on"]
turn(False)
assert made.log == ["on", "off"]
made.on_ptt_up()                                                # the finger is lifted later: nothing twice
assert made.log == ["on", "off"]
turn(True)
made.on_ptt_down(touch)
run(hold)
stack.set_visible_child_name("key")
run()
assert made.log == ["on", "off"] * 2
stack.set_visible_child_name("ptt")
run()
made.on_ptt_down(touch)
turn(False)                                                     # before it was on the air
run(hold)
assert made.log == ["on", "off"] * 2 and not made.ptt_timer
print("let go tests: all passed")
