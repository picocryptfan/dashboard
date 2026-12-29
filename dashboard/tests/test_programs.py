"""Getting further programs: the right command and the right name on Arch, Debian and Fedora, and a plain word where there is none. Nothing is installed."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import programs  # noqa: E402
import sdr_scan  # noqa: E402

by = {p[0]: p for p in programs.ALL}
was = os.environ["PATH"]
with tempfile.TemporaryDirectory() as tmp:
    def system(*there):
        d = tempfile.mkdtemp(dir=tmp)
        for name in there:
            open(f"{d}/{name}", "w").close()
            os.chmod(f"{d}/{name}", 0o755)
        os.environ["PATH"] = d

    try:
        assert set(programs.OTHERS) == {p[0] for p in programs.ALL if p[3] in ("repo", "aur")}
        system("pacman", "pkexec")
        assert programs.way(by["Hamlib"]) == ["pkexec", "pacman", "-S", "--needed", "--noconfirm", "hamlib"]
        assert programs.way(by["SoapySDR"])[-3:] == ["soapysdr", "soapyrtlsdr", "soapyhackrf"] and programs.way(by["Pat"]) is None
        system("apt-get", "pkexec")
        assert programs.way(by["Hamlib"]) == ["pkexec", "apt-get", "install", "-y", "libhamlib-utils"] and programs.way(by["Pat"])[-1] == "pat"
        assert programs.way(by["Whisper"]) is None and "no package" in programs.get(by["Whisper"])
        system("dnf", "pkexec")
        assert programs.way(by["Whisper"]) == ["pkexec", "dnf", "install", "-y", "whisper-cpp"] and programs.way(by["readsb"]) is None
        system("dnf")                                           # nobody to ask for the password
        assert programs.way(by["Hamlib"]) is None and programs.get(by["Hamlib"]) == "Install hamlib the way your system does it"
        system()                                                # some other Linux
        assert programs.way(by["Hamlib"]) is None and programs.way(by["OSM Scout Server"]) is None
    finally:
        os.environ["PATH"] = was

gone = RuntimeError("SoapySDR::Device::make() no match")
assert "plugged in" in sdr_scan.why_not("rtlsdr", gone, ["/usr/lib/SoapySDR/modules0.8/librtlsdrSupport.so"])
assert "driver" in sdr_scan.why_not("rtlsdr", gone, ["/usr/lib/SoapySDR/modules0.8/libHackRFSupport.so"])
assert "plugged in" in sdr_scan.why_not("hackrf", gone, ["/usr/lib/SoapySDR/modules0.8/libHackRFSupport.so"])
assert "isn't installed" in sdr_scan.why_not("rtlsdr", ModuleNotFoundError("No module named 'SoapySDR'"))
assert "busy" in sdr_scan.why_not("rtlsdr", RuntimeError("usb_claim_interface error -6"))
print("programs tests: all passed")
