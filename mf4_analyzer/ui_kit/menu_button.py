"""The one way to give a ``QToolButton`` a drop-down menu.

``style.qss`` styles every ``QToolButton`` with a box model, which hands the
whole control to Qt's stylesheet engine. An undeclared ``::menu-indicator``
then falls back to the base style's arrow, painted in the bottom-right
corner — a large stray "V" next to whatever caret the author typed into the
text. The stylesheet now hides the indicator by default; a caret is opt-in
through the ``menuCaret`` property this module sets, and drawn by QSS from
the combo's down-arrow icon.

``tests/ui/test_menu_button_contract.py`` keeps ``setPopupMode`` and button
``setMenu`` calls inside this module.
Plan: ``docs/analyzer/plans/2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md``.
"""
from __future__ import annotations

from PyQt5.QtWidgets import QMenu, QToolButton, QWidget

from .menus import apply_rounded_menu_chrome

MENU_CARET_PROPERTY = "menuCaret"
CARET_GLYPHS = ("▾", "▼", "⌄")
# 6 px right inset + 12 px caret + 4 px gap to the text (style.qss).
CARET_ROOM_PX = 22
_CARET_ROOM_QSS = f"QToolButton {{ padding-right: {CARET_ROOM_PX}px; }}"


def attach_menu(
    button: QToolButton,
    menu: QMenu | None,
    *,
    caret: bool,
    chrome: bool = True,
) -> QToolButton:
    """Make ``button`` open ``menu`` on press, with or without a caret.

    ``caret=True`` for text buttons whose menu is not otherwise obvious
    (「导出」, 「显示」); ``caret=False`` for icon or glyph buttons that already
    read as "more" (``⋯``, ``≡``, a palette swatch). ``menu`` may be ``None``
    to configure the button before its menu exists; call again with the menu.
    ``chrome`` gives the menu the shared rounded popup shell; pass ``False``
    only for a menu that owns a custom shell.
    """
    text = button.text()
    if any(glyph in text for glyph in CARET_GLYPHS):
        raise ValueError(
            f"menu button text {text!r} types a caret glyph; pass caret=True instead"
        )
    button.setPopupMode(QToolButton.InstantPopup)
    if menu is not None:
        if chrome:
            apply_rounded_menu_chrome(menu)
        button.setMenu(menu)
    value = "true" if caret else "none"
    if button.property(MENU_CARET_PROPERTY) != value:
        button.setProperty(MENU_CARET_PROPERTY, value)
        # Room for the caret. Object-specific rules (``QToolButton#x
        # {padding: 0 5px}``) outrank ``QToolButton[menuCaret="true"]`` and
        # would let the caret sit on the text; a widget's own stylesheet wins
        # regardless of specificity and only overrides this one property.
        own = button.styleSheet()
        if own and own != _CARET_ROOM_QSS:
            raise ValueError(
                f"menu button {button.objectName() or button.text()!r} already has its "
                "own stylesheet; move its rules to the owning QSS fragment"
            )
        button.setStyleSheet(_CARET_ROOM_QSS if caret else "")
        style = button.style()
        if style is not None:
            style.unpolish(button)
            style.polish(button)
        button.updateGeometry()
    return button


def make_menu_button(
    parent: QWidget | None,
    text: str,
    menu: QMenu | None,
    *,
    caret: bool = True,
    object_name: str | None = None,
    chrome: bool = True,
) -> QToolButton:
    """Create a text ``QToolButton`` that opens ``menu`` (see :func:`attach_menu`)."""
    button = QToolButton(parent)
    if object_name:
        button.setObjectName(object_name)
    button.setText(text)
    return attach_menu(button, menu, caret=caret, chrome=chrome)
