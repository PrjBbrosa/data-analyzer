---
id: analysis-gate-calibrate-on-real-files
status: active
owners: [codex, claude]
keywords: [filter, 滤波, jitter, 抖动, tolerance, 容差, admission, 准入, clock, 时钟, MF4, XCP, CAN, calibrate]
paths:
  - mf4_analyzer/analysis_signal_prepare.py
  - mf4_analyzer/batch_preprocess.py
  - scripts/probe_time_filter_clock.py
checks:
  - "TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_time_filter_clock.py testdoc"
  - "rg -n '_FILTER_CLOCK_DRIFT_PERIODS|_FILTER_CLOCK_GAP_FACTOR' mf4_analyzer/analysis_signal_prepare.py"
tests:
  - tests/test_analysis_signal_prepare.py
  - tests/ui/test_time_filter_overlay.py
  - tests/test_batch_preprocess.py
---

# Calibrate A New Analysis Gate On Real Files Before It Ships

Trigger: Adding or tightening a refusal rule (tolerance, jitter limit, gap
threshold, rate check) in front of an analysis, filter, or export, especially
one borrowed from another analyzer's validator.

Past failure: `630bf656` (2026-11-19) put the spectrogram validator's 1e-3
relative-jitter tolerance in front of the time-domain filter. CAN/XCP loggers
stamp receive time, so every one of the 36 local MF4s (even 4 kHz files at
4.8% jitter, XCP 500 Hz files at 400%) was refused. The refusal told users to
narrow the range, which could never help. It shipped in 8.5.0 and was found
from a user screenshot. The spec only asked to reject invalid samples; the
tolerance was copied without a run on real files.

Rule: Before a gate ships, run it over the real sample corpus (`testdoc/`) and
record the refusal rate per file family. A gate that refuses a whole family
of well-formed recordings is wrong, not strict. Pick limits from the measured
gap between good and bad files, name them as calibrated constants with the
evidence next to them, and ship the probe that re-measures them. A refusal
message may only suggest an action (narrow the range) when that action can
succeed for that refusal kind.

Verification: The probe prints a verdict per file. Today it must show 32/36
`ready/jittered` and the four variable-rate `10.4-*` files as
`rejected/rate_drift`; any change to the constants must re-run it and update
plan `docs/analyzer/plans/2026-12-05-mf4-time-filter-clock-admission-plan.md`
§3.1 first.
