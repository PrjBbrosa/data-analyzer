"""Theme choice is frozen before ui_kit loads, and every theme has the same keys.

Spec: docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md §3.1 / §3.6.
"""
import ast
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from types import MappingProxyType

import pytest

from mf4_analyzer.ui_kit.themes import active, graphite


REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "mf4_analyzer"
CONCRETE_THEMES = ("batch", "dialogs", "import_feedback", "precision_light", "view_chrome", "graphite")
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def _fresh_theme_choice():
    """Load theme_choice as a new module so its freeze state starts empty."""
    spec = importlib.util.spec_from_file_location("_theme_choice_under_test", PACKAGE / "theme_choice.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(code, theme=None):
    env = dict(os.environ, PYTHONPATH=str(REPO), QT_QPA_PLATFORM="offscreen", TMPDIR="/tmp")
    env.pop("TRACELAB_THEME", None)
    if theme is not None:
        env["TRACELAB_THEME"] = theme
    result = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.splitlines()[-1])


def test_choice_defaults_then_freezes(monkeypatch):
    monkeypatch.delenv("TRACELAB_THEME", raising=False)
    choice = _fresh_theme_choice()
    assert choice.active_theme_name() == "precision_light"
    choice.select_theme("precision_light")  # same name after freeze is fine
    with pytest.raises(RuntimeError, match="frozen"):
        choice.select_theme("graphite")


def test_selection_applies_until_first_read(monkeypatch):
    monkeypatch.delenv("TRACELAB_THEME", raising=False)
    choice = _fresh_theme_choice()
    choice.select_theme(None)
    choice.select_theme("graphite")
    assert choice.active_theme_name() == "graphite"


def test_environment_overrides_selection(monkeypatch):
    monkeypatch.setenv("TRACELAB_THEME", "graphite")
    choice = _fresh_theme_choice()
    choice.select_theme("precision_light")
    assert choice.active_theme_name() == "graphite"
    choice.select_theme("precision_light")  # env wins, so no frozen error


def test_unknown_names_warn_and_keep_default(monkeypatch, caplog):
    monkeypatch.setenv("TRACELAB_THEME", "neon")
    choice = _fresh_theme_choice()
    with caplog.at_level(logging.WARNING):
        choice.select_theme("aurora")
        assert choice.active_theme_name() == "precision_light"
    assert "'aurora'" in caplog.text and "'neon'" in caplog.text


def test_preference_round_trip_uses_the_app_settings_store(monkeypatch, tmp_path):
    from PyQt5.QtCore import QSettings

    from mf4_analyzer.ui import recent_files

    choice = _fresh_theme_choice()
    assert (choice.SETTINGS_ORG, choice.SETTINGS_APP) == (recent_files.SETTINGS_ORG, recent_files.SETTINGS_APP)
    path = str(tmp_path / "prefs.ini")
    monkeypatch.setattr(choice, "_settings", lambda: QSettings(path, QSettings.IniFormat))
    assert choice.read_theme_preference() is None
    choice.write_theme_preference("graphite")
    assert choice.read_theme_preference() == "graphite"
    with pytest.raises(ValueError):
        choice.write_theme_preference("aurora")
    QSettings(path, QSettings.IniFormat).setValue(choice.SETTINGS_KEY, "aurora")
    assert choice.read_theme_preference() is None


def test_theme_choice_imports_only_stdlib():
    loaded = _run(
        "import json, sys; import mf4_analyzer.theme_choice;"
        "print(json.dumps(sorted(m for m in sys.modules if m.startswith(('PyQt5', 'mf4_analyzer.ui')))))"
    )
    assert loaded == []


def test_every_theme_provides_the_same_valid_keys():
    themes = {"precision_light": active, "graphite": graphite}
    assert active.THEME_ID == "precision_light"
    for group in active.COLOR_GROUP_NAMES:
        light = getattr(active, group)
        for name, module in themes.items():
            values = getattr(module, group)
            assert isinstance(values, MappingProxyType), (name, group)
            assert set(values) == set(light), (name, group, set(values) ^ set(light))
            bad = {key: value for key, value in values.items() if not HEX.fullmatch(value)}
            assert not bad, (name, group, bad)


@pytest.mark.parametrize("theme", ["precision_light", "graphite"])
def test_each_theme_reaches_controls_icons_and_diagnostics(theme):
    probe = _run(
        "import json\n"
        "from PyQt5.QtWidgets import QApplication\n"
        "app = QApplication([])\n"
        "from mf4_analyzer.ui_kit.themes import active, graphite\n"
        "from mf4_analyzer.ui_kit import control_style, icons, layout_diagnostics, stylesheet\n"
        "from mf4_analyzer.ui_kit.qss_source import read_qss_template\n"
        "stylesheet.render_application_qss(read_qss_template(), {k: 'x' for k in icons.ensure_icon_cache()})\n"
        "print(json.dumps({'id': active.THEME_ID, 'name': layout_diagnostics.THEME_NAME,\n"
        "  'accent': control_style.CONTROL_THEME_COLORS['CONTROL_ACCENT'],\n"
        "  'icon_accent': icons.CONTROL_COLORS['CONTROL_ACCENT'],\n"
        "  'graphite_accent': graphite.CONTROL_COLORS['CONTROL_ACCENT']}))",
        theme=theme,
    )
    assert probe["id"] == theme
    expected = probe["graphite_accent"] if theme == "graphite" else "#1769E0"
    assert probe["accent"] == probe["icon_accent"] == expected
    assert probe["name"] == ("Graphite" if theme == "graphite" else "Precision Light")


COLOR_WORDS = re.compile(
    r"(?:^|_)(BLUE|PALE|DARK|LIGHT|GREY|GRAY|COOL|WARM|RED|GREEN|WHITE|BLACK|AMBER|ORANGE|"
    r"SLATE|NAVY|PURPLE|YELLOW|TEAL|CYAN|PINK)(?:_|$)"
)


def test_theme_keys_name_a_purpose_not_a_color():
    """A key read by two themes must not promise one look (spec §3.2)."""
    from mf4_analyzer.ui_kit.ultraview_style import ULTRAVIEW_QSS_TOKENS

    keys = {key for group in active.COLOR_GROUP_NAMES for key in getattr(active, group)}
    keys |= set(ULTRAVIEW_QSS_TOKENS)
    assert sorted(key for key in keys if COLOR_WORDS.search(key)) == []


def _theme_imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if "themes" in parts:
                tail = parts[parts.index("themes") + 1:]
                if tail and tail[0] in CONCRETE_THEMES:
                    yield node.lineno, node.module
                if not tail:
                    for alias in node.names:
                        if alias.name in CONCRETE_THEMES:
                            yield node.lineno, f"{node.module}.{alias.name}"


def test_consumers_read_colors_only_through_the_active_theme():
    themes_dir = PACKAGE / "ui_kit" / "themes"
    offenders = [
        f"{path.relative_to(REPO)}:{line} {module}"
        for path in sorted(PACKAGE.rglob("*.py"))
        if themes_dir not in path.parents
        for line, module in _theme_imports(path)
    ]
    assert offenders == []


@pytest.mark.parametrize("entry, before", [
    ("mf4_analyzer/app.py", '_import_symbol("ui", "MainWindow")'),
    ("mf4_analyzer/acquisition_ui/__main__.py", "from mf4_analyzer.acquisition_ui.main_window import CockpitMainWindow\n    from mf4_analyzer.ui_kit"),
])
def test_entry_points_select_the_theme_before_loading_the_gui(entry, before):
    text = (REPO / entry).read_text(encoding="utf-8")
    select = text.find("select_theme(read_theme_preference())")
    assert 0 <= select < text.find(before)
