/*
 * AIC8800DC firmware: the game portal (the same page as the RTL8188GU access point, firmware/src/game.html).
 * lwIP raw API (NO_SYS): all calls come from the ROM kernel's event loop (timer hook and RX hook in main.c).
 *
 *   DNS, UDP port 53   answers each A query with 192.168.4.1. The DHCP server (netif_aic.c) gives this
 *                      address as DNS server, so the connection check of a phone comes to the HTTP server.
 *   HTTP, port 80      Host is not 192.168.4.1 -> 302 to http://192.168.4.1/ (the phone then shows the page
 *                      by itself: "sign in to the network")
 *                      GET /            the game page (src/game_page.c, made by host/ota2/mk_game_page.py)
 *                      GET /s           the high scores as JSON: [[["NAME",score],...],[...]]
 *                      GET /s?g=G&n=NAME&v=SCORE   add a score (G 0 or 1, NAME 1-6 letters or digits)
 *                      GET /d           the FW_STATUS counters as text (for the test without USB)
 * The scores are in RAM only: this firmware does not write to the flash. They are lost at power off.
 */
#include "aic_rom.h"
#include "lwip/tcp.h"
#include "lwip/udp.h"
#include <string.h>

#define IP_TEXT     "192.168.4.1"
#define REQ_MAX     768
#define OUT_MAX     1024        /* header (at most HDR_ROOM) and a short body after it */
#define HDR_ROOM    256
#define CONN_MAX    4
#define IDLE_POLLS  20          /* tcp_poll every 0.5 s: close a connection after 10 s with no progress */

extern const unsigned char game_page[];
extern const unsigned int game_page_len;

/* ---------------------------------------------------------------- high scores (RAM) */

#define SCORE_GAMES 2
#define SCORE_TOP   5

struct score {
    char name[7];
    uint32_t value;
};
static struct score top[SCORE_GAMES][SCORE_TOP];

static void score_add(int game, const char *name, uint32_t value)
{
    struct score *t;
    int i, j;

    if (game < 0 || game >= SCORE_GAMES || !name[0])
        return;
    t = top[game];
    for (i = 0; i < SCORE_TOP && t[i].name[0] && t[i].value >= value; i++)
        ;
    if (i == SCORE_TOP)
        return;
    for (j = SCORE_TOP - 1; j > i; j--)
        t[j] = t[j - 1];
    memset(&t[i], 0, sizeof(t[i]));
    for (j = 0; j < 6 && name[j]; j++)
        t[i].name[j] = name[j];
    t[i].value = value;
    FW_STATUS->scores++;
}

/* ---------------------------------------------------------------- small text helpers (no libc) */

struct buf {
    char *p;
    int n, max;
};

static void put(struct buf *b, const char *s)
{
    while (*s && b->n < b->max)
        b->p[b->n++] = *s++;
}

static void put_u(struct buf *b, uint32_t v)
{
    char t[11];
    int k = 0;

    do {
        t[k++] = (char)('0' + v % 10);
        v /= 10;
    } while (v);
    while (k && b->n < b->max)
        b->p[b->n++] = t[--k];
}

static void put_x(struct buf *b, uint32_t v)
{
    int k;

    for (k = 28; k >= 0 && b->n < b->max; k -= 4)
        b->p[b->n++] = "0123456789abcdef"[(v >> k) & 15];
}

static int score_json(char *p, int max)
{
    struct buf b = { p, 0, max };
    int g, i;

    put(&b, "[");
    for (g = 0; g < SCORE_GAMES; g++) {
        put(&b, g ? ",[" : "[");
        for (i = 0; i < SCORE_TOP && top[g][i].name[0]; i++) {
            put(&b, i ? ",[\"" : "[\"");
            put(&b, top[g][i].name);
            put(&b, "\",");
            put_u(&b, top[g][i].value);
            put(&b, "]");
        }
        put(&b, "]");
    }
    put(&b, "]");
    return b.n;
}

static int status_text(char *p, int max)
{
    static const char *const names[] = {
        "magic", "boot_count", "hook_hits", "last_msgid", "last_dest", "last_src", "rx_pkts", "tx_pkts",
        "rx_arp", "rx_ip", "tx_drop", "dhcp_leases", "bcmc_staid", "rx_hook_hits", "dbg_rx_off", "dbg_rx_len",
        "dbg_dma0", "dbg_dma1", "dbg_dma2", "dbg_dma3", "dbg_frm0", "dbg_frm1", "dbg_frm2", "dbg_frm3",
        "rx_auth", "rx_assoc", "rx_probe", "tx_probe_resp", "dns", "http", "page", "scores",
    };
    const volatile uint32_t *w = (const volatile uint32_t *)FW_STATUS;
    struct buf b = { p, 0, max };
    unsigned int i;

    for (i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
        put(&b, names[i]);
        put(&b, " ");
        if (i == 0 || (i >= 16 && i < 24)) {
            put(&b, "0x");
            put_x(&b, w[i]);
        } else {
            put_u(&b, w[i]);
        }
        put(&b, "\n");
    }
    return b.n;
}

/* the value of "key=" in a query string, at most max - 1 characters; only letters and digits are kept */
static void query(const char *q, const char *key, char *val, int max)
{
    int k = (int)strlen(key), n = 0;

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
    uint32_t value = 0;
    int i;

    query(q, "g", g, sizeof(g));
    query(q, "n", name, sizeof(name));
    query(q, "v", v, sizeof(v));
    if ((g[0] != '0' && g[0] != '1') || !name[0] || !v[0])
        return;
    for (i = 0; v[i]; i++) {
        if (v[i] < '0' || v[i] > '9')
            return;
        value = value * 10 + (uint32_t)(v[i] - '0');
    }
    score_add(g[0] - '0', name, value);
}

/* ---------------------------------------------------------------- HTTP */

struct conn {
    struct tcp_pcb *pcb;
    int used, answered, idle;
    int req_n;
    char req[REQ_MAX + 1];
    char out[OUT_MAX];          /* header, and a short body after it */
    int out_n, out_sent;
    const uint8_t *body;        /* long body in the flash (the page): sent with no copy */
    int body_n, body_sent;
};
static struct conn conns[CONN_MAX];

static void conn_free(struct conn *c)
{
    if (c->pcb) {
        tcp_arg(c->pcb, NULL);
        tcp_recv(c->pcb, NULL);
        tcp_sent(c->pcb, NULL);
        tcp_err(c->pcb, NULL);
        tcp_poll(c->pcb, NULL, 0);
    }
    c->pcb = NULL;
    c->used = 0;
}

static void conn_close(struct conn *c)
{
    struct tcp_pcb *pcb = c->pcb;

    conn_free(c);
    if (pcb && tcp_close(pcb) != ERR_OK)
        tcp_abort(pcb);
}

/* queue as much of the answer as the send buffer takes; close when all of it is queued and sent */
static void conn_push(struct conn *c)
{
    struct tcp_pcb *pcb = c->pcb;
    u16_t room;
    int n;

    if (!pcb)
        return;
    while (c->out_sent < c->out_n && (room = tcp_sndbuf(pcb)) > 0) {
        n = c->out_n - c->out_sent;
        if (n > room)
            n = room;
        if (tcp_write(pcb, c->out + c->out_sent, (u16_t)n, TCP_WRITE_FLAG_COPY) != ERR_OK)
            break;
        c->out_sent += n;
    }
    while (c->out_sent == c->out_n && c->body_sent < c->body_n && (room = tcp_sndbuf(pcb)) > 0) {
        n = c->body_n - c->body_sent;
        if (n > room)
            n = room;
        if (n > TCP_MSS)
            n = TCP_MSS;
        if (tcp_write(pcb, c->body + c->body_sent, (u16_t)n, 0) != ERR_OK)
            break;
        c->body_sent += n;
    }
    tcp_output(pcb);
    if (c->out_sent == c->out_n && c->body_sent == c->body_n && pcb->unsent == NULL && pcb->unacked == NULL)
        conn_close(c);
}

/* header (and a short body) into c->out; a long body from the flash after it */
static void answer(struct conn *c, const char *status, const char *type, const char *extra,
                   const char *body, int len, const uint8_t *flash_body)
{
    struct buf b = { c->out, 0, OUT_MAX };

    if (!flash_body && len > OUT_MAX - HDR_ROOM)    /* a RAM body must fit in c->out after the header */
        len = OUT_MAX - HDR_ROOM;
    put(&b, "HTTP/1.1 ");
    put(&b, status);
    put(&b, "\r\nContent-Type: ");
    put(&b, type);
    put(&b, "\r\nContent-Length: ");
    put_u(&b, (uint32_t)len);
    put(&b, "\r\n");
    put(&b, extra);
    put(&b, "Cache-Control: no-store\r\nConnection: close\r\n\r\n");
    if (!flash_body && b.n + len <= OUT_MAX) {
        memcpy(c->out + b.n, body, (size_t)len);
        b.n += len;
        len = 0;
    }
    c->out_n = b.n;
    c->out_sent = 0;
    c->body = flash_body;
    c->body_n = flash_body ? len : 0;
    c->body_sent = 0;
    c->answered = 1;
    conn_push(c);
}

static void serve(struct conn *c)
{
    static char text[OUT_MAX - HDR_ROOM];
    char *path, *host, *e;
    int n;

    c->req[c->req_n] = 0;
    if (strncmp(c->req, "GET ", 4) && strncmp(c->req, "HEAD ", 5) && strncmp(c->req, "POST ", 5)) {
        conn_close(c);
        return;
    }
    FW_STATUS->http++;
    path = c->req;
    while (*path != ' ')
        path++;
    path++;
    host = strstr(c->req, "\nHost:");
    if (!host)
        host = strstr(c->req, "\nhost:");
    if (host) {
        host += 6;
        while (*host == ' ')
            host++;
    }
    if (!host || strncmp(host, IP_TEXT, sizeof(IP_TEXT) - 1)) {
        /* a connection check of the phone's system, or any other site: send the browser to the page */
        static const char moved[] = "<a href=\"http://" IP_TEXT "/\">games</a>";
        answer(c, "302 Found", "text/html", "Location: http://" IP_TEXT "/\r\n", moved, sizeof(moved) - 1, NULL);
        return;
    }
    if (!strncmp(path, "/s", 2) && (path[2] == ' ' || path[2] == '?')) {
        if (path[2] == '?')
            add_score(path + 3);
        n = score_json(text, sizeof(text));
        answer(c, "200 OK", "application/json", "", text, n, NULL);
        return;
    }
    if (!strncmp(path, "/d ", 3)) {
        n = status_text(text, sizeof(text));
        answer(c, "200 OK", "text/plain", "", text, n, NULL);
        return;
    }
    e = strchr(path, ' ');
    if (path[0] == '/' && (path[1] == ' ' || path[1] == '?' || (e && e - path == 11 && !strncmp(path, "/index.html", 11)))) {
        FW_STATUS->page++;
        answer(c, "200 OK", "text/html; charset=utf-8", "", NULL, (int)game_page_len, game_page);
        return;
    }
    answer(c, "404 Not Found", "text/plain", "", "not found", 9, NULL);
}

static err_t http_recv(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err)
{
    struct conn *c = (struct conn *)arg;
    int n;

    if (!c) {
        if (p)
            pbuf_free(p);
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    if (!p || err != ERR_OK) {          /* the client closed */
        if (p)
            pbuf_free(p);
        if (!c->answered)
            conn_close(c);
        return ERR_OK;
    }
    tcp_recved(pcb, p->tot_len);
    c->idle = 0;
    if (!c->answered) {
        n = p->tot_len;
        if (n > REQ_MAX - c->req_n)
            n = REQ_MAX - c->req_n;
        pbuf_copy_partial(p, c->req + c->req_n, (u16_t)n, 0);
        c->req_n += n;
        c->req[c->req_n] = 0;
        if (strstr(c->req, "\r\n\r\n") || c->req_n == REQ_MAX)
            serve(c);
    }
    pbuf_free(p);
    return ERR_OK;
}

static err_t http_sent(void *arg, struct tcp_pcb *pcb, u16_t len)
{
    struct conn *c = (struct conn *)arg;

    (void)pcb;
    (void)len;
    if (c) {
        c->idle = 0;
        conn_push(c);
    }
    return ERR_OK;
}

static err_t http_poll(void *arg, struct tcp_pcb *pcb)
{
    struct conn *c = (struct conn *)arg;

    if (!c) {
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    if (++c->idle > IDLE_POLLS) {
        conn_free(c);
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    if (c->answered)
        conn_push(c);
    return ERR_OK;
}

static void http_err(void *arg, err_t err)
{
    struct conn *c = (struct conn *)arg;

    (void)err;
    if (c) {                            /* lwIP has freed the pcb already */
        c->pcb = NULL;
        c->used = 0;
    }
}

static err_t http_accept(void *arg, struct tcp_pcb *pcb, err_t err)
{
    struct conn *c = NULL;
    int i;

    (void)arg;
    if (err != ERR_OK || !pcb)
        return ERR_VAL;
    for (i = 0; i < CONN_MAX; i++)
        if (!conns[i].used) {
            c = &conns[i];
            break;
        }
    if (!c) {
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    memset(c, 0, sizeof(*c));
    c->used = 1;
    c->pcb = pcb;
    tcp_arg(pcb, c);
    tcp_recv(pcb, http_recv);
    tcp_sent(pcb, http_sent);
    tcp_err(pcb, http_err);
    tcp_poll(pcb, http_poll, 1);
    return ERR_OK;
}

/* ---------------------------------------------------------------- DNS: every name is this access point */

static void dns_recv(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port)
{
    static uint8_t pkt[300];
    static const uint8_t ans[16] = { 0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 10, 0, 4, 192, 168, 4, 1 };
    struct pbuf *r;
    int n, q;

    (void)arg;
    if (!p)
        return;
    n = p->tot_len < sizeof(pkt) - sizeof(ans) ? p->tot_len : (int)(sizeof(pkt) - sizeof(ans));
    pbuf_copy_partial(p, pkt, (u16_t)n, 0);
    pbuf_free(p);
    if (n < 17 || (pkt[2] & 0x80) || pkt[4] != 0 || pkt[5] != 1)   /* a query with one question */
        return;
    for (q = 12; q < n && pkt[q]; q += pkt[q] + 1)                  /* the labels of the name */
        if (pkt[q] & 0xC0)
            return;
    if (q + 5 > n)
        return;
    q += 5;                             /* after the 0 label, type and class */
    pkt[2] = (uint8_t)(0x84 | (pkt[2] & 1));    /* answer, authoritative, recursion desired as asked */
    pkt[3] = 0x80;                      /* recursion available, no error */
    pkt[6] = pkt[7] = pkt[8] = pkt[9] = pkt[10] = pkt[11] = 0;
    n = q;
    if (pkt[q - 4] == 0 && pkt[q - 3] == 1 && pkt[q - 2] == 0 && pkt[q - 1] == 1) {    /* type A, class IN */
        pkt[7] = 1;
        memcpy(pkt + q, ans, sizeof(ans));
        n = q + (int)sizeof(ans);
    }
    r = pbuf_alloc(PBUF_TRANSPORT, (u16_t)n, PBUF_RAM);
    if (!r)
        return;
    pbuf_take(r, pkt, (u16_t)n);
    udp_sendto(pcb, r, addr, port);
    pbuf_free(r);
    FW_STATUS->dns++;
}

/* ---------------------------------------------------------------- start */

void portal_start(void)
{
    struct udp_pcb *u = udp_new();
    struct tcp_pcb *t;

    if (u && udp_bind(u, IP_ADDR_ANY, 53) == ERR_OK)
        udp_recv(u, dns_recv, NULL);
    t = tcp_new();
    if (t && tcp_bind(t, IP_ADDR_ANY, 80) == ERR_OK) {
        t = tcp_listen_with_backlog(t, CONN_MAX);
        if (t)
            tcp_accept(t, http_accept);
    }
}
