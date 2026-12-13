"""Validate the proposed fix on the real drive.

Replicates crates/disc-core/src/calib/{ladder,rayleigh}.rs:
  probe_period / estimate_period / refine_period / settle
and the two read strategies:
  A) FUA=1, no flush   (what Windows does today -> the bug)
  B) FUA=0 + far-read  (the macOS fallback -> the proposed fix)
"""
import ctypes, math, sys, time, statistics
from ctypes import wintypes

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x0004D014
DATA_OUT, DATA_IN, DATA_NONE = 0, 1, 2
TAU = 2 * math.pi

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
    if not ok:
        e = ctypes.get_last_error()
        raise RuntimeError("win32=%d %s" % (e, ctypes.FormatError(e).strip()))
    if r.sptd.ScsiStatus:
        s = bytes(r.Sense)
        raise RuntimeError("scsi=0x%02X sense=%02X/%02X/%02X" % (r.sptd.ScsiStatus, s[2] & 0xF, s[12], s[13]))
    return buf.raw[:size] if size else b""

# ---------- rayleigh.rs ----------
def resultant(ts, f):
    origin = ts[0]; re = im = 0.0
    for t in ts:
        a = TAU * f * (t - origin)
        re += math.cos(a); im += math.sin(a)
    return math.hypot(re, im) / len(ts), math.atan2(im, re)

def peak(ts, lo, hi, step):
    best = (lo, -1.0)
    n = int(math.ceil((hi - lo) / step))
    for i in range(n + 1):
        f = lo + i * step
        c = resultant(ts, f)[0]
        if c > best[1]: best = (f, c)
    return best

def wrap_deg(d):
    w = math.fmod(d, 360.0)
    if w < 0: w += 360.0
    if w > 180.0: w -= 360.0
    return w

def finish(ts, f):
    _, mean = resultant(ts, f)
    keep = [t for t in ts if abs(wrap_deg(math.degrees(TAU * f * (t - ts[0]) - mean))) <= 12.0]
    used = keep if len(keep) >= len(ts) * 2 // 3 else ts
    coh, mean2 = resultant(used, f)
    return {"period_ns": 1.0 / f, "coherence": coh, "t0_ns": used[0] + mean2 / (TAU * f)}

def refine_period(ts, prior_ns, window):
    span = max(ts[-1] - ts[0], 1.0)
    f0 = 1.0 / prior_ns
    lo, hi = f0 * (1 - window), f0 * (1 + window)
    step = 1.0 / (10 * span)
    f = f0
    for _ in range(3):
        f = peak(ts, lo, hi, step)[0]
        lo, hi = f - step, f + step
        step /= 20.0
    return finish(ts, f)

def estimate_period(ts, rpm_lo, rpm_hi):
    span = max(ts[-1] - ts[0], 1.0)
    lo, hi = rpm_lo / 60e9, rpm_hi / 60e9
    step = 1.0 / (10 * span)
    n = int(math.ceil((hi - lo) / step))
    scan = [(lo + i * step, resultant(ts, lo + i * step)[0]) for i in range(n + 1)]
    best = max(c for _, c in scan)
    first = next((f for f, c in scan if c >= 0.9 * best), lo)
    cands = [(f, c) for f, c in scan if abs(f - first) <= first * 0.02]
    local = max(cands, key=lambda q: q[1]) if cands else (first, -1.0)
    return refine_period(ts, 1.0 / local[0], 0.01)

# ---------- rng ----------
class SplitMix64:
    def __init__(self, seed): self.s = seed & 0xFFFFFFFFFFFFFFFF
    def next(self):
        self.s = (self.s + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return z ^ (z >> 31)
    def unit(self): return (self.next() >> 11) / float(1 << 53)

# ---------- drive ----------
def open_drive():
    for i in range(16):
        hh = k32.CreateFileW("\\\\.\\CdRom%d" % i, GENERIC_READ | GENERIC_WRITE, 3, None, OPEN_EXISTING, 0, None)
        if hh and hh != ctypes.c_void_p(-1).value:
            return hh
    raise SystemExit("no device")

h = open_drive()
EPOCH = time.perf_counter_ns()

def read_timed(lba, fua):
    cdb = [0xA8, 0x08 if fua else 0, (lba >> 24) & 0xFF, (lba >> 16) & 0xFF,
           (lba >> 8) & 0xFF, lba & 0xFF, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0]
    ex(h, cdb, 2048, DATA_IN)
    return float(time.perf_counter_ns() - EPOCH)

def capacity():
    d = ex(h, [0x25, 0, 0, 0, 0, 0, 0, 0, 0, 0], 8, DATA_IN)
    return int.from_bytes(d[0:4], "big") + 1

def align(lba, block=16): return lba // block * block

TOTAL = capacity()
FAR = align(TOTAL - 2048)
REFERENCE = align(int(TOTAL * 0.49))
SLOWEST = 60e9 / 1200.0

ex(h, [0xBB, 0, 0xFF, 0xFF, 0, 0, 0, 0, 0, 0, 0x09, 0x28])   # SET CD SPEED 5540

SETTLE_READS, SETTLED_COHERENCE, PERIOD_TOLERANCE = 16, 0.99, 2e-3
RNG = SplitMix64(0x1234)

def read_sample(lba, fua, period_ns):
    time.sleep(RNG.unit() * period_ns / 1e9)
    if not fua:
        far = FAR // 4 if lba > TOTAL // 2 else FAR
        read_timed(far, False)
    return read_timed(lba, fua)

def settle(lba, fua, rounds):
    period_ns = SLOWEST
    previous = None
    print("   round  coherence   period_ms    rpm    delta_vs_prev")
    for i in range(rounds):
        ts = [read_sample(lba, fua, period_ns) for _ in range(SETTLE_READS)]
        fit = estimate_period(ts, 1500.0, 12000.0)
        delta = "" if previous is None else "%+.4f%%" % ((fit["period_ns"] / previous - 1) * 100)
        print("   %-5d  %.4f      %.4f    %6.0f   %s" % (
            i + 1, fit["coherence"], fit["period_ns"] / 1e6, 60e9 / fit["period_ns"], delta))
        if fit["coherence"] <= SETTLED_COHERENCE:
            previous = None; continue
        if previous is not None and abs(fit["period_ns"] / previous - 1) < PERIOD_TOLERANCE:
            return fit, i + 1
        previous = fit["period_ns"]
    return None, rounds

print("disc capacity %d sectors, reference LBA %d, far LBA %d" % (TOTAL, REFERENCE, FAR))
for lba in [0, TOTAL // 4, TOTAL // 2, TOTAL // 2 + TOTAL // 4]:
    read_timed(align(lba), False)

print("\n[A] current Windows behaviour: FUA=1, no flush")
fa, ra = settle(REFERENCE, True, 6)
print("   -> %s" % ("SETTLED after %d rounds (%.3f ms)" % (ra, fa["period_ns"] / 1e6) if fa else "FAILED (never settled)"))

print("\n[B] proposed fallback: FUA=0 + far read to evict the cache")
fb, rb = settle(REFERENCE, False, 14)
print("   -> %s" % ("SETTLED after %d rounds (%.3f ms, %.0f rpm)" % (rb, fb["period_ns"] / 1e6, 60e9 / fb["period_ns"]) if fb else "FAILED (never settled)"))

if fb:
    print("\n[C] one real measurement with the settled period (rung-like)")
    target = align(int(TOTAL * 0.70))
    refs, tgts = [], []
    for _ in range(40):
        refs.append(read_sample(REFERENCE, False, fb["period_ns"]))
        tgts.append(read_sample(target, False, fb["period_ns"]))
    fit = refine_period(refs, fb["period_ns"], 0.05)
    print("   ref coherence %.4f  period %.4f ms" % (fit["coherence"], fit["period_ns"] / 1e6))
    phases = [((t - fit["t0_ns"]) / fit["period_ns"] % 1.0) * 360.0 for t in tgts]
    c = math.radians; sx = sum(math.cos(c(p)) for p in phases); sy = sum(math.sin(c(p)) for p in phases)
    mean = math.degrees(math.atan2(sy, sx)) % 360
    R = math.hypot(sx, sy) / len(phases)
    print("   target phase mean %.2f deg, resultant length %.4f (1.0 = perfectly locked)" % (mean, R))
