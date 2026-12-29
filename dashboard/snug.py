"""What is taller or wider than the room for it is drawn a little smaller, all of it, so nothing is cut off and nothing needs scrolling: with the taskbar
showing there are 56 points less than in full screen. What fits is left exactly as it is. On a phone only the width has to fit: a page may be longer than the screen there."""
from gi.repository import Gsk, Gtk

LEAST = 0.72                    # smaller than that nobody can read or hit it


class Snug(Gtk.Widget):
    __gtype_name__ = "TdSnug"

    def __init__(self, child, told=None):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.child, self.told, self.scale, self.phone = child, told, 1.0, False
        child.set_parent(self)
        self.connect("destroy", lambda *_: self.child.get_parent() is self and self.child.unparent())

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, way, size):
        if way == Gtk.Orientation.HORIZONTAL:       # whatever the height: what is too tall gets smaller
            least, usual, *_ = self.child.measure(way, -1)
            return int(least * LEAST), usual, -1, -1
        wide = self.child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        least, usual, *_ = self.child.measure(way, size if size < 0 else max(size, wide))
        if self.phone:
            s = 1.0 if size < 0 else max(LEAST, min(1.0, size / max(1, wide)))
            return int(least * s + 0.99), int(max(least, usual) * s + 0.99), -1, -1
        return int(least * LEAST), usual, -1, -1

    def do_size_allocate(self, w, h, _base):
        wide = self.child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        need = self.child.measure(Gtk.Orientation.VERTICAL, max(w, wide))[0]
        s = max(LEAST, min(1.0, w / max(1, wide), 1.0 if self.phone else h / max(1, need))) if h > 0 and w > 0 else 1.0
        if s != self.scale:
            self.scale = s
            if self.told:
                self.told(s, (wide, need), (w, h))
        if s == 1:
            self.child.allocate(w, h, -1, None)
        else:
            self.child.allocate(max(wide, round(w / s)), max(need, round(h / s)), -1, Gsk.Transform.new().scale(s, s))
