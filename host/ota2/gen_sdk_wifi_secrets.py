#!/usr/bin/env python3
"""
Make inc/wifi_secrets.h of the SDK project (firmware/setup_sdk.sh makes it: $AMEBA_SDK/project/rtl8188gu_fw) from the
"SSID:" and "Password:" lines of Wifi.txt (home network). Prints lengths only, never the values.
The header, the compiled objects and the packaged images (ota2/outN) then contain the password: do not share them.

  gen_sdk_wifi_secrets.py [Wifi.txt]        default: Wifi.txt in the repository root
  gen_sdk_wifi_secrets.py --check DUMP.bin  also: is the SSID in the access point list of a result sector dump?
"""
import os
import re
import struct
import sys

DST = os.path.join(os.environ.get("AMEBA_SDK", os.path.expanduser("~/ameba-rtos-1")), "project", "rtl8188gu_fw", "inc", "wifi_secrets.h")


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


def c_str(s):
    return "".join("\\x%02x" % b for b in s.encode("utf-8"))


def main(argv):
    check = None
    if "--check" in argv:
        i = argv.index("--check")
        check = argv[i + 1]
        del argv[i:i + 2]
    ssid, password = parse(argv[0] if argv else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Wifi.txt"))
    if not ssid:
        sys.exit("no SSID line in Wifi.txt")
    with open(DST, "w") as f:
        f.write("/* made by host/ota2/gen_sdk_wifi_secrets.py from Wifi.txt: do not edit, do not share */\n"
                '#define WIFI_SSID     "%s"\n#define WIFI_PASSWORD "%s"\n' % (c_str(ssid), c_str(password)))
    os.chmod(DST, 0o600)
    print("wifi_secrets.h written: SSID %d bytes, password %d bytes" % (len(ssid.encode()), len(password.encode())))
    if check:
        raw = open(check, "rb").read()
        n = struct.unpack_from("<I", raw, 0x100)[0]
        hits = []
        for i in range(0 if n == 0xFFFFFFFF else min(n, 60)):
            r = raw[0x104 + 48 * i:0x104 + 48 * (i + 1)]
            if r[1:1 + min(r[0], 32)] == ssid.encode():
                hits.append("channel %d, %d dBm, security %#x" % (r[40], struct.unpack_from("<b", r, 39)[0],
                                                                 struct.unpack_from("<I", r, 42)[0]))
        print("SSID in the scan result: %s" % ("; ".join(hits) if hits else "NO"))


if __name__ == "__main__":
    main(sys.argv[1:])
