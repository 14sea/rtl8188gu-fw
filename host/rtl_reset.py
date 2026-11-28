#!/usr/bin/env python3
"""
Restart the Cortex-M4 of an RTL8188GU (Ameba-Z) dongle in WiFi mode (0bda:b711) from the host: the same effect
as unplug + plug for the boot loader (it reads the OTA select word again). Writes RAM only, never flash.

  rtl_reset.py

How: a stub goes into the M4's SRAM (0x1003E000, as rtl_flash.py) and the SysTick entry of the RAM vector table
points to it. On the next tick the stub does what the SDK's sys_reset() does (mbed/targets/hal/rtl8711b/sys_api.c):
masks interrupts, sets the CPU clock to the default (clears bits 0x70 of 0x40000014), waits 100 ms (ROM DelayUs),
writes SYSRESETREQ to SCB->AIRCR.
  1003e000  cpsid i
  1003e002  ldr r0, =0x40000014 ; ldr r1, [r0] ; movs r2, #0x70 ; bics r1, r2 ; str r1, [r0]
  1003e00c  ldr r0, =100000 ; ldr r3, =0x3411 (DelayUs) ; blx r3
  1003e012  ldr r0, =0xE000ED0C ; ldr r1, =0x05FA0004 ; str r1, [r0]
  1003e018  b .
The dongle then leaves the USB bus; after the restart it is a new USB device (attach it again with usbipd).
"""
import struct
import sys

from rtl_mem import Dongle

STUB = 0x1003E000
VEC_SYSTICK = 0x10000000 + 15 * 4
EXPECTED_SYSTICK = 0x10005DFD
CODE = bytes.fromhex("72b6064801687022914301600448054b9847054805490160fee700bf"
                     "14000040a0860100113400000ced00e00400fa05")


def main():
    with Dongle() as d:
        vec = d.bus_read32(VEC_SYSTICK)
        if vec != EXPECTED_SYSTICK:
            sys.exit("SysTick vector is %#010x, expected %#010x: stop" % (vec, EXPECTED_SYSTICK))
        words = struct.unpack("<%dI" % (len(CODE) // 4), CODE)
        for i, w in enumerate(words):
            d.bus_write32(STUB + 4 * i, w)
        if any(d.bus_read32(STUB + 4 * i) != w for i, w in enumerate(words)):
            sys.exit("stub read-back does not match: stop (SysTick vector not changed)")
        try:
            d.bus_write32(VEC_SYSTICK, STUB | 1)
        except (OSError, TimeoutError) as e:      # the chip can restart before the write sequence is complete
            print("vector write: %s (expected when the restart is immediate)" % e)
        print("restart requested")


if __name__ == "__main__":
    main()
