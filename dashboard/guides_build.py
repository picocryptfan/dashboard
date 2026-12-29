"""guides_build.py: makes the field guides (first aid, water, knots, food, disaster: PDF files inside the Kiwix library) searchable.
One passage of about 120 words per row, with the guide, the page and the heading above it. Runs once, about ten minutes."""
import ast
import glob
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

KIWIX = "http://127.0.0.1:8090/content/"
OUT = os.path.expanduser("~/.local/share/gridsquare/guides.db")


def get(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def books():
    for f in sorted(glob.glob(os.path.expanduser("~/Kiwix/zimgit-*.zim"))):
        yield os.path.basename(f)[:-4]


def listed(book):
    text = get(f"{KIWIX}{book}/database.js").decode("utf-8", "replace")
    return ast.literal_eval(text[text.index("["):text.rindex("]") + 1])


def passages(text):
    """[(page, heading, passage)]"""
    out = []
    for page, body in enumerate(text.split("\f"), 1):
        head, words = "", []
        for block in re.split(r"\n\s*\n", body):
            b = re.sub(r"(\w)-\n(\w)", r"\1\2", block)
            b = re.sub(r"\s+", " ", b).strip()
            if len(b) < 3 or sum(c.isalpha() for c in b) < len(b) * 0.55 or re.search(r"\.{5,}|(?: \.){4,}", b):
                continue
            if len(b) < 80 and not b.endswith((".", ",", ";")):
                if len(words) > 40:
                    out.append((page, head, " ".join(words)))
                    words = []
                head = b
                continue
            for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", b):
                words += s.split()
                if len(words) > 110:
                    out.append((page, head, " ".join(words[:260])))
                    words = []
        if len(words) > 25:
            out.append((page, head, " ".join(words)))
    return out


def one(job):
    book, d, fp = job
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(get(KIWIX + urllib.parse.quote(f"{book}/files/{fp}")))
            f.flush()
            text = subprocess.run(["pdftotext", "-enc", "UTF-8", f.name, "-"], capture_output=True, timeout=300).stdout.decode("utf-8", "replace")
        return book, d, fp, passages(text)
    except Exception as e:
        print("left out:", fp, repr(e)[:80], file=sys.stderr)
        return book, d, fp, []


def main():
    tmp = OUT + ".new"
    if os.path.exists(tmp):
        os.unlink(tmp)
    db = sqlite3.connect(tmp)
    db.execute("CREATE VIRTUAL TABLE guide USING fts5(title, heading, text, book UNINDEXED, file UNINDEXED, page UNINDEXED, tokenize='porter unicode61')")
    jobs = [(b, d, fp) for b in books() for d in listed(b) for fp in d["fp"] if fp.lower().endswith(".pdf")]
    n = 0
    with ThreadPoolExecutor(3) as pool:
        for i, (book, d, fp, ps) in enumerate(pool.map(one, jobs), 1):
            db.executemany("INSERT INTO guide VALUES (?,?,?,?,?,?)", [(d["ti"], h, t, book, fp, p) for p, h, t in ps])
            n += len(ps)
            print(i, len(jobs), d["ti"][:50], len(ps), flush=True)
    db.execute("INSERT INTO guide(guide) VALUES('optimize')")
    db.commit()
    db.close()
    os.replace(tmp, OUT)
    print("Done:", n, "passages")


if __name__ == "__main__":
    main()
