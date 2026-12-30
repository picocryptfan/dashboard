"""When the dashboard doesn't start: counted right, and the screen with the way back comes up, whatever is broken."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.pop("TD_TOUR", None)
sys.path.insert(0, HERE)
import rescue  # noqa: E402

top = tempfile.mkdtemp()
rescue.NOTE, rescue.BEFORE = f"{top}/cache/note.json", f"{top}/before"
ran = []
rescue.again = lambda: ran.append("again")

# counted: two starts that didn't last, then the screen
rescue.show = lambda: 7
for n in (1, 2):
    rescue.begin()
    assert rescue.tries() == n and sys.excepthook is rescue.broke
    rescue.loaded()
    assert sys.excepthook is sys.__excepthook__
try:
    rescue.begin()
    raise AssertionError("the third start must bring the screen")
except SystemExit as e:
    assert e.code == 7
# one that lasted, or was closed in an orderly way, counts for nothing
rescue.ended()
assert rescue.tries() == 0
# the icon tapped again while the dashboard runs is no failed start, however often
for _ in range(5):
    rescue.begin()
    rescue.loaded()
    rescue.ended(second=True)
assert rescue.tries() == 0
# after an update it is tried in the usual way again; a note that can't be read doesn't matter
for bad in ('{"times": 2, "version": 1}', "[]", "", '{"times": "x"}', "\x00"):
    with open(rescue.NOTE, "w") as f:
        f.write(bad)
    assert rescue.tries() == 0, bad
# an error while the files are loaded: noted, and straight to the screen
rescue.begin()
keep, sys.__excepthook__ = sys.__excepthook__, lambda *a: None
try:
    1 / 0
except ZeroDivisionError as e:
    sys.excepthook(type(e), e, None)
    assert ran == ["again"] and rescue.tries() == 2 and rescue.note()["why"].startswith("ZeroDivisionError")
    rescue.loaded()
    rescue.broke(type(e), e, None)
    assert ran == ["again"], "once everything is loaded an error is no reason to start again"
sys.__excepthook__ = sys.excepthook = keep             # or a test that fails says nothing

# what it says, with and without a way back
rescue.watching = lambda: False
title, texts, keys, small = rescue.words()
assert [k for _w, k in keys] == ["again"] and "No earlier version" in texts[-1] and "ZeroDivisionError" in small
os.makedirs(rescue.BEFORE)
open(rescue.BEFORE + "/gridsquare.py", "w").close()
assert rescue.words()[2][0] == ("Go back to the version before", "back"), "a copy looked after by hand has no number"
with open(rescue.BEFORE + "/VERSION", "w") as f:
    f.write("0.1.0-beta.3\n")
assert rescue.words()[2] == [("Go back to 0.1.0-beta.3", "back"), ("Try again", "again")]
named, rescue.name_of = rescue.name_of, lambda folder: "0.1.0-beta.3"
assert [k for _w, k in rescue.words()[2]] == ["again"], "no way back to the version that is broken itself"
rescue.name_of = named

# the real thing: a copy of the program with something broken in it, started as from its icon
def start(broken, version=None):
    """What the program says when it is started with one file broken. Ends at the screen, which only prints here."""
    d = tempfile.mkdtemp(dir=top)
    app, home = f"{d}/app", f"{d}/home"
    os.makedirs(app)
    for f in os.listdir(HERE):
        if f.endswith((".py", ".css", ".json", ".csv")) and os.path.isfile(f"{HERE}/{f}"):
            os.symlink(f"{HERE}/{f}", f"{app}/{f}")
    for f, text in broken.items():
        if os.path.lexists(f"{app}/{f}"):
            os.remove(f"{app}/{f}")
        with open(f"{app}/{f}", "w") as g:
            g.write(text)
    for f in ("gridsquare.py", "rescue.py"):            # real files: a program finds its folder by where it lies
        os.path.islink(f"{app}/{f}") and os.remove(f"{app}/{f}")
        if not os.path.exists(f"{app}/{f}"):
            shutil.copy(f"{HERE}/{f}", app)
    with open(f"{app}/rescue.py", "a") as g:
        g.write("\n\ndef show(then=None):\n    print('SCREEN', words())\n    return 0\n")
    env = {**os.environ, "HOME": home, "XDG_CACHE_HOME": f"{home}/.cache", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("TD_TOUR", None)
    return subprocess.run([sys.executable, f"{app}/gridsquare.py"], env=env, capture_output=True, text=True, timeout=60)


for broken in ({"page_map.py": "def broken(:\n"}, {"cm_shell.py": "import nothing_like_this\n"}, {"store.py": "1 / 0\n"}):
    r = start(broken)
    assert r.returncode == 0 and r.stdout.count("SCREEN") == 1, (broken, r.stdout[-300:], r.stderr[-600:])
    assert re.search(r"What stopped it: (SyntaxError|ModuleNotFoundError|ZeroDivisionError)", r.stdout), r.stdout

# and with a screen: it fits, also on a narrow one, and the keys can be hit
if os.environ.get("WAYLAND_DISPLAY"):
    code = f'''
import sys, json
sys.path.insert(0, {HERE!r})
import rescue
from gi.repository import GLib, Gtk
rescue.NOTE, rescue.BEFORE = {rescue.NOTE!r}, {rescue.BEFORE!r}
done = []
rescue.do = lambda what: done.append(what)
def then(win):
    def look():
        found, todo = [], [win]
        while todo:
            w = todo.pop()
            if isinstance(w, Gtk.Button): found.append(w)
            c = w.get_first_child()
            while c: todo.append(c); c = c.get_next_sibling()
        for b in found: b.emit("clicked")
        need = [win.get_child().measure(o, -1)[0] for o in (Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL)]
        print(json.dumps({{"need": need, "has": [win.get_width(), win.get_height()], "keys": [[b.get_label(), b.get_height()] for b in found], "done": sorted(done)}}))
        win.get_application().quit()
    GLib.timeout_add(700, look)
rescue.show(then)
'''
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=40)
    got = json.loads(r.stdout.strip().split("\n")[-1])
    assert all(n <= h for n, h in zip(got["need"], got["has"])), got
    assert got["done"] == ["again", "back"] and all(h >= 56 for _t, h in got["keys"]), got
    print(got)
    # a second tap on the icon only wakes the first program: its own never opens a window, and that is how the last lines of gridsquare.py know it
    code = f"""
import sys
sys.path.insert(0, {HERE!r})
import gridsquare
app = gridsquare.program()
print("WINDOW", hasattr(app, "win"))
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env={**os.environ, "TD_TOUR": top})
    assert "WINDOW False" in r.stdout, (r.stdout, r.stderr[-600:])
    with open(f"{HERE}/gridsquare.py") as f:
        assert 'rescue.ended(second=not hasattr(app, "win"))' in f.read()
shutil.rmtree(top)
print("rescue: all right")
