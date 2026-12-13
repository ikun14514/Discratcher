"""Validation round 2: wake_cav + eviction strategies on the real drive."""
import ctypes, math, time
from ctypes import wintypes

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING, IOCTL_SPTD = 3, 0x0004D014
DATA_OUT, DATA_IN, DATA_NONE = 0, 1, 2
TAU = 2 * math.pi

class SPTD(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("ScsiStatus", ctypes.c_ubyte), ("PathId", ctypes.c_ubyte),
                ("TargetId", ctypes.c_ubyte), ("Lun", ctypes.c_ubyte), ("CdbLength", ctypes.c_ubyte),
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

def ex(h, cdb, size=0, direction=DATA_NONE, timeout=30):
    buf = ctypes.create_string_buffer(max(size, 1))
    r = SPTD_SENSE(); r.sptd.Length = ctypes.sizeof(SPTD); r.sptd.CdbLength = len(cdb)
    r.sptd.SenseInfoLength = 32; r.sptd.DataIn = direction
    r.sptd.DataTransferLength = size; r.sptd.TimeOutValue = timeout
    r.sptd.DataBuffer = ctypes.cast(buf, ctypes.c_void_p) if size else None
    r.sptd.SenseInfoOffset = ctypes.sizeof(SPTD)
    for i, b in enumerate(cdb): r.sptd.Cdb[i] = b
    got = wintypes.DWORD(0)
    if not k32.DeviceIoControl(h, IOCTL_SPTD, ctypes.byref(r), ctypes.sizeof(r),
                               ctypes.byref(r), ctypes.sizeof(r), ctypes.byref(got), None):
        return False, None
    if r.sptd.ScsiStatus:
        return False, None
    return True, (buf.raw[:size] if size else b"")

def try_ex(h, cdb, size=0, direction=DATA_NONE):
    try:
        return ex(h, cdb, size, direction)[0]
    except Exception:
        return False

# ---- rayleigh ----
def resultant(ts, f):
    o = ts[0]; re = im = 0.0
    for t in ts:
        a = TAU * f * (t - o); re += math.cos(a); im += math.sin(a)
    return math.hypot(re, im) / len(ts), math.atan2(im, re)

def peak(ts, lo, hi, step):
    best = (lo, -1.0); n = int(math.ceil((hi - lo) / step))
    for i in range(n + 1):
        f = lo + i * step; c = resultant(ts, f)[0]
        if c > best[1]: best = (f, c)
    return best

def wrap_deg(d):
    w = math.fmod(d, 360.0)
    if w < 0: w += 360.0
    return w - 360.0 if w > 180.0 else w

def finish(ts, f):
    _, mean = resultant(ts, f)
    keep = [t for t in ts if abs(wrap_deg(math.degrees(TAU * f * (t - ts[0]) - mean))) <= 12.0]
    used = keep if len(keep) >= len(ts) * 2 // 3 else ts
    coh, mean2 = resultant(used, f)
    return {"period_ns": 1.0 / f, "coherence": coh, "t0_ns": used[0] + mean2 / (TAU * f)}

def refine_period(ts, prior_ns, window):
    span = max(ts[-1] - ts[0], 1.0); f0 = 1.0 / prior_ns
    lo, hi = f0 * (1 - window), f0 * (1 + window); step = 1.0 / (10 * span); f = f0
    for _ in range(3):
        f = peak(ts, lo, hi, step)[0]; lo, hi = f - step, f + step; step /= 20.0
    return finish(ts, f)

def estimate_period(ts, rpm_lo, rpm_hi):
    span = max(ts[-1] - ts[0], 1.0); lo, hi = rpm_lo / 60e9, rpm_hi / 60e9
    step = 1.0 / (10 * span); n = int(math.ceil((hi - lo) / step))
    scan = [(lo + i * step, resultant(ts, lo + i * step)[0]) for i in range(n + 1)]
    best = max(c for _, c in scan)
    first = next((f for f, c in scan if c >= 0.9 * best), lo)
    cands = [(f, c) for f, c in scan if abs(f - first) <= first * 0.02]
    local = max(cands, key=lambda q: q[1]) if cands else (first, -1.0)
    return refine_period(ts, 1.0 / local[0], 0.01)

class SplitMix64:
    def __init__(self, s): self.s = s & 0xFFFFFFFFFFFFFFFF
    def next(self):
        self.s = (self.s + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return z ^ (z >> 31)
    def unit(self): return (self.next() >> 11) / float(1 << 53)

h = None
for i in range(16):
    hh = k32.CreateFileW("\\\\.\\CdRom%d" % i, GENERIC_READ | GENERIC_WRITE, 3, None, OPEN_EXISTING, 0, None)
    if hh and hh != ctypes.c_void_p(-1).value:
        h = hh; break
if not h: raise SystemExit("no device")
EPOCH = time.perf_counter_ns()

def read_timed(lba, fua):
    cdb = [0xA8, 0x08 if fua else 0, (lba >> 24) & 0xFF, (lba >> 16) & 0xFF,
           (lba >> 8) & 0xFF, lba & 0xFF, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0]
    ok, _ = ex(h, cdb, 2048, DATA_IN)
    if not ok: raise RuntimeError("read failed")
    return float(time.perf_counter_ns() - EPOCH)

def align(l, block=16): return l // block * block

ok, d = ex(h, [0x25, 0, 0, 0, 0, 0, 0, 0, 0, 0], 8, DATA_IN)
TOTAL = int.from_bytes(d[0:4], "big") + 1
REFERENCE = align(int(TOTAL * 0.49)); FAR = align(TOTAL - 2048)
RNG = SplitMix64(0x1234)
SETTLE_READS, COH, TOL = 16, 0.99, 2e-3

def mmc_set_speed(kbps):
    k = kbps.to_bytes(2, "big")
    ex(h, [0xBB, 0, k[0], k[1], 0xFF, 0xFF, 0, 0, 0, 0, 0, 0])

def wake_cav(target_kbps=5540):
    print("   wake_cav: stop unit ...", end="", flush=True)
    try_ex(h, [0x1B, 0, 0, 0, 0, 0])
    for _ in range(12): time.sleep(0.1)
    try_ex(h, [0x1B, 0, 0, 0, 1, 0])
    deadline = time.time() + 15
    while time.time() < deadline:
        if try_ex(h, [0, 0, 0, 0, 0, 0]): break
        time.sleep(0.5)
    mmc_set_speed(0xFFFF)
    rdd = bytearray(28); rdd[0] = 0x04
    ex(h, [0xB6, 0, 0, 0, 0, 0, 0, 0, 0, 28, 0], 28, DATA_OUT)
    CHUNK, BLOCK, max_sec = 32, 2048, min(24576, TOTAL)
    off = 0; block_sectors = 0; t0 = time.perf_counter(); cleared = False; best = 0.0
    while off < max_sec:
        blocks = min(CHUNK, max_sec - off)
        cdb = [0x28, 0, (off >> 24) & 0xFF, (off >> 16) & 0xFF, (off >> 8) & 0xFF, off & 0xFF,
               0, (blocks >> 8) & 0xFF, blocks & 0xFF, 0]
        if not try_ex(h, cdb, blocks * 2048, DATA_IN): break
        off += blocks; block_sectors += blocks
        if block_sectors >= BLOCK:
            dt = max(time.perf_counter() - t0, 1e-6)
            kbps = block_sectors * 2.048 / dt
            best = max(best, kbps)
            if off >= 4096 and kbps >= 6000.0:
                cleared = True; break
            block_sectors = 0; t0 = time.perf_counter()
    mmc_set_speed(target_kbps)
    print(" cleared=%s peak=%.0f kbps (%.1fx)" % (cleared, best, best / 1385.0))
    return cleared

def read_sample(lba, evict, period_ns):
    time.sleep(RNG.unit() * period_ns / 1e9)
    if evict == "far":
        read_timed(FAR // 4 if lba > TOTAL // 2 else FAR, False)
    elif evict == "near":
        read_timed(align(lba + 8192), False)
    return read_timed(lba, False)

def settle(lba, evict, rounds):
    period_ns = 60e9 / 1200.0; previous = None
    print("   round coherence  period_ms   rpm   delta")
    for i in range(rounds):
        ts = [read_sample(lba, evict, period_ns) for _ in range(SETTLE_READS)]
        fit = estimate_period(ts, 1500.0, 12000.0)
        delta = "" if previous is None else "%+.4f%%" % ((fit["period_ns"] / previous - 1) * 100)
        print("   %-5d %.4f     %.4f   %5.0f  %s" % (i + 1, fit["coherence"], fit["period_ns"] / 1e6,
                                                     60e9 / fit["period_ns"], delta))
        if fit["coherence"] <= COH:
            previous = None; continue
        if previous is not None and abs(fit["period_ns"] / previous - 1) < TOL:
            return fit, i + 1
        previous = fit["period_ns"]
    return None, rounds

def rung_check(fit):
    target = align(int(TOTAL * 0.70))
    refs, tgts = [], []
    for _ in range(30):
        refs.append(read_sample(REFERENCE, EVICT, fit["period_ns"]))
        tgts.append(read_sample(target, EVICT, fit["period_ns"]))
    f2 = refine_period(refs, fit["period_ns"], 0.05)
    phases = [((t - f2["t0_ns"]) / f2["period_ns"] % 1.0) * 360.0 for t in tgts]
    sx = sum(math.cos(math.radians(p)) for p in phases); sy = sum(math.sin(math.radians(p)) for p in phases)
    R = math.hypot(sx, sy) / len(phases)
    print("   rung: ref coherence %.4f, target phase %.2f deg, resultant %.4f" % (
        f2["coherence"], math.degrees(math.atan2(sy, sx)) % 360, R))

print("capacity %d, reference %d" % (TOTAL, REFERENCE))
mmc_set_speed(5540)
for l in [0, TOTAL // 4, TOTAL // 2, TOTAL // 2 + TOTAL // 4]:
    read_timed(align(l), False)

print("\n[1] wake_cav first, then settle with FAR eviction")
wake_cav(5540)
EVICT = "far"
f1, r1 = settle(REFERENCE, "far", 16)
print("   -> %s" % ("SETTLED in %d rounds: %.4f ms (%.0f rpm)" % (r1, f1["period_ns"] / 1e6, 60e9 / f1["period_ns"]) if f1 else "not settled"))
if f1: rung_check(f1)

print("\n[2] settle with NEAR eviction (target+8192)")
EVICT = "near"
f2, r2 = settle(REFERENCE, "near", 16)
print("   -> %s" % ("SETTLED in %d rounds: %.4f ms (%.0f rpm)" % (r2, f2["period_ns"] / 1e6, 60e9 / f2["period_ns"]) if f2 else "not settled"))
if f2: rung_check(f2)
