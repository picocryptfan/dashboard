"""Adding a radio program from a file, and the lists that help with its settings. No port is opened, no radio needed."""
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import conn_help  # noqa: E402
import connectors  # noqa: E402

GOOD = {"name": "Little radio", "speaks": [1], "run": ["./radio"]}
D = tempfile.mkdtemp()
TO = f"{D}/there"


def packed(files, name="little.zip"):
    path = f"{D}/{name}"
    with zipfile.ZipFile(path, "w") as z:
        for f, text, *mode in files:
            i = zipfile.ZipInfo(f)
            i.external_attr = (mode[0] if mode else 0o100644) << 16
            z.writestr(i, text)
    return path


def refused(path, word):
    try:
        conn_help.add(path, TO)
    except ValueError as e:
        assert word in str(e), e
        assert not [x for x in os.listdir(TO) if x.startswith(".adding")], "tidied up"
        return
    raise AssertionError(f"taken: {word}")


def test_from_a_zip():
    j = json.dumps(GOOD)
    for files in ([("connector.json", j), ("radio", "#!/bin/sh\n", 0o100755)], [("little/connector.json", j), ("little/radio", "#!/bin/sh\n", 0o100755)],
                  [("repo-main/little/connector.json", j), ("repo-main/README", ""), ("repo-main/little/radio", "", 0o100755)]):
        assert conn_help.add(packed(files), TO) == "little"
        assert [f.name for f in connectors.find([TO])] == ["Little radio"] and os.access(f"{TO}/little/radio", os.X_OK) and not os.access(f"{TO}/little/connector.json", os.X_OK)
    assert sorted(os.listdir(TO)) == ["little"], "the one before is replaced, nothing is left over"


def test_from_a_folder():
    os.makedirs(f"{D}/my radio/__pycache__")
    with open(f"{D}/my radio/connector.json", "w") as f:
        json.dump(GOOD, f)
    os.symlink("/etc/passwd", f"{D}/my radio/link")
    assert conn_help.add(f"{D}/my radio", TO) == "my-radio" and os.listdir(f"{TO}/my-radio") == ["connector.json"]


def test_refused():
    j = json.dumps(GOOD)
    refused(packed([("a.txt", "x")]), "no radio program")
    refused(packed([("a/connector.json", j), ("b/connector.json", j)]), "more than one")
    refused(packed([("little/connector.json", "{")]), "can't be read")
    refused(packed([("little/connector.json", j), ("little/x", "/etc/passwd", 0o120777)]), "links")
    with open(f"{D}/no.zip", "w") as f:
        f.write("<html>")
    refused(f"{D}/no.zip", "not a zip")
    conn_help.add(packed([("little/connector.json", j), ("../../out.txt", "x"), ("/tmp/out-of-it.txt", "x")]), TO)
    assert not os.path.exists(f"{D}/../out.txt") and not os.path.exists("/tmp/out-of-it.txt")
    os.makedirs(f"{TO}/other")
    refused(packed([("other/connector.json", j)]), "something else")


def test_lists():
    rows = [("3073", "Icom IC-7300"), ("1035", "Yaesu FT-991"), ("3088", "Xiegu G90")]
    assert conn_help.matching(rows, "icom 7300") == conn_help.matching(rows, "ic-7300") == rows[:1] and conn_help.matching(rows, "") == rows and not conn_help.matching(rows, "kenwood")
    assert conn_help.matching([("3002", "Icom IC-1275"), *rows], "icom 7") == rows[:1] and conn_help.matching(rows, "ft9") == rows[1:2] and conn_help.matching(rows, "3088") == rows[2:]
    assert conn_help.list_for({"id": "model"}, "Radio through Hamlib") == "hamlib-radios" and conn_help.list_for({"id": "model"}, "Little radio") is None
    assert conn_help.list_for({"id": "cable", "suggest": "serial-ports"}, "Little radio") == "serial-ports" and conn_help.list_for({"id": "x", "suggest": "later"}, "x") is None
    os.makedirs(f"{D}/by-id")
    os.symlink("/dev/ttyUSB7", f"{D}/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0")
    assert conn_help.serial_ports(f"{D}/by-id") == [(f"{D}/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0", "Silicon Labs CP2102 USB to UART Bridge Controller 0001 (ttyUSB7)")]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("adding radio programs: all passed")
