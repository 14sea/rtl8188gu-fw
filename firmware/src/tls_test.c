/*
 * RTL8188GU (Ameba-Z) SDK test: HTTPS client to a sector server (an HTTPS server of your own that gives
 * 512 byte sectors of a disk image; not in this repository: TLS 1.2, ECDHE-ECDSA-AES128-GCM, Let's Encrypt chain). Read-only requests:
 *   GET /info, then 16 times GET /blk/<lba>?n=8 (4096 bytes each) for the transfer rate.
 * The certificate chain is checked against ISRG Root X1/X2 (inc/ca_certs.h) and the host name; the token is
 * sent only if this check is good. There is no clock, so the dates of the certificates are not checked.
 * Result record "TLS1" at +0xB00 of the result sector, the start of the /info answer at +0xB40 (see main.c).
 */
#include "FreeRTOS.h"
#include "task.h"
#include "ameba_soc.h"
#include "platform_opts.h"
#include "polarssl/config.h"
#include "polarssl/net.h"
#include "polarssl/ssl.h"
#include "polarssl/x509_crt.h"
#include "polarssl/memory.h"
#include "clouddisk_secrets.h"
#include "ca_certs.h"

#define RES_TLS      0xB00
#define RES_TLS_BODY 0xB40
#define BLK_REQUESTS 16
#define BLK_SECTORS  8

extern void diag_flash_word(u32 offset, u32 w);
extern int rtw_get_random_bytes(void *dst, u32 size);

static size_t min_heap;
static unsigned char buf[BLK_SECTORS * 512 + 512];
static volatile u32 tls_stage;

static void *tls_malloc(size_t size)
{
	void *p = pvPortMalloc(size);
	size_t now = xPortGetFreeHeapSize();

	if (min_heap == 0 || now < min_heap)
		min_heap = now;
	return p;
}

static int tls_random(void *ctx, unsigned char *out, size_t len)
{
	(void)ctx;
	rtw_get_random_bytes(out, len);
	return 0;
}

static u32 ms_now(void)
{
	return (u32)xTaskGetTickCount() * (1000 / configTICK_RATE_HZ);
}

static u32 crc32_add(u32 crc, const unsigned char *p, int n)
{
	int k;

	crc = ~crc;
	while (n--) {
		crc ^= *p++;
		for (k = 0; k < 8; k++)
			crc = crc >> 1 ^ (0xEDB88320 & -(crc & 1));
	}
	return ~crc;
}

/*
 * One GET on the open connection. The answer (header and body) goes into buf.
 * Returns the number of body bytes (>= 0) and sets *status and *body, or a negative polarssl error code,
 * or -1 if the answer has no good header or does not fit.
 */
static int https_get(ssl_context *ssl, const char *path, int *status, unsigned char **body)
{
	static char req[256];
	int n, got = 0, hdr = -1, clen = -1, i;

	n = snprintf(req, sizeof(req), "GET %s HTTP/1.1\r\nHost: " CLOUDDISK_HOST "\r\nAuthorization: Bearer " CLOUDDISK_TOKEN
		     "\r\nUser-Agent: rtl8188gu-test\r\n\r\n", path);
	for (i = 0; i < n; i += got) {
		got = ssl_write(ssl, (unsigned char *)req + i, n - i);
		if (got == POLARSSL_ERR_NET_WANT_READ || got == POLARSSL_ERR_NET_WANT_WRITE) {
			got = 0;
			continue;
		}
		if (got <= 0)
			return got ? got : -1;
	}
	got = 0;
	*status = 0;
	for (;;) {
		if (got >= (int)sizeof(buf) - 1)
			return -1;
		n = ssl_read(ssl, buf + got, sizeof(buf) - 1 - got);
		if (n == POLARSSL_ERR_NET_WANT_READ || n == POLARSSL_ERR_NET_WANT_WRITE)
			continue;
		if (n <= 0)
			return n ? n : -1;
		got += n;
		buf[got] = 0;
		if (hdr < 0) {
			char *e = strstr((char *)buf, "\r\n\r\n"), *c;
			if (e == NULL)
				continue;
			hdr = (int)(e - (char *)buf) + 4;
			if (got < 12 || memcmp(buf, "HTTP/1.", 7))
				return -1;
			*status = atoi((char *)buf + 9);
			c = strstr((char *)buf, "Content-Length:");
			if (c == NULL || c > e)
				return -1;
			clen = atoi(c + 15);
		}
		if (got - hdr >= clen)
			break;
	}
	*body = buf + hdr;
	return clen;
}

void tls_test(void)
{
	static ssl_context ssl;
	static x509_crt ca;
	u32 rec[16], t0, crc = 0;
	unsigned char *body = buf;
	int fd = -1, ret, status = 0, i, n, have_ssl = 0;

	memset(rec, 0, sizeof(rec));
	rec[0] = 0x31534C54;    /* "TLS1" */
	rec[13] = 0;
	memory_set_own(tls_malloc, vPortFree);
	tls_stage = 1;
	t0 = ms_now();
	ret = net_connect(&fd, CLOUDDISK_HOST, 443);
	rec[1] = (u32)ret;
	rec[2] = ms_now() - t0;
	if (ret != 0)
		goto out;

	tls_stage = 2;
	x509_crt_init(&ca);
	ret = x509_crt_parse_der(&ca, ca_isrg_root_x1, sizeof(ca_isrg_root_x1));
	if (ret == 0)
		ret = x509_crt_parse_der(&ca, ca_isrg_root_x2, sizeof(ca_isrg_root_x2));
	if (ret == 0)
		ret = ssl_init(&ssl);
	if (ret != 0) {
		rec[3] = (u32)ret;
		rec[15] = tls_stage;
		goto out;
	}
	have_ssl = 1;
	ssl_set_endpoint(&ssl, SSL_IS_CLIENT);
	ssl_set_authmode(&ssl, SSL_VERIFY_OPTIONAL);    /* the result is checked below, before the token is sent */
	ssl_set_ca_chain(&ssl, &ca, NULL, CLOUDDISK_HOST);
	ssl_set_hostname(&ssl, CLOUDDISK_HOST);
	ssl_set_min_version(&ssl, SSL_MAJOR_VERSION_3, SSL_MINOR_VERSION_3);
	ssl_set_rng(&ssl, tls_random, NULL);
	ssl_set_bio(&ssl, net_recv, &fd, net_send, &fd);

	tls_stage = 3;
	t0 = ms_now();
	while ((ret = ssl_handshake(&ssl)) != 0)
		if (ret != POLARSSL_ERR_NET_WANT_READ && ret != POLARSSL_ERR_NET_WANT_WRITE)
			break;
	rec[3] = (u32)ret;
	rec[4] = ms_now() - t0;
	if (ret != 0)
		goto out;
	rec[5] = (u32)ssl_get_verify_result(&ssl);
	rec[6] = (u32)ssl.session->ciphersuite;
	if (rec[5] != 0)                /* not the server we know: do not send the token */
		goto out;

	tls_stage = 4;
	n = https_get(&ssl, "/info", &status, &body);
	rec[7] = (u32)status;
	rec[8] = (u32)n;
	if (n > 0)
		for (i = 0; i < 64 && i < n; i += 4)
			diag_flash_word(RES_TLS_BODY + i, *(u32 *)(body + i) | (n - i < 4 ? 0xFFFFFFFFu << 8 * (n - i) : 0));
	if (n < 0 || status != 200)
		goto out;

	tls_stage = 5;
	t0 = ms_now();
	for (i = 0; i < BLK_REQUESTS; i++) {
		static char path[32];
		snprintf(path, sizeof(path), "/blk/%d?n=%d", i * BLK_SECTORS, BLK_SECTORS);
		n = https_get(&ssl, path, &status, &body);
		if (n != BLK_SECTORS * 512 || status != 200) {
			rec[13] = n < 0 ? (u32)n : (u32)status;
			break;
		}
		crc = crc32_add(crc, body, n);
		rec[9]++;
		rec[10] += (u32)n;
	}
	rec[11] = ms_now() - t0;
	rec[14] = crc;
	tls_stage = 6;
	ssl_close_notify(&ssl);
out:
	rec[15] = tls_stage;
	if (fd >= 0)
		net_close(fd);
	if (have_ssl)
		ssl_free(&ssl);
	if (tls_stage >= 2)
		x509_crt_free(&ca);
	rec[12] = (u32)min_heap;
	for (i = 0; i < 16; i++)
		diag_flash_word(RES_TLS + 4 * i, rec[i]);
}

u32 tls_test_stage(void)
{
	return tls_stage;
}
