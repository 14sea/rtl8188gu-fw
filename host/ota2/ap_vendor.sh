#!/bin/bash
# Tell the game access point firmware (ap_portal.c) to select the vendor firmware for the next power-on:
# connect to its network with a WiFi adapter of this computer and get http://192.168.4.1/x?k=KEY. Run as root.
#   sudo bash host/ota2/ap_vendor.sh PORTAL_KEY.h [interface]
# PORTAL_KEY.h: the file inc/portal_key.h of the SDK project that the firmware on the dongle was built from
# (the key is read from it and not printed). interface: default, the first WiFi interface that is down.
# The adapter must not be the one that this computer uses for its network: the script connects it to the dongle.
# After "OK": remove the dongle from its supply and connect it again. The vendor firmware starts.
KEYFILE=${1:-}
SSID=Dongle-Arcade
AP=192.168.4.1
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ -f "$KEYFILE" ] || { echo "usage: ap_vendor.sh PORTAL_KEY.h [interface]" >&2; exit 1; }
KEY=$(sed -n 's/.*#define PORTAL_KEY "\([0-9a-zA-Z]*\)".*/\1/p' "$KEYFILE")
[ -n "$KEY" ] || { echo "no PORTAL_KEY in $KEYFILE" >&2; exit 1; }
IF=${2:-}
if [ -z "$IF" ]; then
    for n in /sys/class/net/*; do
        [ -d "$n/wireless" ] || [ -d "$n/phy80211" ] || continue
        [ "$(cat "$n/operstate")" = down ] && { IF=$(basename "$n"); break; }
    done
fi
[ -n "$IF" ] || { echo "no WiFi interface that is down: give the interface name" >&2; exit 1; }
cleanup() {
    iw dev "$IF" disconnect 2>/dev/null
    dhcpcd -4 -x "$IF" >/dev/null 2>&1
    ip addr flush dev "$IF" 2>/dev/null
    ip link set "$IF" down 2>/dev/null
}
trap cleanup EXIT
ip link set "$IF" up
found=
for t in 1 2 3 4 5; do
    iw dev "$IF" scan 2>/dev/null | grep -q "SSID: $SSID\$" && { found=1; break; }
    sleep 2
done
[ -n "$found" ] || { echo "the network $SSID is not on the air (is the dongle in the game firmware, and near?)"; exit 1; }
iw dev "$IF" connect "$SSID"
for i in $(seq 1 40); do iw dev "$IF" link | grep -q '^Connected' && break; sleep 0.25; done
iw dev "$IF" link | grep -q '^Connected' || { echo "not connected to $SSID"; exit 1; }
dhcpcd -4 -G -w -t 20 --nohook resolv.conf "$IF" >/dev/null 2>&1
ADDR=$(ip -4 -o addr show dev "$IF" | awk '{print $4}' | cut -d/ -f1 | head -n 1)
[ -n "$ADDR" ] || { echo "no address from the dongle"; exit 1; }
echo "connected with $IF, address $ADDR"
echo "--- the dongle's diagnosis page before the request"
curl -s -m 6 --interface "$ADDR" "http://$AP/d" | sed 's/^/    /'
echo "--- request"
R=$(curl -s -m 6 --interface "$ADDR" -w ' [HTTP %{http_code}]' "http://$AP/x?k=$KEY")
echo "    $R"
echo "--- select word after the request"
curl -s -m 6 --interface "$ADDR" "http://$AP/d" | head -n 1 | sed 's/^/    /'
case "$R" in OK*) echo "done: remove the dongle from its supply and connect it again" ;; *) echo "the dongle did not accept the request"; exit 1 ;; esac
