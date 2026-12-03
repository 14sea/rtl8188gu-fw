/* portal_test: the firmware's arch header, with lwIP's assertions on (the firmware has them off) */
#include "../../../include/arch/cc.h"
#include <stdio.h>
#include <stdlib.h>
#define SSIZE_MAX LONG_MAX   /* the system has ssize_t: lwIP must not define it again */
#include <limits.h>
#undef LWIP_PLATFORM_ASSERT
#define LWIP_PLATFORM_ASSERT(x) do { fprintf(stderr, "lwIP assertion: %s (%s:%d)\n", x, __FILE__, __LINE__); abort(); } while (0)
