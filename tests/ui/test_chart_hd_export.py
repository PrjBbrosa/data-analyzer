"""Real chart export must paint at output density, including overlays."""
import numpy as np
import pytest
from PyQt5.QtCore import Qt, QPoint
from PyQt5.QtGui import QColor, QContextMenuEvent, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QMenu, QWidget

from mf4_analyzer.ui.chart_stack import ChartStack


class _Hairlines(QWidget):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.white)
        painter.setPen(QPen(Qt.black, 0))
        for x in (2, self.width() - 3):
            painter.drawLine(x, 1, x, self.height() - 2)
        painter.end()


@pytest.mark.parametrize("mode", ["time", "fft", "fft_time", "order", "frf"])
def test_all_chart_types_repaint_at_output_resolution(qtbot, mode):
    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(900, 620)
    stack.show()
    stack.set_mode(mode)
    qtbot.waitExposed(stack)
    canvas = stack.canvas_time if mode == "time" else stack.page_for_mode[mode].pane_canvas(0)
    widget = canvas._glw if mode in ("fft", "frf") else canvas
    mark = _Hairlines(widget)
    mark.setGeometry(widget.width() - 65, widget.height() - 45, 56, 36)
    mark.show()
    mark.raise_()
    captured = []
    stack.image_captured.connect(captured.append)
    card = stack._time_card if mode == "time" else stack.page_for_mode[mode]._cards[0]
    card._copy_btn.click()
    pix = captured[-1]
    assert pix.devicePixelRatioF() == 1
    factor = pix.width() / widget.width()
    assert factor == pytest.approx(2 * widget.devicePixelRatioF(), abs=0.01)
    image = pix.toImage()
    y = round((mark.y() + 18) * factor)
    colors = [image.pixelColor(x, y).red() for x in range(
        round(mark.x() * factor), round((mark.x() + 56) * factor))]
    assert colors.count(0) == 2 and colors.count(255) == len(colors) - 2, colors


def test_time_copy_menu_zoom_is_one_shot_and_save_matches_default(qtbot, monkeypatch, tmp_path):
    stack = ChartStack()
    qtbot.addWidget(stack)
    stack.resize(840, 500)
    stack.show()
    qtbot.waitExposed(stack)
    x = np.linspace(0, 1, 2000)
    canvas = stack.canvas_time
    canvas.plot_channels([("speed", True, x, np.sin(x * 25), "#1769e0", "rpm", "f")])
    button = stack._time_card._copy_btn
    captured = []
    stack.image_captured.connect(captured.append)
    QApplication.sendEvent(button, QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(3, 3)))
    menu = button.findChild(QMenu)
    assert menu and menu.isVisible()
    assert [a.data() for a in menu.actions()] == [0, 1, 2, 4]
    menu.actions()[-1].trigger()
    menu.close()
    assert captured[-1].width() == canvas.width() * 4
    button.click()
    default = captured[-1]
    assert default.width() >= 2 * canvas.width()
    path = tmp_path / "chart.png"
    monkeypatch.setattr("PyQt5.QtWidgets.QFileDialog.getSaveFileName",
                        lambda *args: (str(path), "PNG (*.png)"))
    stack._time_card.toolbar.save_figure()
    assert QImage(str(path)).convertToFormat(QImage.Format_RGB32) == default.toImage().convertToFormat(QImage.Format_RGB32)


def test_dense_export_repaints_curve_without_reusing_screen_bitmap(qapp, qtbot):
    from tests.ui.test_pg_dense_raster import _ink_admitted_canvas

    canvas, ck = _ink_admitted_canvas(qapp)
    qtbot.addWidget(canvas)
    entry = canvas._dense_raster.entry_for(ck)
    assert entry is not None
    original = entry.item.pixmap()
    poison = QPixmap(original.size())
    poison.setDevicePixelRatio(original.devicePixelRatioF())
    poison.fill(QColor("#ff00aa"))
    entry.item.setPixmap(poison)
    result = canvas.grab_pixmap(scale=2)
    assert entry.item.pixmap().cacheKey() == poison.cacheKey()
    assert entry.item.opacity() == 1 and entry.item.isVisible()
    image = result.toImage().convertToFormat(QImage.Format_RGBA8888)
    raw = image.constBits().asstring(image.sizeInBytes())
    pixels = np.frombuffer(raw, np.uint8).reshape(image.height(), image.width(), 4)
    middle = pixels[image.height() // 2]
    assert not np.any(np.all(middle[:, :3] == [255, 0, 170], axis=1))
    assert np.count_nonzero(middle[:, 2] > middle[:, 0]) > 100


def test_warm_curve_cache_cannot_change_export_pixels(qapp, qtbot):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(650, 380)
    canvas.show()
    qtbot.waitExposed(canvas)
    x = np.linspace(0, 1, 3000)
    canvas.plot_channels([("speed", True, x, np.sin(x * 17), "#1769e0", "rpm", "f")],
                         mode="subplot")
    qapp.processEvents()
    canvas._flush_pending_export_refresh()
    curve = canvas._channel_lines["speed"][1].plot_data_item.curve
    curve.setCacheMode(curve.DeviceCoordinateCache)
    curve.opts["antialias"] = True
    canvas.grab_pixmap(scale=1)
    original_pen = QPen(curve.opts["pen"])
    warm = canvas.grab_pixmap(scale=2)
    assert curve.cacheMode() == curve.DeviceCoordinateCache
    assert curve.opts["pen"] == original_pen
    curve.setCacheMode(curve.NoCache)
    uncached = canvas.grab_pixmap(scale=2)
    assert warm.toImage() == uncached.toImage()


def test_output_budget_applies_to_combined_panes_before_rendering(qtbot):
    from mf4_analyzer.ui.export_render import combined_scale, export_density

    left, right = QWidget(), QWidget()
    for pane in (left, right):
        qtbot.addWidget(pane)
        pane.resize(1600, 1600)
    density = combined_scale([left, right], 4) * left.devicePixelRatioF()
    assert (2 * round(1600 * density) + 8) * round(1600 * density) <= 32_000_000
    assert export_density(3000, 600, 4) * 3000 == pytest.approx(8192)
