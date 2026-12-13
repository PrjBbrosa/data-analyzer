"""Graphite dark theme values.

Plan T2.6 gives the sample area real graphite values (``_REAL`` below, spec
§3.3 anchors). Every other key keeps a flat placeholder grey borrowed from the
Precision Light key set, so a surface that still shows a light color under
``TRACELAB_THEME=graphite`` is a consumer that has not been moved onto theme
tokens yet. Plan T7 fills the remaining keys; see
``docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md`` §3.3.
"""
import re
from types import MappingProxyType

from . import batch, cockpit, dialogs, import_feedback, precision_light, ultraview, view_chrome, workspace


THEME_NAME = "Graphite"

# Painted glyphs (T4: icons, chevrons, carets) read as ink too, unless the key
# names the glyph's own background or edge.
_INK_KEY = re.compile(
    r"TEXT|INK|ARROW|TITLE|SUMMARY|LINK|NAME|(?:ICON|CHEVRON|CARET)(?!\w*_(?:BG|EDGE)$)"
)
# Spec §3.3: graphite paints no decorative gradient, glow, frosted glass or
# shadow; painted widgets read this flag (Precision Light keeps them).
DECORATIVE_EFFECTS = False
_PLACEHOLDER_INK = "#d8d8d8"
_PLACEHOLDER_SURFACE = "#4a4a4a"
_RGBA = re.compile(r"rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*([^)]*?)\s*\)")

# Spec §3.3 anchors.
_WINDOW = "#26272A"
_PANEL = "#2D2E31"
_RAISED = "#36373B"
_INPUT = "#292A2D"
_PLOT = "#202124"
_LINE = "#3C3D41"
_LINE_STRONG = "#4C4D52"
_TEXT = "#E3E1DC"
_TEXT_2 = "#A3A19B"
_TEXT_3 = "#827F79"
_ACCENT = "#7A9CC6"
_SELECTED_BG = "#33383F"
_SELECTED_TEXT = "#E8ECF1"
_NEUTRAL_ON = "#A3A19B"
# Fusion bevel shading below the window tone (application QPalette only).
_BEVEL_DARK = "#1C1D1F"
_BEVEL_SHADOW = "#151618"

_REAL = {
    "CONTROL_COLORS": {
        "CONTROL_ACCENT": _ACCENT,
        "CONTROL_ACCENT_HI": "#8AA9CF",
        "CONTROL_ACCENT_STRONG": "#6A8BB4",
        "CONTROL_ACCENT_BORDER": _ACCENT,
        "CONTROL_ACCENT_WASH": _SELECTED_BG,
        "CONTROL_ACCENT_INK": "#B4C8E0",
        "CONTROL_SURFACE_TOP": _RAISED,
        "CONTROL_SURFACE_BOTTOM": _RAISED,
        "CONTROL_LINE": _LINE_STRONG,
        "CONTROL_LINE_HOVER": "#5C5D63",
        "CONTROL_TEXT": _TEXT,
        "CONTROL_TEXT_MUTED": _TEXT_2,
        "CONTROL_DANGER": "#D98A7E",
        "CONTROL_DANGER_WASH": "#3A2F2D",
        "CONTROL_DISABLED_BG": "#2A2B2E",
        "CONTROL_DISABLED_LINE": _LINE,
        "CONTROL_ACCENT_LINE_SOFT": "#4E5D70",
        "CONTROL_TRACK": "#2A2B2E",
        "CONTROL_TRACK_LINE": _LINE,
        "CONTROL_SELECT_LINE": "#5D7290",
        "CONTROL_TEXT_ON_SELECT": _SELECTED_TEXT,
        "CONTROL_SELECT_HOVER_TOP": "#3A4048",
        "CONTROL_SELECT_HOVER_BOTTOM": "#3A4048",
    },
    "CONTROL_ROLE_COLORS": {
        # One filled primary per working area; flat (equal gradient stops).
        "CONTROL_PRIMARY_BG": "#4F6E96",
        "CONTROL_PRIMARY_BG_TOP": "#4F6E96",
        "CONTROL_PRIMARY_BG_HOVER": "#5A7AA3",
        "CONTROL_PRIMARY_HOVER_BORDER": "#5A7AA3",
        "CONTROL_PRIMARY_BG_PRESSED": "#46628A",
        "CONTROL_PRIMARY_CONFIRM_HOVER_BG": "#5A7AA3",
        "CONTROL_PRIMARY_BORDER": "#4F6E96",
        "CONTROL_PRIMARY_TEXT": "#FFFFFF",
        # 打开 is an ordinary action in graphite.
        "CONTROL_OPEN_BG": _RAISED,
        "CONTROL_OPEN_BORDER": _LINE_STRONG,
        "CONTROL_OPEN_TEXT": _TEXT,
        "CONTROL_OPEN_HOVER_BG": "#3E3F44",
        "CONTROL_OPEN_PRESSED_BG": "#313235",
        "CONTROL_FOCUS_LINE": _ACCENT,
        "CONTROL_TEXT_SELECTION_BG": "#3D5170",
        "CONTROL_TEXT_SELECTION_TEXT": _SELECTED_TEXT,
        "CONTROL_ITEM_SELECTED_BG": _SELECTED_BG,
        "CONTROL_ITEM_SELECTED_TEXT": _SELECTED_TEXT,
        # Check boxes, switches and progress stay neutral (spec §3.3).
        "CONTROL_CHECK_RIM": "#76787C",
        "CONTROL_CHECK_BOX_BG": _INPUT,
        "CONTROL_CHECK_HOVER_RIM": _TEXT_2,
        "CONTROL_CHECK_HOVER_BG": _PANEL,
        "CONTROL_CHECKED_BG": _NEUTRAL_ON,
        "CONTROL_CHECK_MARK": _WINDOW,
        "CONTROL_CHECK_DISABLED_RIM": _LINE,
        "CONTROL_CHECK_DISABLED_BG": "#2A2B2E",
        "CONTROL_CHECKED_DISABLED_BG": _LINE_STRONG,
        "CONTROL_SWITCH_ON_BG": _NEUTRAL_ON,
        "CONTROL_SWITCH_ON_BG_TOP": _NEUTRAL_ON,
        "CONTROL_SWITCH_ON_PRESSED": "#938F88",
        "CONTROL_SWITCH_ON_BORDER": _NEUTRAL_ON,
        "CONTROL_SWITCH_KNOB_ON": _WINDOW,
        "CONTROL_SWITCH_KNOB_ON_SHADE": _WINDOW,
        "CONTROL_SWITCH_KNOB_OFF": _TEXT_3,
        "CONTROL_SWITCH_KNOB_OFF_SHADE": _TEXT_3,
        "CONTROL_PROGRESS_CHUNK": _NEUTRAL_ON,
    },
    "SURFACE_COLORS": {
        "POPUP_SCROLL_HANDLE": _LINE_STRONG,
        # Used as the tray behind floating panels (QMainWindow, splitter gaps).
        "SURFACE_DISABLED_BG": _WINDOW,
        "SURFACE_MUTED_BORDER": _LINE_STRONG,
        "SURFACE_APPLIED_ACCENT": _ACCENT,
        "SURFACE_SELECTED_BG": _SELECTED_BG,
        "SURFACE_WARNING_TEXT": "#C9A25E",
        "SURFACE_GROUP_BORDER": _LINE,
        "SURFACE_STRONG_TEXT": _TEXT,
        "SURFACE_DANGER_BG": "#3A2F2D",
        "SURFACE_DANGER_ACTIVE": "#D98A7E",
        "SURFACE_ROW_DIVIDER": _RAISED,
        "SURFACE_CHIP_BORDER": _LINE_STRONG,
        "SURFACE_ACCENT_TINT_BG": "#30353C",
        "SURFACE_WARNING_BG": "#33302A",
        "SURFACE_WARNING_BORDER": "#6B5A3A",
        "SURFACE_WARNING_STRONG_TEXT": "#D9B477",
        "SURFACE_EMPHASIS_TEXT": "#EEECE8",
        "SURFACE_PANEL_BG": _PANEL,
        "SURFACE_INPUT_BG": _INPUT,
        "SURFACE_BODY_TEXT": _TEXT,
        "SURFACE_SECONDARY_TEXT": "#C9C7C1",
        "SURFACE_CAPTION_TEXT": _TEXT_2,
        "SURFACE_BADGE_TEXT": _TEXT_2,
        "SURFACE_DISABLED_TEXT": _TEXT_3,
        "SURFACE_ACTIVE_TEXT": _SELECTED_TEXT,
        "SURFACE_PANEL_EDGE": _LINE,
        "SURFACE_DIVIDER": _LINE,
        "SURFACE_SOFT_DIVIDER": _LINE,
        "SURFACE_HAIRLINE": _RAISED,
        "SURFACE_STRONG_HAIRLINE": _LINE_STRONG,
        "SURFACE_FIELD_EDGE": _LINE_STRONG,
        "SURFACE_FIELD_HOVER_EDGE": "#5C5D63",
        "SURFACE_ACTIVE_EDGE": "#5D7290",
        "SURFACE_SUBTLE_BG": _RAISED,
        "SURFACE_MUTED_FILL": "#2A2B2E",
        "SURFACE_RAISED_TINT": "#313235",
        "SURFACE_HOVER_TINT": "#34363A",
        "SURFACE_SECTION_BG": _PANEL,
        "SURFACE_ACTIVE_TINT_BG": _SELECTED_BG,
        "SURFACE_SCROLL_HANDLE_HOVER": "#5C5D63",
        "CHART_EDGE_BUTTON_BG": _RAISED,
        "CHART_CHIP_TEXT": _TEXT_2,
        "CHART_TICK_BUTTON_EDGE": _LINE_STRONG,
        "CHART_TICK_BUTTON_HOVER": _ACCENT,
        "CHART_TOOL_DISABLED_EDGE": _LINE,
        "CHART_TOOL_DISABLED_BG": "#2A2B2E",
        "CHART_NAV_ACTIVE_BG": _SELECTED_BG,
        "CHART_TOOLBAR_SEP": _LINE_STRONG,
        "CURSOR_POPOVER_EDGE": _LINE_STRONG,
        "CURSOR_POPOVER_DIVIDER": _LINE,
        "CURSOR_POPOVER_TITLE": _TEXT,
        "CURSOR_POPOVER_RING": "#8CBF8C",
        "CURSOR_OPTION_EDGE": _LINE_STRONG,
        "CURSOR_OPTION_CHECKED_EDGE": "#5D7290",
        "CURSOR_OPTION_FOCUS_EDGE": _ACCENT,
        "CURSOR_POPOVER_NOTE": _TEXT_2,
        "VIEW_DOCK_EDGE": _LINE,
        "PLOT_RAIL_BG": _PANEL,
        "PLOT_RAIL_EDGE": _LINE,
        "PLOT_RAIL_HOVER_BG": _RAISED,
        "CHANNEL_ROW_SELECTED_BG": _SELECTED_BG,
        "CHANNEL_CHECK_RIM": "#76787C",
        "FILTER_LABEL_TEXT": _TEXT,
        "VIEW_ANCHOR_TEXT": _TEXT_2,
        "VIEW_ANCHOR_RULE": _LINE_STRONG,
        "VIEW_TAB_HOVER_BG": "#34363A",
        "VIEW_TAB_HOVER_EDGE": _LINE_STRONG,
        "VIEW_TAB_HOVER_TEXT": _TEXT,
        "VIEW_TAB_SELECTED_LINE": _ACCENT,
        "VIEW_TAB_MARKER_GAP": _SELECTED_BG,
        "INSPECTOR_BODY_BG": "#2A2B2E",
    },
    "PLOT_COLORS": {
        "PLOT_BG": _PLOT,
        "PLOT_AXIS_LINE": "#8D8B86",
        "PLOT_CURSOR_LINE": _TEXT,
        "PLOT_CURSOR_A": _ACCENT,
        "PLOT_CURSOR_B": "#D9A066",
        "PLOT_READOUT_TEXT": _TEXT,
        "PLOT_READOUT_SEPARATOR": _LINE_STRONG,
        "PLOT_READOUT_MUTED": "#8E8B85",
        "PLOT_READOUT_CAPTION": _TEXT_2,
        "PLOT_CURSOR_HOVER": _TEXT_3,
        "PLOT_PILL_BG": _RAISED,
        "PLOT_PILL_EDGE": _LINE_STRONG,
        "PLOT_PILL_HIGHLIGHT": _ACCENT,
        "PLOT_PILL_MODE_TRACK": _PANEL,
        "PLOT_PILL_MODE_TEXT": _TEXT_2,
        "PLOT_PILL_MODE_CHECKED_BG": _SELECTED_BG,
        "PLOT_PILL_MODE_CHECKED_EDGE": "#5D7290",
        "PLOT_PILL_MODE_CHECKED_TEXT": _SELECTED_TEXT,
        "PLOT_PILL_MODE_FOCUS": _ACCENT,
        "PLOT_EMPTY_TEXT": _TEXT_2,
        "PLOT_CURSOR_MAX_MARKER": "#E58A7E",
        "PLOT_CURSOR_MIN_MARKER": "#7CC49A",
        "PLOT_FREQ_CURSOR_A": _ACCENT,
        "PLOT_FREQ_CURSOR_B": "#D9A066",
        "PLOT_THRESHOLD_LINE": "#D9A066",
        "PLOT_STALE_TEXT": _TEXT_2,
        "PLOT_STALE_FILL": _RAISED,
        "PLOT_STALE_EDGE": _LINE_STRONG,
        "PLOT_SLICE_MARKER": "#E58A7E",
        "PLOT_SLICE_MARKER_HOVER": "#F0A093",
        "PLOT_SLICE_READOUT_CAPTION": _TEXT_2,
        "PLOT_SLICE_READOUT_VALUE": _TEXT,
        "PLOT_REMARK_DOT": "#E58A7E",
        "PLOT_LABEL_FILL": _RAISED,
        "PLOT_ANNOTATION_CURSOR_PEN": _ACCENT,
        "PLOT_ANNOTATION_CURSOR_TIP": _TEXT,
        "PLOT_HINT_TEXT": _TEXT_2,
        "PLOT_HINT_FILL": _RAISED,
        "PLOT_HINT_EDGE": _LINE_STRONG,
        "PLOT_SPLIT_HOT": _ACCENT,
        "PLOT_SPLIT_LINE": _LINE_STRONG,
        "PLOT_SPLIT_GRIP": _TEXT_3,
        "PLOT_PIN_TETHER": "#8C9AAB",
        "PLOT_PIN_SINGLE": "#8FA6C2",
        "PLOT_PIN_SELECTED": "#9DB8D9",
        "PLOT_PIN_LABEL_COLLAPSED_FILL": _RAISED,
        "PLOT_PIN_LABEL_COLLAPSED_EDGE": _LINE_STRONG,
        "PLOT_PIN_LABEL_COLLAPSED_INK": _TEXT_2,
        "PLOT_PIN_LABEL_OPEN_FILL": _SELECTED_BG,
        "PLOT_PIN_LABEL_OPEN_EDGE": "#5D7290",
        "PLOT_PIN_LABEL_OPEN_INK": _SELECTED_TEXT,
        "PLOT_PIN_LABEL_ACTIVE_FILL": "#4F6E94",
        "PLOT_PIN_LABEL_ACTIVE_EDGE": _ACCENT,
        "PLOT_PIN_LABEL_ACTIVE_INK": "#F4F6F8",
        "PLOT_PIN_LABEL_ACTIVE_RING": "#3E4A5A",
    },
    "QSS_ALPHA_COLORS": {
        "CONTROL_OPEN_DIVIDER": "rgba(255,255,255,0.10)",
        "MENU_BORDER_TINT": "rgba(76, 77, 82, 230)",
        "MENU_PANEL_TINT": "rgba(54, 55, 59, 248)",
        "MENU_ITEM_SELECTED_TINT": "rgba(51, 56, 63, 255)",
        "MENU_SEPARATOR_TINT": "rgba(76, 77, 82, 200)",
    },
}


def _group(name, light):
    real = _REAL.get(name, {})
    unknown = set(real) - set(light)
    if unknown:
        raise KeyError(f"graphite {name} has keys light lacks: {sorted(unknown)}")
    if name in ("QSS_ALPHA_COLORS", "ULTRAVIEW_FRAME_ALPHA"):
        fallback = {key: f"rgba(74, 74, 74, {_RGBA.fullmatch(value).group(1)})"
                    for key, value in light.items()}
    else:
        fallback = {key: _PLACEHOLDER_INK if _INK_KEY.search(key) else _PLACEHOLDER_SURFACE
                    for key in light}
    return MappingProxyType({key: real.get(key, fallback[key]) for key in light})


CONTROL_COLORS = _group("CONTROL_COLORS", precision_light.CONTROL_COLORS)
SURFACE_COLORS = _group("SURFACE_COLORS", precision_light.SURFACE_COLORS)
CONTROL_ICON_COLORS = _group("CONTROL_ICON_COLORS", precision_light.CONTROL_ICON_COLORS)
VIEW_CHROME_COLORS = _group("VIEW_CHROME_COLORS", view_chrome.VIEW_CHROME_COLORS)
BATCH_COLORS = _group("BATCH_COLORS", batch.BATCH_COLORS)
DBC_COLORS = _group("DBC_COLORS", dialogs.DBC_COLORS)
EXPRESSION_COLORS = _group("EXPRESSION_COLORS", dialogs.EXPRESSION_COLORS)
IMPORT_FEEDBACK_COLORS = _group("IMPORT_FEEDBACK_COLORS", import_feedback.IMPORT_FEEDBACK_COLORS)
CONTROL_ROLE_COLORS = _group("CONTROL_ROLE_COLORS", precision_light.CONTROL_ROLE_COLORS)
PLOT_COLORS = _group("PLOT_COLORS", precision_light.PLOT_COLORS)
QSS_ALPHA_COLORS = _group("QSS_ALPHA_COLORS", precision_light.QSS_ALPHA_COLORS)
WORKSPACE_COLORS = _group("WORKSPACE_COLORS", workspace.WORKSPACE_COLORS)
DIALOG_COLORS = _group("DIALOG_COLORS", dialogs.DIALOG_COLORS)
ULTRAVIEW_COLORS = _group("ULTRAVIEW_COLORS", ultraview.ULTRAVIEW_COLORS)
ULTRAVIEW_FRAME_COLORS = _group("ULTRAVIEW_FRAME_COLORS", ultraview.ULTRAVIEW_FRAME_COLORS)
ULTRAVIEW_FRAME_ALPHA = _group("ULTRAVIEW_FRAME_ALPHA", ultraview.ULTRAVIEW_FRAME_ALPHA)
COCKPIT_COLORS = _group("COCKPIT_COLORS", cockpit.COCKPIT_COLORS)

# Application QPalette (spec §3.5): what Fusion paints where no QSS rule
# reaches (bare item views, rich-text links, scroll-bar grooves, bevels).
# Every value comes from a token above. Plain role names apply to the Active
# and Inactive groups; ``Disabled.<Role>`` overrides the Disabled group.
APP_PALETTE = MappingProxyType({
    "Window": _WINDOW,
    "WindowText": _TEXT,
    "Base": SURFACE_COLORS["SURFACE_INPUT_BG"],
    "AlternateBase": SURFACE_COLORS["SURFACE_RAISED_TINT"],
    "Text": _TEXT,
    "Button": CONTROL_COLORS["CONTROL_SURFACE_TOP"],
    "ButtonText": CONTROL_COLORS["CONTROL_TEXT"],
    "BrightText": _SELECTED_TEXT,
    "Highlight": CONTROL_ROLE_COLORS["CONTROL_TEXT_SELECTION_BG"],
    "HighlightedText": CONTROL_ROLE_COLORS["CONTROL_TEXT_SELECTION_TEXT"],
    "ToolTipBase": _RAISED,
    "ToolTipText": _TEXT,
    "PlaceholderText": _TEXT_3,
    "Link": _ACCENT,
    "LinkVisited": _ACCENT,
    # Fusion bevels and frame shading.
    "Light": _LINE_STRONG,
    "Midlight": _LINE,
    "Mid": _LINE,
    "Dark": _BEVEL_DARK,
    "Shadow": _BEVEL_SHADOW,
    "Disabled.WindowText": _TEXT_3,
    "Disabled.Text": _TEXT_3,
    "Disabled.ButtonText": _TEXT_3,
    "Disabled.Base": CONTROL_COLORS["CONTROL_DISABLED_BG"],
    "Disabled.Button": CONTROL_COLORS["CONTROL_DISABLED_BG"],
    "Disabled.Highlight": _LINE_STRONG,
    "Disabled.HighlightedText": _TEXT_2,
    "Disabled.PlaceholderText": _LINE_STRONG,
})
