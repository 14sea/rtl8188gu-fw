# aic8800-lab: the game access point on the AIC8800DC

Experimental firmware and host tools for the AIC8800DC USB WiFi dongle (`2604:0013`, Cortex-M4F, ROM + flash XIP).
The goal is the same as the RTL8188GU game access point: an open network `Dongle-Arcade`, and a phone that connects
gets the game page (snake and "block rain") from the dongle.

> **STATUS: EXPERIMENTAL. ONE CLIENT CONNECTED ON THE DEVICE (2026-12-08).** A client completed authentication,
> association, DHCP, ARP and DNS. The author also reports that the client got the HTTP game page.
> The client was a second AIC8800 dongle (`368b:88e5`). A test with a phone is not reported yet.
> The host must still start the chip after each power-on.
> Refer to [docs/AIC8800DC_STATUS.md](../docs/AIC8800DC_STATUS.md) for the full status.

## How it works

- The host starts the chip through USB (`load_fw_xip.py`). It loads the PHY tables, starts the ROM WiFi stack,
  adds the access point (`Dongle-Arcade`, channel 6) and calls the firmware in the flash (`0x08200001`).
- The firmware (`fw/`) runs from the flash at `0x08200000`. It puts hooks into the ROM's tables: one receives all
  frames from the MAC, one is called at each beacon time (TBTT, approximately every 100 ms).
- The firmware answers probe, authentication and association requests itself. It runs lwIP with a small DHCP
  server, a DNS server (each name is `192.168.4.1`) and an HTTP server (the game page, the high scores, and
  `/d` with the counters).
- The host must start the chip again after each power-on. The dongle is not yet a stand-alone access point.

## Safety

- Do not write to the protected flash areas: `0x08000000`–`0x0800AFFF` (boot loader), `0x08010000`–`0x0803EFFF`
  (WiFi firmware) and `0x083FD000`–`0x083FFFFF` (factory calibration). `aic_flash.py` refuses these areas.
- After each build, run `fw/audit.sh`. It stops if the firmware refers to a protected flash address.
- The firmware does not write to the flash. The high scores are in RAM only.

## Requirements

- Linux with access to the USB device (`/dev/bus/usb`).
- Python 3. `aic_mem.py` uses usbfs directly (no `pyusb`). `aic_flash.py` needs `keystone-engine` (it assembles
  a small stub). The analysis tools need `capstone`.
- The Arm GNU toolchain (`arm-none-eabi-gcc`) in `PATH`.
- `curl`, `unzip`, `cpp`, `git`.

## Procedure

1. Get lwIP 2.1.3 (the script checks the SHA-256 of the archive):

   ```sh
   sh aic8800-lab/fw/get_lwip.sh
   ```

2. Get the vendor driver and make the PHY tables. The tables are in the vendor driver (GPL), so they are not in
   this repository:

   ```sh
   cd aic8800-lab
   git clone https://github.com/radxa-pkg/aic8800 driver
   git -C driver checkout 5562c254b0231be34588dc608ec28c4f1d613285
   python3 extract_tables.py
   ```

3. Build and examine the firmware:

   ```sh
   make -C fw
   (cd fw && ./audit.sh build/aic_fw_xip.elf)
   ```

4. Do the test of the portal on the computer (no device necessary):

   ```sh
   make -C fw test
   ```

5. Write the firmware to the flash. The ROM write gate must be open (start from the boot ROM):

   ```sh
   python3 aic_flash.py 0x08200000 fw/build/aic_fw_xip.bin
   ```

6. Start the chip and the access point, and call the firmware:

   ```sh
   python3 load_fw_xip.py
   ```

   The script shows the counters (`FW_STATUS` at `0x0016F000`) at the end.

7. Connect a phone to `Dongle-Arcade`. The phone shows "sign in to the network", or open `http://192.168.4.1/`.

## What to look at when it does not work

`load_fw_xip.py` shows these counters. Run it again to read them again.

| Counter | Increases when |
|---|---|
| `rx_hooks` | the firmware receives a frame from the air |
| `probe_req` / `probe_resp` | a phone looks for the network / the firmware answers |
| `auth` / `assoc` | a phone sends an authentication / association request |
| `leases` | the DHCP server gives an address |
| `dns` / `http` / `page` | the phone asks for a name / sends an HTTP request / gets the game page |

When a phone is connected, `http://192.168.4.1/d` shows the same counters.

## Known problems (not repaired)

These problems are in the code now. A test on the device is necessary to repair them.

- All clients get the same association ID (AID 1). `ME_STA_ADD_REQ` and the association response always use
  AID 1. Two clients at the same time are not tested and possibly do not operate.
- A second association request from the same client sends `ME_STA_ADD_REQ` again. The firmware does not look
  for the client in the station table first.
- The firmware does not process deauthentication and disassociation frames. Thus a station entry possibly
  stays after the client goes away.
- The management frames from the firmware (probe, authentication and association responses) have the
  sequence number 0. It is not known if the ROM sets the sequence number.
- The 8 TX slots are used in turn. There is no check that the ROM sent the frame in a slot before the slot is
  used again. One client gets the full page. Many clients that download at the same time are not tested.
- After `aic_flash.py` writes a 4 KB sector, it reads back only 4 words of it. The CRC-32 that it shows is
  calculated from the file, not from the flash.
- The firmware uses the RAM area `0x00160000`–`0x0016A638` (`.bss`). This operates on the device, but it is not
  checked that the ROM never uses this area.
- A phone as the client (the "sign in to the network" page) is not tested.
- The host must start the chip after each power-on (`load_fw_xip.py`).

## Files

| Path | Content |
|---|---|
| `fw/src/main.c` | entry point, ROM hooks, probe/authentication/association answers |
| `fw/src/netif_aic.c` | lwIP network interface (TX through the ROM's queues), DHCP server |
| `fw/src/portal.c` | DNS and HTTP server, high scores |
| `fw/test/portal_test.c` | test of `portal.c` with the real lwIP on the computer |
| `load_fw_xip.py`, `bringup_common.py`, `aic_mem.py`, `aic_flash.py` | host tools |
| other `*.py`, `*.c` | tools from the reverse engineering of the ROM (dumps, analysis, earlier checkpoints) |

The game page is `firmware/src/game.html`, the same file as for the RTL8188GU. The build makes `fw/src/game_page.c` from it.
