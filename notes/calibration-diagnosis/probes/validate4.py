"""Does the eviction distance bias the measured phase?

Compares three eviction strategies for the same target LBAs:
  far      - the app's rule: outer edge, or outer/4 when the target is past mid-disc
  far_fixed- always the outer edge
  near     - target + 8192 sectors
A bias that depends on where the eviction read goes shows up as a phase difference.
"""
src = open("validate2.py", encoding="utf-8").read()
exec(src.split('print("capacity %d, reference %d"')[0])

print("capacity %d, reference %d (mid=%d)" % (TOTAL, REFERENCE, TOTAL // 2))
mmc_set_speed(5540)

def evict_lba(strategy, lba):
    if strategy == "far":
        return FAR // 4 if lba > TOTAL // 2 else FAR
    if strategy == "far_fixed":
        return FAR
    return align(lba + 8192)

def sample(lba, strategy, period_ns):
    time.sleep(RNG.unit() * period_ns / 1e9)
    read_timed(evict_lba(strategy, lba), False)
    return read_timed(lba, False)

# settle once, near eviction (fast and stable)
RNG = SplitMix64(0x1234)
period_ns = 60e9 / 1200.0
for _ in range(3):
    ts = []
    for _ in range(SETTLE_READS):
        time.sleep(RNG.unit() * period_ns / 1e9)
        read_timed(align(REFERENCE + 8192), False)
        ts.append(read_timed(REFERENCE, False))
    fit = estimate_period(ts, 1500.0, 12000.0)
    if fit["coherence"] > 0.99:
        period_ns = fit["period_ns"]
print("settled: period %.4f ms (%.0f rpm), coherence %.4f\n" % (
    period_ns / 1e6, 60e9 / period_ns, fit["coherence"]))

def phase_of(target, strategy, reps=30):
    refs, tgts = [], []
    for _ in range(reps):
        refs.append(sample(REFERENCE, strategy, period_ns))
        tgts.append(sample(target, strategy, period_ns))
    f = refine_period(refs, period_ns, 0.05)
    phases = [((t - f["t0_ns"]) / f["period_ns"] % 1.0) * 360.0 for t in tgts]
    sx = sum(math.cos(math.radians(p)) for p in phases)
    sy = sum(math.sin(math.radians(p)) for p in phases)
    mean = math.degrees(math.atan2(sy, sx)) % 360
    R = math.hypot(sx, sy) / len(phases)
    return mean, R, f["coherence"]

targets = [align(int(TOTAL * 0.30)), align(int(TOTAL * 0.75))]
results = {}
for t in targets:
    print("target LBA %d (%.0f%% of disc, %s half)" % (
        t, 100.0 * t / TOTAL, "outer" if t > TOTAL // 2 else "inner"))
    for s in ("far", "far_fixed", "near"):
        m, R, coh = phase_of(t, s)
        results[(t, s)] = m
        print("   %-10s phase %7.2f deg   resultant %.4f   ref coherence %.4f   evict LBA %d"
              % (s, m, R, coh, evict_lba(s, t)))
    base = results[(t, "near")]
    for s in ("far", "far_fixed"):
        d = (results[(t, s)] - base + 180) % 360 - 180
        print("   %-10s vs near: %+6.2f deg" % (s, d))
    print()
