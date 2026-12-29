"""Answers from the offline library, word for word, or none.

No language model writes here: the small one garbled first aid, and picking the right passage took it 25 seconds and it picked badly.
First come the first aid cards (St John Ambulance), found by rules; then passages of the guides and the encyclopedia, but only
when every word that matters in the question is there and the passage is about just that. Otherwise the answer is that there is none."""
import html
import json
import os
import re
import sqlite3
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import assistant

GUIDES = os.path.expanduser("~/.local/share/gridsquare/guides.db")
# (book, how much it is trusted, for which questions)
BOOKS = (("wikipedia_en_medicine", 1.0, None), ("ifixit", 0.8, r"fix|repair|replace|change|remove|install|tire|brake|engine|phone|laptop|battery|screen|broken"),
         ("mechanics.stackexchange", 0.8, r"car|truck|engine|tire|brake|oil|coolant|battery|start|overheat|noise|leak|fuse|alternator|transmission|gear|light|jump|vehicle"),
         ("ham.stackexchange", 0.9, r"antenna|radio|ham|repeater|swr|coax|frequency|band|dipole|qso|rig|transmit|sdr|aprs|propagation"),
         ("wikivoyage", 0.7, r"visit|travel|see in|things to do|town|city|museum|hike|park|stay"), ("wikipedia_en_all", 0.7, None))
SAME = {"tire": "tyre", "flat": "puncture", "purify": "disinfect", "clean": "disinfect", "drink": "drinking", "bleeding": "hemorrhage", "stroke": "stroke",
        "heart": "cardiac", "broken": "fracture", "bone": "fracture", "bite": "bites", "poison": "poisoning", "shelter": "shelters", "cold": "hypothermia",
        "cpr": "resuscitation", "choke": "choking", "faint": "fainting", "overheat": "overheating", "jump": "jumpstart"}
FILLER = set("a an the is are was were be been do does did how what which who whom whose where when why can could should would will i we you he she they it me my our your "
             "to of in on at for with from by and or if about into get got have has had there this that these those some any somebody someone tell show find please make best way "
             "treat treatment give need want know explain mean use using".split())
_local = threading.local()


def terms(q):
    """The words of a question that matter."""
    ws = re.findall(r"[a-z0-9][a-z0-9'-]*", q.lower().replace("’", "'"))
    return list(dict.fromkeys(w for w in ws if w not in FILLER and (len(w) > 2 or w.isdigit())))


def _quoted(w):
    return '"' + w.replace('"', "") + '"'


def from_guides(q, most=8):
    if not os.path.exists(GUIDES):
        return []
    if not hasattr(_local, "db"):
        _local.db = sqlite3.connect(f"file:{GUIDES}?mode=ro", uri=True)
    ws = terms(q)
    if not ws:
        return []
    each = ["(" + " OR ".join(_quoted(x) for x in {w, SAME.get(w, w)}) + ")" for w in ws]
    out, seen = [], set()
    for query in (" AND ".join(each), " OR ".join(each)):
        for t, h, x, b, f, p, s, row in _local.db.execute("SELECT title, heading, text, book, file, page, bm25(guide, 3.0, 5.0, 1.0), rowid FROM guide WHERE guide MATCH ? "
                                                     "ORDER BY 7 LIMIT ?", (query, most)):
            if (f, p, x[:40]) not in seen:
                seen.add((f, p, x[:40]))
                out.append({"title": t, "heading": h, "text": x, "score": -s, "url": f"{assistant.KIWIX}/content/{b}/files/{urllib.parse.quote(f)}#page={p}", "page": p, "kind": "doc", "row": row})
        if len(out) >= most:
            break
    return out[:most]


def _paragraphs(page):
    """[(heading, text)] of an article."""
    page = re.sub(r"(?is)<(script|style|head|nav|footer|table|sup|figure|aside)\b.*?</\1>", " ", page)
    out, head = [], ""
    for tag, body in re.findall(r"(?is)<(h[1-4]|p|li|dd)\b[^>]*>(.*?)</\1>", page):
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body))).strip()
        t = re.sub(r"\s+([.,;:)])", r"\1", t)
        if tag[0].lower() == "h":
            head = t[:80]
        elif len(t) > 40 or tag.lower() == "li" and len(t) > 12:
            if tag.lower() == "li" and out and out[-1][0] == head and len(out[-1][1]) < 700:
                out[-1] = (head, out[-1][1].rstrip(" .;") + ". " + t)
            else:
                out.append((head, t))
    return out


def names():
    if not hasattr(names, "all"):
        try:
            names.all = [f[:-4] for f in os.listdir(os.path.expanduser("~/Kiwix")) if f.endswith(".zim")]
        except OSError:
            names.all = []
    return names.all


def from_book(q, begin, trust, pages=3):
    book = next((n for n in names() if n.startswith(begin)), None)
    ws = terms(q)
    if not book or not ws:
        return []
    try:
        x = assistant._get(f"{assistant.KIWIX}/search?books.name={urllib.parse.quote(book)}&pattern={urllib.parse.quote(' '.join(ws))}&format=xml&pageLength={pages}", 8).decode()
    except Exception:
        return []
    out = []
    for rank, (title, link) in enumerate(re.findall(r"(?s)<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>", x)):
        title = html.unescape(title)
        if "/tagged/" in link or title.startswith("Highest Voted"):
            continue
        try:
            ps = _paragraphs(assistant._get(assistant.KIWIX + html.unescape(link), 8).decode("utf-8", "replace"))
        except Exception:
            continue
        lt = title.lower()
        for k, (h, t) in enumerate(ps):
            low = (h + " " + t).lower()
            hit = sum(1.0 for w in ws if w[:6] in low or SAME.get(w, w)[:6] in low)
            head = sum(0.8 for w in ws if w[:6] in lt) + sum(0.6 for w in ws if w[:6] in h.lower())
            how = 0.7 if re.search(r"treat|first aid|manage|steps|method|how to|prevent", h, re.I) else 0.25 if k == 0 else 0
            if hit + head >= max(1, len(ws) * 0.6):
                out.append({"title": title, "heading": h, "text": t[:1100], "score": trust * (hit + head + how) / (len(ws) * 1.6) - 0.05 * rank, "url": assistant.KIWIX + html.unescape(link), "page": None, "kind": "doc"})
    out.sort(key=lambda d: -d["score"])
    return out[:3]


def from_own(q):
    """From the user's own documents."""
    import owndocs
    return [{"title": f"{d['title']}, page {d['page']}", "heading": "", "text": d["text"], "score": d["score"], "url": d["url"], "page": d["page"], "kind": "doc"} for d in owndocs.search(terms(q), 3)]


def candidates(q, most=7):
    """Passages that may answer the question, the best guess first."""
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(from_book, q, b, trust) for b, trust, when in BOOKS if not when or re.search(when, q, re.I)]
        guides, own = from_guides(q), from_own(q)
        rest = [d for j in jobs for d in j.result()]
    rest.sort(key=lambda d: -d["score"])
    out = []
    for a, b in zip(guides + [None] * 20, rest + [None] * 20):         # in turns: the scores can't be compared
        out += [x for x in (a, b) if x]
    return (out[:1] + own[:2] + out[1:])[:most]


# ------------------------------------------------------------------ first aid
CARDS = os.path.expanduser("~/.local/share/gridsquare/firstaid.json")
# the first that fits is taken: the more special ones stand first
AID = [(k, re.compile(p, re.I)) for k, p in (
    ("baby-choking", r"(?=.*\b(baby|infant)\b)(?=.*\bchok)"), ("child-choking", r"(?=.*\b(child|kid|son|daughter|toddler)\b)(?=.*\bchok)"), ("choking", r"\bchok(?:e|es|ed|ing)\b(?! hazard)"),
    ("baby-cpr", r"(?=.*\b(baby|infant)\b)(?=.*(\bcpr\b|not breathing|resuscitat))"), ("child-cpr", r"(?=.*\b(child|kid|toddler)\b)(?=.*(\bcpr\b|not breathing|resuscitat))"),
    ("drowning", r"\bdrown"), ("how-to-use-a-defibrillator", r"defibrillator|\baed\b"), ("cpr", r"\bcpr\b|not breathing|isn't breathing|stopped breathing|cardiac arrest|resuscitat|no pulse"),
    ("heart-attack", r"heart attack|chest pain"), ("stroke", r"(?<!heat )(?<!heat)\bstroke\b(?! engine)"), ("heatstroke", r"heat ?stroke"), ("heat-exhaustion", r"heat exhaustion|overheated (?:person|child|man|woman)"),
    ("nosebleed", r"nose ?bleed|bleeding nose"), ("severe-bleeding", r"\bbleed(?!er|ing the)|\bdeep cut|tourniquet|blood loss"), ("chemical-burn", r"chemical burn|acid burn"),
    ("sunburn", r"sun ?burn"), ("burns-and-scalds", r"\b(?:treat|have|got|a|for|minor|severe|bad)\b.*\bburns?\b(?! wood| out)|\bburn(?:t|ed) (?:my|his|her|a|the) (?:hand|arm|finger|leg|skin|face|foot)|\bscald"),
    ("electrocution", r"electrocut|electric(?:al)? shock"), ("hypothermia", r"hypotherm"), ("frostbite", r"frost ?bit"), ("anaphylaxis", r"anaphyla|allergic reaction|epi ?pen"),
    ("carbon-monoxide-poisoning", r"carbon monoxide"), ("alcohol-poisoning", r"alcohol poison"), ("food-poisoning", r"food poison"), ("overdose", r"overdos"), ("poisoning", r"\bpoison(?:ed|ing)\b|swallowed"),
    ("tick-bite", r"\btick"), ("human-and-animal-bites", r"(?:dog|animal|cat|bear|coyote|human) bit|bitten by an? (?:dog|animal|cat|bear)"), ("insect-bites-and-stings", r"\bsting|\bstung|insect bite|wasp|bee "),
    ("spinal-injury", r"spin(?:e|al)|broken (?:neck|back)"), ("head-injury", r"head injur|concussion|hit (?:my|his|her|their) head"), ("dislocated-joints", r"dislocat"),
    ("fractures-and-broken-bones", r"\bfractur|broken (?:bone|arm|leg|wrist|ankle|rib|finger|hip|collarbone)|broke (?:my|his|her|a|an) "), ("sprains-and-strains", r"\bsprain|strained|twisted ankle"),
    ("febrile-seizure", r"febrile"), ("seizure", r"seizure|epilep|having a fit|convuls"), ("fainting", r"\bfaint"), ("asthma-attack", r"asthma"), ("angina", r"\bangina"),
    ("diabetes", r"diabet|low blood sugar|insulin"), ("panic-attack", r"panic attack"), ("hyperventilation", r"hyperventilat"), ("sepsis", r"\bsepsis"), ("meningitis", r"meningitis"),
    ("eye-injury", r"\b(?:in|to) (?:my|his|her|the|your) eye|eye injur"), ("splinter", r"splinter"), ("blister", r"blister"), ("cuts-and-grazes", r"\bcuts?\b(?! (?:off|wood|down|the))|\bgraze|scrape"),
    ("dehydration", r"dehydrat"), ("sickness-and-diarrhoea", r"diarrh|vomit|throwing up"), ("fever", r"\bfever"), ("headache", r"headache|migraine"), ("recovery-position", r"recovery position|unconscious|passed out|unresponsive"),
    ("traffic-collision", r"(?:car|traffic|road) (?:accident|crash|collision)"), ("shock", r"\b(?:in|for|treat|of) shock\b|going into shock"), ("nettle-sting", r"nettle"), ("croup", r"\bcroup"), ("arm-sling", r"\bsling"))]
NOT_PEOPLE = re.compile(r"\b(?:dog|cat|horse|pet|engine|carburet|radiator|brakes?|antenna|circuit|fuse|absorber|movie|song)\w{0,4}\b", re.I)


def cards():
    try:
        made = os.stat(CARDS).st_mtime_ns
        if getattr(cards, "made", None) != made:
            with open(CARDS) as f:
                cards.all, cards.made = json.load(f), made
        return cards.all
    except (OSError, ValueError):
        return {"cards": {}, "from": "", "date": ""}


def first_aid(q):
    """(card, its parts as text: signs, what to do) or None."""
    if NOT_PEOPLE.search(q) and not re.search(r"\bbit(?:e|es|ten)?\b", q, re.I):
        return None
    all_cards = cards()["cards"]
    k = next((k for k, p in AID if k in all_cards and p.search(q)), None)
    if not k:
        return None
    c = all_cards[k]
    do = [" ".join(t) for h, t in c["parts"] if re.search(r"what to do|first aid|treat|how to|steps", h, re.I)] or [" ".join(t) for _h, t in c["parts"][-1:]]
    signs = [" ".join(t) for h, t in c["parts"] if re.search(r"signs|symptoms|look for", h, re.I)]
    if re.search(r"\b(?:signs?|symptoms?|recogni[sz]e|know if|tell if)\b", q, re.I) and signs:
        return c, signs[0]
    return (c, do[0]) if do and len(do[0]) > 60 else None


# ------------------------------------------------------------------ when something goes wrong: howto.json (howto_build.py), it comes with the program
HOWTO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "howto.json")
ASKED = re.compile(r"what (?:do|should|can) (?:i|we|you) do|what to do|how (?:do|can|should|to)\b.*\b(?:surviv|protect|stay safe|act\b|escape)|is it safe|safe(?:ly|ty)|caught (?:in|by)|trapped", re.I)
# (card, what names it for certain, what names it beside a question like ASKED, what it isn't about)
WRONG = [(k, *(re.compile(x or r"$^", re.I) for x in (a, b, no))) for k, a, b, no in (
    ("stuck-in-snow", r"\b(?:stuck|stranded|trapped|snowed in|buried)\b.*\b(?:snow\w*|blizzard|winter storm)|\b(?:snow\w*|blizzard)\b.*\b(?:stuck|stranded|trapped)\b", "", r"\b(?:plow|blower|mobile|shovel|roof)"),
    ("line-on-car", r"\b(?:power|electric|hydro) ?(?:line|wire|cable)s?\b.*\b(?:car|truck|vehicle|van)\b|\b(?:car|truck|vehicle|van)\b.*\b(?:power|electric|hydro) ?(?:line|wire|cable)", "", r"\b(?:inverter|fuse|run a|charg|trailer|battery|install)"),
    ("flooded-road", r"\b(?:road|street|bridge|highway) (?:is |was |got )?(?:flooded|under water)|\bflooded (?:road|street|bridge|highway)|\bwater (?:on|over|across) the (?:road|highway|street)|\bdriv\w+ (?:through|in|into) (?:a |the )?(?:flood|deep water)",
     r"\bflood(?:s|ing)?\b", r"\b(?:light|sinking|lake|basement|carburet|engine)"),
    ("fog", r"\bdriv\w+\b.*\bfog(?:gy)?\b|\bfog(?:gy)?\b.*\b(?:driv\w+|road|highway)\b", "", r"\b(?:light bulb|lamp|lens)"),
    ("skid", r"\b(?:car|truck|van|i|we|i'm|vehicle)\b.*\bskid(?:s|ding)?\b|\bout of a skid\b", r"\bskid", r"\b(?:steer|plate|loader|marks?)\b"),
    ("cold-water", r"\b(?:i|we|someone|somebody|person|he|she|they|you|child|friend|wife|husband)\b.*\b(?:fell|fallen|falls?|falling) (?:in|into|through) (?:the |a )?(?:water|ice|lake|sea|ocean|river|cold water|icy water)"
     r"|\bfall(?:ing|en)? (?:in|into|through) (?:the )?(?:cold water|icy water|ice)\b", r"\bcold water\b", r"\b(?:phone|camera|tablet|keys?|laptop|dog|cat|car|truck|vehicle|engine|motor|shower|drill)\b"),
    ("lightning-boat", r"\b(?:lightning|thunder\w*)\b.*\b(?:boat|on the (?:water|lake|sea)|sailing|aboard)\b|\b(?:boat|on the (?:water|lake|sea)|sailing)\b.*\b(?:lightning|thunder)", "", r"\b(?:strike my|struck|damage)"),
    ("lightning", r"\b(?:caught|outside|outdoors|tent|camping|hiking|open field)\b.*\b(?:lightning|thunder)|\b(?:lightning|thunder\w*)\b.*\b(?:outside|outdoors|tent|camping|hiking|no shelter)\b", "", r"\b(?:house|inside|shower|bolt|cable)\b"),
    ("snowstorm", r"\b(?:outside|outdoors|hiking|walking|caught|lost)\b.*\b(?:snow ?storm|blizzard|winter storm|snow)\b|\bsnow cave", r"\b(?:snow ?storm|blizzard|winter storm)", r"\b(?:car|truck|dog|driv\w+)\b"),
    ("generator", r"\bgenerator\b.*\b(?:safe\w*|inside|indoors|garage|in the rain|wet|window|refuel\w*|carbon)|\b(?:run|use|using|running|put)\b.*\bgenerator\b(?:.*\b(?:house|home|cabin|camp)\b|\W*$)", "", r"\b(?:signal|noise|wind|steam)\b"),
    ("no-heat", r"\b(?:no heat(?:ing)?|without heat(?:ing)?|heat(?:ing)? (?:is |went |goes )?out|furnace (?:is |went )?(?:out|quit|stopped|died))\b", "", r"\b(?:car|truck|cab|engine|vehicle|from|gun|light)\b"),
    ("power-cut", r"\b(?:power|electricity) (?:is |went |goes )?(?:out|cut|failure|outage)\b|\bpower ?cut\b|\bno (?:power|electricity)\b", "", r"\b(?:engine|truck|car|trailer|outlet|battery|phone|tablet|boat|motor|inverter|to the|output|amplifier)\b"),
    ("safe-water", r"\b(?:purify|disinfect|boil|chlorinate|treat|clean)\w*\b.*\bwater\b|\bbleach\b.*\bwater|\b(?:water safe|safe water)\b", r"\bdrinking water|\bdrink\b.*\bwater", r"\b(?:tank|pump|heater|separator|line|hose|stain|fuel|diesel|gas|bottle|"
     r"pasta|coffee|tea|eggs?|rice|noodles|filter|damage|system|cooler|ballast|pool|hot|ear|softener|salt)"),
    ("wildfire", r"\b(?:forest|wild|bush|brush) ?fires?\b.*\b(?:near|close|coming|toward\w*|trapped)\b|\b(?:trapped|caught)\b.*\b(?:forest|wild|bush|brush) ?fire", r"\b(?:forest|wild|bush|brush) ?fire", r"\b(?:is there|are there|any)\b"),
    ("hurricane", "", r"\bhurricane|\btyphoon|\btropical storm", r"\b(?:boat|sail\w*|lamp|name)\b"), ("tornado", "", r"\btornado", ""), ("earthquake", "", r"\bearthquake", ""))]
NOT_WRONG = re.compile(r"\b(?:repair|fix|antenna|coax|tower|radio|grounding|spark|oil|won't start|doesn't start|watts?|history|movie|song|album|game|how (?:does|did|is|are|big|many|often|fast|deep|cold)|why|"
                       r"when (?:was|did)|who|cocktail|channel|frequenc\w+)\b", re.I)


def howto_cards():
    if not getattr(howto_cards, "all", None):
        try:
            with open(HOWTO) as f:
                howto_cards.all = json.load(f)
        except (OSError, ValueError):
            return {"cards": {}, "date": ""}
    return howto_cards.all


def howto_answer(key):
    """The card as an answer, or None."""
    d = howto_cards()
    c = d["cards"].get(key)
    return c and {"kind": "howto", "text": "\n".join("\u2022 " + t for t in c["items"]), "title": c["title"], "url": c["url"], "from": f"{c['from']}, {d['date']}", "cands": []}


def went_wrong(q):
    """The card for a question about what to do now, or None."""
    if NOT_WRONG.search(q):
        return None
    asked = ASKED.search(q)
    return next((howto_answer(k) for k, certain, maybe, other in WRONG if (certain.search(q) or asked and maybe.search(q)) and not other.search(q)), None)


# ------------------------------------------------------------------ the rest of the library
def _has(w, text):
    return any(re.search(r"\b" + re.escape(x[:7] if len(x) > 7 else x), text) for x in (w, SAME.get(w, w), w.rstrip("s")))


PLAIN = set("overview various several general basic simple method methods type types kind kinds step steps introduction use uses using usage procedure procedures guide "
            "manual images building making tying construction treatment definition description knot knots troubleshooting problem problems demographics".split())
STEPS = re.compile(r"\b(?:first|next|then|finally|step \d|\(?\d[.)]|place|pass|insert|turn|pull|push|remove|attach|connect|tie|wrap|cover|fill|cut|hold|make sure|add|dig|check|loosen|tighten|let|allow)\b", re.I)


def sure(q, cands):
    """The passage that is certainly about the question, or None."""
    ws = terms(q)
    if not ws:
        return None
    best = None
    steps = re.match(r"\W*(?:how (?:do|can|should|would|to)\b|(?:show|tell) me how|what (?:do|should) (?:i|we) do|steps)", q, re.I)
    for i, d in enumerate(cands):
        if steps and len(STEPS.findall(d["text"])) < 4:
            continue                                            # asked how, and this only says what it is
        name = (d["title"] + " " + d["heading"]).lower()
        text = name + " " + d["text"].lower()
        if not all(_has(w, text) for w in ws):
            continue
        named = [w for w in ws if _has(w, name)]
        own = re.findall(r"[a-z0-9.]{2,}", re.sub(r"\(.*?\)", "", d["heading"] or d["title"]).lower())
        rest = [x for x in own if x not in FILLER and x not in PLAIN and not any(_has(w, x) for w in ws)]
        if not named or len(rest) > (2 if d.get("page") else 0) or re.search(r"references|see also|external|comments|further reading", d["heading"], re.I):
            continue                                            # it only mentions it, or is about something more special
        first = d["text"][:1].isupper() or d["text"][:1].isdigit()
        if steps:
            old = len(re.findall(r"\b1[4-9]\d\d\b|\bcentury\b", d["text"]))
            much = len(STEPS.findall(d["text"])) / (len(d["text"].split()) + 30) * 100
            if old or much < 4:
                continue
        rank = 2.0 * len(named) / len(ws) - 0.35 * len(rest) - 0.03 * i + (0.3 if first else 0) + 0.2 * (len(ws) > 1) + (min(much, 14) * 0.04 if steps else 0)
        if len(ws) == 1 and rest:
            continue
        if best is None or rank > best[0]:
            best = rank, d
    return best[1] if best and best[0] > 1.0 else None


def clipped(text, most):
    """Whole sentences up to about this many characters."""
    out = ""
    for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", text.strip()):
        if out and len(out) + len(x) > most:
            break
        out += (" " if out else "") + x
    return out


def whole(d, q):
    """A guide's passage from where it comes to the point, with what follows on the same page."""
    text = d["text"]
    if d.get("row"):
        more = _local.db.execute("SELECT text FROM guide WHERE rowid = ? AND title = ? AND page = ? AND heading = ?", (d["row"] + 1, d["title"], d["page"], d["heading"])).fetchone()
        ss = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", text)
        at = next((i for i, x in enumerate(ss) if all(_has(w, x.lower()) for w in terms(q) if _has(w, (d["title"] + " " + d["heading"]).lower()))), 0)
        text = " ".join(ss[at:]) + (" " + more[0] if more else "")
    return clipped(text, 850)


# ------------------------------------------------------------------ one line of an article's table of facts
FACTS = {"population": ("population",), "area": ("area",), "elevation": ("elevation", "highest elevation", "elevation (agl)"), "height": ("height", "elevation", "architectural", "tip"),
         "length": ("length",), "depth": ("max. depth", "average depth", "depth"), "capital": ("capital", "capital and largest city"), "mayor": ("mayor",),
         "currency": ("currency",), "time zone": ("time zone",), "area code": ("area code", "area codes"), "official language": ("official languages", "official language"),
         "official languages": ("official languages", "official language")}
SAID = (("population", r"how many (?:people|inhabitants) (?:live |are there |are )?in (.+)"), ("height", r"how (?:tall|high) is (.+)"), ("depth", r"how deep is (.+)"),
        ("length", r"how long is (.+)"), ("mayor", r"who(?: is|'s) the mayor of (.+)"), ("area", r"how (?:big|large) is (.+)"))


def fact_asked(q):
    """"what's the population of Vancouver" -> ("population", "vancouver"), or None."""
    q = re.sub(r"\s+", " ", q.lower().replace("\u2019", "'")).strip(" .?!")
    m = re.fullmatch(rf"(?:(?:what|who)(?: is|'s| are) |tell me )?(?:the )?({'|'.join(sorted(FACTS, key=len, reverse=True))}) (?:of|in|for) (?:the (?:city|town) of )?(.+)", q)
    if m:
        return m[1], m[2]
    for what, how in SAID:
        m = re.fullmatch(how, q)
        if m:
            return what, m[1]
    return None


def table_facts(page):
    """[(group, label, value)] of the table beside an article, as it stands there."""
    t = re.search(r"(?is)<table[^>]*class=\"[^\"]*infobox.*?</table>\s*(?=<(?:p|div|style|h2|section|/div|meta|table)\b)|<table[^>]*class=\"[^\"]*infobox.*?</table>", page)
    out, group = [], ""
    for row in re.findall(r"(?is)<tr\b.*?</tr>", t[0]) if t else []:
        cells = re.findall(r"(?is)<(th|td)\b[^>]*>(.*?)</\1>", re.sub(r"(?is)<(style|script|sup)\b.*?</\1>", "", re.sub(r"(?i)<sup>\s*([23])\s*</sup>", lambda m: "\u00b2\u00b3"[int(m[1]) - 2], row)))
        words = [_clean(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)<br[^>]*>|</li>", ", ", c)))).strip(" ,") for _k, c in cells]
        if len(words) == 1 and cells[0][0].lower() == "th":
            group = words[0]
        elif len(words) >= 2 and words[0] and words[1]:
            out.append((group if words[0].startswith(("\u2022", "\u00b7")) or not words[0][0].isalpha() else "", words[0].lstrip("\u2022\u00b7 "), words[1]))
            if not words[0].startswith(("\u2022", "\u00b7")) and words[0][0].isalpha():
                group = words[0]
    return out


def fact(q):
    """The line of the encyclopedia's table that was asked for, word for word, or None."""
    asked = fact_asked(q)
    a = article(asked[1]) if asked else None
    if not a:
        return None
    try:
        rows = table_facts(assistant._get(a[2], 8).decode("utf-8", "replace"))
    except OSError:
        return None
    plain = lambda t: re.sub(r"\s*\([^)]*\)", "", t).strip().lower()      # "Population (2021)" -> "population"
    for want in FACTS[asked[0]]:
        lines = [(g, k, re.sub(r",? *\d+\u00b0\d.*", "", v)) for g, k, v in rows if want in (plain(g or k), plain(k)) and plain(k) != "rank" and re.search(r"\d" if asked[0] in ("population", "area", "elevation", "height", "length", "depth") else r"\w", v)]
        if lines:
            first = lines[0]
            said = [f"{k if n and g else g + ', ' + k.lower() if g else k}: {v}" for n, (g, k, v) in enumerate(x for x in lines if (x[0] or x[1]) == (first[0] or first[1]))][:3]
            if asked[0].rstrip("s") not in said[0].lower():
                said[0] = f"{asked[0].capitalize()}, {said[0][0].lower()}{said[0][1:]}"
            return {"kind": "library", "text": ". ".join(said) + ".", "title": a[0], "url": a[2], "from": a[0], "cands": []}
    return None


def answer(q):
    """{"kind": "aid" | "howto" | "library" | "none", "text", "title", "url", "from", "cands"}"""
    aid = first_aid(q)
    if aid:
        c, text = aid
        return {"kind": "aid", "text": text, "title": c["title"], "url": c["url"], "from": f"{cards()['from']}, {cards()['date']}", "cands": []}
    known = went_wrong(q) or fact(q)
    if known:
        return known
    cands = candidates(q, 12)
    d = sure(q, cands)
    if d:
        return {"kind": "library", "text": whole(d, q), "title": d["heading"] or d["title"], "url": d["url"], "from": d["title"] + (f", page {d['page']}" if d.get("page") else ""), "cands": cands}
    return {"kind": "none", "text": "", "title": "", "url": "", "from": "", "cands": cands}


# ------------------------------------------------------------------ an article of the encyclopedia
def _clean(t):
    t = re.sub(r"\s*\((?:[^()]|\([^()]*\))*[ˈˌːəɪʊɛɔæɹʃθ/\u27e8;](?:[^()]|\([^()]*\))*\)", "", t)       # how it is pronounced
    t = re.sub(r"\[[^\]]{1,20}\]", "", t).replace("\u2060", "")
    return re.sub(r"(\()\s+", r"\1", re.sub(r"\s+([.,;:)])", r"\1", re.sub(r"[\s\ufeff]+", " ", t))).strip()


def article(name, most=520):
    """(title, the beginning of its article, address) or None."""
    book = next((n for n in names() if n.startswith("wikipedia_en_all")), None)
    name = re.sub(r"\s+", " ", name).strip(" .?!,")
    if not book or not name:
        return None
    tries = [name[:1].upper() + name[1:], name.title(), name.upper() if len(name) < 6 else ""]
    if name.endswith("s") and not name.endswith("ss"):
        tries += [name[:1].upper() + name[1:-1]]
    small = {"of", "the", "de", "du", "and", "in", "on", "la", "le"}
    tries.insert(1, " ".join(w if i and w in small else w[:1].upper() + w[1:] for i, w in enumerate(name.split())))
    try:
        sug = json.loads(assistant._get(f"{assistant.KIWIX}/suggest?content={book}&term={urllib.parse.quote(name)}&count=6", 8))
        tries += [html.unescape(d["value"]) for d in sug if d.get("kind") == "path" and html.unescape(d["value"]).lower() == name.lower()]
    except (OSError, ValueError, KeyError):
        pass
    best = None
    for t in dict.fromkeys(x for x in tries if x):
        url = f"{assistant.KIWIX}/content/{book}/{urllib.parse.quote(t.replace(' ', '_'))}"
        try:
            page = assistant._get(url, 8).decode("utf-8", "replace")
        except OSError:
            continue
        if re.search(r"(?i)disambig", page) and len(page) < 90_000 and not re.search(r"(?is)hatnote.{0,400}disambig", page):
            continue                                            # a list of what the word may mean
        ps = _paragraphs(page)
        lead = [_clean(x) for _h, x in ps[:3] if len(x) > 60]
        if not lead or re.search(r"\b(?:may|can|might|could)(?: also)? refer to\b", " ".join(x for _h, x in ps[:3])[:400]):
            continue
        if best is None or len(page) > best[3] * 1.5:
            best = (re.sub(r"<[^>]+>", "", (re.findall(r"(?is)<h1[^>]*>(.*?)</h1>", page) or [t])[0]).strip() or t, clipped(" ".join(lead), most), url, len(page))
    return best[:3] if best else None
