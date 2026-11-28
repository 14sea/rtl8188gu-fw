#!/usr/bin/env python3
"""Make src/game_page.c for the SDK project from the game page (firmware/src/game.html).

  mk_game_page.py GAME.html OUT.c

The page goes into the firmware as one constant array in the flash (the access point firmware, ap_portal.c,
sends it as it is). Lines are stripped of the spaces at their start to save some bytes.
"""
import sys

src = open(sys.argv[1], encoding="utf-8").read()
page = "\n".join(l.strip() for l in src.splitlines() if l.strip()).encode("utf-8")
out = ["/* made by ota2/mk_game_page.py from game.html: do not edit */",
       "const unsigned int game_page_len = %d;" % len(page),
       "const unsigned char game_page[] = {"]
for i in range(0, len(page), 20):
    out.append("\t" + ",".join("%d" % b for b in page[i:i + 20]) + ",")
out.append("};")
open(sys.argv[2], "w").write("\n".join(out) + "\n")
print("%s: %d bytes" % (sys.argv[2], len(page)))
