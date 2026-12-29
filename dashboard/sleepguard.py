"""Before the computer sleeps, every radio is told to stop sending, and the sleep is held back until all say that they are quiet (2 seconds at most;
the system itself waits 5). A program that would end a sending later sleeps too, and couldn't. Needed only while a radio is connected that can send."""
import os
import threading

from gi.repository import Gio, GLib

LOGIN = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")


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
            answer, fds = self.bus.call_with_unix_fd_list_sync(
                *LOGIN, "Inhibit", GLib.Variant("(ssss)", ("sleep", "Dashboard", "Ends any sending of a radio first", "delay")), GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, 2000, None, None)
            self.let_go()
            self.fd = fds.get(answer.unpack()[0])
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
