#!/usr/bin/env python3
"""
Write the SPI flash of an RTL8188GU (Ameba-Z) dongle in WiFi mode (0bda:b711), in software, over USB.

  rtl_flash.py write OFFSET FILE [--allow-header] [--allow-sysdata] [--allow-scratch] [--allow-config] [--allow-arm] [--force]
      OFFSET: flash offset, multiple of 4096. FILE: data, its length a multiple of 4096.
      Refuses anything below 0x10000 (boot loader and main program). The sector at 0x10000 (CD image length word)
      needs --allow-header. The one sector at 0x5000 (boot loader system data: OTA2 address, OTA select, GPIO)
      can be written with --allow-sysdata (exactly 4096 bytes at 0x5000); the free sector 0x6000 (test results of
      the SDK programs) with --allow-scratch; the free sector 0x7000 (WiFi configuration of the SDK network
      bridge firmware) with --allow-config; the free sector 0x3000 (start counters of the resident stub,
      ota2/stub_resident.py) with --allow-arm. Sectors that already hold the data are
      skipped, unless --force (erase and write anyway).

How: the Cortex-M4 in the chip runs its code from the flash (XIP), so the host must not drive the flash controller.
Instead a small stub goes into the M4's SRAM (bottom of its interrupt stack, 0x1003E000) and the SysTick entry of the
RAM vector table points to it while this tool runs. Every tick the stub looks at a mailbox; for a command it masks
interrupts and calls the chip's own ROM functions (SDK rtl8711b, export-rom_symbol_v01):
  FLASH_Erase(EraseSector, offset) @0x7755, FLASH_TxData12B(offset, len, data) @0x7661, Cache_Flush() @0x5831
the same sequence as the SDK's flash_api.c. Then it jumps to the original SysTick handler.
Each sector: erase, check it reads 0xFF, program its pages (256 bytes, 12-byte packets), check it reads back equal.
Vector table, borrowed RAM and register 0x40000138 are put back at the end, also on errors.
Make a full backup first (rtl_mem.py dump 0x08000000 0x200000 FILE).
"""
import struct
import sys
import time

from rtl_mem import Dongle

XIP = 0x08000000
STUB = 0x1003E000
MBOX = 0x1003E100          # +0 cmd  +4 done counter  +8 flash offset  +0xC original handler  +0x10 tick counter
BUF = 0x1003E200           # one 256-byte page
CMD_ERASE, CMD_PROGRAM = 1, 2
VEC_SYSTICK = 0x10000000 + 15 * 4
EXPECTED_SYSTICK = 0x10005DFD
CM4_SUSPEND_REG, CM4_SUSPEND_BIT = 0x40000138, 1 << 5
FLASH_SIZE = 0x200000
# stub source and disassembly: see rtl_flash_stub_asm.py (assembled with keystone, checked with capstone)
STUB_CODE = bytes.fromhex(
    "70b5174c2169013121612068002823d072b6012804d10220a168134b984713e0022813d1a5680f4e28460c2132460f4b98470c350c36"
    "a068fc308542f4d3284604213246094b9847094b98470020206060680130606062b6e068bde87040004700e1031000e20310557700006176000031580000")


def words(b):
    return struct.unpack("<%dI" % (len(b) // 4), b)


class Hook:
    def __init__(self, d):
        self.d = d

    def __enter__(self):
        d = self.d
        self.vec = d.bus_read32(VEC_SYSTICK)
        if self.vec != EXPECTED_SYSTICK:
            raise SystemExit("SysTick vector is %#010x, expected %#010x: stop" % (self.vec, EXPECTED_SYSTICK))
        self.saved = [d.bus_read32(STUB + i) for i in range(0, 0x300, 4)]
        self.susp = d.bus_read32(CM4_SUSPEND_REG)
        if self.susp & CM4_SUSPEND_BIT:
            d.bus_write32(CM4_SUSPEND_REG, self.susp & ~CM4_SUSPEND_BIT)
        for i, w in enumerate(words(STUB_CODE)):
            d.bus_write32(STUB + 4 * i, w)
        for off, val in ((0, 0), (4, 0), (8, 0), (0xC, self.vec), (0x10, 0)):
            d.bus_write32(MBOX + off, val)
        back = b"".join(struct.pack("<I", d.bus_read32(STUB + i)) for i in range(0, len(STUB_CODE), 4))
        if back != STUB_CODE or d.bus_read32(MBOX + 0xC) != self.vec:
            self._restore()
            raise SystemExit("stub read-back does not match: stop")
        d.bus_write32(VEC_SYSTICK, STUB | 1)
        t = d.bus_read32(MBOX + 0x10)
        time.sleep(0.3)
        if d.bus_read32(MBOX + 0x10) == t:
            self._restore()
            raise SystemExit("the stub does not run (tick counter does not move): stop")
        return self

    def run(self, cmd, offset, timeout=5.0):
        d = self.d
        done = d.bus_read32(MBOX + 4)
        d.bus_write32(MBOX + 8, offset)
        d.bus_write32(MBOX + 0, cmd)                 # last: the stub acts on the next tick
        t0 = time.time()
        while d.bus_read32(MBOX + 4) == done:
            if time.time() - t0 > timeout:
                raise TimeoutError("command %d at %#x did not finish in %.0f s" % (cmd, offset, timeout))
            time.sleep(0.01)
        return time.time() - t0

    def _restore(self):
        d = self.d
        d.bus_write32(VEC_SYSTICK, self.vec)
        time.sleep(0.01)                             # a stub run that already started finishes in < 1 ms
        for i, w in enumerate(self.saved):
            d.bus_write32(STUB + 4 * i, w)
        if self.susp & CM4_SUSPEND_BIT:
            d.bus_write32(CM4_SUSPEND_REG, self.susp)

    def __exit__(self, *exc):
        if self.d.bus_read32(MBOX) != 0:
            print("warning: a command was still pending when the hook was removed")
        self._restore()
        print("hook removed: SysTick vector %#010x, RAM and 0x40000138 put back" % self.d.bus_read32(VEC_SYSTICK))


def read_flash(d, off, n):
    return b"".join(struct.pack("<I", d.bus_read32(XIP + off + i)) for i in range(0, n, 4))


def write(offset, data, allow_header, force=False, allow_sysdata=False, allow_scratch=False, allow_config=False,
          allow_arm=False):
    if offset % 4096 or len(data) % 4096 or not data:
        raise SystemExit("offset and length must be multiples of 4096")
    sysdata = (allow_sysdata and offset == 0x5000 and len(data) == 4096) or \
              (allow_scratch and offset == 0x6000 and len(data) == 4096) or \
              (allow_config and offset == 0x7000 and len(data) == 4096) or \
              (allow_arm and offset == 0x3000 and len(data) == 4096)
    if not sysdata and (offset < 0x10000 or (offset < 0x11000 and not allow_header)):
        raise SystemExit("refusing to write below 0x11000 (0x10000 needs --allow-header; 0x5000 needs --allow-sysdata; nothing else)")
    if offset + len(data) > FLASH_SIZE:
        raise SystemExit("past the end of the 2 MB flash")
    with Dongle() as d, Hook(d) as h:
        for s in range(0, len(data), 4096):
            off, new = offset + s, data[s:s + 4096]
            if not force and read_flash(d, off, 4096) == new:
                print("sector %#07x: already equal, skipped" % off)
                continue
            t = h.run(CMD_ERASE, off)
            if read_flash(d, off, 4096) != b"\xff" * 4096:
                raise SystemExit("sector %#07x: not 0xFF after erase: stop" % off)
            print("sector %#07x: erased in %.2f s, reads 0xFF" % (off, t), end="", flush=True)
            pages = 0
            for p in range(0, 4096, 256):
                page = new[p:p + 256]
                if page == b"\xff" * 256:
                    continue
                for i, w in enumerate(words(page)):
                    d.bus_write32(BUF + 4 * i, w)
                h.run(CMD_PROGRAM, off + p)
                pages += 1
            if read_flash(d, off, 4096) != new:
                raise SystemExit("\nsector %#07x: read-back after programming differs: stop" % off)
            print("; %d pages programmed, read-back equal" % pages)


def main(argv):
    if len(argv) >= 3 and argv[0] == "write":
        write(int(argv[1], 0), open(argv[2], "rb").read(), "--allow-header" in argv[3:], "--force" in argv[3:],
              "--allow-sysdata" in argv[3:], "--allow-scratch" in argv[3:], "--allow-config" in argv[3:],
              "--allow-arm" in argv[3:])
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
