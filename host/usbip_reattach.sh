#!/bin/sh
# Detach a USB adapter from WSL and attach it again through usbipd-win: no root needed.
#   sh host/usbip_reattach.sh [VID:PID]      default 0cf3:1002 (the AR9170 adapter)
# The same thing happens with rtl8xxxu (RTL8188CU, 2026-11-28): at unload the driver does a USB reset and the
# USB/IP connection closes ("Device still attached, trying to reset", then "vhci_hcd: connection closed").
# Why (AR9170): when the driver is unloaded it tells the firmware to go back to the boot ROM, and the next load starts
# with a USB reset. USB/IP does not send that reset to the adapter, so the adapter does not answer any more
# ("device descriptor read/64, error -71", 2026-11-28). A detach and attach makes Windows reset the port.
# Order for a driver or firmware change: rmmod carl9170 -> insmod the new module -> this script.
# The driver then finds the adapter and sends the firmware.
set -u
U=$(command -v usbipd.exe || echo "/mnt/c/Program Files/usbipd-win/usbipd.exe")
[ -x "$U" ] || { echo "usbipd.exe not found" >&2; exit 1; }
ID=${1:-0cf3:1002}
BUS=$("$U" list 2>/dev/null | awk -v id="$ID" '$2 == id { print $1; exit }')
[ -n "$BUS" ] || { echo "no $ID device in 'usbipd list' (is the adapter plugged in?)" >&2; exit 1; }
"$U" detach --busid "$BUS" >/dev/null 2>&1
sleep 3
"$U" attach --wsl --busid "$BUS" >/dev/null 2>&1 || { echo "usbipd attach --busid $BUS failed (the device must be shared: 'usbipd bind' as administrator)" >&2; exit 1; }
i=0
while [ $i -lt 30 ]; do
    grep -qs "${ID#*:}" /sys/bus/usb/devices/*/idProduct && { echo "adapter attached again (busid $BUS)"; exit 0; }
    sleep 0.5
    i=$((i + 1))
done
echo "the adapter did not come back in WSL after 15 s" >&2
exit 1
