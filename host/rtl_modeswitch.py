#!/usr/bin/env python3
"""
Switch a Realtek WiFi dongle from "Driver CDROM" mode (0bda:1a2b) to WiFi mode.

Same as usb_modeswitch StandardEject: send SCSI PREVENT ALLOW MEDIUM REMOVAL (allow)
and START STOP UNIT (eject) over USB Bulk-Only, through usbfs. No usb_modeswitch needed.
The kernel usb-storage driver ignores 0bda:1a2b (US_FL_IGNORE_DEVICE), so the interface is free.

  rtl_modeswitch.py            switch every 0bda:1a2b device found
Needs write access to /dev/bus/usb/BBB/DDD (root, or a udev rule).
Linux x86-64 only (ioctl numbers and struct layout).
"""
import ctypes as C
import glob
import os
import struct
import sys

USBDEVFS_BULK = 0xC0185502
USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_RELEASEINTERFACE = 0x80045510

LIBC = C.CDLL(None, use_errno=True)
LIBC.ioctl.argtypes = [C.c_int, C.c_ulong, C.c_void_p]


def ioctl(fd, req, buf):
    r = LIBC.ioctl(fd, req, buf)
    if r < 0:
        e = C.get_errno()
        raise OSError(e, os.strerror(e))
    return r


def bulk(fd, ep, data_or_len, timeout_ms=3000):
    if isinstance(data_or_len, int):
        buf = C.create_string_buffer(data_or_len)
        n = data_or_len
    else:
        buf = C.create_string_buffer(data_or_len, len(data_or_len))
        n = len(data_or_len)
    # struct usbdevfs_bulktransfer { u32 ep; u32 len; u32 timeout; void *data; }
    req = C.create_string_buffer(struct.pack("IIIxxxxQ", ep, n, timeout_ms, C.addressof(buf)), 24)
    got = ioctl(fd, USBDEVFS_BULK, req)
    return buf.raw[:got]


def scsi(fd, ep_out, ep_in, tag, cdb):
    cbw = struct.pack("<4sIIBBB", b"USBC", tag, 0, 0, 0, len(cdb)) + cdb.ljust(16, b"\0")
    bulk(fd, ep_out, cbw)
    try:
        csw = bulk(fd, ep_in, 13)
    except OSError as e:          # many dongles drop off the bus right after the eject
        return "no CSW (%s)" % e.strerror
    return "status %d" % csw[12] if len(csw) == 13 else "short CSW"


def main():
    found = 0
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        try:
            vid = open(d + "/idVendor").read().strip()
            pid = open(d + "/idProduct").read().strip()
        except OSError:
            continue
        if (vid, pid) != ("0bda", "1a2b"):
            continue
        found += 1
        intf = sorted(glob.glob(d + "/*:*"))[0]
        ifnum = int(open(intf + "/bInterfaceNumber").read(), 16)
        eps = [int(open(e + "/bEndpointAddress").read(), 16) for e in glob.glob(intf + "/ep_*")]
        ep_in = [e for e in eps if e & 0x80][0]
        ep_out = [e for e in eps if not e & 0x80][0]
        node = "/dev/bus/usb/%03d/%03d" % (int(open(d + "/busnum").read()), int(open(d + "/devnum").read()))
        fd = os.open(node, os.O_RDWR)
        try:
            ioctl(fd, USBDEVFS_CLAIMINTERFACE, C.byref(C.c_uint(ifnum)))
            print("%s: allow removal:" % node, scsi(fd, ep_out, ep_in, 1, bytes([0x1E, 0, 0, 0, 0, 0])))
            print("%s: eject:" % node, scsi(fd, ep_out, ep_in, 2, bytes([0x1B, 0, 0, 0, 0x02, 0])))
            try:
                ioctl(fd, USBDEVFS_RELEASEINTERFACE, C.byref(C.c_uint(ifnum)))
            except OSError:
                pass
        finally:
            os.close(fd)
    if not found:
        print("no 0bda:1a2b device found")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
