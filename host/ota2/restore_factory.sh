#!/bin/bash
# Put the flash of the dongle back to the factory backup (all that the tests changed):
#   restore_factory.sh BACKUP.bin BUSID
# 1. sector 0x7000 (WiFi configuration of the network bridge firmware) back to 0xFF
# 2. 0x10000..0x1FFFFF (the driver CD: length word and ISO image; our test images were in it) from the backup
# rtl_flash.py skips sectors that are already equal and checks each sector that it writes. The boot loader
# (0x0000-0x1FFF), the system data (0x5000) and the vendor firmware (0x8000-0xFFFF) are not written here; check
# them with a full dump (rtl_mem.py dump 0x08000000 0x200000 FILE, then compare with the backup).
# Each attempt continues where the one before stopped (usbip can drop in a long write). No "set -e".
case "$1" in /*) BACKUP=$1 ;; *) BACKUP=$PWD/$1 ;; esac      # relative to the caller's directory
BUSID=$2
[ -f "$BACKUP" ] || { echo "usage: restore_factory.sh BACKUP.bin BUSID (file not found)"; exit 1; }
cd "$(dirname "$0")/.." || exit 1
USBIPD="/mnt/c/Program Files/usbipd-win/usbipd.exe"
T=$(mktemp -d)
python3 - "$BACKUP" "$T" <<'PYEOF' || exit 1
import sys
b = open(sys.argv[1], "rb").read()
assert len(b) == 0x200000
assert b[0x5000:0x8000] == b"\xff" * 0x3000, "the backup is not a factory image (0x5000-0x7FFF not empty)"
open(sys.argv[2] + "/cd.bin", "wb").write(b[0x10000:])
open(sys.argv[2] + "/ff.bin", "wb").write(b"\xff" * 4096)
PYEOF

attach() {
    lsusb | grep -q 0bda:b711 && return 0
    (cd /mnt/c && timeout 40 "$USBIPD" attach --wsl --busid "$BUSID" >/dev/null 2>&1)
    for i in $(seq 1 20); do lsusb | grep -q 0bda:b711 && return 0; sleep 1; done
    return 1
}
repair() {
    python3 - <<'PYEOF'
from rtl_mem import Dongle
with Dongle() as d:
    v = d.bus_read32(0x1000003c)
    if v != 0x10005dfd:
        if v == 0x1003e001 and d.bus_read32(0x1003e100) == 0 and d.bus_read32(0x1003e10c) == 0x10005dfd:
            d.bus_write32(0x1000003c, 0x10005dfd)
            print("repair: SysTick vector put back")
        else:
            raise SystemExit("repair: unexpected SysTick vector %#x, stop" % v)
PYEOF
}
ok=0
for attempt in 1 2 3 4 5 6 7 8; do
    echo "=== attempt $attempt $(date +%T)"
    attach || { echo "dongle not attached"; sleep 5; continue; }
    repair || exit 1
    python3 -u rtl_flash.py write 0x7000 "$T/ff.bin" --allow-config || { echo "write failed, retrying"; sleep 3; continue; }
    if python3 -u rtl_flash.py write 0x10000 "$T/cd.bin" --allow-header; then ok=1; break; fi
    echo "write failed, retrying"
    sleep 3
done
rm -rf "$T"
[ $ok = 1 ] && echo "RESTORE-OK" || { echo "RESTORE FAILED"; exit 1; }
