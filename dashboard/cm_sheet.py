"""A sheet over the waterfall for a radio's settings: it comes from the right, as high as the picture, and goes again by its Close, by the key that opened
it, or by a touch on the picture beside it, which does nothing else. The same sizes as on OpenPMR's own page."""
from gi.repository import Gtk

from ui import L, clear, hbox, vbox

WIDE = 400


class Sheet(Gtk.Overlay):
    def __init__(self, under):
        super().__init__(child=under, hexpand=True, vexpand=True)
        self.key = None                         # the key that opened it: lit while it is open
        self.glass = Gtk.Box(visible=False, hexpand=True, vexpand=True)
        tap = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        tap.connect("pressed", lambda g, *_: (g.set_state(Gtk.EventSequenceState.CLAIMED), self.shut()))
        self.glass.add_controller(tap)
        self.title, self.inside = L("", "head", wrap=False, ellipsize=3, hexpand=True, margin_start=16), vbox(spacing=0, vexpand=True)
        close = Gtk.Button(child=L("Close", "body", wrap=False))
        close.connect("clicked", lambda *_: self.shut())
        self.slide = Gtk.Revealer(child=vbox(hbox(self.title, close, spacing=0, cls="panel-head"), self.inside, spacing=0, cls="over-sheet", width_request=WIDE, hexpand=False),
                                  transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT, transition_duration=140, halign=Gtk.Align.END, visible=False)
        self.slide.connect("notify::child-revealed", lambda s, _p: s.get_child_revealed() or s.get_reveal_child() or s.set_visible(False))
        self.add_overlay(self.glass)
        self.add_overlay(self.slide)
        self.connect("unmap", lambda *_: self.shut())

    @property
    def open(self):
        return self.slide.get_reveal_child()

    def show(self, title, what, key=None):
        """what: a widget. The same key again closes it; another one shows its own in place of it: never two at once."""
        if self.open and key is not None and key is self.key:
            return self.shut()
        self.light(False)
        self.key = key
        self.light(True)
        if what.get_parent() is not self.inside:
            clear(self.inside)
            self.inside.append(what)
        self.title.set_text(title)
        self.glass.set_visible(True)
        self.slide.set_visible(True)
        self.slide.set_reveal_child(True)

    def shut(self):
        self.light(False)
        self.key = None
        self.glass.set_visible(False)
        self.slide.set_reveal_child(False)
        if not self.get_mapped():
            self.slide.set_visible(False)

    def light(self, on):
        if self.key:
            (self.key.add_css_class if on else self.key.remove_css_class)("main")
