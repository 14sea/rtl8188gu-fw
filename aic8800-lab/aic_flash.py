#!/usr/bin/env python3
"""
Safe SPI Flash programmer for AIC8800DC via ROM0 Flash APIs.
Strictly whitelists only safe Flash regions:
  - 0x0800B000 .. 0x0800FFFF (20 KB empty gap)
  - 0x08200000 .. 0x083FCFFF (~2 MB upper virtual disk area)
Refuses to touch Bootloader (0x08000000..0x0800AFFF), WFFW (0x08010000..0x0803EFFF),
or Factory WIFI/CALI/USRC (0x083FD000..0x083FFFFF).
"""
import struct, sys, zlib
from keystone import Ks, KS_ARCH_ARM, KS_MODE_THUMB
from aic_mem import (
    AicUsb, DBG_MEM_READ_REQ, DBG_MEM_READ_CFM,
    DBG_START_APP_REQ, DBG_START_APP_CFM, HOST_START_APP_FNCALL,
    USB_TYPE_CFG_CMD_RSP,
)

STUB_ADDR   = 0x00150000
PARAM_ADDR  = 0x00150100
BUF_ADDR    = 0x00151000
CHUNK_SIZE  = 4096

SAFE_RANGES = [
    (0x0800B000, 0x08010000),
    (0x08200000, 0x083FD000),
]

def check_safe_range(addr, length):
    end = addr + length
    for s, e in SAFE_RANGES:
        if addr >= s and end <= e:
            return
    raise ValueError(f"REFUSED: Flash range 0x{addr:08x}..0x{end:08x} is outside safe whitelist!")

def wait_cfm(dev, expected_id, timeout_ms=3000):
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

def build_stub():
    ks = Ks(KS_ARCH_ARM, KS_MODE_THUMB)
    # Param block @ 0x00150100: [0]=op (0=erase, 1=write), [4]=flash_addr, [8]=len, [12]=sram_buf
    asm = """
        push {r4, r5, r6, lr}
        .short 0xb672
        ldr r4, =0x00150100
        ldr r5, [r4, #0]
        ldr r0, [r4, #4]
        ldr r1, [r4, #8]
        cmp r5, #0
        bne do_write
        ldr r3, =0x00004E35
        blx r3
        b done_op
    do_write:
        ldr r2, [r4, #12]
        ldr r3, =0x00005261
        blx r3
        mov r5, r0
        ldr r0, [r4, #4]
        ldr r1, [r4, #8]
        ldr r3, =0x00005EAD
        blx r3
        mov r0, r5
    done_op:
        .short 0xb662
        pop {r4, r5, r6, pc}
    """
    return bytes(ks.asm(asm, STUB_ADDR)[0])

def flash_program(dev, flash_addr, data: bytes):
    assert (flash_addr & 0xFFF) == 0, "flash_addr must be 4KB aligned"
    padded = data + b"\xFF" * ((4096 - len(data) % 4096) % 4096)
    check_safe_range(flash_addr, len(padded))

    gate = r32(dev, 0x00110FC8)
    assert gate == 0, f"BootROM write gate is locked ({gate}); reboot to BootROM first"

    stub = build_stub()
    stub_pad = stub + b"\x00" * ((4 - len(stub) % 4) % 4)
    dev.mem_block_write(STUB_ADDR, stub_pad)
    assert r32(dev, STUB_ADDR) == struct.unpack_from("<I", stub_pad, 0)[0]

    for off in range(0, len(padded), CHUNK_SIZE):
        sec_addr = flash_addr + off
        chunk = padded[off:off + CHUNK_SIZE]

        # 1. Erase 4KB sector
        dev.mem_write(PARAM_ADDR + 0, 0)
        dev.mem_write(PARAM_ADDR + 4, sec_addr)
        dev.mem_write(PARAM_ADDR + 8, CHUNK_SIZE)
        dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", STUB_ADDR | 1, HOST_START_APP_FNCALL), expect_cfm=False)
        ret, = struct.unpack_from("<I", wait_cfm(dev, DBG_START_APP_CFM), 0)
        assert ret == 0, f"flash_erase(0x{sec_addr:08x}) failed: ret={ret}"

        # 2. Upload 4KB to SRAM buffer (512B chunks)
        for boff in range(0, CHUNK_SIZE, 512):
            dev.mem_block_write(BUF_ADDR + boff, chunk[boff:boff + 512])

        # 3. Program 4KB sector + invalidate ICache
        dev.mem_write(PARAM_ADDR + 0, 1)
        dev.mem_write(PARAM_ADDR + 4, sec_addr)
        dev.mem_write(PARAM_ADDR + 8, CHUNK_SIZE)
        dev.mem_write(PARAM_ADDR + 12, BUF_ADDR)
        dev.send_cmd(DBG_START_APP_REQ, struct.pack("<II", STUB_ADDR | 1, HOST_START_APP_FNCALL), expect_cfm=False)
        ret, = struct.unpack_from("<I", wait_cfm(dev, DBG_START_APP_CFM), 0)
        assert ret == 0, f"flash_write(0x{sec_addr:08x}) failed: ret={ret}"

        # 4. Spot-check readback via XIP address
        for test_off in (0, 256, 1024, 4092):
            got = r32(dev, sec_addr + test_off)
            exp, = struct.unpack_from("<I", chunk, test_off)
            assert got == exp, f"Verify mismatch @ 0x{sec_addr+test_off:08x}: got=0x{got:08x} exp=0x{exp:08x}"
        print(f"  Programmed & verified 4KB @ 0x{sec_addr:08x} (crc32=0x{zlib.crc32(chunk):08x})")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: aic_flash.py <0xADDR> <file.bin | --test>")
        sys.exit(1)
    addr = int(sys.argv[1], 0)
    if sys.argv[2] == "--test":
        payload = b"AIC_XIP_TEST" + bytes(range(256)) * 15
    else:
        payload = open(sys.argv[2], "rb").read()
    dev = AicUsb(vid="2604", pid="0013")
    try:
        flash_program(dev, addr, payload)
    finally:
        dev.close()
