#!/usr/bin/env python3
import os, struct, time
from aic_mem import AicUsb

LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

os.makedirs(LAB + "/dumps", exist_ok=True)
out_path = LAB + "/dumps/fw2_strings.bin"
start, size = 0x08037000, 0x6000
dev = AicUsb()
t0 = time.time()
try:
    with open(out_path, "wb") as f:
        for off in range(0, size, 4):
            _, v = dev.mem_read(start + off)
            f.write(struct.pack("<I", v))
            if (off + 4) % 0x2000 == 0 or (off + 4) == size:
                print(f"dumped 0x{off+4:x}/{size:x} ({time.time()-t0:.1f}s)", flush=True)
finally:
    dev.close()
