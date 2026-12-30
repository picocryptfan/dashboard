"""A real finger on the key of a radio's own page, in a real web view: the radio's program must hear of it as long as it stays, and at once when it goes.
Only on the invisible screen: tests/offscreen.sh python3 tests/test_held_in_page.py"""
import itertools
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, ".."), HERE]
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import cm_ownpage  # noqa: E402
import connectors  # noqa: E402
from finger import Finger, NotHere  # noqa: E402

Adw.init()
if not cm_ownpage.web():
    print("held in page: not tried, webkitgtk-6.0 isn't installed")
    sys.exit(0)


def run(seconds):
    loop = GLib.MainLoop()
    GLib.timeout_add(int(seconds * 1000), loop.quit)
    loop.run()


log, over = [], []
radio = types.SimpleNamespace(status="running", out=[], found=connectors.Found(os.path.join(HERE, "pretend-radio")),
                              put=lambda m: log.append(m["down"]) if "down" in m and "data" not in m else None, page_over=lambda: over.append(1))
assert not radio.found.wrong and radio.found.page
app = types.SimpleNamespace(testing=True, conn=types.SimpleNamespace(presses=itertools.count(1)))
page, stack, win = cm_ownpage.OwnPage(app, radio), Gtk.Stack(), None
stack.add_named(page, "page")
stack.add_named(Gtk.Label(label="another page"), "other")
win = Gtk.Window(child=stack)
win.maximize()
win.present()
try:
    finger = Finger()
except NotHere as e:
    print("held in page: not tried,", e)
    sys.exit(0)


def js(code):
    got = []

    def done(v, res):
        got.append(json.loads(v.evaluate_javascript_finish(res).to_string()))
    page.view.evaluate_javascript(f"JSON.stringify({code})", -1, None, None, None, done)
    for _ in range(100):
        if got:
            return got[0]
        run(0.05)
    raise AssertionError("the page doesn't answer: " + code)


for _ in range(100):
    run(0.1)
    if page.view and js("document.readyState") == "complete" and js("!!document.body && document.body.children.length") and page.view.get_width() > 100:
        break
js("""(() => { window.seen = []; const k = document.createElement('div'); k.id = 'held'; k.style = 'position:fixed;inset:0;background:#456;touch-action:none;z-index:9';
 k.onpointerdown = e => { k.setPointerCapture(e.pointerId); seen.push('down'); }; k.onpointerup = () => seen.push('up'); k.onpointercancel = () => seen.push('cancel');
 document.body.append(k); return 1; })()""")
run(0.5)
x, y = win.get_width() / 2, win.get_height() / 2


def until(true, seconds=10):
    """On a busy computer it takes longer; how fast it is isn't asked here."""
    for _ in range(seconds * 20):
        if true():
            return
        run(0.05)


def held(what):
    log.clear()
    js("(seen.length = 0, 1)")
    finger.down(x, y)
    until(lambda: log and js("seen.length"))
    run(1.5)
    assert all(log) and 3 <= len(log) <= 60, (what, "the finger is there, but the radio's program heard", log)
    assert page.down and js("seen") == ["down"], (what, js("seen"))


held("a finger")
n = page.press
finger.move(x + 40, y + 20)                                     # it may move on the key
run(0.5)
assert all(log), log
finger.up()
until(lambda: not log[-1] and len(js("seen")) > 1)
assert log[-1] is False and log.count(False) == 1 and not page.down and js("seen")[:2] == ["down", "up"], (log, js("seen"))      # what follows is the web view's own idea of a mouse
had = len(log)
run(0.6)
assert len(log) == had, "something was said after the lift"
held("the next touch")
assert page.press == n + 1
stack.set_visible_child_name("other")                           # another page while the finger stays
until(lambda: not log[-1])
assert log[-1] is False and log.count(False) == 1, log
finger.up()
run(0.3)
stack.set_visible_child_name("page")
run(0.6)
log.clear()
finger.down(x, y)
until(lambda: log)
run(0.4)
assert all(log), log
print("back on the page, the page itself saw:", js("seen"))
finger.up()
until(lambda: not log[-1])
assert log[-1] is False
over.clear()
js("(location.hash = '#elsewhere', 1)")
run(0.6)
assert not over, "a step inside the page is no new page"
page.view.reload()
until(lambda: over)
run(0.3)
assert len(over) == 1, "the page is loaded anew: a sending started here must end"
page.view.terminate_web_process()
until(lambda: page.view is None)
assert len(over) == 2 and page.view is None, "the page died"
print("held in page tests: all passed")
