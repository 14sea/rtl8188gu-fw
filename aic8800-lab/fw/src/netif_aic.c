#include "aic_rom.h"
#include "lwip/init.h"
#include "lwip/netif.h"
#include "lwip/etharp.h"
#include "lwip/pbuf.h"
#include "lwip/tcp.h"
#include "lwip/udp.h"
#include "lwip/timeouts.h"
#include "netif/ethernet.h"
#include <string.h>

static volatile uint32_t ms_ticks = 0;
static struct netif aic_netif;

/* 4-slot static TX buffer: 0x8C LMAC scratch + 0x1C hostdesc + 1600 payload */
#define TX_SLOT_COUNT   4
#define TX_SLOT_STRIDE  1792
#define TX_LMAC_HDR_SZ  0x8C
#define TX_HOSTDESC_SZ  0x1C
static uint8_t tx_buf_pool[TX_SLOT_COUNT][TX_SLOT_STRIDE] __attribute__((aligned(4)));
static uint8_t tx_slot_idx = 0;

u32_t sys_now(void)
{
    return ms_ticks;
}

void aic_lwip_tick(uint32_t delta_ms)
{
    ms_ticks += delta_ms;
    sys_check_timeouts();
}

static uint8_t find_staid_for_mac(const uint8_t *dst_mac)
{
    if (dst_mac[0] & 1U) {
        uint8_t bcmc = (uint8_t)FW_STATUS->bcmc_staid;
        return (bcmc <= 32) ? bcmc : 32;
    }
    for (uint8_t i = 0; i < 32; i++) {
        volatile const uint8_t *sta = SRAM_STA_INFO_TAB + (uint32_t)i * STA_INFO_STRIDE;
        if (sta[0x25] == 0) continue;
        /* Search STA entry header [0..0x40] for matching 6-byte MAC */
        for (uint32_t off = 0; off <= 0x38; off++) {
            int match = 1;
            for (int k = 0; k < 6; k++) {
                if (sta[off + k] != dst_mac[k]) { match = 0; break; }
            }
            if (match) return i;
        }
    }
    return (uint8_t)FW_STATUS->bcmc_staid;
}

static err_t aic_linkoutput(struct netif *netif, struct pbuf *p)
{
    (void)netif;
    if (!p || p->tot_len < 14 || p->tot_len > 1580) {
        FW_STATUS->tx_drop++;
        return ERR_BUF;
    }

    /* Only transmit if VIF 0 is active */
    if (SRAM_VIF_INFO_TAB[0x6C] == 0) {
        FW_STATUS->tx_drop++;
        return ERR_IF;
    }

    uint8_t eth_hdr[14];
    pbuf_copy_partial(p, eth_hdr, 14, 0);
    uint8_t staid = find_staid_for_mac(eth_hdr);
    if (staid > 32 || SRAM_STA_INFO_TAB[(uint32_t)staid * STA_INFO_STRIDE + 0x25] == 0) {
        FW_STATUS->tx_drop++;
        return ERR_OK;
    }

    uint32_t pm = irq_save();
    uint8_t *txdesc = (uint8_t *)rom_co_list_pop_front(SRAM_TXDESC_FREE_LIST);
    irq_restore(pm);
    if (!txdesc) {
        FW_STATUS->tx_drop++;
        return ERR_MEM;
    }

    uint8_t *slot = tx_buf_pool[tx_slot_idx];
    tx_slot_idx = (tx_slot_idx + 1) & (TX_SLOT_COUNT - 1);
    memset(slot, 0, TX_LMAC_HDR_SZ);

    uint16_t payl_len = (uint16_t)(p->tot_len - 14);
    pbuf_copy_partial(p, slot + TX_LMAC_HDR_SZ + TX_HOSTDESC_SZ, payl_len, 14);

    struct aic_hostdesc *hd = (struct aic_hostdesc *)(slot + TX_LMAC_HDR_SZ);
    memset(hd, 0, sizeof(*hd));
    hd->packet_len = payl_len;
    memcpy(hd->eth_dest_addr, eth_hdr + 0, 6);
    memcpy(hd->eth_src_addr,  eth_hdr + 6, 6);
    hd->ethertype = (uint16_t)((uint16_t)eth_hdr[12] | ((uint16_t)eth_hdr[13] << 8));
    hd->ac      = 1; /* AC_BE */
    hd->tid     = (eth_hdr[0] & 1U) ? 0xFF : 0;
    hd->vif_idx = 0;
    hd->staid   = staid;
    hd->flags   = 0;

    /* Copy hostdesc into txdesc+4 and clear ROM1 control fields */
    memcpy(txdesc + 4, hd, sizeof(*hd));
    uint32_t hw_desc_ptr = *(uint32_t *)(txdesc + 0x4C);
    if (hw_desc_ptr) {
        *(uint32_t *)(hw_desc_ptr + 16) = 0;
    }
    *(uint32_t *)(txdesc + 0x44) = 0;
    *(uint32_t *)(txdesc + 0x2C) = 0;
    *(uint32_t *)(txdesc + 0x24) = 0;
    *(uint32_t *)(txdesc + 0x50) = 0;
    *(uint8_t  *)(txdesc + 0x42) = 0;
    *(uint32_t *)(txdesc + 0x48) = (uint32_t)slot;

    pm = irq_save();
    rom_co_list_push_back(VIF_TX_LIST(0, hd->ac), txdesc);
    irq_restore(pm);

    rom_ke_evt_set(0x40);
    FW_STATUS->tx_pkts++;
    return ERR_OK;
}

void aic_send_mgmt_frame(const uint8_t *mpdu, uint16_t len)
{
    if (!mpdu || len < 24 || len > 512) return;
    if (SRAM_VIF_INFO_TAB[0x6C] == 0) return;

    uint32_t pm = irq_save();
    uint8_t *txdesc = (uint8_t *)rom_co_list_pop_front(SRAM_TXDESC_FREE_LIST);
    irq_restore(pm);
    if (!txdesc) {
        FW_STATUS->tx_drop++;
        return;
    }

    uint8_t *slot = tx_buf_pool[tx_slot_idx];
    tx_slot_idx = (tx_slot_idx + 1) & (TX_SLOT_COUNT - 1);
    memset(slot, 0, TX_LMAC_HDR_SZ);
    memcpy(slot + TX_LMAC_HDR_SZ + TX_HOSTDESC_SZ, mpdu, len);

    struct aic_hostdesc *hd = (struct aic_hostdesc *)(slot + TX_LMAC_HDR_SZ);
    memset(hd, 0, sizeof(*hd));
    hd->packet_len = len;
    hd->ac         = 3; /* AC_VO */
    hd->tid        = 0xFF;
    hd->vif_idx    = 0;
    hd->staid      = 0xFF;
    hd->flags      = 0x08; /* TXU_CNTRL_MGMT */

    memcpy(txdesc + 4, hd, sizeof(*hd));
    uint32_t hw_desc_ptr = *(uint32_t *)(txdesc + 0x4C);
    if (hw_desc_ptr) {
        *(uint32_t *)(hw_desc_ptr + 16) = 0;
    }
    *(uint32_t *)(txdesc + 0x44) = 0;
    *(uint32_t *)(txdesc + 0x2C) = 0;
    *(uint32_t *)(txdesc + 0x24) = 0;
    *(uint32_t *)(txdesc + 0x50) = 0;
    *(uint8_t  *)(txdesc + 0x42) = 0;
    *(uint32_t *)(txdesc + 0x48) = (uint32_t)slot;

    pm = irq_save();
    rom_co_list_push_back(VIF_TX_LIST(0, 3), txdesc);
    irq_restore(pm);

    rom_ke_evt_set(0x40);
    FW_STATUS->tx_pkts++;
}

static err_t aic_netif_init(struct netif *netif)
{
    netif->name[0] = 'w';
    netif->name[1] = 'l';
    netif->output = etharp_output;
    netif->linkoutput = aic_linkoutput;
    netif->mtu = 1500;
    netif->hwaddr_len = 6;
    netif->hwaddr[0] = 0x02;
    netif->hwaddr[1] = 0x88;
    netif->hwaddr[2] = 0x00;
    netif->hwaddr[3] = 0xDC;
    netif->hwaddr[4] = 0xAB;
    netif->hwaddr[5] = 0xCD;
    netif->flags = NETIF_FLAG_BROADCAST | NETIF_FLAG_ETHARP | NETIF_FLAG_LINK_UP;
    return ERR_OK;
}

/* ---------------- Minimal UDP :67 DHCP Server ---------------- */
#define DHCP_MAGIC_0 99
#define DHCP_MAGIC_1 130
#define DHCP_MAGIC_2 83
#define DHCP_MAGIC_3 99
#define MAX_LEASES   16

static uint8_t lease_macs[MAX_LEASES][6];
static uint8_t lease_used[MAX_LEASES];

static uint8_t dhcp_alloc_ip_last_octet(const uint8_t *mac)
{
    for (int i = 0; i < MAX_LEASES; i++) {
        if (lease_used[i] && memcmp(lease_macs[i], mac, 6) == 0) {
            return (uint8_t)(2 + i);
        }
    }
    for (int i = 0; i < MAX_LEASES; i++) {
        if (!lease_used[i]) {
            lease_used[i] = 1;
            memcpy(lease_macs[i], mac, 6);
            FW_STATUS->dhcp_leases++;
            return (uint8_t)(2 + i);
        }
    }
    return 2;
}

static void dhcp_recv(void *arg, struct udp_pcb *upcb, struct pbuf *p,
                      const ip_addr_t *addr, u16_t port)
{
    (void)arg; (void)addr; (void)port;
    if (!p) return;
    if (p->tot_len < 240) { pbuf_free(p); return; }

    uint8_t req[384];
    uint16_t len = (p->tot_len > sizeof(req)) ? sizeof(req) : p->tot_len;
    pbuf_copy_partial(p, req, len, 0);
    pbuf_free(p);

    if (req[0] != 1) return; /* BOOTREQUEST only */
    if (req[236] != DHCP_MAGIC_0 || req[237] != DHCP_MAGIC_1 ||
        req[238] != DHCP_MAGIC_2 || req[239] != DHCP_MAGIC_3) return;

    uint8_t msg_type = 0;
    for (uint16_t i = 240; i < len;) {
        uint8_t opt = req[i++];
        if (opt == 255) break;
        if (opt == 0) continue;
        if (i >= len) break;
        uint8_t olen = req[i++];
        if (i + olen > len) break;
        if (opt == 53 && olen >= 1) msg_type = req[i];
        i += olen;
    }
    if (msg_type != 1 && msg_type != 3) return; /* DISCOVER or REQUEST */

    uint8_t last_oct = dhcp_alloc_ip_last_octet(&req[28]);
    uint8_t reply_type = (msg_type == 1) ? 2 : 5; /* OFFER or ACK */

    struct pbuf *rp = pbuf_alloc(PBUF_TRANSPORT, 300, PBUF_RAM);
    if (!rp) return;
    uint8_t *r = (uint8_t *)rp->payload;
    memset(r, 0, 300);
    r[0] = 2; /* BOOTREPLY */
    r[1] = 1; /* Ethernet */
    r[2] = 6; /* MAC len */
    memcpy(&r[4], &req[4], 4);   /* xid */
    r[10] = 0x80; r[11] = 0x00;  /* broadcast flag */
    r[16] = 192; r[17] = 168; r[18] = 4; r[19] = last_oct; /* yiaddr */
    r[20] = 192; r[21] = 168; r[22] = 4; r[23] = 1;        /* siaddr */
    memcpy(&r[28], &req[28], 16); /* chaddr */
    r[236] = DHCP_MAGIC_0; r[237] = DHCP_MAGIC_1;
    r[238] = DHCP_MAGIC_2; r[239] = DHCP_MAGIC_3;

    uint16_t o = 240;
    r[o++] = 53; r[o++] = 1; r[o++] = reply_type;
    r[o++] = 54; r[o++] = 4; r[o++] = 192; r[o++] = 168; r[o++] = 4; r[o++] = 1;
    r[o++] = 51; r[o++] = 4; r[o++] = 0x00; r[o++] = 0x01; r[o++] = 0x51; r[o++] = 0x80;
    r[o++] = 1;  r[o++] = 4; r[o++] = 255; r[o++] = 255; r[o++] = 255; r[o++] = 0;
    r[o++] = 3;  r[o++] = 4; r[o++] = 192; r[o++] = 168; r[o++] = 4; r[o++] = 1;
    r[o++] = 6;  r[o++] = 4; r[o++] = 192; r[o++] = 168; r[o++] = 4; r[o++] = 1;
    r[o++] = 255;

    udp_sendto_if(upcb, rp, IP_ADDR_BROADCAST, 68, &aic_netif);
    pbuf_free(rp);
}

/* ---------------- Minimal TCP :80 HTTP Server ---------------- */
static const char http_resp[] =
    "HTTP/1.1 200 OK\r\n"
    "Content-Type: text/html; charset=utf-8\r\n"
    "Connection: close\r\n\r\n"
    "<!DOCTYPE html><html><head><title>AIC8800DC Standalone AP</title></head>"
    "<body style='font-family:sans-serif;padding:24px'>"
    "<h1>AIC8800DC Standalone lwIP AP</h1>"
    "<p>Running directly on AIC8800DC Cortex-M4F Flash-XIP + ROM FullMAC (no host OS driver)!</p>"
    "<ul><li>IP: 192.168.4.1</li><li>SSID: AIC8800_TEST_AP (Ch 6)</li></ul>"
    "</body></html>";

static err_t http_recv(void *arg, struct tcp_pcb *tpcb, struct pbuf *p, err_t err)
{
    (void)arg;
    if (!p || err != ERR_OK) {
        if (p) pbuf_free(p);
        tcp_close(tpcb);
        return ERR_OK;
    }
    tcp_recved(tpcb, p->tot_len);
    pbuf_free(p);
    tcp_write(tpcb, http_resp, sizeof(http_resp) - 1, TCP_WRITE_FLAG_COPY);
    tcp_output(tpcb);
    tcp_close(tpcb);
    return ERR_OK;
}

static err_t http_accept(void *arg, struct tcp_pcb *newpcb, err_t err)
{
    (void)arg;
    if (err != ERR_OK || !newpcb) return ERR_VAL;
    tcp_recv(newpcb, http_recv);
    return ERR_OK;
}

void aic_lwip_start(void)
{
    ip4_addr_t ip, mask, gw;
    lwip_init();
    IP4_ADDR(&ip, 192, 168, 4, 1);
    IP4_ADDR(&mask, 255, 255, 255, 0);
    IP4_ADDR(&gw, 192, 168, 4, 1);
    netif_add(&aic_netif, &ip, &mask, &gw, NULL, aic_netif_init, ethernet_input);
    netif_set_default(&aic_netif);
    netif_set_up(&aic_netif);

    struct udp_pcb *dhcp_pcb = udp_new();
    if (dhcp_pcb && udp_bind(dhcp_pcb, IP_ADDR_ANY, 67) == ERR_OK) {
        udp_recv(dhcp_pcb, dhcp_recv, NULL);
    }

    struct tcp_pcb *pcb = tcp_new();
    if (pcb && tcp_bind(pcb, IP_ADDR_ANY, 80) == ERR_OK) {
        pcb = tcp_listen(pcb);
        tcp_accept(pcb, http_accept);
    }
}

void aic_lwip_rx_frame(const uint8_t *frame, uint16_t len)
{
    FW_STATUS->rx_pkts++;
    struct pbuf *p = pbuf_alloc(PBUF_RAW, len, PBUF_POOL);
    if (!p) return;
    pbuf_take(p, frame, len);
    if (aic_netif.input(p, &aic_netif) != ERR_OK) {
        pbuf_free(p);
    }
}
