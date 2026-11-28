# Source of the stub in rtl_flash.py (STUB_CODE). Run with a Python that has keystone-engine and capstone: it prints the disassembly and the hex.
import keystone as ks, capstone as cs, struct, sys
BASE = 0x1003E000
# mailbox at 0x1003E100: +0 cmd (0 idle, 1 erase 4 KB sector, 2 program 256-byte page)  +4 done counter
#                        +8 flash offset  +0xC original SysTick handler  +0x10 tick counter (proves the hook runs)
# page buffer at 0x1003E200 (256 bytes)
src = """
    push {r4, r5, r6, lr}
    ldr r4, mbox
    ldr r1, [r4, #16]
    adds r1, #1
    str r1, [r4, #16]
    ldr r0, [r4]
    cmp r0, #0
    beq out
    cpsid i
    cmp r0, #1
    bne prog
    movs r0, #2
    ldr r1, [r4, #8]
    ldr r3, rom_erase
    blx r3
    b flush
prog:
    cmp r0, #2
    bne fin
    ldr r5, [r4, #8]
    ldr r6, buf
loop:
    mov r0, r5
    movs r1, #12
    mov r2, r6
    ldr r3, rom_tx12
    blx r3
    adds r5, #12
    adds r6, #12
    ldr r0, [r4, #8]
    adds r0, #252
    cmp r5, r0
    blo loop
    mov r0, r5
    movs r1, #4
    mov r2, r6
    ldr r3, rom_tx12
    blx r3
flush:
    ldr r3, rom_cache_flush
    blx r3
fin:
    movs r0, #0
    str r0, [r4]
    ldr r0, [r4, #4]
    adds r0, #1
    str r0, [r4, #4]
    cpsie i
out:
    ldr r0, [r4, #12]
    pop.w {r4, r5, r6, lr}
    bx r0
    .align 2
mbox: .word 0x1003E100
buf: .word 0x1003E200
rom_erase: .word 0x7755
rom_tx12: .word 0x7661
rom_cache_flush: .word 0x5831
"""
k = ks.Ks(ks.KS_ARCH_ARM, ks.KS_MODE_THUMB)
code = bytes(k.asm(src, BASE)[0])
code += bytes((-len(code)) % 4)
md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS); md.skipdata = True
lit_start = None
for i in md.disasm(code, BASE):
    extra = ''
    if i.mnemonic == 'ldr' and 'pc' in i.op_str:
        off = int(i.op_str.split('#')[1].rstrip(']'), 0)
        a = ((i.address + 4) & ~3) + off
        extra = '   -> [%#x] = %#x' % (a, struct.unpack_from('<I', code, a - BASE)[0])
    print('%08x  %-8s %s%s' % (i.address, i.mnemonic, i.op_str, extra))
print('size', len(code)); print(code.hex())
