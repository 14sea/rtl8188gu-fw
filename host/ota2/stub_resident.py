#!/usr/bin/env python3
"""
Entry stub for a RESIDENT OTA2 image on the RTL8188GU dongle ("scheme B", 2026-11-28), and its test in an
emulator. Run with a Python that has keystone-engine, capstone and unicorn:

  stub_resident.py test          assemble the stub and run all the cases in the emulator
  stub_resident.py show          print the disassembly

The problem: the dongle has no debug port. An OTA2 image that stays selected and does not operate cannot be
replaced. The one-shot stub (mk_sdk_ota2.py) clears the OTA select at each start, so an image runs one time.
This stub lets an image stay, with a way back that does not need the image to operate.

Arm sector (flash ARM_SECTOR, 4 KB, erased by the host when the image is installed, never erased after that):
  +0x000 .. +0x7FF  A: one bit for each start      (the stub clears the lowest 1 bit at each start)
  +0x800 .. +0xFFF  S: one bit for each good start (the firmware clears bits until S has as many 0 bits as A)
Both are counters in unary: the bits go to 0 in order from bit 0 of word 0. count = position of the lowest 1 bit.

At each start of the OTA2 image the stub does this, then it jumps to the firmware:
  fails = count(A) - count(S)       the starts since the last good one
  fails < MAX_FAILS and A not full: clear one bit in A (this start)
  else:                             clear the lowest 1 bit of OTAx SELE (flash 0x5004): the NEXT start, and all
                                    starts after it, are the vendor firmware (OTA1). The host must select OTA2 again.
So: a firmware that does not get to its "good start" point MAX_FAILS times in sequence goes away by itself.
The user can also do this on purpose: plug the dongle in and pull it out before the "good start" point,
MAX_FAILS times. A full A (16384 starts) also ends in the vendor firmware.
The stub writes one word per start and never erases. It writes only A and the SELE word; every write clears
exactly one bit. The system data sector is not erased or rewritten. If the arm sector holds garbage (for example
after a bad erase by the host), the result is one of the two paths above: both are safe.
"""
import random
import struct
import sys

ARM_SECTOR = 0x3000         # blank in the factory image; 0x4000 (blank) is between it and the system data
A_WORDS = 512
MAX_FAILS = 3
SEL_OFF = 0x5004
ROM_TX12 = 0x7661           # FLASH_TxData12B(offset, length, data)
ROM_CACHE_FLUSH = 0x5831

SRC = """
    push {r0, r1, r2, r4, r5, r6, r7, lr}
    sub sp, #8
    ldr r4, arm_xip
    movs r5, #0
a_next:
    ldr.w r0, [r4, r5, lsl #2]
    cbnz r0, a_found
    adds r5, #1
    cmp.w r5, #%(a_words)d
    bne a_next
    b fallback
a_found:
    rbit r1, r0
    clz r1, r1
    add.w r6, r1, r5, lsl #5
    add.w r7, r4, #0x800
    movs r2, #0
s_next:
    ldr.w r1, [r7, r2, lsl #2]
    cbnz r1, s_found
    adds r2, #1
    cmp.w r2, #%(a_words)d
    bne s_next
    mov.w r1, #%(full)d
    b s_done
s_found:
    rbit r1, r1
    clz r1, r1
    add.w r1, r1, r2, lsl #5
s_done:
    subs r6, r6, r1
    cmp r6, #%(max_fails)d
    bhs fallback
    subs r1, r0, #1
    ands r0, r1
    str r0, [sp]
    ldr r0, arm_off
    add.w r0, r0, r5, lsl #2
    b program
fallback:
    ldr r1, sel_xip
    ldr r0, [r1]
    subs r2, r0, #1
    ands r0, r2
    str r0, [sp]
    ldr r0, sel_off
program:
    movs r1, #4
    mov r2, sp
    ldr r3, rom_tx12
    blx r3
    ldr r3, rom_cache_flush
    blx r3
    add sp, #8
    pop.w {r0, r1, r2, r4, r5, r6, r7, lr}
    ldr r3, entry
    bx r3
    .align 2
arm_xip: .word %(arm_xip)#x
arm_off: .word %(arm_off)#x
sel_xip: .word %(sel_xip)#x
sel_off: .word %(sel_off)#x
rom_tx12: .word %(rom_tx12)#x
rom_cache_flush: .word %(rom_cache_flush)#x
entry: .word %(entry)#x
"""


def assemble(base, entry, max_fails=MAX_FAILS):
    import keystone as ks
    src = SRC % dict(a_words=A_WORDS, full=32 * A_WORDS, max_fails=max_fails, arm_xip=0x08000000 + ARM_SECTOR,
                     arm_off=ARM_SECTOR, sel_xip=0x08000000 + SEL_OFF, sel_off=SEL_OFF, rom_tx12=ROM_TX12,
                     rom_cache_flush=ROM_CACHE_FLUSH, entry=entry)
    code = bytes(ks.Ks(ks.KS_ARCH_ARM, ks.KS_MODE_THUMB).asm(src, base)[0])
    return code + bytes((-len(code)) % 4)


def disasm(code, base):
    import capstone as cs
    md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS)
    end = code.index(struct.pack("<I", 0x08000000 + ARM_SECTOR))
    return ["%08x  %-8s %s" % (i.address, i.mnemonic, i.op_str) for i in md.disasm(code[:end], base)]


# ---------------------------------------------------------------- reference model

def count(words):
    """position of the lowest 1 bit in a list of 32-bit words; 32 * len if there is none"""
    for i, w in enumerate(words):
        if w:
            return 32 * i + (w & -w).bit_length() - 1
    return 32 * len(words)


def model(a, s, sele, max_fails=MAX_FAILS):
    """what the stub must write: ('A', word index, new value) or ('SELE', new value)"""
    ca, cs_ = count(a), count(s)
    fails = (ca - cs_) & 0xFFFFFFFF
    if ca < 32 * A_WORDS and fails < max_fails:
        i = ca // 32
        return ("A", i, a[i] & (a[i] - 1))
    return ("SELE", (sele & (sele - 1)) & 0xFFFFFFFF)


# ---------------------------------------------------------------- emulator test

def run(code, base, entry, a, s, sele):
    """run the stub once; return the list of flash writes (offset, bytes) that the ROM function got"""
    import unicorn as uc
    from unicorn import arm_const as r
    FLASH, RAM = 0x08000000, 0x10000000
    flash = bytearray(b"\xff" * 0x200000)
    struct.pack_into("<%dI" % A_WORDS, flash, ARM_SECTOR, *a)
    struct.pack_into("<%dI" % A_WORDS, flash, ARM_SECTOR + 0x800, *s)
    struct.pack_into("<II", flash, 0x5000, 0x08100000, sele)
    before = bytes(flash)
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_MCLASS)
    m.mem_map(0, 0x10000)
    m.mem_write(0, b"\x70\x47" * 0x8000)          # ROM: every function is "bx lr"
    m.mem_map(FLASH, 0x200000)
    m.mem_write(FLASH, bytes(flash))
    m.mem_map(RAM, 0x40000)
    m.mem_write(base, code)
    writes, flushed = [], []

    def hook(mu, addr, size, user):
        if addr == ROM_TX12 & ~1:
            off, n, p = (mu.reg_read(x) for x in (r.UC_ARM_REG_R0, r.UC_ARM_REG_R1, r.UC_ARM_REG_R2))
            data = bytes(mu.mem_read(p, n))
            writes.append((off, data))
            old = bytes(mu.mem_read(FLASH + off, n))
            mu.mem_write(FLASH + off, bytes(x & y for x, y in zip(old, data)))      # a program can only clear bits
        elif addr == ROM_CACHE_FLUSH & ~1:
            flushed.append(1)
        elif addr == entry & ~1:
            mu.emu_stop()
    m.hook_add(uc.UC_HOOK_CODE, hook)
    regs = {r.UC_ARM_REG_R0: 0x11111111, r.UC_ARM_REG_R1: 0x22222222, r.UC_ARM_REG_R2: 0x33333333,
            r.UC_ARM_REG_R4: 0x44444444, r.UC_ARM_REG_R5: 0x55555555, r.UC_ARM_REG_R6: 0x66666666,
            r.UC_ARM_REG_R7: 0x77777777, r.UC_ARM_REG_SP: RAM + 0x3F000, r.UC_ARM_REG_LR: 0x0000BEEF}
    for k, v in regs.items():
        m.reg_write(k, v)
    m.emu_start(base | 1, 0, count=20000)
    assert m.reg_read(r.UC_ARM_REG_PC) == entry & ~1, "the stub did not get to the firmware entry"
    for k, v in regs.items():
        assert m.reg_read(k) == v, "register not restored"
    assert len(writes) == 1 and len(flushed) == 1
    after = bytes(m.mem_read(FLASH, 0x200000))
    diff = [i for i in range(0x200000) if before[i] != after[i]]
    return writes[0], diff, before, after


def check(code, base, entry, a, s, sele, max_fails=MAX_FAILS):
    (off, data), diff, before, after = run(code, base, entry, a, s, sele)
    want = model(a, s, sele, max_fails)
    assert len(data) == 4 and off % 4 == 0
    old = struct.unpack_from("<I", before, off)[0]
    new = struct.unpack_from("<I", data, 0)[0]
    if want[0] == "A":
        assert off == ARM_SECTOR + 4 * want[1] and new == want[2], (hex(off), hex(new), want)
        assert ARM_SECTOR <= off < ARM_SECTOR + 0x800
    else:
        assert off == SEL_OFF and new == want[1], (hex(off), hex(new), want)
    assert new == old & (old - 1) & 0xFFFFFFFF or (old == 0 and new == 0), "the write must clear exactly one bit"
    assert all(off <= i < off + 4 for i in diff), "a byte outside the one word was changed"
    return want[0]


def unary(n):
    """512 words with the n lowest bits cleared"""
    v = ((1 << (32 * A_WORDS)) - 1) >> n << n
    return [v >> (32 * i) & 0xFFFFFFFF for i in range(A_WORDS)]


def test():
    base, entry = 0x10006330, 0x08100115
    code = assemble(base, entry)
    print("stub: %d bytes at %#x" % (len(code), base))
    n = {"A": 0, "SELE": 0}
    full = 32 * A_WORDS
    sele = 0xFFFFFFFE
    # all the regular states near the interesting points
    for ca in list(range(0, 70)) + [511, 512, 1023, 1024, 8191, 8192, full - 33, full - 2, full - 1, full]:
        for cs_ in sorted(set(x for x in (ca, ca - 1, ca - 2, ca - 3, ca - 4, ca - 40, 0, ca + 1, ca + 5, full) if 0 <= x <= full)):
            n[check(code, base, entry, unary(ca), unary(cs_), sele)] += 1
    # a life: starts with and without the "good start" of the firmware
    rnd = random.Random(1)
    a, s, sel, fails_in_row, starts = unary(0), unary(0), 0xFFFFFFFE, 0, 0
    while True:
        kind = check(code, base, entry, a, s, sel)
        if kind == "SELE":
            assert fails_in_row == MAX_FAILS, fails_in_row
            break
        starts += 1
        a = unary(count(a) + 1)
        if rnd.random() < 0.7:
            s = unary(count(a))             # the firmware got to its "good start" point
            fails_in_row = 0
        else:
            fails_in_row += 1
        assert starts < 5000
    print("life test: %d starts, then %d starts with no good start in sequence -> OTA1 selected" % (starts, MAX_FAILS))
    # SELE values that the fallback can see
    for sel in (0xFFFFFFFE, 0xFFFFFF80, 0x80000000, 0x00000000, 0xAAAAAAAA):
        check(code, base, entry, unary(10), unary(0), sel)
    # garbage in the arm sector (for example a bad erase): never a crash, always one of the two writes
    for t in range(1500):
        mode = t % 3
        mk = lambda: [rnd.getrandbits(32) if mode == 0 else
                      (rnd.getrandbits(32) | rnd.getrandbits(32)) if mode == 1 else
                      (rnd.getrandbits(32) & rnd.getrandbits(32) & rnd.getrandbits(32)) for _ in range(A_WORDS)]
        a, s = mk(), mk()
        if t % 7 == 0:
            k = rnd.randrange(A_WORDS + 1)
            a[:k] = [0] * k
        if t % 11 == 0:
            s = [0] * A_WORDS
        n[check(code, base, entry, a, s, rnd.getrandbits(32))] += 1
    print("all cases good: %d ended with a write to A (start counted), %d with a write to SELE (OTA1 selected)"
          % (n["A"], n["SELE"]))


if __name__ == "__main__":
    if sys.argv[1:] == ["test"]:
        test()
    elif sys.argv[1:] == ["show"]:
        c = assemble(0x10006330, 0x08100115)
        print("\n".join(disasm(c, 0x10006330)))
        print("%d bytes" % len(c))
    else:
        sys.exit(__doc__)
