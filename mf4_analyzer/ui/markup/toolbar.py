"""Toolbar, style popup and icon painting for the markup editor.

Construction only. The builders take the editor explicitly and wire each button
straight to the editor method it drives, so the connect targets stay visible in
one place instead of being buried in a 150-line __init__ tail.

Button creation order, group membership and connect targets are pinned by
``tests/ui/test_markup_toolbar_wiring.py`` -- the inventory is what the user
sees left-to-right, so keep additions in their intended position rather than
appending.
"""
from __future__ import annotations

from functools import partial

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtWidgets import (
    QButtonGroup,
    QGridLayout,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

import qtawesome as qta

from ...ui_kit.menu_button import attach_menu
from ...ui_kit.themed_icon import themed_qta
from ...ui_kit.themes.active import SURFACE_COLORS
from ...ui_kit.theme_paint import theme_text, set_themed_style

# One row per tool: id, the key that selects it, and the tooltip label.
# Tooltips and MarkupEditor.keyPressEvent both read this table. ``select`` is
# V (the key that switches to it); the label's first letter is not the key.
TOOL_SHORTCUTS = (
    ("select", Qt.Key_V, "选择"),
    ("crop", Qt.Key_C, "裁剪"),
    ("arrow", Qt.Key_A, "箭头"),
    ("line", Qt.Key_L, "直线"),
    ("rect", Qt.Key_R, "矩形"),
    ("pen", Qt.Key_P, "画笔"),
    ("text", Qt.Key_T, "文字"),
    ("number", Qt.Key_N, "序号"),
)


def tool_for_key(key: int):
    """Return the tool id ``key`` selects, or None when it is not a tool key."""
    for tool, shortcut, _label in TOOL_SHORTCUTS:
        if shortcut == key:
            return tool
    return None


def tool_tooltip(tool: str) -> str:
    """Tooltip for ``tool``, including the key from ``TOOL_SHORTCUTS``."""
    for tool_id, shortcut, label in TOOL_SHORTCUTS:
        if tool_id == tool:
            letter = QKeySequence(shortcut).toString(QKeySequence.PortableText)
            return f"{label} ({letter})"
    raise KeyError(tool)

_PALETTE = (
    ("红色", "#e53935"),
    ("橙色", "#f97316"),
    ("黄色", "#eab308"),
    ("绿色", "#059669"),
    ("蓝色", "#2563eb"),
    ("黑色", "#111827"),
)

_STROKE_WIDTHS = (2, 4, 6, 8)

# Toolbar chips are standard rectangles; #markupEditorToolbar QSS sets the
# content box so application min-height cannot shrink setFixedSize.
TOOL_BUTTON_SIZE = QSize(36, 36)
TOOL_ICON_SIZE = QSize(18, 18)
STYLE_BUTTON_SIZE = QSize(52, 36)
STYLE_ICON_SIZE = QSize(32, 14)


def _toolbar_chip(
    button: QToolButton,
    *,
    size: QSize = TOOL_BUTTON_SIZE,
    icon_size: QSize = TOOL_ICON_SIZE,
) -> None:
    button.setAutoRaise(True)
    button.setIconSize(icon_size)
    button.setFixedSize(size)


# ---------------------------------------------------------------------------
# Stylesheets
# ---------------------------------------------------------------------------

def compact_tool_button_qss() -> str:
    # Style-popup width chips only. Toolbar tools use style.qss.
    return (
        theme_text("QToolButton {"
        "padding: 0px;"
        "border: 1px solid {{WORKSPACE_MARKUP_COMPACT_EDGE}}; border-radius: 6px;"
        "background: {{SURFACE_PANEL_BG}};"
        "}"
        "QToolButton:hover { background: {{WORKSPACE_MARKUP_COMPACT_HOVER_BG}}; border-color: {{WORKSPACE_MARKUP_COMPACT_HOVER_EDGE}}; }"
        # Selected width: solid accent fill behind the white (contrast) glyph.
        "QToolButton:checked { background: {{WORKSPACE_MARKUP_COMPACT_CHECKED_BG}}; border-color: {{WORKSPACE_MARKUP_COMPACT_CHECKED_EDGE}}; }")
    )


def color_button_qss() -> str:
    # Same rounded chip as the tools; selected swatch gets a blue ring
    # (not a fill) so the colour stays readable.
    return (
        theme_text("QToolButton {"
        "padding: 0px;"
        "border: 1px solid {{WORKSPACE_MARKUP_COLOR_BUTTON_EDGE}}; border-radius: 6px;"
        "background: {{SURFACE_PANEL_BG}};"
        "}"
        "QToolButton:hover { background: {{WORKSPACE_MARKUP_COLOR_BUTTON_HOVER_BG}}; border-color: {{WORKSPACE_MARKUP_COLOR_BUTTON_HOVER_EDGE}}; }"
        "QToolButton:checked { border: 2px solid {{WORKSPACE_MARKUP_COLOR_BUTTON_CHECKED_EDGE}}; background: {{WORKSPACE_MARKUP_COLOR_BUTTON_CHECKED_BG}}; }")
    )


# Icon painting deliberately stays on MarkupEditor. ``_icon_canvas`` reads
# ``icon_device_pixel_ratio`` from the editor module's globals, and
# tests/ui/test_color_swatch_hidpi.py monkeypatches it there to fake a 2x
# screen. Moving the painters here would silently strand that patch -- a
# re-export copies the binding, not the scope -- so the builders below call
# back through ``editor._color_icon`` / ``editor._width_icon`` instead.


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------

def build_toolbar(editor) -> QWidget:
    """Build the editor's toolbar row and register its buttons on ``editor``.

    Sets ``editor._style_button`` and ``editor._tool_buttons`` (and, via
    :func:`build_style_panel`, the colour/width registries) because the editor's
    sync helpers refresh those widgets when the active tool or style changes.
    """
    toolbar = QWidget(editor)
    toolbar.setObjectName("markupEditorToolbar")
    layout = QGridLayout(toolbar)
    layout.setContentsMargins(8, 6, 8, 6)
    layout.setHorizontalSpacing(6)
    layout.setVerticalSpacing(0)

    def make_group(name: str):
        group = QWidget(toolbar)
        group.setObjectName(name)
        group_layout = QHBoxLayout(group)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(4)
        return group, group_layout

    left_group, left_layout = make_group("markupToolbarLeftGroup")
    center_group, center_layout = make_group("markupToolbarCenterGroup")
    right_group, right_layout = make_group("markupToolbarRightGroup")

    close_btn = QToolButton(left_group)
    close_btn.setObjectName("markupCloseButton")
    close_btn.setText("")
    close_btn.setIcon(themed_qta("ph.x", lambda: SURFACE_COLORS["SURFACE_BADGE_TEXT"]))
    close_btn.setToolTip("关闭（有未完成标注时会确认）")
    _toolbar_chip(close_btn)
    close_btn.clicked.connect(editor.request_close)
    left_layout.addWidget(close_btn)

    editor._style_button = QToolButton(center_group)
    editor._style_button.setObjectName("markupStyleButton")
    editor._style_button.setToolTip("样式（颜色 / 线宽） · [ ] 调线宽")
    _toolbar_chip(
        editor._style_button,
        size=STYLE_BUTTON_SIZE,
        icon_size=STYLE_ICON_SIZE,
    )
    style_menu = QMenu(editor._style_button)
    style_menu.setObjectName("markupStyleMenu")
    # Match the rounded-popup shell contract: QSS radius needs a transparent
    # menu window, and macOS needs native frame/shadow disabled so no square
    # backing remains behind the rounded style panel.
    style_menu.setWindowFlags(
        style_menu.windowFlags()
        | Qt.FramelessWindowHint
        | Qt.NoDropShadowWindowHint
    )
    style_menu.setAttribute(Qt.WA_TranslucentBackground, True)
    # Make the menu a transparent shell: the rounded surface lives on the
    # inner panel below. Otherwise the global QMenu rule paints a square
    # white rect (radius 12 > padding) that pokes past the rounded corners.
    style_menu.setStyleSheet(
        "QMenu#markupStyleMenu { background: transparent; border: none; padding: 0px; }"
    )
    style_action = QWidgetAction(style_menu)
    style_action.setDefaultWidget(build_style_panel(editor, style_menu))
    style_menu.addAction(style_action)
    # Icon button: the palette swatch already says "styles"; no caret. The
    # menu owns its transparent shell (above), so no shared chrome either.
    attach_menu(editor._style_button, style_menu, caret=False, chrome=False)
    center_layout.addWidget(editor._style_button)
    editor._refresh_style_button_icon()

    tool_group = QButtonGroup(toolbar)
    tool_group.setExclusive(True)
    editor._tool_buttons = {}
    for tool in editor.TOOLS:
        active = tool == editor._tool
        button = QToolButton(center_group)
        button.setText("")
        button.setIcon(editor._tool_icon(tool, active))
        button.setToolTip(tool_tooltip(tool))
        button.setObjectName(f"markupTool_{tool}")
        button.setCheckable(True)
        _toolbar_chip(button)
        button.clicked.connect(
            lambda checked=False, name=tool: editor.set_tool(name)
        )
        if active:
            button.setChecked(True)
        tool_group.addButton(button)
        center_layout.addWidget(button)
        editor._tool_buttons[tool] = button

    undo_btn = QToolButton(center_group)
    undo_btn.setObjectName("markupUndoButton")
    undo_btn.setText("")
    undo_btn.setIcon(themed_qta("ph.arrow-counter-clockwise", lambda: SURFACE_COLORS["SURFACE_SECONDARY_TEXT"]))
    undo_btn.setToolTip("撤销 (Ctrl+Z)")
    _toolbar_chip(undo_btn)
    undo_btn.clicked.connect(editor._undo_stack.undo)
    center_layout.addWidget(undo_btn)

    redo_btn = QToolButton(center_group)
    redo_btn.setObjectName("markupRedoButton")
    redo_btn.setText("")
    redo_btn.setIcon(themed_qta("ph.arrow-clockwise", lambda: SURFACE_COLORS["SURFACE_SECONDARY_TEXT"]))
    redo_btn.setToolTip("重做 (Ctrl+Y)")
    _toolbar_chip(redo_btn)
    redo_btn.clicked.connect(editor._undo_stack.redo)
    center_layout.addWidget(redo_btn)

    save_btn = QPushButton("保存", right_group)
    save_btn.setObjectName("markupSaveButton")
    save_btn.clicked.connect(editor.save_result)
    right_layout.addWidget(save_btn)

    done_btn = QPushButton("完成复制", right_group)
    done_btn.setObjectName("markupDoneButton")
    done_btn.setProperty("variant", "primary")
    set_themed_style(done_btn, "QPushButton#markupDoneButton {"
        "background: {{WORKSPACE_MARKUP_DONE_BUTTON_BG}}; color: {{WORKSPACE_MARKUP_DONE_BUTTON_TEXT}}; border: none;"
        "border-radius: 6px; padding: 6px 14px; font-weight: 600;"
        "}"
        "QPushButton#markupDoneButton:hover { background: {{WORKSPACE_MARKUP_DONE_BUTTON_HOVER_BG}}; }")
    done_btn.clicked.connect(editor.finish_and_copy)
    right_layout.addWidget(done_btn)

    layout.addWidget(left_group, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)
    layout.addWidget(center_group, 0, 1, Qt.AlignCenter)
    layout.addWidget(right_group, 0, 2, Qt.AlignRight | Qt.AlignVCenter)
    layout.setColumnStretch(0, 1)
    layout.setColumnStretch(1, 0)
    layout.setColumnStretch(2, 1)
    return toolbar


def build_style_panel(editor, menu) -> QWidget:
    """Build the colour/width panel shown inside the style button's popup.

    Registers ``editor._color_buttons`` / ``editor._width_buttons`` so
    ``_sync_style_panel`` can tick the active choices.
    """
    panel = QWidget()
    panel.setObjectName("markupStylePanel")
    # The panel is the only visible surface inside the transparent menu
    # shell, so it carries the rounded background/border itself.
    panel.setAttribute(Qt.WA_StyledBackground, True)
    set_themed_style(panel, "QWidget#markupStylePanel {"
        "background: {{SURFACE_PANEL_BG}};"
        "border: 1px solid {{WORKSPACE_MARKUP_STYLE_PANEL_EDGE}};"
        "border-radius: 10px;"
        "}")
    outer = QVBoxLayout(panel)
    outer.setContentsMargins(12, 10, 12, 12)
    outer.setSpacing(8)

    editor._color_buttons = {}
    color_row = QHBoxLayout()
    color_row.setSpacing(8)
    for name, color in _PALETTE:
        button = QToolButton(panel)
        button.setObjectName(f"markupColor_{color[1:]}")
        button.setIcon(editor._color_icon(QColor(color)))
        button.setIconSize(QSize(18, 18))
        button.setToolTip(name)
        button.setAutoRaise(True)
        button.setCheckable(True)
        button.setFixedSize(QSize(30, 30))
        set_themed_style(button, color_button_qss)
        button.clicked.connect(
            lambda checked=False, c=color, m=menu: (
                editor.set_color(QColor(c)),
                m.hide(),
            )
        )
        color_row.addWidget(button)
        editor._color_buttons[color.lower()] = button
    more_colors = QPushButton("更多颜色…", panel)
    more_colors.setObjectName("markupMoreColorsButton")
    more_colors.setToolTip("更多颜色…")
    more_colors.clicked.connect(partial(_choose_more_color, editor, menu))
    color_row.addWidget(more_colors)
    outer.addLayout(color_row)

    editor._width_buttons = {}
    width_row = QHBoxLayout()
    width_row.setSpacing(8)
    for width in _STROKE_WIDTHS:
        button = QToolButton(panel)
        button.setObjectName(f"markupWidth_{width}")
        button.setIcon(editor._width_icon(width))
        button.setIconSize(QSize(24, 18))
        button.setToolTip(f"{width}px")
        button.setAutoRaise(True)
        button.setCheckable(True)
        button.setFixedSize(QSize(34, 30))
        set_themed_style(button, compact_tool_button_qss)
        button.clicked.connect(
            lambda checked=False, w=width, m=menu: (
                editor.set_stroke_width(w),
                m.hide(),
            )
        )
        width_row.addWidget(button)
        editor._width_buttons[width] = button
    outer.addLayout(width_row)
    editor._sync_style_panel()
    return panel


def _choose_more_color(editor, menu, _checked=False) -> None:
    menu.hide()
    editor.choose_custom_color()
