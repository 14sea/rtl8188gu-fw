/*
 * Test of src/score_store.c (the high score log in the flash) on the computer:
 *   gcc -O2 -Wall -DHOST_TEST -I. -o score_test score_test.c && ./score_test
 * (give the path of score_store.c with -DSTORE='"path"')
 * The flash is an array: a program operation can only clear bits, an erase sets one sector to 0xFF.
 * score_add() changes the lists in RAM only; score_flush() writes them (the firmware calls it each 30 s).
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
u8 host_flash[0x10000];
static long writes, erases, bad;
static long cut_after = -1;             /* the power goes off after this number of word writes */
static int power_off;
void FLASH_TxData12BXIP(u32 addr, u8 len, u8 *data)
{
	if (power_off) return;
	if (addr < 0x7000 || addr + len > 0x8000 || len != 4 || (addr & 3)) { bad++; return; }
	if (cut_after == 0) { power_off = 1; return; }
	if (cut_after > 0) cut_after--;
	for (u32 i = 0; i < len; i++) host_flash[addr + i] &= data[i];
	writes++;
}
void FLASH_EraseXIP(u32 type, u32 addr)
{
	if (power_off) return;
	if (type != 2 || addr != 0x7000) { bad++; return; }
	memset(host_flash + 0x7000, 0xff, 0x1000);
	erases++;
}
#ifndef STORE
#define STORE "score_store.c"
#endif
#include STORE

/* reference: lists made from scratch from a list of (game, name, value) in order */
struct ev { int g; char n[7]; u32 v; };
static struct ev log_[100000]; static int nlog;
static void ref_json(char *out, int upto)
{
	struct score t[SCORE_GAMES][SCORE_TOP]; memset(t, 0, sizeof t);
	for (int k = 0; k < upto; k++) {
		struct score *l = t[log_[k].g]; int i, j;
		for (i = 0; i < SCORE_TOP && l[i].name[0] && l[i].value >= log_[k].v; i++) ;
		if (i == SCORE_TOP) continue;
		for (j = SCORE_TOP - 1; j > i; j--) l[j] = l[j - 1];
		memset(&l[i], 0, sizeof l[i]); strcpy(l[i].name, log_[k].n); l[i].value = log_[k].v;
	}
	int n = 0; n += sprintf(out + n, "[");
	for (int g = 0; g < SCORE_GAMES; g++) { n += sprintf(out + n, "%s[", g ? "," : "");
		for (int i = 0; i < SCORE_TOP && t[g][i].name[0]; i++) n += sprintf(out + n, "%s[\"%s\",%u]", i ? "," : "", t[g][i].name, t[g][i].value);
		n += sprintf(out + n, "]"); }
	sprintf(out + n, "]");
}
static void rnd_name(char *n) { int l = 1 + rand() % 6; for (int i = 0; i < l; i++) n[i] = "ABCxyz019"[rand() % 9]; n[l] = 0; }
static int fail(const char *m, const char *a, const char *b) { printf("FAIL %s\n  got  %s\n  want %s\n", m, a, b); return 1; }

int main(void)
{
	char a[600], b[600];
	srand(3);
	/* 1. normal life with many restarts and several compactions */
	memset(host_flash, 0xff, sizeof host_flash); score_load();
	for (int k = 0; k < 20000; k++) {
		struct ev *e = &log_[nlog]; e->g = rand() % 2; rnd_name(e->n);
		e->v = (k % 3 == 0) ? (u32)k * 5 + rand() % 7 : rand() % 1000;      /* many of them are new best scores */
		score_add(e->g, e->n, e->v); nlog++;
		if (rand() % 3 == 0) score_flush();
		if (rand() % 50 == 0) { score_flush(); score_load(); }          /* power off and on, after a flush */
		if (k % 500 == 0 || k == 19999) { score_json(a, sizeof a); ref_json(b, nlog); if (strcmp(a, b)) return fail("lists after adds", a, b);
			score_flush(); score_load(); score_json(a, sizeof a); if (strcmp(a, b)) return fail("lists after a restart", a, b); }
	}
	printf("1. 20000 scores with restarts: lists equal to the reference; %ld word writes, %ld erases (compactions)\n", writes, erases);
	/* 2. the power goes off in the middle of a write or of a compaction: after the restart the lists must be
	 *    those of a set of scores that were really given (no invented entry), and new scores must work */
	long cuts = 0, lost = 0;
	for (int t = 0; t < 3000; t++) {
		memset(host_flash, 0xff, sizeof host_flash); score_load(); nlog = 0; power_off = 0; cut_after = -1;
		int n = 5 + rand() % 400, cut_at = rand() % n;
		for (int k = 0; k < n; k++) {
			struct ev *e = &log_[nlog]; e->g = rand() % 2; rnd_name(e->n); e->v = (u32)k * 3 + rand() % 5;
			if (k == cut_at) cut_after = rand() % 60;       /* some word writes later the power goes off */
			score_add(e->g, e->n, e->v); nlog++;
			score_flush();                                  /* the worst case: a flush after each score */
			if (power_off) break;
		}
		if (power_off) cuts++;
		int given = nlog; power_off = 0; cut_after = -1;
		score_load(); score_json(a, sizeof a);
		/* each entry after the restart must be one of the scores that were given */
		for (int g = 0; g < SCORE_GAMES; g++) for (int i = 0; i < SCORE_TOP && top[g][i].name[0]; i++) {
			int ok = 0; for (int k = 0; k < given; k++) if (log_[k].g == g && log_[k].v == top[g][i].value && !strcmp(log_[k].n, top[g][i].name)) ok = 1;
			if (!ok) { printf("FAIL: invented entry %s %u after a power cut\n", top[g][i].name, top[g][i].value); return 1; }
		}
		ref_json(b, given); if (strcmp(a, b)) lost++;
		/* new scores after the cut */
		score_add(0, "NEW", 4000000); score_flush(); score_load(); score_json(a, sizeof a);
		if (!strstr(a, "[\"NEW\",4000000]")) return fail("a score after a power cut is not kept", a, "");
	}
	printf("2. 3000 lives with a power cut (%ld cuts took effect): no invented entry, new scores are kept; lists not complete after the cut in %ld cases\n", cuts, lost);
	/* 3. garbage in the sector */
	for (int t = 0; t < 3000; t++) {
		for (int i = 0x7000; i < 0x8000; i++) host_flash[i] = (t & 1) ? rand() : (rand() | rand());
		if (t % 4 == 0) memset(host_flash + 0x7000, 0, rand() % 0x1000);
		score_load(); score_json(a, sizeof a);
		for (char *p = a; *p; p++) if (!strchr("[],\"0123456789", *p) && !((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z'))) return fail("bad character in the JSON from garbage", a, "");
		score_add(1, "OK", 4000000 + t); score_flush(); score_load(); score_json(a, sizeof a);
		char w[40]; sprintf(w, "[\"OK\",%d]", 4000000 + t); if (!strstr(a, w)) return fail("a score after garbage is not kept", a, w);
	}
	printf("3. 3000 sectors of garbage: no bad text, new scores are kept\n");
	/* 4. scores that are not flushed do not go to the flash; a flood of scores gets at most SCORE_ERASES erases
	 *    after each start, then the lists stay in RAM only */
	memset(host_flash, 0xff, sizeof host_flash); score_load();
	long w0 = writes, e0 = erases;
	for (int k = 0; k < 50; k++) score_add(k % 2, "RAM", 1000 + k);
	if (writes != w0) { printf("FAIL: score_add wrote to the flash\n"); return 1; }
	score_load(); score_json(a, sizeof a);
	if (strcmp(a, "[[],[]]")) return fail("scores that were not flushed are in the flash", a, "[[],[]]");
	for (int k = 0; k < 100000; k++) { score_add(k % 2, "FLOOD", 2000 + k); score_flush(); }
	if (erases - e0 != SCORE_ERASES) { printf("FAIL: %ld erases in one start, expected %d\n", erases - e0, SCORE_ERASES); return 1; }
	score_json(a, sizeof a);
	if (!strstr(a, "[\"FLOOD\",101999]")) return fail("the RAM list after the erase limit", a, "FLOOD 101999 first");
	w0 = writes; score_add(0, "LATE", 900000); score_flush();
	if (writes != w0) { printf("FAIL: a write after the erase limit\n"); return 1; }
	score_load();                                       /* next start: the limit starts again */
	score_add(0, "NEXT", 900001); score_flush(); score_load(); score_json(a, sizeof a);
	if (!strstr(a, "[\"NEXT\",900001]")) return fail("a score after the next start is not kept", a, "NEXT 900001");
	printf("4. no flash write before a flush; a flood of 100000 scores: %d erases, then RAM only; the next start writes again\n", SCORE_ERASES);
	printf("writes or erases outside the score sector, or with wrong arguments: %ld\n", bad);
	return bad != 0;
}
