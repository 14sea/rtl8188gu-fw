# RTL8188GU (Ameba-Z) dongle: TODO

Note: the directories `ota2/outNN` in this text are the outputs of `mk_sdk_ota2.py` on the author's computer.
They are not in the repository (the images contain vendor code, and some contain WiFi credentials).
Paths that start with `ota2/` are in `host/ota2/`.

Status and facts: see the `ota2/` scripts, the notes in each script header, and the SDK project sources in
`firmware/src/`. This list was put in a new order on
2026-11-28; the old item numbers are given in the "Done" part. Updated on 2026-12-04.

## State (2026-12-04)

The flash of the dongle was written back from the backup on 2026-11-29. On 2026-12-03 three one-shot test
images of the game firmware were written (flash 0x100000 and the system data, see "Changes of 2026-12-03"
below). On 2026-12-04 the game firmware with the page in English was written as a one-shot image, then as a
**resident image**: the dongle is the game access point now. The test scores in sector 0x7000 were erased
before. The vendor's CD image is not complete (our image is at 0x100000). `ota2/restore_factory.sh` writes back
0x7000 and the CD area from the backup; write 0x5000 and 0x6000 with 4096 bytes of 0xFF by hand first.

Two functions operate in an SDK firmware of our own. The two are one-shot test images (OTA2): the dongle goes
back to the vendor firmware at the next start.

- **Network bridge for Linux without a WiFi driver** (`usb_nic.c`, `wifi_cfg.c`; image `ota2/out22`).
  The Linux kernel driver cdc_subset makes `usb0`; the firmware is a bridge to the WiFi network. The host sets the
  WiFi name and password (`ota2/nic_cfg.py`); they are in flash sector 0x7000, not in the firmware.
- **WiFi streaming CD-ROM** (`usb_cd.c`, `netblk.c`; image `ota2/out15`). The host reads a CD; the blocks come
  through WiFi and HTTPS from `ipxe.iso` on the user's server.

- **Resident game access point** (2026-11-28; `ap_portal.c`, `score_store.c`, image `ota2/out30`). The dongle
  needs only a 5 V supply. It makes the open network `Dongle-Arcade` with a captive portal and one page with two
  games; the high scores stay in flash sector 0x7000. It was on the dongle from 2026-11-28 to 2026-11-29, and again from 2026-12-04 (page in English; see "State"). The image is
  resident with the stub of `ota2/stub_resident.py`: start counters in flash sector 0x3000, and the vendor
  firmware comes back after three starts in sequence that did not operate for 10 s (the user can do this on
  purpose: plug in and pull out three times), or after `http://192.168.4.1/x?k=KEY`. The CD area is an empty
  disc in that image. This is the item "resident firmware with a way back" of the 2026-11-28 list (now removed) and a part of
  item 8, done in a different way than the list below says. Tests: `ota2/ap_test.sh` (needs a second WiFi adapter in WSL).

What the network bridge is for: a Linux with a full WiFi software stack does not need it. With the vendor firmware
the dongle operates on Ubuntu 26.04 (kernel 7.0) with no installation (test on 2026-11-28: interface 3 s after the
plug, download at 5.9 MB/s, the same as the built-in card; the test script is not in this repository). The bridge is for
systems that have only the kernel driver cdc_subset (an initramfs such as esp32-ramboot Stage 1, an installer,
an old kernel), and for networks where the dongle must do the login itself (item 2).

Limits of the hardware that we know:

- The USB device controller has three fixed shapes: WiFi dongle, iNIC (one vendor-class interface, two bulk
  endpoints), CD-ROM. There is no HID and no device with two functions. Only the USB ID and the strings are ours.
- The network shape has a driver only in Linux (cdc_subset). Windows and macOS have none.
- 256 KB RAM (about 11 KB of heap free in a TLS handshake), 2 MB flash, 2.4 GHz with one antenna.
- No debug port on the board: a firmware that does not start and does not go back to the vendor firmware cannot
  be repaired.

## Next, in this order

1. **CD first, network bridge after the eject; use it with esp32-ramboot Stage 1.**
   One firmware with the two functions. It starts as the CD; when the host ejects the CD, it changes to the
   network bridge (the vendor firmware changes from CD to WiFi dongle in this way: SIE rerun, bit 4 of 0x400C2000).
   Then Stage 1 of esp32-ramboot needs only the kernel driver cdc_subset for the network: no WiFi driver, no
   firmware file, no wpa_supplicant (that work stopped on 2026-11-26).
   Steps: (a) change the USB shape while the firmware runs (not tested with our firmware); (b) the CD can hold
   `nic_cfg.py` and a short instruction; (c) Stage 1 kernel with cdc_subset, test on a real target computer.
2. **WPA2-Enterprise (eduroam) for the network bridge.** The SDK EAP library is in the build. The configuration
   needs an identity and a password more (control frame, `wifi_cfg.c`, `nic_cfg.py`). First measure the free heap
   in the EAP handshake. Then a Linux computer gets the university network with no 802.1X configuration of its own.
3. **Checks of the existing functions that are not done.**
   - `nic_cfg.py --if usb0` (through the interface of the kernel driver, needs root).
   - The scan interval of 1 s in `wifi_cfg.c` after "network not found" (changed for `out22`, not tested).
   - One HTTPS request took 5.1 s through the bridge (2026-11-28); cause not examined.
   - The network bridge on a Linux computer without WSL and usbipd.
   - The CD function with the CD drivers of Linux and Windows (only `ota2/cd_client.py` read it).
   - Boot of a computer from the CD (OptiPlex 980: legacy BIOS; M91p: UEFI). The USB device comes 15 s after
     the start, possibly too late for the BIOS; then the CD must start at once and answer "not ready".
4. **Configuration without a host tool.** With no configuration in the flash the dongle makes an access point
   with a small web page for the WiFi name and password. Access point mode operates (the game firmware); the
   page for the WiFi name and password is not written. The network bridge and the game firmware use the same
   sector 0x7000: one firmware with the two functions needs a new sector plan.
5. **The rest of the tests of the changes of 2026-12-03** (the one-shot tests are done, see below).
   - A client that sends many scores: the erase limit (16 erases, then RAM only). At most one erase each
     13 minutes, so this test takes some hours.
   - The network bridge and the CD-ROM with `flash_word()` and the one erase function of `wifi_cfg.c`.
6. **Network bridge: IPv6 and transfer rate.** IPv6 does not operate (neighbor discovery is not translated).
   The rate is 2.5 MB/s in one download test; the task looks for host frames each 1 ms.
7. **WiFi CD: transfer rate.** 45 KB/s now (one request of 4 KB each 90 ms). Ideas: a larger TLS record buffer,
   read ahead, plain HTTP in a local network, a smaller task stack (4096 words, about 900 used) for more cache.
8. **Operation on a USB power supply, without a host.** The WiFi stack is in the dongle. Possible: a relay that
   asks the user's server and sends Wake-on-LAN frames in the local network; a monitor that tests the gateway
   and the internet and reports. The HTTPS client and raw frame transmission are tested.
   Two more ideas (2026-11-28, not tested):
   - **Host presence probe.** The dongle is in a USB port of a computer. It reports to the server if the
     computer is on, off or in sleep: the firmware can see if the host does the USB enumeration and if the bus
     is in suspend. First find out if the USB controller status lets the firmware tell these states apart, and
     if the port has power when the computer is off. Together with the Wake-on-LAN relay, one dongle can show
     the state of a computer and start it.
   - **Spectrum monitor.** The dongle does the 2.4 GHz power spectrum scan of item 9 at intervals and sends
     the result to the server. The scan function must operate first (item 9).
   What a stand-alone dongle needs before these: the resident firmware with a way back (done, see "State"), a
   way to give it the WiFi name and password with no host (item 4), and the time from the network (it has no
   clock; the certificate check does not look at the dates now).
9. **Measurement functions.**
   - Report the WiFi scan result to the host (the scan is tested).
   - Capture of 802.11 frames (SDK promiscuous mode, in the build) through the network interface. Not tested.
   - 2.4 GHz spectrum scan on the M4 (PSD): BB 0x808 tone index [9:0] + trigger bit 22, report 0x8B4 [15:0],
     128 points per 20 MHz, RF reg 0x18 selects the channel (vendor driver McMCCRU/rtl8188gu,
     hal/phydm/phydm_psd.c). M4 view of the WLAN registers: 0x40080000. Not tested.

## Changes of 2026-12-03

After a review of the full repository. Host tests and the audit pass. Tested on the dongle on 2026-12-03 as a
one-shot image of the game firmware (three images, each written with `flash_ota2.sh`):
`ap_test.sh` 15 of 15; the scores in flash 0x7000 after a power-off (two times); a wrong select word stopped
`flash_ota2.sh` before a write. The dongle test found two errors in `ap_portal.c` (repaired, see the list).

- `score_store.c`, `ap_portal.c`: a score goes into the RAM list; `score_flush()` writes to the flash at most
  each 30 s; not more than 16 erases after each start. A power cut in a compaction can still lose older
  scores (the host test shows this in some cases); it does not make text that is not valid.
- `ap_portal.c`: the time limits of the web server (5 s for the request, 15 s for the answer); the answer is
  sent with non-blocking writes (lwIP 1.4.1 has no send time limit). Found on the dongle: (1) a non-blocking
  write gives ENOMEM when lwIP has no memory for a segment: it is temporary, like EWOULDBLOCK (the first
  version stopped the page after 4380 bytes); (2) a normal close keeps the unacknowledged data of a client
  that does not acknowledge in the lwIP heap (MEM_SIZE 5 KB) for minutes of retransmissions, and the next
  answers get no memory (the next client waited 29.5 s). Now HTTP uses the netconn API, and a connection
  whose answer did not go out is aborted with tcp_abort() (RST) in the tcpip thread. Result: 14.6 s.
- `main.c`: all writes to the result sector go through `flash_word()`, which checks the offset.
  `wifi_cfg.c`: one erase function.
- `firmware/audit.py` (new, `audit.sh` calls it): exact list of the functions that write, one erase call with
  constant arguments, addresses of dangerous functions in literal data (also ROM functions, from the .axf),
  eFUSE. Tested: the three firmware modes pass; nine changed disassemblies with a bad operation all fail.
- `host/ota2/check_write.py` (new): checks of `flash_ota2.sh` before the write and of the select word after it
  (compared as a number); `write_ranges.sh` refuses `--allow-sysdata` and stops if OTA2 is selected.
  Tested with flash image files, and on the dongle (the stop with a wrong select word, three good writes).
- `rtl_mem.py`: stops with more than one dongle (`RTL_USB_DEV` selects one).
- `mk_sdk_ota2.py`, `mk_ota2.py`: all checks before the output files are written; the files are written
  under a temporary name first. With the old source, `mk_sdk_ota2.py --resident` makes the same image as
  `out30`, byte for byte.

## Not possible, or not useful

- **USB keyboard + boot CD as one device** (headless install stick): no HID shape, no device with two functions.
  The ESP32-S3 KVM firmware does HID + mass storage.
- **Network for Windows or macOS without a driver**: the descriptors of CDC-NCM/RNDIS/ECM are not possible.
- **iPXE from the CD that then uses the dongle as its network card**: iPXE has no driver for this interface.
  The software that starts from the CD must be a Linux kernel with cdc_subset; that kernel does not fit in the
  2 MB flash, it must come through the WiFi CD.
- **Raw IQ samples (SDR)**: the chip has no such mode.
- **WiFi repeater** (station and access point at the same time): one radio, half the rate, little RAM.

## Done

- **Test cycle without unplug** (2026-11-28): `rtl_reset.py` restarts the chip from the host (RAM only); the test
  images restart themselves; `ota2/flash_ota2.sh`, `ota2/run_test.sh`,
  `ota2/scan_read.py`. A new image takes about 5 minutes to write; to run the same image again takes 90 s.
- **M4 WiFi stack** (old item 3; images `out9`, `out10`): Ameba-Z SDK lib_wlan runs on this chip. Scan,
  connection to WPA2 in 2.6 s, DHCP, HTTP download of 1 MB at 192 KB/s with lwIP in the firmware.
  Necessary SDK change: `heap_5.c` (the boot loader export table of the dongle has one more entry than the SDK
  structure, so boot_ram_end was a flash address).
- **USB controller in an SDK firmware** (old item 3; images `out11`, `out12`): the start sequence of the vendor
  firmware with the ROM USOC driver. The SDK's USOC_Dongle_InitThread alone does not start the controller.
  USB and WiFi operate together.
- **CD-ROM function** (old item 5; image `out13`): Bulk-Only and SCSI in `usb_cd.c`. The CD image in the flash
  is read correctly at 2.3 MB/s. Test: `CD_CLIENT=1 bash ota2/run_test.sh BUSID`.
- **TLS client** (image `out14`): polarssl 1.3.8 with the full configuration (ECDHE-ECDSA, AES-GCM), record
  buffer 5120 bytes, heap 124 KB. Handshake with certificate check in 6.5 s.
- **WiFi streaming CD** (old item 5; image `out15`): `netblk.c` gets sectors from the read-only instance of
  an HTTPS sector server (not in this repository). 512 KB correct in
  11.4 s. Test: `CD_CLIENT=1 CD_WAIT=45 CD_CLIENT_ARGS="--iso ota2/ref/ipxe.iso" bash ota2/run_test.sh BUSID 330`.
- **Network bridge** (old item 3; images `out19`, `out20`): iNIC shape, one buffer descriptor is one Ethernet
  frame; bridge with MAC address translation (Ethernet, ARP, DHCP; IPv4). Important: the WiFi driver drops
  received IPv4 frames that are not for the address of the lwIP interface, if that address is not 0.
  With `ota2/nic_client.py` (test ID 0bda:b711): DHCP, ping, 1514-byte frames, DNS good. With the kernel driver
  cdc_subset (ID 0525:a4a2, `sudo bash ota2/nic_host_test.sh`): DHCP in 5.6 s, ping with no loss, 5 MB in 2.07 s.
- **WiFi configuration from the host** (images `out21`, `out22`): control frames with EtherType 0x88B5,
  `ota2/nic_cfg.py set|get|forget`, flash sector 0x7000 (plain text). Tested: set, connection, restart with
  automatic connection, forget, set again. The firmware images have no password and no token.
- **iNIC shape of the vendor firmware** (old item 3, 2026-11-27, `ota2/mk_ota2_inic.py`): one interface
  FF/FF/FF, EP2 IN and EP3 OUT. The restart after about 24 s then was probably the 30 s timer of the vendor CD
  task (it is in the disassembly: 0x7530 ticks without a command, then the change to the dongle shape; not tested).
