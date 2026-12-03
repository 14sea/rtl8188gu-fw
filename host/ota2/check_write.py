#!/usr/bin/env python3
"""
Checks before and after a write of an OTA2 image (flash_ota2.sh and write_ranges.sh call this tool).

  check_write.py image IMAGE OFFSET SYSDATA SELE   before flash_ota2.sh writes anything
  check_write.py idle                             before write_ranges.sh writes anything
  check_write.py sele SELE                        after the write: the select word on the dongle is SELE
Option --flash FILE (first argument): use a 2 MB flash image instead of the dongle (for tests).

"image" stops the write (exit status 1) if:
  - OFFSET is not in 0x11000..0x1FFFFF or not at a 4 KB boundary, or the image goes past the end of the flash;
  - SYSDATA is not 4096 bytes, its OTA2 address is not 0x08000000 + OFFSET, or its select word is not SELE or does
    not select OTA2 (the lowest 1 bit must be at an odd index);
  - the boot loader would not start the image: the model of the flash after the writes (the image at OFFSET, the
    system data at 0x5000) goes through mk_ota2.boot_check (signature, headers, entry above the OTA2 address);
  - the system data on the dongle has other bytes than SYSDATA after its first 8 bytes (the write would change
    more than the OTA2 address and the select word);
  - an OTA2 image is selected on the dongle now. Then a write over the image could leave a valid signature on a
    part-written image: the next start would stop in the boot loader. Start the image once first (the one-shot
    stub selects the vendor firmware again), or select the vendor firmware.
"idle" stops the write if an OTA2 image is selected on the dongle now.
SELE can be written with or without 0x (the tools print both forms).
"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mk_ota2  # noqa: E402

FLASH_SIZE = 0x200000


def number(text):
    t = text.strip().lower()
    return int(t[2:] if t.startswith("0x") else t, 16)


def lowest(x):
    return next((i for i in range(32) if x >> i & 1), None)


def selects_ota2(sele):
    b = lowest(sele)
    return b is not None and b % 2 == 1


class Source:
    """the system data sector of the dongle, or of a flash image file"""

    def __init__(self, flash_file):
        self.flash_file = flash_file

    def sysdata(self):
        if self.flash_file:
            with open(self.flash_file, "rb") as f:
                f.seek(0x5000)
                return f.read(4096)
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        from rtl_mem import Dongle
        with Dongle() as d:
            return b"".join(struct.pack("<I", d.bus_read32(0x08005000 + 4 * i)) for i in range(1024))


def stop(msg):
    print("CHECK FAILED: " + msg)
    sys.exit(1)


def not_selected(cur):
    addr, sele = struct.unpack_from("<II", cur, 0)
    if selects_ota2(sele):
        stop("an OTA2 image is selected on the dongle now (select word %08x, address %08x). Start it once, or select "
             "the vendor firmware, before a write." % (sele, addr))
    return addr, sele


def check_image(src, image, offset, sysdata_file, sele_text):
    img = open(image, "rb").read()
    sysd = open(sysdata_file, "rb").read()
    off = int(offset, 0)
    sele = number(sele_text)
    if off % 4096 or off < 0x11000 or not img or off + len(img) > FLASH_SIZE:
        stop("offset %#x and length %d: the image must be in 0x11000..0x1FFFFF, at a 4 KB boundary" % (off, len(img)))
    if len(sysd) != 4096:
        stop("the system data file has %d bytes, not 4096" % len(sysd))
    s_addr, s_sele = struct.unpack_from("<II", sysd, 0)
    if s_addr != 0x08000000 + off:
        stop("the system data gives the OTA2 address %08x, but the image goes to %08x" % (s_addr, 0x08000000 + off))
    if s_sele != sele:
        stop("the system data has the select word %08x, not %08x" % (s_sele, sele))
    if not selects_ota2(s_sele):
        stop("the select word %08x does not select OTA2" % s_sele)
    model = bytearray(b"\xff" * FLASH_SIZE)
    model[0x5000:0x6000] = sysd
    model[off:off + len(img)] = img
    try:
        slot, entry, load, ram = mk_ota2.boot_check(bytes(model))
    except SystemExit as e:
        stop("after the writes the boot loader would fail: %s" % e)
    if slot != "OTA2":
        stop("after the writes the boot loader would start %s" % slot)
    cur = src.sysdata()
    addr, cur_sele = not_selected(cur)
    if cur[8:] != sysd[8:]:
        diff = next(i for i in range(8, 4096) if cur[i] != sysd[i])
        stop("the system data on the dongle and the file are different at 0x5000 + %#x: the write would change "
             "more than the OTA2 address and the select word" % diff)
    print("check: image %d bytes at %#x, boot loader starts it (entry %#x); select word now %08x -> %08x"
          % (len(img), off, entry, cur_sele, sele))


def main(argv):
    flash_file = None
    if len(argv) > 2 and argv[1] == "--flash":
        flash_file = argv[2]
        argv = argv[:1] + argv[3:]
    src = Source(flash_file)
    if len(argv) == 6 and argv[1] == "image":
        check_image(src, *argv[2:6])
    elif len(argv) == 2 and argv[1] == "idle":
        addr, sele = not_selected(src.sysdata())
        print("check: no OTA2 image selected (select word %08x)" % sele)
    elif len(argv) == 3 and argv[1] == "sele":
        got = struct.unpack_from("<I", src.sysdata(), 4)[0]
        want = number(argv[2])
        print("select word now %08x (expected %08x)" % (got, want))
        if got != want:
            stop("the select word is not as expected")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
