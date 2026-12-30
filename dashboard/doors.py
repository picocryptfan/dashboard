"""Who may hand in ship reports (UDP 10111) and what WSJT-X decodes (UDP 2237). Neither has a password: on a Wi-Fi with strangers anybody could put
ships on the map or contacts into the log. So only programs on this device count, until somebody says that other computers may too (settings key
"others_feed"). Who tried is remembered: then System shows the switch for it."""
import functools
import ipaddress
import socket
import time

TRIED = {}                  # "ships" or "wsjtx" -> (address, when)


@functools.lru_cache(maxsize=256)
def _own(addr, _minute):
    try:
        if ipaddress.ip_address(addr).is_loopback:
            return True
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((addr, 0))           # only an address of this device can be taken
        return True
    except (OSError, ValueError):
        return False


def own(addr):
    """Is this one of the device's own addresses? They change with the network, so an answer counts for a minute."""
    return _own(addr, int(time.monotonic() // 60))


def welcome(kind, addr, settings):
    """May what came from this address be used?"""
    if own(addr) or settings.get("others_feed"):
        return True
    TRIED[kind] = addr, time.time()
    return False


def words():
    """'192.0.2.7 sends ship reports' for the settings; '' when nobody tried."""
    what = {"ships": "ship reports", "wsjtx": "what WSJT-X hears"}
    return ", ".join(f"{a} sends {what[k]}" for k, (a, _t) in sorted(TRIED.items()))
