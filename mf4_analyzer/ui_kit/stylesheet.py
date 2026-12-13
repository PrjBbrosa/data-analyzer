"""Prepare and install the shared Analyzer and Cockpit stylesheet."""
import re

from .app_palette import install_app_palette
from .combo_popup_shell import install_combo_popup_shell
from .control_style import CONTROL_QSS_TOKENS
from .icons import ensure_icon_cache, render_qss_template
from .layout_diagnostics import record_qss_identity
from .message_box_buttons import install_message_box_button_roles
from .qss_source import QssSourceError, locate_qss_token, merge_qss_values, read_qss_template
from .themes.active import APP_PALETTE, THEME_ID
from .ultraview_style import ULTRAVIEW_QSS_TOKENS


_TOKEN_RE = re.compile(r"\{\{([^{}]*)\}\}")


def render_application_qss(template, icon_paths):
    """Resolve registered tokens and report errors before Qt sees the sheet."""
    values = merge_qss_values(CONTROL_QSS_TOKENS, ULTRAVIEW_QSS_TOKENS, icon_paths)
    for match in _TOKEN_RE.finditer(template):
        key = match.group(1)
        if key not in values:
            raise QssSourceError(f"{locate_qss_token(key)}: unknown or unresolved token {key!r}")
    rendered = render_qss_template(template, values)
    if "{{" in rendered or "}}" in rendered:
        key_match = _TOKEN_RE.search(rendered)
        key = key_match.group(1) if key_match else ""
        raise QssSourceError(f"{locate_qss_token(key)}: residual or malformed placeholder {key!r}")
    return rendered


def load_stylesheet(app):
    """Install one complete sheet after QApplication and Fusion are ready."""
    # A dark theme's application palette goes in first, once, so QSS and every
    # corner QSS does not reach start from the same colors; Precision Light
    # installs none (spec §3.5).
    install_app_palette(app, APP_PALETTE)
    # The active theme's overlays join the same single install; there is no
    # second sheet and no widget-local override.
    template = read_qss_template(THEME_ID)
    stylesheet = render_application_qss(template, ensure_icon_cache())
    app.setStyleSheet(stylesheet)
    record_qss_identity(app, template)
    # The QSS above rounds the inner QComboBox list, but the popup's
    # top-level window stays a square, natively shadowed rectangle that
    # leaks behind the rounded corners. Install the shared event filter
    # that gives every combo dropdown — present and future — the
    # translucent rounded shell, so no call site has to remember to.
    install_combo_popup_shell(app)
    # Static QMessageBox helpers build transient boxes; tag their buttons
    # centrally so QSS can style Yes/confirm differently from No/cancel.
    install_message_box_button_roles(app)
