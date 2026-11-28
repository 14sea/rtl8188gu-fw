#!/bin/bash
# Run a one-shot OTA2 test without touching the dongle, then read the result sector.
#   run_test.sh BUSID [MAX_SECONDS]
# Before: the OTA2 image is written and selected (flash_ota2.sh printed ALL-OK), the dongle is attached in WiFi mode.
# 1. rtl_reset.py restarts the chip: the boot loader starts the OTA2 image (its stub selects OTA1 again).
#    The SDK test image has no USB function, so the dongle is not on the bus while the test runs.
# 2. The test image restarts the chip itself: the vendor firmware comes back as the driver CD (0bda:1a2b).
# 3. Attach the CD to WSL (the udev rule switches it to WiFi mode, 0bda:b711), attach again, read the result.
# A test image with a USB function can be on the bus as 0bda:b711 while it runs: it is not attached (the WSL WiFi
# driver would use the WLAN part); only the b711 that comes after the CD is.
# CD_CLIENT=1: the test image has the USB CD-ROM function. When its 0bda:1a2b shows up (in less than CD_WAIT
# seconds, default 15; the vendor firmware needs about 20 s after its start), attach it and run ota2/cd_client.py
# with CD_CLIENT_ARGS (it ends the test of the image). An image that gets its data from the server starts USB
# only when the network is ready (about 15 s): use CD_WAIT=45 and CD_CLIENT_ARGS="--iso ota2/ref/ipxe.iso".
# CLIENT=ota2/nic_client.py CLIENT_ID=0bda:b711: the test image has the USB network bridge (usb_nic.c; it uses the
# USB ID of the WiFi mode for the test). The device that is "back in WiFi mode" at the end is the b711 that comes
# after the driver CD of the vendor firmware.
# No "set -e": every step is checked explicitly.
BUSID=$1 MAX=${2:-150}
cd "$(dirname "$0")/.." || exit 1
USBIPD="/mnt/c/Program Files/usbipd-win/usbipd.exe"

state() { (cd /mnt/c && "$USBIPD" list 2>/dev/null) | awk -v b="$BUSID" '$1 == b {print $2; exit}'; }
attach() { (cd /mnt/c && timeout 40 "$USBIPD" attach --wsl --busid "$BUSID" >/dev/null 2>&1); }

[ -n "$BUSID" ] || { echo "usage: run_test.sh BUSID [MAX_SECONDS]"; exit 1; }
wsl_dev() { lsusb | awk '/0bda:b711/ {print $4; exit}'; }      # device number in WSL: a new one after each attach
before=$(wsl_dev)
[ -n "$before" ] || { echo "dongle not attached in WiFi mode"; exit 1; }
t0=$(date +%s)
python3 rtl_reset.py || exit 1
if [ "$CD_CLIENT" = 1 ]; then
    CID=${CLIENT_ID:-0bda:1a2b}
    while [ "$(state)" != "$CID" ]; do
        [ $(( $(date +%s) - t0 )) -ge ${CD_WAIT:-15} ] && { echo "no USB CD from the test image in ${CD_WAIT:-15} s"; break; }
        sleep 0.5
    done
    if [ "$(state)" = "$CID" ]; then
        echo "+$(( $(date +%s) - t0 ))s: Windows sees the USB device of the test image ($CID)"
        attach
        for i in $(seq 1 20); do lsusb | grep -q "$CID" && break; sleep 0.5; done
        sleep 2                          # the udev rule runs rtl_modeswitch.py first (the test image ignores the eject)
        python3 ${CLIENT:-ota2/cd_client.py} $CD_CLIENT_ARGS; echo "client exit code $?"
    fi
fi
last=x
seen_cd=0
while :; do
    now=$(( $(date +%s) - t0 ))
    s=$(state)
    [ "$s" != "$last" ] && { echo "+${now}s: Windows sees ${s:-nothing} on $BUSID"; last=$s; }
    d=$(wsl_dev)
    if [ -n "$d" ] && [ "$d" != "$before" ] && [ $seen_cd = 1 ]; then break; fi
    if [ -n "$d" ] && [ "$d" = "$before" ]; then   # the old device is still there (not restarted yet, or the USB side did not restart)
        [ "$now" -ge "$MAX" ] && { echo "the dongle stayed on the bus for $MAX s: no restart seen"; exit 1; }
        sleep 1; continue
    fi
    [ "$s" = "0bda:1a2b" ] && seen_cd=1
    if [ "$s" = "0bda:1a2b" ] || { [ "$s" = "0bda:b711" ] && [ $seen_cd = 1 ]; }; then attach; sleep 2; continue; fi
    [ "$now" -ge "$MAX" ] && { echo "the dongle did not come back in $MAX s: unplug and plug it, then run scan_read.py"; exit 1; }
    sleep 1
done
echo "+$(( $(date +%s) - t0 ))s: dongle is back in WiFi mode"
echo "select word: $(python3 rtl_mem.py r32 0x08005004 1 | awk '{print $2}')"
python3 ota2/scan_read.py
