"""When the dashboard doesn't start: a small screen of its own that puts the version before back with one tap.

It needs nothing of the dashboard, only Python and GTK, so it also comes up when one of the other files is broken. gridsquare.py calls
begin() before it loads anything else. A start counts as failed when it breaks, or when it doesn't last 20 seconds and wasn't ended in an
orderly way (a freeze, a crash of the graphics). After two of those in a row, or one that broke, this screen comes instead.
"""
import glob
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BEFORE = os.path.expanduser("~/.local/share/gridsquare-before")
NOTE = os.path.expanduser("~/.cache/gridsquare/layout-start.json")
PAGE = "github.com/picocryptfan/dashboard/releases"
LASTS = 20                      # seconds: a start that lasted this long was a good one
testing = bool(os.environ.get("TD_TOUR"))
loading = False                 # until all files of the dashboard are loaded
was = 0                         # what stood in the note before this start


# ---------------------------------------------------------------------- counting
def this_version():
    """Changes with every update, so a new version is tried in the usual way again."""
    return round(max(os.path.getmtime(f) for f in glob.glob(f"{HERE}/*.py")), 3)


def note():
    try:
        with open(NOTE, encoding="utf8") as f:
            n = json.load(f)
        return n if isinstance(n, dict) and n.get("version") == this_version() and isinstance(n.get("times"), int) else {}
    except (OSError, ValueError):
        return {}


def tries(times=None, why=""):
    """How often the dashboard was started without lasting. With a number: notes it."""
    if times is None:
        return note().get("times", 0)
    if testing:
        return times
    try:
        os.makedirs(os.path.dirname(NOTE), exist_ok=True)
        with open(NOTE + ".part", "w", encoding="utf8") as f:
            json.dump({"times": times, "version": this_version(), "why": why}, f)
        os.replace(NOTE + ".part", NOTE)
    except OSError:
        pass                    # a full disk must not keep the dashboard from starting
    return times


def begin():
    """The first thing of a start. Shows the screen below instead when the last starts didn't last."""
    global loading, was
    if testing:
        return
    was = tries()
    if was >= 2:
        sys.exit(show())
    tries(was + 1)
    loading, sys.excepthook = True, broke


def loaded():
    global loading
    if loading:
        loading, sys.excepthook = False, sys.__excepthook__


def broke(kind, what, where):
    """An error while the files were still being loaded: nothing of the dashboard is there that could show it."""
    sys.__excepthook__(kind, what, where)
    if loading and issubclass(kind, Exception):
        failed(kind, what)


def failed(kind, what):
    """Notes why, and starts again: the screen below comes then."""
    tries(2, f"{kind.__name__}: {what}"[:200])
    sys.stdout.flush()
    sys.stderr.flush()
    again()


def ended(second=False):
    """Closed in an orderly way: that was no failed start. second: it only brought the dashboard to the front that was running already."""
    if not testing:
        tries(was if second else 0)


def again():
    os.execv(sys.executable, [sys.executable, f"{HERE}/gridsquare.py"])


# ---------------------------------------------------------------------- the version before
def kept(before=None):
    """Whether there is a way back."""
    return os.path.isfile(f"{before or BEFORE}/gridsquare.py")


def name_of(folder):
    try:
        with open(f"{folder}/VERSION", encoding="utf8") as f:
            return f.read().strip()[:40]
    except (OSError, ValueError):
        return ""


def back(here=HERE, before=None):
    """The version before is put in place again. What only the newer one had goes."""
    before = before or BEFORE
    if not kept(before):
        raise ValueError("no earlier version is kept")
    for path, _dirs, files in os.walk(here):
        for f in files:
            if not os.path.exists(os.path.join(before, os.path.relpath(os.path.join(path, f), here))) and f.endswith((".py", ".css", ".pyc")):
                os.remove(os.path.join(path, f))
    shutil.copytree(before, here, dirs_exist_ok=True, symlinks=True)


# ---------------------------------------------------------------------- the screen
CSS = """
window.rescue { background: #10181b; color: #eef3f3; font-family: "Barlow Semi Condensed", "Barlow", sans-serif; }
.rescue .title { font-size: 30px; font-weight: 700; }
.rescue .text { font-size: 19px; }
.rescue .small { font-size: 15px; color: #a9b6b8; }
.rescue button { min-height: 60px; font-size: 20px; font-weight: 600; border-radius: 2px; background: #1c282c; color: #eef3f3; border: 1px solid #5d6d71; box-shadow: none; text-shadow: none; }
.rescue button.first { background: #eef3f3; color: #10181b; border-color: #eef3f3; }
.rescue button:active { background: #5d6d71; }
"""


def watching():
    """The anchor watch is a program of its own."""
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "anchor-watch"], timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def words():
    """What the screen says: (title, [texts], [(key, what it does)], small print)."""
    version = name_of(BEFORE)
    there = kept() and (not version or version != name_of(HERE))          # after going back, the version before is this one
    texts = ["It stopped while starting. Your marks, routes, logbook and settings are still on this device."]
    if watching():
        texts.append("The anchor watch goes on by itself.")
    if there:
        keys = [(f"Go back to {version}" if version else "Go back to the version before", "back"), ("Try again", "again")]
        texts.append("The version before is still here. It comes back with one tap.")
    else:
        keys = [("Try again", "again")]
        texts.append(f"No earlier version is kept on this device. All versions are at {PAGE}.")
    why = str(note().get("why") or "")
    return "Dashboard didn't start", texts, keys, f"What stopped it: {why}" if why else ""


def do(what):
    if what == "back":
        back()
    tries(0)
    again()


def show(then=None):
    """The screen, until a key is pressed or it is closed. then(window): for tests."""
    import ctypes

    import gi
    gi.require_version("Gtk", "4.0")
    try:                                    # the dashboard's own font; any other does as well
        ctypes.CDLL("libfontconfig.so.1").FcConfigAppFontAddDir(None, os.path.join(HERE, "fonts").encode())
    except OSError:
        pass
    from gi.repository import Gdk, Gio, Gtk

    def label(text, cls):
        return Gtk.Label(label=text, css_classes=[cls], wrap=True, wrap_mode=2, xalign=0, width_chars=1, hexpand=True)

    def up(app):
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        title, texts, keys, small = words()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, margin_top=20, margin_bottom=20, margin_start=20, margin_end=20)
        box.append(label(title, "title"))
        for t in texts:
            box.append(label(t, "text"))
        wrong = label("", "text")
        wrong.set_visible(False)

        def tapped(_b, what):
            try:
                do(what)
            except Exception as e:          # said here: there is nowhere else to say it
                wrong.set_label(f"That didn't work: {e}")
                wrong.set_visible(True)
        for i, (word, what) in enumerate(keys):
            b = Gtk.Button(label=word, css_classes=["first"] if i == 0 else [])
            b.get_child().set_wrap(True)
            b.get_child().set_justify(Gtk.Justification.CENTER)
            b.connect("clicked", tapped, what)
            box.append(b)
        box.append(wrong)
        if small:
            box.append(label(small, "small"))
        room = Gdk.Display.get_default().get_monitors()[0].get_geometry().width
        box.set_size_request(max(280, min(600, room - 40)), -1)
        win = Gtk.ApplicationWindow(application=app, title="Dashboard", child=box, default_width=1280, default_height=744, css_classes=["rescue"])
        win.maximize()
        win.present()
        if then:
            then(win)
    app = Gtk.Application(application_id="local.gridsquare.test" if testing or then else "local.gridsquare", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", up)
    return app.run([])


if __name__ == "__main__":
    sys.exit(show())
