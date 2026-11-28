#!/bin/sh
# Remove stale USB/IP ports in WSL: run as root.
#   sudo sh host/usbip_ghosts.sh            find the stale ports (see below) and detach them
#   sudo sh host/usbip_ghosts.sh 0 1        detach these ports (column "port" of the status file)
# What it is for (seen on 2026-11-28): when the adapters are attached again from Windows while WSL still has the
# old connections, the WSL kernel keeps the old ports. Then each adapter is there two times (lsusb shows it
# twice, two network interfaces with the same MAC address), and the old copy does not answer.
# The script finds the ports that have the same Windows device number and detaches all but the newest one.
# It does not change the newest connection of each adapter.
# An adapter that was pulled out while its old port was still there stays as one stale port: the script cannot
# find that case, give the port numbers (cat /sys/devices/platform/vhci_hcd.0/status; "usbipd list" in Windows
# shows which devices are really attached).
set -eu
S=/sys/devices/platform/vhci_hcd.0
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ -r "$S/status" ] || { echo "no vhci_hcd (no USB/IP device was attached)" >&2; exit 1; }

# status columns: hub port sta spd dev sockfd local_busid; sta 006 = port in use
GHOSTS="$*"
[ -n "$GHOSTS" ] || GHOSTS=$(awk 'NR > 1 && $3 == "006" { print $2 + 0, $5 }' "$S/status" | sort -k2,2 -k1,1n |
    awk '{ if ($2 == dev) print port; dev = $2; port = $1 }')
if [ -z "$GHOSTS" ]; then
    echo "no stale ports"
else
    for p in $GHOSTS; do
        echo "detach stale port $p ($(awk -v p="$p" 'NR > 1 && $2 + 0 == p { print $7 }' "$S/status"))"
        echo "$p" > "$S/detach"
    done
    sleep 1
fi
echo "USB/IP devices now:"
for d in /sys/bus/usb/devices/1-[0-9]*; do
    case "$d" in *:*) continue ;; esac
    [ -e "$d/idVendor" ] || continue
    i=$(ls -d "$d"/*:1.0 2>/dev/null | head -n 1)
    echo "  $(basename "$d") $(cat "$d/idVendor"):$(cat "$d/idProduct") driver=$(basename "$(readlink "$i/driver" 2>/dev/null || echo none)") $(ls "$i/net" 2>/dev/null | tr '\n' ' ')"
done
