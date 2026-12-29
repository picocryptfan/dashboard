"""howto_build.py [FOLDER]: makes howto.json, what to do when something goes wrong on the road, on the water or at home, from official pages.
The text is by the National Weather Service and Ready.gov (United States government: free to pass on) and is kept word for word. Only whole
items are left out, those that hold for the United States alone. FOLDER: the pages as fetched before, so that nothing is fetched twice.
A section that isn't found ends it with an error: a page that changed is to be read by a person first."""
import html.parser
import json
import os
import re
import sys
import time
import urllib.request

import store

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "howto.json")
LEAVE = re.compile(r"FEMA|NOAA|\bEAS\b|Red Cross|images from", re.I)
FROM = {"weather.gov": "National Weather Service", "ready.gov": "Ready.gov"}
# key, title, page, where the section begins, where it ends, only the items with this (None: all)
CARDS = (
    ("stuck-in-snow", "Car stuck in snow", "weather.gov/safety/winter-during", r"^If your car gets stuck", r"^\+Inside", None),
    ("flooded-road", "Water on the road", "ready.gov/floods", r"^If you are under a flood warning", r"^After a Flood",
     r"six inches|barricades|Turn Around\. Don|bridges away|Stay inside your car"),
    ("fog", "Fog on the road", "weather.gov/safety/fog-driving", r"^If you must drive in foggy", r"^US Dept", None),
    ("line-on-car", "Power line on the car", "ready.gov/car", r"^Car Safety Tips", r"^Last Updated", r"power line falls"),
    ("cold-water", "Fallen into cold water", "weather.gov/safety/coldwater", r"^\+Take Action", r"^H\.E\.L\.P\.$", None),
    ("lightning-boat", "Lightning on the water", "weather.gov/safety/lightning-outdoors", r"^\+On the Water", r"^\+Scuba", None),
    ("lightning", "Lightning, no shelter", "weather.gov/safety/lightning-outdoors", r"^When a Safe Location is not", r"^\+Motorcyclist", None),
    ("snowstorm", "Outside in a snowstorm", "weather.gov/safety/winter-during", r"^\+Outside", r"^\+In Vehicles", None),
    ("power-cut", "No electricity", "ready.gov/power-outages", r"^Power Outage Tips", r"^How to Protect", None),
    ("generator", "Using a generator", "ready.gov/power-outages", r"^Generator Safety", r"^Returning After", None),
    ("no-heat", "No heating", "weather.gov/safety/winter-during", r"^If Your Heat Goes Out", r"^US Dept", None),
    ("safe-water", "Making water safe", "ready.gov/water", r"^There are many ways to treat", r"^Distillation$", None),
    ("wildfire", "Forest fire near", "ready.gov/wildfires", r"^Stay Safe During", r"^Returning Home", None),
    ("hurricane", "Hurricane", "ready.gov/hurricanes", r"^During a Hurricane", r"^(?:After|Returning|Associated|Additional)", None),
    ("tornado", "Tornado", "ready.gov/tornadoes", r"^During a Tornado", r"^(?:After|Returning|Associated|Additional)", None),
    ("earthquake", "Earthquake", "ready.gov/earthquakes", r"^During an Earthquake", r"^Protect Yourself|^After", None),
    ("skid", "Car skidding", "weather.gov/safety/winter-during", r"^\+In Vehicles", r"^If your car gets stuck", r"begin to skid"),
)


class Lines(html.parser.HTMLParser):
    """The page's text: (kind, text), kind 1 to 4 for a heading, 9 for an item of a list, 0 for the rest."""
    BLOCK = {"h1", "h2", "h3", "h4", "p", "li", "div", "td", "tr", "ul", "ol", "section"}
    NOT = {"script", "style", "nav", "form", "header", "footer", "aside", "button", "svg"}

    def __init__(self):
        super().__init__()
        self.out, self.buf, self.kind, self.off = [], [], 0, 0

    def flush(self):
        t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if t:
            self.out.append((self.kind, t))

    def handle_starttag(self, t, _a):
        self.off += t in self.NOT
        if t in self.BLOCK or t == "br":
            self.flush()
        if t in self.BLOCK:
            self.kind = int(t[1]) if t[0] == "h" and t[1:].isdigit() else 9 if t == "li" else 0

    def handle_endtag(self, t):
        self.off = max(0, self.off - (t in self.NOT))
        if t in self.BLOCK:
            self.flush()
            self.kind = 0

    def handle_data(self, d):
        if not self.off:
            self.buf.append(d)


def lines(page):
    p = Lines()
    main = re.search(r"<main.*?</main>", page, re.S)
    p.feed(main[0] if main else page)
    p.flush()
    return p.out


def section(ls, begin, end, only):
    """The items between two lines, word for word."""
    at = [i for i, (_k, t) in enumerate(ls) if re.search(begin, t, re.I)]
    for i in reversed(at):                  # a table of contents names it before
        stop = next((j for j in range(i + 1, len(ls)) if re.search(end, ls[j][1], re.I)), None)
        # sentences only: what has no full stop is a heading, a table or a button
        out = [t.replace("coveruntil", "cover until") for _k, t in ls[i + 1:stop] if re.search(r"[.!:?]$", t) and not LEAVE.search(t) and (not only or re.search(only, t))] if stop else []
        if out:
            return list(dict.fromkeys(out))
    return []


def main():
    have, pages, cards = sys.argv[1] if len(sys.argv) > 1 else None, {}, {}
    for key, title, page, begin, end, only in CARDS:
        if page not in pages:
            f = have and os.path.join(have, page.replace("/", "_") + ".html")
            if f and os.path.exists(f):
                with open(f, errors="replace") as h:
                    pages[page] = lines(h.read())
            else:
                time.sleep(1.5)
                with urllib.request.urlopen(urllib.request.Request("https://www." + page, headers={"User-Agent": store.UA}), timeout=30) as h:
                    pages[page] = lines(h.read().decode("utf-8", "replace"))
        items = section(pages[page], begin, end, only)
        if not items:
            sys.exit(f"{page}: the section {begin} isn't there as it was. Read the page before anything is changed.")
        cards[key] = {"title": title, "items": items, "from": FROM[page.split("/")[0]], "url": "https://www." + page}
    with open(OUT + ".new", "w") as f:
        json.dump({"date": time.strftime("%Y-%m-%d"), "cards": cards}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    os.replace(OUT + ".new", OUT)
    print(len(cards), "cards")


if __name__ == "__main__":
    main()
