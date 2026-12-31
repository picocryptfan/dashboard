#!/usr/bin/env python3
"""Maps for wherever we are, without asking for them: map-around.timer runs this every ten minutes.

If there is Wi-Fi (or a cable) that isn't paid by the amount, it takes the last place the GPS gave and the planned
route, and adds the areas there that no map download covers yet: topo sheets, elevation and nautical charts of Canada,
and what boat routes need in Canada and the United States. Over a phone's hotspot only if the user said so, and plugged in.
Street maps of all Canada are saved already. Plugged in, it also draws the street map there ahead of time.
Switch: Downloads page.
"""
import os
import shutil
import subprocess
import sys

import battery
import mapareas
import store
from geo import tile_x, tile_y

STATE = os.path.expanduser("~/.config/gridsquare.json")
STATUS = os.path.expanduser("~/.cache/gridsquare/map-around.status")
SERVICES = ("topo-sheets.service", "dem-fetch.service", "chart-fetch.service")
ROOM = 10e9                                 # bytes that stay free on the disk


def status(msg):
    if store.read_line(STATUS) != msg:
        store.write_status(STATUS, msg)


def ask(name):
    r = subprocess.run(["busctl", "get-property", "org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager",
                        "org.freedesktop.NetworkManager", name], capture_output=True, text=True, timeout=10).stdout.split()
    return int(r[1]) if len(r) == 2 else 0


def metered():
    return ask("Metered") in (1, 3)


def network():
    """"good", "paid" (a phone's hotspot, for example) or "none"."""
    if ask("Connectivity") != 4:            # 4: all of the internet
        return "none"
    return "paid" if metered() and (how() != "all" or on_battery()) else "good"


def how():
    """"off", "wifi" or "all": over a phone's hotspot too."""
    return mapareas.auto(store.read_json(STATE, {}))


def on_battery():
    return not battery.plugged()


def places():
    """Where we are and where we plan to go: [(lat, lon), …]."""
    me = store.read_json(STATE, {}).get("last_me")
    return ([tuple(me)] if me else []) + mapareas.along(mapareas.route())


def get_maps():
    where = places()
    if not where:
        return status("Waiting for a first GPS position")
    new = mapareas.missing(where)
    if not new:
        n = len(mapareas.added())
        return status("The maps for where you are, and for your route, are saved or already being downloaded"
                      + (f"; {n} areas added so far" if n else ""))
    net = network()
    if net != "good":
        return status(f"{len(new)} new areas around you need maps; waiting for Wi-Fi" + (
            " that isn't a phone's hotspot" if net == "paid" and how() != "all" else ", or for the charger" if net == "paid" else ""))
    if shutil.disk_usage(os.path.expanduser("~")).free < ROOM:
        return status(f"{len(new)} new areas around you need maps, but the disk is nearly full")
    new = new[:mapareas.MOST]
    mapareas.add(new)
    subprocess.run(["systemctl", "--user", "restart", *SERVICES], timeout=60)       # they carry on where they were
    status(f"Getting the maps of {len(new)} new areas around you")


def draw_streets():
    """Draw the street map around us into the disk cache: far out for the whole region, closer in nearby."""
    if on_battery():
        return
    state = store.read_json(STATE, {})
    me = state.get("last_me")
    if not me:
        return
    import vector
    scale = state.get("map_scale", 1)
    looks = [(dark, False, scale) for dark in {"light": (False,), "dark": (True,)}.get(state.get("map_colours"), (False, True))]
    r = vector.VectorRenderer()
    if not r.ok():
        return
    for z, reach in ((7, 9), (8, 6), (9, 4), (10, 2.5), (11, 0.8), (12, 0.4), (13, 0.2)):      # degrees of latitude
        for x in range(tile_x(me[1] - 1.5 * reach, z), tile_x(me[1] + 1.5 * reach, z) + 1):
            for y in range(tile_y(me[0] + reach, z), tile_y(me[0] - reach, z) + 1):
                for look in looks:
                    if not os.path.exists(r.disk_path(z, x, y, look)):
                        r.tile(z, x, y, look)


if __name__ == "__main__":
    if how() != "off":
        get_maps()
    else:
        status("Off")
    if "--no-drawing" not in sys.argv:
        draw_streets()
