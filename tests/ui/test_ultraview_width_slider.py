"""Continuous width preview must never publish a Board edit before release."""
from __future__ import annotations

import pytest
from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QSignalSpy, QTest
from PyQt5.QtWidgets import QApplication, QLabel, QSlider, QStyle, QStyleOptionSlider

from mf4_analyzer.ui.chart_stack.ultraview.author_chrome import FormatChoiceFlyout
from mf4_analyzer.ui.chart_stack.ultraview.author_layer import (
    AuthorLayerModel,
    AuthorPaintLayer,
)
from mf4_analyzer.ui.ultraview_state import (
    BoardBox,
    BoardPoint,
    ConnectorEndpoint,
    ConnectorObject,
    ShapeObject,
    StrokeObject,
    board_to_payload,
)
from tests.ui.test_ultraview_author_draw_slice import _DrawHarness, _DrawSink
from tests.ui.test_ultraview_author_layer import _metrics


_CASES = (
    (ShapeObject("one", "shape", box=BoardBox(1, 1, 5, 4), stroke_width=7), "stroke_width", 32),
    (
        ConnectorObject(
            "one", "connector", start=ConnectorEndpoint(BoardPoint(1, 1)),
            end=ConnectorEndpoint(BoardPoint(6, 5)), stroke_width=7,
        ),
        "stroke_width",
        32,
    ),
    (
        StrokeObject("one", "stroke", points=(BoardPoint(1, 1), BoardPoint(6, 5)), width_px_100=7),
        "width_px_100",
        64,
    ),
)


def _slider(picker):
    slider = picker.findChild(QSlider, "ultraViewFormatWidthSlider")
    assert slider is not None and slider.isVisible()
    return slider


def _drag_width(slider):
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    rect = slider.style().subControlRect(
        QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider
    )
    QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, rect.center())
    assert slider.isSliderDown()
    for step in (0.5, 0.6, 0.82):
        pos = QPoint(int(slider.width() * step), rect.center().y())
        QApplication.sendEvent(
            slider,
            QMouseEvent(
                QEvent.MouseMove, pos, slider.mapToGlobal(pos),
                Qt.NoButton, Qt.LeftButton, Qt.NoModifier,
            ),
        )
    assert slider.sliderPosition() > 10
    return pos


@pytest.mark.parametrize(("item", "field", "maximum"), _CASES)
def test_width_paints_preview_without_mutating_model(qtbot, item, field, maximum):
    layer = AuthorPaintLayer()
    qtbot.addWidget(layer)
    layer.resize(640, 420)
    layer.set_model(AuthorLayerModel(objects=(item,), metrics=_metrics()))
    before = layer.grab().toImage()
    layer.set_width_preview(("one",), maximum)
    assert layer.grab().toImage() != before
    assert getattr(layer.model().objects[0], field) == 7
    layer.set_width_preview((), None)
    assert layer.grab().toImage() == before


@pytest.mark.parametrize(("item", "field", "maximum"), _CASES)
def test_drag_width_commits_exactly_once_and_undo_restores_original(qtbot, item, field, maximum):
    harness = _DrawHarness(qtbot)
    page = harness.page
    sink = _DrawSink(page, harness.board)
    harness.board.author_objects = [item]
    page.set_board(harness.board)
    page.interaction().select_only_author(item.object_id)
    page._free_grid.sync_selection_projection()
    page._refresh_author_toolbar()
    QApplication.processEvents()
    before = board_to_payload(harness.board)
    button = page.selection_toolbar().button("width")
    assert button is not None
    button.click()
    QApplication.processEvents()
    picker = page.format_picker()
    slider = _slider(picker)
    assert (slider.minimum(), slider.maximum(), slider.value()) == (1, maximum, 7)
    assert picker.findChild(QLabel, "ultraViewFormatWidthValue").text() == "7 px"
    layer = page._free_grid.author_paint_layer()
    pos = _drag_width(slider)
    assert layer.model().geometry_overrides
    assert not sink.dirty and not sink.undo
    assert board_to_payload(harness.board) == before
    QTest.keyClick(slider, Qt.Key_Escape)
    QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, pos)
    assert slider.value() == 7
    assert not layer.model().geometry_overrides
    assert not sink.dirty and not sink.undo
    assert board_to_payload(harness.board) == before

    pos = _drag_width(slider)
    expected = slider.sliderPosition()
    QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, pos)
    QApplication.processEvents()
    assert getattr(harness.board.author_objects[0], field) == expected
    assert len(sink.undo) == 1 and sink.dirty
    assert not layer.model().geometry_overrides
    page.free_grid_undo_requested.emit()
    assert board_to_payload(harness.board) == before


def test_mixed_or_dismissed_width_does_not_emit_a_choice(qtbot):
    picker = FormatChoiceFlyout()
    qtbot.addWidget(picker)
    changes = QSignalSpy(picker.choice_selected)
    previews = QSignalSpy(picker.width_preview)
    picker.present_width(None, 32)
    picker.resize(picker.content_size())
    picker.show()
    slider = _slider(picker)
    assert picker.findChild(QLabel, "ultraViewFormatWidthValue").text() == "混合"
    assert not changes and not previews
    pos = _drag_width(slider)
    assert previews
    QTest.keyClick(slider, Qt.Key_Escape)
    QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, pos)
    assert picker.findChild(QLabel, "ultraViewFormatWidthValue").text() == "混合"
    assert previews[-1] == [None]
    _drag_width(slider)
    picker.hide()
    assert previews[-1] == [None]
    assert not changes


def test_changing_selection_during_width_drag_cannot_modify_either_shape(qtbot):
    harness = _DrawHarness(qtbot)
    page = harness.page
    sink = _DrawSink(page, harness.board)
    harness.board.author_objects = [
        ShapeObject("one", "shape", box=BoardBox(1, 1, 4, 3), stroke_width=7),
        ShapeObject("two", "shape", box=BoardBox(7, 1, 4, 3), stroke_width=9),
    ]
    page.set_board(harness.board)
    page.interaction().select_only_author("one")
    page._free_grid.sync_selection_projection()
    page._refresh_author_toolbar()
    QApplication.processEvents()
    before = board_to_payload(harness.board)
    page.selection_toolbar().button("width").click()
    QApplication.processEvents()
    slider = _slider(page.format_picker())
    pos = _drag_width(slider)
    page.interaction().select_only_author("two")
    page._free_grid.sync_selection_projection()
    page._refresh_author_toolbar()
    QApplication.processEvents()
    QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, pos)
    assert not page._free_grid.author_paint_layer().model().geometry_overrides
    assert not sink.dirty and not sink.undo
    assert board_to_payload(harness.board) == before
