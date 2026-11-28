/*
 * RTL8188GU (Ameba-Z, RTL8710BU): a USB network function for an SDK firmware, for hosts that have no driver for
 * the WiFi dongle itself.
 *
 * The USB device controller (USOC) runs in "iNIC" mode: one vendor-class interface with two bulk endpoints. The
 * Linux driver cdc_subset ("Linux Device", USB ID 0525:a4a2) uses exactly this shape: one bulk transfer is one
 * Ethernet frame (a frame with a length that is a multiple of the packet size gets one more byte, as usbnet does).
 * The controller start is the sequence of the vendor firmware (see usb_cd.c), with USB_INIC_MODE. One buffer
 * descriptor carries one frame (1536 bytes at most).
 *
 * The firmware is a bridge between the USB host and the WiFi station interface. A WiFi station can only send
 * frames with its own MAC address, so the bridge changes addresses ("MAC NAT", IPv4 only). The WiFi network
 * sees one device, with the MAC of the station:
 *   host to WiFi:  Ethernet source, ARP sender hardware address, DHCP client hardware address (and client
 *                  identifier, if it is the MAC): host MAC -> station MAC
 *   WiFi to host:  Ethernet destination, ARP target hardware address, DHCP client hardware address:
 *                  station MAC -> host MAC
 * (a changed DHCP message gets the UDP checksum 0 = none). The host MAC is learned from the frames of the host.
 * The host gets its address from the DHCP server of the WiFi network; the lwIP stack of the firmware must not
 * have an address of its own on the WiFi interface (main.c does not start its DHCP client with this function).
 * Results before (2026-11-28): with the DHCP message not changed and an address on the lwIP interface (image
 * out17), the host got an address and the ARP answer of the gateway, but no ping answer; with the DHCP message
 * changed and the default address 192.168.1.80 on the lwIP interface (out18), no DHCP answer. Cause of the two:
 * the address filter of the WiFi driver, see nic_task().
 *
 * Control frames from the host (EtherType 0x88B5, local experimental; they do not go to the WiFi network), the
 * first 4 payload bytes are the command:
 *   "WSET" + SSID length (1) + password length (1) + SSID + password: store the WiFi configuration in the flash
 *          and connect (wifi_cfg.c). Answer: "WSET" + result (1 byte: 0 good).
 *   "WGET": answer "WGET" + state (1, WIFI_CFG_xxx) + SSID length (1) + SSID (32) + RSSI (4) + last error (4).
 *           The password is never sent to the host.
 *   "WDEL": remove the configuration. Answer: "WDEL".
 *   "ECHO": the frame comes back. "STAT": status comes back. "DONE": the test program can restart the chip.
 * The USB function starts without a WiFi connection, so that the host can set the configuration; frames of the
 * host are dropped while there is no connection.
 */
#include "FreeRTOS.h"
#include "task.h"
#include "semphr.h"
#include "ameba_soc.h"
#include "freertos_pmu.h"
#include "lwip/pbuf.h"
#include "lwip/netif.h"
#include "lwip_intf.h"
#include "wifi_conf.h"
#include "wifi_cfg.h"

/*
 * USB ID. For the Linux driver cdc_subset: 0525:a4a2. For tests with ota2/nic_client.py on the WSL computer: the ID
 * of the dongle in WiFi mode, 0bda:b711, because usbipd has an automatic share policy for it (in iNIC mode the
 * device has another serial number, 00E04CB82101, so the share of the CD device 0bda:1a2b does not apply). The
 * WiFi driver rtl8xxxu then tries the device, fails (it cannot read registers) and lets the interface go.
 */
#define NIC_FOR_CDC_SUBSET 1    /* 1: 0525:a4a2 for the Linux kernel driver; 0: 0bda:b711 for ota2/nic_client.py */
#if NIC_FOR_CDC_SUBSET
#define NIC_VID      0x0525
#define NIC_PID      0xa4a2
#else
#define NIC_VID      0x0bda
#define NIC_PID      0xb711
#endif
#define PKT          512
#define FRAME_MAX    1514
#define USB_IRQ_NUM  0x26
#define ETH_TEST     0x88B5

#define RES_USB      0xCC0

extern void diag_flash_word(u32 offset, u32 w);
extern int diag_test_finished(void);
extern struct netif xnetif[];
extern void (*wlan_rx_tap)(struct pbuf *p);     /* ethernetif.c: called for each frame from the WiFi interface */

volatile int usb_nic_done;

static USOC_TX_BD txbd[USOC_TXBD_RING_SIZE] __attribute__((aligned(64)));
static USOC_RX_BD rxbd[USOC_RXBD_RING_SIZE] __attribute__((aligned(64)));
static u8 txbuf[USOC_TXBD_RING_SIZE][USOC_TX_BUFFER_SIZE] __attribute__((aligned(64)));
static u8 rxbuf[USOC_RXBD_RING_SIZE][USOC_RX_BUFFER_SIZE] __attribute__((aligned(64)));
static volatile u32 irq_host, irq_sent, irq_other, stage, usb_ready;
static u32 n_from_host, n_to_wlan, n_wlan_fail, n_from_wlan, n_to_host, n_host_drop, n_ctrl, n_dhcp, n_arp_out, n_arp_in;
static u32 n_ping_out, n_ping_in, n_no_link;
static u16 first_len[8];
static u8 host_mac[6], sta_mac[6];
static int have_host;
static SemaphoreHandle_t send_lock;

static int dhcp_fix(u8 *b, u32 len, u16 port, u8 op, const u8 *from, const u8 *to);

static u32 usb_isr(void *data)
{
	u32 st = USOC_INTGet(USOC_REG);

	(void)data;
	if (st & 2) {
		USOC_INTClr(USOC_REG, 2);
		irq_sent++;
	}
	if (st & 1) {
		USOC_INTClr(USOC_REG, 1);
		irq_host++;
	}
	if (st & ~3) {
		USOC_INTClr(USOC_REG, st);
		irq_other++;
	}
	return 0;
}

static void usb_up(void)
{
	USOC_InitTypeDef init;
	volatile u8 *sie = (volatile u8 *)SIE_REG_BASE;
	int i;

	stage = 1;
	pmu_acquire_wakelock(PMU_USOC_DEVICE);
	RCC_PeriphClockCmd(0x40010000, 0xa0000001, ENABLE);     /* WLAN MAC function and clock (values of the vendor firmware) */
	HAL_WRITE32(0x40000210, 0, HAL_READ32(0x40000210, 0) | BIT(2));   /* LX bus */
	USOC_POWER_On();
	stage = 2;
	USOC_PHY_Autoload_ACUT();           /* PHY parameters from the eFUSE (read only) */
	stage = 3;
	USOC_Cmd(USOC_REG, DISABLE);
	USOC_CH_Cmd(USOC_REG, USOC_CH2, ENABLE);
	memset(txbd, 0, sizeof(txbd));
	memset(rxbd, 0, sizeof(rxbd));
	for (i = 0; i < USOC_TXBD_RING_SIZE; i++) {
		txbd[i].address = (u32)txbuf[i];
		txbd[i].status = TXBD_STAT_RDY;
	}
	for (i = 0; i < USOC_RXBD_RING_SIZE; i++)
		rxbd[i].address = (u32)rxbuf[i];
	DelayUs(100);
	VECTOR_IrqRegister((IRQ_FUN)usb_isr, USB_IRQ_NUM, 0, 10);
	VECTOR_IrqEn(USB_IRQ_NUM, 10);
	USOC_MODE_Cfg(USOC_REG, USB_INIC_MODE);
	sie[0x60] = NIC_VID & 0xFF;
	sie[0x61] = NIC_VID >> 8;
	sie[0x62] = NIC_PID & 0xFF;
	sie[0x63] = NIC_PID >> 8;
	sie[0xf9] = 1;
	USOC_StructInit(&init);
	init.TXBD_BAR = (u32)txbd;
	init.RXBD_BAR = (u32)rxbd;
	USOC_Init(USOC_REG, &init);
	USOC_INTCfg(USOC_REG, 3);
	USOC_Cmd(USOC_REG, ENABLE);
	stage = 4;
}

/*
 * One frame to the host, from a buffer (p == NULL) or from a pbuf chain. fix: change the addresses for the host.
 * The frame is dropped if no descriptor is free in 20 ms.
 */
static void send_to_host(const u8 *data, u32 len, struct pbuf *p, int fix)
{
	u32 idx, t0 = xTaskGetTickCount();
	u8 *b;

	if (len < 14 || len > FRAME_MAX)
		return;
	xSemaphoreTake(send_lock, portMAX_DELAY);
	idx = USOC_RXBD_SWIDX_Get(USOC_REG) & (USOC_RXBD_RING_SIZE - 1);
	while (rxbd[idx].status == RXBD_STAT_RDY) {
		if (xTaskGetTickCount() - t0 > 20) {
			n_host_drop++;
			xSemaphoreGive(send_lock);
			return;
		}
		vTaskDelay(1);
	}
	b = (u8 *)rxbd[idx].address;
	if (p)
		pbuf_copy_partial(p, b, len, 0);
	else
		memcpy(b, data, len);
	if (fix) {
		if (!memcmp(b, sta_mac, 6))
			memcpy(b, host_mac, 6);
		if (b[12] == 0x08 && b[13] == 0x06 && len >= 42 && !memcmp(b + 32, sta_mac, 6)) {
			memcpy(b + 32, host_mac, 6);
			n_arp_in++;
		} else if (dhcp_fix(b, len, 68, 2, sta_mac, host_mac)) {
			n_dhcp++;
		} else if (b[12] == 0x08 && b[13] == 0x00 && b[23] == 1 && len >= 42 && b[14 + (b[14] & 15) * 4] == 0) {
			n_ping_in++;                    /* ICMP echo reply, for the test statistics */
		}
	}
	if (len % PKT == 0)             /* the host needs a short packet at the end of a frame */
		b[len++] = 0;
	rxbd[idx].pktSize = len;
	rxbd[idx].status = RXBD_STAT_RDY;
	USOC_RXBD_SWIDX_Cfg(USOC_REG, (idx + 1) & (USOC_RXBD_RING_SIZE - 1));
	n_to_host++;
	xSemaphoreGive(send_lock);
}

/* ethernetif.c calls this for each frame from the WiFi interface (in the receive task of the WiFi driver) */
static void from_wlan(struct pbuf *p)
{
	n_from_wlan++;
	if (usb_ready && have_host)
		send_to_host(NULL, p->tot_len, p, 1);
}

/*
 * DHCP message in the frame b (IPv4, UDP, first fragment, port "port" as destination): change the client
 * hardware address (and the client identifier of type 1) from one MAC to the other. Returns 1 if it was DHCP.
 */
static int dhcp_fix(u8 *b, u32 len, u16 port, u8 op, const u8 *from, const u8 *to)
{
	u32 udp, bootp, i;

	if (len < 14 + 20 + 8 + 240 || b[12] != 0x08 || b[13] != 0x00 || (b[14] >> 4) != 4 || b[23] != 17)
		return 0;
	if ((b[20] & 0x1F) || b[21])            /* not the first fragment */
		return 0;
	udp = 14 + (b[14] & 0x0F) * 4;
	bootp = udp + 8;
	if (bootp + 240 > len || b[udp + 2] != (port >> 8) || b[udp + 3] != (port & 0xFF) || b[bootp] != op)
		return 0;
	if (!memcmp(b + bootp + 28, from, 6))
		memcpy(b + bootp + 28, to, 6);
	for (i = bootp + 240; i + 2 <= len && b[i] != 255; i += b[i] ? 2 + b[i + 1] : 1)
		if (b[i] == 61 && b[i + 1] == 7 && i + 9 <= len && b[i + 2] == 1 && !memcmp(b + i + 3, from, 6))
			memcpy(b + i + 3, to, 6);
	b[udp + 6] = b[udp + 7] = 0;            /* no UDP checksum */
	return 1;
}

static void put_le32(u8 *p, u32 v)
{
	memcpy(p, &v, 4);
}

/* a test frame from the host; b = the frame in the descriptor buffer (it is changed in place for the answer) */
static void test_frame(u8 *b, u32 len)
{
	static u8 st[14 + 4 + 96];
	u8 mac[6];
	int i;

	n_ctrl++;
	if (len < 18)
		return;
	memcpy(mac, b + 6, 6);
	memset(st, 0, sizeof(st));
	memcpy(st, mac, 6);
	memcpy(st + 6, sta_mac, 6);
	st[12] = ETH_TEST >> 8;
	st[13] = ETH_TEST & 0xFF;
	memcpy(st + 14, b + 14, 4);
	if (!memcmp(b + 14, "WSET", 4)) {
		u32 sl = len >= 20 ? b[18] : 0, pl = len >= 20 ? b[19] : 0;
		st[18] = 20 + sl + pl <= len ? (u8)wifi_cfg_set(b + 20, sl, b + 20 + sl, pl) : 0xFF;
		send_to_host(st, 60, NULL, 0);
	} else if (!memcmp(b + 14, "WDEL", 4)) {
		wifi_cfg_forget();
		send_to_host(st, 60, NULL, 0);
	} else if (!memcmp(b + 14, "WGET", 4)) {
		int rssi = 0;
		st[18] = (u8)wifi_cfg_state;
		st[19] = (u8)wifi_cfg_ssid(st + 20);
		if (wifi_cfg_state == WIFI_CFG_CONNECTED)
			wifi_get_rssi(&rssi);
		put_le32(st + 52, (u32)rssi);
		put_le32(st + 56, (u32)wifi_cfg_error);
		send_to_host(st, 60, NULL, 0);
	} else if (!memcmp(b + 14, "ECHO", 4)) {
		memcpy(b, mac, 6);
		memcpy(b + 6, sta_mac, 6);
		send_to_host(b, len, NULL, 0);
	} else if (!memcmp(b + 14, "DONE", 4)) {
		usb_nic_done = 1;
	} else if (!memcmp(b + 14, "STAT", 4)) {
		put_le32(st + 18, n_from_host);
		put_le32(st + 22, n_to_wlan);
		put_le32(st + 26, n_wlan_fail);
		put_le32(st + 30, n_from_wlan);
		put_le32(st + 34, n_to_host);
		put_le32(st + 38, n_host_drop);
		put_le32(st + 42, n_dhcp | n_arp_out << 8 | n_arp_in << 16);
		put_le32(st + 46, irq_host);
		put_le32(st + 50, n_ping_out);
		put_le32(st + 54, n_ping_in);
		put_le32(st + 58, (u32)xPortGetFreeHeapSize());
		put_le32(st + 62, (u32)xTaskGetTickCount());
		put_le32(st + 66, (u32)rltk_wlan_running(0) | (u32)wifi_cfg_state << 8 | n_no_link << 16);
		for (i = 0; i < 8; i++) {
			st[70 + 2 * i] = first_len[i] & 0xFF;
			st[71 + 2 * i] = first_len[i] >> 8;
		}
		memcpy(st + 86, xnetif[0].ip_addr.addr ? (u8 *)&xnetif[0].ip_addr.addr : (u8 *)"\0\0\0\0", 4);
		send_to_host(st, sizeof(st), NULL, 0);
	}
}

/* one frame from the host in a descriptor buffer: change the addresses, give it to the WiFi driver */
static void from_host(u8 *b, u32 len)
{
	struct eth_drv_sg sg;

	if (n_from_host < 8)
		first_len[n_from_host] = (u16)len;
	n_from_host++;
	if (len < 14 || len > FRAME_MAX + 1)
		return;
	if (!(b[6] & 1) && (!have_host || memcmp(host_mac, b + 6, 6))) {
		memcpy(host_mac, b + 6, 6);
		have_host = 1;
	}
	if (b[12] == (ETH_TEST >> 8) && b[13] == (ETH_TEST & 0xFF)) {
		test_frame(b, len);
		return;
	}
	if (b[12] < 0x06) {             /* not an Ethernet II frame (for example a command block of a mass storage host) */
		n_wlan_fail++;
		return;
	}
	memcpy(b + 6, sta_mac, 6);
	if (b[12] == 0x08 && b[13] == 0x06 && len >= 42 && !memcmp(b + 22, host_mac, 6)) {
		memcpy(b + 22, sta_mac, 6);
		n_arp_out++;
	} else if (dhcp_fix(b, len, 67, 1, host_mac, sta_mac)) {
		n_dhcp++;
	} else if (b[12] == 0x08 && b[13] == 0x00 && b[23] == 1 && len >= 42 && b[14 + (b[14] & 15) * 4] == 8) {
		n_ping_out++;                       /* ICMP echo request, for the test statistics */
	}
	if (wifi_cfg_state != WIFI_CFG_CONNECTED || !rltk_wlan_running(0)) {
		n_no_link++;
		return;
	}
	sg.buf = (unsigned int)b;
	sg.len = len;
	if (rltk_wlan_send(0, &sg, 1, len) == 0)
		n_to_wlan++;
	else
		n_wlan_fail++;
}

static void nic_task(void *param)
{
	struct ip_addr zero;
	u32 idx, n;

	(void)param;
	while (!diag_test_finished())           /* WiFi driver started, scan of the test program done (main.c) */
		vTaskDelay(100);
	memcpy(sta_mac, xnetif[0].hwaddr, 6);
	/*
	 * The WiFi driver drops a received IPv4 frame if its destination is not the address of the lwIP interface
	 * (netif_is_valid_IP() in lwip_intf.c), except when that address is 0. The frames for the USB host must
	 * come through, so the interface gets the address 0 (LwIP_Init gave it 192.168.1.80).
	 */
	zero.addr = 0;
	netif_set_addr(&xnetif[0], &zero, &zero, &zero);
	wlan_rx_tap = from_wlan;
	usb_up();
	usb_ready = 1;
	for (;;) {
		idx = USOC_TXBD_SWIDX_Get(USOC_REG) & (USOC_TXBD_RING_SIZE - 1);
		if (txbd[idx].status != TXBD_STAT_OK && txbd[idx].status != TXBD_STAT_ERR) {
			vTaskDelay(1);
			continue;
		}
		n = txbd[idx].status == TXBD_STAT_OK ? txbd[idx].pktSize : 0;
		if (n)
			from_host((u8 *)txbd[idx].address, n);
		txbd[idx].status = TXBD_STAT_RDY;
		USOC_TXBD_SWIDX_Cfg(USOC_REG, (idx + 1) & (USOC_TXBD_RING_SIZE - 1));
	}
}

void usb_nic_start(void)
{
	send_lock = xSemaphoreCreateMutex();
	xTaskCreate(nic_task, "usb_nic", 1024, NULL, tskIDLE_PRIORITY + 2, NULL);
}

/* Test record in the result sector: end = 0 in main, 1 before the restart. */
void usb_nic_record(int end)
{
	int i;

	if (!end) {
		diag_flash_word(RES_USB, 0x3143494E);   /* "NIC1" */
		diag_flash_word(RES_USB + 4, HAL_READ32(0x400C2000, 0));
		diag_flash_word(RES_USB + 8, HAL_READ32(0x40000038, 0));
		return;
	}
	diag_flash_word(RES_USB + 12, HAL_READ32(0x400C2000, 0));
	diag_flash_word(RES_USB + 16, irq_host | stage << 24);
	diag_flash_word(RES_USB + 20, irq_sent);
	diag_flash_word(RES_USB + 24, irq_other);
	diag_flash_word(RES_USB + 28, n_from_host);
	diag_flash_word(RES_USB + 32, n_to_wlan);
	diag_flash_word(RES_USB + 36, n_wlan_fail);
	diag_flash_word(RES_USB + 40, n_from_wlan);
	diag_flash_word(RES_USB + 44, n_to_host);
	diag_flash_word(RES_USB + 48, n_host_drop);
	diag_flash_word(RES_USB + 52, n_dhcp | n_arp_out << 8 | n_arp_in << 16 | (u32)usb_nic_done << 24);
	for (i = 0; i < 2; i++)
		diag_flash_word(RES_USB + 56 + 4 * i, first_len[2 * i] | (u32)first_len[2 * i + 1] << 16);
}
