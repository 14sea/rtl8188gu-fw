/*
 * RTL8188GU (Ameba-Z) SDK firmware: the WiFi name and password in the flash, and the task that keeps the
 * connection.
 *
 * Configuration sector: flash 0x7000 (4 KB, not used by the boot loader, the vendor firmware and the tests):
 *   +0 "WCF1"  +4 SSID length  +5 password length  +8 SSID (32 bytes)  +40 password (64 bytes)  +104 CRC32 of +0..+103
 * The password is in the flash as plain text. Only this file erases flash: one sector, with constant arguments
 * (FLASH_EraseXIP(EraseSector, CFG_SECTOR)); the other sectors below 0x8000 hold the boot loader (0x0000-0x1FFF)
 * and its system data (0x5000).
 *
 * The connection task: scan for the configured network (to learn its security type), connect, then look at the
 * connection every 2 s and connect again if it is lost or if the configuration changed.
 */
#include "FreeRTOS.h"
#include "task.h"
#include "ameba_soc.h"
#include "wifi_conf.h"
#include "rtl8711b_flash.h"
#include "wifi_cfg.h"

#define CFG_SECTOR   0x7000
#define CFG_XIP      (0x08000000 + CFG_SECTOR)
#define CFG_MAGIC    0x31464357     /* "WCF1" */

struct cfg {
	u32 magic;
	u8 ssid_len;
	u8 pass_len;
	u8 rsvd[2];
	u8 ssid[32];
	u8 pass[64];
	u32 crc;
};

volatile int wifi_cfg_state;        /* WIFI_CFG_xxx */
volatile int wifi_cfg_error;        /* result of the last wifi_connect() that failed */
static volatile int changed;
static volatile int found;
static volatile u32 found_security;
static volatile int scan_end;
static struct cfg now;              /* the configuration that the task uses */

extern int diag_test_finished(void);

static u32 crc32(const u8 *p, int n)
{
	u32 crc = 0xFFFFFFFF;
	int k;

	while (n--) {
		crc ^= *p++;
		for (k = 0; k < 8; k++)
			crc = crc >> 1 ^ (0xEDB88320 & -(crc & 1));
	}
	return ~crc;
}

static int valid(const struct cfg *c)
{
	return c->magic == CFG_MAGIC && c->ssid_len >= 1 && c->ssid_len <= 32 && c->pass_len <= 64 &&
	       c->crc == crc32((const u8 *)c, offsetof(struct cfg, crc));
}

/* The SSID of the configuration in the flash into ssid (32 bytes). Returns its length, 0 if there is none. */
int wifi_cfg_ssid(u8 *ssid)
{
	const struct cfg *c = (const struct cfg *)CFG_XIP;

	if (!valid(c))
		return 0;
	memcpy(ssid, c->ssid, c->ssid_len);
	return c->ssid_len;
}

/* noinline: one erase call in the build (firmware/audit.sh examines its arguments) */
static __attribute__((noinline)) void erase_sector(void)
{
	FLASH_EraseXIP(EraseSector, CFG_SECTOR);
}

/* Remove the configuration. */
void wifi_cfg_forget(void)
{
	erase_sector();
	changed = 1;
}

/* Store a configuration (pass_len 0: open network). Returns 0, or -1 for bad lengths, -2 if the flash does not agree. */
int wifi_cfg_set(const u8 *ssid, int ssid_len, const u8 *pass, int pass_len)
{
	static struct cfg c;
	u32 i;

	if (ssid_len < 1 || ssid_len > 32 || pass_len < 0 || pass_len > 64 || (pass_len > 0 && pass_len < 8))
		return -1;
	memset(&c, 0, sizeof(c));
	c.magic = CFG_MAGIC;
	c.ssid_len = (u8)ssid_len;
	c.pass_len = (u8)pass_len;
	memcpy(c.ssid, ssid, ssid_len);
	memcpy(c.pass, pass, pass_len);
	c.crc = crc32((const u8 *)&c, offsetof(struct cfg, crc));
	erase_sector();
	for (i = 0; i < sizeof(c); i += 4)
		FLASH_TxData12BXIP(CFG_SECTOR + i, 4, (u8 *)&c + i);
	if (memcmp((const void *)CFG_XIP, &c, sizeof(c)))
		return -2;
	changed = 1;
	return 0;
}

static rtw_result_t scan_handler(rtw_scan_handler_result_t *r)
{
	if (r->scan_complete == RTW_TRUE) {
		scan_end = 1;
	} else if (!found && r->ap_details.SSID.len == now.ssid_len && !memcmp(r->ap_details.SSID.val, now.ssid, now.ssid_len)) {
		found_security = (u32)r->ap_details.security;
		found = 1;
	}
	return RTW_SUCCESS;
}

static void wait_ms(int ms)
{
	for (; ms > 0 && !changed; ms -= 100)
		vTaskDelay(100);
}

static void cfg_task(void *param)
{
	int ret, i;

	(void)param;
	while (!wifi_is_up(RTW_STA_INTERFACE) || !diag_test_finished())    /* also: the scan of the test program is done */
		vTaskDelay(100);
	for (;;) {
		changed = 0;
		wifi_disconnect();
		if (!valid((const struct cfg *)CFG_XIP)) {
			wifi_cfg_state = WIFI_CFG_NONE;
			wait_ms(0x7FFFFFFF);
			continue;
		}
		memcpy(&now, (const void *)CFG_XIP, sizeof(now));
		while (!changed) {
			wifi_cfg_state = WIFI_CFG_SCAN;
			found = scan_end = 0;
			if (wifi_scan_networks(scan_handler, NULL) == RTW_SUCCESS)
				for (i = 0; i < 200 && !scan_end; i++)
					vTaskDelay(100);
			if (!found) {               /* one scan can miss a network: scan again soon */
				wifi_cfg_state = WIFI_CFG_NOT_FOUND;
				wait_ms(1000);
				continue;
			}
			wifi_cfg_state = WIFI_CFG_CONNECTING;
			ret = wifi_connect((char *)now.ssid, (rtw_security_t)found_security, (char *)now.pass,
					   now.ssid_len, now.pass_len, -1, NULL);
			if (ret != RTW_SUCCESS) {
				wifi_cfg_error = ret;
				wifi_cfg_state = WIFI_CFG_FAILED;
				wait_ms(5000);
				continue;
			}
			wifi_cfg_state = WIFI_CFG_CONNECTED;
			while (!changed && wifi_is_connected_to_ap() == RTW_SUCCESS)
				wait_ms(2000);
		}
	}
}

void wifi_cfg_start(void)
{
	xTaskCreate(cfg_task, "wifi_cfg", 1024, NULL, tskIDLE_PRIORITY + 1, NULL);
}
