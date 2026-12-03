#!/bin/sh
# Examine the disassembly of a build for the operations that can make the dongle useless.
#   sh firmware/audit.sh application.asm [application.axf]
# The checks are in audit.py (the description of each check is at its start). The .axf next to the .asm gives
# the addresses of the ROM functions; arm-none-eabi-nm comes from $NM, from $ARM_GCC_TOOLCHAIN, or from PATH.
# It prints what it finds and stops with an error on anything that is not expected.
set -eu
[ $# -ge 1 ] || { echo "usage: sh firmware/audit.sh application.asm [application.axf]" >&2; exit 2; }
exec python3 -I "$(dirname "$0")/audit.py" "$@"
