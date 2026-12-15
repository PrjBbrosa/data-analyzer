"""Contrast of painted controls where a correct palette alone isn't enough."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("case", ["scrollbars", "progress", "batch"])
def test_graphite_scroll_and_progress_paint(case):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TRACELAB_THEME="graphite",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    result = subprocess.run([sys.executable, __file__, case], env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def _sample(image, x, y):
    scale = image.devicePixelRatio()
    return image.pixelColor(int((x + 0.5) * scale), int((y + 0.5) * scale)).getRgb()[:3]


def _scrollbars(host):
    from PyQt5.QtCore import QEvent, QPoint, Qt
    from PyQt5.QtGui import QHoverEvent
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication, QScrollArea, QWidget

    from tests.ui_kit.test_theme_contrast import _ratio

    area = QScrollArea(host)
    area.resize(300, 200)
    content = QWidget()
    content.resize(900, 600)
    area.setWidget(content)
    area.show()
    QApplication.processEvents()
    for bar in (area.verticalScrollBar(), area.horizontalScrollBar()):
        assert bar.isVisible() and bar.maximum() > 0
        # The slider begins at the minimum and is at least 28 px long.
        center = bar.rect().center()
        handle = (QPoint(center.x(), 12) if bar.orientation() == Qt.Vertical
                  else QPoint(12, center.y()))
        point = bar.mapTo(host, handle)
        track = bar.mapTo(host, center)
        resting = host.grab().toImage()
        panel = _sample(resting, track.x(), track.y())
        normal = _sample(resting, point.x(), point.y())
        assert _ratio(normal, panel) >= 3, (normal, panel)
        # Deliver logical coordinates directly even for offscreen DPR 2.
        bar.setAttribute(Qt.WA_UnderMouse, True)
        QApplication.sendEvent(bar, QHoverEvent(QEvent.HoverMove, handle, center))
        hovered = _sample(host.grab().toImage(), point.x(), point.y())
        assert hovered != normal and _ratio(hovered, panel) >= 3, (normal, hovered)
        QTest.mousePress(bar, Qt.LeftButton, pos=handle)
        assert bar.isSliderDown()
        bar.setSliderPosition(bar.maximum() // 2)
        dragged = _sample(host.grab().toImage(), track.x(), track.y())
        assert _ratio(dragged, panel) >= 3
        QTest.mouseRelease(bar, Qt.LeftButton, pos=center)


def _progress(host):
    from mf4_analyzer.ui_kit.theme_toggle import _ThemeVeil
    from tests.ui_kit.test_theme_contrast import _ratio

    veil = _ThemeVeil(host, "precision_light")
    card = veil.card_rect()
    x, y = int(card.center().x()), int(card.bottom()) - 23
    image = host.grab().toImage()
    panel = _sample(image, x, y - 8)
    track = _sample(image, x, y)
    assert _ratio(track, panel) >= 1.5, (track, panel)
    veil.set_progress(0.15)
    image = host.grab().toImage()
    fill = _sample(image, x - 110, y)
    assert _ratio(fill, track) >= 3 and _sample(image, x, y) == track
    veil.set_progress(1.0)
    assert _sample(host.grab().toImage(), x + 110, y) == fill


def _batch(host):
    from PyQt5.QtWidgets import QProgressBar, QWidget

    from tests.ui_kit.test_theme_contrast import _ratio

    footer = QWidget(host)
    footer.setObjectName("BatchCompactFooter")
    footer.resize(300, 50)
    bar = QProgressBar(footer)
    bar.setObjectName("BatchFooterProgress")
    bar.setTextVisible(False)
    bar.setGeometry(15, 20, 160, 7)
    bar.setValue(15)
    footer.show()
    image = host.grab().toImage()
    panel = _sample(image, 100, 14)
    track = _sample(image, 100, 23)
    fill = _sample(image, 25, 23)
    assert _ratio(track, panel) >= 1.5, (track, panel)
    assert _ratio(fill, track) >= 3, (fill, track)


if __name__ == "__main__":
    from PyQt5.QtCore import QEvent
    from PyQt5.QtWidgets import QApplication, QWidget

    from mf4_analyzer.ui_kit.stylesheet import load_stylesheet

    app = QApplication([])
    app.setStyle("Fusion")
    load_stylesheet(app)
    host = QWidget()
    host.resize(540, 360)
    host.show()
    app.processEvents()
    {"scrollbars": _scrollbars, "progress": _progress, "batch": _batch}[sys.argv[1]](host)
    host.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
