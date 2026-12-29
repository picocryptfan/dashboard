"""Helper programs that must never outlive the dashboard (no GTK here)."""
import subprocess

# The shell holds one end of a pipe from us. When we close it, or die for any reason, "cat" ends and
# the program is stopped. If the program ends first, the shell ends too, so poll() stays truthful.
_WRAP = '"$@" </dev/null & P=$!; (cat >/dev/null; kill $P 2>/dev/null) <&0 & W=$!; wait $P; kill $W 2>/dev/null'


class Tied:
    """A background program tied to this process: it stops when stop() is called or the dashboard ends."""

    def __init__(self, cmd):
        self.p = subprocess.Popen(["sh", "-c", _WRAP, "sh", *cmd], stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def running(self):
        return self.p.poll() is None

    def stop(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
