/* portal_test: FW_STATUS in ordinary memory (the firmware has it at 0x0016F000) */
#include <stdint.h>
extern uint32_t host_status_mem[];
#define FW_STATUS ((volatile struct fw_status_t *)host_status_mem)
