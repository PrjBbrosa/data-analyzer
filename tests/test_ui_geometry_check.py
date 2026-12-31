"""M0 geometry gate: exercise actual QWidget paths without opening MainWindow."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PyQt5.QtWidgets import QLabel, QWidget

from scripts.check_ui_geometry import widget_rects
from scripts.ui_geometry_compare import compare

SCENE = "precision_light-1440x900/main-time-default"
LABEL = "QWidget#root[0]/QLabel#value[1]"


def _write(directory, widgets, **overrides):
    manifest = {
        "platform": "offscreen", "draft": True,
        "scenes": {SCENE: {"png": "scene.png", "dpr": 1.0, "widgets": widgets}},
        **overrides,
    }
    directory.mkdir(exist_ok=True)
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def _allow(tmp_path, **entry):
    path = tmp_path / "allow.json"
    rule = {"path": "*/QLabel#value[1]", "reason": "test", **entry}
    path.write_text(json.dumps([rule]), encoding="utf-8")
    return path


@pytest.fixture
def sample(qtbot, tmp_path):
    root = QWidget()
    qtbot.addWidget(root)
    root.setObjectName("root")
    root.resize(180, 90)
    for y in (10, 40):
        label = QLabel("value", root)
        label.setObjectName("value")
        label.setGeometry(10, y, 80, 20)
    root.show()
    before = _write(tmp_path / "before", widget_rects(root))

    def capture():
        return _write(tmp_path / "after", widget_rects(root))

    return before, label, capture


def test_capture_is_stable_and_ignores_display_text(sample):
    before, label, capture = sample
    assert compare(before, capture()) == 0
    label.setText("different")
    assert compare(before, capture()) == 0
    assert widget_rects(label.parentWidget())[LABEL] == [10, 40, 80, 20]


@pytest.mark.parametrize(("x", "y", "h", "expected"), [
    (1, 0, 0, "moved"), (0, 0, 1, "resized"), (1, 0, 1, "both"),
])
def test_one_pixel_drift(sample, capsys, x, y, h, expected):
    before, label, capture = sample
    label.setGeometry(10 + x, 40 + y, 80, 20 + h)
    assert compare(before, capture()) == 1
    report = capsys.readouterr().out
    assert SCENE in report and LABEL in report
    assert ("moved" in report) == (expected != "resized")
    assert ("resized" in report) == (expected != "moved")


@pytest.mark.parametrize(("dx", "dy", "result"), [
    (0, 4, 0), (0, -4, 0), (0, 5, 1), (1, 4, 1), (1, 0, 1),
])
def test_limits_apply_to_each_axis(sample, tmp_path, dx, dy, result):
    before, label, capture = sample
    label.move(10 + dx, 40 + dy)
    assert compare(before, capture(), _allow(tmp_path, max={"y": 4})) == result


def test_unmatched_rule_fails(sample, tmp_path):
    before, _, capture = sample
    assert compare(before, capture(), _allow(tmp_path, path="*/Missing#[0]", max={"y": 1})) == 1


def test_allowance_is_scoped_to_scene_and_sibling(sample, tmp_path):
    before, label, capture = sample
    label.move(10, 44)
    after = capture()
    assert compare(before, after, _allow(tmp_path, scene="*/main-time-*", max={"y": 4})) == 0
    assert compare(before, after, _allow(tmp_path, scene="*/main-fft-*", max={"y": 4})) == 1
    assert compare(before, after, _allow(tmp_path, path="*/QLabel#value[0]", max={"y": 4})) == 1


@pytest.mark.parametrize("entry", [
    {"max": {"y": 1}, "reason": " "}, {"max": {"height": 4}},
    {"max": {"y": True}}, {"change": "removed", "max": {"y": 4}},
])
def test_invalid_allowance_fails(sample, tmp_path, entry):
    before, _, capture = sample
    with pytest.raises(ValueError, match="invalid allowance"):
        compare(before, capture(), _allow(tmp_path, **entry))


@pytest.mark.parametrize("change", ["added", "removed"])
def test_presence_change_requires_explicit_permission(sample, tmp_path, change):
    before, label, capture = sample
    label.hide()
    after = capture()
    if change == "added":
        before, after = after, before
    assert compare(before, after) == 1
    assert compare(before, after, _allow(tmp_path, max={"y": 99})) == 1
    assert compare(before, after, _allow(tmp_path, change=change)) == 0


@pytest.mark.parametrize("override", [
    {"platform": "cocoa", "draft": False}, {"scenes": {}},
    {"scenes": {"other": {"dpr": 1, "widgets": {LABEL: [0, 0, 1, 1]}}}},
    {"scenes": {SCENE: {"dpr": 2, "widgets": {LABEL: [0, 0, 1, 1]}}}},
    {"scenes": {SCENE: {"dpr": 1, "widgets": {}}}},
])
def test_incompatible_manifests_never_pass(tmp_path, override):
    widgets = {LABEL: [0, 0, 1, 1]}
    before = _write(tmp_path / "before", widgets)
    after = _write(tmp_path / "after", widgets, **override)
    with pytest.raises(ValueError):
        compare(before, after)


def test_capture_refuses_docs():
    repo = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "scripts/check_ui_geometry.py", "capture",
         "--out", "docs/ui-geometry-forbidden", "--offscreen"],
        cwd=repo, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert "refusing" in result.stderr and "docs" in result.stderr


def test_capture_blocks_accidental_clicks_and_typing(qapp, qtbot):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QLineEdit, QPushButton
    from scripts.check_ui_geometry import _block_input

    button = QPushButton("toggle")
    button.setCheckable(True)
    edit = QLineEdit()
    for widget in (button, edit):
        qtbot.addWidget(widget)
        widget.show()
    blocker = _block_input(qapp)
    try:
        qtbot.mouseClick(button, Qt.LeftButton)
        qtbot.keyClicks(edit, "a")
        assert not button.isChecked() and not edit.text()
    finally:
        qapp.removeEventFilter(blocker)
        blocker.deleteLater()
    qtbot.mouseClick(button, Qt.LeftButton)
    qtbot.keyClicks(edit, "a")
    assert button.isChecked() and edit.text() == "a"
