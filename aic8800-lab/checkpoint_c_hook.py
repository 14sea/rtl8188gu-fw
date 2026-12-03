#!/usr/bin/env python3
import struct, time
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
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

HOOK_SLOT    = 0x00110AC8
ORIG_FN      = 0x0002BB29
TRIGGER_ADDR = 0x00150000
HOOK_ADDR    = 0x00150080
STATE_ADDR   = 0x00151000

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

def w32(dev, addr, val):
    dev.send_cmd(DBG_MEM_WRITE_REQ, struct.pack("<II", addr, val), expect_cfm=False)
    wait_cfm(dev, DBG_MEM_WRITE_CFM)

ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)

asm_trigger = """
    push {r4, lr}
    ldr r4, =0x00151000
    ldr r0, [r4]
    adds r0, #1
    str r0, [r4]
    ldr r0, =0xC0DEC0DE
    str r0, [r4, #4]

    ldr r0, =0x00110AC8
    ldr r1, =0x00150081
    str r1, [r0]

    movs r0, #4
    movs r1, #0
    movs r2, #12
    movs r3, #0
    ldr r4, =0x00034811
    blx r4
    ldr r4, =0x00034871
    blx r4

    movs r0, #0x80
    movs r1, #0
    movs r2, #12
    movs r3, #0
    ldr r4, =0x00034811
    blx r4
    ldr r4, =0x00034871
    blx r4

    ldr r0, =0xA1C8800D
    pop {r4, pc}
"""

asm_hook = """
    push {r0, r1, r2, r3}
    ldr r0, =0x00151000
    ldr r1, [r0, #8]
    adds r1, #1
    str r1, [r0, #8]
    ldr r1, [sp, #0]
    str r1, [r0, #12]
    ldr r1, [sp, #8]
    str r1, [r0, #16]
    ldr r1, [sp, #12]
    str r1, [r0, #20]
    pop {r0, r1, r2, r3}
    ldr r12, =0x0002BB29
    bx r12
"""

trig_bin = bytes(ks.asm(asm_trigger, TRIGGER_ADDR)[0])
hook_bin = bytes(ks.asm(asm_hook, HOOK_ADDR)[0])
print(f"Assembled trigger={len(trig_bin)}B @ 0x{TRIGGER_ADDR:08x}, hook={len(hook_bin)}B @ 0x{HOOK_ADDR:08x}")

dev = AicUsb(vid="2604", pid="0013")
try:
    gate = r32(dev, 0x00110FC8)
    print(f"Initial DBG_MEM_WRITE gate [0x00110fc8] = {gate}")
    assert gate == 0, "Expected unlocked BootROM (gate == 0)"

    # Step 1: syscfg + PHY tables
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

    # Step 2: Upload Thumb payloads BEFORE HOST_START_APP_DUMMY
    for off in range(0, 0x20, 4):
        w32(dev, STATE_ADDR + off, 0)
    dev.mem_block_write(TRIGGER_ADDR, trig_bin)
    dev.mem_block_write(HOOK_ADDR, hook_bin)

    # Step 3: Start ROM FullMAC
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

    # Verify 0x00150000 and 0x00150080 survived MM_START intact
    rb_trig = r32(dev, TRIGGER_ADDR)
    rb_hook = r32(dev, HOOK_ADDR)
    exp_trig = struct.unpack_from("<I", trig_bin, 0)[0]
    exp_hook = struct.unpack_from("<I", hook_bin, 0)[0]
    print(f"Post-MM_START verify: trig=0x{rb_trig:08x} (exp 0x{exp_trig:08x}), hook=0x{rb_hook:08x} (exp 0x{exp_hook:08x})")
    assert rb_trig == exp_trig and rb_hook == exp_hook

    # Step 4: Execute 0x00150001 via FNCALL
    print("\n=== Executing on-chip Thumb code at 0x00150001 ===")
    dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", TRIGGER_ADDR | 1, HOST_START_APP_FNCALL), expect_cfm=False)

    t0 = time.time()
    while time.time() - t0 < 1.2:
        try:
            rx = dev.bulk_in(2048, 200)
        except TimeoutError:
            continue
        if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
            rx_id, dest_id, src_id, rx_plen, _ = struct.unpack_from("<HHHHI", rx, 4)
            pl = rx[16:16 + rx_plen]
            print(f"  [EP2 IN] msg_id=0x{rx_id:04x} dest=0x{dest_id:04x} src=0x{src_id:04x} len={rx_plen} data={pl.hex()}")
            if rx_id == 0x040E and len(pl) >= 4:
                ret_val, = struct.unpack_from("<I", pl, 0)
                print(f"    -> DBG_START_APP_CFM ret=0x{ret_val:08x}")
            elif rx_id == 0x0005 and len(pl) >= 24:
                lmac, machw1, machw2, phy1, phy2, feat, msta, mvif = struct.unpack_from("<IIIIIIBB", pl, 0)
                print(f"    -> MM_VERSION_CFM: lmac=0x{lmac:08x} machw1=0x{machw1:08x} phy1=0x{phy1:08x} feat=0x{feat:08x} sta={msta} vif={mvif}")
            elif rx_id == 0x0081:
                txt = pl.split(b"\x00", 1)[0].decode(errors="replace")
                print(f"    -> MM_GET_FW_VERSION_CFM: {txt!r}")

    vals = [r32(dev, STATE_ADDR + off) for off in range(0, 24, 4)]
    hook_slot_now = r32(dev, HOOK_SLOT)
    print("State @ 0x00151000..0x00151014:")
    print(f"  call_count={vals[0]} magic=0x{vals[1]:08x} hook_hits={vals[2]} msgid=0x{vals[3]:04x} dest=0x{vals[4]:04x} src=0x{vals[5]:04x}")
    print(f"  hook_slot [0x{HOOK_SLOT:08x}] = 0x{hook_slot_now:08x}")
finally:
    dev.close()
