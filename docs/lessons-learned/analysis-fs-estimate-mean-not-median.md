---
id: analysis-fs-estimate-mean-not-median
status: active
owners: [codex, claude]
keywords: [fs, 采样率, sampling rate, median, 中位, mean, 平均, jitter, 抖动, time column, 时间列, XCP, CAN, rebuild, 重建]
paths:
  - mf4_analyzer/sampling_estimate.py
  - mf4_analyzer/io/file_data.py
  - mf4_analyzer/io/tabular_data.py
  - mf4_analyzer/analysis_time_axis.py
  - mf4_analyzer/batch_compute.py
checks:
  - "rg -n 'np\\.median' mf4_analyzer/analysis_time_axis.py mf4_analyzer/batch_compute.py mf4_analyzer/io/tabular_data.py  # expect no output"
  - "TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_sampling_estimate.py testdoc/mf4"
tests:
  - tests/test_sampling_estimate.py
  - tests/test_file_data_time_axis.py
  - tests/test_batch_compute_time_axis.py
  - tests/test_analysis_time_axis.py
---

# Estimate Fs From Stamps As The Mean Rate, Never The Median Interval

Trigger: Computing a sampling rate from a time column or timestamps, or
rebuilding an analysis axis as `arange(n) / fs`.

Past failure: `FileData` and every non-uniform analysis rebuild took
`1 / median(diff(t))`. XCP/CAN loggers stamp receive time; on `2.W04` the
intervals cluster at 1, 2 and 3 ms, the median is 1.948 ms and the true mean
period 2.000 ms. The file card read 513.3 Hz for a 500 Hz source and a 50 Hz
tone peaked at 51.32 Hz in FFT (orders 2.66% high). `10.4-*` files were off
by 11–21%, one BLF by 1.2%. The analysis rebuild also re-estimated the axis
itself, so the Order Fs field was silently ignored. Fixed 2026-12-05 (spec
`docs/analyzer/specs/2026-12-05-sampling-rate-estimate-spec.md`).

Rule: The rate of a stamped recording is `(n - 1) / span` with recording gaps
(steps > 8 median intervals) cut out of the span: call
`sampling_estimate.estimate_sampling` / `estimated_fs`, do not write a new
median. The median interval is still right as a *typical step* for gap
thresholds and strict-uniformity checks, never as the period. A rebuild uses
the Fs it is given (the file estimate or the user's field); it does not
re-estimate. Stamp spread is recording error, not a variable rate: never
refuse or warn on drift alone.

Verification: `tests/test_sampling_estimate.py`; the A1/A2 real-file and
burst-clock tests in `tests/test_file_data_time_axis.py` and
`tests/test_batch_compute_time_axis.py`; the probe shows `2.W04` at 499.98 Hz.
