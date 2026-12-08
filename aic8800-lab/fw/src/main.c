#include "aic_rom.h"

extern uint32_t _sidata;
extern uint32_t _sdata;
extern uint32_t _edata;
extern uint32_t __bss_start__;
extern uint32_t __bss_end__;

void aic_lwip_start(void);
void aic_lwip_tick(uint32_t delta_ms);
void aic_lwip_rx_frame(const uint8_t *frame, uint16_t len);
void aic_send_mgmt_frame(const uint8_t *mpdu, uint16_t len);

static uint32_t init_done = 0;
static uint32_t port_open_mask = 0;

static const uint8_t ap_mac[6] = AP_MAC;
static uint32_t probe_budget = 8;      /* probe responses left per 100 ms TBTT (hook_tbtt_evt) */

static int mac_eq(const uint8_t *a, const uint8_t *b)
{
    for (int i = 0; i < 6; i++) if (a[i] != b[i]) return 0;
    return 1;
}

static void aic_send_me_sta_add(const uint8_t *sta_mac, uint16_t aid)
{
    uint8_t *m = (uint8_t *)rom_ke_msg_alloc(ME_STA_ADD_REQ, TASK_ME, TASK_API, 136);
    if (!m) return;
    for (int i = 0; i < 136; i++) m[i] = 0;
    for (int i = 0; i < 6; i++) m[i] = sta_mac[i];
    /* rate_set at +6: length=12, 1..54Mbps */
    static const uint8_t rates[12] = { 0x82,0x84,0x8B,0x96,0x0C,0x12,0x18,0x24,0x30,0x48,0x60,0x6C };
    m[6] = 12;
    for (int i = 0; i < 12; i++) m[7 + i] = rates[i];
    /* aid at +124 (u16), vif_idx at +129 (u8) */
    m[124] = (uint8_t)(aid & 0xFF);
    m[125] = (uint8_t)(aid >> 8);
    m[129] = 0; /* vif_idx */
    rom_ke_msg_send(m);
}

/* Probe Request (wildcard SSID or ours) -> Probe Response with the same fields as the beacon of
   load_fw_xip.py. The hook takes all received frames, so the ROM no longer passes probe requests to a host,
   and nothing else answers them. Phones that scan actively see the network sooner with this. */
static void handle_probe_req(const uint8_t *mpdu, uint16_t mpdu_len)
{
    static const uint8_t bcast[6] = { 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF };
    static const char ssid[] = AP_SSID;
    const uint8_t ssid_len = (uint8_t)(sizeof(ssid) - 1);
    uint8_t resp[24 + 12 + 2 + 32 + 10 + 3 + 6];
    uint16_t n = 0;

    if (!mac_eq(mpdu + 4, bcast) && !mac_eq(mpdu + 4, ap_mac)) return;
    if (!mac_eq(mpdu + 16, bcast) && !mac_eq(mpdu + 16, ap_mac)) return;
    if (mpdu_len < 26 || mpdu[24] != 0) return;                     /* first element: SSID */
    if (mpdu[25] != 0 && (mpdu[25] != ssid_len || 26U + ssid_len > mpdu_len)) return;
    for (int i = 0; i < mpdu[25]; i++)
        if (mpdu[26 + i] != (uint8_t)ssid[i]) return;
    FW_STATUS->rx_probe++;
    if (probe_budget == 0) return;
    probe_budget--;

    for (int i = 0; i < (int)sizeof(resp); i++) resp[i] = 0;
    resp[0] = 0x50;                                                  /* Probe Response */
    for (int i = 0; i < 6; i++) {
        resp[4 + i]  = mpdu[10 + i];
        resp[10 + i] = ap_mac[i];
        resp[16 + i] = ap_mac[i];
    }
    n = 24 + 8;                                                      /* timestamp: 0 (the MAC may fill it) */
    resp[n++] = 100; resp[n++] = 0;                                  /* beacon interval */
    resp[n++] = 0x01; resp[n++] = 0x04;                              /* capability: ESS, short slot */
    resp[n++] = 0; resp[n++] = ssid_len;
    for (int i = 0; i < ssid_len; i++) resp[n++] = (uint8_t)ssid[i];
    static const uint8_t ies[] = {
        1, 8, 0x82, 0x84, 0x8B, 0x96, 0x0C, 0x12, 0x18, 0x24,        /* supported rates */
        3, 1, AP_CHANNEL,                                            /* DS parameter set */
        50, 4, 0x30, 0x48, 0x60, 0x6C,                               /* extended rates */
    };
    for (int i = 0; i < (int)sizeof(ies); i++) resp[n++] = ies[i];
    aic_send_mgmt_frame(resp, n);
    FW_STATUS->tx_probe_resp++;
}

static void handle_mgmt_rx(const uint8_t *mpdu, uint16_t mpdu_len)
{
    if (mpdu_len < 24) return;
    uint16_t fc = (uint16_t)mpdu[0] | ((uint16_t)mpdu[1] << 8);
    if ((fc & 0x0C) != 0x00) return; /* Management frames only */
    if ((fc & 0xFC) == 0x40) {
        handle_probe_req(mpdu, mpdu_len);
        return;
    }
    const uint8_t *da = mpdu + 4;
    const uint8_t *sa = mpdu + 10;
    const uint8_t *bssid = mpdu + 16;
    if (!mac_eq(da, ap_mac) && !mac_eq(bssid, ap_mac)) return;

    uint16_t subtype = fc & 0xFC;
    if (subtype == 0xB0 && mpdu_len >= 30) {
        /* 802.11 Open Auth Req (algo=0, seq=1) -> Auth Resp (algo=0, seq=2, status=0) */
        if (mpdu[24] != 0 || mpdu[25] != 0 || mpdu[26] != 1 || mpdu[27] != 0) return;
        FW_STATUS->rx_auth++;
        uint8_t resp[30];
        for (int i = 0; i < 30; i++) resp[i] = 0;
        resp[0] = 0xB0; resp[1] = 0x00;
        for (int i = 0; i < 6; i++) {
            resp[4 + i]  = sa[i];
            resp[10 + i] = ap_mac[i];
            resp[16 + i] = ap_mac[i];
        }
        resp[26] = 2; /* auth_seq = 2 */
        aic_send_mgmt_frame(resp, 30);
    } else if ((subtype == 0x00 || subtype == 0x20) && mpdu_len >= 28) {
        /* 802.11 Assoc/Reassoc Request -> ME_STA_ADD_REQ + Assoc Response */
        FW_STATUS->rx_assoc++;
        aic_send_me_sta_add(sa, 1);
        uint8_t resp[40];
        for (int i = 0; i < 40; i++) resp[i] = 0;
        resp[0] = (subtype == 0x20) ? 0x30 : 0x10;
        resp[1] = 0x00;
        for (int i = 0; i < 6; i++) {
            resp[4 + i]  = sa[i];
            resp[10 + i] = ap_mac[i];
            resp[16 + i] = ap_mac[i];
        }
        resp[24] = 0x01; resp[25] = 0x04; /* cap = 0x0401 (ESS) */
        resp[26] = 0x00; resp[27] = 0x00; /* status = 0 */
        resp[28] = 0x01; resp[29] = 0xC0; /* aid = 0xC001 */
        /* Supported rates IE */
        resp[30] = 1; resp[31] = 8;
        resp[32] = 0x82; resp[33] = 0x84; resp[34] = 0x8B; resp[35] = 0x96;
        resp[36] = 0x0C; resp[37] = 0x12; resp[38] = 0x18; resp[39] = 0x24;
        aic_send_mgmt_frame(resp, 40);
    }
}

static int hook_mm_get_fw_version(uint16_t msgid, const void *param,
                                  uint16_t dest_id, uint16_t src_id)
{
    FW_STATUS->hook_hits++;
    FW_STATUS->last_msgid = msgid;
    FW_STATUS->last_dest  = dest_id;
    FW_STATUS->last_src   = src_id;
    return ROM_ORIG_FW_VER_FN(msgid, param, dest_id, src_id);
}

static void hook_tbtt_evt(int dummy)
{
    ROM_ORIG_TBTT(dummy);
    probe_budget = 8;
    aic_lwip_tick(100);
    /* Ensure any newly added STA has its data control port opened, and clear stale slots */
    for (uint8_t i = 0; i < 8; i++) {
        volatile const uint8_t *sta = SRAM_STA_INFO_TAB + (uint32_t)i * STA_INFO_STRIDE;
        if (sta[0x25] == 0) {
            port_open_mask &= ~(1U << i);
        } else if (sta[0x30] != 2 && !(port_open_mask & (1U << i))) {
            uint8_t *m = (uint8_t *)rom_ke_msg_alloc(ME_SET_CONTROL_PORT_REQ, TASK_ME, TASK_API, 2);
            if (m) {
                m[0] = i;
                m[1] = 1;
                rom_ke_msg_send(m);
                port_open_mask |= (1U << i);
            }
        }
    }
}

static uint8_t rx_eth_buf[1600];

static void process_rx_mpdu(const uint8_t *mpdu, uint16_t frm_len, uint32_t rx_swdesc, uint32_t statinfo)
{
    if (frm_len < 24 || frm_len > 1580) return;

    uint16_t fc = (uint16_t)mpdu[0] | ((uint16_t)mpdu[1] << 8);
    uint8_t ftype = (uint8_t)(fc & 0x0CU);

    /* Snapshot first frame or any non-Control non-Beacon frame for live diagnostics */
    if (FW_STATUS->rx_hook_hits == 1 || (ftype != 0x04U && (fc & 0xFCU) != 0x80U)) {
        FW_STATUS->dbg_rx_len = frm_len;
        FW_STATUS->dbg_rx_off = statinfo;
        FW_STATUS->dbg_dma[0] = rx_swdesc;
        FW_STATUS->dbg_dma[1] = (uint32_t)mpdu;
        FW_STATUS->dbg_dma[2] = statinfo;
        FW_STATUS->dbg_dma[3] = ((uint32_t)frm_len << 16) | fc;
        for (int i = 0; i < 4; i++) {
            uint32_t b0 = mpdu[i * 4 + 0];
            uint32_t b1 = mpdu[i * 4 + 1];
            uint32_t b2 = mpdu[i * 4 + 2];
            uint32_t b3 = mpdu[i * 4 + 3];
            FW_STATUS->dbg_frm[i] = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24);
        }
    }

    if (ftype == 0x00U) {
        handle_mgmt_rx(mpdu, frm_len);
    } else if (ftype == 0x08U) {
        /* ToDS Data frame (ToDS=1, FromDS=0) addressed to AP */
        if ((fc & 0x0300U) != 0x0100U) return;
        if (!mac_eq(mpdu + 4, ap_mac)) return;

        uint16_t hlen = 24U + ((fc & 0x0080U) ? 2U : 0U) + ((fc & 0x8000U) ? 4U : 0U);
        if (frm_len <= hlen + 8U) return;
        const uint8_t *llc = mpdu + hlen;
        if (llc[0] != 0xAA || llc[1] != 0xAA || llc[2] != 0x03 ||
            llc[3] != 0x00 || llc[4] != 0x00 || llc[5] != 0x00) {
            return;
        }
        uint16_t payl_len = (uint16_t)(frm_len - (hlen + 8U));
        if (payl_len > 1520U) return;

        /* DA = Addr3 (mpdu+16), SA = Addr2 (mpdu+10), EtherType = llc+6 */
        for (int i = 0; i < 6; i++) {
            rx_eth_buf[i]     = mpdu[16 + i];
            rx_eth_buf[6 + i] = mpdu[10 + i];
        }
        rx_eth_buf[12] = llc[6];
        rx_eth_buf[13] = llc[7];
        for (uint16_t i = 0; i < payl_len; i++) {
            rx_eth_buf[14 + i] = llc[8 + i];
        }
        if (llc[6] == 0x08 && llc[7] == 0x06) FW_STATUS->rx_arp++;
        if (llc[6] == 0x08 && llc[7] == 0x00) FW_STATUS->rx_ip++;
        aic_lwip_rx_frame(rx_eth_buf, (uint16_t)(14U + payl_len));
    }
}

static int hook_rxu_ind(uint32_t rx_swdesc)
{
    FW_STATUS->rx_hook_hits++;
    if (rx_swdesc >= 0x00100000U && rx_swdesc < 0x00180000U && !(rx_swdesc & 3U)) {
        uint16_t frm_len  = *(volatile uint16_t *)(rx_swdesc + 48U);
        uint32_t dma_desc = *(volatile uint32_t *)(rx_swdesc + 28U);
        uint32_t statinfo = *(volatile uint32_t *)(rx_swdesc + 84U);
        if (dma_desc >= 0x00100000U && dma_desc < 0x00180000U && !(dma_desc & 3U)) {
            uint32_t mpdu_addr = *(volatile uint32_t *)(dma_desc + 8U);
            if (mpdu_addr >= 0x00100000U && mpdu_addr < 0x00180000U) {
                process_rx_mpdu((const uint8_t *)mpdu_addr, frm_len, rx_swdesc, statinfo);
            }
        }
    }
    /* Returning 0 makes 0x00026ec4 free rx_swdesc via 0x28138 without blocking USB EP 0x81 */
    return 0;
}

__attribute__((section(".text.entry")))
uint32_t fw_entry(void)
{
    if (init_done != 0xAABBCCDD) {
        const uint32_t *src = &_sidata;
        uint32_t *dst = &_sdata;
        while (dst < &_edata) {
            *dst++ = *src++;
        }
        for (uint32_t *p = &__bss_start__; p < &__bss_end__; p++) {
            *p = 0;
        }
        init_done = 0xAABBCCDD;
        volatile uint32_t *st = (volatile uint32_t *)FW_STATUS;
        for (uint32_t i = 0; i < sizeof(struct fw_status_t) / 4; i++) {
            st[i] = 0;
        }
        FW_STATUS->magic = 0xC0DE8800;
        FW_STATUS->bcmc_staid = 32;
        probe_budget = 8;
        aic_lwip_start();
    }

    FW_STATUS->boot_count++;
    aic_lwip_tick(10);

    SRAM_DBG_FW_VER_FN     = (uint32_t)hook_mm_get_fw_version;
    SRAM_KE_EVT_HDLR[6].func = hook_tbtt_evt;
    SRAM_RXU_FRM_HANDLE_FN = (uint32_t)hook_rxu_ind;

    void *msg = rom_ke_msg_alloc(MM_GET_FW_VERSION_REQ, TASK_MM, TASK_API, 0);
    if (msg) {
        rom_ke_msg_send(msg);
    }

    return 0xC0DE0003;
}
