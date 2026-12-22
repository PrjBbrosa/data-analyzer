"""Measure the real analysis canvases during 20 horizontal and vertical resizes.

Run once with --out DIR on the reference checkout, then with --out OTHER
--baseline DIR on the candidate. Keep the Qt platform, DPR and theme fixed.
The figures include four event-loop passes per step, not compositor latency.
"""
import argparse
import json
from pathlib import Path
from statistics import median
import time
from unittest.mock import patch

import numpy as np
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QImage

import probe_view_switch_quality as probe
from mf4_analyzer.ui.pg_canvas.frf_canvas import PgFrfCanvas
from mf4_analyzer.ui.pg_canvas.heatmap_canvas import PgHeatmapCanvas
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas
from mf4_analyzer.ui.pg_canvas.viewbox import _WheelDeltaGraphicsLayoutWidget


def _scene(kind, noisy):
    if kind == "fft":
        canvas = PgLineCanvas()
        freq = np.linspace(0, 2000, 65536)
        t = np.linspace(0, 10, 40000)
        noise = np.abs(np.random.default_rng(7).standard_normal(freq.size))
        peak = (10 if noisy else 200) * np.exp(-((freq - 300) ** 2) / 40)

        def plot():
            canvas.plot_spectra([
                dict(label=f"ch{i}", color=probe.COLORS[i], freq=freq,
                     amp=noise * (1 + .1 * i) + peak, time=t,
                     signal=40 * np.sin(2 * np.pi * (3 + i) * t))
                for i in range(4)
            ], xlim=(0, 2000), amp_label="A", title="t")
    elif kind == "slice":
        canvas = PgHeatmapCanvas(with_slice=True)
        col = .5 + .12 * np.random.default_rng(1).standard_normal(1200)
        col[200] = 1.5 if noisy else 8.

        def plot():
            canvas.plot_or_update_heatmap(
                matrix=np.tile(col[:, None], (1, 300)), x_extent=(0., 10.),
                y_extent=(0., 1000.), x_label="Time (s)", y_label="Frequency (Hz)",
                amplitude_mode="amplitude", z_auto=True)
            canvas._seed_slice()
    else:
        canvas = PgFrfCanvas()

        def plot():
            result = probe._calib_frf_result(
                2049, "noisy_coh" if noisy else "clean", np.random.default_rng(3))
            canvas.set_result(result, {"frequency_scale": "linear"}, {})
    return canvas, plot


def _aa(canvas):
    items = ([canvas._slice_curve] if isinstance(canvas, PgHeatmapCanvas)
             else canvas._interactive_curves())
    return sum(bool(item.curve.opts["antialias"]) for item in items)


def _pixels(image):
    if image.isNull():
        raise ValueError("Missing or empty viewport image")
    image = image.convertToFormat(QImage.Format_RGB32)
    return np.frombuffer(image.constBits().asstring(image.sizeInBytes()),
                         np.uint8).reshape(image.height(), image.width(), 4)


def _measure(app, kind, noisy, axis, name, args):
    canvas, plot = _scene(kind, noisy)
    canvas.setAttribute(Qt.WA_ShowWithoutActivating)
    canvas.resize(1200, 760)
    canvas.show()
    try:
        if not probe._wait_window_exposed(app, canvas):
            raise RuntimeError("Window not exposed")
        probe._settle(app, 150)
        plot()
        probe._settle(app, 850)
        steps = []
        painted = []
        original = _WheelDeltaGraphicsLayoutWidget.paintEvent

        def paint(view, event):
            if view is canvas._glw:
                painted.append(_aa(canvas))
            return original(view, event)

        initial = _aa(canvas)
        with patch.object(_WheelDeltaGraphicsLayoutWidget, "paintEvent", paint):
            for i in range(1, 21):
                painted.clear()
                start = time.perf_counter()
                canvas.resize(1200 + (10 * i if axis == "h" else 0),
                              760 + (6 * i if axis == "v" else 0))
                for _ in range(4):
                    app.processEvents()
                elapsed = (time.perf_counter() - start) * 1000
                steps.append(dict(ms=elapsed, aa=_aa(canvas), paints=list(painted)))
        probe._settle(app, 850)
        image = canvas._glw.viewport().grab().toImage()
        if not image.save(str(args.out / name)):
            raise OSError(name)
        row = dict(name=name, dpr=canvas.devicePixelRatioF(), steps=steps,
                   median_ms=median(s["ms"] for s in steps),
                   painted_steps=sum(bool(s["paints"]) for s in steps),
                   aa_steps=sum(bool(s["aa"] or any(s["paints"])) for s in steps),
                   aa_start=initial, aa_end=_aa(canvas))
        if args.baseline:
            before = _pixels(QImage(str(args.baseline / name)))
            after = _pixels(image)
            if before.shape != after.shape:
                raise ValueError(f"{name} has mismatched sizes {before.shape}, {after.shape}")
            row["changed_pixels"] = int(np.count_nonzero(np.any(before != after, axis=2)))
        return row
    finally:
        canvas.close()
        canvas.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--reps", type=int, default=3)
    args = parser.parse_args()
    if args.reps < 1 or (args.baseline and args.baseline.resolve() == args.out.resolve()):
        parser.error("Use positive repetitions and distinct output and baseline directories")
    args.out.mkdir(parents=True, exist_ok=True)
    app = probe._qapp()
    if app.platformName() in ("offscreen", "minimal"):
        parser.error("Timing requires a native desktop")
    report = dict(platform=app.platformName(), runs=[])
    for rep in range(args.reps):
        for kind in ("fft", "slice", "frf"):
            for noisy in (False, True):
                for axis in "hv":
                    name = f"{kind}-{'noise' if noisy else 'peak'}-{axis}-{rep}.png"
                    row = _measure(app, kind, noisy, axis, name, args)
                    print(name, round(row["median_ms"], 2), row["aa_steps"],
                          row["painted_steps"], row.get("changed_pixels"), flush=True)
                    report["runs"].append(row)
    (args.out / "results.json").write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
