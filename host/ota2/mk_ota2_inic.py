#!/usr/bin/env python3
"""
OTA2 test: enumerate the USB in iNIC mode once, to see its descriptors.

  mk_ota2_inic.py BACKUP.bin OUTDIR --sele HEX

Base: mk_ota2.build (vendor copy for flash 0x11000 + one-shot select reset stub, no --skip-cd). Patches in the CD init:
  0x10008d92  mov.w r8, #2  -> #0     r8 is the USOC mode given to USOC_MODE_Cfg (ROM 0x4c09) at 0x10008dd4:
                                      2 = USB_AINST_MODE (CD), 0 = USB_INIC_MODE. (r8 is also the priority of the
                                      file-storage task created at 0x10008daa: it becomes 0.)
  0x10008df8  mov.w ip, #0x2b -> #0x11 and 0x10008e00 mov.w lr, #0x1a -> #0xb7
                                      PID written to SIE 0x400C0062/63: 1a2b -> b711 (has a usbipd AutoBind policy)
"""
import os
import struct
import sys

import mk_ota2

RAM_LOAD = 0x10005000
PATCHES = [  # (RAM address, original bytes, new bytes)
    (0x10008D92, "4ff00208", "4ff00008"),   # mov.w r8, #2 -> mov.w r8, #0
    (0x10008DF8, "4ff02b0c", "4ff0110c"),   # mov.w ip, #0x2b -> #0x11
    (0x10008E00, "4ff01a0e", "4ff0b70e"),   # mov.w lr, #0x1a -> #0xb7
]


def main(backup, outdir, sele):
    flash = bytearray(open(backup, "rb").read())
    struct.pack_into("<II", flash, 0x5000, 0x08011000, sele)
    here = os.path.dirname(os.path.abspath(__file__))
    stub = bytes.fromhex(open(os.path.join(here, "ota2_stub.hex")).read().strip())
    img = bytearray(mk_ota2.build(bytes(flash), stub, b"USB Disk iNICtst", False))
    for ram, old, new in PATCHES:
        q = 0x40 + (ram - RAM_LOAD)
        if img[q:q + 4] != bytes.fromhex(old):
            raise SystemExit("unexpected bytes at %#x: %s (expected %s)" % (ram, img[q:q + 4].hex(), old))
        img[q:q + 4] = bytes.fromhex(new)
        print("patch %#x: %s -> %s" % (ram, old, new))
    sysdata = bytearray(b"\xff" * 4096)
    struct.pack_into("<II", sysdata, 0, 0x08011000, sele & (sele - 1))
    os.makedirs(outdir, exist_ok=True)
    open(os.path.join(outdir, "ota2_0x11000.bin"), "wb").write(bytes(img))
    open(os.path.join(outdir, "sysdata_0x5000.bin"), "wb").write(sysdata)
    new_flash = bytearray(flash)
    new_flash[0x11000:0x11000 + len(img)] = img
    new_flash[0x5000:0x6000] = sysdata
    slot, entry, load, ram = mk_ota2.boot_check(bytes(new_flash))
    s2 = sele & (sele - 1)
    print("after writes: boots %s, entry %#x; SELE %#010x -> %#010x -> (stub) %#010x" % (slot, entry, sele, s2, s2 & (s2 - 1)))
    assert slot == "OTA2"


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4 or a[2] != "--sele":
        sys.exit(__doc__)
    main(a[0], a[1], int(a[3], 16))
