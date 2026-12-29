"""Whether anybody can see the screen: the system says of every connected one if it is lit."""
import glob

PORTS = "/sys/class/drm/card*-*"


def _word(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def dark(ports=PORTS):
    """True only when there are screens and all of them are off; when it can't be told, somebody is looking."""
    lit = [_word(p + "/dpms") for p in glob.glob(ports) if _word(p + "/status") == "connected"]
    return bool(lit) and all(x == "Off" for x in lit)
