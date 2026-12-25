"""Icons whose colors follow the running theme without per-widget hooks.

A themed icon keeps the factory that built it. Every paint asks the engine
for a pixmap; when the theme changed since the last build, the engine calls
the factory again, so the new colors appear on the repaint that the global
stylesheet reinstall already triggers. Call sites therefore read theme colors
inside the factory, never before it::

    button.setIcon(themed_icon(partial(qta.icon, "mdi.eraser", color=...)))  # wrong: color read now
    button.setIcon(themed_icon(lambda: qta.icon("mdi.eraser", color=_icon_color())))  # right

Pixmaps a caller copies out of an icon (``icon.pixmap(...)`` handed to a
``QLabel``) are snapshots; those owners still need ``refresh_theme``.
"""
from __future__ import annotations

from collections.abc import Callable
from functools import partial

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QIcon, QIconEngine, QPainter, QPixmap

from .themes import active


class _ThemedIconEngine(QIconEngine):
    def __init__(self, factory: Callable[[], QIcon]):
        super().__init__()
        self._factory = factory
        self._epoch = None
        self._icon = QIcon()

    def _current(self) -> QIcon:
        epoch = active.theme_epoch()
        if epoch != self._epoch:
            self._icon = self._factory()
            self._epoch = epoch
        return self._icon

    def paint(self, painter, rect, mode, state):
        self._current().paint(painter, rect, Qt.AlignCenter, mode, state)

    def pixmap(self, size, mode, state):
        # QIcon already scaled the request to physical pixels and assigns
        # the final DPR. A nested pixmap() would apply the scale again.
        result = QPixmap(size)
        if result.isNull():
            return result
        result.fill(Qt.transparent)
        painter = QPainter(result)
        try:
            self.paint(painter, result.rect(), mode, state)
        finally:
            painter.end()
        return result

    def actualSize(self, size, mode, state):
        actual = self._current().actualSize(size, mode, state)
        return actual if actual.isValid() else QSize(size)

    def availableSizes(self, mode=QIcon.Normal, state=QIcon.Off):
        return self._current().availableSizes(mode, state)

    def isNull(self):
        return self._current().isNull()

    def clone(self):
        return _ThemedIconEngine(self._factory)


def themed_icon(factory: Callable[[], QIcon]) -> QIcon:
    """Return an icon rebuilt from ``factory`` whenever the theme changes."""
    return QIcon(_ThemedIconEngine(factory))


def _render_glyph(factory, color):
    return factory(color())


def themed_glyph(factory: Callable[[object], QIcon], color: Callable[[], object]) -> QIcon:
    """``factory(color())`` re-run after each switch, e.g. ``themed_glyph(Icons.export, uv_muted)``.

    ``color`` is the zero-argument getter itself, not its value.
    """
    return themed_icon(partial(_render_glyph, factory, color))


def _render_qta(name, color, options):
    import qtawesome as qta

    return qta.icon(name, color=color(), **options)


def themed_qta(name: str, color: Callable[[], object], **options) -> QIcon:
    """qtawesome glyph whose ``color`` getter is read at paint time."""
    return themed_icon(partial(_render_qta, name, color, options))


def _disabled_ink():
    return active.SURFACE_COLORS["SURFACE_DISABLED_TEXT"]


def install_icon_defaults() -> None:
    """Take the disabled glyph color from the theme instead of the live palette.

    qtawesome otherwise reads ``QPalette.Disabled`` when it first builds a
    glyph and caches the result until exit. Precision Light installs no
    palette of its own, so during a switch away from Graphite macOS still
    reports the dark system palette and every disabled glyph turned white.
    """
    import qtawesome as qta

    qta.set_defaults(color_disabled=_disabled_ink)
