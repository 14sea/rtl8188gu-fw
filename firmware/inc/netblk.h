/* Blocks from the read-only sector server over HTTPS (src/netblk.c). */
#ifndef NETBLK_H
#define NETBLK_H

#define NETBLK_MAX_SECTORS 8        /* 4096 bytes in one request */

struct netblk_stat {
	u32 sectors;        /* size of the image (512-byte sectors), from GET /info */
	u32 opens;          /* connections started */
	u32 open_ms;        /* time of the last good open (TCP, handshake, /info) */
	u32 verify;         /* certificate check flags of the last handshake (0 = good) */
	u32 reads;          /* good block requests */
	u32 read_bytes;
	u32 read_ms;        /* time in good block requests */
	u32 errors;         /* failed block requests */
	int last_error;     /* polarssl error code or HTTP status of the last failure */
	u32 min_heap;       /* smallest free heap seen in an allocation of the TLS library */
};

extern struct netblk_stat netblk_stat;

int netblk_open(void);
int netblk_read(u32 sector, u32 count, u8 *dst);
void netblk_close(void);

#endif
