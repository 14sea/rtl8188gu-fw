#!/usr/bin/env python3
"""
OTA2 test 3: our own FreeRTOS task inside the vendor program ("hb" = heartbeat). Needs keystone-engine + capstone.

  mk_ota2_hb.py BACKUP.bin OUTDIR --sele HEX

Same base as mk_ota2.py --skip-cd (vendor program copy for flash 0x11000, one-shot select reset), plus:
  boot stub (RAM 0x1000B880, loaded by the boot loader; the vendor BSS clear overwrites it later):
      clear the lowest 1 bit of OTAx SELE (next power-on boots OTA1); copy the resident blob to PB; jump to 0x10007859
  resident blob at PB = 0x1003E400 (bottom of the M4 interrupt stack, never written by the vendor program;
      0x1003E000-0x1003E2FF stays free for rtl_flash.py):
      hb_init: called by main instead of the CD init (patched bl at 0x1000b38a): calls the CD init 0x10008cf0,
               sets counter/status/magic, creates task "hb" with 0x10007ba4 (xTaskGenericCreate), priority 0
      hb_task: for (;;) { counter += 1; DelayMs(1000); }   (ROM DelayMs 0x346d; busy wait, shares time with idle)
  RAM 0x1003E7F0 counter, 0x1003E7F4 xTaskGenericCreate result (1 = OK), 0x1003E7F8 magic "HB01".
"""
import os
import struct
import sys

import capstone as cs
import keystone as ks

import mk_ota2

RAM_LOAD, ORIG_ENTRY, STUB_AT = 0x10005000, 0x10007859, 0x1000B880
PB = 0x1003E400
COUNTER, STATUS, MAGIC = 0x1003E7F0, 0x1003E7F4, 0x1003E7F8
MAIN_BL_CD = 0x1000B38A          # main: "bl 0x10008cf0" (CD init)
CD_INIT, TASK_CREATE, DELAY_MS = 0x10008CF0, 0x10007BA4, 0x346D

K = ks.Ks(ks.KS_ARCH_ARM, ks.KS_MODE_THUMB)
MD = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS)
MD.skipdata = True


def asm(src, base):
    code = bytes(K.asm(src, base)[0])
    return code + bytes((-len(code)) % 4)


def show(code, base, ncode):
    for i in MD.disasm(code[:ncode], base):
        extra = ""
        if i.mnemonic == "ldr" and "pc" in i.op_str:
            a = ((i.address + 4) & ~3) + int(i.op_str.split("#")[1].rstrip("]"), 0)
            extra = "   -> [%#x] = %#x" % (a, struct.unpack_from("<I", code, a - base)[0])
        print("  %08x  %-8s %s%s" % (i.address, i.mnemonic, i.op_str, extra))


BLOB = """
hb_init:
    push {r4, lr}
    sub sp, #16
    ldr r3, cd_init
    blx r3
    ldr r4, counter
    movs r3, #0
    str r3, [r4]
    str r3, [r4, #4]
    ldr r3, magic
    str r3, [r4, #8]
    movs r3, #0
    str r3, [sp]
    str r3, [sp, #4]
    str r3, [sp, #8]
    str r3, [sp, #12]
    ldr r0, task_fn
    ldr r1, name_ptr
    mov.w r2, #0x100
    movs r3, #0
    ldr r4, task_create
    blx r4
    ldr r4, counter
    str r0, [r4, #4]
    add sp, #16
    pop {r4, pc}
hb_task:
    ldr r4, counter
hb_loop:
    ldr r0, [r4]
    adds r0, #1
    str r0, [r4]
    mov.w r0, #1000
    ldr r3, delay_ms
    blx r3
    b hb_loop
    .align 2
cd_init: .word %(cd_init)#x
counter: .word %(counter)#x
magic: .word 0x31304248
task_fn: .word %(task_fn)#x
name_ptr: .word %(name)#x
task_create: .word %(task_create)#x
delay_ms: .word %(delay_ms)#x
name: .byte 0x68, 0x62, 0, 0
"""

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
    ldr r0, dst
    ldr r1, src
    ldr r2, len
copy:
    ldr r3, [r1], #4
    str r3, [r0], #4
    subs r2, #4
    bne copy
    add sp, #8
    pop.w {r0, r1, r2, r4, r5, lr}
    ldr r3, entry
    bx r3
    .align 2
sel_xip: .word 0x08005004
sel_off: .word 0x5004
rom_tx12: .word 0x7661
rom_cache_flush: .word 0x5831
dst: .word %(dst)#x
src: .word %(src)#x
len: .word %(len)#x
entry: .word %(entry)#x
"""


def build_blob():
    # two passes: the literals hold addresses of labels in the blob itself
    p = dict(cd_init=CD_INIT | 1, counter=COUNTER, task_fn=0, name=0, task_create=TASK_CREATE | 1, delay_ms=DELAY_MS)
    code = asm(BLOB % p, PB)
    off_task = code.index(bytes.fromhex("10bd")) + 2              # hb_task follows "pop {r4, pc}" of hb_init
    p["task_fn"] = (PB + off_task) | 1
    p["name"] = PB + len(code) - 4
    code = asm(BLOB % p, PB)
    assert code[-4:] == b"hb\0\0" and p["name"] == PB + len(code) - 4
    assert code[off_task:off_task + 2] != bytes.fromhex("10bd")
    assert PB + len(code) <= COUNTER
    ncode = code.index(struct.pack("<I", CD_INIT | 1))              # start of the literal pool
    return code, ncode, off_task


def build_stub(blob_len):
    p = dict(dst=PB, src=0, len=blob_len, entry=ORIG_ENTRY)
    stub = asm(STUB % p, STUB_AT)
    p["src"] = STUB_AT + len(stub)
    stub = asm(STUB % p, STUB_AT)
    ncode = stub.index(struct.pack("<I", 0x08005004))
    return stub, ncode


def main(backup, outdir, sele):
    flash = bytearray(open(backup, "rb").read())
    struct.pack_into("<II", flash, 0x5000, 0x08011000, sele)
    blob, nblob, off_task = build_blob()
    stub, nstub = build_stub(len(blob))
    print("boot stub @%#x (%d bytes):" % (STUB_AT, len(stub)))
    show(stub, STUB_AT, nstub)
    print("resident blob @%#x (%d bytes), hb_task @%#x:" % (PB, len(blob), PB + off_task))
    show(blob, PB, nblob)
    # vendor copy with skip-cd + marker, then replace mk_ota2's stub by ours + blob
    base = bytearray(mk_ota2.build(bytes(flash), stub + blob, b"USB Disk hb-task", True))
    # patch main's "bl 0x10008cf0" -> "bl hb_init"
    q = 0x40 + (MAIN_BL_CD - RAM_LOAD)
    old = bytes(K.asm("bl %#x" % CD_INIT, MAIN_BL_CD)[0])
    assert base[q:q + 4] == old, (base[q:q + 4].hex(), old.hex())
    new = bytes(K.asm("bl %#x" % PB, MAIN_BL_CD)[0])
    base[q:q + 4] = new
    print("main @%#x: %s (bl %#x) -> %s (bl %#x)" % (MAIN_BL_CD, old.hex(), CD_INIT, new.hex(), PB))
    for i in MD.disasm(bytes(base[q:q + 4]), MAIN_BL_CD):
        print("  check: %08x %s %s" % (i.address, i.mnemonic, i.op_str))
    ota2 = bytes(base)
    sysdata = bytearray(b"\xff" * 4096)
    struct.pack_into("<II", sysdata, 0, 0x08011000, sele & (sele - 1))
    os.makedirs(outdir, exist_ok=True)
    open(os.path.join(outdir, "ota2_0x11000.bin"), "wb").write(ota2)
    open(os.path.join(outdir, "sysdata_0x5000.bin"), "wb").write(sysdata)
    new_flash = bytearray(flash)
    new_flash[0x11000:0x11000 + len(ota2)] = ota2
    new_flash[0x5000:0x6000] = sysdata
    slot, entry, load, ram = mk_ota2.boot_check(bytes(new_flash))
    assert slot == "OTA2" and entry == STUB_AT | 1
    assert ram[STUB_AT - load:STUB_AT - load + len(stub) + len(blob)] == stub + blob
    print("after writes: boots %s, entry %#x, RAM image %#x..%#x; SELE %#010x -> %#010x -> (stub) %#010x"
          % (slot, entry, load, load + len(ram), sele, sele & (sele - 1), (sele & (sele - 1)) & ((sele & (sele - 1)) - 1)))


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4 or a[2] != "--sele":
        sys.exit(__doc__)
    main(a[0], a[1], int(a[3], 16))
