#!/usr/bin/env python3
import json, re, subprocess

F = "/home/peong/wplace/aic8800-lab/driver/src/USB/driver_fw/drivers/aic8800/aic8800_fdrv"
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
    return int(eval(s, {"__builtins__": None}, {}))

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
open("/home/peong/wplace/aic8800-lab/tables_8800dc.json", "w").write(json.dumps(out))
