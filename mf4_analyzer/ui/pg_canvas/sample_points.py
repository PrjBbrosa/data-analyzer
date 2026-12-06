"""Per-channel "dots + dashed line" state for sparse native views.

Spec ``docs/analyzer/specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md``
§4. A plain object owned by the time-domain canvas (not a ``_CanvasBackref``):
all point-mode state lives here, so the renderer only calls methods and never
writes new attributes onto the host.

What it decides
---------------
``decide`` counts the records whose X lies inside ``xlim`` and compares the
mean on-screen spacing against the calibrated band (enter at >= 8 px, leave
below 6 px, never above 2000 visible records). Each channel keeps its own
hysteresis, so a slow channel can show dots while a fast one stays a line.

What it draws
-------------
``raw_slice`` returns the records in view plus one halo record per side, with
the binding's NaN separators intact, so ``connect="finite"`` never joins a
gap or a clock reset. It never goes through ``positions_envelope``: the
envelope's min/max vertices are display artefacts, not records.

Index preparation
-----------------
Display X is monotonic per segment but may step backwards at a clock reset.
The first call for a given source revision splits the finite record
positions into non-decreasing runs (one O(n) pass); every frame afterwards
only binary-searches inside each run.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt

# Calibrated on Cocoa @ dpr 2.0 (Plan T0, docs/analyzer/verify/
# 2026-12-04-native-sample-points-probe.md). Not knobs: change Spec §4.1
# first, then re-measure with scripts/probe_sample_points.py.
ENTER_SPACING_PX = 8.0
EXIT_SPACING_PX = 6.0
MAX_VISIBLE_RECORDS = 2000
SYMBOL_SIZE_PX = 5


@dataclass(frozen=True)
class _RecordIndex:
    key: tuple
    positions: np.ndarray      # positions in the display arrays of real records
    xs: np.ndarray             # display X at those positions
    runs: tuple                # ((start, stop), ...) non-decreasing runs in xs


@dataclass(frozen=True)
class RawSlice:
    x: np.ndarray
    y: np.ndarray
    finite_points: int


class SamplePointLayer:
    """Point-mode decisions and raw slices, keyed by composite channel key."""

    def __init__(self):
        self.enabled = True
        self._eligible = set()
        self._mode = {}
        self._index = {}
        # Pen style each styled line had before point mode dashed it.
        # Survives ``forget``/``reset_modes`` so the original can always be
        # restored; only ``clear`` (chart rebuild, PDIs gone) drops it.
        self._saved_style = {}

    # -- registration --------------------------------------------------
    def register(self, ck):
        """Mark ``ck`` as eligible (its row carried ``sample_points=True``)."""
        self._eligible.add(ck)

    def is_eligible(self, ck) -> bool:
        return bool(self.enabled) and ck in self._eligible

    def touched_keys(self):
        """Eligible or still-styled keys, regardless of the switch."""
        return set(self._eligible) | set(self._saved_style)

    def has_eligible_curves(self):
        return bool(self._eligible)

    def eligible_keys(self):
        return set(self._eligible) if self.enabled else set()

    def would_enter(self, ck, t, xlim, width_px, *, record_indices=None) -> bool:
        """Side-effect-free: would ``ck`` enter point mode from cold?"""
        if not self.is_eligible(ck):
            return False
        visible = self.visible_records(ck, t, xlim, record_indices=record_indices)
        if visible > MAX_VISIBLE_RECORDS:
            return False
        try:
            width = float(width_px)
        except (TypeError, ValueError):
            return False
        return width > 0.0 and (visible == 0 or width / visible >= ENTER_SPACING_PX)

    def is_active(self, ck) -> bool:
        return self.is_eligible(ck) and bool(self._mode.get(ck, False))

    def active_keys(self):
        return {ck for ck, on in self._mode.items() if on and self.is_eligible(ck)}

    def forget(self, ck):
        """Drop mode and cached index for ``ck``; eligibility stays."""
        self._mode.pop(ck, None)
        self._index.pop(ck, None)

    def reset_modes(self):
        """Drop every channel's mode (toggle flip); indexes stay valid."""
        self._mode.clear()

    def clear(self):
        self._eligible.clear()
        self._mode.clear()
        self._index.clear()
        self._saved_style.clear()

    def needs_sync(self, ck) -> bool:
        """Whether the renderer must sync symbol/pen for ``ck`` this frame."""
        return self.is_eligible(ck) or ck in self._saved_style

    # -- presentation --------------------------------------------------
    def apply(self, ck, pdi, manager, *, active, color, finite_points):
        """Dots + dashed pen in point mode; the saved pen and no symbol out of it.

        The pen goes only through ``manager.set_native_pen_style`` (the
        dense-raster pen channel) so it cannot fight the raster's native
        stroke suppression. Companions never reach here.
        """
        if active:
            if ck not in self._saved_style:
                pen = manager.native_pen_for(ck, pdi) if manager is not None else None
                if pen is not None:
                    self._saved_style[ck] = pen.style()
                    manager.set_native_pen_style(ck, pdi, Qt.DashLine)
            if finite_points > 0:
                pdi.setSymbol("o")
                pdi.setSymbolSize(SYMBOL_SIZE_PX)
                pdi.setSymbolBrush(pg.mkBrush(color))
                pdi.setSymbolPen(None)
            elif pdi.opts.get("symbol") is not None:
                # pyqtgraph warns on an all-NaN symbol set (T0 §1).
                pdi.setSymbol(None)
            return
        style = self._saved_style.pop(ck, None)
        if style is not None and manager is not None:
            manager.set_native_pen_style(ck, pdi, style)
        if pdi.opts.get("symbol") is not None:
            pdi.setSymbol(None)

    # -- index ---------------------------------------------------------
    def _record_index(self, ck, t, record_indices, revision):
        x = np.asarray(t)
        # Identity, not revision: the registered query keeps these read-only
        # store views alive, and clear()/forget() drop the entry on rebuild
        # or invalidation. ``revision`` is accepted for call-site symmetry.
        key = (int(x.shape[0]), id(t))
        cached = self._index.get(ck)
        if cached is not None and cached.key == key:
            return cached
        xf = np.asarray(x, dtype=float)
        valid = np.isfinite(xf)
        if record_indices is not None:
            indices = np.asarray(record_indices)
            if indices.shape == xf.shape:
                valid &= indices >= 0
        positions = np.flatnonzero(valid)
        xs = xf[positions]
        if xs.size:
            steps = np.flatnonzero(np.diff(xs) < 0) + 1
            bounds = [0, *steps.tolist(), int(xs.size)]
            runs = tuple(zip(bounds[:-1], bounds[1:]))
        else:
            runs = ()
        built = _RecordIndex(key=key, positions=positions, xs=xs, runs=runs)
        self._index[ck] = built
        return built

    def _window(self, index, xlim):
        x0, x1 = float(xlim[0]), float(xlim[1])
        if x1 < x0:
            x0, x1 = x1, x0
        visible = 0
        spans = []
        for start, stop in index.runs:
            run = index.xs[start:stop]
            if run.size == 0 or run[0] > x1 or run[-1] < x0:
                continue
            i0 = start + int(np.searchsorted(run, x0, side="left"))
            i1 = start + int(np.searchsorted(run, x1, side="right"))
            visible += i1 - i0
            lo = max(i0 - 1, start)
            hi = min(i1, stop - 1)
            if lo <= hi:
                spans.append((int(index.positions[lo]), int(index.positions[hi])))
        return visible, spans

    # -- decisions -----------------------------------------------------
    def visible_records(self, ck, t, xlim, *, record_indices=None, revision=None):
        index = self._record_index(ck, t, record_indices, revision)
        return self._window(index, xlim)[0]

    def decide(self, ck, t, xlim, width_px, *, record_indices=None, revision=None):
        """Return True when ``ck`` should draw dots in this frame."""
        if not self.is_eligible(ck):
            self._mode.pop(ck, None)
            return False
        visible = self.visible_records(
            ck, t, xlim, record_indices=record_indices, revision=revision,
        )
        try:
            width = float(width_px)
        except (TypeError, ValueError):
            width = 0.0
        if visible > MAX_VISIBLE_RECORDS or width <= 0.0:
            active = False
        else:
            spacing = float("inf") if visible == 0 else width / visible
            previous = bool(self._mode.get(ck, False))
            if spacing >= ENTER_SPACING_PX:
                active = True
            elif spacing < EXIT_SPACING_PX:
                active = False
            else:
                active = previous
        self._mode[ck] = active
        return active

    def raw_slice(self, ck, t, sig, xlim, *, record_indices=None, revision=None):
        """Records in view plus one halo record per side, gaps kept as NaN."""
        index = self._record_index(ck, t, record_indices, revision)
        _visible, spans = self._window(index, xlim)
        x = np.asarray(t)
        y = np.asarray(sig)
        parts_x = []
        parts_y = []
        for lo, hi in spans:
            if parts_x:
                parts_x.append(np.array([np.nan]))
                parts_y.append(np.array([np.nan]))
            parts_x.append(np.asarray(x[lo:hi + 1], dtype=float))
            parts_y.append(np.asarray(y[lo:hi + 1], dtype=float))
        if not parts_x:
            empty = np.zeros(0, dtype=float)
            return RawSlice(empty, empty, 0)
        out_x = np.concatenate(parts_x)
        out_y = np.concatenate(parts_y)
        finite = int(np.count_nonzero(np.isfinite(out_x) & np.isfinite(out_y)))
        return RawSlice(out_x, out_y, finite)
