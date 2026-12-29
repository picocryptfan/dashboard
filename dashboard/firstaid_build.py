"""firstaid_build.py: fetches the first aid advice of St John Ambulance (England) once, slowly, for this tablet's own offline use.
Kept word for word, except that the emergency number is Canada's 911. The file isn't part of the program and isn't passed on."""
import json
import os
import re
import sys
import time
import urllib.request

import answers
import store

SITE = "https://www.sja.org.uk"
OUT = os.path.expanduser("~/.local/share/gridsquare/firstaid.json")
LEAVE = ("duties", "patient-dignity", "drink-spiking", "earache", "hay-fever", "conjunctivitis", "emergency-situations")


def get(path):
    r = urllib.request.Request(SITE + path, headers={"User-Agent": store.UA})
    with urllib.request.urlopen(r, timeout=30) as f:
        return f.read().decode("utf-8", "replace")


def ours(t):
    t = re.sub(r"\b999 (?:or|/) ?112\b|\b112 (?:or|/) ?999\b|\b999\b", "911", t)
    return re.sub(r"\s+", " ", t).strip()


def card(page, path):
    ps = answers._paragraphs(page)
    title = next((h for h, _ in ps if h), path)
    head, parts = None, []
    for h, t in ps[1:]:
        if re.search(r"found this article helpful|donation", t):
            break
        if h != head:
            parts.append([ours(h), []])
            head = h
        parts[-1][1].append(ours(t))
    return {"title": ours(title), "about": ours(ps[0][1]) if ps else "", "parts": parts, "url": SITE + path}


def main():
    paths = sorted(set(re.findall(r'href="(/first-aid-advice/[a-z0-9-]+/)"', get("/first-aid-advice/"))))
    paths = [p for p in paths if not any(x in p for x in LEAVE)]
    out = {}
    for i, p in enumerate(paths, 1):
        time.sleep(1.5)
        try:
            out[p.split("/")[2]] = card(get(p), p)
        except (OSError, ValueError) as e:
            print("left out:", p, e, file=sys.stderr)
        print(i, len(paths), p, flush=True)
    with open(OUT + ".new", "w") as f:
        json.dump({"from": "St John Ambulance, sja.org.uk", "date": time.strftime("%Y-%m-%d"), "cards": out}, f, indent=1, ensure_ascii=False)
    os.replace(OUT + ".new", OUT)
    print("Done:", len(out))


if __name__ == "__main__":
    main()
