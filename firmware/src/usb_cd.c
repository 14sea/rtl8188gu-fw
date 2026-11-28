/*
 * RTL8188GU (Ameba-Z, RTL8710BU): a USB CD-ROM function for an SDK firmware (the vendor's CD code is not in the SDK).
 *
 * The USB device controller (USOC) is started in "auto install" mode with the steps of the vendor firmware (its
 * function at RAM 0x10008cf0) and the ROM USOC driver. The SIE hardware does the enumeration (mass storage,
 * Bulk-Only); the firmware gets and gives bulk data through two rings of 8 buffer descriptors:
 *   TXBD: host to device. Status 1 = ready for the hardware, 2 = has data. After use: status 1, software index + 1.
 *   RXBD: device to host. Fill the buffer, set the size, status 1, software index + 1. The hardware sets 2 after it.
 * One descriptor carries 512 bytes at most (one high-speed packet), as in the vendor firmware.
 *
 * This file: Bulk-Only transport and the SCSI/MMC commands that a host needs to read a data CD.
 * Data source, CD_SOURCE_NET = 0: the CD image that is in the flash of the dongle (length word at flash 0x10000,
 * ISO 9660 image from 0x11000), read through the XIP address.
 * CD_SOURCE_NET = 1: an image on the sector server, through WiFi and HTTPS (netblk.c). The task waits for the
 * network, opens the connection, and only then starts the USB controller. One request gets 2 CD blocks (4096
 * bytes); the last CACHE_ENTRIES answers are kept.
 * Vendor-specific commands for tests: 0xF1 gives 64 bytes of status, 0xF0 tells the test program that the host
 * is done (usb_cd_done). An "eject" (START STOP UNIT) is counted and ignored.
 */
#include "FreeRTOS.h"
#include "task.h"
#include "ameba_soc.h"
#include "freertos_pmu.h"
#include "netblk.h"

#define CD_SOURCE_NET 1
#define CACHE_ENTRIES 4
#define RES_NET_BLK   0xB00

#define CD_LEN_WORD   0x08010000
#define CD_DATA       0x08011000
#define CD_MAX_BLOCKS ((0x200000 - 0x11000) / 2048)
#define BLOCK         2048
#define PKT           512
#define USB_IRQ_NUM   0x26

#define RES_USB       0xCC0
#define RES_USB_PKT   0xBC0

extern void diag_flash_word(u32 offset, u32 w);
extern int diag_test_finished(void);

volatile int usb_cd_done;

static USOC_TX_BD txbd[USOC_TXBD_RING_SIZE] __attribute__((aligned(64)));
static USOC_RX_BD rxbd[USOC_RXBD_RING_SIZE] __attribute__((aligned(64)));
static u8 txbuf[USOC_TXBD_RING_SIZE][USOC_TX_BUFFER_SIZE] __attribute__((aligned(64)));
static u8 rxbuf[USOC_RXBD_RING_SIZE][PKT] __attribute__((aligned(64)));     /* one packet in a descriptor */
static volatile u32 irq_host, irq_sent, irq_other, stage;
static u32 n_cmd, n_read, n_blocks, n_bad, first_bad = 0xFF, last_op, n_timeout, bytes_in, n_eject, n_badcbw, n_read_err;
static u32 cd_blocks;
static u8 sense_key, sense_asc;
static u8 first_cbw[32];
static u8 reply[64];
static u8 scratch[USOC_TX_BUFFER_SIZE];
static TaskHandle_t cd_handle;

#if CD_SOURCE_NET
static struct {
	u32 block;          /* first of the 2 CD blocks, 0xFFFFFFFF: empty */
	u32 used;
	u8 data[2 * BLOCK];
} cache[CACHE_ENTRIES];
static u32 cache_clock, cache_hits;

/* Pointer to one CD block, or NULL if the server did not give it. */
static const u8 *cd_block(u32 lba)
{
	u32 first = lba & ~1u, count = 2;
	int i, old = 0;

	for (i = 0; i < CACHE_ENTRIES; i++) {
		if (cache[i].block == first) {
			cache[i].used = ++cache_clock;
			cache_hits++;
			return cache[i].data + (lba - first) * BLOCK;
		}
		if (cache[i].used < cache[old].used)
			old = i;
	}
	if (first + count > cd_blocks)          /* an image with an odd number of blocks */
		count = cd_blocks - first;
	cache[old].block = 0xFFFFFFFF;
	if (netblk_read(first * (BLOCK / 512), count * (BLOCK / 512), cache[old].data) != 0)
		return NULL;
	cache[old].block = first;
	cache[old].used = ++cache_clock;
	return cache[old].data + (lba - first) * BLOCK;
}
#else
#define cache_hits 0
static const u8 *cd_block(u32 lba)
{
	return (const u8 *)(CD_DATA + lba * BLOCK);
}
#endif

struct cbw {
	u32 sig;        /* "USBC" */
	u32 tag;
	u32 dlen;
	u8 flags;       /* bit 7: data to the host */
	u8 lun;
	u8 cblen;
	u8 cb[16];
} __attribute__((packed));

struct csw {
	u32 sig;        /* "USBS" */
	u32 tag;
	u32 residue;
	u8 status;      /* 0 good, 1 failed */
} __attribute__((packed));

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
	USOC_MODE_Cfg(USOC_REG, USB_AINST_MODE);
	sie[0x60] = 0xda;                   /* VID 0bda, PID 1a2b */
	sie[0x61] = 0x0b;
	sie[0x62] = 0x2b;
	sie[0x63] = 0x1a;
	sie[0xf9] = 1;
	USOC_StructInit(&init);
	init.TXBD_BAR = (u32)txbd;
	init.RXBD_BAR = (u32)rxbd;
	USOC_Init(USOC_REG, &init);
	USOC_INTCfg(USOC_REG, 3);
	USOC_Cmd(USOC_REG, ENABLE);
	stage = 4;
}

/* One packet to the host (len <= PKT; data NULL: zeros). -1: no free descriptor in 3 s. */
static int usb_send(const u8 *data, u32 len)
{
	u32 idx = USOC_RXBD_SWIDX_Get(USOC_REG) & (USOC_RXBD_RING_SIZE - 1);
	u32 t0 = xTaskGetTickCount();

	while (rxbd[idx].status == RXBD_STAT_RDY) {
		if (xTaskGetTickCount() - t0 > 3000) {
			n_timeout++;
			return -1;
		}
		vTaskDelay(1);
	}
	if (data)
		memcpy((void *)rxbd[idx].address, data, len);
	else
		memset((void *)rxbd[idx].address, 0, len);
	rxbd[idx].pktSize = len;
	rxbd[idx].status = RXBD_STAT_RDY;
	USOC_RXBD_SWIDX_Cfg(USOC_REG, (idx + 1) & (USOC_RXBD_RING_SIZE - 1));
	bytes_in += len;
	return 0;
}

static u32 usb_send_data(const u8 *data, u32 len)
{
	u32 sent = 0, n;

	while (sent < len) {
		n = len - sent > PKT ? PKT : len - sent;
		if (usb_send(data ? data + sent : NULL, n))
			break;
		sent += n;
	}
	return sent;
}

/* One packet from the host into dst. Returns its length, or -1 after timeout_ms without a packet. */
static int usb_recv(u8 *dst, u32 max, u32 timeout_ms)
{
	u32 idx = USOC_TXBD_SWIDX_Get(USOC_REG) & (USOC_TXBD_RING_SIZE - 1);
	u32 t0 = xTaskGetTickCount();
	u32 n;

	while (txbd[idx].status != TXBD_STAT_OK && txbd[idx].status != TXBD_STAT_ERR) {
		if (xTaskGetTickCount() - t0 > timeout_ms)
			return -1;
		vTaskDelay(1);
	}
	n = txbd[idx].status == TXBD_STAT_OK ? txbd[idx].pktSize : 0;
	if (n > max)
		n = max;
	memcpy(dst, (void *)txbd[idx].address, n);
	txbd[idx].status = TXBD_STAT_RDY;
	USOC_TXBD_SWIDX_Cfg(USOC_REG, (idx + 1) & (USOC_TXBD_RING_SIZE - 1));
	return (int)n;
}

static void put_be32(u8 *p, u32 v)
{
	p[0] = v >> 24;
	p[1] = v >> 16;
	p[2] = v >> 8;
	p[3] = v;
}

static u32 get_be32(const u8 *p)
{
	return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3];
}

static void put_addr(u8 *p, u32 lba, int msf)
{
	if (msf) {
		lba += 150;
		p[0] = 0;
		p[1] = lba / (60 * 75);
		p[2] = lba / 75 % 60;
		p[3] = lba % 75;
	} else {
		put_be32(p, lba);
	}
}

static void fail(u8 key, u8 asc)
{
	sense_key = key;
	sense_asc = asc;
}

static void put_le32(u8 *p, u32 v)
{
	memcpy(p, &v, 4);
}

static void handle(const struct cbw *c)
{
	struct csw s;
	const u8 *cb = c->cb;
	u32 dlen = c->dlen, n = 0, sent = 0, lba, count;
	int in = c->flags & 0x80, ok = 1, is_read = 0, finish = 0, got;

	n_cmd++;
	last_op = cb[0];
	memset(reply, 0, sizeof(reply));
	if (cb[0] != 0x03)                  /* REQUEST SENSE reports the sense data of the command before */
		fail(0, 0);
	switch (cb[0]) {
	case 0x00:      /* TEST UNIT READY */
	case 0x1E:      /* PREVENT ALLOW MEDIUM REMOVAL */
	case 0x2F:      /* VERIFY(10) */
	case 0x35:      /* SYNCHRONIZE CACHE */
		break;
	case 0x1B:      /* START STOP UNIT */
		if ((cb[4] & 3) == 2)
			n_eject++;
		break;
	case 0x03:      /* REQUEST SENSE */
		reply[0] = 0x70;
		reply[2] = sense_key;
		reply[7] = 10;
		reply[12] = sense_asc;
		n = 18;
		fail(0, 0);
		break;
	case 0x12:      /* INQUIRY */
		if (cb[1] & 1) {            /* vital product data pages: none */
			ok = 0;
			fail(5, 0x24);
			break;
		}
		reply[0] = 0x05;            /* CD-ROM */
		reply[1] = 0x80;            /* removable medium */
		reply[2] = 0x02;
		reply[3] = 0x02;
		reply[4] = 31;
		memcpy(reply + 8, "DIY     WiFi CD test    0.1 ", 28);
		n = 36;
		break;
	case 0x1A:      /* MODE SENSE(6) */
		reply[0] = 3;
		n = 4;
		break;
	case 0x5A:      /* MODE SENSE(10) */
		reply[1] = 6;
		n = 8;
		break;
	case 0x25:      /* READ CAPACITY(10) */
		put_be32(reply, cd_blocks - 1);
		put_be32(reply + 4, BLOCK);
		n = 8;
		break;
	case 0x43:      /* READ TOC: one data track */
		switch ((cb[2] & 0x0F) ? (cb[2] & 0x0F) : (cb[9] >> 6)) {
		case 0:
			reply[1] = 18;
			reply[2] = reply[3] = 1;
			reply[5] = 0x14;
			reply[6] = 1;
			put_addr(reply + 8, 0, cb[1] & 2);
			reply[13] = 0x14;
			reply[14] = 0xAA;
			put_addr(reply + 16, cd_blocks, cb[1] & 2);
			n = 20;
			break;
		case 1:
			reply[1] = 10;
			reply[2] = reply[3] = 1;
			reply[5] = 0x14;
			reply[6] = 1;
			put_addr(reply + 8, 0, cb[1] & 2);
			n = 12;
			break;
		default:
			ok = 0;
			fail(5, 0x24);
		}
		break;
	case 0x46:      /* GET CONFIGURATION: header only, current profile CD-ROM */
		reply[3] = 4;
		reply[7] = 0x08;
		n = 8;
		break;
	case 0x4A:      /* GET EVENT STATUS NOTIFICATION: media class, no change, medium present */
		reply[1] = 4;
		reply[2] = 0x04;
		reply[3] = 0x10;
		reply[5] = 0x02;
		n = 8;
		break;
	case 0x28:      /* READ(10) */
	case 0xA8:      /* READ(12) */
		lba = get_be32(cb + 2);
		count = cb[0] == 0x28 ? (u32)cb[7] << 8 | cb[8] : get_be32(cb + 6);
		if (lba >= cd_blocks || count > cd_blocks - lba) {
			ok = 0;
			fail(5, 0x21);              /* logical block address out of range */
			break;
		}
		is_read = 1;
		n = count * BLOCK;
		n_read++;
		n_blocks += count;
		break;
	case 0xF0:      /* test: the host is done */
		finish = 1;
		break;
	case 0xF1:      /* test: status */
		memcpy(reply, "CDS2", 4);
		put_le32(reply + 4, n_cmd);
		put_le32(reply + 8, n_read);
		put_le32(reply + 12, n_blocks);
		put_le32(reply + 16, n_bad | first_bad << 8 | n_read_err << 16);
		put_le32(reply + 20, irq_host);
		put_le32(reply + 24, irq_sent);
		put_le32(reply + 28, n_timeout);
		put_le32(reply + 32, bytes_in);
		put_le32(reply + 36, (u32)xPortGetFreeHeapSize());
		put_le32(reply + 40, (u32)diag_test_finished());
		put_le32(reply + 44, (u32)xTaskGetTickCount());
		put_le32(reply + 48, netblk_stat.reads);
		put_le32(reply + 52, netblk_stat.read_ms);
		put_le32(reply + 56, netblk_stat.errors | netblk_stat.opens << 16);
		put_le32(reply + 60, cache_hits);
		n = 64;
		break;
	default:
		ok = 0;
		fail(5, 0x20);                  /* invalid command operation code */
		n_bad++;
		if (first_bad == 0xFF)
			first_bad = cb[0];
	}

	if (in && dlen) {
		if (n > dlen)
			n = dlen;
		if (ok && n && !is_read)
			sent = usb_send_data(reply, n);
		for (lba = get_be32(cb + 2); ok && is_read && sent < n; lba++) {
			const u8 *p = cd_block(lba);
			u32 part = n - sent > BLOCK ? BLOCK : n - sent;
			if (p == NULL) {                /* the data stage ends with zeros (below), the command fails */
				ok = 0;
				fail(3, 0x11);              /* medium error, unrecovered read error */
				n_read_err++;
				break;
			}
			if (usb_send_data(p, part) != part)
				break;
			sent += part;
		}
		/* less data than the host asked for: a short packet ends the data stage; if there is none, fill with zeros */
		if ((sent == n || !ok) && sent < dlen && sent % PKT == 0)
			usb_send_data(NULL, dlen - sent);
	} else if (!in && dlen) {           /* data from the host: take it, no command here uses it */
		for (sent = 0; sent < dlen; sent += (u32)got) {
			got = usb_recv(scratch, sizeof(scratch), 2000);
			if (got <= 0)
				break;
		}
		sent = 0;
	}
	s.sig = 0x53425355;
	s.tag = c->tag;
	s.residue = dlen > sent ? dlen - sent : 0;
	s.status = ok ? 0 : 1;
	usb_send((const u8 *)&s, 13);
	if (finish) {
		vTaskDelay(100);
		usb_cd_done = 1;
	}
}

static void cd_task(void *param)
{
	static struct cbw c;
	int n;

	(void)param;
#if CD_SOURCE_NET
	for (n = 0; n < CACHE_ENTRIES; n++)
		cache[n].block = 0xFFFFFFFF;
	while (!diag_test_finished())           /* WiFi connection and DHCP (main.c) */
		vTaskDelay(100);
	while (netblk_open() != 0)
		vTaskDelay(3000);
	cd_blocks = netblk_stat.sectors / (BLOCK / 512);
#else
	cd_blocks = HAL_READ32(CD_LEN_WORD, 0) >> 11;
	if (cd_blocks == 0 || cd_blocks > CD_MAX_BLOCKS)
		cd_blocks = CD_MAX_BLOCKS;
#endif
	usb_up();
	for (;;) {
		n = usb_recv(scratch, sizeof(scratch), 1000);
		if (n < 0)
			continue;
		if (n_cmd == 0 && n_badcbw == 0)
			memcpy(first_cbw, scratch, sizeof(first_cbw));
		memcpy(&c, scratch, sizeof(c));
		if (n != 31 || c.sig != 0x43425355 || c.cblen < 1 || c.cblen > 16) {
			n_badcbw++;
			continue;
		}
		handle(&c);
	}
}

void usb_cd_start(void)
{
	xTaskCreate(cd_task, "usb_cd", CD_SOURCE_NET ? 4096 : 1024, NULL, tskIDLE_PRIORITY + 2, &cd_handle);   /* TLS handshake: 16 KB */
}

/* Test record in the result sector: end = 0 in main, 1 before the restart. */
void usb_cd_record(int end)
{
	int i;

	if (!end) {
		diag_flash_word(RES_USB, 0x33425355);   /* "USB3" */
		diag_flash_word(RES_USB + 4, HAL_READ32(0x400C2000, 0));
		diag_flash_word(RES_USB + 8, HAL_READ32(0x40000038, 0));
		return;
	}
	diag_flash_word(RES_USB + 12, HAL_READ32(0x400C2000, 0));
	diag_flash_word(RES_USB + 16, irq_host);
	diag_flash_word(RES_USB + 20, irq_sent);
	diag_flash_word(RES_USB + 24, irq_other);
	diag_flash_word(RES_USB + 28, (USOC_TXBD_HWIDX_Get(USOC_REG) & 0xFFFF) | stage << 16);
	diag_flash_word(RES_USB + 32, n_cmd);
	diag_flash_word(RES_USB + 36, n_read);
	diag_flash_word(RES_USB + 40, n_blocks);
	diag_flash_word(RES_USB + 44, n_bad | first_bad << 8 | last_op << 16);
	diag_flash_word(RES_USB + 48, n_timeout | n_badcbw << 16);
	diag_flash_word(RES_USB + 52, bytes_in);
	diag_flash_word(RES_USB + 56, n_eject | (u32)usb_cd_done << 16);
	for (i = 0; i < 32; i += 4)
		diag_flash_word(RES_USB_PKT + i, *(u32 *)&first_cbw[i]);
	diag_flash_word(RES_NET_BLK, 0x314B424E);       /* "NBK1" */
	for (i = 0; i < (int)(sizeof(netblk_stat) / 4); i++)
		diag_flash_word(RES_NET_BLK + 4 + 4 * i, ((u32 *)&netblk_stat)[i]);
	diag_flash_word(RES_NET_BLK + 48, cache_hits);
	diag_flash_word(RES_NET_BLK + 52, (u32)uxTaskGetStackHighWaterMark(cd_handle));
	diag_flash_word(RES_NET_BLK + 56, n_read_err);
}
