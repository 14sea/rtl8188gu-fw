#!/usr/bin/env python3
import struct
from aic_mem import AicUsb

dev = AicUsb()
try:
    print("=== Scanning 4KB boundaries 0x08000000 .. 0x08060000 ===")
    for addr in range(0x08000000, 0x08060000, 0x1000):
        _, w0 = dev.mem_read(addr)
        _, w_sig = dev.mem_read(addr + 0x1fc)
        tag = ""
        if w0 == 0xffffffff:
            tag += " [ERASED]"
        if (w_sig >> 16) == 0xaa55:
            tag += " [MBR/VBR 55AA!]"
        if w0 != 0xffffffff or tag:
            print(f"0x{addr:08x}: +0=0x{w0:08x}  +0x1fc=0x{w_sig:08x}{tag}")
    print("=== Checking tail 0x083d0000 .. 0x08400000 (step 4KB) ===")
    for addr in range(0x083d0000, 0x08400000, 0x1000):
        _, w0 = dev.mem_read(addr)
        if w0 != 0xffffffff and w0 != 0x00000000:
            print(f"0x{addr:08x}: +0=0x{w0:08x}")
        elif addr in (0x083d0000, 0x083e0000, 0x083f0000, 0x083ff000):
            print(f"0x{addr:08x}: +0=0x{w0:08x}")
finally:
    dev.close()
