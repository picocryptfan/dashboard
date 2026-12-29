"""Spoken orders to the dashboard: words -> (what, argument). Only rules, so nothing is guessed.

What sends, transmits, deletes or ends something important isn't here on purpose: that takes a finger."""
import re

# page -> how people call it. The names are those of the dashboard's pages.
PAGES = {"map": "map", "weather": "weather|forecast", "coast": "coast(?:al)? radio|navtex|weather fax(?:es)?", "marine": "marine (?:weather|forecast)", "tides": "tides?(?: and light)?|tide tables?", "warnings": "(?:weather )?warnings|weather alerts",
         "wxmap": "weather map|wind map", "sdr": "radio|receiver|radio receiver|listen(?:ing)?|s ?d ?r", "scan": "scan(?:ner)?", "freqs": "frequenc(?:y|ies)(?: list)?", "signals": "identify|signal identif\\w+|signals",
         "decode": "decod\\w+", "sats": "satellites?(?: passes)?", "portapack": "porta ?pack|hack ?r ?f", "radio": "station|ham radio|amateur(?: radio)?", "reports": "(?:signal |reception )?reports?|p ?s ?k reporter",
         "aprsmesh": "a ?p ?r ?s(?: and mesh)?|mesh ?(?:tastic|core)?", "prop": "propagation", "azimuth": "azimuth\\w*(?: map)?", "log": "log ?book|log", "docs": "library|documents?|books?", "ask": "ask|assistant",
         "system": "tablet|status|system", "gps": "g ?p ?s", "downloads": "downloads?|download manager", "settings": "settings?|options", "backup": "back ?ups?", "cam": "camera|dash ?cam"}
BASES = {"street": "street|road|driving|normal", "topo": "topo(?:graph\\w+)?|terrain", "marine": "marine|nautical|sea|chart", "satellite": "satellite|aerial", "online": "online"}
LAYERS = {"grid": "grid(?: squares?| lines?)?", "spots": "my decodes|decodes|spots", "psk": "p ?s ?k(?: reporter)?(?: results)?", "aprs": "a ?p ?r ?s(?: stations)?", "mesh": "mesh\\w*(?: nodes)?",
          "sats": "satellites", "pota": "pota(?: activators)?", "muf": "muf\\w*|ionosondes?", "greyline": "gr[ea]y ?line|day and night line", "aircraft": "air ?(?:craft|planes?)|planes?|flights?",
          "sondes": "weather balloons?|balloons?", "ships": "ships?|boats?|vessels?|a ?i ?s", "lanes": "(?:shipping )?lanes", "tides": "tide stations|tides", "seamark": "sea ?marks?|buoys?",
          "wxmap": "weather(?: map)?|wind(?: map)?", "radar": "(?:weather |rain )?radar", "lightning": "lightning", "hillshade": "hill ?shad\\w+|relief", "contours": "contours?(?: lines?)?", "slope": "slopes?(?: angles?)?",
          "hazards": "hazards?(?: and closed roads)?|closed roads|road closures|fires|wild ?fires", "atv": "a ?t ?v(?: trails)?|four ?wheeler trails", "snow": "snow ?mobile trails|sled trails", "bathymetry": "depths?|water depths?",
          "harbours": "harbou?rs?|boat launches|marinas", "airports": "airports?", "radio": "(?:licen[sc]ed )?radio (?:stations|towers)|towers", "protected": "parks?|protected areas", "crown": "crown land|public land",
          "hunting": "hunting(?: zones)?", "fishing": "fishing(?: areas| zones)?", "waypoints": "way ?points|marks|markers", "areas": "area alerts|alerts areas", "path": "where i went|my path|breadcrumbs?",
          "mine": "my trails(?: and roads)?|my roads", "rings": "(?:range )?rings", "ruler": "(?:map )?(?:rulers?|scales?)|measurement (?:bars?|marks)"}
_COMPILED = {id(t): [(k, re.compile(p)) for k, p in t.items()] for t in (PAGES, BASES, LAYERS)}


def named(table, words):
    w = re.sub(r"^(?:the|my|all|a|an)(?: the)? ", "", words.strip())
    return next((k for k, p in _COMPILED[id(table)] if p.fullmatch(w)), None)


NUMBER = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
NUMBER.update({w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}, hundred=100, half=50, full=100, maximum=100, max=100, minimum=10, oh=0)


def digits(t):
    """Spoken numbers in figures: "one fifty six point eight" -> "156.8", "sixteen" -> "16"."""
    out, run = [], []

    def close():
        if run:
            text = ""
            for i, n in enumerate(run):
                if n == ".":
                    text += "."
                elif i and run[i - 1] not in (".",) and isinstance(run[i - 1], int) and run[i - 1] % 10 == 0 and 20 <= run[i - 1] <= 90 and n < 10 and text:
                    text = str(int(text.split(".")[-1]) + n) if "." not in text else text[:-1] + str(n)
                else:
                    text += str(n)
            out.append(text)
            run.clear()
    for w in t.split():
        x = w.strip(",")
        if x in NUMBER and x not in ("half", "full", "max", "maximum", "minimum", "hundred"):
            run.append(NUMBER[x])
        elif x in ("point", "decimal", "dot") and run:
            run.append(".")
        else:
            close()
            out.append(w)
    close()
    return " ".join(out)


TOUCH = re.compile(r"\b(?:transmit|key up|push to talk|p ?t ?t|broadcast|send (?:a |an |the |my )?\w+|delete|erase|remove|clear (?:the |my |all )|format|factory reset|"
                   r"end (?:the |my )?(?:directions?|route|navigation|guidance|trip)|stop (?:the |my )?(?:directions?|route|navigation|navigating|guidance|guiding)|cancel (?:the |my )?(?:directions?|route|navigation|trip)|"
                   r"shut ?down|power off|turn off the tablet|reboot|restart|raise (?:the )?anchor|(?:turn|switch) off (?:the )?anchor|silence the alarm|update the system|pay|buy|order|call|text|email)\b")


# ways to say it that name nothing: words -> the order. (The small language model was tried for this and got half of them wrong.)
IDIOMS = [(re.compile(p), what) for p, what in (
    (r"\b(?:running|driving) on (?:fumes|empty)\b|\b(?:tank|needle) is (?:nearly |almost |on )?(?:empty|low)\b|\blow on (?:gas|fuel)\b|\bout of (?:gas|fuel)\b|\bgas light\b", ("gas", "")),
    (r"\b(?:starving|famished|hungry|stomach is growling|bite to eat|something to eat|place to eat)\b", ("near", "something to eat")),
    (r"\b(?:nature calls|have to go|has to go|need(?:s)? to go|need to pee|have to pee|gotta pee|gotta go|potty)\b$", ("near", "washroom")),
    (r"\b(?:caffeine|espresso|cappuccino|need (?:a |some )?coffee|coffee break)\b", ("near", "coffee")),
    (r"\b(?:falling asleep|stop for the night|eyes are getting heavy|too tired to drive|somewhere to sleep|place to sleep)\b", ("near", "place to sleep")),
    (r"\b(?:need|get|find|see) (?:me )?(?:a|to a|the) (?:doctor|emergency room)\b", ("near", "hospital")),
    (r"\b(?:screen|display|map)\b.*\b(?:too dark|too dim|can't see|hard to see)\b|\bcan't (?:see|read)\b.*\b(?:screen|display|map)\b", ("brightness", "+")),
    (r"\b(?:screen|display|map)\b.*\b(?:too bright|blinding|hurts?)\b", ("brightness", "-")),
    (r"\b(?:can (?:barely|hardly) hear|can't hear|speak up|too quiet)\b", ("volume", "+")), (r"\b(?:too loud|yelling|not so loud|shouting at me)\b", ("volume", "-")),
    (r"\b(?:almost|nearly) there\b|\bwhat time do we (?:roll in|get (?:in|there)|arrive)\b|\bhow long do (?:we|i) have (?:left|to go)\b", ("trip", "")),
    (r"\b(?:jacket|raincoat|bundle up)\b|\bstorm (?:coming|on the way|ahead)\b|\b(?:roads? (?:be )?(?:icy|slippery))\b", ("weather", ("", "now"))),
    (r"\b(?:juice|charge|power) (?:is |do we have |have we )?(?:left|remaining)\b", ("battery", "")),
    (r"\b(?:i'm|we're|are we|am i) lost\b|\bwhat (?:town|place|village|city) is this\b", ("where", "")),
    (r"\bleft or right\b|\bwhich lane\b|\bwhere do (?:i|we) turn\b", ("turn", "")), (r"\b(?:speeding )?ticket\b", ("limit", "")),
    (r"\bmore of the map\b|\bwhole (?:region|area|map)\b|\bbigger area\b", ("zoom", -2)), (r"\bcloser\b.*\bmap\b|\bmap\b.*\bcloser\b|\bmore detail\b", ("zoom", 2)),
    (r"\b(?:quiet|stop talking)\b.*\bdirections\b|\bstop telling me where to go\b", ("mute", True)))]


def order(t):
    """t: lower case, without politeness. (what, argument), or None if it isn't an order this knows."""
    if re.fullmatch(r"(?:what can (?:i|you) (?:say|do|ask)|help|what do you (?:know|understand)|(?:voice )?commands?|what (?:are your )?commands)(?: .*)?", t):
        return "help", ""
    if re.fullmatch(r"(?:say (?:that|it) again|repeat(?: that| it)?|what did you say|pardon|come again|again)", t):
        return "again", ""
    for pattern, what in IDIOMS:
        if len(t.split()) < 14 and pattern.search(t) and not re.match(r"how (?:do|to)\b", t):
            return what
    if re.fullmatch(r"(?:stop|be quiet|quiet|shut up|stop talking|never ?mind|cancel|hush)", t):
        return "quiet", ""
    if re.search(r"\b(?:man|person|somebody|someone) overboard\b", t):
        return "overboard", ""

    if re.fullmatch(r"(?:start|turn on|switch on|begin|record with)(?: the| my)? ?(?:dash ?cam|camera|video|recording video|recording the road)(?: recording)?|start (?:filming|recording (?:video|the road))|film the road", t):
        return "cam", True
    if re.fullmatch(r"(?:stop|turn off|switch off|end)(?: the| my)? ?(?:dash ?cam|camera|video|filming|recording (?:video|the road))(?: recording)?", t):
        return "cam", False
    if re.fullmatch(r"(?:save|keep)(?: that| this| the)?(?: (?:clip|video|footage|recording|last (?:few |\w+ )?minutes?|dash ?cam|that|this))*|did you (?:see|get) that|(?:save|keep) (?:the )?dash ?cam (?:clip|video|footage)", t):
        return "keep", ""
    m = re.fullmatch(r"(?:take|snap|get|make) (?:a |me a )?(?:photo|picture|pic|snapshot)(?: of (?:this|here|it|that)(?: (?:place|spot|view))?| here)?(?: (?:and call it|called|as|named) (.+))?", t)
    if m:
        return "photo", m[1] or ""

    m = re.fullmatch(r"(?:zoom|go) (in|out)(?: (?:a )?(bit|little|lot|more|all the way))?", t)
    if m:
        return "zoom", (1 if m[1] == "in" else -1) * {"lot": 3, "all the way": 6, "bit": 0.5, "little": 0.5}.get(m[2], 1)
    if re.fullmatch(r"(?:north up|(?:put |turn )?(?:the map )?north up|point (?:the map )?north)", t):
        return "course_up", False
    if re.fullmatch(r"(?:(?:put |turn )?(?:the map )?(?:course|heading|track) up|(?:turn|rotate) the map(?: with (?:me|us))?)", t):
        return "course_up", True
    if re.fullmatch(r"(?:follow me|follow us|follow|centre|center|(?:re-?)?cent(?:er|re)(?: the map)?(?: on (?:me|us))?|(?:go )?back to (?:me|us|my position|where we are)|show (?:me )?where (?:i am|we are)(?: on the map)?)", t):
        return "follow", ""
    m = re.fullmatch(r"(?:(?:switch|change|go|turn)(?: the (?:map|screen))?(?: to| on)?|use|turn on|make it|(?:set )?the colou?rs(?: to)?)? ?(?:the )?(night|dark|day|light|automatic|auto)(?: ?time)?(?: mode| colou?rs| map)?(?: on)?", t)
    if m and re.search(r"mode|colou?r|map|switch|change|use|turn|make", t):
        return "colours", {"night": "dark", "dark": "dark", "day": "light", "light": "light"}.get(m[1], "auto")
    if re.fullmatch(r"(?:un-?mute|(?:turn|switch) (?:on )?the (?:voice|directions?|speech)(?: back)?(?: on)?|speak again)(?: the (?:voice|directions?))?", t):
        return "mute", False
    if re.fullmatch(r"(?:mute|silence|(?:turn|switch) off)(?: the)?(?: voice| spoken)?(?: directions?| voice| speech)?", t):
        return "mute", True

    m = re.fullmatch(r"(?:(?:turn|switch) (on|off)|(start|stop|enable|disable|use|end|leave|exit))?(?: the)? ?(?:long (?:trip|hike) mode|battery sav(?:er|ing)(?: mode)?|power sav(?:er|ing)(?: mode)?|hik(?:e|ing) mode)(?: (on|off))?", t) \
        or re.fullmatch(r"(?:save|conserve)(?: the| my)? (?:battery|power)()()()", t)
    if m:
        return "saver", not (m[1] == "off" or m[3] == "off" or m[2] in ("stop", "disable", "end", "leave", "exit"))
    n = digits(t)
    m = re.fullmatch(r"(?:set |turn |put |make )?(?:the )?(?:screen )?(brightness|screen|volume|sound)(?: level)? ?(?:to |at |up to |down to )?(\d{1,3}|half|full|max(?:imum)?|minimum)(?: ?percent| ?%)?", n)
    if m:
        v = int(m[2]) if m[2].isdigit() else NUMBER[m[2]]
        return ("volume" if m[1] in ("volume", "sound") else "brightness"), max(5, min(100, v))
    m = re.fullmatch(r"(?:(?:make (?:the screen|it)|turn(?: the)? (?:screen|brightness)|(?:screen|brightness)) ?(brighter|dimmer|darker|up|down)|(dim|brighten)(?: the)? screen|turn (up|down)(?: the)? (?:brightness|screen))", t)
    if m:
        return "brightness", "+" if (m[1] or m[2] or m[3]) in ("brighter", "up", "brighten") else "-"
    m = re.fullmatch(r"(?:(?:turn (?:it|the volume|the sound)|volume|(?:make it|speak)) ?(up|down|louder|quieter|softer)|turn (up|down)(?: the)? (?:volume|sound)|(louder|quieter))", t)
    if m:
        return "volume", "+" if (m[1] or m[2] or m[3]) in ("up", "louder") else "-"

    m = re.fullmatch(r"(?:mark|save|remember|pin|bookmark|(?:drop|put) (?:a |the )?(?:pin|waypoint|mark(?:er)?|flag)(?: (?:here|at))?|(?:add|set|make) a (?:waypoint|marker|pin)(?: here)?)(?: (?:this|my|the|our))?"
                     r"(?: (?:exact )?(?:spot|place|location|position|point|here|waypoint))?(?: here)?(?: (?:as|called|named|and call it|and name it|for) (.+))?", t)
    if m:
        return "mark", m[1] or ""
    if re.fullmatch(r"(?:start|begin) (?:recording(?: (?:a |my |the |our )?(?:track|trip|route|drive|hike|walk))?|(?:a |the |my )?track(?:ing)?)|record (?:my |a |the |our |this )?(?:track|trip|drive|hike|walk|route)", t):
        return "record", "start"
    if re.fullmatch(r"(?:pause|hold) (?:the )?(?:recording|track|tracking)", t):
        return "record", "pause"
    if re.fullmatch(r"(?:resume|continue|go on with) (?:the )?(?:recording|track|tracking)", t):
        return "record", "resume"
    if re.fullmatch(r"(?:stop|finish|end) (?:the )?(?:recording|track|tracking)(?: (?:the |my )?track)?", t):
        return "record", "stop"

    m = re.fullmatch(r"(?:listen(?: in)? to|tune(?: in| the receiver| the radio)?(?: to)?|(?:play|put on|receive|monitor))(?: the)? (.+)", n)
    if m and not named(LAYERS, m[1]) and not re.search(r"\bmusic|podcast|song\b", m[1]):
        return "tune", m[1]
    if re.fullmatch(r"(?:stop|quit|turn off) (?:the )?(?:listening|receiver|radio|receiving)", t):
        return "untune", ""

    m = re.fullmatch(r"(?:show|turn on|switch on|enable|display|add|put on|overlay)(?: me)?(?: the)? (.+?)(?: on(?: the map)?| layer| overlay)*", t)
    off = re.fullmatch(r"(?:hide|turn off|switch off|disable|take off|take|remove|get rid of)(?: the)? (.+?)(?: (?:off|from|on) the map| off| layer| overlay)*", t) or re.fullmatch(r"turn (?:the )?(.+) off", t)
    if off and named(LAYERS, off[1]):
        return "layer", (named(LAYERS, off[1]), False)
    on = m or re.fullmatch(r"turn (?:the )?(.+) on", t)
    go = re.fullmatch(r"(?:open|show|go to|go back to|back to|switch to|change to|take me to|bring up|display|use|view|see)(?: me)?(?: the| my)? (.+?)(?: (page|tab|screen|section|panel|view))?", t)
    if go:
        b = re.fullmatch(r"(.+?) (?:maps?|charts?)", go[1])
        if b and named(BASES, b[1]) and go[1] not in ("weather map",):
            return "base", named(BASES, b[1])
        if go[2] and named(PAGES, go[1]):
            return "page", named(PAGES, go[1])
        if not t.startswith(("show", "display", "see", "view")) and named(PAGES, go[1]):
            return "page", named(PAGES, go[1])
    if on and named(LAYERS, on[1]):
        return "layer", (named(LAYERS, on[1]), True)
    if go and named(PAGES, go[1]):
        return "page", named(PAGES, go[1])
    b = re.fullmatch(r"(\w+) (?:map|chart)s?", t)
    if b and named(BASES, b[1]):
        return "base", named(BASES, b[1])

    m = re.fullmatch(r"(?:read(?: me)?|recite|give me|what does|open|find(?: me)?|look up|show me|search)?(?: (?:the |a |an )?)?(?:summary of )?(?:the )?(?:wiki(?:pedia)?)(?: (?:article|page|entry|summary|say))*(?: (?:about|on|of|for|called))?(?: the| a| an)? (.+?)"
                     r"(?: (?:and|then) (?:read|recite|tell|give|summari[sz]e).*)?", t)
    if m:
        return "wiki", re.sub(r"^(?:say (?:about|on) )", "", m[1])
    m = re.fullmatch(r"(?:look up|search(?: for)?|find(?: me)?|read(?: me)?|open)(?: the| a| an)? (.+?) (?:on|in|from) wiki(?:pedia)?(?: (?:and|then) .*)?", t)
    if m:
        return "wiki", m[1]
    m = re.fullmatch(r"(?:tell me (?:something |more )?about|who (?:is|was|were)|what (?:is|are|was|were)(?: an?| the)?|explain|describe)(?: the| a| an)? (.+)", t)
    if m and not re.search(r"\b(?:weather|forecast|temperature|speed limit|battery|time|speed|next|frequency|channel|my|our|we|nearest|closest|altitude|elevation|heading|wind|here|sunset|sunrise|signs|symptoms|mean)\b", m[1]):
        return "about", m[1]

    m = re.fullmatch(r"how (?:tall|big|deep|old|high|large|heavy|wide|long) (?:is|are|was|were)(?: the| a| an)? (.+)", t) or re.fullmatch(r"(?:what(?:'s| is) )?the (?:population|capital|height|size|history) of (?:the )?(.+)", t)
    if m and not re.search(r"\b(?:we|trip|drive|route|battery|it|this|that|antenna|storm|river here)\b", m[1]):
        return "about", m[1]

    if re.search(r"\b(?:sunset|sundown|sun ?set|sun (?:go|going) down|get(?:s|ting)? dark)\b", t):
        return "sun", "sunset"
    if re.search(r"\b(?:sunrise|sun ?rise|sun (?:come|coming) up|get(?:s|ting)? light)\b", t):
        return "sun", "sunrise"
    if re.search(r"\bspeed limit\b|\b(?:am i|are we) speeding\b|\bhow fast (?:can|may|should)\b", t):
        return "limit", ""
    if re.search(r"\bhow (?:fast|quick)\b.*\b(?:am i|are we|i'm|we're)\b|\b(?:my|our|current) speed\b|\bwhat(?:'s| is) (?:my|our|the) speed\b", t):
        return "speed", ""
    m = re.fullmatch(r"(?:use|switch to|change to|show(?: me)?|set|(?:switch|change|set)(?: the)? units to|speak in|(?:switch|change|set)(?: the)? (?:distances?|speeds?|heights?|elevation|altitude) to)(?: (?:it|everything|distances?|speeds?|heights?|elevation|altitude) in)?"
                     r" (miles|kilomet(?:er|re)s|feet|met(?:er|re)s)", t)
    if m:
        return "unit", {"mi": ("far", "mi"), "ki": ("far", "km"), "fe": ("height", "ft"), "me": ("height", "m")}[m[1][:2]]
    if re.search(r"\b(?:altitude|elevation|how high (?:am|are))\b", t):
        return "altitude", ""
    if re.search(r"\bwhich (?:direction|way) (?:am i|are we) (?:going|heading|facing|driving)\b|\b(?:my|our) heading\b", t):
        return "heading", ""
    if re.search(r"\bwhat (?:road|street|highway) (?:am i|are we|is this)\b", t):
        return "road", ""
    if re.search(r"\b(?:weather|forecast|temperature|rain(?:ing|y)?|snow(?:ing|y)?|wind(?:y)?|storm|umbrella|how (?:cold|warm|hot))\b", t) and not re.match(r"(?:how (?:do|can|should|to)|what (?:should|do) (?:i|we)|is it safe)\b", t) and not re.search(r"\b(?:frequency|channel|map|page|radio|shelter|cave|treat|station)\b", t):
        m = re.search(r"\b(?:in|at|for|near|around) (?!the (?:next|morning|afternoon|evening)|(?:today|tomorrow|tonight|here|now|this)\b)(?:the )?([a-z][a-z' .-]+?)(?: (?:today|tomorrow|tonight|now|right now|this (?:morning|afternoon|evening|week)))?$", t)
        when = "tomorrow" if "tomorrow" in t else "tonight" if "tonight" in t or "evening" in t else "now"
        return "weather", (m[1] if m else "", when)
    if TOUCH.search(t):
        return "touch", ""
    return None
