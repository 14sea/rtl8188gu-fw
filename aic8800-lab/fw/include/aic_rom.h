#ifndef AIC_ROM_H
#define AIC_ROM_H

#include <stdint.h>
#include <stddef.h>

/* ROM Kernel APIs (AIC8800DC ROM1, verified by disassembly) */
typedef void *(*ke_msg_alloc_fn)(uint16_t id, uint16_t dest_id, uint16_t src_id, uint16_t param_len);
typedef void  (*ke_msg_send_fn)(const void *param_ptr);
typedef void  (*ke_evt_set_fn)(uint32_t event);
typedef void  (*ke_evt_clear_fn)(uint32_t event);
typedef void  (*co_list_push_back_fn)(void *list, void *hdr);
typedef void *(*co_list_pop_front_fn)(void *list);

#define rom_ke_msg_alloc     ((ke_msg_alloc_fn)0x00034811)
#define rom_ke_msg_send      ((ke_msg_send_fn)0x00034871)
#define rom_ke_evt_set       ((ke_evt_set_fn)0x00034fe9)
#define rom_ke_evt_clear     ((ke_evt_clear_fn)0x00035031)
#define rom_co_list_push_back ((co_list_push_back_fn)0x0003512d)
#define rom_co_list_pop_front ((co_list_pop_front_fn)0x000351b5)

/* Task IDs */
#define TASK_MM    0
#define TASK_DBG   1
#define TASK_SCAN  2
#define TASK_SCANU 4
#define TASK_ME    5
#define TASK_SM    6
#define TASK_APM   7
#define TASK_API   13

/* Common Message IDs */
#define MM_RESET_REQ            0x0000
#define MM_VERSION_REQ          0x0004
#define MM_ADD_IF_REQ           0x0006
#define MM_GET_FW_VERSION_REQ   0x0080
#define ME_SET_CONTROL_PORT_REQ 0x1404
#define ME_STA_ADD_REQ          0x1407

/* SRAM Dispatch Tables */
struct ke_evt_tag {
    void (*func)(int);
    int param;
};

#define SRAM_KE_EVT_HDLR    ((volatile struct ke_evt_tag *)0x00110AEC)
#define SRAM_RXU_FRM_HANDLE_FN (*(volatile uint32_t *)0x00110680)
#define SRAM_DBG_FW_VER_FN  (*(volatile uint32_t *)0x00110AC8)

#define ROM_ORIG_RXU_FRM_HANDLE ((int (*)(uint32_t))0x00040A19)
#define ROM_ORIG_FW_VER_FN  ((int (*)(uint16_t, const void *, uint16_t, uint16_t))0x0002BB29)
#define ROM_ORIG_KE_TIMER   ((void (*)(int))0x00036E35)
#define ROM_ORIG_TBTT       ((void (*)(int))0x0002A521)

#define SRAM_TXDESC_FREE_LIST ((void *)0x00114CB4)
#define SRAM_STA_INFO_TAB     ((volatile uint8_t *)0x00179000)
#define STA_INFO_STRIDE       0x278
#define SRAM_VIF_INFO_TAB     ((volatile uint8_t *)0x0017E8E0)
#define VIF_INFO_STRIDE       0x528
#define VIF_TX_LIST(vif, ac)  ((void *)(0x0017E8E0 + ((((uint32_t)(vif) * 0xA5U + (uint32_t)(ac) + 0x9AU) << 3))))
#define VIF_MGMT_TX_LIST(vif) ((void *)(0x0017E8E0 + (uint32_t)(vif) * VIF_INFO_STRIDE + 0x520U))

struct __attribute__((packed)) aic_hostdesc {
    uint16_t packet_len;
    uint16_t flags_ext;
    uint32_t status_desc_addr;
    uint8_t  eth_dest_addr[6];
    uint8_t  eth_src_addr[6];
    uint16_t ethertype;
    uint8_t  ac;
    uint8_t  tid;
    uint8_t  vif_idx;
    uint8_t  staid;
    uint16_t flags;
};

struct fw_status_t {
    uint32_t magic;
    uint32_t boot_count;
    uint32_t hook_hits;
    uint32_t last_msgid;
    uint32_t last_dest;
    uint32_t last_src;
    uint32_t rx_pkts;
    uint32_t tx_pkts;
    uint32_t rx_arp;
    uint32_t rx_ip;
    uint32_t tx_drop;
    uint32_t dhcp_leases;
    uint32_t bcmc_staid;
    uint32_t rx_hook_hits;
    uint32_t dbg_rx_off;
    uint32_t dbg_rx_len;
    uint32_t dbg_dma[4];
    uint32_t dbg_frm[4];
    uint32_t rx_auth;
    uint32_t rx_assoc;
    uint32_t rx_probe;          /* probe requests for this network (wildcard or our SSID) */
    uint32_t tx_probe_resp;
    uint32_t dns;               /* portal.c: DNS answers sent */
    uint32_t http;              /* portal.c: HTTP requests */
    uint32_t page;              /* portal.c: game pages sent */
    uint32_t scores;            /* portal.c: scores that got into a list */
};

/* The access point. The host (load_fw_xip.py) starts it with the same SSID and channel; the firmware uses
   them in its probe responses. AP_MAC is the BSSID that load_fw_xip.py gives to MM_ADD_IF. */
#define AP_SSID     "Dongle-Arcade"
#define AP_CHANNEL  6
#define AP_MAC      { 0x02, 0x88, 0x00, 0xDC, 0xAB, 0xCD }

/* Safely in 0x00160000..0x00178FFF free SRAM (below sta_info_tab @ 0x00179000) */
#ifndef FW_STATUS   /* test/portal_test.c puts it in ordinary memory */
#define FW_STATUS ((volatile struct fw_status_t *)0x0016F000)
#endif

static inline uint32_t irq_save(void) {
    uint32_t pm;
    __asm__ volatile ("mrs %0, primask\n\tcpsid i" : "=r" (pm) :: "memory");
    return pm;
}

static inline void irq_restore(uint32_t pm) {
    if (!(pm & 1U)) {
        __asm__ volatile ("cpsie i" ::: "memory");
    }
}

#endif
