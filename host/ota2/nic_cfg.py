#!/usr/bin/env python3
"""
Give the WiFi name and password to the USB network bridge firmware of the RTL8188GU dongle (usb_nic.c,
wifi_cfg.c), or look at its state. The firmware keeps the configuration in the flash of the dongle (plain text)
and connects by itself after each start.

  nic_cfg.py [TRANSPORT] get [--show-name]   show the state (the password is never sent back; the network name
                                             is printed only with --show-name, else its length)
  nic_cfg.py [TRANSPORT] set [Wifi.txt]      set the name and password from the "SSID:" and "Password:" lines of
                                             the file (default: Wifi.txt in the repository root), wait for the connection
  nic_cfg.py [TRANSPORT] forget              remove the configuration from the dongle

TRANSPORT:
  --if IFACE          through the network interface of the Linux driver cdc_subset (for example usb0). Needs root
                      (a raw socket). This is the default, with the first interface of that driver.
  --usbfs VID:PID     directly on the USB endpoints, if no kernel driver has the device (test ID 0bda:b711)

The values are not printed. Control frames have the EtherType 0x88B5 and do not go to the WiFi network.
"""
import glob
import os
import re
import socket
import struct
import sys
import time

ETH_TEST = b"\x88\xb5"
STATE = {0: "no configuration", 1: "scan for the network", 2: "network not found", 3: "connecting",
         4: "connection failed", 5: "connected"}


def parse(path):
    f = {}
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^\s*(ssid|password)\s*[:=]\s*(.*?)\s*$", line, re.I)
        if m:
            v = m.group(2)
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            f[m.group(1).lower()] = v
    return f.get("ssid", ""), f.get("password", "")


class RawIf:
    """Control frames through a network interface (AF_PACKET, root)."""
    def __init__(self, name):
        self.mac = bytes.fromhex(open("/sys/class/net/%s/address" % name).read().strip().replace(":", ""))
        self.s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x88B5))
        self.s.bind((name, 0))

    def request(self, word, payload=b"", timeout=3.0):
        self.s.send((b"\xff" * 6 + self.mac + ETH_TEST + word + payload).ljust(60, b"\0"))
        end = time.time() + timeout
        while time.time() < end:
            self.s.settimeout(max(0.05, end - time.time()))
            try:
                f = self.s.recv(2048)
            except socket.timeout:
                return None
            if f[12:14] == ETH_TEST and f[14:18] == word and f[:6] == self.mac:
                return f
        return None

    def close(self):
        self.s.close()


class Usbfs:
    """Control frames directly on the USB endpoints (no kernel driver on the device)."""
    def __init__(self, vidpid):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import nic_client
        self.n = nic_client.Nic(*vidpid.split(":"))
        self.n.drain()

    def request(self, word, payload=b"", timeout=3.0):
        return self.n.test(word, payload, timeout)

    def close(self):
        self.n.close()


def get(t):
    f = t.request(b"WGET")
    if f is None or len(f) < 60:
        return None
    return {"state": f[18], "ssid": f[20:20 + min(f[19], 32)].decode("utf-8", "replace"),
            "rssi": struct.unpack_from("<i", f, 52)[0], "error": struct.unpack_from("<i", f, 56)[0]}


def show(st, with_name=False):
    if st is None:
        print("no answer from the dongle")
        return
    name = "" if not st["ssid"] else " '%s'" % st["ssid"] if with_name else " (name of %d bytes)" % len(st["ssid"].encode())
    extra = ", %d dBm" % st["rssi"] if st["state"] == 5 else ", error %d" % st["error"] if st["state"] == 4 else ""
    print("state: %s%s%s" % (STATE.get(st["state"], st["state"]), name, extra))


def first_cdc_subset():
    for d in sorted(glob.glob("/sys/class/net/*")):
        if os.path.basename(os.path.realpath(d + "/device/driver")) == "cdc_subset":
            return os.path.basename(d)
    return None


def main(argv):
    if "--usbfs" in argv:
        i = argv.index("--usbfs")
        t = Usbfs(argv[i + 1])
        del argv[i:i + 2]
    else:
        name = None
        if "--if" in argv:
            i = argv.index("--if")
            name = argv[i + 1]
            del argv[i:i + 2]
        name = name or first_cdc_subset()
        if not name:
            sys.exit("no network interface of the driver cdc_subset (use --if IFACE or --usbfs VID:PID)")
        try:
            t = RawIf(name)
        except PermissionError:
            sys.exit("a raw socket on %s needs root: run with sudo" % name)
    try:
        cmd = argv[0] if argv else "get"
        if cmd == "get":
            st = get(t)
            show(st, "--show-name" in argv)
            return 0 if st else 1
        if cmd == "forget":
            ok = t.request(b"WDEL") is not None
            print("configuration removed" if ok else "no answer from the dongle")
            return 0 if ok else 1
        if cmd == "set":
            ssid, password = parse(argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Wifi.txt"))
            s, p = ssid.encode("utf-8"), password.encode("utf-8")
            if not 1 <= len(s) <= 32 or len(p) > 64 or 0 < len(p) < 8:
                sys.exit("bad length: SSID %d bytes (1-32), password %d bytes (0 or 8-64)" % (len(s), len(p)))
            f = t.request(b"WSET", bytes([len(s), len(p)]) + s + p, 5.0)
            if f is None or f[18] != 0:
                print("the dongle did not store the configuration%s" % ("" if f is None else " (result %d)" % struct.unpack("b", f[18:19])[0]))
                return 1
            print("configuration stored: SSID %d bytes, password %d bytes" % (len(s), len(p)))
            end, st = time.time() + 40, None
            while time.time() < end:
                st = get(t)
                if st and st["state"] == 5:
                    break
                time.sleep(1)
            show(st)
            return 0 if st and st["state"] == 5 else 1
        sys.exit(__doc__)
    finally:
        t.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
