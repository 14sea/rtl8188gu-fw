#!/usr/bin/env python3
import struct
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
from aic_mem import AicUsb, DBG_START_APP_REQ, HOST_START_APP_FNCALL, USB_TYPE_CFG_CMD_RSP

ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
asm = """
    push {r4, lr}
    movs r0, #0x00
    ldr r1, =0x08000000
    mov.w r2, #512
    ldr r3, =0x00015d45
    blx r3
    ldr r1, =0x00130100
    str r0, [r1]
    pop {r4, pc}
"""
enc, _ = ks.asm(asm, 0x00130000)
stub = bytes(enc)

dev = AicUsb()
try:
    dev.mem_block_write(0x00130000, stub)
    # Send DBG_START_APP_REQ without send_cmd loop so we can print ALL RX packets on EP2
    param = struct.pack("<II", 0x00130001, HOST_START_APP_FNCALL)
    lmac_len = 8 + len(param)
    pkt = struct.pack("<HBB", (lmac_len + 4) & 0x0FFF, USB_TYPE_CFG_CMD_RSP, 0) + struct.pack("<I", 0) + struct.pack("<HHHH", DBG_START_APP_REQ, 1, 100, len(param)) + param
    dev.bulk_out(pkt, 1000)
    for idx in range(3):
        try:
            rx = dev.bulk_in(2048, 1000)
            print(f"RX[{idx}] len={len(rx)} hdr={rx[:8].hex()} tail={rx[-8:].hex()}")
        except Exception as e:
            print(f"RX[{idx}] stopped: {e}")
            break
    _, ret = dev.mem_read(0x00130100)
    print(f"0x00015d45 returned: 0x{ret:08x}")
finally:
    dev.close()
