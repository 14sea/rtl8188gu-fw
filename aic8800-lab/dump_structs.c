
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

#define _LINUX_VERSION_H
#define _LINUX_TYPES_H
#define _LINUX_BITS_H
#define _LINUX_BITOPS_H
#define LINUX_VERSION_CODE 0x050f00
#define KERNEL_VERSION(a,b,c) (((a)<<16)+((b)<<8)+(c))
#define BIT(n) (1U << (n))
#define CONFIG_RWNX_FULLMAC
#define __packed __attribute__((packed))

#include "lmac_msg.h"

#define PO(st, fld) printf("  %-24s off=%3zu sz=%zu\n", #fld, offsetof(struct st, fld), sizeof(((struct st *)0)->fld))

int main(void) {
    printf("IDS:\n");
    printf("  TASK_MM=%d TASK_DBG=%d TASK_ME=%d TASK_APM=%d\n", TASK_MM, TASK_DBG, TASK_ME, TASK_APM);
    printf("  MM_RESET_REQ=0x%04x MM_RESET_CFM=0x%04x\n", MM_RESET_REQ, MM_RESET_CFM);
    printf("  MM_START_REQ=0x%04x MM_START_CFM=0x%04x\n", MM_START_REQ, MM_START_CFM);
    printf("  MM_VERSION_REQ=0x%04x MM_VERSION_CFM=0x%04x\n", MM_VERSION_REQ, MM_VERSION_CFM);
    printf("  MM_ADD_IF_REQ=0x%04x MM_ADD_IF_CFM=0x%04x\n", MM_ADD_IF_REQ, MM_ADD_IF_CFM);
    printf("  MM_SET_VIF_STATE_REQ=0x%04x MM_SET_VIF_STATE_CFM=0x%04x\n", MM_SET_VIF_STATE_REQ, MM_SET_VIF_STATE_CFM);
    printf("  MM_SET_RF_CONFIG_REQ=0x%04x MM_SET_RF_CALIB_REQ=0x%04x\n", MM_SET_RF_CONFIG_REQ, MM_SET_RF_CALIB_REQ);
    printf("  MM_SET_TXPWR_IDX_LVL_REQ=0x%04x MM_SET_TXPWR_OFST_REQ=0x%04x\n", MM_SET_TXPWR_IDX_LVL_REQ, MM_SET_TXPWR_OFST_REQ);
    printf("  MM_SET_STACK_START_REQ=0x%04x MM_SET_STACK_START_CFM=0x%04x\n", MM_SET_STACK_START_REQ, MM_SET_STACK_START_CFM);
    printf("  MM_GET_FW_VERSION_REQ=0x%04x MM_GET_FW_VERSION_CFM=0x%04x\n", MM_GET_FW_VERSION_REQ, MM_GET_FW_VERSION_CFM);
    printf("  ME_CONFIG_REQ=0x%04x ME_CONFIG_CFM=0x%04x\n", ME_CONFIG_REQ, ME_CONFIG_CFM);
    printf("  ME_CHAN_CONFIG_REQ=0x%04x ME_CHAN_CONFIG_CFM=0x%04x\n", ME_CHAN_CONFIG_REQ, ME_CHAN_CONFIG_CFM);
    printf("  APM_START_REQ=0x%04x APM_START_CFM=0x%04x\n", APM_START_REQ, APM_START_CFM);
    printf("  APM_SET_BEACON_IE_REQ=0x%04x APM_SET_BEACON_IE_CFM=0x%04x\n", APM_SET_BEACON_IE_REQ, APM_SET_BEACON_IE_CFM);

    printf("\nSTRUCT mm_set_stack_start_req (%zu):\n", sizeof(struct mm_set_stack_start_req));
    PO(mm_set_stack_start_req, is_stack_start);
    PO(mm_set_stack_start_req, efuse_valid);
    PO(mm_set_stack_start_req, set_vendor_info);
    PO(mm_set_stack_start_req, fwtrace_redir);

    printf("\nSTRUCT mm_start_req (%zu):\n", sizeof(struct mm_start_req));
    PO(mm_start_req, phy_cfg);
    PO(mm_start_req, uapsd_timeout);
    PO(mm_start_req, lp_clk_accuracy);

    printf("\nSTRUCT mm_add_if_req (%zu):\n", sizeof(struct mm_add_if_req));
    PO(mm_add_if_req, type);
    PO(mm_add_if_req, addr);
    PO(mm_add_if_req, p2p);

    printf("\nSTRUCT me_config_req (%zu):\n", sizeof(struct me_config_req));
    PO(me_config_req, ht_cap);
    PO(me_config_req, vht_cap);
    PO(me_config_req, he_cap);
    PO(me_config_req, tx_lft);
    PO(me_config_req, phy_bw_max);
    PO(me_config_req, ht_supp);
    PO(me_config_req, vht_supp);
    PO(me_config_req, he_supp);
    PO(me_config_req, he_ul_on);
    PO(me_config_req, ps_on);
    PO(me_config_req, ant_div_on);
    PO(me_config_req, dpsm);

    printf("\nSTRUCT me_chan_config_req (%zu):\n", sizeof(struct me_chan_config_req));
    PO(me_chan_config_req, chan2G4);
    PO(me_chan_config_req, chan5G);
    PO(me_chan_config_req, chan2G4_cnt);
    PO(me_chan_config_req, chan5G_cnt);
    printf("  sizeof(mac_chan_def)=%zu\n", sizeof(struct mac_chan_def));

    printf("\nSTRUCT apm_set_bcn_ie_req (%zu):\n", sizeof(struct apm_set_bcn_ie_req));
    PO(apm_set_bcn_ie_req, vif_idx);
    PO(apm_set_bcn_ie_req, bcn_ie_len);
    PO(apm_set_bcn_ie_req, bcn_ie);

    printf("\nSTRUCT apm_start_req (%zu):\n", sizeof(struct apm_start_req));
    PO(apm_start_req, basic_rates);
    PO(apm_start_req, chan);
    PO(apm_start_req, center_freq1);
    PO(apm_start_req, center_freq2);
    PO(apm_start_req, ch_width);
    PO(apm_start_req, bcn_addr);
    PO(apm_start_req, bcn_len);
    PO(apm_start_req, tim_oft);
    PO(apm_start_req, bcn_int);
    PO(apm_start_req, flags);
    PO(apm_start_req, ctrl_port_ethertype);
    PO(apm_start_req, tim_len);
    PO(apm_start_req, vif_idx);
    return 0;
}
