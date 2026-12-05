"""Probe: how the time-domain filter admission classifies real MF4 clocks.

Usage::

    TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_time_filter_clock.py \
        [--channel SUBSTRING] DIR_OR_FILE ...

Each MF4 is loaded the way the GUI loads it (``DataLoader.load_mf4``, default
shared-axis policy). The shared ``Time`` column is described by its median
and mean rate, the bias of the median estimate, the relative jitter against
the median period, the count of gaps longer than ``sampling_estimate.GAP_FACTOR``
median periods, and the drift in periods from an evenly spaced line between
the first and last stamp. The last column is the verdict of the real
``prepare_time_filter_input`` with the median Fs the GUI would pass.

Read-only on the inputs. The drift column is diagnostic only: the drift
ceiling it once calibrated was retired with the user's decision that stamp
spread is recording error (spec
docs/analyzer/specs/2026-12-05-sampling-rate-estimate-spec.md §0, D4).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _mf4_files(paths):
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            found = {p for p in path.rglob("*") if p.suffix.lower() in {".mf4", ".mdf"}}
            yield from sorted(found)
        elif path.is_file():
            yield path


def _clock_row(time):
    from mf4_analyzer.sampling_estimate import GAP_FACTOR

    dt = np.diff(time)
    median = float(np.median(dt))
    mean = float(time[-1] - time[0]) / (time.size - 1)
    jitter = float(np.max(np.abs(dt - median)) / median) if median > 0 else float("inf")
    gaps = int(np.count_nonzero(dt > GAP_FACTOR * median))
    index = np.arange(time.size, dtype=np.float64)
    drift = float(np.max(np.abs(time - (time[0] + index * mean))) / mean)
    return {
        "fs_median": 1.0 / median if median > 0 else float("nan"),
        "fs_mean": 1.0 / mean if mean > 0 else float("nan"),
        "bias": (mean / median - 1.0) if median > 0 else float("nan"),
        "jitter": jitter,
        "gaps": gaps,
        "nonpositive": int(np.count_nonzero(dt <= 0)),
        "drift": drift,
    }


def probe(path, channel_hint=""):
    from mf4_analyzer.analysis_signal_prepare import prepare_time_filter_input
    from mf4_analyzer.io.loader import DataLoader

    loaded = DataLoader.load_mf4(str(path))
    frame = loaded[0] if isinstance(loaded, tuple) else loaded
    time = frame["Time"].to_numpy(dtype=float)
    if time.size < 4:
        return None
    columns = [c for c in frame.columns if c != "Time"]
    if channel_hint:
        columns = [c for c in columns if channel_hint in c] or columns
    values = frame[columns[0]].to_numpy()
    row = _clock_row(time)
    prepared = prepare_time_filter_input(values, time, fs=row["fs_median"])
    row["verdict"] = (
        f"{prepared.status}/{prepared.provenance.get('clock', prepared.quality)}"
        if prepared.status == "ready" else f"{prepared.status}/{prepared.quality}"
    )
    row["filter_fs"] = prepared.source_fs if prepared.status == "ready" else float("nan")
    row["n"] = int(time.size)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--channel", default="", help="column name substring to filter")
    args = parser.parse_args(argv)
    header = (
        f"{'file':42s} {'n':>8s} {'fs_med':>9s} {'fs_mean':>9s} {'bias':>8s} "
        f"{'jitter':>8s} {'gaps':>4s} {'dt<=0':>5s} {'drift':>8s} {'filt_fs':>9s} verdict"
    )
    print(header)
    for path in _mf4_files(args.paths):
        try:
            row = probe(path, args.channel)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            print(f"{path.name[:42]:42s} ERROR {type(exc).__name__}: {str(exc)[:60]}")
            continue
        if row is None:
            continue
        print(
            f"{path.name[:42]:42s} {row['n']:8d} {row['fs_median']:9.3f} "
            f"{row['fs_mean']:9.3f} {row['bias']:+8.4f} {row['jitter']:8.4f} "
            f"{row['gaps']:4d} {row['nonpositive']:5d} {row['drift']:8.2f} "
            f"{row['filter_fs']:9.3f} {row['verdict']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
