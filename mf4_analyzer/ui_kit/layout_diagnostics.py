"""Collect UI layout facts for the existing diagnostics logger.

This module must stay import-safe for ``ui_kit``: no ``mf4_analyzer.ui``
or ``acquisition_ui`` imports. It does not log full business paths or
user document contents. Default emission is a single environment record;
per-control details require an explicit detailed flag or
``TRACELAB_LAYOUT_PROBE=1``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import sys

from PyQt5.QtCore import QT_VERSION_STR, PYQT_VERSION_STR
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication, QPushButton, QWidget

from mf4_analyzer.diagnostics import throttled

from .control_style import CONTROL_THEME_COLORS
from .qss_source import QSS_RESOURCE, merge_qss_values, read_qss_template
from .themes.active import QSS_ALPHA_COLORS, theme_id, theme_name
from .ultraview_style import ULTRAVIEW_PALETTE

try:
    from PyQt5 import sip
except ImportError:  # pragma: no cover
    sip = None


_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")
_QSS_IDENTITY_PROPERTY = "_tracelab_qss_identity"
_ENV_EMITTED = False
_QT_OVERRIDE_KEYS = (
    "QT_ENABLE_HIGHDPI_SCALING",
    "QT_AUTO_SCREEN_SCALE_FACTOR",
    "QT_SCALE_FACTOR",
    "QT_SCALE_FACTOR_ROUNDING_POLICY",
    "QT_FONT_DPI",
    "QT_QPA_PLATFORM",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QT_SCREEN_SCALE_FACTORS",
)


def layout_probe_enabled() -> bool:
    return os.environ.get("TRACELAB_LAYOUT_PROBE") == "1"


def detailed_layout_enabled() -> bool:
    if layout_probe_enabled():
        return True
    return os.environ.get("TRACELAB_LAYOUT_DIAGNOSTICS") == "1"


def _qss_identity(template: str) -> dict[str, str]:
    data = template.encode("utf-8")
    theme_data = json.dumps(
        merge_qss_values(CONTROL_THEME_COLORS, QSS_ALPHA_COLORS, ULTRAVIEW_PALETTE),
        sort_keys=True,
    ).encode("utf-8")
    return {
        "qss_path": QSS_RESOURCE,
        "qss_sha256": hashlib.sha256(data).hexdigest()[:16],
        "qss_bytes": str(len(data)),
        "qss_theme": theme_name(),
        "qss_theme_sha256": hashlib.sha256(theme_data).hexdigest()[:16],
    }


def record_qss_identity(app: QApplication, template: str) -> None:
    app.setProperty(_QSS_IDENTITY_PROPERTY, _qss_identity(template))


def qss_identity() -> dict[str, str]:
    app = QApplication.instance()
    identity = app.property(_QSS_IDENTITY_PROPERTY) if app is not None else None
    return identity if identity is not None else _qss_identity(read_qss_template(theme_id()))


def _alive(widget) -> bool:
    if widget is None:
        return False
    if sip is not None and sip.isdeleted(widget):
        return False
    return True


def _font_facts(font: QFont) -> dict[str, str | int]:
    return {
        "family": font.family(),
        "point_size": int(font.pointSize()),
        "pixel_size": int(font.pixelSize()),
        "weight": int(font.weight()),
        "bold": bool(font.bold()),
    }


def collect_environment_facts(widget: QWidget | None = None) -> dict:
    """Low-frequency environment snapshot. Safe with no widget."""
    app = QApplication.instance()
    facts: dict = {
        "qt": QT_VERSION_STR,
        "pyqt": PYQT_VERSION_STR,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "platform_plugin": "",
        "style": "",
        "font": {},
        "screens": [],
        "qt_overrides": {
            key: os.environ[key] for key in _QT_OVERRIDE_KEYS if key in os.environ
        },
        **qss_identity(),
    }
    if app is None:
        return facts
    try:
        facts["platform_plugin"] = app.platformName()
        style = app.style()
        facts["style"] = style.objectName() if style is not None else ""
        facts["font"] = _font_facts(app.font())
        screens = []
        for screen in app.screens():
            available = screen.availableGeometry()
            screen_facts = {
                "name": screen.name(),
                "dpr": float(screen.devicePixelRatio()),
                "logical_dpi": (float(screen.logicalDotsPerInchX()), float(screen.logicalDotsPerInchY())),
                "available": {
                    "x": available.x(),
                    "y": available.y(),
                    "width": available.width(),
                    "height": available.height(),
                },
            }
            try:
                geometry = screen.geometry()
                screen_facts["geometry"] = {
                    "x": geometry.x(),
                    "y": geometry.y(),
                    "width": geometry.width(),
                    "height": geometry.height(),
                }
            except RuntimeError:
                screen_facts["geometry"] = None
            screens.append(screen_facts)
        facts["screens"] = screens
    except RuntimeError:
        pass
    if widget is not None and _alive(widget):
        facts["widget_object_name"] = widget.objectName()
        facts["widget_class"] = type(widget).__name__
    return facts


def _button_facts(widget: QWidget) -> list[dict]:
    rows = []
    for button in widget.findChildren(QPushButton):
        if not _alive(button):
            continue
        text = button.text()
        metrics = button.fontMetrics()
        text_width = metrics.horizontalAdvance(text.replace("&", ""))
        rows.append({
            "object_name": button.objectName(),
            "label_len": len(text),
            "text_width": int(text_width),
            "width": int(button.width()),
            "height": int(button.height()),
            "role": button.property("messageBoxRole") or button.property("role") or "",
        })
    return rows


def collect_widget_layout_facts(
    widget: QWidget,
    *,
    prompt_id: str | None = None,
) -> dict:
    """Per-widget geometry. ``prompt_id`` is the stable identity, not the copy."""
    if widget is None:
        raise TypeError("widget is required")
    if not _alive(widget):
        raise RuntimeError("widget has been deleted")
    geo = widget.geometry()
    frame = widget.frameGeometry()
    facts = {
        "prompt_id": prompt_id or widget.objectName() or type(widget).__name__,
        "class": type(widget).__name__,
        "object_name": widget.objectName(),
        "visible": bool(widget.isVisible()),
        "client": {
            "x": geo.x(), "y": geo.y(),
            "width": geo.width(), "height": geo.height(),
        },
        "frame": {
            "x": frame.x(), "y": frame.y(),
            "width": frame.width(), "height": frame.height(),
        },
        "min_size": {
            "width": widget.minimumWidth(),
            "height": widget.minimumHeight(),
        },
        "font": _font_facts(widget.font()),
        "buttons": _button_facts(widget),
    }
    return facts


def emit_layout_facts(facts: dict, *, detailed: bool = False, bounded: bool = True) -> None:
    """Log facts. Serialization failure is reported and does not abort.

    ``bounded`` keeps the shared diagnostics throttle. An explicit tool-window
    geometry trace passes ``bounded=False`` so each lifecycle phase is kept.
    """
    if not facts:
        raise TypeError("facts is required")
    if not detailed and not detailed_layout_enabled():
        payload = {
            key: facts[key]
            for key in (
                "qt", "pyqt", "platform_plugin", "style", "font",
                "screens", "qt_overrides", "qss_sha256", "prompt_id",
            )
            if key in facts
        }
        if not payload:
            payload = {"prompt_id": facts.get("prompt_id", "")}
    else:
        payload = facts
    try:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        _LOGGER.warning("layout diagnostics serialization failed: %s", exc)
        return
    if bounded:
        throttled(_LOGGER, "layout_diagnostics", logging.INFO, "layout_diagnostics %s", text)
        return
    _LOGGER.info("layout_diagnostics %s", text)


def warn_untrusted_work_area(
    *,
    screen_name: str,
    dpr: float,
    available: str,
    geometry: str,
    fallback: str,
) -> None:
    """D-W1 warning. Emitted even when the layout-diagnostics switch is off."""
    _LOGGER.warning(
        "untrusted work area screen=%s dpr=%s available=%s geometry=%s fallback=%s",
        screen_name,
        dpr,
        available,
        geometry,
        fallback,
    )


def warn_degenerate_decorated_plan(details: dict) -> None:
    """D-W1 warning. ``details`` is the plan that was refused, not document text."""
    try:
        text = json.dumps(details, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        _LOGGER.warning(
            "degenerate decorated plan refused serialization failed: %s", exc,
        )
        return
    _LOGGER.warning("degenerate decorated plan refused %s", text)


def warn_tool_window_geometry_recovered(
    widget: QWidget,
    *,
    before_width: int,
    before_height: int,
) -> None:
    """D-W1 post-show recovery. The token is literal; facts are environmental."""
    facts: dict = {"event": "tool-window-geometry-recovered"}
    try:
        facts.update(collect_environment_facts(widget))
        facts["before_client"] = {
            "width": int(before_width),
            "height": int(before_height),
        }
        facts["after_client"] = {
            "width": int(widget.width()),
            "height": int(widget.height()),
        }
        facts["minimum"] = {
            "width": int(widget.minimumWidth()),
            "height": int(widget.minimumHeight()),
        }
    except RuntimeError as exc:
        facts["error"] = type(exc).__name__
    try:
        text = json.dumps(facts, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        _LOGGER.warning("tool-window-geometry-recovered serialization failed: %s", exc)
        return
    _LOGGER.warning("tool-window-geometry-recovered %s", text)


def _client_size_facts(widget: QWidget) -> dict:
    facts = {
        "client": {"width": int(widget.width()), "height": int(widget.height())},
        "minimum": {
            "width": int(widget.minimumWidth()),
            "height": int(widget.minimumHeight()),
        },
    }
    try:
        frame = widget.frameGeometry()
        facts["frame"] = {"width": int(frame.width()), "height": int(frame.height())}
    except RuntimeError:
        facts["frame"] = None
    return facts


def note_tool_window_geometry(widget: QWidget, phase: str, *, plan: dict | None = None) -> None:
    """Record one tool-window geometry phase when the layout switch is on.

    The switch is ``TRACELAB_LAYOUT_DIAGNOSTICS=1`` or ``TRACELAB_LAYOUT_PROBE=1``.
    Off means this function does nothing; D-W1 warnings are logged separately.
    """
    if not detailed_layout_enabled():
        return
    if widget is None or not _alive(widget):
        return
    trace = getattr(widget, "_tracelab_tool_geometry_trace", None)
    if not isinstance(trace, dict):
        trace = {"kind": "tool-window-geometry", "sizes": {}}
        widget._tracelab_tool_geometry_trace = trace
    if plan:
        for key, value in plan.items():
            if key == "sizes":
                continue
            trace[key] = value
    trace["phase"] = str(phase)
    sizes = trace.get("sizes")
    if not isinstance(sizes, dict):
        sizes = {}
        trace["sizes"] = sizes
    try:
        sizes[str(phase)] = _client_size_facts(widget)
        trace["environment"] = collect_environment_facts(widget)
    except RuntimeError:
        return
    emit_layout_facts(trace, detailed=True, bounded=False)


def emit_environment_once(widget: QWidget | None = None) -> None:
    global _ENV_EMITTED
    if _ENV_EMITTED:
        return
    _ENV_EMITTED = True
    emit_layout_facts(collect_environment_facts(widget), detailed=False)


def reset_environment_emission_for_tests() -> None:
    global _ENV_EMITTED
    _ENV_EMITTED = False
