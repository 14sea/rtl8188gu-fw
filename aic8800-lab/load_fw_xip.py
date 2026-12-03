#!/usr/bin/env python3
import struct, time
from aic_mem import (
    AicUsb, DBG_MEM_READ_REQ, DBG_MEM_READ_CFM,
    DBG_MEM_WRITE_REQ, DBG_MEM_WRITE_CFM,
    DBG_START_APP_REQ, HOST_START_APP_FNCALL,
    USB_TYPE_CFG_CMD_RSP,
)
from bringup_common import init_8800dc_full

XIP_ENTRY   = 0x08200001
# The access point. The firmware has the same values in fw/include/aic_rom.h (AP_SSID, AP_CHANNEL, AP_MAC) and
# uses them in its probe responses: change both together.
AP_SSID     = b"Dongle-Arcade"
AP_FREQ     = 2437              # channel 6
AP_MAC      = bytes.fromhex("028800dcabcd")
STATUS_ADDR = 0x0016F000

MM_ADD_IF_REQ         = 0x0006
MM_ADD_IF_CFM         = 0x0007
MM_SET_TXPWR_IDX_LVL_REQ = 0x0077
MM_SET_TXPWR_IDX_LVL_CFM = 0x0078
APM_START_REQ         = 0x1c00
APM_START_CFM         = 0x1c01
APM_SET_BEACON_IE_REQ = 0x1c08
APM_SET_BEACON_IE_CFM = 0x1c09

def wait_cfm(dev, expected_id, timeout_ms=2000):
    for _ in range(32):
        rx = dev.bulk_in(2048, timeout_ms)
        if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
            rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
            pl = rx[16:16 + rx_plen]
            if rx_id == expected_id:
                return pl
    raise RuntimeError(f"Timeout waiting for CFM 0x{expected_id:04x}")

def r32(dev, addr):
    dev.send_cmd(DBG_MEM_READ_REQ, struct.pack("<I", addr), expect_cfm=False)
    return struct.unpack_from("<II", wait_cfm(dev, DBG_MEM_READ_CFM), 0)[1]

def w32(dev, addr, val):
    dev.send_cmd(DBG_MEM_WRITE_REQ, struct.pack("<II", addr, val), expect_cfm=False)
    wait_cfm(dev, DBG_MEM_WRITE_CFM)

def start_open_ap(dev):
    txpwr = struct.pack(
        "<B12b10b12b", 1,
        20,20,20,20, 20,20,20,20, 18,18,16,16,
        20,20,20,20, 18,18,16,16, 16,16,
        20,20,20,20, 18,18,16,16, 16,16,15,15
    ).ljust(95, b"\x00")
    dev.send_cmd(MM_SET_TXPWR_IDX_LVL_REQ, txpwr, expect_cfm=False)
    wait_cfm(dev, MM_SET_TXPWR_IDX_LVL_CFM)
    mac = AP_MAC
    dev.send_cmd(MM_ADD_IF_REQ, struct.pack("<Bx6sBx", 2, mac, 0), expect_cfm=False)
    pl = wait_cfm(dev, MM_ADD_IF_CFM)
    status, vif_idx = struct.unpack_from("<BB", pl, 0)
    print(f"MM_ADD_IF(AP): status={status} vif_idx={vif_idx}")
    assert status == 0

    bcast = b"\xff" * 6
    mgmt_hdr = struct.pack("<HH6s6s6sH", 0x0080, 0, bcast, mac, mac, 0)
    fixed_params = struct.pack("<QHH", 0, 100, 0x0401)
    ssid = AP_SSID
    bcn_head = (mgmt_hdr + fixed_params +
                bytes([0, len(ssid)]) + ssid +
                bytes([1, 8, 0x82, 0x84, 0x8b, 0x96, 0x0c, 0x12, 0x18, 0x24]) +
                bytes([3, 1, (AP_FREQ - 2407) // 5]))
    tim_ie = bytes([5, 4, 0, 1, 0, 0])
    bcn = bcn_head + tim_ie + bytes([50, 4, 0x30, 0x48, 0x60, 0x6c])

    dev.send_cmd(APM_SET_BEACON_IE_REQ, struct.pack("<BxH512s", vif_idx, len(bcn), bcn), expect_cfm=False)
    wait_cfm(dev, APM_SET_BEACON_IE_CFM)

    basic_rates = struct.pack("<B12s", 4, bytes([0x82, 0x84, 0x8b, 0x96]))
    apm_start = struct.pack(
        "<13sxHBBbxIIB3xIHHH2xIHBB",
        basic_rates, AP_FREQ, 0, 0, 20, AP_FREQ, 0, 0,
        0, len(bcn), len(bcn_head), 100, 0, 0x8e88, len(tim_ie), vif_idx
    )
    dev.send_cmd(APM_START_REQ, apm_start, expect_cfm=False)
    pl = wait_cfm(dev, APM_START_CFM)
    st, v_i, ch_i, bcmc_i = struct.unpack_from("<BBBB", pl, 0)
    print(f"APM_START: status={st} vif={v_i} ch={ch_i} bcmc_staid={bcmc_i}")
    return bcmc_i

def print_status(dev):
    st = [r32(dev, STATUS_ADDR + i * 4) for i in range(32)]
    print(
        f"FW_STATUS: magic=0x{st[0]:08x} boot=0x{st[1]:x} ver_hits={st[2]} "
        f"rx={st[6]} tx={st[7]} arp={st[8]} ip={st[9]} drop={st[10]} "
        f"leases={st[11]} bcmc={st[12]} rx_hooks={st[13]} off={st[14]} len={st[15]}"
    )
    if st[13] > 0:
        print("  dbg_dma:", " ".join(f"0x{x:08x}" for x in st[16:20]))
        print("  dbg_frm:", " ".join(f"0x{x:08x}" for x in st[20:24]))
    print(
        f"  auth={st[24]} assoc={st[25]} probe_req={st[26]} probe_resp={st[27]} "
        f"dns={st[28]} http={st[29]} page={st[30]} scores={st[31]}"
    )

def main():
    dev = AicUsb(vid="2604", pid="0013")
    try:
        gate = r32(dev, 0x00110FC8)
        if gate == 0:
            init_8800dc_full(dev, start_app_if_needed=True, upload_phy=True)
        else:
            print("ROM FullMAC already started (gate=1)")

        vif0_active = r32(dev, 0x0017E8E0 + 0x6C) & 0xFF
        bcmc_i = None
        if vif0_active == 0:
            bcmc_i = start_open_ap(dev)
        else:
            print("AP VIF 0 already active")

        print(f"Calling Flash XIP fw_entry (0x{XIP_ENTRY:08x})...")
        dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", XIP_ENTRY, HOST_START_APP_FNCALL), expect_cfm=False)
        t0 = time.time()
        while time.time() - t0 < 0.8:
            try:
                rx = dev.bulk_in(2048, 200)
            except TimeoutError:
                continue
            if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
                rx_id, _, _, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
                pl = rx[16:16 + rx_plen]
                if rx_id == 0x040E and len(pl) >= 4:
                    print(f"  DBG_START_APP_CFM ret=0x{struct.unpack_from('<I', pl, 0)[0]:08x}")
                elif rx_id == 0x0081:
                    s = pl.split(bytes([0]), 1)[0].decode(errors="replace")
                    print(f"  MM_GET_FW_VERSION_CFM: {s!r}")

        if bcmc_i is not None:
            w32(dev, STATUS_ADDR + 12 * 4, bcmc_i)

        print_status(dev)
    finally:
        dev.close()

if __name__ == "__main__":
    main()
