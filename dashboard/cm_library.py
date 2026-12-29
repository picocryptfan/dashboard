"""The library section of the second layout: Documents, with the books as keys first, and Ask, with the sources beside the answer."""
import os
import xml.etree.ElementTree as ET

from gi.repository import Gtk, Pango

import answers
from cm_books import AddPage
from cm_map import css, kids, take
from cm_radio import block, column, fitted
import owndocs
from page_ask import EXAMPLES
from page_docs import KIWIX, ZIMDIR
from ui import L, button, clear, hbox, vbox
from upright import Columns, across, not_on_phones, regrid

NAMES = {"zimgit-food-preparation": "Cooking and keeping food", "zimgit-knots": "Knots", "zimgit-medicine": "Medicine without a doctor", "zimgit-post-disaster": "After a disaster", "zimgit-water": "Water: finding, cleaning",
         "archlinux": "Arch Linux wiki", "ham.stackexchange.com": "Amateur radio, questions", "mechanics.stackexchange.com": "Vehicle repair, questions", "ifixit": "iFixit repair guides",
         "wikipedia_en_all": "Wikipedia", "wikipedia_en_medicine": "Wikipedia, medicine", "wikivoyage": "Wikivoyage travel guide"}
FIRST = ("wikipedia_en_medicine", "zimgit-medicine", "ham.", "mechanics", "ifixit", "zimgit-knots", "zimgit-water", "zimgit-post", "zimgit-food", "wikipedia_en_all", "wikivoyage")


def books():
    """[(name, what it is, bytes, address)] of the library, what is needed in trouble first."""
    try:
        found = ET.parse(f"{ZIMDIR}/library.xml").getroot().findall("book")
    except (OSError, ET.ParseError):
        return []
    out = {}
    for b in found:
        file = os.path.basename(b.get("path") or "")
        path = f"{ZIMDIR}/{file}"
        if file and os.path.exists(path):
            name = next((n for k, n in NAMES.items() if file.startswith(k)), b.get("title") or file)
            rank = next((i for i, k in enumerate(FIRST) if file.startswith(k)), len(FIRST))
            out[file] = rank, name, b.get("description") or "", os.path.getsize(path), f"{KIWIX}/content/{file.removesuffix('.zim')}"
    return [b[1:] for b in sorted(out.values())] + [(t, f"Your own, {n:,} pages", size, url) for t, size, n, url in owndocs.all_()]


class ChartLibrary(AddPage):
    # ------------------------------------------------------------------ Documents
    def build_docs_page(self):
        self.cm_pages["add"] = self.build_add_page()
        first = super().build_docs_page()
        bar = self.docs_search.get_parent()
        back, forward, home, _search, smaller, larger = kids(bar)
        web = getattr(self, "web", None)
        for w in (back, forward, home, self.docs_search, smaller, larger, self.docs_status, *([web] if web else [])):
            take(w)
        del first
        self.docs_search.set_placeholder_text("Search everything in the library")
        self.docs_search.set_hexpand(True)
        css(self.docs_status, "sm")
        for b in (back, forward, smaller, larger):
            css(b, "key icon")
        contents = button("All books", lambda: self.cm_docs_show("books"), "key", "menu_book")
        self.cm_read_keys = [back, forward, contents, smaller, larger]
        top = Columns(hbox(back, forward, contents, spacing=8), hbox(self.docs_search, button("Search", self.on_docs_search, "key main"), spacing=8, hexpand=True),
                      not_on_phones(hbox(smaller, larger, spacing=8)), spacing=8, phone_only=True, css_classes=["console-bar", "low"])       # two fingers do it on a phone
        self.cm_books = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        self.cm_docs = Gtk.Stack(vexpand=True, hexpand=True)
        shelf = vbox(block("Books", self.cm_books, right=self.docs_status, spacing=12), margin_start=20, margin_end=20, margin_top=12, margin_bottom=12)
        self.cm_docs.add_named(fitted(shelf), "books")
        self.cm_docs.add_named(web or L("The web view isn't installed, so books can't be shown here. Ask can still search them.", "body"), "read")
        self.cm_shelf = None
        self.cm_docs_show("books")
        return vbox(top, self.cm_docs, spacing=0)

    def cm_docs_show(self, what):
        self.cm_docs.set_visible_child_name(what)
        for b in self.cm_read_keys:
            b.set_visible(what == "read")

    def cm_open_book(self, url):
        if getattr(self, "web", None):
            self._docs_loaded = True            # it doesn't need to begin with the server's own list
            self.web.load_uri(url)
        self.cm_docs_show("read")

    def docs_opened(self):
        """The first layout opens the server's list of books; here the books are keys, and nothing has to be loaded for them."""
        self.refresh_docs()

    def on_docs_search(self, *_):
        if self.docs_search.get_text().strip():
            self._docs_loaded = True
            super().on_docs_search()
            self.cm_docs_show("read")

    def ask_open_doc(self, url):
        self._docs_loaded = True
        super().ask_open_doc(url)
        self.cm_docs_show("read")

    def refresh_docs(self):
        super().refresh_docs()
        self.docs_status.set_text(self.docs_status.get_text().replace(" libraries · ", " books, ").replace(" · all offline", ", all without internet").replace(" · ", ", "))
        shelf = books()
        if shelf == self.cm_shelf:
            return
        self.cm_shelf = shelf
        clear(self.cm_books)
        if not shelf:
            self.cm_books.attach(vbox(L("No books yet", "head"), L("An encyclopedia, a medical guide, repair manuals: under Add you choose them, and then they are here without internet.", "body"),
                                      hbox(button("Choose books", lambda: self.go_page("add"), "key main", "menu_book")), spacing=10), 0, 0, 2, 1)
        for i, (name, about, size, url) in enumerate(shelf):
            b = Gtk.Button(css_classes=["book"], hexpand=True, height_request=88)
            b.set_child(vbox(hbox(L(name, "head", wrap=False, ellipsize=3, hexpand=True), L(f"{size / 1e9:.1f} GB" if size > 1e8 else f"{size / 1e6:.0f} MB", "sm", wrap=False), spacing=8), L(about, "sm", wrap=False, ellipsize=3), spacing=0,
                             valign=Gtk.Align.CENTER))
            b.connect("clicked", lambda _b, u=url: self.cm_open_book(u))
            self.cm_books.attach(b, i % across(3, 1), i // across(3, 1), 1, 1)

    # ------------------------------------------------------------------ Ask
    def cm_wrong(self, key):
        """A card tapped (None: only the list). The list stays beside it, for the next one."""
        self.ask_cards[1].set_visible(False)
        self.ask_cards[0].set_visible(bool(key))
        if key:
            self.ask_confirm.set_visible(False)
            self.ask_entry.set_text("")
            self.show_passage(answers.howto_answer(key))

    def build_ask_page(self):
        first = super().build_ask_page()
        for w in (self.ask_entry, self.ask_btn, self.ask_web, self.ask_status, self.ask_answer, self.ask_confirm, self.ask_sources):
            take(w)
        del first
        css(self.ask_btn, "key main")
        css(self.ask_status, "sm")
        css(self.ask_answer, "say")
        self.ask_status.set_visible(False)
        self.ask_status.connect("notify::label", lambda w, _p: w.set_visible(bool(w.get_text())))
        css(self.ask_entry, "")
        self.ask_entry.set_placeholder_text("Ask about first aid, frequencies, repairs, knots, or write: log VE3ABC 20m SSB 59")
        bar = Columns(hbox(self.ask_entry, self.ask_btn, spacing=12, hexpand=True), self.ask_web, spacing=12, phone_only=True, css_classes=["console-bar", "low"])
        self.ask_web.set_label("Search the web too")
        examples = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        for i, q in enumerate(EXAMPLES):
            b = button(q, lambda q=q: (self.ask_entry.set_text(q), self.on_ask()), "key plain")
            examples.attach(b, i % 2, i // 2, 1, 1)
        regrid(examples, 2, 1)
        start = block("For example", examples, L("Answers are word for word from the books, the frequency list and the log, or there is none. Nothing is made up. "
                                                 "In an emergency call 911, or channel 16, 156.800 MHz.", "sm"), spacing=12)
        self.ask_answer.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        answer = block("Answer", self.ask_status, self.ask_answer, self.ask_confirm, spacing=10)
        wrong = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        for i, (k, c) in enumerate(list(answers.howto_cards()["cards"].items())):
            wrong.attach(button(c["title"], lambda k=k: self.cm_wrong(k), "key plain"), i % 3, i // 3, 1, 1)
        regrid(wrong, 3, 2)
        self.cm_wrong_list = block("If something goes wrong", wrong, L("Official advice, on the device. Injuries: ask, for example for a burn or a broken arm.", "sm"), spacing=10)
        sources = block("Sources", fitted(self.ask_sources), hbox(button("If something goes wrong", lambda: self.cm_wrong(None), "key small")), spacing=6, vexpand=True)
        self.ask_cards = (answer, sources)
        for c in self.ask_cards:
            c.set_visible(False)
        answer.connect("notify::visible", lambda w, _p: start.set_visible(not w.get_visible()))
        self.ask_answer.connect("notify::label", lambda w, _p: css(w, "say long" if len(w.get_text()) > 900 else "say"))        # no scrolling in an emergency
        # one of the two: where an answer comes from, or the list to tap
        sources.connect("notify::visible", lambda w, _p: self.cm_wrong_list.set_visible(not w.get_visible()))
        text = vbox(answer, start, spacing=18, margin_start=20, margin_end=20, margin_top=12, margin_bottom=12)
        left = Gtk.ScrolledWindow(child=text, hscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True, vexpand=True)
        return vbox(bar, Columns(column(660, left), vbox(self.cm_wrong_list, sources, margin_end=20, margin_top=12, margin_bottom=12, hexpand=True), spacing=12, vexpand=True, indent={1: 20}), spacing=0)
