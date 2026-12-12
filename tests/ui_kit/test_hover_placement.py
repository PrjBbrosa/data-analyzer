"""Hover popups never cover their trigger or the cursor — pure geometry.

The status-bar cases are the 2026-12-12 Cocoa measurements (work area
0,34 1470×922, maximized window): the old glass tooltip anchored on a 1 px
line under the button, flipped above, and covered button and cursor.
Plan: docs/analyzer/plans/
2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md Task 4.
"""
from __future__ import annotations

import pytest

from mf4_analyzer.ui_kit.dialog_geometry import SCREEN_MARGIN, IntRect
from mf4_analyzer.ui_kit.hover_placement import (
    BUTTON_LIKE_MAX_H,
    cursor_box,
    plan_hover,
)

COCOA_WORK = IntRect(0, 34, 1470, 922)


def _safe(available: IntRect) -> IntRect:
    return available.adjusted(SCREEN_MARGIN, SCREEN_MARGIN, -SCREEN_MARGIN, -SCREEN_MARGIN)


def _contains(rect: IntRect, point) -> bool:
    x, y = point
    return rect.left <= x <= rect.right and rect.top <= y <= rect.bottom


def _intersects(a: IntRect, b: IntRect) -> bool:
    return not (a.right < b.left or b.right < a.left or a.bottom < b.top or b.bottom < a.top)


def _centre(rect: IntRect):
    return rect.x + rect.width // 2, rect.y + rect.height // 2


SCENARIOS = {
    # name: (available, popup size, trigger)
    "status_bar_help": (COCOA_WORK, (72, 29), IntRect(1378, 932, 28, 22)),
    "status_bar_version": (COCOA_WORK, (136, 46), IntRect(1412, 932, 57, 22)),
    "top_edge_toolbar": (COCOA_WORK, (180, 40), IntRect(300, 36, 32, 30)),
    "left_edge": (COCOA_WORK, (300, 60), IntRect(2, 400, 30, 24)),
    "right_edge": (COCOA_WORK, (300, 60), IntRect(1440, 400, 28, 24)),
    "bottom_left_corner": (COCOA_WORK, (260, 80), IntRect(4, 930, 40, 22)),
    "negative_origin_screen": (IntRect(-1920, 0, 1920, 1080), (200, 40),
                               IntRect(-30, 1050, 28, 22)),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_popup_stays_in_work_area_and_clears_trigger_and_cursor(name):
    available, size, trigger = SCENARIOS[name]
    cursor = _centre(trigger)
    frame = plan_hover(available, size, trigger, cursor=cursor)
    assert _safe(available).contains_rect(frame), frame
    assert not _contains(frame, cursor), frame
    assert not _intersects(frame, trigger), frame


def test_status_bar_tooltip_goes_above_the_button_not_onto_it():
    available, size, trigger = SCENARIOS["status_bar_version"]
    frame = plan_hover(available, size, trigger, cursor=_centre(trigger))
    assert frame.bottom < trigger.top


def test_preferred_side_wins_when_it_fits():
    trigger = IntRect(600, 400, 40, 24)
    below = plan_hover(COCOA_WORK, (120, 30), trigger)
    above = plan_hover(COCOA_WORK, (120, 30), trigger, prefer="above")
    assert below.top > trigger.bottom
    assert above.bottom < trigger.top


def test_tall_trigger_anchors_on_the_cursor():
    card = IntRect(200, 200, 600, 400)
    assert card.height > BUTTON_LIKE_MAX_H
    cursor = (500, 300)
    frame = plan_hover(COCOA_WORK, (120, 30), card, cursor=cursor)
    assert not _contains(frame, cursor)
    assert not _intersects(frame, cursor_box(cursor))
    # Next to the pointer, not at the card's far bottom edge.
    assert abs(frame.top - cursor[1]) < 60


def test_neither_side_fits_goes_beside_the_avoided_row():
    available = IntRect(0, 0, 1366, 600)
    row = IntRect(500, 280, 300, 40)
    trigger = IntRect(560, 288, 40, 24)
    frame = plan_hover(available, (380, 560), trigger, prefer="above", gap=10,
                       side_gap=10, avoid=row)
    assert _safe(available).contains_rect(frame)
    assert not _intersects(frame, row)


def test_tiny_work_area_still_keeps_the_cursor_uncovered():
    """No side fits cleanly, yet a spot that spares the pointer exists. (A
    popup as large as the work area cannot spare it; input transparency is
    the guard there — see test_glass_tooltip.)"""
    available = IntRect(0, 0, 200, 120)
    trigger = IntRect(40, 44, 120, 30)
    cursor = _centre(trigger)
    frame = plan_hover(available, (150, 40), trigger, cursor=cursor)
    assert _safe(available).contains_rect(frame)
    assert not _contains(frame, cursor)


def test_old_one_pixel_anchor_reproduces_the_bug():
    """Sensitivity: the pre-fix glass tooltip path (a 1 px line under the
    widget through plan_geometry "below") covers button and cursor on the
    measured status bar — the case plan_hover fixes."""
    from mf4_analyzer.ui_kit.dialog_geometry import FrameInsets, plan_geometry

    available, size, trigger = SCENARIOS["status_bar_version"]
    point_x = trigger.x + trigger.width // 2
    line = IntRect(point_x - size[0] // 2, trigger.bottom + 1 + 5, size[0], 1)
    old = plan_geometry(available, size, frame=FrameInsets(), margin=SCREEN_MARGIN,
                        anchor=line, position="below", gap=0).frame
    assert _intersects(old, trigger)
    assert _contains(old, _centre(trigger))
