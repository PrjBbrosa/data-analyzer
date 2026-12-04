"""Native MF4 single-record channels fold under one collapsed group.

Spec 2026-11-17 §128/§149 keeps single points (real position, Fs unknown) and
never auto-checks them; the channel tree only folds them so hundreds of them
do not bury the curve channels.
"""
import numpy as np
from PyQt5.QtCore import Qt

from mf4_analyzer.io.file_data import FileData
from mf4_analyzer.io.native_signal_store import AxisSpec, ChannelSpec, NativeSignalStore
from mf4_analyzer.ui.widgets import MultiFileChannelWidget
from mf4_analyzer.ui.widgets.channel_tree import SINGLE_POINT_GROUP_KIND


def _native_file(name, curves=("torque", "speed"), dots=("dot0", "dot1", "dot2")):
    t = np.arange(16.0) / 100.0
    axes = [AxisSpec("fast", "clock-fast", "time", "s", t)]
    channels = [
        ChannelSpec(0, i + 1, ch, "fast", np.sin(t + i)) for i, ch in enumerate(curves)
    ]
    for i, ch in enumerate(dots):
        axis_id = f"once{i}"
        axes.append(AxisSpec(axis_id, f"clock-{axis_id}", "time", "s", np.array([0.05 * i])))
        channels.append(ChannelSpec(i + 1, 1, ch, axis_id, np.array([100.0 + i])))
    store = NativeSignalStore.build(f"single-point-{name}", axes, channels)
    return FileData.from_native_store(f"/data/{name}.mf4", store)


def _widget(qtbot, fid, fd):
    widget = MultiFileChannelWidget()
    qtbot.addWidget(widget)
    widget.add_file(fid, fd)
    widget.set_attached_file_ids([fid])
    return widget


def _kinds(item):
    return [item.child(i).data(0, Qt.UserRole)[0] for i in range(item.childCount())]


def _checked(widget):
    return {(fid, ch) for fid, ch, _color in widget.get_checked_channels()}


def _group(widget, fid):
    root = widget._file_items[fid]
    for i in range(root.childCount()):
        child = root.child(i)
        if child.data(0, Qt.UserRole)[0] == SINGLE_POINT_GROUP_KIND:
            return child
    return None


def test_single_points_fold_into_one_collapsed_group(qapp, qtbot):
    fd = _native_file("mixed")
    widget = _widget(qtbot, "f0", fd)
    root = widget._file_items["f0"]

    assert _kinds(root) == ["channel", "channel", SINGLE_POINT_GROUP_KIND]
    group = _group(widget, "f0")
    assert group.text(0) == "单点通道 (3)"
    assert not group.isExpanded()
    assert not (group.flags() & Qt.ItemIsUserCheckable)
    assert [group.child(i).data(0, Qt.UserRole) for i in range(3)] == [
        ("channel", "f0", "dot0"), ("channel", "f0", "dot1"), ("channel", "f0", "dot2"),
    ]
    assert [group.child(i).text(1) for i in range(3)] == ["1", "1", "1"]
    # Nothing is lost: every channel stays a live, checkable leaf.
    assert {key[1] for key in widget._live_channel_keys()} == set(fd.get_signal_channels())


def test_all_single_point_file_stays_flat(qapp, qtbot):
    widget = _widget(qtbot, "f0", _native_file("dots", curves=()))
    assert _kinds(widget._file_items["f0"]) == ["channel"] * 3
    assert _group(widget, "f0") is None


def test_file_without_single_points_has_no_group(qapp, qtbot):
    widget = _widget(qtbot, "f0", _native_file("curves", dots=()))
    assert _group(widget, "f0") is None


def test_folded_single_point_checks_round_trip(qapp, qtbot):
    widget = _widget(qtbot, "f0", _native_file("mixed"))
    widget.set_checked_channels([("f0", "torque"), ("f0", "dot1")])

    assert _checked(widget) == {("f0", "torque"), ("f0", "dot1")}
    # The fold itself never carries a checkbox state.
    assert _group(widget, "f0").data(0, Qt.CheckStateRole) is None


def test_first_channel_skips_the_folded_single_points(qapp, qtbot):
    widget = _widget(qtbot, "f0", _native_file("mixed"))
    widget.check_first_channel("f0")
    assert _checked(widget) == {("f0", "torque")}


def test_search_reaches_into_the_fold_and_restores_it(qapp, qtbot):
    widget = _widget(qtbot, "f0", _native_file("mixed"))
    group = _group(widget, "f0")

    widget.search.setText("dot1")
    widget._apply_filters()
    assert not group.isHidden()
    assert group.isExpanded()
    visible = [group.child(i).text(0) for i in range(3) if not group.child(i).isHidden()]
    assert visible == ["dot1"]

    widget.search.setText("")
    widget._apply_filters()
    qtbot.waitUntil(lambda: not group.isExpanded(), timeout=1000)
    assert all(not group.child(i).isHidden() for i in range(3))


def test_channel_order_keeps_the_fold_last(qapp, qtbot):
    widget = _widget(qtbot, "f0", _native_file("mixed"))
    widget.project_channel_order("f0", ["speed", "torque", "dot2", "dot0", "dot1"])
    root = widget._file_items["f0"]
    assert [root.child(i).text(0) for i in range(2)] == ["speed", "torque"]
    assert root.child(2).data(0, Qt.UserRole)[0] == SINGLE_POINT_GROUP_KIND


def test_refresh_keeps_the_fold_expansion(qapp, qtbot):
    fd = _native_file("mixed")
    widget = _widget(qtbot, "f0", fd)
    _group(widget, "f0").setExpanded(True)
    widget.refresh_file("f0", fd)
    assert _group(widget, "f0").isExpanded()
