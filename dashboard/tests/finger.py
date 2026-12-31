"""A made-up finger on the invisible screen of tests/offscreen.sh: real touches, which go the whole way through the window system.
It only works there: on any other screen it refuses."""
import ctypes
import os
import select

from gi.repository import Gio, GLib

CONNECT, GONE, SEAT, DEVICE, READY = 1, 2, 3, 5, 8       # events of libei
KEYS, TOUCH = 1 << 2, 1 << 3


class NotHere(Exception):
    """Nothing is wrong, but it can't be tried on this system."""


class Finger:
    WANTS, OPENS = TOUCH, 4                 # what it is for libei, and for KWin

    def __init__(self):
        if not os.environ.get("WAYLAND_DISPLAY", "").startswith("td-test-") or "/tmp" not in os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""):
            raise RuntimeError("this isn't the invisible screen")
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        if "EIS" not in bus.call_sync("org.kde.KWin", "/org/kde/KWin", "org.freedesktop.DBus.Introspectable", "Introspect", None, None, Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]:
            raise NotHere("this KWin takes no pretended touches")
        r, fds = bus.call_with_unix_fd_list_sync("org.kde.KWin", "/org/kde/KWin/EIS/RemoteDesktop", "org.kde.KWin.EIS.RemoteDesktop", "connectToEIS",
                                                 GLib.Variant("(i)", (self.OPENS,)), None, Gio.DBusCallFlags.NONE, 5000, None, None)
        self.bus = bus                          # the screen takes the finger away when this connection ends
        lib = self.lib = ctypes.CDLL("libei.so.1")
        p, d, u, i = ctypes.c_void_p, ctypes.c_double, ctypes.c_uint64, ctypes.c_int
        for name, back, *takes in (("ei_new_sender", p, p), ("ei_unref", p, p), ("ei_configure_name", None, p, ctypes.c_char_p), ("ei_setup_backend_fd", i, p, i), ("ei_get_fd", i, p), ("ei_dispatch", None, p),
                                   ("ei_get_event", p, p), ("ei_event_get_type", i, p), ("ei_event_get_seat", p, p), ("ei_event_get_device", p, p), ("ei_event_unref", p, p),
                                   ("ei_device_ref", p, p), ("ei_device_has_capability", ctypes.c_bool, p, i), ("ei_device_start_emulating", None, p, ctypes.c_uint32), ("ei_device_touch_new", p, p),
                                   ("ei_device_keyboard_key", None, p, ctypes.c_uint32, ctypes.c_bool), ("ei_touch_down", None, p, d, d), ("ei_touch_motion", None, p, d, d), ("ei_touch_up", None, p), ("ei_touch_unref", p, p), ("ei_device_frame", None, p, u), ("ei_now", u, p)):
            f = getattr(lib, name)
            f.restype, f.argtypes = back, takes
        self.ei, self.device, self.touch = lib.ei_new_sender(None), None, None
        lib.ei_configure_name(self.ei, b"test finger")
        if lib.ei_setup_backend_fd(self.ei, fds.get(r.unpack()[0])):
            raise RuntimeError("the screen refuses the finger")
        for _ in range(50):
            self.look()
            if self.device:
                return
            select.select([lib.ei_get_fd(self.ei)], [], [], 0.1)
        raise RuntimeError("the screen has no touch")

    def look(self):
        lib = self.lib
        lib.ei_dispatch(self.ei)
        while e := lib.ei_get_event(self.ei):
            kind = lib.ei_event_get_type(e)
            if kind == SEAT:
                lib.ei_seat_bind_capabilities(ctypes.c_void_p(lib.ei_event_get_seat(e)), ctypes.c_int(self.WANTS), ctypes.c_void_p(None))
            elif kind == READY and lib.ei_device_has_capability(lib.ei_event_get_device(e), self.WANTS):
                self.device = lib.ei_device_ref(lib.ei_event_get_device(e))
                lib.ei_device_start_emulating(self.device, 1)
            lib.ei_event_unref(e)

    def sent(self):
        self.lib.ei_device_frame(self.device, self.lib.ei_now(self.ei))
        self.look()

    def down(self, x, y):
        self.touch = self.lib.ei_device_touch_new(self.device)
        self.lib.ei_touch_down(self.touch, x, y)
        self.sent()

    def move(self, x, y):
        self.lib.ei_touch_motion(self.touch, x, y)
        self.sent()

    def up(self):
        self.lib.ei_touch_up(self.touch)
        self.lib.ei_touch_unref(self.touch)
        self.touch = None
        self.sent()

    def tap(self, x, y, then=None):
        """Down, and up after 80 ms, so that the window sees both."""
        self.down(x, y)
        GLib.timeout_add(80, lambda: (self.up(), then and then()) and False)


class Keys(Finger):
    """A made-up keyboard beside it. Keys by their number in Linux: 57 is the space bar."""
    WANTS, OPENS = KEYS, 1

    def key(self, code, down):
        self.lib.ei_device_keyboard_key(self.device, code, down)
        self.sent()

    def unplug(self):
        """Gone, whatever is held on it."""
        self.lib.ei_unref(self.ei)
