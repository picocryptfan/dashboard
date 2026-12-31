"""Shared look & widgets for the Dashboard (GTK4 + libadwaita, dark, touch-first)."""
import functools
import glob
import os
import shutil
import subprocess
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

import look  # noqa: E402
import upright  # noqa: E402
from icons import sym  # noqa: E402

HOME = os.path.expanduser("~")


def esc(s):
    return GLib.markup_escape_text(str(s if s is not None else ""))


def L(text="", cls=None, xalign=0, wrap=True, markup=False, **kw):
    lb = Gtk.Label(xalign=xalign, wrap=wrap, **kw)
    if cls:
        for c in (cls if isinstance(cls, (list, tuple)) else cls.split()):
            lb.add_css_class(c)
    if markup:
        lb.set_markup(text)
    else:
        lb.set_text(text)
    return lb


def box(vertical=False, spacing=8, *children, cls=None, **kw):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                spacing=spacing, **kw)
    if cls:
        for c in cls.split():
            b.add_css_class(c)
    for c in children:
        if c is not None:
            b.append(c)
    return b


def vbox(*children, spacing=8, **kw):
    return box(True, spacing, *children, **kw)


def hbox(*children, spacing=8, **kw):
    return box(False, spacing, *children, **kw)


class IconLabel(Gtk.Box):
    """A text with an icon in front of it. Used like a label."""

    def __init__(self, icon=None, text="", cls=None, wrap=False, spacing=7, **kw):
        super().__init__(spacing=spacing, **kw)
        self.img = Gtk.Image(visible=False)
        self.lbl = Gtk.Label(xalign=0, wrap=wrap, hexpand=wrap)
        self.append(self.img)
        self.append(self.lbl)
        for c in (cls or "").split():
            self.add_css_class(c)
        self.set_icon(icon)
        self.set_text(text)

    def set_icon(self, icon):
        self.img.set_visible(bool(icon))
        if icon:
            self.img.set_from_icon_name(sym(icon))

    def set_text(self, text):
        self.lbl.set_text(text)

    def set_markup(self, text):
        self.lbl.set_markup(text)


def warn(text):
    """Markup for a line that needs attention (text: markup)."""
    return f"<span foreground='{look.text('caution')}'>{text}</span>"


def clear(container):
    while (c := container.get_first_child()) is not None:
        container.remove(c)


def card(title, *children, icon=None, extra=None, hexpand=True, vexpand=False, spacing=10):
    """Card with a title (optional icon and a widget at the right of the title)."""
    c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, hexpand=hexpand, vexpand=vexpand)
    c.add_css_class("card")
    if title:
        t = Gtk.Box(spacing=8)
        t.add_css_class("card-title")
        if icon:
            t.append(Gtk.Image(icon_name=sym(icon)))
        t.append(Gtk.Label(label=title, xalign=0, hexpand=True))
        if extra:
            t.append(extra)
        c.append(t)
    for ch in children:
        if ch is not None:
            c.append(ch)
    return c


def tile(label, value="—", unit="", size="value-m"):
    """Small stat tile; returns (widget, value_label, unit_label)."""
    v = L(value, size, wrap=False)
    u = L(unit, "unit", wrap=False, valign=Gtk.Align.BASELINE)
    w = vbox(L(label, "caption", wrap=False), hbox(v, u, spacing=5), spacing=0, cls="tile", hexpand=True)
    return w, v, u


def face(btn, label=None, icon=None):
    """What a button shows: an icon, a text, or both."""
    if label and icon:
        words = Gtk.Label(label=label)
        btn.set_child(hbox(Gtk.Image(icon_name=sym(icon)), words, spacing=8, halign=Gtk.Align.CENTER))
    elif icon:
        btn.set_icon_name(sym(icon))
    else:
        btn.set_label(label)
        words = btn.get_child()
        words.set_justify(Gtk.Justification.CENTER)
    if label and " " in label:
        upright.soft(words)


def icon_button(icon, tip=None, cls="fab", toggle=False, label=None):
    b = (Gtk.ToggleButton if toggle else Gtk.Button)()
    face(b, label, icon)
    for c in (cls or "").split():
        b.add_css_class(c)
    if tip:
        b.set_tooltip_text(tip)
    return b


def button(label, cb=None, cls="big", icon=None):
    b = icon_button(icon, cls=cls, label=label)
    if cb:
        b.connect("clicked", lambda *_: cb())
    return b


def channel_button(name, hz, cb, cls="pill"):
    """A button with a channel's name above its frequency (MHz, at least 3 decimals)."""
    mhz = f"{hz / 1e6:.6f}".rstrip("0")
    mhz += "0" * (3 - len(mhz.split(".")[1]))
    return button(f"{name}\n{mhz}", cb, cls)


def toggle_group(options, active=None, cb=None):
    """options: [(name, label)]. Adw.ToggleGroup (segmented control)."""
    g = Adw.ToggleGroup()
    for name, lbl in options:
        g.add(Adw.Toggle(name=name, label=lbl))
    if active:
        g.set_active_name(active)
    if cb:
        g.connect("notify::active-name", lambda w, *_: cb(w.get_active_name()))
    return g


def dropdown(items, selected=0, cb=None):
    d = Gtk.DropDown.new_from_strings(items)
    d.set_selected(selected)
    if cb:
        d.connect("notify::selected", lambda *a: cb(d.get_selected()))
    return d


def row(title, sub=None, right=None, left=None):
    """A list row (title/subtitle + optional left/right widgets; left may be the name of an icon)."""
    t = L(title, "row-title", markup=True, wrap=True)
    v = vbox(t, spacing=1, hexpand=True, valign=Gtk.Align.CENTER)
    if sub:
        v.append(L(sub, "row-sub", markup=True, wrap=True))
    h = hbox(spacing=10)
    if isinstance(left, str):
        left = Gtk.Image(icon_name=sym(left))
        left.add_css_class("row-icon")
    if left:
        h.append(left)
    h.append(v)
    if right:
        h.append(right)
    r = Gtk.ListBoxRow(child=h, activatable=True)
    return r


def snr_chip(snr):
    lb = Gtk.Label(label=f"{snr:+d}" if snr is not None else "?", valign=Gtk.Align.CENTER)
    lb.add_css_class("snr")
    lb.add_css_class("s-na" if snr is None else "s-hi" if snr >= 0 else "s-mid" if snr >= -10
                     else "s-low" if snr >= -18 else "s-vlow")
    return lb


def scrolled(child):
    return Gtk.ScrolledWindow(child=child, vexpand=True, hexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)


def page_grid():
    g = Gtk.Grid(column_spacing=14, row_spacing=14, margin_top=14, margin_bottom=14, margin_start=14,
                 margin_end=14, column_homogeneous=True)
    return g


def spawn(cmd):
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def heater():
    """Whether this device has the program that warms the battery (only the Toughpad FZ-G1 does)."""
    return bool(shutil.which("fzg1-warmup"))


def tabkeys():
    """Whether the keyboard TabKeys is there and can work. GNOME lets no keyboard lie over other windows, and opens its own at a touch."""
    return os.path.exists(f"{HOME}/.local/bin/tabkeys") and "GNOME" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()


def keyboard_up():
    """Whether a keyboard lies on the screen, or may. Whoever touches a space there is typing."""
    say = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/nowhere"), "tabkeys")         # "1234 up", written by TabKeys itself
    try:
        with open(say) as f:
            pid, word = f.read().split()
        if os.path.exists(f"/proc/{int(pid)}"):
            if word != "down":
                return True
        else:
            raise ValueError
    except (OSError, ValueError):                       # an older TabKeys doesn't say it: running is enough then
        for p in glob.glob("/proc/[0-9]*/cmdline"):
            try:
                with open(p, "rb") as f:
                    if b"tabkeys/tabkeys.py" in f.read():
                        return True
            except OSError:
                pass
    for name, path, face, what in (("org.kde.KWin", "/VirtualKeyboard", "org.kde.kwin.VirtualKeyboard", "visible"), ("sm.puri.OSK0", "/sm/puri/OSK0", "sm.puri.OSK0", "Visible")):
        try:
            if Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(name, path, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (face, what)), None,
                                                               Gio.DBusCallFlags.NO_AUTO_START, 200, None).unpack()[0]:
                return True
        except GLib.Error as e:
            if e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
                return True                             # it is there and doesn't answer
    return False


def plasma():
    """Whether the taskbar is KDE Plasma's, which is the only one the taskbar keys can open the settings of."""
    return "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "") and bool(shutil.which("qdbus6"))


def steady(fn):
    """For GLib timers: an error is logged (once a minute at most) and the timer keeps running.
    Without this, GLib drops a timer for good the first time its function fails."""
    last = [0.0]

    @functools.wraps(fn)
    def run(*args):
        try:
            return fn(*args)
        except Exception:
            if time.monotonic() - last[0] > 60:
                last[0] = time.monotonic()
                sys.excepthook(*sys.exc_info())
            return True
    return run


def let_go_with_window(w, up):
    """What is held on this widget also ends when another window takes over: the lift of the finger may never arrive then."""
    watched = []

    def mapped(*_):
        win = w.get_root()
        if isinstance(win, Gtk.Window) and not watched:
            watched.append((win, win.connect("notify::is-active", lambda win, _p: None if win.is_active() else up())))

    def unmapped(*_):
        for win, n in watched:
            win.disconnect(n)
        watched.clear()
    w.connect("map", mapped)
    w.connect("unmap", unmapped)


def two_taps(btn, armed_text, action):
    """The first tap asks for a second one within 4 seconds, so a stray touch can't do it."""
    child = btn.get_child()
    lbl = child if isinstance(child, Gtk.Label) else child.get_last_child()     # None: a button with only an icon
    normal = lbl.get_text() if lbl else btn.get_icon_name()
    timer = [0]

    def show(armed):
        if lbl:
            lbl.set_text(armed_text if armed else normal)
        else:
            btn.set_icon_name(sym("help") if armed else normal)
            btn.set_tooltip_text(armed_text if armed else None)
            (btn.add_css_class if armed else btn.remove_css_class)("danger-btn")

    def disarm():
        timer[0] = 0
        show(False)
        return False

    def tapped(*_):
        if timer[0]:
            GLib.source_remove(timer[0])
            disarm()
            action()
        else:
            show(True)
            timer[0] = GLib.timeout_add_seconds(4, disarm)
    btn.connect("clicked", tapped)
    return btn


def ago(ts):
    if not ts:
        return "never"
    s = time.time() - ts
    if s < 90:
        return f"{int(s)} s ago"
    if s < 5400:
        return f"{int(s / 60)} min ago"
    if s < 86400 * 2:
        return f"{s / 3600:.0f} h ago"
    return f"{s / 86400:.0f} days ago"


def typing_popover(child):
    """A small window with text fields. An ordinary one closes at the first touch outside, and the on-screen keyboard is outside;
    this one closes when something else in our own window is touched."""
    pop = Gtk.Popover(child=child, autohide=False)
    watch = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    root = []

    def touched(g, *_):
        ev = g.get_current_event()
        if ev and ev.get_surface() is root[0].get_surface():
            pop.popdown()
    watch.connect("pressed", touched)

    def shown(*_):
        if not root and pop.get_root():
            root.append(pop.get_root())
            root[0].add_controller(watch)

    def closed(*_):
        if root:
            root.pop().remove_controller(watch)
    pop.connect("map", shown)
    pop.connect("unmap", lambda *_: GLib.idle_add(closed))
    return pop


def keyboard_on_focus(entry, app):
    """Pop up TabKeys when a text field is tapped (setting: auto_keyboard)."""
    fc = Gtk.EventControllerFocus()

    def on_enter(*_):
        if app.settings.get("auto_keyboard", True) and tabkeys():
            spawn([f"{HOME}/.local/bin/tabkeys-show"])
    fc.connect("enter", on_enter)
    entry.add_controller(fc)
    return entry
