#!/bin/bash
# Test of the USB network bridge firmware (usb_nic.c) with the Linux kernel driver cdc_subset. Run as root:
#   sudo bash nic_host_test.sh [--keep]
# Before: the dongle with the test firmware (USB ID 0525:a4a2) is attached to WSL.
# The network interface of the dongle is put into its own network namespace ("rtlnic"), so the routes and the
# DNS configuration of this computer do not change. In the namespace: DHCP (dhcpcd, one time), ping, a download.
# At the end a test frame tells the firmware that the test is done (it then restarts into the vendor firmware),
# and the namespace is removed. --keep: do not do these two things; then use the network of the dongle with
#   sudo ip netns exec rtlnic bash        (and at the end: sudo ip netns del rtlnic)
# No "set -e": every step is checked explicitly.
NS=rtlnic
KEEP=0; [ "$1" = "--keep" ] && KEEP=1
[ "$(id -u)" = 0 ] || { echo "run this script with sudo"; exit 1; }

modprobe cdc_subset || { echo "cannot load the module cdc_subset"; exit 1; }
IF=""
for i in $(seq 1 20); do
    for d in /sys/class/net/*; do
        drv=$(basename "$(readlink -f "$d/device/driver" 2>/dev/null)" 2>/dev/null)
        [ "$drv" = cdc_subset ] && IF=$(basename "$d")
    done
    [ -n "$IF" ] && break
    sleep 1
done
if [ -z "$IF" ]; then
    echo "no network interface of the driver cdc_subset. USB devices:"; lsusb | grep -v "root hub"
    exit 1
fi
MAC=$(cat "/sys/class/net/$IF/address")
echo "interface $IF, MAC $MAC, driver cdc_subset, USB ID $(cat "/sys/class/net/$IF/device/../idVendor"):$(cat "/sys/class/net/$IF/device/../idProduct")"

ip netns del $NS 2>/dev/null
ip netns add $NS || exit 1
ip link set "$IF" netns $NS || { echo "cannot move $IF into the namespace"; ip netns del $NS; exit 1; }
X="ip netns exec $NS"
$X ip link set lo up
$X ip link set "$IF" up || { echo "cannot set $IF up"; ip netns del $NS; exit 1; }

echo "--- DHCP"
t0=$(date +%s.%N)
$X dhcpcd -4 -1 -t 25 --noipv6 -C resolv.conf -C hostname "$IF" 2>&1 | grep -vE "^$" | sed 's/^/    /' | tail -6
ADDR=$($X ip -4 -o addr show dev "$IF" | awk '{print $4}')
GW=$($X ip -4 route show default | awk '{print $3; exit}')
if [ -z "$ADDR" ] || [ -z "$GW" ]; then
    echo "FAIL: no address from DHCP"; $X ip addr show dev "$IF"
    [ $KEEP = 1 ] || ip netns del $NS
    exit 1
fi
echo "ok: address $ADDR, gateway $GW, $(echo "$(date +%s.%N) - $t0" | bc 2>/dev/null | cut -c1-4) s"
mkdir -p /etc/netns/$NS && echo "nameserver $GW" > /etc/netns/$NS/resolv.conf      # DNS in the namespace: the gateway

fail=0
echo "--- ping to the gateway"
$X ping -c 5 -i 0.2 -W 2 "$GW" | tail -2 | sed 's/^/    /'; [ "${PIPESTATUS[0]}" = 0 ] || fail=1
echo "--- ping with 1472 data bytes, no fragmentation"
$X ping -c 3 -i 0.2 -W 2 -s 1472 -M do "$GW" | tail -2 | sed 's/^/    /'; [ "${PIPESTATUS[0]}" = 0 ] || fail=1
echo "--- ping to 1.1.1.1"
$X ping -c 5 -i 0.2 -W 3 1.1.1.1 | tail -2 | sed 's/^/    /'; [ "${PIPESTATUS[0]}" = 0 ] || fail=1
echo "--- download of 5 MB (HTTP, name resolved by the gateway)"
$X curl -s -o /dev/null -m 90 -w "    HTTP %{http_code}, %{size_download} bytes in %{time_total} s, %{speed_download} bytes/s\n" \
    http://ipv4.download.thinkbroadband.com/5MB.zip || fail=1
echo "--- HTTPS request"
$X curl -s -o /dev/null -m 30 -w "    HTTP %{http_code}, %{size_download} bytes in %{time_total} s\n" https://example.com/ || fail=1
echo "--- interface counters"
$X ip -s link show dev "$IF" | sed -n '3,6p' | sed 's/^/    /'

if [ $KEEP = 1 ]; then
    echo "namespace $NS kept: sudo ip netns exec $NS bash"
else
    # test frame "DONE" (EtherType 0x88B5): the firmware restarts
    $X python3 -c "
import socket, sys
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
s.bind((sys.argv[1], 0))
s.send(b'\xff' * 6 + bytes.fromhex(sys.argv[2].replace(':', '')) + b'\x88\xb5DONE' + bytes(42))
" "$IF" "$MAC" && echo "done frame sent: the dongle restarts into the vendor firmware"
    sleep 1
    ip netns del $NS
    rm -rf /etc/netns/$NS
fi
[ $fail = 0 ] && echo "RESULT: all good" || echo "RESULT: FAILED"
exit $fail
