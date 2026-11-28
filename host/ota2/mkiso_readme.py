#!/usr/bin/env python3
"""
Add one small file (README.txt, <= 2048 bytes) to the dongle's CD image without moving anything else.

  mkiso_readme.py ORIG.iso README.txt NEW.iso

The image has no free sector (Setup.exe goes to the last one), so the file data goes into sector 15, the last sector of
the ISO 9660 system area (sectors 0-15, all zero here and not read by CD readers). A directory record is added to the
primary root directory (sector 23, name README.TXT) and to the Joliet root directory (sector 24, name README.txt),
in sorted order, as a copy of the AUTORUN.INF record with a new name, extent and size. Nothing else changes.
"""
import struct
import sys

SECTOR = 2048
DATA_SECTOR = 15


def records(sec):
    out, i = [], 0
    while i < len(sec) and sec[i]:
        out.append(bytes(sec[i:i + sec[i]]))
        i += sec[i]
    return out


def name(rec):
    return rec[33:33 + rec[32]]


def make(template, new_name, extent, size):
    n = len(new_name)
    head = bytearray(template[:33])
    head[2:10] = struct.pack("<I", extent) + struct.pack(">I", extent)
    head[10:18] = struct.pack("<I", size) + struct.pack(">I", size)
    head[32] = n
    rec = bytes(head) + new_name + (b"\0" if (33 + n) % 2 else b"")
    return bytes([len(rec)]) + rec[1:]


def add(sec, new_name, extent, size, template_name):
    recs = records(sec)
    if any(name(r) == new_name for r in recs):
        raise SystemExit("%r is already there" % new_name)
    tmpl = next(r for r in recs if name(r) == template_name)
    new = make(tmpl, new_name, extent, size)
    files = sorted(recs[2:] + [new], key=name)          # first two records are "." and ".."
    body = b"".join(recs[:2] + files)
    if len(body) > SECTOR:
        raise SystemExit("directory sector is full")
    return body + bytes(SECTOR - len(body))


def main(orig, readme, out):
    iso = bytearray(open(orig, "rb").read())
    data = open(readme, "rb").read()
    if len(data) > SECTOR:
        raise SystemExit("README must fit in one sector (2048 bytes)")
    sec = lambda n: iso[n * SECTOR:(n + 1) * SECTOR]
    pvd, svd = sec(16), sec(17)
    assert pvd[1:6] == b"CD001" and pvd[0] == 1 and svd[0] == 2 and svd[88:91] == b"%/E", "unexpected volume descriptors"
    proot = struct.unpack_from("<I", pvd, 158)[0]
    jroot = struct.unpack_from("<I", svd, 158)[0]
    assert (proot, jroot) == (23, 24), (proot, jroot)
    if sec(DATA_SECTOR) != bytes(SECTOR):
        raise SystemExit("sector %d is not empty" % DATA_SECTOR)
    iso[DATA_SECTOR * SECTOR:DATA_SECTOR * SECTOR + len(data)] = data
    iso[23 * SECTOR:24 * SECTOR] = add(sec(23), b"README.TXT", DATA_SECTOR, len(data), b"AUTORUN.INF")
    iso[24 * SECTOR:25 * SECTOR] = add(sec(24), "README.txt".encode("utf-16-be"), DATA_SECTOR, len(data),
                                       "Autorun.inf".encode("utf-16-be"))
    open(out, "wb").write(iso)
    print("wrote %s (%d bytes); changed sectors: %d, 23, 24" % (out, len(iso), DATA_SECTOR))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
