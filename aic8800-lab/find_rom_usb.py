#!/usr/bin/env python3
import struct
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
from aic_mem import AicUsb, DBG_START_APP_REQ, HOST_START_APP_FNCALL

ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)

asm = """
    push {r4, r5, r6, r7, lr}
    ldr r0, =0x00010000
    ldr r1, =0x00018000
    ldr r2, =0x00130100
    movs r3, #0
    str r3, [r2]
    ldr r4, =0x40241000
    movw r5, #0x0401
loop:
    ldr r6, [r0]
    cmp r6, r4
    beq hit
    uxth r7, r6
    cmp r7, r5
    beq hit
    lsrs r7, r6, #16
    cmp r7, r5
    beq hit
    b next
hit:
    cmp r3, #30
    bge next
    adds r3, r3, #1
    str r3, [r2]
    lsls r6, r3, #2
    str r0, [r2, r6]
next:
    adds r0, r0, #4
    cmp r0, r1
    blo loop
    pop {r4, r5, r6, r7, pc}
"""
encoding, _ = ks.asm(asm, 0x00130000)
stub = bytes(encoding)

dev = AicUsb()
try:
    for probe in (0x00010000, 0x00014000, 0x00016000, 0x00017ffc, 0x00018000):
        _, v = dev.mem_read(probe)
        print(f"probe 0x{probe:08x}: 0x{v:08x}")

    dev.mem_block_write(0x00130000, stub)
    rx_id, payload = dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", 0x00130001, HOST_START_APP_FNCALL))
    print(f"FNCALL CFM: id=0x{rx_id:04x} payload={payload.hex()}")
    _, cnt = dev.mem_read(0x00130100)
    print(f"Matches found: {cnt}")
    for i in range(1, min(cnt, 30) + 1):
        _, hit_addr = dev.mem_read(0x00130100 + i * 4)
        _, w = dev.mem_read(hit_addr)
        print(f"  hit[{i}] @ 0x{hit_addr:08x}: 0x{w:08x}")
finally:
    dev.close()
