"""Destroyed hooks must stay callable while their object is garbage collected."""
from __future__ import annotations

import ast
import gc
from pathlib import Path

from PyQt5 import sip
from PyQt5.QtCore import QObject

from mf4_analyzer.ui_kit import qt_lifecycle

ROOT = Path(__file__).resolve().parents[2] / "mf4_analyzer"


def test_hook_runs_once_when_qt_deletes_the_object(qapp):
    calls = []
    before = set(qt_lifecycle._destroyed_hooks)
    obj = QObject()
    qt_lifecycle.on_destroyed(obj, lambda: calls.append("gone"))
    # Only a module-level reference keeps the hook out of a collected cycle.
    assert len(qt_lifecycle._destroyed_hooks - before) == 1

    sip.delete(obj)

    assert calls == ["gone"]
    assert qt_lifecycle._destroyed_hooks == before


def test_hook_is_released_when_the_wrapper_is_collected_first(qapp):
    before = set(qt_lifecycle._destroyed_hooks)
    obj = QObject()
    obj.cycle = {"obj": obj}
    qt_lifecycle.on_destroyed(obj, lambda: None)

    del obj
    gc.collect()

    assert qt_lifecycle._destroyed_hooks == before


def _is_destroyed_connect(node):
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute) and node.func.attr == "connect"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "destroyed"
    )


def _is_partial(node):
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return getattr(func, "id", getattr(func, "attr", None)) == "partial"


def _direct_partials(source):
    return [
        node.lineno for node in ast.walk(ast.parse(source))
        if _is_destroyed_connect(node) and any(map(_is_partial, node.args))
    ]


def test_no_partial_is_connected_to_destroyed_directly():
    assert _direct_partials("w.destroyed.connect(partial(f, 1))") == [1]
    found = [
        f"{path.relative_to(ROOT)}:{line}"
        for path in sorted(ROOT.rglob("*.py"))
        for line in _direct_partials(path.read_text(encoding="utf-8"))
    ]
    assert not found, f"use ui_kit.qt_lifecycle.on_destroyed instead: {found}"
