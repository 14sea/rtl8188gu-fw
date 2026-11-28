#!/usr/bin/env python3
"""
Read and decode the result sector of the SDK scan test (firmware/src/main.c).
Format "SCN2": +0x10 + 4*k progress marker k ((k << 24) | value), +0x100 count, +0x104 48-byte records.
+0xB00 TLS record, +0xC00 network record, +0xC40 / +0xC80 HTTP records, +0xCC0 USB record: CD (+0xBC0 first USB packet) or network bridge, +0xD00 fault record, +0xE00 / +0xE80 task stack dumps
(see main.c).
  scan_read.py           read the dongle (WiFi mode) and decode; the raw sector goes to scan_last.bin
  scan_read.py FILE      decode a 4 KB dump
Code addresses in the fault record and the stack dumps get names from the SDK build (application.asm) and the
ROM symbol file, if these files are there.
"""
import bisect
import re
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

SECTOR = 0x08006000
MARKS = {1: "BOOT_Image2 entered (SDK startup)", 2: "BSS cleared", 3: "SystemCoreClockUpdate done",
         4: "boot_system_init1 done (ret %d)", 5: "OSC8M calibration done", 6: "BOOT_RTC_Init done",
         7: "random seed done", 8: "boot_system_init2 done (ret %d)", 9: "calling APP_Start",
         10: "APP_Start entered", 11: "OS interrupt handlers set", 12: "calling main",
         13: "main entered", 14: "wlan_network() returned", 15: "scan task created (scheduler next)",
         16: "scan task running", 17: "wifi up after %d ms", 18: "wifi NOT up after %d ms",
         19: "wifi_scan_networks() returned %d", 20: "scan complete: %d results", 21: "scan timeout, %d results",
         22: "results written: %d bytes", 23: "watch task running (scheduler started)", 24: "init task running",
         25: "LwIP_Init() returned", 26: "wifi_on() returned %d", 27: "vTaskStartScheduler() RETURNED",
         28: "restart by the program", 29: "free heap %d bytes", 40: "STACK OVERFLOW in task", 41: "FAULT (record below)",
         42: "wifi_connect() returned %d", 43: "LwIP_DHCP() returned state %d (2 = address assigned, 5 = timeout)",
         44: "HTTP test 1 result code %d", 45: "HTTP test 2 result code %d", 46: "TLS test returned"}
for _i, _t in enumerate((1, 2, 3, 4, 5, 6, 8, 10, 15, 20)):
    MARKS[30 + _i] = "alive at %d s" % _t + ", init stage %s"
SECURITY = {0: "open", 1: "WEP-PSK", 0x8001: "WEP-shared", 0x200002: "WPA-TKIP", 0x200004: "WPA-AES",
            0x400002: "WPA2-TKIP", 0x400004: "WPA2-AES", 0x400006: "WPA2-mixed", 0x10000000: "WPS-open",
            0x10000004: "WPS-secure", 0x600004: "WPA/WPA2-AES", 0x600006: "WPA/WPA2-mixed"}


GCC = os.path.join(os.environ.get("AMEBA_SDK", os.path.expanduser("~/ameba-rtos-1")), "project", "rtl8188gu_fw", "GCC-RELEASE") + "/"


def read_dongle():
    from rtl_mem import Dongle
    with Dongle() as d:
        raw = b"".join(struct.pack("<I", d.bus_read32(SECTOR + i)) for i in range(0, 0x1000, 4))
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "scan_last.bin"), "wb").write(raw)
    return raw


def load_symbols():
    syms = []
    try:
        for line in open(GCC + "application/Debug/bin/application.asm"):
            m = re.match(r"([0-9a-f]{8}) <(.+)>:$", line)
            if m:
                syms.append((int(m.group(1), 16), m.group(2)))
        for line in open(GCC + "export-rom_symbol_v01.txt"):
            m = re.match(r"\s*(\w+) = 0x([0-9a-fA-F]+);", line)
            if m and int(m.group(2), 16) < 0x80000:
                syms.append((int(m.group(2), 16) & ~1, "ROM:" + m.group(1)))
    except OSError:
        pass
    syms.sort()
    return syms


SYMS = load_symbols()


def code_name(v):
    """Name for a word that looks like a Thumb code address (ROM, RAM image 2, XIP image 2), else ''."""
    a = v & ~1
    if not v & 1 or not (0x100 <= a < 0x80000 or 0x10005000 <= a < 0x10006580 or 0x08100020 <= a < 0x08150000):
        return ""
    i = bisect.bisect_right(SYMS, (a, "\x7f")) - 1
    if i < 0 or a - SYMS[i][0] > 0x2000:
        return "code?"
    return "%s+%#x" % (SYMS[i][1], a - SYMS[i][0])


def show_stack(raw, off, words, title):
    top = struct.unpack_from("<I", raw, off)[0]
    if top == 0xFFFFFFFF:
        return
    print("%s: top of stack %#010x; words that look like code addresses:" % (title, top))
    for i in range(words):
        w = struct.unpack_from("<I", raw, off + 4 + 4 * i)[0]
        n = code_name(w)
        if n:
            print("  sp+%#05x  %08x  %s" % (4 * i, w, n))
    print("  raw: " + " ".join("%08x" % struct.unpack_from("<I", raw, off + 4 + 4 * i)[0] for i in range(words)))


raw = open(sys.argv[1], "rb").read() if len(sys.argv) > 1 else read_dongle()
if raw[:4] != b"SCN2":
    print("no magic: sector starts with %s" % raw[:8].hex(" "))
last = 0
for k in range(1, 60):
    w = struct.unpack_from("<I", raw, 0x10 + 4 * k)[0]
    if w == 0xFFFFFFFF:
        continue
    val = w & 0xFFFFFF
    if val & 0x800000:
        val -= 0x1000000
    text = MARKS.get(k, "marker %d" % k)
    if 30 <= k < 40:
        text = text % ("%d (%s)" % (val >> 16, {0: "not started", 1: "in LwIP_Init", 2: "in wifi_on", 3: "done"}.get(val >> 16, "?")))
    if k == 28:
        text += " after %d s, WiFi test %s%s" % (val & 0xFFFF, "finished" if val >> 16 & 1 else "NOT finished",
                                                 ", USB host sent 'done'" if val >> 17 & 1 else "")
    if k == 40:
        text += " '%s'" % bytes((val & 0xFF, val >> 8 & 0xFF, val >> 16 & 0xFF)).decode("ascii", "replace")
    print("  [%2d] %s" % (k, text % val if "%d" in text else text) + ("" if w >> 24 == k else "  (bad tag %#x)" % (w >> 24)))
    last = k
if not last:
    print("no marker at all: the SDK image did not reach BOOT_Image2 (or could not write flash)")
else:
    print("last marker reached: %d (%s)" % (last, MARKS.get(last, "?").split(" %d")[0].split(", init")[0].split(" (")[0].rstrip(":")))
def ip(v):
    return ".".join(str(v >> s & 0xFF) for s in (0, 8, 16, 24))


if raw[0xC00:0xC04] == b"NET1":
    f = struct.unpack_from("<10i", raw, 0xC00)
    print("network: wifi_connect() returned %d after %d ms, RSSI %d dBm" % (f[1], f[2], f[3]))
    if f[1] == 0:
        print("  DHCP state %d after %d ms: IP %s, gateway %s, mask %s, DNS %s"
              % (f[4], f[5], ip(f[6]), ip(f[7]), ip(f[8]), ip(f[9])))
for n, off in ((1, 0xC40), (2, 0xC80)):
    f = struct.unpack_from("<7I", raw, off)
    if f[0] == 0xFFFFFFFF:
        continue
    code = {0: "good", 1: "no DNS answer", 2: "no socket", 3: "no connection", 4: "send error", 5: "stopped at the time limit"}
    print("HTTP test %d: %s; server %s, DNS %d ms, connect %d ms, first byte after %d ms"
          % (n, code.get(f[0], "code %d" % f[0]), ip(f[1]), f[2], f[3], f[6]))
    if f[4]:
        print("  %d bytes in %d ms = %.1f KB/s; answer starts with %r"
              % (f[4], f[5], f[4] / 1024 / max(f[5], 1) * 1000, raw[off + 28:off + 60].split(b"\r")[0].decode("ascii", "replace")))
if raw[0xCC0:0xCC4] == b"USB1":
    f = struct.unpack_from("<5I", raw, 0xCC0)
    print("USB: control register 0x400C2000 = %08x, 0x40000038 = %08x in main; %08x, %08x at the end of the test"
          % (f[1], f[2], f[3], f[4]))
if raw[0xCC0:0xCC4] == b"USB2":
    f = struct.unpack_from("<16I", raw, 0xCC0)
    print("USB: control register 0x400C2000 = %08x, 0x40000038 = %08x in main" % (f[1], f[2]))
    if f[3] != 0xFFFFFFFF:
        print("  at the end: control register %08x, usb_cd_up() stage %d (4 = done), TXBD hardware index %d"
              % (f[3], f[7] >> 16, f[7] & 0xFFFF))
        print("  interrupts: %d for data from the host, %d for data sent, %d other" % (f[4], f[5], f[6]))
        st = {0: "init", 1: "ready", 2: "data", 3: "error"}
        print("  host to device descriptors: " + ", ".join("%s%s" % (st[w >> 14 & 3], " %d bytes" % (w & 0x3FFF) if w >> 14 & 3 == 2 else "")
                                                         for w in f[8:16]))
        pkt = raw[0xBC0:0xC00]
        if pkt != b"\xff" * 64:
            print("  first buffer: %s" % pkt[:32].hex(" "))
            if pkt[:4] == b"USBC":
                tag, dlen, flags, lun, cl = struct.unpack_from("<IIBBB", pkt, 4)
                print("  = Bulk-Only command block: tag %#x, data length %d, flags %#x, LUN %d, SCSI command %s"
                      % (tag, dlen, flags, lun, pkt[15:15 + min(cl, 16)].hex(" ")))
if raw[0xB00:0xB04] == b"NBK1":
    f = struct.unpack_from("<4I10i4I", raw, 0xB00) if False else struct.unpack_from("<15i", raw, 0xB00)
    err = lambda v: "0" if v == 0 else "-0x%04x" % -v if v < 0 else str(v)
    print("server blocks: image %d sectors = %d CD blocks; %d connections, last open %d ms, certificate check flags %#x"
          % (f[1], f[1] // 4, f[2], f[3], f[4] & 0xFFFFFFFF))
    print("  %d good requests, %d bytes in %d ms%s; %d failed requests (last error %s); %d cache hits; %d read errors to the host"
          % (f[5], f[6], f[7], " = %.0f ms each, %.1f KB/s" % (f[7] / f[5], f[6] / 1024 / max(f[7], 1) * 1000) if f[5] else "",
             f[8], err(f[9]), f[12], f[14]))
    print("  smallest free heap in the TLS library %d bytes; CD task stack never used: %d words" % (f[10], f[13]))
if raw[0xB00:0xB04] == b"TLS1":
    f = struct.unpack_from("<16i", raw, 0xB00)
    err = lambda v: "0" if v == 0 else "-0x%04x" % -v if v < 0 else str(v)
    stage = {1: "TCP connection", 2: "certificates and ssl_init", 3: "handshake", 4: "GET /info", 5: "GET /blk", 6: "all done"}
    print("TLS: last stage %d (%s), smallest free heap %d bytes" % (f[15], stage.get(f[15], "?"), f[12]))
    print("  TCP connection: result %s after %d ms" % (err(f[1]), f[2]))
    if f[15] >= 3:
        print("  handshake: result %s after %d ms; certificate check flags %#x (0 = good); cipher suite %#06x"
              % (err(f[3]), f[4], f[5] & 0xFFFFFFFF, f[6]))
    elif f[3]:
        print("  setup error %s" % err(f[3]))
    if f[15] >= 4:
        body = raw[0xB40:0xB80].split(b"\xff")[0]
        print("  GET /info: HTTP status %d, %s body bytes: %s" % (f[7], err(f[8]), body.decode("ascii", "replace")))
    if f[15] >= 5:
        print("  GET /blk: %d good requests, %d bytes in %d ms = %.1f KB/s, CRC32 %08x%s"
              % (f[9], f[10], f[11], f[10] / 1024 / max(f[11], 1) * 1000, f[14] & 0xFFFFFFFF,
                 "; first error %s" % err(f[13]) if f[13] else ""))
if raw[0xCC0:0xCC4] == b"NIC1":
    f = struct.unpack_from("<16I", raw, 0xCC0)
    print("USB network bridge: control register 0x400C2000 = %08x, 0x40000038 = %08x in main" % (f[1], f[2]))
    if f[3] != 0xFFFFFFFF:
        print("  at the end: control register %08x, start stage %d (4 = done); interrupts: %d host data, %d sent, %d other"
              % (f[3], f[4] >> 24, f[4] & 0xFFFFFF, f[5], f[6]))
        print("  host to WiFi: %d frames from the host, %d given to WiFi, %d not sent" % (f[7], f[8], f[9]))
        print("  WiFi to host: %d frames from WiFi, %d given to the host, %d dropped (no free descriptor)" % (f[10], f[11], f[12]))
        print("  %d DHCP requests changed, ARP changed: %d out, %d in; host 'done' %d; first frame lengths %s"
              % (f[13] & 0xFF, f[13] >> 8 & 0xFF, f[13] >> 16 & 0xFF, f[13] >> 24,
                 [f[14] & 0xFFFF, f[14] >> 16, f[15] & 0xFFFF, f[15] >> 16]))
if raw[0xCC0:0xCC4] == b"USB3":
    f = struct.unpack_from("<15I", raw, 0xCC0)
    print("USB CD: control register 0x400C2000 = %08x, 0x40000038 = %08x in main" % (f[1], f[2]))
    if f[3] != 0xFFFFFFFF:
        print("  at the end: control register %08x, start stage %d (4 = done), host-to-device hardware index %d"
              % (f[3], f[7] >> 16, f[7] & 0xFFFF))
        print("  interrupts: %d host data, %d sent, %d other; %d send timeouts, %d bad command blocks"
              % (f[4], f[5], f[6], f[12] & 0xFFFF, f[12] >> 16))
        print("  %d commands (last %#04x), %d reads of %d blocks, %d bytes sent, %d unknown commands%s, %d eject, host 'done' %d"
              % (f[8], f[11] >> 16 & 0xFF, f[9], f[10], f[13], f[11] & 0xFF,
                 " (first %#04x)" % (f[11] >> 8 & 0xFF) if f[11] & 0xFF else "", f[14] & 0xFFFF, f[14] >> 16))
        pkt = raw[0xBC0:0xBE0]
        if pkt[:4] == b"USBC":
            print("  first command block: SCSI %s" % pkt[15:15 + min(pkt[14], 16)].hex(" "))
if raw[0xD00:0xD04] == b"FLT1":
    f = struct.unpack_from("<15I", raw, 0xD00)
    print("FAULT: EXC_RETURN %#010x (%s stack), frame at %#010x" % (f[1], "process" if f[1] & 4 else "main", f[2]))
    for name, v in zip(("r0", "r1", "r2", "r3", "r12", "lr", "pc", "xpsr"), f[3:11]):
        print("  %-4s %08x  %s" % (name, v, code_name(v | 1) if name == "pc" else code_name(v)))
    print("  CFSR %08x  HFSR %08x  MMFAR %08x  BFAR %08x" % f[11:15])
show_stack(raw, 0xE00, 31, "init task at 5 s")
show_stack(raw, 0xE80, 95, "unfinished task at the end")
n = struct.unpack_from("<I", raw, 0x100)[0]
if n != 0xFFFFFFFF:
    print("%d access points:" % n)
    for i in range(min(n, 60)):
        r = raw[0x104 + 48 * i:0x104 + 48 * (i + 1)]
        ln = r[0]
        ssid = r[1:1 + min(ln, 32)].decode("utf-8", "replace") if ln else "<hidden>"
        bssid = ":".join("%02x" % x for x in r[33:39])
        rssi = struct.unpack_from("<b", r, 39)[0]
        sec = struct.unpack_from("<I", r, 42)[0]
        print("  %-32s %s  ch %3d  %4d dBm  %s" % (ssid, bssid, r[40], rssi, SECURITY.get(sec, "%#x" % sec)))
