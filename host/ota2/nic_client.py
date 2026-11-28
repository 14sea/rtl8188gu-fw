#!/usr/bin/env python3
"""
Test client for the USB network bridge of the SDK test firmware (firmware/src/usb_nic.c).
It is a very small network host in user space: it sends and gets Ethernet frames on the two bulk endpoints of
the device (usbfs), as the Linux driver cdc_subset does. No kernel driver and no root are necessary.

  nic_client.py [--keep] [--vidpid 0bda:1a2b] [--expect-none] [--wifi Wifi.txt] [--forget-test Wifi.txt]
      --keep          do not send the "done" test frame at the end (the firmware then restarts after its time limit)
      --expect-none   check that the dongle has no WiFi configuration at the start
      --wifi FILE     set the WiFi name and password from FILE (as nic_cfg.py set) before the network tests.
                      Without it the dongle must connect by itself with the configuration in its flash.
      --forget-test FILE   after the network tests: remove the configuration (no connection, no ping answer),
                      then set it again from FILE (connection and ping again)

Steps: test frames ("ECHO") of different lengths for the USB side only; then through the bridge to the WiFi
network: DHCP (an address for this client), ARP for the gateway, ping to the gateway (also long frames), ping to
1.1.1.1, a DNS question to the DNS server of the network, a burst of pings for a transfer rate. Then the status
of the firmware and the "done" frame. Exit code 0: all good; 1: a check failed; 2: no device.
"""
import ctypes as C
import glob
import os
import random
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from rtl_modeswitch import USBDEVFS_CLAIMINTERFACE, USBDEVFS_RELEASEINTERFACE, bulk, ioctl   # noqa: E402

ETH_TEST = b"\x88\xb5"
MAC = bytes([0x02, 0x11, 0x22, 0x33, 0x44, 0x02])      # this client (locally administered address)
BCAST = b"\xff" * 6


def csum(data):
    if len(data) % 2:
        data += b"\0"
    s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def ip_str(b):
    return ".".join(str(x) for x in b)


class Nic:
    def __init__(self, vid, pid):
        for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
            try:
                if (open(d + "/idVendor").read().strip(), open(d + "/idProduct").read().strip()) == (vid, pid):
                    break
            except OSError:
                pass
        else:
            print("no %s:%s device in WSL" % (vid, pid))
            sys.exit(2)
        intf = sorted(glob.glob(d + "/*:*"))[0]
        self.ifnum = int(open(intf + "/bInterfaceNumber").read(), 16)
        self.cls = open(intf + "/bInterfaceClass").read().strip()
        eps = [int(open(e + "/bEndpointAddress").read(), 16) for e in glob.glob(intf + "/ep_*")]
        self.ep_in = [e for e in eps if e & 0x80][0]
        self.ep_out = [e for e in eps if not e & 0x80][0]
        node = "/dev/bus/usb/%03d/%03d" % (int(open(d + "/busnum").read()), int(open(d + "/devnum").read()))
        for attempt in range(50):
            try:
                self.fd = os.open(node, os.O_RDWR)
                break
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.2)
        for attempt in range(60):       # the udev mode switch script has the interface for some seconds
            try:
                ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, C.byref(C.c_uint(self.ifnum)))
                break
            except OSError:
                if attempt == 59:
                    raise
                time.sleep(0.3)
        print("device %s: interface class %s, endpoints out %#04x in %#04x" % (node, self.cls, self.ep_out, self.ep_in))
        self.ip = self.gw = self.dns = self.gw_mac = None
        self.ident = random.randrange(1, 0xFFFF)

    def close(self):
        try:
            ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, C.byref(C.c_uint(self.ifnum)))
        except OSError:
            pass
        os.close(self.fd)

    def send(self, frame):
        if len(frame) < 60:
            frame = frame.ljust(60, b"\0")
        if len(frame) % 512 == 0:       # as usbnet: no transfer that ends with a full packet
            frame += b"\0"
        bulk(self.fd, self.ep_out, frame, 2000)

    def recv(self, timeout):
        """One frame, or None after the timeout (seconds)."""
        try:
            return bulk(self.fd, self.ep_in, 2048, max(1, int(timeout * 1000)))
        except OSError as e:
            if e.errno == 110:
                return None
            raise

    def wait(self, match, timeout):
        """The first frame for which match(frame) is not None, within the timeout. Returns that value or None."""
        end = time.time() + timeout
        while time.time() < end:
            f = self.recv(end - time.time())
            if f is None:
                return None
            r = match(f)
            if r is not None:
                return r
        return None

    def drain(self):
        n = 0
        while self.recv(0.3) is not None:
            n += 1
        return n

    # --- test frames -------------------------------------------------------------------------------------
    def test(self, word, payload=b"", timeout=2.0):
        self.send(BCAST + MAC + ETH_TEST + word + payload)
        return self.wait(lambda f: f if f[12:14] == ETH_TEST and f[14:18] == word and f[:6] == MAC else None, timeout)

    def status(self):
        f = self.test(b"STAT")
        if f is None or len(f) < 18 + 72:
            return None
        k = ("from_host", "to_wlan", "wlan_fail", "from_wlan", "to_host", "host_drop", "counts", "irq_host", "ping_out",
             "ping_in", "heap", "ticks", "wlan_running")
        d = dict(zip(k, struct.unpack_from("<13I", f, 18)))
        c = d.pop("counts")
        d["dhcp"], d["arp_out"], d["arp_in"] = c & 0xFF, c >> 8 & 0xFF, c >> 16 & 0xFF
        w = d["wlan_running"]
        d["wlan_running"], d["wifi_state"], d["no_link_drops"] = w & 0xFF, w >> 8 & 0xFF, w >> 16
        d["first_lengths"] = list(struct.unpack_from("<8H", f, 70))
        d["firmware_ip"] = ip_str(f[86:90])
        d["station_mac"] = f[6:12].hex(":")
        return d

    # --- IPv4 --------------------------------------------------------------------------------------------
    def ipv4(self, dst_mac, src_ip, dst_ip, proto, payload):
        self.ident = (self.ident + 1) & 0xFFFF
        h = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), self.ident, 0, 64, proto, 0, src_ip, dst_ip)
        h = h[:10] + struct.pack("!H", csum(h)) + h[12:]
        return dst_mac + MAC + b"\x08\x00" + h + payload

    def udp(self, dst_mac, src_ip, dst_ip, sport, dport, data):
        u = struct.pack("!HHHH", sport, dport, 8 + len(data), 0) + data
        pseudo = src_ip + dst_ip + struct.pack("!BBH", 0, 17, len(u))
        c = csum(pseudo + u) or 0xFFFF
        return self.ipv4(dst_mac, src_ip, dst_ip, 17, u[:6] + struct.pack("!H", c) + u[8:])

    def dhcp(self):
        xid = random.randrange(1 << 32)

        def packet(msg_type, extra=b""):
            b = struct.pack("!BBBBIHH4s4s4s4s16s", 1, 1, 6, 0, xid, 0, 0, bytes(4), bytes(4), bytes(4), bytes(4), MAC.ljust(16, b"\0"))
            b += bytes(192) + b"\x63\x82\x53\x63" + bytes([53, 1, msg_type]) + extra + bytes([55, 3, 1, 3, 6, 255])
            return self.udp(BCAST, bytes(4), BCAST[:4], 68, 67, b.ljust(300, b"\0"))

        def reply(want):
            def m(f):
                if f[12:14] != b"\x08\x00" or f[23] != 17:
                    return None
                ihl = (f[14] & 15) * 4
                u = 14 + ihl
                if struct.unpack_from("!HH", f, u) != (67, 68):
                    return None
                b = f[u + 8:]
                if len(b) < 240 or b[0] != 2 or struct.unpack_from("!I", b, 4)[0] != xid or b[28:34] != MAC:
                    return None
                opts, i = {}, 240
                while i < len(b) and b[i] != 255:
                    if b[i] == 0:
                        i += 1
                        continue
                    opts[b[i]] = b[i + 2:i + 2 + b[i + 1]]
                    i += 2 + b[i + 1]
                if opts.get(53) != bytes([want]):
                    return None
                return b[16:20], opts, f[:6]
            return m

        for attempt in range(3):
            self.send(packet(1))
            offer = self.wait(reply(2), 4)
            if offer:
                break
        else:
            return "no DHCP offer"
        yiaddr, opts, dst = offer
        self.send(packet(3, bytes([50, 4]) + yiaddr + bytes([54, 4]) + opts.get(54, bytes(4))))
        ack = self.wait(reply(5), 4)
        if not ack:
            return "offer of %s, but no DHCP ack" % ip_str(yiaddr)
        self.ip, opts = ack[0], ack[1]
        self.gw = opts.get(3, bytes(4))[:4]
        self.dns = opts.get(6, bytes(4))[:4]
        self.mask = opts.get(1, bytes(4))
        self.dhcp_dst = dst
        return None

    def arp(self, ip, timeout=2.0):
        req = BCAST + MAC + b"\x08\x06" + struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1) + MAC + self.ip + bytes(6) + ip
        for attempt in range(3):
            self.send(req)
            r = self.wait(lambda f: f[22:28] if f[12:14] == b"\x08\x06" and f[20:22] == b"\x00\x02" and f[28:32] == ip
                          and f[38:42] == self.ip else None, timeout)
            if r:
                return r
        return None

    def answer_arp(self, f):
        """Answer an ARP request for our address (the gateway asks before it sends to a new host)."""
        if f[12:14] == b"\x08\x06" and f[20:22] == b"\x00\x01" and self.ip and f[38:42] == self.ip:
            self.send(f[6:12] + MAC + b"\x08\x06" + struct.pack("!HHBBH", 1, 0x0800, 6, 4, 2) + MAC + self.ip + f[22:28] + f[28:32])

    def ping(self, dst_ip, size=56, timeout=2.0, seq=1):
        """size = ICMP data bytes. Returns the time in ms, or None."""
        data = bytes((i * 7 + seq) & 0xFF for i in range(size))
        icmp = struct.pack("!BBHHH", 8, 0, 0, 0x4321, seq) + data
        icmp = icmp[:2] + struct.pack("!H", csum(icmp)) + icmp[4:]
        t0 = time.time()
        self.send(self.ipv4(self.gw_mac, self.ip, dst_ip, 1, icmp))

        def m(f):
            self.answer_arp(f)
            if f[12:14] != b"\x08\x00" or f[23] != 1 or f[26:30] != dst_ip or f[30:34] != self.ip:
                return None
            i = 14 + (f[14] & 15) * 4
            total = struct.unpack_from("!H", f, 16)[0]
            body = f[i:14 + total]
            if body[0] != 0 or struct.unpack_from("!HH", body, 4) != (0x4321, seq):
                return None
            return (time.time() - t0) * 1000 if body[8:] == data else -1.0
        return self.wait(m, timeout)

    def dns_query(self, name, timeout=3.0):
        tid = random.randrange(1 << 16)
        q = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0) + b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0\0\1\0\1"
        self.send(self.udp(self.gw_mac, self.ip, self.dns, 40000 + tid % 1000, 53, q))

        def m(f):
            self.answer_arp(f)
            if f[12:14] != b"\x08\x00" or f[23] != 17 or f[30:34] != self.ip:
                return None
            u = 14 + (f[14] & 15) * 4
            if struct.unpack_from("!H", f, u)[0] != 53 or struct.unpack_from("!H", f, u + 8)[0] != tid:
                return None
            return struct.unpack_from("!HH", f, u + 8 + 2)[0] & 15, struct.unpack_from("!H", f, u + 8 + 6)[0]
        return self.wait(m, timeout)


def main(argv):
    keep = "--keep" in argv
    vid, pid = (argv[argv.index("--vidpid") + 1] if "--vidpid" in argv else "0bda:1a2b").split(":")
    good = True

    def check(what, cond, detail=""):
        nonlocal good
        print("  %-4s %s%s" % ("ok" if cond else "FAIL", what, (": " + detail) if detail else ""))
        good = good and bool(cond)

    n = Nic(vid, pid)
    try:
        n.drain()
        st = n.status()
        check("status from the firmware", st is not None, "station MAC %s, firmware IP %s, WiFi running %s"
              % (st["station_mac"], st["firmware_ip"], st["wlan_running"]) if st else "")
        if st is None:
            return 1
        print("       lengths of the first host frames as the firmware got them: %s" % st["first_lengths"])
        for size in (60, 511, 512, 513, 1023, 1024, 1025, 1514):
            body = bytes((i * 3 + size) & 0xFF for i in range(size - 18))
            f = n.test(b"ECHO", body)
            okay = f is not None and f[18:size] == body and len(f) in (size, size + 1)
            check("test frame of %d bytes comes back" % size, okay,
                  "no answer" if f is None else "%d bytes%s" % (len(f), "" if okay else ", data differs"))

        import nic_cfg

        class Ctl:                              # the control frames of nic_cfg.py on this connection
            def request(self, word, payload=b"", timeout=3.0):
                return n.test(word, payload, timeout)
        ctl = Ctl()

        def wait_state(want, timeout):
            end, s = time.time() + timeout, None
            while time.time() < end:
                s = nic_cfg.get(ctl)
                if s and s["state"] == want:
                    break
                time.sleep(0.5)
            return s

        def set_wifi(path):
            ssid, password = nic_cfg.parse(path)
            s, p = ssid.encode(), password.encode()
            f = ctl.request(b"WSET", bytes([len(s), len(p)]) + s + p, 5.0)
            check("WiFi configuration stored in the dongle", f is not None and f[18] == 0,
                  "no answer" if f is None else "SSID %d bytes, password %d bytes, result %d" % (len(s), len(p), f[18]))

        def state_text(s):
            return "no answer" if s is None else nic_cfg.STATE.get(s["state"], str(s["state"])) + \
                (", name of %d bytes" % len(s["ssid"].encode()) if s["ssid"] else "") + (", %d dBm" % s["rssi"] if s["state"] == 5 else "")

        s0 = nic_cfg.get(ctl)
        print("       WiFi state at the start: %s" % state_text(s0))
        if "--expect-none" in argv:
            check("no WiFi configuration at the start", s0 is not None and s0["state"] == 0)
        if "--wifi" in argv:
            set_wifi(argv[argv.index("--wifi") + 1])
        t0 = time.time()
        s1 = wait_state(5, 40)
        check("WiFi connected", s1 is not None and s1["state"] == 5, "%s, %.1f s" % (state_text(s1), time.time() - t0))

        err = n.dhcp()
        check("DHCP through the bridge", err is None, err or "address %s, gateway %s, DNS %s, mask %s; answer sent to %s"
              % (ip_str(n.ip), ip_str(n.gw), ip_str(n.dns), ip_str(n.mask), n.dhcp_dst.hex(":")))
        if err is None:
            n.gw_mac = n.arp(n.gw)
            check("ARP for the gateway", n.gw_mac is not None, n.gw_mac.hex(":") if n.gw_mac else "no answer")
        if n.gw_mac:
            times = [n.ping(n.gw, seq=i) for i in range(1, 6)]
            got = [t for t in times if t is not None and t >= 0]
            check("ping to the gateway", len(got) >= 4, "%d of 5 answers%s" % (len(got), ", %.1f ms (smallest)" % min(got) if got else ""))
            for size in (470, 1000, 1472):
                t = n.ping(n.gw, size=size, seq=100 + size)
                check("ping with %d data bytes (frame of %d bytes)" % (size, size + 42), t is not None and t >= 0,
                      "no answer" if t is None else "data differs" if t < 0 else "%.1f ms" % t)
            times = [n.ping(bytes([1, 1, 1, 1]), seq=200 + i, timeout=3) for i in range(3)]
            got = [t for t in times if t is not None and t >= 0]
            check("ping to 1.1.1.1", len(got) >= 2, "%d of 3 answers%s" % (len(got), ", %.1f ms (smallest)" % min(got) if got else ""))
            r = n.dns_query("example.com")
            check("DNS question to %s" % ip_str(n.dns), r is not None and r[0] == 0 and r[1] > 0,
                  "no answer" if r is None else "result code %d, %d answers" % r)
            t0, okay = time.time(), 0
            for i in range(100):
                t = n.ping(n.gw, size=1400, seq=1000 + i, timeout=1)
                okay += t is not None and t >= 0
                if i == 4 and okay == 0:        # nothing comes back: do not wait 100 s
                    break
            dt = time.time() - t0
            check("100 pings with 1400 data bytes", okay >= 95, "%d answers in %.2f s = %.0f KB/s in each direction"
                  % (okay, dt, okay * 1442 / 1024 / dt))
        if "--forget-test" in argv and n.gw_mac:
            f = ctl.request(b"WDEL")
            s2 = wait_state(0, 8)
            check("configuration removed", f is not None and s2 is not None and s2["state"] == 0, state_text(s2))
            t = n.ping(n.gw, seq=3000, timeout=2)
            check("no ping answer without the configuration", t is None)
            set_wifi(argv[argv.index("--forget-test") + 1])
            s3 = wait_state(5, 40)
            check("WiFi connected again", s3 is not None and s3["state"] == 5, state_text(s3))
            times = [n.ping(n.gw, seq=3100 + i) for i in range(5)]
            got = [t for t in times if t is not None and t >= 0]
            check("ping to the gateway again", len(got) >= 3, "%d of 5 answers" % len(got))
        st = n.status()
        if st:
            print("firmware status: " + ", ".join("%s %s" % kv for kv in st.items() if kv[0] not in ("first_lengths", "station_mac")))
            check("no frame lost in the firmware while connected", st["host_drop"] == 0 and st["wlan_fail"] == 0)
        if not keep:
            n.send(BCAST + MAC + ETH_TEST + b"DONE")
    finally:
        n.close()
    print("RESULT: %s" % ("all good" if good else "FAILED"))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
