"""Drive the production time card on native Qt with isolated settings.

PYTHONPATH=. .venv/bin/python scripts/probe_time_align.py --theme graphite
Run one theme per process. Timings include delivery to Qt and a synchronous
repaint, not display scanout. The warm plot is an unchanged-selection redraw.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd
from PyQt5 import QtCore
from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest

from scripts.probe_ui_chrome import _make_app, _save


def _add(w, root, rows, *, large=False):
    first = len(w.files)
    for i in range(first, rows):
        t = np.arange(500000) * .001 if large else np.arange(501) * .01
        x = t - (0., 1.16, .42)[i]
        y = (np.sin(.25*x) + .1*np.sin(5*x) if large else
             np.exp(-((x - 2.)/.22)**2) - .6*np.exp(-((x - 2.48)/.32)**2)
             + .1*np.sin(9*x) + .03*np.sin(39*x))
        frame = pd.DataFrame(dict(Time=t, Torque=y))
        w._register_file_data(str(root / f"sample_{'ABC'[i]}.csv"), frame, list(frame), {"Torque": "Nm"})
    w._on_source_load_finished(list(w.files)[first:])
    keys = [(fid, "Torque") for fid in w.files]
    if large:
        w.chart_stack.set_plot_mode("overlay")
    w.navigator.set_checked_channels(keys)
    if not large:
        w.navigator.channels_changed.emit()
    w.plot_time()
    QTest.qWait(400)
    assert len(w.canvas_time._channel_lines) == rows
    return keys


def _point(c, index, t):
    key, _, (axis, _) = list(c._channel_lines.composite_items())[index]
    x, y = c.channel_data[key][:2]
    i = np.argmin(abs(x - t))
    return c._glw.mapFromScene(axis.view_box.mapViewToScene(QPointF(x[i], y[i])))


def _exercise(app, w, root, out):
    c, panel = w.canvas_time, w.inspector.align_panel
    state = w.view_manager.get(0)
    result = {}

    def shot(name, *, inspector=False):
        QTest.qWait(180)
        assert not w.inspector._scroll.horizontalScrollBar().maximum(), name
        target = w.inspector if inspector else w
        _save(target.grab(), out / f"{name}.png")

    for count in (1, 2, 3):
        keys = _add(w, root, count)
        shot(f"{count}-idle")
        if count == 1:
            assert not panel.start_button.isEnabled()
            continue
        QTest.mouseClick(panel.start_button, Qt.LeftButton)
        QTest.qWait(150)
        assert c.align_pick.active
        vp = c._glw.viewport()
        points = [(0, 2.), (1, 3.16)]
        if count == 3:
            points.reverse()
        for i, (index, t) in enumerate(points):
            pos = _point(c, index, t)
            app.sendEvent(vp, QMouseEvent(QEvent.MouseMove, QPointF(pos), Qt.NoButton,
                                          Qt.NoButton, Qt.NoModifier))
            if i:
                shot(f"{count}-preview")
            QTest.mouseClick(vp, Qt.LeftButton, pos=pos)
            QTest.qWait(120)
        moving = keys[1][0]
        delta = state.time_alignment["shifts"][moving]
        result[f"{count}_shift"] = delta
        assert abs(delta + 1.16) <= .02
        QTest.keyClick(c, Qt.Key_Right)
        QTest.qWait(120)
        assert abs(state.time_alignment["shifts"][moving] - delta - .01) < 1e-10
        shot(f"{count}-adjust")
        QTest.mouseClick(panel.finish_button, Qt.LeftButton)
        shot(f"{count}-done")
        assert not c.align_pick.active and w._toast.action_labels() == ["撤销"]
        QTest.mouseClick(w._toast._action_buttons[0], Qt.LeftButton)
        shot(f"{count}-undo")
        assert not state.time_alignment
    for mode in ("time", "fft", "fft_time", "order", "frf"):
        w.toolbar._set_mode(mode)
        shot(f"panel-{mode}", inspector=True)
        assert panel.isVisible() == (mode == "time")
    return result


def _benchmark(app, w, root):
    keys = _add(w, root, 2, large=True)
    canvas = w.canvas_time
    costs = {}

    def measure(kind, callback):
        start = perf_counter()
        callback()
        app.processEvents()
        canvas.repaint()
        costs.setdefault(kind, []).append((perf_counter() - start) * 1000)

    def plot(channels):
        w.navigator.set_checked_channels(channels)
        w.plot_time()

    for _ in range(9):
        measure("plot", w.plot_time)
        QTest.qWait(200)
        measure("hide", lambda: plot(keys[:1]))
        QTest.qWait(200)
        measure("show", lambda: plot(keys))
        QTest.qWait(200)

    assert w._time_align.start()
    w._time_align.set_shift(keys[1][0], -1.16)
    QTest.qWait(300)
    state = w.view_manager.get(0)
    for i in range(20):
        key = Qt.Key_Right if i % 2 else Qt.Key_Left
        measure("nudge", lambda: QTest.keyClick(canvas, key))
        expected = -1.16 if i % 2 else -1.161
        assert abs(state.time_alignment["shifts"][keys[1][0]] - expected) < 1e-9
        assert not w._time_align._redraw.isActive()
    w._time_align.cancel()
    return {k: dict(median_ms=round(float(np.median(v)), 2),
                    p95_ms=round(float(np.percentile(v, 95)), 2), n=len(v))
            for k, v in costs.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(".state/align"))
    parser.add_argument("--theme", choices=("precision_light", "graphite"), default="precision_light")
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    out = args.out / args.theme
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)

        class Settings(QtCore.QSettings):
            def __init__(self, *_args, **_kwargs):
                super().__init__(str(root / "settings.ini"), self.IniFormat)

        with patch.object(QtCore, "QSettings", Settings):
            from mf4_analyzer.theme_choice import select_theme
            select_theme(args.theme)
            app = _make_app()
            from mf4_analyzer.ui.main_window import MainWindow

            w = MainWindow()
            w.resize(1400, 860)
            w.show()
            try:
                report = {"platform": app.platformName(), "theme": args.theme,
                          "dpr": w.devicePixelRatioF()}
                if args.benchmark:
                    report.update(_benchmark(app, w, root))
                else:
                    report.update(_exercise(app, w, root, out))
                data = json.dumps(report, ensure_ascii=False, indent=2)
                print(data)
                (out / ("cost.json" if args.benchmark else "report.json")).write_text(data)
            finally:
                w._project_dirty.mark_saved()
                w.close()
                w.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    main()
