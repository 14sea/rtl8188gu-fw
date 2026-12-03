#!/bin/bash
# Write an OTA2 image and only then select it, with retries for usbip drops.
#   flash_ota2.sh IMAGE.bin OFFSET SYSDATA.bin EXPECTED_SELE BUSID
# Each attempt resumes (rtl_flash.py skips sectors that are already equal). Before an attempt: attach the dongle
# if it is missing, and put the SysTick vector back if an interrupted run left the flash stub hooked in.
# The system data (OTA2 select) is written only after the image write succeeded; then the select word is checked.
# Before the first write, ota2/check_write.py examines the files and the dongle and stops the write if:
# the files do not agree (OTA2 address, select word), the boot loader would not start the image, the system data
# on the dongle has other bytes than the file after the first 8, or an OTA2 image is selected on the dongle now.
# EXPECTED_SELE can be written with or without 0x; it is compared as a number.
# No "set -e": every step is checked explicitly.
START=$PWD
abspath() { case "$1" in /*) echo "$1" ;; *) echo "$START/$1" ;; esac; }     # file names are relative to the caller's directory
IMG=$(abspath "$1") OFF=$2 SYS=$(abspath "$3") SELE=$4 BUSID=$5
[ -f "$IMG" ] && [ -f "$SYS" ] || { echo "usage: flash_ota2.sh IMAGE.bin OFFSET SYSDATA.bin EXPECTED_SELE BUSID (file not found)"; exit 1; }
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

attach || { echo "dongle not attached: nothing written"; exit 1; }
repair || exit 1
python3 -I ota2/check_write.py image "$IMG" "$OFF" "$SYS" "$SELE" || { echo "CHECK FAILED: nothing written"; exit 1; }

ok=0
for attempt in 1 2 3 4 5 6; do
    echo "=== attempt $attempt $(date +%T)"
    attach || { echo "dongle not attached"; sleep 5; continue; }
    repair || exit 1
    if python3 -u rtl_flash.py write "$OFF" "$IMG"; then ok=1; break; fi
    echo "write failed, retrying"
    sleep 3
done
if [ $ok != 1 ]; then echo "IMAGE WRITE FAILED: OTA2 not selected"; exit 1; fi
echo "=== image complete, now selecting OTA2"
attach || { echo "dongle not attached: OTA2 not selected"; exit 1; }
repair || exit 1
python3 -u rtl_flash.py write 0x5000 "$SYS" --allow-sysdata || { echo "SYSDATA WRITE FAILED"; exit 1; }
python3 -I ota2/check_write.py sele "$SELE" && echo ALL-OK || { echo "SELECT WORD NOT AS EXPECTED"; exit 1; }
