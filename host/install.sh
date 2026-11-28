#!/bin/sh
# Install RTL8188GU (RTL8710BU) WiFi support into this WSL: run as root.
#   sudo sh host/install.sh
# Installs: rtl8xxxu.ko (build_module.sh: built from ~/WSL2-Linux-Kernel for the running kernel, firmware built in)
# into /lib/modules/$(uname -r)/updates, the mode switch script and a udev rule that runs it when a 0bda:1a2b
# ("Driver CDROM" mode) device is plugged in. Then it switches any device that is already there.
# Firmware is built into the module because the WSL2 kernel cannot read the distro's /lib/firmware.
set -eu
D=$(cd "$(dirname "$0")" && pwd)
K=$(uname -r)
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ "$(modinfo -F vermagic "$D/rtl8xxxu.ko" | cut -d' ' -f1)" = "$K" ] || { echo "rtl8xxxu.ko is not for kernel $K" >&2; exit 1; }

# remove the sysfs-fallback firmware loader from an earlier version of this script (it did not work)
if [ -e /etc/systemd/system/wsl-fwload.service ]; then
    systemctl disable -q --now wsl-fwload.service || true
    rm -f /etc/systemd/system/wsl-fwload.service
    systemctl daemon-reload
fi
rm -f /usr/local/sbin/wsl_fw_load.sh /etc/udev/rules.d/50-wsl-firmware.rules /etc/sysctl.d/60-wsl-firmware.conf
sysctl -q -w kernel.firmware_config.force_sysfs_fallback=0

install -D -m 644 "$D/rtl8xxxu.ko" "/lib/modules/$K/updates/rtl8xxxu.ko"
install -D -m 644 "$D/fw/rtl8710bufw_SMIC.bin" /lib/firmware/rtlwifi/rtl8710bufw_SMIC.bin
install -D -m 644 "$D/fw/rtl8710bufw_UMC.bin" /lib/firmware/rtlwifi/rtl8710bufw_UMC.bin
install -D -m 755 "$D/rtl_modeswitch.py" /usr/local/sbin/rtl_modeswitch.py
cat > /etc/udev/rules.d/60-rtl-wifi-modeswitch.rules <<'EOF'
# Realtek WiFi dongle in "Driver CDROM" mode: switch it to WiFi mode. Installed by install.sh of rtl8188gu-fw
ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="0bda", ATTR{idProduct}=="1a2b", RUN+="/usr/bin/python3 /usr/local/sbin/rtl_modeswitch.py"
# usbfs access without root for rtl_mem.py (both modes of the dongle)
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="0bda", ATTR{idProduct}=="b711|1a2b", MODE="0666"
EOF
depmod -a "$K"
udevadm control --reload
udevadm trigger --action=change --subsystem-match=usb --attr-match=idVendor=0bda || true
modprobe -r rtl8xxxu 2>/dev/null || true        # unload an older build so the new one is used
modprobe rtl8xxxu
# WiFi encryption (CCMP = ccm(aes), BIP = cmac(aes), TKIP/WEP = arc4) is in modules here. The kernel's own
# request_module runs /sbin/modprobe in the VM's namespace and cannot find them, so load them from the distro,
# now and at every WSL start. Without them: "WPA: Failed to set PTK to the driver", "key addition failed".
printf '# WiFi crypto for WSL2. Installed by install.sh of rtl8188gu-fw\nccm\ncmac\narc4\n' > /etc/modules-load.d/wsl-wifi.conf
modprobe -a ccm cmac arc4
echo "installed; modules: $(lsmod | awk '$1 ~ /rtl8xxxu|mac80211|cfg80211|^ccm|^cmac|^arc4/ {printf "%s ", $1}')"
/usr/bin/python3 /usr/local/sbin/rtl_modeswitch.py || true
# a dongle already in WiFi mode whose probe failed earlier: probe it again
for i in /sys/bus/usb/devices/*:*; do
    [ -e "$i/driver" ] && continue
    [ "$(cat "$i/../idVendor" 2>/dev/null)" = 0bda ] || continue
    echo "probe again: $(basename "$i")"
    echo "$(basename "$i")" > /sys/bus/usb/drivers_probe || true
done
sleep 3
dmesg | grep -E 'rtl8xxxu|RTL8710BU|Firmware revision' | tail -n 4
ls /sys/class/net | grep '^wl' || echo "no wlan interface yet: see dmesg | tail"
