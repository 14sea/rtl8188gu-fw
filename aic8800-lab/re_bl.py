#!/usr/bin/env python3
import os, struct
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

BASE = 0x08000000
data = open(LAB + "/dumps/bootloader.bin", "rb").read()
md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)

def disasm(off, length):
    for insn in md.disasm(data[off:off+length], BASE + off):
        print(f"  0x{insn.address:08x}: {insn.mnemonic:8s} {insn.op_str}")

print("=== Header / Vectors / FIMG (0x000..0x240) ===")
for off in range(0, 0x190, 16):
    w = struct.unpack_from("<4I", data, off)
    print(f"0x{BASE+off:08x}: " + " ".join(f"{x:08x}" for x in w))

print("\n=== Reset_Handler (0x08000174) ===")
disasm(0x174, 0x80)

targets = {
    "bootaddr_str": 0x08009d4c,
    "stop_uint_str": 0x08009d30,
    "disable_ep_str": 0x08009d40,
    "bootaddr_done_str": 0x08009d58,
    "trap_done_str": 0x08009d10,
    "fw2_0x08010000": 0x08010000,
    "disk_0x08040000": 0x08040000,
}

print("\n=== Literal pool matches ===")
for off in range(0, len(data) - 4, 4):
    val, = struct.unpack_from("<I", data, off)
    for name, t in targets.items():
        if val == t or (name.startswith("fw2") and (val & 0xFFFF0000) == 0x08010000):
            print(f"  pool @ 0x{BASE+off:08x}: 0x{val:08x} ({name})")
            # Find ldr rx, [pc, #imm] referencing this pool
            for ioff in range(max(0, off - 1024), off, 2):
                hw, = struct.unpack_from("<H", data, ioff)
                # Thumb LDR Rt, [PC, #imm8*4]: 01001 rrr imm8
                if (hw & 0xF800) == 0x4800:
                    pc_aligned = ((BASE + ioff + 4) & ~3)
                    ea = pc_aligned + (hw & 0xFF) * 4
                    if ea == BASE + off:
                        print(f"    -> referenced at 0x{BASE+ioff:08x}, disasm around:")
                        start = max(0, ioff - 0x40) & ~1
                        disasm(start, 0x100)
