#!/usr/bin/env python3
import struct
from aic_mem import AicUsb
from bringup_common import (
    init_8800dc_full, send_expect,
    MM_ADD_IF_REQ, MM_ADD_IF_CFM,
    APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM,
    APM_START_REQ, APM_START_CFM,
)

dev = AicUsb(vid="368b", pid="88e5")
try:
    init_8800dc_full(dev, start_app_if_needed=False, upload_phy=True)
    mac = bytes.fromhex("028800dcabcd")
    pl = send_expect(dev, MM_ADD_IF_REQ, MM_ADD_IF_CFM, struct.pack("<Bx6sBx", 2, mac, 0), "MM_ADD_IF(AP)")
    status, vif_idx = struct.unpack_from("<BB", pl, 0)
    print(f"vif_idx={vif_idx} status={status}")
    assert status == 0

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

    send_expect(dev, APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM, struct.pack("<BxH512s", vif_idx, len(bcn), bcn), "APM_SET_BEACON_IE")
    basic_rates = struct.pack("<B12s", 4, bytes([0x82, 0x84, 0x8b, 0x96]))
    apm_start = struct.pack("<13sxHBBbxIIB3xIHHH2xIHBB", basic_rates, 2437, 0, 0, 20, 2437, 0, 0, 0, len(bcn), tim_oft, 100, 0, 0x8e88, len(tim_ie), vif_idx)
    pl = send_expect(dev, APM_START_REQ, APM_START_CFM, apm_start, "APM_START")
    print("APM_START_CFM:", list(pl))
finally:
    dev.close()
