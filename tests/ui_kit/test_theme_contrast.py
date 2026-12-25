"""Contrast of the actual foreground/background combinations used by Qt."""
from __future__ import annotations

import colorsys
import re

import pytest

from mf4_analyzer.ui_kit.control_style import parse_qss_rgba
from mf4_analyzer.ui_kit.qss_source import read_qss_template
from mf4_analyzer.ui_kit.themes import active, graphite


def _rgb(color):
    return tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))


def _mix(ink, background, alpha):
    return tuple(round(a * alpha + b * (1 - alpha)) for a, b in zip(ink, background))


def _ratio(ink, background):
    def luminance(color):
        linear = [(c / 255) / 12.92 if c <= 10 else ((c / 255 + 0.055) / 1.055) ** 2.4
                  for c in color]
        return sum(c * w for c, w in zip(linear, (0.2126, 0.7152, 0.0722)))

    low, high = sorted(map(luminance, (ink, background)))
    return (high + 0.05) / (low + 0.05)


# QSS menu item fill composes over the popup fill, which in turn composes
# over the desktop/workspace. Palette menu text is painted on that result.
_ROLE_PAIRS = (
    ("panel text", "SURFACE_BODY_TEXT", "SURFACE_PANEL_BG", 7.0),
    ("panel caption", "SURFACE_CAPTION_TEXT", "SURFACE_PANEL_BG", 4.5),
    ("panel disabled", "SURFACE_DISABLED_TEXT", "SURFACE_PANEL_BG", 3.0),
    ("menu text", "CONTROL_TEXT", "MENU_PANEL_TINT", 7.0),
    ("selected menu text", "SURFACE_BODY_TEXT", "MENU_ITEM_SELECTED_TINT", 4.5),
    ("menu disabled", "CONTROL_TEXT_MUTED", "MENU_PANEL_TINT", 3.0),
    ("selected View text", "VIEW_MENU_CURRENT_TEXT", "VIEW_MENU_CURRENT_BG", 4.5),
    ("selection text", "CONTROL_ITEM_SELECTED_TEXT", "CONTROL_ITEM_SELECTED_BG", 4.5),
    ("edit selection text", "CONTROL_TEXT_SELECTION_TEXT", "CONTROL_TEXT_SELECTION_BG", 4.5),
    ("primary rest top", "CONTROL_PRIMARY_TEXT", "CONTROL_PRIMARY_BG_TOP", 4.5),
    ("primary rest", "CONTROL_PRIMARY_TEXT", "CONTROL_PRIMARY_BG", 4.5),
    ("primary hover", "CONTROL_PRIMARY_TEXT", "CONTROL_PRIMARY_BG_HOVER", 4.5),
    ("primary pressed", "CONTROL_PRIMARY_TEXT", "CONTROL_PRIMARY_BG_PRESSED", 4.5),
    ("primary confirm hover", "CONTROL_PRIMARY_TEXT", "CONTROL_PRIMARY_CONFIRM_HOVER_BG", 4.5),
    ("primary disabled", "CONTROL_TEXT_MUTED", "CONTROL_DISABLED_BG", 3.0),
    ("open rest", "CONTROL_OPEN_TEXT", "CONTROL_OPEN_BG", 4.5),
    ("open hover", "CONTROL_OPEN_TEXT", "CONTROL_OPEN_HOVER_BG", 4.5),
    ("open pressed", "CONTROL_OPEN_TEXT", "CONTROL_OPEN_PRESSED_BG", 4.5),
    ("focus ring", "CONTROL_FOCUS_LINE", "SURFACE_INPUT_BG", 3.0),
    ("combo arrow", "CONTROL_ARROW_REST", "SURFACE_INPUT_BG", 3.0),
    ("stepper arrow pressed", "CONTROL_ARROW_PRESSED", "WORKSPACE_SPIN_BOX_UP_BUTTON_BG_PRESSED", 3.0),
    ("check mark", "CONTROL_CHECK_MARK", "CONTROL_CHECKED_BG", 3.0),
    ("check mark disabled", "CONTROL_CHECK_DISABLED_INK", "CONTROL_CHECKED_DISABLED_BG", 3.0),
    ("check rim", "CONTROL_CHECK_RIM", "SURFACE_PANEL_BG", 3.0),
    ("switch on knob", "CONTROL_SWITCH_KNOB_ON", "CONTROL_SWITCH_ON_BG", 3.0),
    ("plot axis", "PLOT_AXIS_LINE", "PLOT_BG", 3.0),
    ("cursor A", "PLOT_CURSOR_A", "PLOT_BG", 3.0),
    ("cursor B", "PLOT_CURSOR_B", "PLOT_BG", 3.0),
    ("pin readout", "PLOT_PIN_LABEL_ACTIVE_INK", "PLOT_PIN_LABEL_ACTIVE_FILL", 4.5),
    ("cursor readout muted", "PLOT_READOUT_MUTED", "PLOT_PILL_BG", 3.0),
    ("cursor mode selected", "PLOT_PILL_MODE_CHECKED_TEXT", "PLOT_PILL_MODE_CHECKED_BG", 4.5),
    ("heatmap slice caption", "PLOT_SLICE_READOUT_CAPTION", "SURFACE_PANEL_BG", 3.0),
    ("tooltip", "WORKSPACE_GLASS_TOOLTIP_TEXT", "WORKSPACE_GLASS_TOOLTIP_FILL", 4.5),
    ("import warning", "IMPORT_NOTICE_DETAILS_WARN_TEXT", "IMPORT_NOTICE_DETAILS_WARN_BG", 4.5),
    ("Batch warning", "BATCH_HANDOFF_NOTICE_TEXT", "BATCH_HANDOFF_NOTICE_BG", 4.5),
    ("UltraView canvas", "ULTRAVIEW_FRAME_INK", "ULTRAVIEW_FRAME_CANVAS", 7.0),
    ("UltraView unplaced badge", "ULTRAVIEW_RAIL_UNPLACED_BADGE_TEXT", "ULTRAVIEW_FRAME_SUCCESS", 4.5),
    ("UltraView unplaced alert", "ULTRAVIEW_RAIL_UNPLACED_BADGE_TEXT", "ULTRAVIEW_FRAME_WARNING", 4.5),
    ("UltraView update badge", "ULTRAVIEW_RAIL_SYNC_ALL_BADGE_TEXT", "ULTRAVIEW_FRAME_WARNING", 4.5),
    ("UltraView disabled", "ULTRAVIEW_ENTRY_DISABLED_INK", "ULTRAVIEW_ENTRY_DISABLED_FILL", 3.0),
    ("Cockpit recording", "COCKPIT_TOOLBAR_RECORD_TEXT", "COCKPIT_TOOLBAR_RECORD_BG", 4.5),
)

# Existing Precision Light exceptions, pinned by role AND effective hex pair.
_LIGHT_EXCEPTIONS = {
    "UltraView disabled": ("#8a97a8", "#f4f6f9"),
    "check mark disabled": ("#94a3b8", "#e2e8f0"),
    "check rim": ("#94a3b8", "#ffffff"),
    "cursor readout muted": ("#94a3b8", "#ffffff"),
    "open hover": ("#ffffff", "#2d7ff9"),
    "panel disabled": ("#94a3b8", "#ffffff"),
    "plot axis": ("#9ca3af", "#ffffff"),
    "primary hover": ("#ffffff", "#2d7ff9"),
    "primary rest top": ("#ffffff", "#2d7ff9"),
}


def _theme_values(theme):
    return {key: value for group in (*active.COLOR_GROUP_NAMES, *active.ALPHA_GROUP_NAMES)
            for key, value in getattr(theme, group).items()}


def _effective_background(values, key):
    value = values[key]
    if not value.startswith("rgba"):
        return _rgb(value)
    *color, alpha = parse_qss_rgba(value)
    # Under a QMenu item is its own menu panel; under the panel is the
    # workspace tray. Both also have opaque portions that can be pixel-probed.
    base_key = "MENU_PANEL_TINT" if key == "MENU_ITEM_SELECTED_TINT" else "SURFACE_DISABLED_BG"
    return _mix(color, _effective_background(values, base_key), alpha / 255)


def _hex(rgb):
    return "#" + "".join(f"{ch:02x}" for ch in rgb)


@pytest.mark.parametrize("name,theme", [("precision_light", active), ("graphite", graphite)])
def test_roles_clear_contrast_on_their_effective_background(name, theme):
    values = _theme_values(theme)
    failures = {}
    for role, fg, bg, minimum in _ROLE_PAIRS:
        ink = _rgb(values[fg])
        fill = _effective_background(values, bg)
        if _ratio(ink, fill) < minimum:
            failures[role] = (_hex(ink), _hex(fill))
    allowed = _LIGHT_EXCEPTIONS if name == "precision_light" else {}
    assert failures.items() <= allowed.items()


@pytest.mark.parametrize("theme", [active, graphite], ids=["precision_light", "graphite"])
def test_visible_grid_is_quieter_than_data(theme):
    values = _theme_values(theme)
    plot = _rgb(values["PLOT_BG"])
    # Shared overlay y grid and major tick grid (.28 maximum Qt opacity).
    for key in ("PLOT_SHARED_GRID_PEN", "PLOT_AXIS_LINE"):
        grid = _mix(_rgb(values[key]), plot, 0.28)
        assert 1.0 < _ratio(grid, plot) <= 1.5, (key, grid)


@pytest.mark.parametrize("ink,background", [
    ("CONTROL_SEGMENT_LINE", "CONTROL_TRACK"),
    ("CONTROL_SEGMENT_LINE", "CONTROL_SURFACE_TOP"),
    ("PLOT_PILL_MODE_CHECKED_EDGE", "PLOT_PILL_MODE_CHECKED_BG"),
    ("PLOT_PILL_MODE_CHECKED_EDGE", "PLOT_PILL_MODE_TRACK"),
    ("SURFACE_SCROLL_HANDLE", "SURFACE_PANEL_BG"),
    ("SURFACE_SCROLL_HANDLE_HOVER", "SURFACE_PANEL_BG"),
    ("POPUP_SCROLL_HANDLE", "SURFACE_PANEL_BG"),
    ("WORKSPACE_TICK_DENSITY_SURFACE_SLIDER_GROOVE_BG_HORIZONTAL", "SURFACE_PANEL_BG"),
    ("WORKSPACE_TICK_DENSITY_SURFACE_SLIDER_HANDLE_BG_HORIZONTAL",
     "WORKSPACE_TICK_DENSITY_SURFACE_SLIDER_GROOVE_BG_HORIZONTAL"),
])
def test_graphite_active_control_outlines_and_tracks(ink, background):
    values = _theme_values(graphite)
    assert _ratio(_rgb(values[ink]), _rgb(values[background])) >= 3.0


def test_graphite_bases_are_neutral_and_active_states_are_ordered():
    values = _theme_values(graphite)
    for color in (graphite.APP_PALETTE["Window"], values["SURFACE_PANEL_BG"],
                  values["SURFACE_INPUT_BG"], values["PLOT_BG"], values["CONTROL_SURFACE_TOP"]):
        assert colorsys.rgb_to_hls(*(channel / 255 for channel in _rgb(color)))[2] <= 0.06
    for rest_key, hover_key, pressed_key in (
        ("CONTROL_OPEN_BG", "CONTROL_OPEN_HOVER_BG", "CONTROL_OPEN_PRESSED_BG"),
        ("CONTROL_PRIMARY_BG", "CONTROL_PRIMARY_BG_HOVER", "CONTROL_PRIMARY_BG_PRESSED"),
    ):
        rest, hover, pressed = (_rgb(values[key]) for key in (rest_key, hover_key, pressed_key))
        assert all(a > b > c for a, b, c in zip(hover, rest, pressed))


def test_graphite_qss_gradient_stops_share_flat_roles():
    values = _theme_values(graphite)
    template = read_qss_template(theme="graphite")
    gradients = re.findall(r"qlineargradient\(([^)]*)\)", template)
    assert gradients
    for gradient in gradients:
        stops = re.findall(r"stop:\s*[\d.]+\s+\{\{(\w+)\}\}", gradient)
        assert len(stops) == 2 and values[stops[0]] == values[stops[1]], gradient
