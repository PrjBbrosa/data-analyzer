"""Rendered application stylesheet must parse — whole-sheet death guard.

One malformed declaration (e.g. an unquoted ``qproperty-alignment: A | B``)
makes Qt drop the ENTIRE application stylesheet: every widget silently falls
back to platform-default chrome (grey fills gone, text colors gone, default
rounded buttons). Unit suites never catch it because Qt parses the app sheet
lazily — only when a live widget gets polished — and most tests style widgets
directly. This guard renders ``style.qss`` exactly like
``ui_kit.stylesheet.load_stylesheet`` and forces an eager parse against a real
widget. Red here means a syntax error in the template or a token, not a
styling decision.
"""
from __future__ import annotations

import pytest
from PyQt5.QtCore import QCoreApplication, QEvent, qInstallMessageHandler, qWarning
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.ui_kit.icons import QSS_ICON_KEYS
from mf4_analyzer.ui_kit.qss_source import read_qss_template
from mf4_analyzer.ui_kit.stylesheet import render_application_qss


def _rendered_sheet(theme=None) -> str:
    # Every theme has the same keys, so the active values render any theme's
    # manifest (its overlays included) for a syntax check.
    dummy_icons = {name: "/nonexistent/guard-dummy.png" for name in QSS_ICON_KEYS}
    return render_application_qss(read_qss_template(theme), dummy_icons)


@pytest.mark.parametrize("theme", [None, "graphite"])
def test_rendered_stylesheet_has_no_leftover_placeholders(theme):
    rendered = _rendered_sheet(theme)
    assert "{{" not in rendered and "}}" not in rendered, (
        "unresolved {{TOKEN}} left in rendered style.qss — it would fail the "
        "whole application stylesheet parse"
    )


def _assert_rendered_stylesheet_parses_with_a_live_widget(qapp, sheet):
    messages: list[str] = []
    previous_handler = qInstallMessageHandler(
        lambda _mode, _ctx, text: messages.append(text)
    )
    old_sheet = qapp.styleSheet()
    probe = QWidget()
    try:
        probe.show()  # a polished widget forces the otherwise-lazy parse
        qapp.setStyleSheet(sheet)
        qapp.processEvents()
        parse_errors = [m for m in messages if "parse" in m.lower()]
        assert parse_errors == [], (
            "application stylesheet failed to parse — every widget would "
            f"fall back to platform defaults: {parse_errors}"
        )
    finally:
        qInstallMessageHandler(previous_handler)
        qapp.setStyleSheet(old_sheet)
        probe.close()
        probe.deleteLater()
        QCoreApplication.sendPostedEvents(probe, QEvent.DeferredDelete)


@pytest.mark.parametrize("theme", [None, "graphite"])
def test_rendered_stylesheet_parses_with_a_live_widget(qapp, theme):
    _assert_rendered_stylesheet_parses_with_a_live_widget(qapp, _rendered_sheet(theme))


def test_live_stylesheet_parse_keeps_preexisting_qt_message_handler(qapp):
    received: list[str] = []

    def preceding_handler(_mode, _context, text):
        received.append(text)

    original_handler = qInstallMessageHandler(preceding_handler)
    try:
        _assert_rendered_stylesheet_parses_with_a_live_widget(qapp, _rendered_sheet())
        received.clear()  # Ignore unrelated offscreen layout messages.
        qWarning("stylesheet-parse-handler-survives")
        assert received == ["stylesheet-parse-handler-survives"]
    finally:
        qInstallMessageHandler(original_handler)


def test_real_qt_polish_rejects_a_broken_rule(qapp):
    previous = qapp.styleSheet()
    with pytest.raises(AssertionError, match="failed to parse"):
        _assert_rendered_stylesheet_parses_with_a_live_widget(
            qapp, _rendered_sheet() + "QWidget { qproperty-alignment: AlignVCenter | AlignLeft; }"
        )
    assert qapp.styleSheet() == previous
