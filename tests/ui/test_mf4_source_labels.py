"""MF4 source labels are a view of file-local metadata, never channel keys."""
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import Qt

from mf4_analyzer.ui.widgets import MultiFileChannelWidget


PATHS = ["CXEX_D6_BasicPlatform_Aside_V2_3", "CXEX_D6_BasicPlatform_Bside_V2_3"]
RAW = "Rte_TLC_mLimMotorTorque_xds16"


def _file(channels, paths=PATHS, *, enabled=True, extra=()):
    names = [*channels, *extra]
    return SimpleNamespace(
        filename="probe.mf4", data=range(10),
        get_signal_channels=lambda: names,
        get_color_palette=lambda: ["#ffffff", "#123456"],
        channel_units={ch: "Nm" for ch in names},
        channel_metadata={ch: {"physical_occurrence": (i, 1)}
                          for i, ch in enumerate(channels)},
        source_metadata={"mf4_source_labels": {
            "paths": paths, "enabled": enabled, "channels": channels,
        }},
    )


@pytest.fixture
def tree(qtbot):
    widget = MultiFileChannelWidget()
    qtbot.addWidget(widget)
    return widget


def _add(tree, fd, fid="f"):
    tree.add_file(fid, fd)
    tree.set_attached_file_ids(list(tree._file_items))
    return [tree._channel_item_for(fid, ch) for ch in fd.get_signal_channels()]


def _visible(tree, query):
    tree.search.setText(query)
    return [item.data(0, Qt.UserRole)[1:] for item in tree._iter_channel_items()
            if not item.isHidden()]


def test_long_sources_survive_elision_and_keep_keys(tree):
    a, b = [f"{path}.{RAW}" for path in PATHS]
    fd = _file({a: [RAW, 1], b: [RAW, 2]})
    left, right = _add(tree, fd)
    metrics = tree.tree.fontMetrics()
    for i, row in enumerate((left, right), 1):
        assert metrics.elidedText(row.text(0), Qt.ElideMiddle, 200).startswith(f"[{i}] ")
        assert row.text(0) == f"[{i}] {RAW}"
    right.setCheckState(0, Qt.Checked)
    assert [(fid, ch) for fid, ch, _ in tree.get_checked_channels()] == [("f", b)]
    tree.btn_selected_only.click()
    assert _visible(tree, RAW) == [("f", b)]
    tree.btn_selected_only.click()
    assert _visible(tree, a) == [("f", a)]
    tree.search.clear()
    tree.set_hidden_channels([("f", b)])
    tree.refresh_file("f", fd, [b, a])
    assert tree.get_hidden_channels() == [("f", b)]
    assert tree._channel_item_for("f", b).text(0) == f"[2] {RAW}"
    assert tree._channel_item_for("f", b).checkState(0) == Qt.Checked


def test_native_tip_and_legacy_search(tree):
    name = RAW + " [77:1]"
    row, _ = _add(tree, _file({name: [RAW, 1], "x": ["x", 2]}))
    assert PATHS[0] in row.toolTip(0)
    assert RAW + " [Nm]" in row.toolTip(0)
    assert name in row.toolTip(0)
    assert _visible(tree, "[77:1]") == [("f", name)]


def test_search_source_includes_unique_and_stays_file_local(tree):
    _add(tree, _file({"unique": ["unique", 2], "z": ["z", 1]}))
    _add(tree, _file({"unique": ["unique", 2], "z": ["z", 1]}, PATHS[::-1]), "g")
    assert _visible(tree, "bSIDE") == [("f", "unique"), ("g", "z")]
    assert _visible(tree, "[2]") == [("f", "unique"), ("g", "unique")]


def test_duplicates_collision_unknown_and_derived(tree):
    channels = {"x": ["T", 1], "y": ["T", 1], "z": ["T [0:1]", 1],
                "missing": ["missing", 0], "v": ["a.b[1]", 10]}
    rows = _add(tree, _file(channels, [f"模块.{i}" for i in range(10)], extra=["derived"]))
    texts = [r.text(0) for r in rows]
    assert len(set(texts)) == len(rows)
    assert texts[0] == "[1] T [0:1]"
    assert texts[2] == "[1] T [0:1] [2:1]"
    assert texts[1] == "[1] T [1:1]"
    assert texts[3:] == ["missing", "[10] a.b[1]", "derived"]
    assert "未记录" in rows[3].toolTip(0)
    assert _visible(tree, "模块.9") == [("f", "v")]
    assert ("f", "v") in _visible(tree, "[1]")  # array index
    assert _visible(tree, "[10]") == [("f", "v")]


def test_single_source_and_safe_tooltip(tree):
    fd = _file({"x": ["x", 1]}, ["<b>ECU&1</b>\n模块"], enabled=False)
    row, = _add(tree, fd)
    assert row.text(0) == "x"
    assert "&lt;b&gt;ECU&amp;1" in row.toolTip(0)
    assert _visible(tree, "<b>ECU&1") == [("f", "x")]
    assert _visible(tree, "[1]") == []


def test_derived_reusing_removed_name_does_not_inherit_source(tree):
    fd = _file({"x": ["x", 1], "y": ["y", 2]})
    fd.channel_edits = SimpleNamespace(
        active_derive=lambda name: SimpleNamespace(summary=lambda: "d/dt(y)") if name == "x" else None,
    )
    x, y = _add(tree, fd)
    assert x.text(0) == "x"
    assert x.toolTip(0) == "x [Nm]\nd/dt(y)"
    assert y.text(0) == "[2] y"
    assert _visible(tree, "Aside") == []


def test_long_path_wraps_without_truncation_or_search_breaks(tree):
    path = "ECU" + "0123456789" * 25
    row, = _add(tree, _file({"x": ["x", 1]}, [path], enabled=False))
    assert path in row.toolTip(0).replace("\n", "")
    assert len(row.toolTip(0).splitlines()) > 2
    assert _visible(tree, path) == [("f", "x")]


def test_drag_uses_public_key(tree, monkeypatch):
    from PyQt5.QtGui import QDrag

    name = RAW + " [77:1]"
    row, _ = _add(tree, _file({name: [RAW, 1], "x": ["x", 2]}))
    payloads = []

    def capture(drag, *_):
        payloads.append(tree._channel_drag_payload(drag.mimeData()))
        return Qt.IgnoreAction

    monkeypatch.setattr(QDrag, "exec_", capture)
    tree._start_channel_drag(*row.data(0, Qt.UserRole)[1:])
    assert payloads == [("f", name)]


@pytest.mark.parametrize("number", [1, 10])
def test_delegate_preserves_source_in_narrow_text_area(tree, number):
    from PyQt5.QtCore import QRect
    from PyQt5.QtGui import QPainter, QPixmap
    from PyQt5.QtWidgets import QStyleOptionViewItem

    class Capture(QPainter):
        def drawText(self, rect, flags, text):
            drawn.append(text)
            return super().drawText(rect, flags, text)

    row, _ = _add(tree, _file({"x": [RAW, number], "y": ["y", 2]},
                               [str(i) for i in range(10)]))
    delegate = tree.tree.itemDelegate()
    option = QStyleOptionViewItem()
    option.initFrom(tree.tree)
    option.rect = QRect(0, 0, 150, 28)
    area = delegate.channel_geometry(option.rect)[2]
    option.rect.setWidth(150 - area.width() + 42)
    drawn = []
    pixmap = QPixmap(150, 28)
    painter = Capture(pixmap)
    try:
        delegate.paint(painter, option, tree.tree.indexFromItem(row))
    finally:
        painter.end()
    assert drawn[0].startswith(f"[{number}]")
