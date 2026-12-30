"""The page that a connector brings along: a web view of its own that reaches the connector's folder and nothing else, except the names on
the internet that the person agreed to. What the finger does in it is seen by the dashboard itself, so no script can pretend a touch."""
import json
import mimetypes
import os
import re
import tempfile

from gi.repository import Gdk, Gio, GLib, Gtk

import connectors
import look
import smallwin
import units
from ui import L, button, hbox, let_go_with_window, vbox

COLOURS = {"day": {"sheet": "#F4F6F6", "field": "#FFFFFF", "ink": "#0E1518", "ink2": "#3C484E", "rule": "#B4BDC1", "fill": "#0E1518", "on-fill": "#FFFFFF", "live": "#00693A",
                   "caution-ink": "#7A4B00", "alarm-ink": "#C1001F"},
           "night": {"sheet": "#141C1F", "field": "#1E292D", "ink": "#D3DADB", "ink2": "#93A1A6", "rule": "#2D3A3F", "fill": "#A3B0B4", "on-fill": "#0C1214", "live": "#4CC38A",
                     "caution-ink": "#F0AA1E", "alarm-ink": "#FF7A7F"}}         # those of chart.css: tests/test_ownpage.py compares them
KEPT = os.path.expanduser("~/.local/share/radio-pages")          # what the pages keep, each in a folder of its own
HELD = 250                                                      # a finger that stays is told so often, out of the drawing loop


def web():
    """WebKit, or None where it isn't installed. Loaded only when a page is opened: it is large."""
    import gi
    try:
        gi.require_version("WebKit", "6.0")
        from gi.repository import WebKit
        return WebKit
    except (ValueError, ImportError):
        return None


def inside(root, uri, host):
    """The file in this folder that an address stands for, or None."""
    m = re.match(r"radio-page://([^/?#]*)/([^?#]*)", uri)
    path = GLib.Uri.unescape_string(m[2], None) if m and m[1] == host else None
    p = os.path.realpath(os.path.join(root, path)) if path else ""
    return p if p.startswith(os.path.realpath(root) + os.sep) and os.path.isfile(p) else None


def rules(host, internet):
    """Everything is blocked but the folder itself and the names that were agreed to, and those only encrypted. "blob:" is the page's own memory and what a person
    picked for it, never the internet; without it the page can't read a picked file."""
    allowed = [f"^radio-page://{re.escape(host)}/", "^blob:"] + [f"^(https|wss)://{re.escape(n.lower())}[:/]" for n in internet if re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", n)]
    return json.dumps([{"trigger": {"url-filter": ".*"}, "action": {"type": "block"}}] + [{"trigger": {"url-filter": a}, "action": {"type": "ignore-previous-rules"}} for a in allowed])


def dress():
    """What the root of the page is told: day or night, our colours, our units."""
    name = "night" if look.now == "night" else "day"
    return (f"(r=>{{r.dataset.look={json.dumps(name)};r.dataset.units={json.dumps(' '.join(units.words()))};"
            f"for(const[k,v]of Object.entries({json.dumps(COLOURS[name])}))r.style.setProperty('--'+k,v)}})(document.documentElement);")


def plain(dpi):
    """The zoom at which a page's pixel is one of ours. A web view enlarges everything by the desktop's font setting as well: KDE writes 144 dpi there for a screen
    at 1.5, and the page would have 853 pixels in place of 1280."""
    return min(3, max(0.25, 96 * 1024 / dpi)) if dpi > 0 else 1


BRIDGE = "window.radioPage={files:true,send:d=>webkit.messageHandlers.radio.postMessage(JSON.stringify({d:d===undefined?null:d})),onmessage:null,onback:null};"


class OwnPage(Gtk.Box):
    def __init__(self, app, radio):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self.app, self.radio, self.host = app, radio, re.sub(r"[^a-z0-9-]", "-", radio.found.key.lower()) or "radio"
        self.view, self.press, self.down, self.beat, self.said, self.which = None, 0, False, 0, 0, None
        self.connect("map", lambda *_: self.shown(True))
        self.connect("unmap", lambda *_: self.shown(False))
        let_go_with_window(self, lambda: self.finger(False))

    # ------------------------------------------------------------------ to and from the connector
    def tell(self, **m):
        if self.radio.status == "running":
            self.radio.put({"type": "page", **m})

    def shown(self, on):
        if on and self.view is None:
            self.open()
        if not on:
            self.finger(False)
        self.tell(shown=on)

    def touched(self, kind, which, e=None):
        """What the screen says itself: the first finger, or the left button of the mouse. Another finger beside it changes nothing, and its lift ends nothing."""
        T = Gdk.EventType
        if kind == T.TOUCH_BEGIN or kind == T.BUTTON_PRESS and e.get_button() == Gdk.BUTTON_PRIMARY:
            if not self.down:
                self.which = which
                self.finger(True)
        elif kind == T.GRAB_BROKEN or (kind in (T.TOUCH_END, T.TOUCH_CANCEL) or kind == T.BUTTON_RELEASE and e.get_button() == Gdk.BUTTON_PRIMARY) and which == self.which:
            self.finger(False)
        return False                                                # and the page gets it as well

    def finger(self, down):
        """Each touch has a number of its own, from the same counter as "Hold to talk"."""
        if down == self.down:
            return
        self.down = down
        if down:
            self.press = next(self.app.conn.presses)
            self.said = connectors.now()
            self.beat = self.beat or self.add_tick_callback(self.still)
        elif self.beat:
            self.remove_tick_callback(self.beat)
            self.beat = 0
        self.tell(press=self.press, down=down)

    def still(self, *_):
        """While the finger stays: a dashboard that stands still says nothing, and what the page sends ends by itself."""
        t = connectors.now()
        if t - self.said >= HELD / 1000 and not self.radio.out:
            self.said = t
            self.tell(press=self.press, down=True)
        return True

    def from_page(self, _manager, value):
        try:
            d = json.loads(value.to_string())["d"]
        except (ValueError, KeyError, TypeError):
            return
        self.tell(data=d, press=self.press, down=self.down)

    def to_page(self, data):
        if self.view:
            self.run(f"radioPage.onmessage&&radioPage.onmessage({json.dumps(data)})")

    def run(self, script):
        self.view.evaluate_javascript(script, -1, None, None, None, None)

    def back(self):
        """The page is asked first: it may only have to go back a step inside."""
        def said(view, res):
            try:
                stays = view.evaluate_javascript_finish(res).to_boolean()
            except GLib.Error:
                stays = False
            if not stays:
                self.app.go_page("sdr")
        self.view.evaluate_javascript("!!(radioPage.onback&&radioPage.onback())", -1, None, None, None, said)
        return True

    def dress(self):
        """Day or night, or other units."""
        if self.view:
            self.run(dress())

    # ------------------------------------------------------------------ the web view
    def say(self, text, key=None):
        while c := self.get_first_child():
            self.remove(c)
        self.append(vbox(L(text, "body"), *([hbox(key)] if key else []), spacing=14, margin_start=20, margin_end=20, margin_top=24))

    def open(self):
        W = web()
        if not W:
            self.say("This radio brings a page of its own. To show it, the system needs the package webkitgtk-6.0.")
            return
        while c := self.get_first_child():
            self.remove(c)
        below, page = os.path.split(self.radio.found.page["file"])
        root = os.path.join(self.radio.found.folder, below)         # the folder of the page, not the whole program
        keep = tempfile.mkdtemp() if self.app.testing else os.path.join(KEPT, self.host)

        def serve(r):
            p = inside(root, r.get_uri(), self.host)
            if not p:
                r.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "not there", Gio.IOErrorEnum.NOT_FOUND))
                return
            with open(p, "rb") as f:
                d = f.read()
            s = W.URISchemeResponse.new(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(d)), len(d))
            s.set_content_type(mimetypes.guess_type(p)[0] or "application/octet-stream")
            r.finish_with_response(s)

        def policy(_w, d, kind):
            """It stays in its folder, and opens no windows. A file that the page made itself and hands out ("blob:") is saved instead of opened."""
            if kind == W.PolicyDecisionType.NAVIGATION_ACTION and d.get_navigation_action().get_request().get_uri().startswith(f"blob:radio-page://{self.host}/"):
                d.download()
                return True
            if kind == W.PolicyDecisionType.NEW_WINDOW_ACTION or kind == W.PolicyDecisionType.NAVIGATION_ACTION and \
                    not d.get_navigation_action().get_request().get_uri().startswith((f"radio-page://{self.host}/", "about:blank")):
                d.ignore()
                return True
            return False
        net = W.NetworkSession.new(keep, os.path.join(keep, "cache"))
        net.connect("download-started", lambda _n, d: self.save(d))
        ctx = W.WebContext()
        ctx.register_uri_scheme("radio-page", serve)
        for safe in (ctx.get_security_manager().register_uri_scheme_as_secure, ctx.get_security_manager().register_uri_scheme_as_cors_enabled):
            safe("radio-page")
        man = W.UserContentManager()
        man.register_script_message_handler("radio", None)
        man.connect("script-message-received::radio", self.from_page)
        man.add_script(W.UserScript.new(BRIDGE + dress(), W.UserContentInjectedFrames.TOP_FRAME, W.UserScriptInjectionTime.START, [f"radio-page://{self.host}/*"], None))
        v = self.view = W.WebView(web_context=ctx, network_session=net, user_content_manager=man, vexpand=True, hexpand=True)
        v.set_zoom_level(plain(Gtk.Settings.get_default().props.gtk_xft_dpi))
        s = v.get_settings()
        s.set_enable_media_stream(False)
        s.set_enable_webrtc(False)
        s.set_media_playback_requires_user_gesture(True)
        s.set_enable_back_forward_navigation_gestures(False)
        v.connect("decide-policy", policy)
        v.connect("permission-request", lambda _v, r: (r.deny(), True)[1])
        v.connect("create", lambda *_: None)
        v.connect("run-file-chooser", lambda _v, r: self.pick(r))
        v.connect("context-menu", lambda *_: True)
        v.connect("web-process-terminated", lambda *_: (self.radio.page_over(), self.gone()))
        v.connect("load-changed", lambda _v, e: self.radio.page_over() if e == W.LoadEvent.COMMITTED else None)       # not at STARTED: a file that is saved begins like that too
        g = self.touch = Gtk.EventControllerLegacy(propagation_phase=Gtk.PropagationPhase.CAPTURE)         # a gesture ends as soon as the web view claims the touch
        g.connect("event", lambda g, _e: (e := g.get_current_event()) and self.touched(e.get_event_type(), e.get_event_sequence(), e) or False)     # _e is None in this binding
        v.add_controller(g)
        k = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        k.connect("key-pressed", lambda _k, key, *_: key in (Gdk.KEY_Escape, Gdk.KEY_Back) and self.back())
        v.add_controller(k)
        store = W.UserContentFilterStore.new(os.path.join(keep, "filters"))

        def ready(st, res):
            """Without its rules it isn't opened at all."""
            try:
                man.add_filter(st.save_finish(res))
            except GLib.Error:
                self.gone("The page can't be shown: its protection couldn't be set up.")
                return
            v.load_uri(f"radio-page://{self.host}/{GLib.Uri.escape_string(page, None, True)}")
        store.save("own", GLib.Bytes.new(rules(self.host, self.radio.found.internet).encode()), None, ready)
        self.append(v)

    def gone(self, why="The radio's page has stopped."):
        self.finger(False)
        self.view = None
        self.say(why, button("Open it again", self.open, "key main"))

    def pick(self, request):
        """The page wants a file: a person picks it, and the page gets that one and no other."""
        def chosen(dialog, res):
            try:
                got = dialog.open_multiple_finish(res) if several else [dialog.open_finish(res)]
                request.select_files([f.get_path() for f in got if f.get_path()])
            except GLib.Error:
                request.cancel()
        several = request.get_select_multiple()
        dialog = Gtk.FileDialog(title="Pick a file for the radio's page")
        (dialog.open_multiple if several else dialog.open)(self.app.win, smallwin.asking(), chosen)
        return True

    def save(self, download):
        """A file out of the page: where it goes is asked."""
        def ask(d, name):
            def chosen(dialog, res):
                try:
                    d.set_destination(dialog.save_finish(res).get_path())
                except GLib.Error:
                    d.cancel()
            Gtk.FileDialog(title="Save the file from the radio's page", initial_name=os.path.basename(name) or "file").save(self.app.win, smallwin.asking(), chosen)
            return True
        download.connect("decide-destination", ask)
