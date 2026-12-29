"""Docs page: the offline library (Kiwix ZIM files served by kiwix-serve on localhost) inside the dashboard."""
import glob
import os
import urllib.parse

from gi.repository import GLib, Gtk

import owndocs
from ui import L, hbox, icon_button, keyboard_on_focus, spawn, vbox

KIWIX = "http://127.0.0.1:8090"
ZIMDIR = os.path.expanduser("~/Kiwix")

try:
    import gi
    gi.require_version("WebKit", "6.0")
    from gi.repository import WebKit
except (ImportError, ValueError):
    WebKit = None


class DocsPage:
    def build_docs_page(self):
        bar = hbox(spacing=8, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        back = icon_button("arrow_back", "Back", "pill")
        fwd = icon_button("arrow_forward", "Forward", "pill")
        home = icon_button("home", "Library", "pill")
        self.docs_search = keyboard_on_focus(Gtk.SearchEntry(
            placeholder_text="Search all offline docs (Wikipedia, radio Q&A, first aid, repair…)", hexpand=True), self)
        zo = icon_button("remove", "Smaller text", "pill")
        zi = icon_button("add", "Bigger text", "pill")
        for w in (back, fwd, home, self.docs_search, zo, zi):
            bar.append(w)
        self.docs_added = set()
        self.docs_status = L("", "row-sub", margin_start=14, margin_bottom=4)
        page = vbox(bar, self.docs_status, spacing=0)
        if WebKit is None:
            page.append(L("The web view (WebKitGTK 6) isn't installed, so the library can't show here. "
                          "The Ask page can still search it.", "body", margin_start=14))
            return page
        self.web = WebKit.WebView(vexpand=True, hexpand=True)
        st = self.web.get_settings()
        st.set_enable_developer_extras(False)
        st.set_default_font_size(18)
        st.set_enable_smooth_scrolling(True)
        self.web.set_zoom_level(self.state.get("docs_zoom", 1.1))
        back.connect("clicked", lambda *_: self.web.go_back())
        fwd.connect("clicked", lambda *_: self.web.go_forward())
        home.connect("clicked", lambda *_: self.web.load_uri(KIWIX + "/"))
        zi.connect("clicked", lambda *_: self.docs_zoom(0.1))
        zo.connect("clicked", lambda *_: self.docs_zoom(-0.1))
        self.docs_search.connect("activate", self.on_docs_search)
        self.web.connect("decide-policy", self.on_docs_policy)
        self.web.connect("load-failed", self.on_docs_failed)
        page.append(self.web)
        self._docs_loaded = False
        return page

    def docs_zoom(self, dz):
        z = max(0.6, min(2.5, self.web.get_zoom_level() + dz))
        self.web.set_zoom_level(z)
        self.state["docs_zoom"] = z

    def docs_opened(self):
        if WebKit and not self._docs_loaded:
            self._docs_loaded = True
            GLib.timeout_add(300, lambda: (self.web.load_uri(KIWIX + "/"), False)[1])        # first the page, then the browser starts
        self.refresh_docs()

    def on_docs_search(self, *_):
        q = self.docs_search.get_text().strip()
        if q and WebKit:
            self.web.load_uri(f"{KIWIX}/search?pattern={urllib.parse.quote(q)}")

    def on_docs_policy(self, web, decision, dtype):
        # keep everything local: external links are not followed (would fail offline anyway)
        try:
            if dtype == WebKit.PolicyDecisionType.NAVIGATION_ACTION or dtype == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION:
                uri = decision.get_navigation_action().get_request().get_uri()
                if not uri.startswith((KIWIX, owndocs.ADDRESS, "about:")):
                    decision.ignore()
                    self.toast("External link — not available in the offline library.")
                    return True
                if dtype == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION:
                    decision.ignore()
                    web.load_uri(uri)
                    return True
        except Exception:
            pass
        return False

    def on_docs_failed(self, web, event, uri, err):
        # stopped by us or by another tap: nothing is wrong
        if err.matches(WebKit.NetworkError.quark(), WebKit.NetworkError.CANCELLED) or \
                err.matches(WebKit.PolicyError.quark(), WebKit.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE):
            return False
        if uri.startswith(KIWIX):
            web.load_html("<body style='background:#0f1216;color:#ddd;font:20px sans-serif;padding:40px'>"
                          "<h2>Offline library is starting…</h2><p>The docs server (kiwix-serve) isn't answering. "
                          "It starts automatically; tap the home button again in a few seconds.</p></body>", None)
            spawn(["systemctl", "--user", "restart", "kiwix-serve.service"])
            return True
        return False

    def refresh_docs(self):
        zims = glob.glob(f"{ZIMDIR}/*.zim")
        # add newly finished downloads to the library (kiwix-serve watches library.xml), each one once
        try:
            with open(f"{ZIMDIR}/library.xml") as f:
                lib = f.read()
        except OSError:
            lib = ""
        for z in zims:
            if os.path.basename(z) not in lib and z not in self.docs_added:
                self.docs_added.add(z)
                spawn(["kiwix-manage", f"{ZIMDIR}/library.xml", "add", z])
        parts = glob.glob(f"{ZIMDIR}/*.zim.part")

        def gb(files):
            return sum(os.path.getsize(p) for p in files if os.path.exists(p)) / 1e9
        txt = f"{len(zims)} libraries · {gb(zims):.1f} GB on this device · all offline"
        if parts:
            name = os.path.basename(parts[0]).split("_20")[0]
            txt += f" · downloading {len(parts)} more ({name}, {gb(parts):.1f} GB so far)"
        self.docs_status.set_text(txt)
