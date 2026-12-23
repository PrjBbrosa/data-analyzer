"""ViewBox subclass used by the pyqtgraph time-domain canvas."""

from __future__ import annotations

from . import _binding  # noqa: F401

import pyqtgraph as pg
from PyQt5.QtCore import Qt

from .context_menu import _localize_pg_context_menu


class _WheelDeltaGraphicsLayoutWidget(pg.GraphicsLayoutWidget):
    """Preserve raw pixel-wheel direction for scene-level ViewBox events."""

    # pyqtgraph 0.14 GraphicsLayoutWidget.__init__ binds these names to the
    # ORIGINAL central layout (``ci``).  Replacing ``ci`` must rebind every
    # one of them or later addPlot/removeItem calls would land on the
    # detached layout.
    _CENTRAL_LAYOUT_PROXIES = (
        "nextRow", "nextCol", "nextColumn", "addPlot", "addViewBox",
        "addItem", "getItem", "addLayout", "addLabel", "removeItem",
        "itemIndex", "clear",
    )

    # Class defaults: GraphicsView.__init__ already runs resizeEvent().
    _owner_canvas = None
    laying_out = False

    def __init__(self, *args, owner_canvas=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._owner_canvas = owner_canvas

    def resizeEvent(self, ev):
        """Tell the canvas once its plots have their final geometry.

        Widgets that follow the plot must move here, before this step paints.
        A 0 ms timer would let the plot paint first and the widget jump after.
        """
        outer = self.laying_out
        self.laying_out = True
        try:
            super().resizeEvent(ev)
            if not outer:
                settled = getattr(self._owner_canvas, "on_plot_layout_settled", None)
                if settled is not None:
                    settled()
        finally:
            self.laying_out = outer

    def replace_central_layout(self):
        """Swap a corrupted central GraphicsLayout for an empty one.

        Used only after GraphicsLayout.clear() was interrupted by its own
        row/item bookkeeping (duplicate cell, ghost entry).  The old layout
        leaves the scene together with every child still parked in it, so
        no stale PlotItem can keep painting.  Margins, spacing and border
        carry over; the view, viewport and scene objects are kept.  Returns
        the detached layout so the caller can drop its last reference.
        """
        old = self.ci
        grid = old.layout
        margins = grid.getContentsMargins()
        spacing = (grid.horizontalSpacing(), grid.verticalSpacing())
        fresh = pg.GraphicsLayout(border=old.border)
        fresh.setContentsMargins(*margins)
        fresh.layout.setHorizontalSpacing(spacing[0])
        fresh.layout.setVerticalSpacing(spacing[1])
        # Rebind before installing: setCentralItem() runs resizeEvent(), and
        # anything reacting to it must already see the new layout.
        self.ci = fresh
        for name in self._CENTRAL_LAYOUT_PROXIES:
            setattr(self, name, getattr(fresh, name))
        outer = self.laying_out
        self.laying_out = True  # An empty layout is no geometry to follow.
        try:
            self.setCentralItem(fresh)
        finally:
            self.laying_out = outer
        return old

    def wheelEvent(self, ev):
        owner = self._owner_canvas
        delta = 0.0
        try:
            angle = ev.angleDelta()
            delta = float(angle.y())
            if delta == 0.0:
                pixel = ev.pixelDelta()
                delta = float(pixel.y())
        except Exception:
            pass
        if owner is not None:
            owner._raw_wheel_delta = delta
        try:
            super().wheelEvent(ev)
        finally:
            if owner is not None:
                owner._raw_wheel_delta = None


class _ModifierWheelViewBox(pg.ViewBox):
    """ViewBox that consults Qt keyboard modifiers on wheel events."""

    def __init__(self, *args, owner_canvas=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._owner_canvas = owner_canvas
        _localize_pg_context_menu(getattr(self, "menu", None))

    def _is_analysis_primary(self):
        plot = getattr(self._owner_canvas, "_plot", None)
        if plot is None:
            plot = getattr(self._owner_canvas, "_plot_amp", None)
        return plot is not None and plot.vb is self

    def linkedViewChanged(self, view, axis):
        """Share exact coordinates between analysis panes, even during layout."""
        if self.linksBlocked or view is None:
            return
        if not (
            isinstance(view, _ModifierWheelViewBox)
            and self._owner_canvas is not view._owner_canvas
            and self._is_analysis_primary() and view._is_analysis_primary()
        ):
            return super().linkedViewChanged(view, axis)

        # pg aligns overlapping plots by pixels. A newly mounted comparison
        # pane may overlap its host at a fraction of the host's final size.
        # Keep pg's two-way link and suppress feedback only to the sender.
        limits = view.viewRange()[axis]
        was_blocked = view.linksBlocked
        view.blockLink(True)
        try:
            setter = self.setXRange if axis == self.XAxis else self.setYRange
            setter(*limits, padding=0)
        finally:
            view.blockLink(was_blocked)

    def raiseContextMenu(self, ev):
        if self._delete_remark_from_context_event(ev):
            return
        menu = self.getMenu(ev)
        if menu is None:
            return
        try:
            self.scene().addParentContextMenus(self, menu, ev)
        except Exception:
            pass
        owner = self._owner_canvas
        if owner is not None and hasattr(owner, "context_menu_requested"):
            owner.context_menu_requested.emit()
        if owner is not None and hasattr(owner, "_redesign_context_menu_for_viewbox"):
            try:
                try:
                    owner._last_rclick_scene_pos = ev.scenePos()
                except Exception:
                    pass
                owner._redesign_context_menu_for_viewbox(self, menu)
            except Exception:
                _localize_pg_context_menu(menu)
        else:
            _localize_pg_context_menu(menu)
        try:
            menu.popup(ev.screenPos().toPoint())
        except Exception:
            pass

    def _delete_remark_from_context_event(self, ev):
        owner = self._owner_canvas
        annotations = getattr(owner, "_annotations", None) if owner is not None else None
        if annotations is None or not getattr(annotations, "enabled", False):
            return False
        try:
            scene_pos = ev.scenePos()
        except Exception:
            scene_pos = None
        owner._last_rclick_scene_pos = scene_pos
        annotations._remove_remark_at(scene_pos)
        return True

    def wheelEvent(self, ev, axis=None):
        owner = self._owner_canvas
        if owner is None:
            super().wheelEvent(ev, axis=axis)
            return
        try:
            delta = float(ev.delta())
            if delta == 0.0:
                delta = float(getattr(owner, "_raw_wheel_delta", 0.0) or 0.0)
            modifiers = ev.modifiers()
            scene_pos = ev.scenePos()
            data_pos = self.mapSceneToView(scene_pos)
            x_pos = float(data_pos.x())
            y_pos = float(data_pos.y())
        except Exception:
            super().wheelEvent(ev, axis=axis)
            return
        consumed = owner._handle_wheel_dispatch(
            delta=delta, modifiers=modifiers, x_pos=x_pos, y_pos=y_pos,
            view_box=self, scene_pos=scene_pos, axis=axis,
        )
        if consumed:
            ev.accept()
        else:
            super().wheelEvent(ev, axis=axis)

    def cancel_box_zoom(self):
        """Close an open rubber band without zooming; False if none is open."""
        if not self.rbScaleBox.isVisible():
            return False
        self.rbScaleBox.hide()
        owner = self._owner_canvas
        finish = getattr(owner, "_end_view_interaction", None)
        if finish is None:
            finish = owner.schedule_idle_quality
        finish()
        return True

    def mouseDragEvent(self, ev, axis=None):
        owner = self._owner_canvas
        try:
            is_left_2d = (
                owner is not None
                and ev.button() == Qt.LeftButton
                and axis is None
            )
            is_rect_left_2d = (
                is_left_2d
                and self.state.get("mouseMode") == pg.ViewBox.RectMode
            )
            plot_time = getattr(owner, "_plot_time", None) if owner else None
            # FFT time-preview plot body: pan X only (Y stays on axis gutters).
            force_time_x_only = (
                is_left_2d
                and not is_rect_left_2d
                and plot_time is not None
                and self is plot_time.vb
            )
            # FFT amplitude plot body: same X-only pan. Heatmap/FRF have no
            # `_plot_amp`, so they stay 2D. RectMode and Y-gutter (`axis`)
            # keep their existing 2D / single-axis behavior.
            force_spectrum_x_only = (
                is_left_2d
                and not is_rect_left_2d
                and getattr(owner, "_plot_amp", None) is not None
                and self is owner._plot_amp.vb
            )
        except Exception:
            is_left_2d = False
            is_rect_left_2d = False
            force_time_x_only = False
            force_spectrum_x_only = False
        if is_left_2d:
            try:
                if ev.isStart():
                    begin = getattr(owner, "_begin_view_interaction", None)
                    if callable(begin):
                        begin()
                    elif is_rect_left_2d:
                        owner.disable_interactive_quality()
            except Exception:
                pass
        if force_time_x_only or force_spectrum_x_only:
            try:
                prev = list(self.state["mouseEnabled"])
                self.setMouseEnabled(x=True, y=False)
                super().mouseDragEvent(ev, axis=axis)
            finally:
                try:
                    self.setMouseEnabled(x=bool(prev[0]), y=bool(prev[1]))
                except Exception:
                    pass
        else:
            super().mouseDragEvent(ev, axis=axis)
        if is_rect_left_2d:
            try:
                is_xmaster = (
                    getattr(owner, "_overlay_mode", False)
                    and getattr(owner, "_x_master_handle", None) is not None
                    and owner._x_master_handle.view_box is self
                )
                if is_xmaster and ev.isFinish():
                    owner._apply_overlay_box_zoom_y()
                apply_preview = getattr(owner, "_apply_time_preview_box_zoom_y", None)
                if (
                    callable(apply_preview)
                    and plot_time is not None
                    and self is plot_time.vb
                    and ev.isFinish()
                ):
                    apply_preview()
            except Exception:
                pass
        if is_left_2d:
            try:
                if ev.isFinish():
                    end = getattr(owner, "_end_view_interaction", None)
                    if callable(end):
                        end()
            except Exception:
                pass


__all__ = ["_ModifierWheelViewBox", "_WheelDeltaGraphicsLayoutWidget"]
