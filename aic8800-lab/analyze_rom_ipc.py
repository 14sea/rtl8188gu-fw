#!/usr/bin/env python3
import os, re, struct, time
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
from aic_mem import AicUsb, DBG_MEM_READ_REQ, DBG_MEM_READ_CFM, USB_TYPE_CFG_CMD_RSP

md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)

def safe_read(dev, addr):
    dev.send_cmd(DBG_MEM_READ_REQ, struct.pack("<I", addr), expect_cfm=False)
    for _ in range(32):
        rx = dev.bulk_in(2048, 1000)
        if not rx or len(rx) < 16 or (rx[2] & 0x7F) != USB_TYPE_CFG_CMD_RSP:
            continue
        rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
        pl = rx[16:16 + rx_plen]
        if rx_id == DBG_MEM_READ_CFM and len(pl) >= 8:
            r_addr, r_val = struct.unpack_from("<II", pl, 0)
            if r_addr == addr:
                return r_val
    raise RuntimeError(f"Timeout reading 0x{addr:08x}")

def read_range(dev, start, size):
    out = bytearray()
    for off in range(0, size, 4):
        out.extend(struct.pack("<I", safe_read(dev, start + off)))
    return bytes(out)

# 1. Inspect fw2 Reset_Handler raw bytes & literal pool
print("=== [1] fw2_full.bin Reset_Handler raw (0x0801a2dc..0x0801a340) ===")
fw2 = open("/home/peong/wplace/aic8800-lab/dumps/fw2_full.bin", "rb").read()
for off in range(0xa2dc, 0xa340, 16):
    print(f"  0x{0x08010000+off:08x}: " + fw2[off:off+16].hex())
print("Disasm with skipdata=True:")
md.detail = False
# disassemble 2-byte aligned after checking why 0xa2e2 stopped
for off in (0xa2dc, 0xa2e2, 0xa2e6, 0xa2f0, 0xa300):
    insns = list(md.disasm(fw2[off:off+0x40], 0x08010000+off))
    if insns:
        print(f"  -- from 0x{0x08010000+off:08x} ({len(insns)} insns):")
        for i in insns[:12]:
            print(f"     0x{i.address:08x}: {i.bytes.hex():8s} {i.mnemonic:8s} {i.op_str}")

# 2. Inspect rom_15800_17000.bin
print("\n=== [2] dumps/rom_15800_17000.bin ===")
r15 = open("/home/peong/wplace/aic8800-lab/dumps/rom_15800_17000.bin", "rb").read()
for m in re.finditer(rb"[\x20-\x7e]{5,}", r15):
    print(f"  str @ 0x{0x00015800+m.start():08x}: {m.group().decode()}")

# 3. Live inspect ROM/SRAM on 368b:88e5
dev = AicUsb(vid="368b", pid="88e5")
try:
    print("\n=== [3] Live ROM Vector Table (0x00000000..0x00000100) ===")
    rom_vt = read_range(dev, 0x00000000, 0x100)
    open("/home/peong/wplace/aic8800-lab/dumps/rom_vt_0000.bin", "wb").write(rom_vt)
    for off in range(0, 0x100, 16):
        w = struct.unpack_from("<4I", rom_vt, off)
        print(f"  0x{off:08x}: " + " ".join(f"{x:08x}" for x in w))

    print("\n=== [4] ROM Config Table (0x00010100..0x00010200) ===")
    rom_cfg = read_range(dev, 0x00010100, 0x100)
    for off in range(0, 0x100, 16):
        w = struct.unpack_from("<4I", rom_cfg, off)
        print(f"  0x{0x00010100+off:08x}: " + " ".join(f"{x:08x}" for x in w))

    print("\n=== [5] Probe ROM & SRAM 64KB boundaries ===")
    for addr in [0x00000000, 0x00010000, 0x00020000, 0x00040000, 0x00060000, 0x00080000, 0x000A0000, 0x000B0000, 0x000C0000,
                 0x00100000, 0x00110000, 0x00120000, 0x00130000, 0x00140000, 0x00150000, 0x00160000, 0x00170000, 0x00180000, 0x00190000, 0x001A0000,
                 0x20000000, 0x20010000, 0x20020000, 0x20030000]:
        try:
            v = safe_read(dev, addr)
            v4 = safe_read(dev, addr + 4)
            print(f"  0x{addr:08x}: 0x{v:08x} 0x{v4:08x}")
        except Exception as e:
            print(f"  0x{addr:08x}: ERR {e}")

    print("\n=== [6] Dump SRAM 0x00100000..0x00100400 & 0x00110000..0x00111400 ===")
    sram10 = read_range(dev, 0x00100000, 0x400)
    open("/home/peong/wplace/aic8800-lab/dumps/sram_100000_100400.bin", "wb").write(sram10)
    for off in range(0, 0x100, 16):
        w = struct.unpack_from("<4I", sram10, off)
        print(f"  0x{0x00100000+off:08x}: " + " ".join(f"{x:08x}" for x in w))

    sram11 = read_range(dev, 0x00110000, 0x1400)
    open("/home/peong/wplace/aic8800-lab/dumps/sram_110000_111400.bin", "wb").write(sram11)
    print("  Saved sram_110000_111400.bin! Summary of non-zero pointers in 0x00110000..0x0011019c:")
    for off in range(0, 0x19c, 4):
        v, = struct.unpack_from("<I", sram11, off)
        if v != 0:
            print(f"    0x{0x00110000+off:08x}: 0x{v:08x}")

    rom_ptrs = []
    for off in range(0x400, 0x1000, 4):
        v, = struct.unpack_from("<I", sram11, off)
        if v != 0:
            rom_ptrs.append((0x00110000 + off, v))
    print(f"  ROM jump/func table entries in 0x00110400..0x00111000: {len(rom_ptrs)}")
    for a, v in rom_ptrs[:35]:
        print(f"    0x{a:08x} -> 0x{v:08x}")

    print("\n=== [7] Check 0x00150000 (RAM_LMAC_FW_ADDR) & 0x00180000 (ROM_FMAC_PATCH_ADDR) ===")
    for base in (0x00150000, 0x00180000):
        blk = read_range(dev, base, 0x40)
        for off in range(0, 0x40, 16):
            w = struct.unpack_from("<4I", blk, off)
            print(f"  0x{base+off:08x}: " + " ".join(f"{x:08x}" for x in w))
finally:
    dev.close()
