#!/bin/bash
# Write several files to the dongle's flash, each with retries for usbip drops (the same way as flash_ota2.sh).
#   write_ranges.sh BUSID OFFSET FILE [FLAG] [OFFSET FILE [FLAG] ...]      FLAG: a --allow-... option of rtl_flash.py, or "-"
# It does not touch the system data: use flash_ota2.sh for the image that must be selected. It refuses
# --allow-sysdata, and it stops before the first write if an OTA2 image is selected on the dongle now
# (ota2/check_write.py idle): a write over the selected image could stop the next start in the boot loader.
# No "set -e": every step is checked explicitly. Ends with RANGES-OK or with RANGE WRITE FAILED.
BUSID=$1; shift
START=$PWD
abspath() { case "$1" in /*) echo "$1" ;; *) echo "$START/$1" ;; esac; }     # file names are relative to the caller's directory
cd "$(dirname "$0")/.." || exit 1
USBIPD="/mnt/c/Program Files/usbipd-win/usbipd.exe"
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
for a in "$@"; do
    [ "$a" = --allow-sysdata ] && { echo "write_ranges.sh does not write the system data: use flash_ota2.sh"; exit 1; }
done
attach || { echo "dongle not attached: nothing written"; exit 1; }
repair || exit 1
python3 -I ota2/check_write.py idle || { echo "CHECK FAILED: nothing written"; exit 1; }
while [ $# -ge 2 ]; do
    OFF=$1 FILE=$(abspath "$2"); shift 2
    [ -f "$FILE" ] || { echo "no file $FILE"; exit 1; }
    FLAG=
    case "${1:-}" in --allow-*) FLAG=$1; shift ;; -) shift ;; esac
    ok=0
    for attempt in 1 2 3 4 5 6; do
        echo "=== $OFF $FILE attempt $attempt $(date +%T)"
        attach || { echo "dongle not attached"; sleep 5; continue; }
        repair || exit 1
        if python3 -u rtl_flash.py write "$OFF" "$FILE" $FLAG; then ok=1; break; fi
        echo "write failed, retrying"; sleep 3
    done
    [ $ok = 1 ] || { echo "RANGE WRITE FAILED at $OFF"; exit 1; }
done
echo RANGES-OK
