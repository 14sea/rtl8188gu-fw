#!/usr/bin/env python3
"""
Examine the disassembly of a build for the operations that can make the dongle useless.
  python3 firmware/audit.py application.asm [application.axf]
(firmware/audit.sh calls this; build.sh calls audit.sh after each build.)

The dongle has no debug port. A write to the wrong flash address, an erase with a wrong argument or a write to the
eFUSE cannot be repaired. This script stops with an error if it finds one of these:

1. A call to a dangerous function from any function that is not itself on the dangerous list. Dangerous: the
   flash functions that our code must not use (FLASH_EreaseDwordsXIP erases flash 0x8000, the start of the vendor
   firmware, as scratch; OTA_Change writes the select word at 0x9004; 256-byte writes, status register writes,
   security register writes), the flash and OTA functions of the SDK's HAL, and all eFUSE write functions.
   A dangerous function that only other dangerous functions call is dead code: it is in the library but nothing
   starts it.
2. The address of a dangerous function (also a ROM function, from the symbols of the .axf) or of the two flash
   write functions that we use, in the literal data of a function: a call through a pointer.
   FLASH_EraseXIP and FLASH_TxData12BXIP hold the ROM addresses of FLASH_Erase and FLASH_TxData12B: they may
   (also FLASH_DeepPowerDownXIP, see LITERAL_OK).
3. A call of FLASH_TxData12BXIP from a function that is not in WRITERS. Each writer checks its address itself
   (flash_word: the result sector; slot_write: the score sector; arm_mark_good: the S half of 0x3000;
   wifi_cfg_set: the configuration sector), or has a constant address (sele_program: 0x5004, see 5).
4. A call of FLASH_EraseXIP from a function that is not in ERASERS, more than one erase call, or an erase call
   where the last value put in r0 is not the constant 2 (one sector) or the last value put in r1 is not the
   constant 0x7000. "Last value": the instruction before the call that sets the register, with no call and no
   branch target between them (a branch target means another path to the call).
5. A write in sele_program where r0 (the address) is not the constant 0x5004.
6. The SDK's rtw_efuse_boot_write in the build (sdk.patch removes it: it can burn a random MAC).
Not found by this script: calls through a pointer that the code computes (blx rN) with an address that is not
in the literal data; the source review must cover those.
"""
import os
import re
import shutil
import subprocess
import sys

WRITERS = {"flash_word", "sele_program", "arm_mark_good", "slot_write", "wifi_cfg_set"}
ERASERS = {"compact", "erase_sector"}
TRUSTED = {"FLASH_EraseXIP", "FLASH_TxData12BXIP"}      # library wrappers of the ROM functions
# library functions that may hold the ROM addresses of dangerous flash functions: the two wrappers above, and
# FLASH_DeepPowerDownXIP (sleep modes of the SDK: the flash command "deep power-down", no change of the contents)
LITERAL_OK = TRUSTED | {"FLASH_DeepPowerDownXIP"}
WRITE_FN = "FLASH_TxData12BXIP"
ERASE_FN = "FLASH_EraseXIP"

DANGER = re.compile(r"""^(
    FLASH_(EreaseDwordsXIP|TxData256B|TxData256BXIP|TxData12B|Erase|TxCmd|TxCmdXIP|WriteEn|
           SetStatus|SetStatusXIP|SetStatusBits|SetStatusBitsXIP|EraseSecurityRegXIP|ProgramSecurityRegXIP)
  | OTA_Change | ota_write_ota2_addr | sys_clear_ota_signature | sys_recover_ota_signature
  | update_ota_[A-Za-z0-9_]* | write_ota_addr_to_system_data
  | flash_(erase_[a-z]+|write_word|stream_write|burst_write|set_status|write_protect|set_extend_addr|reset_status)
  | rtw_efuse_boot_write | rtw_config_map_write | rtw_ex_set
  | (?i:[a-z_]*efuse[a-z0-9_]*(write|pg_packet|program|rdp_en|rdp_key|otf_key|jtag_off)[a-z0-9_]*)
)$""", re.X)

FN_HDR = re.compile(r"^([0-9a-f]{8}) <([^>]+)>:$")
INSN = re.compile(r"^\s*([0-9a-f]+):\t[0-9a-f ]+\t(\S+)(?:\t(.*))?$")
TARGET = re.compile(r"^([0-9a-f]+) <([^>+]+)(?:\+0x[0-9a-f]+)?>")
SUFFIX = re.compile(r"(\.(part|constprop|isra|cold|lto_priv)\.\d+)+$")
NOT_DEF = re.compile(r"^(cmp|cmn|tst|teq|str|vstr|push|stm|b|cb|it|nop|pld|dmb|dsb|isb|bkpt|svc|vcmp)")


def base(name):
    """function name without gcc clone suffixes and without the veneer wrapping"""
    name = SUFFIX.sub("", name)
    m = re.match(r"^__(.+)_veneer$", name)
    return m.group(1) if m else name


def is_call(m):
    return m in ("bl", "blx") or m.startswith("bl.") or m.startswith("blx.")


def is_branch(m):
    return m.startswith("b") or m.startswith("cb")


def parse(path):
    funcs, order, cur = {}, [], None
    for line in open(path, errors="replace"):
        line = line.rstrip("\n")
        h = FN_HDR.match(line)
        if h:
            cur = h.group(2)
            if cur not in funcs:
                funcs[cur] = {"addr": int(h.group(1), 16), "insns": []}
                order.append(cur)
            continue
        i = INSN.match(line)
        if i and cur:
            ops = (i.group(3) or "")
            comment = ""
            for sep in ("\t@", " @", "\t;"):
                if sep in ops:
                    ops, comment = ops.split(sep, 1)
                    break
            funcs[cur]["insns"].append((int(i.group(1), 16), i.group(2), ops.strip(), comment.strip()))
    return funcs, order


def rom_symbols(axf):
    nm = os.environ.get("NM")
    if not nm:
        tc = os.environ.get("ARM_GCC_TOOLCHAIN", "")
        cand = os.path.join(tc, "arm-none-eabi-nm") if tc else ""
        nm = cand if cand and os.path.exists(cand) else shutil.which("arm-none-eabi-nm")
    if not nm or not os.path.exists(axf):
        return None
    out = subprocess.run([nm, axf], capture_output=True, text=True, check=True).stdout
    syms = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3:
            syms[p[2]] = int(p[0], 16)
    return syms


def last_value(fn, idx, reg, literals, targets):
    """the constant that the instruction before insns[idx] puts in reg, or None if it is not sure"""
    insns = fn["insns"]
    k = idx
    while True:
        if insns[k][0] in targets:
            return None                     # another path comes to this point
        k -= 1
        if k < 0:
            return None
        addr, m, ops, comment = insns[k]
        if m.startswith("it"):
            return None                     # conditional instructions
        if is_call(m):
            return None                     # a call changes r0-r3
        regs = [r.strip() for r in ops.replace("{", "").replace("}", "").split(",")]
        if m.startswith("pop") or m.startswith("ldm"):
            if reg in regs or any("-" in r for r in regs):
                return None
            continue
        if not regs or regs[0] != reg or NOT_DEF.match(m):
            continue
        if m in ("mov", "movs", "mov.w", "movw", "movs.n", "mov.n"):
            c = re.match(r"^#(-?(0x[0-9a-f]+|\d+))$", regs[1] if len(regs) > 1 else "")
            return int(c.group(1), 0) if c else None
        if m.startswith("ldr") and "[pc" in ops:
            c = re.match(r"^\(?([0-9a-f]+)", comment)
            return literals.get(int(c.group(1), 16)) if c else None
        return None


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    asm = sys.argv[1]
    axf = sys.argv[2] if len(sys.argv) > 2 else re.sub(r"\.asm$", ".axf", asm)
    funcs, order = parse(asm)
    bad = []

    syms = rom_symbols(axf)
    if syms is None:
        sys.exit("AUDIT FAILED: no arm-none-eabi-nm or no %s (set ARM_GCC_TOOLCHAIN or NM)" % axf)
    addrs = {}                              # address without the Thumb bit -> dangerous name
    for name, a in syms.items():
        if DANGER.match(base(name)):
            addrs[a & ~1] = name
    for name, f in funcs.items():
        if DANGER.match(base(name)):
            addrs[f["addr"] & ~1] = name
    pointer_ok = {}                         # the writers we use: as a pointer only in their own veneer
    for name, f in funcs.items():
        if base(name) in TRUSTED and not name.startswith("__"):
            pointer_ok[f["addr"] & ~1] = name

    writes, erases = {}, []
    for name in order:
        f = funcs[name]
        b = base(name)
        danger_fn = bool(DANGER.match(b))
        literals = {}
        targets = set()
        for addr, m, ops, comment in f["insns"]:
            if m == ".word":
                try:
                    literals[addr] = int(ops.split()[0], 0)
                except ValueError:
                    pass
            elif is_branch(m):
                t = TARGET.match(ops.split(",")[-1].strip())
                if t and t.group(2) == name:
                    targets.add(int(t.group(1), 16))
        for idx, (addr, m, ops, comment) in enumerate(f["insns"]):
            if m == ".word" and not danger_fn and b not in LITERAL_OK:
                v = literals.get(addr)
                if v is not None and (v & ~1) in addrs:
                    bad.append("%s: address of %s in its data (%#x)" % (name, addrs[v & ~1], v))
                if v is not None and (v & ~1) in pointer_ok and base(name) != pointer_ok[v & ~1]:
                    bad.append("%s: address of %s in its data: a call through a pointer" % (name, pointer_ok[v & ~1]))
                continue
            if not is_branch(m):
                continue
            t = TARGET.match(ops.split(",")[-1].strip())
            if not t or t.group(2) == name:
                continue
            callee = base(t.group(2))
            if DANGER.match(callee) and not danger_fn:
                bad.append("%s calls %s" % (name, t.group(2)))
            if callee == WRITE_FN and b != WRITE_FN and not danger_fn:
                writes.setdefault(name, []).append(idx)
            if callee == ERASE_FN and b != ERASE_FN and not danger_fn:
                erases.append((name, idx, literals, targets))
        f["literals"], f["targets"] = literals, targets

    print("callers of the flash write function %s:" % WRITE_FN)
    for name, sites in sorted(writes.items()):
        ok = base(name) in WRITERS
        print("  %-24s %d call(s)%s" % (name, len(sites), "" if ok else "   NOT EXPECTED"))
        if not ok:
            bad.append("%s writes to the flash (not in WRITERS)" % name)
        if base(name) == "sele_program":
            f = funcs[name]
            if len(sites) != 1:
                bad.append("sele_program: %d write calls, expected 1" % len(sites))
            for idx in sites:
                v = last_value(f, idx, "r0", f["literals"], f["targets"])
                print("  sele_program: address %s" % ("%#x" % v if v is not None else "not a constant"))
                if v != 0x5004:
                    bad.append("sele_program: the address is not the constant 0x5004")

    print("callers of the flash erase function %s:" % ERASE_FN)
    for name, idx, literals, targets in erases:
        f = funcs[name]
        r0 = last_value(f, idx, "r0", literals, targets)
        r1 = last_value(f, idx, "r1", literals, targets)
        print("  %-24s type %s, address %s" % (name, r0, "%#x" % r1 if r1 is not None else None))
        if base(name) not in ERASERS:
            bad.append("%s erases flash (not in ERASERS)" % name)
        if r0 != 2:
            bad.append("%s: the erase type is not the constant 2 (one sector)" % name)
        if r1 != 0x7000:
            bad.append("%s: the erased sector is not the constant 0x7000" % name)
    if len(erases) > 1:
        bad.append("%d erase calls, expected 1 at most" % len(erases))

    if any(base(n) == "rtw_efuse_boot_write" for n in funcs) or "rtw_efuse_boot_write" in syms:
        bad.append("rtw_efuse_boot_write is in the build (is sdk.patch applied?)")
    n_danger = sum(1 for n in funcs if DANGER.match(base(n)))
    print("dangerous functions in the build: %d, called only by each other" % n_danger
          if not any(" calls " in x for x in bad) else "dangerous functions: called from outside (see below)")

    for x in bad:
        print("NOT EXPECTED: " + x)
    print("AUDIT GOOD" if not bad else "AUDIT FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
