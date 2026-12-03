#!/usr/bin/env python3
import json, struct
from aic_mem import AicUsb

TABLES = json.load(open(LAB + "/tables_8800dc.json"))

MM_RESET_REQ            = 0x0000
MM_RESET_CFM            = 0x0001
MM_START_REQ            = 0x0002
MM_START_CFM            = 0x0003
MM_ADD_IF_REQ           = 0x0006
MM_ADD_IF_CFM           = 0x0007
MM_SET_RF_CONFIG_REQ    = 0x0067
MM_SET_RF_CONFIG_CFM    = 0x0068
MM_SET_RF_CALIB_REQ     = 0x0069
MM_SET_RF_CALIB_CFM     = 0x006a
ME_CONFIG_REQ           = 0x1400
ME_CONFIG_CFM           = 0x1401
ME_CHAN_CONFIG_REQ      = 0x1402
ME_CHAN_CONFIG_CFM      = 0x1403
APM_START_REQ           = 0x1c00
APM_START_CFM           = 0x1c01
APM_SET_BEACON_IE_REQ   = 0x1c08
APM_SET_BEACON_IE_CFM   = 0x1c09

from aic_mem import USB_TYPE_CFG_CMD_RSP

import os
LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

def send_expect(dev, req_id, expected_cfm, param, name, timeout_ms=3000):
    dev.send_cmd(req_id, param, expect_cfm=False, timeout_ms=timeout_ms)
    for _ in range(16):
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

dev = AicUsb(vid="368b", pid="88e5")
try:
    # 1. RF config (txgain + rxgain) and RF calib
    tx0 = struct.pack("<" + "I"*len(TABLES["wifi_txgain_table_24g_8800dcdw"]), *TABLES["wifi_txgain_table_24g_8800dcdw"])
    tx1 = struct.pack("<" + "I"*len(TABLES["wifi_txgain_table_24g_1_8800dcdw"]), *TABLES["wifi_txgain_table_24g_1_8800dcdw"])
    rx0 = struct.pack("<" + "I"*len(TABLES["wifi_rxgain_table_24g_20m_8800dcdw"]), *TABLES["wifi_rxgain_table_24g_20m_8800dcdw"])
    rx1 = struct.pack("<" + "I"*len(TABLES["wifi_rxgain_table_24g_40m_8800dcdw"]), *TABLES["wifi_rxgain_table_24g_40m_8800dcdw"])
    for ofst, sel, tbl in [(0, 1, tx0), (16, 1, tx1), (0, 0, rx0), (32, 0, rx1)]:
        pkt = struct.pack("<BBBB", sel, ofst, 16, 0) + tbl.ljust(256, b"\x00")
        send_expect(dev, MM_SET_RF_CONFIG_REQ, MM_SET_RF_CONFIG_CFM, pkt, f"MM_SET_RF_CONFIG(sel={sel},ofst={ofst})")

    calib_pkt = struct.pack("<IIIIIBB2x", 0x0f8f, 0, 0x0c34c008, 0, 0x264203, 0, 0)
    send_expect(dev, MM_SET_RF_CALIB_REQ, MM_SET_RF_CALIB_CFM, calib_pkt, "MM_SET_RF_CALIB", timeout_ms=5000)

    # 2. MM_RESET_REQ
    send_expect(dev, MM_RESET_REQ, MM_RESET_CFM, b"", "MM_RESET")

    # 3. ME_CONFIG_REQ (112 bytes)
    ht_mcs = bytes([0xff] + [0]*15)
    ht_cap = struct.pack("<HB16sxH2xIB3x", 0x002c, 0x17, ht_mcs, 0, 0, 0)  # 32B
    assert len(ht_cap) == 32
    vht_cap = b"\x00" * 12
    he_cap = b"\x00" * 56
    me_cfg = ht_cap + vht_cap + he_cap + struct.pack("<HBBBBBBBB2x", 500, 0, 1, 0, 0, 0, 0, 0, 0)
    assert len(me_cfg) == 112
    send_expect(dev, ME_CONFIG_REQ, ME_CONFIG_CFM, me_cfg, "ME_CONFIG")

    # 4. ME_CHAN_CONFIG_REQ (254 bytes)
    freqs_2g = [2412 + 5 * i for i in range(13)]
    chan2g = b"".join(struct.pack("<HBBbx", f, 0, 0, 20) for f in freqs_2g) + b"\x00" * 6
    assert len(chan2g) == 84
    chan5g = b"\x00" * 168
    me_chan = chan2g + chan5g + struct.pack("<BB", 13, 0)
    assert len(me_chan) == 254
    send_expect(dev, ME_CHAN_CONFIG_REQ, ME_CHAN_CONFIG_CFM, me_chan, "ME_CHAN_CONFIG")

    # 5. MM_START_REQ (72 bytes)
    mm_start = b"\x00" * 64 + struct.pack("<IH2x", 300, 20)
    assert len(mm_start) == 72
    send_expect(dev, MM_START_REQ, MM_START_CFM, mm_start, "MM_START")

    # 6. MM_ADD_IF_REQ (VIF_AP = 2)
    mac = bytes.fromhex("028800dcabcd")
    add_if = struct.pack("<Bx6sBx", 2, mac, 0)
    assert len(add_if) == 10
    pl = send_expect(dev, MM_ADD_IF_REQ, MM_ADD_IF_CFM, add_if, "MM_ADD_IF(AP)")
    status, vif_idx = struct.unpack_from("<BB", pl, 0)
    print(f"  -> status={status}, vif_idx={vif_idx}")
    assert status == 0

    # 7. Build Open AP Beacon frame
    bcast = b"\xff" * 6
    mgmt_hdr = struct.pack("<HH6s6s6sH", 0x0080, 0, bcast, mac, mac, 0)
    fixed_params = struct.pack("<QHH", 0, 100, 0x0401)
    ssid = b"AIC8800_TEST_AP"
    ie_ssid = bytes([0, len(ssid)]) + ssid
    ie_rates = bytes([1, 8, 0x82, 0x84, 0x8b, 0x96, 0x0c, 0x12, 0x18, 0x24])
    ie_ds = bytes([3, 1, 6])
    tim_ie = bytes([5, 4, 0, 1, 0, 0])
    ie_ext_rates = bytes([50, 4, 0x30, 0x48, 0x60, 0x6c])

    bcn_head = mgmt_hdr + fixed_params + ie_ssid + ie_rates + ie_ds
    tim_oft = len(bcn_head)
    bcn = bcn_head + tim_ie + ie_ext_rates
    print(f"Beacon len={len(bcn)}, tim_oft={tim_oft}, tim_len={len(tim_ie)}")

    # 8. APM_SET_BEACON_IE_REQ (516 bytes)
    set_bcn = struct.pack("<BxH512s", vif_idx, len(bcn), bcn)
    assert len(set_bcn) == 516
    send_expect(dev, APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM, set_bcn, "APM_SET_BEACON_IE")

    # 9. APM_START_REQ (52 bytes)
    basic_rates = struct.pack("<B12s", 4, bytes([0x82, 0x84, 0x8b, 0x96]))
    apm_start = struct.pack(
        "<13sxHBBbxIIB3xIHHH2xIHBB",
        basic_rates,
        2437, 0, 0, 20,       # chan
        2437, 0, 0,           # center_freq1, center_freq2, ch_width=0 (20MHz)
        0, len(bcn), tim_oft, 100,  # bcn_addr, bcn_len, tim_oft, bcn_int
        0, 0x8e88, len(tim_ie), vif_idx
    )
    assert len(apm_start) == 52, f"len={len(apm_start)}"
    pl = send_expect(dev, APM_START_REQ, APM_START_CFM, apm_start, "APM_START")
    st, v_i, ch_i, bcmc_i = struct.unpack_from("<BBBB", pl, 0)
    print(f"  -> APM_START_CFM: status={st}, vif_idx={v_i}, ch_idx={ch_i}, bcmc_idx={bcmc_i}")
finally:
    dev.close()
