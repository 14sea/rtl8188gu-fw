#!/bin/bash
# Test of the access point firmware (ap_portal.c on the RTL8188GU dongle) from WSL with a second WiFi adapter
# (any adapter with an rtl8xxxu or carl9170 interface): run as root.
#   sudo bash host/ota2/ap_test.sh [PAGE_EXPECTED.bin]
# Steps: scan for the network, connect (open network), get an address from the dongle's DHCP server, DNS queries,
# the captive portal redirect, the game page (compared with PAGE_EXPECTED.bin), the score list, timing.
# The WSL default route and DNS are not changed (dhcpcd runs with no gateway and no resolv.conf hook).
# At the end the adapter is disconnected and set down. The output is also in ap_test_last.txt.
# Step 9 (firmware of 2026-12-03 and later): the time limits of the web server, and a score for the check of the
# 30 s flash write (the script prints the time after which the power can go off; then read flash 0x7000).
# Step 9 adds one iptables rule for a short time (a client that does not acknowledge); cleanup removes it.
D=$(cd "$(dirname "$0")" && pwd)
PAGE=${1:-}
if [ -z "$PAGE" ]; then     # the page as mk_game_page.py puts it into the firmware
    PAGE=/run/ap_test_expected.bin
    python3 -I -c "
import sys
src = open(sys.argv[1], encoding='utf-8').read()
open(sys.argv[2], 'wb').write('\\n'.join(l.strip() for l in src.splitlines() if l.strip()).encode('utf-8'))" "$D/../../firmware/src/game.html" "$PAGE"
fi
SSID=Dongle-Arcade
AP=192.168.4.1
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
if [ -z "$AP_TEST_INNER" ]; then
    AP_TEST_INNER=1 bash "$0" "$@" 2>&1 | tee "$D/ap_test_last.txt"
    [ -z "$SUDO_UID" ] || chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" "$D/ap_test_last.txt"
    exit 0
fi
IF=
for n in /sys/class/net/*; do
    case "$(basename "$(readlink "$n/device/driver" 2>/dev/null)")" in rtl8xxxu|carl9170) IF=$(basename "$n") ;; esac
done
[ -n "$IF" ] || { echo "no WiFi adapter interface in WSL"; exit 1; }
pass=0; fail=0
ok()  { echo "    PASS: $*"; pass=$((pass + 1)); }
bad() { echo "    FAIL: $*"; fail=$((fail + 1)); }
NOACK_PORT=50555
noack_rule() { iptables "$1" INPUT -i "$IF" -p tcp -s "$AP" --sport 80 --dport $NOACK_PORT -j DROP; }
cleanup() {
    noack_rule -D 2>/dev/null
    iw dev "$IF" disconnect 2>/dev/null
    dhcpcd -4 -x "$IF" >/dev/null 2>&1
    ip addr flush dev "$IF" 2>/dev/null
    ip link set "$IF" down 2>/dev/null
    echo "done: $pass passed, $fail failed; $IF is disconnected and down"
}
trap cleanup EXIT

echo "--- 1. scan with $IF"
ip link set "$IF" up
found=
for t in 1 2 3 4; do
    iw dev "$IF" scan > /run/ap_test_scan.txt 2>/dev/null
    grep -q "SSID: $SSID\$" /run/ap_test_scan.txt && { found=1; break; }
    sleep 2
done
if [ -n "$found" ]; then
    awk -v s="SSID: $SSID" '/^BSS /{b=$0; blk=""} {blk=blk "\n" $0} $0 ~ s"$" {hit=1} /^BSS /{if(hit){exit}} END{}' /run/ap_test_scan.txt >/dev/null
    python3 -I - /run/ap_test_scan.txt "$SSID" <<'PY'
import re, sys
t = open(sys.argv[1], errors="replace").read()
for blk in re.split(r"(?m)^(?=BSS )", t):
    if re.search(r"(?m)^\s+SSID: %s$" % re.escape(sys.argv[2]), blk):
        g = lambda p: (re.search(p, blk) or [None, "?"])[1]
        sec = "WPA2/3" if "RSN:" in blk else "WPA" if "WPA:" in blk else "privacy bit" if re.search(r"capability:.*Privacy", blk) else "open"
        print("    BSSID %s, %s MHz, signal %s dBm, security: %s, 11n: %s" % (
            g(r"^BSS ([0-9a-f:]+)"), g(r"freq: ([0-9.]+)"), g(r"signal: (-?[0-9.]+)"), sec, "yes" if "HT capabilities" in blk else "no"))
        print("    beacon interval %s, country %s" % (g(r"beacon interval: (\d+)"), g(r"Country: (\S+)")))
PY
    ok "the network $SSID is on the air"
else
    bad "no network $SSID in 4 scans ($(grep -c '^BSS ' /run/ap_test_scan.txt) other networks seen)"; exit 1
fi

echo "--- 2. connect (open network)"
t0=$(date +%s.%N)
iw dev "$IF" connect "$SSID"
for i in $(seq 1 40); do iw dev "$IF" link | grep -q '^Connected' && break; sleep 0.25; done
if iw dev "$IF" link | grep -q '^Connected'; then
    ok "associated in $(awk -v a="$t0" -v b="$(date +%s.%N)" 'BEGIN{printf "%.1f", b-a}') s: $(iw dev "$IF" link | grep -E 'signal|tx bitrate' | tr -s ' \t\n' ' ')"
else
    bad "not associated after 10 s"; dmesg | tail -n 5 | cut -c1-140; exit 1
fi

echo "--- 3. address from the dongle's DHCP server"
t0=$(date +%s.%N)
dhcpcd -4 -G -w -t 20 --nohook resolv.conf "$IF" >/run/ap_test_dhcp.txt 2>&1
ADDR=$(ip -4 -o addr show dev "$IF" | awk '{print $4}' | cut -d/ -f1 | head -n 1)
if [ -n "$ADDR" ]; then
    ok "address $ADDR in $(awk -v a="$t0" -v b="$(date +%s.%N)" 'BEGIN{printf "%.1f", b-a}') s"
    dhcpcd -4 -U "$IF" 2>/dev/null | grep -E '^(routers|domain_name_servers|dhcp_lease_time|subnet_mask|dhcp_server_identifier)=' | tr '\n' ' ' | sed 's/^/    /'; echo
    echo "    default route of WSL: $(ip -4 route show default | head -n 1 | cut -d' ' -f1-5)"
else
    bad "no address"; tail -n 6 /run/ap_test_dhcp.txt; exit 1
fi
ping -c 5 -i 0.2 -W 2 -I "$ADDR" $AP | tail -n 2 | sed 's/^/    /'

echo "--- 4. DNS: every name must be $AP"
python3 -I - "$AP" "$ADDR" <<'PY' && ok "DNS answers" || bad "DNS"
import socket, struct, sys, time
ap, src = sys.argv[1], sys.argv[2]
def ask(name, qtype):
    q = struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">HH", qtype, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((src, 0)); s.settimeout(3)
    t = time.time(); s.sendto(q, (ap, 53)); r = s.recv(512); ms = (time.time() - t) * 1000
    ident, flags, qd, an = struct.unpack(">HHHH", r[:8])
    ip = ".".join(str(b) for b in r[-4:]) if an else None
    return flags, an, ip, ms, len(r)
good = True
for name, qt, want in (("example.com", 1, ap), ("connectivitycheck.gstatic.com", 1, ap), ("captive.apple.com", 1, ap),
                       ("a.very.long.name.with.many.labels.example.org", 1, ap), ("example.com", 28, None)):
    try:
        flags, an, ip, ms, n = ask(name, qt)
        res = "good" if (ip == want and (flags & 0x800F) == 0x8000) else "WRONG"
        print("    %-46s type %-2d -> answers %d, %s, flags %04x, %.0f ms: %s" % (name, qt, an, ip, flags, ms, res))
        good &= res == "good"
    except Exception as e:
        print("    %-46s type %-2d -> %r" % (name, qt, e)); good = False
sys.exit(0 if good else 1)
PY

echo "--- 5. captive portal: a request for any other site must be sent to http://$AP/"
for h in connectivitycheck.gstatic.com/generate_204 captive.apple.com/hotspot-detect.html www.msftconnecttest.com/connecttest.txt; do
    r=$(curl -s -m 6 --interface "$ADDR" -o /dev/null -w '%{http_code} %{redirect_url}' -H "Host: ${h%%/*}" "http://$AP/${h#*/}")
    [ "$r" = "302 http://$AP/" ] && ok "$h -> $r" || bad "$h -> $r"
done

echo "--- 6. the game page"
curl -s -m 15 --interface "$ADDR" -D /run/ap_test_hdr.txt -o /run/ap_test_page.bin -w '    HTTP %{http_code}, %{size_download} bytes in %{time_total} s\n' "http://$AP/"
grep -iE '^(content-type|content-length|cache-control|connection)' /run/ap_test_hdr.txt | tr -d '\r' | tr '\n' ';' | sed 's/^/    /'; echo
if cmp -s /run/ap_test_page.bin "$PAGE"; then ok "the page is byte for byte the expected one ($(stat -c %s "$PAGE") bytes)"
else bad "the page is not the expected one: got $(stat -c %s /run/ap_test_page.bin) bytes, expected $(stat -c %s "$PAGE")"; fi
r=$(curl -s -m 6 --interface "$ADDR" -o /dev/null -w '%{http_code}' "http://$AP/nothing-here")
[ "$r" = 404 ] && ok "unknown path -> 404" || bad "unknown path -> $r"

echo "--- 7. score list (kept in the dongle's RAM)"
g() { curl -s -m 6 --interface "$ADDR" "http://$AP/s$1"; }
echo "    at the start: $(g)"
g '?g=0&n=AAA&v=120' >/dev/null; g '?g=0&n=BBB&v=300' >/dev/null; g '?g=1&n=CCC&v=45' >/dev/null
g '?g=0&n=bad<name>&v=10' >/dev/null; g '?g=7&n=XXX&v=10' >/dev/null; g '?g=0&n=YYY&v=abc' >/dev/null
r=$(g)
echo "    after 3 good and 3 bad entries: $r"
python3 -I -c "
import json,sys
d=json.loads(sys.argv[1]); g0=d[0]; g1=d[1]
names0=[x[0] for x in g0]
assert ['BBB',300] in g0 and ['AAA',120] in g0 and ['CCC',45] in g1, d
assert g0==sorted(g0,key=lambda x:-x[1]), 'not sorted'
assert 'XXX' not in str(d) and 'YYY' not in str(d) and '<' not in sys.argv[1], d
print('    the name with <> was stored as:', [n for n in names0 if n.startswith('bad')])
" "$r" && ok "scores are stored, sorted, bad input is refused or cleaned" || bad "score list"

echo "--- 7b. diagnosis page and the keyed page"
curl -s -m 6 --interface "$ADDR" "http://$AP/d" | sed 's/^/    /'
r=$(curl -s -m 6 --interface "$ADDR" -o /dev/null -w '%{http_code}' "http://$AP/x?k=00000000")
[ "$r" = 403 ] && ok "/x with a wrong key -> 403" || bad "/x with a wrong key -> $r"
r=$(curl -s -m 6 --interface "$ADDR" -o /dev/null -w '%{http_code}' "http://$AP/x")
[ "$r" = 404 ] || [ "$r" = 403 ] && ok "/x with no key -> $r" || bad "/x with no key -> $r"

echo "--- 8. timing: 30 page requests one after the other"
t0=$(date +%s.%N); n=0
for i in $(seq 1 30); do curl -s -m 10 --interface "$ADDR" -o /dev/null "http://$AP/" && n=$((n + 1)); done
awk -v a="$t0" -v b="$(date +%s.%N)" -v n=$n 'BEGIN{printf "    %d of 30 good, %.2f s in total, %.0f ms for each page\n", n, b-a, (b-a)*1000/30}'
[ $n = 30 ] && ok "30 of 30 page requests" || bad "$n of 30 page requests"

echo "--- 9. time limits of the web server (one task: a slow client must not stop it)"
export AP ADDR IF NOACK_PORT
python3 -I - <<'PY'
import os, socket, struct, subprocess, sys, time
ap, src, port = os.environ["AP"], os.environ["ADDR"], int(os.environ["NOACK_PORT"])
def conn(lport=0):
    s = socket.socket(); s.bind((src, lport)); s.settimeout(30); s.connect((ap, 80)); return s
def page():
    t = time.time(); s = conn(); s.sendall(b"GET / HTTP/1.1\r\nHost: %s\r\n\r\n" % ap.encode()); d = b""
    while True:
        r = s.recv(65536)
        if not r: break
        d += r
    s.close(); return time.time() - t, d.startswith(b"HTTP/1.1 200"), len(d)
def closed_after(s, t0, limit=20):
    s.settimeout(limit)
    try:
        while s.recv(4096): pass
        return time.time() - t0
    except socket.timeout:
        return None
res = []
# a: a client that connects and sends nothing; a second client asks for the page
a = conn(); t0 = time.time()
dt, ok, n = page(); ca = closed_after(a, t0)
print("    a. silent client closed by the server after %s s; second client: page %s, %d bytes in %.1f s" % ("%.1f" % ca if ca else "NO CLOSE", ok, n, dt))
res.append(("silent client is closed after about 5 s, the next client gets the page", ca is not None and 4 <= ca <= 7.5 and ok and dt < 9))
# b: a client that sends its request one byte each second (each part in time, the full request not)
b = conn(); t0 = time.time(); msg = b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"; cb = None
for ch in msg:
    try:
        b.send(bytes([ch])); b.settimeout(1.0)
        if b.recv(4096) == b"": cb = time.time() - t0; break
    except socket.timeout: pass
    except OSError: cb = time.time() - t0; break
print("    b. client that sends 1 byte each second: closed after %s s" % ("%.1f" % cb if cb else "NO CLOSE (%d s)" % len(msg)))
res.append(("slow request is closed after about 5 s in total", cb is not None and 4 <= cb <= 7.5))
# c: a client that sends a request and then does not acknowledge (its packets from the server are dropped)
c = conn(port); c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
subprocess.run(["iptables", "-I", "INPUT", "-i", os.environ["IF"], "-p", "tcp", "-s", ap, "--sport", "80", "--dport", str(port), "-j", "DROP"], check=True)
try:
    c.sendall(b"GET / HTTP/1.1\r\nHost: %s\r\n\r\n" % ap.encode()); time.sleep(0.5)
    dt, ok, n = page()
finally:
    subprocess.run(["iptables", "-D", "INPUT", "-i", os.environ["IF"], "-p", "tcp", "-s", ap, "--sport", "80", "--dport", str(port), "-j", "DROP"])
    c.close()
print("    c. client that does not acknowledge the answer: the next client got the page (%s, %d bytes) after %.1f s" % (ok, n, dt))
res.append(("a client that does not take the answer stops the server for about 15 s only", ok and 8 <= dt <= 22))
time.sleep(1)
good = sum(page()[1] for _ in range(5))
print("    after the tests: %d of 5 page requests good" % good)
res.append(("the server answers normally after the tests", good == 5))
for name, r in res:
    print("    %s: %s" % ("PASS" if r else "FAIL", name))
sys.exit(0 if all(r for _, r in res) else 1)
PY
[ $? = 0 ] && ok "time limits of the web server" || bad "time limits of the web server"
v=$(( $(date +%s) % 100000 + 100000 ))
r=$(curl -s -m 6 --interface "$ADDR" "http://$AP/s?g=1&n=FLUSH&v=$v")
echo "$r" | grep -q "\"FLUSH\",$v" && ok "score FLUSH $v is in the RAM list" || bad "score FLUSH $v not in the list: $r"
echo "    flash check: the firmware writes new scores at most each 30 s. Power off not before $(date -d '+40 sec' +%T),"
echo "    then with the vendor firmware read flash 0x7000: the records must have AAA 120, BBB 300, CCC 45, FLUSH $v."
iw dev "$IF" link | grep -E 'signal|bitrate' | tr -s ' \t\n' ' ' | sed 's/^/    link at the end: /'; echo
