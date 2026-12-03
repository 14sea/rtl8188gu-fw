#!/usr/bin/env python3
"""
Build the first OTA2 test for the RTL8188GU (Ameba-Z) dongle from a full flash backup.

  mk_ota2.py BACKUP.bin OUTDIR [--sele HEX] [--marker TEXT16] [--skip-cd]
      --sele: the OTAx SELE word on the dongle now (default 0xFFFFFFFF). It must select OTA1 (lowest 1 bit at an
              even index); the new system data clears that bit, which selects OTA2.
      --marker: 16 characters for the INQUIRY product name (default "USB Disk OTA2-ok"), to see which slot booted.
      --skip-cd: patch the file-storage task (RAM 0x1000901e: cmp r3,#7 -> cmp r3,r3) so that it takes the
              eject path at once: the dongle changes to WiFi mode right after power-on.

Writes:
  OUTDIR/ota2_0x11000.bin  copy of the vendor program (OTA1 at flash 0x8000), for flash 0x11000, padded with 0xFF to 4 KB
                           changes: INQUIRY product name (--marker); optional --skip-cd patch;
                                    one-shot stub (ota2_stub.hex) appended to the RAM image, RAM image size += stub,
                                    RAM image entry word -> stub (the stub clears the lowest 1 bit of OTAx SELE at
                                    flash 0x5004, so the next power-on boots OTA1, then jumps to the original entry)
  OUTDIR/sysdata_0x5000.bin system data sector: +0 OTA2 address 0x08011000, +4 OTAx SELE (selects OTA2), rest 0xFF
Then it checks both files with the same steps as the boot loader (disassembly 0x08000590..0x080009e4).
"""
import os
import struct
import sys

OTA1 = 0x8000
OTA2 = 0x11000
RAM_LOAD = 0x10005000
ORIG_ENTRY = 0x10007859
SIG = b"81958711"


def build(flash, stub, marker, skip_cd):
    hdr2 = OTA1 + 0x20
    assert flash[OTA1:OTA1 + 8] == SIG and struct.unpack_from("<I", flash, OTA1 + 8)[0] == 0
    assert flash[hdr2:hdr2 + 8] == SIG
    size, load = struct.unpack_from("<II", flash, hdr2 + 8)
    assert (size, load) == (0x6880, RAM_LOAD), (hex(size), hex(load))
    end = hdr2 + 0x20 + size
    img = bytearray(flash[OTA1:end])
    assert struct.unpack_from("<I", img, 0x40)[0] == ORIG_ENTRY and img[0x48:0x4e] == b"RTKWin"
    p = img.find(b"USB Disk autorun")
    assert p > 0 and img.count(b"USB Disk autorun") == 1
    assert len(marker) == 16
    img[p:p + 16] = marker
    if skip_cd:
        q = 0x40 + (0x1000901E - RAM_LOAD)
        assert img[q:q + 4] == bytes.fromhex("072b13d0"), img[q:q + 4].hex()   # cmp r3,#7 ; beq 0x1000904a
        img[q:q + 2] = bytes.fromhex("9b42")                                    # cmp r3,r3 (always equal)
    stub_addr = RAM_LOAD + size
    assert stub_addr == 0x1000B880, hex(stub_addr)        # the stub is assembled for this address
    img += stub
    struct.pack_into("<I", img, 0x28, size + len(stub))     # RAM image size
    struct.pack_into("<I", img, 0x40, stub_addr | 1)        # RAM image entry -> stub (Thumb)
    img += b"\xff" * ((-len(img)) % 4096)
    return bytes(img)


def boot_check(flash):
    """Follow the boot loader on a full 2 MB flash image; return (slot, entry, ram image) or raise."""
    w = lambda o: struct.unpack_from("<I", flash, o)[0]
    ota2, sele = w(0x5000), w(0x5004)
    bit = next((i for i in range(32) if sele >> i & 1), None)
    use_ota2 = bit is not None and bit % 2 == 1
    base = OTA1
    if use_ota2:
        if ota2 == 0xFFFFFFFF:
            raise SystemExit("OTA2 selected but address not set (boot would use OTA1)")
        base = ota2 - 0x08000000
        if flash[base:base + 8] != SIG:
            raise SystemExit("OTA2 signature wrong (boot would use OTA1)")
        if flash[0x5008] != 0xFF:
            raise SystemExit("GPIO force-OTA1 is configured")
    hdr2 = base + 0x20 + w(base + 8)
    size, load = w(hdr2 + 8), w(hdr2 + 0xC)
    if load == 0xFFFFFFFF or size > 0x100000:
        raise SystemExit("IMG2 ADDR Invalid -> boot loader HANGS")
    ram = flash[hdr2 + 0x20:hdr2 + 0x20 + size]
    if ram[8:14] != b"RTKWin":
        raise SystemExit("IMG2 SIGN Invalid -> boot loader HANGS")
    entry = struct.unpack_from("<I", ram, 0)[0]
    if use_ota2 and not entry > ota2:
        raise SystemExit("IMG2 entry not above OTA2 address -> boot loader HANGS")
    if not (load <= (entry & ~1) < load + size):
        raise SystemExit("entry %#x outside the loaded RAM image" % entry)
    return ("OTA2" if use_ota2 else "OTA1"), entry, load, ram


def lowest(x):
    return next((i for i in range(32) if x >> i & 1), None)


def main(backup, outdir, sele=0xFFFFFFFF, marker=b"USB Disk OTA2-ok", skip_cd=False):
    flash = bytearray(open(backup, "rb").read())
    if lowest(sele) is None or lowest(sele) % 2:
        raise SystemExit("--sele %#x does not select OTA1" % sele)
    struct.pack_into("<I", flash, 0x5004, sele)            # the system data as it is on the dongle now
    if sele != 0xFFFFFFFF:
        struct.pack_into("<I", flash, 0x5000, 0x08000000 + OTA2)
    flash = bytes(flash)
    assert len(flash) == 0x200000
    here = os.path.dirname(os.path.abspath(__file__))
    if not os.path.exists(os.path.join(here, "ota2_stub.hex")):
        raise SystemExit("no ota2_stub.hex: make it first with  python3 ota2_stub_asm.py > ota2_stub.hex")
    stub = bytes.fromhex(open(os.path.join(here, "ota2_stub.hex")).read().strip())
    ota2 = build(flash, stub, marker, skip_cd)
    sysdata = bytearray(b"\xff" * 4096)
    struct.pack_into("<II", sysdata, 0, 0x08000000 + OTA2, sele & (sele - 1))

    # the flash as it will be after both writes: all checks before the output files are written
    new = bytearray(flash)
    new[OTA2:OTA2 + len(ota2)] = ota2
    new[0x5000:0x6000] = sysdata
    if new[0x18800:0x18800 + 2048] != flash[0x18800:0x18800 + 2048] or OTA2 + len(ota2) > 0x18000:
        raise SystemExit("the image is too large: the README sector would change")
    for label, img in (("now", flash), ("after writes", bytes(new))):
        slot, entry, load, ram = boot_check(img)
        print("%-13s boots %s, entry %#x, RAM image %#x..%#x" % (label, slot, entry, load, load + len(ram)))
    slot, entry, load, ram = boot_check(bytes(new))
    if slot != "OTA2" or ram[(entry & ~1) - load:(entry & ~1) - load + len(stub)] != stub:
        raise SystemExit("after the writes the boot loader would not start the stub")
    os.makedirs(outdir, exist_ok=True)
    for name, data in (("ota2_0x11000.bin", ota2), ("sysdata_0x5000.bin", sysdata)):
        tmp = os.path.join(outdir, name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(outdir, name))
    # after the stub ran once: SELE = 0xFFFFFFFC -> OTA1 again
    after = bytearray(new)
    s2 = sele & (sele - 1)
    struct.pack_into("<I", after, 0x5004, s2 & (s2 - 1))     # what the stub writes
    print("%-13s boots %s   (SELE %#010x -> %#010x -> %#010x)" % ("after 1 boot", boot_check(bytes(after))[0], sele, s2, s2 & (s2 - 1)))
    print("ota2 image %d bytes (%d sectors from %#x), stub %d bytes at %#x" % (len(ota2), len(ota2) // 4096, OTA2, len(stub), entry & ~1))


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) < 2:
        sys.exit(__doc__)
    kw = {"skip_cd": "--skip-cd" in a}
    if "--sele" in a:
        kw["sele"] = int(a[a.index("--sele") + 1], 16)
    if "--marker" in a:
        kw["marker"] = a[a.index("--marker") + 1].encode()
    main(a[0], a[1], **kw)
