"""What the offline map data says about a tapped place, a search and a frequency (see datalayers.py)."""
import threading

from gi.repository import GLib

import datalayers
import dem
import layers
import places
import search
from ui import esc


class DataLayers:
    def init_data(self):
        self.place_info = None          # ((lat, lon), lines for its card)

    def data_on(self):
        """The data layers to draw; the shipping lanes only on nautical charts."""
        return {k for k in datalayers.FROM if self.layers.get(k) and (k != "lanes" or self.state.get("base") == "marine")}

    def look_up(self, lat, lon, points=True):
        """A place on the map was tapped: find what the data layers have there, in the background."""
        keys, zoom, here = self.data_on(), self.map.zoom, (lat, lon)
        chart = points and self.state.get("base") == "marine"

        def work():
            found = datalayers.points_at(lat, lon, zoom, keys) if points else []
            shop = places.at(lat, lon, zoom) if points and not found and self.places_shown() else None
            there = {}
            for what, name in datalayers.areas_at(lat, lon, keys):
                there.setdefault(what, []).append(name)
            lines = [f"{what}: {esc(', '.join(names))}" for what, names in there.items()]
            if self.layers.get("mine"):
                lines += [esc(s) for s in datalayers.mine_at(lat, lon, zoom)]
            lines += [esc(s) for s in datalayers.trail_lines(lat, lon, zoom, keys)]
            if "lanes" in keys:
                lines += [esc(s) for s in datalayers.lane_lines(lat, lon, zoom)]
            if (dem.elevation(lat, lon) or 0) <= 0.5:
                d = datalayers.depth_at(lat, lon)
                if d and d[1] > 0:
                    a, b = (f"{max(0, x):,.0f}" for x in d)
                    lines.append(f"Depth around here about {a if a == b else f'{a}–{b}'} m "
                                 "<span alpha='70%'>(world model below mean sea level, not for navigation)</span>")
            GLib.idle_add(done, found, shop, lines, self.chart_offline(lat, lon) if chart and not found else [])

        def done(found, shop, lines, signs):
            if self.selected != here:       # something else was tapped meanwhile
                return False
            if found:
                self.show_data(found)
            elif shop:
                self.select_object("place", search.result(shop, self.home()))
            else:
                if lines:
                    self.place_info = here, lines
                    self.update_info()
                if chart:
                    self.chart_touched(here, signs)
            return False
        threading.Thread(target=work, daemon=True).start()

    def show_data(self, found):
        """The card of an airport, harbour or radio station; found: all that are drawn at that place."""
        f = found[0]
        self.select_object("data", {"lat": f["geom"][0], "lon": f["geom"][1], "features": found})

    @staticmethod
    def data_card(o):
        """Title and lines of its card."""
        fs = o["features"]
        lines = [esc(s) for s in datalayers.details(fs[0])]
        if len(fs) > 1:
            names = list(dict.fromkeys(f["name"].strip() for f in fs[1:] if f["name"].strip() != fs[0]["name"].strip()))
            if names:
                lines.append(f"<span alpha='70%'>Also here: {esc(', '.join(names[:6]))}"
                             + (f" and {len(names) - 6} more" if len(names) > 6 else "") + "</span>")
        return esc(fs[0]["name"].strip()), lines

    # ------------------------------------------------------------------ who uses a frequency
    def licences(self, mhz, done, limit=30):
        """done([radio features], the nearest first) for a frequency in MHz."""
        here = self.home()

        def work():
            GLib.idle_add(done, layers.search_freq(mhz, 0.0026 if mhz > 30 else 0.0006, limit, near=here))
        threading.Thread(target=work, daemon=True).start()
