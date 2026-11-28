#!/usr/bin/env python3
"""
Test client for the USB CD-ROM function of the SDK test firmware (firmware/src/usb_cd.c).
It speaks USB Bulk-Only + SCSI through usbfs to the 0bda:1a2b device that is attached to WSL (the kernel
usb-storage driver ignores this ID, so the interface is free).

  cd_client.py [--keep] [--blocks N] [--first N] [--iso FILE]
      --keep       do not send the "done" command at the end (the firmware then restarts after its time limit)
      --iso FILE   the image that the firmware gets from the server (CD_SOURCE_NET = 1): compare with this file.
                   Without it: the CD image in the flash of the dongle (compare with the flash backup).
      --blocks N   number of blocks for the transfer rate test (default: flash image: all blocks in front of the
                   OTA2 image; --iso: 256)
      --first N    first block of the transfer rate test (default: flash image 16, --iso 0)
Flash image: the transfer rate test starts at block 16 because the 16 blocks in front (ISO 9660 system area,
flash 0x11000..0x18FFF) do not agree with the backup on the test dongle (an old test image is there).
The data that was read goes to cd_read_last.bin.

Steps: INQUIRY (stop if it is not our firmware), TEST UNIT READY, READ CAPACITY, READ TOC, a command that the
firmware does not have (it must fail with sense 5/20), the ISO 9660 directory and its small files, a longer read
for the transfer rate. All data is compared with the flash backup. Then: firmware status until its WiFi test is
done, and the "done" command (0xF0). Exit code 0: all good; 1: a check failed; 2: no device or not our firmware.
"""
import ctypes as C
import glob
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rtl_modeswitch import USBDEVFS_CLAIMINTERFACE, USBDEVFS_RELEASEINTERFACE, bulk, ioctl   # noqa: E402

BACKUP = os.environ.get("RTL_BACKUP", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "backup", "flash_with-readme.bin"))
CD_DATA = 0x11000
OTA2 = 0x100000
BLOCK = 2048


class Cd:
    def __init__(self):
        for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
            try:
                if (open(d + "/idVendor").read().strip(), open(d + "/idProduct").read().strip()) == ("0bda", "1a2b"):
                    break
            except OSError:
                pass
        else:
            print("no 0bda:1a2b device in WSL")
            sys.exit(2)
        intf = sorted(glob.glob(d + "/*:*"))[0]
        self.ifnum = int(open(intf + "/bInterfaceNumber").read(), 16)
        eps = [int(open(e + "/bEndpointAddress").read(), 16) for e in glob.glob(intf + "/ep_*")]
        self.ep_in = [e for e in eps if e & 0x80][0]
        self.ep_out = [e for e in eps if not e & 0x80][0]
        node = "/dev/bus/usb/%03d/%03d" % (int(open(d + "/busnum").read()), int(open(d + "/devnum").read()))
        for attempt in range(50):
            try:
                self.fd = os.open(node, os.O_RDWR)
                break
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.2)
        for attempt in range(20):       # the udev mode switch script can have the interface for a moment
            try:
                ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, C.byref(C.c_uint(self.ifnum)))
                break
            except OSError:
                if attempt == 19:
                    raise
                time.sleep(0.3)
        self.tag = 0x1000

    def close(self):
        try:
            ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, C.byref(C.c_uint(self.ifnum)))
        except OSError:
            pass
        os.close(self.fd)

    def scsi(self, cdb, dlen=0):
        """Data-in command. Returns (data, residue, status)."""
        self.tag += 1
        bulk(self.fd, self.ep_out, struct.pack("<4sIIBBB", b"USBC", self.tag, dlen, 0x80 if dlen else 0, 0, len(cdb))
             + bytes(cdb).ljust(16, b"\0"), 5000)
        data = b""
        while len(data) < dlen:
            part = bulk(self.fd, self.ep_in, min(16384, dlen - len(data)), 5000)
            data += part
            if len(part) % 512 or not part:
                break
        csw = bulk(self.fd, self.ep_in, 13, 5000)
        if len(csw) != 13 or csw[:4] != b"USBS" or struct.unpack_from("<I", csw, 4)[0] != self.tag:
            raise RuntimeError("bad CSW: %s" % csw.hex(" "))
        return data, struct.unpack_from("<I", csw, 8)[0], csw[12]

    def read(self, lba, count):
        data, residue, status = self.scsi(bytes([0x28, 0]) + struct.pack(">IxH", lba, count) + b"\0", count * BLOCK)
        if status or residue or len(data) != count * BLOCK:
            raise RuntimeError("READ(10) lba %d count %d: status %d, residue %d, %d bytes" % (lba, count, status, residue, len(data)))
        return data

    def status(self):
        data, _, st = self.scsi(bytes([0xF1, 0, 0, 0, 0, 0]), 64)
        if st or data[:4] != b"CDS2":
            raise RuntimeError("no status from the firmware")
        k = ("commands", "reads", "blocks", "bad", "irq_host", "irq_sent", "timeouts", "bytes_in", "heap",
             "wifi_done", "ticks", "net_reads", "net_ms", "net_err_opens", "cache_hits")
        d = dict(zip(k, struct.unpack_from("<15I", data, 4)))
        d["read_errors"], d["bad"] = d["bad"] >> 16, d["bad"] & 0xFF
        w = d.pop("net_err_opens")
        d["net_opens"], d["net_errors"] = w >> 16, w & 0xFFFF
        return d


def main(argv):
    keep = "--keep" in argv
    iso = argv[argv.index("--iso") + 1] if "--iso" in argv else None
    if iso:                                 # the reference data starts at block 0 of the file
        ref, ref_blocks = open(iso, "rb").read(), None
    else:
        flash = open(BACKUP, "rb").read()
        ref, ref_blocks = flash[CD_DATA:], struct.unpack_from("<I", flash, 0x10000)[0] // BLOCK
    if ref_blocks is None:
        ref_blocks = len(ref) // BLOCK
    good = True

    def check(what, cond, detail=""):
        nonlocal good
        print("  %-4s %s%s" % ("ok" if cond else "FAIL", what, (": " + detail) if detail else ""))
        good = good and bool(cond)

    cd = Cd()
    try:
        data, residue, status = cd.scsi(bytes([0x12, 0, 0, 0, 36, 0]), 36)
        ident = data[8:36].decode("ascii", "replace") if len(data) >= 36 else ""
        print("INQUIRY: type %#x, '%s'" % (data[0] if data else 0xFF, ident))
        if not ident.startswith("DIY "):
            print("this is not the test firmware")
            return 2
        check("INQUIRY", status == 0 and residue == 0 and data[0] == 5)
        _, _, status = cd.scsi(bytes(6))
        check("TEST UNIT READY", status == 0)
        data, _, status = cd.scsi(bytes([0x25]) + bytes(9), 8)
        last, bs = struct.unpack(">II", data) if len(data) == 8 else (0, 0)
        want_blocks = ref_blocks
        check("READ CAPACITY", status == 0 and bs == BLOCK and last + 1 == want_blocks, "%d blocks of %d bytes" % (last + 1, bs))
        data, residue, status = cd.scsi(bytes([0x43, 0, 0, 0, 0, 0, 0, 0, 20, 0]), 20)
        check("READ TOC", status == 0 and len(data) == 20 and data[2:4] == b"\x01\x01"
              and struct.unpack_from(">I", data, 16)[0] == last + 1, data.hex(" "))
        data, residue, status = cd.scsi(bytes([0x51, 0, 0, 0, 0, 0, 0, 0, 32, 0]), 32)
        sense, _, st2 = cd.scsi(bytes([0x03, 0, 0, 0, 18, 0]), 18)
        check("unknown command fails with sense 5/20", status == 1 and residue == 32 and st2 == 0 and len(sense) == 18
              and sense[2] == 5 and sense[12] == 0x20, "status %d, residue %d, sense %s" % (status, residue, sense[:14].hex(" ")))
        data, residue, status = cd.scsi(bytes([0x28, 0]) + struct.pack(">IxH", last + 1, 1) + b"\0", BLOCK)
        check("read after the last block fails", status == 1 and residue == BLOCK, "status %d, residue %d" % (status, residue))

        pvd = cd.read(16, 1)
        check("volume descriptor", pvd[1:6] == b"CD001" and pvd == ref[16 * BLOCK:17 * BLOCK])
        root_lba, root_len = struct.unpack_from("<I", pvd, 158)[0], struct.unpack_from("<I", pvd, 166)[0]
        d = cd.read(root_lba, (root_len + BLOCK - 1) // BLOCK)
        i = 0
        while i < root_len:
            n = d[i]
            if n == 0:
                i = (i // BLOCK + 1) * BLOCK
                continue
            lba, size = struct.unpack_from("<I", d, i + 2)[0], struct.unpack_from("<I", d, i + 10)[0]
            name = d[i + 33:i + 33 + d[i + 32]].decode("ascii", "replace")
            i += n
            if len(name) < 2 or size > 65536:
                continue
            body = cd.read(lba, (size + BLOCK - 1) // BLOCK)[:size]
            check("file %s" % name, body == ref[lba * BLOCK:lba * BLOCK + size], "%d bytes" % size)
            if name.startswith("README"):
                print("       first line: %s" % body.split(b"\n")[0].decode("ascii", "replace").strip()[:70])

        first = int(argv[argv.index("--first") + 1]) if "--first" in argv else (0 if iso else 16)
        blocks = 256 if iso else (OTA2 - CD_DATA) // BLOCK - first
        if "--blocks" in argv:
            blocks = int(argv[argv.index("--blocks") + 1])
        blocks = min(blocks, last + 1 - first)
        t0, got = time.time(), b""
        for lba in range(first, first + blocks, 16):
            got += cd.read(lba, min(16, first + blocks - lba))
        dt = time.time() - t0
        open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cd_read_last.bin"), "wb").write(got)
        want = ref[first * BLOCK:(first + blocks) * BLOCK]
        bad = [i for i in range(0, len(got), 512) if got[i:i + 512] != want[i:i + 512]]
        check("read %d blocks from block %d" % (blocks, first), not bad,
              "%d bytes in %.2f s = %.0f KB/s%s" % (len(got), dt, len(got) / 1024 / dt,
              "; %d of %d packets differ, first at image offset %#x" % (len(bad), len(got) // 512, first * BLOCK + bad[0]) if bad else ""))

        st = cd.status()
        t0 = time.time()
        while not st["wifi_done"] and time.time() - t0 < 60:
            time.sleep(0.5)
            st = cd.status()
        print("firmware status: " + ", ".join("%s %d" % kv for kv in st.items()))
        check("WiFi test of the firmware is done", st["wifi_done"] == 1)
        check("no send timeout in the firmware", st["timeouts"] == 0)
        if st["net_reads"]:
            print("       server requests: %d in %d ms = %.0f ms each, %.1f KB/s; %d cache hits; %d connections, %d errors"
                  % (st["net_reads"], st["net_ms"], st["net_ms"] / st["net_reads"],
                     st["net_reads"] * 4096 / 1024 / max(st["net_ms"], 1) * 1000, st["cache_hits"], st["net_opens"], st["net_errors"]))
            check("no read error from the server", st["read_errors"] == 0 and st["net_errors"] == 0)
        if not keep:
            _, _, status = cd.scsi(bytes([0xF0, 0, 0, 0, 0, 0]))
            check("done command", status == 0)
    finally:
        cd.close()
    print("RESULT: %s" % ("all good" if good else "FAILED"))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
