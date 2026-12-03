#!/bin/sh
# Build the firmware in the SDK project that setup_sdk.sh made, then examine the result.
#   sh firmware/build.sh         AMEBA_SDK=<SDK>, ARM_GCC_TOOLCHAIN=<directory of arm-none-eabi-gcc, with / at the end>
# Compiler: Arm GNU Toolchain 13.3.rel1 (arm-none-eabi). The mode of the firmware is set in src/main.c
# (AP_PORTAL, REARM_TEST, USB_FUNCTION).
# Result: $AMEBA_SDK/project/rtl8188gu_fw/GCC-RELEASE/application/Debug/bin/application.axf
# Then: audit.sh (stops with an error if the firmware can write to flash where it must not).
set -eu
F=$(cd "$(dirname "$0")" && pwd)
SDK=${AMEBA_SDK:-$HOME/ameba-rtos-1}
G=$SDK/project/rtl8188gu_fw/GCC-RELEASE
if [ -n "${ARM_GCC_TOOLCHAIN:-}" ]; then
    TC=$ARM_GCC_TOOLCHAIN
elif command -v arm-none-eabi-gcc >/dev/null; then
    TC=$(dirname "$(command -v arm-none-eabi-gcc)")/
else
    echo "no arm-none-eabi-gcc: set ARM_GCC_TOOLCHAIN=<directory of arm-none-eabi-gcc>/" >&2; exit 1
fi
cd "$G"
# The SDK makefile does not know that the .c files depend on our headers: compile all our files each time.
for f in "$F"/src/*.c; do rm -f "../src/$(basename "$f" .c).o"; done
# The SDK makefile copies each object file into application/Debug/obj, a directory that its target
# "prerequirement" makes. In a parallel build of a new project the copies come before the directory, and the
# link then finds nothing. So: make the directory first; if it was not there, compile all files again.
if [ ! -d application/Debug/obj ]; then
    make -f application.mk prerequirement ARM_GCC_TOOLCHAIN="$TC" > prerequirement.log 2>&1
    find "$SDK/component" ../src -name '*.o' -delete
fi
make -f application.mk application ota_idx=1 -j"$(nproc)" ARM_GCC_TOOLCHAIN="$TC" \
    LIBFLAGS="-L../../../component/soc/realtek/8711b/misc/bsp/lib/common/GCC/ -l_platform -l_wlan -l_xmodem -l_eap -l_http -l_wps -l_p2p -l_rtlstd -l_websocket -lm -lc -lnosys -lgcc" \
    > build.log 2>&1 || { grep -nE '\.c:[0-9]+:[0-9]+: error|undefined reference' build.log | head -n 20; echo "build failed: see $G/build.log" >&2; exit 1; }
echo "built: $G/application/Debug/bin/application.axf"
NM="${TC}arm-none-eabi-nm" sh "$F/audit.sh" "$G/application/Debug/bin/application.asm"
