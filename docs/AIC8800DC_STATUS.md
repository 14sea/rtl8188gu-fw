# AIC8800DC 独立 Flash-XIP AP + lwIP 固件进展与状态说明

本文档记录在 **AIC8800DC**（USB VID:PID `2604:0013`，Cortex-M4F，ROM1 + Flash-XIP）上脱离宿主 Linux 驱动独立运行 Wi-Fi AP（早期名为 `AIC8800_TEST_AP`，现为 `Dongle-Arcade`）与 lwIP 协议栈（DHCP + ICMP + HTTP）的当前工作进展、实现原理、已验证项及当前阻塞点。

---

## 一、干了哪些（Work Completed）

1. **ROM1 启动、Flash-XIP 内存布局与安全审计**
   - 梳理并锁定 AIC8800DC 只读保护 Flash 区域（`0x08000000–0x0800AFFF`、`0x08010000–0x0803EFFF`、`0x083FD000–0x083FFFFF`），将自定义固件链接到安全区域 `0x08200000+`（[`aic8800-lab/fw/aic8800dc_flash.ld`](../aic8800-lab/fw/aic8800dc_flash.ld)）。
   - 编写并执行 [`aic8800-lab/fw/audit.sh`](../aic8800-lab/fw/audit.sh) 对 ELF 符号/段地址进行静态审计，确保无受保护 Flash 引用，且不将代码放入受 `MemManage` 保护的 `0x0016xxxx` 数据 SRAM。
   - 通过 [`aic8800-lab/aic_flash.py`](../aic8800-lab/aic_flash.py) 与 [`aic8800-lab/load_fw_xip.py`](../aic8800-lab/load_fw_xip.py) 实现 `REBOOT=3` -> 弹出 MSC (`a69c:5721`) -> 烧录 `0x08200000` -> 上传 PHY/AGC/TXGAIN 表 -> `MM_ADD_IF(AP)` + `APM_START` -> 调用 `0x08200001` (`fw_entry`)。

2. **ROM1 关键函数逆向与 SRAM 跳转表映射**
   - 通过 USB `EP 0x02`/`0x82` 内存读写接口对 ROM1（`0x00010000–0x00049FFE`）与 SRAM 跳转表（`0x001103b8–0x00110980`）、`KE_EVT_HDLR`（`0x00110aec+`）进行反汇编分析。
   - 确认了完整的 ROM1 MAC RX -> USB DMA 路径：
     - `[0x00110640]` (`0x00026ec5`, `rxl_cntrl_evt`) 从 MAC RX 环弹出 `rx_swdesc`，调用 `0x000281b4` 剥离 FCS/尾部字节，再调用 `[0x0011064c]` (`0x00026bf5`)。
     - 在 AP 模式（`vif->type == 2`）下，`0x00026bf5` 返回 `1`，随后 `0x00026ec4` 调用 **`[0x00110680]` (`0x00040a19`, `rxu_cntrl_frame_handle`)**；若 `[0x00110680]` 返回 `0`，`0x00026ec4` 会直接调用 `0x00028138` 将 `rx_swdesc` 归还硬件队列并通过 `[0x00110648]` (`0x000271e9`) 刷新 RX DMA，**不会阻塞在无人读取的 USB `EP 0x81` 上**。
     - 定位 `rx_swdesc` 关键字段偏移：`+28` (`0x1c`) 为 `hw_dmadesc`（其 `+8` 为 802.11 `mpdu` 载荷地址），`+48` (`0x30`) 为已剥离 FCS 的 `uint16_t frmlen`，`+84` (`0x54`) 为 `statinfo`。

3. **嵌入式 lwIP 协议栈与 AP 数据/管理面骨架**
   - 移植精简版 lwIP（`aic8800-lab/lwip` + `aic8800-lab/fw/src/netif_aic.c`），配置静态 IP `192.168.4.1/24`、UDP `:67` 极简 DHCP Server（最多 16 个租约 `192.168.4.2+`）以及 TCP `:80` 静态 HTML 测试页。
   - 在 `aic8800-lab/fw/src/main.c` 实现：
     - `hook_ke_timer_evt`（挂接 `SRAM_KE_EVT_HDLR[3]`）：每 10ms 驱动 `aic_lwip_tick(10)`，并扫描 `SRAM_STA_INFO_TAB` (`0x00179000`) 为新关联 STA 发送 `ME_SET_CONTROL_PORT_REQ` 打开数据端口。
     - `hook_rxu_ind`（挂接 `SRAM_RXU_FRM_HANDLE_FN` = `0x00110680`）：解析 802.11 管理帧（Open Auth `0xB0`、Assoc/Reassoc `0x00`/`0x20` -> 发送 `ME_STA_ADD_REQ` 与管理帧响应）及 ToDS 数据帧（转换 LLC/SNAP `AA AA 03 00 00 00` 为 802.3 以太网帧送入 `aic_lwip_rx_frame`），并返回 `0` 释放 `rx_swdesc`。
     - TX 路径（`netif_aic.c` 中的 `aic_linkoutput` 与 `aic_send_mgmt_frame`）：从 `SRAM_TXDESC_FREE_LIST` (`0x00114CB4`) 分配描述符，填充 `aic_hostdesc` 并推入 `VIF_TX_LIST(0, ac)`，触发 `rom_ke_evt_set(0x40)`。

---

## 二、怎么干的（Technical Approach）

- **Flash-XIP + SRAM 数据隔离**：代码与只读常量运行在 Flash `0x08200000+`，`.data`/`.bss` 位于可读写 SRAM，运行态诊断结构体 `FW_STATUS` 置于 `0x0016F000`（`sta_info_tab @ 0x00179000` 之前的空闲区域），便于主机通过 `DBG_MEM_READ_REQ` (`0x0400`) 实时观测内部计数与帧快照。
- **为什么放弃早期 `hook_evt30` (`0x00115E44`) 方案**：
  - 早期假设 USB `EP 0x81` 使用 `0x00115E44` 队列，实测 `chk_live_rx` 时 `0x00115E44 == 0` 且 `rx_hooks == 0`，而 `EP 0x81` 实际使用 DWC2 散聚 DMA 环（`0x00140218+` / `DIEPDMA1 = 0x00140298`），且在无宿主驱动消费 `EP 0x81` 时会导致缓冲积压。
  - 改用 ROM1 MAC RX 上报入口 `0x00110680` 后，能在封包进入 USB DMA 前直接在片上完成处理并归还描述符。

---

## 三、验证了什么（Verified Results）

1. **构建与 Flash 安全性验证**：
   - `make clean && make -j4 && ./audit.sh build/aic_fw_xip.elf` 编译零错误通过，实测镜像大小：`text=21668, data=8, bss=21380`，`Audit passed: no protected Flash references.`。
2. **Flash 烧录、XIP 启动与 APBring-up 验证**：
   - `aic_flash.py` 成功擦写并校验 `0x08200000..0x08205FFF`（6 个 4KB 块 CRC32 校验全部通过）。
   - `load_fw_xip.py` 成功完成 `MM_RESET` / `ME_CONFIG` / `MM_START` / `MM_ADD_IF(AP)` / `APM_START`（`status=0 vif=0 bcmc_staid=32`），调用 `0x08200001` 返回 `0xc0de0003`，`MM_GET_FW_VERSION_REQ` 触发 `hook_mm_get_fw_version`（`ver_hits=1`）。
3. **片上 TX 初始化与实空口 RX Hook 验证**：
   - 启动后 `FW_STATUS` 实测：`magic=0xc0de8800 boot=1 ver_hits=1 tx=1`（lwIP 启动免费 ARP 已推入 TX 队列）。
   - 挂接 `0x00110680` 后，`rx_hooks` 在 Channel 6 实空口环境下稳定增长：`27` -> `2856` -> `22114`，且 `dbg_frm` 捕获到真实空口 `Probe Request`（`fc=0x0040`, `DA=ff:ff:ff:ff:ff:ff`, `len=147/283`），证明新 RX Hook 路径已正确拦截到 MAC 层收包。

---

## 四、目前阻塞到了哪里（Current Blockers）

1. **端到端关联与 TCP/IP 通路尚未完成实测（Auth / Assoc / DHCP / Ping / HTTP）**：
   - `rx_auth=0`、`rx_assoc=0`、`rx=0`、`arp=0`、`ip=0`、`leases=0`，尚未观测到客户端成功完成 Open Auth -> Assoc -> DHCP -> Ping -> HTTP 的完整闭环；因此 `handle_mgmt_rx`、`aic_send_mgmt_frame` 及 `ToDS` 数据帧转换路径在真实客户端关联场景下尚未通过端到端验证。
2. **测试硬件 USB 连接中断（当前物理阻塞）**：
   - 尝试用虚拟机内的第二块 AIC8800DC 网卡（`368b:88e5`）作为 STA 进行自动化联调时，因该网卡当时未初始化（`gate=0x0`），`MM_ADD_IF(STA)` 返回 `status=1`，随后在弹出 `a69c:572a` 后从虚拟机断开（`usb 2-3: USB disconnect`）。
   - 主测试卡 `2604:0013` 在运行至 `rx_hooks=22114` 后出现 `EP 0x82` 调试读取超时（`TimeoutError: [Errno 110]`，疑似后续异常包或 TX/状态机触发固件卡死），执行 `USBDEVFS_RESET` 后从虚拟机断开（`usb 2-1: USB disconnect`）。
   - **恢复前置条件**：需重新插拔/向虚拟机重连 `2604:0013`（及用于对测的 `368b:88e5` 或手机），重新烧录/启动 AP 后即可直接抓包定位 `rx_auth`/`rx_assoc` 与 TX 管理帧链路。

---

## 五、2026-12-03 合并前的修改：游戏热点（贪吃蛇）

目标：和 RTL8188GU 一样，手机连上开放网络 `Dongle-Arcade` 后自动弹出游戏页（贪吃蛇 + 方块雨）。页面和 RTL8188GU 用同一个文件 `firmware/src/game.html`，构建时生成 `fw/src/game_page.c`。

改了什么：

- **`fw/src/portal.c`（新）**：DNS（UDP 53，所有 A 记录答 `192.168.4.1`）+ HTTP（Host 不是 `192.168.4.1` 一律 302 跳到首页，触发手机的“登录网络”弹窗；`/` 游戏页；`/s` 排行榜 JSON，只存在 RAM；`/d` 以文本给出 `FW_STATUS` 计数器）。lwIP raw API，最多 4 个连接，10 秒无进展关闭；游戏页（约 9.5 KB）从 Flash 直接分段发送，不复制。原来 `netif_aic.c` 里的测试页去掉了。
- **`fw/src/main.c`**：新增 Probe Response。钩子收走了所有管理帧，原来没有人回应探测请求；现在对通配 SSID 或本网络的探测请求回应（每 10 ms 最多 2 个）。`AP_SSID` / `AP_CHANNEL` / `AP_MAC` 放进 `aic_rom.h`，`load_fw_xip.py` 用同样的值（改的话两边一起改）。
- **`FW_STATUS`** 新增 6 个计数器（第 26–31 字）：`rx_probe`、`tx_probe_resp`、`dns`、`http`、`page`、`scores`；`load_fw_xip.py` 会打印。
- **`netif_aic.c`**：TX 槽从 4 个改为 8 个。槽是轮流使用的，没有“发送完成”检查；一页要连续发好几个 TCP 段，4 个槽可能在 ROM 发出前被覆盖。`TCP_SND_BUF` 保持 2×MSS 以限制突发。**这一点要在实机上确认。**
- **链接脚本**：RAM 长度从 124K 改为 `0xF000`。原来的长度越过了 `FW_STATUS`（`0x0016F000`）和 ROM 的 `sta_info_tab`（`0x00179000`），`.bss` 变大时链接不会报错。现在 `.bss` 到 `0x16A638`。
- **仓库整理**：lwIP 不再放进仓库，改为 `fw/get_lwip.sh` 从官方下载并校验 SHA-256（已核对：原来提交的副本就是官方 2.1.3 的 `src/`，只是换行符从 CRLF 改成了 LF）。`tables_8800dc.json` 来自 GPL 的厂商驱动，不放进 MIT 仓库，改为 `extract_tables.py` 从固定版本的驱动生成（已核对：生成结果和原来提交的完全一致）；`extract_tables.py` 里的 `eval` 换成只认整数表达式的解析器。所有写死的本机绝对路径改为相对脚本目录。删了一次性的 `patch_mem.py`（`aic_mem.py` 里已经是补丁后的样子）。

验证了什么（在电脑上，没有设备）：

- `make` + `audit.sh` 通过（arm-none-eabi-gcc 13.3：`text=34400 data=8 bss=42544`）。
- `make test`（`fw/test/portal_test.c`）：真实的 lwIP + `portal.c`，客户端经回环连接，开 ASan/UBSan。游戏页逐字节一致、各种联网检测的 302、排行榜（排序、前 5、非法输入）、`/d`、DNS 应答、分两次发来的请求、4 个槽占满时第 5 个连接被拒、空闲 10 秒后槽位释放、连续 40 个请求不丢槽，全部通过。

没有验证（需要设备）：Probe Response 帧手机是否接受；认证/关联；DHCP；8 个 TX 槽在整页发送时是否够用；`0x00160000–0x0016A638` 这段 RAM 在 ROM 运行时确实空闲。实机测试时先看 `load_fw_xip.py` 打印的计数器，再用手机打开 `http://192.168.4.1/d`。

---

## 六、2026-12-08（PR #2）：实机第一次有客户端连上

改了什么（作者 PeongOn）：

- **定时钩子**：从 `KE_EVT_HDLR[3]`（10 ms 定时器）换到 `KE_EVT_HDLR[6]`（TBTT，信标时刻，约 100 ms 一次；原函数 `0x0002A521` 先调用）。原来的钩子不能稳定地按时运行，lwIP 定时器、探测应答配额和开数据端口的检查都受影响。现在每次 TBTT `aic_lwip_tick(100)`，探测应答配额为每次 8 个。
- **管理帧发送**：`aic_send_mgmt_frame` 改用 `ac=5`，推入 VIF 的专用管理帧队列（VIF 结构 `+0x520`，宏 `VIF_MGMT_TX_LIST`）。原来推入 `VIF_TX_LIST(0, 3)`，`staid=0xFF` 会在 `KE_EVT_HDLR[25]` 里触发 BusFault。
- **ME 消息号**：`ME_SET_CONTROL_PORT_REQ` 和 `ME_STA_ADD_REQ` 原来写反了，改为 `0x1404` / `0x1407`。
- **DHCP**：`lwipopts.h` 定义 `LWIP_IP_ACCEPT_UDP_PORT(67)`。lwIP 把源地址 `0.0.0.0` 当成广播地址，原来会在 `ip4_input()` 里丢掉 DHCP Discover/Request。
- **数据端口**：STA 槽位清空后清掉 `port_open_mask` 里对应的位，客户端断开再连时会重新打开数据端口。

实机验证（作者，`2604:0013` 当 AP，第二块网卡 `368b:88e5` 当 STA）：Open Auth、Assoc、DHCP（Offer `192.168.4.2`）、ARP、DNS（`192.168.4.1`）都走通；HTTP 和游戏页作者口头确认能到达。手机还没有报告结果。作者给的镜像大小（`text=34592 bss=42544`）和合并时重编的（`text=34480 data=12 bss=42540`，arm-none-eabi-gcc 13.3.1）不同，作者认为是工具链版本不同。

合并时另外改的：

- `fw/audit.sh` 默认检查 `build/aic_fw_xip.elf`（原来默认的 `build/aic_fw.elf` 不存在，objdump 出错时仍报 “passed”）；文件不存在或 objdump 出错时现在报错退出。用一个引用 `0x08001234` 的目标文件确认过它仍能发现受保护地址。
- `fw/Makefile`：`include/` 下的头文件改动后重编全部目标文件。原来改 `lwipopts.h` 后 lwIP 的 `.o` 不重编，镜像里还是旧配置。

仍然没有验证或没有处理的：

- 用手机连接（强制门户弹窗）。
- 8 个 TX 槽仍然没有“发送完成”检查；整页能发出，但多个客户端同时下载时是否够用没有测过。
- `0x00160000–0x0016A638` 这段 RAM：实机跑通，没有发现冲突，但没有专门检查 ROM 是否使用这段。
- 每次上电仍要主机经 USB 启动芯片（`load_fw_xip.py`），还不是只接电源的独立热点。
