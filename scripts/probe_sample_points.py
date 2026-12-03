#!/usr/bin/env python3
"""Sample-point probe: real-machine paint cost of "dots + dashed line".

Backs ``docs/analyzer/specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md``
§4.1 / §7 (Plan T0 step 3, T7 step 2). For each case it builds a
``TimeDomainCanvasPG`` in subplot mode with ``rows`` channels, each holding
``points`` evenly spaced records that are all inside the view, and times

* ``solid``   — the product's current solid pen;
* ``points``  — the same curve with a 5 px filled ``o`` symbol and a dashed
                pen (what the sample-point layer draws);

as one forced full repaint (``frame``) and as a pan sequence (``pan``: eight
``set_xlim`` + repaint steps over a 160 ms-style window that keeps every
record on screen).

``mode=direct`` (default) styles the PlotDataItems directly, so it works
before the product layer exists. ``mode=product`` builds native rows with
``appearance_meta["sample_points"] = True`` and lets the renderer decide;
use it after Plan T2 to measure the shipped path.

IMPORTANT — real machine only. Numbers from ``QT_QPA_PLATFORM=offscreen``
are not performance evidence (CLAUDE.md「验真机渲染」). The script refuses
to run offscreen unless ``--allow-offscreen`` is given (smoke only).

Usage:
    .venv/bin/python scripts/probe_sample_points.py --json-out out.json
    .venv/bin/python scripts/probe_sample_points.py --rows 1,8,24 --points 250,1000,2000
    .venv/bin/python scripts/probe_sample_points.py --screenshot-dir shots/
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

sys.path.insert(0, str(REPO_ROOT / "scripts"))
from probe_aa_ink_budget import (  # noqa: E402
    _percentiles,
    _qapp,
    _timed_repaint,
    _wait_window_exposed,
)

WIDTH, HEIGHT = 1600, 950
COLORS = ("#1769e0", "#00a67d", "#ff2038", "#ff5a0a", "#8747ff", "#d41445")
SYMBOL_SIZE = 5


def _rows(n_rows, n_points, *, span_s=1.0):
    import numpy as np

    rows = []
    for i in range(n_rows):
        t = np.linspace(0.0, span_s, n_points, dtype=np.float64)
        y = 50.0 * np.sin(2.0 * np.pi * (3.0 + 0.7 * i) * t) + 4.0 * i
        rows.append((
            f"ch{i:02d}", True, t, y, COLORS[i % len(COLORS)], "Nm",
            f"probe-{n_rows}-{n_points}",
        ))
    return rows


def _product_rows(n_rows, *, fs_hz=1000.0, seconds=30.0):
    """Native store rows with display bindings, as window.py builds them."""
    import numpy as np

    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
    from mf4_analyzer.io.signal_access import read_signal
    from mf4_analyzer.ui.sample_point_policy import sample_points_supported
    from mf4_analyzer.ui.time_curve_bindings import build_native_display_binding
    from mf4_analyzer.ui.time_xaxis import make_native_query

    axes, specs = [], []
    for i in range(n_rows):
        rate = fs_hz / (1 + (i % 4))          # four different clocks
        t = np.arange(int(seconds * rate)) / rate
        y = 50.0 * np.sin(2.0 * np.pi * (1.0 + 0.3 * i) * t) + 4.0 * i
        axes.append(AxisSpec(f"a{i}", f"clk{i}", "time", "s", t))
        specs.append(ChannelSpec(i, 1, f"ch{i:02d}", f"a{i}", y, unit="Nm"))
    store = NativeSignalStore.build(f"probe-{n_rows}", tuple(axes), tuple(specs))
    fd = FileData.from_native_store(
        "probe.mf4", store, source_metadata={"source_kind": "mdf", "layout": "native"},
    )
    rows = []
    for i in range(n_rows):
        name = f"ch{i:02d}"
        series = read_signal(fd, name)
        query = make_native_query(fd, series)
        binding = build_native_display_binding(
            source_fid="probe", channel=name, query=query,
            display_x=series.time, display_y=series.values,
            record_indices=np.arange(len(series.values), dtype=np.int64),
        )
        rows.append((
            name, True, binding.display_x, binding.display_y,
            COLORS[i % len(COLORS)], "Nm", "probe",
            {"native_query": binding, "display_binding": binding,
             "point_marker": binding.point_marker,
             "sample_points": sample_points_supported(fd)},
        ))
    return fd, rows


def _run_product_case(app, n_rows, args):
    """Full view, then a 160 ms window panned; sample points on vs off."""
    import numpy as np

    from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG

    out = {"rows": n_rows}
    fd, rows = _product_rows(n_rows)
    try:
        for label, enabled in (("off", False), ("on", True)):
            canvas = TimeDomainCanvasPG()
            canvas.resize(WIDTH, HEIGHT)
            canvas.show()
            exposed = _wait_window_exposed(app, canvas)
            viewport = canvas._glw.viewport()
            canvas.set_sample_points_enabled(enabled)
            canvas.plot_channels(rows, mode="subplot",
                                 render_context_key=("probe-product", n_rows, label))
            app.processEvents()
            full = [_timed_repaint(canvas, viewport)[0] for _ in range(args.frames)]
            pan = []
            canvas._begin_view_interaction()
            for start in np.linspace(10.0, 10.4, args.pan_steps):
                started = time.perf_counter()
                canvas._primary_xaxis_ax.set_xlim(float(start), float(start) + 0.160)
                viewport.repaint()
                app.processEvents()
                pan.append((time.perf_counter() - started) * 1000.0)
            canvas._end_view_interaction()
            canvas._flush_pending_refresh()
            app.processEvents()
            settled = [_timed_repaint(canvas, viewport)[0] for _ in range(args.frames)]
            f50, f95 = _percentiles(full)
            p50, p95 = _percentiles(pan[2:] or pan)
            s50, s95 = _percentiles(settled)
            out[label] = {
                "exposed": exposed,
                "full_frame_p50_ms": f50, "full_frame_p95_ms": f95,
                "pan_p50_ms": p50, "pan_p95_ms": p95,
                "zoomed_frame_p50_ms": s50, "zoomed_frame_p95_ms": s95,
                "active_channels": len(canvas._sample_points.active_keys()),
                "symbols": _symbol_count(canvas),
            }
            if args.screenshot_dir:
                shot_dir = Path(args.screenshot_dir)
                shot_dir.mkdir(parents=True, exist_ok=True)
                canvas.grab().save(str(shot_dir / f"product-r{n_rows}-{label}.png"))
            canvas.close()
            app.processEvents()
    finally:
        fd.close_source()
    return out


def _style(canvas, *, points):
    from PyQt5.QtCore import Qt
    import pyqtgraph as pg

    for _ck, _name, (_axis, line) in canvas._channel_lines.composite_items():
        pdi = line.plot_data_item
        pen = pdi.opts.get("pen")
        pen = pg.mkPen(pen)
        color = pen.color()
        if points:
            pen.setStyle(Qt.DashLine)
            pdi.setPen(pen)
            pdi.setSymbol("o")
            pdi.setSymbolSize(SYMBOL_SIZE)
            pdi.setSymbolBrush(pg.mkBrush(color))
            pdi.setSymbolPen(None)
        else:
            pen.setStyle(Qt.SolidLine)
            pdi.setPen(pen)
            pdi.setSymbol(None)


def _symbol_count(canvas):
    total = 0
    for _ck, _name, (_axis, line) in canvas._channel_lines.composite_items():
        pdi = line.plot_data_item
        if pdi.opts.get("symbol") is None:
            continue
        xd, _ = pdi.getData()
        total += 0 if xd is None else len(xd)
    return total


def _measure(app, canvas, viewport, *, frames, pan_steps):
    import numpy as np

    frame_ms = []
    suspects = 0
    for _ in range(frames):
        ms, suspect = _timed_repaint(canvas, viewport)
        frame_ms.append(ms)
        suspects += int(suspect)
    lo, hi = canvas._data_x_union()
    span = hi - lo
    window = span * 0.92
    pan_ms = []
    canvas._begin_view_interaction()
    for start in np.linspace(lo - span * 0.02, lo + span * 0.06, pan_steps):
        started = time.perf_counter()
        canvas._primary_xaxis_ax.set_xlim(float(start), float(start + window))
        viewport.repaint()
        app.processEvents()
        pan_ms.append((time.perf_counter() - started) * 1000.0)
    canvas._end_view_interaction()
    canvas._flush_pending_refresh()
    app.processEvents()
    f50, f95 = _percentiles(frame_ms)
    p50, p95 = _percentiles(pan_ms[2:] or pan_ms)
    return {
        "frame_p50_ms": f50, "frame_p95_ms": f95,
        "pan_p50_ms": p50, "pan_p95_ms": p95,
        "suspect_frames": suspects,
    }


def _run_case(app, n_rows, n_points, args):
    from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(WIDTH, HEIGHT)
    canvas.show()
    exposed = _wait_window_exposed(app, canvas)
    viewport = canvas._glw.viewport()
    canvas.plot_channels(
        _rows(n_rows, n_points), mode="subplot",
        render_context_key=("probe-points", n_rows, n_points),
    )
    app.processEvents()
    viewport.repaint()
    out = {
        "rows": n_rows, "points": n_points, "exposed": exposed,
        "width_px": int(canvas._current_pixel_width()),
        "dpr": float(canvas._glw.devicePixelRatioF()),
    }
    for label, points in (("solid", False), ("points", True)):
        if args.mode == "direct":
            _style(canvas, points=points)
        app.processEvents()
        out[label] = _measure(
            app, canvas, viewport, frames=args.frames, pan_steps=args.pan_steps,
        )
        out[label]["symbols"] = _symbol_count(canvas)
        if args.screenshot_dir:
            shot_dir = Path(args.screenshot_dir)
            shot_dir.mkdir(parents=True, exist_ok=True)
            canvas.grab().save(str(shot_dir / f"r{n_rows}-p{n_points}-{label}.png"))
    canvas.close()
    app.processEvents()
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", default="1,8,24")
    parser.add_argument("--points", default="250,1000,2000")
    parser.add_argument("--frames", type=int, default=9)
    parser.add_argument("--pan-steps", type=int, default=10)
    parser.add_argument("--mode", choices=("direct", "product"), default="direct")
    parser.add_argument("--json-out")
    parser.add_argument("--screenshot-dir")
    parser.add_argument("--allow-offscreen", action="store_true")
    args = parser.parse_args(argv)

    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" and not args.allow_offscreen:
        parser.error("offscreen numbers are not evidence; pass --allow-offscreen for a smoke run")

    app = _qapp()
    results = []
    print(f"platform={app.platformName()}", flush=True)
    if args.mode == "product":
        print(f"{'rows':>4} {'sp':>3} | {'full50':>7} {'pan50':>7} {'pan95':>7} {'zoom50':>7} {'act':>4} {'syms':>6}")
        for n_rows in (int(v) for v in args.rows.split(",")):
            case = _run_product_case(app, n_rows, args)
            results.append(case)
            for label in ("off", "on"):
                r = case[label]
                print(f"{n_rows:>4} {label:>3} | {r['full_frame_p50_ms']:>7.1f} {r['pan_p50_ms']:>7.1f}"
                      f" {r['pan_p95_ms']:>7.1f} {r['zoomed_frame_p50_ms']:>7.1f}"
                      f" {r['active_channels']:>4} {r['symbols']:>6}", flush=True)
        if args.json_out:
            Path(args.json_out).write_text(json.dumps(
                {"command": "probe_sample_points", "mode": "product",
                 "platform_plugin": app.platformName(), "cases": results}, indent=2,
            ), encoding="utf-8")
        return 0
    print(f"{'rows':>4} {'pts':>5} {'W':>5} | {'solid f50':>9} {'pan50':>7} {'pan95':>7} |"
          f" {'pts f50':>8} {'pan50':>7} {'pan95':>7} {'syms':>6}", flush=True)
    for n_rows in (int(v) for v in args.rows.split(",")):
        for n_points in (int(v) for v in args.points.split(",")):
            case = _run_case(app, n_rows, n_points, args)
            results.append(case)
            s, p = case["solid"], case["points"]
            print(
                f"{n_rows:>4} {n_points:>5} {case['width_px']:>5} |"
                f" {s['frame_p50_ms']:>9.1f} {s['pan_p50_ms']:>7.1f} {s['pan_p95_ms']:>7.1f} |"
                f" {p['frame_p50_ms']:>8.1f} {p['pan_p50_ms']:>7.1f} {p['pan_p95_ms']:>7.1f}"
                f" {p['symbols']:>6}"
                + ("  (suspect)" if s["suspect_frames"] or p["suspect_frames"] or not case["exposed"] else ""),
                flush=True,
            )
    payload = {
        "command": "probe_sample_points",
        "platform_plugin": app.platformName(),
        "cases": results,
    }
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
