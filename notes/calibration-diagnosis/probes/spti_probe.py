"""Direct SPTI probe: replicate what Discratcher does on Windows.
No .NET, no COM: pure ctypes -> DeviceIoControl(IOCTL_SCSI_PASS_THROUGH_DIRECT).
"""
import ctypes, time, statistics, sys
from ctypes import wintypes

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x0004D014
DATA_OUT, DATA_IN, DATA_NONE = 0, 1, 2

class SPTD(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("ScsiStatus", ctypes.c_ubyte),
        ("PathId", ctypes.c_ubyte),
        ("TargetId", ctypes.c_ubyte),
        ("Lun", ctypes.c_ubyte),
        ("CdbLength", ctypes.c_ubyte),
        ("SenseInfoLength", ctypes.c_ubyte),
        ("DataIn", ctypes.c_ubyte),
        ("DataTransferLength", wintypes.ULONG),
        ("TimeOutValue", wintypes.ULONG),
        ("DataBuffer", ctypes.c_void_p),
        ("SenseInfoOffset", wintypes.ULONG),
        ("Cdb", ctypes.c_ubyte * 16),
    ]

class SPTD_SENSE(ctypes.Structure):
    _fields_ = [("sptd", SPTD), ("Sense", ctypes.c_ubyte * 32)]

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD,
                                ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
k32.DeviceIoControl.restype = wintypes.BOOL
k32.CloseHandle.argtypes = [wintypes.HANDLE]

def open_dev(path, access):
    h = k32.CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                        OPEN_EXISTING, 0, None)
    if h in (0, -1) or h == ctypes.c_void_p(-1).value:
        return None, ctypes.get_last_error()
    return h, 0

def exec_cmd(h, cdb, size=0, direction=DATA_NONE, timeout=20):
    buf = ctypes.create_string_buffer(max(size, 1))
    r = SPTD_SENSE()
    r.sptd.Length = ctypes.sizeof(SPTD)
    r.sptd.CdbLength = len(cdb)
    r.sptd.SenseInfoLength = 32
    r.sptd.DataIn = direction
    r.sptd.DataTransferLength = size
    r.sptd.TimeOutValue = timeout
    r.sptd.DataBuffer = ctypes.cast(buf, ctypes.c_void_p) if size else None
    r.sptd.SenseInfoOffset = ctypes.sizeof(SPTD)
    for i, b in enumerate(cdb):
        r.sptd.Cdb[i] = b
    got = wintypes.DWORD(0)
    ok = k32.DeviceIoControl(h, IOCTL_SCSI_PASS_THROUGH_DIRECT,
                             ctypes.byref(r), ctypes.sizeof(r),
                             ctypes.byref(r), ctypes.sizeof(r),
                             ctypes.byref(got), None)
    if not ok:
        return False, ctypes.get_last_error(), 0, b"", None
    sense = bytes(r.Sense)
    return (r.sptd.ScsiStatus == 0), 0, r.sptd.ScsiStatus, sense, buf.raw[:size] if size else b""

def err_text(code, scsi_status, sense):
    if code:
        return "win32=%d (%s)" % (code, ctypes.FormatError(code).strip())
    if scsi_status:
        key = sense[2] & 0x0F
        asc, ascq = sense[12], sense[13]
        return "scsi_status=0x%02X sense=%02X/%02X/%02X" % (scsi_status, key, asc, ascq)
    return "ok"

# ---- find a drive ----
handle, access_used, devname, open_err = None, None, None, None
for i in range(16):
    name = "\\\\.\\CdRom%d" % i
    for acc, label in ((GENERIC_READ | GENERIC_WRITE, "RW"), (GENERIC_READ, "R")):
        h, e = open_dev(name, acc)
        if h:
            handle, access_used, devname, open_err = h, label, name, None
            break
    if handle:
        break

if not handle:
    print("NO_DEVICE: could not open any \\\\.\\CdRomN (last err=%s)" % open_err)
    sys.exit(1)

print("DEVICE      : %s  (opened %s access)" % (devname, access_used))

# ---- INQUIRY ----
ok, code, st, sense, data = exec_cmd(handle, [0x12, 0, 0, 0, 36, 0], 36, DATA_IN)
if ok:
    ven = data[8:16].decode("latin-1").strip()
    prod = data[16:32].decode("latin-1").strip()
    rev = data[32:36].decode("latin-1").strip()
    print("INQUIRY     : %s / %s / %s" % (ven, prod, rev))
else:
    print("INQUIRY     : FAIL " + err_text(code, st, sense))

# ---- GET CONFIGURATION (current profile, RT=1) ----
ok, code, st, sense, data = exec_cmd(handle, [0x46, 0x01, 0, 0, 0, 0, 0, 0, 8, 0], 8, DATA_IN)
if ok:
    prof = (data[6] << 8) | data[7]
    names = {0x0008: "CD-ROM", 0x0009: "CD-R", 0x000A: "CD-RW", 0x0010: "DVD-ROM",
             0x0011: "DVD-R sequential", 0x0013: "DVD-RW restricted", 0x0014: "DVD-RW sequential",
             0x001A: "DVD+RW", 0x001B: "DVD+R", 0x002B: "DVD+R double layer",
             0x002A: "DVD-R dual layer", 0x0021: "no media"}
    print("PROFILE     : 0x%04X  %s" % (prof, names.get(prof, "?")))
else:
    print("PROFILE     : FAIL " + err_text(code, st, sense))

# ---- READ DISC INFORMATION ----
ok, code, st, sense, data = exec_cmd(handle, [0x51, 0, 0, 0, 0, 0, 0, 0, 34, 0], 34, DATA_IN)
disc_status = None
if ok:
    disc_status = data[2] & 0x03
    label = {0: "empty(blank)", 1: "incomplete/appendable", 2: "complete(finalised)", 3: "other"}.get(disc_status, "?")
    print("DISC INFO   : status=%d %s  last_track=%d  first_track=%d" % (disc_status, label, data[6], data[7]))
else:
    print("DISC INFO   : FAIL " + err_text(code, st, sense))

# ---- READ CAPACITY ----
ok, code, st, sense, data = exec_cmd(handle, [0x25, 0, 0, 0, 0, 0, 0, 0, 0, 0], 8, DATA_IN)
if ok:
    last = int.from_bytes(data[0:4], "big")
    print("CAPACITY    : %d sectors (%.2f GB)" % (last + 1, (last + 1) * 2048 / 1e9))
else:
    print("CAPACITY    : FAIL " + err_text(code, st, sense))

# ---- SET CD SPEED 5540 (the ladder's DVD read speed) ----
cdb = [0xBB, 0, 0xFF, 0xFF, 0, 0,  0, 0, 0, 0, 0x09, 0x28]  # read 5540 KB/s, write 0xFFFF default
ok, code, st, sense, _ = exec_cmd(handle, cdb)
print("SET SPEED   : %s" % ("accepted" if ok else "REFUSED -> " + err_text(code, st, sense)))

# ---- timing: same LBA, with and without FUA ----
LBA = 1000000

def read12(lba, fua):
    cnt = 1
    cdb = [0xA8, 0x08 if fua else 0x00,
           (lba >> 24) & 0xFF, (lba >> 16) & 0xFF, (lba >> 8) & 0xFF, lba & 0xFF,
           (cnt >> 24) & 0xFF, (cnt >> 16) & 0xFF, (cnt >> 8) & 0xFF, cnt & 0xFF,
           0, 0, 0, 0, 0, 0]
    t0 = time.perf_counter_ns()
    ok, code, st, sense, data = exec_cmd(handle, cdb, 2048, DATA_IN)
    t1 = time.perf_counter_ns()
    if not ok:
        raise RuntimeError(err_text(code, st, sense))
    return t0, t1

def probe(fua, n=24, wait_s=0.0):
    ts = []
    for _ in range(n):
        if wait_s:
            time.sleep(wait_s)
        _, t1 = read12(LBA, fua)
        ts.append(t1)
    return ts

def coherence(ts, period_ns):
    import math
    sx = sy = 0.0
    for t in ts:
        ph = (t % period_ns) / period_ns * 2 * math.pi
        sx += math.cos(ph); sy += math.sin(ph)
    return math.hypot(sx, sy) / len(ts)

for fua in (True, False):
    try:
        ts = probe(fua)
    except Exception as e:
        print("READ FUA=%-5s : FAIL %s" % (fua, e)); continue
    dts = [(b - a) / 1e6 for a, b in zip(ts, ts[1:])]
    dts_sorted = sorted(dts)
    med = statistics.median(dts)
    print("READ FUA=%-5s : interval ms  min=%.3f  med=%.3f  max=%.3f  jitter(med-min)=%.3f  n=%d"
          % (fua, dts_sorted[0], med, dts_sorted[-1], med - dts_sorted[0], len(dts)))
    if med > 2.0:
        per = med * 1e6
        cog = coherence(ts[1:], per)
        print("              implied %.0f rpm, coherence@med=%.3f (app needs >0.99 to settle)" % (60e9 / per, cog))
    else:
        print("              intervals far below one turn -> data served from a buffer, timing unusable")

k32.CloseHandle(handle)
