#!/bin/bash
set -eo pipefail
ELF=${1:-build/aic_fw_xip.elf}
echo "Auditing $ELF..."
if [ ! -f "$ELF" ]; then
    echo "ERROR: $ELF does not exist. Build the firmware first (make)."
    exit 1
fi
# Ensure no accidental references to SPI Flash controller (0x40100000/0x08000000 write) or eFUSE (0x40500000+efuse)
# Disassemble first, so that a failure of objdump stops the audit instead of looking like "no match".
DIS=$(arm-none-eabi-objdump -d "$ELF")
if grep -E "0800[0-9a-f]{4}|083f[d-f][0-9a-f]{3}" >/dev/null <<<"$DIS"; then
    echo "WARN: Found references to protected Flash regions (0x0800xxxx / 0x083fdxxx)!"
    exit 1
fi
echo "Audit passed: no protected Flash references."
