"""Files in and out of a radio's own page, in a real web view: what the page hands out is saved where a person says, what a person picks can be read by the page,
and the internet stays closed. Needs a screen: tests/offscreen.sh python3 tests/test_ownpage_files.py"""
import itertools
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402
import cm_ownpage as o  # noqa: E402

SIZE = 3_000_000            # as large as a firmware file
PAGE = """<!doctype html><title>t</title><input type=file id=f><script>
const say = d => radioPage.send(d), f = document.getElementById('f');
f.onchange = async () => { try { const u = new Uint8Array(await f.files[0].arrayBuffer()); say({read: u.length, right: u.every((x, i) => x === i %% 251)}) } catch (e) { say({read: String(e)}) } };
function save() { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([Uint8Array.from({length: %d}, (_, i) => i %% 251)])); a.download = 'backup.bin'; document.body.append(a); a.click() }
say({files: radioPage.files});
fetch('https://example.org/').then(() => say({net: 'open'}), () => say({net: 'closed'}));
</script>""" % SIZE

if not o.web():
    print("not tried: webkitgtk-6.0 isn't installed")
    sys.exit()
top = tempfile.TemporaryDirectory()
os.makedirs(top.name + "/page")
with open(top.name + "/page/p.html", "w") as f:
    f.write(PAGE)
OUT, got, names = top.name + "/got.bin", {}, []


class Window:
    """Instead of the file window: a person who takes this file at once."""
    def __init__(self, title, initial_name=None):
        names.append(initial_name)

    def save(self, _win, _stop, then):
        then(self, None)

    open = save

    def save_finish(self, _res):
        return Gio.File.new_for_path(OUT)

    open_finish = save_finish


def go(app):
    app.win, app.testing, app.conn = Gtk.ApplicationWindow(application=app, default_width=1280, default_height=568), True, types.SimpleNamespace(presses=itertools.count(1))
    found = types.SimpleNamespace(page={"name": "p", "file": "page/p.html"}, folder=top.name, internet=[], key="pf")
    page = o.OwnPage(app, types.SimpleNamespace(found=found, status="running", out=[], put=lambda m: got.update(m["data"]) if isinstance(m.get("data"), dict) else None, page_over=lambda: None))
    o.Gtk = types.SimpleNamespace(**{k: getattr(Gtk, k) for k in ("Box", "Settings", "EventControllerLegacy", "EventControllerKey", "EventControllerFocus", "PropagationPhase")}, FileDialog=Window)
    app.win.set_child(page)
    app.win.present()
    began, step = GLib.get_monotonic_time(), [0]

    def look():
        if step[0] == 0 and "net" in got:
            step[0] = 1
            page.run("save()")
        elif step[0] == 1 and os.path.exists(OUT) and os.path.getsize(OUT) == SIZE:
            step[0] = 2
            page.run("f.click()")
        if "read" in got or GLib.get_monotonic_time() - began > 25e6:
            app.quit()
            return False
        return True
    GLib.timeout_add(200, look)


app = Adw.Application(application_id="org.example.ownpage.test", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", go)
app.run([])
assert got.get("net") == "closed" and got.get("files") is True, got
assert names[:1] == ["backup.bin"] and os.path.getsize(OUT) == SIZE, ("not saved", names)
assert got.get("read") == SIZE and got["right"], got
print("files in and out of a radio's page: all passed")
