#!/usr/bin/env python3
"""Read the "hb" task state (mk_ota2_hb.py) from the dongle in WiFi mode: magic, task-create result, counter twice."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rtl_mem import Dongle   # noqa: E402

COUNTER, STATUS, MAGIC = 0x1003E7F0, 0x1003E7F4, 0x1003E7F8
CM4_SUSPEND_REG, CM4_SUSPEND_BIT = 0x40000138, 1 << 5

with Dongle() as d:
    susp = d.bus_read32(CM4_SUSPEND_REG)
    if susp & CM4_SUSPEND_BIT:                       # detaching the driver allows CM4 suspend; the task would stop
        d.bus_write32(CM4_SUSPEND_REG, susp & ~CM4_SUSPEND_BIT)
    magic = d.bus_read32(MAGIC)
    print("magic %#010x (%s), create result %d, SELE %#010x"
          % (magic, magic.to_bytes(4, "little"), d.bus_read32(STATUS), d.bus_read32(0x08005004)))
    c1 = d.bus_read32(COUNTER)
    time.sleep(3)
    c2 = d.bus_read32(COUNTER)
    print("counter %d -> %d in 3 s" % (c1, c2))
    if susp & CM4_SUSPEND_BIT:
        d.bus_write32(CM4_SUSPEND_REG, susp)
