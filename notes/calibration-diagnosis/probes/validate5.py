"""Is the drive turning at the same speed everywhere on the disc?

CAV: one period for all radii. CLV: the period grows with the radius, and the ladder's
constant-angular-velocity model then fits badly no matter how clean each rung is.
Also measures how fast the drive can read at its maximum setting.
"""
src = open("validate2.py", encoding="utf-8").read()
exec(src.split('print("capacity %d, reference %d"')[0])

print("capacity %d sectors" % TOTAL)
mmc_set_speed(5540)
RNG = SplitMix64(0x1234)

def period_at(lba, reps=16):
    period_ns = 60e9 / 1200.0
    best = None
    for _ in range(3):
        ts = []
        for _ in range(reps):
            time.sleep(RNG.unit() * period_ns / 1e9)
            read_timed(align(lba + 8192), False)
            ts.append(read_timed(lba, False))
        fit = estimate_period(ts, 1500.0, 12000.0)
        if fit["coherence"] > 0.99:
            best = fit
            period_ns = fit["period_ns"]
            break
    return best

print("\n[A] spindle period by radius (near eviction, 5540 KB/s requested)")
print("   %-8s %-12s %-12s %-10s %s" % ("pct", "lba", "period_ms", "rpm", "coherence"))
rows = []
for pct in (0.08, 0.30, 0.49, 0.75, 0.92):
    lba = align(int(TOTAL * pct))
    f = period_at(lba)
    if not f:
        print("   %-8.2f %-12d %s" % (pct, lba, "no coherent fit"))
        continue
    rows.append((pct, f["period_ns"]))
    print("   %-8.2f %-12d %-12.4f %-10.0f %.4f" % (pct, lba, f["period_ns"] / 1e6,
                                                    60e9 / f["period_ns"], f["coherence"]))

if len(rows) >= 2:
    lo, hi = rows[0], rows[-1]
    print("\n   outer/inner period ratio %.4f  (%+.2f%%)" % (
        hi[1] / lo[1], (hi[1] / lo[1] - 1) * 100))
    print("   -> %s" % ("CLV: the period depends on the radius" if abs(hi[1] / lo[1] - 1) > 0.05
                        else "CAV: one speed for the whole disc"))

print("\n[B] how fast can it read at the maximum setting?")
for label, speed in (("5540 (4x)", 5540), ("0xFFFF (max)", 0xFFFF)):
    mmc_set_speed(speed)
    n = 4096
    t0 = time.perf_counter()
    ok = True
    for off in range(0, n, 64):
        cdb = [0x28, 0, 0, 0, (off >> 8) & 0xFF, off & 0xFF, 0, 0, 64, 0]
        if not try_ex(h, cdb, 64 * 2048, DATA_IN):
            ok = False
            break
    dt = time.perf_counter() - t0
    kbps = n * 2.048 / dt
    print("   SET CD SPEED %-13s sequential %d sectors: %.0f KB/s (%.2fx) ok=%s"
          % (label, n, kbps, kbps / 1385.0, ok))
mmc_set_speed(5540)
