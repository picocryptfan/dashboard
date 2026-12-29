"""Looking for a mesh radio opens only a port that is surely one: opening the cable of another radio can make it transmit."""
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp()      # the locks of the radios: other tests run at the same time
import meshport  # noqa: E402


def port(device, vid, product=None, manufacturer=None):
    return types.SimpleNamespace(device=device, vid=vid, product=product, manufacturer=manufacturer)


def trouble(*ports):
    try:
        got = meshport.choose(ports)
    except RuntimeError as e:
        return str(e)
    raise AssertionError(got)


cable, stm = port("/dev/ttyUSB0", 0x10C4, "CP2102 USB to UART Bridge Controller", "Silicon Labs"), port("/dev/ttyACM1", 0x0483, "STM32 Virtual ComPort")
rak, builtin = port("/dev/ttyACM0", 0x239A, "WisCore RAK4631 Board", "RAKwireless"), port("/dev/ttyS2", None)
assert meshport.choose([builtin, cable, stm, rak])[0] == "/dev/ttyACM0"
assert meshport.choose([stm, port("/dev/ttyUSB3", 0x1A86, "Heltec V3")])[0] == "/dev/ttyUSB3"
assert "/dev/ttyUSB0" in trouble(cable) and "/dev/ttyACM1" in trouble(stm) and "/dev/ttyS2" not in trouble(builtin, cable)
assert "several" in trouble(rak, port("/dev/ttyACM5", 0x303A, "USB JTAG/serial debug unit"))
assert "no Meshtastic" in trouble() and "no Meshtastic" in trouble(builtin)
print("only a sure mesh radio is opened")
