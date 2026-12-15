"""Subplot browsing belongs to a live time View, never to its physical pane."""

import csv
import json

import pytest

from tests._helpers.import_tasks import wait_for_imports
from tests.ui.test_view_switch_integration import (
    _checked_pairs, _make_loaded_window, _set_checked,
)


@pytest.fixture
def window(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("TRACELAB_TIME_SCROLL", "1")
    path = tmp_path / "scroll.csv"
    names = [f"speed{i:02d}" for i in range(13)]
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time", *names])
        for i in range(40):
            writer.writerow([i / 100, *(i + j for j in range(len(names)))])
    w = _make_loaded_window(qtbot, qapp, str(path))
    _set_checked(w, *names)
    w.chart_stack.set_plot_mode("subplot")
    w.plot_time()
    qapp.processEvents()
    assert w.canvas_time._subplot_viewport.bar.maximum() > 0
    return w


def _browse(canvas, index):
    viewport = canvas._subplot_viewport
    viewport.bar.setValue(round((index + .25) * viewport.row_height))
    anchor = viewport.anchor()
    assert anchor.index == index
    return anchor


def _assert_anchor(canvas, expected):
    actual = canvas._subplot_viewport.anchor()
    assert actual.rows[actual.index].identity == expected.rows[expected.index].identity
    assert actual.fraction == pytest.approx(expected.fraction, abs=.02)


def test_duplicate_and_switch_preserve_independent_scroll_before_single_settle(
    window, monkeypatch,
):
    canvas = window.canvas_time
    first = _browse(canvas, 3)
    window._on_view_duplicate(0)
    assert canvas._subplot_viewport.bar.value() == 0
    second = _browse(canvas, 1)
    settled = []
    original = canvas.settle_view_restore

    def settle():
        settled.append(canvas._subplot_viewport.anchor().index)
        original()

    monkeypatch.setattr(canvas, "settle_view_restore", settle)
    window._switch_view(0)
    _assert_anchor(canvas, first)
    window._switch_view(1)
    _assert_anchor(canvas, second)
    assert settled == [3, 1]


def test_secondary_becomes_primary_without_inheriting_peer_scroll(window, qapp):
    primary = window.canvas_time
    window._on_view_duplicate(0)
    window._switch_view(0)
    window.view_manager.set_split(1)
    qapp.processEvents()
    secondary = window.chart_stack.secondary_canvas()
    left = primary.axes_list[0].view_box
    right = secondary.axes_list[0].view_box
    right.setXLink(left)
    qapp.processEvents()
    x_ranges = left.viewRange()[0], right.viewRange()[0]
    first = _browse(primary, 1)
    second = _browse(secondary, 4)
    qapp.processEvents()
    assert right.linkedView(right.XAxis) is left
    assert (left.viewRange()[0], right.viewRange()[0]) == x_ranges
    _assert_anchor(primary, first)
    right.setXLink(None)
    window._switch_view(1)
    qapp.processEvents()
    _assert_anchor(primary, second)
    window._switch_view(0)
    qapp.processEvents()
    _assert_anchor(primary, first)
    _assert_anchor(window.chart_stack.secondary_canvas(), second)


def test_sparse_edits_keep_surviving_channel_and_resolve_deleted_anchor(window):
    canvas = window.canvas_time
    viewport = canvas._subplot_viewport
    original = _browse(canvas, 4)
    checked = _checked_pairs(window)
    window.navigator.set_checked_channels(checked[1:3] + checked[4:])
    window._ch_changed()
    _assert_anchor(canvas, original)
    assert viewport.anchor().index == 2
    window.navigator.set_checked_channels(checked[1:3] + checked[5:])
    window._ch_changed()
    survivor = viewport.anchor()
    assert survivor.rows[survivor.index].identity == original.rows[5].identity
    window.navigator.set_checked_channels(checked)
    window._ch_changed()
    _assert_anchor(canvas, survivor)


def test_close_all_and_reimport_same_file_starts_at_top(window, tmp_path):
    canvas = window.canvas_time
    old = window.view_manager.get(0)
    _browse(canvas, 2)
    window.close_all(force=True)
    assert window._view_focus.subplot_anchor(old) is None
    assert not canvas._subplot_viewport.bar.isVisible()
    window.load_file(str(tmp_path / "scroll.csv"))
    wait_for_imports(window)
    _set_checked(window, *(f"speed{i:02d}" for i in range(13)))
    window._ch_changed()
    assert canvas._subplot_viewport.bar.maximum() > 0
    assert canvas._subplot_viewport.bar.value() == 0


def test_overlay_round_trip_restores_scroll_and_empty_selection_forgets_it(
    window, qapp, monkeypatch,
):
    monkeypatch.setattr(window, "_confirm_overlay_risk", lambda _risk: True)
    canvas = window.canvas_time
    anchor = _browse(canvas, 4)
    window.chart_stack.set_plot_mode("overlay")
    qapp.processEvents()
    assert not canvas._subplot_viewport.bar.isVisible()
    window.chart_stack.set_plot_mode("subplot")
    qapp.processEvents()
    _assert_anchor(canvas, anchor)
    checked = _checked_pairs(window)
    window.navigator.set_checked_channels([])
    window._ch_changed()
    assert not canvas._subplot_viewport.bar.isVisible()
    window.navigator.set_checked_channels(checked)
    window._ch_changed()
    assert canvas._subplot_viewport.bar.value() == 0


def test_close_reorder_and_reopen_do_not_reuse_scroll_position(
    window, qapp, tmp_path,
):
    manager = window.view_manager
    canvas = window.canvas_time
    first = _browse(canvas, 3)
    window._on_view_duplicate(0)
    _browse(canvas, 1)
    manager.reorder(0, 1)
    window._switch_view(1)
    _assert_anchor(canvas, first)
    closed = manager.get(0)
    window._delete_time_view(0, confirm=False)
    assert window._view_focus.subplot_anchor(closed) is None
    _assert_anchor(canvas, first)
    assert len(manager.views) == 1
    project = tmp_path / "scroll.tlproj"
    before = manager.get(0).view_id
    window.save_project(project)
    assert not window._project_session_is_dirty()
    _browse(canvas, 2)
    qapp.processEvents()
    assert not window._project_session_is_dirty()
    saved_view = json.loads(project.read_text())["views"][0]
    assert not any("scroll" in key or "anchor" in key for key in saved_view)
    window.open_project(project)
    wait_for_imports(window)
    qapp.processEvents()
    assert manager.get(0).view_id == before
    assert canvas._subplot_viewport.bar.maximum() > 0
    assert canvas._subplot_viewport.bar.value() == 0


def _locate_menu(window, monkeypatch, qapp, index, *, extra=None):
    from PyQt5.QtWidgets import QMenu
    from tests.ui.test_channel_name_copy import _open_menu

    widget = window.channel_list
    root = widget._file_items[next(iter(window.files))]
    root.setExpanded(True)
    item = root.child(index)
    widget.tree.setCurrentItem(item)
    if extra is not None:
        root.child(extra).setSelected(True)
    labels = []

    def choose(menu, *_args):
        labels.extend(a.text() for a in menu.actions())
        return next((a for a in menu.actions() if a.text() == "定位到波形" and a.isEnabled()), None)

    monkeypatch.setattr(QMenu, "exec_", choose)
    _open_menu(window.navigator, item, qapp)
    return labels


def test_locate_menu_reveals_actual_row_without_editing_view(window, monkeypatch, qapp, qtbot):
    canvas = window.canvas_time
    view = canvas._subplot_viewport
    checked = _checked_pairs(window)
    window.navigator.set_checked_channels(checked[1:4] + checked[6:])
    window._ch_changed()
    qapp.processEvents()
    original = _checked_pairs(window)
    bounds = [(h, h.get_xlim(), h.get_ylim()) for h in canvas.axes_list]
    assert "定位到波形" in _locate_menu(window, monkeypatch, qapp, 12)
    assert view.bar.value() == view.bar.maximum() > 0
    assert view._outline.isVisible()
    rect = canvas._glw.mapFromScene(canvas.axes_list[-1].view_box.sceneBoundingRect()).boundingRect()
    assert rect.contains(view._outline.geometry().center())
    assert _checked_pairs(window) == original
    assert bounds == [(h, h.get_xlim(), h.get_ylim()) for h in canvas.axes_list]
    assert "定位到波形" not in _locate_menu(window, monkeypatch, qapp, 0)
    assert "定位到波形" not in _locate_menu(window, monkeypatch, qapp, 12, extra=11)
    old = view.bar.value()
    _locate_menu(window, monkeypatch, qapp, 11)
    assert view.bar.value() == old
    qtbot.waitUntil(lambda: not view._outline.isVisible(), timeout=1800)


def test_locate_menu_uses_focused_pane_and_only_time_subplots(window, qapp, monkeypatch):
    stack = window.chart_stack
    window._on_view_duplicate(0)
    window._switch_view(0)
    window.view_manager.set_split(1)
    stack.set_focused_card(stack._secondary_card)
    qapp.processEvents()
    right = stack.secondary_canvas()._subplot_viewport
    assert "定位到波形" in _locate_menu(window, monkeypatch, qapp, 12)
    assert right.bar.value() == right.bar.maximum() > 0
    assert window.canvas_time._subplot_viewport.bar.value() == 0
    monkeypatch.setattr(window, "_confirm_overlay_risk", lambda _risk: True)
    stack._secondary_card.set_plot_mode("overlay")
    qapp.processEvents()
    assert stack.secondary_canvas()._overlay_mode
    assert "定位到波形" not in _locate_menu(window, monkeypatch, qapp, 12)
    assert not right._outline.isVisible()
    stack.set_mode("fft")
    assert "定位到波形" not in _locate_menu(window, monkeypatch, qapp, 12)
