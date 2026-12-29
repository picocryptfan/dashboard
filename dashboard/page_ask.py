"""Ask page: the onboard assistant. Searches the offline docs, frequency list and logbook (and the web when
online). What a source says is shown word for word; no language model writes answers."""
import re
import sys
import threading

from gi.repository import GLib, Gtk

import answers
import assistant
import feeds
from geo import fmt_latlon, to_grid
from ui import L, button, card, clear, esc, hbox, keyboard_on_focus, row, scrolled, vbox

EXAMPLES = ["Marine weather channels", "How do I treat hypothermia?", "CB trucker channel",
            "How to tie a bowline", "log VE3ABC 20m SSB 59 57", "Tide stations near Vancouver"]


class AskPage:
    def build_ask_page(self):
        self.ask_busy = False
        self.ask_entry = keyboard_on_focus(Gtk.Entry(placeholder_text="Ask anything: first aid, frequencies, "
                                                     "repairs, knots… or “log VE3ABC 20m SSB 59”",
                                                     hexpand=True), self)
        self.ask_entry.add_css_class("big-entry")
        self.ask_entry.connect("activate", lambda *_: self.on_ask())
        self.ask_btn = button("Ask", self.on_ask, "big accent-btn", "search")
        self.ask_web = Gtk.CheckButton(label="Search the web too when online", active=True)
        chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=6, column_spacing=8,
                            row_spacing=8)
        for ex in EXAMPLES:
            chips.append(button(ex, lambda ex=ex: (self.ask_entry.set_text(ex), self.on_ask()), "pill"))
        self.ask_answer = L("", "ask-answer", markup=True, wrap=True, selectable=True)
        self.ask_status = L("", "row-sub")
        self.ask_confirm = vbox(spacing=8, visible=False)
        self.ask_sources = vbox(spacing=6)
        top = card("Ask", hbox(self.ask_entry, self.ask_btn, spacing=10), self.ask_web, chips,
                   icon="forum")
        ans = card("Answer", self.ask_status, self.ask_answer, self.ask_confirm)
        src = card("Sources", self.ask_sources)
        self.ask_cards = (ans, src)
        for c in self.ask_cards:            # nothing to show before the first question
            c.set_visible(False)
        note = L("Answers are quoted word for word from the offline library and lists, or there is none. "
                 "Nothing is made up by a language model. For an emergency call 911 or VHF channel 16.", "row-sub")
        page = vbox(top, ans, src, note, spacing=14, margin_top=14, margin_bottom=14, margin_start=14,
                    margin_end=14)
        return scrolled(page)

    # ------------------------------------------------------------------ ask
    def ask_question(self, q):
        """Asked by another page."""
        self.ask_entry.set_text(q)
        self.on_ask()

    def on_ask(self):
        q = self.ask_entry.get_text().strip()
        if not q or self.ask_busy:
            return
        clear(self.ask_confirm)
        self.ask_confirm.set_visible(False)
        for c in self.ask_cards:
            c.set_visible(True)
        rec = assistant.parse_log(q)
        if rec:
            self.show_log_confirm(rec)
            return
        self.ask_busy = True
        self.ask_btn.set_sensitive(False)
        self.ask_answer.set_markup("")
        self.ask_status.set_text("Searching the offline library…")
        clear(self.ask_sources)
        online = feeds.Online.ok()
        use_web = self.ask_web.get_active()

        def work():
            try:
                a = answers.answer(q)
                exact = assistant.direct_answer(q, assistant.search_freqs(q, 6))
                src = [{"title": a["title"], "text": a["from"], "url": a["url"], "kind": "web" if a["kind"] in ("aid", "howto") else "doc"}] if a["text"] and not exact else []
                have = {s["url"] for s in src}
                src += [s for s in assistant.gather(q, getattr(self, "logbook", None), online, False, use_web)]
                for c in a["cands"]:
                    if c["url"] not in have:
                        have.add(c["url"])
                        src.append({**c, "title": c["title"] + (f", page {c['page']}" if c.get("page") else "")})
            except Exception:
                sys.excepthook(*sys.exc_info())
                a, exact, src = {"kind": "none"}, None, []
            GLib.idle_add(self.show_sources, src)
            if exact:
                GLib.idle_add(self.show_exact, exact)
            elif a["kind"] == "none":
                GLib.idle_add(self.ask_finish, "No certain answer in the offline library. These come closest:" if src else "Nothing found.")
            else:
                GLib.idle_add(self.show_passage, a)
        threading.Thread(target=work, daemon=True).start()

    def show_passage(self, a):
        """What the source says, unchanged."""
        text = re.sub(r"(?<![\w.])(\d{1,2}) (?=[A-Z])", r"\n\1. ", a["text"]) if a["kind"] == "aid" else a["text"]
        head = {"aid": "If it is serious, call 911 first.\n", "howto": "In danger, call 911 first. On the water, channel 16.\n"}.get(a["kind"], "")
        self.ask_answer.set_markup(f"<b>{esc(a['title'])}</b>\n{esc(head + text.strip())}")
        return self.ask_finish("Word for word from " + a["from"])

    def show_exact(self, text):
        """An answer straight from the frequency list, with our position added when it's an emergency."""
        text = esc(text)
        if text.startswith("EMERGENCY"):
            text = text.replace("EMERGENCY", "<b>EMERGENCY</b>", 1)
            if self.me:
                text += f"\n<b>Your position: {esc(fmt_latlon(*self.me))} · grid {esc(to_grid(*self.me, 6))}</b>"
        self.ask_answer.set_markup(text)
        return self.ask_finish("")

    def ask_finish(self, msg):
        self.ask_busy = False
        self.ask_btn.set_sensitive(True)
        self.ask_status.set_text(msg)
        return False

    def show_sources(self, src):
        clear(self.ask_sources)
        if not src:
            self.ask_sources.append(L("Nothing found.", "row-sub"))
        for i, s in enumerate(src, 1):
            right = None
            if s["kind"] == "doc":
                right = button("Open", lambda s=s: self.ask_open_doc(s["url"]), "pill")
            elif s["kind"] == "web":
                right = button("Open", lambda s=s: Gtk.UriLauncher.new(s["url"]).launch(self.win, None, None, None),
                               "pill")
            elif s["kind"] == "freq" and s.get("mode") not in (None, "", "none"):
                right = button("Listen", lambda s=s: (self.go_page("sdr"),
                                                      self.on_listen(int(round(s["mhz"] * 1e6)), s["mode"])),
                               "pill")
            elif s["kind"] == "signal":
                right = button("Open", lambda s=s: self.open_signals(came="ask", name=s["title"]), "pill")
            kind = {"signal": "graphic_eq", "doc": "menu_book", "web": "public", "freq": "radio", "log": "edit_note"}.get(s["kind"])
            if i > 8:
                break
            self.ask_sources.append(row(f"[{i}] {esc(s['title'])}", esc(s["text"][:180]), right=right, left=kind))
        return False

    def ask_open_doc(self, url):
        self.go_page("docs")
        if getattr(self, "web", None):
            self.web.load_uri(url)

    # ------------------------------------------------------------------ "log …" (tap to confirm)
    def show_log_confirm(self, rec):
        desc = " · ".join(f"{k.replace('_', ' ')} {v}" for k, v in rec.items() if k != "call")
        self.ask_answer.set_markup(f"Add <b>{esc(rec['call'])}</b> to the logbook?\n{esc(desc)}")
        self.ask_status.set_text("Nothing is saved until you tap Add.")

        def add():
            ok = self.logbook.add(**rec) if getattr(self, "logbook", None) else False
            self.ask_confirm.set_visible(False)
            self.ask_answer.set_markup(f"Logged <b>{esc(rec['call'])}</b>." if ok else
                                       "Not logged (duplicate in the last 2 minutes, or no logbook).")
            self.ask_status.set_text("")
        clear(self.ask_confirm)
        self.ask_confirm.append(hbox(button("Add to logbook", add, "pill accent-btn"),
                                     button("Cancel", lambda: (self.ask_confirm.set_visible(False),
                                                               self.ask_answer.set_markup("Cancelled.")), "pill"),
                                     spacing=10))
        self.ask_confirm.set_visible(True)
        clear(self.ask_sources)
