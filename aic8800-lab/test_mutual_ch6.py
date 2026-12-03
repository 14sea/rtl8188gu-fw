#!/usr/bin/env python3
import ctypes as C, struct, time
from aic_mem import AicUsb, BulkTransfer, USBDEVFS_BULK, USB_TYPE_CFG_CMD_RSP
from bringup_common import (
    init_8800dc_full, send_expect,
    MM_RESET_REQ, MM_RESET_CFM,
    MM_START_REQ, MM_START_CFM,
    MM_ADD_IF_REQ, MM_ADD_IF_CFM,
    ME_CONFIG_REQ, ME_CONFIG_CFM,
    ME_CHAN_CONFIG_REQ, ME_CHAN_CONFIG_CFM,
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

def start_ap(vid, pid, ssid_str="AIC8800_TEST_AP"):
    dev = AicUsb(vid=vid, pid=pid)
    try:
        init_8800dc_full(dev, start_app_if_needed=False, upload_phy=False)
        txpwr = struct.pack(
            "<B12b10b12b", 1,
            20,20,20,20, 20,20,20,20, 18,18,16,16,
            20,20,20,20, 18,18,16,16, 16,16,
            20,20,20,20, 18,18,16,16, 16,16,15,15
        ).ljust(95, b"\x00")
        send_expect(dev, MM_SET_TXPWR_IDX_LVL_REQ, MM_SET_TXPWR_IDX_LVL_CFM, txpwr, f"{vid}:{pid} TXPWR")
        mac = bytes.fromhex("028800dcabcd")
        pl = send_expect(dev, MM_ADD_IF_REQ, MM_ADD_IF_CFM, struct.pack("<Bx6sBx", 2, mac, 0), f"{vid}:{pid} ADD_IF(AP)")
        st, vif_idx = struct.unpack_from("<BB", pl, 0)
        assert st == 0
        bcast = b"\xff" * 6
        mgmt_hdr = struct.pack("<HH6s6s6sH", 0x0080, 0, bcast, mac, mac, 0)
        fixed_params = struct.pack("<QHH", 0, 50, 0x0401)
        ssid = ssid_str.encode()
        bcn_head = mgmt_hdr + fixed_params + bytes([0, len(ssid)]) + ssid + bytes([1, 8, 0x82, 0x84, 0x8b, 0x96, 0x0c, 0x12, 0x18, 0x24]) + bytes([3, 1, 6])
        tim_ie = bytes([5, 4, 0, 1, 0, 0])
        bcn = bcn_head + tim_ie + bytes([50, 4, 0x30, 0x48, 0x60, 0x6c])
        send_expect(dev, APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM, struct.pack("<BxH512s", vif_idx, len(bcn), bcn), f"{vid}:{pid} SET_BCN_IE")
        basic_rates = struct.pack("<B12s", 4, bytes([0x82, 0x84, 0x8b, 0x96]))
        apm_start = struct.pack("<13sxHBBbxIIB3xIHHH2xIHBB", basic_rates, 2437, 0, 0, 20, 2437, 0, 0, 0, len(bcn), len(bcn_head), 50, 0, 0x8e88, len(tim_ie), vif_idx)
        pl = send_expect(dev, APM_START_REQ, APM_START_CFM, apm_start, f"{vid}:{pid} APM_START")
        print(f"  -> {vid}:{pid} AP started: {list(pl)}")
    finally:
        dev.close()

def scan_ch6(vid, pid, reset_to_sta=False):
    dev = AicUsb(vid=vid, pid=pid)
    try:
        if reset_to_sta:
            init_8800dc_full(dev, start_app_if_needed=False, upload_phy=False)
            mac = bytes.fromhex("028800dc5566")
            pl = send_expect(dev, MM_ADD_IF_REQ, MM_ADD_IF_CFM, struct.pack("<Bx6sBx", 0, mac, 0), f"{vid}:{pid} ADD_IF(STA)")
            st, vif_idx = struct.unpack_from("<BB", pl, 0)
            assert st == 0
        else:
            vif_idx = 0

        seen = {}
        for ssid_cnt in (0, 1):
            chan_bytes = struct.pack("<HBBbx", 2437, 0, 0, 20).ljust(252, b"\x00")
            scan_req = chan_bytes + (b"\x00"*99) + b"\x00" + (b"\xff"*6) + b"\x00\x00" + struct.pack("<IHBBBB2xI", 0, 0, vif_idx, 1, ssid_cnt, 0, 300000)
            dev.send_cmd(SCANU_START_REQ, scan_req, expect_cfm=False)
            t0 = time.time()
            while time.time() - t0 < 1.2:
                rx = poll_ep(dev, 0x82, 80)
                if not rx or len(rx) < 16 or (rx[2] & 0x7F) != USB_TYPE_CFG_CMD_RSP:
                    continue
                rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
                pl = rx[16:16+rx_plen]
                if rx_id == SCANU_RESULT_IND and len(pl) >= 48:
                    flen, fc, freq, band, sta_i, inst_i, rssi = struct.unpack_from("<HHHBBBb", pl, 0)
                    frame = pl[12:12+flen]
                    bssid = ":".join(f"{b:02x}" for b in frame[16:22])
                    ssid = parse_ies(frame[36:])
                    seen[(bssid, fc)] = (ssid, rssi)
        print(f"=== {vid}:{pid} Ch6 scan found {len(seen)} entries ===")
        for (bssid, fc), (ssid, rssi) in sorted(seen.items(), key=lambda x: -x[1][1]):
            print(f"  bssid={bssid} fc=0x{fc:04x} rssi={rssi:4d} ssid={ssid!r}")
        return any(s == "AIC8800_TEST_AP" for s, _ in seen.values())
    finally:
        dev.close()

print("--- Test A: 368b:88e5 AP, 2604:0013 STA Ch6 ---")
start_ap("368b", "88e5")
ok_a = scan_ch6("2604", "0013", reset_to_sta=False)
print("Test A saw AIC8800_TEST_AP:", ok_a)

if not ok_a:
    print("\n--- Test B: Swap roles -> 2604:0013 AP, 368b:88e5 STA Ch6 ---")
    start_ap("2604", "0013")
    ok_b = scan_ch6("368b", "88e5", reset_to_sta=True)
    print("Test B saw AIC8800_TEST_AP:", ok_b)
