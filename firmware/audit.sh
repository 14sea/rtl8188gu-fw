#!/bin/sh
# Examine the disassembly of a build for the operations that can make the dongle useless.
#   sh firmware/audit.sh APPLICATION.asm
# The dongle has no debug port. A write to the wrong flash address, an erase with a wrong argument or a write
# to the eFUSE cannot be repaired. So after each build this script makes sure that:
#   - only the functions in the list below call the flash write function (FLASH_TxData12BXIP)
#   - the only flash erase is the one of score_store.c (and wifi_cfg.c in the network bridge mode), with the
#     constant arguments 2 (one sector) and its sector address
#   - the write to the boot loader's system data (sele_program) has the constant address 0x5004
#   - no function calls the eFUSE write functions directly (rtw_ex_set stays in the WiFi library; only its
#     ioctl table can get to it) and the SDK's rtw_efuse_boot_write is not in the build (sdk.patch removes it)
# It prints what it finds and stops with an error on anything else.
set -eu
A=$1
bad=0
ALLOWED='sele_program|arm_mark_good|boot_log_start|boot_log_stage|diag_mark|diag_mark.part.[0-9]+|diag_flash_word|diag_overflow|fault_c|main|rearm_task|score_add|slot_write|compact|scan_task|net_test|http_get|dump_stack|watch_task|usb_cd_record|usb_nic_record|cfg_write|wifi_cfg_[a-z_]+|tls_test|netblk_[a-z_]+|record'
echo "callers of the flash write function:"
awk '/^[0-9a-f]{8} <.*>:$/ {fn=$2} /\t(bl|blx|b|b\.w)\t/ && /<(__FLASH_TxData12BXIP_veneer|FLASH_TxData12BXIP|__FLASH_TxData256BXIP_veneer|FLASH_TxData256BXIP)>/ {print fn}' "$A" | tr -d '<>:' | sort | uniq -c > /tmp/audit_w.$$
cat /tmp/audit_w.$$
for f in $(awk '{print $2}' /tmp/audit_w.$$); do
    case "$f" in FLASH_*|OTA_Change) continue ;; esac
    echo "$f" | grep -qE "^($ALLOWED)$" || { echo "NOT EXPECTED: $f writes to flash"; bad=1; }
done
rm -f /tmp/audit_w.$$
echo "flash erase calls (outside the flash library):"
awk '/^[0-9a-f]{8} <.*>:$/ {fn=$2; n=0} {l[n++]=$0} /\t(bl|blx|b|b\.w)\t.*<(__FLASH_EraseXIP_veneer|FLASH_EraseXIP)>/ && fn !~ /FLASH_|OTA_Change/ {print fn; for (i=n-9; i<n; i++) if (i>=0) print "    " l[i]}' "$A" > /tmp/audit_e.$$
cat /tmp/audit_e.$$ | cut -c1-100
calls=$(grep -c '^<' /tmp/audit_e.$$ || true)
if [ "$calls" -gt 0 ]; then
    grep -qE 'movs\s+r0, #2$|movs\s+r0, #2\s' /tmp/audit_e.$$ || { echo "NOT EXPECTED: erase with a first argument that is not the constant 2"; bad=1; }
    grep -qE 'mov\.w\s+r1, #28672' /tmp/audit_e.$$ || { echo "NOT EXPECTED: erase of a sector that is not 0x7000"; bad=1; }
    [ "$calls" -le 1 ] || { echo "NOT EXPECTED: more than one erase call"; bad=1; }
fi
rm -f /tmp/audit_e.$$
if grep -q '<sele_program>:' "$A"; then
    awk '/<sele_program>:/,/^$/' "$A" | grep -qE 'movw\s+r0, #20484' && echo "sele_program: address 0x5004 (good)" || { echo "NOT EXPECTED: sele_program has no constant address 0x5004"; bad=1; }
fi
n=$(awk '/^[0-9a-f]{8} <.*>:$/ {fn=$2} /\t(bl|blx|b|b\.w)\t.*<(rtw_ex_set|rtw_config_map_write|EFUSE_LogicalMap_Write[A-Za-z_]*|EFUSE_PG_Packet[A-Za-z_]*|EFUSE_Write8[A-Za-z_]*)>/ && fn !~ /EFUSE_|rtw_ex_set|rtw_config_map_write/ {print fn}' "$A" | sort -u | tr '\n' ' ')
[ -z "$n" ] && echo "eFUSE write functions: no caller outside their own chain (good)" || { echo "NOT EXPECTED: eFUSE write reached from: $n"; bad=1; }
grep -q 'rtw_efuse_boot_write' "$A" && { echo "NOT EXPECTED: rtw_efuse_boot_write is in the build (is sdk.patch applied?)"; bad=1; } || echo "rtw_efuse_boot_write: not in the build (good)"
[ $bad = 0 ] && echo "AUDIT GOOD" || { echo "AUDIT FAILED"; exit 1; }
