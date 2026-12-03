/*
 * RTL8188GU (Ameba-Z, RTL8710BU) one-shot WiFi scan test, built with the Ameba-Z SDK.
 *
 * The dongle has no console we can see, so everything goes into one flash sector that the vendor firmware
 * does not use (RES_SECTOR, inside the free range 0x2000-0x7FFF; 0x5000 is the boot loader system data).
 * The host erases the sector before the test; this program only programs words (no erase, no flash_api):
 *   +0x000           "SCN2"
 *   +0x010 + 4 * k   progress marker k: (k << 24) | value   (k 1..12: SDK startup.c / app_start.c, 13..: here)
 *   +0x100           number of access points, then sizeof(struct ap_rec) bytes per access point (40 at most)
 *   +0xC00           network record "NET1": wifi_connect() result, ms, RSSI, DHCP state, ms, IP, gateway, mask, DNS
 *   +0xC40, +0xC80   HTTP records (16 words each): result code, server IP, ms for DNS, ms for connect, bytes received,
 *                    ms from request to end, ms to the first byte, first 32 bytes of the answer
 *   +0xB00           network block record "NBK1" (usb_cd.c: struct netblk_stat, cache hits, stack left, read errors)
 *   +0xBC0           the first 32 bytes that the USB host sent
 *   +0xCC0           USB record "USB3" (usb_cd.c, usb_cd_record())
 *   +0xD00           fault record: "FLT1", EXC_RETURN, frame address, r0-r3 r12 lr pc xpsr, CFSR, HFSR, MMFAR, BFAR
 *   +0xE00           stack of the init task at 5 s if it is not done: top-of-stack address, then 31 words
 *   +0xE80           stack of the task that did not finish (init or scan) at the end: address, then 95 words
 * diag_mark() uses no global data, so it also works before the BSS is cleared.
 * After the scan the program connects to the network of inc/wifi_secrets.h (gen_sdk_wifi_secrets.py), gets an
 * address with DHCP (TEST_HTTP = 1: and does two HTTP downloads, a small page, then 1 MB for the transfer rate).
 * USB_FUNCTION = 1: also start the USB CD-ROM function (usb_cd.c: USB device controller in "auto install" mode,
 * 0bda:1a2b, Bulk-Only + SCSI, data from the CD image in the flash or from the server). USB_FUNCTION = 2: the USB
 * network bridge (usb_nic.c, "iNIC" mode). The test then also waits for the host to send its "done" (ota2/cd_client.py,
 * ota2/nic_client.py) before the restart.
 * The program restarts the chip itself when the test is done (also after a fault, a stack overflow, or 150 s).
 * The dongle then boots the vendor firmware again (the one-shot stub put in front of this image
 * clears the OTA select bit), and the host reads the sector with rtl_mem.py (ota2/scan_read.py).
 */
#include "FreeRTOS.h"
#include "task.h"
#include "diag.h"
#include "main.h"
#include "wifi_conf.h"
#include "rtl8711b_flash.h"
#include "lwip_netconf.h"
#include "ameba_soc.h"
#include "lwip/sockets.h"
#include "lwip/netdb.h"


extern struct netif xnetif[];

#define RES_SECTOR   0x6000
#define RES_START    0x100
#define RES_FAULT    0xD00
#define RES_STACK_A  0xE00
#define RES_STACK_B  0xE80
/*
 * REARM_TEST = 1: a test of "the firmware arms the next start itself" (2026-11-28). No WiFi, no USB.
 * The one-shot stub in front of this image clears the lowest 1 bit of OTAx SELE (flash 0x5004) at each start,
 * so the next start is the vendor firmware. In this test the program, after 3 s of normal operation, clears
 * the next 1 bit (a program operation, no erase): the boot loader then starts this image again. It does this in
 * the runs 0 .. REARM_RUNS - 2 and not in the last run, so the dongle goes back to the vendor firmware.
 * A firmware that does not get to that point leaves OTA1 selected. The SELE word has 32 bits and each start
 * uses two, so this cannot go on for more than 16 starts: with no 1 bit left the boot loader uses OTA1.
 * Record at RES_REARM + 16 * run: 0x4D524100 | run, SELE at the start, SELE at the end, ticks.
 */
/*
 * REARM_TEST = 2: a test of the resident stub (ota2/stub_resident.py, "scheme B"). The stub counts each start in
 * the arm sector (flash ARM_SECTOR: A at +0, S at +0x800, counters in unary). This program reports a "good start"
 * 3 s after its start in the runs 0 .. RESIDENT_GOOD_RUNS - 1 (it clears bits in S until S has as many 0 bits
 * as A) and not in the later runs. It restarts the chip itself at the end of each run. After three starts with
 * no good start the stub must select OTA1, so run RESIDENT_GOOD_RUNS + 3 is the last one.
 * If the program gets to run 10, the stub did not do that: then the program selects OTA1 itself (sele_program).
 * Record at RES_REARM + 16 * run: 0x4D524100 | run, count(A), count(S) at the start, SELE at the start.
 */
#define REARM_TEST   0
/*
 * AP_PORTAL = 1: the product. An open access point with a captive portal and the game page (ap_portal.c).
 * No USB function, no test, no restart: the program runs until the power goes off. 10 s after the servers are
 * up, ap_portal.c calls arm_mark_good() (a "good start" for the resident stub; with the one-shot stub it does
 * nothing because the stub did not count a start).
 */
#define AP_PORTAL    1
#define REARM_RUNS   3
#define RESIDENT_GOOD_RUNS 3
#define ARM_SECTOR   0x3000
#define ARM_WORDS    512
/*
 * REARM_COLD = 1: the program does not restart the chip. It stays idle after the record, and the user takes
 * the dongle out and puts it in again (a start from power-on, with any 5 V supply). 0: the program restarts
 * the chip itself (first test, out23: three runs, SELE 0xfffffffe -> 0xffffffc0, then the vendor firmware).
 */
#define REARM_COLD   0
#define RES_REARM    0xA00
#if REARM_TEST || AP_PORTAL
#define USB_FUNCTION 0
#else
#define USB_FUNCTION 2      /* 0: no USB; 1: CD-ROM (usb_cd.c); 2: network bridge for a host without a WiFi driver (usb_nic.c) */
#endif
#define TEST_HTTP    0      /* 1: the two plain HTTP downloads after the WiFi connection */
/*
 * WIFI_FROM_FLASH = 1 (the network bridge): the WiFi name and password are not in the firmware. The USB host sets
 * them (ota2/nic_cfg.py), wifi_cfg.c keeps them in the flash and makes the connection. 0: the test program
 * connects to the network of inc/wifi_secrets.h (gen_sdk_wifi_secrets.py) after the scan.
 */
#define WIFI_FROM_FLASH (USB_FUNCTION == 2)
#if WIFI_FROM_FLASH
#include "wifi_cfg.h"
#elif !(REARM_TEST || AP_PORTAL)
#include "wifi_secrets.h"
#endif
#define RES_NET      0xC00
#define RES_HTTP1    0xC40
#define RES_HTTP2    0xC80
#define MAX_AP       40
#define GIVE_UP_S    (USB_FUNCTION == 2 ? 1800 : 240)   /* network bridge: time for a test with the kernel driver of the host */

enum {
	MK_MAIN = 13, MK_WLAN_NETWORK = 14, MK_TASK_CREATED = 15, MK_TASK = 16,
	MK_WIFI_UP = 17, MK_WIFI_TIMEOUT = 18, MK_SCAN_CALL = 19, MK_SCAN_DONE = 20, MK_SCAN_TIMEOUT = 21,
	MK_WRITTEN = 22,
	MK_WATCH = 23, MK_INIT = 24, MK_LWIP = 25, MK_WIFI_ON = 26, MK_SCHED_RETURNED = 27,
	MK_RESTART = 28,     /* (finished << 16) | seconds since the watch task started */
	MK_HEAP = 29,        /* free heap bytes at the end */
	MK_ALIVE = 30,       /* 30..39: watch task at 1,2,3,4,5,6,8,10,15,20 s: (stage << 16) | seconds */
	MK_OVERFLOW = 40,    /* stack overflow: first 3 characters of the task name */
	MK_FAULT = 41,       /* fault record written at RES_FAULT */
	MK_CONNECT = 42,     /* wifi_connect() returned */
	MK_DHCP = 43,        /* LwIP_DHCP() returned this state */
	MK_HTTP1 = 44, MK_HTTP2 = 45,   /* HTTP test done: result code (0 good) */
	MK_TLS = 46,         /* tls_test() returned (record at +0xB00) */
};

struct ap_rec {                 /* 48 bytes */
	u8 ssid_len;
	u8 ssid[32];
	u8 bssid[6];
	s8 rssi;
	u8 channel;
	u8 band;
	u32 security;
	u8 wps;
	u8 bss_type;
} __attribute__((packed));

static struct ap_rec aps[MAX_AP] __attribute__((aligned(4)));
static volatile int ap_count;
static volatile int scan_done;
static volatile int finished;
static volatile u32 init_stage;   /* 1 lwip, 2 wifi_on, 3 done */
static volatile int home_found;
static volatile u32 home_security;
static char rx_buf[2920];
static TaskHandle_t init_handle, scan_handle;

#if USB_FUNCTION == 1
extern volatile int usb_cd_done;
extern void usb_cd_start(void);
extern void usb_cd_record(int end);
#define usb_done   usb_cd_done
#define usb_start  usb_cd_start
#define usb_record usb_cd_record
#elif USB_FUNCTION == 2
extern volatile int usb_nic_done;
extern void usb_nic_start(void);
extern void usb_nic_record(int end);
#define usb_done   usb_nic_done
#define usb_start  usb_nic_start
#define usb_record usb_nic_record
#else
#define usb_done   1
#define usb_start()
#define usb_record(end)
#endif

/*
 * The only function that writes the result sector. noinline: firmware/audit.sh accepts the flash write call only
 * in a short list of functions, and this check of the offset then applies to all the writes of the sector.
 */
static __attribute__((noinline)) void flash_word(u32 offset, u32 w)
{
	if (offset >= 0x1000 || (offset & 3))
		return;
	FLASH_TxData12BXIP(RES_SECTOR + offset, 4, (u8 *)&w);
}

void diag_flash_word(u32 offset, u32 w)
{
	flash_word(offset, w);
}

int diag_test_finished(void)
{
	return finished;
}

void diag_mark(u32 k, u32 v)
{
	if (k == 1)
		flash_word(0, 0x324E4353);  /* "SCN2" */
	if (k < 60)
		flash_word(0x10 + 4 * k, (k << 24) | (v & 0xFFFFFF));
}

/* the same steps as the SDK's sys_reset(), without the RTC backup */
static void restart(void)
{
	__disable_irq();
	HAL_WRITE32(SYSTEM_CTRL_BASE, REG_SYS_CLK_CTRL1, HAL_READ32(SYSTEM_CTRL_BASE, REG_SYS_CLK_CTRL1) & ~0x70);
	DelayUs(100 * 1000);
	NVIC_SystemReset();
	for (;;)
		;
}

void diag_overflow(const char *name)
{
	diag_mark(MK_OVERFLOW, (u32)(u8)name[0] | (u32)(u8)name[1] << 8 | (u32)(u8)name[2] << 16);
	restart();
}

void fault_c(u32 *frame, u32 exc_return)
{
	int i;

	flash_word(RES_FAULT, 0x31544C46);  /* "FLT1" */
	flash_word(RES_FAULT + 4, exc_return);
	flash_word(RES_FAULT + 8, (u32)frame);
	flash_word(RES_FAULT + 44, SCB->CFSR);
	flash_word(RES_FAULT + 48, SCB->HFSR);
	flash_word(RES_FAULT + 52, SCB->MMFAR);
	flash_word(RES_FAULT + 56, SCB->BFAR);
	for (i = 0; i < 8; i++)
		flash_word(RES_FAULT + 12 + 4 * i, frame[i]);
	diag_mark(MK_FAULT, 0);
	restart();
}

__attribute__((naked)) static void fault_entry(void)
{
	__asm volatile(
		"tst lr, #4\n"
		"ite eq\n"
		"mrseq r0, msp\n"
		"mrsne r0, psp\n"
		"mov r1, lr\n"
		"b fault_c\n");
}

#if REARM_TEST || AP_PORTAL
/*
 * The only write of this program outside the result sector. The address is a constant: check it in the
 * disassembly after each build (a wrong address in the system data sector can stop the boot loader).
 */
static __attribute__((noinline)) void sele_program(u32 v)
{
	FLASH_TxData12BXIP(0x5004, 4, (u8 *)&v);
}

/*
 * Select the vendor firmware for the next start, from the running firmware (ap_portal.c, page /x): the same
 * operation as the stub's way back. It does something only while OTA2 is selected (lowest 1 of SELE at an odd index).
 */
void sele_select_vendor(void)
{
	u32 s = *(volatile u32 *)0x08005004, bit;

	for (bit = 0; bit < 32 && !(s >> bit & 1); bit++)
		;
	if (bit < 32 && (bit & 1))
		sele_program(s & (s - 1));
}

/* position of the lowest 1 bit in ARM_WORDS words (a counter in unary); 32 * ARM_WORDS if there is none */
u32 unary_count(const volatile u32 *w)
{
	u32 i;

	for (i = 0; i < ARM_WORDS; i++)
		if (w[i])
			return 32 * i + (u32)__builtin_ctz(w[i]);
	return 32 * ARM_WORDS;
}

/*
 * "Good start": clear bits in S until it has as many 0 bits as A. Program operations only, and only in the
 * words +0x800 .. +0xFFC of the arm sector (i < ARM_WORDS).
 */
__attribute__((noinline)) void arm_mark_good(void)
{
	const volatile u32 *a = (const volatile u32 *)(0x08000000 + ARM_SECTOR);
	u32 ca = unary_count(a), cs = unary_count(a + ARM_WORDS), i, v;

	while (cs < ca) {
		i = cs / 32;
		if (i >= ARM_WORDS)
			break;
		v = ca >= 32 * (i + 1) ? 0 : 0xFFFFFFFF << (ca - 32 * i);
		FLASH_TxData12BXIP(ARM_SECTOR + 0x800 + 4 * i, 4, (u8 *)&v);
		cs = ca >= 32 * (i + 1) ? 32 * (i + 1) : ca;
	}
}

/*
 * Start log for the access point firmware (2026-11-28: the dongle did not show its network on a 5 V supply with
 * no host; this tells how far each start got). Result sector +0x400: 96 records of 16 bytes, one for each start:
 *   +0 "BOOT"   +4 count(A) at the start   +8 stage bits: bit k is 0 when stage k was reached   +12 not used
 * Program operations only; when the 96 records are used, no more starts are logged.
 */
#define RES_BOOT     0x400
#define BOOT_SLOTS   96
static u32 boot_slot = BOOT_SLOTS;

void boot_log_start(void)
{
	const volatile u32 *r = (const volatile u32 *)(0x08000000 + RES_SECTOR + RES_BOOT);
	u32 i;

	for (i = 0; i < BOOT_SLOTS && r[4 * i] != 0xFFFFFFFF; i++)
		;
	if (i == BOOT_SLOTS)
		return;
	boot_slot = i;
	flash_word(RES_BOOT + 16 * i, 0x544F4F42);
	flash_word(RES_BOOT + 16 * i + 4, unary_count((const volatile u32 *)(0x08000000 + ARM_SECTOR)));
}

void boot_log_stage(u32 k)
{
	if (boot_slot < BOOT_SLOTS && k < 32)
		flash_word(RES_BOOT + 16 * boot_slot + 8, ~(1u << k));
}

#if REARM_TEST == 2
static void rearm_task(void *param)
{
	volatile u32 *res = (volatile u32 *)(0x08000000 + RES_SECTOR + RES_REARM);
	volatile u32 *sele = (volatile u32 *)0x08005004;
	const volatile u32 *a = (const volatile u32 *)(0x08000000 + ARM_SECTOR);
	u32 run = 0, s0, bit;
	(void)param;

	while (run < 16 && res[4 * run] != 0xFFFFFFFF)
		run++;
	s0 = *sele;
	if (run < 16) {
		flash_word(RES_REARM + 16 * run, 0x4D524100 | run);
		flash_word(RES_REARM + 16 * run + 4, unary_count(a));
		flash_word(RES_REARM + 16 * run + 8, unary_count(a + ARM_WORDS));
		flash_word(RES_REARM + 16 * run + 12, s0);
	}
	vTaskDelay(3000);
	if (run < RESIDENT_GOOD_RUNS) {
		arm_mark_good();
	} else if (run >= 10) {
		/* the stub did not select OTA1: do it here (the lowest 1 of SELE has an odd index while OTA2 is selected) */
		for (bit = 0; bit < 32 && !(s0 >> bit & 1); bit++)
			;
		if (bit < 32 && (bit & 1))
			sele_program(s0 & (s0 - 1));
	}
	diag_mark(MK_RESTART, run);
	vTaskDelay(500);
	restart();
}
#elif REARM_TEST == 1
static void rearm_task(void *param)
{
	volatile u32 *res = (volatile u32 *)(0x08000000 + RES_SECTOR + RES_REARM);
	volatile u32 *sele = (volatile u32 *)0x08005004;
	u32 run = 0, s0, s1, bit;
	(void)param;

	while (run < 16 && res[4 * run] != 0xFFFFFFFF)
		run++;
	s0 = *sele;
	if (run < 16) {
		flash_word(RES_REARM + 16 * run, 0x4D524100 | run);
		flash_word(RES_REARM + 16 * run + 4, s0);
	}
	vTaskDelay(3000);
	s1 = s0;
	for (bit = 0; bit < 32 && !(s0 >> bit & 1); bit++)
		;
	/* the stub left the lowest 1 at an even index (OTA1); with one bit less the index is odd (OTA2) */
	if (run < REARM_RUNS - 1 && bit < 31 && !(bit & 1)) {
		sele_program(s0 & (s0 - 1));
		s1 = *sele;
	}
	if (run < 16) {
		flash_word(RES_REARM + 16 * run + 8, s1);
		flash_word(RES_REARM + 16 * run + 12, (u32)xTaskGetTickCount());
	}
	diag_mark(MK_RESTART, run);
#if REARM_COLD
	for (;;)
		vTaskDelay(1000);
#else
	vTaskDelay(500);
	restart();
#endif
}

#endif /* REARM_TEST == 2 */

#if REARM_TEST
/* if rearm_task stops for any reason: restart after 20 s (then the vendor firmware starts, or the next run) */
static void rearm_guard(void *param)
{
	(void)param;
	vTaskDelay(20000);
	diag_mark(MK_WIFI_TIMEOUT, 20);
	restart();
}
#endif
#else
/* a task that is not running has its registers on its stack; the first word of its TCB is the top of the stack */
static void dump_stack(TaskHandle_t task, u32 where, int words)
{
	u32 *top = *(u32 **)task;
	int i;

	flash_word(where, (u32)top);
	for (i = 0; i < words; i++)
		flash_word(where + 4 + 4 * i, top[i]);
}

static rtw_result_t scan_handler(rtw_scan_handler_result_t *r)
{
	if (r->scan_complete == RTW_TRUE) {
		scan_done = 1;
		return RTW_SUCCESS;
	}
	if (ap_count < MAX_AP) {
		rtw_scan_result_t *a = &r->ap_details;
		struct ap_rec *p = &aps[ap_count];
		int n = a->SSID.len > 32 ? 32 : a->SSID.len;
#if !WIFI_FROM_FLASH
		if (!home_found && a->SSID.len == sizeof(WIFI_SSID) - 1 && !memcmp(a->SSID.val, WIFI_SSID, a->SSID.len)) {
			home_found = 1;
			home_security = (u32)a->security;
		}
#endif
		memset(p, 0, sizeof(*p));
		p->ssid_len = a->SSID.len;
		memcpy(p->ssid, a->SSID.val, n);
		memcpy(p->bssid, a->BSSID.octet, 6);
		p->rssi = (s8)a->signal_strength;
		p->channel = (u8)a->channel;
		p->band = (u8)a->band;
		p->security = (u32)a->security;
		p->wps = (u8)a->wps_type;
		p->bss_type = (u8)a->bss_type;
		ap_count++;
	}
	return RTW_SUCCESS;
}

static void init_task(void *param)
{
	int ret;
	(void)param;
	diag_mark(MK_INIT, 0);
	init_stage = 1;
	LwIP_Init();
	diag_mark(MK_LWIP, 0);
	init_stage = 2;
	ret = wifi_on(RTW_MODE_STA);
	diag_mark(MK_WIFI_ON, (u32)ret);
	init_stage = 3;
	vTaskDelete(NULL);
}

static void watch_task(void *param)
{
	static const u16 at[10] = {1, 2, 3, 4, 5, 6, 8, 10, 15, 20};
	int i, s;
	(void)param;
	diag_mark(MK_WATCH, 0);
	for (i = 0; i < 10; i++) {
		vTaskDelay(at[i] * 1000 - (i ? at[i - 1] * 1000 : 0));
		diag_mark(MK_ALIVE + i, (init_stage << 16) | at[i]);
		if (at[i] == 5 && init_stage != 3)
			dump_stack(init_handle, RES_STACK_A, 31);
	}
	for (s = 20; !(finished && usb_done) && s < GIVE_UP_S; s++)
		vTaskDelay(1000);
	usb_record(1);
	if (!finished)
		dump_stack(init_stage != 3 ? init_handle : scan_handle, RES_STACK_B, 95);
	diag_mark(MK_HEAP, xPortGetFreeHeapSize());
	diag_mark(MK_RESTART, ((u32)finished << 16) | (u32)usb_done << 17 | s);
	restart();
}

#if !WIFI_FROM_FLASH
static u32 ms_now(void)
{
	return (u32)xTaskGetTickCount() * (1000 / configTICK_RATE_HZ);
}

/* result code: 0 good, 1 no DNS answer, 2 no socket, 3 no connection, 4 send error, 5 stopped after max_ms */
static u32 http_get(const char *host, const char *path, u32 where, u32 max_ms)
{
	static char req[160];
	u32 rec[16];
	struct hostent *he;
	struct sockaddr_in sa;
	int s = -1, n, total = 0, timeout_ms = 8000, i;
	u32 t0;

	memset(rec, 0, sizeof(rec));
	t0 = ms_now();
	he = lwip_gethostbyname(host);
	rec[2] = ms_now() - t0;
	if (he == NULL) {
		rec[0] = 1;
		goto out;
	}
	memset(&sa, 0, sizeof(sa));
	sa.sin_family = AF_INET;
	sa.sin_port = htons(80);
	memcpy(&sa.sin_addr, he->h_addr, 4);
	rec[1] = sa.sin_addr.s_addr;
	s = lwip_socket(AF_INET, SOCK_STREAM, 0);
	if (s < 0) {
		rec[0] = 2;
		goto out;
	}
	lwip_setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &timeout_ms, sizeof(timeout_ms));
	t0 = ms_now();
	if (lwip_connect(s, (struct sockaddr *)&sa, sizeof(sa)) < 0) {
		rec[0] = 3;
		goto out;
	}
	rec[3] = ms_now() - t0;
	n = snprintf(req, sizeof(req), "GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: rtl8188gu-test\r\nConnection: close\r\n\r\n", path, host);
	t0 = ms_now();
	if (lwip_send(s, req, n, 0) != n) {
		rec[0] = 4;
		goto out;
	}
	while ((n = lwip_recv(s, rx_buf, sizeof(rx_buf), 0)) > 0) {
		if (total == 0) {
			rec[6] = ms_now() - t0;
			memcpy(&rec[7], rx_buf, n > 32 ? 32 : n);
		}
		total += n;
		if (ms_now() - t0 > max_ms) {
			rec[0] = 5;
			break;
		}
	}
	rec[4] = (u32)total;
	rec[5] = ms_now() - t0;
out:
	if (s >= 0)
		lwip_close(s);
	for (i = 0; i < 16; i++)
		flash_word(where + 4 * i, rec[i]);
	return rec[0];
}

#endif

#if WIFI_FROM_FLASH
static void net_test(void)
{
}
#else
static void net_test(void)
{
	u32 rec[10];
	u32 t0;
	int ret, rssi = 0, i;
	struct ip_addr dns;

	memset(rec, 0, sizeof(rec));
	rec[0] = 0x3154454E;    /* "NET1" */
	t0 = ms_now();
	ret = wifi_connect((char *)WIFI_SSID, home_found ? (rtw_security_t)home_security : RTW_SECURITY_WPA2_AES_PSK,
			   (char *)WIFI_PASSWORD, sizeof(WIFI_SSID) - 1, sizeof(WIFI_PASSWORD) - 1, -1, NULL);
	rec[1] = (u32)ret;
	rec[2] = ms_now() - t0;
	diag_mark(MK_CONNECT, (u32)ret);
	if (ret == RTW_SUCCESS) {
		wifi_get_rssi(&rssi);
		rec[3] = (u32)rssi;
#if USB_FUNCTION == 2
		rec[4] = DHCP_ADDRESS_ASSIGNED;     /* network bridge: the USB host gets the address, not this firmware */
#else
		t0 = ms_now();
		rec[4] = LwIP_DHCP(0, DHCP_START);
		rec[5] = ms_now() - t0;
		diag_mark(MK_DHCP, rec[4]);
#endif
		memcpy(&rec[6], LwIP_GetIP(&xnetif[0]), 4);
		memcpy(&rec[7], LwIP_GetGW(&xnetif[0]), 4);
		memcpy(&rec[8], LwIP_GetMASK(&xnetif[0]), 4);
		LwIP_GetDNS(&dns);
		memcpy(&rec[9], &dns, 4);
	}
	for (i = 0; i < 10; i++)
		flash_word(RES_NET + 4 * i, rec[i]);
	if (ret != RTW_SUCCESS || rec[4] != DHCP_ADDRESS_ASSIGNED)
		return;
#if TEST_HTTP
	diag_mark(MK_HTTP1, http_get("example.com", "/", RES_HTTP1, 15000));
	diag_mark(MK_HTTP2, http_get("ipv4.download.thinkbroadband.com", "/1MB.zip", RES_HTTP2, 60000));
#endif
}

#endif

static void scan_task(void *param)
{
	int waited = 0, ret, i;
	(void)param;

	diag_mark(MK_TASK, 0);
	while (init_stage != 3)
		vTaskDelay(100);
	while (!wifi_is_up(RTW_STA_INTERFACE) && waited < 30000) {
		vTaskDelay(100);
		waited += 100;
	}
	if (!wifi_is_up(RTW_STA_INTERFACE)) {
		diag_mark(MK_WIFI_TIMEOUT, waited);
		finished = 1;
		for (;;)
			vTaskDelay(1000);
	}
	diag_mark(MK_WIFI_UP, waited);
	vTaskDelay(1000);

	ret = wifi_scan_networks(scan_handler, NULL);
	diag_mark(MK_SCAN_CALL, (u32)ret);
	for (waited = 0; !scan_done && waited < 20000; waited += 100)
		vTaskDelay(100);
	diag_mark(scan_done ? MK_SCAN_DONE : MK_SCAN_TIMEOUT, ap_count);

	flash_word(RES_START, (u32)ap_count);
	for (i = 0; i < ap_count * (int)sizeof(struct ap_rec); i += 4)
		flash_word(RES_START + 4 + i, *(u32 *)((u8 *)aps + i));
	diag_mark(MK_WRITTEN, 4 + ap_count * sizeof(struct ap_rec));
	net_test();
	finished = 1;
	for (;;)
		vTaskDelay(1000);
}

#endif /* !(REARM_TEST || AP_PORTAL) */

void main(void)
{
	u32 *vectors = (u32 *)SCB->VTOR;
	int i;

	diag_mark(MK_MAIN, 0);
	if (((u32)vectors & 0xFFFC0000) == 0x10000000)   /* the vector table is in RAM (ROM NewVectorTable) */
		for (i = 3; i <= 6; i++)                 /* HardFault, MemManage, BusFault, UsageFault: record and restart */
			vectors[i] = (u32)fault_entry;
#if AP_PORTAL
	boot_log_start();
	boot_log_stage(0);
	{
		extern void ap_portal_start(void);
		ap_portal_start();
	}
	diag_mark(MK_TASK_CREATED, 0);
	vTaskStartScheduler();
	diag_mark(MK_SCHED_RETURNED, 0);
	restart();
#elif REARM_TEST
#if !REARM_COLD
	xTaskCreate(rearm_guard, "guard", 512, NULL, configMAX_PRIORITIES - 1, NULL);
#endif
	xTaskCreate(rearm_task, "rearm", 512, NULL, tskIDLE_PRIORITY + 1, NULL);
	diag_mark(MK_TASK_CREATED, 0);
	vTaskStartScheduler();
	diag_mark(MK_SCHED_RETURNED, 0);
	restart();
#else
	usb_record(0);
	xTaskCreate(watch_task, "watch", 512, NULL, configMAX_PRIORITIES - 1, NULL);
	usb_start();
#if WIFI_FROM_FLASH
	wifi_cfg_start();
#endif
	/* instead of wlan_network(): same priority as its init thread, with markers around each step */
	xTaskCreate(init_task, "init", 512 + 768, NULL, tskIDLE_PRIORITY + 3 + PRIORITIE_OFFSET, &init_handle);
	diag_mark(MK_WLAN_NETWORK, 0);
	xTaskCreate(scan_task, "scan", 2048, NULL, tskIDLE_PRIORITY + 1, &scan_handle);
	diag_mark(MK_TASK_CREATED, 0);
	vTaskStartScheduler();
	diag_mark(MK_SCHED_RETURNED, 0);
	restart();
#endif
}
