#!/usr/bin/env python3
"""
Package an Ameba-Z SDK application (.axf, XIP linked at OTA2_BASE + 0x20) as a one-shot OTA2 image for the
RTL8188GU dongle. Needs keystone-engine + capstone and the ARM toolchain (objcopy, nm).

  mk_sdk_ota2.py APPLICATION.axf BACKUP.bin OUTDIR --sele HEX [--resident | --resident-trial]

  (no option)       the one-shot stub below: the image runs one time, then the vendor firmware is selected again
  --resident        the stub of stub_resident.py: the image stays selected; the stub counts the starts in the arm
                    sector (flash 0x3000, must be erased or hold good counters) and selects the vendor firmware
                    when the firmware did not report a good start three times in sequence
  --resident-trial  the one-shot stub first, then the resident stub: to try the resident stub on the hardware
                    with no risk (the vendor firmware is selected before the new code runs). One run only.

Image at flash OTA2_BASE (same format as the vendor OTA1 and as the SDK image2):
  header "81958711" | XIP size | XIP load address | 16 x 0xFF, XIP code (.xip_image2.text)
  header "81958711" | RAM size | 0x10005000        | 16 x 0xFF, RAM image (.ram_image2.entry/.text/.data) + stub
The RAM image entry word (first word, read by the boot loader) is replaced by a stub appended to the RAM image
(it lands on the first BSS bytes; the SDK clears BSS later): the stub clears the lowest 1 bit of OTAx SELE at flash
0x5004 (next power-on boots OTA1), then jumps to the original entry (BOOT_Image2 in XIP).
System data sector 0x5000: OTA2 address, OTAx SELE that selects OTA2 (--sele: the value on the dongle now).
"""
import os
import struct
import subprocess
import sys

import capstone as cs
import keystone as ks

import mk_ota2
import stub_resident

TOOL = os.environ.get("ARM_GNU_PREFIX", "arm-none-eabi-")      # for example /opt/arm-gnu-toolchain/bin/arm-none-eabi-
OTA2_BASE = 0x100000
XIP_LOAD = 0x08000000 + OTA2_BASE + 0x20
RAM_LOAD = 0x10005000
SIG = b"81958711"

STUB = """
    push {r0, r1, r2, r4, r5, lr}
    sub sp, #8
    ldr r1, sel_xip
    ldr r0, [r1]
    subs r2, r0, #1
    ands r0, r2
    str r0, [sp]
    ldr r0, sel_off
    movs r1, #4
    mov r2, sp
    ldr r3, rom_tx12
    blx r3
    ldr r3, rom_cache_flush
    blx r3
    add sp, #8
    pop.w {r0, r1, r2, r4, r5, lr}
    ldr r3, entry
    bx r3
    .align 2
sel_xip: .word 0x08005004
sel_off: .word 0x5004
rom_tx12: .word 0x7661
rom_cache_flush: .word 0x5831
entry: .word %#x
"""


def section(axf, names, out):
    args = [TOOL + "objcopy"] + sum((["-j", n] for n in names), []) + ["-O", "binary", axf, out]
    subprocess.run(args, check=True)
    return open(out, "rb").read()


def symbol(axf, name):
    for line in subprocess.run([TOOL + "nm", axf], check=True, capture_output=True, text=True).stdout.splitlines():
        p = line.split()
        if len(p) == 3 and p[2] == name:
            return int(p[0], 16)
    raise SystemExit("symbol %s not found" % name)


def section_vma(axf, name):
    for line in subprocess.run([TOOL + "objdump", "-h", axf], check=True, capture_output=True, text=True).stdout.splitlines():
        p = line.split()
        if len(p) >= 4 and p[1] == name:
            return int(p[3], 16)
    raise SystemExit("section %s not found" % name)


def write_new(path, data):
    """write the file under a temporary name first: a failed run leaves no file that looks good"""
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def header(size, load):
    return SIG + struct.pack("<II", size, load) + b"\xff" * 16


def main(axf, backup, outdir, sele, mode="oneshot"):
    s2 = sele & (sele - 1)
    if sele == 0:
        raise SystemExit("--sele 0: the select word has no 1 bit left, OTA2 cannot be selected again")
    if mk_ota2.lowest(sele) % 2:
        raise SystemExit("--sele %#010x: this value does not select the vendor firmware (OTA1); give the select "
                         "word that the dongle has now (rtl_mem.py r32 0x08005004 1)" % sele)
    if mk_ota2.lowest(s2) is None or mk_ota2.lowest(s2) % 2 == 0:
        raise SystemExit("--sele %#010x: when its lowest 1 bit is cleared, the next 1 bit is at an even index (or "
                         "there is none), so OTA2 is not selected. This tool clears one bit only." % sele)
    if section_vma(axf, ".xip_image2.text") != XIP_LOAD:
        raise SystemExit("the XIP code of %s is linked at %#x, not at %#x: is project.patch applied?"
                         % (axf, section_vma(axf, ".xip_image2.text"), XIP_LOAD))
    os.makedirs(outdir, exist_ok=True)
    xip = section(axf, [".xip_image2.text"], os.path.join(outdir, "xip.bin"))
    ram = bytearray(section(axf, [".ram_image2.entry", ".ram_image2.text", ".ram_image2.data"], os.path.join(outdir, "ram.bin")))
    assert symbol(axf, "__ram_image2_text_start__") == RAM_LOAD
    end = symbol(axf, "__ram_image2_text_end__") - RAM_LOAD     # objcopy pads to the section end (ALIGN(16))
    assert end <= len(ram) < end + 16 and not any(ram[end:]), "RAM image size does not match the map"
    assert ram[8:14] == b"RTKWin"
    entry = struct.unpack_from("<I", ram, 0)[0]
    assert entry == symbol(axf, "BOOT_Image2") | 1, hex(entry)
    ram += bytes((-len(ram)) % 4)
    stub_at = RAM_LOAD + len(ram)
    one = lambda target, at: (lambda c: c + bytes((-len(c)) % 4))(
        bytes(ks.Ks(ks.KS_ARCH_ARM, ks.KS_MODE_THUMB).asm(STUB % target, at)[0]))
    if mode == "oneshot":
        stub = one(entry, stub_at)
    elif mode == "resident":
        stub = stub_resident.assemble(stub_at, entry)
    else:                                   # one-shot stub, then the resident stub, then the firmware
        first = one(entry, stub_at)         # only for its length
        stub = one((stub_at + len(first)) | 1, stub_at) + stub_resident.assemble(stub_at + len(first), entry)
        assert len(one((stub_at + len(first)) | 1, stub_at)) == len(first)
    print("stub mode: %s" % mode)
    md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS)
    print("stub @%#x (%d bytes), then jump to %#x:" % (stub_at, len(stub), entry))
    if mode == "oneshot":
        for i in md.disasm(stub[:stub.index(struct.pack("<I", 0x08005004))], stub_at):
            print("  %08x  %-8s %s" % (i.address, i.mnemonic, i.op_str))
    struct.pack_into("<I", ram, 0, stub_at | 1)
    ram += stub
    xip_p = xip + bytes((-len(xip)) % 4)
    img = header(len(xip_p), XIP_LOAD) + xip_p + header(len(ram), RAM_LOAD) + bytes(ram)
    img += b"\xff" * ((-len(img)) % 4096)
    flash = bytearray(open(backup, "rb").read())
    struct.pack_into("<II", flash, 0x5000, 0x08000000 + OTA2_BASE, sele)
    sysdata = bytearray(b"\xff" * 4096)
    struct.pack_into("<II", sysdata, 0, 0x08000000 + OTA2_BASE, s2)
    new = bytearray(flash)
    new[OTA2_BASE:OTA2_BASE + len(img)] = img
    new[0x5000:0x6000] = sysdata
    slot, e, load, r = mk_ota2.boot_check(bytes(new))
    if slot != "OTA2" or e != stub_at | 1:
        raise SystemExit("after the writes the boot loader would start %s at %#x, not the stub at %#x" % (slot, e, stub_at | 1))
    # the bytes of the XIP code at its run address must be the ones from the axf
    if new[XIP_LOAD - 0x08000000:XIP_LOAD - 0x08000000 + len(xip)] != xip:
        raise SystemExit("the XIP code is not at its run address in the image")
    write_new(os.path.join(outdir, "ota2_%#x.bin" % OTA2_BASE), img)
    write_new(os.path.join(outdir, "sysdata_0x5000.bin"), sysdata)
    print("XIP %d bytes @%#x, RAM %d bytes @%#x; image %d bytes = %d sectors at flash %#x..%#x"
          % (len(xip_p), XIP_LOAD, len(ram), RAM_LOAD, len(img), len(img) // 4096, OTA2_BASE, OTA2_BASE + len(img)))
    if mode == "resident":
        print("after writes: boots %s, entry %#x; SELE %#010x -> %#010x (stays; the stub clears one more bit only "
              "to go back to OTA1)" % (slot, e, sele, s2))
    else:
        print("after writes: boots %s, entry %#x; SELE %#010x -> %#010x -> (stub) %#010x" % (slot, e, sele, s2, s2 & (s2 - 1)))


if __name__ == "__main__":
    a = sys.argv[1:]
    mode = "oneshot"
    for opt in ("--resident", "--resident-trial"):
        if opt in a:
            a.remove(opt)
            mode = opt[2:]
    if len(a) != 5 or a[3] != "--sele":
        sys.exit(__doc__)
    main(a[0], a[1], a[2], int(a[4], 16), mode)
