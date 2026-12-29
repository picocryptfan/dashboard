"""Doppler: a satellite that comes nearer is heard higher than it sends, one that goes away lower: up to 3 kHz on 2 m and 10 kHz on 70 cm. The radio follows it
with ordinary tuning, once a second at most and never while it sends. Whoever turns the knob is right: with FM that ends the following, and on a satellite that
repeats a whole band (SSB) the station they found is followed from there. No GTK in here."""
STEP = {"fm": 1000, "usb": 20, "lsb": 20, "cw": 20, "am": 1000}       # Hz: less isn't worth a tuning
NEAR = {"fm": 2600, "usb": 30, "lsb": 30, "cw": 30, "am": 2600}       # a radio may round so much: some have steps of 5 kHz
STILL = 5                   # Hz: a frequency that is off by more than this was moved
BAND = 60_000               # Hz: so wide is what such a satellite repeats
REST = 3                    # s without a move, then the station found by hand is followed
EARLY = 900                 # s before it rises: from here on the radio goes where it will be heard first


class Follower:
    """shift(t): what sats.Sat.shift gives for here. tune(hz): an ordinary tuning. patience: seconds the radio may take to say that it is there. step: for one that
    is silent for a moment at each tuning."""
    def __init__(self, name, shift, rises, sets, hz, mode, tune, patience=5, step=None):
        self.step = step or STEP.get(mode, 20)
        self.name, self.shift, self.rises, self.sets, self.hz, self.mode, self.tune, self.patience = name, shift, rises, sets, hz, mode, tune, patience
        self.goal = self.at = None              # where it was sent; where the radio says it is since then
        self.asked, self.moved = None, None     # when it was sent there; when a hand last moved it

    def heard_at(self, t):
        """Where it is heard at this time, in whole steps."""
        f = self.shift(min(max(t, self.rises), self.sets))
        step = 10 if self.mode not in ("fm", "am") else 500
        return round(self.hz * (1 + f) / step) * step

    def go(self, now):
        self.goal, self.asked = self.heard_at(now + 0.5), now
        self.tune(self.goal)

    def tick(self, now, hz, sending=False):
        """Once a second, with where the radio is (None: it is gone). Returns why it is over, or None."""
        if now > self.sets:
            return f"{self.name} has set."
        if hz is None:
            return f"The radio isn't connected any more. {self.name} isn't followed."
        if sending:
            if self.asked is not None:
                self.asked = now                # its answer may wait until then
            return None
        near = NEAR.get(self.mode, 30)
        if self.asked is not None:
            if abs(hz - self.goal) <= near:
                self.at, self.asked = hz, None
            elif now - self.asked > self.patience:
                return f"The radio is somewhere else now. {self.name} isn't followed any more."
            else:
                return None
        elif self.at is not None and abs(hz - self.at) > STILL:
            if self.mode in ("fm", "am") or abs(hz - self.heard_at(now)) > BAND:
                return f"You tuned the radio. {self.name} isn't followed any more."
            self.at, self.moved = hz, now
        if self.moved is not None:
            if now - self.moved < REST:
                return None
            self.hz, self.goal, self.moved = self.at / (1 + self.shift(min(max(now, self.rises), self.sets))), self.at, None
        if self.goal is None or abs(self.heard_at(now + 0.5) - self.goal) >= self.step:
            self.go(now)
        return None


def words(hz, mhz):
    """"+3.1 kHz, 145.803 MHz now" """
    return f"{'+' if hz >= 0 else '−'}{abs(hz) / 1000:.1f} kHz, {mhz + hz / 1e6:.3f} MHz"
