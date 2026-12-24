"""Prepare and install the shared Analyzer and Cockpit stylesheet."""
import re
from time import perf_counter

from PyQt5.QtGui import QPalette

from .app_palette import build_app_palette
from .combo_popup_shell import install_combo_popup_shell
from .control_style import CONTROL_QSS_TOKENS
from .icons import ensure_icon_cache, render_qss_template
from .layout_diagnostics import record_qss_identity
from .message_box_buttons import install_message_box_button_roles
from .native_window import install_native_frame
from .qss_source import QssSourceError, locate_qss_token, merge_qss_values, read_qss_template
from .themed_icon import install_icon_defaults
from .themes.active import app_palette, theme_id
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
    # Resolve and validate the sheet before touching the application, so a
    # broken template or icon resource aborts with Qt state unchanged.
    prepared = prepare_stylesheet()
    if not hasattr(app, "_tracelab_fusion_palette"):
        # Precision Light installs no palette; a later switch back to it
        # restores this Fusion palette instead of keeping Graphite's.
        app._tracelab_fusion_palette = QPalette(app.palette())
    install_icon_defaults()
    apply_stylesheet(app, prepared)
    # The QSS above rounds the inner QComboBox list, but the popup's
    # top-level window stays a square, natively shadowed rectangle that
    # leaks behind the rounded corners. Install the shared event filter
    # that gives every combo dropdown — present and future — the
    # translucent rounded shell, so no call site has to remember to.
    install_combo_popup_shell(app)
    # Static QMessageBox helpers build transient boxes; tag their buttons
    # centrally so QSS can style Yes/confirm differently from No/cancel.
    install_message_box_button_roles(app)
    # Title bars and window borders are drawn by the OS, not QSS; theme them
    # too, for the windows that exist and every one shown later.
    install_native_frame(app)


def prepare_stylesheet():
    """Resolve the inputs before mutating the application's Qt state."""
    template = read_qss_template(theme_id())
    palette = app_palette()
    return (template, render_application_qss(template, ensure_icon_cache()),
            build_app_palette(palette) if palette is not None else None)


def apply_stylesheet(app, prepared, *, restore_palette=False, reinstall=False):
    template, stylesheet, palette = prepared
    start = perf_counter()
    if palette is not None:
        app.setPalette(palette)
    elif restore_palette:
        app.setPalette(app._tracelab_fusion_palette)
    palette_end = perf_counter()
    if reinstall:
        # Qt 5 repolishes cached objects and recursively revisits their
        # descendants when replacing a nonempty global sheet. Clearing it
        # first makes Qt use its style installation path instead.
        app.setStyleSheet("")
    clear_end = perf_counter()
    app.setStyleSheet(stylesheet)
    install_end = perf_counter()
    record_qss_identity(app, template)
    return palette_end - start, clear_end - palette_end, install_end - clear_end
