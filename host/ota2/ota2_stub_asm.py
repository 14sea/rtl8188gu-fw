# Source of the one-shot OTA2 entry stub (run with a Python that has keystone-engine and capstone).
# It runs first when the boot loader starts the OTA2 copy: it reads the OTAx SELE word (flash 0x5004, XIP 0x08005004)
# and clears its lowest 1 bit (x & (x - 1)). OTA2 was selected, so that bit had an odd index; now the lowest 1 has an even
# index and the next power-on boots OTA1 again. Then it jumps to the original entry of the vendor program.
import keystone as ks, capstone as cs, struct, sys
BASE = 0x1000B880          # end of the vendor RAM image (0x10005000 + 0x6880)
ENTRY = 0x10007859         # original entry
src = """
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
""" % ENTRY
code = bytes(ks.Ks(ks.KS_ARCH_ARM, ks.KS_MODE_THUMB).asm(src, BASE)[0])
code += bytes((-len(code)) % 4)
md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS); md.skipdata = True
for i in md.disasm(code[:code.index(struct.pack('<I', 0x08005004))], BASE):
    extra = ''
    if i.mnemonic == 'ldr' and 'pc' in i.op_str:
        a = ((i.address + 4) & ~3) + int(i.op_str.split('#')[1].rstrip(']'), 0)
        extra = '   -> [%#x] = %#x' % (a, struct.unpack_from('<I', code, a - BASE)[0])
    print('%08x  %-8s %s%s' % (i.address, i.mnemonic, i.op_str, extra), file=sys.stderr)
print(code.hex())
