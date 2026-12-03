#!/usr/bin/env python3
import json, os, struct
from aic_mem import AicUsb, HOST_START_APP_DUMMY

LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory

FW_DIR = LAB + "/driver/src/USB/driver_fw/fw/aic8800DC"
TABLES = json.load(open(LAB + "/tables_8800dc.json"))

MM_RESET_REQ            = 0x0000
MM_RESET_CFM            = 0x0001
MM_VERSION_REQ          = 0x0004
MM_VERSION_CFM          = 0x0005
MM_SET_RF_CONFIG_REQ    = 0x0067
MM_SET_RF_CONFIG_CFM    = 0x0068
MM_SET_RF_CALIB_REQ     = 0x0069
MM_SET_RF_CALIB_CFM     = 0x006a
MM_SET_STACK_START_REQ  = 0x007b
MM_SET_STACK_START_CFM  = 0x007c
MM_GET_MAC_ADDR_REQ     = 0x0075
MM_GET_MAC_ADDR_CFM     = 0x0076
MM_GET_FW_VERSION_REQ   = 0x0080
MM_GET_FW_VERSION_CFM   = 0x0081

def upload_bin(dev, base_addr, path):
    data = open(path, "rb").read()
    for off in range(0, len(data), 512):
        dev.mem_block_write(base_addr + off, data[off:off+512])
    print(f"Uploaded {os.path.basename(path)} ({len(data)} bytes) -> 0x{base_addr:08x}")

def bringup_8800dc(dev):
    # 1. aicwf_usb_config
    _, v = dev.mem_read(0x40200024)
    if (v & 0xffff) == 0x119:
        dev.mem_write(0x40200028, 0x0021047e)
        dev.mem_write(0x40200024, 0x0000011d)
        print("Applied usbcfg_tbl")

    # 2. system_config_8800dc
    _, reg0 = dev.mem_read(0x40500000)
    chip_id = (reg0 >> 16) & 0xff
    chip_mcu_id = 1 if ((reg0 >> 25) & 1) == 0 else 0
    _, reg20 = dev.mem_read(0x00000020)
    chip_sub_id = reg20 & 0xff
    print(f"chip_id=0x{chip_id:02x}, chip_mcu_id={chip_mcu_id}, chip_sub_id={chip_sub_id}")

    # set_bbpll_config
    _, x = dev.mem_read(0x40500148)
    if x & 1:
        _, pll = dev.mem_read(0x40505010)
        if (pll >> 29) != 3:
            pll = (pll | (1 << 29) | (1 << 30)) & ~(1 << 31)
            dev.mem_write(0x40505010, pll)
            print("Updated bbpll 0x40505010")

    for addr, val in TABLES["syscfg_tbl_8800dc"]:
        dev.mem_write(addr, val)
    for addr, mask, val in TABLES["syscfg_tbl_masked_8800dc"]:
        if addr == 0:
            break
        if addr == 0x70001000 and chip_mcu_id == 0:
            mask |= (1 << 8) | (1 << 15)
            val |= (1 << 8) | (1 << 15)
        dev.mem_mask_write(addr, mask, val)
    print("Applied syscfg tables")

    # 3. rwnx_platform_on (chip_sub_id == 1)
    upload_bin(dev, 0x00180000, f"{FW_DIR}/fmacfw_patch_8800dc_u02.bin")

    # aicwf_patch_config_8800dc
    _, wifisetting_addr = dev.mem_read(0x10164)
    _, ldpc_addr = dev.mem_read(0x1016c)
    _, agc_addr = dev.mem_read(0x10170)
    _, txgain_addr = dev.mem_read(0x10174)
    print(f"cfg addrs: wifi=0x{wifisetting_addr:08x} ldpc=0x{ldpc_addr:08x} agc=0x{agc_addr:08x} txgain=0x{txgain_addr:08x}")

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

    tbl_data = open(f"{FW_DIR}/fmacfw_patch_tbl_8800dc_u02.bin", "rb").read()
    desc_base, = struct.unpack_from("<I", tbl_data, 0)
    dev.mem_block_write(desc_base, tbl_data[:128])
    for off in range(128, len(tbl_data), 8):
        a, val = struct.unpack_from("<II", tbl_data, off)
        dev.mem_write(a, val)
    print("Applied fmacfw_patch_tbl_8800dc_u02.bin")

    # aicwf_misc_ram_init_8800dc
    _, misc_addr = dev.mem_read(0x10178)
    for i in range(3):
        dev.mem_write(misc_addr + i * 4, 0)
    print(f"Cleared misc_ram @ 0x{misc_addr:08x}")

    # 4. wdt_config
    dev.mem_mask_write(0x4010300c, 1, 1)

    # 5. start_from_bootrom (HOST_START_APP_DUMMY = 5)
    rx_id, _ = dev.start_app(0x00150000, HOST_START_APP_DUMMY)
    print(f"start_app(0x00150000, DUMMY=5) -> CFM 0x{rx_id:04x}")

    # 6. MM_SET_STACK_START_REQ
    rx_id, pl = dev.send_cmd(MM_SET_STACK_START_REQ, struct.pack("<BBBB", 1, 0, 0, 0))
    print(f"MM_SET_STACK_START_CFM id=0x{rx_id:04x} data={pl.hex()}")

    # 7. MM_GET_FW_VERSION_REQ
    rx_id, pl = dev.send_cmd(MM_GET_FW_VERSION_REQ, b"")
    fw_ver = pl.split(b"\x00", 1)[0].decode(errors="replace")
    print(f"MM_GET_FW_VERSION_CFM id=0x{rx_id:04x} ver='{fw_ver}'")

    # 8. RF config + calib
    tx0 = struct.pack("<" + "I"*len(TABLES["wifi_txgain_table_24g_8800dcdw"]), *TABLES["wifi_txgain_table_24g_8800dcdw"])
    tx1 = struct.pack("<" + "I"*len(TABLES["wifi_txgain_table_24g_1_8800dcdw"]), *TABLES["wifi_txgain_table_24g_1_8800dcdw"])
    rx0 = struct.pack("<" + "I"*len(TABLES["wifi_rxgain_table_24g_20m_8800dcdw"]), *TABLES["wifi_rxgain_table_24g_20m_8800dcdw"])
    rx1 = struct.pack("<" + "I"*len(TABLES["wifi_rxgain_table_24g_40m_8800dcdw"]), *TABLES["wifi_rxgain_table_24g_40m_8800dcdw"])
    for ofst, sel, tbl in [(0, 1, tx0), (16, 1, tx1), (0, 0, rx0), (32, 0, rx1)]:
        pkt = struct.pack("<BBBB", sel, ofst, 16, 0) + tbl.ljust(256, b"\x00")
        rx_id, _ = dev.send_cmd(MM_SET_RF_CONFIG_REQ, pkt)
        assert rx_id == MM_SET_RF_CONFIG_CFM, f"rf_config cfm=0x{rx_id:04x}"
    print("MM_SET_RF_CONFIG_CFM OK x4")

    calib_pkt = struct.pack("<IIIIIBB2x", 0x0f8f, 0, 0x0c34c008, 0, 0x264203, 0, 0)
    rx_id, pl = dev.send_cmd(MM_SET_RF_CALIB_REQ, calib_pkt, timeout_ms=4000)
    print(f"MM_SET_RF_CALIB_CFM id=0x{rx_id:04x} len={len(pl)}")

    # 9. MM_RESET_REQ & MM_VERSION_REQ
    rx_id, _ = dev.send_cmd(MM_RESET_REQ, b"")
    print(f"MM_RESET_CFM id=0x{rx_id:04x}")

    rx_id, pl = dev.send_cmd(MM_VERSION_REQ, b"")
    v_lmac, v_mac1, v_mac2, v_phy1, v_phy2, feat, max_sta, max_vif = struct.unpack_from("<IIIIIIHB", pl, 0)
    print(f"MM_VERSION_CFM: lmac=0x{v_lmac:08x} machw1=0x{v_mac1:08x} phy1=0x{v_phy1:08x} features=0x{feat:08x} max_sta={max_sta} max_vif={max_vif}")

if __name__ == "__main__":
    dev = AicUsb()
    try:
        bringup_8800dc(dev)
    finally:
        dev.close()
