#!/usr/bin/env python3
"""Make tables_8800dc.json (the register and PHY tables that bringup_common.py writes into the chip).

  python3 extract_tables.py [DRIVER_DIR]

The tables are in the vendor Linux driver (GPL), so they are not in this repository. Get the driver first:
  git clone https://github.com/radxa-pkg/aic8800 driver && git -C driver checkout 5562c254b0231be34588dc608ec28c4f1d613285
DRIVER_DIR is the clone (default: aic8800-lab/driver). The script reads only
src/USB/driver_fw/drivers/aic8800/aic8800_fdrv/aicwf_compat_8800dc.c and needs the C preprocessor (cpp).
"""
import ast, json, operator, os, re, subprocess, sys

LAB = os.path.dirname(os.path.abspath(__file__))   # the aic8800-lab directory
DRIVER = sys.argv[1] if len(sys.argv) > 1 else LAB + "/driver"

F = DRIVER + "/src/USB/driver_fw/drivers/aic8800/aic8800_fdrv"
src = open(f"{F}/aicwf_compat_8800dc.c").read()
# Keep preprocessor directives intact except #include lines
src_no_inc = re.sub(r'^\s*#include\b.*$', '', src, flags=re.M)
src_pp = subprocess.check_output(
    ["cpp", "-P", "-DCONFIG_RWNX_FULLMAC", "-DCONFIG_ROM_PATCH_EN", "-DCONFIG_START_FROM_BOOTROM", "-DUSE_5G", "-"],
    input=src_no_inc, text=True
)

def eval_c_int(s):
    s = " ".join(s.split())
    s = re.sub(r'\b(0x[0-9a-fA-F]+|\d+)[uUlL]+\b', r'\1', s)
    s = re.sub(r'\bBIT\s*\(([^)]+)\)', r'(1 << (\1))', s)
    return int(_int_expr(ast.parse(s, mode="eval").body))

_OPS = {ast.BitOr: operator.or_, ast.BitAnd: operator.and_, ast.BitXor: operator.xor, ast.LShift: operator.lshift,
        ast.RShift: operator.rshift, ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}

def _int_expr(n):
    """Integer constant expressions only (no names, no calls): the driver text is data, not code."""
    if isinstance(n, ast.Constant) and isinstance(n.value, int):
        return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
        return _OPS[type(n.op)](_int_expr(n.left), _int_expr(n.right))
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.Invert, ast.UAdd)):
        v = _int_expr(n.operand)
        return -v if isinstance(n.op, ast.USub) else (~v if isinstance(n.op, ast.Invert) else v)
    raise ValueError("not an integer constant expression: " + ast.dump(n))

def parse_array(name):
    m = re.search(rf'\b{name}\s*\[[^\]]*\](?:\[[^\]]*\])?\s*=\s*\{{(.*?)\}};', src_pp, re.S)
    if not m:
        raise RuntimeError(f"Array {name} not found")
    body = m.group(1)
    if '{' in body:
        rows = []
        for rm in re.finditer(r'\{([^}]*)\}', body):
            vals = [eval_c_int(x) for x in rm.group(1).split(',') if x.strip()]
            if vals:
                rows.append(vals)
        return rows
    else:
        return [eval_c_int(x) for x in body.split(',') if x.strip()]

names = [
    "syscfg_tbl_8800dc",
    "syscfg_tbl_masked_8800dc",
    "patch_tbl_wifisetting",
    "ldpc_cfg_ram",
    "agc_cfg_ram",
    "txgain_map",
    "wifi_txgain_table_24g_8800dcdw",
    "wifi_txgain_table_24g_1_8800dcdw",
    "wifi_rxgain_table_24g_20m_8800dcdw",
    "wifi_rxgain_table_24g_40m_8800dcdw",
]
out = {n: parse_array(n) for n in names}
for k, v in out.items():
    print(f"{k}: {len(v)} entries")
open(LAB + "/tables_8800dc.json", "w").write(json.dumps(out))
