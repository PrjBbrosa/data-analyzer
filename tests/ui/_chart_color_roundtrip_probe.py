"""One theme process of the chart-color round trip (graphite plan T6a).

Reads a pane appearance JSON, replots two same-named channels from different
sources, drives the real ChartOptionsDialog for one operation and prints the
pane appearance the canvas would persist. Run as a script with
``TRACELAB_THEME`` set; ``tests/ui/test_chart_color_readback.py`` chains the
processes light -> graphite -> light.
"""
from __future__ import annotations

import json
import sys

import numpy as np
from PyQt5.QtWidgets import QApplication

app = QApplication([])

from mf4_analyzer.ui import _axis_interaction  # noqa: E402
from mf4_analyzer.ui.dialogs import ChartOptionsDialog  # noqa: E402
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas  # noqa: E402


def _entry(fid, color):
    freq = np.linspace(0, 500, 256)
    time = np.linspace(0, 1.0, 400)
    return {"label": f"{fid} · torque", "color": color, "fid": fid, "channel": "torque",
            "freq": freq, "amp": np.exp(-((freq - 120) / 15.0) ** 2),
            "time": time, "signal": np.sin(2 * np.pi * 12.0 * time)}


def _select(dialog, fid):
    for index in range(dialog.combo_curve.count()):
        if dialog.combo_curve.itemText(index).startswith(fid):
            dialog.combo_curve.setCurrentIndex(index)
            return
    raise LookupError(fid)


def _recolor(fid, color):
    def edit(dialog):
        _select(dialog, fid)
        dialog.edit_curve_color.setText(color)
    return edit


OPERATIONS = {
    "noop": (lambda dialog: None, True),
    "title": (lambda dialog: dialog.edit_title.setText("Rack force"), True),
    "grid": (lambda dialog: dialog.chk_grid.setChecked(not dialog.chk_grid.isChecked()), True),
    "recolor_cancel": (_recolor("f2", "#16a34a"), False),
    "recolor": (_recolor("f2", "#16a34a"), True),
    "clear_override": (_recolor("f1", "#2563eb"), True),
}


def main():
    appearances, operation = json.loads(sys.argv[1]), sys.argv[2]
    edit, accept = OPERATIONS[operation]
    canvas = PgLineCanvas()
    canvas.resize(640, 480)
    canvas.set_user_appearances(appearances)
    canvas.plot_spectra([_entry("f1", "#2563eb"), _entry("f2", "#2563eb")],
                        xlim=(0.0, 500.0), amp_label="Amplitude", title="FFT")
    persisted = dict(appearances)
    canvas.user_appearance_committed.connect(
        lambda role, spec: persisted.__setitem__(role, spec) if spec else persisted.pop(role, None))

    def run(parent, handle, **kwargs):
        dialog = ChartOptionsDialog(parent, _axis_interaction.make_handle(handle), **kwargs)
        edit(dialog)
        if accept:
            dialog._accept_with_apply()
        else:
            dialog.reject()
        return accept

    _axis_interaction.edit_chart_options_dialog = run
    canvas.open_chart_options_dialog(parent=canvas)
    stored = {curve._appearance_key: curve._tracelab_stored_color.lower()
              for curve in canvas._amp_curves}
    print(json.dumps({"appearances": persisted, "stored": stored}, sort_keys=True))


main()
