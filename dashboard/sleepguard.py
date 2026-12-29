"""Before the computer sleeps, every radio is told to stop sending, and the sleep is held back until all say that they are quiet (2 seconds at most;
the system itself waits 5). A program that would end a sending later sleeps too, and couldn't. Needed only while a radio is connected that can send."""
import os
import threading

from gi.repository import Gio, GLib

LOGIN = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")


def inhibit(bus, what, why, mode):
    """Gives the number of an open file: closed, it is over."""
    answer, fds = bus.call_with_unix_fd_list_sync(
        *LOGIN, "Inhibit", GLib.Variant("(ssss)", (what, "Dashboard", why, mode)), GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, 2000, None, None)
    return fds.get(answer.unpack()[0])


class Awake:
    """No sleep at all while a radio must not be left alone, as when its firmware is being written."""
    def __init__(self, bus=None):
        self.bus, self.fd = bus, None

    def needed(self, why):
        """why: in words, or "" when it is over."""
        if why and self.fd is None:
            try:
                self.bus = self.bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
                self.fd = inhibit(self.bus, "sleep:idle", why, "block")
            except GLib.Error:                  # a system without logind
                pass
        elif not why and self.fd is not None:
            os.close(self.fd)
            self.fd = None


class SleepGuard:
    """quiet(): ends all sending; it may take a moment and runs in a thread of its own."""
    def __init__(self, quiet, bus=None):
        self.quiet, self.bus, self.fd, self.on, self.heard = quiet, bus, None, False, None

    def needed(self, yes):
        """Called when radios come and go, from the main loop."""
        if yes == self.on:
            return
        self.on = yes
        if yes:
            try:
                self.bus = self.bus or Gio.bus_get_sync(Gio.BusType.SYSTEM)
                self.heard = self.heard or self.bus.signal_subscribe(LOGIN[0], LOGIN[2], "PrepareForSleep", LOGIN[1], None, Gio.DBusSignalFlags.NONE, self.sleeping)
            except GLib.Error:                  # a system without logind: nothing to hold back
                return
            self.take()
        else:
            self.let_go()

    def take(self):
        try:
            fd = inhibit(self.bus, "sleep", "Ends any sending of a radio first", "delay")
            self.let_go()
            self.fd = fd
        except GLib.Error:
            pass

    def let_go(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)

    def sleeping(self, _bus, _sender, _path, _interface, _signal, args):
        if args.unpack()[0]:
            threading.Thread(target=self.end_all, daemon=True).start()
        elif self.on:                           # awake again: ready for the next time
            self.take()

    def end_all(self):
        try:
            self.quiet()
        finally:
            self.let_go()
