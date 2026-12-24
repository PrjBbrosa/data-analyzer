"""Shared "nothing to show yet" overlay for the analysis canvases.

``PgLineCanvas`` and ``PgHeatmapCanvas`` both need a centred grey label while a
source and parameters are selected but the result cache has not been filled.
The two implementations were byte-identical apart from which PlotItem they hang
the label on (line: the amplitude row of its two-row stack; heatmap: the map),
so the difference is absorbed by a ``viewbox_getter`` callback rather than left
as a fork.

The canvases keep owning ``_empty_hint_item`` / ``_empty_hint_text`` -- several
tests and ``ui/main_window`` read those attributes directly -- so this overlay
writes them back through a small setter pair instead of hiding the state.

Not used by ``canvas.py`` (time domain): its hint is a scene-level item on the
GraphicsLayoutWidget with no reposition-on-range-change, a genuinely different
overlay that this package deliberately leaves alone.
"""
from __future__ import annotations

import pyqtgraph as pg
from PyQt5.QtCore import QPointF

from mf4_analyzer.ui_kit.theme_paint import theme_qcolor
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS


def _hint_fill():
    return theme_qcolor(PLOT_COLORS["PLOT_HINT_FILL"], 220)

# Above every plotted curve/image so the hint is never painted under data that
# happens to still be on the plot when the hint goes up.
_HINT_Z = 1000


def make_hint_item() -> pg.TextItem:
    """Build the centred grey hint label (text filled in by the caller)."""
    hint = pg.TextItem(
        '',
        color=PLOT_COLORS["PLOT_HINT_TEXT"],
        fill=pg.mkBrush(_hint_fill()),
        border=pg.mkPen(PLOT_COLORS["PLOT_HINT_EDGE"], width=1),
        anchor=(0.5, 0.5),
    )
    hint.setZValue(_HINT_Z)
    return hint


STALE_TEXT = "结果已过期，请重新计算"


def _stale_fill():
    return theme_qcolor(PLOT_COLORS["PLOT_STALE_FILL"], 235)


def _reposition_signals(vb):
    return (vb.sigResized, vb.sigRangeChanged)


class EmptyHintOverlay:
    """Show/hide a centred hint label on one ViewBox, following its range.

    ``viewbox_getter`` is called on every operation rather than captured once:
    the canvases build their PlotItems in ``__init__`` but the overlay is
    constructed alongside, and re-reading keeps this correct if a canvas ever
    swaps its plot out.

    ``on_state`` receives ``(item, text)`` after every change so the owning
    canvas can mirror the pair onto itself.
    """

    def __init__(self, *, viewbox_getter, reposition_slot, on_state=None):
        self._viewbox_getter = viewbox_getter
        self._reposition_slot = reposition_slot
        self._on_state = on_state
        self._item = None
        self._text = ''

    @property
    def item(self):
        return self._item

    @property
    def text(self) -> str:
        return self._text

    def _publish(self) -> None:
        if self._on_state is not None:
            self._on_state(self._item, self._text)

    def _make_item(self):
        return make_hint_item()

    def _anchor_point(self, rect):
        return rect.center()

    def show(self, text) -> None:
        self._text = str(text or '')
        # Publish before touching pyqtgraph, matching the original ordering:
        # the canvas's text attribute was assigned on line one of the method.
        self._publish()
        if not self._text:
            self.clear()
            return
        vb = self._viewbox_getter()
        if self._item is None:
            self._item = self._make_item()
        elif self._item.scene() is not None and self._item.toPlainText() != self._text:
            # TextItem's bounds come from its child. Notify the scene while
            # the previous text still defines the parent's bounding rect.
            self._item.prepareGeometryChange()
        self._item.setText(self._text)
        if self._item.scene() is None:
            vb.addItem(self._item, ignoreBounds=True)
        self._item.setVisible(True)
        # Disconnect first: show() is called repeatedly (every cache miss), and
        # without the release each call would add another receiver and every
        # range change would then run the reposition N times.
        for sig in _reposition_signals(vb):
            try:
                sig.disconnect(self._reposition_slot)
            except (TypeError, RuntimeError):
                pass
            try:
                sig.connect(self._reposition_slot)
            except Exception:
                pass
        self._publish()
        self.reposition()

    def refresh_theme(self) -> None:
        if self._item is None:
            return
        self._item.fill = pg.mkBrush(_hint_fill())
        self._item.border = pg.mkPen(PLOT_COLORS["PLOT_HINT_EDGE"], width=1)
        self._item.setColor(PLOT_COLORS["PLOT_HINT_TEXT"])
        self._item.update()

    def reposition(self, *_args) -> None:
        if self._item is None or not self._text:
            return
        try:
            vb = self._viewbox_getter()
            rect = vb.sceneBoundingRect()
            self._item.setPos(vb.mapSceneToView(self._anchor_point(rect)))
        except Exception:
            pass

    def clear(self) -> None:
        self._text = ''
        if self._item is None:
            self._publish()
            return
        vb = self._viewbox_getter()
        for sig in _reposition_signals(vb):
            try:
                sig.disconnect(self._reposition_slot)
            except (TypeError, RuntimeError):
                pass
        try:
            vb.removeItem(self._item)
        except Exception:
            pass
        self._item = None
        self._publish()


class StaleBanner(EmptyHintOverlay):
    """「结果已过期」 at the top centre of a plot that still shows a result.

    pg.TextItem keeps a constant size on screen, so only its position has to
    follow pan, zoom and resize.
    """

    def _make_item(self):
        item = pg.TextItem(
            '',
            color=PLOT_COLORS["PLOT_STALE_TEXT"],
            fill=pg.mkBrush(_stale_fill()),
            border=pg.mkPen(PLOT_COLORS["PLOT_STALE_EDGE"], width=1),
            anchor=(0.5, 0.0),
        )
        item.setZValue(_HINT_Z)
        return item

    def _anchor_point(self, rect):
        return QPointF(rect.center().x(), rect.top() + 8.0)

    def refresh_theme(self) -> None:
        if self._item is None:
            return
        self._item.fill = pg.mkBrush(_stale_fill())
        self._item.border = pg.mkPen(PLOT_COLORS["PLOT_STALE_EDGE"], width=1)
        self._item.setColor(PLOT_COLORS["PLOT_STALE_TEXT"])
        self._item.update()


__all__ = ['STALE_TEXT', 'EmptyHintOverlay', 'StaleBanner', 'make_hint_item']
