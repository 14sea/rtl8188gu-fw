#!/bin/bash
# wait for the vendor firmware to come back (the test image restarts after its time limit), bring the dongle to
# WiFi mode in WSL, erase the result sector, write the image given as $1 (directory ota2/outN)
OUT=$1 BUSID=4-3
cd "$(dirname "$0")/.." || exit 1
USBIPD="/mnt/c/Program Files/usbipd-win/usbipd.exe"
t0=$(date +%s)
while :; do
    l=$( (cd /mnt/c && "$USBIPD" list 2>/dev/null) | grep -E "^$BUSID ")
    if echo "$l" | grep -qE "0bda:(1a2b|b711).*Shared"; then
        (cd /mnt/c && timeout 40 "$USBIPD" attach --wsl --busid $BUSID >/dev/null 2>&1)
        sleep 3
    fi
    if lsusb | grep -q 0bda:b711 && python3 rtl_mem.py r32 0x08005004 1 2>/dev/null | grep -q "ffffc000"; then break; fi
    [ $(( $(date +%s) - t0 )) -ge 400 ] && { echo "RECOVER FAILED"; exit 1; }
    sleep 2
done
echo "recovered after $(( $(date +%s) - t0 )) s"
python3 ota2/scan_read.py > /dev/null 2>&1; cp ota2/scan_last.bin ota2/scan_before_flash.bin
python3 -u rtl_flash.py write 0x6000 $2 --allow-scratch | tail -1 || { echo "ERASE FAILED"; exit 1; }
bash ota2/flash_ota2.sh $OUT/ota2_0x100000.bin 0x100000 $OUT/sysdata_0x5000.bin ffffe000 $BUSID
