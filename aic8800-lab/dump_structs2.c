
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
    printf("STRUCT mm_set_rf_config_req (%zu):\n", sizeof(struct mm_set_rf_config_req));
    PO(mm_set_rf_config_req, table_sel);
    PO(mm_set_rf_config_req, table_ofst);
    PO(mm_set_rf_config_req, table_num);
    PO(mm_set_rf_config_req, deft_page);
    PO(mm_set_rf_config_req, data);

    printf("\nSTRUCT mm_set_rf_calib_req (%zu):\n", sizeof(struct mm_set_rf_calib_req));
    PO(mm_set_rf_calib_req, cal_cfg_24g);
    PO(mm_set_rf_calib_req, cal_cfg_5g);
    PO(mm_set_rf_calib_req, param_alpha);
    PO(mm_set_rf_calib_req, bt_calib_en);
    PO(mm_set_rf_calib_req, bt_calib_param);
    PO(mm_set_rf_calib_req, xtal_cap);
    PO(mm_set_rf_calib_req, xtal_cap_fine);

    printf("\nSTRUCT mm_set_vif_state_req (%zu):\n", sizeof(struct mm_set_vif_state_req));
    PO(mm_set_vif_state_req, aid);
    PO(mm_set_vif_state_req, active);
    PO(mm_set_vif_state_req, inst_nbr);

    printf("\nSTRUCT mm_get_mac_addr_req (%zu)\n", sizeof(struct mm_get_mac_addr_req));
    printf("STRUCT mm_version_cfm (%zu):\n", sizeof(struct mm_version_cfm));
    PO(mm_version_cfm, version_lmac);
    PO(mm_version_cfm, version_machw_1);
    PO(mm_version_cfm, version_machw_2);
    PO(mm_version_cfm, version_phy_1);
    PO(mm_version_cfm, version_phy_2);
    PO(mm_version_cfm, features);
    PO(mm_version_cfm, max_sta_nb);
    PO(mm_version_cfm, max_vif_nb);

    printf("\nSTRUCT mac_htcapability (%zu):\n", sizeof(struct mac_htcapability));
    PO(mac_htcapability, ht_capa_info);
    PO(mac_htcapability, a_mpdu_param);
    PO(mac_htcapability, mcs_rate);
    PO(mac_htcapability, ht_extended_capa);
    PO(mac_htcapability, tx_beamforming_capa);
    PO(mac_htcapability, asel_capa);
    return 0;
}
