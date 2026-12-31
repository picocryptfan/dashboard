"""The space bar on a radio's own page: it counts as a finger on the talk key only while nobody is typing, no keyboard lies on the screen and the switch is on.
Only on the invisible screen, with made-up keys: tests/offscreen.sh python3 tests/test_space_talks.py"""
import itertools
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, ".."), HERE]
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import cm_ownpage  # noqa: E402
import connectors  # noqa: E402
import ui  # noqa: E402
from finger import Finger, Keys, NotHere  # noqa: E402

Adw.init()
if not cm_ownpage.web():
    print("space talks: not tried, webkitgtk-6.0 isn't installed")
    sys.exit(0)
SPACE, LETTERS = 57, {"a": 30, "s": 31, "d": 32, "f": 33, "g": 34, "h": 35, " ": 57}
log, may, up = [], [True], [False]
real_up, cm_ownpage.keyboard_up = ui.keyboard_up, lambda: up[0]
radio = types.SimpleNamespace(status="running", out=[], found=connectors.Found(os.path.join(HERE, "pretend-radio")), page_over=lambda: None,
                              put=lambda m: log.append((m["down"], m["press"])) if "down" in m and "data" not in m else None)
app = types.SimpleNamespace(testing=True, conn=types.SimpleNamespace(presses=itertools.count(1)))
page, stack = cm_ownpage.OwnPage(app, radio, lambda: may[0]), Gtk.Stack()
stack.add_named(page, "page")
stack.add_named(Gtk.Label(label="another page"), "other")
win = Gtk.Window(child=stack)
win.maximize()
win.present()
try:
    finger, keys = Finger(), Keys()
except NotHere as e:
    print("space talks: not tried,", e)
    sys.exit(0)


def run(seconds):
    loop = GLib.MainLoop()
    GLib.timeout_add(int(seconds * 1000), loop.quit)
    loop.run()


def js(code):
    got = []
    page.view.evaluate_javascript(f"JSON.stringify({code})", -1, None, None, None, lambda v, res: got.append(json.loads(v.evaluate_javascript_finish(res).to_string())))
    for _ in range(100):
        if got:
            return got[0]
        run(0.05)
    raise AssertionError("the page doesn't answer: " + code)


def until(true, what):
    for _ in range(200):
        if true():
            return
        run(0.05)
    raise AssertionError((what, log, js("seen")))


def fresh():
    log.clear()
    js("(seen.length = 0, 1)")


def nothing(what, seconds=0.9, seen=()):
    """Held for a while, and let go: the radio's program hears nothing, and the page no more than it should."""
    fresh()
    keys.key(SPACE, True)
    run(seconds)
    keys.key(SPACE, False)
    run(0.3)
    assert not log and not page.down and js("seen") == list(seen), (what, log, js("seen"))


for _ in range(100):
    run(0.1)
    if page.view and js("document.readyState") == "complete" and js("!!document.body && document.body.children.length") and page.view.get_width() > 100:
        break
js("""(() => { window.seen = []; const box = document.createElement('div'); box.style = 'position:fixed;inset:0;background:#456;z-index:9';
 box.innerHTML = '<button id=send style="position:absolute;left:0;top:0;width:50%;height:50%">Send this message</button>' +
  '<input id=text style="position:absolute;left:50%;top:0;width:50%;height:50%">';
 document.body.append(box); document.getElementById('send').onclick = () => seen.push('click');
 for (const t of ['keydown', 'keyup']) addEventListener(t, e => { if (e.code === 'Space' && !e.repeat) seen.push(t + ' ' + (e.target.id || e.target.tagName)); }, true);
 window.takes = true; radioPage.ontalk = on => { seen.push(on ? 'talk' : 'quiet'); return takes; };
 return 1; })()""")
w, h = win.get_width(), win.get_height()
run(0.5)
finger.tap(w * 0.25, h * 0.75)                                  # beside both, so that the page has the keyboard
until(lambda: log and not log[-1][0], "a finger")
run(0.3)
assert js("document.documentElement.hasAttribute('data-ontalk')") and js("typeof spaceTalks") == "undefined", "our script and the page's are apart"

# held: a press of its own, said again and again; the page is called once, and sees no key
n = page.press
fresh()
keys.key(SPACE, True)
until(lambda: log, "the space bar")
run(1.5)
assert log[0] == (True, n + 1) and all(x == (True, n + 1) for x in log) and 3 <= len(log) <= 60 and js("seen") == ["talk"], (log, js("seen"))
keys.key(SPACE, False)
until(lambda: not log[-1][0], "let go")
run(0.4)
assert log.count((False, n + 1)) == 1 and log[-1] == (False, n + 1) and js("seen") == ["talk", "quiet"], (log, js("seen"))

nothing("a tap", 0.08)
may[0] = False
page.space_tell()                                               # done by the program whenever the page comes up
nothing("the switch is off: an ordinary key", seen=("keydown BODY", "keyup BODY"))
may[0], up[0] = True, True
page.space_tell()
nothing("a keyboard lies on the screen")
up[0] = False

# the keyboard comes up meanwhile
fresh()
keys.key(SPACE, True)
until(lambda: log, "the space bar again")
up[0] = True
until(lambda: not log[-1][0], "a keyboard came up")
run(0.6)
assert len([x for x in log if not x[0]]) == 1 and not log[-1][0], log
keys.key(SPACE, False)
up[0] = False
run(0.2)

# the button that was touched last isn't pressed by it
finger.tap(w * 0.25, h * 0.25)
until(lambda: js("seen").count("click"), "the button")
run(0.3)
fresh()
keys.key(SPACE, True)
until(lambda: log, "the space bar after a button")
keys.key(SPACE, False)
until(lambda: not log[-1][0], "let go after a button")
run(0.4)
assert js("seen") == ["talk", "quiet"], js("seen")

# a page that wants nothing of it, and one that says no
js("(window.kept = radioPage.ontalk, radioPage.ontalk = null, 1)")
nothing("a page without ontalk: an ordinary key", seen=("keydown send", "keyup send", "click"))
js("(radioPage.ontalk = kept, takes = false, 1)")
fresh()
keys.key(SPACE, True)
until(lambda: log and not log[-1][0], "the page said no")
run(0.6)
assert not page.down and len([x for x in log if not x[0]]) == 1 and js("seen") == ["talk", "quiet"], (log, js("seen"))
keys.key(SPACE, False)
run(0.2)
js("(takes = true, 1)")

# in a text box it is a space, also right after the tap into it, when the page has hardly noticed
sentence = "a sad flag has a fast gas dash"
sentence = "".join(c for c in sentence if c in LETTERS)
whole = []
for wait in (0.09, 0.09, 0.09, 0.3, 0.6, 1.2, 2.4):         # on a busy processor the page takes the tap itself later than the first keys: those are lost in every
    if wait > 0.3 and any(whole):                           # page, and only then are longer waits tried. None of them may talk
        break
    js("(document.activeElement.blur(), document.getElementById('text').value = '', 1)")
    finger.tap(w * 0.25, h * 0.75)
    run(0.4)
    fresh()
    finger.tap(w * 0.75, h * 0.25)
    run(wait)
    for c in " " + sentence:
        keys.key(LETTERS[c], True)
        run(0.012)
        keys.key(LETTERS[c], False)
        run(0.008)
    for _ in range(60):
        text = js("document.getElementById('text').value")
        if len(text) > len(sentence):
            break
        run(0.05)
    run(0.5)
    text = js("document.getElementById('text').value")
    whole.append(text == " " + sentence)
    assert (" " + sentence).endswith(text) and not [x for x in js("seen") if x in ("talk", "quiet")], (wait, text, js("seen"))
    assert len({x[1] for x in log}) == 1, ("only the finger that tapped", log)
assert any(whole), "nothing typed ever came whole"
nothing("held in the text box", seen=("keydown text", "keyup text"))
js("(document.activeElement.blur(), 1)")
finger.tap(w * 0.25, h * 0.75)
run(0.5)

# held, and the cursor goes into the text box; another page; a finger beside it
other = Gtk.Window(child=Gtk.Label(label="another window"))
for what, do, back in (("the text box", lambda: js("(document.getElementById('text').focus(), 1)"), lambda: js("(document.activeElement.blur(), 1)")),
                       ("another window", lambda: other.present(), lambda: (other.set_visible(False), win.present(), run(0.5), finger.tap(w * 0.25, h * 0.75))),
                       ("another page", lambda: stack.set_visible_child_name("other"), lambda: (stack.set_visible_child_name("page"), run(0.5), finger.tap(w * 0.25, h * 0.75)))):
    fresh()
    keys.key(SPACE, True)
    until(lambda: log, what)
    do()
    until(lambda: not log[-1][0], what)
    keys.key(SPACE, False)
    run(0.3)
    assert not log[-1][0] and len([x for x in log if not x[0]]) == 1, (what, log)
    back()
    run(0.6)
fresh()
finger.down(w * 0.25, h * 0.75)
until(lambda: log, "a finger first")
keys.key(SPACE, True)
run(0.6)
keys.key(SPACE, False)
run(0.4)
assert len({x[1] for x in log}) == 1 and all(x[0] for x in log) and page.down, ("the space bar beside a finger changes nothing", log)
finger.up()
until(lambda: not log[-1][0], "the finger is gone")

# the keyboard is pulled out while the space bar is held on it
fresh()
keys.key(SPACE, True)
until(lambda: log, "held on a keyboard that is pulled out")
keys.unplug()
until(lambda: not log[-1][0], "the keyboard is gone")
run(0.6)
assert not log[-1][0] and len([x for x in log if not x[0]]) == 1 and not page.down, log

# the keyboard on the screen, asked for real: KWin's own is away here, and TabKeys says it itself
own = tempfile.TemporaryDirectory()
os.environ["XDG_RUNTIME_DIR"], was = own.name, os.environ["XDG_RUNTIME_DIR"]
said = os.path.join(own.name, "tabkeys")
for text, is_up in ((f"{os.getpid()} up", True), (f"{os.getpid()} down", False)):
    with open(said, "w") as f:
        f.write(text)
    assert real_up() is is_up, text
os.environ["XDG_RUNTIME_DIR"] = was
print("space talks: all passed")
