"""Something missing? What people would like to have (a region, a map, a book, a program) goes to the project's page on GitHub as an
issue. Here it is only written: the page opens in the browser with everything filled in, and nothing is sent before the person sends it
there. Without internet it is kept, and can be opened later. Nothing about the position goes along; with a problem the technical details can (crashnote.py)."""
import os
import time
import urllib.parse

import store

PROJECT = os.environ.get("TD_PROJECT", "https://github.com/picocryptfan/dashboard")      # its page on GitHub
FILE = os.path.expanduser("~/.config/truck-dashboard-missing.json")
KINDS = {"region": "A region", "map": "A map or chart", "data": "House numbers or places", "book": "A book", "program": "A program", "wrong": "Something is wrong"}
MOST = 1500                     # letters: longer addresses are refused by some browsers


def written(kind, where, words, link="", details=""):
    """(title, text) of the request."""
    words, link = " ".join(words.split())[:MOST], link.strip()[:300]
    title = f"{'Problem' if kind == 'wrong' else 'Missing'}: {words[:70]}" + (f" ({where})" if where else "")
    lines = [f"**What:** {KINDS[kind]}", f"**Where in the dashboard:** {where or 'not said'}", "", words, *(["", f"**Known source:** {link}"] if link else []), *(["", "```", details.replace("```", ""), "```"] if details else [])]
    return title, "\n".join(lines)


def address(request):
    """The page on GitHub with the request filled in, or None as long as the project has no page."""
    if not PROJECT.startswith("https://"):
        return None
    title, text = written(request["kind"], request["where"], request["words"], request.get("link", ""), request.get("details", ""))
    return f"{PROJECT.rstrip('/')}/issues/new?" + urllib.parse.urlencode({"title": title, "body": text})


def kept():
    """The requests that weren't opened on GitHub yet, the oldest first."""
    return store.read_json(FILE, [])


def keep(kind, where, words, link="", details=""):
    r = {"kind": kind, "where": where, "words": words.strip(), "link": link.strip(), "at": int(time.time()), **({"details": details} if details else {})}
    store.write_json(FILE, [*kept(), r][-50:])
    return r


def done(request):
    store.write_json(FILE, [r for r in kept() if r != request])
