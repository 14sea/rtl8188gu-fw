#!/usr/bin/env python3
import struct, ctypes as C
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
from aic_mem import AicUsb, BulkTransfer, USBDEVFS_BULK, DBG_START_APP_REQ, HOST_START_APP_FNCALL, USB_TYPE_CFG_CMD_RSP

def bulk_in_ep(dev, ep, size=2048, timeout_ms=400):
    buf = C.create_string_buffer(size)
    bt = BulkTransfer(ep, size, timeout_ms, C.cast(buf, C.c_void_p))
    r = C.CDLL(None, use_errno=True).ioctl(dev.fd, USBDEVFS_BULK, C.byref(bt))
    if r < 0:
        return None
    return buf.raw[:r]

ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
asm = """
    push {r4, lr}
    ldr r0, =0x00130200
    ldr r3, =0x00015c05
    blx r3
    pop {r4, pc}
"""
enc, _ = ks.asm(asm, 0x00130000)

dev = AicUsb()
try:
    # Build 516-byte packet at 0x00130400 (header: len=512, type=0x11, 0 + 512 bytes test pattern)
    pkt_data = struct.pack("<HBB", 512, 0x11, 0) + (b"AIC_DUMP_TEST_OK" * 32)
    dev.mem_block_write(0x00130400, pkt_data)
    # Build 16-byte descriptor at 0x00130200
    desc = struct.pack("<IIII", 0x00130400, 0x00000000, 0x80000204, 0x00000000)
    dev.mem_block_write(0x00130200, desc)
    dev.mem_block_write(0x00130000, bytes(enc))

    param = struct.pack("<II", 0x00130001, HOST_START_APP_FNCALL)
    usb_pkt = struct.pack("<HBB", (8+len(param)+4)&0x0FFF, USB_TYPE_CFG_CMD_RSP, 0) + struct.pack("<I", 0) + struct.pack("<HHHH", DBG_START_APP_REQ, 1, 100, len(param)) + param
    dev.bulk_out(usb_pkt, 1000)
    for ep in (0x82, 0x81):
        for i in range(4):
            rx = bulk_in_ep(dev, ep, 2048, 400)
            if rx is None:
                break
            print(f"EP 0x{ep:02x}[{i}] len={len(rx)} head={rx[:24].hex()}")
    # Check device still responsive
    _, v = dev.mem_read(0x40500000)
    print(f"alive check 0x40500000: 0x{v:08x}")
finally:
    dev.close()
