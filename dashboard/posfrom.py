"""Whose position counts: this device's, the phone's or a radio's. By itself the best one that is there; or the one that was chosen, and when that falls silent
the others stand in, so that a choice never leaves anybody without a position."""
import phonegps

WORDS = {"auto": "Automatic", "device": "This device", "phone": "Phone", "radio": "Radio"}
NAMES = {"device": "this device", "phone": "the phone", "radio": "the radio"}
ORDER = ("device", "phone", "radio")
SILENT_S = 5


class Chooser:
    def __init__(self, how="auto"):
        self.how = how if how in WORDS else "auto"
        self.seen = {}                          # who -> (when, lat, lon, accuracy in metres)
        self.apart = {w: phonegps.Apart() for w in ("phone", "radio")}

    def heard(self, who, lat, lon, acc, now):
        self.seen[who] = (now, lat, lon, acc)

    def there(self, who, now):
        return who in self.seen and now - self.seen[who][0] <= SILENT_S

    def who(self, now):
        """Whose counts now, or None. A rough guess of this device's own isn't told to heard(): anything better goes before it."""
        if self.how != "auto" and self.there(self.how, now):
            return self.how
        if self.how == "device":                # "this device" means that no other is wanted
            return None
        return next((w for w in ORDER if self.there(w, now)), None)

    def place(self, who, now):
        return self.seen[who][1:3] if self.there(who, now) else None

    def far(self, who, km_apart, now):
        """The km between this device's own and that of who, once it has lasted; else None."""
        if not (self.there("device", now) and self.there(who, now)):
            self.apart[who].since = None
            return None
        (a, b, acc), (c, d, acc2) = self.seen["device"][1:], self.seen[who][1:]
        return self.apart[who].look(km_apart(a, b, c, d), acc, acc2, now)

    def says(self, km_apart, near, now):
        """One line for the page, or "" when there is nothing to choose from."""
        here = [w for w in ORDER if self.there(w, now)]
        parts = []
        for w in here:
            t = f"{NAMES[w]} to about {self.seen[w][3]:.0f} m"
            if w != "device" and "device" in here:
                t += f", {near(km_apart(*self.seen['device'][1:3], *self.seen[w][1:3]) * 1000)} away"
            parts.append(t)
        line = "; ".join(parts)
        line = line[:1].upper() + line[1:]
        if self.how != "auto" and self.how not in here:
            used = self.who(now)
            word = f"Nothing from {NAMES[self.how]} now" + (f", so {NAMES[used]} counts" if used else "")
            return word + (f". {line}" if line else "")
        return line if len(here) > 1 else ""
