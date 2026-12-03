#!/usr/bin/env python3
import os, struct, time
from aic_mem import AicUsb, DBG_MEM_READ_REQ, DBG_MEM_READ_CFM, USB_TYPE_CFG_CMD_RSP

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

os.makedirs("/home/peong/wplace/aic8800-lab/dumps", exist_ok=True)
dev = AicUsb(vid="2604", pid="0013")
t0 = time.time()
try:
    v_test = safe_read(dev, 0x00010000)
    print(f"2604:0013 probe 0x00010000 -> 0x{v_test:08x}")

    targets = [
        (0x00010000, 0x0100, "/home/peong/wplace/aic8800-lab/dumps/rom_vt_10000.bin"),
        (0x00100000, 0x0400, "/home/peong/wplace/aic8800-lab/dumps/sram_100000_100400.bin"),
        (0x00110000, 0x1400, "/home/peong/wplace/aic8800-lab/dumps/sram_110000_111400.bin"),
        (0x00150000, 0x0040, "/home/peong/wplace/aic8800-lab/dumps/sram_150000_40.bin"),
        (0x00180000, 0x0040, "/home/peong/wplace/aic8800-lab/dumps/sram_180000_40.bin"),
    ]
    for base, sz, path in targets:
        data = read_range(dev, base, sz)
        open(path, "wb").write(data)
        print(f"Saved {path} ({len(data)} B) at {time.time()-t0:.1f}s")
finally:
    dev.close()
