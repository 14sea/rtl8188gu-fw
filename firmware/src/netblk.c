/*
 * RTL8188GU (Ameba-Z) SDK firmware: blocks from the read-only sector server over HTTPS
 * (an HTTPS server of your own that gives blocks of a CD image, path CDIMAGE_PATH; not in this repository).
 *
 * One TLS 1.2 connection (polarssl, ECDHE-ECDSA-AES128-GCM) stays open; each read is one
 *   GET <path>/blk/<sector>?n=<count>     (512-byte sectors, NETBLK_MAX_SECTORS at most: the answer must fit in
 *                                          one TLS record buffer, SSL_MAX_CONTENT_LEN = 5120)
 * The certificate chain is checked against ISRG Root X1/X2 (inc/ca_certs.h) and the host name; the token is sent
 * only if this check is good. There is no clock, so the dates of the certificates are not checked.
 * If a request fails, the connection is closed and opened again one time (a handshake takes about 6.5 s).
 * All functions must be called from one task (stack: see usb_cd.c).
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
#include "netblk.h"

extern int rtw_get_random_bytes(void *dst, u32 size);

struct netblk_stat netblk_stat;

static ssl_context ssl;
static x509_crt ca;
static int fd = -1, is_open, have_ssl, have_ca;
static unsigned char buf[NETBLK_MAX_SECTORS * 512 + 600];

static void *nb_malloc(size_t size)
{
	void *p = pvPortMalloc(size);
	u32 now = (u32)xPortGetFreeHeapSize();

	if (netblk_stat.min_heap == 0 || now < netblk_stat.min_heap)
		netblk_stat.min_heap = now;
	return p;
}

static int nb_random(void *ctx, unsigned char *out, size_t len)
{
	(void)ctx;
	rtw_get_random_bytes(out, len);
	return 0;
}

static u32 ms_now(void)
{
	return (u32)xTaskGetTickCount() * (1000 / configTICK_RATE_HZ);
}

/* decimal number after optional spaces, -1 if there is none (the SDK's atoi does not skip the spaces) */
static int parse_uint(const char *p)
{
	int v = 0;

	while (*p == ' ')
		p++;
	if (*p < '0' || *p > '9')
		return -1;
	while (*p >= '0' && *p <= '9')
		v = v * 10 + (*p++ - '0');
	return v;
}

/*
 * One GET on the open connection. The answer (header and body) goes into buf.
 * Returns the number of body bytes (>= 0) and sets *status and *body; a negative polarssl error code;
 * or -1 if the answer has no good header or does not fit.
 */
static int https_get(const char *path, int *status, unsigned char **body)
{
	static char req[256];
	int n, got = 0, hdr = -1, clen = -1, i;

	n = snprintf(req, sizeof(req), "GET " CDIMAGE_PATH "%s HTTP/1.1\r\nHost: " CLOUDDISK_HOST "\r\nAuthorization: Bearer "
		     CDIMAGE_TOKEN "\r\n\r\n", path);
	for (i = 0; i < n; i += got) {
		got = ssl_write(&ssl, (unsigned char *)req + i, n - i);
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
		n = ssl_read(&ssl, buf + got, sizeof(buf) - 1 - got);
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
			*status = parse_uint((char *)buf + 8);
			c = strstr((char *)buf, "Content-Length:");
			if (c == NULL)
				c = strstr((char *)buf, "content-length:");
			if (c == NULL || c > e)
				return -1;
			clen = parse_uint(c + 15);
			if (clen < 0)
				return -1;
		}
		if (got - hdr >= clen)
			break;
	}
	*body = buf + hdr;
	return clen;
}

void netblk_close(void)
{
	if (is_open)
		ssl_close_notify(&ssl);
	if (fd >= 0)
		net_close(fd);
	if (have_ssl)
		ssl_free(&ssl);
	if (have_ca)
		x509_crt_free(&ca);
	fd = -1;
	is_open = have_ssl = have_ca = 0;
}

/* Connect, handshake, GET /info. Returns 0 and sets netblk_stat.sectors, or the step that failed (1..5). */
int netblk_open(void)
{
	unsigned char *body;
	char *p;
	int ret, status = 0, n;
	u32 t0 = ms_now();

	netblk_close();
	netblk_stat.opens++;
	memory_set_own(nb_malloc, vPortFree);
	ret = net_connect(&fd, CLOUDDISK_HOST, 443);
	netblk_stat.last_error = ret;
	if (ret != 0) {
		fd = -1;
		return 1;
	}
	x509_crt_init(&ca);
	have_ca = 1;
	ret = x509_crt_parse_der(&ca, ca_isrg_root_x1, sizeof(ca_isrg_root_x1));
	if (ret == 0)
		ret = x509_crt_parse_der(&ca, ca_isrg_root_x2, sizeof(ca_isrg_root_x2));
	if (ret == 0) {
		ret = ssl_init(&ssl);
		have_ssl = ret == 0;
	}
	netblk_stat.last_error = ret;
	if (ret != 0) {
		netblk_close();
		return 2;
	}
	ssl_set_endpoint(&ssl, SSL_IS_CLIENT);
	ssl_set_authmode(&ssl, SSL_VERIFY_OPTIONAL);    /* the result is checked below, before the token is sent */
	ssl_set_ca_chain(&ssl, &ca, NULL, CLOUDDISK_HOST);
	ssl_set_hostname(&ssl, CLOUDDISK_HOST);
	ssl_set_min_version(&ssl, SSL_MAJOR_VERSION_3, SSL_MINOR_VERSION_3);
	ssl_set_rng(&ssl, nb_random, NULL);
	ssl_set_bio(&ssl, net_recv, &fd, net_send, &fd);
	while ((ret = ssl_handshake(&ssl)) != 0)
		if (ret != POLARSSL_ERR_NET_WANT_READ && ret != POLARSSL_ERR_NET_WANT_WRITE)
			break;
	netblk_stat.last_error = ret;
	if (ret != 0) {
		netblk_close();
		return 3;
	}
	netblk_stat.verify = (u32)ssl_get_verify_result(&ssl);
	if (netblk_stat.verify != 0) {              /* not the server we know: do not send the token */
		netblk_close();
		return 4;
	}
	is_open = 1;
	n = https_get("/info", &status, &body);
	p = n > 0 && status == 200 ? strstr((char *)body, "\"sectors\":") : NULL;
	n = p ? parse_uint(p + 10) : -1;
	if (n <= 0) {
		netblk_stat.last_error = status;
		netblk_close();
		return 5;
	}
	netblk_stat.sectors = (u32)n;
	netblk_stat.open_ms = ms_now() - t0;
	return 0;
}

/* count sectors (NETBLK_MAX_SECTORS at most) from sector into dst. Returns 0, or -1 after one more try. */
int netblk_read(u32 sector, u32 count, u8 *dst)
{
	static char path[40];
	unsigned char *body;
	int attempt, n, status = 0;
	u32 t0 = ms_now();

	if (count == 0 || count > NETBLK_MAX_SECTORS)
		return -1;
	for (attempt = 0; attempt < 2; attempt++) {
		if (!is_open && netblk_open() != 0)
			continue;
		snprintf(path, sizeof(path), "/blk/%u?n=%u", (unsigned)sector, (unsigned)count);
		n = https_get(path, &status, &body);
		if (n == (int)(count * 512) && status == 200) {
			memcpy(dst, body, n);
			netblk_stat.reads++;
			netblk_stat.read_bytes += (u32)n;
			netblk_stat.read_ms += ms_now() - t0;
			return 0;
		}
		netblk_stat.errors++;
		netblk_stat.last_error = n < 0 ? n : status;
		netblk_close();
	}
	return -1;
}
