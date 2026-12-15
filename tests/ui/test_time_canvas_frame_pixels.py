"""Check actual time-domain strokes, including the ViewBox's own paint pass."""

import numpy as np
import pytest
from PyQt5.QtGui import QColor, QImage

from mf4_analyzer.ui._axis_handle import pg_axis_neutral_color
from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG


def _axis_pixels(viewport):
    # A half-logical-pixel offset separates two strokes only on a 2x target.
    image = QImage(viewport.size() * 2, QImage.Format_RGBA8888)
    image.setDevicePixelRatio(2)
    viewport.render(image)
    data = image.constBits().asstring(image.sizeInBytes())
    rgba = np.frombuffer(data, np.uint8).reshape(image.height(), image.width(), 4)
    return np.all(rgba == QColor(pg_axis_neutral_color()).getRgb(), axis=2)


def _strokes(mask, position, start, end):
    # Scan near the edge, excluding corners. Require sustained ink so isolated
    # tick marks, text and intersecting lines cannot count as a second stroke.
    center = round(2 * position)
    strip = mask[round(2 * start) + 8:round(2 * end) - 8, center - 4:center + 5]
    return (np.flatnonzero(strip.mean(axis=0) > 0.7) + center - 4).tolist()


@pytest.mark.parametrize("mode,count", [("subplot", 1), ("subplot", 3), ("overlay", 4)])
def test_single_pixel_time_frame_and_outer_axes(qapp, qtbot, mode, count):
    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(960, 600)
    canvas.show()
    t = np.linspace(0, 10, 1001)
    rows = [(f"Ch{i}", True, t, np.sin(t + i), "#1769e0", "V", "fid")
            for i in range(count)]
    canvas.plot_channels(rows, mode=mode)
    qapp.processEvents()

    view = canvas._glw
    mask = _axis_pixels(view.viewport())
    transform = view.viewportTransform()
    assert len(canvas.axes_list) == count
    strokes = {}
    for i, handle in enumerate(canvas.axes_list):
        vb = handle.plot_item.vb
        frame = transform.mapRect(vb.mapRectToScene(vb.rect()))
        x1, x2 = frame.left(), frame.right()
        y1, y2 = frame.top(), frame.bottom()
        if mode == "overlay" and i > 0:
            # The first right axis shares the frame. Further axes stand alone.
            if i > 1:
                axis = handle.y_axis_item()
                x = transform.mapRect(axis.mapRectToScene(axis.rect())).left()
                strokes[i, "outer"] = _strokes(mask, x, y1, y2)
            continue
        strokes[i, "left"] = _strokes(mask, x1, y1, y2)
        strokes[i, "right"] = _strokes(mask, x2, y1, y2)
        strokes[i, "top"] = _strokes(mask.T, y1, x1, x2)
        strokes[i, "bottom"] = _strokes(mask.T, y2, x1, x2)

    assert all(len(pixels) == 1 for pixels in strokes.values()), strokes
