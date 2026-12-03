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
for msg_type in (0x11, 0x00):
    asm = f"""
        push {{r4, lr}}
        movs r0, #0x{msg_type:02x}
        ldr r1, =0x08000000
        movs r2, #112
        ldr r3, =0x00015d45
        blx r3
        ldr r1, =0x00130100
        str r0, [r1]
        pop {{r4, pc}}
    """
    enc, _ = ks.asm(asm, 0x00130000)
    dev = AicUsb()
    try:
        dev.mem_block_write(0x00130000, bytes(enc))
        param = struct.pack("<II", 0x00130001, HOST_START_APP_FNCALL)
        pkt = struct.pack("<HBB", (8+len(param)+4)&0x0FFF, USB_TYPE_CFG_CMD_RSP, 0) + struct.pack("<I", 0) + struct.pack("<HHHH", DBG_START_APP_REQ, 1, 100, len(param)) + param
        dev.bulk_out(pkt, 1000)
        print(f"=== type=0x{msg_type:02x} len=112 ===")
        for ep in (0x82, 0x81):
            for _ in range(3):
                rx = bulk_in_ep(dev, ep, 2048, 300)
                if rx is None:
                    break
                print(f"  EP 0x{ep:02x} len={len(rx)} head={rx[:20].hex()}")
        _, ret = dev.mem_read(0x00130100)
        print(f"  ret=0x{ret:08x}")
    finally:
        dev.close()
