"""Answer the 「选择 DBC」 dialog in tests (review plan 2026-12-11 T3).

``stub_dbc_dialog(monkeypatch, window, *answers)`` replaces the window's
``_choose_dbc_for_log`` seam. Each showing takes the next answer:

* ``"first"``: open the first card that can open (what the dialog preselects);
* a list of paths: open that set (a set the user picked or built);
* ``None``: cancel;
* a ``DbcChoice``: returned as is.

Every showing is recorded with the cards it offered, so tests can assert
what the user saw (state, tag, failure text) instead of a message box.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from mf4_analyzer.blf_dbc_choice import DbcChoice


class DbcDialogStub:
    def __init__(self, window, answers):
        self.window = window
        self.answers = list(answers)
        self.calls = []

    def __call__(self, path, summary, candidates, *, note="", selected=None, restoring=False):
        views = self.window._dbc_choice_views(candidates, Path(path).parent)
        # Build everything the real seam builds from the summary, so a
        # summary-shape bug cannot hide behind the stub.
        facts = self.window._dbc_log_facts(summary)
        self.calls.append({"path": Path(path), "views": views, "note": note,
                           "selected": selected, "facts": facts, "restoring": restoring})
        if not self.answers:
            pytest.fail(f"unexpected DBC dialog for {path}: {[v.name for v in views]}")
        answer = self.answers.pop(0)
        if answer is None or isinstance(answer, DbcChoice):
            return answer
        if answer == "first":
            usable = [view for view in views if view.usable]
            assert usable, f"no card could open: {[(v.name, v.state) for v in views]}"
            return DbcChoice("open", usable[0].paths)
        return DbcChoice("open", tuple(str(item) for item in answer))

    def view(self, call_index, name_part):
        """The card of showing ``call_index`` whose files mention ``name_part``."""
        for view in self.calls[call_index]["views"]:
            if any(name_part in Path(path).name for path in view.paths):
                return view
        raise AssertionError(f"no card with {name_part!r} in showing {call_index}")


def stub_dbc_dialog(monkeypatch, window, *answers):
    stub = DbcDialogStub(window, answers)
    monkeypatch.setattr(window, "_choose_dbc_for_log", stub)
    return stub
