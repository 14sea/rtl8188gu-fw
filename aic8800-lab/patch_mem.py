
p = "/home/peong/wplace/aic8800-lab/aic_mem.py"
s = open(p).read()
old = """def find_usb_dev(vid="368b", pid="88e5"):
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        try:
            v = open(os.path.join(d, "idVendor")).read().strip().lower()
            p = open(os.path.join(d, "idProduct")).read().strip().lower()
            if v == vid.lower() and p == pid.lower():
                bus = int(open(os.path.join(d, "busnum")).read().strip())
                dev = int(open(os.path.join(d, "devnum")).read().strip())
                return f"/dev/bus/usb/{bus:03d}/{dev:03d}"
        except OSError:
            pass
    raise RuntimeError(f"USB device {vid}:{pid} not found")"""
new = """KNOWN_IDS = [("368b", "88e5"), ("2604", "0013"), ("a69c", "88dc")]

def find_usb_dev(vid=None, pid=None):
    targets = [(vid.lower(), pid.lower())] if (vid and pid) else KNOWN_IDS
    for tv, tp in targets:
        for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
            try:
                v = open(os.path.join(d, "idVendor")).read().strip().lower()
                p = open(os.path.join(d, "idProduct")).read().strip().lower()
                if v == tv and p == tp:
                    bus = int(open(os.path.join(d, "busnum")).read().strip())
                    dev = int(open(os.path.join(d, "devnum")).read().strip())
                    return f"/dev/bus/usb/{bus:03d}/{dev:03d}"
            except OSError:
                pass
    raise RuntimeError(f"USB device {targets} not found")"""
assert old in s, "old not found"
s = s.replace(old, new)
s = s.replace('def __init__(self, vid="368b", pid="88e5", ep_out=0x02, ep_in=0x82):',
              'def __init__(self, vid=None, pid=None, ep_out=0x02, ep_in=0x82):')
open(p, "w").write(s)
print("Patched ok")
