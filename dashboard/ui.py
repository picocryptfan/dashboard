"""Shared look & widgets for the Dashboard (GTK4 + libadwaita, dark, touch-first)."""
import functools
import os
import shutil
import subprocess
import sys
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import look  # noqa: E402
import upright  # noqa: E402
from icons import sym  # noqa: E402

HOME = os.path.expanduser("~")

CSS = """
:root { --accent-bg-color: #f5a742; --accent-fg-color: #1a1000; --accent-color: #f5a742; }
window.td { font-size: 16px; }
window.td, window.td .page { background-color: #0f1114; }
.rail { background-color: #0a0c0e; padding: 10px 6px; border-right: 1px solid rgba(255,255,255,0.06); }
.rail button.nav { min-width: 78px; min-height: 50px; padding: 2px 0; border-radius: 12px;
                   background: none; color: rgba(255,255,255,0.62); box-shadow: none; }
.rail button.nav:hover { background-color: rgba(255,255,255,0.05); }
.rail button.nav:checked { background-color: rgba(255,255,255,0.08); color: #f5a742; }
.rail button.nav label { font-size: 13px; font-weight: 500; }
.rail button.nav:checked label { font-weight: 600; }
.rail button.nav image { -gtk-icon-size: 24px; }
.rail button.small { min-width: 78px; min-height: 38px; border-radius: 12px; background: none;
                     color: rgba(255,255,255,0.62); }
.rail button.small image { -gtk-icon-size: 22px; }
.rail button.small:checked { color: #f5a742; background-color: rgba(255,255,255,0.08); }
.rail .badge { background-color: #e5484d; border-radius: 999px; min-width: 9px; min-height: 9px; }

.topbar { background-color: #0a0c0e; padding: 6px 14px 6px 10px; border-bottom: 1px solid rgba(255,255,255,0.06); }
.grid-big { font-size: 26px; font-weight: 700; font-feature-settings: "tnum"; }
.grid-small { font-size: 18px; font-weight: 500; color: rgba(255,255,255,0.5); font-feature-settings: "tnum"; }
.dim { color: rgba(255,255,255,0.62); }
.tiny { font-size: 13px; }
.small { font-size: 14px; }
.speed { font-size: 28px; font-weight: 700; font-feature-settings: "tnum"; }
.unit { font-size: 14px; font-weight: 500; color: rgba(255,255,255,0.55); }
.chip { padding: 6px 4px; font-weight: 500; font-size: 15px; color: rgba(255,255,255,0.88); font-feature-settings: "tnum"; }
.chip image { -gtk-icon-size: 20px; color: rgba(255,255,255,0.62); }
button.chip { min-height: 0; padding: 7px 12px; border-radius: 10px; }
.chip.warn, .chip.warn image { color: #f5b942; } .chip.bad, .chip.bad image { color: #ff7a70; }
.chip.alert { background-color: #8c2328; color: white; }
.chip.alert.minor { background-color: #6b4a12; }
.chip.alert image { color: white; }
.clock { font-size: 20px; font-weight: 600; font-feature-settings: "tnum"; }

.card { background-color: #17191d; border-radius: 14px; padding: 16px 18px;
        border: 1px solid rgba(255,255,255,0.07); }
.card-title { font-size: 15px; font-weight: 600; color: rgba(255,255,255,0.72); }
.card-title image { color: rgba(255,255,255,0.55); -gtk-icon-size: 20px; }
.caption { font-size: 14px; font-weight: 500; color: rgba(255,255,255,0.6); }
.value-xl { font-size: 44px; font-weight: 600; font-feature-settings: "tnum"; }
.value-l { font-size: 30px; font-weight: 600; font-feature-settings: "tnum"; }
.value-m { font-size: 20px; font-weight: 600; font-feature-settings: "tnum"; }
.body { font-size: 16px; }
.mono { font-family: "Adwaita Mono", "Noto Sans Mono", monospace; font-feature-settings: "tnum"; }
.freq { font-size: 46px; font-weight: 500; font-feature-settings: "tnum"; }
.good { color: #57c785; } .fair { color: #f5b942; } .poor { color: #ff7a70; } .accent { color: #f5a742; }
.cyan { color: #7cc4f0; }
.tile { background-color: #1f2227; border-radius: 10px; padding: 9px 12px; }
.tile .value-m, .tile .value-l { margin-top: 2px; }

button { border-radius: 10px; }
button image { -gtk-icon-size: 22px; }
button.pill { border-radius: 10px; min-height: 46px; padding: 0 16px; font-weight: 600; font-size: 15.5px; }
button.big, menubutton.big > button { min-height: 50px; border-radius: 10px; font-weight: 600; font-size: 16px; padding: 0 16px; }
button.big.tight { padding: 0 8px; }
button.band { min-height: 50px; min-width: 70px; border-radius: 10px; font-weight: 600; font-size: 16px; }
button.band.on { background-color: #f5a742; color: #1a1000; }
button.launch { min-height: 86px; min-width: 118px; border-radius: 12px; padding: 8px; }
button.launch image { -gtk-icon-size: 36px; }
button.launch label { font-weight: 500; font-size: 14.5px; }
button.accent-btn { background-color: #f5a742; color: #1a1000; }
button.accent-btn:hover { background-color: #ffb95e; }
button.danger-btn { background-color: #c93338; color: white; }
entry, spinbutton { min-height: 48px; font-size: 17px; border-radius: 10px; }
entry image { -gtk-icon-size: 20px; }
dropdown > button { min-height: 46px; border-radius: 10px; font-size: 16px; font-weight: 500; }
switch { margin: 6px 0; }
switch:checked { background-color: #3f8f63; }
toggle-group { min-height: 46px; border-radius: 10px; }
toggle-group toggle { min-height: 40px; font-weight: 500; font-size: 15.5px; padding: 0 12px; border-radius: 8px; }
toggle-group toggle:checked { font-weight: 600; }
toggle-group.tight toggle { padding: 0 6px; font-size: 14.5px; }

.float { background-color: rgba(20,22,26,0.95); border-radius: 14px; border: 1px solid rgba(255,255,255,0.13); }
.float entry { background-color: transparent; border-radius: 10px; }
button.fab { min-width: 58px; min-height: 58px; border-radius: 14px; padding: 0;
             background-color: rgba(20,22,26,0.95); border: 1px solid rgba(255,255,255,0.13); color: rgba(255,255,255,0.92); }
button.fab image { -gtk-icon-size: 26px; }
button.fab:checked { background-color: #f5a742; color: #1a1000; }
button.fab.rec:checked { background-color: #c93338; color: white; }
button.fab.mob { background-color: #c93338; color: white; font-weight: 700; font-size: 17px; min-width: 74px; }
button.fab label { font-weight: 600; }
button.fab.words label { font-size: 14px; }
.sheet { background-color: #14161a; border-left: 1px solid rgba(255,255,255,0.08); }
.sheet-title { font-size: 20px; font-weight: 600; }
.infocard { background-color: rgba(20,22,26,0.97); border-radius: 16px; padding: 14px 16px;
            border: 1px solid rgba(255,255,255,0.1); }
.infotitle { font-size: 19px; font-weight: 600; }
.infotitle image { color: #f5a742; -gtk-icon-size: 24px; }
.marinebar { padding: 8px 4px; }
.marinebar .value-l { font-size: 20px; }
.road { padding: 8px 14px; }
.road-name { font-size: 18px; font-weight: 600; }
.limit { background-color: white; color: #111; border: 2px solid #111; outline: 2px solid white; border-radius: 6px; font-size: 21px; font-weight: 700;
  min-width: 34px; padding: 1px 6px; }
.limit.fast { background-color: #c9282d; color: white; border-color: white; outline-color: #c9282d; }
.banner-mob { background-color: #b3262b; color: white; border-radius: 14px; padding: 10px 16px;
              border: 1px solid rgba(255,255,255,0.13); }
.banner-mob .value-l, .banner-mob .card-title, .banner-mob image { color: white; }
.banner-info { color: #f2f3f5; background-color: rgba(20,22,26,0.95); border-radius: 12px; padding: 8px 14px;
               border: 1px solid rgba(255,255,255,0.1); font-weight: 500; }
.banner-info image { -gtk-icon-size: 20px; }
.banner-info.alarm { background-color: #b3262b; }

list.rows { background: none; }
list.rows > row { padding: 8px 6px; border-radius: 10px; }
list.rows > row:hover { background-color: rgba(255,255,255,0.04); }
.row-title { font-weight: 600; font-size: 16px; }
.row-sub { font-size: 14px; color: rgba(255,255,255,0.62); }
.dot { -gtk-icon-size: 11px; }
.row-icon { -gtk-icon-size: 22px; color: rgba(255,255,255,0.62); }
.snr { border-radius: 6px; padding: 1px 7px; font-weight: 600; font-size: 14px; color: #0b0d10;
       font-feature-settings: "tnum"; }
.s-hi { background-color: #ff7a70; } .s-mid { background-color: #f5b942; }
.s-low { background-color: #6bd6c3; } .s-vlow { background-color: #6ea8f7; } .s-na { background-color: #9ca3af; }
.alertcard { color: rgba(255,255,255,0.94); }
.alertcard { border-radius: 12px; padding: 12px 16px; background-color: #221719; border: 1px solid rgba(255,255,255,0.07);
             border-left: 4px solid #e5484d; }
.alertcard image { color: #ff7a70; }
.alertcard.watch { background-color: #221d14; border-left-color: #f5b942; }
.alertcard.watch image { color: #f5b942; }
.alertcard.statement, .alertcard.advisory { background-color: #161c24; border-left-color: #6ea8f7; }
.alertcard.statement image, .alertcard.advisory image { color: #6ea8f7; }
.alert-name { font-size: 17px; font-weight: 600; }
list.boxed-list { border-radius: 12px; }
list.boxed-list > row { padding: 7px 12px; }
"""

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
