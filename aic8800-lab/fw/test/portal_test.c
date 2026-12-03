/*
 * Test of src/portal.c on the computer: the real lwIP and the real portal code, a client on the same lwIP stack
 * (loopback to 192.168.4.1). It checks what the phone gets: the game page byte for byte (sent in many TCP
 * segments with the firmware's small send buffer), the redirect of connection checks, the high scores, the
 * status page, the DNS answer, a request in two parts, more clients at a time than the portal has slots, and
 * many requests one after the other (no lost slots).
 *   make -C aic8800-lab/fw test
 * It does not test the radio, the ROM or the TX path (netif_aic.c): only a device test can do that.
 */
#include "aic_rom.h"
#include "lwip/init.h"
#include "lwip/netif.h"
#include "lwip/etharp.h"
#include "lwip/tcp.h"
#include "lwip/udp.h"
#include "lwip/timeouts.h"
#include "netif/ethernet.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

uint32_t host_status_mem[64];
extern const unsigned char game_page[];
extern const unsigned int game_page_len;
void portal_start(void);

static u32_t now_ms;
u32_t sys_now(void) { return now_ms; }

static struct netif nif;
static int failures;

#define CHECK(c, ...) do { if (!(c)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static err_t drop_output(struct netif *n, struct pbuf *p) { (void)n; (void)p; return ERR_OK; }

static err_t nif_init(struct netif *n)
{
    n->name[0] = 't'; n->name[1] = 's';
    n->output = etharp_output;
    n->linkoutput = drop_output;
    n->mtu = 1500;
    n->hwaddr_len = 6;
    memset(n->hwaddr, 0x22, 6);
    n->flags = NETIF_FLAG_BROADCAST | NETIF_FLAG_ETHARP | NETIF_FLAG_LINK_UP;
    return ERR_OK;
}

static void run(int ms)
{
    for (int i = 0; i < ms; i++) {
        netif_poll(&nif);
        now_ms++;
        sys_check_timeouts();
    }
}

/* ---------------------------------------------------------------- HTTP client */

struct client {
    struct tcp_pcb *pcb;
    const char *req;
    int split;                  /* send the request in two parts, this many bytes first */
    char resp[16384];
    int n, done, reset, connected;
};

static err_t c_recv(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err)
{
    struct client *c = arg;
    (void)err;
    if (!p) {
        c->done = 1;
        tcp_close(pcb);
        c->pcb = NULL;
        return ERR_OK;
    }
    if (c->n + p->tot_len < (int)sizeof(c->resp)) {
        pbuf_copy_partial(p, c->resp + c->n, p->tot_len, 0);
        c->n += p->tot_len;
    }
    tcp_recved(pcb, p->tot_len);
    pbuf_free(p);
    return ERR_OK;
}

static void c_err(void *arg, err_t err)
{
    struct client *c = arg;
    (void)err;
    c->reset = 1;
    c->done = 1;
    c->pcb = NULL;
}

static err_t c_connected(void *arg, struct tcp_pcb *pcb, err_t err)
{
    struct client *c = arg;
    int len = (int)strlen(c->req);
    (void)err;
    c->connected = 1;
    tcp_write(pcb, c->req, (u16_t)(c->split ? c->split : len), TCP_WRITE_FLAG_COPY);
    tcp_output(pcb);
    return ERR_OK;
}

static void c_start(struct client *c, const char *req, int split)
{
    ip4_addr_t a;
    memset(c, 0, sizeof(*c));
    c->req = req;
    c->split = split;
    IP4_ADDR(&a, 192, 168, 4, 1);
    c->pcb = tcp_new();
    tcp_arg(c->pcb, c);
    tcp_recv(c->pcb, c_recv);
    tcp_err(c->pcb, c_err);
    tcp_connect(c->pcb, &a, 80, c_connected);
}

static void c_rest(struct client *c)
{
    if (c->pcb && c->split) {
        tcp_write(c->pcb, c->req + c->split, (u16_t)(strlen(c->req) - c->split), TCP_WRITE_FLAG_COPY);
        tcp_output(c->pcb);
    }
}

/* one request; the answer in resp, its body at *body */
static int get(struct client *c, const char *req, char **body)
{
    c_start(c, req, 0);
    for (int i = 0; i < 5000 && !c->done; i++)
        run(1);
    c->resp[c->n] = 0;
    char *e = strstr(c->resp, "\r\n\r\n");
    *body = e ? e + 4 : c->resp + c->n;
    return c->done && !c->reset;
}

static int content_length(const char *resp)
{
    const char *h = strstr(resp, "Content-Length: ");
    return h ? atoi(h + 16) : -1;
}

/* ---------------------------------------------------------------- DNS client */

static uint8_t dns_ans[512];
static int dns_n;

static void d_recv(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port)
{
    (void)arg; (void)pcb; (void)addr; (void)port;
    dns_n = pbuf_copy_partial(p, dns_ans, sizeof(dns_ans), 0);
    pbuf_free(p);
}

static void test_dns(void)
{
    /* id 0x1234, recursion desired, one question: connectivitycheck.gstatic.com A IN */
    static const uint8_t q[] = {
        0x12, 0x34, 0x01, 0x00, 0, 1, 0, 0, 0, 0, 0, 0,
        17, 'c','o','n','n','e','c','t','i','v','i','t','y','c','h','e','c','k',
        7, 'g','s','t','a','t','i','c', 3, 'c','o','m', 0, 0, 1, 0, 1,
    };
    ip4_addr_t a;
    struct udp_pcb *u = udp_new();
    struct pbuf *p = pbuf_alloc(PBUF_TRANSPORT, sizeof(q), PBUF_RAM);

    IP4_ADDR(&a, 192, 168, 4, 1);
    udp_bind(u, IP_ADDR_ANY, 5353);
    udp_recv(u, d_recv, NULL);
    pbuf_take(p, q, sizeof(q));
    udp_sendto(u, p, &a, 53);
    pbuf_free(p);
    run(20);
    CHECK(dns_n == (int)sizeof(q) + 16, "DNS answer length %d", dns_n);
    CHECK(dns_ans[0] == 0x12 && dns_ans[1] == 0x34 && (dns_ans[2] & 0x80) && dns_ans[7] == 1, "DNS header");
    CHECK(!memcmp(dns_ans + dns_n - 4, "\xC0\xA8\x04\x01", 4), "DNS address is not 192.168.4.1");
    udp_remove(u);
}

/* ---------------------------------------------------------------- tests */

int main(void)
{
    static struct client c, many[6];
    ip4_addr_t ip, mask, gw;
    char *body;
    int i, ok;

    lwip_init();
    IP4_ADDR(&ip, 192, 168, 4, 1);
    IP4_ADDR(&mask, 255, 255, 255, 0);
    IP4_ADDR(&gw, 192, 168, 4, 1);
    netif_add(&nif, &ip, &mask, &gw, NULL, nif_init, ethernet_input);
    netif_set_default(&nif);
    netif_set_up(&nif);
    portal_start();

    /* 1. the game page, byte for byte */
    ok = get(&c, "GET / HTTP/1.1\r\nHost: 192.168.4.1\r\nUser-Agent: test\r\n\r\n", &body);
    CHECK(ok, "page: no complete answer");
    CHECK(!strncmp(c.resp, "HTTP/1.1 200 OK\r\n", 17), "page status");
    CHECK(content_length(c.resp) == (int)game_page_len, "page length %d, want %u", content_length(c.resp), game_page_len);
    CHECK(c.resp + c.n - body == (int)game_page_len && !memcmp(body, game_page, game_page_len), "page body differs");
    printf("page: %d bytes of body, status counter page=%u\n", (int)(c.resp + c.n - body), FW_STATUS->page);

    /* 2. a connection check of a phone -> redirect */
    ok = get(&c, "GET /generate_204 HTTP/1.1\r\nHost: connectivitycheck.gstatic.com\r\n\r\n", &body);
    CHECK(ok && !strncmp(c.resp, "HTTP/1.1 302 Found\r\n", 20), "redirect status");
    CHECK(strstr(c.resp, "\r\nLocation: http://192.168.4.1/\r\n") != NULL, "redirect location");
    ok = get(&c, "GET /hotspot-detect.html HTTP/1.0\r\n\r\n", &body);
    CHECK(ok && !strncmp(c.resp, "HTTP/1.1 302", 12), "no Host header -> redirect");

    /* 3. high scores */
    ok = get(&c, "GET /s HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(ok && !strcmp(body, "[[],[]]"), "empty scores: %s", body);
    get(&c, "GET /s?g=0&n=AB&v=120 HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    get(&c, "GET /s?g=0&n=CD&v=300 HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    get(&c, "GET /s?g=1&n=E%3Cb%3EF&v=7 HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(!strcmp(body, "[[[\"CD\",300],[\"AB\",120]],[[\"E3Cb3EF\",7]]]") ||
          !strcmp(body, "[[[\"CD\",300],[\"AB\",120]],[[\"E3Cb3E\",7]]]"), "scores: %s", body);
    for (i = 0; i < 8; i++) {
        char r[128];
        snprintf(r, sizeof(r), "GET /s?g=0&n=P%d&v=%d HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", i, 10 + i);
        get(&c, r, &body);
    }
    CHECK(!strncmp(body, "[[[\"CD\",300],[\"AB\",120],[\"P7\",17],[\"P6\",16],[\"P5\",15]],", 53), "top 5: %s", body);
    get(&c, "GET /s?g=2&n=X&v=1 HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    get(&c, "GET /s?g=0&n=&v=999 HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    get(&c, "GET /s?g=0&n=Q&v=9x9 HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(!strncmp(body, "[[[\"CD\",300],", 13), "bad scores were taken: %s", body);

    /* 4. status page and 404 */
    ok = get(&c, "GET /d HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(ok && strstr(body, "magic 0x") && strstr(body, "\npage 1\n"), "status page: %.80s", body);
    ok = get(&c, "GET /nothing HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(ok && !strncmp(c.resp, "HTTP/1.1 404", 12), "404");

    /* 5. a request in two parts */
    c_start(&c, "GET / HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", 10);
    run(50);
    c_rest(&c);
    for (i = 0; i < 5000 && !c.done; i++)
        run(1);
    CHECK(c.done && !c.reset && c.n > (int)game_page_len, "split request: %d bytes", c.n);

    /* 6. four clients that connect and send nothing fill the four slots: a fifth client gets a reset.
          After the idle time (10 s) the portal closes the four, and a new client gets the page. */
    for (i = 0; i < 4; i++)
        c_start(&many[i], "", 0);
    run(200);
    for (i = 0; i < 4; i++)
        CHECK(many[i].connected && !many[i].done, "idle client %d", i);
    ok = get(&many[4], "GET / HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(many[4].reset, "fifth client was not refused (done=%d n=%d: %.40s)", many[4].done, many[4].n, many[4].resp);
    run(12000);
    for (i = 0; i < 4; i++)
        CHECK(many[i].done, "idle client %d was not closed", i);
    ok = get(&c, "GET / HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
    CHECK(ok && c.resp + c.n - body == (int)game_page_len, "page after the idle clients");

    /* 7. six clients at a time, each with a request: all get the page */
    for (i = 0; i < 6; i++)
        c_start(&many[i], "GET / HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", 0);
    for (i = 0; i < 8000; i++)
        run(1);
    int full = 0;
    for (i = 0; i < 6; i++)
        if (many[i].done && !many[i].reset && many[i].n > (int)game_page_len) full++;
    printf("six clients at a time: %d got the page\n", full);
    CHECK(full >= 4, "concurrent: full=%d", full);

    /* 8. many requests one after the other: no slot is lost */
    for (i = 0; i < 40; i++) {
        ok = get(&c, i & 1 ? "GET / HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n" : "GET /s HTTP/1.1\r\nHost: 192.168.4.1\r\n\r\n", &body);
        if (!ok) break;
    }
    CHECK(i == 40, "request %d of 40 failed", i);

    /* 9. DNS */
    test_dns();

    printf("counters: http=%u page=%u dns=%u scores=%u\n", FW_STATUS->http, FW_STATUS->page, FW_STATUS->dns, FW_STATUS->scores);
    printf(failures ? "portal_test: %d FAILED\n" : "portal_test: all passed\n", failures);
    return failures != 0;
}
