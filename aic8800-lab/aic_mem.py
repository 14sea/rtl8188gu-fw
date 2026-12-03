#!/usr/bin/env python3
"""
Minimal pure-Python USB protocol tool for AIC8800DC (368b:88e5) via Linux usbdevfs.
Implements DBG_MEM_READ_REQ, DBG_MEM_WRITE_REQ, DBG_MEM_BLOCK_WRITE_REQ, DBG_MEM_BLOCK_READ_REQ, DBG_START_APP_REQ.
"""
import ctypes as C
import glob
import os
import struct
import sys
import time

USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_RELEASEINTERFACE = 0x80045510
USBDEVFS_DISCONNECT = 0x5516
USBDEVFS_IOCTL = 0xC0105512

TASK_DBG = 1
DRV_TASK_ID = 100
LMAC_DBG = TASK_DBG << 10

DBG_MEM_READ_REQ        = LMAC_DBG + 0   # 0x0400
DBG_MEM_READ_CFM        = LMAC_DBG + 1   # 0x0401
DBG_MEM_WRITE_REQ       = LMAC_DBG + 2   # 0x0402
DBG_MEM_WRITE_CFM       = LMAC_DBG + 3   # 0x0403
DBG_MEM_BLOCK_WRITE_REQ = LMAC_DBG + 11  # 0x040B
DBG_MEM_BLOCK_WRITE_CFM = LMAC_DBG + 12  # 0x040C
DBG_START_APP_REQ       = LMAC_DBG + 13  # 0x040D
DBG_START_APP_CFM       = LMAC_DBG + 14  # 0x040E
DBG_MEM_MASK_WRITE_REQ  = LMAC_DBG + 17  # 0x0411
DBG_MEM_MASK_WRITE_CFM  = LMAC_DBG + 18  # 0x0412
DBG_MEM_BLOCK_READ_REQ  = LMAC_DBG + 35  # 0x0423
DBG_MEM_BLOCK_READ_CFM  = LMAC_DBG + 36  # 0x0424

HOST_START_APP_AUTO   = 1
HOST_START_APP_CUSTOM = 2
HOST_START_APP_REBOOT = 3
HOST_START_APP_FNCALL = 4
HOST_START_APP_DUMMY  = 5

USB_TYPE_CFG_CMD_RSP = 0x11

class BulkTransfer(C.Structure):
    _fields_ = [
        ("ep", C.c_uint),
        ("len", C.c_uint),
        ("timeout", C.c_uint),
        ("data", C.c_void_p),
    ]

USBDEVFS_BULK = 0xC0000000 | (C.sizeof(BulkTransfer) << 16) | (ord('U') << 8) | 2

LIBC = C.CDLL(None, use_errno=True)
LIBC.ioctl.argtypes = [C.c_int, C.c_ulong, C.c_void_p]

KNOWN_IDS = [("368b", "88e5"), ("2604", "0013"), ("a69c", "88dc")]

def find_usb_dev(vid=None, pid=None):
    targets = [(vid.lower(), pid.lower())] if (vid and pid) else KNOWN_IDS
    for tv, tp in targets:
        for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
            try:
                v = open(os.path.join(d, "idVendor")).read().strip().lower()
                p = open(os.path.join(d, "idProduct")).read().strip().lower()
                if v == tv and p == tp:
                    bus = int(open(os.path.join(d, "busnum")).read().strip())
                    dev = int(open(os.path.join(d, "devnum")).read().strip())
                    return f"/dev/bus/usb/{bus:03d}/{dev:03d}"
            except OSError:
                pass
    raise RuntimeError(f"USB device {targets} not found")

class AicUsb:
    def __init__(self, vid=None, pid=None, ep_out=0x02, ep_in=0x82):
        self.path = find_usb_dev(vid, pid)
        self.fd = os.open(self.path, os.O_RDWR)
        self.ep_out = ep_out
        self.ep_in = ep_in
        self.iface = C.c_int(0)
        class IoctlCmd(C.Structure):
            _fields_ = [("ifno", C.c_int), ("ioctl_code", C.c_int), ("data", C.c_void_p)]
        cmd = IoctlCmd(0, USBDEVFS_DISCONNECT, None)
        LIBC.ioctl(self.fd, USBDEVFS_IOCTL, C.byref(cmd))
        r = LIBC.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, C.byref(self.iface))
        if r < 0:
            e = C.get_errno()
            os.close(self.fd)
            raise OSError(e, f"claiminterface failed: {os.strerror(e)}")

    def close(self):
        LIBC.ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, C.byref(self.iface))
        os.close(self.fd)

    def bulk_out(self, data: bytes, timeout_ms=1000):
        buf = C.create_string_buffer(data, len(data))
        bt = BulkTransfer(self.ep_out, len(data), timeout_ms, C.cast(buf, C.c_void_p))
        r = LIBC.ioctl(self.fd, USBDEVFS_BULK, C.byref(bt))
        if r < 0:
            e = C.get_errno()
            raise OSError(e, f"bulk_out(ep=0x{self.ep_out:02x}) failed: {os.strerror(e)}")
        return r

    def bulk_in(self, size=2048, timeout_ms=1000):
        buf = C.create_string_buffer(size)
        bt = BulkTransfer(self.ep_in, size, timeout_ms, C.cast(buf, C.c_void_p))
        r = LIBC.ioctl(self.fd, USBDEVFS_BULK, C.byref(bt))
        if r < 0:
            e = C.get_errno()
            raise OSError(e, f"bulk_in(ep=0x{self.ep_in:02x}) failed: {os.strerror(e)}")
        return buf.raw[:r]

    def send_cmd(self, msg_id, param: bytes, expect_cfm=True, timeout_ms=1500, dest_id=None):
        lmac_len = 8 + len(param)
        usb_len = (lmac_len + 4) & 0x0FFF
        pkt = (
            struct.pack("<HBB", usb_len, USB_TYPE_CFG_CMD_RSP, 0) +
            struct.pack("<I", 0) +
            struct.pack("<HHHH", msg_id, (msg_id >> 10) if dest_id is None else dest_id, DRV_TASK_ID, len(param)) +
            param
        )
        self.bulk_out(pkt, timeout_ms)
        if not expect_cfm:
            return None
        for _ in range(8):
            rx = self.bulk_in(2048, timeout_ms)
            if len(rx) >= 16 and (rx[2] & 0x7F) == USB_TYPE_CFG_CMD_RSP:
                rx_id, _, _, rx_plen, rx_pat = struct.unpack_from("<HHHHI", rx, 4)
                return rx_id, rx[16:16+rx_plen]
        raise TimeoutError("No USB_TYPE_CFG_CMD_RSP received")

    def mem_read(self, addr):
        rx_id, payload = self.send_cmd(DBG_MEM_READ_REQ, struct.pack("<I", addr))
        if rx_id != DBG_MEM_READ_CFM or len(payload) < 8:
            raise RuntimeError(f"Unexpected CFM id=0x{rx_id:04x} len={len(payload)}")
        r_addr, r_val = struct.unpack_from("<II", payload, 0)
        return r_addr, r_val

    def mem_block_read(self, addr, size):
        out = bytearray()
        for off in range(0, size, 1024):
            chunk_sz = min(1024, size - off)
            rx_id, payload = self.send_cmd(DBG_MEM_BLOCK_READ_REQ, struct.pack("<II", addr + off, chunk_sz))
            if rx_id != DBG_MEM_BLOCK_READ_CFM or len(payload) < 8 + chunk_sz:
                raise RuntimeError(f"Block read unsupported/failed id=0x{rx_id:04x} len={len(payload)}")
            r_addr, r_sz = struct.unpack_from("<II", payload, 0)
            out.extend(payload[8:8 + chunk_sz])
        return bytes(out)

    def mem_write(self, addr, val):
        rx_id, payload = self.send_cmd(DBG_MEM_WRITE_REQ, struct.pack("<II", addr, val))
        if rx_id != DBG_MEM_WRITE_CFM:
            raise RuntimeError(f"Unexpected CFM id=0x{rx_id:04x}")
        return struct.unpack_from("<II", payload, 0) if len(payload) >= 8 else (addr, val)

    def mem_block_write(self, addr, data: bytes):
        if len(data) % 4 != 0:
            data = data + b"\x00" * (4 - len(data) % 4)
        for off in range(0, len(data), 1024):
            chunk = data[off:off+1024]
            payload = struct.pack("<II", addr + off, len(chunk)) + chunk
            rx_id, _ = self.send_cmd(DBG_MEM_BLOCK_WRITE_REQ, payload)
            if rx_id != DBG_MEM_BLOCK_WRITE_CFM:
                raise RuntimeError(f"Unexpected CFM id=0x{rx_id:04x}")

    def mem_mask_write(self, addr, mask, data):
        rx_id, _ = self.send_cmd(DBG_MEM_MASK_WRITE_REQ, struct.pack("<III", addr, mask, data))
        if rx_id != DBG_MEM_MASK_WRITE_CFM:
            raise RuntimeError(f"Unexpected CFM id=0x{rx_id:04x}")

    def start_app(self, boot_addr, boot_type=HOST_START_APP_FNCALL):
        return self.send_cmd(DBG_START_APP_REQ, struct.pack("<II", boot_addr, boot_type), expect_cfm=True)

if __name__ == "__main__":
    ep_pair = (0x02, 0x82)
    args = sys.argv[1:]
    if len(args) >= 2 and args[0] == "--ep1":
        ep_pair = (0x01, 0x81)
        args = args[1:]
    dev = AicUsb(ep_out=ep_pair[0], ep_in=ep_pair[1])
    try:
        cmd = args[0]
        if cmd == "read":
            addr = int(args[1], 0)
            cnt = int(args[2], 0) if len(args) > 2 else 1
            for i in range(cnt):
                a, v = dev.mem_read(addr + i * 4)
                print(f"0x{a:08x}: 0x{v:08x}")
        elif cmd == "bread":
            addr = int(args[1], 0)
            size = int(args[2], 0)
            data = dev.mem_block_read(addr, size)
            for off in range(0, len(data), 16):
                words = struct.unpack_from("<" + "I" * min(4, (len(data)-off)//4), data, off)
                print(f"0x{addr+off:08x}: " + " ".join(f"{w:08x}" for w in words))
        elif cmd == "dump":
            addr = int(args[1], 0)
            size = int(args[2], 0)
            out_path = args[3]
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            t0 = time.time()
            use_block = True
            try:
                _ = dev.mem_block_read(addr, min(64, size))
            except Exception as e:
                print(f"Block read unavailable ({e}), falling back to 4-byte mem_read")
                use_block = False
            with open(out_path, "wb") as f:
                if use_block:
                    for off in range(0, size, 1024):
                        chunk = dev.mem_block_read(addr + off, min(1024, size - off))
                        f.write(chunk)
                        if (off + len(chunk)) % 0x10000 == 0 or (off + len(chunk)) == size:
                            dt = time.time() - t0
                            print(f"dumped 0x{off+len(chunk):x}/{size:x} bytes in {dt:.1f}s", flush=True)
                else:
                    for off in range(0, size, 4):
                        _, v = dev.mem_read(addr + off)
                        f.write(struct.pack("<I", v))
                        if (off + 4) % 0x4000 == 0 or (off + 4) == size:
                            dt = time.time() - t0
                            print(f"dumped 0x{off+4:x}/{size:x} bytes in {dt:.1f}s", flush=True)
        elif cmd == "write":
            addr = int(args[1], 0)
            val = int(args[2], 0)
            a, v = dev.mem_write(addr, val)
            print(f"wrote 0x{a:08x} = 0x{v:08x}")
        else:
            print("Usage: aic_mem.py [--ep1] read|bread|dump|write ...")
    finally:
        dev.close()
