"""Graphite dark theme values.

Migration placeholder (plan T1–T6): every key borrows its name from the
Precision Light groups and gets one of two flat greys, so any surface that
still shows a light color under ``TRACELAB_THEME=graphite`` is a consumer that
has not been moved onto theme tokens yet. Plan T7 replaces this module with
explicit graphite values; see
``docs/analyzer/specs/2026-12-13-graphite-dark-theme-spec.md`` §3.3.
"""
import re
from types import MappingProxyType

from . import batch, dialogs, import_feedback, precision_light, view_chrome


THEME_NAME = "Graphite"

_INK_KEY = re.compile(r"TEXT|INK|ARROW|TITLE|SUMMARY|LINK|NAME")
_PLACEHOLDER_INK = "#d8d8d8"
_PLACEHOLDER_SURFACE = "#4a4a4a"


def _placeholder(group):
    return MappingProxyType({
        key: _PLACEHOLDER_INK if _INK_KEY.search(key) else _PLACEHOLDER_SURFACE
        for key in group
    })


CONTROL_COLORS = _placeholder(precision_light.CONTROL_COLORS)
SURFACE_COLORS = _placeholder(precision_light.SURFACE_COLORS)
CONTROL_ICON_COLORS = _placeholder(precision_light.CONTROL_ICON_COLORS)
VIEW_CHROME_COLORS = _placeholder(view_chrome.VIEW_CHROME_COLORS)
BATCH_COLORS = _placeholder(batch.BATCH_COLORS)
DBC_COLORS = _placeholder(dialogs.DBC_COLORS)
EXPRESSION_COLORS = _placeholder(dialogs.EXPRESSION_COLORS)
IMPORT_FEEDBACK_COLORS = _placeholder(import_feedback.IMPORT_FEEDBACK_COLORS)
