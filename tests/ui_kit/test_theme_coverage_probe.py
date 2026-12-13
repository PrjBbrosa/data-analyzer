"""Known-good and injected visual faults for the T7 screenshot diagnostics."""
from __future__ import annotations

import numpy as np
import pytest
from PyQt5.QtCore import QRect
from PyQt5.QtGui import QColor, QImage, QPainter

from scripts.probe_theme_coverage import find_components, inspect_role
from scripts.probe_ui_chrome import _stepper_ink_pixels, _text_ink_right


@pytest.mark.parametrize("dpr", [1, 2])
def test_bright_and_middle_luminance_fills_are_located_by_widget(dpr):
    rgba = np.empty((70 * dpr, 100 * dpr, 4), dtype=np.uint8)
    rgba[:] = (45, 46, 49, 255)
    rgba[10*dpr:30*dpr, 8*dpr:38*dpr, :3] = 255
    rgba[40*dpr:60*dpr, 53*dpr:83*dpr, :3] = 146
    # White lettering is allowed only inside the primary button's bounds.
    rgba[12*dpr:21*dpr, 58*dpr:62*dpr, :3] = 255
    data = {"dpr": dpr, "widgets": [
        {"name": "oldPanel", "class": "QFrame", "rect": [0, 0, 50*dpr, 40*dpr]},
        {"name": "midPanel", "class": "QFrame", "rect": [50*dpr, 35*dpr, 50*dpr, 35*dpr]},
        {"name": "calculate", "class": "QPushButton", "role": "primary",
         "rect": [52*dpr, 8*dpr, 28*dpr, 20*dpr]},
    ]}
    found = find_components(rgba, data)
    indexed = {(entry["widget"]["name"], entry["kind"]): entry for entry in found}
    assert indexed["oldPanel", "bright"]["area_px"] == 600 * dpr**2
    assert not indexed["oldPanel", "bright"]["allowed"]
    assert indexed["midPanel", "light-surface"]["rect"] == [53*dpr, 40*dpr, 30*dpr, 20*dpr]
    assert not indexed["midPanel", "light-surface"]["allowed"]
    assert indexed["calculate", "bright"]["allowed"]


def test_allowed_curve_overlap_keeps_an_unrelated_white_fill_visible():
    pixels = np.full((80, 90, 4), (32, 33, 36, 255), dtype=np.uint8)
    pixels[12:36, 10:28, :3] = (219, 227, 179)
    pixels[46:70, 48:78, :3] = 255
    shot = {"dpr": 1, "content": [{
        "rect": [7, 7, 80, 70],
        "background_rgb": [32, 33, 36],
        "rgb": [[255, 212, 170], [186, 239, 186]],
        "reason": "curves",
    }]}
    components = find_components(pixels, shot)
    assert next(item for item in components if item["rect"][0] == 10)["allowed"] == "curves"
    assert all(not item["allowed"] for item in components if item["rect"][0] == 48)


@pytest.mark.parametrize("bg,ink", [(245, 37), (46, 227)], ids=["light", "graphite"])
def test_rendered_role_detects_wrong_fill_low_contrast_and_invisible_icon(bg, ink):
    pixels = np.full((18, 60, 4), (bg, bg, bg, 255), dtype=np.uint8)
    expected = (bg, bg, bg)
    assert inspect_role(pixels, expected, expect_icon=True)["issues"] == ["missing or low-contrast icon"]
    pixels[5:10, 14:30, :3] = bg - 8
    assert inspect_role(pixels, expected, foreground_minimum=4.5)["issues"] == ["low-contrast text"]
    pixels[5:10, 14:30, :3] = ink
    assert inspect_role(pixels, expected, foreground_minimum=4.5)["issues"] == []
    assert inspect_role(pixels, expected, expect_icon=True)["issues"] == []
    assert inspect_role(pixels, (ink, ink, ink))["issues"] == ["unexpected fill or emphasis"]


@pytest.mark.parametrize("bg,ink", [("#f5f7fb", "#475569"), ("#292a2d", "#a3a19b")])
def test_label_and_each_stepper_are_detected_against_their_local_fill(bg, ink):
    blank = QImage(64, 30, QImage.Format_ARGB32)
    blank.fill(QColor(bg))
    painted = blank.copy()
    painter = QPainter(painted)
    painter.fillRect(QRect(9, 9, 17, 7), QColor(ink))
    painter.fillRect(QRect(53, 6, 4, 3), QColor(ink))
    painter.end()

    assert _text_ink_right(blank, blank) == -1
    assert _text_ink_right(painted.copy(0, 0, 40, 30), blank.copy(0, 0, 40, 30)) == 25
    up, down = QRect(47, 0, 17, 15), QRect(47, 15, 17, 15)
    assert _stepper_ink_pixels(painted, up) == 12
    assert _stepper_ink_pixels(painted, down) == 0
    assert _stepper_ink_pixels(blank, up) == 0
