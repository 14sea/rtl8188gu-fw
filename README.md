# rtl8188gu-fw

Firmware of your own for the Realtek RTL8188GU USB WiFi dongle, and the tools to put it there through USB.

[中文說明](README.zh.md)

> **WARNING.** This dongle has no debug port. If you write the wrong data to its flash, you cannot repair it.
> All work was done on one dongle. Read [Safety](#safety) before you write to a dongle.

## What this is

The RTL8188GU is sold as a low-cost "driver-free" WiFi dongle. The chip in it is an RTL8710BU ("Ameba-Z"):
a Cortex-M4 microcontroller with 256 KB of RAM, 2 MB of flash and a 2.4 GHz WiFi radio. The vendor firmware
uses almost none of this.

This repository contains:

- Host tools that read and write the memory and the flash of the dongle through USB. No hardware change is
  necessary.
- A method to start firmware of your own from the free part of the flash, with a way back to the vendor firmware.
- Firmware that is built with the Realtek SDK. The SDK is not in this repository.

## What the firmware can do

One source tree builds different firmware. You select the mode in `firmware/src/main.c`.

| Mode | What the dongle does | Test status |
|---|---|---|
| Game access point (`AP_PORTAL`) | Needs only a 5 V supply. Makes an open WiFi network with a captive portal. Each client gets one web page with two small games. The high scores stay in the flash. | Tested, resident |
| Network bridge (`USB_FUNCTION 2`) | A Linux computer with no WiFi driver gets a network interface (kernel driver `cdc_subset`). The dongle connects to the WiFi network. | Tested as a one-shot image |
| WiFi CD-ROM (`USB_FUNCTION 1`) | The computer sees a CD-ROM drive. The dongle gets the blocks from an HTTPS server. | Tested as a one-shot image |
| Tests (`REARM_TEST`) | Tests of the start method. | Tested |

"One-shot" means: the image runs one time, then the vendor firmware starts again.
"Resident" means: the image starts at each power-on.

## Safety

- **Make a backup of the full flash first.** You need it to build images and to go back.
- **Do not write below 0x10000**, but for the sectors that the tools know (0x3000, 0x5000, 0x6000, 0x7000).
  `rtl_flash.py` refuses other addresses in that range. The boot loader and the vendor firmware are there.
- **Do not change the word at 0x10000** (length of the CD image). The vendor firmware uses it.
- **Keep the vendor firmware.** It is the only way to write the flash. All images of this project go into the
  area of the vendor's driver CD (0x11000 and up).
- **Use the one-shot stub for each new firmware.** Use the resident stub only for firmware that passed its
  test as a one-shot image.
- **Run `firmware/audit.sh` after each build.** `firmware/build.sh` does this. It examines the disassembly and
  stops if the firmware can write to flash where it must not, or can write to the eFUSE. Only five functions
  can write to the flash, and only one erase call is permitted (one sector, constant address 0x7000). The
  checks are listed at the start of `firmware/audit.py`.
- **`flash_ota2.sh` does checks before it writes.** It stops with "nothing written" if the image and the system
  data file do not agree, if the boot loader would not start the image, if the system data on the dongle
  has other bytes than the file (after the first 8), or if an OTA2 image is selected on the dongle now. The
  checks are in `host/ota2/check_write.py`. `write_ranges.sh` does not write the system data.
- **Connect only one dongle.** The host tools stop if they find more than one 0bda:b711 device. To select
  one, set `RTL_USB_DEV` to its sysfs name (for example `RTL_USB_DEV=1-1`).
- The access point of the game firmware has no password. Each person near the dongle can connect to it.

## Hardware facts

Flash map (2 MB, at 0x08000000 in the address space of the chip):

| Offset | Contents |
|---|---|
| 0x00000 | Boot loader |
| 0x03000 | Free. The resident stub keeps its start counters here |
| 0x05000 | System data of the boot loader: OTA2 address (+0), OTA select word (+4) |
| 0x06000 | Free. The test firmware writes its results here |
| 0x07000 | Free. High scores (game firmware) or WiFi configuration (network bridge) |
| 0x08000 | Vendor firmware ("OTA1") |
| 0x10000 | Length of the CD image |
| 0x11000 | CD image of the vendor (ISO 9660, Windows driver). Our images go here, at 0x100000 |

Boot selection. The boot loader reads the select word and finds its lowest 1 bit.
If there is no 1 bit, or the bit index is even, it starts the vendor firmware and does not look at the OTA2
address. If the index is odd, it reads the OTA2 address. It does no range check on that address. Then it
examines the signature of the image, and starts the image or the vendor firmware.
A flash program operation can only change bits from 1 to 0. Thus each change of the selection uses one bit.

USB. The device controller has three fixed shapes: WiFi dongle, CD-ROM, and a vendor-class interface with two
bulk endpoints. Firmware can set the USB ID and the strings, not the shape.

## Repository layout

```
firmware/src, inc     source of the firmware (main.c, ap_portal.c, score_store.c, usb_nic.c, usb_cd.c, ...)
firmware/sdk.patch    changes to 7 files of the SDK
firmware/project.patch  changes to 3 files of the SDK example project
firmware/setup_sdk.sh, build.sh, audit.sh
host/                 rtl_mem.py, rtl_flash.py, rtl_reset.py (memory, flash, restart through USB)
host/ota2/            image tools (mk_sdk_ota2.py, stub_resident.py), write scripts, tests
host/*.sh, *.patch    WSL2 only: kernel module rtl8xxxu with firmware built in, usbipd helpers
docs/TODO.md          work that is not done, and a record of what is done
aic8800-lab/          experimental work on a second dongle, the AIC8800DC (refer to its README.md)
docs/AIC8800DC_STATUS.md  status of the AIC8800DC work (in Chinese)
```

## Requirements

- An RTL8188GU dongle (USB ID 0bda:1a2b as a CD-ROM, 0bda:b711 as a WiFi dongle).
- Linux with the kernel driver `rtl8xxxu`. The dongle must be in WiFi mode and its network interface must be
  down. Install `host/60-rtl8188gu-usbfs.rules` (the file tells you how): then the tools can use the dongle with
  no root, and NetworkManager does not set the interface up. The kernel driver and the tools use the same
  register channel of the chip. Do not write the flash while the driver operates the radio.
- Python 3. For the image tools: `pip install keystone-engine capstone`. For the stub test: `unicorn`.
- Arm GNU Toolchain 13.3.rel1 (`arm-none-eabi`).
- The Realtek SDK, revision 63d5484 of `Ameba-AIoT/ameba-rtos-1` (see `firmware/setup_sdk.sh`).

Environment variables:

| Variable | Used by | Value |
|---|---|---|
| `AMEBA_SDK` | `setup_sdk.sh`, `build.sh` | Directory of the SDK. Default: `~/ameba-rtos-1` |
| `ARM_GCC_TOOLCHAIN` | `build.sh`, `audit.sh` | Directory of `arm-none-eabi-gcc`, with `/` at the end. Default: from `PATH` |
| `ARM_GNU_PREFIX` | `mk_sdk_ota2.py` | Prefix of `objcopy` and `nm`, for example `/opt/arm/bin/arm-none-eabi-`. Default: `arm-none-eabi-` |
| `RTL_USB_DEV` | host tools | sysfs name of the dongle, when more than one is connected |

`firmware/sdk.patch` changes 7 files of the SDK:

| File | Change |
|---|---|
| `lwip_v1.4.1/port/realtek/freertos/ethernetif.c` | A hook for each received WiFi frame (the network bridge) |
| `polarssl-1.3.8/include/polarssl/config.h` | No RSA configuration; TLS record buffer 5120 bytes (the default does not fit in the heap) |
| `freertos_v8.1.2/.../ARM_CM4F/port.c` | A stack overflow is recorded, then the firmware restarts |
| `freertos_v8.1.2/.../MemMang/heap_5.c` | The heap start: the boot loader of the dongle has one more entry in its export table |
| `8711b/cmsis/device/app_start.c` | Progress markers in the result sector |
| `8711b/fwlib/include/rtl8710b.h` | System data at 0x5000, not 0x9000 |
| `8711b/fwlib/ram_lib/startup.c` | Progress markers; no eFUSE write (the SDK can burn a random MAC address) |

Most of the work was done in WSL2 with usbipd-win. The procedure below was also done from a new clone on a
computer with Ubuntu 26.04 and no WSL. `flash_ota2.sh` and `write_ranges.sh` call `usbipd.exe` only when the
dongle is not there, so they operate on such a computer too (`write_ranges.sh` was not run there).
`run_test.sh` is for WSL only: on a Linux computer use `rtl_reset.py`.

## Procedure

1. Make a backup. This takes 5 to 10 minutes.
   ```
   mkdir backup
   python3 host/rtl_mem.py dump 0x08000000 2097152 backup/flash.bin
   ```
   Make the backup again and compare the two files.
2. Set up the SDK and build.
   ```
   sh firmware/setup_sdk.sh
   sh firmware/build.sh
   ```
3. Read the select word of the dongle. Then make the image.
   ```
   python3 host/rtl_mem.py r32 0x08005004 1
   python3 host/ota2/mk_sdk_ota2.py $AMEBA_SDK/project/rtl8188gu_fw/GCC-RELEASE/application/Debug/bin/application.axf \
       backup/flash.bin out --sele <select word>
   ```
   The tool prints the select word that the dongle must have after the write. It stops, and writes no file,
   if the select word that you give does not select the vendor firmware, or if one bit less does not select
   OTA2.
4. Erase the result sector, then write the image and select it.
   ```
   python3 host/rtl_flash.py write 0x6000 ff4k.bin --allow-scratch
   bash host/ota2/flash_ota2.sh out/ota2_0x100000.bin 0x100000 out/sysdata_0x5000.bin <new select word> <busid>
   ```
   `ff4k.bin` is a file of 4096 bytes with the value 0xFF. The script writes the system data only after the
   image is written and read back. You can write the new select word with or without `0x`.
5. Start the image: `python3 host/rtl_reset.py`, or remove the dongle and connect it again.
6. After the test, remove the dongle and connect it again. The vendor firmware starts.

For a resident image, do steps 3 to 5 again with `--resident`. The sector 0x3000 must be erased first
(`--allow-arm`). The first time you use the resident stub on a dongle, use `--resident-trial`: the vendor
firmware is selected before the new stub runs.

## The game access point

- Network name `Dongle-Arcade`, no password, address 192.168.4.1.
- The page is in English (`firmware/src/game.html`): "Dongle Arcade" with the games Snake and Block Rain.
- Each DNS name gives 192.168.4.1. Each HTTP request for a different site gets a redirect to the page, so
  phones and computers show the page by themselves.
- `/` the page. `/s` the high scores. `/d` a diagnosis page. `/x?k=KEY` selects the vendor firmware for the
  next power-on. `setup_sdk.sh` makes a random KEY for your copy (`inc/portal_key.h` in the SDK project).
  `host/ota2/ap_vendor.sh` does this request from a second WiFi adapter.
- A new high score goes into the list in RAM at once. The firmware writes the lists to the flash at most once
  each 30 seconds. Thus a score from the last 30 seconds before a power-off can be lost. After each start, the
  firmware erases the score sector not more than 16 times. When this limit is used, the scores stay in RAM
  until the next start. Thus a client that sends many scores cannot wear out the flash.
- The web server has one task. It closes a connection that does not send its request in 5 seconds. It
  aborts a connection that does not take the answer in 15 seconds (RST): thus the data that the client did
  not acknowledge does not stay in the 5 KB heap of lwIP. Thus one slow client cannot stop the server for
  the others.

## How the resident start works

The stub in `host/ota2/stub_resident.py` runs before the firmware at each start. It keeps two counters in the
flash sector 0x3000: A (starts) and S (good starts). Each counter is a row of bits that go to 0 one after the
other, so no erase is necessary.

- If A - S is less than 3, the stub adds 1 to A and starts the firmware.
- If not, the stub clears one bit of the select word. The next start is the vendor firmware.

The firmware makes S equal to A when it operated for 10 seconds. Thus firmware that does not operate goes away
after three starts. To go back on purpose: connect the dongle and remove it in less than 10 seconds, three
times. Connect it one more time (the game firmware runs one last time). Then the vendor firmware starts.

The stub writes one word at each start. It does not erase. The system data sector is not written while the
firmware is resident, but for the one bit that goes back to the vendor firmware.

## Tests

| Command | What it tests |
|---|---|
| `python host/ota2/stub_resident.py test` | The stub in an emulator: more than 2000 states of the counters, also random data |
| `gcc -DHOST_TEST -DSTORE='"../../firmware/src/score_store.c"' host/ota2/score_test.c` | The high score log: restarts, a full sector, power cuts, random data |
| `sudo bash host/ota2/ap_test.sh` | The access point, from a second WiFi adapter: scan, DHCP, DNS, redirect, page, scores, the time limits of the web server (a silent client, a slow request, a client that does not acknowledge) |
| `sh firmware/audit.sh .../application.asm` | The build: callers of the flash write and erase functions, their arguments, function addresses in data, eFUSE |
| `python3 host/ota2/check_write.py --flash FILE ...` | The checks of `flash_ota2.sh`, on a flash image file instead of the dongle |

## What was tested, and what was not

Tested on one dongle (RTL8710BU rev A, SMIC, ROM version 1): all the tests above; power from a USB charger;
the way back with the plug-in procedure (three times) and with `/x`; the high scores after power-off; the
full procedure from a new clone on a second computer (Ubuntu 26.04, no WSL), where the image had the same
SHA-256 as the image from the first computer.

Not tested: a second dongle; the network bridge and the CD-ROM as resident images.

**Changes of 2026-12-03.** Tested on the dongle as a one-shot image of the game firmware:

- `ap_test.sh`: all 15 tests pass. A silent client and a slow request are closed after 5.0 s; a client that
  does not acknowledge stops the server for 14.6 s, then the next client gets the full page.
- The high scores: after a power-off, the scores of the test are in flash 0x7000 (two times). The lists
  come back at the next start.
- `flash_ota2.sh` with the checks of `check_write.py`: a wrong select word stopped it before a write; three
  writes with the correct values passed. After each test the one-shot stub selected the vendor firmware.

The dongle test found two errors that the host tests did not find. Both are repaired and tested:

- With `MSG_DONTWAIT`, lwIP 1.4.1 gives ENOMEM when it has no free memory for a segment. The first version
  closed the connection then: the page stopped after 4380 of 9537 bytes.
- A normal close keeps the data that the client did not acknowledge in the lwIP heap (5 KB) for minutes.
  Then the next client waited 29.5 s and got no page. Now the web server uses the netconn API and aborts
  such a connection.

**Resident image of 2026-12-04.** The game page in English (the code did not change; the build passes the
audit). Written first as a one-shot image, then as a resident image with `flash_ota2.sh`. The page and the
access point operate after a power-on, also from a USB charger. Thus the changes of 2026-12-03 are now
tested as a resident image too.

Not tested on the dongle: the limit of 16 erases (host test only); the network bridge and the CD-ROM with these
changes (the builds pass the audit); the stop of `rtl_mem.py` with two dongles (tested with a simulated sysfs).

With the old source, `mk_sdk_ota2.py --resident` still makes the same image as before, byte for byte.

## Known problems (not repaired)

- The key of `/x` has 8 hexadecimal digits (32 bits). The web server does not limit the number of tries. A
  person who finds the key can only select the vendor firmware for the next power-on.
- A power cut while the firmware compacts the score sector can lose older high scores. The text in the sector
  stays valid (the host test shows this).
- `host/60-rtl8188gu-usbfs.rules` gives read and write access to the dongle to each local user (mode 0666).
  Thus each user can write its flash. Remove the file when the work is done.
- The AIC8800DC firmware has its own list: refer to
  [aic8800-lab/README.md](aic8800-lab/README.md#known-problems-not-repaired).

## Other dongle: AIC8800DC (experimental)

The directory `aic8800-lab/` contains work on a second dongle, the AIC8800DC. Its firmware starts the same game
access point from the flash of that chip. On 2026-12-08, one client connected on the device and got the game
page. The host must still start the chip after each power-on. Refer to
[aic8800-lab/README.md](aic8800-lab/README.md).

## License

The files of this project are under the MIT license (see `LICENSE`). The Realtek SDK is not part of this
repository; `sdk.patch` and `project.patch` are changes to files of that SDK. The vendor firmware, the flash
backup and the WiFi firmware files for the kernel driver are not part of this repository.
