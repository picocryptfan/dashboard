"""The computer sleeps only after every radio is quiet. A pretended system bus: nothing here makes the computer sleep."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gi.repository import GLib  # noqa: E402
import sleepguard  # noqa: E402


class Bus:
    def __init__(self):
        self.asked, self.pipes = [], []

    def signal_subscribe(self, *a):
        self.tell = a[-1]
        return 1

    def call_with_unix_fd_list_sync(self, *a):
        self.asked.append((a[3], a[4].unpack()))
        r, w = os.pipe()
        self.pipes.append(r)
        os.set_blocking(r, False)
        return GLib.Variant("(h)", (0,)), type("Fds", (), {"get": staticmethod(lambda _i: w)})

    def held(self, i=-1):
        """Whether the dashboard still holds the sleep back."""
        try:
            return os.read(self.pipes[i], 1) != b""
        except BlockingIOError:
            return True

    def sleep(self, on):
        self.tell(self, "", "", "", "", GLib.Variant("(b)", (on,)))


bus, order = Bus(), []


def quiet():
    order.append(("stop", bus.held()))
    time.sleep(0.2)
    order.append(("quiet", bus.held()))


g = sleepguard.SleepGuard(quiet, bus)
g.needed(False)
assert not bus.asked, "nothing to hold back without a radio that can send"
g.needed(True), g.needed(True)
assert bus.asked == [("Inhibit", ("sleep", "Dashboard", "Ends any sending of a radio first", "delay"))] and bus.held()
bus.sleep(True)
time.sleep(0.1)
assert bus.held(), "the computer slept before the radios were quiet"
time.sleep(0.3)
assert order == [("stop", True), ("quiet", True)] and not bus.held()
bus.sleep(False)
assert len(bus.asked) == 2 and bus.held(), "not ready for the next time"
g.needed(False)
assert not bus.held()
print("sleep guard tests: all passed")
