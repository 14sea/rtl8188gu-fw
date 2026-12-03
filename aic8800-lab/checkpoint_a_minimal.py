#!/usr/bin/env python3
import json, struct
from aic_mem import AicUsb, HOST_START_APP_DUMMY

import os
LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

TABLES = json.load(open(LAB + "/tables_8800dc.json"))

MM_RESET_REQ            = 0x0000
MM_VERSION_REQ          = 0x0004
MM_SET_STACK_START_REQ  = 0x007b
MM_GET_FW_VERSION_REQ   = 0x0080

dev = AicUsb(vid="368b", pid="88e5")
try:
    # 1. aicwf_usb_config
    _, v = dev.mem_read(0x40200024)
    print(f"0x40200024 = 0x{v:08x}")
    if (v & 0xffff) == 0x119:
        dev.mem_write(0x40200028, 0x0021047e)
        dev.mem_write(0x40200024, 0x0000011d)
        print("Applied usbcfg_tbl")

    # 2. system_config_8800dc
    _, reg0 = dev.mem_read(0x40500000)
    chip_mcu_id = 1 if ((reg0 >> 25) & 1) == 0 else 0
    _, x = dev.mem_read(0x40500148)
    print(f"0x40500148 = 0x{x:08x}")
    if x & 1:
        _, pll = dev.mem_read(0x40505010)
        if (pll >> 29) != 3:
            pll = (pll | (1 << 29) | (1 << 30)) & ~(1 << 31)
            dev.mem_write(0x40505010, pll)
            print("Updated bbpll")
    for addr, val in TABLES["syscfg_tbl_8800dc"]:
        dev.mem_write(addr, val)
    for addr, mask, val in TABLES["syscfg_tbl_masked_8800dc"]:
        if addr == 0:
            break
        if addr == 0x70001000 and chip_mcu_id == 0:
            mask |= (1 << 8) | (1 << 15)
            val |= (1 << 8) | (1 << 15)
        dev.mem_mask_write(addr, mask, val)
    _, reg0_after = dev.mem_read(0x40500000)
    print(f"After syscfg: 0x40500000 = 0x{reg0_after:08x}")

    # 3. wdt_config
    dev.mem_mask_write(0x4010300c, 1, 1)
    print("wdt_config OK")

    # 4. HOST_START_APP_DUMMY
    try:
        rx_id, pl = dev.start_app(0x00150000, HOST_START_APP_DUMMY)
        print(f"start_app(DUMMY) CFM: id=0x{rx_id:04x} data={pl.hex()}")
    except TimeoutError as e:
        print(f"start_app(DUMMY) CFM timeout (expected if no CFM): {e}")

    # 5. MM_SET_STACK_START_REQ
    rx_id, pl = dev.send_cmd(MM_SET_STACK_START_REQ, struct.pack("<BBBB", 1, 0, 0, 0), timeout_ms=2000)
    print(f"MM_SET_STACK_START_CFM: id=0x{rx_id:04x} data={pl.hex()}")

    # 6. MM_GET_FW_VERSION_REQ
    rx_id, pl = dev.send_cmd(MM_GET_FW_VERSION_REQ, b"")
    fw_ver = pl.split(b"\x00", 1)[0].decode(errors="replace")
    print(f"MM_GET_FW_VERSION_CFM: id=0x{rx_id:04x} ver={fw_ver!r}")

    # 7. MM_RESET_REQ & MM_VERSION_REQ
    rx_id, _ = dev.send_cmd(MM_RESET_REQ, b"")
    print(f"MM_RESET_CFM: id=0x{rx_id:04x}")
    rx_id, pl = dev.send_cmd(MM_VERSION_REQ, b"")
    v_lmac, v_mac1, v_mac2, v_phy1, v_phy2, feat, max_sta, max_vif = struct.unpack_from("<IIIIIIHB", pl, 0)
    print(f"MM_VERSION_CFM: lmac=0x{v_lmac:08x} machw1=0x{v_mac1:08x} phy1=0x{v_phy1:08x} features=0x{feat:08x} max_sta={max_sta} max_vif={max_vif}")
finally:
    dev.close()
