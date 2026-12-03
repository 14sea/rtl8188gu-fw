#!/usr/bin/env python3
import ctypes as C, struct, time
from aic_mem import AicUsb, BulkTransfer, USBDEVFS_BULK, USB_TYPE_CFG_CMD_RSP
from bringup_common import (
    init_8800dc_full, send_expect,
    MM_ADD_IF_REQ, MM_ADD_IF_CFM,
    APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM,
    APM_START_REQ, APM_START_CFM,
)

MM_SET_TXPWR_IDX_LVL_REQ = 0x0077
MM_SET_TXPWR_IDX_LVL_CFM = 0x0078
SCANU_START_REQ  = 0x1000
SCANU_START_CFM  = 0x1001
SCANU_RESULT_IND = 0x1004

def poll_ep(dev, ep, timeout_ms=100):
    buf = C.create_string_buffer(4096)
    bt = BulkTransfer(ep, 4096, timeout_ms, C.cast(buf, C.c_void_p))
    r = C.CDLL(None, use_errno=True).ioctl(dev.fd, USBDEVFS_BULK, C.byref(bt))
    return buf.raw[:r] if r >= 0 else None

def parse_ies(ies: bytes):
    i = 0
    while i + 2 <= len(ies):
        eid, elen = ies[i], ies[i+1]
        if eid == 0:
            return ies[i+2:i+2+elen].decode(errors="replace")
        i += 2 + elen
    return None

# 1. Configure TX power + AP on 368b:88e5
dev_ap = AicUsb(vid="368b", pid="88e5")
try:
    txpwr = struct.pack(
        "<B12b10b12b",
        1,
        20,20,20,20, 20,20,20,20, 18,18,16,16,
        20,20,20,20, 18,18,16,16, 16,16,
        20,20,20,20, 18,18,16,16, 16,16,15,15
    ).ljust(95, b"\x00")
    send_expect(dev_ap, MM_SET_TXPWR_IDX_LVL_REQ, MM_SET_TXPWR_IDX_LVL_CFM, txpwr, "MM_SET_TXPWR_IDX_LVL")
    init_8800dc_full(dev_ap, start_app_if_needed=False, upload_phy=True)
    mac = bytes.fromhex("028800dcabcd")
    pl = send_expect(dev_ap, MM_ADD_IF_REQ, MM_ADD_IF_CFM, struct.pack("<Bx6sBx", 2, mac, 0), "MM_ADD_IF(AP)")
    st, vif_idx = struct.unpack_from("<BB", pl, 0)
    bcast = b"\xff" * 6
    mgmt_hdr = struct.pack("<HH6s6s6sH", 0x0080, 0, bcast, mac, mac, 0)
    fixed_params = struct.pack("<QHH", 0, 100, 0x0401)
    ssid = b"AIC8800_TEST_AP"
    bcn_head = mgmt_hdr + fixed_params + bytes([0, len(ssid)]) + ssid + bytes([1, 8, 0x82, 0x84, 0x8b, 0x96, 0x0c, 0x12, 0x18, 0x24]) + bytes([3, 1, 6])
    tim_ie = bytes([5, 4, 0, 1, 0, 0])
    bcn = bcn_head + tim_ie + bytes([50, 4, 0x30, 0x48, 0x60, 0x6c])
    send_expect(dev_ap, APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM, struct.pack("<BxH512s", vif_idx, len(bcn), bcn), "APM_SET_BEACON_IE")
    basic_rates = struct.pack("<B12s", 4, bytes([0x82, 0x84, 0x8b, 0x96]))
    apm_start = struct.pack("<13sxHBBbxIIB3xIHHH2xIHBB", basic_rates, 2437, 0, 0, 20, 2437, 0, 0, 0, len(bcn), len(bcn_head), 100, 0, 0x8e88, len(tim_ie), vif_idx)
    pl = send_expect(dev_ap, APM_START_REQ, APM_START_CFM, apm_start, "APM_START")
    print("AP started on 368b:88e5:", list(pl))
finally:
    dev_ap.close()

# 2. Scan on 2604:0013 (already initialized as STA vif_idx=0)
dev_sta = AicUsb(vid="2604", pid="0013")
try:
    freqs = [2412, 2437, 2462]
    chan_bytes = b"".join(struct.pack("<HBBbx", f, 0, 0, 20) for f in freqs).ljust(252, b"\x00")
    scan_req = chan_bytes + (b"\x00"*99) + b"\x00" + (b"\xff"*6) + b"\x00\x00" + struct.pack("<IHBBBB2xI", 0, 0, 0, len(freqs), 1, 0, 0)
    dev_sta.send_cmd(SCANU_START_REQ, scan_req, expect_cfm=False)
    print("\nScanning channels 1, 6, 11 on 2604:0013...")
    seen = {}
    t0 = time.time()
    while time.time() - t0 < 3.0:
        rx = poll_ep(dev_sta, 0x82, 100)
        if not rx or len(rx) < 16 or (rx[2] & 0x7F) != USB_TYPE_CFG_CMD_RSP:
            continue
        rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
        pl = rx[16:16+rx_plen]
        if rx_id == SCANU_RESULT_IND and len(pl) >= 48:
            flen, fc, freq, band, sta_i, inst_i, rssi = struct.unpack_from("<HHHBBBb", pl, 0)
            frame = pl[12:12+flen]
            bssid = ":".join(f"{b:02x}" for b in frame[16:22])
            ssid = parse_ies(frame[36:])
            seen[(bssid, freq)] = (ssid, rssi)
    print(f"Found {len(seen)} APs on ch 1, 6, 11:")
    for (bssid, freq), (ssid, rssi) in sorted(seen.items(), key=lambda x: -x[1][1]):
        print(f"  freq={freq} bssid={bssid} rssi={rssi:4d} ssid={ssid!r}")
finally:
    dev_sta.close()
