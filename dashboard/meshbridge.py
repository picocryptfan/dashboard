"""Meshtastic bridge, run with venv-mesh/bin/python.

stdout: JSON lines  {"ev": "status"|"nodes"|"text", ...}
stdin:  JSON lines  {"cmd": "send", "text": "...", "to": "^all"|"!nodeid", "channel": 0}
argv: "auto" | serial path | "tcp:HOST", then "both" if MeshCore is switched on too
"""
import json
import os
import sys
import threading
import time

from pubsub import pub
import meshtastic.serial_interface
import meshtastic.tcp_interface
import serial.tools.list_ports

sys.path.append(os.path.dirname(os.path.abspath(__file__)))       # last: a library is never replaced by one of our files
import meshport  # noqa: E402

out_lock = threading.Lock()
radio = None            # the connected radio


def emit(**kw):
    with out_lock:
        sys.stdout.write(json.dumps(kw, default=str) + "\n")
        sys.stdout.flush()


def node_list(iface):
    res = []
    me = None
    try:
        me = iface.getMyNodeInfo().get("user", {}).get("id")
    except Exception:
        pass
    for nid, n in (iface.nodes or {}).items():
        u = n.get("user", {})
        p = n.get("position", {})
        dm = n.get("deviceMetrics", {})
        res.append({"id": u.get("id", nid), "long": u.get("longName", ""), "short": u.get("shortName", ""),
                    "hw": u.get("hwModel", ""), "lat": p.get("latitude"), "lon": p.get("longitude"),
                    "alt": p.get("altitude"), "snr": n.get("snr"), "heard": n.get("lastHeard"),
                    "hops": n.get("hopsAway"), "batt": dm.get("batteryLevel"), "me": u.get("id") == me})
    return res


def on_text(packet, interface):
    d = packet.get("decoded", {})
    emit(ev="text", frm=packet.get("fromId"), to=packet.get("toId"), text=d.get("text", ""),
         snr=packet.get("rxSnr"), ch=packet.get("channel", 0), ts=time.time())


def send_loop():
    """Messages to send, from the dashboard. Ends with it."""
    for line in sys.stdin:
        try:
            c = json.loads(line)
            if c.get("cmd") == "send" and c.get("text"):
                if radio is None:
                    raise RuntimeError("no radio connected")
                to = c.get("to", "^all")
                radio.sendText(c["text"], destinationId=to, channelIndex=int(c.get("channel", 0)))
                emit(ev="sent", text=c["text"], to=to, ts=time.time())
        except Exception as e:
            emit(ev="send_failed", text=str(e))
    os._exit(0)


def main():
    global radio
    target, both = (sys.argv[1:2] or ["auto"])[0], "both" in sys.argv[2:]
    pub.subscribe(on_text, "meshtastic.receive.text")
    threading.Thread(target=send_loop, daemon=True).start()
    while True:
        lock = None
        try:
            emit(ev="status", text=f"connecting ({target})…")
            if target.startswith("tcp:"):
                iface = meshtastic.tcp_interface.TCPInterface(hostname=target[4:])
            else:
                device, lock = meshport.choose(serial.tools.list_ports.comports(), both=both) if target == "auto" else (target, meshport.hold(target, "Meshtastic"))
                iface = meshtastic.serial_interface.SerialInterface(devPath=device)
            if not iface or not getattr(iface, "devPath", True):
                raise RuntimeError("no Meshtastic device found")
            info = iface.getMyNodeInfo() or {}
            emit(ev="status", text="connected", me=info.get("user", {}).get("longName", ""))
            radio = iface
        except (Exception, SystemExit) as e:        # the library exits when it finds several radios
            emit(ev="status", text=f"not connected: {e}")
            if lock:
                meshport.let_go(lock)
            time.sleep(20)
            continue

        try:
            while True:
                emit(ev="nodes", nodes=node_list(iface))
                time.sleep(10)
                if getattr(iface, "isConnected", None) is not None and not iface.isConnected.is_set():
                    raise RuntimeError("connection lost")
        except (Exception, SystemExit) as e:
            radio = None
            emit(ev="status", text=f"disconnected: {e}")
            try:
                iface.close()
            except Exception:
                pass
            if lock:
                meshport.let_go(lock)
            time.sleep(10)


if __name__ == "__main__":
    main()
