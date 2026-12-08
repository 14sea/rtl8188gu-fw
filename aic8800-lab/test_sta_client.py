#!/usr/bin/env python3
import struct, time, socket
from aic_mem import (
    AicUsb, USB_TYPE_CFG_CMD_RSP,
    DBG_MEM_READ_REQ, DBG_MEM_READ_CFM,
    DBG_MEM_WRITE_REQ, DBG_MEM_WRITE_CFM,
)
from bringup_common import init_8800dc_full

MM_ADD_IF_REQ          = 0x0006
MM_ADD_IF_CFM          = 0x0007
MM_SET_TXPWR_IDX_LVL_REQ = 0x0077
MM_SET_TXPWR_IDX_LVL_CFM = 0x0078
SCANU_START_REQ        = 0x1000
SCANU_START_CFM        = 0x1001
SCANU_RESULT_IND       = 0x1004
ME_SET_CONTROL_PORT_REQ = 0x1408
ME_SET_CONTROL_PORT_CFM = 0x1409
SM_CONNECT_REQ         = 0x1800
SM_CONNECT_CFM         = 0x1801
SM_CONNECT_IND         = 0x1802

TXPWR_PKT = struct.pack(
    "<B12b10b12b", 1,
    20,20,20,20, 20,20,20,20, 18,18,16,16,
    20,20,20,20, 18,18,16,16, 16,16,
    20,20,20,20, 18,18,16,16, 16,16,15,15
).ljust(95, b"\x00")

def wait_msg(dev, expected_ids, timeout_ms=3000):
    if isinstance(expected_ids, int):
        expected_ids = {expected_ids}
    t0 = time.time()
    while time.time() - t0 < timeout_ms / 1000.0 + 1.0:
        try:
            rx = dev.bulk_in(4096, 500)
        except TimeoutError:
            continue
        if len(rx) >= 4:
            pkt_type = rx[2] & 0x7F
            if pkt_type == USB_TYPE_CFG_CMD_RSP and len(rx) >= 16:
                rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
                pl = rx[16:16 + rx_plen]
                if rx_id in expected_ids:
                    return ("CFG", rx_id, pl)
            elif pkt_type == 0x01 or pkt_type == 0x00:
                return ("DATA", pkt_type, rx)
    raise RuntimeError(f"Timeout waiting for {expected_ids}")

def r32(dev, addr):
    dev.send_cmd(DBG_MEM_READ_REQ, struct.pack("<I", addr), expect_cfm=False)
    _, _, pl = wait_msg(dev, DBG_MEM_READ_CFM)
    return struct.unpack_from("<II", pl, 0)[1]

def send_data_eth(dev, dst_mac, src_mac, ethertype_be, payload, vif_idx=0, staid=0):
    # struct hostdesc (28 bytes):
    # u16 packet_len, u16 flags_ext, u32 status_desc_addr,
    # u8 dst[6], u8 src[6], u16 ethertype (big-endian in memory),
    # u8 ac, u8 tid, u8 vif_idx, u8 staid, u16 flags
    hostdesc = struct.pack(
        "<HHI6s6sHBBBBH",
        len(payload), 0, 0,
        dst_mac, src_mac,
        ethertype_be,
        1, 0, vif_idx, staid, 0
    )
    assert len(hostdesc) == 28
    pkt = hostdesc + payload
    total_len = 4 + len(pkt)
    usb_hdr = struct.pack("<HBx", total_len & 0xFFFF, 0x01)
    usb_hdr = bytes([total_len & 0xFF, (total_len >> 8) & 0x0F, 0x01, 0x00])
    frame = usb_hdr + pkt
    if len(frame) & 3:
        frame += b"\x00" * (4 - (len(frame) & 3))
    dev.bulk_out(frame)

def build_dhcp_discover(src_mac, xid=0x12345678):
    bootp = bytearray(300)
    bootp[0] = 1  # BOOTREQUEST
    bootp[1] = 1  # Ethernet
    bootp[2] = 6  # hwlen
    struct.pack_into(">I", bootp, 4, xid)
    struct.pack_into(">H", bootp, 10, 0x8000) # broadcast
    bootp[28:34] = src_mac
    bootp[236:240] = bytes([99, 130, 83, 99])
    opts = bytes([53, 1, 1, 55, 3, 1, 3, 6, 255])
    bootp[240:240+len(opts)] = opts
    udp_len = 8 + len(bootp)
    udp = struct.pack(">HHHH", 68, 67, udp_len, 0) + bytes(bootp)
    ip_len = 20 + len(udp)
    ip = bytearray(struct.pack(">BBHHHBBH4s4s", 0x45, 0, ip_len, 1, 0, 64, 17, 0, b"\x00"*4, b"\xff"*4))
    # IP checksum
    s = sum(struct.unpack(">10H", ip))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    struct.pack_into(">H", ip, 10, (~s) & 0xFFFF)
    return bytes(ip) + udp

def main():
    sta_mac = bytes.fromhex("028800368b01")
    ap_mac  = bytes.fromhex("028800dcabcd")

    # Check AP (2604:0013) status
    ap = AicUsb(vid="2604", pid="0013")
    try:
        print("AP 2604:0013 FW_STATUS magic:", hex(r32(ap, 0x0016F000)), "rx_hooks:", r32(ap, 0x0016F000 + 13*4))
    finally:
        ap.close()

    sta = AicUsb(vid="368b", pid="88e5")
    try:
        # Drain any stale bulk_in packets
        for _ in range(8):
            try:
                sta.bulk_in(4096, 50)
            except TimeoutError:
                break
        print("368b:88e5 gate:", hex(r32(sta, 0x00110FC8)))
        sta.send_cmd(MM_SET_TXPWR_IDX_LVL_REQ, TXPWR_PKT, expect_cfm=False)
        wait_msg(sta, MM_SET_TXPWR_IDX_LVL_CFM, 2000)

        # 1. MM_ADD_IF(STA = 0)
        sta.send_cmd(MM_ADD_IF_REQ, struct.pack("<Bx6sBx", 0, sta_mac, 0), expect_cfm=False)
        _, _, pl = wait_msg(sta, MM_ADD_IF_CFM)
        st, vif_idx = struct.unpack_from("<BB", pl, 0)
        print(f"STA MM_ADD_IF: status={st} vif_idx={vif_idx}")

        # 2. Scan Ch 6 (2437 MHz, duration 300ms)
        freqs = [2437]
        chan_bytes = b"".join(struct.pack("<HBBbx", f, 0, 0, 20) for f in freqs).ljust(252, b"\x00")
        ssid = b"Dongle-Arcade"  # the same as AP_SSID in load_fw_xip.py (the firmware does not check it)
        scan_req = (
            chan_bytes +
            (b"\x00" * 99) +
            b"\x00" +
            (b"\xff" * 6) +
            b"\x00\x00" +
            struct.pack("<IHBBBB2xI", 0, 0, vif_idx, len(freqs), 0, 0, 300000)
        )
        assert len(scan_req) == 376
        sta.send_cmd(SCANU_START_REQ, scan_req, expect_cfm=False)
        print("Sent SCANU_START_REQ (2437 MHz)...")
        t0 = time.time()
        while time.time() - t0 < 2.0:
            try:
                rx = sta.bulk_in(4096, 300)
            except TimeoutError:
                continue
            if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
                rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
                pl = rx[16:16 + rx_plen]
                if rx_id == SCANU_RESULT_IND and len(pl) >= 12 + 36:
                    flen, fc, freq, band, sta_i, inst_i, rssi = struct.unpack_from("<HHHBBBb", pl, 0)
                    frame = pl[12:12 + flen]
                    bssid = ":".join(f"{b:02x}" for b in frame[16:22])
                    print(f"  SCAN_IND: freq={freq} bssid={bssid} rssi={rssi}")
                elif rx_id == SCANU_START_CFM:
                    print("  SCANU_START_CFM:", pl.hex())
                    break

        # 3. SM_CONNECT_REQ
        ssid_s = struct.pack("<B32s", len(ssid), ssid)
        chan_s = struct.pack("<HBBbx", 2437, 0, 0, 20)
        sm_req = ssid_s + b"\x00" + ap_mac + chan_s + b"\x00\x00" + struct.pack("<IHHHBBBB", 0, 0x8e88, 0, 1, 0, 0, 0, vif_idx)
        print(f"Sending SM_CONNECT_REQ len={len(sm_req)}...")
        sta.send_cmd(SM_CONNECT_REQ, sm_req, expect_cfm=False)
        _, _, pl = wait_msg(sta, SM_CONNECT_CFM, 3000)
        print("SM_CONNECT_CFM:", pl.hex())

        _, _, ind = wait_msg(sta, SM_CONNECT_IND, 6000)
        status_code, ind_bssid, roamed, ind_vif, ap_idx, ch_idx, qos = struct.unpack_from("<H6sBBBBB", ind, 0)
        print(f"SM_CONNECT_IND: status={status_code} bssid={ind_bssid.hex(':')} vif={ind_vif} ap_idx={ap_idx} ch={ch_idx} qos={qos}")
        if status_code != 0:
            return

        # Open control port on STA just in case
        sta.send_cmd(ME_SET_CONTROL_PORT_REQ, struct.pack("<BB", ap_idx, 1), expect_cfm=False)
        _, _, pl = wait_msg(sta, ME_SET_CONTROL_PORT_CFM, 2000)
        print("STA ME_SET_CONTROL_PORT_CFM:", pl.hex())

        # Send DHCP DISCOVER!
        dhcp_pkt = build_dhcp_discover(sta_mac)
        print(f"Sending DHCP DISCOVER ({len(dhcp_pkt)}B)...")
        send_data_eth(sta, b"\xff"*6, sta_mac, 0x0008, dhcp_pkt, vif_idx=vif_idx, staid=ap_idx)

        # Wait a moment for RX on STA
        t0 = time.time()
        while time.time() - t0 < 2.0:
            try:
                rx = sta.bulk_in(4096, 300)
                print(f"STA RX len={len(rx)} type=0x{rx[2]:02x} head={rx[:32].hex()}")
            except TimeoutError:
                pass
    finally:
        sta.close()

    # Check AP (2604:0013) FW_STATUS!
    ap = AicUsb(vid="2604", pid="0013")
    try:
        st = [r32(ap, 0x0016F000 + i * 4) for i in range(24)]
        print(
            f"AP FW_STATUS: magic=0x{st[0]:08x} boot=0x{st[1]:x} ver_hits={st[2]} "
            f"rx={st[6]} tx={st[7]} arp={st[8]} ip={st[9]} drop={st[10]} "
            f"leases={st[11]} bcmc={st[12]} rx_hooks={st[13]} off={st[14]} len={st[15]}"
        )
        print("  AP dbg_dma:", " ".join(f"0x{x:08x}" for x in st[16:20]))
        print("  AP dbg_frm:", " ".join(f"0x{x:08x}" for x in st[20:24]))
    finally:
        ap.close()

if __name__ == "__main__":
    main()
