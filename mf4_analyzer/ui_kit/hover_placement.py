"""Shared placement for hover popups: never cover the trigger or the cursor.

A hover popup that lands on its trigger hides what the user points at, and
one that lands under the cursor steals the pointer: Leave → hide → Enter →
show, a flicker loop (lessons ``codex-hover-popup-horizontal-clamp-before-
flip``). The 2026-12-12 glass tooltip did exactly that on the status bar:
it anchored on a 1 px line *below* its widget, so flipping above put the
popup straight over the button and the cursor.

Rules, in order (pure geometry in :func:`plan_hover`):

1. The anchor is the whole trigger rectangle. A trigger taller than
   :data:`BUTTON_LIKE_MAX_H` (a card, a long editor) anchors on the cursor
   instead, so the popup shows next to where the user points.
2. Clamp X into the safe area first, then pick the preferred vertical side,
   then the other one (clamping both axes only at the end could cover the
   trigger).
3. Neither side fits: try left, then right of the ``avoid`` rectangle
   (default: the anchor).
4. Last resort: clamp; if that still contains the cursor point, sit next to
   the cursor instead.

Popups placed here must also let mouse input through
(:func:`make_input_transparent`): even a forced overlap must not take the
pointer from the trigger.

Plan: docs/analyzer/plans/2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md Task 4
"""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QWidget

from .dialog_geometry import SCREEN_MARGIN, GeometryPlan, IntRect, apply_plan, as_rect

POSITION_BELOW = "below"
POSITION_ABOVE = "above"
BUTTON_LIKE_MAX_H = 48
# The pointer glyph hangs down-right of its hotspot.
_CURSOR_BOX = (-2, -2, 18, 24)
_CURSOR_OFFSET = (14, 20)


def cursor_box(cursor) -> IntRect:
    """Rectangle the pointer glyph occupies around hotspot ``cursor``."""
    x, y = _xy(cursor)
    dx, dy, w, h = _CURSOR_BOX
    return IntRect(x + dx, y + dy, w, h)


def _xy(point) -> tuple[int, int]:
    if hasattr(point, "x") and callable(point.x):
        return int(point.x()), int(point.y())
    x, y = point
    return int(x), int(y)


def _contains_point(rect: IntRect, point) -> bool:
    x, y = _xy(point)
    return rect.left <= x <= rect.right and rect.top <= y <= rect.bottom


def _intersects(a: IntRect, b: IntRect) -> bool:
    return not (a.right < b.left or b.right < a.left or a.bottom < b.top or b.bottom < a.top)


def _clamp(frame: IntRect, safe: IntRect) -> IntRect:
    width = max(0, min(frame.width, safe.width))
    height = max(0, min(frame.height, safe.height))
    x = min(max(frame.x, safe.left), safe.right - width + 1)
    y = min(max(frame.y, safe.top), safe.bottom - height + 1)
    return IntRect(x, y, width, height)


def plan_hover(
    available,
    size,
    trigger,
    *,
    cursor=None,
    prefer: str = POSITION_BELOW,
    gap: int = 4,
    side_gap: int | None = None,
    avoid=None,
    margin: int = SCREEN_MARGIN,
) -> IntRect:
    """Frame rectangle (global coordinates) for a hover popup of ``size``.

    ``available`` is the work area, ``trigger`` the hovered widget's global
    rectangle, ``cursor`` the pointer hotspot. ``avoid`` is what must stay
    visible when neither vertical side fits (default: the anchor); the side
    tries go around it.
    """
    work = as_rect(available)
    safe = work.adjusted(margin, margin, -margin, -margin)
    width, height = (int(size[0]), int(size[1])) if not hasattr(size, "width") else (
        int(size.width() if callable(size.width) else size.width),
        int(size.height() if callable(size.height) else size.height),
    )
    trig = as_rect(trigger)
    anchor = trig
    if cursor is not None and trig.height > BUTTON_LIKE_MAX_H:
        anchor = cursor_box(cursor)
    keep_clear = as_rect(avoid) if avoid is not None else anchor
    if side_gap is None:
        side_gap = gap

    x = anchor.x + (anchor.width - width) // 2
    x = min(max(x, safe.left), max(safe.left, safe.right - width + 1))
    below = IntRect(x, anchor.bottom + 1 + gap, width, height)
    above = IntRect(x, anchor.top - gap - height, width, height)
    order = (above, below) if prefer == POSITION_ABOVE else (below, above)
    for candidate in order:
        if safe.contains_rect(candidate) and not _intersects(candidate, keep_clear):
            return candidate

    centre_y = anchor.y + anchor.height // 2 - height // 2
    for side_x in (keep_clear.left - side_gap - width, keep_clear.right + 1 + side_gap):
        side = _clamp(IntRect(side_x, centre_y, width, height), safe)
        if not _intersects(side, keep_clear):
            return side

    placed = _clamp(order[0], safe)
    if cursor is not None and _contains_point(placed, cursor):
        cx, cy = _xy(cursor)
        ox, oy = _CURSOR_OFFSET
        for x0, y0 in ((cx + ox, cy + oy), (cx - ox - width, cy - oy - height),
                       (cx + ox, cy - oy - height), (cx - ox - width, cy + oy)):
            nudged = _clamp(IntRect(x0, y0, width, height), safe)
            if not _contains_point(nudged, cursor):
                return nudged
    return placed


def place_hover_popup(popup: QWidget, frame: IntRect, *, margin: int = SCREEN_MARGIN) -> bool:
    """Apply a :func:`plan_hover` frame to a frameless popup window."""
    plan = GeometryPlan(
        client=frame, frame=frame, compact=False, needs_scroll=False,
        margin_used=margin,
    )
    return apply_plan(popup, plan)


def make_input_transparent(popup: QWidget) -> None:
    """A display-only hover popup must never take the pointer from its trigger."""
    popup.setWindowFlags(popup.windowFlags() | Qt.WindowTransparentForInput)
    popup.setAttribute(Qt.WA_TransparentForMouseEvents, True)
