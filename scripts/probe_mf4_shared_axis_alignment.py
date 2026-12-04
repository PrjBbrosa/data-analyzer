"""Probe: MF4 shared-axis alignment, v1 (longest axis + interpolation) vs v2 (snap).

Usage::

    PYTHONPATH=. .venv/bin/python scripts/probe_mf4_shared_axis_alignment.py \
        [--synthetic] [--output-dir /tmp/x] [--repeat 2] FILE.mf4 ...

For each file it prints the clock groups (rate, jitter, start/end), the
coverage of every reference candidate, and for v1 and v2: share of raw
samples whose value survives unchanged on the common axis, max/p99 time
shift, dropped points, whether every channel keeps its finite max/min, axis
length, total ``DataLoader.load_mf4`` time and the alignment-step time.

``--synthetic`` also writes the spec §1 cases C1-C4 to ``--output-dir`` (a
temporary directory by default; paths inside the repository are refused)
and probes them. Read-only on the inputs. Spec:
docs/analyzer/specs/2026-12-04-mf4-shared-axis-value-preserving-alignment-spec.md
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]


def _loader():
    from mf4_analyzer.io import loader
    return loader


def read_series(path):
    """Every usable signal as ``name -> (time, values)`` with duplicates kept."""
    loader = _loader()
    from mf4_analyzer.io.mdf_reader import open_mdf

    mdf = open_mdf(str(path), loader.ensure_mdf())
    out = {}
    try:
        version = getattr(mdf, "version", "")
        for name, (g, i) in loader.unique_mdf_channel_locations(mdf).items():
            block = loader._mdf_channel_block(mdf, g, i)
            if loader._is_mdf_time_master(block, version):
                continue
            sig = loader._read_mdf_signal(mdf, name, g, i)
            if sig is None or sig.samples is None:
                continue
            samples = np.asarray(sig.samples)
            if samples.ndim != 1 or samples.size == 0:
                continue
            if not np.issubdtype(samples.dtype, np.number) or samples.dtype.kind == "c":
                continue
            prepared, _facts = loader._prepare_mdf_time_series(
                sig.timestamps, samples, keep_duplicates=True,
            )
            if prepared is not None and np.unique(prepared[0]).size >= 2:
                out[str(name)] = prepared
    finally:
        mdf.close()
    return out


def _dedupe_last(t, v):
    keep = np.empty(t.size, dtype=bool)
    keep[-1] = True
    keep[:-1] = t[:-1] != t[1:]
    return t[keep], v[keep]


def clock_groups(series):
    groups = {}
    for name, (t, _v) in series.items():
        key = (t.size, float(t[0]), float(t[-1]), hash(t.tobytes()))
        groups.setdefault(key, []).append(name)
    rows = []
    for (size, start, stop, _h), names in groups.items():
        t = series[names[0]][0]
        u = np.unique(t)
        d = np.diff(u)
        med = float(np.median(d))
        rows.append({
            "channels": len(names),
            "points": size,
            "rate_hz": (1.0 / med) if med > 0 else float("inf"),
            "jitter": float(np.std(d) / med) if med > 0 else 0.0,
            "start": start,
            "stop": stop,
        })
    rows.sort(key=lambda r: (-r["rate_hz"], -r["points"]))
    return rows


def coverage_table(series):
    lo = min(float(t[0]) for t, _v in series.values())
    hi = max(float(t[-1]) for t, _v in series.values())
    span = hi - lo
    return sorted(
        {round((float(t[-1]) - float(t[0])) / span, 4) if span > 0 else 1.0
         for t, _v in series.values()},
    )


def evaluate_v1(series):
    deduped = {k: _dedupe_last(*tv) for k, tv in series.items()}
    ref_name = max(deduped, key=lambda k: deduped[k][0].size)  # first longest wins
    for k in deduped:
        if deduped[k][0].size > deduped[ref_name][0].size:
            ref_name = k
    ref_t = deduped[ref_name][0]
    total = sum(t.size for t, _v in series.values())
    kept = 0
    extremes = True
    started = time.perf_counter()
    aligned_all = {}
    for k, (t, v) in deduped.items():
        if t.shape == ref_t.shape and np.array_equal(t, ref_t):
            aligned_all[k] = v
        else:
            aligned_all[k] = np.interp(ref_t, t, v)
    step = time.perf_counter() - started  # the v1 alignment work only
    for k, (t, v) in deduped.items():
        aligned = aligned_all[k]
        if aligned is v:
            kept += t.size
        else:
            kept += int(np.count_nonzero(np.isin(t, ref_t)))
        raw = series[k][1]
        inside = (series[k][0] >= ref_t[0]) & (series[k][0] <= ref_t[-1]) & np.isfinite(raw)
        if np.any(inside):
            fin = aligned[np.isfinite(aligned)]
            if fin.size == 0 or fin.max() < raw[inside].max() or fin.min() > raw[inside].min():
                extremes = False
    return {
        "reference": ref_name,
        "axis": int(ref_t.size),
        "kept": kept / total if total else 1.0,
        "max_shift_ms": 0.0,
        "p99_shift_ms": 0.0,
        "dropped": total - sum(t.size for t, _v in deduped.values()),
        "extremes": extremes,
        "align_s": step,
    }


def evaluate_v2(series, *, extreme_guard=True):
    from mf4_analyzer.io.shared_axis_alignment import select_reference, snap_to_axis

    names = list(series)
    started = time.perf_counter()
    choice = select_reference([series[k] for k in names])
    axis = choice.axis
    total = sum(t.size for t, _v in series.values())
    kept = 0
    dropped = 0
    shifts = []
    extremes = True
    for k in names:
        t, v = series[k]
        if t[-1] < axis[0] or t[0] > axis[-1]:
            dropped += t.size
            continue
        result = snap_to_axis(choice, t, v, extreme_guard=extreme_guard)
        kept += result.counts["snapped_count"]
        dropped += result.counts["collision_dropped"] + result.counts["outside_reference_count"]
        extremes = extremes and result.counts["extremes_kept"]
        if result.offset_s is not None and result.offset_s.size:
            shifts.append(np.abs(result.offset_s.astype(np.float64)))
    step = time.perf_counter() - started
    allshift = np.concatenate(shifts) if shifts else np.zeros(1)
    return {
        "reference": names[choice.index],
        "axis": int(axis.size),
        "kept": kept / total if total else 1.0,
        "max_shift_ms": float(allshift.max()) * 1e3,
        "p99_shift_ms": float(np.percentile(allshift, 99)) * 1e3,
        "dropped": dropped,
        "extremes": bool(extremes),
        "align_s": step,
        "reason": choice.reason,
    }


def time_load(path, policy, repeat):
    loader = _loader()
    saved = loader.MF4_SHARED_ALIGNMENT_POLICY
    loader.MF4_SHARED_ALIGNMENT_POLICY = policy
    try:
        best = float("inf")
        for _ in range(repeat):
            started = time.perf_counter()
            loader.DataLoader.load_mf4(str(path))
            best = min(best, time.perf_counter() - started)
        return best
    finally:
        loader.MF4_SHARED_ALIGNMENT_POLICY = saved


def time_product_import(path, repeat):
    """Best-of wall time of the real import path (worker subprocess, default policy)."""
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry

    adapter = SourceAdapterRegistry.default().adapter_for(str(path))
    best = float("inf")
    for _ in range(repeat):
        started = time.perf_counter()
        adapter.load_sources(str(path))
        best = min(best, time.perf_counter() - started)
    return best


def write_synthetic(out_dir):
    from asammdf import MDF, Signal

    def sig(name, t, y):
        return Signal(samples=np.asarray(y, float), timestamps=np.asarray(t, float),
                      name=name, unit="Nm")

    t_a = np.arange(0, 10.0001, 0.01)
    t_b = np.arange(0, 0.5, 0.001)
    y_b = np.zeros_like(t_b)
    y_b[123] = 50.0
    t_r = np.arange(0, 10.0001, 0.01)
    t_c = t_r[:-1] + 0.005
    y_c = np.zeros_like(t_c)
    y_c[300] = 20.0
    t_f = np.arange(0, 10.0001, 0.001) + 0.0003
    t_s = np.arange(0, 10.0001, 0.01)
    y_s = np.zeros_like(t_s)
    y_s[400] = 30.0
    t_d = np.insert(np.arange(0, 1.0, 0.001), 501, 0.5)
    y_d = np.zeros_like(t_d)
    y_d[500] = 40.0
    cases = {
        "C1_fast_short_vs_slow_long": [[sig("Slow100Hz", t_a, np.sin(t_a))],
                                       [sig("Fast1k_spike", t_b, y_b)]],
        "C2_same_rate_half_period_offset": [[sig("Ref100Hz", t_r, np.cos(t_r))],
                                            [sig("CAN_offset_spike", t_c, y_c)]],
        "C3_ref_10x_denser_misaligned": [[sig("Ref1k", t_f, np.sin(t_f))],
                                         [sig("Slow_spike", t_s, y_s)]],
        "C4_duplicate_timestamp": [[sig("Dup_spike", t_d, y_d)],
                                   [sig("Ref1k", np.arange(0, 1.0, 0.001),
                                        np.zeros(1000))]],
    }
    paths = []
    for name, groups in cases.items():
        path = Path(out_dir) / f"{name}.mf4"
        mdf = MDF(version="4.10")
        for group in groups:
            mdf.append(group)
        mdf.save(str(path), overwrite=True)
        mdf.close()
        paths.append(path)
    return paths


def i2_counter_example():
    from mf4_analyzer.io.shared_axis_alignment import snap_to_axis

    axis = np.array([0.0, 1.0, 2.0, 3.0])
    t = np.array([0.0, 0.6, 0.9, 2.0, 3.0])
    v = np.array([9.0, 10.0, 9.0, -20.0, 0.0])
    bare = snap_to_axis(axis, t, v, extreme_guard=False)
    guarded = snap_to_axis(axis, t, v)
    return bare.values[bare.slots].tolist(), guarded.values[guarded.slots].tolist()


def _fmt(row):
    return (f"{row['kept'] * 100:6.2f}% | {row['max_shift_ms']:.2f} | "
            f"{row['p99_shift_ms']:.2f} | {row['dropped']} | "
            f"{'是' if row['extremes'] else '**否**'} | {row['axis']}")


def probe(path, repeat):
    series = read_series(path)
    print(f"\n### {Path(path).name}\n")
    print(f"- 通道 {len(series)}；原始样本 {sum(t.size for t, _v in series.values())}")
    for g in clock_groups(series):
        print(f"- 时钟：{g['channels']} 通道 × {g['points']} 点，{g['rate_hz']:.2f} Hz，"
              f"抖动 {g['jitter']:.3f}，{g['start']:.3f}–{g['stop']:.3f} s")
    cov = coverage_table(series)
    print(f"- 候选覆盖率（去重）：{cov}")
    if len(series) < 2:
        print("- 单通道，跳过对比")
        return None
    v1 = evaluate_v1(series)
    v2 = evaluate_v2(series)
    v2_bare = evaluate_v2(series, extreme_guard=False)
    load_v1 = time_load(path, "shared-longest-axis-v1", repeat)
    load_v2 = time_load(path, "shared-rate-snap-v2", repeat)
    print("\n| 策略 | 原值保留 | 最大时移 ms | p99 时移 ms | 丢点 | 极值全保住 | 轴长 |")
    print("| --- | ---: | ---: | ---: | ---: | --- | ---: |")
    print(f"| v1 | {_fmt(v1)} |")
    print(f"| v2 | {_fmt(v2)} |")
    print(f"| v2 无极值保护 | {_fmt(v2_bare)} |")
    product = time_product_import(path, repeat)
    delta = load_v2 - load_v1
    base = product - delta
    print(f"\n- 参考轴：v1 `{v1['reference']}`；v2 `{v2['reference']}` {v2['reason']}")
    print(f"- 产品导入总耗时（子进程，默认 v2，best of {repeat}）：{product:.3f} s；"
          f"v2−v1 = {delta * 1e3:+.0f} ms，占 v1 导入总耗时 {delta / base * 100:.1f}%（Spec §9 判据）")
    print(f"- load_mf4 总耗时（best of {repeat}）：v1 {load_v1:.3f} s，v2 {load_v2:.3f} s；"
          f"对齐步骤：v1 {v1['align_s']:.3f} s，v2 {v2['align_s']:.3f} s；"
          f"v2 对齐增量 / v1 总耗时 = {(v2['align_s'] - v1['align_s']) / load_v1 * 100:.1f}%；"
          f"总耗时差 / v1 = {(load_v2 - load_v1) / load_v1 * 100:.1f}%")
    return {"v1": v1, "v2": v2, "cov": cov, "load_v1": load_v1, "load_v2": load_v2}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--output-dir")
    parser.add_argument("--repeat", type=int, default=2)
    args = parser.parse_args(argv)
    files = list(args.files)
    if args.synthetic:
        out = Path(args.output_dir or tempfile.mkdtemp(prefix="mf4-v2-probe-")).resolve()
        if REPO in out.parents or out == REPO:
            parser.error("--output-dir must be outside the repository")
        out.mkdir(parents=True, exist_ok=True)
        files = [str(p) for p in write_synthetic(out)] + files
    bare, guarded = i2_counter_example()
    print(f"I2 反例：仅偏离度规则测量值 {bare}；加极值保护 {guarded}")
    for path in files:
        try:
            probe(path, args.repeat)
        except Exception as exc:  # report and continue: a probe, not a gate
            print(f"\n### {os.path.basename(path)}\n\n- 失败：{type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
