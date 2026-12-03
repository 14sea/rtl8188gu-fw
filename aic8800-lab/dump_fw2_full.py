#!/usr/bin/env python3
import os, struct, time
from aic_mem import AicUsb, DBG_MEM_READ_REQ, DBG_MEM_READ_CFM, USB_TYPE_CFG_CMD_RSP

LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

os.makedirs(LAB + "/dumps", exist_ok=True)
out_path = LAB + "/dumps/fw2_full.bin"
START = 0x08010000
SIZE  = 0x2F000  # 192512 bytes (0x08010000..0x0803EFFF)

def safe_mem_read(dev, addr):
    dev.send_cmd(DBG_MEM_READ_REQ, struct.pack("<I", addr), expect_cfm=False)
    for _ in range(32):
        rx = dev.bulk_in(2048, 1500)
        if not rx or len(rx) < 16 or (rx[2] & 0x7F) != USB_TYPE_CFG_CMD_RSP:
            continue
        rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
        pl = rx[16:16 + rx_plen]
        if rx_id == DBG_MEM_READ_CFM and len(pl) >= 8:
            r_addr, r_val = struct.unpack_from("<II", pl, 0)
            if r_addr == addr:
                return r_val
    raise RuntimeError(f"Timeout/mismatch reading 0x{addr:08x}")

dev = AicUsb(vid="368b", pid="88e5")
t0 = time.time()
try:
    use_block = False
    try:
        test = dev.mem_block_read(START, 64)
        if len(test) == 64:
            use_block = True
            print(f"mem_block_read supported! First 16B: {test[:16].hex()}")
    except Exception as e:
        print(f"mem_block_read fallback to word reads ({e})")

    with open(out_path, "wb") as f:
        if use_block:
            for off in range(0, SIZE, 1024):
                chunk_sz = min(1024, SIZE - off)
                data = dev.mem_block_read(START + off, chunk_sz)
                f.write(data)
                if (off + chunk_sz) % 0x8000 == 0 or (off + chunk_sz) == SIZE:
                    print(f"dumped 0x{off+chunk_sz:x}/0x{SIZE:x} ({time.time()-t0:.1f}s)", flush=True)
        else:
            for off in range(0, SIZE, 4):
                v = safe_mem_read(dev, START + off)
                f.write(struct.pack("<I", v))
                if (off + 4) % 0x4000 == 0 or (off + 4) == SIZE:
                    print(f"dumped 0x{off+4:x}/0x{SIZE:x} ({time.time()-t0:.1f}s)", flush=True)
finally:
    dev.close()

raw = open(out_path, "rb").read()
non_ff = sum(1 for b in raw if b != 0xFF)
non_00 = sum(1 for b in raw if b != 0x00)
print(f"Saved {out_path}: len={len(raw)} non_ff={non_ff} non_00={non_00}")
