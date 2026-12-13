# Calibration diagnosis notes

Working notes for the fix on branch `pr/windows-fua-probe` (commits `4d0a2d7` and
`03bbde3`). Nothing here is part of the upstream change; it is kept on its own branch so
the pull request stays clean.

## Files

| file | what it is |
| --- | --- |
| `diagnosis.zh-CN.md` | why this drive could not be calibrated, with the measurements |
| `PR_DESCRIPTION.md` | the pull request body, ready to paste |
| `discratcher-fua-probe.patch` | both commits as one diff against `v0.3.9` |
| `probes/spti_probe.py` | raw SPTI: INQUIRY, profile, disc info, capacity, FUA timing |
| `probes/spti_probe2.py` | caching mode page, `MODE SELECT` attempts, fresh vs repeat reads |
| `probes/validate_fix.py` | `settle()` replayed on the real drive, FUA path vs eviction path |
| `probes/validate2.py` | `wake_cav` plus far and near eviction |
| `probes/validate3.py` | the FUA probe criterion, cold start, cost per sample |
| `probes/validate4.py` | phase bias by eviction distance (the evidence for `03bbde3`) |
| `probes/validate5.py` | spindle period by radius: CAV or CLV, and top read speed |
| `probes/validate6.py` | are the scattered rungs reproducible (the evidence for `fb710fa`) |
| `probes/fua_test.rs` | `fua_reaches_media` on its own, runnable with plain `rustc` |

## Hardware these were measured on

HL-DT-ST DVDRAM GUD0N (REV 1.00) behind an Initio USB bridge (`USB\VID_13FD&PID_0840`),
Windows 11, DVD+R `MCC 004`.

## Running the probes

They talk to the drive through `IOCTL_SCSI_PASS_THROUGH_DIRECT` with `ctypes`, so they
need no .NET, no COM and no administrator rights. They read only; nothing is written to
the disc. Close any running Discratcher first, or the two will fight over the drive.
