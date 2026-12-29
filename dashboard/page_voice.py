"""What is said into the talk button when Claude can't be reached (no internet), or when it begins with "dashboard".

The usual things on the road are understood by rules, not by the language model: a rule doesn't invent a gas station. Real
questions are answered with what the offline library says, word for word. Nothing said here can transmit, delete,
send or end anything."""
import contextlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from gi.repository import GLib

import answers
import assistant
import commands
import desk
import feeds
import layers
import page_fuel
import places
import radio
import radios
import search
import tripwords
import voicenav
import units
from geo import dist_bearing

READER = os.path.expanduser("~/.local/share/claude-voice/speak_reply.py")
QUEUE = os.path.expanduser("~/.local/state/claude-voice/queue")
VOICE = os.path.expanduser("~/.local/share/gridsquare/venv-tts/bin/python")

_POLITE = r"^(?:(?:ok(?:ay)?|hey|hi|so|um+|uh|well|please|dashboard|computer|can you|could you|would you|will you|i need you to|i(?: would|'d) like (?:you )?to|" \
          r"i want (?:you )?to|help me|let's|just|please)[,.!]?\s+)+"
_FUEL = r"\b(?:gas|fuel|petrol|diesel|gasoline|fill up|glass station)\b"


def understand(text):
    """(what is wanted, about what) from spoken words."""
    t = re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip(" .!?,")
    t = re.sub(_POLITE, "", t + " ").strip(" .!?,")
    t = re.sub(r"[,.]? (?:please|for me|thanks|thank you|right now|now)$", "", t).strip(" .!?,")
    t = re.sub(r"\bwhat's\b", "what is", re.sub(r"\bwho's\b", "who is", t))
    if re.search(r"\b(mayday|distress|emergency|sos)\b", t):
        return "ask", text
    if re.search(r"\boverboard\b", t):
        return "overboard", ""
    if re.search(r"\b(?:propane|lpg|barbecue tank|bbq tank|diesel)\b", t) and re.search(r"\b(?:need|find|where|nearest|closest|next|get|low on|out of|looking|fill|filled|refill\w*|exchange|swap|trade|take me|stop|sells?|show)\b", t) \
            and not re.search(r"\b(?:engine|mechanic|repair|price|cost|what is|how (?:do|does|much|long))\b", t):
        return "gas", "diesel" if "diesel" in t else "exchange" if re.search(r"\b(?:exchange|swap|trade|new|full (?:one|tank|cylinder))\b", t) else "refill"
    t = tripwords.exit_number(t)
    m = tripwords.words(t)
    if m and not (m[0] in ("go", "drop") and (commands.order(t) or ("touch",))[0] != "touch"):
        return m
    if re.search(r"\b(?:skip|leave out|forget|cancel)\b.*\b(?:stop|gas|station|it)\b", t):
        return "skip", ""
    if re.search(r"\bclosed\b", t) and re.search(r"\b(?:gas|station|stop|it|one|place)\b|^(?:permanently |still )?closed$", t) and len(t.split()) < 10 \
            and not re.search(r"\b(?:road|highway|bridge|when|will|what time)\b", t):
        return "closed", "good" if re.search(r"\b(?:permanent\w*|for good|forever|for ever|shut down|gone)\b", t) else ""
    if re.search(r"\b(?:show|list|other|another|which|what)\b.*\b(?:gas|fuel) (?:stations|stops)\b", t) or re.search(r"\bgas stations\b.*\b(?:list|ahead|on the way)\b", t):
        return "stations", "gas"
    if re.search(r"\b(?:show|list|what are|see)\b.*\b(?:my|our|the planned) stops$", t):
        return "stations", "mine"
    if re.search(r"\b(?:show|list)\b.*\b(?:shops|stores)$", t):
        return "stations", "shops"
    if re.search(r"\b(?:show|list|other|another|which|what)\b.*\b(?:food|coffee|rest|hotel|motel|sleep)(?: area)? (?:stops|options|places)\b|\bplaces to (?:eat|sleep)\b|\b(?:show|list)\b.*\b(?:hotels|motels|inns)\b", t):
        return "stations", "coffee" if "coffee" in t else "rest" if re.search(r"\brest\b", t) else "sleep" if re.search(r"hotel|motel|\binns?\b|sleep", t) else "food"
    if re.fullmatch(r"(?:take me|bring me|go|drive|navigate) there|(?:yes )?(?:take me there|let's go(?: there)?)", t):
        return "there", ""
    m = re.match(r"how (?:far|long)(?: away)?(?: is it| is| until| till| to get)?(?: we(?:'re| are) at)?(?: to| until| till)? (?:the )?(.+)", t)
    if m and not re.search(r"\b(?:battery|there|left|arrive|trip|drive|go|last|remaining|destination)\b", m[1]):
        return "far", m[1]
    if (commands.order(t) or ("",))[0] == "saver":
        return commands.order(t)
    if "battery" in t:
        return "battery", ""
    if re.match(r"(?:go|switch|change|take me|back|open) ?(?:back )?(?:to )?", t) and (commands.order(t) or ("",))[0] in ("page", "base"):
        return commands.order(t)
    m = re.match(r"(?:change|set|make|switch) (?:the |my |our )?(?:main |final )?destination (?:to|be) (?:the |a |an )?(.+)", t) or \
        re.match(r"make (?:the )?(.+?) (?:the|my|our) (?:main |final |new )?destination$", t)
    if m:
        return "goal", "" if m[1] in ("it", "that", "this", "there") else m[1]
    m = re.match(r"(?:take me|bring me|drive(?: me)?|go|navigate|route|directions?|get me|stop|head|give me directions|change the directions?)(?: over)?(?: to| at| for) (?:the |a |an )?(.+)", t)
    if m:
        near = re.sub(r"^(?:nearest|closest|next) ", "", m[1])
        return ("gas", "") if re.search(_FUEL, near) and len(near.split()) < 4 else ("go", near)
    if any(p.search(t) for p, _ in commands.IDIOMS) and commands.order(t) and not re.search(r"\b(?:in|near|at|to) (?!eat|sleep|go|pee|see|a\b|the\b|this\b)[a-z]", t):
        return commands.order(t)
    m = re.match(r"(?:find|get|show|where|look|i want|i need|i'm hungry|is there)\b.*?\b(.+?) (?:near|at|by|close to|around|next to|in|from) (?:the )?(?:nearest |closest |next )?(.+)$", t)
    if m and not re.match(r"(?:me|here|us|my|our)\b", m[2]) and not commands.order(t):
        what = re.sub(r"^(?:me|for|some|is|are|can i|can we|i|we|there|a|an|the|get|find|buy|any|nearest|closest|\s)+\b\s*", "", m[1]).strip()
        if what:
            return ("near", what) if re.search(_FUEL, m[2]) or m[2] in ("store", "shop", "way", "route", "road") else ("near", what + " @ " + m[2])
    if not re.match(r"(?:take me|bring me) to\b|(?:where|find|is there)\b", t) or commands.order(t) and commands.order(t)[0] in ("wiki", "page", "road"):
        known = commands.order(t)
        if known:
            return known
    if re.search(_FUEL, t) and re.search(r"\b(?:need|find|where|nearest|closest|near|next|station|get|low on|out of|looking)\b", t):
        return "gas", ""
    m = re.match(r"(?:where(?:'s| is| are| can (?:i|we) (?:find|get|buy)(?: some)?)|find(?: me)?|search(?: for)?|look(?:ing)?(?: for| up)|show me|i need|we need|is there|are there)"
                 r" (?:the |a |an |any |some )?(?:nearest |closest |next |good )?(.+?)(?: (?:near(?:by| me| here| us)?|around here|close by|close to me|on the way|along the way))?$", t)
    if re.match(r"where(?: am i| are we)\b", t) or re.search(r"\bmy (?:position|location|coordinates)\b", t):
        return "where", ""
    if m:
        return "near", m[1]
    m = re.match(r"(?:the )?(?:nearest|closest) (.+)", t)
    if m:
        return "near", m[1]
    if re.search(r"\b(?:arriv\w*|eta|how (?:far|long|much (?:longer|further|farther))|when (?:will|do|are) we|are we there)\b", t):
        return "trip", ""
    if re.search(r"\bnext (?:turn|exit|direction|step)\b|\bwhich (?:way|exit)\b|\b(?:repeat|say) (?:the |that )?(?:direction|turn|again)", t):
        return "turn", ""
    if re.search(r"\bwhat time\b|\bthe time\b", t):
        return "time", ""
    return "ask", text


# what people ask for -> the kinds of places that usually have it
SOLD = [(re.compile(p, re.I), kinds, how) for p, kinds, how in (
    (r"\b(?:mars|chocolate|candy|snickers|kit ?kat|chips|snacks?|gum|pop|soda|coke|pepsi|water bottles?|bottled water|red bull|energy drinks?|jerky|cigarettes|smokes|ice)\b", ("fuel", "convenience"), "gas station or corner store"),
    (r"\b(?:inverter|12 ?v(?:olt)? \w+|phone (?:charger|cable|mount)|wiper\w*|motor oil|washer fluid|antifreeze|jumper cables|fuses?)\b", ("carparts", "fuel", "hardware"), "car parts store, gas station or hardware store"),
    (r"\b(?:batteries|flashlight|rope|tarp|screws|nails|tools?|duct tape)\b", ("hardware", "department"), "hardware store"),
    (r"\b(?:tylenol|advil|ibuprofen|aspirin|band ?aids?|bandages?|medicine|medication|cough drops|allergy pills)\b", ("pharmacy",), "pharmacy"),
    (r"\b(?:milk|bread|eggs|fruit|meat|cheese|vegetables)\b", ("supermarket", "convenience"), "grocery store"),
    (r"\b(?:hungry|bite to eat|something to eat|sandwich|breakfast|lunch|supper|dinner|poutine)\b", ("restaurant", "fastfood", "cafe"), "place to eat"),
    (r"\b(?:bait|fishing rod|tackle|ammo)\b", ("outdoor",), "outdoor store"),
    (r"\b(?:pee|bathroom|washroom|toilet|restroom)\b", ("toilets", "rest", "fuel"), "washroom, rest area or gas station"),
    (r"\b(?:sleep|bed|room for the night)\b", ("hotel",), "hotel or motel"))]


def find_place(what, me, way=()):
    """The place meant by some words: the nearest of a kind ("coffee"), or one with that name."""
    if " @ " in what:                                           # "a hotel @ edmundston"
        what, where = what.split(" @ ", 1)
        at = find_place(where, me)
        if not at:
            return None
        p = find_place(what, (at["lat"], at["lon"]))
        return p and {**p, "beside": at["title"], "apart": dist_bearing(p["lat"], p["lon"], at["lat"], at["lon"])[0]}
    what = {"quebec city": "quebec", "ville de quebec": "quebec", "st john": "saint john", "st john's": "st. john's", "montreal city": "montreal"}.get(what, what)
    for pattern, kinds, how in SOLD:
        if pattern.search(what):
            r = [x for x in search.near(list(kinds), me) if not re.search(r"h[oô]tel de ville|city hall", x["title"], re.I)]
            return r[0] and {**r[0], "sold": how} if r else None
    words = re.sub(r"\b(?:store|shop|place|stop|station)s?$", "", what).strip() or what
    for w in dict.fromkeys((what, words)):
        kinds = search.kinds_for(w)
        if kinds:
            r = search.near(kinds, me)
            if r:
                return r[0]
    if re.search(r"\b(?:exit|sortie) (?:number )?\d", what):
        found = search.exit_at(what, me, way)
        if len(found) > 1:                                      # one in each direction: the one we can drive to more directly
            def far(p):
                try:
                    return feeds.route([me, (p["lat"], p["lon"])])[0]["km"]
                except Exception:
                    return 9e9
            found.sort(key=far)
        return found[0] if found else None                      # anything else would be wrong
    c = search.corner(what, me)
    if c or re.search(r"\b(?:corner|intersection) (?:of|at)\b", what):
        return c
    m = re.fullmatch(r"(.+) (?:in|near) (.+)", what)
    if m and not re.search(r"\d", m[1]) and not search.street_in(what, me) and search.town_named(m[2], me):       # "tim hortons in drummondville"
        return find_place(f"{m[1]} @ {m[2]}", me)
    town = search.town_named(what, me) or search.street_in(what, me)
    if town:
        return town
    res = search.find(what, me, 12)[0]
    if not res:
        return None
    town = next((r for r in res if r["type"] in ("city", "town", "village", "City", "Town", "Village") and places.fold(r["title"]) == places.fold(what)), None)
    if town:                                                    # "Kelowna": not its airport
        return town
    if places.KINDS.get(res[0]["type"]):                # a shop: the nearest one that has the name
        same = [r for r in res if search.fits(places.fold(what), r) <= search.fits(places.fold(what), res[0]) + 0.3]
        return min(same, key=lambda r: r["km"])
    return res[0]


def spoken(answer):
    """Text as one would say it."""
    t = re.sub(r"\s*\[\d+(?:,\s*\d+)*\]", "", answer)
    t = t.replace("/km²", " per square kilometre").replace("km²", "square kilometres").replace("sq mi", "square miles")
    return re.sub(r"\s+", " ", re.sub(r"[*#`•]|^\s*[-\d]+[.)]\s", " ", t, flags=re.M)).strip()


def spoken_answer(q):
    """What the library itself says, word for word. The small model garbled first aid when it was asked, so it isn't asked."""
    r = answers.answer(q)
    text = re.sub(r"(?<![\w.])(\d{1,2}) (?=[A-Z])", r"\1. ", spoken(re.sub(r"\s*\([^)]*[ˈːə/][^)]*\)", "", r["text"])))
    if r["kind"] == "aid":
        return f"{r['title']}, from St John Ambulance. If it is serious, call 911 first. {text}"
    if r["kind"] == "howto":
        return f"{r['title']}, from the {r['from'].split(',')[0]}. In danger, call 911 first. {text}".replace("from the Ready.gov", "from Ready.gov")
    if r["kind"] == "library":
        return f"From {r['from'].split(', page')[0]}: {text}"
    more = "Ask Claude when there is internet, or look" if shutil.which("claude") else "Look"
    return f"I have no certain answer to that offline. {more} in the library when you have stopped."


def weather_words(d, when, name):
    """Environment Canada's words for now, tonight or tomorrow, with their age when they are old."""
    city = (d or {}).get("city")
    if not city:
        return ""
    old = (time.time() - d.get("fetched", 0)) / 3600
    age = f"This was saved {old:.0f} hours ago. " if old > 3 else ""
    ps, n = city.get("periods") or [], city.get("now") or {}
    if when == "now":
        seen = "" if n.get("temp") is None else (f"{n.get('cond') or ''}, {n['temp']:.0f} degrees".strip(", ") + (f", wind {n['wind']} kilometres an hour" if n.get("wind") else "")
                                                 + (f" gusting to {n['gust']}" if n.get("gust") else "") + ". ")
        then = f"{ps[0]['name']}: {ps[0].get('text') or ''}" if ps else ""
        return f"{age}{name or city['name']}: {seen}{then}".strip()
    if when == "tonight":
        p = next((p for p in ps[:3] if "night" in p["name"].lower()), None)
    else:
        first = next((i for i, p in enumerate(ps) if "night" in p["name"].lower()), 0)
        p = ps[first + 1] if len(ps) > first + 1 else None
    return f"{age}{name or city['name']}, {p['name']}: {p.get('text') or ''}" if p else ""


def grid_words(forecast, at, when, name):
    """From the saved weather map, when there is no city forecast."""
    t = time.time() + {"now": 0, "tonight": 8 * 3600, "tomorrow": 24 * 3600}[when]
    d = forecast.at(*at, t)
    if "wind" not in d:
        return ""
    rain = f", rain {d['rain']:.1f} millimetres an hour" if d.get("rain", 0) >= 0.1 else ""
    snow = f", snow {d['snow']:.1f} centimetres an hour" if d.get("snow", 0) >= 0.05 else ""
    return f"{name or 'Here'}, from the saved weather map: wind {d['wind']:.0f} kilometres an hour" + (f", gusts {d['gust']:.0f}" if d.get("gust", 0) > d["wind"] + 5 else "") + rain + snow + "."


class SpokenAsk:
    spoken_place = None
    spoken_busy = False
    told_last = ""

    def tell(self, text, keep=True):
        """Say an answer. With a headset through the voice that lets directions go first and stops when the user speaks."""
        if keep:
            self.told_last = text
        self.toast(text if len(text) < 140 else text[:137] + "…")
        if os.path.exists(READER) and "bluez_card." in subprocess.run(["pactl", "list", "cards", "short"], capture_output=True, text=True).stdout:
            os.makedirs(QUEUE, exist_ok=True)
            name = f"{time.time():.3f}"
            with open(os.path.dirname(QUEUE) + "/" + name, "w") as f:
                f.write(text)
            os.replace(os.path.dirname(QUEUE) + "/" + name, QUEUE + "/" + name)
            subprocess.Popen([VOICE, "-W", "ignore", READER, "--say"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, cwd="/")
        else:
            self.speaker.say(text)

    def heard(self, text):
        text = re.sub(r"^\W*(?:(?:hey|ok|okay|a|the|and|uh|um|so)\W+)*dash ?board\b[\s,.:!]*", "", text, flags=re.I)
        if self.spoken_answered(text):
            return
        what, about = understand(text)
        if what in ("gas", "skip"):
            if what == "skip" and not self.fuel_leg():
                self.tell("There is no stop to leave out.")
            elif what == "gas" and self.fuel_leg() and self.fuel_leg().get("what", "gas") == "gas" and (self.fuel_leg().get("stop") or "gas") == (about or "gas"):
                self.tell(f"We are already on the way to {self.fuel_leg()['name']}.")
            elif what == "gas" and self.fuel_leg():
                stop = about or "gas"
                self.fuel_choices(1, lambda found: self.add_stop(found[0][0]["lat"], found[0][0]["lon"], found[0][0]["name"], "gas", stop) if found
                                  else self.tell(f"I found no {page_fuel.SPOKEN[stop][1]}."), stop)
            else:
                self.on_gas(about or "gas")
        elif what == "closed":
            at = self.fuel_here()
            if at:
                self.tell(f"{at[2]} is marked as closed{' for good' if about else ''}." + (" Looking for the next one." if self.fuel_leg() else ""))
                self.mark_closed(*at, good=bool(about))
            else:
                self.tell("I don't know which station you mean. Touch Stops and mark it in the list.")
        elif what == "stations":
            self.open_fuel(about)
            if about == "mine":
                self.tell(self.stops_said())
        elif what in ("order", "drop", "swap"):
            self.spoken_order(what, about, text)
        elif what == "go" and about == "?":
            self.ask_place("")
        elif what in ("goal", "go") and about in ("", "it"):
            if self.spoken_place:
                self.spoken_found(what, about, text, self.spoken_place, None)
            else:
                self.tell("I don't know which place you mean. Say, for example, change the destination to Montreal.")
        elif what in ("near", "go", "far", "goal"):
            self.spoken_find(what, about, text)
        elif what == "there":
            if self.spoken_place:
                self.spoken_go(self.spoken_place)
            else:
                self.tell("I don't know which place you mean. Say, for example, take me to a Tim Hortons.")
        elif what == "ask":
            self.spoken_question(about)
        elif hasattr(self, "do_" + what):
            say = getattr(self, "do_" + what)(about)
            if say:
                self.tell(say, keep=what != "again")
        else:
            self.tell(getattr(self, "tell_" + what)())

    # ------------------------------------------------------------------ what the dashboard knows
    def tell_battery(self):
        st = feeds.battery_status()
        h = self.bat_hours
        if st.get("bat_pct") is None:
            return "I can't read the battery."
        if st.get("ac"):
            return f"The battery is at {st['bat_pct']} percent and plugged in."
        return f"The battery is at {st['bat_pct']} percent" + (f", which should last about {voicenav.hours(h * 3600).replace(' h ', ' hours ').replace(' min', ' minutes')}." if h else ".")

    def tell_where(self):
        if not self.me:
            return "I have no GPS position yet."
        t = search.town_at(*self.me)
        near = f"We are {'in' if t[1] < 2 else voicenav.say_dist(t[1] * 1000) + ' from'} {t[0]}. " if t else ""
        return near + f"The position is {abs(self.me[0]):.4f} {'north' if self.me[0] >= 0 else 'south'}, {abs(self.me[1]):.4f} {'west' if self.me[1] < 0 else 'east'}."

    def tell_time(self):
        return time.strftime("It is %H:%M.")

    def tell_trip(self):
        t = self.trip_now
        if not (self.guiding and t):
            return "There are no directions running."
        from page_guide import clock
        name = (self.goal or (0, 0, None))[2]
        name = name if isinstance(name, str) else (name.get("title") or name.get("name")) if isinstance(name, dict) else None
        left = voicenav.hours(t["left_s"]).replace(" h ", " hours ").replace(" min", " minutes")
        return f"{voicenav.say_dist(self.left_km * 1000)}{f' to {name}' if name else ''}, about {left}. We should arrive at {clock(time.time() + t['left_s'], self.zone)}."

    def tell_turn(self):
        if not self.guiding:
            return "There are no directions running."
        return f"In {self.gdist_lbl.get_text()}: {self.gtext_lbl.get_text()}"

    # ------------------------------------------------------------------ orders (commands.py); what they return is said
    def do_help(self, _):
        return ("You can say: find me gas, or a hotel near Kingston. Take me there. How far is it to Ottawa. When will we arrive. What is the weather tomorrow. Show the satellite map. "
                "Turn on the radar. Zoom in. Night mode. Brightness fifty percent. Mark this spot. Start recording my track. Listen to channel sixteen. Tell me about the Titanic. "
                "Or ask for first aid. Transmitting, sending, deleting and ending directions I only do by touch.")

    def do_again(self, _):
        return self.told_last or "I haven't said anything yet."

    def do_quiet(self, _):
        return ""                       # pressing the talk button has silenced it already

    def do_touch(self, _):
        return "I don't do that by voice: transmitting, sending, deleting, ending directions and switching off need your finger on the screen."

    def do_overboard(self, _):
        if not self.nav.mob:
            self.on_mob()
        return ("Man overboard is marked, and the map leads back to it. Throw something that floats, and keep one person pointing at them. "
                "Call Mayday on marine V H F channel 16, or press the red distress button on the radio.")

    def do_page(self, page):
        self.go_page(page)
        return "Here it is."

    def do_base(self, base):
        self.go_page("map")
        self.set_base(base)
        return {"street": "Street map.", "topo": "Topo map.", "marine": "Marine chart.", "satellite": "Satellite map.", "online": "Online map."}[base]

    def do_layer(self, which):
        key, on = which
        if on:
            self.go_page("map")
        if on and layers.get_it(key):               # nothing to show: say so instead of "it's on the map"
            return layers.get_it(key)
        self.set_layer(key, on)
        return "It's on the map." if on else "It's off the map."

    def do_zoom(self, by):
        self.go_page("map")
        self.map.zoom_at(by)
        return "Zoomed in." if by > 0 else "Zoomed out."

    def do_course_up(self, on):
        self.cup_btn.set_active(on)
        return "The map turns with us." if on else "North is up."

    def do_follow(self, _):
        self.go_page("map")
        if not self.me:
            return "I have no GPS position yet."
        self.on_me()
        self.follow_btn.set_active(True)
        return "The map follows us."

    def do_colours(self, k):
        self.set_look("map_colours", k)
        return {"dark": "Night colours.", "light": "Day colours.", "auto": "The colours follow the sun."}[k]

    def do_mute(self, on):
        self.mute_btn.set_active(on)
        return "The spoken directions are off. Say unmute to bring them back." if on else "The spoken directions are on."

    def do_brightness(self, v):
        now = desk.light()
        if now is None:
            return "I can't reach the screen's brightness."
        v = max(10, min(100, now + (20 if v == "+" else -20) if isinstance(v, str) else v))
        return f"Brightness {v} percent." if desk.set_light(v) else "I can't change the screen's brightness."

    def do_volume(self, v):
        def pactl(*a):
            return subprocess.run(["pactl", *a], capture_output=True, text=True, timeout=5).stdout
        sink = next((x.split("\t")[1] for x in pactl("list", "sinks", "short").splitlines() if "bluez_output" in x), "@DEFAULT_SINK@")
        m = re.search(r"(\d+)%", pactl("get-sink-volume", sink))
        now = int(m[1]) if m else 50
        top = 90 if sink.startswith("bluez") else 100               # at its loudest the headset beeps
        v = max(10, min(top, now + (10 if v == "+" else -10) if isinstance(v, str) else v))
        pactl("set-sink-volume", sink, f"{v}%")
        return f"Volume {v} percent."

    def do_mark(self, name):
        if not self.me:
            return "I have no GPS position yet."
        w = self.nav.add_waypoint(*self.me, name=name[:1].upper() + name[1:] if name else None)
        self.map.queue_draw()
        return f"Marked as {w['name']}."

    def do_record(self, how):
        n = self.nav
        if how == "start":
            if n.recording:
                return "The track is being recorded already."
            self.rec_btn.set_active(True)
            return "Recording our track." if n.recording else "I couldn't start the recording."
        if not n.recording:
            return "No track is being recorded."
        if how == "stop":
            self.rec_btn.set_active(False)
            return "The track is saved."
        if (how == "pause") != bool(n.paused):
            self.on_rec_pause()
        return "The recording is paused." if n.paused else "The recording goes on."

    def do_tune(self, what):
        if not self.radios_there():
            return "There is no receiver connected. Ask me for the frequency of a channel, that works without one."
        m = re.fullmatch(r"(\d{1,4}(?:\.\d+)?)(?: ?(?:mhz|megahertz))?", what)
        if m and float(m[1]) >= 0.5 and ("." in m[1] or float(m[1]) > 30):
            mhz, name = float(m[1]), None
            mode = "wbfm" if 87.5 <= mhz <= 108 else "am" if 118 <= mhz < 137 else "fm"
        else:
            hits = [f for f in assistant.search_freqs(what, 6) if f.get("full") and f.get("mode") not in (None, "", "none")]
            m = re.fullmatch(r"channel (\d+)", what)
            if m and len(hits) > 1:                             # marine, CB and GMRS all count their channels from 1
                if m[1] != "16":
                    return f"Marine, CB or GMRS? Say, for example, listen to marine channel {m[1]}."
                hits = [f for f in hits if f["title"].startswith("Ch ")]
            hit = hits[0] if hits else None
            if not hit:
                return f"I found no channel called {what} in the frequency list."
            mhz, mode, name = hit["mhz"], hit["mode"], hit["title"].split(" · ")[0]
        dev = self.radio_for("listen", mhz * 1e6)               # by voice nobody is asked which radio
        if not dev:
            return self.radio_why
        self.go_page("sdr")
        self.on_listen(int(round(mhz * 1e6)), mode, dev)
        if dev == "rig" or dev in radios.connected:
            return f"{radios.The(dev)} goes to {name + ', ' if name else ''}{mhz:g} megahertz. You hear it on the radio itself."
        return f"Listening to {name + ', ' if name else ''}{mhz:g} megahertz."

    def do_saver(self, on):
        self.set_saver(on)
        return ("Long trip mode is on. " + ("The screen goes dark after a minute, and comes on when you touch it or when I have something to say. " if self.darkens else "The screen is dimmed. ") +
                "Your position, the track and the directions go on.") if on else "Long trip mode is off. Everything is as before."

    def do_cam(self, on):
        return self.cam_record(on)

    def do_keep(self, _):
        return self.cam_keep()

    def do_photo(self, name):
        return self.cam_photo(name[:1].upper() + name[1:] if name else None)

    def do_untune(self, _):
        self.on_sdr_job("off")
        return "The receiver is off."

    def do_sun(self, which):
        if not self.me:
            return "I have no GPS position yet."
        t = radio.sun_events(*self.me).get(which)
        return (f"The {which} {'was' if t < time.time() else 'is'} at {time.strftime('%H:%M', time.localtime(t))} here today." if t else f"There is no {which} here today.")

    def do_limit(self, _):
        r = self.matcher.road
        limit, v = r and r["limit"], (self.speed or 0) * 3.6
        if not limit:
            return "The map has no speed limit for this road. Go by the signs."
        return f"The map says {units.say_speed(limit / 3.6)} here. We are doing {units.speed(v / 3.6)[0]:.0f}. The signs count, not the map."

    def do_speed(self, _):
        return units.say_speed(self.speed or 0) + "." if self.me else "I have no GPS position yet."

    def do_unit(self, which):
        self.set_unit(*which)
        return {"mi": "Distances are in miles.", "km": "Distances are in kilometres.", "ft": "Heights are in feet.", "m": "Heights are in metres."}[which[1]]

    def do_altitude(self, _):
        return f"About {units.say_height(self.alt)} above the sea." if self.alt is not None else "I don't know our altitude yet."

    def do_heading(self, _):
        from geo import compass_point
        names = dict(N="north", S="south", E="east", W="west")
        return f"We are heading {' '.join(names[c] for c in compass_point(self.course))}." if self.course is not None and self.moving() else "We are standing still."

    def do_road(self, _):
        r = self.matcher.road
        return f"This is {r['name']}." if r and r["name"] else "The map has no name for this road."

    def do_wiki(self, name):
        def work():
            try:
                a = answers.article(name)
            except Exception:
                sys.excepthook(*sys.exc_info())
                a = None
            GLib.idle_add(lambda: self.tell(f"From Wikipedia, {a[0]}. {a[1]}" if a else f"I found no clear article about {name} in the offline encyclopedia.") and False)
        threading.Thread(target=work, daemon=True).start()

    def do_about(self, name):
        """What is …: the frequency list and the first aid cards may know it better than the encyclopedia."""
        if answers.first_aid(name) or assistant.direct_answer(name, assistant.search_freqs(name, 6)):
            self.spoken_question(name)
        else:
            self.do_wiki(name)

    def do_weather(self, which):
        where, when = which
        if not where and not self.me:
            return "I have no GPS position yet."
        me = self.me

        def work():
            text = "I have no forecast for there."
            try:
                p = find_place(where, me or (45.42, -75.70)) if where else None
                at = (p["lat"], p["lon"]) if p else me
                if where and not p:
                    text = f"I don't know where {where} is."
                else:
                    d = self.weather.data if not p and not self.weather.away(*me) else None
                    if p:
                        k = self.weather.key(*at)
                        self.weather.look(*at)
                        for _ in range(24):
                            if self.weather.looking.get(k) != "":
                                break
                            time.sleep(0.25)
                        d = self.weather.elsewhere.get(k)
                    text = weather_words(d, when, p["title"] if p else None) or grid_words(self.forecast, at, when, p["title"] if p else None) or text
            except Exception:
                sys.excepthook(*sys.exc_info())
            GLib.idle_add(lambda: self.tell(text) and False)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ places
    def spoken_find(self, what, about, text):
        if not self.me:
            self.tell("I have no GPS position yet.")
            return
        me, opts = self.me, dict(self.route_opts())
        heading = self.course if self.moving() and (self.speed or 0) > 4 else None
        way = self.route["shape"][::10] if self.guiding and self.route and self.route.get("shape") else ()

        def work():
            p = r = None
            try:
                same = search.same_address(about.split(" @ ")[0], me) if re.match(r"\d", about) and what in ("go", "order", "goal", "far") else []
                if len(same) > 1 and same[0]["km"] > 12:            # none of them is where we are: ask
                    GLib.idle_add(lambda: self.spoken_which(what, about, text, same, False) and False)
                    return
                if same and same[0].get("guess"):
                    GLib.idle_add(lambda: self.spoken_which(what, about, text, same, False) and False)
                    return
                if same:
                    p = {**same[0], "title": same[0]["title"] + (f", {same[0]['town']}" if same[0]["town"] and len(same) > 1 else "")}
                    r = feeds.route([me, (p["lat"], p["lon"])], opts=opts, heading=heading, off_highway=True)[0] if what == "far" else None
                    GLib.idle_add(lambda: (self.spoken_found(what, about, text, p, r), len(same) > 1 and self.spoken_which(what, about, text, same, True)) and False)
                    return
                p = find_place(about.split(" @ ")[0] if what == "order" else about, me, way)
                r = p and feeds.route([me, (p["lat"], p["lon"])], opts=opts, heading=heading, off_highway=True)[0]
            except Exception:
                sys.excepthook(*sys.exc_info())
            GLib.idle_add(lambda: self.spoken_found(what, about, text, p, r) and False)
        threading.Thread(target=work, daemon=True).start()

    def in_turn(self, do, *a):
        """The last order is still being worked out: this one comes after it, not never. True: it waits."""
        if not self.fuel_busy:
            return False
        end = time.monotonic() + 40

        def again():
            if self.fuel_busy and time.monotonic() < end:
                return True
            if self.fuel_busy:
                self.tell("I am still working out the last stop. Please say it again in a moment.")
            else:
                do(*a)
            return False
        GLib.timeout_add(300, again)
        return True

    def spoken_found(self, what, about, text, p, r):
        if p and what in ("goal", "order", "go") and self.in_turn(self.spoken_found, what, about, text, p, r):
            return
        if not p:
            if what == "near":
                self.spoken_question(text)
            else:
                self.tell(f"I didn't find {about.split(' @ ')[0]}.")
            return
        self.spoken_place = p
        if what in ("goal", "order", "go"):
            self.unsure_of(p)
        if what == "goal":
            self.spoken_goal(p)
            return
        if what == "order":
            items = self.trip_list()
            new = {"lat": p["lat"], "lon": p["lon"], "name": p["title"], "what": "stop", "stop": None}
            order = tripwords.moved([m["name"] for m in items] + [p["title"]], len(items), about.split(" @ ")[1])
            if order is None:
                self.tell("I don't see that place among your stops.")
            else:
                self.set_trip([[*items, new][k] for k in order], new)
            return
        if what == "go":
            self.spoken_go(p)
            return
        km = r["km"] if r else dist_bearing(*self.me, p["lat"], p["lon"])[0]
        way = f"{voicenav.say_dist(km * 1000)} by road, about {voicenav.hours(r['s']).replace(' h ', ' hours ').replace(' min', ' minutes')}" if r else f"{voicenav.say_dist(km * 1000)} in a straight line"
        note = f"I don't know what shops have on their shelves, but the nearest {p['sold']} is " if p.get("sold") and p["sold"].split(",")[0] not in ("place to eat", "washroom", "hotel or motel") else ""
        beside = f", {voicenav.say_dist(p['apart'] * 1000)} from {p['beside']}" if p.get("beside") else ""
        self.tell(f"{note}{p['title']}{beside}: {way}. " + ("The map does not know that house number. " if p.get("street_only") and not p.get("no_number") else "") + "Say take me there, and I will.")

    # ------------------------------------------------------------------ the stops of the trip
    def stops_said(self):
        if not self.guiding:
            return "There is no trip running."
        items, now = self.trip_list(), getattr(self, "trip_now", None)
        times = self.arrivals(now["left_s"], getattr(self, "left_km", 0)) if now else []
        if len(items) < 2:
            return f"There are no stops. We are going to {items[0]['name']}." if items else "There are no stops."
        out = []
        for i, m in enumerate(items):
            s = times[i][1] if i < len(times) else None
            out.append(("First " if not i else "then ") + m["name"] + (f", in {voicenav.hours(s).replace(' h ', ' hours ').replace(' min', ' minutes')}" if s is not None else ""))
        return ", ".join(out) + "."

    def ask_place(self, where):
        self.place_for = time.monotonic(), where
        with contextlib.suppress(OSError), open(self.ASKING, "w"):
            pass
        self.tell("Which place should be the last stop?" if where == "last" else f"Which place should be stop {where}?" if where else "Where do you want to stop?")

    def spoken_order(self, what, about, text):
        """Moves, leaves out or swaps stops; one that isn't on the trip yet is looked up and put there."""
        if not (self.guiding and not self.sim and self.route and self.route_kind(self.route) == "road"):
            if what == "order":
                self.spoken_find("go", about.split(" @ ")[0], text)
            else:
                self.tell("There is no trip running.")
            return
        if self.in_turn(self.spoken_order, what, about, text):
            return
        items = self.trip_list()
        names = [m["name"] for m in items]
        if about.startswith("? @ "):
            self.ask_place(about[4:])
            return
        if what == "swap":
            if len(items) < 2:
                self.tell("There is only one place on this trip.")
            else:
                self.set_trip(items[::-1])
            return
        if what == "drop":
            i = tripwords.match(about, names)
            if i is None:
                self.tell(f"I don't see {about} among your stops. {self.stops_said()}")
            elif len(items) < 2:
                self.tell("That is the only place on this trip. To end the directions, touch End twice.")
            else:
                self.set_trip(items[:i] + items[i + 1:])
            return
        name, where = about.split(" @ ")
        i = tripwords.match(name, names) if name != "it" else None
        if name == "it":
            last = getattr(self, "stop_touched", None)
            i = next((i for i, m in enumerate(items) if last and dist_bearing(m["lat"], m["lon"], *last)[0] < 0.1), None)
            if i is None and not self.spoken_place:
                self.tell("I don't know which stop you mean. Say its name.")
                return
        if i is not None:
            order = tripwords.moved(names, i, where)
            if order is None:
                self.tell(f"I don't see {where.split(' ', 1)[1]} among your stops.")
            else:
                self.set_trip([items[k] for k in order], items[i])
        elif name == "it":
            self.spoken_found("order", about, text, self.spoken_place, None)
        else:
            self.spoken_find("order", about, text)

    ASKING = os.path.expanduser("~/.local/state/claude-voice/asking")       # the talk button sends short answers here while it is fresh
    ASK_S = 90

    def spoken_which(self, what, about, text, same, taken):
        """The same address is in several towns. taken: the nearest is where we are, and was used."""
        self.choice = (time.monotonic(), what, about, text, same, taken)
        with contextlib.suppress(OSError), open(self.ASKING, "w"):
            pass
        towns = [f"{r['town'] or r['region']}, {voicenav.say_dist(r['km'] * 1000)}" for r in same]
        if same[0].get("guess"):
            self.tell(f"I can't find that street in {same[0]['town']}. Did you mean {same[0]['title']}? Say yes or no.")
        elif taken:
            self.tell(f"I took the closest one, in {same[0]['town']}. There is also one in " + ", and one in ".join(towns[1:4]) + ". To change it, say the town.")
        else:
            self.tell(f"{same[0]['title']} is in {len(same)} towns. " + " ".join(f"{i + 1}: {t}." for i, t in enumerate(towns)) + " Which one?")

    def spoken_answered(self, text):
        """An answer to spoken_which, or to "which place?". True: it was one."""
        where, self.place_for = getattr(self, "place_for", None), None
        if where and time.monotonic() - where[0] < self.ASK_S and len(text.split()) < 10 and understand(text)[0] in ("ask", "near"):
            with contextlib.suppress(OSError):
                os.unlink(self.ASKING)
            name = tripwords.digits(re.sub(r"^(?:in|at|to|the|a|add|stop|it's|um+|uh+) ", "", text.lower().strip(" .!?")))
            self.heard(f"add {name} as stop number {where[1]}" if where[1] != "last" and where[1] else f"add {name} as the last stop" if where[1] else f"add a stop at {name}")
            return True
        choice, self.choice = getattr(self, "choice", None), None
        with contextlib.suppress(OSError):
            os.unlink(self.ASKING)
        if not choice or time.monotonic() - choice[0] > self.ASK_S:
            return False
        _t, what, about, said, same, taken = choice
        if len(same) == 1:                      # yes or no
            word = re.sub(r"\W+", " ", text.lower()).strip()
            if re.match(r"(?:no|nope|nah|not)\b", word):
                self.tell("Okay. Please say it again.")
                return True
            i = 0 if re.match(r"(?:yes|yeah|yep|yup|correct|right|sure|ok|okay|exactly|that's it|that is)\b", word) else None
        else:
            i = tripwords.chosen(text, [r["town"] or r["region"] for r in same])
        if i is None:
            return False
        p = {**same[i], "title": f"{same[i]['title']}, {same[i]['town']}"}
        self.spoken_place = p
        items = self.trip_list() if taken else []
        old = next((k for k, m in enumerate(items) if dist_bearing(m["lat"], m["lon"], same[0]["lat"], same[0]["lon"])[0] < 0.1), None)
        if taken and not i:
            self.tell("Good, it stays that one.")
        elif old is not None:                   # in its place
            self.unsure_of(p)
            new = {**items[old], "lat": p["lat"], "lon": p["lon"], "name": p["title"]}
            self.set_trip([*items[:old], new, *items[old + 1:]], new)
        elif what == "far":
            self.spoken_place = p
            self.tell(f"{p['title']}: {voicenav.say_dist(p['km'] * 1000)} in a straight line. Say take me there, and I will.")
        else:
            self.spoken_found(what, about, said, p, None)
        return True

    def unsure_of(self, p):
        """The map doesn't have the house number: say so now, show it in the list of stops, and say it again on arrival."""
        t = search.unsure(p)
        if t:
            self.set_state("unsure", [*[u for u in self.state.get("unsure", []) if dist_bearing(u[0], u[1], p["lat"], p["lon"])[0] >= 0.02][-19:],
                                      [p["lat"], p["lon"], "" if p.get("no_number") else p["title"].split(" ")[0]]])
            self.tell(t)

    def unsure_at(self, lat, lon):
        """The number that isn't on the map, of a stop there; None: all is well."""
        return next((u[2] for u in self.state.get("unsure", []) if dist_bearing(u[0], u[1], lat, lon)[0] < 0.02), None)

    def spoken_goal(self, p):
        if self.guiding and not self.sim and self.route and self.route_kind(self.route) == "road":
            self.set_goal(p["lat"], p["lon"], p["title"])
        else:
            self.stop_at(p["lat"], p["lon"], p["title"])

    def spoken_go(self, p):
        self.add_stop(p["lat"], p["lon"], p["title"])       # the first one, or one more

    # ------------------------------------------------------------------ questions for the library and the model
    def spoken_question(self, q):
        q = commands.digits(q)
        if self.spoken_busy or self.ask_busy:
            self.tell("I'm still working on your last question.")
            return
        self.spoken_busy = True

        def work():
            try:
                a = assistant.direct_answer(q, assistant.search_freqs(re.sub(r"\b(?:do|does|use|using|used|for|talk|on)\b", " ", q), 6)) or spoken_answer(q)
            except Exception:
                sys.excepthook(*sys.exc_info())
                a = "The onboard assistant couldn't answer that."

            def done():
                self.spoken_busy = False
                me = f" Your position is {abs(self.me[0]):.4f} north, {abs(self.me[1]):.4f} west." if a.startswith("EMERGENCY") and self.me else ""
                self.tell(spoken(a) + me)
            GLib.idle_add(lambda: done() and False)
        threading.Thread(target=work, daemon=True).start()
