"""The user's own documents, searched together with the rest of the library: PDF, text, web pages, EPUB, Word and OpenDocument.
A copy is kept in ~/Documents/Dashboard, the words of it in documents.db there. They are only ever read as text."""
import html
import os
import re
import shutil
import sqlite3
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

FOLDER = os.path.expanduser("~/Documents/Dashboard")
ADDRESS = "file://" + urllib.parse.quote(FOLDER) + "/"
KINDS = (".pdf", ".txt", ".md", ".html", ".htm", ".epub", ".docx", ".odt")
MOST = 400_000_000              # of text unpacked from one file


def db(write=False):
    path = f"{FOLDER}/documents.db"
    if not write:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) if os.path.exists(path) else None
    os.makedirs(FOLDER, exist_ok=True)
    d = sqlite3.connect(path, timeout=20)
    d.executescript("create table if not exists doc(id integer primary key, file text unique, title text, bytes int, pages int);"
                    "create virtual table if not exists page using fts5(title, text, doc unindexed, no unindexed, tokenize='unicode61 remove_diacritics 2');")
    return d


def plain(markup):
    """The words of a web page, each paragraph on a line of its own."""
    t = re.sub(r"(?is)<(script|style|head)\b.*?</\1\s*>", " ", markup)
    t = re.sub(r"(?i)</?(?:p|div|br|h\d|li|tr|section)\b[^>]*>", "\n", t)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\r\f\v]+", " ", html.unescape(re.sub(r"<[^>]*>", " ", t)))).strip()


def cut(text, long=1500):
    """A long text in pieces of about a page, at the ends of paragraphs."""
    out, now = [], ""
    for p in text.split("\n"):
        while len(p) > 2 * long:
            p, more = p[:long], p[long:]
            out.append(now + p)
            now, p = "", more
        now += p + "\n"
        if len(now) > long:
            out.append(now)
            now = ""
    return [x.strip() for x in [*out, now] if x.strip()]


def inside(z, name):
    i = z.getinfo(name)
    if i.file_size > MOST:
        raise ValueError("that document is too large")
    return z.read(i)


def pages(path, kind):
    """The text of each page."""
    if kind == ".pdf":
        r = subprocess.run(["pdftotext", "-q", "-enc", "UTF-8", os.path.abspath(path), "-"], capture_output=True, timeout=600)
        if r.returncode:
            raise ValueError("that PDF can't be read: it is damaged or locked with a password")
        return [re.sub(r"[ \t]+", " ", p).strip() for p in r.stdout.decode("utf-8", "replace").split("\f")][:-1] or [""]
    if kind in (".epub", ".docx", ".odt"):
        try:
            with zipfile.ZipFile(path) as z:
                if kind == ".epub":
                    names = [n for n in z.namelist() if re.search(r"\.x?html?$", n, re.I)]
                    return [p for n in names for p in cut(plain(inside(z, n).decode("utf-8", "replace")))]
                raw = inside(z, "word/document.xml" if kind == ".docx" else "content.xml")
                if b"<!ENTITY" in raw[:20000]:
                    raise ValueError("that document isn't safe to open")
                out = []
                for p in ET.fromstring(raw).iter():
                    if p.tag.rsplit("}", 1)[-1] in ("p", "h"):
                        out.append("".join(p.itertext()))
                return cut("\n".join(out))
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
            raise ValueError("that document is damaged") from e
    if os.path.getsize(path) > MOST:
        raise ValueError("that document is too large")
    with open(path, encoding="utf-8", errors="replace") as f:
        t = f.read()
    return cut(plain(t) if kind in (".html", ".htm") else t)


def add(path, name):
    """Takes a document in: a copy of the file, and its words -> how many pages. name: what it is called, with its ending."""
    stem, kind = os.path.splitext(os.path.basename(name))
    kind = kind.lower()
    if kind not in KINDS:
        raise ValueError("the dashboard can't read this kind of document")
    text = pages(path, kind)
    if not any(re.search(r"\w{3}", p) for p in text):
        raise ValueError("there are no words in that document: it is probably made of pictures")
    file = (re.sub(r"[^\w .,()&'+-]", "_", stem).strip(" .") or "document")[:120] + kind
    title = re.sub(r"[_\s]+", " ", stem).strip()
    d = db(True)
    if os.path.abspath(path) != f"{FOLDER}/{file}":
        shutil.copyfile(path, f"{FOLDER}/{file}")
    old = d.execute("select id from doc where file = ?", (file,)).fetchone()
    if old:
        d.execute("delete from page where doc = ?", old)
        d.execute("delete from doc where id = ?", old)
    i = d.execute("insert into doc(file, title, bytes, pages) values(?, ?, ?, ?)", (file, title, os.path.getsize(path), len(text))).lastrowid
    d.executemany("insert into page(title, text, doc, no) values(?, ?, ?, ?)", ((title, p, i, n) for n, p in enumerate(text, 1) if p))
    d.commit()
    d.close()
    if kind != ".pdf":
        write_words(file, title, text)
    return len(text)


def address(file, page=0):
    """A PDF as it is; of the others the words, on a page without anything that could run."""
    if file.endswith(".pdf"):
        return ADDRESS + urllib.parse.quote(file) + (f"#page={page}" if page else "")
    return ADDRESS + urllib.parse.quote(f"words/{file}.html") + (f"#p{page}" if page else "")


def write_words(file, title, text):
    os.makedirs(f"{FOLDER}/words", exist_ok=True)
    with open(f"{FOLDER}/words/{file}.html", "w", encoding="utf-8") as f:
        f.write('<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
                f"<title>{html.escape(title)}</title><style>body{{font:18px/1.5 Barlow,sans-serif;max-width:46em;margin:2em auto;padding:0 1em}}div{{white-space:pre-wrap;margin-bottom:1em}}</style><h1>{html.escape(title)}</h1>"
                + "".join(f'<div id="p{n}">{html.escape(p)}</div>' for n, p in enumerate(text, 1)))


def all_():
    """[(title, bytes, pages, address)]"""
    d = db()
    if not d:
        return []
    try:
        return [(t, b, p, address(f)) for f, t, b, p in d.execute("select file, title, bytes, pages from doc order by title")]
    except sqlite3.Error:
        return []
    finally:
        d.close()


def search(words, most=6):
    """The pages with these words -> [{title, text, page, url, score}], the best first: all the words, else some."""
    ws = ['"' + w.replace('"', "") + '"' for w in words if re.search(r"\w", w)]
    d = db() if ws else None
    if not d:
        return []
    out = []
    try:
        for q in (" AND ".join(ws), " OR ".join(ws)):
            for t, x, no, f, s in d.execute("select page.title, snippet(page, 1, '', '', ' … ', 60), page.no, doc.file, bm25(page, 3.0, 1.0) from page join doc on doc.id = page.doc where page match ? order by 5 limit ?", (q, most)):
                if (f, no) not in [(o["file"], o["page"]) for o in out]:
                    out.append({"title": t, "text": " ".join(x.split()), "page": no, "file": f, "url": address(f, no), "score": -s})
            if out:
                break
    except sqlite3.Error:
        return []
    finally:
        d.close()
    return out[:most]
