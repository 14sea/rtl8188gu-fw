#!/bin/sh
# Download lwIP 2.1.3 (the TCP/IP stack of the firmware) into aic8800-lab/lwip and make sure that it is the
# official release. Run it one time before the first build:
#   sh aic8800-lab/fw/get_lwip.sh
# The archive comes from the lwIP project at savannah.nongnu.org. lwIP has a BSD licence (lwip/COPYING).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
DEST=$HERE/../lwip
URL=https://download.savannah.nongnu.org/releases/lwip/lwip-2.1.3.zip
SHA256=e1f31d57d9d7e4e23ec2b76633089e3ed3d69324683683877c79f99f71e5b08c

if [ -f "$DEST/src/core/tcp.c" ]; then
	echo "lwIP is already in $DEST"
	exit 0
fi
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
curl -sSfL -o "$TMP/lwip.zip" "$URL"
echo "$SHA256  $TMP/lwip.zip" | sha256sum -c -
unzip -q "$TMP/lwip.zip" -d "$TMP"
mkdir -p "$DEST"
cp -r "$TMP/lwip-2.1.3/src" "$TMP/lwip-2.1.3/COPYING" "$DEST/"
echo "lwIP 2.1.3 is in $DEST"
