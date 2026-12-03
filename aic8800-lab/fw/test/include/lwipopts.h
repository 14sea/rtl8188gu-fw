/* portal_test: the firmware's lwIP options, and loopback so that the test client and the portal can use one stack */
#include "../../include/lwipopts.h"
#define LWIP_NETIF_LOOPBACK         1
#undef  MEM_ALIGNMENT
#define MEM_ALIGNMENT               8       /* the computer is 64-bit; the chip uses 4 */
#define LWIP_HAVE_LOOPIF            0
#define LWIP_LOOPBACK_MAX_PBUFS     0
#undef  MEMP_NUM_TCP_PCB
#define MEMP_NUM_TCP_PCB            24      /* the test clients use the same stack as the portal */
