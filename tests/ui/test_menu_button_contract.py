"""Menu buttons go through ``ui_kit/menu_button.py`` — AST ratchet, shrink-only.

The 2026-12-12 stray bottom-right "V" came from button menus configured by
hand: ``setPopupMode`` + ``setMenu`` with a caret typed into the text, while
the stylesheet engine painted its own indicator too. The factory owns the
popup mode, the caret (QSS, opt-in) and the menu shell; this module keeps
every button menu inside it.

* ``.setPopupMode(`` may only appear in the factory.
* ``.setMenu(`` may only appear in the factory, or on an action that
  carries a submenu (``QAction.setMenu``) — frozen in ``ACTION_SET_MENU``.
* Caret glyphs typed into button/label text (``setText`` / ``QToolButton`` /
  ``QPushButton`` / ``QLabel`` arguments) are frozen in ``TYPED_CARETS``:
  disclosure toggles and split-button carets that are not menu buttons.

Whitelists may only shrink. Plan: docs/analyzer/plans/
2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md Task 3.
"""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_PACKAGE = _REPO / "mf4_analyzer"
_SCAN_DIRS = ("ui", "acquisition_ui", "ui_kit")
_FACTORY = "ui_kit/menu_button.py"
_CARET_GLYPHS = ("▾", "▼", "⌄")
_TEXT_SINKS = {"setText", "QToolButton", "QPushButton", "QLabel"}

# (file relative to mf4_analyzer/, receiver source) — QAction submenus.
ACTION_SET_MENU = frozenset({
    ("acquisition_ui/main_window/_toolbar_mixin.py", "self._mode_segment_action"),
})

# file → number of caret literals reaching a text sink (not menu buttons).
TYPED_CARETS = {
    # "▾/▸" disclosure toggle of the batch task list header.
    "ui/drawers/batch/task_list.py": 2,
    # Split-button caret: its own button toggles the action list.
    "ui/pg_canvas/context_menu.py": 1,
    # Cockpit selector chip: a QLabel caret inside a QPushButton (no menu).
    "acquisition_ui/main_window/_toolbar_mixin.py": 1,
}


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _caret_literals(node: ast.AST) -> int:
    return sum(
        1 for sub in ast.walk(node)
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
        and any(glyph in sub.value for glyph in _CARET_GLYPHS)
    )


def scan_source(source: str, rel: str):
    """Return (popup_mode_calls, set_menu_receivers, typed_caret_count)."""
    tree = ast.parse(source)
    popup, set_menu, carets = [], [], 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name == "setPopupMode" and isinstance(node.func, ast.Attribute):
            popup.append((rel, node.lineno))
        elif name == "setMenu" and isinstance(node.func, ast.Attribute):
            set_menu.append((rel, ast.unparse(node.func.value), node.lineno))
        if name in _TEXT_SINKS:
            carets += sum(_caret_literals(arg) for arg in node.args)
    return popup, set_menu, carets


def _scan_tree():
    popup, set_menu, carets = [], [], Counter()
    for top in _SCAN_DIRS:
        for path in sorted((_PACKAGE / top).rglob("*.py")):
            rel = path.relative_to(_PACKAGE).as_posix()
            p, s, c = scan_source(path.read_text(encoding="utf-8"), rel)
            popup.extend(p)
            set_menu.extend(s)
            if c:
                carets[rel] = c
    return popup, set_menu, carets


def test_popup_mode_is_only_set_by_the_menu_button_factory():
    popup, _set_menu, _carets = _scan_tree()
    offenders = [hit for hit in popup if hit[0] != _FACTORY]
    assert not offenders, (
        "configure button menus with ui_kit.menu_button.attach_menu / "
        f"make_menu_button, not setPopupMode: {offenders}"
    )


def test_button_menus_are_only_attached_by_the_factory():
    _popup, set_menu, _carets = _scan_tree()
    offenders = [
        hit for hit in set_menu
        if hit[0] != _FACTORY and (hit[0], hit[1]) not in ACTION_SET_MENU
    ]
    assert not offenders, (
        "attach button menus with ui_kit.menu_button.attach_menu; a QAction "
        f"submenu belongs in ACTION_SET_MENU: {offenders}"
    )


def test_action_set_menu_whitelist_only_shrinks():
    _popup, set_menu, _carets = _scan_tree()
    live = {(rel, receiver) for rel, receiver, _line in set_menu}
    stale = ACTION_SET_MENU - live
    assert not stale, f"whitelist entries no longer in the code, remove them: {stale}"


def test_typed_carets_only_shrink():
    _popup, _set_menu, carets = _scan_tree()
    grown = {rel: n for rel, n in carets.items() if n > TYPED_CARETS.get(rel, 0)}
    assert not grown, (
        "caret glyphs typed into button text; a menu button gets its caret "
        f"from attach_menu(caret=True): {grown}"
    )
    shrunk = {rel: n for rel, n in TYPED_CARETS.items() if carets.get(rel, 0) < n}
    assert not shrunk, f"lower TYPED_CARETS to the live count: {shrunk} vs {dict(carets)}"


def test_scanner_flags_hand_configured_menu_buttons():
    """Sensitivity: the scanner is not idle."""
    source = (
        "btn.setPopupMode(QToolButton.InstantPopup)\n"
        "btn.setMenu(menu)\n"
        "btn.setText('导出 ▾')\n"
        "label = QLabel('▼' if open else '▸')\n"
    )
    popup, set_menu, carets = scan_source(source, "ui/x.py")
    assert popup == [("ui/x.py", 1)]
    assert set_menu == [("ui/x.py", "btn", 2)]
    assert carets == 2


def test_scanner_ignores_help_text_that_mentions_a_caret():
    source = "ROW = Entry(gesture='Board 名称 ▾')\n"
    assert scan_source(source, "ui/quickref.py") == ([], [], 0)
