/* WiFi name and password in the flash, and the connection task (src/wifi_cfg.c). */
#ifndef WIFI_CFG_H
#define WIFI_CFG_H

enum {
	WIFI_CFG_NONE = 0,          /* no configuration in the flash */
	WIFI_CFG_SCAN = 1,          /* looking for the network */
	WIFI_CFG_NOT_FOUND = 2,     /* the network was not in the last scan (next scan in 1 s) */
	WIFI_CFG_CONNECTING = 3,
	WIFI_CFG_FAILED = 4,        /* wifi_connect() failed, wifi_cfg_error (next try in 5 s) */
	WIFI_CFG_CONNECTED = 5,
};

extern volatile int wifi_cfg_state;
extern volatile int wifi_cfg_error;

void wifi_cfg_start(void);
int wifi_cfg_ssid(u8 *ssid);
int wifi_cfg_set(const u8 *ssid, int ssid_len, const u8 *pass, int pass_len);
void wifi_cfg_forget(void);

#endif
