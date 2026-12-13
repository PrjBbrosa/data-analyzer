"""Per-fragment QSS color literals — shrink-only ratchet (graphite plan T3).

Every color in a QSS fragment must come from a theme token so the graphite
theme can recolor it. This test freezes how many literal colors each
fragment still carries: 6-digit ``#RRGGBB`` values and ``rgb(``/``rgba(``
calls, after comments are stripped. Plan:
``docs/analyzer/plans/2026-12-13-graphite-dark-theme-plan.md`` §T3; the end
state is every fragment at 0 (an empty table).

THE COUNTS MAY ONLY SHRINK. A fragment that is not listed must carry none,
so a new file or a new literal fails here; move it onto a theme key in
``mf4_analyzer/ui_kit/themes`` instead of raising a number. When a batch
migrates literals, lower (or delete) that fragment's entry in the same change.
"""
from __future__ import annotations

import re

from tests.ui_kit._qss_parse import _source, strip_qss_comments

_HEX6_RE = re.compile(r"(?<![0-9a-fA-F])#[0-9a-fA-F]{6}(?![0-9A-Za-z_-])")
_RGB_CALL_RE = re.compile(r"\brgba?\(")

# T3 end state (2026-12-13): every fragment reads its colors from theme keys,
# so any new HEX or rgba() literal in a fragment fails here.
FROZEN_LITERALS = {}


def fragment_literal_counts() -> dict[str, int]:
    counts = {}
    for fragment in _source["iter_qss_fragments"](manifest=_source["all_qss_fragments"]()):
        body = strip_qss_comments(fragment.text)
        counts[fragment.path] = len(_HEX6_RE.findall(body)) + len(_RGB_CALL_RE.findall(body))
    return counts


def test_fragment_color_literals_may_only_shrink():
    counts = fragment_literal_counts()
    grew = {
        path: (FROZEN_LITERALS.get(path, 0), count)
        for path, count in counts.items()
        if count > FROZEN_LITERALS.get(path, 0)
    }
    assert grew == {}, (
        f"color literals grew (frozen, now): {grew}; use a theme key instead"
    )
    shrank = {
        path: (frozen, counts.get(path, 0))
        for path, frozen in FROZEN_LITERALS.items()
        if counts.get(path, 0) < frozen
    }
    assert shrank == {}, (
        f"color literals shrank (frozen, now): {shrank}; lower FROZEN_LITERALS "
        "to the new counts (delete entries that reach 0)"
    )


def test_counter_sees_hex_and_rgba_but_not_comments_or_object_names():
    sample = (
        "/* #123456 rgba(0,0,0,0) */\n"
        "QWidget#cafeBar { color: #ABCDEF; background: rgba(1, 2, 3, 0.5); "
        "border-color: {{TOKEN}}; }"
    )
    body = strip_qss_comments(sample)
    assert len(_HEX6_RE.findall(body)) == 1
    assert len(_RGB_CALL_RE.findall(body)) == 1
