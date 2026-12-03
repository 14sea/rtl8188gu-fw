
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
#define PO(st, fld) printf("  %-20s off=%3zu sz=%zu\n", #fld, offsetof(struct st, fld), sizeof(((struct st *)0)->fld))
int main(void) {
    printf("TASK_SCANU=%d TASK_RXU=%d\n", TASK_SCANU, TASK_RXU);
    printf("SCANU_START_REQ=0x%04x SCANU_START_CFM=0x%04x SCANU_RESULT_IND=0x%04x\n",
           SCANU_START_REQ, SCANU_START_CFM, SCANU_RESULT_IND);

    printf("\nSTRUCT scanu_start_req (%zu):\n", sizeof(struct scanu_start_req));
    PO(scanu_start_req, chan);
    PO(scanu_start_req, ssid);
    PO(scanu_start_req, bssid);
    PO(scanu_start_req, add_ies);
    PO(scanu_start_req, add_ie_len);
    PO(scanu_start_req, vif_idx);
    PO(scanu_start_req, chan_cnt);
    PO(scanu_start_req, ssid_cnt);
    PO(scanu_start_req, no_cck);
    PO(scanu_start_req, duration);

    printf("\nSTRUCT scanu_result_ind (%zu):\n", sizeof(struct scanu_result_ind));
    PO(scanu_result_ind, length);
    PO(scanu_result_ind, framectrl);
    PO(scanu_result_ind, center_freq);
    PO(scanu_result_ind, band);
    PO(scanu_result_ind, sta_idx);
    PO(scanu_result_ind, inst_nbr);
    PO(scanu_result_ind, rssi);
    printf("  payload off=%zu\n", offsetof(struct scanu_result_ind, payload));
    return 0;
}
