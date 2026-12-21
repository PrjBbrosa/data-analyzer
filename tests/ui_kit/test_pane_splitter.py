"""A thin divider's extended hit area must not change drag distance."""

import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui_kit.pane_splitter import PaneSplitter


@pytest.mark.parametrize("orientation", [Qt.Vertical, Qt.Horizontal])
@pytest.mark.parametrize("width", [3, 5])
def test_divider_tracks_pointer_and_returns_to_origin(qapp, qtbot, orientation, width):
    splitter = PaneSplitter(orientation)
    qtbot.addWidget(splitter)
    splitter.setHandleWidth(width)
    splitter.addWidget(QWidget())
    splitter.addWidget(QWidget())
    splitter.resize(640, 640)
    splitter.setSizes([250, 390])
    splitter.show()
    qapp.processEvents()
    handle = splitter.handle(1)
    original = splitter.sizes()
    unit = QPoint(0, 1) if orientation == Qt.Vertical else QPoint(1, 0)

    def send(kind, point, button, buttons):
        local = QPointF(handle.mapFromGlobal(point))
        qapp.sendEvent(handle, QMouseEvent(
            kind, local, QPointF(point), button, buttons, Qt.NoModifier,
        ))

    for offset in (0, 1, -1):
        start = handle.mapToGlobal(handle.rect().center() + unit * offset)
        send(QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton)
        send(QEvent.MouseMove, start + unit * 26, Qt.NoButton, Qt.LeftButton)
        moved = splitter.sizes()[0] - original[0]
        send(QEvent.MouseMove, start, Qt.NoButton, Qt.LeftButton)
        send(QEvent.MouseButtonRelease, start, Qt.LeftButton, Qt.NoButton)
        assert splitter.sizes() == original
        assert moved == 26
