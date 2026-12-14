"""Application QPalette: graphite installs one from its tokens, light none.

Spec: docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md §3.5;
plan T5. Pixel checks run in fresh processes so the active theme and the
application stylesheet are exactly the production ones, and the "bare" views
really have no application QSS on them.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui_kit.app_palette import build_app_palette, install_app_palette
from mf4_analyzer.ui_kit.themes import graphite, precision_light


REPO = Path(__file__).resolve().parents[2]
# Spec §3.5 roles, plus the Disabled group.
SPEC_ROLES = (
    "Window", "Base", "AlternateBase", "Text", "WindowText", "Button", "ButtonText",
    "Highlight", "HighlightedText", "ToolTipBase", "ToolTipText", "PlaceholderText", "Link",
)
GROUPS = ("Active", "Inactive", "Disabled")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _probe(code: str, theme: str | None) -> dict:
    env = dict(os.environ, PYTHONPATH=str(REPO), QT_QPA_PLATFORM="offscreen", TMPDIR="/tmp")
    env.pop("TRACELAB_THEME", None)
    if theme is not None:
        env["TRACELAB_THEME"] = theme
    result = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                            capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_plain_roles_fill_every_group_and_disabled_entries_override(qapp):
    palette = build_app_palette({"Text": "#101112", "Disabled.Text": "#202122", "Base": "#303132"})
    for group in (QPalette.Active, QPalette.Inactive):
        assert palette.color(group, QPalette.Text).name() == "#101112"
    assert palette.color(QPalette.Disabled, QPalette.Text).name() == "#202122"
    assert palette.color(QPalette.Disabled, QPalette.Base).name() == "#303132"


@pytest.mark.parametrize("spec", [{"Wndow": "#101112"}, {"Disabled.Txt": "#101112"},
                                  {"Text": "not-a-color"}])
def test_unknown_roles_and_invalid_colors_raise(qapp, spec):
    with pytest.raises((KeyError, ValueError)):
        build_app_palette(spec)


def test_light_installs_nothing(qapp):
    assert precision_light.APP_PALETTE is None
    assert install_app_palette(qapp, None) is False


def test_graphite_palette_covers_the_spec_roles_and_dims_disabled_text():
    spec = graphite.APP_PALETTE
    assert set(SPEC_ROLES) <= set(spec)
    for role in ("Text", "WindowText", "ButtonText"):
        assert f"Disabled.{role}" in spec and spec[f"Disabled.{role}"] != spec[role]


_ROLES_CODE = """
import json, sys
from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication, QToolTip
app = QApplication([])
app.setStyle("Fusion")
before = {g: {r: QApplication.palette().color(getattr(QPalette, g), getattr(QPalette, r)).name()
              for r in ROLES} for g in GROUPS}
from mf4_analyzer.ui_kit import install_glass_tooltips, load_stylesheet
load_stylesheet(app)
if MODE == "analyzer":
    install_glass_tooltips(app)  # wraps the style; the palette must survive it
after = {g: {r: QApplication.palette().color(getattr(QPalette, g), getattr(QPalette, r)).name()
             for r in ROLES} for g in GROUPS}
tip = {r: QToolTip.palette().color(getattr(QPalette, r)).name() for r in ("ToolTipBase", "ToolTipText")}
print(json.dumps({"before": before, "after": after, "tip": tip}))
"""


def _roles_code(mode: str) -> str:
    return f"ROLES = {SPEC_ROLES!r}\nGROUPS = {GROUPS!r}\nMODE = {mode!r}\n" + _ROLES_CODE


@pytest.mark.parametrize("mode", ["analyzer", "cockpit"])
def test_light_production_palette_is_fusions_own(mode):
    report = _probe(_roles_code(mode), theme=None)
    assert report["after"] == report["before"]


@pytest.mark.parametrize("mode", ["analyzer", "cockpit"])
def test_graphite_production_palette_matches_its_tokens_in_every_group(mode):
    report = _probe(_roles_code(mode), theme="graphite")
    spec = graphite.APP_PALETTE
    for group in GROUPS:
        for role in SPEC_ROLES:
            expected = spec.get(f"{group}.{role}", spec[role])
            assert report["after"][group][role] == expected.lower(), (mode, group, role)
    assert report["tip"] == {"ToolTipBase": spec["ToolTipBase"].lower(),
                             "ToolTipText": spec["ToolTipText"].lower()}


_PIXELS_CODE = """
import json
from PyQt5.QtGui import QStandardItem, QStandardItemModel
from PyQt5.QtWidgets import QApplication, QMenu, QTableView, QTextBrowser
app = QApplication([])
app.setStyle("Fusion")
from mf4_analyzer.ui_kit import install_glass_tooltips, load_stylesheet
from mf4_analyzer.ui_kit.app_palette import install_app_palette
from mf4_analyzer.ui_kit.themes.active import app_palette
if MODE == "bare":
    install_app_palette(app, app_palette())  # no application QSS at all
else:
    load_stylesheet(app)
    install_glass_tooltips(app)
table = QTableView()
model = QStandardItemModel(4, 2)
table.setModel(model)
table.setAlternatingRowColors(True)
table.resize(240, 200)
table.show()
app.processEvents()
view = table.viewport().grab().toImage()
row = table.rowHeight(0)
browser = QTextBrowser()
browser.setHtml('<p style="font-size:40px"><a href="x">&#9608;&#9608;&#9608;&#9608;</a> text</p>')
browser.resize(400, 120)
browser.show()
app.processEvents()
image = browser.viewport().grab().toImage()
counts = {}
for y in range(image.height()):
    for x in range(image.width()):
        name = image.pixelColor(x, y).name()
        counts[name] = counts.get(name, 0) + 1
menu = QMenu()
menu.addAction("Item")
menu.popup(table.mapToGlobal(table.rect().center()))
app.processEvents()
popup = menu.grab().toImage()
fill = {}
for y in range(popup.height()):
    for x in range(popup.width()):
        name = popup.pixelColor(x, y).name()
        fill[name] = fill.get(name, 0) + 1
print(json.dumps({
    "alternate_row": view.pixelColor(30, row + row // 2).name(),
    "browser": sorted(counts, key=counts.get, reverse=True)[:3],
    "menu": max(fill, key=fill.get),
}))
"""


def _luminance(name: str) -> float:
    r, g, b = (int(name[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_graphite_bare_views_paint_from_the_palette():
    spec = {key: value.lower() for key, value in graphite.APP_PALETTE.items()}
    report = _probe("MODE = 'bare'\n" + _PIXELS_CODE, theme="graphite")
    assert report["alternate_row"] == spec["AlternateBase"]
    background, link, text = report["browser"]
    assert (background, link, text) == (spec["Base"], spec["Link"], spec["Text"])
    assert _luminance(report["menu"]) < 0.25, report["menu"]


def test_graphite_production_views_links_and_popups_are_dark():
    spec = {key: value.lower() for key, value in graphite.APP_PALETTE.items()}
    report = _probe("MODE = 'production'\n" + _PIXELS_CODE, theme="graphite")
    background, link, text = report["browser"]
    assert link == spec["Link"] and text == spec["Text"]
    for name in (report["alternate_row"], background, report["menu"]):
        assert _luminance(name) < 0.25, report
