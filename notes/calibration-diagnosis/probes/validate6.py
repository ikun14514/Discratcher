"""Are the scattered rungs reproducible, or was the scatter a one-off?

Re-measures the four rungs that came out with a large residual in the app's last run,
plus two rungs that came out clean, three times each.
"""
src = open("validate2.py", encoding="utf-8").read()
exec(src.split('print("capacity %d, reference %d"')[0])

print("capacity %d, reference %d" % (TOTAL, REFERENCE))
mmc_set_speed(5540)
RNG = SplitMix64(0x1234)
period_ns = 25.0e6

def circular(phases):
    sx = sum(math.cos(math.radians(p)) for p in phases)
    sy = sum(math.sin(math.radians(p)) for p in phases)
    mean = math.degrees(math.atan2(sy, sx)) % 360
    R = math.hypot(sx, sy) / len(phases)
    # circular standard deviation in degrees
    std = math.degrees(math.sqrt(max(0.0, -2.0 * math.log(max(R, 1e-12)))))
    return mean, std

def sample(lba):
    time.sleep(RNG.unit() * period_ns / 1e9)
    read_timed(align(lba + 8192), False)
    return read_timed(lba, False)

def measure_rung(target, reps=40):
    refs, tgts = [], []
    for _ in range(reps):
        refs.append(sample(REFERENCE))
        tgts.append(sample(target))
    fit = refine_period(refs, period_ns, 0.05)
    phases = [((t - fit["t0_ns"]) / fit["period_ns"] % 1.0) * 360.0 for t in tgts]
    mean, std = circular(phases)
    return mean, std, fit["coherence"]

cases = [
    ("outlier", 1717376), ("outlier", 2144960), ("outlier", 240240), ("outlier", 337424),
    ("clean", 1212032), ("clean", 765008),
]
print("\n%-9s %-10s %-6s %-12s %-10s %s" % ("kind", "lba", "try", "phase_deg", "std_deg", "ref coherence"))
for kind, lba in cases:
    for attempt in range(1, 4):
        mean, std, coh = measure_rung(lba)
        print("%-9s %-10d %-6d %-12.2f %-10.2f %.4f" % (kind, lba, attempt, mean, std, coh))
    print()
