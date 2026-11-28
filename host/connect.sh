#!/bin/sh
# Connect the USB WiFi dongle in WSL to eduroam (or the home network): run as root.
#   sudo sh host/connect.sh [eap|home] [interface]      default: eap, first wlan* interface
#   sudo sh host/connect.sh stop [interface]
# Credentials come from Wifi.txt in the repository root (see README: it is not in the repository).
# They are not printed. The wpa_supplicant config is written to /run/wsl_wifi (mode 600, gone at WSL restart);
# the log /run/wsl_wifi/wpa.log (info level: no identity, no password) can be read without root.
# dhcpcd keeps running and renews the lease; "stop" ends it. eth0 keeps the default route: dhcpcd gives the wlan route a higher metric. Test with: ping -I wlan0 / curl --interface wlan0
set -eu
D=$(cd "$(dirname "$0")" && pwd)
MODE=${1:-eap}
WPA=${WPA:-$(command -v wpa_supplicant || echo "$D/wpa_supplicant")}
RUN=/run/wsl_wifi
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }

IF=${2:-$(ls /sys/class/net | grep -m1 '^wl' || true)}
[ -n "$IF" ] || { echo "no wlan interface: is the dongle attached and in WiFi mode (lsusb shows 0bda:b711)?" >&2; exit 1; }

stop() {
    [ -f $RUN/wpa.pid ] && kill "$(cat $RUN/wpa.pid)" 2>/dev/null || true
    dhcpcd -4 -x "$IF" >/dev/null 2>&1 || true     # same -4 as at start: the daemon pid file is IF-4.pid
    rm -f $RUN/wpa.pid
}
if [ "$MODE" = stop ]; then stop; ip link set "$IF" down; echo "stopped $IF"; exit 0; fi

mkdir -p $RUN
chmod 755 $RUN                  # the log is readable without root; wpa.conf (secrets) stays 600
umask 077
python3 -I - "$D/../Wifi.txt" "$MODE" > $RUN/wpa.conf <<'PYEOF'
import re, sys
def q(s):
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] == '"' else s
text = open(sys.argv[1], encoding="utf-8").read()
fields = {}
for line in text.splitlines():
    m = re.match(r"^\s*([^:=]+)\s*[:=]\s*(.*?)\s*$", line)
    if m:
        fields[m.group(1).strip().lower()] = m.group(2)
eap = [q(fields.get(k, "")) for k in ("eap_ssid", "eap_identity", "eap_password")]
bare = [q(l) for l in text.splitlines() if l.strip() and not re.match(r"^\s*(ssid|password|eap_\w+)\s*[:=]", l, re.I)]
if not eap[0] and len(bare) >= 3:
    eap = bare[:3]
h = lambda s: s.encode("utf-8").hex()          # wpa_supplicant reads unquoted values as hex: no escaping needed
print("ap_scan=1")
print("network={")
if sys.argv[2] == "home":
    ssid, pw = q(fields.get("ssid", "")), q(fields.get("password", ""))
    if not ssid: sys.exit("no SSID in Wifi.txt")
    print("\tssid=%s" % h(ssid))
    print("\tkey_mgmt=WPA-PSK\n\tpsk=\"%s\"" % pw if pw else "\tkey_mgmt=NONE")
else:
    if not all(eap): sys.exit("no eduroam section in Wifi.txt")
    print("\tssid=%s\n\tkey_mgmt=WPA-EAP\n\teap=PEAP TTLS\n\tidentity=%s\n\tpassword=%s" % (h(eap[0]), h(eap[1]), h(eap[2])))
    print("\tphase2=\"auth=MSCHAPV2\"")
print("}")
PYEOF

stop
ip link set "$IF" up
# this static build has no -f (log file) and no -s (syslog): run it in the foreground, detached, output to the log
rm -f $RUN/wpa.log; ( umask 022; : > $RUN/wpa.log )
setsid "$WPA" -t -D nl80211 -i "$IF" -c $RUN/wpa.conf > $RUN/wpa.log 2>&1 < /dev/null &
echo $! > $RUN/wpa.pid
printf 'waiting for association on %s ' "$IF"
i=0
while [ "$(cat /sys/class/net/$IF/operstate)" != up ]; do
    kill -0 "$(cat $RUN/wpa.pid)" 2>/dev/null || { echo; echo "wpa_supplicant exited:"; tail -n 15 $RUN/wpa.log; exit 1; }
    i=$((i + 1)); [ $i -le 30 ] || { echo; echo "not associated after 30 s; last log lines:"; tail -n 15 $RUN/wpa.log; stop; exit 1; }
    printf .; sleep 1
done
echo " ok"
# stays running: renews the lease and gets a new address after roaming or a reconnect.
# -w: wait for the address (up to -t seconds), then go to the background
dhcpcd -4 -w -t 30 --nohook resolv.conf "$IF"
ip -br addr show "$IF"
ip route show dev "$IF"
