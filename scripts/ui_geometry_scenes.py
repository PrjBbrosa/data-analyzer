"""Main-window and dialog scenes for check_ui_geometry's isolated Qt worker."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from time import monotonic

from scripts.capture_qss_offscreen_baseline import (
    MODES,
    _batch_sheet,
    _pump,
    _view_template_dialog,
)


@contextmanager
def _shown(app, widget, size=None):
    from PyQt5 import sip
    from PyQt5.QtCore import QEvent

    try:
        if size is not None:
            widget.resize(*size)
        widget.show()
        _pump(app)
        yield widget
    finally:
        # A probe has no interactive leave decision (in particular, don't
        # prompt to save the synthetic files in MainWindow.closeEvent).
        widget.hide()
        widget.close()
        if not sip.isdeleted(widget):
            widget.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        _pump(app)


def _load_examples(window, root):
    """Use the normal source and plotting paths, with no import workers."""
    import numpy as np
    import pandas as pd

    t = np.arange(501) / 100
    for index, name in enumerate(("a", "b", "c")):
        frame = pd.DataFrame({
            "Time": t,
            "Torque": np.sin(3 * t + index),
            "MotorSpeed": 1000 + 50 * np.cos(t + index),
        })
        window._register_file_data(
            str(root / f"{name}.csv"), frame, list(frame),
            {"Torque": "Nm", "MotorSpeed": "rpm"},
        )
    window._on_source_load_finished(list(window.files), notify=False)
    window.navigator.set_checked_channels([(fid, "Torque") for fid in window.files])
    window.navigator.channels_changed.emit()
    window.plot_time()


def _fold_inspector(inspector, mode, expanded):
    from mf4_analyzer.ui.inspector_sections.collapsible import _CollapsibleParamSection
    from mf4_analyzer.ui_kit.motion import POLICY_OFF

    if mode == "time":
        # The time page exposes its extra controls through the filter switch.
        inspector.filter_panel.set_enabled(expanded)
        return
    page = inspector.contextual_stack.currentWidget()
    for section in page.findChildren(_CollapsibleParamSection):
        section.set_motion_policy(POLICY_OFF)
        section.set_expanded(expanded)
    page.btn_facts.setChecked(expanded)


def _main_pages(app, window, capture):
    # Visit all defaults first, before writing any persisted expansion state.
    for state in ("default", "collapsed", "expanded"):
        for mode in MODES:
            window.toolbar._set_mode(mode)
            _pump(app)
            if window.chart_stack.current_mode() != mode:
                raise RuntimeError(f"Failed to switch to {mode}")
            if state != "default":
                _fold_inspector(window.inspector, mode, state == "expanded")
                _pump(app)
            # Expanding a card auto-scrolls it into view. Compare the same
            # viewport origin even if a card's size changes between builds.
            window.inspector._scroll.verticalScrollBar().setValue(0)
            capture(f"main-{mode}-{state}", window)


def _popovers(app, window, capture):
    window.toolbar._set_mode("time")
    _pump(app)
    window.chart_stack.set_cursor_mode("dual")
    card = window.chart_stack._time_card
    for name, button, popup in (
        ("tick-density", card._tick_density_btn, card._tick_density_popover),
        ("cursor-display", card.cursor_display_settings_button(), card.cursor_display_popover()),
    ):
        button.click()
        _pump(app)
        if not popup.isVisible():
            raise RuntimeError(f"Could not show {name}")
        capture(f"popover-{name}", popup)
        popup.hide()
        _pump(app)


def capture_scenes(app, tmp_root: Path, size: tuple[int, int], capture) -> None:
    """Call capture(name, widget) while each live scene is on screen."""
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    window.setFixedSize(*size)
    with _shown(app, window):
        _load_examples(window, tmp_root)
        # Freezing timers before the first idle paint can capture the same
        # geometry with either aliased or antialiased curves on Cocoa.
        from PyQt5.QtTest import QTest

        canvas = window.chart_stack.canvas_time
        deadline = monotonic() + 3
        _pump(app)
        while not (canvas.has_plotted_result() and canvas.capture_quality_settled()
                   and canvas.capture_interaction_idle()):
            if monotonic() > deadline:
                raise RuntimeError(f"Time plot failed to settle: {canvas.quality_status()}")
            QTest.qWait(10)
        _main_pages(app, window, capture)
        _popovers(app, window, capture)
        editor = ChannelEditorDrawer(window, window.files, window._active)
        with _shown(app, editor):
            capture("dialog-channel-editor", editor)

    with _shown(app, _view_template_dialog(), size) as template:
        capture("dialog-view-template", template)

    with _shown(app, _batch_sheet(tmp_root), size) as batch:
        for method in ("time", "fft", "fft_time", "order_time", "frf"):
            batch.apply_method(method)
            _pump(app)
            if batch.method() != method:
                raise RuntimeError(f"Failed to switch Batch to {method}")
            capture(f"batch-{method}", batch)
