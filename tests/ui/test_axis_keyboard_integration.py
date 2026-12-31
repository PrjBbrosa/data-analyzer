"""Type through the focused Inspector with a real, bound heatmap behind it."""
import pytest
from PyQt5.QtCore import Qt

from tests._helpers.import_tasks import wait_for_imports

from .test_heatmap_color_state_integration import (
    _cache, _levels, _other, _seed, color_win,  # noqa: F401
)


@pytest.fixture(params=["order", "fft_time"])
def heatmap(request, color_win, qapp, qtbot):
    win, section = color_win, request.param
    state, result = _seed(win, section)
    state.params.update(
        amplitude_mode="Amplitude" if section == "order" else "amplitude",
        z_auto=False, z_floor=0.0, z_ceiling=0.12,
    )
    _cache(win, section, state, result)
    win._on_analysis_view_switched(section, 0)
    ctx = win._analysis_ctx(section)
    ctx._axis_section.set_expanded(True)
    win.show()
    win.activateWindow()
    qapp.processEvents()
    spin = ctx.spin_z_ceiling
    win.inspector._scroll.ensureWidgetVisible(spin)
    spin.setFocus()
    qtbot.waitUntil(spin.hasFocus)
    assert spin.isVisible() and spin.text() == "0.12"
    assert not spin.lineEdit().visibleRegion().isEmpty()
    canvas = win._analysis_page(section).pane_canvas(0)
    assert _levels(canvas) == (0.0, 0.12)
    return win, section, state, result, ctx, canvas


def _assert_levels(state, canvas, lo, hi):
    assert (state.params["z_floor"], state.params["z_ceiling"]) == (lo, hi)
    assert _levels(canvas) == (lo, hi)
    assert tuple(canvas._cbar.levels()) == (lo, hi)


def test_keyboard_replaces_ceiling_only_on_return(heatmap, qtbot):
    _, _, state, _, ctx, canvas = heatmap
    spin = ctx.spin_z_ceiling
    spin.selectAll()
    changes = []
    ctx.display_params_changed.connect(changes.append)
    for index, char in enumerate("0.05", start=1):
        qtbot.keyClicks(spin, char)
        assert spin.text() == "0.05"[:index]
        assert not changes
        _assert_levels(state, canvas, 0.0, 0.12)
    qtbot.keyClick(spin, Qt.Key_Return)
    assert [p["z_ceiling"] for p in changes] == [0.05]
    assert spin.text() == "0.05"
    _assert_levels(state, canvas, 0.0, 0.05)


def test_backspace_draft_survives_same_window_projection_until_focus_out(heatmap, qtbot):
    win, section, state, _, ctx, canvas = heatmap
    spin = ctx.spin_z_ceiling
    spin.lineEdit().setCursorPosition(len(spin.text()))
    for draft in ("0.1", "0."):
        qtbot.keyClick(spin, Qt.Key_Backspace)
        assert spin.text() == draft
        _assert_levels(state, canvas, 0.0, 0.12)
    win._settle_heatmap_color(section)
    assert spin.text() == "0." and spin.lineEdit().cursorPosition() == 2
    qtbot.keyClicks(spin, "05")
    _assert_levels(state, canvas, 0.0, 0.12)
    ctx.spin_z_floor.setFocus()
    assert spin.text() == "0.05"
    _assert_levels(state, canvas, 0.0, 0.05)


def test_empty_and_invalid_ceiling_keep_last_window_then_accept_full_precision(heatmap, qtbot):
    win, _, state, _, ctx, canvas = heatmap
    spin = ctx.spin_z_ceiling
    spin.selectAll()
    qtbot.keyClick(spin, Qt.Key_Delete)
    assert spin.text() == ""
    qtbot.keyClick(spin, Qt.Key_Return)
    assert spin.text() == "0.12"
    _assert_levels(state, canvas, 0.0, 0.12)
    spin.selectAll()
    qtbot.keyClicks(spin, "0")
    qtbot.keyClick(spin, Qt.Key_Return)
    assert "色阶下限" in win.statusBar.currentMessage()
    _assert_levels(state, canvas, 0.0, 0.12)
    spin.selectAll()
    qtbot.keyClicks(spin, "0.123456")
    for key in (Qt.Key_Enter, Qt.Key_Return):
        qtbot.keyClick(spin, key)
        assert spin.text() == "0.123456"
        _assert_levels(state, canvas, 0.0, 0.123456)
    floor = ctx.spin_z_floor
    floor.setFocus()
    floor.selectAll()
    qtbot.keyClicks(floor, "-0.012345")
    qtbot.keyClick(floor, Qt.Key_Tab)
    assert floor.text() == "-0.012345"
    _assert_levels(state, canvas, -0.012345, 0.123456)


def test_pending_ceiling_commits_to_outgoing_view_on_switch_and_save(heatmap, qtbot, tmp_path):
    win, section, first, result, ctx, canvas = heatmap
    second = _other(win, section, first, result)
    second.params["z_ceiling"] = 0.7
    spin = ctx.spin_z_ceiling
    spin.selectAll()
    qtbot.keyClicks(spin, "0.123456")
    _assert_levels(first, canvas, 0.0, 0.12)
    win._on_analysis_switch(section, 1)
    assert first.params["z_ceiling"] == 0.123456
    assert spin.text() == "0.7"
    _assert_levels(second, canvas, 0.0, 0.7)
    spin.setFocus()
    spin.selectAll()
    qtbot.keyClicks(spin, "0.654321")
    _assert_levels(second, canvas, 0.0, 0.7)
    project = tmp_path / "pending-axis.tlproj"
    assert win.save_project(project)
    _assert_levels(second, canvas, 0.0, 0.654321)
    win.open_project(project)
    wait_for_imports(win)
    restored = win.analysis_managers[section].views
    assert [view.params["z_ceiling"] for view in restored] == [0.123456, 0.654321]


def test_db_keyboard_edit_keeps_unedited_boundary_exact(heatmap, qtbot):
    win, section, state, result, ctx, canvas = heatmap
    upper = 0.234567891
    state.params.update(
        amplitude_mode="Amplitude dB" if section == "order" else "amplitude_db",
        z_floor=-80.0, z_ceiling=upper,
    )
    _cache(win, section, state, result)
    win._on_analysis_view_switched(section, 0)
    assert ctx.combo_amp_unit.currentText() == "dB"
    assert ctx.spin_z_ceiling.text() == "0.23"
    floor = ctx.spin_z_floor
    floor.setFocus()
    floor.selectAll()
    qtbot.keyClicks(floor, "-65.123456")
    _assert_levels(state, canvas, -80.0, upper)
    qtbot.keyClick(floor, Qt.Key_Return)
    assert floor.text() == "-65.123456"
    _assert_levels(state, canvas, -65.123456, upper)
