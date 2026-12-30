# NEEDS THE DEVICE'S OWN SERVICES (the search server and the library): no_net.sh leaves it the network
"""Questions without internet: a right answer word for word, or none. A wrong one is the worst that can happen."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import answers  # noqa: E402

AID = {"What do I do if someone is choking?": "choking", "my baby is choking on a grape": "baby-choking", "How do I treat a burn?": "burns-and-scalds",
       "He isn't breathing": "cpr", "how to do cpr on a child": "child-cpr", "I think she has a broken arm": "fractures-and-broken-bones", "heat stroke": "heatstroke",
       "what are the signs of a stroke": "stroke", "deep cut that won't stop bleeding": "severe-bleeding", "my nose is bleeding, nosebleed": "nosebleed",
       "stung by a wasp": "insect-bites-and-stings", "a dog bit me": "human-and-animal-bites", "carbon monoxide poisoning": "carbon-monoxide-poisoning",
       "I got battery acid in my eye": "eye-injury", "treat hypothermia": "hypothermia", "someone passed out": "recovery-position"}
NOT_AID = ["two stroke engine oil mix", "how do I bleed the brakes", "burn wood in a stove", "where can I cut the wire", "choke on a carburetor", "Shock absorber replacement",
           "How do I treat a hangover in dogs?", "what is the weather", "broken antenna wire", "radiator leak"]
NONE = ["Who won the hockey game last night?", "What is the capital of Nowhereville?", "How tall is the tower in Nowhereville?", "How do I treat a hangover in dogs?", "What is SWR?",
        "How do I replace a phone screen?"]
HOWTO = {"stuck-in-snow": ("I'm stuck in the snow", "my truck is stuck in a snowbank", "what do I do when stranded in a blizzard", "we are trapped in the car in a snow storm"),
         "line-on-car": ("a power line fell on my car", "there is an electric wire on the truck", "power line touching my vehicle"),
         "flooded-road": ("the road is flooded", "can I drive through a flooded road", "there's water over the road", "what do I do in a flood", "is it safe to drive through deep water"),
         "fog": ("how do I drive in fog", "thick fog on the highway"), "skid": ("my truck is skidding", "how do I get out of a skid", "what do I do when I skid"),
         "cold-water": ("I fell in the water", "someone fell through the ice", "how to survive in cold water"), "lightning-boat": ("lightning and I'm on the boat", "thunderstorm on the water, what do I do"),
         "lightning": ("caught in a thunderstorm", "lightning while hiking", "is a tent safe in lightning"), "snowstorm": ("caught outside in a blizzard", "how do I build a snow cave", "what do I do in a winter storm"),
         "generator": ("can I run a generator in the garage", "how do I use a generator", "is it safe to use a generator in the rain"), "no-heat": ("there is no heat in the house", "the furnace quit"),
         "power-cut": ("the power is out", "what do I do in a power outage", "no electricity at the cabin"), "safe-water": ("How long should I boil water?", "how do I make water safe", "how much bleach for drinking water", "purify lake water"),
         "wildfire": ("there's a forest fire near us", "what do I do in a wildfire"), "hurricane": ("what do I do in a hurricane", "how do I survive a hurricane"), "tornado": ("what should we do in a tornado",),
         "earthquake": ("what to do in an earthquake", "is it safe to run outside in an earthquake")}
# things these cards aren't about: the wrong card can do harm ("stay inside your car" in a lake)
NOT_HOWTO = ["my car fell in the lake", "the car is sinking", "my truck went into deep water", "my phone fell in the water", "how do I install a flood light", "how does a generator work", "generator won't start", "how do I fix a generator",
             "what is a hurricane", "is there a hurricane coming", "is there a forest fire near me", "hurricane lamp", "how fast is a tornado", "no power to the trailer lights", "my radio has no power", "the engine has no power", "there is no heat in the truck",
             "how do I protect my antenna from lightning", "boil water for coffee", "water in the diesel fuel", "how do I clean the water tank", "clean a water stain", "run a power wire in my truck", "snow plow stuck", "roof snow", "weather in the fog",
             "how do I replace a fog light bulb", "skid steer", "what is lightning", "lightning cable", "how deep is the lake", "is it safe to eat raw eggs", "what do I do if someone is choking", "how cold is the water", "signal generator", "take a cold water shower",
             "fuel pump under water", "how do I secure my boat for a hurricane", "earthquake of 1964", "is this water deep", "what channel is the weather on", "the road is icy", "stuck bolt", "stuck in the mud", "thunder bay", "water pump", "flooded engine"]
SURE = {"What is a derecho?": "wind storm", "What is a carburetor?": "air and fuel", "What is the population of Calgary?": "Population (2021)", "How do I tie a bowline?": "loop",
        "What does a check engine light mean?": "malfunction", "What is the Rideau Canal?": "Ottawa",
        "population of Vancouver": "Population (", "how high is Mount Logan": "5,959 m", "What is the capital of France?": "Paris", "How tall is the CN Tower?": "553"}
PAGE = """<table class="infobox ib-settlement"><tbody><tr><th colspan="2">Lakeside</th></tr><tr><th>Population<div> (2021)<sup>[3]</sup></div></th></tr>
<tr><th>&nbsp;\u2022&nbsp;City</th><td>12,345</td></tr><tr><th>&nbsp;\u2022&nbsp;Rank</th><td>9th</td></tr><tr><th>&nbsp;\u2022&nbsp;Density</th><td>310/km<sup>2</sup></td></tr>
<tr><th>Mayor</th><td>A. Example<sup>[4]</sup></td></tr></tbody></table><p>Lakeside is a town that exists only in this test, with a paragraph long enough.</p>"""

if __name__ == "__main__":
    assert answers.fact_asked("What's the population of Lakeside?") == ("population", "lakeside")
    assert answers.fact_asked("how many people live in the city of Lakeside") and answers.fact_asked("How deep is Lake Example?") == ("depth", "lake example")
    assert not answers.fact_asked("how do I treat a burn") and not answers.fact_asked("weather in Lakeside")
    assert answers.table_facts(PAGE) == [("Population (2021)", "City", "12,345"), ("Population (2021)", "Rank", "9th"), ("Population (2021)", "Density", "310/km\u00b2"), ("", "Mayor", "A. Example")], answers.table_facts(PAGE)
    assert answers.table_facts("<p>no table</p>") == []
    all_cards = answers.cards()["cards"]
    if all_cards:
        for q, k in AID.items():
            r = answers.first_aid(q)
            assert r and r[0] is all_cards[k], (q, k, r and r[0]["title"])
            assert "999" not in r[1] and len(r[1]) > 80, (q, r[1][:100])
        assert "Weakness" in answers.first_aid("signs of a stroke")[1].title()
    for q in NOT_AID:
        r = answers.first_aid(q)
        assert not r, (q, r[0]["title"])
    cards_ = answers.howto_cards()["cards"]
    assert set(cards_) == set(HOWTO) == {w[0] for w in answers.WRONG}, set(cards_) ^ set(HOWTO)
    for k, qs in HOWTO.items():
        c = cards_[k]
        assert c["items"] and all(re.search(r"[.!:?]$", t) and "FEMA" not in t for t in c["items"]) and c["url"].startswith("https://www.") and c["from"], k
        for q in qs:
            r = None if answers.first_aid(q) else answers.went_wrong(q)
            assert r and r["title"] == c["title"], (q, k, r and r["title"], answers.first_aid(q) and answers.first_aid(q)[0]["title"])
            assert all(t in r["text"] for t in c["items"]), "word for word"
    for q in NOT_HOWTO:
        r = answers.went_wrong(q)
        assert not r, (q, r["title"])
    if answers.names() and os.path.exists(answers.GUIDES):
        for q in NONE:
            r = answers.answer(q)
            assert r["kind"] == "none", (q, r["title"], r["text"][:100])
        for q, has in SURE.items():
            r = answers.answer(q)
            assert has in r["text"], (q, r["kind"], r["text"][:200])
    print("answers tests: all passed")
