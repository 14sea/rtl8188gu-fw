#!/usr/bin/env python3
"""
Step 1 of the flash-write plan: check that the dongle's Cortex-M4 runs code we put in its SRAM. Writes RAM only, never flash.

How: put a 16-byte stub at STUB (bottom of the M4 interrupt stack, unused), make the SysTick entry of the RAM vector table
(0x10000000 + 15*4) point to it for a few seconds, count how often it runs, then put everything back.
The stub:  counter += 1; jump to the original SysTick handler (so the RTOS tick is not lost).
  1003e000  ldr r0, [pc, #8]    ; r0 = &counter
  1003e002  ldr r1, [r0]
  1003e004  adds r1, #1
  1003e006  str r1, [r0]
  1003e008  ldr r0, [r0, #4]    ; r0 = original handler (stored next to the counter)
  1003e00a  bx r0
  1003e00c  .word 0x1003e100
If the M4 does not use this vector table, the counter stays 0 and nothing else happens.
If something goes wrong the M4 can crash: unplug and replug the dongle. Flash is not touched.
Run without the kernel driver using the dongle (the tool detaches it).
"""
import struct
import sys
import time

from rtl_mem import Dongle

STUB = 0x1003E000
COUNTER = STUB + 0x100
ORIG = COUNTER + 4
VEC_SYSTICK = 0x10000000 + 15 * 4
EXPECTED_SYSTICK = 0x10005DFD            # value read on 2026-11-27; refuse to run if it is different
CM4_SUSPEND_REG, CM4_SUSPEND_BIT = 0x40000138, 1 << 5   # rtl8710bu_power_on clears it ("prevent CM4 suspend")
BLOB = bytes.fromhex("02480168013101604068004700e10310")


def main():
    with Dongle() as d:
        vec = d.bus_read32(VEC_SYSTICK)
        if vec != EXPECTED_SYSTICK:
            sys.exit("SysTick vector is %#010x, expected %#010x: stop" % (vec, EXPECTED_SYSTICK))
        saved = [d.bus_read32(STUB + i) for i in range(0, 0x108, 4)]   # to put the RAM back afterwards
        susp = d.bus_read32(CM4_SUSPEND_REG)
        print("SysTick vector %#010x; 0x40000138 = %#010x (CM4 suspend %s)" % (vec, susp, "allowed" if susp & CM4_SUSPEND_BIT else "prevented"))
        if susp & CM4_SUSPEND_BIT:
            d.bus_write32(CM4_SUSPEND_REG, susp & ~CM4_SUSPEND_BIT)
            print("cleared CM4 suspend bit (as the driver does at power on)")
        try:
            for i in range(0, len(BLOB), 4):
                d.bus_write32(STUB + i, struct.unpack_from("<I", BLOB, i)[0])
            d.bus_write32(COUNTER, 0)
            d.bus_write32(ORIG, vec)
            back = b"".join(struct.pack("<I", d.bus_read32(STUB + i)) for i in range(0, len(BLOB), 4))
            if back != BLOB or d.bus_read32(ORIG) != vec:
                raise RuntimeError("read-back of the stub does not match")
            d.bus_write32(VEC_SYSTICK, STUB | 1)
            t0 = time.time()
            for _ in range(5):
                time.sleep(1)
                print("  t=%.1f s  counter=%d" % (time.time() - t0, d.bus_read32(COUNTER)))
        finally:
            d.bus_write32(VEC_SYSTICK, vec)
            print("SysTick vector restored: %#010x" % d.bus_read32(VEC_SYSTICK))
        c1 = d.bus_read32(COUNTER)
        time.sleep(1)
        c2 = d.bus_read32(COUNTER)
        print("after restore: counter %d -> %d (%s)" % (c1, c2, "stopped" if c1 == c2 else "STILL CHANGING"))
        for i, w in enumerate(saved):
            d.bus_write32(STUB + 4 * i, w)
        if susp & CM4_SUSPEND_BIT:
            d.bus_write32(CM4_SUSPEND_REG, susp)
        print("RAM and 0x40000138 put back")


if __name__ == "__main__":
    main()
