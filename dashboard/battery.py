"""Battery and charger, whatever they are called on this computer, and how long the battery lasts: from what it still holds
and what the device used over the last minutes."""
import glob
import math

from store import read_line

POWER = "/sys/class/power_supply"
HALF_S = 240            # what was used this long ago counts half
KEEP = 0.03             # the tablet switches itself off before it is quite empty


def look(base=POWER):
    """{"ac": on outside power, and with a battery: "bat": its folder, "bat_pct", "watts", "held", "full" (Wh), "bat_v", "bat_status"}.
    Chargers are called AC, ADP1, ACAD and more, and one on a USB-C plug has a kind of its own. A mouse's battery isn't ours.
    Some batteries count in ampere-hours. Two of them count as one."""
    on, own = [], []
    for d in sorted(glob.glob(f"{base}/*")):
        kind = read_line(f"{d}/type")
        if read_line(f"{d}/scope") == "Device":
            continue
        if kind in ("Mains", "USB", "Wireless"):
            v = read_line(f"{d}/online")
            if v is not None:
                on.append(v != "0")
        elif kind == "Battery" and read_line(f"{d}/present") != "0":
            own.append(one(d))
    status = [b["status"] for b in own]
    st = {"ac": any(on) or not own or (not on and "Discharging" not in status)}
    if not own:
        return st

    def total(k):
        v = [b[k] for b in own if b[k] is not None]
        return sum(v) if v else None
    held, full = total("held"), total("full")
    pct = own[0]["pct"] if len(own) == 1 or not (held and full) else str(min(100, round(100 * held / full)))
    return {**st, "bat": own[0]["path"], "bat_pct": pct, "watts": total("watts"), "held": held, "full": full, "bat_v": own[0]["volts"] or 0,
            "bat_status": next((s for s in ("Charging", "Discharging") if s in status), status[0]), "bat_health": own[0]["health"]}


def one(d):
    def num(name):
        v = read_line(f"{d}/{name}")
        return int(v) / 1e6 if v and v.lstrip("-").isdigit() else None
    volts = num("voltage_now")
    usual = num("voltage_min_design") or volts                  # what the maker's watt-hours are counted with
    amps, power = num("current_now"), num("power_now")

    def energy(name):
        e, c = num(f"energy_{name}"), num(f"charge_{name}")
        return e if e is not None else c * usual if c is not None and usual else None
    if power is None and amps is not None and volts:
        power = amps * volts
    full, new = energy("full"), energy("full_design")
    return {"path": d, "pct": read_line(f"{d}/capacity"), "status": read_line(f"{d}/status"), "volts": volts, "watts": None if power is None else abs(power),
            "held": energy("now"), "full": full, "health": round(100 * full / new) if full and new else None}


def plugged(base=POWER):
    return look(base)["ac"]


class TimeLeft:
    def __init__(self, watts=None):
        self.watts = watts              # the average so far; kept over a restart, so there is a figure at once
        self.at = self.was_ac = None

    def feed(self, now, ac, watts, held, full):
        """watts: used (or taken in while it charges); held, full: in Wh. -> hours left, hours until full, or None"""
        if ac != self.was_ac:           # charging and using are different things
            if self.was_ac is not None or ac:       # what was kept over a restart is what the tablet used, not what it takes in
                self.watts = None
            self.was_ac, self.at = ac, None
        if not (watts and full) or held is None or watts < 0.3:
            return None
        if self.watts is None:
            self.watts = watts
        elif self.at is not None and now > self.at:
            self.watts += (watts - self.watts) * (1 - 0.5 ** (min(60, now - self.at) / HALF_S))
        self.at = now
        return max(0.0, (full - held if ac else held - KEEP * full) / self.watts)


def words(h):
    """2 h 10, 45 min: in steps of five minutes, or it would never stand still."""
    if h is None:
        return ""
    m = math.floor(h * 60)
    m = m // 5 * 5 if m >= 15 else m
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"
