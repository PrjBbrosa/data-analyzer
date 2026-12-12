"""A QSS type rule owns the whole control — declare its native subcontrols.

Qt stylesheets are not CSS: once a bare type rule (``QToolButton {border…}``)
sets box-model properties, Qt's stylesheet engine draws the whole control,
and every subcontrol the sheet does not declare falls back to the base
style's default drawing at a default position. That is how 2026-12-12
shipped three defects at once:

* ``QToolButton::menu-indicator`` — a large "V" in the bottom-right corner
  of every menu button;
* ``QTabBar`` scroll arrows (``QToolButton`` children) — 32 px pills clipped
  by a 24 px tab bar;
* ``QSpinBox::up-button`` / ``::down-button`` — a gutter line, no arrows.

``REQUIRED`` maps each taken-over type to the subcontrol selectors that must
exist; ``FALLBACK_ACCEPTED`` records subcontrols deliberately left to the
base style, with the reason. A taken-over type that owns subcontrols and is
in neither table fails. Both tables may grow; ``REQUIRED`` entries may not
be dropped (``FROZEN_REQUIRED``). Plan: docs/analyzer/plans/
2026-12-12-ui-chrome-native-subcontrol-and-hover-placement-plan.md Task 5.
"""
from __future__ import annotations

import re

from tests.ui_kit._qss_parse import (
    iter_qss_rule_blocks,
    load_style_qss,
    split_selector_list,
)

_BOX_MODEL = re.compile(
    r"(?:^|[;{\s])(?:border(?:-[a-z]+)*|padding(?:-[a-z]+)*|background(?:-color)?"
    r"|min-height|min-width)\s*:",
)

REQUIRED = {
    "QToolButton": (
        "QToolButton::menu-indicator",
        "QTabBar::scroller",
        "QTabBar QToolButton",
    ),
    "QPushButton": ("QPushButton::menu-indicator",),
    "QSpinBox": (
        "QSpinBox::up-button", "QSpinBox::down-button",
        "QSpinBox::up-arrow", "QSpinBox::down-arrow",
    ),
    "QDoubleSpinBox": (
        "QDoubleSpinBox::up-button", "QDoubleSpinBox::down-button",
        "QDoubleSpinBox::up-arrow", "QDoubleSpinBox::down-arrow",
    ),
    "QComboBox": ("QComboBox::drop-down", "QComboBox::down-arrow"),
    "QCheckBox": ("QCheckBox::indicator",),
    "QMenu": ("QMenu::item", "QMenu::separator"),
}
FROZEN_REQUIRED = frozenset({
    "QToolButton", "QPushButton", "QSpinBox", "QDoubleSpinBox", "QComboBox",
    "QCheckBox", "QMenu",
})

# type → (subcontrols left to the base style, why that is acceptable)
FALLBACK_ACCEPTED = {
    "QMenu": (
        ("::indicator", "::right-arrow"),
        "check marks and submenu arrows sit in the gutter ui_kit.menus reserves "
        "(gutter='check'); base-style glyphs, not re-verified on 2026-12-12",
    ),
    "QRadioButton": (
        ("::indicator",),
        "the rule only clears the background; no QRadioButton in the product UI "
        "(2026-12-12 scan)",
    ),
    "QGroupBox": (
        ("::indicator", "::title"),
        "the rule only fills the background; no checkable QGroupBox in the product UI",
    ),
}

# Widget types that own native subcontrols (Qt stylesheet reference).
SUBCONTROL_TYPES = frozenset({
    "QAbstractSpinBox", "QCheckBox", "QComboBox", "QDateEdit", "QDateTimeEdit",
    "QDial", "QDoubleSpinBox", "QGroupBox", "QHeaderView", "QListView",
    "QListWidget", "QMenu", "QProgressBar", "QPushButton", "QRadioButton",
    "QScrollBar", "QSlider", "QSpinBox", "QTabBar", "QTabWidget", "QTableView",
    "QTableWidget", "QTimeEdit", "QToolButton", "QTreeView", "QTreeWidget",
})


def _parse(text: str | None):
    selectors, taken_over, bodies = set(), set(), {}
    for selector_text, body in iter_qss_rule_blocks(text):
        for selector in split_selector_list(selector_text):
            selectors.add(selector)
            bodies.setdefault(selector, []).append(body)
            if re.fullmatch(r"Q[A-Za-z]+", selector) and _BOX_MODEL.search(body):
                taken_over.add(selector)
    return selectors, taken_over, bodies


def coverage_problems(text: str | None = None) -> list[str]:
    selectors, taken_over, _bodies = _parse(text)
    problems = []
    for widget_type in sorted(taken_over & SUBCONTROL_TYPES):
        if widget_type not in REQUIRED and widget_type not in FALLBACK_ACCEPTED:
            problems.append(
                f"{widget_type} is styled by a bare type rule but none of its "
                "subcontrols are declared: add it to REQUIRED (and style.qss) "
                "or FALLBACK_ACCEPTED with a reason"
            )
    for widget_type, required in sorted(REQUIRED.items()):
        if widget_type not in taken_over:
            continue
        for selector in required:
            if selector not in selectors:
                problems.append(f"{widget_type}: missing rule for {selector}")
    return problems


def test_taken_over_types_declare_their_subcontrols():
    assert coverage_problems() == []


def test_required_table_only_grows():
    assert FROZEN_REQUIRED <= set(REQUIRED)


def test_menu_indicator_baseline_paints_nothing():
    """The default for every menu button is no indicator; a caret is opt-in."""
    _selectors, _taken, bodies = _parse(None)
    for selector in ("QToolButton::menu-indicator", "QPushButton::menu-indicator"):
        assert any("image: none" in body for body in bodies.get(selector, ())), selector


def test_missing_subcontrol_rule_is_reported():
    """Sensitivity: dropping the combo drop-down rule must fail the lint."""
    text = load_style_qss()
    stripped = re.sub(r"QComboBox::drop-down\s*\{[^}]*\}", "", text)
    assert stripped != text
    assert "QComboBox: missing rule for QComboBox::drop-down" in coverage_problems(stripped)


def test_undeclared_taken_over_type_is_reported():
    text = load_style_qss() + "\nQSlider { border: 1px solid #dfe5ee; }\n"
    assert any(p.startswith("QSlider is styled") for p in coverage_problems(text))
