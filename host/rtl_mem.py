#!/usr/bin/env python3
"""
Access to the internal bus of an RTL8188GU (= RTL8710BU, Ameba-Z: Cortex-M4 + WLAN) in WiFi mode (0bda:b711).

The rtl8xxxu driver reaches the M4 bus with "indirect" register access (rtl8710b_indirect_read32):
  write32(0x80f8, addr); write32(0x806c, 0x83000000); poll 0x806c bit 31; read32(0x809c)
Register access itself is the Realtek vendor control request 0x05 (0xc0 read / 0x40 write, wValue = register).
The command line only reads. bus_write32() (the 0x84000000 write sequence) is for other tools, e.g. hook_test.py.

  rtl_mem.py r32 ADDR [COUNT]            print COUNT 32-bit words from ADDR (hex)
  rtl_mem.py dump ADDR LEN FILE          read LEN bytes from ADDR into FILE (continues a partial FILE)

Example: SPI flash is memory-mapped (XIP) at 0x08000000 on Ameba-Z: rtl_mem.py r32 0x08000000 16
While it runs, the kernel driver is detached from the interface (WiFi drops); it is given back at the end.
Needs read/write access to /dev/bus/usb/BBB/DDD (root, or the udev rule from install.sh). Linux x86-64 only.
With more than one 0bda:b711 device the tools stop: then set RTL_USB_DEV to the sysfs name of the dongle
(for example RTL_USB_DEV=1-1; the names are in the message). A write must not go to the wrong dongle.
"""
import ctypes as C
import fcntl
import glob
import os
import struct
import sys
import time

USBDEVFS_CONTROL = 0xC0185500
USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_RELEASEINTERFACE = 0x80045510
USBDEVFS_IOCTL = 0xC0105512
USBDEVFS_DISCONNECT = 0x5516
USBDEVFS_CONNECT = 0x5517

REG_INDIRECT_CTRL = 0x806c       # REG_EFUSE_INDIRECT_CTRL_8710B (0x6c | 0x8000)
REG_INDIRECT_DATA = 0x809c       # REG_USB_HOST_INDIRECT_DATA_8710B
REG_INDIRECT_ADDR = 0x80f8       # REG_USB_HOST_INDIRECT_ADDR_8710B
NORMAL_REG_READ = 0x83000000
NORMAL_REG_WRITE = 0x84000000

LIBC = C.CDLL(None, use_errno=True)
LIBC.ioctl.argtypes = [C.c_int, C.c_ulong, C.c_void_p]


def ioctl(fd, req, buf):
    r = LIBC.ioctl(fd, req, buf)
    if r < 0:
        e = C.get_errno()
        raise OSError(e, os.strerror(e))
    return r


class Dongle:
    def __enter__(self):
        found = []
        for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
            try:
                if (open(d + "/idVendor").read().strip(), open(d + "/idProduct").read().strip()) == ("0bda", "b711"):
                    found.append(d)
            except OSError:
                pass
        want = os.environ.get("RTL_USB_DEV")
        if want:
            found = [d for d in found if os.path.basename(d) == want]
            if not found:
                sys.exit("no 0bda:b711 at RTL_USB_DEV=%s" % want)
        if not found:
            sys.exit("no 0bda:b711 (RTL8188GU in WiFi mode) found")
        if len(found) > 1:
            sys.exit("%d devices 0bda:b711 (%s): set RTL_USB_DEV to the one to use"
                     % (len(found), " ".join(os.path.basename(d) for d in found)))
        d = found[0]
        node = "/dev/bus/usb/%03d/%03d" % (int(open(d + "/busnum").read()), int(open(d + "/devnum").read()))
        for attempt in range(50):        # a new device node gets its udev permissions a little later
            try:
                self.fd = os.open(node, os.O_RDWR)
                break
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.2)
        try:                            # take interface 0 from rtl8xxxu so it does not use the indirect registers too
            ioctl(self.fd, USBDEVFS_IOCTL, C.create_string_buffer(struct.pack("iiP", 0, USBDEVFS_DISCONNECT, 0), 16))
        except OSError:
            pass
        fcntl.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, struct.pack("I", 0))
        self.buf = C.create_string_buffer(4)
        return self

    def __exit__(self, *exc):
        try:
            fcntl.ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, struct.pack("I", 0))
            ioctl(self.fd, USBDEVFS_IOCTL, C.create_string_buffer(struct.pack("iiP", 0, USBDEVFS_CONNECT, 0), 16))
        except OSError:
            pass
        os.close(self.fd)

    def _ctrl(self, rtype, reg, data=None):
        if data is not None:
            self.buf.raw = struct.pack("<I", data)
        # struct usbdevfs_ctrltransfer { u8 type, req; u16 value, index, length; u32 timeout; void *data; }
        t = struct.pack("BBHHHIxxxxQ", rtype, 0x05, reg, 0, 4, 1000, C.addressof(self.buf))
        for attempt in range(4):        # usbip sometimes drops one transfer; a register access can be repeated
            try:
                ioctl(self.fd, USBDEVFS_CONTROL, C.create_string_buffer(t, len(t)))
                break
            except OSError as e:
                if e.errno != 110 or attempt == 3:
                    raise
                time.sleep(0.2)
                if data is not None:
                    self.buf.raw = struct.pack("<I", data)
        return struct.unpack("<I", self.buf.raw)[0]

    def reg_read32(self, reg):
        return self._ctrl(0xC0, reg)

    def reg_write32(self, reg, val):
        self._ctrl(0x40, reg, val)

    def bus_read32(self, addr):
        if addr & 3:
            raise ValueError("address not 4-aligned")
        self.reg_write32(REG_INDIRECT_ADDR, addr)
        self.reg_write32(REG_INDIRECT_CTRL, NORMAL_REG_READ)
        for _ in range(255):
            if not self.reg_read32(REG_INDIRECT_CTRL) & 0x80000000:
                return self.reg_read32(REG_INDIRECT_DATA)
        raise TimeoutError("indirect read of 0x%08x did not finish" % addr)

    def bus_write32(self, addr, val):
        """Write one word on the M4 bus (rtl8710b_indirect_write32). Used by other tools; this CLI has no write command."""
        if addr & 3:
            raise ValueError("address not 4-aligned")
        self.reg_write32(REG_INDIRECT_ADDR, addr)
        self.reg_write32(REG_INDIRECT_DATA, val)
        self.reg_write32(REG_INDIRECT_CTRL, NORMAL_REG_WRITE)
        for _ in range(255):
            if not self.reg_read32(REG_INDIRECT_CTRL) & 0x80000000:
                return
        raise TimeoutError("indirect write of 0x%08x did not finish" % addr)


def main(argv):
    if len(argv) >= 2 and argv[0] == "r32":
        addr, count = int(argv[1], 0), int(argv[2], 0) if len(argv) > 2 else 1
        with Dongle() as d:
            for i in range(0, count, 4):
                words = [d.bus_read32(addr + 4 * j) for j in range(i, min(i + 4, count))]
                raw = b"".join(struct.pack("<I", w) for w in words)
                print("%08x: %s  %s" % (addr + 4 * i, " ".join("%08x" % w for w in words),
                                        "".join(chr(c) if 32 <= c < 127 else "." for c in raw)))
        return 0
    if len(argv) == 4 and argv[0] == "dump":
        addr, length, path = int(argv[1], 0), int(argv[2], 0), argv[3]
        done = os.path.getsize(path) & ~3 if os.path.exists(path) else 0
        t0, n0 = time.time(), done
        with Dongle() as d, open(path, "r+b" if done else "wb") as f:
            f.seek(done)
            f.truncate()
            while done < length:
                chunk = b"".join(struct.pack("<I", d.bus_read32(addr + done + 4 * j)) for j in range(256))
                f.write(chunk[:length - done])
                done += len(chunk)
                if done % 0x4000 == 0 or done >= length:
                    rate = (done - n0) / max(time.time() - t0, 1e-3)
                    print("\r0x%08x  %d/%d bytes  %.1f KB/s  ETA %d s   " % (addr + done, min(done, length), length,
                          rate / 1024, (length - done) / max(rate, 1)), end="", flush=True)
        print()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
