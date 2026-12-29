"""The waterfall glides: evenly by the clock, however unevenly its rows come, and it stands still when none come."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from falling import Clock  # noqa: E402

for rate, jitter, pairs in ((6, 0.0, False), (6, 0.05, False), (18, 0.02, False), (18, 0.0, True), (1, 0.1, False)):
    random.seed(3)
    dt = 1 / rate
    comes = sorted((i // 2 * 2 if pairs else i) * dt + random.uniform(-jitter, jitter) + 100 for i in range(int(30 * rate)))
    c, seen, t = Clock(), [], 99.0
    while t < comes[-1]:
        while comes and comes[0] <= t:
            c.came(comes.pop(0))
        seen.append((t, c.at(t), c.count))
        t += 0.004
    assert all(b[1] >= a[1] for a, b in zip(seen, seen[1:])), "never back"
    late = [s for s in seen if s[0] > 110]
    assert all(0 <= n - at < 4 for _, at, n in late), (rate, max(n - at for _, at, n in late))
    # the speed over each half second (or three rows) stays near the true one
    k = max(125, int(3 * dt / 0.004))
    speeds = [(late[i + k][1] - late[i][1]) / (k * 0.004) / rate for i in range(0, len(late) - k, 25)]
    assert 0.7 < min(speeds) and max(speeds) < 1.35, (rate, jitter, pairs, min(speeds), max(speeds))
    still = sum(b[1] == a[1] for a, b in zip(late, late[1:])) / len(late)
    assert still < 0.03, (rate, jitter, pairs, "it halts", still)

# after the last row it stands still, and says that there is nothing to wait for; then it goes on without a jump
c = Clock()
for i in range(40):
    c.came(50 + i / 6)
assert c.at(60) == 40.0 and c.wait(1.9, 60) is None
c.came(70)
assert c.at(70) == 40.0 and 40 < c.at(70.2) < 41 and c.at(71) == 41.0

# the wait ends on a whole pixel
c = Clock()
for i in range(40):
    c.came(50 + i / 6)
now = 50 + 39 / 6
for high in (1.9, 0.76, 3.0):
    w = c.wait(high, now)
    assert w is not None and abs((c.at(now + w) * high) % 1 - round((c.at(now + w) * high) % 1)) < 1e-6, high
print("falling tests: all passed")
