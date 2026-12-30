"""The drawing of the hours ahead: no word is written over another, whatever the weather; and what the bars are called."""
import os
import random
import sys
import time
import types
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cairo  # noqa: E402
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import cm_weather  # noqa: E402

for words, name in ((["Chance of flurries", "Light snow"], "Snow"), (["A mix of sun and cloud"], "Chance"), (["Chance of showers"], "Rain"), (["Snow showers", None], "Snow"),
                    (["Periods of rain", "Light snow"], "Chance"), (["Periods of rain or snow"], "Chance"), (["Thunderstorm"], "Rain"), ([], "Chance")):
    assert cm_weather.falls(words) == name, (words, cm_weather.falls(words))

real, wrote = cm_weather.write, []


def write(cr, text, x, y, colour, size, bold=True, align=0.5):
    real(cr, text, x, y, colour, size, bold, align)
    wrote.append((text, x, y, size, align, cr.text_extents(text).x_advance))


cm_weather.write = write
rnd, bad = random.Random(7), []


def look_at(kind, drawing, w, h, about):
    wrote.clear()
    kind.draw(drawing, None, cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)), w, h)
    boxes = [(text, x - wide * align, y - size * 0.7, x + wide * (1 - align), y) for text, x, y, size, align, wide in wrote]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            if min(a[3], b[3]) - max(a[1], b[1]) > -2 and min(a[4], b[4]) - max(a[2], b[2]) > 0:
                bad.append((about, w, a[0], b[0], [round(v) for v in a[1:]], [round(v) for v in b[1:]]))


hours, start = types.SimpleNamespace(pos=None), time.time() // 3600 * 3600
for n in range(600):
    warm, swing, wet, blows = rnd.uniform(-35, 34), rnd.choice((0, 2, 6, 14)), rnd.choice((0, 10, 40, 70, 80, 100)), rnd.choice((5, 40, 100))
    t, hours.hours = warm, []
    for i in range(24):
        t += rnd.uniform(-1, 1) * swing / 4
        hours.hours.append({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start + i * 3600)), "temp": round(t), "cond": "Snow", "wind": blows, "gust": blows + 20, "dir": "NW",
                            "pop": wet if rnd.random() < 0.7 else rnd.choice((0, wet // 2 // 10 * 10))})
    look_at(cm_weather.Hours, hours, *rnd.choice(((920, 330), (720, 300), (320, 250))), ("hours", n, wet))
# two days of tide, from a sheltered bay to the highest there are, twice a day or once
tides = types.SimpleNamespace(pos=None, HOURS=cm_weather.Tides.HOURS)          # only the drawing, no window
for n in range(300):
    apart, most, low, begin = rnd.choice((6.2, 12.4)), rnd.choice((0.3, 1.2, 3, 7, 15)), rnd.choice((-0.4, 0, 0.6)), time.time() - rnd.uniform(6, 18) * 3600
    tides.events = [(datetime.fromtimestamp(begin + i * apart * 3600), low + (most * rnd.uniform(0.6, 1) if i % 2 else most * rnd.uniform(0, 0.25)), "High" if i % 2 else "Low") for i in range(14)]
    look_at(cm_weather.Tides, tides, *rnd.choice(((920, 260), (720, 250), (320, 250))), ("tides", n, apart, most))
if bad:
    print(len(bad), "times one over another:", *bad[:14], sep="\n")
    sys.exit(1)
print("forecast tests: all passed")
