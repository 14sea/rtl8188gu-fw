#!/usr/bin/env python3
import ctypes as C, struct, time
from aic_mem import AicUsb, BulkTransfer, USBDEVFS_BULK, USB_TYPE_CFG_CMD_RSP
from bringup_common import init_8800dc_full, send_expect, MM_ADD_IF_REQ, MM_ADD_IF_CFM

SCANU_START_REQ  = 0x1000
SCANU_START_CFM  = 0x1001
SCANU_RESULT_IND = 0x1004
SCANU_START_CFM_ADD = 0x1005

def parse_ies(ies: bytes):
    ssid = None
    i = 0
    while i + 2 <= len(ies):
        eid, elen = ies[i], ies[i+1]
        val = ies[i+2:i+2+elen]
        if eid == 0:
            ssid = val.decode(errors="replace")
        i += 2 + elen
    return ssid

def poll_ep(dev, ep, timeout_ms=100):
    buf = C.create_string_buffer(4096)
    bt = BulkTransfer(ep, 4096, timeout_ms, C.cast(buf, C.c_void_p))
    r = C.CDLL(None, use_errno=True).ioctl(dev.fd, USBDEVFS_BULK, C.byref(bt))
    if r < 0:
        return None
    return buf.raw[:r]

dev = AicUsb(vid="2604", pid="0013")
try:
    init_8800dc_full(dev, start_app_if_needed=True, upload_phy=True)
    mac = bytes.fromhex("028800dc0013")
    pl = send_expect(dev, MM_ADD_IF_REQ, MM_ADD_IF_CFM, struct.pack("<Bx6sBx", 0, mac, 0), "MM_ADD_IF(STA)")
    st, vif_idx = struct.unpack_from("<BB", pl, 0)
    print(f"STA vif_idx={vif_idx} status={st}")
    assert st == 0

    freqs = [2412, 2417, 2422, 2427, 2432, 2437, 2442, 2447, 2452, 2457, 2462, 2467, 2472]
    chan_bytes = b"".join(struct.pack("<HBBbx", f, 0, 0, 20) for f in freqs)
    chan_bytes = chan_bytes.ljust(252, b"\x00")
    ssid_bytes = b"\x00" * 99
    scan_req = (
        chan_bytes +
        ssid_bytes +
        b"\x00" +                      # 1B pad at 351
        (b"\xff" * 6) +                # bssid at 352..358
        b"\x00\x00" +                  # 2B pad at 358..360
        struct.pack("<IHBBBB2xI", 0, 0, vif_idx, len(freqs), 1, 0, 0)
    )
    assert len(scan_req) == 376, f"len={len(scan_req)}"
    dev.send_cmd(SCANU_START_REQ, scan_req, expect_cfm=False)
    print("Sent SCANU_START_REQ (13 ch, wildcard active scan), listening 4s...")

    seen = {}
    t0 = time.time()
    while time.time() - t0 < 4.5:
        for ep in (0x82, 0x81):
            rx = poll_ep(dev, ep, 100)
            if not rx:
                continue
            off = 0
            while off + 4 <= len(rx):
                pkt_len = struct.unpack_from("<H", rx, off)[0] & 0x0FFF
                pkt_type = rx[off + 2] & 0x7F
                if pkt_len == 0 or off + 4 + pkt_len > len(rx):
                    break
                body = rx[off+4 : off+4+pkt_len]
                if pkt_type == USB_TYPE_CFG_CMD_RSP and len(body) >= 12:
                    rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", body, 0)
                    pl = body[12:12+rx_plen]
                    if rx_id == SCANU_RESULT_IND and len(pl) >= 12 + 36:
                        flen, fc, freq, band, sta_i, inst_i, rssi = struct.unpack_from("<HHHBBBb", pl, 0)
                        frame = pl[12:12+flen]
                        bssid = ":".join(f"{b:02x}" for b in frame[16:22])
                        ssid = parse_ies(frame[36:])
                        seen[(bssid, freq)] = (ssid, rssi)
                    elif rx_id in (SCANU_START_CFM, SCANU_START_CFM_ADD):
                        print(f"  SCANU CFM id=0x{rx_id:04x} data={pl.hex()}")
                # 4-byte align next subpacket if aggregated
                adj = (pkt_len + 3) & ~3
                off += 4 + adj
                if ep == 0x82:
                    break
    print(f"\n=== Discovered {len(seen)} APs ===")
    for (bssid, freq), (ssid, rssi) in sorted(seen.items(), key=lambda x: -x[1][1]):
        print(f"  freq={freq} bssid={bssid} rssi={rssi:4d} ssid={ssid!r}")
finally:
    dev.close()
