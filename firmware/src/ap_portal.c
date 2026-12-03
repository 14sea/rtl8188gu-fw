/*
 * RTL8188GU (Ameba-Z) SDK firmware: an open WiFi access point with a captive portal that gives one web page
 * (two small games, src/game_page.c made from game.html by ota2/mk_game_page.py). The dongle needs only power.
 *
 *   access point   AP_SSID, no password, channel AP_CHANNEL, address 192.168.4.1/24
 *   DHCP server    the SDK's dhcps.c: clients get 192.168.4.100 .. and this address as gateway and DNS server
 *   DNS            answers each A query with 192.168.4.1 (dhcps.c also starts a DNS responder that refuses all
 *                  queries: it is stopped here)
 *   HTTP, port 80  Host is not 192.168.4.1 (the connection checks of phones and computers) -> 302 to
 *                  http://192.168.4.1/ : the system then shows the page by itself ("sign in to the network")
 *                  GET /            the game page
 *                  GET /s           the high scores as JSON (score_store.c keeps them; this task writes
 *                                   new ones to the flash at most once each FLUSH_MS)
 *                  GET /s?g=G&n=NAME&v=SCORE   add a score (G 0 or 1, NAME 1-6 letters or digits), then the same
 *                  GET /x?k=KEY     select the vendor firmware for the next power-on (KEY: inc/portal_key.h);
 *                                   the way to get the dongle back as a WiFi adapter with no plug-in gesture
 *                  GET /d           diagnosis as text: start counters, free memory, and the start log of main.c
 *                                   (stages: 0 main, 1 network stack, 2 wifi on, 3 access point, 4 servers,
 *                                   5 good start reported, 6 first DNS query, 7 first HTTP request)
 * One connection at a time, each closed after the answer. Time limits for each connection: REQ_MS to receive the
 * request, ANSWER_MS to send the answer (non-blocking sends: a client that does not read cannot stop the server).
 * HTTP uses the netconn API, not sockets: a connection whose answer did not go out in time is aborted (RST). A
 * normal close keeps its unacknowledged data in the lwIP heap (MEM_SIZE, 5 KB) for minutes of retransmissions,
 * and then the next answers cannot get memory (2026-12-03 on the dongle: the next client waited 29.5 s).
 * Progress markers (diag_mark, result sector): MK_AP_* below. 10 s after the servers are up the program reports
 * a "good start" to the resident stub (arm_mark_good(), main.c).
 * This file does not write to the flash itself (score_store.c and main.c do).
 */
#include "FreeRTOS.h"
#include "task.h"
#include "main.h"
#include "wifi_conf.h"
#include "wifi_util.h"
#include "lwip_netconf.h"
#include "lwip/sockets.h"
#include "lwip/api.h"
#include "lwip/tcp.h"
#include "lwip/tcpip.h"
#include "dhcp/dhcps.h"
#include "portal_key.h"
#include <string.h>
#include <stdio.h>

#define AP_SSID     "Dongle-Arcade"
#define AP_CHANNEL  1
#define IP_A 192
#define IP_B 168
#define IP_C 4
#define IP_D 1
#define IP_TEXT     "192.168.4.1"

enum {
	MK_AP_WIFI_ON = 46, MK_AP_START = 47, MK_AP_NET = 48, MK_AP_DNS = 49, MK_AP_HTTP = 50,
	MK_AP_REDIRECT = 51, MK_AP_PAGE = 52, MK_AP_SCORE = 53, MK_AP_GOOD = 54,
};

extern struct netif xnetif[];
extern void diag_mark(u32 k, u32 v);
extern void arm_mark_good(void);
extern void dns_server_deinit(void);
extern u32 unary_count(const volatile u32 *w);
extern void boot_log_stage(u32 k);
extern void sele_select_vendor(void);
extern void score_load(void);
extern int score_add(int game, const char *name, u32 value);
extern void score_flush(void);
extern int score_json(char *p, int max);
extern const unsigned char game_page[];
extern const unsigned int game_page_len;

#define REQ_MS      5000        /* time to receive a request */
#define ANSWER_MS   15000       /* time to send an answer */
#define FLUSH_MS    30000       /* new high scores go to the flash at most this often */

static u32 seen;                /* bit k: marker k - MK_AP_DNS was written */
static u32 answer_end;          /* tick count at which the answer of this connection must be sent */
static int send_failed;         /* the answer of this connection did not go out: abort the connection */
static char req[1024];
static char out[700];

static void once(u32 k, u32 v)
{
	u32 bit = 1u << (k - MK_AP_DNS);

	if (!(seen & bit)) {
		seen |= bit;
		diag_mark(k, v);
	}
}

/* ---------------------------------------------------------------- DNS: every name is this dongle */

static void dns_task(void *param)
{
	static u8 pkt[300];
	struct sockaddr_in sa, from;
	socklen_t fl;
	int s, n, q;
	(void)param;

	s = lwip_socket(AF_INET, SOCK_DGRAM, 0);
	memset(&sa, 0, sizeof(sa));
	sa.sin_family = AF_INET;
	sa.sin_port = htons(53);
	sa.sin_addr.s_addr = htonl(INADDR_ANY);
	if (s < 0 || lwip_bind(s, (struct sockaddr *)&sa, sizeof(sa)) < 0) {
		diag_mark(MK_AP_DNS, 0xFFFFFF);
		vTaskDelete(NULL);
	}
	for (;;) {
		fl = sizeof(from);
		n = lwip_recvfrom(s, pkt, sizeof(pkt) - 16, 0, (struct sockaddr *)&from, &fl);
		if (n < 17 || (pkt[2] & 0x80) || pkt[4] != 0 || pkt[5] != 1)   /* a query with one question */
			continue;
		for (q = 12; q < n && pkt[q]; q += pkt[q] + 1)                  /* the labels of the name */
			if (pkt[q] & 0xC0)
				break;
		if (q + 5 > n || pkt[q])
			continue;
		q += 5;                             /* after the 0 label, type and class */
		pkt[2] = 0x84 | (pkt[2] & 1);       /* answer, authoritative, recursion desired as asked */
		pkt[3] = 0x80;                      /* recursion available, no error */
		pkt[6] = 0;
		pkt[7] = 0;
		pkt[8] = pkt[9] = pkt[10] = pkt[11] = 0;
		n = q;
		if (pkt[q - 4] == 0 && pkt[q - 3] == 1 && pkt[q - 2] == 0 && pkt[q - 1] == 1) {    /* type A, class IN */
			static const u8 ans[16] = {0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 10, 0, 4, IP_A, IP_B, IP_C, IP_D};
			pkt[7] = 1;
			memcpy(pkt + q, ans, sizeof(ans));
			n = q + sizeof(ans);
		}
		lwip_sendto(s, pkt, n, 0, (struct sockaddr *)&from, fl);
		if (!(seen & 1))
			boot_log_stage(6);
		once(MK_AP_DNS, 1);
	}
}

/* ---------------------------------------------------------------- HTTP */

/* ticks to the time t (0 if it is past); the tick is 1 ms */
static int ms_to(u32 t)
{
	int d = (int)(t - xTaskGetTickCount());

	return d > 0 ? d : 0;
}

/*
 * Send all, but stop at answer_end: non-blocking sends, and a wait when the send buffer is full.
 * With MSG_DONTWAIT, lwIP 1.4.1 gives EWOULDBLOCK when the send buffer has no space, and ENOMEM when tcp_write()
 * has no free segment or pbuf (a blocking send waits in that case). Both are temporary: wait and send again.
 * (2026-12-03 on the dongle: with ENOMEM as an error, the page stopped after 4380 of 9537 bytes.)
 */
static int send_all(struct netconn *s, const char *p, int len)
{
	size_t w;
	err_t e;

	while (len > 0) {
		w = 0;
		e = netconn_write_partly(s, p, len > 1460 ? 1460 : len, NETCONN_COPY | NETCONN_DONTBLOCK, &w);
		if (e == ERR_OK && w > 0) {
			p += w;
			len -= w;
			continue;
		}
		if ((e != ERR_OK && e != ERR_WOULDBLOCK && e != ERR_MEM) || ms_to(answer_end) == 0) {
			send_failed = 1;        /* an error of the connection, or the time is over */
			return -1;
		}
		vTaskDelay(20);
	}
	return 0;
}

static void reply(struct netconn *s, const char *status, const char *type, const char *extra, const char *body, int len)
{
	int n = snprintf(out, sizeof(out),
			 "HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n%sCache-Control: no-store\r\n"
			 "Connection: close\r\n\r\n", status, type, len, extra);

	if (send_all(s, out, n) == 0 && len)
		send_all(s, body, len);
}

/* the value of "key=" in a query string, at most max - 1 characters; only letters and digits are kept */
static void query(const char *q, const char *key, char *val, int max)
{
	int k = strlen(key), n = 0;

	val[0] = 0;
	while (q && *q && *q != ' ') {
		if (!strncmp(q, key, k) && q[k] == '=') {
			for (q += k + 1; *q && *q != '&' && *q != ' ' && n < max - 1; q++)
				if ((*q >= '0' && *q <= '9') || (*q >= 'A' && *q <= 'Z') || (*q >= 'a' && *q <= 'z'))
					val[n++] = *q;
			val[n] = 0;
			return;
		}
		while (*q && *q != '&' && *q != ' ')
			q++;
		if (*q == '&')
			q++;
	}
}

static void add_score(const char *q)
{
	char g[2], name[7], v[8];
	u32 value = 0;
	int i;

	query(q, "g", g, sizeof(g));
	query(q, "n", name, sizeof(name));
	query(q, "v", v, sizeof(v));
	if ((g[0] != '0' && g[0] != '1') || !name[0] || !v[0])
		return;
	for (i = 0; v[i]; i++) {
		if (v[i] < '0' || v[i] > '9')
			return;
		value = value * 10 + (u32)(v[i] - '0');
	}
	if (score_add(g[0] - '0', name, value))
		once(MK_AP_SCORE, value);
}

static void serve(struct netconn *s)
{
	static char body[400];
	struct netbuf *nb;
	char *path, *host, *e;
	int n = 0, r, ms;
	u32 req_end = xTaskGetTickCount() + REQ_MS;

	answer_end = req_end + ANSWER_MS;
	while (n < (int)sizeof(req) - 1) {
		ms = ms_to(req_end);    /* the time for the full request, not for each part */
		if (ms == 0)
			break;
		netconn_set_recvtimeout(s, ms);
		if (netconn_recv(s, &nb) != ERR_OK)
			break;          /* time over, or the connection is closed */
		r = netbuf_copy_partial(nb, req + n, sizeof(req) - 1 - n, 0);
		netbuf_delete(nb);
		if (r <= 0)
			break;
		n += r;
		req[n] = 0;
		if (strstr(req, "\r\n\r\n"))
			break;
	}
	req[n] = 0;
	if (n < 5 || (strncmp(req, "GET ", 4) && strncmp(req, "HEAD ", 5) && strncmp(req, "POST ", 5)))
		return;
	answer_end = xTaskGetTickCount() + ANSWER_MS;
	if (!(seen & 2))
		boot_log_stage(7);
	once(MK_AP_HTTP, 1);
	path = strchr(req, ' ') + 1;
	host = strstr(req, "\nHost:");
	if (!host)
		host = strstr(req, "\nhost:");
	if (host) {
		host += 6;
		while (*host == ' ')
			host++;
	}
	if (!host || strncmp(host, IP_TEXT, sizeof(IP_TEXT) - 1)) {
		/* a connection check of the client's system, or any other site: send the browser to the page */
		static const char moved[] = "<a href=\"http://" IP_TEXT "/\">games</a>";
		reply(s, "302 Found", "text/html", "Location: http://" IP_TEXT "/\r\n", moved, sizeof(moved) - 1);
		once(MK_AP_REDIRECT, 1);
		return;
	}
	if (!strncmp(path, "/s", 2) && (path[2] == ' ' || path[2] == '?')) {
		if (path[2] == '?')
			add_score(path + 3);
		r = score_json(body, sizeof(body));
		reply(s, "200 OK", "application/json", "", body, r);
		return;
	}
	if (!strncmp(path, "/x?", 3)) {
		char k[12];

		query(path + 3, "k", k, sizeof(k));
		if (strcmp(k, PORTAL_KEY)) {
			reply(s, "403 Forbidden", "text/plain", "", "wrong key", 9);
		} else {
			static const char done[] = "OK: the vendor firmware starts at the next power-on";
			sele_select_vendor();
			reply(s, "200 OK", "text/plain", "", done, sizeof(done) - 1);
		}
		return;
	}
	if (!strncmp(path, "/d ", 3)) {
		static char d[900];
		const volatile u32 *a = (const volatile u32 *)0x08003000;
		const volatile u32 *b = (const volatile u32 *)(0x08006000 + 0x400);
		int i, k, first, used = 0;

		while (used < 96 && b[4 * used] != 0xFFFFFFFF)
			used++;
		r = snprintf(d, sizeof(d), "starts counted A=%u, good starts S=%u, select word %08x\n"
			     "free memory %u bytes, up %u s\nstart log: %d of 96 records used; last ones (A at start: stages 0-7, 1 = reached)\n",
			     (unsigned int)unary_count(a), (unsigned int)unary_count(a + 512),
			     (unsigned int)*(const volatile u32 *)0x08005004, (unsigned int)xPortGetFreeHeapSize(),
			     (unsigned int)(xTaskGetTickCount() / 1000), used);
		first = used > 16 ? used - 16 : 0;
		for (i = first; i < used && r < (int)sizeof(d) - 24; i++) {
			r += snprintf(d + r, sizeof(d) - r, "%u: ", (unsigned int)b[4 * i + 1]);
			for (k = 0; k < 8; k++)
				d[r++] = (b[4 * i + 2] >> k & 1) ? '0' : '1';
			d[r++] = '\n';
		}
		reply(s, "200 OK", "text/plain", "", d, r);
		return;
	}
	e = strchr(path, ' ');
	if (path[0] == '/' && (path[1] == ' ' || path[1] == '?' || (e && e - path == 11 && !strncmp(path, "/index.html", 11)))) {
		reply(s, "200 OK", "text/html; charset=utf-8", "", (const char *)game_page, (int)game_page_len);
		once(MK_AP_PAGE, game_page_len);
		return;
	}
	reply(s, "404 Not Found", "text/plain", "", "not found", 9);
}

/* runs in the tcpip thread: send RST and free the pcb with its unacknowledged data */
static void abort_conn(void *arg)
{
	struct netconn *c = arg;

	if (c->pcb.tcp)                 /* NULL if lwIP removed the pcb already (err_tcp) */
		tcp_abort(c->pcb.tcp);
}

static void http_task(void *param)
{
	struct netconn *l, *c;
	u32 last_flush;
	(void)param;

	l = netconn_new(NETCONN_TCP);
	if (!l || netconn_bind(l, IP_ADDR_ANY, 80) != ERR_OK || netconn_listen_with_backlog(l, 4) != ERR_OK) {
		diag_mark(MK_AP_HTTP, 0xFFFFFF);
		vTaskDelete(NULL);
	}
	/* accept returns each second also with no client: then this task writes new high scores (the scores
	 * are changed only in this task, so there is no lock) */
	netconn_set_recvtimeout(l, 1000);
	last_flush = xTaskGetTickCount();
	for (;;) {
		c = NULL;
		if (netconn_accept(l, &c) == ERR_OK && c) {
			send_failed = 0;
			serve(c);
			/* the tcpip thread does the messages in order: the abort comes before the delete */
			if (send_failed)
				tcpip_callback(abort_conn, c);
			netconn_delete(c);
		} else {
			vTaskDelay(10);         /* if accept fails at once (no free netconn), not a busy loop */
		}
		if ((u32)(xTaskGetTickCount() - last_flush) >= FLUSH_MS) {
			score_flush();
			last_flush = xTaskGetTickCount();
		}
	}
}

/* ---------------------------------------------------------------- start */

static void portal_task(void *param)
{
	struct ip_addr ip, mask, gw;
	int ret;
	(void)param;

	score_load();
	LwIP_Init();
	boot_log_stage(1);
	ret = wifi_on(RTW_MODE_AP);
	diag_mark(MK_AP_WIFI_ON, (u32)ret);
	if (ret >= 0)
		boot_log_stage(2);
	ret = wifi_start_ap(AP_SSID, RTW_SECURITY_OPEN, NULL, sizeof(AP_SSID) - 1, 0, AP_CHANNEL);
	diag_mark(MK_AP_START, (u32)ret);
	if (ret < 0)
		vTaskDelete(NULL);
	boot_log_stage(3);
	vTaskDelay(1000);
	dhcps_deinit();
	IP4_ADDR(&ip, IP_A, IP_B, IP_C, IP_D);
	IP4_ADDR(&mask, 255, 255, 255, 0);
	IP4_ADDR(&gw, IP_A, IP_B, IP_C, IP_D);
	netif_set_addr(&xnetif[0], &ip, &mask, &gw);
	dhcps_init(&xnetif[0]);
	dns_server_deinit();            /* dhcps.c's responder refuses every query: ours takes port 53 */
	diag_mark(MK_AP_NET, 1);
	xTaskCreate(dns_task, "dns", 768, NULL, tskIDLE_PRIORITY + 2, NULL);
	xTaskCreate(http_task, "http", 1536, NULL, tskIDLE_PRIORITY + 2, NULL);
	boot_log_stage(4);
	vTaskDelay(10000);
	/* the access point and the servers are up for 10 s: this start is a good one */
	arm_mark_good();
	boot_log_stage(5);
	diag_mark(MK_AP_GOOD, xPortGetFreeHeapSize());
	vTaskDelete(NULL);
}

void ap_portal_start(void)
{
	xTaskCreate(portal_task, "portal", 1536, NULL, tskIDLE_PRIORITY + 3 + PRIORITIE_OFFSET, NULL);
}
