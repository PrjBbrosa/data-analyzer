"""Chart options read the stored curve color, never the display pen.

Graphite plan T6a / spec §3.4 "存储、显示与编辑": a curve's pen carries the
display color, which differs from the stored color under a dark theme. The
review probe changed only the pen (stored ``#2563EB`` drawn as ``#86AAF1``),
committed a title-only edit and got an extra ``line_colors`` override. The
editor must read and write the stored color; only the paint boundary maps it.
"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
import pytest
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QColorDialog

from mf4_analyzer._palette import FILE_PALETTES
from mf4_analyzer.ui import _axis_interaction
from mf4_analyzer.ui.chart_appearance_model import appearance_channel_key
from mf4_analyzer.ui.data_color import file_palette_colors
from mf4_analyzer.ui.pg_canvas.line_canvas import PgLineCanvas

STORED = "#2563eb"
DISPLAYED = "#86aaf1"


@pytest.fixture
def canvas(qapp):
    c = PgLineCanvas()
    c.resize(640, 480)
    yield c
    c.deleteLater()


def _entry(fid="f1", channel="torque", color=STORED):
    freq = np.linspace(0, 500, 256)
    time = np.linspace(0, 1.0, 1000)
    return {
        "label": f"{fid} · {channel}", "color": color, "fid": fid, "channel": channel,
        "freq": freq, "amp": np.exp(-((freq - 120) / 15.0) ** 2),
        "time": time, "signal": np.sin(2 * np.pi * 12.0 * time),
    }


def _show_display_color(curve, color=DISPLAYED):
    """What a dark theme's paint boundary does: same stored color, other pen."""
    pen = pg.mkPen(color, width=curve.opts["pen"].widthF())
    curve.setPen(pen)


def _run_real_dialog(monkeypatch, edit):
    """Drive the real ChartOptionsDialog: ``edit(dialog)`` then 确定."""
    seen = {}

    def run(parent, handle, **kwargs):
        from mf4_analyzer.ui.dialogs import ChartOptionsDialog

        dialog = ChartOptionsDialog(parent, _axis_interaction.make_handle(handle), **kwargs)
        seen["curve_color_field"] = dialog.edit_curve_color.text().strip().lower()
        edit(dialog)
        dialog._accept_with_apply()
        dialog.deleteLater()
        return True

    monkeypatch.setattr(_axis_interaction, "edit_chart_options_dialog", run)
    return seen


def _commits(canvas):
    commits = []
    canvas.user_appearance_committed.connect(lambda role, spec: commits.append((role, spec)))
    return commits


def _set_title(dialog, text="New title"):
    dialog.edit_title.setText(text)


def test_title_only_edit_on_spectrum_adds_no_line_color(canvas, monkeypatch):
    canvas.plot_spectra([_entry()], xlim=(0.0, 500.0), amp_label="Amplitude", title="FFT")
    _show_display_color(canvas._amp_curves[0])
    commits = _commits(canvas)
    seen = _run_real_dialog(monkeypatch, _set_title)

    assert canvas.open_chart_options_dialog(parent=canvas) is True
    assert seen["curve_color_field"] == STORED
    role, spec = commits[-1]
    assert role == "spectrum" and spec.get("title") == "New title"
    assert "line_colors" not in spec
    # The display pen is left alone: editing a title does not repaint curves.
    assert canvas._amp_curves[0].opts["pen"].color().name() == DISPLAYED


def test_title_only_edit_on_time_preview_adds_no_line_color(canvas, monkeypatch):
    canvas.plot_time_preview([_entry()], title="时域预览")
    _show_display_color(canvas._time_curves[0])
    commits = _commits(canvas)
    seen = _run_real_dialog(monkeypatch, _set_title)

    canvas._edit_time_curve_appearance(0)
    assert seen["curve_color_field"] == STORED
    role, spec = commits[-1]
    assert role == "preview" and "line_colors" not in spec


def test_explicit_recolor_stores_the_input_and_reset_returns_to_the_source(canvas, monkeypatch):
    canvas.plot_spectra([_entry()], xlim=(0.0, 500.0), amp_label="Amplitude", title="FFT")
    _show_display_color(canvas._amp_curves[0])
    commits = _commits(canvas)

    def recolor(dialog):
        dialog.edit_curve_color.setText("#D97706")

    _run_real_dialog(monkeypatch, recolor)
    canvas.open_chart_options_dialog(parent=canvas)
    key = appearance_channel_key("f1", "torque")
    assert commits[-1][1]["line_colors"] == {key: "#d97706"}

    # Typing the source color back clears the override instead of storing it.
    def back_to_source(dialog):
        dialog.edit_curve_color.setText(STORED.upper())

    _run_real_dialog(monkeypatch, back_to_source)
    canvas.open_chart_options_dialog(parent=canvas)
    assert "line_colors" not in commits[-1][1]


# -- Cross-theme round trip ---------------------------------------------------
# Two channels named "torque" from different files; f1 carries a custom color,
# f2 none. Each operation runs in a light process, then a graphite and a light
# process reopen the result with no edit. Whatever the theme paints, only the
# user's own edit may show up in the stored appearance.

import json as _json  # noqa: E402
import os as _os  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
import subprocess as _subprocess  # noqa: E402
import sys as _sys  # noqa: E402

_REPO = _Path(__file__).resolve().parents[2]
_PROBE = _Path(__file__).with_name("_chart_color_roundtrip_probe.py")
_F1 = appearance_channel_key("f1", "torque")
_F2 = appearance_channel_key("f2", "torque")
_START = {"spectrum": {"line_colors": {_F1: "#d97706"}}}


def _theme_process(theme, appearances, operation):
    env = dict(_os.environ, PYTHONPATH=str(_REPO), QT_QPA_PLATFORM="offscreen", TMPDIR="/tmp")
    env.pop("TRACELAB_THEME", None)
    if theme:
        env["TRACELAB_THEME"] = theme
    result = _subprocess.run([_sys.executable, str(_PROBE), _json.dumps(appearances), operation],
                             cwd=_REPO, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr or result.stdout
    return _json.loads(result.stdout.strip().splitlines()[-1])


_EXPECTED = {
    "noop": ({_F1: "#d97706"}, {}),
    "title": ({_F1: "#d97706"}, {"title": "Rack force"}),
    "grid": ({_F1: "#d97706"}, {"grid": False}),
    "recolor_cancel": ({_F1: "#d97706"}, {}),
    "recolor": ({_F1: "#d97706", _F2: "#16a34a"}, {}),
    "clear_override": ({}, {}),
}


@pytest.mark.parametrize("operation", sorted(_EXPECTED))
def test_light_graphite_light_round_trip_keeps_only_the_users_edit(operation):
    colors, extra = _EXPECTED[operation]
    expected = dict(extra)
    if colors:
        expected["line_colors"] = colors
    expected = {"spectrum": expected} if expected else {}

    first = _theme_process(None, _START, operation)
    assert first["appearances"] == expected
    second = _theme_process("graphite", first["appearances"], "noop")
    third = _theme_process(None, second["appearances"], "noop")
    assert second["appearances"] == third["appearances"] == expected
    effective = {_F1: colors.get(_F1, "#2563eb"), _F2: colors.get(_F2, "#2563eb")}
    for report in (first, second, third):
        assert report["stored"] == effective


@pytest.mark.parametrize("theme,expected", [
    ("precision_light", ["#1064b1", "#1064b1"]),
    ("graphite", ["#67acf9", "#64aeff"]),
])
def test_same_hex_paints_as_default_or_override_by_source_identity(theme, expected):
    report = _theme_process(theme, {}, "file_palette")
    assert report["stored"] == ["#1064b1", "#1064b1"]
    assert report["overrides"] == [["f2", "torque", "#1064b1"]]
    assert report["time"] == report["spectrum"] == report["preview"] == expected


@pytest.fixture
def graphite_slot(monkeypatch):
    monkeypatch.setattr("mf4_analyzer.ui.data_color.theme_id", lambda: "graphite")
    return file_palette_colors(FILE_PALETTES[0])[0]


@pytest.mark.parametrize("role", ["spectrum", "preview"])
@pytest.mark.parametrize("operation", ["noop", "title", "grid"])
def test_same_rgb_chart_override_survives_options_and_replot(
        canvas, monkeypatch, graphite_slot, role, operation):
    # An old manual choice now matches the file default. Only the default
    # should get the palette's calibrated Graphite color.
    colors = {_F1: "#1064b1"}
    canvas.set_user_appearances({role: {"line_colors": colors}})
    entries = [_entry(fid, color=graphite_slot) for fid in ("f1", "f2")]

    def plot():
        if role == "spectrum":
            canvas.plot_spectra(entries, xlim=(0, 500), amp_label="Amplitude", title="FFT")
            return canvas._amp_curves
        canvas.plot_time_preview(entries, title="Time preview")
        return canvas._time_curves

    def edit(dialog):
        if operation == "title":
            _set_title(dialog)
        elif operation == "grid":
            dialog.chk_grid.toggle()

    assert [c.opts["pen"].color().name() for c in plot()] == ["#64aeff", "#67acf9"]
    commits = _commits(canvas)
    _run_real_dialog(monkeypatch, edit)
    if role == "spectrum":
        canvas.open_chart_options_dialog(parent=canvas)
    else:
        canvas._edit_time_curve_appearance(0)
    saved_role, spec = commits[-1]
    assert saved_role == role
    if operation == "title":
        assert spec["title"] == "New title"
    elif operation == "grid":
        assert spec["grid"] is False
    assert spec.get("line_colors") == colors
    canvas.set_user_appearances({role: spec})
    assert [c.opts["pen"].color().name() for c in plot()] == ["#64aeff", "#67acf9"]


def test_preview_right_axis_keeps_its_override_until_explicit_reset(
        canvas, monkeypatch, graphite_slot):
    entries = [_entry(fid, color=graphite_slot) for fid in ("f1", "f2")]
    colors = {_F2: "#1064b1"}
    canvas.set_user_appearances({"preview": {"line_colors": colors}})
    canvas.plot_time_preview(entries, title="Time preview")
    commits = _commits(canvas)
    monkeypatch.setattr(QColorDialog, "getColor", lambda current, *_: current)
    canvas._edit_time_curve_appearance(1)
    assert not commits
    _run_real_dialog(monkeypatch, _set_title)
    canvas._edit_time_curve_appearance(0)
    assert commits[-1][1].get("line_colors") == colors
    assert canvas._time_overlay_axes[0].textPen().color().name() == "#64aeff"

    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#d97706"))
    canvas._edit_time_curve_appearance(1)
    assert commits[-1][1]["line_colors"] == {_F2: "#d97706"}
    canvas.plot_time_preview(entries, title="Time preview")
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor(graphite_slot))
    canvas._edit_time_curve_appearance(1)
    assert "line_colors" not in commits[-1][1]
    assert entries[1]["color"] is graphite_slot
    assert canvas._time_curves[1].opts["pen"].color().name() == "#67acf9"
    assert canvas._time_overlay_axes[0].textPen().color().name() == "#67acf9"


def test_spectrum_return_to_palette_restores_calibrated_pen(canvas, monkeypatch, graphite_slot):
    canvas.set_user_appearances({"spectrum": {"line_colors": {_F1: "#d97706"}}})
    canvas.plot_spectra(
        [_entry(color=graphite_slot)], xlim=(0, 500), amp_label="Amplitude", title="FFT",
    )
    commits = _commits(canvas)
    _run_real_dialog(monkeypatch, lambda dialog: dialog.edit_curve_color.setText(str(graphite_slot)))
    canvas.open_chart_options_dialog(parent=canvas)
    assert "line_colors" not in commits[-1][1]
    assert canvas._amp_curves[0].opts["pen"].color().name() == "#67acf9"
