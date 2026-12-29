"""Keeps the screen on, or the tablet from going to sleep by itself, for as long as something needs it.

The desktop is asked through D-Bus; it forgets the request when the dashboard ends, so nothing can stay switched on by
mistake. The power key still works as always."""
from gi.repository import Gio, GLib

WHERE = {"screen": ("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver"),
         "sleep": ("org.freedesktop.PowerManagement.Inhibit", "/org/freedesktop/PowerManagement/Inhibit", "org.freedesktop.PowerManagement.Inhibit")}


class Awake:
    def __init__(self, call=None):
        self.have = {}                  # what -> the desktop's number for our request; None while it hasn't answered
        self.why = None
        self.call = call or self._call

    def want(self, why, screen):
        """why: what is going on, or None. screen: the screen has to stay on too. Cheap when nothing changes."""
        need = {k for k in WHERE if why and (screen or k == "sleep")}
        for k in need - set(self.have):
            self.have[k] = None
            self.call(k, "Inhibit", GLib.Variant("(ss)", ("Dashboard", why)), lambda n, k=k: self._got(k, n))
        for k in set(self.have) - need:
            n = self.have[k]
            if n is not None:           # otherwise when the answer is there, next time
                del self.have[k]
                self.call(k, "UnInhibit", GLib.Variant("(u)", (n,)), lambda _n: None)

    def _got(self, k, n):
        if n is None:
            self.have.pop(k, None)      # refused: asked again next time
        elif k in self.have:
            self.have[k] = n

    @staticmethod
    def _call(k, method, args, done):
        def answer(bus, res):
            try:
                got = bus.call_finish(res).unpack()
                done(got[0] if got else 0)
            except GLib.Error:
                done(None)
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        except GLib.Error:
            return done(None)
        bus.call(*WHERE[k], method, args, None, Gio.DBusCallFlags.NONE, 5000, None, answer)
