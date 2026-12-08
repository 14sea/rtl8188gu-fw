# rtl8188gu-fw

給 Realtek RTL8188GU USB 無線網卡寫自己的固件，以及經 USB 把固件寫進去的工具。

[English](README.md)

> **警告。** 這塊網卡沒有調試接口。往 flash 裡寫錯數據就無法修復。
> 全部工作只在一塊網卡上做過。往網卡裡寫東西之前，請先讀[安全](#安全)一節。

## 這是什麼

RTL8188GU 是一種廉價的「免驅」無線網卡。裡面的芯片是 RTL8710BU（「Ameba-Z」）：一顆 Cortex-M4 單片機，
256 KB 內存，2 MB flash，2.4 GHz 無線。原廠固件幾乎沒有用到這些能力。

本倉庫包含：

- 主機工具：經 USB 讀寫網卡的內存和 flash，不需要改動硬件。
- 一套啟動方法：從 flash 的空閒區域啟動自己的固件，並保留退回原廠固件的通路。
- 用 Realtek SDK 構建的固件。SDK 本身不在倉庫裡。

## 固件能做什麼

同一份源碼可以編出不同的固件，模式在 `firmware/src/main.c` 裡選擇。

| 模式 | 網卡做什麼 | 測試狀態 |
|---|---|---|
| 遊戲熱點（`AP_PORTAL`） | 只需要 5 V 供電。開一個不設密碼的熱點，連上後自動彈出頁面，頁面上有兩個小遊戲。排行榜存在 flash 裡。 | 已測試，常駐運行 |
| 網絡橋接（`USB_FUNCTION 2`） | 沒有無線驅動的 Linux 電腦得到一個網絡接口（內核驅動 `cdc_subset`），由網卡去連 WiFi。 | 以一次性映像測試過 |
| WiFi 光驅（`USB_FUNCTION 1`） | 電腦看到一個光驅，數據塊由網卡從 HTTPS 服務器取來。 | 以一次性映像測試過 |
| 測試（`REARM_TEST`） | 啟動方法本身的測試。 | 已測試 |

「一次性」：映像只運行一次，之後回到原廠固件。「常駐」：每次上電都啟動這個映像。

## 安全

- **先備份整片 flash。** 構建映像和恢復原狀都需要它。
- **不要寫 0x10000 以下的區域**，工具認識的幾個扇區（0x3000、0x5000、0x6000、0x7000）除外。
  `rtl_flash.py` 會拒絕這個範圍內的其他地址。引導程序和原廠固件都在這裡。
- **不要改 0x10000 處的那個字**（光盤映像的長度）。原廠固件依賴它。
- **保留原廠固件。** 它是寫 flash 的唯一通路。本項目的映像全部放在原廠驅動光盤所在的區域（0x11000 之後）。
- **每個新固件都先用一次性啟動樁。** 只有以一次性方式通過測試的固件，才改用常駐啟動樁。
- **每次構建後運行 `firmware/audit.sh`。** `firmware/build.sh` 會自動運行它。它檢查反彙編，如果固件能寫到不該寫的
  flash 地址，或者能寫 eFUSE，就報錯停止。只有五個函數允許寫 flash，只允許一處擦除調用（一個扇區，地址固定為
  0x7000）。檢查項目列在 `firmware/audit.py` 開頭。
- **`flash_ota2.sh` 寫入之前先做檢查。** 以下情況會停下並報「nothing written」：映像和系統數據文件對不上；
  引導程序不會啟動這個映像；網卡上的系統數據除了前 8 個字節以外和文件不同；網卡上當前已經選中了一個 OTA2 映像。
  檢查在 `host/ota2/check_write.py` 裡。`write_ranges.sh` 不寫系統數據。
- **一次只接一塊網卡。** 找到多於一個 0bda:b711 設備時，主機工具會停止。要指定其中一塊，把 `RTL_USB_DEV`
  設成它的 sysfs 名字（例如 `RTL_USB_DEV=1-1`）。
- 遊戲固件的熱點沒有密碼，網卡附近的任何人都能連上。

## 硬件事實

Flash 佈局（2 MB，在芯片地址空間的 0x08000000）：

| 偏移 | 內容 |
|---|---|
| 0x00000 | 引導程序 |
| 0x03000 | 空閒。常駐啟動樁在這裡放啟動計數器 |
| 0x05000 | 引導程序的系統數據：OTA2 地址（+0），OTA 選擇字（+4） |
| 0x06000 | 空閒。測試固件把結果寫在這裡 |
| 0x07000 | 空閒。排行榜（遊戲固件）或 WiFi 配置（網絡橋接） |
| 0x08000 | 原廠固件（「OTA1」） |
| 0x10000 | 光盤映像的長度 |
| 0x11000 | 原廠的光盤映像（ISO 9660，Windows 驅動）。我們的映像放在這個區域的 0x100000 處 |

啟動選擇。引導程序讀選擇字，找出其中最低的那個 1 位。如果沒有 1 位，或者位號是偶數，就啟動原廠固件，
並且完全不看 OTA2 地址。如果位號是奇數，就讀 OTA2 地址，對這個地址不做範圍檢查；然後檢查映像的簽名，
決定啟動該映像還是原廠固件。flash 的編程操作只能把位從 1 改成 0，所以每改一次選擇就用掉一位。

USB。設備控制器只有三種固定形態：無線網卡、光驅、一個帶兩個批量端點的廠商類接口。固件可以設置 USB ID
和字符串，改不了形態。

## 倉庫結構

```
firmware/src, inc     固件源碼（main.c、ap_portal.c、score_store.c、usb_nic.c、usb_cd.c 等）
firmware/sdk.patch    對 SDK 中 7 個文件的修改
firmware/project.patch  對 SDK 示例工程中 3 個文件的修改
firmware/setup_sdk.sh, build.sh, audit.sh
host/                 rtl_mem.py、rtl_flash.py、rtl_reset.py（經 USB 讀寫內存、寫 flash、重啟）
host/ota2/            映像工具（mk_sdk_ota2.py、stub_resident.py）、寫入腳本、測試
host/*.sh, *.patch    僅用於 WSL2：內置固件的 rtl8xxxu 內核模塊、usbipd 輔助腳本
docs/TODO.md          還沒做的事，以及已完成工作的記錄
aic8800-lab/          第二塊網卡 AIC8800DC 的實驗性工作（見其中的 README.md）
docs/AIC8800DC_STATUS.md  AIC8800DC 工作的狀態（中文）
```

## 需要的東西

- 一塊 RTL8188GU 網卡（USB ID：光驅形態 0bda:1a2b，網卡形態 0bda:b711）。
- 帶內核驅動 `rtl8xxxu` 的 Linux。網卡必須處於網卡形態，並且它的網絡接口必須是 down。請安裝
  `host/60-rtl8188gu-usbfs.rules`（文件裡有安裝方法）：之後工具不用 root 就能訪問網卡，NetworkManager 也不會把接口
  設成 up。內核驅動和這些工具共用芯片上同一條寄存器通道，驅動在使用無線功能時不要寫 flash。
- Python 3。映像工具需要 `pip install keystone-engine capstone`；啟動樁的測試需要 `unicorn`。
- Arm GNU Toolchain 13.3.rel1（`arm-none-eabi`）。
- Realtek SDK：`Ameba-AIoT/ameba-rtos-1` 的 63d5484 版本（見 `firmware/setup_sdk.sh`）。

環境變量：

| 變量 | 誰用 | 值 |
|---|---|---|
| `AMEBA_SDK` | `setup_sdk.sh`、`build.sh` | SDK 目錄。默認 `~/ameba-rtos-1` |
| `ARM_GCC_TOOLCHAIN` | `build.sh`、`audit.sh` | `arm-none-eabi-gcc` 所在目錄，末尾帶 `/`。默認從 `PATH` 找 |
| `ARM_GNU_PREFIX` | `mk_sdk_ota2.py` | `objcopy` 和 `nm` 的前綴，例如 `/opt/arm/bin/arm-none-eabi-`。默認 `arm-none-eabi-` |
| `RTL_USB_DEV` | 主機工具 | 接了多塊網卡時，要用的那塊的 sysfs 名字 |

`firmware/sdk.patch` 修改 SDK 中的 7 個文件：

| 文件 | 修改 |
|---|---|
| `lwip_v1.4.1/port/realtek/freertos/ethernetif.c` | 每個收到的 WiFi 幀先經過一個鉤子（網絡橋接用） |
| `polarssl-1.3.8/include/polarssl/config.h` | 不用 RSA 配置；TLS 記錄緩衝 5120 字節（默認值放不進堆） |
| `freertos_v8.1.2/.../ARM_CM4F/port.c` | 棧溢出時先記錄，再重啟 |
| `freertos_v8.1.2/.../MemMang/heap_5.c` | 堆的起始地址：網卡的引導程序在導出表裡多一項 |
| `8711b/cmsis/device/app_start.c` | 在結果扇區裡寫進度標記 |
| `8711b/fwlib/include/rtl8710b.h` | 系統數據在 0x5000，不是 0x9000 |
| `8711b/fwlib/ram_lib/startup.c` | 進度標記；不寫 eFUSE（SDK 可能燒進一個隨機 MAC 地址） |

大部分工作是在 WSL2 加 usbipd-win 的環境裡做的。下面的操作步驟也在一台不帶 WSL 的 Ubuntu 26.04 電腦上，
從全新克隆的倉庫完整做過一遍。`flash_ota2.sh` 和 `write_ranges.sh` 只在找不到網卡時才調用 `usbipd.exe`，
所以在這種電腦上同樣可用（`write_ranges.sh` 沒有在那台電腦上跑過）。`run_test.sh` 只適用於 WSL：
在普通 Linux 電腦上請用 `rtl_reset.py`。

## 操作步驟

1. 備份。需要 5 到 10 分鐘。
   ```
   mkdir backup
   python3 host/rtl_mem.py dump 0x08000000 2097152 backup/flash.bin
   ```
   再備份一次，比較兩個文件是否相同。
2. 準備 SDK 並構建。
   ```
   sh firmware/setup_sdk.sh
   sh firmware/build.sh
   ```
3. 讀出網卡當前的選擇字，然後生成映像。
   ```
   python3 host/rtl_mem.py r32 0x08005004 1
   python3 host/ota2/mk_sdk_ota2.py $AMEBA_SDK/project/rtl8188gu_fw/GCC-RELEASE/application/Debug/bin/application.axf \
       backup/flash.bin out --sele <選擇字>
   ```
   工具會打印寫入之後網卡應有的選擇字。如果給的選擇字不是選原廠固件的，或者清掉一位之後選不中 OTA2，
   工具會停止，並且不寫出任何文件。
4. 擦除結果扇區，然後寫入映像並選中它。
   ```
   python3 host/rtl_flash.py write 0x6000 ff4k.bin --allow-scratch
   bash host/ota2/flash_ota2.sh out/ota2_0x100000.bin 0x100000 out/sysdata_0x5000.bin <新選擇字> <busid>
   ```
   `ff4k.bin` 是一個 4096 字節、內容全為 0xFF 的文件。腳本只在映像寫完並讀回核對之後才寫系統數據。
   新選擇字帶不帶 `0x` 都可以。
5. 啟動映像：`python3 host/rtl_reset.py`，或者把網卡拔下再插上。
6. 測試結束後，把網卡拔下再插上，原廠固件就會啟動。

要做常駐映像，用 `--resident` 重做第 3 到第 5 步。事先要擦除 0x3000 扇區（`--allow-arm`）。在一塊網卡上
第一次使用常駐啟動樁時，請用 `--resident-trial`：它會在新啟動樁運行之前先選回原廠固件。

## 遊戲熱點

- 網絡名 `Dongle-Arcade`，沒有密碼，地址 192.168.4.1。
- 頁面是英文的（`firmware/src/game.html`）：標題「Dongle Arcade」，兩個遊戲是 Snake（貪吃蛇）和 Block Rain（方塊雨）。
- 所有域名都解析到 192.168.4.1；對其他網站的 HTTP 請求都被重定向到遊戲頁面，所以手機和電腦會自動彈出頁面。
- `/` 遊戲頁面；`/s` 排行榜；`/d` 診斷頁面；`/x?k=KEY` 讓下一次上電啟動原廠固件。
  `setup_sdk.sh` 會為你的副本生成一個隨機的 KEY（SDK 工程裡的 `inc/portal_key.h`）。
  `host/ota2/ap_vendor.sh` 可以用第二塊無線網卡發出這個請求。
- 新的高分立即進入內存裡的排行榜；固件最多每 30 秒把排行榜寫進 flash 一次。所以斷電前最後 30 秒內的分數
  可能丟失。每次啟動後，固件擦除排行榜扇區不超過 16 次；用完之後，分數只留在內存裡，直到下次啟動。
  這樣，一個不停發送分數的客戶端不能把 flash 寫壞。
- 網頁服務器只有一個任務。一個連接如果 5 秒內沒發完請求，就會被關閉；如果 15 秒內沒收完回答，就會被中止
  （發 RST），這樣客戶端沒確認的數據不會一直佔著 lwIP 那 5 KB 的堆。所以一個很慢的客戶端不能讓服務器對
  其他人停止響應。

## 常駐啟動是怎麼工作的

`host/ota2/stub_resident.py` 裡的啟動樁在每次啟動時先於固件運行。它在 flash 的 0x3000 扇區裡保存兩個
計數器：A（啟動次數）和 S（正常啟動次數）。每個計數器是一排依次變成 0 的位，所以不需要擦除。

- 如果 A − S 小於 3，啟動樁給 A 加 1，然後啟動固件。
- 否則，啟動樁清掉選擇字的一位，下一次啟動就是原廠固件。

固件正常運行 10 秒後，把 S 補到和 A 相等。因此，不能正常工作的固件在三次啟動之後會自動退出。
想主動退回原廠：把網卡插上，在 10 秒內拔掉，重複三次；再插一次（遊戲固件最後運行一次）；之後啟動的就是原廠固件。

啟動樁每次啟動只寫一個字，從不擦除。固件常駐期間不寫系統數據扇區，只有退回原廠固件時清掉的那一位除外。

## 測試

| 命令 | 測什麼 |
|---|---|
| `python host/ota2/stub_resident.py test` | 在模擬器裡測啟動樁：兩千多種計數器狀態，包括隨機數據 |
| `gcc -DHOST_TEST -DSTORE='"../../firmware/src/score_store.c"' host/ota2/score_test.c` | 排行榜日誌：重啟、扇區寫滿、寫入中途斷電、隨機數據 |
| `sudo bash host/ota2/ap_test.sh` | 用第二塊無線網卡測熱點：掃描、DHCP、DNS、重定向、頁面、分數，以及網頁服務器的超時（不說話的客戶端、很慢的請求、不回 ACK 的客戶端） |
| `sh firmware/audit.sh .../application.asm` | 構建結果：flash 寫入和擦除函數的調用者及其參數、數據裡的函數地址、eFUSE |
| `python3 host/ota2/check_write.py --flash FILE ...` | `flash_ota2.sh` 的檢查，對象換成 flash 映像文件而不是網卡 |

## 測過什麼，沒測過什麼

在一塊網卡上測過（RTL8710BU rev A，SMIC，ROM 版本 1）：上面的全部測試；用 USB 充電器供電；
用拔插的方法（三次）和用 `/x` 退回原廠；斷電後排行榜仍在；在第二台電腦（Ubuntu 26.04，不帶 WSL）上
從全新克隆的倉庫完整走一遍流程，得到的映像和第一台電腦上的 SHA-256 相同。

沒有測過：第二塊網卡；把網絡橋接和光驅做成常駐映像。

**2026-12-03 的修改。** 已經以遊戲固件一次性映像的方式在網卡上測過：

- `ap_test.sh` 的 15 項全部通過。不說話的客戶端和很慢的請求都在 5.0 秒被關閉；不回 ACK 的客戶端只卡住
  服務器 14.6 秒，之後下一個客戶端拿到完整頁面。
- 排行榜：斷電後，測試提交的分數都在 flash 0x7000 裡（測了兩次），下次啟動時排行榜會恢復。
- `flash_ota2.sh` 加上 `check_write.py` 的檢查：給錯選擇字時在寫之前就停下；用正確的值寫了三次，都通過。
  每次測試之後，一次性啟動樁都選回了原廠固件。

實機測試發現了兩個主機測試沒發現的錯誤，都已修好並測過：

- 用 `MSG_DONTWAIT` 時，lwIP 1.4.1 沒有空閒內存放新的段，就返回 ENOMEM。第一版把它當成錯誤關掉了連接，
  頁面停在 9537 字節裡的第 4380 字節。
- 正常關閉時，客戶端沒確認的數據會在 lwIP 的堆（5 KB）裡留好幾分鐘，下一個客戶端等了 29.5 秒也沒拿到
  頁面。現在網頁服務器改用 netconn API，會中止這種連接。

**2026-12-04 的常駐映像。** 遊戲頁面改成英文（代碼沒變，構建通過審查）。先用 `flash_ota2.sh` 寫成一次性映像，
再寫成常駐映像。上電後熱點和頁面都正常，用 USB 充電器供電也正常。所以 2026-12-03 的修改現在也以常駐映像的方式測過了。

沒有在網卡上測過的：每次啟動最多擦除 16 次（只有主機測試）；帶這些修改的網絡橋接和光驅（構建都通過審查）；`rtl_mem.py` 遇到兩塊網卡時停止（用模擬的 sysfs 測過）。

用舊源碼構建，`mk_sdk_ota2.py --resident` 生成的映像和以前逐字節相同。

## 已知、還沒修的問題

- `/x` 的密鑰是 8 位十六進制（32 位），網頁服務器不限制嘗試次數。猜中密鑰的人只能讓網卡下次上電時啟動廠商固件。
- 固件整理分數扇區時斷電，可能丟掉較早的分數；扇區裡的文本仍然有效（主機測試能看到這種情況）。
- `host/60-rtl8188gu-usbfs.rules` 讓本機每個用戶都能讀寫網卡（權限 0666），因此每個用戶都能寫它的 flash。用完請刪掉這個文件。
- AIC8800DC 固件的問題另列，見 [aic8800-lab/README.md](aic8800-lab/README.md#known-problems-not-repaired)（英文）。

## 另一塊網卡：AIC8800DC（實驗中）

`aic8800-lab/` 是第二塊網卡 AIC8800DC 的工作：它的固件從該芯片的 flash 啟動同樣的遊戲熱點。2026-12-08 在設備上已有一個客戶端連上並打開了遊戲頁；每次上電仍要主機經 USB 啟動芯片。說明見
[aic8800-lab/README.md](aic8800-lab/README.md)（英文）和 [docs/AIC8800DC_STATUS.md](docs/AIC8800DC_STATUS.md)（中文）。

## 許可

本項目自己的文件使用 MIT 許可（見 `LICENSE`）。Realtek SDK 不在本倉庫內；`sdk.patch` 和 `project.patch`
是對該 SDK 中文件的修改。原廠固件、flash 備份、內核驅動使用的無線固件文件都不在本倉庫內。
