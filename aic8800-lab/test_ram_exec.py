#!/usr/bin/env python3
import struct
from aic_mem import AicUsb, DBG_START_APP_REQ, DBG_START_APP_CFM, HOST_START_APP_FNCALL

CODE_ADDR = 0x00130000
DATA_ADDR = 0x00130100
MAGIC = 0xCAFEBABE

# Thumb stub:
#   0x00130000: 4801   ldr r0, [pc, #4]   ; -> [0x00130008] = DATA_ADDR
#   0x00130002: 4902   ldr r1, [pc, #8]   ; -> [0x0013000C] = MAGIC
#   0x00130004: 6001   str r1, [r0, #0]
#   0x00130006: 4770   bx lr
#   0x00130008: DATA_ADDR
#   0x0013000C: MAGIC
stub = struct.pack("<HHHHII", 0x4801, 0x4902, 0x6001, 0x4770, DATA_ADDR, MAGIC)

dev = AicUsb()
try:
    print("1. Clear DATA_ADDR (0x%08x) to 0x00000000" % DATA_ADDR)
    dev.mem_write(DATA_ADDR, 0x00000000)
    _, val_before = dev.mem_read(DATA_ADDR)
    print("   Read back DATA_ADDR before exec: 0x%08x" % val_before)

    print("2. Write %d-byte Thumb stub to 0x%08x" % (len(stub), CODE_ADDR))
    dev.mem_block_write(CODE_ADDR, stub)

    # Verify stub bytes
    for off in range(0, len(stub), 4):
        a, v = dev.mem_read(CODE_ADDR + off)
        print("   stub[0x%08x] = 0x%08x" % (a, v))

    print("3. Call DBG_START_APP_REQ(0x%08x, HOST_START_APP_FNCALL=%d)" % (CODE_ADDR | 1, HOST_START_APP_FNCALL))
    rx_id, payload = dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", CODE_ADDR | 1, HOST_START_APP_FNCALL), expect_cfm=True)
    print("   Received CFM id=0x%04x payload=%s" % (rx_id, payload.hex()))

    print("4. Read DATA_ADDR after exec:")
    _, val_after = dev.mem_read(DATA_ADDR)
    print("   DATA_ADDR = 0x%08x (expected 0x%08x)" % (val_after, MAGIC))

    print("5. Confirm device still responds to read(0x40500000):")
    a, chip = dev.mem_read(0x40500000)
    print("   0x%08x: 0x%08x" % (a, chip))
finally:
    dev.close()
