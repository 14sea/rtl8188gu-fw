#!/bin/sh
# Put this firmware into a copy of the Realtek Ameba-Z SDK as the project "rtl8188gu_fw".
#   sh firmware/setup_sdk.sh             AMEBA_SDK=<path of the SDK>, default ~/ameba-rtos-1
# The SDK is not in this repository. Get it first (a small part of it is sufficient):
#   git clone --filter=blob:none --sparse https://github.com/Ameba-AIoT/ameba-rtos-1.git ~/ameba-rtos-1
#   cd ~/ameba-rtos-1 && git checkout 63d54848534113c50e4e78d0ba45359be9ef7e0f
#   git sparse-checkout set component/common component/os component/soc/realtek/8711b project/realtek_amebaz_va0_example
# What the script does:
#   1. applies sdk.patch to the SDK (7 files: see the list in README.md)
#   2. makes project/rtl8188gu_fw from the SDK example project and applies project.patch
#   3. links the source files of firmware/src and firmware/inc into the project (the repository keeps the only copy)
#   4. makes the files that are not in the repository: src/game_page.c (from game.html), inc/portal_key.h (a
#      random key for this copy), and the two secret headers from their examples if they are not there
# It is safe to run it again.
set -eu
F=$(cd "$(dirname "$0")" && pwd)
SDK=${AMEBA_SDK:-$HOME/ameba-rtos-1}
EX=$SDK/project/realtek_amebaz_va0_example
PRJ=$SDK/project/rtl8188gu_fw
[ -d "$EX" ] || { echo "no SDK at $SDK: see the instructions at the start of this script" >&2; exit 1; }

cd "$SDK"
if git apply --check "$F/sdk.patch" 2>/dev/null; then
    git apply "$F/sdk.patch"
    echo "sdk.patch applied"
elif git apply --check -R "$F/sdk.patch" 2>/dev/null; then
    echo "sdk.patch is applied already"
else
    echo "sdk.patch does not apply: is this SDK revision 63d5484?" >&2; exit 1
fi

if [ ! -d "$PRJ" ]; then
    cp -r "$EX" "$PRJ"
    (cd "$PRJ" && patch --binary -s -p1 < "$F/project.patch")    # --binary: one of the files has CR LF line ends
    echo "project made: $PRJ"
fi
for f in "$F"/src/*.c; do ln -sf "$f" "$PRJ/src/$(basename "$f")"; done
for f in "$F"/inc/*.h; do ln -sf "$f" "$PRJ/inc/$(basename "$f")"; done
python3 "$F/../host/ota2/mk_game_page.py" "$F/src/game.html" "$PRJ/src/game_page.c"
if [ ! -f "$PRJ/inc/portal_key.h" ]; then
    python3 -c 'import secrets; print("/* key of the page http://192.168.4.1/x?k=KEY of ap_portal.c: made by setup_sdk.sh for this copy */\n#define PORTAL_KEY \"%s\"" % secrets.token_hex(4))' > "$PRJ/inc/portal_key.h"
    echo "new key in $PRJ/inc/portal_key.h"
fi
for n in wifi_secrets clouddisk_secrets; do
    [ -f "$PRJ/inc/$n.h" ] || cp "$F/inc/$n.h.example" "$PRJ/inc/$n.h"
done
echo "done. Build: sh firmware/build.sh"
