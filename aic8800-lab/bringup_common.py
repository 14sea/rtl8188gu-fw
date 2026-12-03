#!/usr/bin/env python3
import json, struct
from aic_mem import AicUsb, HOST_START_APP_DUMMY, USB_TYPE_CFG_CMD_RSP

import os
LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

TABLES = json.load(open(LAB + "/tables_8800dc.json"))

MM_RESET_REQ            = 0x0000
MM_RESET_CFM            = 0x0001
MM_START_REQ            = 0x0002
MM_START_CFM            = 0x0003
MM_VERSION_REQ          = 0x0004
MM_VERSION_CFM          = 0x0005
MM_ADD_IF_REQ           = 0x0006
MM_ADD_IF_CFM           = 0x0007
MM_SET_VIF_STATE_REQ    = 0x001e
MM_SET_VIF_STATE_CFM    = 0x001f
MM_SET_RF_CONFIG_REQ    = 0x0067
MM_SET_RF_CONFIG_CFM    = 0x0068
MM_SET_RF_CALIB_REQ     = 0x0069
MM_SET_RF_CALIB_CFM     = 0x006a
MM_SET_STACK_START_REQ  = 0x007b
MM_SET_STACK_START_CFM  = 0x007c
MM_GET_FW_VERSION_REQ   = 0x0080
MM_GET_FW_VERSION_CFM   = 0x0081
ME_CONFIG_REQ           = 0x1400
ME_CONFIG_CFM           = 0x1401
ME_CHAN_CONFIG_REQ      = 0x1402
ME_CHAN_CONFIG_CFM      = 0x1403
APM_START_REQ           = 0x1c00
APM_START_CFM           = 0x1c01
APM_SET_BEACON_IE_REQ   = 0x1c08
APM_SET_BEACON_IE_CFM   = 0x1c09

def send_expect(dev, req_id, expected_cfm, param, name, timeout_ms=3000):
    dev.send_cmd(req_id, param, expect_cfm=False, timeout_ms=timeout_ms)
    for _ in range(32):
        rx = dev.bulk_in(2048, timeout_ms)
        if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
            rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
            pl = rx[16:16+rx_plen]
            if rx_id == expected_cfm:
                print(f"{name}: rx_id=0x{rx_id:04x} len={len(pl)} data={pl[:16].hex()}")
                return pl
            else:
                print(f"  [async ind] id=0x{rx_id:04x} len={rx_plen} data={pl[:16].hex()}")
    raise RuntimeError(f"{name} did not receive expected CFM 0x{expected_cfm:04x}")

def upload_phy_tables(dev):
    _, wifisetting_addr = dev.mem_read(0x10164)
    _, ldpc_addr = dev.mem_read(0x1016c)
    _, agc_addr = dev.mem_read(0x10170)
    _, txgain_addr = dev.mem_read(0x10174)
    _, misc_addr = dev.mem_read(0x10178)
    print(f"PHY RAM addrs: wifi=0x{wifisetting_addr:08x} ldpc=0x{ldpc_addr:08x} agc=0x{agc_addr:08x} txgain=0x{txgain_addr:08x} misc=0x{misc_addr:08x}")

    for off, val in TABLES["patch_tbl_wifisetting"]:
        dev.mem_write(wifisetting_addr + off, val)

    ldpc_bytes = struct.pack("<" + "I"*len(TABLES["ldpc_cfg_ram"]), *TABLES["ldpc_cfg_ram"])
    for off in range(0, len(ldpc_bytes), 512):
        dev.mem_block_write(ldpc_addr + off, ldpc_bytes[off:off+512])

    agc_bytes = struct.pack("<" + "I"*len(TABLES["agc_cfg_ram"]), *TABLES["agc_cfg_ram"])
    for off in range(0, len(agc_bytes), 512):
        dev.mem_block_write(agc_addr + off, agc_bytes[off:off+512])

    txg_bytes = struct.pack("<" + "I"*len(TABLES["txgain_map"]), *TABLES["txgain_map"])
    dev.mem_block_write(txgain_addr, txg_bytes)

    for i in range(3):
        dev.mem_write(misc_addr + i * 4, 0)
    print("Uploaded PHY RAM tables (wifisetting, ldpc, agc, txgain, misc_ram)")

def init_8800dc_full(dev, start_app_if_needed=True, upload_phy=True):
    if start_app_if_needed:
        _, v = dev.mem_read(0x40200024)
        if (v & 0xffff) == 0x119:
            dev.mem_write(0x40200028, 0x0021047e)
            dev.mem_write(0x40200024, 0x0000011d)
        _, reg0 = dev.mem_read(0x40500000)
        chip_mcu_id = 1 if ((reg0 >> 25) & 1) == 0 else 0
        _, x = dev.mem_read(0x40500148)
        if x & 1:
            _, pll = dev.mem_read(0x40505010)
            if (pll >> 29) != 3:
                pll = (pll | (1 << 29) | (1 << 30)) & ~(1 << 31)
                dev.mem_write(0x40505010, pll)
        for addr, val in TABLES["syscfg_tbl_8800dc"]:
            dev.mem_write(addr, val)
        for addr, mask, val in TABLES["syscfg_tbl_masked_8800dc"]:
            if addr == 0:
                break
            if addr == 0x70001000 and chip_mcu_id == 0:
                mask |= (1 << 8) | (1 << 15)
                val |= (1 << 8) | (1 << 15)
            dev.mem_mask_write(addr, mask, val)
        if upload_phy:
            upload_phy_tables(dev)
        dev.mem_mask_write(0x4010300c, 1, 1)
        dev.start_app(0x00150000, HOST_START_APP_DUMMY)
        send_expect(dev, MM_SET_STACK_START_REQ, MM_SET_STACK_START_CFM, struct.pack("<BBBB", 1, 0, 0, 0), "MM_SET_STACK_START")
    else:
        if upload_phy:
            upload_phy_tables(dev)

    tx0 = struct.pack("<" + "I"*len(TABLES["wifi_txgain_table_24g_8800dcdw"]), *TABLES["wifi_txgain_table_24g_8800dcdw"])
    tx1 = struct.pack("<" + "I"*len(TABLES["wifi_txgain_table_24g_1_8800dcdw"]), *TABLES["wifi_txgain_table_24g_1_8800dcdw"])
    rx0 = struct.pack("<" + "I"*len(TABLES["wifi_rxgain_table_24g_20m_8800dcdw"]), *TABLES["wifi_rxgain_table_24g_20m_8800dcdw"])
    rx1 = struct.pack("<" + "I"*len(TABLES["wifi_rxgain_table_24g_40m_8800dcdw"]), *TABLES["wifi_rxgain_table_24g_40m_8800dcdw"])
    for ofst, sel, tbl in [(0, 1, tx0), (16, 1, tx1), (0, 0, rx0), (32, 0, rx1)]:
        pkt = struct.pack("<BBBB", sel, ofst, 16, 0) + tbl.ljust(256, b"\x00")
        send_expect(dev, MM_SET_RF_CONFIG_REQ, MM_SET_RF_CONFIG_CFM, pkt, f"MM_SET_RF_CONFIG(sel={sel},ofst={ofst})")

    calib_pkt = struct.pack("<IIIIIBB2x", 0x0f8f, 0, 0x0c34c008, 0, 0x264203, 0, 0)
    send_expect(dev, MM_SET_RF_CALIB_REQ, MM_SET_RF_CALIB_CFM, calib_pkt, "MM_SET_RF_CALIB", timeout_ms=5000)

    send_expect(dev, MM_RESET_REQ, MM_RESET_CFM, b"", "MM_RESET")

    ht_mcs = bytes([0xff] + [0]*15)
    ht_cap = struct.pack("<HB16sxH2xIB3x", 0x002c, 0x17, ht_mcs, 0, 0, 0)
    me_cfg = ht_cap + (b"\x00" * 12) + (b"\x00" * 56) + struct.pack("<HBBBBBBBB2x", 500, 0, 1, 0, 0, 0, 0, 0, 0)
    send_expect(dev, ME_CONFIG_REQ, ME_CONFIG_CFM, me_cfg, "ME_CONFIG")

    freqs_2g = [2412 + 5 * i for i in range(13)]
    chan2g = b"".join(struct.pack("<HBBbx", f, 0, 0, 20) for f in freqs_2g) + b"\x00" * 6
    me_chan = chan2g + (b"\x00" * 168) + struct.pack("<BB", 13, 0)
    send_expect(dev, ME_CHAN_CONFIG_REQ, ME_CHAN_CONFIG_CFM, me_chan, "ME_CHAN_CONFIG")

    mm_start = b"\x00" * 64 + struct.pack("<IH2x", 300, 20)
    send_expect(dev, MM_START_REQ, MM_START_CFM, mm_start, "MM_START")
