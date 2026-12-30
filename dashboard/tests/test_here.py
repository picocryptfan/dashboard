"""The key on the map that names the region under it, and its list: pressed for real on the invisible screen, as somebody who has no maps yet. Starts the screen itself."""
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
    env = {**os.environ, "HOME": home, "TD_TOUR": d, "TD_TOUR_ONLY": "none", "TD_TOUR_HAZARDS": "here-steps", "TD_TOUR_POS": "43.6532,-79.3832"}
    try:
        out = subprocess.run([HERE + "/tests/offscreen.sh", sys.executable, HERE + "/gridsquare.py"], env=env, capture_output=True, text=True, timeout=60)
        out = out.stdout + out.stderr
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode() + (e.stderr or b"").decode()
said = {}
for x in out.splitlines():
    if x.startswith("here: ") and " | " in x:
        name, *rest = [p.strip() for p in x[6:].split("|")]
        said[name] = dict(zip(("region", "key", "words", "head", "ticks", "picked", "get", "say", "toast"), rest))
assert "here: broken" not in out and len(said) == 11, "\n".join(x for x in out.splitlines() if x.startswith("here:")) or out[-3000:]
s = said
assert s["toronto"]["region"] == "Ontario" and s["toronto"]["key"] == "True" and s["toronto"]["words"] == "No maps saved yet", s["toronto"]
assert s["open"]["head"] == "Ontario" and s["open"]["key"] == "False" and int(s["open"]["ticks"]) == 9 and s["open"]["get"] == "False" and s["open"]["say"] == "Tick what you want", s["open"]
assert s["ticked"]["picked"] == "businesses,charts,topo" and s["ticked"]["get"] == "True" and "for all of Ontario" in s["ticked"]["say"] and "slowly" in s["ticked"]["say"], s["ticked"]
assert s["got"]["toast"] == "Test: Ontario, ['businesses', 'charts', 'topo'], this part" and not s["got"]["picked"], s["got"]
assert s["new york"]["head"] in ("New York", "New Jersey") and not s["new york"]["picked"] and int(s["new york"]["ticks"]) == 6, s["new york"]
assert s["ocean"]["region"] == "None" and s["ocean"]["ticks"] == "0" and s["ocean"]["get"] == "False" and s["ocean"]["say"].startswith("Move the map"), s["ocean"]
assert s["shut"]["key"] == "False" and s["paris"]["key"] == "True" and s["paris"]["region"] == "France" and s["paris at sea"]["words"] == "No maps saved yet", (s["shut"], s["paris"], s["paris at sea"])
assert s["guided"]["key"] == "False" and s["far out"]["key"] == "False", (s["guided"], s["far out"])
print("maps here tests: all passed")
