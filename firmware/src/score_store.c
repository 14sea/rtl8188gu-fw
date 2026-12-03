/*
 * RTL8188GU (Ameba-Z) SDK firmware, access point with games (ap_portal.c): the high score lists, kept in the flash
 * so that they are still there after the power was off.
 *
 * Score sector: flash SCORE_SECTOR (0x7000, 4 KB, not used by the boot loader and the vendor firmware; the
 * network bridge firmware kept its WiFi configuration there). It is a log of SCORE_SLOTS records of 16 bytes:
 *   +0 tag 0x5C  +1 game (0 or 1)  +2 name (6 bytes, filled with 0)  +8 score  +12 check word of the bytes 0..11
 * A score that gets into a list (the best SCORE_TOP of each game) goes into the list in RAM at once. score_flush()
 * writes the entries that are not in the flash yet, each as one record in the first free slot: program
 * operations only. ap_portal.c calls score_flush() at most once each 30 s, so a client cannot make the
 * dongle write the flash for each request; a score of the last 30 s before a power cut is lost.
 * At the start the lists are made again from all the good records. A record with a wrong check word (a write
 * that the power cut stopped) is not used and its slot stays as it is.
 * When no slot is free: erase the sector and write the lists again as records (SCORE_GAMES * SCORE_TOP at most).
 * If the power goes off in that moment the scores can be lost; nothing else is in this sector.
 * At most SCORE_ERASES erases after each start: then the lists stay in RAM only, until the next start. With
 * 256 slots and at most 10 records in each flush, an erase comes at most each 13 minutes (about 100 000
 * erases make the sector useless).
 *
 * This is the only code of the access point firmware that erases flash: one call, FLASH_EraseXIP(EraseSector,
 * SCORE_SECTOR), with constant arguments. Check them in the disassembly after each build (EraseSector is 2; a
 * wrong first argument erases a 64 KB block or the full chip).
 *
 * HOST_TEST: the same code with a flash made of RAM, for the test program on the computer (ota2/score_test.c).
 */
#ifdef HOST_TEST
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
#define EraseSector 2
extern u8 host_flash[];
extern void FLASH_TxData12BXIP(u32 addr, u8 len, u8 *data);
extern void FLASH_EraseXIP(u32 type, u32 addr);
#define FLASH_XIP(off) (host_flash + (off))
#else
#include "ameba_soc.h"
#include <stdio.h>
#include <string.h>
#define FLASH_XIP(off) ((const u8 *)(0x08000000 + (off)))
#endif

#define SCORE_SECTOR 0x7000
#define SCORE_SLOTS  256
#define SCORE_GAMES  2
#define SCORE_TOP    5
#define SCORE_TAG    0x5C
#define SCORE_ERASES 16         /* erases after each start, at most */

struct score_rec {              /* 16 bytes */
	u8 tag;
	u8 game;
	char name[6];
	u32 value;
	u32 check;
};

struct score {
	char name[7];
	u8 stored;              /* 1: this entry is in the flash */
	u32 value;
};

static struct score top[SCORE_GAMES][SCORE_TOP];
static int next_slot = SCORE_SLOTS;     /* the first slot after the last one that is not blank; SCORE_SLOTS: full */
static int erases_left;

static u32 rec_check(const struct score_rec *r)
{
	const u8 *p = (const u8 *)r;
	u32 h = 0x811C9DC5, i;

	for (i = 0; i < 12; i++)
		h = (h ^ p[i]) * 0x01000193;
	return h;
}

static void rec_make(struct score_rec *r, int game, const struct score *s)
{
	memset(r, 0, sizeof(*r));
	r->tag = SCORE_TAG;
	r->game = (u8)game;
	strncpy(r->name, s->name, sizeof(r->name));
	r->value = s->value;
	r->check = rec_check(r);
}

/* put a score in its list; return 1 if it got in */
static int top_insert(int game, const char *name, u32 value)
{
	struct score *t = top[game];
	int i, j;

	for (i = 0; i < SCORE_TOP && t[i].name[0] && t[i].value >= value; i++)
		;
	if (i == SCORE_TOP)
		return 0;
	for (j = SCORE_TOP - 1; j > i; j--)
		t[j] = t[j - 1];
	memset(&t[i], 0, sizeof(t[i]));
	strncpy(t[i].name, name, sizeof(t[i].name) - 1);
	t[i].value = value;
	return 1;
}

/* noinline: firmware/audit.sh accepts the flash write call only in a short list of functions */
static __attribute__((noinline)) void slot_write(int slot, const struct score_rec *r)
{
	int i;

	if (slot < 0 || slot >= SCORE_SLOTS)
		return;
	for (i = 0; i < 4; i++)
		FLASH_TxData12BXIP(SCORE_SECTOR + 16 * slot + 4 * i, 4, (u8 *)r + 4 * i);
}

/* no free slot: start the sector again with only the records of the lists (noinline: one erase call) */
static __attribute__((noinline)) void compact(void)
{
	struct score_rec r;
	int g, i;

	FLASH_EraseXIP(EraseSector, SCORE_SECTOR);
	next_slot = 0;
	for (g = 0; g < SCORE_GAMES; g++)
		for (i = 0; i < SCORE_TOP && top[g][i].name[0]; i++) {
			rec_make(&r, g, &top[g][i]);
			slot_write(next_slot++, &r);
			top[g][i].stored = 1;
		}
}

/* at the start: make the lists from the records in the flash */
void score_load(void)
{
	struct score_rec r;
	char name[7];
	int i, j, last = -1;

	memset(top, 0, sizeof(top));
	for (i = 0; i < SCORE_SLOTS; i++) {
		memcpy(&r, FLASH_XIP(SCORE_SECTOR + 16 * i), sizeof(r));
		for (j = 0; j < 16 && ((const u8 *)&r)[j] == 0xFF; j++)
			;
		if (j == 16)
			continue;               /* blank */
		last = i;
		if (r.tag != SCORE_TAG || r.game >= SCORE_GAMES || r.check != rec_check(&r))
			continue;
		memcpy(name, r.name, 6);
		name[6] = 0;
		for (j = 0; name[j]; j++)       /* the same rule as for a new name: letters and digits */
			if (!((name[j] >= '0' && name[j] <= '9') || (name[j] >= 'A' && name[j] <= 'Z') ||
			      (name[j] >= 'a' && name[j] <= 'z')))
				break;
		if (!name[0] || name[j])
			continue;
		top_insert(r.game, name, r.value);
	}
	for (i = 0; i < SCORE_GAMES; i++)
		for (j = 0; j < SCORE_TOP; j++)
			top[i][j].stored = 1;
	next_slot = last + 1;
	erases_left = SCORE_ERASES;
}

/* a new score (the name has 1 to 6 letters or digits), in RAM only; return 1 if it got into its list */
int score_add(int game, const char *name, u32 value)
{
	if (game < 0 || game >= SCORE_GAMES || !name[0])
		return 0;
	return top_insert(game, name, value);
}

/* write the entries of the lists that are not in the flash yet */
void score_flush(void)
{
	struct score_rec r;
	int g, i;

	for (g = 0; g < SCORE_GAMES; g++)
		for (i = 0; i < SCORE_TOP && top[g][i].name[0]; i++) {
			if (top[g][i].stored)
				continue;
			if (next_slot >= SCORE_SLOTS) {
				if (erases_left <= 0)
					return;         /* RAM only until the next start */
				erases_left--;
				compact();              /* writes all the entries */
				return;
			}
			rec_make(&r, g, &top[g][i]);
			slot_write(next_slot++, &r);
			top[g][i].stored = 1;
		}
}

/* the lists as JSON: [[["NAME",score],...],[...]] */
int score_json(char *p, int max)
{
	int n = 0, g, i;

	n += snprintf(p + n, max - n, "[");
	for (g = 0; g < SCORE_GAMES; g++) {
		n += snprintf(p + n, max - n, "%s[", g ? "," : "");
		for (i = 0; i < SCORE_TOP && top[g][i].name[0]; i++)
			n += snprintf(p + n, max - n, "%s[\"%s\",%u]", i ? "," : "", top[g][i].name,
				      (unsigned int)top[g][i].value);
		n += snprintf(p + n, max - n, "]");
	}
	n += snprintf(p + n, max - n, "]");
	return n;
}
