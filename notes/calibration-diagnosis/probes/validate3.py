"""Validation round 3: the FUA probe criterion, cold-start settle, and per-sample cost."""
src = open("validate2.py", encoding="utf-8").read()
exec(src.split('print("capacity %d, reference %d"')[0])

print("capacity %d, reference %d, far %d" % (TOTAL, REFERENCE, FAR))

# ---- A. does the probe criterion separate cache from media? ----
print("\n[A] FUA probe: read the same LBA twice with FUA=1")
for lba in (REFERENCE, align(int(TOTAL * 0.30)), align(int(TOTAL * 0.80))):
    read_timed(lba, True)                      # warm
    gaps = []
    for _ in range(5):
        t0 = time.perf_counter_ns()
        read_timed(lba, True)
        gaps.append((time.perf_counter_ns() - t0) / 1e6)
    print("   LBA %-8d repeat intervals ms: %s   min=%.3f  -> probe says FUA %s"
          % (lba, ", ".join("%.2f" % g for g in gaps), min(gaps),
             "NOT honoured" if min(gaps) < 3.0 else "honoured"))

# ---- B. cold start, near eviction, no wake_cav ----
print("\n[B] cold start (spin down/up) + NEAR eviction, no wake_cav")
try_ex(h, [0x1B, 0, 0, 0, 0, 0])
for _ in range(12): time.sleep(0.1)
try_ex(h, [0x1B, 0, 0, 0, 1, 0])
deadline = time.time() + 15
while time.time() < deadline:
    if try_ex(h, [0, 0, 0, 0, 0, 0]): break
    time.sleep(0.5)
mmc_set_speed(5540)
for l in [0, TOTAL // 4, TOTAL // 2, TOTAL // 2 + TOTAL // 4]:
    read_timed(align(l), False)

RNG = SplitMix64(0x1234)
period_ns = 60e9 / 1200.0
previous = None
settled = None
print("   round coherence  period_ms   rpm   delta")
for i in range(14):
    ts = []
    for _ in range(SETTLE_READS):
        time.sleep(RNG.unit() * period_ns / 1e9)
        read_timed(align(REFERENCE + 8192), False)
        ts.append(read_timed(REFERENCE, False))
    fit = estimate_period(ts, 1500.0, 12000.0)
    delta = "" if previous is None else "%+.4f%%" % ((fit["period_ns"] / previous - 1) * 100)
    print("   %-5d %.4f     %.4f   %5.0f  %s" % (i + 1, fit["coherence"], fit["period_ns"] / 1e6,
                                                 60e9 / fit["period_ns"], delta))
    if fit["coherence"] <= 0.99:
        previous = None; continue
    if previous is not None and abs(fit["period_ns"] / previous - 1) < 2e-3:
        settled = fit; print("   -> SETTLED in %d rounds" % (i + 1)); break
    previous = fit["period_ns"]
if not settled:
    print("   -> not settled")

# ---- C. cost of one sample, far vs near ----
def cost(evict_lba, n=12):
    t0 = time.perf_counter_ns()
    for _ in range(n):
        read_timed(evict_lba, False)
        read_timed(REFERENCE, False)
    return (time.perf_counter_ns() - t0) / n / 1e6

print("\n[C] cost of one timed sample (evict + target)")
print("   far  eviction (LBA %d): %.1f ms" % (FAR, cost(FAR)))
print("   near eviction (LBA %d): %.1f ms" % (align(REFERENCE + 8192), cost(align(REFERENCE + 8192))))
print("   -> 56 rungs x 40 reps x 2 reads: far ~%.0f min, near ~%.0f min"
      % (56 * 40 * 2 * cost(FAR) / 60000.0, 56 * 40 * 2 * cost(align(REFERENCE + 8192)) / 60000.0))
