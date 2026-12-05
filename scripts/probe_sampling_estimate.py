"""Probe: median-interval Fs versus segment-mean Fs on real time-column sources.

Usage::

    TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_sampling_estimate.py \
        [--json OUT.json] [--per-dir N] DIR_OR_FILE ...

Every file goes through ``DEFAULT_SOURCE_ADAPTER_REGISTRY`` and the isolated
import worker, the way the GUI opens it. BLF and CAN ``.asc`` logs use the
DBC files found next to them (or in a parent folder). Only logical sources
whose time comes from a column (``time_source == "column"``) are reported:
declared-rate sources (WWT ``Zeit``, ZFD, HDF, TDMS, audio) are listed once
as ``declared`` and skipped.

Columns: the median-interval Fs the loader uses today, the segment-mean Fs
(``sampling_estimate.estimate_sampling``), their relative difference, the
count of gaps longer than ``GAP_FACTOR`` median intervals, the largest gap,
the drift in periods from an evenly spaced line (diagnostic only), and the
new kind. Read-only on the inputs. Plan:
docs/analyzer/plans/2026-12-05-sampling-rate-estimate-plan.md T0.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# Adapters whose rate comes from the file's own time base, not from estimating
# a stamp column. They are still measured so the table shows they do not move.
_DECLARED_RATE_ADAPTERS = {"wwt", "zfd", "hdf", "tdms", "media"}
_SKIP_SUFFIXES = {".dbc", ".tlproj", ".uvpz", ".m", ".7z", ".ds_store", ".tdms_index", ".ultraview"}


def _dbc_paths(path: Path):
    for folder in (path.parent, *path.parents):
        found = sorted(p for p in folder.glob("*") if p.suffix.lower() == ".dbc")
        if found:
            return [str(p) for p in found]
        if folder.name == "testdoc":
            break
    return []


def _candidates(paths, per_dir):
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY as registry

    supported = {ext.lower() for ext in registry.supported_extensions}
    for raw in paths:
        root = Path(raw)
        files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
        seen = defaultdict(int)
        for path in files:
            suffix = path.suffix.lower()
            if suffix in _SKIP_SUFFIXES or suffix not in supported:
                continue
            key = (path.parent, suffix)
            if per_dir and seen[key] >= per_dir:
                continue
            seen[key] += 1
            yield path


def _estimate(time):
    from mf4_analyzer.sampling_estimate import estimate_sampling

    return estimate_sampling(time)


def _rows_for(path):
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY as registry

    adapter = registry.adapter_for(path)
    if adapter.key == "blf":
        # The GUI asks the user for one DBC; try each one found until it decodes.
        sources, last = None, None
        for dbc in _dbc_paths(path):
            try:
                sources = adapter.load_sources(path, context={"dbc_paths": [dbc]})
                break
            except (OSError, ValueError, RuntimeError) as exc:
                last = exc
        if sources is None:
            raise last or ValueError("没有找到 DBC")
    else:
        sources = adapter.load_sources(path)
    rows = []
    for source in sources:
        fd = source.file_data
        time_source = getattr(fd, "_time_source", "") or getattr(fd, "time_source", "")
        if adapter.key in _DECLARED_RATE_ADAPTERS:
            time_source = f"declared:{time_source}"
        row = {
            "file": str(path),
            "group": source.group_id,
            "format": adapter.key,
            "time_source": time_source,
            "fs_loader": float(fd.fs),
        }
        time = np.asarray(getattr(fd, "time_array", np.array([])), dtype=float)
        if time.size < 2 or not (time_source == "column" or time_source.startswith("declared:")):
            row["kind"] = "declared"
            rows.append(row)
            continue
        dt = np.diff(time)
        positive = dt[dt > 0]
        median_fs = 1.0 / float(np.median(positive)) if positive.size else float("nan")
        est = _estimate(time)
        row.update(
            n=int(time.size),
            fs_median=median_fs,
            fs_mean=est.fs,
            rel=(median_fs / est.fs - 1.0) if est.fs else float("nan"),
            gaps=est.gap_count,
            max_gap_s=est.max_gap_s,
            drift=est.drift_periods,
            kind=est.kind,
        )
        rows.append(row)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--json", default="", help="write all rows to this JSON file")
    parser.add_argument("--per-dir", type=int, default=0,
                        help="at most N files of one suffix per folder (0 = all)")
    args = parser.parse_args(argv)
    print(f"{'file':44s} {'fmt':5s} {'n':>8s} {'fs_med':>10s} {'fs_mean':>10s} "
          f"{'med/mean-1':>10s} {'gaps':>4s} {'max_gap':>8s} {'drift':>8s} kind")
    out = []
    for path in _candidates(args.paths, args.per_dir):
        try:
            rows = _rows_for(path)
        except (OSError, ValueError, KeyError, RuntimeError, ImportError) as exc:
            print(f"{path.name[:44]:44s} ERROR {type(exc).__name__}: {str(exc)[:70]}")
            out.append({"file": str(path), "error": f"{type(exc).__name__}: {exc}"})
            continue
        for row in rows:
            out.append(row)
            name = path.name if row["group"] in ("", "0", None) else f"{path.name}#{row['group']}"
            if row["kind"] == "declared":
                print(f"{name[:44]:44s} {row['format']:5s} declared ({row['time_source']}, "
                      f"{row['fs_loader']:.3f} Hz)")
                continue
            print(
                f"{name[:44]:44s} {row['format']:5s} {row['n']:8d} {row['fs_median']:10.3f} "
                f"{row['fs_mean']:10.3f} {row['rel']:+10.4%} {row['gaps']:4d} "
                f"{row['max_gap_s']:8.3g} {row['drift']:8.1f} {row['kind']}"
            )
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
