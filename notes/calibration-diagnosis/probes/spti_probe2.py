"""Probe 2: does the bridge honour FUA? Can MODE SELECT (DPOFUA / RCD) fix it?"""
import ctypes, time, statistics, sys
from ctypes import wintypes

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x0004D014
DATA_OUT, DATA_IN, DATA_NONE = 0, 1, 2

class SPTD(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("ScsiStatus", ctypes.c_ubyte),
                ("PathId", ctypes.c_ubyte), ("TargetId", ctypes.c_ubyte),
                ("Lun", ctypes.c_ubyte), ("CdbLength", ctypes.c_ubyte),
                ("SenseInfoLength", ctypes.c_ubyte), ("DataIn", ctypes.c_ubyte),
                ("DataTransferLength", wintypes.ULONG), ("TimeOutValue", wintypes.ULONG),
                ("DataBuffer", ctypes.c_void_p), ("SenseInfoOffset", wintypes.ULONG),
                ("Cdb", ctypes.c_ubyte * 16)]

class SPTD_SENSE(ctypes.Structure):
    _fields_ = [("sptd", SPTD), ("Sense", ctypes.c_ubyte * 32)]

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
k32.DeviceIoControl.restype = wintypes.BOOL

def ex(h, cdb, size=0, direction=DATA_NONE, timeout=20):
    buf = ctypes.create_string_buffer(max(size, 1))
    r = SPTD_SENSE()
    r.sptd.Length = ctypes.sizeof(SPTD); r.sptd.CdbLength = len(cdb)
    r.sptd.SenseInfoLength = 32; r.sptd.DataIn = direction
    r.sptd.DataTransferLength = size; r.sptd.TimeOutValue = timeout
    r.sptd.DataBuffer = ctypes.cast(buf, ctypes.c_void_p) if size else None
    r.sptd.SenseInfoOffset = ctypes.sizeof(SPTD)
    for i, b in enumerate(cdb): r.sptd.Cdb[i] = b
    got = wintypes.DWORD(0)
    ok = k32.DeviceIoControl(h, IOCTL_SCSI_PASS_THROUGH_DIRECT, ctypes.byref(r), ctypes.sizeof(r),
                             ctypes.byref(r), ctypes.sizeof(r), ctypes.byref(got), None)
    if not ok: return False, ctypes.get_last_error(), 0, b"", None
    return r.sptd.ScsiStatus == 0, 0, r.sptd.ScsiStatus, bytes(r.Sense), (buf.raw[:size] if size else b"")

def txt(code, st, sense):
    if code: return "win32=%d %s" % (code, ctypes.FormatError(code).strip())
    if st: return "scsi=0x%02X sense=%02X/%02X/%02X" % (st, sense[2] & 0xF, sense[12], sense[13])
    return "ok"

h = None
for i in range(16):
    hh = k32.CreateFileW("\\\\.\\CdRom%d" % i, GENERIC_READ | GENERIC_WRITE, 3, None, OPEN_EXISTING, 0, None)
    if hh and hh != ctypes.c_void_p(-1).value:
        h = hh; print("device \\\\.\\CdRom%d" % i); break
if not h: sys.exit("no device")

LBA = 1000000

def rd(lba, fua):
    cdb = [0xA8, 0x08 if fua else 0, (lba >> 24) & 0xFF, (lba >> 16) & 0xFF, (lba >> 8) & 0xFF, lba & 0xFF,
           0, 0, 0, 1, 0, 0, 0, 0, 0, 0]
    t0 = time.perf_counter_ns(); ok, c, s, se, d = ex(h, cdb, 2048, DATA_IN); t1 = time.perf_counter_ns()
    return (ok, t0, t1, txt(c, s, se))

def same_lba_intervals(n=16, fua=True):
    prev = None; dts = []
    for _ in range(n):
        ok, t0, t1, err = rd(LBA, fua)
        if not ok: return None, err
        if prev: dts.append((t1 - prev) / 1e6)
        prev = t1
    return dts, None

def fresh_vs_repeat(k=8):
    rows = []
    for j in range(k):
        lba = 200000 + j * 250000
        ok, t0, t1, err = rd(lba, True)
        if not ok: return None, err
        fresh = (t1 - t0) / 1e6
        ok, t0, t1, err = rd(lba, True)
        rep = (t1 - t0) / 1e6
        rows.append((fresh, rep))
    return rows, None

# ---- baseline ----
dts, err = same_lba_intervals()
print("BASELINE same-LBA : %s" % (err or "med=%.3f ms min=%.3f max=%.3f" % (
      statistics.median(dts), min(dts), max(dts))))
rows, err = fresh_vs_repeat()
if rows:
    fr = statistics.median([r[0] for r in rows]); rp = statistics.median([r[1] for r in rows])
    print("BASELINE fresh read / repeat read : %.3f ms / %.3f ms  (repeat much faster => cache)" % (fr, rp))
else:
    print("BASELINE fresh/repeat: %s" % err)

# ---- read caching page ----
ok, c, s, se, page = ex(h, [0x5A, 0, 0x08, 0, 0, 0, 0, 0x02, 0x00, 0], 512, DATA_IN)
if not ok:
    print("MODE SENSE cache page FAIL " + txt(c, s, se)); sys.exit()
bdl = (page[4] << 8) | page[5]
dev_spec = page[3]; dpofua = bool(dev_spec & 0x10)
poff = 8 + bdl
cp = page[poff:poff + 24]
if cp and cp[0] & 0x3F == 0x08:
    flags = cp[2]
    print("CACHE PAGE        : DPOFUA(header)=%d  RCD=%d  WCE=%d  raw=%s" % (
        dpofua, flags & 1, (flags >> 2) & 1, cp[:4].hex()))
else:
    print("CACHE PAGE        : not reported (device-specific=%02X)" % dev_spec); cp = None

def apply_mode(dpofua_on, rcd_on):
    if cp is None: return "no page"
    lst = bytearray(page)
    lst[0] = 0; lst[1] = 0                      # mode data length filled by drive
    if dpofua_on: lst[3] |= 0x10
    else: lst[3] &= ~0x10
    lst[poff + 2] = (lst[poff + 2] | 1) if rcd_on else (lst[poff + 2] & ~1)
    n = len(lst)
    cdb = [0x55, 0x10, 0, 0, 0, 0, 0, (n >> 8) & 0xFF, n & 0xFF, 0]
    ok, c, s, se, _ = ex(h, cdb, n, DATA_OUT)
    return "ok" if ok else txt(c, s, se)

for label, dp, rcd in (("DPOFUA=1", True, False), ("DPOFUA=1+RCD=1", True, True), ("RCD=1", False, True)):
    res = apply_mode(dp, rcd)
    print("MODE SELECT %-14s: %s" % (label, res))
    dts, err = same_lba_intervals()
    if dts:
        print("   after: same-LBA med=%.3f ms min=%.3f max=%.3f" % (statistics.median(dts), min(dts), max(dts)))
    else:
        print("   after: %s" % err)
    rows, err = fresh_vs_repeat(6)
    if rows:
        print("   after: fresh=%.3f ms repeat=%.3f ms" % (
            statistics.median([r[0] for r in rows]), statistics.median([r[1] for r in rows])))

# restore
lst = bytearray(page); lst[0] = 0; lst[1] = 0
n = len(lst)
ex(h, [0x55, 0x10, 0, 0, 0, 0, 0, (n >> 8) & 0xFF, n & 0xFF, 0], n, DATA_OUT)
print("MODE restored to original")
k32.CloseHandle(h)
