"""The public catalogue of the Kiwix library: books for use without internet, in every language, and getting them.
What the catalogue says is only ever read as text. The books are kept in ~/Kiwix, where kiwix-serve finds them."""
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import store

SITE = "https://library.kiwix.org/catalog/v2/"
CACHE = os.path.expanduser("~/.cache/gridsquare/books")
FOLDER = os.path.expanduser("~/Kiwix")
A, DC = "{http://www.w3.org/2005/Atom}", "{http://purl.org/dc/terms/}"
# what is useful on the road, on the water and in trouble, the most useful first; the rest comes after it
FIRST = [re.compile(p, re.I) for p in (r"wikipedia_\w+_medicine|mdwiki", r"zimgit-medicine|medicine|first.?aid|nhs\.uk|quickguides", r"zimgit-(?:water|post|food|knots)|ready\.gov|disaster", r"surviv|prepper|ekopedia|selfreliance|appropedia|usda",
                                       r"ham\.stack", r"mechanics\.stack|ifixit", r"wikivoyage", r"outdoors|knots|cooking|gardening|diy\.stack", r"^wikipedia_\w+_all", r"wiktionary|wikibooks|vikidia|wikisource", r"^wikipedia")]
WHAT = {"maxi": "with pictures", "nopic": "without pictures", "mini": "only the beginnings"}


def fetched(what, name, days=7):
    """A page of the catalogue: the saved one while it is fresh, or when there is no internet."""
    path = f"{CACHE}/{name}.xml"
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < days * 86400:
        return path
    try:
        with urllib.request.urlopen(urllib.request.Request(SITE + what, headers={"User-Agent": store.UA}), timeout=40) as r:
            data = r.read(40_000_000)
        ET.fromstring(data)
        os.makedirs(CACHE, exist_ok=True)
        with open(path + ".new", "wb") as f:
            f.write(data)
        os.replace(path + ".new", path)
    except (OSError, ET.ParseError):
        if not os.path.exists(path):
            raise OSError("the catalogue of books can't be reached: this needs internet") from None
    return path


def languages():
    """[(code, name in that language, how many books)], those with the most first."""
    out = []
    for e in ET.parse(fetched("languages", "languages", 30)).getroot().iter(A + "entry"):
        n = e.find("{http://purl.org/syndication/thread/1.0}count")
        link = e.find(A + "link")
        many = n.text if n is not None else link.get("{http://purl.org/syndication/thread/1.0}count") if link is not None else 0
        out.append((e.findtext(DC + "language") or "", e.findtext(A + "title") or "", int(many or 0)))
    return sorted((x for x in out if re.fullmatch(r"[a-z]{2,3}", x[0])), key=lambda x: (-x[2], x[1]))


def catalogue(language):
    """[{name, title, about, size, url, file, date}] for a language, the useful ones first."""
    if not re.fullmatch(r"[a-z]{2,3}", language):
        raise ValueError(language)
    out = []
    for e in ET.parse(fetched(f"entries?lang={language}&count=-1", language)).getroot().iter(A + "entry"):
        link = next((x for x in e.findall(A + "link") if "acquisition" in x.get("rel", "") and x.get("type") == "application/x-zim"), None)
        if link is None:
            continue
        url = link.get("href", "").removesuffix(".meta4")
        u, file = urllib.parse.urlsplit(url), os.path.basename(urllib.parse.urlsplit(url).path)
        if u.scheme != "https" or not (u.hostname or "").endswith("kiwix.org") or not re.fullmatch(r"[\w.+-]+\.zim", file):
            continue
        name, flavour = e.findtext(A + "name") or "", WHAT.get(e.findtext(A + "flavour") or "", "")
        rank = next((i for i, p in enumerate(FIRST) if p.search(name)), len(FIRST) + (name.startswith("ted_")))
        out.append({"name": name, "title": (e.findtext(A + "title") or name) + (f", {flavour}" if flavour else ""), "about": e.findtext(A + "summary") or "", "size": int(link.get("length") or 0),
                    "url": url, "file": file, "date": (e.findtext(DC + "issued") or "")[:10], "rank": rank})
    return sorted(out, key=lambda b: (b["rank"], b["name"], b["size"]))


def matching(books, text):
    ws = text.lower().split()
    return [b for b in books if all(w in f"{b['name']} {b['title']} {b['about']}".lower() for w in ws)]


def have(file):
    """Whether this book, of any date, is here."""
    stem = re.sub(r"_\d{4}-\d\d\.zim$", "", file)
    try:
        return any(re.sub(r"_\d{4}-\d\d\.zim$", "", f) == stem for f in os.listdir(FOLDER) if f.endswith(".zim"))
    except OSError:
        return False


def shelve(path):
    """Tells the library about a book. False when it isn't one."""
    return subprocess.run(["kiwix-manage", f"{FOLDER}/library.xml", "add", path], capture_output=True).returncode == 0


def get(url, say, room):
    """Fetches a book; a broken-off download goes on where it stopped."""
    u, file = urllib.parse.urlsplit(url), os.path.basename(urllib.parse.urlsplit(url).path)
    if u.scheme != "https" or not (u.hostname or "").endswith("kiwix.org") or not re.fullmatch(r"[\w.+-]+\.zim", file):
        raise ValueError("that is no address of the Kiwix library")
    os.makedirs(FOLDER, exist_ok=True)
    path, part, tries, t_last = f"{FOLDER}/{file}", f"{FOLDER}/{file}.part", 0, 0
    while not os.path.exists(path):
        got = os.path.getsize(part) if os.path.exists(part) else 0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": store.UA, **({"Range": f"bytes={got}-"} if got else {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                if got and r.status != 206:
                    got = 0
                total = got + int(r.headers.get("Content-Length") or 0)
                room((total - got) / 1)
                with open(part, "ab" if got else "wb") as f:
                    while b := r.read(1 << 20):
                        f.write(b)
                        got, tries = got + len(b), 0
                        if time.time() - t_last > 3:
                            say(f"{file}: {got // 1_000_000:,}/{total // 1_000_000:,} MB")
                            t_last = time.time()
            if got < total:
                raise OSError("it broke off")
            with open(part, "rb") as f:
                if f.read(4) != b"ZIM\x04":
                    os.unlink(part)
                    raise ValueError("what came is not a book")
            os.replace(part, path)
        except OSError as e:
            if "free space" in str(e):
                raise
            tries += 1
            if tries > 30:
                raise OSError(f"{file} broke off, try again: what has come is kept") from e
            say(f"{file}: waiting for the internet ({tries})")
            time.sleep(min(120, 5 * tries))
    if not shelve(path):
        raise ValueError(f"{file} is damaged")
    return f"{file.removesuffix('.zim')}: in the library"
