#!/usr/bin/env python3
import ctypes as C
import struct
import time
from aic_mem import AicUsb, BulkTransfer, USBDEVFS_BULK, USB_TYPE_CFG_CMD_RSP
from bringup_common import (
    init_8800dc_full,
    send_expect,
    MM_ADD_IF_REQ,
    MM_ADD_IF_CFM,
)

SCANU_START_REQ  = 0x1000
SCANU_START_CFM  = 0x1001
SCANU_RESULT_IND = 0x1004

def poll_ep(dev, ep=0x82, timeout_ms=100):
    buf = C.create_string_buffer(4096)
    bt = BulkTransfer(ep, 4096, timeout_ms, C.cast(buf, C.c_void_p))
    r = C.CDLL(None, use_errno=True).ioctl(dev.fd, USBDEVFS_BULK, C.byref(bt))
    return buf.raw[:r] if r >= 0 else None

def parse_ssid(ies: bytes):
    i = 0
    while i + 2 <= len(ies):
        eid, elen = ies[i], ies[i + 1]
        if eid == 0:
            return ies[i + 2 : i + 2 + elen].decode(errors="replace")
        i += 2 + elen
    return None

def main():
    dev = AicUsb(vid="368b", pid="88e5")
    try:
        print("[1] Initializing 368b:88e5 with PHY tables...")
        init_8800dc_full(dev, start_app_if_needed=True, upload_phy=True)

        mac = bytes.fromhex("028800dc5566")
        pl = send_expect(
            dev,
            MM_ADD_IF_REQ,
            MM_ADD_IF_CFM,
            struct.pack("<Bx6sBx", 0, mac, 0),
            "368b:88e5 ADD_IF(STA)",
        )
        st, vif_idx = struct.unpack_from("<BB", pl, 0)
        print(f"MM_ADD_IF_CFM status={st} vif_idx={vif_idx}")
        assert st == 0, f"ADD_IF failed: status={st}"

        seen = {}
        for ssid_cnt in (0, 1):
            chan_bytes = struct.pack("<HBBbx", 2437, 0, 0, 20).ljust(252, b"\x00")
            scan_req = (
                chan_bytes
                + (b"\x00" * 99)
                + b"\x00"
                + (b"\xff" * 6)
                + b"\x00\x00"
                + struct.pack("<IHBBBB2xI", 0, 0, vif_idx, 1, ssid_cnt, 0, 300000)
            )
            print(f"[2] Starting Ch 6 (2437 MHz) scan ssid_cnt={ssid_cnt}...")
            dev.send_cmd(SCANU_START_REQ, scan_req, expect_cfm=False)
            t0 = time.time()
            got_cfm = False
            while time.time() - t0 < 3.0:
                rx = poll_ep(dev, 0x82, 100)
                if not rx or len(rx) < 16 or (rx[2] & 0x7F) != USB_TYPE_CFG_CMD_RSP:
                    continue
                rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
                pl = rx[16 : 16 + rx_plen]
                if rx_id == SCANU_RESULT_IND and len(pl) >= 48:
                    flen, fc, freq, band, sta_i, inst_i, rssi = struct.unpack_from("<HHHBBBb", pl, 0)
                    frame = pl[12 : 12 + flen]
                    bssid = ":".join(f"{b:02x}" for b in frame[16:22])
                    ssid = parse_ssid(frame[36:])
                    seen[(bssid, fc)] = (ssid, rssi)
                elif rx_id == SCANU_START_CFM:
                    got_cfm = True
                    print(f"  SCANU_START_CFM (ssid_cnt={ssid_cnt}): {list(pl)}")
                    break
            if not got_cfm:
                print(f"  WARNING: SCANU_START_CFM not seen within 3.0s (ssid_cnt={ssid_cnt})")

        print(f"\n=== 368b:88e5 Ch6 scan found {len(seen)} entries ===")
        for (bssid, fc), (ssid, rssi) in sorted(seen.items(), key=lambda x: -x[1][1]):
            print(f"  bssid={bssid} fc=0x{fc:04x} rssi={rssi:4d} ssid={ssid!r}")

        found_target = [
            (bssid, fc, ssid, rssi)
            for (bssid, fc), (ssid, rssi) in seen.items()
            if ssid == "AIC8800_TEST_AP" or bssid == "02:88:00:dc:ab:cd"
        ]
        print("Detected AIC8800_TEST_AP (02:88:00:dc:ab:cd):", bool(found_target), found_target)
    finally:
        dev.close()

if __name__ == "__main__":
    main()
