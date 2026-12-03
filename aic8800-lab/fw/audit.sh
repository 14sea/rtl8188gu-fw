#!/bin/bash
set -e
ELF=${1:-build/aic_fw.elf}
echo "Auditing $ELF..."
# Ensure no accidental references to SPI Flash controller (0x40100000/0x08000000 write) or eFUSE (0x40500000+efuse)
if arm-none-eabi-objdump -d "$ELF" | grep -E "0800[0-9a-f]{4}|083f[d-f][0-9a-f]{3}" >/dev/null; then
    echo "WARN: Found references to protected Flash regions (0x0800xxxx / 0x083fdxxx)!"
    exit 1
fi
echo "Audit passed: no protected Flash references."
