#!/usr/bin/env python3
import os, struct, sys, time
from aic_mem import (
    AicUsb, find_usb_dev,
    DBG_MEM_READ_REQ, DBG_MEM_READ_CFM,
    DBG_MEM_WRITE_REQ, DBG_MEM_WRITE_CFM,
    DBG_START_APP_REQ, HOST_START_APP_FNCALL, HOST_START_APP_DUMMY,
    USB_TYPE_CFG_CMD_RSP,
)
from bringup_common import (
    TABLES, upload_phy_tables, send_expect,
    MM_SET_STACK_START_REQ, MM_SET_STACK_START_CFM,
    MM_SET_RF_CONFIG_REQ, MM_SET_RF_CONFIG_CFM,
    MM_SET_RF_CALIB_REQ, MM_SET_RF_CALIB_CFM,
    MM_RESET_REQ, MM_RESET_CFM,
    ME_CONFIG_REQ, ME_CONFIG_CFM,
    ME_CHAN_CONFIG_REQ, ME_CHAN_CONFIG_CFM,
    MM_START_REQ, MM_START_CFM,
)

LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

FW_BASE    = 0x00150000
STATUS_ADDR = 0x0017F000
BIN_PATH   = LAB + "/fw/build/aic_fw.bin"

def wait_cfm(dev, expected_id, timeout_ms=1500):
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

def main():
    fw_bin = open(BIN_PATH, "rb").read()
    print(f"Loaded {BIN_PATH}: {len(fw_bin)} bytes")

    dev = AicUsb()
    try:
        gate = r32(dev, 0x00110FC8)
        print(f"DBG_MEM_WRITE gate [0x00110fc8] = {gate}")
        if gate != 0:
            raise RuntimeError("Device is not in BootROM (gate != 0). Eject/replug or reset to BootROM first.")

        # 1. syscfg + PHY tables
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
        upload_phy_tables(dev)

        # 2. Upload C firmware binary to 0x00150000
        padded = fw_bin + b"\x00" * ((4 - len(fw_bin) % 4) % 4)
        for off in range(0, len(padded), 512):
            dev.mem_block_write(FW_BASE + off, padded[off:off+512])
        rb0 = r32(dev, FW_BASE)
        exp0 = struct.unpack_from("<I", fw_bin, 0)[0]
        assert rb0 == exp0, f"Verify failed: 0x{rb0:08x} != 0x{exp0:08x}"
        print(f"Uploaded & verified {len(fw_bin)} B @ 0x{FW_BASE:08x} (word0=0x{rb0:08x})")

        # 3. Boot ROM FullMAC
        dev.mem_mask_write(0x4010300c, 1, 1)
        dev.start_app(0x00150000, HOST_START_APP_DUMMY)
        send_expect(dev, MM_SET_STACK_START_REQ, MM_SET_STACK_START_CFM, struct.pack("<BBBB", 1, 0, 0, 0), "MM_SET_STACK_START")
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
        me_cfg = ht_cap + struct.pack("<16x12xIIBBH2x", 0, 0, 1, 1, 0)
        send_expect(dev, ME_CONFIG_REQ, ME_CONFIG_CFM, me_cfg, "ME_CONFIG")
        chans_24 = b"".join(struct.pack("<HBBbx", 2412 + 5*i, 0, 0, 20) for i in range(13)) + b"\x00"*(6*(42-13))
        chans_5 = b"\x00"*(6*42)
        send_expect(dev, ME_CHAN_CONFIG_REQ, ME_CHAN_CONFIG_CFM, chans_24 + chans_5 + struct.pack("<BB", 13, 0), "ME_CHAN_CONFIG")
        send_expect(dev, MM_START_REQ, MM_START_CFM, struct.pack("<IBBBxB3xI", 1, 0, 0, 0, 0, 0), "MM_START")

        # 3b. Verify fw_bin survived MM_START intact before jumping!
        for chk_off in range(0, len(fw_bin) - 3, 0x1000):
            rb = r32(dev, FW_BASE + chk_off)
            exp = struct.unpack_from("<I", fw_bin, chk_off)[0]
            if rb != exp:
                raise RuntimeError(f"SRAM 0x{FW_BASE+chk_off:08x} overwritten by ROM! got=0x{rb:08x} exp=0x{exp:08x}")
        print("Post-MM_START integrity check passed!")

        # 4. Call fw_entry at 0x00150001
        print("\n=== Calling C fw_entry (0x00150001) ===")
        dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", FW_BASE | 1, HOST_START_APP_FNCALL), expect_cfm=False)
        t0 = time.time()
        while time.time() - t0 < 1.0:
            try:
                rx = dev.bulk_in(2048, 200)
            except TimeoutError:
                continue
            if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
                rx_id, dest_id, src_id, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
                pl = rx[16:16 + rx_plen]
                if rx_id == 0x040E and len(pl) >= 4:
                    print(f"  DBG_START_APP_CFM ret=0x{struct.unpack_from('<I', pl, 0)[0]:08x}")
                elif rx_id == 0x0081:
                    print(f"  MM_GET_FW_VERSION_CFM: {pl.split(bytes([0]),1)[0].decode(errors='replace')!r}")

        st = [r32(dev, STATUS_ADDR + i*4) for i in range(8)]
        print(f"FW_STATUS: magic=0x{st[0]:08x} boot_cnt={st[1]} hook_hits={st[2]} msgid=0x{st[3]:04x} dest=0x{st[4]:04x} src=0x{st[5]:04x} rx={st[6]} tx={st[7]}")
    finally:
        dev.close()

if __name__ == "__main__":
    main()
