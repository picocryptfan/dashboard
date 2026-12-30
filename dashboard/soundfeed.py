"""The sound of a connected radio, on its way into a program that reads something out of it. For ships and APRS the radio has to give the bare sound of its FM
detector ("flat" in the agreement on radio connectors): what comes out of a loudspeaker has lost the high tones that carry these signals."""
import base64
import os
import shutil
import signal
import subprocess
import threading

from connectors import number
from sdr_jobs import HOME

FLAT = {"ships": (161_975_000, "channel 87B"), "aprs": (144_390_000, "144.390 MHz")}        # one radio hears one channel. Ships take turns on two, so half their reports come
RATE = 48000


class SoundFeed:
    """A thread writes, so that a slow reader holds nothing up. command: gives the program for a sample rate."""
    def __init__(self, command, radio, flat=False):
        self.command, self.radio, self.flat = command, radio, flat
        self.parts, self.came, self.proc, self.rate, self.done = [], threading.Condition(), None, 0, False
        self.broke = False                      # the program ended while there was still sound for it
        threading.Thread(target=self.run, daemon=True).start()

    def put(self, m):
        rate, data = number(m.get("rate"), 8000, 192000), base64.b64decode(m["data"])
        if rate and len(data) % 2 == 0 and (not self.flat or m.get("flat") is True and rate >= 24000):
            with self.came:
                self.parts.append((int(rate), data))
                del self.parts[:-200]
                self.came.notify()

    def run(self):
        while True:
            with self.came:
                while not self.parts and not self.done:
                    self.came.wait()
                if self.done:
                    break
                rate, data = self.parts.pop(0)
            try:
                if rate != self.rate or self.proc is None:
                    self.close()
                    self.rate = rate
                    self.proc = subprocess.Popen(self.command(rate), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except OSError:
                self.done = self.broke = True
        self.close()

    def close(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(5)               # it ends by itself when its sound does, and may still have something to write down
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)

    def over(self):
        return self.done or self.radio.status not in ("running", "starting", "waiting")

    def end(self):
        with self.came:
            self.done = True
            self.came.notify()


def flat_command(job, rate, ports=(10110, 10111)):
    """What reads ships or APRS out of flat sound with this sample rate. The ship decoder wants 48,000 a second in stereo, with channel 87B on the left.
    It works in blocks of some 16 seconds (32 with 16-bit sound). -X off: without it the program passes the ships it hears on to aiscatcher.org."""
    if job == "aprs":
        return ["direwolf", "-q", "hd", "-t", "0", "-c", f"{HOME}/.config/direwolf/sdr-rx.conf", "-r", str(rate), "-"]
    own = f"{HOME}/.local/bin/ais-catcher-sdr"
    return ["sh", "-c", f"sox -q --buffer 2048 -t raw -r {int(rate)} -e signed -b 16 -c 1 - -t raw -r {RATE} -e floating-point -b 32 -c 2 - remix 1 0 | "
            f"{own if os.access(own, os.X_OK) else 'AIS-catcher'} -s {RATE} -m 3 -r CF32 . -q -X off {' '.join(f'-u 127.0.0.1 {int(p)}' for p in ports)}"]


def missing(job):
    """The program that isn't installed, or None."""
    need = ("direwolf",) if job == "aprs" else ("sox", f"{HOME}/.local/bin/ais-catcher-sdr" if os.access(f"{HOME}/.local/bin/ais-catcher-sdr", os.X_OK) else "AIS-catcher")
    return next((os.path.basename(p) for p in need if not shutil.which(p)), None)
