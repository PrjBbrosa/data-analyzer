#!/usr/bin/env python3
"""Cocoa before/after shots for the 2026-12-06 known-red product fixes.

Surfaces touched by plan 2026-12-06-full-suite-known-red-triage Task 8b/8c:
the cursor display popover (QSS palette merges), the status-bar import cancel
button (QSS palette merge) and the FRF compute card (异采样 row on the 32 px
track).

Usage (real machine only, never QT_QPA_PLATFORM=offscreen):
    PYTHONPATH=<tree> .venv/bin/python scripts/capture_known_red_visual.py <out-dir>
Run once per tree (e.g. a HEAD worktree and the working tree), then compare
the PNGs with ``--compare <before-dir> <after-dir>``.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def _app():
    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font
    from mf4_analyzer.ui_kit import load_stylesheet

    apply_global_chart_font(app)
    app.setStyle("Fusion")
    load_stylesheet(app)
    return app


def _settle(app, widget, rounds=20):
    from PyQt5.QtCore import QEventLoop, QTimer

    for _ in range(rounds):
        app.processEvents()
        loop = QEventLoop()
        QTimer.singleShot(10, loop.quit)
        loop.exec_()
    handle = widget.window().windowHandle()
    return bool(handle is not None and handle.isExposed())


def _save(app, widget, path):
    exposed = _settle(app, widget)
    image = widget.grab().toImage()
    image.save(str(path))
    return {"exposed": exposed, "size": [image.width(), image.height()],
            "dpr": image.devicePixelRatio()}


def capture(out: Path) -> dict:
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QStatusBar

    out.mkdir(parents=True, exist_ok=True)
    app = _app()
    facts = {}

    from mf4_analyzer.ui.chart_stack.cursor_display import CursorDisplayPopover
    from mf4_analyzer.ui.cursor_display_model import CursorDisplayOptions

    popover = CursorDisplayPopover()
    popover.set_options(CursorDisplayOptions(
        show_max_point=True, show_min_point=False, show_max_value=True,
        show_min_value=False, show_avg_value=True, show_delta_value=False,
    ))
    popover.set_hint_visible(True)
    popover.resize(300, popover.sizeHint().height())
    popover.move(QPoint(200, 200))
    popover.show()
    # One unchecked option takes focus so the :focus border is in the shot.
    focus = popover._checks["show_min_value"]
    focus.setFocus()
    facts["cursor_popover"] = _save(app, popover, out / "cursor_popover.png")
    popover.hide()

    from mf4_analyzer.ui.compute_progress import ComputeProgressWidget

    bar = QStatusBar()
    bar.setObjectName("surfaceStatusBar")
    progress = ComputeProgressWidget(bar)
    bar.addPermanentWidget(progress)
    progress.begin("正在导入 sample.mf4", total=100)
    progress.set_progress(40, 100)
    progress.show_cancel_action("取消导入", enabled=True)
    bar.resize(520, 30)
    bar.move(QPoint(200, 520))
    bar.show()
    facts["status_cancel"] = _save(app, bar, out / "status_cancel.png")
    bar.hide()

    from mf4_analyzer.ui.inspector_sections import FrfContextual

    ctx = FrfContextual()
    ctx.resize(288, 1200)
    ctx.move(QPoint(600, 40))
    ctx.show()
    _settle(app, ctx)
    card = ctx.spin_t_win.parentWidget()
    while card is not None and card.objectName() == "":
        card = card.parentWidget()
    target = card if card is not None else ctx
    facts["frf_card"] = _save(app, target, out / "frf_card.png")
    facts["frf_card"]["widget"] = target.objectName()
    ctx.hide()

    (out / "facts.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
    return facts


def compare(before: Path, after: Path) -> dict:
    import numpy as np
    from PyQt5.QtGui import QImage

    report = {}
    for png in sorted(before.glob("*.png")):
        a, b = QImage(str(png)), QImage(str(after / png.name))
        row = {
            "before_sha256": hashlib.sha256(png.read_bytes()).hexdigest()[:16],
            "after_sha256": hashlib.sha256((after / png.name).read_bytes()).hexdigest()[:16],
            "before_size": [a.width(), a.height()],
            "after_size": [b.width(), b.height()],
        }
        if (a.width(), a.height()) == (b.width(), b.height()):
            def arr(img):
                img = img.convertToFormat(QImage.Format_RGBA8888)
                ptr = img.constBits()
                ptr.setsize(img.byteCount())
                return np.frombuffer(ptr, np.uint8).reshape(img.height(), img.width(), 4)
            delta = np.abs(arr(a).astype(int) - arr(b).astype(int)).max(axis=2)
            changed = delta > 0
            row["changed_px"] = int(changed.sum())
            row["changed_pct"] = round(100.0 * changed.mean(), 3)
            row["max_channel_delta"] = int(delta.max())
            if changed.any():
                ys, xs = np.nonzero(changed)
                row["changed_bbox_xywh"] = [int(xs.min()), int(ys.min()),
                                            int(xs.max() - xs.min() + 1),
                                            int(ys.max() - ys.min() + 1)]
        report[png.name] = row
    return report


if __name__ == "__main__":
    if sys.argv[1:2] == ["--compare"]:
        print(json.dumps(compare(Path(sys.argv[2]), Path(sys.argv[3])), indent=2))
    else:
        print(json.dumps(capture(Path(sys.argv[1])), indent=2))
