"""Stop works at the first touch, whatever small window is open: with real touches on the invisible screen and the made-up radio, behind which there
is nothing. Starts the screen itself."""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with tempfile.TemporaryDirectory() as d:
    home = os.path.join(d, "home")
    os.makedirs(home + "/.config")
    with open(home + "/.config/gridsquare.json", "w") as f:
        f.write('{"layout": "chart", "set_up": true}')
    env = {**os.environ, "HOME": home, "TD_LAYOUT": "chart", "TD_TOUR": d, "TD_TOUR_ONLY": "none", "TD_TOUR_CX": "Everything,first touch", "TD_TOUR_POS": "43.6532,-79.3832"}
    out = subprocess.run([HERE + "/tests/offscreen.sh", sys.executable, HERE + "/gridsquare.py"], env=env, capture_output=True, text=True, timeout=100).stdout
said = [x for x in out.splitlines() if x.startswith("first touch")]
if any(x.startswith("first touch not tried") for x in said):
    print(said[0])
    sys.exit(0)
good = [x for x in said if x.endswith(": stopped")]
assert len(good) == 8 and not any("NOT" in x or "no choice" in x for x in said) and said[-1].endswith("stay changed: 0"), "\n".join(said) or out[-3000:]
assert int(said[-2].rsplit(" ", 1)[1]) >= 2, "the radio was silent while it sent: " + said[-2]
print("first touch tests: all passed")
