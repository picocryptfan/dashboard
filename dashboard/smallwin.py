"""Small windows that close at the first touch beside them. The window system gives that touch to nobody else, so with one open, Stop would need
a second touch. While a radio sends they are therefore of the other kind, which lets the touch through; we close them ourselves."""
from gi.repository import Gio, Gtk

sending, tamed, files = False, set(), None


def new(**kw):
    p = Gtk.Popover(**kw)
    if sending:
        tame(p)
    return p


def tame(p):
    p.set_autohide(False)
    tamed.add(p)


def asking():
    """For a file window: with this it is closed when a radio starts to send, for it covers Stop."""
    global files
    files = Gio.Cancellable()
    return files


def inside(w):
    """All small windows of what is on the screen now; all others would take a tenth of a second."""
    c = w.get_first_child()
    while c:
        if isinstance(c, Gtk.Popover):
            yield c
        elif c.get_mapped():
            yield from inside(c)
        c = c.get_next_sibling()


def look(root):
    for p in [p for p in inside(root) if p.get_autohide()]:
        if p.get_visible():
            p.popdown()
        tame(p)


def send(on, root):
    """A radio starts to send, or none sends any more."""
    global sending, files
    if on == sending:
        return
    sending = on
    if on:
        look(root)
        if files:
            files.cancel()
            files = None
        return
    for p in list(tamed):
        if p.get_visible():                     # it stays open; once closed it is as before
            p.connect("closed", back)
        else:
            back(p)


def back(p):
    if not sending and p in tamed:
        tamed.discard(p)
        p.set_autohide(True)


def touched(root):
    """Something in our own window: what is open closes, and what this touch may open is made ready."""
    for p in list(tamed):
        if p.get_visible():
            p.popdown()
    look(root)
