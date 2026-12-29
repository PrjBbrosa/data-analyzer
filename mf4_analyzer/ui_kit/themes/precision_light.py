"""Shared control and surface colors for the light theme."""
from types import MappingProxyType

from ...theme_choice import THEME_LABELS


THEME_NAME = THEME_LABELS["precision_light"]
# Gradients, glow, frosted glass and soft shadows on painted chrome (graphite
# turns them off, spec §3.3).
DECORATIVE_EFFECTS = True
# Precision Light installs no application QPalette (spec §3.5): Fusion's own
# palette stays exactly as before.
APP_PALETTE = None
# Native window frame (title bar and border, drawn by the OS): light, with the
# system's own caption, caption text and border colors.
NATIVE_FRAME = MappingProxyType({"dark": False, "caption": None, "text": None, "border": None})

# Section identity affects controls only, independently of channel colors.
PAGE_ACCENTS = MappingProxyType({
    "time": "#416F62",
    "fft": "#406988",
    "fft_time": "#80683E",
    "order": "#8C5D50",
    "frf": "#6F6186",
})
PAGE_ACCENT_TEXT = "#13263A"
PAGE_QUIET_TEXT = "#3F5875"

CONTROL_COLORS = MappingProxyType({
    "CONTROL_ACCENT": "#1769E0",
    "CONTROL_ACCENT_HI": "#2D7FF9",
    "CONTROL_ACCENT_STRONG": "#135ABD",
    "CONTROL_ACCENT_BORDER": "#0F5FD2",
    "CONTROL_ACCENT_SURFACE_TOP": "#FFFFFF",
    "CONTROL_ACCENT_WASH": "#EDF5FF",
    "CONTROL_ACCENT_INK": "#0F3F8F",
    "CONTROL_SURFACE_TOP": "#FFFFFF",
    "CONTROL_SURFACE_BOTTOM": "#F8FAFD",
    "CONTROL_LINE": "#D5DEEA",
    "CONTROL_LINE_HOVER": "#AFC4DF",
    "CONTROL_TEXT": "#253247",
    "CONTROL_TEXT_MUTED": "#64748B",
    "CONTROL_DANGER": "#B42335",
    "CONTROL_DANGER_WASH": "#FFF2F3",
    "CONTROL_DISABLED_BG": "#F3F5F8",
    "CONTROL_DISABLED_LINE": "#E2E7EE",
    "CONTROL_ACCENT_LINE_SOFT": "#A9C9F2",
    "CONTROL_TRACK": "#EEF1F6",
    "CONTROL_TRACK_LINE": "#DDE3EC",
    "CONTROL_SELECT_LINE": "#CDD8E8",
    "CONTROL_SEGMENT_LINE": "#CDD8E8",
    "CONTROL_TEXT_ON_SELECT": "#12437F",
    "CONTROL_SELECT_HOVER_TOP": "#F5FAFF",
    "CONTROL_SELECT_HOVER_BOTTOM": "#D5E8FF",
})
"""Canonical control palette; QSS and hand-painted controls read this map."""

SURFACE_COLORS = MappingProxyType({
    "FILE_CARD_EDGE": "#dce3eb",
    "FILE_CARD_HOVER_EDGE": "#b7c4d3",
    "FILE_CARD_SELECTED_BG": "#edf1f6",
    "FILE_CARD_SELECTED_EDGE": "#a9b8c8",
    "POPUP_SCROLL_HANDLE": "#c5d0dc",
    "SURFACE_DISABLED_BG": "#f2f4f7",
    "SURFACE_MUTED_BORDER": "#d7dee8",
    "SURFACE_APPLIED_ACCENT": "#0b73e7",
    "SURFACE_SELECTED_BG": "#e8f1ff",
    "SURFACE_WARNING_TEXT": "#b45309",
    "SURFACE_GROUP_BORDER": "#d7e2f0",
    "SURFACE_STRONG_TEXT": "#26344a",
    "SURFACE_DANGER_BG": "#fff0f2",
    "SURFACE_DANGER_ACTIVE": "#dc3f52",
    "SURFACE_ROW_DIVIDER": "#edf1f6",
    "SURFACE_CHIP_BORDER": "#dbe4ef",
    "SURFACE_ACCENT_TINT_BG": "#eaf2ff",
    "SURFACE_WARNING_BG": "#fffbeb",
    "SURFACE_WARNING_BORDER": "#fde68a",
    "SURFACE_WARNING_STRONG_TEXT": "#92400e",
    "SURFACE_EMPHASIS_TEXT": "#1e293b",
    # Precision Light surface vocabulary (base/surfaces.qss header): panel,
    # field, divider and text roles the sample area reads (plan T2.6).
    "SURFACE_ACTIVE_EDGE": "#a7bfea",
    "SURFACE_ACTIVE_TEXT": "#173262",
    "SURFACE_ACTIVE_TINT_BG": "#e8f0ff",
    "SURFACE_BADGE_TEXT": "#475569",
    "SURFACE_BODY_TEXT": "#111827",
    "SURFACE_CAPTION_TEXT": "#64748b",
    "SURFACE_DISABLED_TEXT": "#94a3b8",
    "SURFACE_DIVIDER": "#d3dbe6",
    "SURFACE_FIELD_EDGE": "#dfe5ee",
    "SURFACE_FIELD_HOVER_EDGE": "#b7c4d3",
    "SURFACE_HAIRLINE": "#eef2f7",
    "SURFACE_HOVER_TINT": "#f5f8ff",
    "SURFACE_INPUT_BG": "#ffffff",
    "SURFACE_MUTED_FILL": "#f5f7fb",
    "SURFACE_PANEL_BG": "#ffffff",
    "SURFACE_PANEL_EDGE": "#dbe2eb",
    "SURFACE_RAISED_TINT": "#fbfcff",
    "SURFACE_SCROLL_HANDLE": "#d7dee8",
    "SURFACE_SCROLL_HANDLE_HOVER": "#aeb9c8",
    "SURFACE_THEME_PROGRESS_TRACK": CONTROL_COLORS["CONTROL_TRACK"],
    "SURFACE_SECONDARY_TEXT": "#334155",
    "SURFACE_SECTION_BG": "#fafbfd",
    "SURFACE_SOFT_DIVIDER": "#e2e8f0",
    "SURFACE_STRONG_HAIRLINE": "#cbd5e1",
    "SURFACE_SUBTLE_BG": "#eef2f7",
    # Sample-area chrome (plan T2.6): chart toolbar, cursor popover, view tabs.
    "CHART_EDGE_BUTTON_BG": "#f8fbff",
    "CHART_CHIP_TEXT": "#33425c",
    "CHART_TICK_BUTTON_EDGE": "#b7c8dc",
    "CHART_TICK_BUTTON_HOVER": "#0b7af3",
    "CHART_TOOL_DISABLED_EDGE": "#e5eaf2",
    "CHART_TOOL_DISABLED_BG": "#f8fafc",
    "CURSOR_POPOVER_EDGE": "#d8e0eb",
    "CURSOR_POPOVER_DIVIDER": "#e5eaf2",
    "CURSOR_POPOVER_TITLE": "#172033",
    "CURSOR_POPOVER_RING": "#007d65",
    "CURSOR_OPTION_EDGE": "#dde5f0",
    "CURSOR_OPTION_CHECKED_EDGE": "#bfd4f8",
    "CURSOR_OPTION_FOCUS_EDGE": "#93b4ef",
    "CURSOR_POPOVER_NOTE": "#556378",
    "VIEW_DOCK_EDGE": "#dbe3ee",
    "PLOT_RAIL_BG": "#f3f5f8",
    "PLOT_RAIL_EDGE": "#e2e6eb",
    "PLOT_RAIL_HOVER_BG": "#e7ecf2",
    "CHART_NAV_ACTIVE_BG": "#e8efff",
    "CHART_TOOLBAR_SEP": "#94a3b8",
    "CHANNEL_ROW_SELECTED_BG": "#b7d3f2",
    "VIEW_ANCHOR_TEXT": "#3d4f66",
    "VIEW_ANCHOR_RULE": "#c8d2e0",
    "VIEW_TAB_HOVER_BG": "#f4f6f8",
    "VIEW_TAB_HOVER_EDGE": "#d5dce4",
    "VIEW_TAB_HOVER_TEXT": "#1f2d3d",
    "VIEW_TAB_SELECTED_BG": "#ffffff",
    "VIEW_TAB_SELECTED_EDGE": "#c3ccd6",
    "VIEW_TAB_SELECTED_TEXT": "#1f2d3d",
    "VIEW_TAB_SELECTED_LINE": "#2563eb",
    "VIEW_TAB_MARKER_GAP": "#ffffff",
    "CHANNEL_CHECK_RIM": "#b8c1ce",
    "FILTER_LABEL_TEXT": "#1f2d3d",
})

CONTROL_ICON_COLORS = MappingProxyType({
    "ICON_EYE_OPEN": "#3a4a5e",
    "ICON_CLOSE_QUIET": "#a3aebb",
    "ICON_CLOSE_ACTIVE": "#c0392b",
    "CONTROL_ARROW_REST": "#475569",
    "CONTROL_ARROW_PRESSED": "#1349a8",
    "CONTROL_ARROW_DISABLED": "#cbd5e1",
    "CONTROL_CHECK_DISABLED_INK": "#94a3b8",
})

CONTROL_ROLE_COLORS = MappingProxyType({
    # Primary action (计算 / 绘图 / dialog confirm). Values keep the exact
    # spelling the QSS used before the split, so the rendered sheet is
    # byte-identical; graphite tunes each role on its own (spec §3.2 T2.5).
    "CONTROL_PRIMARY_BG": "#1769E0",
    "CONTROL_PRIMARY_BG_TOP": "#2D7FF9",
    "CONTROL_PRIMARY_BG_HOVER": "#2D7FF9",
    "CONTROL_PRIMARY_HOVER_BORDER": "#1769E0",
    "CONTROL_PRIMARY_BG_PRESSED": "#135ABD",
    "CONTROL_PRIMARY_CONFIRM_HOVER_BG": "#135ABD",
    "CONTROL_PRIMARY_BORDER": "#0F5FD2",
    "CONTROL_PRIMARY_TEXT": "#FFFFFF",
    # 打开 + its caret. Light keeps the filled primary look; the idle keys are
    # read only by the graphite overlay, where 打开 is an ordinary action.
    "CONTROL_OPEN_BG": "#1769E0",
    "CONTROL_OPEN_BORDER": "#0F5FD2",
    "CONTROL_OPEN_TEXT": "#FFFFFF",
    "CONTROL_OPEN_HOVER_BG": "#2D7FF9",
    "CONTROL_OPEN_PRESSED_BG": "#135ABD",
    # Focus ring, edit-text selection and dropdown item selection.
    "CONTROL_FOCUS_LINE": "#1769E0",
    "CONTROL_TEXT_SELECTION_BG": "#1769E0",
    "CONTROL_TEXT_SELECTION_TEXT": "#ffffff",
    "CONTROL_ITEM_SELECTED_BG": "#1769E0",
    "CONTROL_ITEM_SELECTED_TEXT": "#ffffff",
    # Check indicator box and mark.
    "CONTROL_CHECK_RIM": "#94a3b8",
    "CONTROL_CHECK_BOX_BG": "#ffffff",
    "CONTROL_CHECK_HOVER_RIM": "#1769E0",
    "CONTROL_CHECK_HOVER_BG": "#f8fbff",
    "CONTROL_CHECKED_BG": "#1769E0",
    "CONTROL_CHECK_MARK": "#FFFFFF",
    "CONTROL_CHECK_DISABLED_RIM": "#dfe5ee",
    "CONTROL_CHECK_DISABLED_BG": "#f5f7fb",
    "CONTROL_CHECKED_DISABLED_BG": "#e2e8f0",
    # PillSwitch track (on) and knob (on / off).
    "CONTROL_SWITCH_ON_BG": "#1769E0",
    "CONTROL_SWITCH_ON_BG_TOP": "#2D7FF9",
    "CONTROL_SWITCH_ON_PRESSED": "#135ABD",
    "CONTROL_SWITCH_ON_BORDER": "#0F5FD2",
    "CONTROL_SWITCH_KNOB_ON": "#FFFFFF",
    "CONTROL_SWITCH_KNOB_ON_SHADE": "#F8FAFD",
    "CONTROL_SWITCH_KNOB_OFF": "#FFFFFF",
    "CONTROL_SWITCH_KNOB_OFF_SHADE": "#F8FAFD",
    # Determinate progress fill.
    "CONTROL_PROGRESS_CHUNK": "#1769E0",
})
"""Colors split by role where one shared key used to serve several."""

QSS_ALPHA_COLORS = MappingProxyType({
    # Translucent QSS values, kept verbatim (0–1 decimal or 0–255 integer
    # alpha). Only QSS reads them; hex-only helpers never receive one.
    "CONTROL_OPEN_DIVIDER": "rgba(255,255,255,0.35)",
    "MENU_BORDER_TINT": "rgba(190, 205, 225, 210)",
    "MENU_PANEL_TINT": "rgba(255, 255, 255, 238)",
    "MENU_ITEM_SELECTED_TINT": "rgba(232, 239, 255, 230)",
    "MENU_SEPARATOR_TINT": "rgba(148, 163, 184, 155)",
    "WORKSPACE_PG_CONTEXT_MENU_EDGE_TINT": "rgba(177, 195, 217, 200)",
    "WORKSPACE_PG_CONTEXT_MENU_SEPARATOR_BG_TINT": "rgba(148, 163, 184, 90)",
    "WORKSPACE_TOAST_ACTION_BG_HOVER_TINT": "rgba(23, 105, 224, 0.10)",
    "WORKSPACE_XAXIS_DROP_HIGHLIGHT_BG_TINT": "rgba(45, 127, 249, 48)",
    "ULTRAVIEW_EMPTY_SLOT_BG_TINT": "rgba(255, 255, 255, 150)",
    "ULTRAVIEW_FOCUS_LAYER_BG_TINT": "rgba(22, 33, 47, 140)",
    "ULTRAVIEW_FOCUS_SYNCING_BG_TINT": "rgba(23, 38, 58, 200)",
    "WORKSPACE_ANALYSIS_PREPARE_BANNER_BG_TINT": "rgba(251, 252, 255, 230)",
    "WORKSPACE_CURSOR_PILL_MODE_OPTION_HOVER_BG_TINT": "rgba(255, 255, 255, 0.55)",
    "WORKSPACE_PRESET_HOVER_PANEL_EDGE_TINT": "rgba(160, 177, 200, 245)",
    "WORKSPACE_PRESET_HOVER_SECTION_BG_TINT": "rgba(248, 251, 255, 232)",
    "WORKSPACE_CURSOR_PILL_PIN_BG_TINT": "rgba(100, 116, 139, 0.15)",
    "WORKSPACE_CURSOR_PILL_PIN_EDGE_TINT": "rgba(100, 116, 139, 0.3)",
    "WORKSPACE_CURSOR_PILL_PIN_FALSE_HOVER_BG_TINT": "rgba(100, 116, 139, 0.25)",
    "WORKSPACE_CURSOR_PILL_PIN_FALSE_PRESSED_BG_TINT": "rgba(100, 116, 139, 0.40)",
    "ULTRAVIEW_AUTHOR_TOOL_EDGE_TINT": "rgba(32, 48, 56, 40)",
    "ULTRAVIEW_TOOL_RAIL_DIVIDER_BG_TINT": "rgba(50, 86, 97, 59)",
})

PLOT_COLORS = MappingProxyType({
    # Plot chrome painted by pyqtgraph canvases (spec §3.4). Light values are
    # the literals those canvases used before; data colors are not here.
    "PLOT_BG": "#ffffff",
    "PLOT_SHARED_GRID_PEN": "#b4b4b4",
    "PLOT_AXIS_LINE": "#9ca3af",
    "PLOT_CURSOR_LINE": "#111827",
    "PLOT_CURSOR_A": "#2563eb",
    "PLOT_CURSOR_B": "#dc2626",
    "PLOT_READOUT_TEXT": "#111827",
    "PLOT_READOUT_SEPARATOR": "#cbd5e1",
    "PLOT_READOUT_MUTED": "#94a3b8",
    "PLOT_READOUT_CAPTION": "#64748b",
    "PLOT_CURSOR_HOVER": "#64748b",
    "PLOT_PILL_BG": "#ffffff",
    "PLOT_PILL_EDGE": "#d8e0eb",
    "PLOT_PILL_HIGHLIGHT": "#6591df",
    "PLOT_PILL_MODE_TRACK": "#edf1f6",
    "PLOT_PILL_MODE_TEXT": "#56657A",
    "PLOT_PILL_MODE_CHECKED_BG": "#ffffff",
    "PLOT_PILL_MODE_CHECKED_EDGE": "#c3cfdd",
    "PLOT_PILL_MODE_CHECKED_TEXT": "#25313f",
    "PLOT_PILL_MODE_FOCUS": "#2167C7",
    "PLOT_EMPTY_TEXT": "#64748b",
    "PLOT_CURSOR_MAX_MARKER": "#dc2626",
    "PLOT_CURSOR_MIN_MARKER": "#16a34a",
    "PLOT_FREQ_CURSOR_A": "#1769e0",
    "PLOT_FREQ_CURSOR_B": "#d97706",
    "PLOT_THRESHOLD_LINE": "#d97706",
    "PLOT_STALE_TEXT": "#6b7280",
    "PLOT_STALE_FILL": "#f3f4f6",
    "PLOT_STALE_EDGE": "#9ca3af",
    "PLOT_SLICE_MARKER": "#e03131",
    "PLOT_SLICE_MARKER_HOVER": "#ff3b30",
    "PLOT_SLICE_READOUT_CAPTION": "#647187",
    "PLOT_SLICE_READOUT_VALUE": "#1f3b63",
    "PLOT_LABEL_FILL": "#ffffff",
    "PLOT_ANNOTATION_CURSOR_PEN": "#1769e0",
    "PLOT_ANNOTATION_CURSOR_TIP": "#1e293b",
    "PLOT_HINT_TEXT": "#6b7280",
    "PLOT_HINT_FILL": "#ffffff",
    "PLOT_HINT_EDGE": "#d1d5db",
    "PLOT_SPLIT_HOT": "#2563eb",
    "PLOT_SPLIT_LINE": "#c7d2e2",
    "PLOT_SPLIT_GRIP": "#7b8699",
    "PLOT_PIN_TETHER": "#607892",
    "PLOT_PIN_SINGLE": "#54749d",
    "PLOT_PIN_SELECTED": "#006bea",
    "PLOT_PIN_LABEL_COLLAPSED_FILL": "#F8FAFC",
    "PLOT_PIN_LABEL_COLLAPSED_EDGE": "#AAB7C8",
    "PLOT_PIN_LABEL_COLLAPSED_INK": "#56657A",
    "PLOT_PIN_LABEL_OPEN_FILL": "#E5EFFF",
    "PLOT_PIN_LABEL_OPEN_EDGE": "#6592CF",
    "PLOT_PIN_LABEL_OPEN_INK": "#164878",
    "PLOT_PIN_LABEL_ACTIVE_FILL": "#2167C7",
    "PLOT_PIN_LABEL_ACTIVE_EDGE": "#174D98",
    "PLOT_PIN_LABEL_ACTIVE_INK": "#FFFFFF",
    "PLOT_PIN_LABEL_ACTIVE_RING": "#D3E2F7",
})
