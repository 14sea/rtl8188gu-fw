#!/usr/bin/env python3
import re, struct
from collections import Counter
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

import os
LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

PATH = LAB + "/dumps/fw2_full.bin"
BASE = 0x08010000
data = open(PATH, "rb").read()
print(f"Loaded {PATH}: {len(data)} bytes (0x{len(data):x})")

print("\n=== First 0x100 bytes (words) ===")
for off in range(0, 0x100, 16):
    w = struct.unpack_from("<4I", data, off)
    asc = "".join(chr(b) if 32 <= b < 127 else "." for b in data[off:off+16])
    print(f"0x{BASE+off:08x}: " + " ".join(f"{x:08x}" for x in w) + f"  |{asc}|")

print("\n=== Check FIMG or Vector Table ===")
sp, reset = struct.unpack_from("<II", data, 0)
print(f"At 0x08010000: word0=0x{sp:08x} word1=0x{reset:08x}")
for hdr_off in (0, 0x20, 0x40, 0x100, 0x200):
    if hdr_off + 32 <= len(data):
        w = struct.unpack_from("<8I", data, hdr_off)
        if data[hdr_off:hdr_off+4] == b"FIMG" or (0x00100000 <= w[0] <= 0x00200000 and (w[1] & 1)):
            print(f"  Candidate table @ +0x{hdr_off:x} (0x{BASE+hdr_off:08x}): " + " ".join(f"0x{x:08x}" for x in w[:6]))

# Find FIMG anywhere
for m in re.finditer(b"FIMG", data):
    off = m.start()
    vals = struct.unpack_from("<6I", data, off)
    print(f"  FIMG @ +0x{off:x} (0x{BASE+off:08x}): " + " ".join(f"0x{x:08x}" for x in vals))

# Vector table check: word0 in SRAM (0x0010xxxx..0x0020xxxx) and word1 in code range
md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
entry_addrs = []
if 0x00100000 <= sp <= 0x00220000 and (reset & 1):
    entry_addrs.append(("Reset@0x08010000", reset & ~1))
# Also check if 0x100 or 0x180 has vectors (after FIMG header)
for voff in (0x20, 0x40, 0x100, 0x180, 0x200):
    if voff + 8 <= len(data):
        s, r = struct.unpack_from("<II", data, voff)
        if 0x00100000 <= s <= 0x00220000 and (r & 1) and ((r & ~1) >= BASE and (r & ~1) < BASE + len(data) or r < 0x00200000):
            print(f"Vector table candidate @ +0x{voff:x}: SP=0x{s:08x} Reset=0x{r:08x}")
            entry_addrs.append((f"Reset@+0x{voff:x}", r & ~1))

for label, addr in entry_addrs[:2]:
    print(f"\n=== Disassembly of {label} (0x{addr:08x}) ===")
    if BASE <= addr < BASE + len(data):
        off = addr - BASE
        for insn in list(md.disasm(data[off:off+0x90], addr))[:45]:
            print(f"  0x{insn.address:08x}: {insn.mnemonic:8s} {insn.op_str}")
    else:
        print(f"  (Reset vector 0x{addr:08x} is NOT in Flash 0x08010000..0x{BASE+len(data):08x} -> linked for SRAM/ROM!)")

# Strings analysis
print("\n=== Strings Analysis ===")
strs = []
for m in re.finditer(rb"[\x20-\x7e]{5,}", data):
    strs.append((BASE + m.start(), m.group().decode()))
print(f"Total ASCII strings (>=5 chars): {len(strs)}")

keywords = ["aic", "rwnx", "lmac", "fmac", "calib", "rf", "ke_", "ipc", "usb", "freertos", "rtos", "cmsis", "lwip", "task", "phy", "agc", "txpwr", "202", "201", "mac", "ap", "sta", "scan", "bcn", "wifi", "bt", "error", "assert", "patch"]
matched = []
for a, s in strs:
    sl = s.lower()
    if any(k in sl for k in keywords) or len(s) >= 16:
        matched.append((a, s))

print(f"Interesting/long strings ({len(matched)}, showing up to 140):")
for a, s in matched[:140]:
    print(f"  0x{a:08x}: {s[:100]}")

# Address constants distribution (32-bit aligned words)
print("\n=== Address Constant Histogram (32-bit words) ===")
bins = Counter()
samples = {}
for off in range(0, len(data) - 4, 4):
    w, = struct.unpack_from("<I", data, off)
    hi = w >> 20
    if hi in (0x000, 0x001, 0x080, 0x200, 0x400, 0x401, 0x405, 0x406, 0xe00):
        b = w & 0xFFFF0000
        bins[b] += 1
        samples.setdefault(b, []).append(w)
for b, cnt in bins.most_common(25):
    uniq = sorted(set(samples[b]))[:5]
    print(f"  0x{b:08x}: {cnt:5d} hits  e.g. " + ", ".join(f"0x{x:08x}" for x in uniq))

# Non-0xFF end offset
nz = len(data)
while nz > 0 and data[nz - 1] == 0xFF:
    nz -= 1
print(f"\nNon-0xFF payload ends at offset 0x{nz:x} (0x{BASE+nz:08x}, {nz} bytes)")
