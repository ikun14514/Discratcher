# Title

Probe whether FUA actually reaches the medium on Windows (and steady a hunting drive before giving up)

# Body

## What goes wrong

`WinDrive::supports_fua()` returns `true` unconditionally. On a drive whose USB bridge
ignores the FUA bit, every `read_timed` comes out of the bridge's cache, so the
completion timestamps carry no information about the spindle. `settle()` then never
finds two consecutive rounds within `PERIOD_TOLERANCE`, and calibration fails with
「光驱转速一直不稳定，无法标定」 at `rungsMeasured: 0` — the run never gets past
`calib/ladder.rs`'s first `settle()`.

The macOS backend already avoids this: `supports_fua()` is
`matches!(self.t.as_ref(), Some(Transport::Scsi(_)))`, so a USB drive falls back to the
`far_lba` eviction read in `Session::read`. Windows and Linux hardcode `true`.

## Measured on the hardware that fails

HL-DT-ST DVDRAM GUD0N behind an Initio bridge (`USB\VID_13FD&PID_0840`), Windows 11,
Discratcher 0.3.9, DVD+R `MCC 004`. Raw SPTI, `READ(12)` at 5540 KB/s:

| probe | result |
| --- | --- |
| first read of a fresh LBA | 143 ms |
| immediate re-read of the same LBA | 1.7 ms |
| gap between repeated FUA reads (3 radii) | min 1.0 ms |
| one turn at 4x | 11–26 ms |
| caching mode page | `DPOFUA=0  RCD=0  WCE=1` |
| `MODE SELECT` to set DPOFUA / RCD | rejected, `05/26/00` |

So the cache cannot be turned off, and FUA does not bypass it.

With `supports_fua() == true` (today): settle rounds come back with coherence
0.48–0.69 and periods of 6.7 / 9.1 / 19.5 ms — pure cache noise, never settles.

With the eviction path (what the first commit enables): coherence 0.93–0.9999, period
clustered at 25.00 ms (2400 rpm); after `wake_cav`, settle converges in 6 rounds and a
rung measurement gives reference coherence 0.9985 and a target resultant length of
0.9992. The ladder then runs to completion — 36 of 36 rungs in 12 minutes — and is
thrown away as `suspect`, because the cubic fit lands at 4.35 degrees of residual
against a read noise of well under a degree. The second commit is what fixes that.

## The change

1. `drive/mod.rs` — `fua_reaches_media(gaps_ns)`: a repeat read that comes back far
   below one turn means the answer came from a cache. Judged by the *smallest* gap, so
   a false negative only costs one extra read per sample, while a false positive ruins
   every measurement. Three unit tests.
2. `drive/windows.rs` — `detect_fua()` reads one sector six times with FUA at open time
   and stores the verdict; `supports_fua()` returns it. A drive that cannot be read at
   all keeps the old answer.
3. `calib/ladder.rs` — when `settle()` fails, try `wake_cav` once before giving up.
   The CAV switch that steadies a hunting drive currently sits *behind* the gate that
   rejects a hunting drive; `wake_cav` settles again itself and reports the same error
   if it still cannot.
4. `calib/ladder.rs` — evict the cache with a read 8192 sectors from the target instead
   of one at the outer edge.
5. `calib/ladder.rs` — a rung whose own phases never steady is measured again, and the
   position is dropped when the steadiest attempt still spreads more than four degrees.

## Why the eviction has to be near

`Session::read` evicted at `far_lba`, and at `far_lba / 4` once the target was past
mid-disc, so the seek behind every timed read jumped at the middle of the disc. A long
seek changes the spindle speed on its way, and what that costs the phase depends on
where the seek started. Measured on the drive above, same target, same reference:

| target | eviction | phase | resultant | vs near |
| --- | --- | --- | --- | --- |
| 30 % (inner half) | outer edge | 329.76° | 0.9286 | +2.33° |
| 30 % (inner half) | target + 8192 | 327.43° | 0.9997 | — |
| 75 % (outer half) | outer / 4 | 109.37° | 0.9995 | −1.74° |
| 75 % (outer half) | target + 8192 | 111.11° | 0.9988 | — |

About two degrees, flipping sign across mid-disc: enough to leave a 36-rung cubic fit at
4.35 degrees of residual, which `is_suspect` (rms > 3 × noise) then rejects. 8192 sectors
is 16 MB, far past any drive's buffer, and using the same offset for the reference and
the target cancels whatever the eviction costs. It also makes a sample cost 143.8 ms
instead of 371.7 ms, so a ladder takes about 11 minutes rather than 29.

This changes behaviour for macOS USB drives too, which reach the same eviction path.

## Why scattered rungs have to go

With near eviction the ladder still came out `suspect`, at 1.67 degrees of residual
against a read noise of half a degree. The per-rung table shows where it came from: 52
of 56 rungs sit within 1.5 degrees, and four sit at −3.75, −4.08, −4.09 and −8.74. Those
four also carry a sigma of 0.71–0.82 where the rest carry 0.2–0.45.

Re-measuring them three times each on the same disc gives a phase spread of 5–13 degrees
every time, while clean rungs give 2–4, and the reference fit stays coherent at 0.996 or
better throughout. So the drive changed speed or retried reads while those rungs were
taken, and `measure()` could not see it: it only retried on a reference fit below
`MIN_COHERENCE`. Dropping the four leaves about 0.8 degrees of residual.

`measure()` now keeps the steadiest of its attempts, and `run_ladder` drops a position
whose steadiest attempt still spreads more than `MAX_RUNG_STD_DEG`, so another position
takes its place.

## Notes for review

- CI runs on `macos-latest`, so `windows.rs` is not compiled there. The Windows side
  was checked by inspection against the surrounding code and exercised on the hardware
  above; happy to add a Windows job if you want it covered.
- `linux.rs` hardcodes the same `true`. Not touched here to keep the PR small — the
  shared helper is ready for it.
