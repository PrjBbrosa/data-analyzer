"""Role colors are split so graphite can tune each role on its own.

Spec: docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md §3.2 (T2.5
role table) and §3.6. Precision Light keeps the shared values byte for byte;
these tests prove the keys are separate *consumers*, so a substitute color
for one role cannot leak into another.
"""
from __future__ import annotations

from pathlib import Path
import re
from types import MappingProxyType

import pytest

from mf4_analyzer.ui_kit import control_style, qss_source
from mf4_analyzer.ui_kit.control_style import (
    CONTROL_QSS_TOKENS,
    CONTROL_THEME_COLORS,
    mix_hex_colors,
    parse_qss_rgba,
)
from mf4_analyzer.ui_kit.qss_source import (
    QSS_MANIFEST,
    QSS_THEME_OVERLAYS,
    QssSourceError,
    all_qss_fragments,
    iter_qss_fragments,
    merge_qss_values,
    qss_manifest,
    read_qss_template,
)
from mf4_analyzer.ui_kit.stylesheet import render_application_qss
from mf4_analyzer.ui_kit.themes import active


REPO = Path(__file__).resolve().parents[2]
_TOKEN = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_BLOCK = re.compile(r"([^{}]+)\{([^{}]*)\}", re.S)


def _consumers(template: str) -> dict[str, set[str]]:
    """Map each token to the normalized selectors whose bodies read it."""
    text = _TOKEN.sub(lambda m: f"@{m.group(1)}@", _COMMENT.sub("", template))
    found: dict[str, set[str]] = {}
    for match in _BLOCK.finditer(text):
        selectors = {" ".join(s.split()) for s in match.group(1).split(",") if s.strip()}
        for key in re.findall(r"@([A-Z0-9_]+)@", match.group(2)):
            found.setdefault(key, set()).update(selectors)
    return found


BASE = _consumers(read_qss_template())
GRAPHITE = _consumers(read_qss_template("graphite"))

_PRIMARY = ('role="primary"', 'messageBoxRole="primary"')
ROLE_SCOPES = {
    # key prefix -> every consuming selector must contain one of these.
    "CONTROL_PRIMARY_": _PRIMARY,
    "CONTROL_OPEN_": ("#toolbarOpenMain", "#toolbarOpenCaret"),
    "CONTROL_FOCUS_LINE": (":focus",),
    "CONTROL_TEXT_SELECTION_": ("QLineEdit", "QComboBox", "QSpinBox", "QDoubleSpinBox"),
    "CONTROL_ITEM_SELECTED_": ("::item",),
    "CONTROL_CHECK": ("::indicator",),
    "CONTROL_PROGRESS_CHUNK": ("::chunk",),
    "MENU_": ("QMenu",),
}

AREA_PREFIXES = ("WORKSPACE_", "BATCH_", "DIALOG_", "ULTRAVIEW_", "COCKPIT_")

# Python sources outside the theme modules: from T4 on, area keys may be read by
# painted widgets and local style strings ("KEY", 'KEY' or a {{KEY}} template).
PYTHON = "\n".join(
    path.read_text(encoding="utf-8")
    for path in (REPO / "mf4_analyzer").rglob("*.py")
    if "themes" not in path.parts
)


def _python_consumes(key):
    return any(form in PYTHON for form in (f'"{key}"', f"'{key}'", "{{" + key + "}}"))


def _scope(key):
    for prefix, markers in ROLE_SCOPES.items():
        if key.startswith(prefix):
            return markers
    return None


@pytest.mark.parametrize("key", sorted({*active.CONTROL_ROLE_COLORS, *active.QSS_ALPHA_COLORS}))
def test_each_role_key_reaches_only_its_own_role(key):
    markers = _scope(key)
    selectors = BASE.get(key, set()) | GRAPHITE.get(key, set())
    if markers is None and key.startswith(AREA_PREFIXES):
        # Area keys name one component each (WORKSPACE_TOAST_ACTION_...); they
        # are not shared roles, so they only need a consumer: a QSS rule (T3)
        # or a painted widget / local style string (T4).
        assert selectors or _python_consumes(key), f"{key} has no consumer"
        return
    if markers is None:
        assert key.startswith("CONTROL_SWITCH_"), f"{key} has no declared role scope"
        assert not selectors, f"PillSwitch keys are painted, not QSS: {sorted(selectors)}"
        return
    leaked = sorted(s for s in selectors if not any(marker in s for marker in markers))
    assert leaked == [], f"{key} also colors {leaked}"


def test_shared_accent_no_longer_colors_split_roles():
    """A substitute accent must not move the primary, check, focus or item roles."""
    shared = ("CONTROL_ACCENT", "CONTROL_ACCENT_HI", "CONTROL_ACCENT_STRONG",
              "CONTROL_ACCENT_BORDER", "CONTROL_SURFACE_TOP")
    split = (
        lambda s: any(marker in s for marker in _PRIMARY),
        lambda s: "QCheckBox::indicator" in s,
        lambda s: s.startswith(("QLineEdit:focus", "QComboBox:focus", "QSpinBox:focus",
                                "QDoubleSpinBox:focus")),
        lambda s: s.startswith("QComboBox QAbstractItemView::item"),
        lambda s: s.startswith("QProgressBar#BatchFooterProgress::chunk"),
        lambda s: "#toolbarOpen" in s,
    )
    for key in shared:
        leaked = sorted(s for s in BASE.get(key, ()) if any(test(s) for test in split))
        assert leaked == [], f"{key} still colors {leaked}"


def test_every_role_key_has_a_consumer():
    unused = sorted(
        key for key in (*active.CONTROL_ROLE_COLORS, *active.QSS_ALPHA_COLORS)
        if key not in BASE and key not in GRAPHITE and not _python_consumes(key)
    )
    assert unused == []


# --- graphite overlay ------------------------------------------------------

_COLOR_PROPERTY = re.compile(r"(?:background-|border(?:-(?:top|right|bottom|left))?-|selection-)?color")


def test_overlays_join_only_their_theme_after_the_anchor():
    assert qss_manifest() == qss_manifest("precision_light") == QSS_MANIFEST
    graphite = qss_manifest("graphite")
    for anchor, overlay in QSS_THEME_OVERLAYS["graphite"]:
        assert overlay not in QSS_MANIFEST
        assert graphite.index(overlay) == graphite.index(anchor) + 1
        assert overlay.startswith("themes/graphite/")
    assert set(all_qss_fragments()) == set(QSS_MANIFEST) | {
        overlay for pairs in QSS_THEME_OVERLAYS.values() for _a, overlay in pairs
    }


def test_overlay_without_its_anchor_is_rejected(monkeypatch):
    monkeypatch.setitem(QSS_THEME_OVERLAYS, "graphite", (("missing.qss", "themes/graphite/toolbar_open.qss"),))
    with pytest.raises(QssSourceError, match="overlay anchor missing"):
        qss_manifest("graphite")


def test_overlays_set_colors_only_on_ids_their_anchor_owns():
    fragments = {f.path: f.text for f in iter_qss_fragments(manifest=all_qss_fragments())}
    for pairs in QSS_THEME_OVERLAYS.values():
        for anchor, overlay in pairs:
            text = _COMMENT.sub("", fragments[overlay])
            anchor_text = _COMMENT.sub("", fragments[anchor])
            anchor_ids = set(re.findall(r"#([A-Za-z_]\w*)", anchor_text))
            anchor_types = set(re.findall(r"^([A-Z]\w*)\b", anchor_text, re.M))
            for match in _BLOCK.finditer(_TOKEN.sub("TOKEN", text)):
                ids = set(re.findall(r"#([A-Za-z_]\w*)", match.group(1)))
                if ids:
                    assert ids <= anchor_ids, (overlay, match.group(1).strip())
                else:
                    # An id-less rule may only recolor a widget type the anchor
                    # already styles at the start of one of its selectors.
                    subjects = {s.strip().split(":")[0].split()[0]
                                for s in match.group(1).split(",")}
                    assert subjects <= anchor_types, (overlay, match.group(1).strip())
                for declaration in filter(str.strip, match.group(2).split(";")):
                    prop = declaration.split(":", 1)[0].strip()
                    assert _COLOR_PROPERTY.fullmatch(prop), (overlay, prop)


def test_light_sheet_carries_no_overlay_bytes():
    light = read_qss_template()
    for pairs in QSS_THEME_OVERLAYS.values():
        for _anchor, overlay in pairs:
            text = next(f.text for f in iter_qss_fragments(manifest=(overlay,)))
            assert text not in light


# --- rgba() values ---------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("rgba(255,255,255,0.35)", (255, 255, 255, 89)),
    ("rgba(190, 205, 225, 210)", (190, 205, 225, 210)),
    ("rgba(0, 0, 0, .5)", (0, 0, 0, 128)),
    ("rgba(0, 0, 0, 0)", (0, 0, 0, 0)),
])
def test_qss_rgba_accepts_decimal_and_integer_alpha(text, expected):
    assert parse_qss_rgba(text) == expected


@pytest.mark.parametrize("text", [
    "#ffffff", "rgb(1, 2, 3)", "rgba(1, 2, 3)", "rgba(256, 0, 0, 1)",
    "rgba(0, 0, 0, 256)", "rgba(0, 0, 0, 1.5)", "rgba(0, 0, 0, -1)", "rgba(0,0,0,0.3",
])
def test_qss_rgba_rejects_malformed_values(text):
    with pytest.raises(ValueError):
        parse_qss_rgba(text)


def test_alpha_group_is_validated_by_key():
    with pytest.raises(ValueError, match="MENU_PANEL_TINT"):
        control_style._checked_alpha_group(MappingProxyType({"MENU_PANEL_TINT": "rgba(1, 2, 3)"}))


def test_alpha_values_stay_out_of_hex_helpers():
    assert not set(active.QSS_ALPHA_COLORS) & set(CONTROL_THEME_COLORS)
    assert set(active.QSS_ALPHA_COLORS) <= set(CONTROL_QSS_TOKENS)
    with pytest.raises(ValueError):
        mix_hex_colors(active.QSS_ALPHA_COLORS["MENU_PANEL_TINT"], "#000000", 0.5)


def test_alpha_key_collision_and_missing_alpha_key_fail_loudly():
    with pytest.raises(QssSourceError, match="duplicate token MENU_PANEL_TINT"):
        merge_qss_values(active.QSS_ALPHA_COLORS, {"MENU_PANEL_TINT": "#ffffff"})
    with pytest.raises(QssSourceError, match="MENU_MISSING_TINT"):
        render_application_qss("QMenu { background-color: {{MENU_MISSING_TINT}}; }", {})


# --- hand-painted roles ----------------------------------------------------

_SENTINEL = "#010203"


def _substituted(key):
    return MappingProxyType({**CONTROL_THEME_COLORS, key: _SENTINEL})


def _names(colors):
    return {color.name() for color in colors}


@pytest.mark.parametrize("key, expect", [
    ("CONTROL_ACCENT", False), ("CONTROL_ACCENT_HI", False), ("CONTROL_SURFACE_TOP", False),
    ("CONTROL_SWITCH_ON_BG", True), ("CONTROL_SWITCH_KNOB_ON", True),
])
def test_pill_switch_on_ink_reads_switch_keys(qtbot, monkeypatch, key, expect):
    from mf4_analyzer.ui.widgets import pill_switch

    monkeypatch.setattr(pill_switch, "CONTROL_THEME_COLORS", _substituted(key))
    switch = pill_switch.PillSwitch()
    qtbot.addWidget(switch)
    assert (_SENTINEL in _names(switch._enabled_ink(True))) is expect


def test_pill_switch_off_knob_is_separate_from_on_knob(qtbot, monkeypatch):
    from mf4_analyzer.ui.widgets import pill_switch

    monkeypatch.setattr(pill_switch, "CONTROL_THEME_COLORS", _substituted("CONTROL_SWITCH_KNOB_OFF"))
    switch = pill_switch.PillSwitch()
    qtbot.addWidget(switch)
    assert _SENTINEL in _names(switch._enabled_ink(False))
    assert _SENTINEL not in _names(switch._enabled_ink(True))


@pytest.mark.parametrize("key, expect", [
    ("CONTROL_ACCENT", False), ("CONTROL_SURFACE_TOP", False),
    ("CONTROL_PRIMARY_BG", True), ("CONTROL_PRIMARY_TEXT", True),
])
def test_motion_button_primary_chrome_reads_primary_keys(qapp, monkeypatch, key, expect):
    from mf4_analyzer.ui_kit.widgets import motion_button

    monkeypatch.setattr(motion_button, "CONTROL_THEME_COLORS", _substituted(key))
    chrome = motion_button._build_chrome_table()["primary"]
    inks = {
        color.name()
        for state in ("idle", "hover", "pressed", "checked")
        for color in (chrome[state].fill_top, chrome[state].fill_bottom,
                      chrome[state].border, chrome[state].text)
    }
    assert (_SENTINEL in inks) is expect


def test_check_mark_icon_reads_the_check_mark_role():
    from mf4_analyzer.ui_kit import icons

    spec = {key: color for key, _name, color in icons._arrow_specs()}
    assert spec["ICON_CHECKBOX_CHECKED"] == active.CONTROL_ROLE_COLORS["CONTROL_CHECK_MARK"]
