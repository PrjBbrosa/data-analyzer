"""Behavior tests for the pyqtgraph time-domain canvas migration.

This file is created during Task 4 of
``docs/superpowers/plans/2026-05-28-pyqtgraph-timedomain-migration.md``
with the *envelope parity* test class as the first (and currently only)
class. Task 5 will append the canvas-skeleton tests; Task 6 the
subplot/overlay/cursor parity tests.

The envelope-parity tests verify that
``mf4_analyzer.signal._envelope_cutils.positions_envelope`` returns
output that is identical (to float-repr precision) to the legacy
``mf4_analyzer.ui.canvases.build_envelope`` reference implementation
across the seven cases enumerated in the plan Task 4 Step 1.

Per the codex-phantom-api-surface-guards lesson, ``cutils.positions`` is
NOT replaced by MagicMock. Tests either:

- exercise the real C path (probed at module import via
  ``getattr+callable``), or
- force the wrapper into its numpy fallback by monkey-patching the
  module-level cache flag ``_HAS_POSITIONS_C``.

Per the branch-reached-is-not-behavior-correct lesson, each parity case
asserts a behavioral property (values, lengths, NaN counts), not "the
fallback branch was reached".
"""

from __future__ import annotations

import gc
import json
import time
from pathlib import Path

import numpy as np
import pytest
from PyQt5.QtCore import QPointF, Qt
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QCheckBox, QRadioButton, QWidget

from mf4_analyzer.signal import _envelope_cutils as ec
from mf4_analyzer.ui.canvases import build_envelope


# -- shared parity helper -------------------------------------------------


def _assert_envelope_equal(out_a, out_b, *, label: str):
    """Assert two (t_out, sig_out) envelopes are equal within tolerance.

    Tolerance is derived from float64 representation precision (eps),
    not a magic constant. Both halves are checked: lengths must match
    exactly, NaN positions must match exactly (``equal_nan=True``), and
    finite values must compare under ``np.allclose`` with
    ``atol=8*eps*max(|a|,|b|)``-style scaling (we use a small absolute
    floor for values near zero).
    """
    ta, sa = out_a
    tb, sb = out_b
    ta = np.asarray(ta)
    sa = np.asarray(sa)
    tb = np.asarray(tb)
    sb = np.asarray(sb)
    assert ta.shape == tb.shape, (
        f"[{label}] timestamp length mismatch: {ta.shape} vs {tb.shape}"
    )
    assert sa.shape == sb.shape, (
        f"[{label}] sample length mismatch: {sa.shape} vs {sb.shape}"
    )
    if ta.size == 0:
        return  # both empty, nothing else to check.
    # NaN positions must match (build_envelope emits NaN buckets as a
    # single NaN; the wrapper must preserve that or fall back).
    nan_a = np.isnan(sa) if np.issubdtype(sa.dtype, np.floating) else None
    nan_b = np.isnan(sb) if np.issubdtype(sb.dtype, np.floating) else None
    if nan_a is not None and nan_b is not None:
        assert np.array_equal(nan_a, nan_b), (
            f"[{label}] NaN mask differs"
        )
    eps = np.finfo(np.float64).eps
    rtol = 8 * eps
    atol = 8 * eps * max(1.0, float(np.max(np.abs(sa[~nan_a])) if nan_a is not None else np.max(np.abs(sa))))
    assert np.allclose(ta, tb, rtol=rtol, atol=8 * eps), (
        f"[{label}] timestamps differ"
    )
    assert np.allclose(sa, sb, rtol=rtol, atol=atol, equal_nan=True), (
        f"[{label}] samples differ"
    )


# -- envelope parity test class ------------------------------------------


class TestPositionsEnvelopeParity:
    """positions_envelope() must match build_envelope() on every case
    enumerated in Task 4 Step 1 of the migration plan."""

    # 1) Empty arrays --------------------------------------------------------

    def test_empty_arrays_return_empty_pair(self):
        t = np.array([], dtype=np.float64)
        sig = np.array([], dtype=np.float64)
        ref = build_envelope(t, sig, xlim=(0.0, 1.0), pixel_width=100)
        got = ec.positions_envelope(
            t, sig, xlim=(0.0, 1.0), pixel_width=100, is_monotonic=True,
        )
        _assert_envelope_equal(got, ref, label="empty")
        # Behavioral assertion: shapes are zero-length on BOTH sides.
        assert len(got[0]) == 0
        assert len(got[1]) == 0

    # 2) Normal monotonic timestamps -- the production hot path -------------

    def test_normal_monotonic_matches_reference(self):
        rng = np.random.default_rng(20260528)
        n = 50_000
        t = np.linspace(0.0, 10.0, n)
        sig = (
            np.sin(2 * np.pi * 1.3 * t)
            + 0.5 * np.cos(2 * np.pi * 6.1 * t)
            + 0.05 * rng.standard_normal(n)
        ).astype(np.float64)
        xlim = (1.5, 7.5)
        pixel_width = 800
        ref = build_envelope(
            t, sig, xlim=xlim, pixel_width=pixel_width, is_monotonic=True,
        )
        got = ec.positions_envelope(
            t, sig, xlim=xlim, pixel_width=pixel_width, is_monotonic=True,
        )
        _assert_envelope_equal(got, ref, label="normal")
        # Behavioral assertion: downsampling actually happened. The
        # bucketed-path output has at most ``2 * n_buckets`` entries
        # where ``n_buckets = n_vis // max(1, n_vis // pixel_width)``.
        # For n=50_000 over xlim (1.5, 7.5) we get n_vis=30_000,
        # bs=37, n_buckets=810 -> at most 1_620 entries — far below
        # the 30_000-sample visible window.
        n_input = len(t)
        assert 2 <= len(got[0]) < n_input // 10, (
            f"expected downsampled output; got {len(got[0])} entries "
            f"for {n_input} input samples"
        )

    # 3) Reversed xlim (x0 > x1) --------------------------------------------

    def test_reversed_xlim_normalizes(self):
        n = 5_000
        t = np.linspace(0.0, 10.0, n)
        sig = np.sin(2 * np.pi * 0.5 * t).astype(np.float64)
        ref = build_envelope(
            t, sig, xlim=(10.0, 0.0), pixel_width=400, is_monotonic=True,
        )
        got = ec.positions_envelope(
            t, sig, xlim=(10.0, 0.0), pixel_width=400, is_monotonic=True,
        )
        _assert_envelope_equal(got, ref, label="reversed-xlim")
        # Behavioral assertion: output timestamps are in non-decreasing
        # order even though the input xlim was reversed.
        assert np.all(np.diff(got[0]) >= 0), (
            "reversed xlim must still emit time-ordered output"
        )

    # 4) Small arrays (N < 4*pixel_width) trigger the small-array gate ------

    def test_small_arrays_fall_back_to_reference(self):
        # build_envelope shortcuts when n_vis <= 2*pixel_width.
        # The wrapper's gate (N < 2*pixel_width) keeps every small visible
        # window on the reference path so the bit-identical small-visible
        # shortcut output is preserved.
        t = np.linspace(0.0, 1.0, 50)
        sig = np.sin(t).astype(np.float64)
        ref = build_envelope(t, sig, xlim=(0.0, 1.0), pixel_width=200,
                             is_monotonic=True)
        got = ec.positions_envelope(
            t, sig, xlim=(0.0, 1.0), pixel_width=200, is_monotonic=True,
        )
        _assert_envelope_equal(got, ref, label="small-array")
        # Behavioral assertion: output is the full visible slice, not
        # downsampled (small-visible shortcut returns input verbatim).
        assert len(got[0]) == 50

    # 5) Non-monotonic timestamps fall back to the legacy reducer -----------

    def test_non_monotonic_falls_back(self):
        # Forced descent in the middle; _is_monotonic_array(t) is False.
        t = np.array([0.0, 1.0, 2.0, 1.5, 3.0, 4.0, 5.0])
        sig = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
        ref = build_envelope(
            t, sig, xlim=(0.0, 5.0), pixel_width=10, is_monotonic=False,
        )
        got = ec.positions_envelope(
            t, sig, xlim=(0.0, 5.0), pixel_width=10, is_monotonic=False,
        )
        _assert_envelope_equal(got, ref, label="non-monotonic")
        # Behavioral assertion: in non-monotonic mode build_envelope
        # passes the data through _ds_legacy_pure (no searchsorted clip,
        # full series returned). Length must equal input length here
        # because N <= 2*pixel_width (legacy small-visible branch).
        assert len(got[0]) == len(t)

    # 6) NaN segments must be handled identically to build_envelope --------

    def test_nan_segments_match_reference(self):
        # Pattern: finite | nan | finite | nan-only-bucket | finite
        t = np.linspace(0.0, 1.0, 600)
        sig = np.sin(2 * np.pi * 3.0 * t).astype(np.float64)
        # NaN block 1: indices [100, 130) — partial NaN bucket
        sig[100:130] = np.nan
        # NaN block 2: indices [300, 360) — partial NaN bucket
        sig[300:360] = np.nan
        # NaN block 3 (entire bucket all-NaN at pixel_width=50 -> bs=12)
        sig[480:512] = np.nan

        ref = build_envelope(
            t, sig, xlim=(0.0, 1.0), pixel_width=50, is_monotonic=True,
        )
        got = ec.positions_envelope(
            t, sig, xlim=(0.0, 1.0), pixel_width=50, is_monotonic=True,
        )
        _assert_envelope_equal(got, ref, label="nan-segments")
        # Behavioral assertion: at least one all-NaN bucket emits a
        # single NaN entry (build_envelope's discontinuity break).
        nan_count = int(np.sum(np.isnan(got[1])))
        assert nan_count >= 1, (
            "NaN-only bucket should produce a NaN break in the envelope"
        )

    # 7) Non-contiguous numpy views are either safe-copied or fall back ----

    def test_non_contiguous_views_do_not_segfault(self):
        # Strided slice -> non-contiguous view; the wrapper must either
        # safe-copy to a contiguous buffer or fall back to build_envelope.
        n = 4_000
        t_full = np.linspace(0.0, 10.0, n)
        sig_full = np.sin(2 * np.pi * t_full).astype(np.float64)
        # Take every other sample via slicing — produces a strided view
        # with strides != itemsize but still 1-D.
        t = t_full[::2]
        sig = sig_full[::2]
        assert not t.flags.c_contiguous or not sig.flags.c_contiguous, (
            "test prerequisite: at least one input view should be non-contiguous"
        )
        ref = build_envelope(
            t, sig, xlim=(0.0, 10.0), pixel_width=200, is_monotonic=True,
        )
        got = ec.positions_envelope(
            t, sig, xlim=(0.0, 10.0), pixel_width=200, is_monotonic=True,
        )
        # Behavioral assertion: no segfault (we reached here), output
        # parity holds.
        _assert_envelope_equal(got, ref, label="non-contiguous")

    # 8) Forced fallback (C unavailable) returns exact build_envelope output

    def test_c_path_is_exercised_on_normal_monotonic_input(self):
        """The branch-reached-is-not-behavior-correct lesson applied to
        the wrapper itself: assert the C extension is actually called
        on the production hot-path shape, not silently bypassed via
        fallback. A future regression that breaks the gate cascade
        (e.g. spurious contiguity bail-out) will be caught here.
        """
        if not ec._HAS_POSITIONS_C:
            pytest.skip("C extension not available in this environment")
        # Spy on the real C function via a one-shot wrapper. We DO NOT
        # MagicMock cutils — we observe call count on the real call.
        from asammdf.blocks import cutils
        original = cutils.positions
        call_count = {"n": 0}

        def _spy(*args, **kwargs):
            call_count["n"] += 1
            return original(*args, **kwargs)

        n = 20_000
        t = np.linspace(0.0, 10.0, n)
        sig = np.sin(2 * np.pi * t).astype(np.float64)
        cutils.positions = _spy
        try:
            ec.positions_envelope(
                t, sig, xlim=(1.0, 9.0), pixel_width=500,
                is_monotonic=True,
            )
        finally:
            cutils.positions = original
        assert call_count["n"] == 1, (
            f"expected C path to be exercised exactly once, got "
            f"{call_count['n']} calls"
        )

    def test_forced_fallback_when_c_path_disabled(self, monkeypatch):
        # Boundary-only mock: disable the C path via the module flag,
        # NOT by patching cutils itself. This honors the
        # codex-phantom-api-surface-guards lesson.
        monkeypatch.setattr(ec, "_HAS_POSITIONS_C", False)
        # Reset once-flag so the c_unavailable log can fire deterministically
        # in this test process; otherwise an earlier test in the same
        # session may have consumed it.
        ec._reset_logged_reasons()
        n = 5_000
        t = np.linspace(0.0, 10.0, n)
        sig = np.sin(2 * np.pi * 0.7 * t).astype(np.float64)
        ref = build_envelope(
            t, sig, xlim=(2.0, 7.0), pixel_width=300, is_monotonic=True,
        )
        got = ec.positions_envelope(
            t, sig, xlim=(2.0, 7.0), pixel_width=300, is_monotonic=True,
        )
        # When the C path is disabled, the wrapper falls back to
        # build_envelope, so output must be bit-identical (same code
        # path on both sides, no float reordering).
        np.testing.assert_array_equal(got[0], ref[0])
        np.testing.assert_array_equal(got[1], ref[1])


# -- overlay envelope bucket-cap (narrow-Y vertical-stroke wall) ---------


class TestOverlayBucketCap:
    """Overlay mode caps the per-curve envelope bucket count by channel
    count so the dense narrow-Y vertical-stroke regime stays within the
    raster-fill budget (renderer._effective_pixel_width). Subplot/single
    keep the full viewport pixel_width — their disjoint short rows do not
    hit the full-height-stroke wall, so capping would only coarsen them.

    The per-curve cap is sized so the SUMMED displayed-point count across
    all overlay curves lands at ``K × _AA_OVERLAY_SEGMENT_OFF`` with
    ``K = _OVERLAY_BUCKET_BUDGET_MULT = 1.3`` — i.e. comfortably ABOVE the
    AA-off threshold for capped overlays. Two curves can remain below that
    displayed-point threshold when their envelope is pixel-width-bound, so
    native-AA affordability is additionally guarded by explicit raw-density
    pressure. These tests lock both the envelope cap and the raw-pressure
    decision without coupling the two metrics.

    Measured (real HDF, 6-channel overlay, 1920 px, offscreen grab() median):
    uncapped narrow-Y + X-zoom paint 40.1 ms; original ``/(2N)`` cap 18.9 ms
    (summed 7008, AT threshold); K=1.3 cap ~20–22 ms (summed ~9098, reliably
    > 7000). See renderer._effective_pixel_width docstring.
    """

    def _make_canvas(self, qapp, rows, *, mode):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(rows, mode=mode)
        QCoreApplication.processEvents()
        return canvas

    def _make_overlay(
        self, qapp, n_curves, *, n_points=500_000, mode="overlay",
    ):
        t = np.linspace(0.0, 10.0, n_points, dtype=np.float64)
        rows = [
            (f"ch{i}", True, t, np.sin(t * (i + 1)),
             "#1769e0", "u", f"fid-{i}")
            for i in range(n_curves)
        ]
        return self._make_canvas(qapp, rows, mode=mode)

    def test_overlay_caps_bucket_count_by_channel_count(self, qapp):
        from mf4_analyzer.ui.pg_canvas.renderer import (
            _OVERLAY_BUCKET_BUDGET_MULT,
        )

        canvas = self._make_overlay(qapp, 6)
        pw = canvas._current_pixel_width()
        eff = canvas._effective_pixel_width(pw)
        budget = int(canvas._AA_OVERLAY_SEGMENT_OFF)
        # New formula: cap = int(budget * K / (2*N)), then clamped to pixel_width.
        expected = max(
            1, min(pw, int(budget * _OVERLAY_BUCKET_BUDGET_MULT / (2 * 6)))
        )
        assert eff == expected
        # The cap MUST bite for a dense 6-curve overlay on a wide canvas:
        # full pixel_width (~1900) far exceeds the per-curve budget (~758).
        assert eff < pw

    def test_overlay_envelope_points_remain_bounded_by_bucket_cap(self, qapp):
        # Across 2..8 channels the summed displayed-point count stays bounded
        # below twice the AA budget. Once the cap bites, it also remains above
        # _AA_OVERLAY_SEGMENT_OFF and below the uncapped full-width wall.
        #
        # N=2 is pixel-width-bound, so its displayed total can legitimately
        # land below the AA budget. Raw density pressure, tested separately,
        # owns that native-AA decision. The envelope itself must remain
        # bounded for every channel count, while capped N>=4 stays above the
        # displayed-point threshold and below the uncapped wall.
        for n in (2, 4, 6, 8):
            canvas = self._make_overlay(qapp, n)
            canvas._flush_pending_refresh()
            budget = int(canvas._AA_OVERLAY_SEGMENT_OFF)
            pw = canvas._current_pixel_width()
            eff = canvas._effective_pixel_width(pw)
            total = 0
            for _name, (_ax, line) in canvas._channel_lines.items():
                xd, _ = line.plot_data_item.getData()
                total += 0 if xd is None else len(xd)
            assert total < 2 * budget, (
                f"N={n}: summed {total} exceeds bounded envelope budget "
                f"{2 * budget}"
            )
            if eff < pw:
                # Stably ABOVE the AA-off threshold for capped overlays.
                assert total > budget, (
                    f"N={n}: summed {total} not > AA-off budget {budget}"
                )
                # Cap is biting (N>=4): the sum must sit near ~1.3*budget,
                # far below the uncapped full-width wall (~2*pw*N pts).
                full_width_pts = 2 * pw * n
                assert total < full_width_pts, (
                    f"N={n}: summed {total} not < uncapped wall "
                    f"{full_width_pts}; cap is not biting"
                )

    def test_smooth_dense_overlay_now_gets_aa(self, qapp):
        """MIGRATION (2026-08-08): the retired raw-density gate blocked this.

        Two 500k-sample overlay curves clear the old
        ``source_len / pixel_width >= 8`` test with a decimation ratio of
        ~333, so the old gate refused AA for both. Their measured ink is
        2812 device px — 71x UNDER the 200k allow threshold — because the
        traces are smooth: they cross a pixel column once, not top-to-bottom.
        Sample count was never the cost; vertical ink is. Real-machine
        Task 1 data for this quadrant: 204.5 ms steady AA frame, inside the
        300 ms acceptance limit (see the overlay-density-gate migration plan).
        """
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_ON

        canvas = self._make_overlay(qapp, 2)
        assert (canvas.width(), canvas.height()) == (1920, 600)
        for handle in canvas.axes_list:
            handle.y_axis_item().setWidth(120)
        qapp.processEvents()
        canvas._flush_pending_refresh()

        density = canvas._quality._density_status()
        assert density["metric"] <= density["off_budget"]
        assert canvas._quality._frame_native_ink_total() < _INK_AA_ON

        assert canvas._quality._idle_aa_density_ok() is True
        assert canvas._quality._export_aa_affordable() is True
        status = canvas.quality_status()
        assert status.get("block_reason") is None

    def test_overlay_density_pressure_reason_is_retired(self, qapp):
        """The old reason must not be reachable from any overlay state."""
        assert not hasattr(
            canvas_quality_cls := type(self._make_overlay(qapp, 2)._quality),
            "_overlay_density_pressure_status",
        ), f"{canvas_quality_cls.__name__} still carries the retired gate"

    def test_high_ink_overlay_still_blocked_after_migration(self, qapp):
        """The migration removes false positives, not the real protection.

        The retired gate ALLOWED this shape (low sample count -> ratio below
        8); what refuses it is the ink gate, exactly as Task 1 measured
        (29.8 s per AA frame for the low-ratio/high-ink quadrant).
        """
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        t = np.linspace(0.0, 10.0, 10_000, dtype=np.float64)
        rows = [
            ("ch0", True, t, 100.0 * np.sin(2 * np.pi * 97.0 * t),
             "#1769e0", "u", "fid-0"),
            ("ch1", True, t, 100.0 * np.sin(2 * np.pi * 94.0 * t),
             "#ef4444", "u", "fid-1"),
        ]
        canvas = self._make_canvas(qapp, rows, mode="overlay")
        canvas.fit_y_to_visible_x()
        canvas._flush_pending_refresh()

        pixel_width = canvas._current_pixel_width()
        assert len(t) / pixel_width < 8.0, (
            "premise: the retired gate would NOT have counted these curves"
        )
        assert canvas._quality._frame_native_ink_total() > _INK_AA_OFF
        assert canvas._quality._idle_aa_density_ok() is False
        assert canvas._quality._export_aa_affordable() is False
        assert canvas.quality_status()["block_reason"] == "high-ink"

    def test_low_density_overlay_does_not_block_native_aa(self, qapp):
        canvas = self._make_overlay(qapp, 2, n_points=100)

        assert canvas._quality._export_aa_affordable() is True
        assert canvas._quality._idle_aa_density_ok() is True

    def test_overlay_ink_sum_preserves_composite_identity(self, qapp):
        """Same display name from two files must count as two lines.

        The retired gate carried its own composite-key walk; after the
        migration the ink sum is the only thing standing between two
        same-named curves and one of them being silently dropped from the
        affordability decision.
        """
        t = np.linspace(0.0, 10.0, 500_000, dtype=np.float64)
        rows = [
            ("speed", True, t, np.sin(t), "#1769e0", "u", "fid-a"),
            ("speed", True, t, np.cos(t), "#ef4444", "u", "fid-b"),
        ]
        canvas = self._make_canvas(qapp, rows, mode="overlay")
        canvas._flush_pending_refresh()

        assert len(list(canvas._channel_lines.composite_items())) == 2
        assert len(canvas._line_ink_state) == 2
        per_line = [
            float(state[0])
            for _ck, _n, state in canvas._line_ink_state.composite_items()
        ]
        assert canvas._quality._frame_native_ink_total() == pytest.approx(
            sum(per_line)
        )

    def test_subplot_mode_not_capped(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 600)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 10.0, 500_000, dtype=np.float64)
        rows = [
            (f"ch{i}", True, t, np.sin(t * (i + 1)),
             "#1769e0", "u", f"fid-{i}")
            for i in range(6)
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        pw = canvas._current_pixel_width()
        # Subplot keeps the full viewport pixel width (no channel-count cap).
        assert canvas._effective_pixel_width(pw) == pw

    def test_single_channel_overlay_degenerate_not_capped(self, qapp):
        # mode="overlay" with one visible row falls back to single mode
        # (overlay_mode requires >= 2), so the cap must not engage.
        canvas = self._make_overlay(qapp, 1)
        assert canvas._overlay_mode is False
        pw = canvas._current_pixel_width()
        assert canvas._effective_pixel_width(pw) == pw


# -- subplot dense-channel bucket cap (满高竖线墙 raster wall) ------------


class TestSubplotDenseBucketCap:
    """Subplot mode must ALSO cap the envelope bucket count for HIGH-DENSITY
    channels (wideband, source_len/pixel_width above the dense threshold),
    because a dense channel's per-bucket min/max pair becomes a full-height
    vertical stroke spanning its row — the same raster-fill wall the overlay
    cap addresses, but for disjoint subplot rows the cost is the SUM over the
    dense rows. The cap is keyed off PER-CHANNEL density so low-density and
    single dense channels keep full resolution (red-line fidelity).

    Backward compat: ``_effective_pixel_width(pw)`` with no density kwargs is
    the legacy no-cap-in-subplot behavior; the per-channel cap only engages
    when ``source_len`` + ``dense_count`` are supplied (as the refresh loop
    does).
    """

    def _subplot_canvas(self, qapp, n, npts):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 600)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 10.0, npts, dtype=np.float64)
        rows = [
            (f"ch{i}", True, t, np.sin(t * (i + 1)),
             "#1769e0", "u", f"fid-{i}")
            for i in range(n)
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        return canvas

    def test_legacy_no_kwargs_keeps_full_width_subplot(self, qapp):
        # The legacy single-arg call (used by tests/tools) must stay no-cap
        # in subplot mode regardless of how dense the underlying data is.
        canvas = self._subplot_canvas(qapp, 6, 1_000_000)
        pw = canvas._current_pixel_width()
        assert canvas._effective_pixel_width(pw) == pw

    def test_dense_multi_channel_subplot_caps_below_full_width(self, qapp):
        # 6 dense channels (1e6 pts on ~1900 px → decimation ~500, far above
        # the dense threshold): each row's bucket count must be capped so the
        # summed dense-row buckets stay within the raster-fill budget.
        canvas = self._subplot_canvas(qapp, 6, 1_000_000)
        pw = canvas._current_pixel_width()
        eff = canvas._effective_pixel_width(
            pw, source_len=1_000_000, dense_count=6
        )
        assert eff < pw, (
            f"dense 6-channel subplot not capped: eff {eff} == pw {pw}"
        )

    def test_low_density_channel_subplot_not_capped(self, qapp):
        # A low-density channel (source_len comparable to pixel_width →
        # decimation ~1, no full-height-stroke wall) must keep full
        # resolution even with several such channels present.
        canvas = self._subplot_canvas(qapp, 6, 2_000)
        pw = canvas._current_pixel_width()
        eff = canvas._effective_pixel_width(
            pw, source_len=2_000, dense_count=0
        )
        assert eff == pw

    def test_single_dense_channel_subplot_not_capped(self, qapp):
        # A SINGLE dense channel keeps full resolution: one disjoint row paints
        # one wall, which is the already-fast baseline case (red line: don't
        # coarsen single / few dense channels).
        canvas = self._subplot_canvas(qapp, 1, 1_000_000)
        pw = canvas._current_pixel_width()
        eff = canvas._effective_pixel_width(
            pw, source_len=1_000_000, dense_count=1
        )
        assert eff == pw

    def test_dense_cap_sum_stays_bounded_for_2_to_8(self, qapp):
        # The summed dense-row bucket count must be bounded by the subplot
        # dense budget (so total raster-fill cost is capped) yet each row keeps
        # a sane minimum resolution. Cap engages for >= 2 dense channels.
        from mf4_analyzer.ui.pg_canvas.renderer import (
            _SUBPLOT_DENSE_BUCKET_BUDGET,
            _SUBPLOT_DENSE_MIN_BUCKETS,
        )
        pw = 1900
        canvas = self._subplot_canvas(qapp, 2, 1_000_000)
        for n in (2, 4, 6, 8):
            eff = canvas._effective_pixel_width(
                pw, source_len=1_000_000, dense_count=n
            )
            assert eff < pw
            # Each dense row floored at the per-row minimum so it never
            # degenerates, and capped so the summed dense buckets stay bounded
            # by the budget (above the floor regime) — the total raster wall
            # cost is therefore bounded by max(budget, min*n).
            assert eff >= _SUBPLOT_DENSE_MIN_BUCKETS
            bound = max(_SUBPLOT_DENSE_BUCKET_BUDGET,
                        _SUBPLOT_DENSE_MIN_BUCKETS * n)
            assert eff * n <= bound * 1.05


# -- universal ink-budget downsample guard -------------------------------


class TestInkBudget:
    """Renderer-layer 墨水量预算 guard (spec
    ``docs/analyzer/specs/2026-08-08-timedomain-aa-ink-budget-spec.md`` §4.1),
    the replacement for the retired ``data_span / y_span`` 满高竖线墙 wall guard.

    The wall guard measured the WRONG axis: it fired only when the data
    overflowed the Y window by > 4×, while the real cost peak sits at
    ratio ≈ 1.0 — i.e. exactly the output of Y auto-fit. The ink metric
    (``envelope_ink_dev_px``, device-pixel vertical stroke length) predicts
    the frame cost directly, so it covers BOTH regimes with one number:
    the old narrow-Y wall still trips it (behavior does not regress) and the
    previously-invisible "oscillating curve fitted to its window" case now
    trips it too. A smooth curve fitted to its window keeps full resolution —
    the ink metric is what tells the two fitted cases apart (spec §3.3).

    Pure performance guard: it changes NO Y range, NO autorange, NO data —
    only the number of drawn strokes + the AA state for the high-ink frame.
    Low-ink frames are untouched and pay only one vectorized diff.
    """

    @pytest.fixture(autouse=True)
    def _drop_leaked_raster_budget(self):
        """Reclaim retained raster pixmaps so admission is not order-dependent.

        ``DenseDiscreteRasterLayer`` accounts memory PROCESS-WIDE (a class-level
        ``WeakSet`` of every live layer against a 96 MiB cap), and ``_pg_canvas``
        never disposes of the canvases it builds — they survive until Python
        happens to collect the Qt/closure reference cycles they sit in. Each
        1920x900 ink canvas retains ~24.2 MiB, and admission needs its item plus
        a 2x build peak, so with two canvases still alive the next admission
        asks for 48.5 + 48.4 MiB and is refused. ``entry_for(...) is not None``
        then fails for a reason that has nothing to do with the ink guard.

        Collecting first makes that reclamation deterministic. It relaxes no
        assertion and changes no constant — without it, whether these tests pass
        depends on collection timing, i.e. on which OTHER tests ran first, which
        is how two unrelated new tests elsewhere in the suite were able to turn
        this class red.
        """
        gc.collect()
        yield

    # -- pure helper unit coverage (no Qt) -------------------------------
    #
    # The ink metric itself is covered by ``TestEnvelopeInk``; the clamp is
    # inline in ``_refresh_visible_data`` (single call site) and is covered
    # end-to-end below.

    def test_y_span_key_changes_with_y_zoom(self):
        from mf4_analyzer.ui.pg_canvas.renderer import (
            _Y_SPAN_DEGENERATE_KEY,
            _quantize_y_span_key,
        )
        # a real Y zoom (10× narrower) must cross at least one bucket boundary
        assert _quantize_y_span_key(10.0) != _quantize_y_span_key(1.0)
        # sub-percent jitter on a static window stays in one bucket
        assert _quantize_y_span_key(5.0) == _quantize_y_span_key(5.0 * 1.001)
        # degenerate spans map to a sentinel that does NOT collide with
        # log2(1.0)=0 (normalized / 0-1 flag channels — B4)
        assert _quantize_y_span_key(0.0) == _Y_SPAN_DEGENERATE_KEY
        assert _quantize_y_span_key(-1.0) == _Y_SPAN_DEGENERATE_KEY
        assert _quantize_y_span_key(float("nan")) == _Y_SPAN_DEGENERATE_KEY
        assert _quantize_y_span_key(1.0) == 0
        assert _quantize_y_span_key(1.0) != _Y_SPAN_DEGENERATE_KEY

    # -- constant mutation guards ----------------------------------------

    def test_ink_off_budget_constant_stays_in_calibrated_band(self):
        """``_INK_OFF_BUDGET`` is a real-hardware calibration, not a knob.

        Spec §5: 1.2M device px ≈ a 20 ms interaction frame at the measured
        16.5 ns/dev px (Cocoa, dpr 2.0). Before changing it, update spec §5
        AND re-run the real-machine calibration
        (``scripts/probe_aa_ink_budget.py``) — an offscreen suite cannot
        measure paint cost. The band below is the order-of-magnitude fence
        the downsample cases depend on: 10× either way silently disables
        (or over-applies) the guard.
        """
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_OFF_BUDGET

        assert 600_000 <= _INK_OFF_BUDGET <= 2_400_000

    def test_ink_min_buckets_constant_stays_in_calibrated_band(self):
        """``_INK_MIN_BUCKETS`` is the silhouette-fidelity floor.

        Spec §5: 350 buckets, inherited from ``_SUBPLOT_DENSE_MIN_BUCKETS``
        (measured 17 ms/frame at that width). Before changing it, update
        spec §5 and re-calibrate on real hardware: below ~200 the coarse
        outline visibly loses features, above ~700 the floor stops bounding
        the worst case.
        """
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_MIN_BUCKETS

        assert 200 <= _INK_MIN_BUCKETS <= 700

    # -- end-to-end on a live canvas -------------------------------------

    def _ink_canvas(self, qapp, height=900):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        # 900 px tall so the single subplot row is ~850 px — the row height is
        # a direct factor of the ink metric, and offscreen Qt reports dpr 1.0
        # (real Cocoa is 2.0), so a short canvas would land the narrow-Y case
        # under budget for geometry reasons alone.
        canvas.resize(1920, height)
        canvas.show()
        QCoreApplication.processEvents()
        # ONE dense but SMOOTH channel, amplitude ±5. A single channel is below
        # BOTH static caps (overlay needs >=2 curves; subplot dense cap needs
        # >=2 dense rows), so only the universal ink guard can fire here.
        t = np.linspace(0.0, 10.0, 1_000_000, dtype=np.float64)
        sig = 5.0 * np.sin(t * 30.0)
        rows = [("ch0", True, t, sig, "#1769e0", "u", "fid-0")]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        return canvas, t, sig

    def _oscillating_canvas(self, qapp, height=900):
        """Spec §3.2 real-hardware fixture: 1M samples @ 20 kHz carrying a
        2300 Hz oscillation (±100) plus a slow 0.7 Hz swing. Every envelope
        bucket spans nearly the full amplitude, so once Y is fitted to the
        data the curve paints as a solid ink band — the case the retired wall
        guard could never see (its ratio is ≈ 1.0, far below K = 4).
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, height)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.arange(1_000_000, dtype=np.float64) / 20_000.0
        sig = (
            100.0 * np.sin(2 * np.pi * 2300.0 * t)
            + 8.0 * np.sin(2 * np.pi * 0.7 * t)
        )
        rows = [("ch0", True, t, sig, "#1769e0", "u", "fid-0")]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        return canvas, t, sig

    def _displayed_points(self, canvas, name):
        _ax, line = canvas._channel_lines[name]
        xd, _ = line.plot_data_item.getData()
        return 0 if xd is None else len(xd)

    # -- quality-dot reporting for the two admission legs ----------------
    #
    # The gate DECIDES in _idle_aa_density_ok; quality_status() REPORTS. The
    # two diverged once the ink leg widened raster admission: an analog line
    # admitted on ink alone was being described to the user as a
    # "密集离散跳变" (dense-discrete) signal, which is a property it does not
    # have, and an overlay high-ink frame claimed a high-raster-cost block for
    # a backend that does not run in overlay at all.

    def test_ink_admitted_line_is_not_reported_as_dense_discrete(self, qapp):
        """An analog high-ink line must be named for what it is."""
        canvas, _t, _sig = self._oscillating_canvas(qapp)
        canvas.fit_y_to_visible_x()
        # Deny the raster upgrade so the report falls to the preview branch.
        canvas._dense_raster.max_item_bytes = 0
        canvas._dense_raster.deactivate_channel("ch0")
        canvas._flush_pending_refresh()

        ck = canvas._channel_lines.composite_key_for("ch0")
        assert canvas._raster_backend_eligible(ck) is True
        assert (
            getattr(canvas._channel_render_profiles.get(ck), "strategy", None)
            == "general"
        ), "premise: this fixture is an analog trace, not a discrete counter"

        raster_cost = canvas._quality._high_raster_cost_status()
        assert raster_cost["blocked"] is True
        assert raster_cost["ink_labels"] == ("ch0",)
        assert raster_cost["dense_labels"] == ()

        status = canvas.quality_status()
        assert status["state"] == "preview"
        assert status["block_reason"] == "high-raster-cost"
        assert "密集离散跳变" not in status["tooltip"]
        assert "满幅振荡曲线 ch0" in status["tooltip"]

    def test_quality_status_explanation_order_matches_decision_order(
        self, qapp, monkeypatch,
    ):
        """B7: density error must not preempt raster-cost in quality_status.

        ``_idle_aa_density_ok`` decides raster-cost before density error;
        the reader-facing status must report in that same order.
        """
        canvas, _t, _sig = self._oscillating_canvas(qapp)
        canvas.fit_y_to_visible_x()
        canvas._dense_raster.max_item_bytes = 0
        canvas._dense_raster.deactivate_channel("ch0")
        canvas._flush_pending_refresh()

        raster_cost = canvas._quality._high_raster_cost_status()
        assert raster_cost["blocked"] is True

        monkeypatch.setattr(
            type(canvas._quality),
            "_density_status",
            lambda _quality: {
                "overlay": False,
                "metric": 0,
                "on_budget": 1,
                "off_budget": 1,
                "curve_count": 1,
                "error": True,
            },
        )
        status = canvas.quality_status()
        assert status["state"] == "preview"
        assert status["block_reason"] == "high-raster-cost"
        assert "曲线密度不可读取" not in status["tooltip"]

    def test_overlay_high_ink_reports_ink_not_raster_cost(self, qapp):
        """Overlay has no raster backend, so it must not claim one.

        `_dense_visible_keys` / `refresh_all` both bail out in overlay, so
        admitting an overlay line on ink would assert "needs the raster
        backend" about a mode that has none. The ink leg short-circuits there
        and the frame reports through the ink branch instead.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 900)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.arange(1_000_000, dtype=np.float64) / 20_000.0
        rows = [
            ("ch0", True, t, 100.0 * np.sin(2 * np.pi * 2300.0 * t),
             "#1769e0", "u", "fid-0"),
            ("ch1", True, t, 100.0 * np.sin(2 * np.pi * 2437.0 * t),
             "#00a67d", "u", "fid-0"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()
        canvas.fit_y_to_visible_x()
        canvas._flush_pending_refresh()

        assert canvas._overlay_mode is True
        ck = canvas._channel_lines.composite_key_for("ch0")
        assert canvas._raster_backend_eligible(ck) is False
        assert canvas._quality._high_raster_cost_status()["blocked"] is False
        # AA must still be refused — only the REASON changed, not the safety.
        assert canvas._quality._idle_aa_density_ok() is False

        status = canvas.quality_status()
        assert status["state"] == "preview"
        assert status["block_reason"] == "high-ink"
        assert status["frame_ink"] > status["ink_budget"]
        assert "波形填满绘图区" in status["tooltip"]

    @pytest.mark.crc_dense_discrete_policy
    def test_overlay_short_circuit_spares_the_dense_discrete_leg(self, qapp):
        """Only the ink leg short-circuits in overlay.

        The dense-discrete leg's overlay behavior predates the ink work; it
        must stay byte-identical or this becomes an unrelated regression.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 900)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 10.0, 200_000, dtype=np.float64)
        counter = np.tile(np.arange(64, dtype=np.float64), t.size // 64 + 1)
        rows = [
            ("crc0", True, t, counter[:t.size], "#1769e0", "u", "fid-0"),
            ("crc1", True, t, counter[:t.size][::-1], "#00a67d", "u", "fid-0"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()
        canvas._flush_pending_refresh()

        assert canvas._overlay_mode is True
        ck = canvas._channel_lines.composite_key_for("crc0")
        assert (
            getattr(canvas._channel_render_profiles.get(ck), "strategy", None)
            == "dense_discrete"
        ), "premise: fixture must classify as the discrete-counter strategy"
        # Unchanged by the overlay short-circuit.
        assert canvas._raster_backend_eligible(ck) is True
        status = canvas.quality_status()
        assert status["block_reason"] == "high-raster-cost"
        assert "密集离散跳变" in status["tooltip"]

    # -- ink with no record yet is measured, never assumed cheap --------
    #
    # plot_channels ends with schedule_idle_quality() while _line_ink_state is
    # still EMPTY (the first frame comes from the bind envelope, not from
    # _refresh_visible_data). Summing an empty map to 0.0 let the idle timer
    # switch vector AA on for a curve nobody had measured: 65.9 s, measured on
    # Cocoa right after a plain plot_channels of this fixture, with no user
    # interaction at all. The backstop caught it — after the frame was paid.

    def test_unrecorded_line_ink_is_measured_not_assumed_zero(self, qapp):
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        canvas, _t, _sig = self._oscillating_canvas(qapp)
        # State right after plot_channels: bound, drawn, never refreshed.
        assert len(canvas._line_ink_state) == 0
        assert canvas._quality._frame_native_ink_total() > _INK_AA_OFF
        assert canvas._quality._idle_aa_density_ok() is False

    def test_unrecorded_ink_blocks_the_idle_timer_end_to_end(self, qapp):
        """The actual reported path: plot, touch nothing, let the timer fire."""
        from PyQt5.QtCore import QCoreApplication

        canvas, _t, _sig = self._oscillating_canvas(qapp)
        # Neutralize the repaint request so a regression fails the assert
        # instead of hanging the suite on a 65 s antialiased frame.
        canvas._glw.update = lambda *a, **k: None
        deadline = time.time() + 0.8
        while time.time() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.01)

        assert canvas._quality.aa_on is False
        assert canvas._aa_backstop_armed is False
        for item in canvas._quality._collect_curve_items():
            assert item.opts.get("antialias") is False

    def test_recorded_ink_wins_over_the_on_the_spot_value(self, qapp):
        """One shared pre-cap number keeps the AA gate and the raster
        admission on the same boundary (spec §4.2 / §4.3); the on-the-spot
        measurement is only ever a stand-in for a line that has no record."""
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        ax.set_ylim(-6.0, 6.0)
        canvas._flush_pending_refresh()
        ck = canvas._channel_lines.composite_key_for("ch0")
        assert ck in canvas._line_ink_state

        canvas._line_ink_state[ck] = (12_345.0, False)
        assert canvas._quality._frame_native_ink_total() == 12_345.0

    def test_low_ink_chart_still_gets_aa_on_the_first_idle_window(self, qapp):
        """The fix must stay inside the hole: a genuinely cheap chart keeps
        getting AA immediately, without waiting for a settled refresh."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 900)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.arange(1_000_000, dtype=np.float64) / 20_000.0
        rows = [("ch0", True, t, 100.0 * np.sin(2 * np.pi * 1.0 * t),
                 "#1769e0", "u", "fid-0")]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        assert len(canvas._line_ink_state) == 0  # still unrecorded…
        assert canvas._quality._idle_aa_density_ok() is True  # …and still fine
        canvas._quality.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

    def test_line_ink_now_failure_is_unknown_not_zero(self, qapp):
        """B3: measurement exceptions return None; the frame refuses AA and
        does not persist a fake 0.0 into ``_line_ink_state``."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, line = canvas._channel_lines["ch0"]
        pdi = line.plot_data_item
        ck = canvas._channel_lines.composite_key_for("ch0")
        canvas._line_ink_state.clear()

        def _boom():
            raise RuntimeError("ylim unavailable")

        ax.get_ylim = _boom
        assert canvas._quality._line_ink_now(ax, pdi) is None
        total = canvas._quality._frame_native_ink_total()
        assert total > _INK_AA_OFF
        assert ck not in canvas._line_ink_state
        assert canvas._quality._idle_aa_density_ok() is False

    def test_get_ylim_failure_skips_ink_recording(self, qapp):
        """B2: renderer must not write 0.0 ink when get_ylim fails."""
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        ck = canvas._channel_lines.composite_key_for("ch0")
        canvas._flush_pending_refresh()
        assert ck in canvas._line_ink_state
        prior = canvas._line_ink_state[ck]

        def _boom():
            raise RuntimeError("ylim unavailable")

        ax.get_ylim = _boom
        # Force a refresh that is not a cache hit (change xlim slightly).
        xlo, xhi = ax.get_xlim()
        ax.set_xlim(xlo + 0.01, xhi + 0.01)
        canvas._flush_pending_refresh()
        # Prior record survives; no fake 0.0 overwrite.
        assert canvas._line_ink_state.get(ck) == prior

    def test_export_refuses_unrecorded_high_ink(self, qapp):
        """Export forces AA on every curve — assuming "cheap" costs the same
        multi-second frame, just inside a copy/save."""
        canvas, _t, _sig = self._oscillating_canvas(qapp)
        assert len(canvas._line_ink_state) == 0
        assert canvas._quality._export_aa_affordable() is False

    def test_low_ink_frame_reports_no_ink_block(self, qapp):
        """Zero behavior change for the smooth control (spec §5 anchor)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 900)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.arange(1_000_000, dtype=np.float64) / 20_000.0
        rows = [("ch0", True, t, 100.0 * np.sin(2 * np.pi * 1.0 * t),
                 "#1769e0", "u", "fid-0")]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        canvas.fit_y_to_visible_x()
        canvas._flush_pending_refresh()

        assert canvas._quality._idle_aa_density_ok() is True
        canvas._quality.try_enable_idle_quality()
        status = canvas.quality_status()
        assert status.get("block_reason") is None
        assert status["state"] == "green"

    @staticmethod
    def _expected_cap(effective_width, ink):
        """Re-derive spec §4.1's clamp from the ink the renderer recorded.

        Deliberately NOT a hard-coded bucket count: the fixture's ink depends
        on the row height the platform hands out, so the expectation has to
        be reconstructed from the measured value.
        """
        from mf4_analyzer.ui.pg_canvas.renderer import (
            _INK_MIN_BUCKETS, _INK_OFF_BUDGET,
        )

        raw = int(effective_width * _INK_OFF_BUDGET / ink)
        return max(_INK_MIN_BUCKETS, min(raw, effective_width))

    def test_narrow_y_caps_points_and_flags_high_ink(self, qapp):
        """Old wall scenario (data_span/y_span ≈ 1000) must NOT regress: a
        dense curve pinned into a sliver of Y still paints full-height strokes,
        so its ink is still over budget and it is still coarsened + AA-blocked.
        """
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        # Baseline: window hugs the data (±6) — smooth curve, low ink.
        ax.set_ylim(-6.0, 6.0)
        canvas._last_range_key.clear()
        canvas._flush_pending_refresh()
        full_pts = self._displayed_points(canvas, "ch0")
        pw = canvas._current_pixel_width()
        assert canvas._frame_ink_high is False
        assert canvas._line_ink_state.get("ch0")[1] is False
        # Un-capped: ~2 envelope samples per pixel column.
        assert full_pts > pw

        # Now pin Y to ±0.005: every bucket's min/max pair overflows the
        # window → full-height strokes → ink over budget.
        ax.set_ylim(-0.005, 0.005)
        canvas._flush_pending_refresh()
        capped_pts = self._displayed_points(canvas, "ch0")
        assert canvas._frame_ink_high is True
        ink, high = canvas._line_ink_state.get("ch0")
        assert high is True
        assert ink > 0.0
        # Each bucket emits ~2 envelope samples, so the displayed count is
        # bounded by ~2× the width the spec §4.1 clamp selects.
        assert capped_pts <= 2 * self._expected_cap(pw, ink) + 4
        # And it is strictly fewer strokes than the un-capped frame.
        assert capped_pts < full_pts

    def test_oscillating_fit_y_caps_points_and_flags_high_ink(self, qapp):
        """The case the wall guard missed (spec §1.1 / §3.3): an oscillating
        curve with Y auto-fitted to it — ratio ≈ 1.0, which the retired
        ``data_span / y_span > 4`` predicate scored as a perfectly normal
        frame while it was in fact the measured cost PEAK.
        """
        canvas, _t, _sig = self._oscillating_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        pw = canvas._current_pixel_width()
        # Reference frame: a very wide Y window. Same data, same bucket count,
        # but the strokes are a thin band → low ink → no downsample.
        ax.set_ylim(-10_000.0, 10_000.0)
        canvas._last_range_key.clear()
        canvas._flush_pending_refresh()
        full_pts = self._displayed_points(canvas, "ch0")
        assert canvas._frame_ink_high is False
        assert full_pts > pw

        # Now the product's own Y auto-fit → ratio ≈ 1.0.
        canvas.fit_y_to_visible_x()
        canvas._flush_pending_refresh()
        ylo, yhi = ax.get_ylim()
        data_span = 2 * 108.0  # ±(100 + 8)
        ratio = data_span / abs(float(yhi) - float(ylo))
        # Premise check: this frame is NOT a wall by the old predicate (which
        # needed ratio > 4) — it is the fitted-window regime.
        assert 0.5 < ratio < 1.5

        fit_pts = self._displayed_points(canvas, "ch0")
        assert canvas._frame_ink_high is True
        ink, high = canvas._line_ink_state.get("ch0")
        assert high is True
        assert ink > 0.0
        assert fit_pts < full_pts
        assert fit_pts <= 2 * self._expected_cap(pw, ink) + 4

    def test_fitting_window_full_resolution_no_cap(self, qapp):
        """Contract kept from the wall era (spec §3.3): a SMOOTH curve fitted
        to its window must keep full pixel-width resolution. Its ink is far
        under budget precisely because the strokes are thin, which is how the
        metric separates it from the oscillating fitted case above.
        """
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        pw = canvas._current_pixel_width()
        ax.set_ylim(-6.0, 6.0)
        canvas._last_range_key.clear()
        canvas._flush_pending_refresh()
        pts = self._displayed_points(canvas, "ch0")
        # Full pixel-width resolution: ~2 samples per pixel column, no cap.
        assert canvas._frame_ink_high is False
        ink, high = canvas._line_ink_state.get("ch0")
        assert high is False
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_OFF_BUDGET
        assert ink <= _INK_OFF_BUDGET
        assert pts > pw  # not coarsened

    def test_min_buckets_floor_bounds_the_downsample(self, qapp):
        """The proportional clamp must never coarsen a line below
        ``_INK_MIN_BUCKETS`` — the outline has to stay recognizable even when
        the ink is many times the budget (spec §4.1 clamp lower bound).
        """
        from mf4_analyzer.ui.pg_canvas.renderer import (
            _INK_MIN_BUCKETS, _INK_OFF_BUDGET,
        )

        # A very tall row multiplies the ink (it is linear in row height), so
        # the proportional term alone would ask for far fewer buckets than the
        # floor allows.
        canvas, _t, _sig = self._oscillating_canvas(qapp, height=2400)
        ax, _line = canvas._channel_lines["ch0"]
        pw = canvas._current_pixel_width()
        ax.set_ylim(-1.0, 1.0)
        canvas._last_range_key.clear()
        canvas._flush_pending_refresh()
        pts = self._displayed_points(canvas, "ch0")

        ink, high = canvas._line_ink_state.get("ch0")
        assert high is True
        # Premise: the floor — not the proportional term — is what binds here.
        assert int(pw * _INK_OFF_BUDGET / ink) < _INK_MIN_BUCKETS
        # Floored, not collapsed: ~2 samples per bucket at exactly the floor.
        assert pts <= 2 * _INK_MIN_BUCKETS + 4
        assert pts >= _INK_MIN_BUCKETS

    def test_high_ink_holds_aa_off(self, qapp):
        """Composed spec §4.2 + §4.3 contract: a high-ink line refuses vector
        AA exactly while the raster backend does NOT cover it. Once the
        settled flush hands the line to the pixmap backend, the vector stroke
        is suppressed and enabling AA for what remains is safe — the covered
        curve is excluded from the ink sum AND from the AA flip itself.
        """
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, line = canvas._channel_lines["ch0"]
        ax.set_ylim(-0.005, 0.005)
        canvas._flush_pending_refresh()
        assert canvas._frame_ink_high is True

        # Covered branch: entry ready, stroke suppressed, gate may re-arm —
        # but the covered curve must not be in the native-AA set it re-arms.
        assert canvas._dense_raster.entry_for("ch0") is not None
        assert line.plot_data_item.opts.get("pen") is None
        assert canvas._quality._idle_aa_density_ok() is True
        covered = canvas._quality._raster_covered_curve_items()
        assert line.plot_data_item.curve in covered

        # Uncovered branch (memory cap / any raster rejection): the gate must
        # hard-fail regardless of how few points the downsample left.
        canvas._dense_raster.max_item_bytes = 0
        canvas._dense_raster.deactivate_channel("ch0")
        assert canvas._dense_raster.entry_for("ch0") is None
        assert canvas._quality._idle_aa_density_ok() is False

    def test_oscillating_fit_y_holds_aa_off_spec_1_3_reversal(self, qapp):
        """Direct reversal of spec §1.3's failure catalogue: the "1ch
        oscillating + Y fit" case is the one all THREE old defenses (wall
        guard, subplot dense cap, dense_discrete raster) let straight
        through to a measured 63-SECOND AA frame, because the point-count
        metric alone reports the same ~3104 displayed points as the smooth
        control the spec lists at 3.8 ms AA-on (934× blind spot). The
        ink-sum AA gate (spec §4.2) must refuse it on ink alone.
        """
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        canvas, _t, _sig = self._oscillating_canvas(qapp)
        ax, line = canvas._channel_lines["ch0"]
        canvas.fit_y_to_visible_x()
        canvas._flush_pending_refresh()
        ink, high = canvas._line_ink_state.get("ch0")
        assert high is True
        assert ink > _INK_AA_OFF, (
            "premise: the fit-Y oscillating line's recorded (pre-cap) ink "
            "demand must clear the AA ceiling, not just the lower "
            "downsample budget"
        )

        # Composed with spec §4.3: on the settled frame the raster backend
        # has already admitted exactly this line, so the 63-second vector-AA
        # stroke can never be painted — the curve sits outside the native-AA
        # set entirely, and export stays WYSIWYG-raster instead of forcing AA.
        assert canvas._dense_raster.entry_for("ch0") is not None
        assert line.plot_data_item.curve not in (
            canvas._quality._native_aa_curve_items()
        )
        assert canvas._quality._export_aa_affordable() is False

        # If coverage is unavailable (memory cap / raster rejection), the
        # catalogue case must fall back to the hard refusal — never to the
        # old point-count allow.
        canvas._dense_raster.max_item_bytes = 0
        canvas._dense_raster.deactivate_channel("ch0")
        assert canvas._dense_raster.entry_for("ch0") is None
        assert canvas._quality._idle_aa_density_ok() is False
        assert canvas._quality._export_aa_affordable() is False

    def test_cache_hit_frame_preserves_high_ink_state(self, qapp):
        """A no-op refresh (range-key cache HIT) must carry the recorded ink
        state forward. Otherwise the idle-AA gate re-arms over a still-present
        ink band on the very next flush
        (pyqt-ui/2026-06-23-y-overflow-wall-guard-needs-y-in-range-key-and-cache-hit-state).
        """
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        ax.set_ylim(-0.005, 0.005)
        # Pin the UNCOVERED configuration: with the raster backend rejected by
        # a zero memory cap, the only thing keeping AA off across no-op
        # flushes is the preserved ink state itself.
        canvas._dense_raster.max_item_bytes = 0
        canvas._flush_pending_refresh()
        assert canvas._frame_ink_high is True
        assert canvas._dense_raster.entry_for("ch0") is None
        recorded = canvas._line_ink_state.get("ch0")

        # Second flush, nothing changed → every line takes the cache-hit path.
        canvas._flush_pending_refresh()
        assert canvas._frame_ink_high is True
        assert canvas._line_ink_state.get("ch0") == recorded
        assert canvas._quality._idle_aa_density_ok() is False

    def test_ink_state_clears_when_window_widens_back(self, qapp):
        canvas, _t, _sig = self._ink_canvas(qapp)
        ax, _line = canvas._channel_lines["ch0"]
        ax.set_ylim(-0.005, 0.005)
        canvas._flush_pending_refresh()
        assert canvas._frame_ink_high is True
        # Widen Y back to fit: ink drops under budget so AA can re-arm later.
        ax.set_ylim(-6.0, 6.0)
        canvas._flush_pending_refresh()
        assert canvas._frame_ink_high is False
        assert canvas._line_ink_state.get("ch0")[1] is False

    def test_flat_line_in_narrow_window_does_not_trigger(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1920, 900)
        canvas.show()
        QCoreApplication.processEvents()
        # A genuinely flat (constant) dense line: zero vertical ink. Even in a
        # razor-thin Y window it is one horizontal stroke, never a fill band.
        t = np.linspace(0.0, 10.0, 1_000_000, dtype=np.float64)
        sig = np.full_like(t, 2.0)
        rows = [("ch0", True, t, sig, "#1769e0", "u", "fid-0")]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        ax, _line = canvas._channel_lines["ch0"]
        ax.set_ylim(1.999, 2.001)
        canvas._flush_pending_refresh()
        assert canvas._frame_ink_high is False
        state = canvas._line_ink_state.get("ch0")
        assert state is None or state == (0.0, False)


class TestEnvelopeInk:
    """Pure-function coverage for ``envelope_ink_dev_px`` (spec
    ``docs/analyzer/specs/2026-08-08-timedomain-aa-ink-budget-spec.md`` §3):
    the device-pixel vertical "ink" metric that replaced the retired
    ``_is_y_overflow_wall`` wall guard as the AA/downsample trigger (see
    ``TestInkBudget`` for the renderer-level behavior). No ``qapp`` needed —
    these are plain numpy in, float out.
    """

    def test_flat_line_is_zero_ink(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        env_s = np.full(64, 3.0, dtype=np.float64)
        assert envelope_ink_dev_px(
            env_s, y_span=10.0, row_height_px=800, dpr=2.0,
        ) == 0.0

    def test_empty_and_single_element_are_zero_ink(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        assert envelope_ink_dev_px(
            np.empty(0, dtype=np.float64), y_span=10.0, row_height_px=800,
            dpr=1.0,
        ) == 0.0
        assert envelope_ink_dev_px(
            np.array([1.0]), y_span=10.0, row_height_px=800, dpr=1.0,
        ) == 0.0

    def test_degenerate_y_span_is_defensive_zero(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        env_s = np.array([0.0, 5.0, 0.0, 5.0], dtype=np.float64)
        # zero / negative / NaN / inf y_span all fall back to the sentinel.
        assert envelope_ink_dev_px(
            env_s, y_span=0.0, row_height_px=800, dpr=1.0) == 0.0
        assert envelope_ink_dev_px(
            env_s, y_span=-1.0, row_height_px=800, dpr=1.0) == 0.0
        assert envelope_ink_dev_px(
            env_s, y_span=float("nan"), row_height_px=800, dpr=1.0) == 0.0
        assert envelope_ink_dev_px(
            env_s, y_span=float("inf"), row_height_px=800, dpr=1.0) == 0.0

    def test_nan_pairs_skipped_without_contaminating_neighbors(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        # Both adjacent pairs touch the NaN → both skipped → zero ink.
        env_s = np.array([0.0, np.nan, 5.0], dtype=np.float64)
        assert envelope_ink_dev_px(
            env_s, y_span=100.0, row_height_px=800, dpr=1.0) == 0.0

        # Only the (3, nan) and (nan, 5) pairs are skipped; (0, 3) and
        # (5, 6) survive → ink counts only |3-0|=3 and |6-5|=1.
        env_s2 = np.array([0.0, 3.0, np.nan, 5.0, 6.0], dtype=np.float64)
        y_span = 100.0
        row_height_px = 800.0
        dpr = 1.0
        expected = (3.0 + 1.0) / y_span * row_height_px * dpr
        got = envelope_ink_dev_px(
            env_s2, y_span=y_span, row_height_px=row_height_px, dpr=dpr,
        )
        assert got == pytest.approx(expected)

    def test_single_overflowing_step_clips_to_full_row_height(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        y_span = 1.0
        row_height_px = 800.0
        dpr = 2.0
        # |Δy| = 1000 >> y_span: clipped so the contribution is exactly one
        # full-height stroke, never the part that would fall off-screen.
        env_s = np.array([0.0, 1000.0], dtype=np.float64)
        got = envelope_ink_dev_px(
            env_s, y_span=y_span, row_height_px=row_height_px, dpr=dpr,
        )
        assert got == pytest.approx(row_height_px * dpr)

    def test_linear_in_amplitude_within_clip(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        base = np.array([0.0, 1.0, 0.0, 1.0, 0.0], dtype=np.float64)
        # y_span generous enough that neither amplitude clips.
        y_span = 1000.0
        ink1 = envelope_ink_dev_px(
            base, y_span=y_span, row_height_px=800, dpr=1.0)
        ink2 = envelope_ink_dev_px(
            base * 2.0, y_span=y_span, row_height_px=800, dpr=1.0)
        assert ink2 == pytest.approx(ink1 * 2.0)

    def test_linear_in_dpr(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        env_s = np.array([0.0, 1.0, 0.0, 1.0, 0.0], dtype=np.float64)
        ink_dpr1 = envelope_ink_dev_px(
            env_s, y_span=1000.0, row_height_px=800, dpr=1.0)
        ink_dpr2 = envelope_ink_dev_px(
            env_s, y_span=1000.0, row_height_px=800, dpr=2.0)
        assert ink_dpr2 == pytest.approx(ink_dpr1 * 2.0)

    def test_linear_in_row_height(self):
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        env_s = np.array([0.0, 1.0, 0.0, 1.0, 0.0], dtype=np.float64)
        ink_h1 = envelope_ink_dev_px(
            env_s, y_span=1000.0, row_height_px=400, dpr=1.0)
        ink_h2 = envelope_ink_dev_px(
            env_s, y_span=1000.0, row_height_px=800, dpr=1.0)
        assert ink_h2 == pytest.approx(ink_h1 * 2.0)

    def test_anchor_regression_oscillating_signal_fit_y(self):
        """Spec §3.2 real-hardware anchor: 1ch 满屏振荡 + Y fit → ink ≈
        2042k dev px (measured on Cocoa, dpr=2.0; this test uses dpr=1.0 so
        the raw logical-px anchor number applies directly). ±5% tolerance
        for cross-machine numeric drift.
        """
        from mf4_analyzer.render_profile import envelope_ink_dev_px

        t = np.arange(1_000_000, dtype=np.float64) / 20_000.0
        sig = (
            100.0 * np.sin(2 * np.pi * 2300.0 * t)
            + 8.0 * np.sin(2 * np.pi * 0.7 * t)
        )
        env_t, env_s = ec.positions_envelope(
            t, sig, xlim=(float(t[0]), float(t[-1])), pixel_width=1550,
            is_monotonic=True,
        )
        del env_t
        ink = envelope_ink_dev_px(
            env_s, y_span=237.6, row_height_px=800, dpr=1.0,
        )
        assert ink == pytest.approx(2_042_000.0, rel=0.05)


# -- A: re-show original must NOT recompute the envelope -----------------


class TestReshowOriginalNoEnvelopeRecompute:
    """Hiding then re-showing the original (solid) curves via
    ``set_original_lines_visible`` must be a pure ``setVisible`` toggle:
    it must NOT re-run ``positions_envelope`` (the envelope data computed at
    plot time stays valid while hidden), and it must not synchronously block
    on a full recompute. The toggle returns the count of curves flipped.
    """

    def _built_canvas(self, qapp, n=3, npts=200_000):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1280, 600)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 10.0, npts, dtype=np.float64)
        rows = [
            (f"ch{i}", True, t, np.sin(t * (i + 1)),
             "#1769e0", "u", f"fid-{i}")
            for i in range(n)
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        canvas._flush_pending_refresh()
        return canvas

    def test_reshow_does_not_call_positions_envelope(self, qapp, monkeypatch):
        import mf4_analyzer.signal._envelope_cutils as envmod

        canvas = self._built_canvas(qapp)
        calls = {"n": 0}
        orig = envmod.positions_envelope

        def _spy(*a, **k):
            calls["n"] += 1
            return orig(*a, **k)

        monkeypatch.setattr(envmod, "positions_envelope", _spy)

        # Hide then re-show: neither path may recompute the envelope.
        hidden = canvas.set_original_lines_visible(False)
        assert hidden == 3
        shown = canvas.set_original_lines_visible(True)
        assert shown == 3
        assert calls["n"] == 0, (
            f"re-show recomputed the envelope {calls['n']}x; it must be a "
            "pure setVisible toggle"
        )

    def test_reshow_preserves_envelope_data(self, qapp):
        canvas = self._built_canvas(qapp)
        name = next(n for n in canvas._channel_lines)
        pdi = canvas._channel_lines[name][1].plot_data_item
        before_x, before_y = pdi.getData()
        before_len = 0 if before_x is None else len(before_x)
        assert before_len > 0

        canvas.set_original_lines_visible(False)
        canvas.set_original_lines_visible(True)

        after_x, _ = pdi.getData()
        after_len = 0 if after_x is None else len(after_x)
        # Same envelope data object survives the hide/show round-trip.
        assert after_len == before_len
        assert pdi.isVisible() is True


# -- fallback-logging contract test class --------------------------------


class TestFallbackLoggingContract:
    """Lock the fallback-logging contract documented in
    ``_envelope_cutils.positions_envelope`` and in
    ``docs/superpowers/reports/2026-05-28-pyqtgraph-timedomain-migration-results.md``.

    The contract (Option B from the W1 codex review rework):

    - System-level fallback branches are logged exactly once per process
      via ``_log_fallback_once``: ``c_unavailable``, ``non_monotonic``,
      ``nan_in_window``, ``non_contiguous``, ``dtype_mismatch``.
    - Per-call shape branches are NOT logged at all (no
      ``_log_fallback_once`` call): ``xlim_none``, ``empty_input``,
      ``empty_visible_window``, ``small_visible``, ``no_op_bucket``.

    Per the branch-reached-is-not-behavior-correct lesson, each
    assertion distinguishes the "logs as documented" state from the
    "silently bypasses logging" state — it is not enough that the
    branch executed.

    Per the codex-phantom-api-surface-guards lesson, we never MagicMock
    ``asammdf.blocks.cutils``: the C-unavailable branch is forced via
    the existing module-level flag ``_HAS_POSITIONS_C``.
    """

    @pytest.fixture(autouse=True)
    def _reset_logged_reasons(self):
        # Ensure a clean once-flag set for each test method so multiple
        # invocations are observable without cross-test pollution.
        ec._reset_logged_reasons()
        yield
        ec._reset_logged_reasons()

    # -- system-level branches: logged exactly once across N invocations --

    def test_c_unavailable_logs_exactly_once_across_invocations(
        self, monkeypatch, caplog,
    ):
        # Force the C-unavailable branch via the module flag (NOT by
        # mocking asammdf.blocks.cutils).
        monkeypatch.setattr(ec, "_HAS_POSITIONS_C", False)
        n = 3_000
        t = np.linspace(0.0, 10.0, n)
        sig = np.sin(2 * np.pi * t).astype(np.float64)
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            for _ in range(5):
                ec.positions_envelope(
                    t, sig, xlim=(1.0, 9.0), pixel_width=200,
                    is_monotonic=True,
                )
        matching = [
            r for r in caplog.records
            if "c_unavailable" in r.getMessage()
            and r.name == "mf4_analyzer.signal._envelope_cutils"
        ]
        assert len(matching) == 1, (
            "c_unavailable is a system-level fallback and must log "
            f"exactly once per process; saw {len(matching)} records: "
            f"{[r.getMessage() for r in matching]}"
        )

    def test_non_monotonic_logs_exactly_once_across_invocations(self, caplog):
        # Forced descent in the middle => not monotonic.
        t = np.array([0.0, 1.0, 2.0, 1.5, 3.0, 4.0, 5.0])
        sig = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            for _ in range(4):
                ec.positions_envelope(
                    t, sig, xlim=(0.0, 5.0), pixel_width=10,
                    is_monotonic=False,
                )
        matching = [
            r for r in caplog.records
            if "non_monotonic" in r.getMessage()
        ]
        assert len(matching) == 1, (
            f"non_monotonic must log once per process; saw {len(matching)} "
            f"records: {[r.getMessage() for r in matching]}"
        )

    # -- per-call shape branches: NOT logged at all ------------------------

    def test_xlim_none_does_not_log(self, caplog):
        # xlim=None is a per-call shape decision (full-range passthrough),
        # NOT a system-level fallback. It must not emit any log record.
        if not ec._HAS_POSITIONS_C:
            # Use a small input so the C path probe state is irrelevant;
            # build_envelope's full-range contract handles it the same
            # either way.
            pass
        t = np.linspace(0.0, 1.0, 100)
        sig = np.sin(t).astype(np.float64)
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            ec.positions_envelope(
                t, sig, xlim=None, pixel_width=50, is_monotonic=True,
            )
        msgs = [r.getMessage() for r in caplog.records
                if r.name == "mf4_analyzer.signal._envelope_cutils"]
        assert msgs == [], (
            "xlim=None is a per-call shape decision and must NOT emit a "
            f"_log_fallback_once line; saw: {msgs}"
        )

    def test_empty_input_does_not_log(self, caplog):
        # Empty arrays are a per-call shape decision.
        t = np.array([], dtype=np.float64)
        sig = np.array([], dtype=np.float64)
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            for _ in range(3):
                ec.positions_envelope(
                    t, sig, xlim=(0.0, 1.0), pixel_width=100,
                    is_monotonic=True,
                )
        msgs = [r.getMessage() for r in caplog.records
                if r.name == "mf4_analyzer.signal._envelope_cutils"]
        assert msgs == [], (
            f"empty_input is a per-call shape decision and must NOT emit "
            f"a _log_fallback_once line; saw: {msgs}"
        )

    def test_small_visible_does_not_log(self, caplog):
        # n_vis <= 2 * pixel_width hits the small-visible shortcut.
        if not ec._HAS_POSITIONS_C:
            pytest.skip(
                "C unavailable on this system; small-visible branch is "
                "only reachable past the c_unavailable gate"
            )
        t = np.linspace(0.0, 1.0, 50)
        sig = np.sin(t).astype(np.float64)
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            for _ in range(3):
                ec.positions_envelope(
                    t, sig, xlim=(0.0, 1.0), pixel_width=200,
                    is_monotonic=True,
                )
        msgs = [r.getMessage() for r in caplog.records
                if r.name == "mf4_analyzer.signal._envelope_cutils"]
        assert msgs == [], (
            f"small_visible is a per-call shape decision and must NOT "
            f"emit a _log_fallback_once line; saw: {msgs}"
        )

    def test_no_op_bucket_does_not_log(self, caplog):
        # bs <= 1 (n_vis < n_buckets) hits the no-op-bucket branch.
        # Build an input where n_vis is greater than 2*pixel_width
        # (skips small-visible) but n_vis // pixel_width == 1 (bs == 1).
        # Need n_vis in (2*pw, ...) but we want bs=1 which means
        # n_vis < 2*pw. Impossible to hit no_op_bucket and skip
        # small_visible because small_visible fires first. The no-op
        # branch is effectively unreachable today — assert via the
        # weaker proposition: across many invocations, no record from
        # a "no_op_bucket" message ever appears (even if its branch
        # never executes).
        if not ec._HAS_POSITIONS_C:
            pytest.skip("C unavailable; no-op branch unreachable")
        # Just exercise a normal hot-path call and confirm the
        # specific 'no_op_bucket' string never logs.
        n = 5_000
        t = np.linspace(0.0, 10.0, n)
        sig = np.sin(2 * np.pi * t).astype(np.float64)
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            ec.positions_envelope(
                t, sig, xlim=(1.0, 9.0), pixel_width=200,
                is_monotonic=True,
            )
        msgs = [r.getMessage() for r in caplog.records
                if r.name == "mf4_analyzer.signal._envelope_cutils"]
        assert not any("no_op_bucket" in m for m in msgs), (
            f"no_op_bucket must NOT emit a _log_fallback_once line; "
            f"saw: {msgs}"
        )

    # -- the reset hook itself is part of the test contract ----------------

    def test_reset_logged_reasons_re_arms_once_flag(
        self, monkeypatch, caplog,
    ):
        # After a system-level fallback has logged, a reset must allow
        # the same reason to log again. This validates the test hook
        # we rely on for deterministic multi-invocation assertions.
        monkeypatch.setattr(ec, "_HAS_POSITIONS_C", False)
        t = np.linspace(0.0, 1.0, 1_000)
        sig = np.sin(t).astype(np.float64)
        with caplog.at_level("INFO", logger="mf4_analyzer.signal._envelope_cutils"):
            ec.positions_envelope(
                t, sig, xlim=(0.0, 1.0), pixel_width=100, is_monotonic=True,
            )
            first_count = sum(
                1 for r in caplog.records
                if "c_unavailable" in r.getMessage()
            )
            ec._reset_logged_reasons()
            ec.positions_envelope(
                t, sig, xlim=(0.0, 1.0), pixel_width=100, is_monotonic=True,
            )
            second_count = sum(
                1 for r in caplog.records
                if "c_unavailable" in r.getMessage()
            )
        assert first_count == 1, (
            f"expected exactly 1 c_unavailable record before reset; "
            f"saw {first_count}"
        )
        assert second_count == 2, (
            f"expected reset to re-arm the once-flag; got {second_count} "
            f"records, not 2"
        )


# ---------------------------------------------------------------------------
# T5 — TimeDomainCanvasPG skeleton + curve-layer cache parity tests.
#
# These tests are append-only. They start RED (the class does not exist yet)
# and turn GREEN once Task 5 lands pg_canvases.TimeDomainCanvasPG plus the
# QPainterPath-keyed curve-layer cache documented in design §5.2.
#
# The four signal/payload assertions mirror the W0 pattern from
# tests/ui/test_timedomain_canvas_contract.py so a future renderer swap on
# the production side cannot drift the contract.
# ---------------------------------------------------------------------------


def _pg_canvas(qapp):
    """Construct a TimeDomainCanvasPG and pump events so its underlying
    GraphicsLayoutWidget has a non-zero geometry under offscreen Qt.
    qapp here is the session QApplication fixture from conftest.py.
    """
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG
    from PyQt5.QtCore import QCoreApplication
    canvas = TimeDomainCanvasPG()
    # Force a layout pass so widget.grab() returns a non-null pixmap.
    canvas.resize(640, 360)
    canvas.show()
    QCoreApplication.processEvents()
    return canvas


def _active_subplot_scene_sizes(canvas):
    return [
        (
            float(handle.view_box.sceneBoundingRect().width()),
            float(handle.view_box.sceneBoundingRect().height()),
        )
        for handle in canvas.axes_list
    ]


def _viewport_point_for_data(canvas, handle, x, y=None):
    """Map a data-space point in ``handle`` to a viewport QPoint."""
    from PyQt5.QtCore import QPointF

    vb = handle.view_box
    assert vb is not None
    if y is None:
        _x_range, y_range = vb.viewRange()
        y = (float(y_range[0]) + float(y_range[1])) / 2.0
    scene_pos = vb.mapViewToScene(QPointF(float(x), float(y)))
    return canvas._glw.mapFromScene(scene_pos)


def _pg_signal_signature(bound) -> str:
    """Strip the leading SIGNAL-marker digits from a pyqtBoundSignal
    name string so callers can assert ``name(payload)`` exactly. Mirrors
    helper in tests/ui/test_timedomain_canvas_contract.py."""
    raw = bound.signal
    return raw.lstrip("0123456789")


class TestTimeDomainCanvasPGAnnotations:
    """Pin the remark tool behavior users exercise from the time toolbar."""

    def test_annotation_artist_is_manager_owned_and_behaviour_is_unchanged(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPoint

        canvas = _pg_canvas(qapp)
        manager = canvas._annotations
        assert "_artist" in vars(manager)
        assert "_artist" not in vars(canvas)

        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        monkeypatch.setattr(
            manager,
            "_nearest_data_point",
            lambda _pos: ("speed", 1.25, 42.5, "#1769e0", "rpm"),
        )
        manager._add_remark(QPoint(120, 100))
        assert len(manager.remarks) == 1

        manager._remove_remark_by_index(0)
        assert manager.remarks == []

        manager._add_remark(QPoint(120, 100))
        manager._add_remark(QPoint(120, 100))
        manager.clear_remarks()
        assert manager.remarks == []

    def test_remark_markup_revision_bumps_on_edit_not_empty_clear(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPoint

        canvas = _pg_canvas(qapp)
        manager = canvas._annotations
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        monkeypatch.setattr(
            manager,
            "_nearest_data_point",
            lambda _pos: ("speed", 1.25, 42.5, "#1769e0", "rpm"),
        )
        assert manager.markup_revision == 0
        manager._add_remark(QPoint(120, 100))
        assert manager.markup_revision == 1
        text = manager.remarks[0]["text"]
        text.setPos(text.pos().x() + 8.0, text.pos().y() + 8.0)
        assert manager.markup_revision == 2
        manager._remove_remark_by_index(0)
        assert manager.markup_revision == 3
        manager.clear_remarks()
        assert manager.markup_revision == 3
        manager._add_remark(QPoint(120, 100))
        manager.clear_remarks()
        assert manager.markup_revision == 5
        manager.clear_remarks()
        assert manager.markup_revision == 5

    def test_remark_label_shows_coordinates_not_channel_name(self, qapp, monkeypatch):
        from PyQt5.QtCore import QPoint

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        # The curve under the pointer would win over the stubbed point.
        monkeypatch.setattr(
            "mf4_analyzer.ui.pg_canvas.hover_sampling.pick_sample",
            lambda *_a, **_k: None,
        )
        monkeypatch.setattr(
            canvas._annotations,
            "_nearest_data_point",
            lambda _pos: ("speed", 1.25, 42.5, "#1769e0", "rpm"),
        )

        canvas._annotations._add_remark(QPoint(120, 100))

        label = canvas._annotations.remarks[-1]["text"].textItem.toPlainText()
        assert "1.25 s" in label and "X=" not in label
        assert "42.5 rpm" in label and "Y=" not in label
        assert "speed" not in label
        remark = canvas._annotations.remarks[-1]
        assert remark["label"] is remark["text"]
        assert remark["leader"] is not None
        assert remark["text"].flags() & remark["text"].ItemIsMovable

    def test_remark_label_highlights_y_value_with_channel_color(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPoint

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        # The curve under the pointer would win over the stubbed point.
        monkeypatch.setattr(
            "mf4_analyzer.ui.pg_canvas.hover_sampling.pick_sample",
            lambda *_a, **_k: None,
        )
        monkeypatch.setattr(
            canvas._annotations,
            "_nearest_data_point",
            lambda _pos: ("speed", 1.25, 42.5, "#00b894", "rpm"),
        )

        canvas._annotations._add_remark(QPoint(120, 100))

        html = canvas._annotations.remarks[-1]["text"].textItem.toHtml().lower()
        assert "#00b894" in html

    def test_nearest_data_point_uses_curve_screen_distance_not_x_only(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QCoreApplication

        t = np.asarray([0.0, 0.01, 10.0], dtype=np.float64)
        sig = np.asarray([100.0, 0.0, 0.0], dtype=np.float64)
        canvas = _pg_canvas(qapp)
        canvas.plot_channels([
            ("speed", True, t, sig, "#1769e0", "rpm", "fid-1"),
        ], mode="subplot")
        QCoreApplication.processEvents()
        handle = canvas.axes_list[0]
        point = _viewport_point_for_data(canvas, handle, 0.0, 0.0)
        scene_pos = canvas._glw.mapToScene(point)
        monkeypatch.setattr(canvas, "_cursor_data_x_from_viewport_pos", lambda _p: 0.0)
        monkeypatch.setattr(canvas, "_viewport_pos_to_scene", lambda _p: scene_pos)

        found = canvas._annotations._nearest_data_point(point)

        assert found is not None
        assert found[1] == pytest.approx(0.01)
        assert found[2] == pytest.approx(0.0)

    def test_remark_on_second_subplot_attaches_to_second_viewbox(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:2], mode="subplot")
        QCoreApplication.processEvents()
        second_handle = canvas.axes_list[1]
        second_row = canvas.channel_data["torque"]
        idx = len(second_row[0]) // 2
        point = _viewport_point_for_data(
            canvas,
            second_handle,
            float(second_row[0][idx]),
            float(second_row[1][idx]),
        )

        canvas._annotations._add_remark(point)

        assert canvas._annotations.remarks[-1]["vb"] is second_handle.view_box

    def test_annotation_left_click_adds_on_release_not_press(self, qapp, monkeypatch):
        from PyQt5.QtCore import QPoint, Qt

        canvas = _pg_canvas(qapp)
        canvas.set_remark_enabled(True)
        point = QPoint(80, 90)
        added = []
        monkeypatch.setattr(
            canvas._annotations,
            "_add_remark",
            lambda pos: added.append(pos),
        )

        press_consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_press(point, Qt.LeftButton),
        )
        release_consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_release(point, Qt.LeftButton),
        )

        assert press_consumed is False
        assert release_consumed is True
        assert added == [point]

    def test_annotation_left_drag_does_not_add_remark(self, qapp, monkeypatch):
        from PyQt5.QtCore import QPoint, Qt

        canvas = _pg_canvas(qapp)
        canvas.set_remark_enabled(True)
        start = QPoint(80, 90)
        end = QPoint(140, 120)
        added = []
        monkeypatch.setattr(
            canvas._annotations,
            "_add_remark",
            lambda pos: added.append(pos),
        )

        canvas.eventFilter(canvas._glw.viewport(), self._mouse_press(start, Qt.LeftButton))
        move_consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_move(end, Qt.LeftButton),
        )
        release_consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_release(end, Qt.LeftButton),
        )

        assert move_consumed is False
        assert release_consumed is False
        assert added == []

    def test_annotation_mode_uses_bitmap_pen_cursor(self, qapp):
        from PyQt5.QtCore import Qt

        canvas = _pg_canvas(qapp)
        canvas.set_remark_enabled(True)

        assert canvas._glw.viewport().cursor().shape() == Qt.BitmapCursor

    def test_annotation_mode_left_press_on_existing_remark_allows_drag(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPoint, Qt

        canvas = _pg_canvas(qapp)
        canvas.set_remark_enabled(True)
        point = QPoint(80, 90)
        added = []
        monkeypatch.setattr(
            canvas._annotations,
            "_remark_item_at_viewport_pos",
            lambda _pos: object(),
            raising=False,
        )
        monkeypatch.setattr(
            canvas._annotations,
            "_add_remark",
            lambda pos: added.append(pos),
        )

        consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_press(point, Qt.LeftButton),
        )

        assert consumed is False
        assert added == []

    def test_annotation_mode_left_press_on_real_label_does_not_add_remark(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPoint, QPointF, Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        monkeypatch.setattr(
            canvas._annotations,
            "_nearest_data_point",
            lambda _pos: ("speed", 1.25, 42.5, "#1769e0"),
        )
        canvas._annotations._add_remark(QPoint(120, 100))
        remark = canvas._annotations.remarks[-1]
        label_pos = remark["text"].pos()
        scene_pos = remark["vb"].mapViewToScene(
            QPointF(label_pos.x(), label_pos.y())
        )
        label_viewport_pos = canvas._glw.mapFromScene(scene_pos)

        canvas.set_remark_enabled(True)
        consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_press(label_viewport_pos, Qt.LeftButton),
        )

        assert consumed is False
        assert len(canvas._annotations.remarks) == 1
        assert canvas._annotations.remarks[-1] is remark

    def test_annotation_mode_right_press_deletes_nearest_remark(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPoint, Qt

        canvas = _pg_canvas(qapp)
        canvas.set_remark_enabled(True)
        point = QPoint(80, 90)
        scene_pos = object()
        removed = []
        monkeypatch.setattr(canvas, "_viewport_pos_to_scene", lambda _pos: scene_pos)
        monkeypatch.setattr(
            canvas._annotations,
            "_remove_remark_at",
            lambda sp: removed.append(sp),
        )

        consumed = canvas.eventFilter(
            canvas._glw.viewport(),
            self._mouse_press(point, Qt.RightButton),
        )

        assert consumed is True
        assert removed == [scene_pos]

    def _mouse_press(self, point, button):
        from PyQt5.QtCore import QEvent, Qt
        from PyQt5.QtGui import QMouseEvent

        return QMouseEvent(
            QEvent.MouseButtonPress, point, button, button, Qt.NoModifier,
        )

    def _mouse_move(self, point, held_button):
        from PyQt5.QtCore import QEvent, Qt
        from PyQt5.QtGui import QMouseEvent

        return QMouseEvent(
            QEvent.MouseMove, point, Qt.NoButton, held_button, Qt.NoModifier,
        )

    def _mouse_release(self, point, button):
        from PyQt5.QtCore import QEvent, Qt
        from PyQt5.QtGui import QMouseEvent

        return QMouseEvent(
            QEvent.MouseButtonRelease, point, button, Qt.NoButton, Qt.NoModifier,
        )


class TestTimeDomainCanvasPGContract:
    """Pin the compatibility surface design §3.1 + §5.5 require so the
    new pyqtgraph canvas is a drop-in for the matplotlib TimeDomainCanvas.

    Per the codex-phantom-api-surface-guards lesson, every test constructs
    a REAL TimeDomainCanvasPG. No MagicMock canvases. Per the
    branch-reached-is-not-behavior-correct lesson, each test asserts a
    behavioral property (signal payload string, attribute presence,
    method callability), not "the constructor returned".
    """

    def test_cursor_signals_exposed_with_exact_payload_shapes(self, qapp):
        """Design §3.1: cursor pyqtSignals keep exact payload shapes
        downstream consumers (TimeChartCard, MainWindow) rely on."""
        from PyQt5.QtCore import pyqtBoundSignal

        canvas = _pg_canvas(qapp)
        expected = {
            "cursor_info": "cursor_info(QString)",
            "single_cursor_rows": "single_cursor_rows(PyQt_PyObject)",
            "dual_cursor_info": "dual_cursor_info(QString)",
            "span_selected": "span_selected(double,double)",
            "overlay_channel_selected": "overlay_channel_selected(PyQt_PyObject)",
        }
        for name, want_sig in expected.items():
            bound = getattr(canvas, name, None)
            assert bound is not None, f"signal {name!r} missing on TimeDomainCanvasPG"
            assert isinstance(bound, pyqtBoundSignal), (
                f"attribute {name!r} is not a pyqtBoundSignal (got {type(bound)!r})"
            )
            got = _pg_signal_signature(bound)
            assert got == want_sig, (
                f"signal {name!r}: expected {want_sig!r}, got {got!r}"
            )

    def test_plot_channels_accepts_row_shape_and_stores_raw_channel_data(self, qapp):
        """Design §4.2 + main_window.py:984-990: ``plot_channels`` must
        accept ``(name, True, x_axis, sig, color, unit, fid)`` and keep
        ``channel_data[name] == (t, sig, color, unit)`` — raw arrays, NOT
        envelope output."""
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 200, dtype=np.float64)
        sig = np.sin(2 * np.pi * 5 * t).astype(np.float64)
        color = "#ef4444"
        unit = "Nm"
        canvas.plot_channels(
            [("torque", True, t, sig, color, unit, "fid-1")], mode="overlay"
        )
        assert "torque" in canvas.channel_data
        stored = canvas.channel_data["torque"]
        assert isinstance(stored, tuple) and len(stored) == 4, (
            f"channel_data['torque'] must be a 4-tuple, got {stored!r}"
        )
        got_t, got_sig, got_color, got_unit = stored
        np.testing.assert_array_equal(np.asarray(got_t), t)
        np.testing.assert_array_equal(np.asarray(got_sig), sig)
        assert got_color == color
        assert got_unit == unit

    def test_plot_channels_accepts_legacy_six_tuple_row(self, qapp):
        """Backward compatibility with the legacy 6-tuple row shape
        ``(name, True, t, sig, color, unit)`` — required because the
        contract test (test_timedomain_canvas_contract.py) feeds the
        old shape and we must remain a drop-in."""
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        sig = (t * 2).astype(np.float64)
        canvas.plot_channels(
            [("speed", True, t, sig, "#00b894", "rpm")], mode="overlay"
        )
        assert "speed" in canvas.channel_data
        got_t, got_sig, got_color, got_unit = canvas.channel_data["speed"]
        np.testing.assert_array_equal(np.asarray(got_t), t)
        np.testing.assert_array_equal(np.asarray(got_sig), sig)
        assert got_color == "#00b894"
        assert got_unit == "rpm"

    def test_compatibility_surfaces_exist_after_plot(self, qapp):
        """Design §5.5: ``axes_list``, ``_channel_lines``,
        ``_primary_xaxis_ax`` must exist with the expected accessor
        shape after plot_channels."""
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        sig = np.sin(t).astype(np.float64)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])

        assert hasattr(canvas, "axes_list")
        assert len(canvas.axes_list) >= 1
        # Each axis-handle entry must satisfy AxisHandle (get_xlim/set_xlim).
        ax0 = canvas.axes_list[0]
        assert callable(getattr(ax0, "get_xlim", None))
        assert callable(getattr(ax0, "set_xlim", None))

        assert hasattr(canvas, "_channel_lines")
        assert "a" in canvas._channel_lines
        # _channel_lines[name] must be a (axis_facade, line_facade) pair.
        ax_facade, line_facade = canvas._channel_lines["a"]
        assert ax_facade is ax0
        # The line facade must satisfy the LineHandle Protocol: get/set
        # color, get_label, get_visible. (Per design §5.3 — same shape
        # as AxisHandle.get_lines() entries.)
        assert callable(getattr(line_facade, "get_color", None))
        assert callable(getattr(line_facade, "set_color", None))
        assert callable(getattr(line_facade, "get_label", None))
        assert callable(getattr(line_facade, "get_visible", None))

        assert hasattr(canvas, "_primary_xaxis_ax")
        assert canvas._primary_xaxis_ax is not None
        # Primary axis facade must expose get_xlim/set_xlim.
        assert callable(getattr(canvas._primary_xaxis_ax, "get_xlim", None))
        assert callable(getattr(canvas._primary_xaxis_ax, "set_xlim", None))

    def test_render_profiles_are_canvas_owned_and_cleared(self, qapp):
        canvas = _pg_canvas(qapp)
        assert canvas._channel_render_profiles == {}

        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        sig = np.sin(t).astype(np.float64)
        canvas.plot_channels([
            ("a", True, t, sig, "#1769e0", "u", "fid-1"),
        ])
        assert canvas._channel_render_profiles

        canvas.clear()
        assert canvas._channel_render_profiles == {}

    def test_canvas_has_no_ownerless_refresh_attribute(self, qapp):
        canvas = _pg_canvas(qapp)
        assert "_refresh" not in vars(canvas)

    def test_cursor_state_methods_callable(self, qapp):
        """``set_cursor_visible``, ``set_dual_cursor_mode``,
        ``reset_cursor_state`` are part of the public surface MainWindow
        relies on (main_window.py:347-349, :680-685). Each must be
        callable without raising on an unplotted canvas, and
        ``reset_cursor_state`` must clear the dual cursor placement."""
        canvas = _pg_canvas(qapp)
        # All must accept being called on an empty canvas.
        canvas.set_cursor_visible(True)
        canvas.set_cursor_visible(False)
        canvas.set_dual_cursor_mode(True)
        canvas.set_dual_cursor_mode(False)
        # After putting the dual cursor in some state, reset_cursor_state
        # must restore the placing='A' / _ax=None / _bx=None invariant.
        canvas._cursor.ax = 0.25
        canvas._cursor.bx = 0.75
        canvas._cursor.placing = "B"
        canvas.reset_cursor_state()
        assert canvas._cursor.ax is None
        assert canvas._cursor.bx is None
        assert canvas._cursor.placing == "A"

    def test_get_statistics_reads_raw_channel_data_not_envelope_output(self, qapp):
        """Design §4.2: ``get_statistics`` MUST read raw arrays from
        ``channel_data``. Poisoning the envelope cache (the curve-layer
        cache the new canvas owns) must not perturb the stats — proving
        stats and envelope output are decoupled, same invariant as the
        matplotlib path (tests/ui/test_timedomain_canvas_contract.py)."""
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 256, dtype=np.float64)
        sig = np.linspace(-1.0, 1.0, 256, dtype=np.float64)
        canvas.plot_channels(
            [("speed", True, t, sig, "#00b894", "rpm", "fid-1")]
        )

        # Baseline stats from raw data.
        stats_before = canvas.get_statistics(time_range=(0.0, 1.0))
        assert "speed" in stats_before
        assert stats_before["speed"]["min"] == pytest.approx(-1.0)
        assert stats_before["speed"]["max"] == pytest.approx(1.0)
        assert stats_before["speed"]["mean"] == pytest.approx(0.0, abs=1e-12)

        # Poison the curve-layer/path cache: get_statistics must not
        # consult it. We don't lock to a specific dict layout — instead
        # we set wildly-outside-the-data values into channel_data for a
        # bogus channel name and assert the speed stats remain unchanged.
        # (Direct poisoning of channel_data['speed'] would change the
        # answer; that's the point — channel_data IS the source of truth.)
        # Probe the curve-cache layer directly.
        cache = getattr(canvas, "_curve_path_cache", None)
        assert cache is not None, (
            "TimeDomainCanvasPG must expose _curve_path_cache as a viewport "
            "cache seam (design §5.2)."
        )
        sentinel_key = ("__poison__", "speed", 0, 1, 100)
        cache[sentinel_key] = ("poisoned",)  # opaque payload; stats must not touch it

        stats_after = canvas.get_statistics(time_range=(0.0, 1.0))
        assert stats_after["speed"]["min"] == pytest.approx(-1.0)
        assert stats_after["speed"]["max"] == pytest.approx(1.0)
        assert stats_after["speed"]["mean"] == pytest.approx(0.0, abs=1e-12)
        # The poisoned key remains untouched: reads do not mutate the cache.
        assert sentinel_key in cache

    def test_enable_span_selector_stores_callback_but_does_not_auto_enable(
        self, qapp,
    ):
        """Design §4.2 invariant + main_window.py:993-996: the always-on
        SpanSelector was retired. ``enable_span_selector(cb)`` must remain
        callable (compatibility surface) but ``plot_time`` (parent flow)
        does not invoke it, and calling it directly here must NOT install
        an active drag-to-select gesture on the canvas."""
        canvas = _pg_canvas(qapp)
        captured = []
        canvas.enable_span_selector(lambda lo, hi: captured.append((lo, hi)))
        # Compatibility-only: span_selector attribute is not active.
        # The new canvas only stores the callback; no drag handler is wired.
        assert hasattr(canvas, "span_selector")
        # span_selected signal is still part of the surface even though
        # no drag was wired.
        assert hasattr(canvas, "span_selected")
        # No callback ever fired without user gesture.
        assert captured == []

    def test_flush_pending_refresh_is_callable_and_safe_when_empty(self, qapp):
        """``_flush_pending_refresh`` is called by MainWindow even when
        the canvas was just cleared (main_window.py:443-448). It must
        not raise on an empty canvas state."""
        canvas = _pg_canvas(qapp)
        # Must be safe on a fresh, never-plotted canvas.
        canvas._flush_pending_refresh()
        # And after a plot but with no scheduled refresh.
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        sig = np.sin(t).astype(np.float64)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])
        canvas._flush_pending_refresh()

    def test_draw_idle_and_clear_callable(self, qapp):
        """Compatibility surface from canvases.TimeDomainCanvas. Both
        callable on a fresh canvas without raising."""
        canvas = _pg_canvas(qapp)
        canvas.draw_idle()
        canvas.clear()
        canvas.draw_idle()

    def test_empty_hint_is_replaced_by_next_plot(self, qapp):
        canvas = _pg_canvas(qapp)

        canvas.show_empty_hint("已选择 2 个通道，当前均已隐藏")

        assert canvas._empty_hint_item is not None
        assert canvas._empty_hint_text == "已选择 2 个通道，当前均已隐藏"
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, np.sin(t), "#1769e0", "rpm", "fid-1")
        ])
        assert canvas._empty_hint_item is None
        assert canvas._empty_hint_text == ""


class TestTimeDomainCanvasPGCurveCache:
    """Custom curve-layer cache (design §5.2) is the core perf delivery
    of T5. Test from the consumer side (a real set_xlim call) per the
    signal-processing/2026-04-25-cache-consumer-must-be-grepped-not-just-surface
    lesson — we don't just exercise the cache method, we verify the
    production hot path populates the cache via a real range change.
    """

    def test_cache_starts_empty_after_construction(self, qapp):
        canvas = _pg_canvas(qapp)
        assert hasattr(canvas, "_curve_path_cache"), (
            "TimeDomainCanvasPG must expose _curve_path_cache (design §5.2)"
        )
        assert len(canvas._curve_path_cache) == 0

    def test_last_range_key_populates_after_set_xlim(self, qapp):
        """Range change must trigger the visible envelope refresh and record
        the last range key used to gate redundant setData work.
        """
        canvas = _pg_canvas(qapp)
        n = 50_000
        t = np.linspace(0.0, 10.0, n, dtype=np.float64)
        sig = (np.sin(2 * np.pi * 1.3 * t) + 0.5 * np.cos(2 * np.pi * 6.1 * t)).astype(
            np.float64
        )
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])

        # Drive a real range change; the cache populate happens inside
        # the production hot path, not via a private direct call.
        canvas.set_xlim(2.0, 5.0)
        canvas._flush_pending_refresh()

        assert canvas._last_range_key.get("a") is not None
        assert canvas._last_range_key["a"][0] == "a"

    def test_two_different_xlims_produce_two_different_range_keys(self, qapp):
        """Per the 2026-05-19-branch-reached-is-not-behavior-correct lesson:
        two different xlims must produce two different range keys — proving
        the refresh gate sees distinct frames."""
        canvas = _pg_canvas(qapp)
        n = 50_000
        t = np.linspace(0.0, 10.0, n, dtype=np.float64)
        sig = np.sin(2 * np.pi * 1.3 * t).astype(np.float64)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])

        canvas.set_xlim(1.0, 4.0)
        canvas._flush_pending_refresh()
        key_after_first = canvas._last_range_key.get("a")
        assert key_after_first is not None

        canvas.set_xlim(6.0, 9.0)
        canvas._flush_pending_refresh()
        key_after_second = canvas._last_range_key.get("a")

        assert key_after_second is not None
        assert key_after_second != key_after_first

    def test_same_xlim_replay_keeps_same_range_key(self, qapp):
        """Per pyqt-ui/2026-04-25-cache-invalidation-event-conditional:
        invalidation/repopulation must be gated on a state diff, not on
        every event tick. Two consecutive flushes with identical xlim keep
        the same gate key."""
        canvas = _pg_canvas(qapp)
        n = 20_000
        t = np.linspace(0.0, 10.0, n, dtype=np.float64)
        sig = np.sin(2 * np.pi * 1.3 * t).astype(np.float64)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])

        canvas.set_xlim(2.0, 5.0)
        canvas._flush_pending_refresh()
        key_after_first = canvas._last_range_key.get("a")

        # No range mutation between flushes — cache size must not grow.
        canvas._flush_pending_refresh()
        key_after_second = canvas._last_range_key.get("a")
        assert key_after_second == key_after_first

    def test_positions_envelope_is_consumed_by_canvas_hot_path(
        self, qapp, monkeypatch,
    ):
        """Per signal-processing/2026-04-25-cache-consumer-must-be-grepped-not-just-surface:
        the cache+envelope plumbing is dead code unless the production
        hot path actually CALLS positions_envelope. Wire a call-count
        spy onto the module function and assert the canvas drives it.
        """
        from mf4_analyzer.signal import _envelope_cutils as ec

        n = 50_000
        t = np.linspace(0.0, 10.0, n, dtype=np.float64)
        sig = np.sin(2 * np.pi * 1.3 * t).astype(np.float64)

        original = ec.positions_envelope
        call_count = {"n": 0}

        def _spy(*args, **kwargs):
            call_count["n"] += 1
            return original(*args, **kwargs)

        # Patch via the canvas module too so we count the call regardless
        # of which import path the canvas uses (from-import vs. attribute).
        from mf4_analyzer.ui import pg_canvases
        monkeypatch.setattr(ec, "positions_envelope", _spy)
        if hasattr(pg_canvases, "positions_envelope"):
            monkeypatch.setattr(pg_canvases, "positions_envelope", _spy)

        canvas = _pg_canvas(qapp)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])
        canvas.set_xlim(1.0, 6.0)
        canvas._flush_pending_refresh()

        assert call_count["n"] >= 1, (
            "TimeDomainCanvasPG hot path must call positions_envelope on "
            "set_xlim; otherwise the curve-layer cache plumbing is dead "
            "code (see cache-consumer-must-be-grepped-not-just-surface)."
        )

    def test_visible_curve_data_updates_to_viewport_envelope_after_xlim(self, qapp):
        """Regression for the UI gap report: computing the viewport envelope
        is not enough; the visible PlotDataItem must display that envelope.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        n = 50_000
        t = np.linspace(0.0, 10.0, n, dtype=np.float64)
        sig = (
            np.sin(2 * np.pi * 1.3 * t)
            + 0.5 * np.cos(2 * np.pi * 6.1 * t)
        ).astype(np.float64)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])
        QCoreApplication.processEvents()

        _axis_handle, line_handle = canvas._channel_lines["a"]
        pdi = line_handle.plot_data_item
        bind_x, bind_y = pdi.getData()
        assert float(np.nanmin(bind_x)) == pytest.approx(0.0, abs=1e-9)
        assert float(np.nanmax(bind_x)) == pytest.approx(10.0, abs=1e-9)

        canvas.set_xlim(2.0, 5.0)
        canvas._flush_pending_refresh()
        QCoreApplication.processEvents()

        view_x, view_y = pdi.getData()
        assert view_x is not None and view_y is not None
        # Settled geometry contains the requested viewport plus 25% headroom
        # on each side, so the next in-buffer interaction can transform it
        # without another setData.
        assert float(np.nanmin(view_x)) <= 2.0
        assert float(np.nanmax(view_x)) >= 5.0
        assert float(np.nanmin(view_x)) >= 1.25 - 1e-3
        assert float(np.nanmax(view_x)) <= 5.75 + 1e-3
        assert not (
            len(bind_x) == len(view_x)
            and np.array_equal(np.asarray(bind_x), np.asarray(view_x))
            and np.array_equal(np.asarray(bind_y), np.asarray(view_y))
        ), "visible curve data stayed on the full-range bind envelope"

    def test_refresh_visible_data_does_not_build_unused_path_or_pixmap(
        self, qapp, monkeypatch,
    ):
        """Followup regression: once PlotDataItem.setData is the visible
        render truth, the old QPainterPath/QPixmap seam must not stay on the
        pan hot path as unread work.
        """
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1])

        monkeypatch.setattr(
            canvas,
            "_build_painter_path",
            lambda *args, **kwargs: pytest.fail("unused painter path was built"),
        )
        monkeypatch.setattr(
            canvas,
            "_render_path_to_pixmap",
            lambda *args, **kwargs: pytest.fail("unused pixmap was built"),
        )

        canvas.set_xlim(0.1, 0.8)
        canvas._flush_pending_refresh()


class TestTimeDomainCanvasPGScreenshotGrab:
    """Per lesson codex-visual-parity-rendered-screenshot: render at
    least one offscreen screenshot and gate on geometry, not pixel-byte
    equality (that's T7's job). Also per
    pyqt-ui/2026-04-25-tightbbox-survives-offscreen-qt: provide a
    degenerate-rect fallback."""

    def test_grab_pixmap_returns_non_null_pixmap_with_geometry(self, qapp, tmp_path):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 1_000, dtype=np.float64)
        sig = np.sin(2 * np.pi * 5 * t).astype(np.float64)
        canvas.plot_channels(
            [("speed", True, t, sig, "#1769e0", "rpm", "fid-1")]
        )
        QCoreApplication.processEvents()

        pix = canvas.grab_pixmap()
        assert pix is not None
        assert not pix.isNull(), "grab_pixmap returned a null pixmap"
        # Geometry gate (NOT pixel-byte equality — T7's job).
        assert pix.width() > 0, f"pix.width()={pix.width()}"
        assert pix.height() > 0, f"pix.height()={pix.height()}"

        # And write to /tmp so a human reviewer can inspect the rendered
        # offscreen output.
        out_path = "/tmp/pg_skeleton_single_channel.png"
        ok = pix.save(out_path)
        assert ok, f"failed to write screenshot to {out_path!r}"

    def test_curves_antialiased_context_enables_then_restores(self, qapp):
        """Export must render crisp (anti-aliased) curves even though
        interactive panning keeps AA off for speed (commit 4734d7f4). The
        context manager flips every curve to antialias=True for its body and
        restores the prior (off) state on exit — no permanent perf hit."""
        from PyQt5.QtCore import QCoreApplication
        import pyqtgraph as pg

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        curves = [it for it in canvas._glw.scene().items()
                  if isinstance(it, pg.PlotCurveItem)]
        assert curves, "expected PlotCurveItem(s) on the scene"
        before = [bool(c.opts.get("antialias")) for c in curves]

        with canvas._quality._curves_antialiased():
            inside = [bool(c.opts.get("antialias")) for c in curves]
        after = [bool(c.opts.get("antialias")) for c in curves]

        assert all(inside), "all curves must be anti-aliased inside the context"
        assert after == before, "antialias state must be restored on exit"

    def test_grab_pixmap_restores_curve_antialias(self, qapp):
        """grab_pixmap renders the export through the AA context, then leaves
        the curves exactly as it found them (interactive AA-off)."""
        from PyQt5.QtCore import QCoreApplication
        import pyqtgraph as pg

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        curves = [it for it in canvas._glw.scene().items()
                  if isinstance(it, pg.PlotCurveItem)]
        before = [bool(c.opts.get("antialias")) for c in curves]

        pix = canvas.grab_pixmap(scale=1.0)
        assert not pix.isNull()

        after = [bool(c.opts.get("antialias")) for c in curves]
        assert after == before, "grab_pixmap must restore the AA-off state"


# T5 — fill PgAxisHandle: verify it now delegates to a real pyqtgraph
# ViewBox/AxisItem pair instead of raising NotImplementedError. This
# class lives here (not in test_axis_handle.py) so T5's reach into the
# axis-handle module is exercised from the same file that drives the
# pyqtgraph canvas.

class TestPgAxisHandleDelegation:
    """The 17 AxisHandle Protocol methods on PgAxisHandle must delegate
    to a real pyqtgraph ``PlotItem``/``ViewBox``/``AxisItem`` triple —
    no more NotImplementedError stubs."""

    def _make(self, qapp):
        import os
        os.environ.setdefault("PYQTGRAPH_QT_LIB", "PyQt5")
        import pyqtgraph as pg
        from mf4_analyzer.ui._axis_handle import PgAxisHandle

        glw = pg.GraphicsLayoutWidget()
        glw.resize(640, 360)
        plot_item = glw.addPlot(row=0, col=0)
        handle = PgAxisHandle(plot_item=plot_item)
        return glw, plot_item, handle

    def test_get_set_xlim_roundtrips(self, qapp):
        _glw, _pi, h = self._make(qapp)
        h.set_xlim(0.0, 10.0)
        lo, hi = h.get_xlim()
        assert lo == pytest.approx(0.0)
        assert hi == pytest.approx(10.0)

    def test_get_set_ylim_roundtrips(self, qapp):
        _glw, _pi, h = self._make(qapp)
        h.set_ylim(-1.0, 1.0)
        lo, hi = h.get_ylim()
        assert lo == pytest.approx(-1.0)
        assert hi == pytest.approx(1.0)

    def test_xlabel_ylabel_title_roundtrip(self, qapp):
        _glw, _pi, h = self._make(qapp)
        h.set_xlabel("time (s)")
        h.set_ylabel("value")
        h.set_title("title")
        assert "time (s)" in h.get_xlabel()
        assert "value" in h.get_ylabel()
        assert "title" in h.get_title()

    def test_grid_toggle_is_noop_safe(self, qapp):
        _glw, _pi, h = self._make(qapp)
        # showGrid raises on unsupported args; we just need it to round
        # without crashing for both states.
        h.grid(True)
        h.grid(False)

    def test_get_lines_returns_line_handle_wrappers(self, qapp):
        _glw, pi, h = self._make(qapp)
        # Add a PlotDataItem so get_lines has something to see.
        import pyqtgraph as pg
        pdi = pi.plot([0.0, 1.0, 2.0], [0.0, 1.0, 4.0], pen=pg.mkPen("#1769e0"))
        lines = h.get_lines()
        assert len(lines) >= 1
        line = lines[0]
        # LineHandle Protocol — same surface as Mpl wrapper.
        assert callable(getattr(line, "get_label", None))
        assert callable(getattr(line, "get_color", None))
        assert callable(getattr(line, "set_color", None))
        assert callable(getattr(line, "get_visible", None))
        # set_color round-trips: read back via PlotDataItem pen color.
        line.set_color("#ef4444")
        # Color reads via PlotDataItem.opts['pen'].color().name().
        from PyQt5.QtGui import QPen
        pen = pdi.opts.get("pen")
        if isinstance(pen, QPen):
            assert pen.color().name() == "#ef4444"

    def test_get_mappables_empty_for_time_domain(self, qapp):
        _glw, _pi, h = self._make(qapp)
        # Time-domain has no images/colorscales — design §5.3.
        assert h.get_mappables() == []

    def test_request_redraw_does_not_raise(self, qapp):
        _glw, _pi, h = self._make(qapp)
        # Just verify it's callable and non-raising under offscreen Qt.
        h.request_redraw()

    def test_set_xscale_yscale_log_then_linear(self, qapp):
        _glw, pi, h = self._make(qapp)
        # ViewBox supports a log-scale flag via setLogMode on PlotItem.
        h.set_xscale("log")
        h.set_xscale("linear")
        h.set_yscale("log")
        h.set_yscale("linear")

    def test_autoscale_does_not_raise(self, qapp):
        _glw, pi, h = self._make(qapp)
        # Add data so there's something to autoscale to.
        import pyqtgraph as pg
        pi.plot([0.0, 1.0, 2.0], [0.0, 1.0, 4.0], pen=pg.mkPen("#1769e0"))
        h.autoscale()
        h.autoscale(axis="x")
        h.autoscale(axis="y")


# ---------------------------------------------------------------------------
# T6 — Subplot / overlay / cursor parity / scroll / xlim-preservation tests.
#
# These are append-only and start RED against the T5 canvas (subplot/overlay
# routing exists at construction but the visual rules, cursor signal
# emission, modifier-dispatched scroll, and mode-switch xlim capture are
# not implemented yet). They turn GREEN once T6 lands the behavior in
# mf4_analyzer/ui/pg_canvases.py.
#
# Every test in this block honors the
# signal-processing/2026-05-19-branch-reached-is-not-behavior-correct
# lesson: a single-frame "branch executed" assertion is never enough.
# Either we compare two frames with different inputs and demand strictly
# different outputs, or we string-match a payload byte-for-byte against
# the matplotlib reference renderer (cursor HTML parity).
# ---------------------------------------------------------------------------


def _five_channel_rows():
    """Construct 5 visible channel rows for plot_channels() tests.

    Returns the same row shape MainWindow passes: ``(name, True, t, sig,
    color, unit, fid)``. Different waveforms per channel ensure each
    inside-label-vs-outside placement and per-channel emphasis test can
    assert on something non-trivial.
    """
    t = np.linspace(0.0, 1.0, 2_000, dtype=np.float64)
    return [
        ("speed",    True, t, 1000.0 * np.sin(2 * np.pi * 5 * t),  "#1769e0", "rpm",  "fid-1"),
        ("torque",   True, t, 50.0 + 5.0 * np.cos(2 * np.pi * 3 * t), "#ef4444", "Nm",  "fid-1"),
        ("pressure", True, t, 0.2 * t + 0.1 * np.sin(2 * np.pi * 7 * t), "#00b894", "bar", "fid-1"),
        ("temp",     True, t, 60.0 + 2.0 * np.cos(2 * np.pi * 1.5 * t), "#fbbf24", "C",   "fid-1"),
        ("flow",     True, t, 1.0 + 0.3 * np.sin(2 * np.pi * 9 * t), "#a855f7", "L/s", "fid-1"),
    ]


def _view_state_key(data_id, name):
    return json.dumps([data_id, name], ensure_ascii=False, separators=(",", ":"))


def test_visible_range_changed_emits_on_restore_xlim(qtbot, qapp):
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    qtbot.addWidget(canvas)
    canvas.resize(600, 360)
    canvas.show()
    canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
    qapp.processEvents()

    seen = []
    canvas.visible_range_changed.connect(lambda: seen.append(True))
    canvas.restore_visible_xlim((0.2, 0.6))
    qapp.processEvents()

    assert len(seen) == 1


def _major_tick_labels(axis):
    levels = getattr(axis, "_tickLevels", None)
    assert levels is not None, "expected explicit X tick levels"
    assert len(levels) >= 1
    return list(levels[0])


def _drawn_tick_labels(axis):
    """Return the tick strings pyqtgraph would paint for ``axis`` now."""
    return [str(text) for _rect, _flags, text in _drawn_tick_text_specs(axis)]


def _drawn_tick_text_specs(axis):
    """Return ``(rect, flags, text)`` specs pyqtgraph would paint for ``axis``."""
    from PyQt5.QtGui import QPainter, QPicture

    picture = QPicture()
    painter = QPainter(picture)
    try:
        specs = axis.generateDrawSpecs(painter)
    finally:
        painter.end()
    assert specs is not None, "expected a realized AxisItem draw specification"
    return list(specs[2])


def _numeric_tick_texts(texts):
    numeric = []
    for text in texts:
        raw = str(text).strip().replace("−", "-").replace(",", "")
        if not raw:
            continue
        try:
            float(raw)
        except ValueError:
            continue
        numeric.append(str(text))
    return numeric


def _label_rects_for_axis(axis, values_and_labels, lo, hi):
    from PyQt5.QtGui import QFontMetrics
    from mf4_analyzer.ui.pg_canvases import _pg_chart_font

    width = float(axis.size().width())
    metrics = QFontMetrics(_pg_chart_font(9))
    rects = []
    span = float(hi - lo)
    assert span > 0
    for value, label in values_and_labels:
        x = (float(value) - float(lo)) / span * width
        try:
            w = float(metrics.horizontalAdvance(str(label)))
        except AttributeError:
            w = float(metrics.width(str(label)))
        rects.append((x - w / 2.0, x + w / 2.0, str(label)))
    return rects


def test_x_tick_target_count_used_when_width_allows(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1200, 700)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [("speed", True, t, np.sin(t), "#1769e0", "", "f")]
    canvas.plot_channels(rows, mode="subplot")
    QCoreApplication.processEvents()

    axis = canvas.axes_list[0].x_axis_item()

    canvas.set_tick_density(10, 6)
    QCoreApplication.processEvents()
    labels_10 = _major_tick_labels(axis)
    assert 9 <= len(labels_10) <= 11

    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()
    labels_20 = _major_tick_labels(axis)
    assert 18 <= len(labels_20) <= 21

    canvas.deleteLater()


def test_x_tick_target_count_backs_off_before_label_overlap(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(360, 360)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 1_000_000.0, 5000)
    rows = [("speed", True, t, np.sin(t / 100000.0), "#1769e0", "", "f")]
    canvas.plot_channels(rows, mode="subplot")
    canvas.set_tick_density(30, 6)
    QCoreApplication.processEvents()

    handle = canvas.axes_list[0]
    axis = handle.x_axis_item()
    lo, hi = handle.get_xlim()
    labels = _major_tick_labels(axis)
    rects = _label_rects_for_axis(axis, labels, lo, hi)

    assert len(labels) < 30
    previous_right = None
    for left, right, label in rects:
        assert left >= -0.5, f"label {label!r} overflows left edge"
        assert right <= float(axis.size().width()) + 0.5, (
            f"label {label!r} overflows right edge"
        )
        if previous_right is not None:
            assert left - previous_right >= 8.0, (
                f"adjacent X tick labels overlap: previous_right={previous_right}, "
                f"left={left}, label={label!r}"
            )
        previous_right = right

    canvas.deleteLater()


def test_target_x_ticks_refresh_after_xlim_change(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1000, 500)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [("speed", True, t, np.sin(t), "#1769e0", "", "f")]
    canvas.plot_channels(rows, mode="subplot")
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    handle = canvas.axes_list[0]
    before = [value for value, _label in _major_tick_labels(handle.x_axis_item())]
    handle.set_xlim(20.0, 40.0)
    canvas._flush_pending_refresh()
    QCoreApplication.processEvents()
    after = [value for value, _label in _major_tick_labels(handle.x_axis_item())]

    assert before != after
    assert min(after) >= 20.0 - 1e-9
    assert max(after) <= 40.0 + 1e-9
    assert 18 <= len(after) <= 21

    canvas.deleteLater()


@pytest.mark.parametrize(
    ("mode", "channel_count"),
    [
        pytest.param("subplot", 1, id="subplot-1"),
        pytest.param("subplot", 3, id="subplot-3"),
        pytest.param("overlay", 3, id="overlay-3"),
    ],
)
def test_x_ticks_and_bottom_geometry_stay_stable_before_zoom_settles(
    qapp, mode, channel_count,
):
    """The held-interaction frame keeps labels and bottom geometry stable.

    This deliberately inspects the frame before ``_flush_pending_refresh``:
    the settled frame was already covered, while the old explicit ticks could
    all fall outside the new range during the quiet window and temporarily
    collapse the bottom AxisItem.
    """
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1000, 600)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [
        (f"ch{i}", True, t, np.sin(t + i), "#1769e0", "", "f")
        for i in range(channel_count)
    ]
    canvas.plot_channels(rows, mode=mode)
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    if mode == "overlay":
        visible_handle = canvas._x_master_handle
    else:
        visible_handle = canvas.axes_list[-1]
    axis = visible_handle.x_axis_item()
    initial_explicit = _major_tick_labels(axis)
    assert _drawn_tick_labels(axis)
    QCoreApplication.processEvents()
    initial_axis_height = float(axis.height())
    initial_viewbox_bottom = float(
        visible_handle.view_box.sceneBoundingRect().bottom()
    )

    initial_values = sorted(float(value) for value, _label in initial_explicit)
    assert len(initial_values) >= 2
    gap_lo, gap_hi = initial_values[0], initial_values[1]
    gap = gap_hi - gap_lo
    zoom_lo = gap_lo + 0.2 * gap
    zoom_hi = gap_lo + 0.8 * gap
    assert not any(zoom_lo <= value <= zoom_hi for value in initial_values)

    canvas._begin_view_interaction()
    visible_handle.set_xlim(zoom_lo, zoom_hi)
    # Exercise the actual paint path before the held gesture is released.
    canvas.grab()
    interaction_labels = _drawn_tick_labels(axis)
    QCoreApplication.processEvents()
    interaction_axis_height = float(axis.height())
    interaction_viewbox_bottom = float(
        visible_handle.view_box.sceneBoundingRect().bottom()
    )

    assert interaction_labels, "zooming must not leave the X axis label-free"
    assert interaction_axis_height == pytest.approx(initial_axis_height, abs=0.5)
    assert interaction_viewbox_bottom == pytest.approx(
        initial_viewbox_bottom, abs=0.5,
    )
    if mode == "subplot" and channel_count > 1:
        hidden_heights = [
            float(handle.x_axis_item().height())
            for handle in canvas.axes_list[:-1]
        ]
        assert all(height <= 4.0 for height in hidden_heights)

    canvas._end_view_interaction()
    canvas._flush_pending_refresh()
    QCoreApplication.processEvents()
    settled_explicit = _major_tick_labels(axis)
    settled_labels = _drawn_tick_labels(axis)
    QCoreApplication.processEvents()

    assert settled_explicit
    assert settled_labels
    assert all(
        zoom_lo - 1e-9 <= float(value) <= zoom_hi + 1e-9
        for value, _label in settled_explicit
    )
    assert float(axis.height()) == pytest.approx(initial_axis_height, abs=0.5)
    assert float(visible_handle.view_box.sceneBoundingRect().bottom()) == pytest.approx(
        initial_viewbox_bottom, abs=0.5,
    )

    canvas.deleteLater()


def test_range_change_burst_resets_explicit_x_ticks_only_once(qapp, monkeypatch):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1000, 500)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [("speed", True, t, np.sin(t), "#1769e0", "", "f")]
    canvas.plot_channels(rows, mode="subplot")
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    controller = canvas._tick_density_controller
    calls = []
    original = type(controller)._reset_x_ticks_to_adaptive

    def _spy(self, axis):
        calls.append(axis)
        return original(self, axis)

    monkeypatch.setattr(type(controller), "_reset_x_ticks_to_adaptive", _spy)

    handle = canvas.axes_list[0]
    canvas._begin_view_interaction()
    handle.set_xlim(20.1, 20.4)
    handle.set_xlim(20.2, 20.5)
    handle.set_xlim(20.3, 20.6)

    assert len(calls) == 1
    assert getattr(handle.x_axis_item(), "_tickLevels", None) is None

    canvas._end_view_interaction()
    canvas._flush_pending_refresh()
    QCoreApplication.processEvents()
    assert getattr(handle.x_axis_item(), "_tickLevels", None) is not None

    canvas.deleteLater()


def test_target_x_ticks_refresh_after_reset_to_data_extents(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1200, 700)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [("speed", True, t, np.sin(t), "#1769e0", "", "f")]
    canvas.plot_channels(rows, mode="subplot")
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    handle = canvas.axes_list[0]
    handle.set_xlim(20.0, 40.0)
    canvas._flush_pending_refresh()
    QCoreApplication.processEvents()
    zoomed = [value for value, _label in _major_tick_labels(handle.x_axis_item())]
    assert min(zoomed) >= 20.0 - 1e-9
    assert max(zoomed) <= 40.0 + 1e-9

    canvas.reset_view_to_data_extents()
    QCoreApplication.processEvents()
    reset = [value for value, _label in _major_tick_labels(handle.x_axis_item())]

    assert 18 <= len(reset) <= 21
    assert min(reset) <= 10.0
    assert max(reset) >= 90.0

    canvas.deleteLater()


def test_target_x_ticks_refresh_after_resize_settle(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(420, 420)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [("speed", True, t, np.sin(t), "#1769e0", "", "f")]
    canvas.plot_channels(rows, mode="subplot")
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    handle = canvas.axes_list[0]
    axis = handle.x_axis_item()
    narrow_labels = _major_tick_labels(axis)
    assert len(narrow_labels) < 18

    canvas.resize(1200, 420)
    QCoreApplication.processEvents()
    canvas._on_resize_settled()
    QCoreApplication.processEvents()

    lo, hi = handle.get_xlim()
    wide_labels = _major_tick_labels(axis)
    rects = _label_rects_for_axis(axis, wide_labels, lo, hi)

    assert len(wide_labels) > len(narrow_labels)
    assert 18 <= len(wide_labels) <= 21

    previous_right = None
    for left, right, label in rects:
        assert left >= -0.5, f"label {label!r} overflows left edge"
        assert right <= float(axis.size().width()) + 0.5, (
            f"label {label!r} overflows right edge"
        )
        if previous_right is not None:
            assert left - previous_right >= 8.0, (
                f"adjacent X tick labels overlap: previous_right={previous_right}, "
                f"left={left}, label={label!r}"
            )
        previous_right = right

    canvas.deleteLater()


def test_subplot_rows_share_target_x_ticks(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1200, 800)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [
        (f"ch{i}", True, t, np.sin(t + i), "#1769e0", "", "f")
        for i in range(3)
    ]
    canvas.plot_channels(rows, mode="subplot")
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    tick_sets = [
        tuple(value for value, _label in _major_tick_labels(handle.x_axis_item()))
        for handle in canvas.axes_list
    ]
    assert len(set(tick_sets)) == 1
    assert 18 <= len(tick_sets[0]) <= 21

    canvas.deleteLater()


def test_overlay_target_x_ticks_apply_to_x_master_axis(qapp):
    from PyQt5.QtCore import QCoreApplication
    from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

    canvas = TimeDomainCanvasPG()
    canvas.resize(1200, 700)
    canvas.show()
    QCoreApplication.processEvents()

    t = np.linspace(0.0, 100.0, 5000)
    rows = [
        (f"ch{i}", True, t, np.sin(t + i), "#1769e0", "", "f")
        for i in range(3)
    ]
    canvas.plot_channels(rows, mode="overlay")
    canvas.set_tick_density(20, 6)
    QCoreApplication.processEvents()

    axis = canvas._x_master_handle.x_axis_item()
    labels = _major_tick_labels(axis)
    assert 18 <= len(labels) <= 21

    canvas.deleteLater()


class TestTimeDomainCanvasPGSubplotMode:
    """5 channels in subplot mode → 5 stacked PlotItems sharing the X
    axis. Sync xlim via the primary axis. Inside-vs-outside label
    placement follows the SAME bbox-overlap rule as
    canvases.py:_subplot_ylabels_need_inside_labels (no fixed 5-10%
    offset, design §0 correction)."""

    def test_all_time_domain_axes_disable_auto_si_prefix(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        rows = [
            ("speed", True, t, np.linspace(0.0, 10000.0, t.size), "#1769e0", "rpm", "fid-1"),
            ("torque", True, t, np.linspace(-5000.0, 5000.0, t.size), "#ef4444", "Nm", "fid-1"),
        ]

        for mode in ("subplot", "single", "overlay"):
            canvas.plot_channels(rows[:1] if mode == "single" else rows, mode=mode)
            QCoreApplication.processEvents()

            plot_items = []
            if canvas._x_master_handle is not None:
                plot_items.append(canvas._x_master_handle.plot_item)
            plot_items.extend(handle.plot_item for handle in canvas.axes_list)
            axis_items = []
            for plot_item in dict.fromkeys(item for item in plot_items if item is not None):
                axis_items.extend(plot_item.getAxis(name) for name in ("left", "right", "bottom"))
            axis_items.extend(handle.y_axis_item() for handle in canvas.axes_list)

            assert axis_items
            assert all(getattr(axis, "autoSIPrefix", None) is False for axis in axis_items)

    def test_canvas_chrome_margins_are_tight(self, qapp):
        """The plot area must use most of the widget. pyqtgraph defaults to a
        9px outer gutter + 8px inter-row spacing — wasted chrome. We tighten
        the central layout so subplots get more drawing area (axis tick text
        lives in each PlotItem's own band, not this outer margin)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        layout = canvas._glw.ci.layout
        left, top, right, bottom = layout.getContentsMargins()
        assert max(left, top, right, bottom) <= 3, (
            f"outer chrome margin too large: {(left, top, right, bottom)}"
        )
        assert layout.verticalSpacing() <= 3, (
            f"inter-subplot spacing too large: {layout.verticalSpacing()}"
        )

    def test_subplot_builds_five_plot_items_sharing_x_axis(self, qapp):
        """Two-frame state change (branch-reached lesson): assert that
        moving the primary axis xlim propagates to a non-primary subplot
        sibling. A single-frame "axes_list has 5 entries" assertion
        would only prove construction ran, not that sharing works."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        assert len(canvas.axes_list) == 5, (
            f"subplot mode must build one axis per visible channel; "
            f"got {len(canvas.axes_list)}"
        )

        primary = canvas._primary_xaxis_ax
        assert primary is not None

        # State A: set primary xlim to a known window.
        primary.set_xlim(0.10, 0.20)
        QCoreApplication.processEvents()
        # ALL 5 axes must follow (not just axes_list[2]). Pin the
        # exact (lo, hi) tuple per subplot. The codex-plan-spec-literal-
        # evidence gate requires comparing exact tuples, not "close
        # enough" — pytest.approx already gives us the rounding cushion
        # without weakening the assertion to "any movement happened".
        windows_a = [tuple(ax.get_xlim()) for ax in canvas.axes_list]
        for i, (lo, hi) in enumerate(windows_a):
            assert lo == pytest.approx(0.10, abs=1e-6), (
                f"state A axis {i} lo={lo!r}, expected 0.10"
            )
            assert hi == pytest.approx(0.20, abs=1e-6), (
                f"state A axis {i} hi={hi!r}, expected 0.20"
            )

        # State B: a strictly different window.
        primary.set_xlim(0.40, 0.55)
        QCoreApplication.processEvents()
        windows_b = [tuple(ax.get_xlim()) for ax in canvas.axes_list]
        for i, (lo, hi) in enumerate(windows_b):
            assert lo == pytest.approx(0.40, abs=1e-6), (
                f"state B axis {i} lo={lo!r}, expected 0.40"
            )
            assert hi == pytest.approx(0.55, abs=1e-6), (
                f"state B axis {i} hi={hi!r}, expected 0.55"
            )

        # Two-frame strict difference (signal-processing lesson): every
        # axis moved between state A and state B.
        for i in range(len(canvas.axes_list)):
            assert windows_a[i] != windows_b[i], (
                f"axis {i} did not change between state A and B "
                f"(windows_a[{i}]={windows_a[i]!r}, windows_b[{i}]={windows_b[i]!r})"
            )

    def test_subplot_primary_xlim_updates_visible_bottom_axis_numbers(self, qapp):
        """Range propagation must update the bottom AxisItem too. Otherwise
        curves move to the requested window while the visible X numbers stay
        stuck at their old range."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()

        bottom_axis = canvas.axes_list[-1].plot_item.getAxis("bottom")
        canvas._primary_xaxis_ax.set_xlim(0.20, 0.40)
        QCoreApplication.processEvents()

        assert canvas.axes_list[-1].get_xlim() == pytest.approx((0.20, 0.40))
        assert tuple(bottom_axis.range) == pytest.approx((0.20, 0.40))

    def test_visible_xlim_restore_updates_visible_bottom_axis_numbers(self, qapp):
        """The public view-state API must reuse the protected X restore path
        so bottom AxisItem tick numbers stay synchronized."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        assert canvas.get_visible_xlim() is None

        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()

        bottom_axis = canvas.axes_list[-1].plot_item.getAxis("bottom")
        canvas.restore_visible_xlim((0.25, 0.50))
        QCoreApplication.processEvents()

        assert canvas.get_visible_xlim() == pytest.approx((0.25, 0.50))
        assert canvas.axes_list[-1].get_xlim() == pytest.approx((0.25, 0.50))
        assert tuple(bottom_axis.range) == pytest.approx((0.25, 0.50))

    def test_visible_ylims_roundtrip_and_missing_channels_are_skipped(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:2], mode="subplot")
        QCoreApplication.processEvents()

        speed = canvas._channel_lines["speed"][0]
        torque = canvas._channel_lines["torque"][0]
        speed.set_ylim(-1200.0, 1200.0)
        torque.set_ylim(40.0, 60.0)
        expected = canvas.get_visible_ylims()
        assert expected == {
            _view_state_key("fid-1", "speed"): pytest.approx((-1200.0, 1200.0)),
            _view_state_key("fid-1", "torque"): pytest.approx((40.0, 60.0)),
        }

        speed.set_ylim(-1.0, 1.0)
        torque.set_ylim(-2.0, 2.0)
        canvas.restore_visible_ylims({"missing": (0.0, 1.0)})
        assert speed.get_ylim() == pytest.approx((-1.0, 1.0))
        assert torque.get_ylim() == pytest.approx((-2.0, 2.0))

        canvas.restore_visible_ylims({**expected, "missing": (0.0, 1.0)})
        assert speed.get_ylim() == pytest.approx((-1200.0, 1200.0))
        assert torque.get_ylim() == pytest.approx((40.0, 60.0))

    def test_restore_visible_ylims_fits_new_overlay_channel_to_visible_x(self, qapp):
        """A newly checked overlay channel has no saved ylim yet.

        Rebuilds with ``defer_first_frame=True`` bind empty curves while the
        view restores X. Existing channels then get saved ylims back; the new
        channel must use the same visible-X raw-data fit as the context-menu
        Y-autofit path instead of staying on the empty/default range.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 1001, dtype=np.float64)
        speed = np.sin(t)
        torque = 50.0 + np.cos(t)
        pressure = 100.0 + 5.0 * np.sin(t)
        pressure[-1] = 1_000_000.0
        base_rows = [
            ("speed", True, t, speed, "#1769e0", "rpm", "fid-1"),
            ("torque", True, t, torque, "#ef4444", "Nm", "fid-1"),
        ]
        canvas.plot_channels(base_rows, mode="overlay")
        canvas.restore_visible_xlim((2.0, 3.0))
        QCoreApplication.processEvents()

        canvas._channel_lines["speed"][0].set_ylim(-10.0, 10.0)
        canvas._channel_lines["torque"][0].set_ylim(40.0, 60.0)
        saved_ylims = canvas.get_visible_ylims()

        rows_with_new_channel = [
            *base_rows,
            ("pressure", True, t, pressure, "#00b894", "bar", "fid-1"),
        ]
        canvas.plot_channels(
            rows_with_new_channel,
            mode="overlay",
            defer_first_frame=True,
        )
        canvas.restore_visible_xlim((2.0, 3.0))
        canvas.restore_visible_ylims(saved_ylims)
        QCoreApplication.processEvents()

        assert canvas.get_visible_ylims()[_view_state_key("fid-1", "speed")] == (
            pytest.approx((-10.0, 10.0))
        )
        assert canvas.get_visible_ylims()[_view_state_key("fid-1", "torque")] == (
            pytest.approx((40.0, 60.0))
        )

        pressure_ylim = canvas.get_visible_ylims()[
            _view_state_key("fid-1", "pressure")
        ]
        visible = pressure[(t >= 2.0) & (t <= 3.0)]
        assert pressure_ylim[0] <= float(visible.min())
        assert pressure_ylim[1] >= float(visible.max())
        assert pressure_ylim[1] < 200.0

    def test_restore_visible_ylims_shared_handle_keeps_persisted_range(self, qapp):
        """A missing-ylim sibling must not overwrite a shared overlay handle.

        YP: measurement keeps WWT 0..0.2; the red tolerance line has no saved
        ylim and would otherwise fit ~0.0944..0.1064 over the shared axis.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 1001, dtype=np.float64)
        meas = np.linspace(0.0, 0.2, t.size, dtype=np.float64)
        tol = np.linspace(0.0944, 0.1064, t.size, dtype=np.float64)
        gid = "window-0-axis-yp"
        rows = [
            ("meas", True, t, meas, "#000080", "mm", "fid-1", {"axis_group": gid}),
            ("tol", True, t, tol, "#ff0000", "mm", "fid-1", {"axis_group": gid}),
        ]
        canvas.plot_channels(rows, mode="overlay", defer_first_frame=True)
        canvas.restore_visible_xlim((0.0, 10.0), flush=False)
        meas_key = _view_state_key("fid-1", "meas")
        canvas.restore_visible_ylims({meas_key: (0.0, 0.2)})
        QCoreApplication.processEvents()

        assert len(canvas.axes_list) == 1
        handle = canvas.axes_list[0]
        assert handle.get_ylim() == pytest.approx((0.0, 0.2))
        captured = canvas.get_visible_ylims()
        assert captured[meas_key] == pytest.approx((0.0, 0.2))
        assert captured[_view_state_key("fid-1", "tol")] == pytest.approx((0.0, 0.2))

    def test_restore_visible_ylims_empty_fits_each_handle_from_data(self, qapp):
        """A view with no saved ylims must not stay on the 0..1 placeholder."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 200, dtype=np.float64)
        low = 10.0 + t
        high = 100.0 + 5.0 * t
        rows = [
            ("low", True, t, low, "#1769e0", "u", "fid-1"),
            ("high", True, t, high, "#ef4444", "u", "fid-1"),
        ]
        canvas.plot_channels(rows, mode="overlay", defer_first_frame=True)
        canvas.restore_visible_xlim((0.0, 1.0), flush=False)
        canvas.restore_visible_ylims({})
        QCoreApplication.processEvents()

        assert len(canvas.axes_list) == 2
        low_ylim = canvas.get_visible_ylims()[_view_state_key("fid-1", "low")]
        high_ylim = canvas.get_visible_ylims()[_view_state_key("fid-1", "high")]
        assert low_ylim[0] <= float(low.min())
        assert low_ylim[1] >= float(low.max())
        assert high_ylim[0] <= float(high.min())
        assert high_ylim[1] >= float(high.max())
        assert low_ylim != pytest.approx((0.0, 1.0))
        assert high_ylim != pytest.approx((0.0, 1.0))
        assert high_ylim[0] > 50.0
        assert low_ylim[1] < 50.0

    def test_restore_visible_ylims_initial_range_wins_over_sibling_fit(self, qapp):
        """An exceptional binding's initial range seeds its shared handle."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 1001, dtype=np.float64)
        meas = np.linspace(0.0944, 0.1064, t.size, dtype=np.float64)
        tol = np.linspace(0.095, 0.105, t.size, dtype=np.float64)
        gid = "window-0-axis-yp"
        rows = [
            ("meas", True, t, meas, "#000080", "mm", "fid-1", {"axis_group": gid}),
            ("tol", True, t, tol, "#ff0000", "mm", "fid-1", {"axis_group": gid}),
        ]
        canvas.plot_channels(rows, mode="overlay", defer_first_frame=True)
        canvas.restore_visible_xlim((0.0, 10.0), flush=False)
        canvas.restore_visible_ylims(
            {},
            initial_axis_ranges={gid: (0.0, 0.2)},
        )
        QCoreApplication.processEvents()

        assert len(canvas.axes_list) == 1
        assert canvas.axes_list[0].get_ylim() == pytest.approx((0.0, 0.2))

    def test_visible_ylims_distinguish_duplicate_display_names(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 200, dtype=np.float64)
        rows = [
            ("speed", True, t, np.sin(t), "#1769e0", "rpm", "file-a"),
            ("speed", True, t, np.cos(t), "#ef4444", "rpm", "file-b"),
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        first = canvas.axes_list[0]
        second = canvas.axes_list[1]
        first.set_ylim(-10.0, 10.0)
        second.set_ylim(40.0, 60.0)
        captured = canvas.get_visible_ylims()

        assert set(captured) == {
            _view_state_key("file-a", "speed"),
            _view_state_key("file-b", "speed"),
        }
        assert captured[_view_state_key("file-a", "speed")] == pytest.approx(
            (-10.0, 10.0)
        )
        assert captured[_view_state_key("file-b", "speed")] == pytest.approx(
            (40.0, 60.0)
        )

        first.set_ylim(-1.0, 1.0)
        second.set_ylim(-2.0, 2.0)
        canvas.restore_visible_ylims(captured)

        assert first.get_ylim() == pytest.approx((-10.0, 10.0))
        assert second.get_ylim() == pytest.approx((40.0, 60.0))
        assert "speed" in canvas._channel_lines

    def test_subplot_x_grid_geometry_is_aligned_before_first_frame(self, qapp):
        """The first rendered subplot frame must have one shared X grid.

        Waiting for the next Qt event pass can hide a layout-order bug: a row
        whose Y tick labels auto-size after the initial pin gets a different
        ViewBox width, so the same data X maps to a different scene X.
        """
        from PyQt5.QtCore import QCoreApplication, QPointF

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 1.0, 2_000, dtype=np.float64)
        rows = [
            ("tiny", True, t, 1e-6 * np.sin(t), "#1769e0", "u", "fid-1"),
            ("huge", True, t, 1e9 * np.sin(t), "#ef4444", "u", "fid-1"),
            ("mid", True, t, 100.0 * np.sin(t), "#00b894", "u", "fid-1"),
            ("offset", True, t, -1e6 + 10.0 * np.sin(t), "#fbbf24", "u", "fid-1"),
        ]

        canvas.plot_channels(rows, mode="subplot")

        mapped_x = []
        for handle in canvas.axes_list:
            vb = handle.view_box
            assert vb is not None
            mapped_x.append([
                float(vb.mapViewToScene(QPointF(x, 0.0)).x())
                for x in (0.0, 0.5, 1.0)
            ])

        ref = mapped_x[0]
        for row, xs in enumerate(mapped_x[1:], start=1):
            assert xs == pytest.approx(ref, abs=0.75), (
                f"subplot row {row} maps shared X ticks to different scene "
                f"positions: {xs!r} vs {ref!r}"
            )

    def test_subplot_non_primary_origin_xlim_propagates_to_all_axes(self, qapp):
        """When the user pans a NON-primary subplot (e.g. axes_list[2]),
        the new range must propagate to the primary AND every other
        sibling. Without this, dropping setXLink causes silent drift on
        the four other axes.

        Two-frame strict difference (branch-reached-is-not-behavior-
        correct): set the same non-primary subplot to two distinct
        windows; assert ALL 5 axes follow in both frames AND that the
        windows differ between frames."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        assert len(canvas.axes_list) == 5

        non_primary = canvas.axes_list[2]
        assert non_primary is not canvas._primary_xaxis_ax

        # State A: set xlim on a NON-primary axis directly.
        non_primary.set_xlim(0.15, 0.25)
        QCoreApplication.processEvents()
        windows_a = [tuple(ax.get_xlim()) for ax in canvas.axes_list]
        for i, (lo, hi) in enumerate(windows_a):
            assert lo == pytest.approx(0.15, abs=1e-6), (
                f"non-primary-origin state A: axis {i} lo={lo!r} did not "
                f"follow the originating axis (expected 0.15)"
            )
            assert hi == pytest.approx(0.25, abs=1e-6), (
                f"non-primary-origin state A: axis {i} hi={hi!r} did not "
                f"follow the originating axis (expected 0.25)"
            )

        # State B: a different window on the SAME non-primary axis.
        non_primary.set_xlim(0.55, 0.80)
        QCoreApplication.processEvents()
        windows_b = [tuple(ax.get_xlim()) for ax in canvas.axes_list]
        for i, (lo, hi) in enumerate(windows_b):
            assert lo == pytest.approx(0.55, abs=1e-6), (
                f"non-primary-origin state B: axis {i} lo={lo!r}"
            )
            assert hi == pytest.approx(0.80, abs=1e-6), (
                f"non-primary-origin state B: axis {i} hi={hi!r}"
            )

        # Strict two-frame difference per signal-processing lesson.
        for i in range(len(canvas.axes_list)):
            assert windows_a[i] != windows_b[i], (
                f"axis {i} did not move between non-primary-origin frames"
            )

    def test_subplot_long_labels_use_inside_badges_at_normal_width(self, qapp):
        """Long channel names in a normal-width subplot stack must use
        inside badges instead of rotated left-axis labels.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 1.0, 1000, dtype=np.float64)
        rows = [
            (
                "[whole ±5deg_Fricom] Rte_ActRetPlausi_mActiveReturnMotorTorq4C",
                True,
                t,
                np.sin(2 * np.pi * 2 * t),
                "#1769e0",
                "Nm",
                "fid-1",
            ),
            (
                "[whole ±5deg_Fricom] Rte_ESChkPlausi_mESMotorTorque_xds16",
                True,
                t,
                np.cos(2 * np.pi * 3 * t),
                "#ef4444",
                "Nm",
                "fid-1",
            ),
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        assert canvas._subplot_ylabels_need_inside_labels() is True
        assert len(canvas._inside_label_items) == len(rows)
        for handle in canvas.axes_list:
            left = handle.plot_item.getAxis("left")
            assert getattr(left, "labelText", "") == ""

    def test_dense_subplot_stack_uses_inside_badges_for_short_names(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.show()
        QCoreApplication.processEvents()

        rows = _five_channel_rows()
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        assert canvas._subplot_ylabels_need_inside_labels() is True
        assert len(canvas._inside_label_items) == len(rows)
        for handle in canvas.axes_list:
            left = handle.plot_item.getAxis("left")
            assert getattr(left, "labelText", "") == ""

    def test_subplot_inside_label_stays_viewport_anchored_after_pan_zoom(self, qapp):
        """Inside channel labels must act like matplotlib transAxes labels:
        pan/zoom changes data ranges, but the badge stays pinned to the
        ViewBox corner in scene pixels.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        QCoreApplication.processEvents()
        rows = [
            (
                f"[diya luntai] {name} VeryLongChannelNameForInsideBadge",
                visible,
                t,
                sig,
                color,
                unit,
                data_id,
            )
            for name, visible, t, sig, color, unit, data_id in _five_channel_rows()[:3]
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        item = canvas._inside_label_items[0]
        vb = canvas.axes_list[0].view_box
        before = item.sceneBoundingRect().topLeft() - vb.sceneBoundingRect().topLeft()

        canvas.axes_list[0].set_xlim(0.25, 0.75)
        canvas.axes_list[0].set_ylim(-0.25, 0.25)
        canvas._flush_pending_refresh()
        QCoreApplication.processEvents()

        after = item.sceneBoundingRect().topLeft() - vb.sceneBoundingRect().topLeft()
        assert abs(float(after.x()) - float(before.x())) <= 2.0
        assert abs(float(after.y()) - float(before.y())) <= 2.0

    def test_inside_label_hides_when_custom_title_is_set(self, qapp):
        """A subplot should not show both a top PlotItem title and an inside
        channel badge. The custom title wins in inside-label mode.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        QCoreApplication.processEvents()
        rows = [
            (
                f"[diya luntai] {name} VeryLongChannelNameForInsideBadge",
                visible,
                t,
                sig,
                color,
                unit,
                data_id,
            )
            for name, visible, t, sig, color, unit, data_id in _five_channel_rows()[:3]
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        assert canvas._inside_label_items

        handle = canvas.axes_list[0]
        handle.set_title("Custom subplot title")
        QCoreApplication.processEvents()

        assert "Custom subplot title" in handle.get_title()
        assert not canvas._inside_label_items[0].isVisible()


class TestTimeDomainCanvasPGOverlayMode:
    """5 channels in overlay mode → one PlotItem with per-channel Y axes
    on the LEFT side. Selected channel highlighted via line-width /
    alpha (1.8/1.0 vs 1.0/0.42 — matches canvases.py:_apply_overlay_
    selection_style)."""

    def test_overlay_initial_xrange_uses_raw_data_extent(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 80.0, 2_000, dtype=np.float64)
        rows = [
            ("speed", True, t, np.sin(t), "#1769e0", "rpm", "fid-1"),
            ("torque", True, t, np.cos(t), "#ef4444", "Nm", "fid-1"),
            ("pressure", True, t, np.sin(t * 0.5), "#00b894", "bar", "fid-1"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        for handle in canvas.axes_list:
            lo, hi = handle.get_xlim()
            assert lo == pytest.approx(0.0)
            assert hi == pytest.approx(80.0)

    def test_overlay_aux_origin_xlim_updates_x_master_bottom_axis(self, qapp):
        """Changing an overlay channel ViewBox through the native axis controls
        must also update the X-master ViewBox that owns the bottom time axis.
        """
        from PyQt5.QtCore import QCoreApplication, QPointF

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 10.0, 1_000, dtype=np.float64)
        rows = [
            (f"ch{i}", True, t, np.sin(t) + i, "#1769e0", "u", f"fid-{i}")
            for i in range(3)
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        source = canvas.axes_list[1]
        source.view_box.setRange(xRange=(2.0, 6.0), padding=0)
        QCoreApplication.processEvents()

        assert canvas._x_master_handle.get_xlim() == pytest.approx((2.0, 6.0))
        for handle in canvas.axes_list:
            assert handle.get_xlim() == pytest.approx((2.0, 6.0))
        bottom_axis = canvas._x_master_handle.plot_item.getAxis("bottom")
        assert tuple(bottom_axis.range) == pytest.approx((2.0, 6.0))

        handles = [canvas._x_master_handle] + list(canvas.axes_list)
        mapped_x = [
            [
                float(handle.view_box.mapViewToScene(QPointF(x, 0.0)).x())
                for x in (2.0, 4.0, 6.0)
            ]
            for handle in handles
        ]
        ref = mapped_x[0]
        for row, xs in enumerate(mapped_x[1:], start=1):
            assert xs == pytest.approx(ref, abs=0.75), (
                f"overlay row {row} maps bottom-axis X ticks differently: "
                f"{xs!r} vs {ref!r}"
            )

    def test_overlay_emphasis_two_frame_line_width_difference(self, qapp):
        """Two-frame branch-reached-is-not-behavior-correct compliance.
        Frame A: no selection — every channel has the default linewidth.
        Frame B: select channel 'speed' — its linewidth strictly
        increases AND its alpha goes to 1.0, while the others drop to
        the de-emphasized state (alpha 0.42, lw 1.0)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()

        # Frame A: no selection.
        canvas.select_overlay_channel(None)
        QCoreApplication.processEvents()
        a_speed_lw, a_speed_alpha = canvas._overlay_emphasis_for_channel("speed")
        a_other_lw, a_other_alpha = canvas._overlay_emphasis_for_channel("torque")

        # Frame B: emphasise 'speed'.
        canvas.select_overlay_channel("speed")
        QCoreApplication.processEvents()
        b_speed_lw, b_speed_alpha = canvas._overlay_emphasis_for_channel("speed")
        b_other_lw, b_other_alpha = canvas._overlay_emphasis_for_channel("torque")

        # Strict two-frame difference.
        assert b_speed_lw > a_speed_lw, (
            f"selected channel linewidth must increase; "
            f"frame A speed_lw={a_speed_lw!r}, frame B={b_speed_lw!r}"
        )
        assert b_speed_alpha >= a_speed_alpha, (
            f"selected channel alpha must rise; got A={a_speed_alpha!r}, "
            f"B={b_speed_alpha!r}"
        )
        # De-emphasised channels MUST become more transparent than they
        # were in the default state.
        assert b_other_alpha < a_other_alpha, (
            f"de-emphasised channel alpha must drop; got A={a_other_alpha!r}, "
            f"B={b_other_alpha!r}"
        )

    def test_overlay_builds_independent_y_viewboxes_and_axes_per_channel(self, qapp):
        """Overlay mode must restore the original one-Y-axis-per-channel
        contract instead of sharing one ViewBox across all curves.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        rows = _five_channel_rows()[:4]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        assert len(canvas.axes_list) == len(rows)
        view_boxes = [handle.view_box for handle in canvas.axes_list]
        assert len({id(vb) for vb in view_boxes}) == len(rows)
        for handle, row in zip(canvas.axes_list, rows):
            name, _visible, _t, _sig, _color, _unit, _data_id = row
            axis_handle, _line = canvas._channel_lines[name]
            assert axis_handle is handle
            y_axis = handle.y_axis_item()
            assert y_axis is not None
            assert getattr(y_axis, "labelText", "")

    def test_overlay_selected_y_drag_changes_only_selected_channel_axis(self, qapp):
        """Dragging the selected overlay channel's Y axis must not pan every
        overlaid channel. Each channel owns an independent Y range.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        rows = _five_channel_rows()[:3]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()
        canvas.select_overlay_channel(rows[1][0])
        QCoreApplication.processEvents()

        ranges_before = [handle.get_ylim() for handle in canvas.axes_list]
        canvas._begin_overlay_y_drag_at(start_y_px=100.0)
        moved = canvas._apply_overlay_y_drag_at(current_y_px=140.0)
        QCoreApplication.processEvents()
        ranges_after = [handle.get_ylim() for handle in canvas.axes_list]

        assert moved is True
        assert ranges_after[1] != pytest.approx(ranges_before[1])
        assert ranges_after[0] == pytest.approx(ranges_before[0])
        assert ranges_after[2] == pytest.approx(ranges_before[2])

    def test_overlay_blank_click_deselect_emits_signal(self, qapp):
        """Blank-click deselect must emit overlay_channel_selected(None).
        Two-frame: first signal is the select event with the channel
        name; second is the deselect with None."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()

        emitted = []
        canvas.overlay_channel_selected.connect(lambda v: emitted.append(v))

        canvas.select_overlay_channel("torque")
        QCoreApplication.processEvents()
        assert emitted[-1] == "torque", (
            f"first emission should be 'torque', got {emitted!r}"
        )

        canvas.select_overlay_channel(None)
        QCoreApplication.processEvents()
        assert emitted[-1] is None, (
            f"deselect emission should be None, got {emitted!r}"
        )
        assert len(emitted) == 2, (
            f"expected exactly 2 emissions (select+deselect); got {emitted!r}"
        )

    def test_overlay_selected_y_drag_emits_ylim_change(self, qapp):
        """Selected-channel Y drag must apply a ylim shift. Two-frame:
        record ylim before drag, simulate a drag with a non-zero dy_px,
        record ylim after — strict inequality.

        Symmetric overlay layout (Problem 3): the FIRST channel ('speed',
        vis[0]) is no longer special-cased onto the X-master ViewBox — it
        owns its own aux ViewBox like every other channel. The drag
        therefore moves the SELECTED channel's own handle, not
        ``_primary_xaxis_ax`` (which is now the curveless X-master), and
        the X-master's ranges must stay put.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        canvas.select_overlay_channel("speed")
        QCoreApplication.processEvents()

        selected_axis = canvas._channel_lines["speed"][0]
        selected_axis.set_ylim(-500.0, 500.0)
        QCoreApplication.processEvents()
        lo_before, hi_before = selected_axis.get_ylim()
        x_master_before = canvas._primary_xaxis_ax.get_xlim()

        # Simulate a 40-pixel downward drag on the selected channel.
        canvas._begin_overlay_y_drag_at(start_y_px=100.0)
        moved = canvas._apply_overlay_y_drag_at(current_y_px=140.0)
        QCoreApplication.processEvents()

        lo_after, hi_after = selected_axis.get_ylim()
        # The drag method returned True (gesture consumed).
        assert moved is True, (
            f"_apply_overlay_y_drag_at must return True after a drag; "
            f"got {moved!r}"
        )
        # Strict two-frame difference (signal-processing lesson).
        assert (lo_before, hi_before) != (lo_after, hi_after), (
            f"y-drag must change ylim; before={lo_before, hi_before}, "
            f"after={lo_after, hi_after}"
        )
        # The first channel is now symmetric: dragging it must NOT move
        # the shared X range (the X-pin hack is dead under this layout).
        assert canvas._primary_xaxis_ax.get_xlim() == pytest.approx(
            x_master_before, abs=0.0, rel=0.0
        ), "first-channel Y drag must not perturb the shared X range"

    def test_overlay_shift_wheel_zooms_all_channels_together(self, qapp):
        """REGRESSION + design (655c28d 把裸点击选中改成 Alt+点击 → 叠加 Y 无法
        缩放): overlay Y-zoom must NOT require a pre-selected channel. Like the
        shared X (Ctrl+wheel), Shift+wheel zooms EVERY channel's Y together —
        each by the same factor — with nothing selected."""
        from PyQt5.QtCore import QCoreApplication, QPointF, Qt

        canvas = _pg_canvas(qapp)
        rows = _five_channel_rows()[:3]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()
        assert canvas._overlay_axes.selected_channel is None, (
            "precondition: no channel selected (plain click no longer selects)"
        )

        handles = list(canvas.axes_list)
        assert len(handles) == 3
        # A scene position somewhere inside the plot to anchor the zoom.
        vb0 = handles[0].view_box
        xd, yd = handles[0].get_lines()[0].plot_data_item.getData()
        idx = int(np.argmin(np.abs(np.asarray(xd) - 0.5)))
        scene_pos = vb0.mapViewToScene(QPointF(float(xd[idx]), float(yd[idx])))

        before = [h.get_ylim() for h in handles]
        canvas._handle_wheel_dispatch(
            delta=120, modifiers=Qt.ShiftModifier,
            x_pos=0.5, y_pos=float(yd[idx]),
            view_box=vb0, scene_pos=scene_pos,
        )
        QCoreApplication.processEvents()

        after = [h.get_ylim() for h in handles]
        for i, (b, a) in enumerate(zip(before, after)):
            assert a != pytest.approx(b), (
                f"channel {i}: Shift+wheel must zoom its Y too (all channels "
                f"zoom together); before={b}, after={a}"
            )

    def test_overlay_plain_wheel_on_curve_preserves_all_channels(self, qapp):
        from PyQt5.QtCore import QCoreApplication, QPointF, Qt

        canvas = _pg_canvas(qapp)
        rows = _five_channel_rows()[:3]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        handles = list(canvas.axes_list)
        vb0 = handles[0].view_box
        xd, yd = handles[0].get_lines()[0].plot_data_item.getData()
        idx = int(np.argmin(np.abs(np.asarray(xd) - 0.5)))
        scene_pos = vb0.mapViewToScene(QPointF(float(xd[idx]), float(yd[idx])))

        before = [h.get_ylim() for h in handles]
        canvas._handle_wheel_dispatch(
            delta=120, modifiers=Qt.NoModifier,
            x_pos=0.5, y_pos=float(yd[idx]),
            view_box=vb0, scene_pos=scene_pos,
        )
        QCoreApplication.processEvents()

        after = [h.get_ylim() for h in handles]
        assert after == before


class TestOverlayPressModeSplit:
    """Fix A (2026-05-31 overlay-aa-interaction-fixes): the overlay
    left-press selection/Y-drag handler must yield to the ViewBox rubber
    band in RectMode (box-zoom), and only keep nearest-curve-select +
    Y-drag in PanMode. The ViewBox mouseMode is read directly off the
    state dict (no mouse-mode controller dependency).
    """

    def _overlay_canvas(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="overlay")
        QCoreApplication.processEvents()
        canvas._primary_xaxis_ax.set_xlim(0.0, 1.0)
        QCoreApplication.processEvents()
        return canvas

    def _press_event(self, point):
        from PyQt5.QtCore import QEvent, Qt
        from PyQt5.QtGui import QMouseEvent

        return QMouseEvent(
            QEvent.MouseButtonPress, point, Qt.LeftButton, Qt.LeftButton,
            Qt.NoModifier,
        )

    def _on_curve_point(self, canvas, channel="torque"):
        handle = canvas._channel_lines[channel][0]
        xdata, ydata = handle.get_lines()[0].plot_data_item.getData()
        idx = int(np.argmin(np.abs(np.asarray(xdata) - 0.5)))
        return _viewport_point_for_data(
            canvas, handle, float(xdata[idx]), float(ydata[idx])
        )

    def _set_all_viewboxes_mode(self, canvas, mode):
        import pyqtgraph as pg

        seen = set()
        for handle in canvas.axes_list + [canvas._x_master_handle]:
            if handle is None:
                continue
            vb = handle.view_box
            if vb is None or id(vb) in seen:
                continue
            seen.add(id(vb))
            vb.setMouseMode(mode)
        for vb in list(canvas._overlay_axes.aux_viewboxes or []):
            if id(vb) not in seen:
                vb.setMouseMode(mode)
                seen.add(id(vb))

    def test_rectmode_press_yields_to_rubber_band(self, qapp):
        """In RectMode a press tight on a curve must NOT select / Y-drag;
        the handler returns False so pyqtgraph starts the rubber band."""
        import pyqtgraph as pg

        canvas = self._overlay_canvas(qapp)
        self._set_all_viewboxes_mode(canvas, pg.ViewBox.RectMode)

        point = self._on_curve_point(canvas)
        consumed = canvas._handle_overlay_mouse_press(self._press_event(point))

        assert consumed is False, "RectMode press must let the rubber band start"
        assert canvas._overlay_axes.selected_channel is None
        assert canvas._overlay_axes.dragging is False

    def test_panmode_plain_press_falls_through_to_pan(self, qapp):
        """NEW (方案2): a PLAIN (no-modifier) PanMode press must NOT select /
        Y-drag — it returns False so the ViewBox X-pan runs. This is what lets
        a dense (filtered) overlay still pan instead of grabbing one curve, and
        keeps the Pan toolbar button active (no select → no
        _on_overlay_channel_selected → no pan toggle-off)."""
        import pyqtgraph as pg

        canvas = self._overlay_canvas(qapp)
        self._set_all_viewboxes_mode(canvas, pg.ViewBox.PanMode)

        point = self._on_curve_point(canvas)
        consumed = canvas._handle_overlay_mouse_press(self._press_event(point))

        assert consumed is False, "plain PanMode press must fall through to pan"
        assert canvas._overlay_axes.selected_channel is None
        assert canvas._overlay_axes.dragging is False

class _FakeDragEvent:
    """Duck-typed stand-in for a pyqtgraph MouseDragEvent.

    Only the members ``_ModifierWheelViewBox.mouseDragEvent`` reads in its
    own (pre-``super()``) branch matter: ``button()`` and ``isStart()``.
    """

    def __init__(self, button, *, start=False, finish=False):
        self._button = button
        self._start = start
        self._finish = finish

    def button(self):
        return self._button

    def isStart(self):
        return self._start

    def isFinish(self):
        return self._finish


class TestViewBoxDragAaHook:
    """Fix B (2026-05-31 overlay-aa-interaction-fixes): the box-zoom
    rubber band must drop AA at drag start, because the base ViewBox
    only changes range on ev.isFinish() — the whole rubber-band drag
    otherwise stays AA-on and re-rasterizes every frame. The subclass
    hooks ONLY RectMode + LeftButton + axis is None at isStart, and must
    ALWAYS delegate to super().
    """

    def _vb_with_owner(self, qapp):
        import pyqtgraph as pg
        from mf4_analyzer.ui.pg_canvases import _ModifierWheelViewBox

        class _OwnerSpy:
            def __init__(self):
                self.disabled = 0
                self.begun = 0
                self.ended = 0

            def disable_interactive_quality(self):
                self.disabled += 1

            def _begin_view_interaction(self):
                self.begun += 1
                self.disable_interactive_quality()

            def _end_view_interaction(self):
                self.ended += 1

        owner = _OwnerSpy()
        vb = _ModifierWheelViewBox(owner_canvas=owner)
        return vb, owner

    def test_rectmode_left_isstart_drops_aa_and_calls_super(self, qapp, monkeypatch):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt

        vb, owner = self._vb_with_owner(qapp)
        vb.setMouseMode(pg.ViewBox.RectMode)

        super_calls = {"n": 0}
        monkeypatch.setattr(
            pg.ViewBox, "mouseDragEvent",
            lambda self, ev, axis=None: super_calls.__setitem__("n", super_calls["n"] + 1),
        )

        ev = _FakeDragEvent(Qt.LeftButton, start=True)
        vb.mouseDragEvent(ev, axis=None)

        assert owner.disabled == 1, "RectMode left isStart must drop AA"
        assert super_calls["n"] == 1, "super().mouseDragEvent must always run"

    def test_rectmode_left_non_start_does_not_redrop_but_calls_super(
        self, qapp, monkeypatch,
    ):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt

        vb, owner = self._vb_with_owner(qapp)
        vb.setMouseMode(pg.ViewBox.RectMode)

        super_calls = {"n": 0}
        monkeypatch.setattr(
            pg.ViewBox, "mouseDragEvent",
            lambda self, ev, axis=None: super_calls.__setitem__("n", super_calls["n"] + 1),
        )

        ev = _FakeDragEvent(Qt.LeftButton, start=False)
        vb.mouseDragEvent(ev, axis=None)

        assert owner.disabled == 0, "only isStart drops AA (idle gate covers held drag)"
        assert super_calls["n"] == 1

    def test_panmode_left_brackets_interaction_and_calls_super(self, qapp, monkeypatch):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt

        vb, owner = self._vb_with_owner(qapp)
        vb.setMouseMode(pg.ViewBox.PanMode)

        super_calls = {"n": 0}
        monkeypatch.setattr(
            pg.ViewBox, "mouseDragEvent",
            lambda self, ev, axis=None: super_calls.__setitem__("n", super_calls["n"] + 1),
        )

        ev = _FakeDragEvent(Qt.LeftButton, start=True)
        vb.mouseDragEvent(ev, axis=None)

        assert owner.begun == 1
        assert owner.disabled == 1, "PanMode drag start must enter interactive quality"
        assert super_calls["n"] == 1

        vb.mouseDragEvent(
            _FakeDragEvent(Qt.LeftButton, finish=True), axis=None
        )
        assert owner.ended == 1, "PanMode drag finish must arm the settled path"

    def test_rectmode_single_axis_drag_does_not_drop_aa_but_calls_super(
        self, qapp, monkeypatch,
    ):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt

        vb, owner = self._vb_with_owner(qapp)
        vb.setMouseMode(pg.ViewBox.RectMode)

        super_calls = {"n": 0}
        monkeypatch.setattr(
            pg.ViewBox, "mouseDragEvent",
            lambda self, ev, axis=None: super_calls.__setitem__("n", super_calls["n"] + 1),
        )

        ev = _FakeDragEvent(Qt.LeftButton, start=True)
        vb.mouseDragEvent(ev, axis=0)

        assert owner.disabled == 0, "axis is None gate: single-axis drag is untouched"
        assert super_calls["n"] == 1

    def test_rectmode_right_button_does_not_drop_aa_but_calls_super(
        self, qapp, monkeypatch,
    ):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt

        vb, owner = self._vb_with_owner(qapp)
        vb.setMouseMode(pg.ViewBox.RectMode)

        super_calls = {"n": 0}
        monkeypatch.setattr(
            pg.ViewBox, "mouseDragEvent",
            lambda self, ev, axis=None: super_calls.__setitem__("n", super_calls["n"] + 1),
        )

        ev = _FakeDragEvent(Qt.RightButton, start=True)
        vb.mouseDragEvent(ev, axis=None)

        assert owner.disabled == 0, "right-button (zoom-out) drag is untouched"
        assert super_calls["n"] == 1

    def test_overlay_rect_finish_relocks_master_y_and_maps_all_aux_ranges(
        self, qapp, monkeypatch,
    ):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt
        from mf4_analyzer.ui.pg_canvas.ticks_math import _frame_to_nice

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        vb = canvas._x_master_handle.view_box
        vb.setMouseMode(pg.ViewBox.RectMode)
        before = [handle.get_ylim() for handle in canvas.axes_list]

        def _finish_box(base_vb, ev, axis=None):
            if base_vb is vb and ev.isFinish():
                base_vb.setYRange(0.25, 0.75, padding=0)

        monkeypatch.setattr(pg.ViewBox, "mouseDragEvent", _finish_box)
        vb.mouseDragEvent(_FakeDragEvent(Qt.LeftButton, start=True), axis=None)
        vb.mouseDragEvent(_FakeDragEvent(Qt.LeftButton, finish=True), axis=None)

        assert vb.viewRange()[1] == pytest.approx((0.0, 1.0))
        n = canvas._overlay_axes._current_overlay_divisions()
        for handle, (lo, hi) in zip(canvas.axes_list, before):
            expected = _frame_to_nice(
                lo + 0.25 * (hi - lo), lo + 0.75 * (hi - lo), n
            )[:2]
            assert handle.get_ylim() == pytest.approx(expected)


class TestTimeDomainCanvasPGCursorParity:
    """Single-cursor + dual-cursor HTML payloads must match
    canvases.py:_update_single (`cursor_info`) and
    canvases.py:_format_dual_html (`dual_cursor_info`) byte-for-byte.

    Per codex-plan-spec-literal-evidence + the explicit brief: import
    the SAME formatter helpers from canvases.py instead of
    reimplementing them so the strings cannot drift.
    """

    # test_single_cursor_html_matches_update_single_letter_for_letter was
    # removed in Phase D (2026-06-18) when TimeDomainCanvas (matplotlib) was
    # retired.  The parity contract is now enforced by sharing the same
    # formatter functions (_format_single_cursor_channel_html) in
    # mf4_analyzer.ui.plot_helpers, used by both the pg cursor and any
    # caller that previously compared against the mpl implementation.

    @pytest.mark.parametrize("case, x, expected, ring, note", [
        ("slow", 5.0, 50.0, None, "插值"),
        ("slow", 4.0, 40.0, (4.0, 40.0), ""),
        ("slow", 9.0, 80.0, None, "端点保持"),
        ("shared", 5.0, 50.0, None, "插值"),
        ("shared", 4.0, 40.0, (4.0, 40.0), ""),
    ])
    def test_single_cursor_uses_measured_grid(self, qapp, qtbot, case, x, expected, ring, note):
        from mf4_analyzer.ui.chart_stack.cursor_display import build_cursor_presentation
        from mf4_analyzer.ui.cursor_display_model import CursorDisplayOptions

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        fast = np.arange(11, dtype=float)
        slow = fast[::4] if case == "slow" else fast
        meta = {} if case == "slow" else {"measured_rows": np.isin(fast, [0, 4, 8])}
        canvas.plot_channels([
            ("fast", True, fast, fast, "#1769e0", "V", "fast"),
            ("slow", True, slow, slow * 10, "#008855", "V", "slow", meta),
        ], mode="subplot")
        canvas._cursor.sync_single_cursor_line(x)
        canvas._cursor._emit_single_cursor_html(x)

        row = canvas.evaluate_single_cursor(x)[1]
        assert row.current_value == expected
        marker = canvas._cursor._native_sample_markers[1]
        assert marker.isVisible() == (ring is not None)
        if ring is not None:
            assert list(zip(*marker.getData())) == [ring]
        projection = build_cursor_presentation(
            (row,), CursorDisplayOptions(), cursor_mode="single", x_mode="time", mini=False,
        )
        legacy_parts, _rows = canvas._cursor._collect_single_cursor_payload(x)
        assert "≈ " not in legacy_parts[0]
        if not note:
            assert "≈ " not in projection.html
            assert "≈ " not in legacy_parts[1]
            return
        assert note in projection.html
        assert "≈ " in projection.html
        assert note in projection.sample_tooltip
        assert "≈ " in legacy_parts[1]

    def test_dual_cursor_marks_ordinary_interpolated_delta(self, qapp, qtbot):
        from mf4_analyzer.ui.chart_stack.cursor_display import build_cursor_presentation
        from mf4_analyzer.ui.cursor_display_model import CursorDisplayOptions

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        t = np.arange(5, dtype=float)
        canvas.plot_channels([("csv", True, t, t * 10, "#008855", "V", "csv")])
        rows = canvas.evaluate_dual_cursor(1.5, 3.0)
        assert rows[0].delta == pytest.approx(15.0)
        projection = build_cursor_presentation(
            rows, CursorDisplayOptions(), cursor_mode="dual", x_mode="time", mini=False,
        )
        assert "≈ 15" in projection.html
        assert "端点插值" in projection.tooltip

    def test_shared_mf4_cursor_projects_held_and_shifted_samples(self, qapp, qtbot):
        from mf4_analyzer.io.sample_origin import SampleOrigin
        from mf4_analyzer.ui.chart_stack.cursor_display import build_cursor_presentation
        from mf4_analyzer.ui.chart_stack.cursor_pill import CursorPill
        from mf4_analyzer.ui.cursor_display_model import CursorDisplayOptions

        t = np.arange(5, dtype=float)
        origin = SampleOrigin(
            len(t), np.array([1, 3], dtype=np.int32),
            np.array([0.002, 0.0], dtype=np.float32),
        )
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.plot_channels([
            ("MF4", True, t, t, "#1769e0", "Nm", "mf4",
             {"measured_rows": origin.measured_mask(), "sample_origin": origin}),
            ("CSV", True, t, t, "#1769e0", "Nm", "csv"),
        ])
        pill = CursorPill(canvas)

        for x in (0.0, 2.0):
            rows = canvas.evaluate_single_cursor(x)
            projection = build_cursor_presentation(
                rows, CursorDisplayOptions(), cursor_mode="single", x_mode="time",
                mini=True,
            )
            blocks = {block.channel_label: block for block in projection.blocks}
            assert blocks["MF4"].metric_texts[0].startswith("≈ ")
            assert not blocks["CSV"].metric_texts[0].startswith("≈ ")
            note = "端点保持" if x == 0.0 else "≈ 插值"
            assert note in projection.tooltip
            pill.set_display_projection(projection)
            assert note in pill.toolTip()
            pill.reflow_to_parent()
            assert note in pill.toolTip()

        rows = canvas.evaluate_single_cursor(1.0)
        assert rows[0].sample_delta_s == pytest.approx(0.002)
        assert rows[1].sample_delta_s is None and rows[1].read_mode == ""
        projection = build_cursor_presentation(
            rows, CursorDisplayOptions(), cursor_mode="single", x_mode="time", mini=False,
        )
        blocks = {block.channel_label: block for block in projection.blocks}
        assert blocks["MF4"].metric_texts[0].startswith("≈ ")
        assert not blocks["CSV"].metric_texts[0].startswith("≈ ")
        assert "原始时间 1.0020 s" in projection.tooltip
        assert "Δt +2 ms" in projection.tooltip

        projection = build_cursor_presentation(
            canvas.evaluate_dual_cursor(1.0, 2.0), CursorDisplayOptions(),
            cursor_mode="dual", x_mode="time", mini=False,
        )
        assert "≈ " in projection.html
        assert "端点插值" in projection.tooltip

    def test_single_cursor_rings_only_measured_samples(self, qapp, qtbot):
        """Rings sit on the drawn curve at the sample the reading came from.

        The shared grid's row 2 is an interpolated row: it reads as an
        interpolation and gets no ring. Row 1 carries an original offset but
        the ring uses its grid time.
        """
        from mf4_analyzer.io.sample_origin import SampleOrigin

        t = np.arange(5, dtype=float)
        origin = SampleOrigin(
            len(t), np.array([1, 3], dtype=np.int32),
            np.array([0.002, 0.0], dtype=np.float32),
        )
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.plot_channels([
            ("MF4", True, t, t * 10.0, "#1769e0", "Nm", "mf4",
             {"measured_rows": origin.measured_mask(), "sample_origin": origin}),
            ("CSV", True, t, t, "#e0174a", "Nm", "csv"),
        ])

        def rings():
            seen = []
            for marker in canvas._cursor._native_sample_markers:
                if not marker.isVisible():
                    continue
                xs, ys = marker.getData()
                seen.extend(zip(np.asarray(xs, float).tolist(),
                                np.asarray(ys, float).tolist()))
            return sorted(seen)

        canvas._cursor._emit_single_cursor_html(2.0)
        assert rings() == [(2.0, 2.0)]
        assert canvas.evaluate_single_cursor(2.0)[0].read_mode == "interpolated"

        canvas.set_cursor_sample_rings_visible(False)
        assert rings() == []
        canvas._cursor._emit_single_cursor_html(1.0)
        assert rings() == []
        assert canvas.evaluate_single_cursor(1.0)[0].current_value == 10.0
        canvas.set_cursor_sample_rings_visible(True)
        assert rings() == [(1.0, 1.0), (1.0, 10.0)]

        # 0.5 is before measured MF4 coverage (endpoint hold) and between
        # two CSV samples (interpolated): neither gets a ring.
        canvas._cursor._emit_single_cursor_html(0.5)
        assert rings() == []
        modes = [row.read_mode for row in canvas.evaluate_single_cursor(0.5)]
        assert modes == ["endpoint-hold", "interpolated"]

        canvas._cursor._retire_single_cursor_markers()
        canvas.set_cursor_sample_rings_visible(False)
        canvas.set_cursor_sample_rings_visible(True)
        assert rings() == []

    def test_hover_and_pin_use_the_same_measured_grid_point(self, qapp, qtbot):
        from PyQt5.QtCore import QPointF
        from mf4_analyzer.io.sample_origin import SampleOrigin

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(800, 420)
        canvas.show()
        t = np.arange(5, dtype=float)
        origin = SampleOrigin(5, np.array([1, 3], dtype=np.int32),
                              np.array([0.002, 0.0], dtype=np.float32))
        canvas.plot_channels([
            ("MF4", True, t, t * 10., "#1769e0", "Nm", "mf4",
             {"sample_origin": origin}),
        ], mode="subplot")
        canvas.set_cursor_visible(True)
        # Zoomed out so x=1.8 sits inside the snap radius of measured row 1
        # while interpolated row 2 is even closer (snap-radius plan D1).
        canvas.restore_visible_xlim((-60., 64.))
        qapp.processEvents()
        vb = canvas.axes_list[0].view_box
        pos = canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(1.8, 18.)))
        assert abs(vb.mapViewToScene(QPointF(1.0, 10.)).x()
                   - vb.mapViewToScene(QPointF(1.8, 18.)).x()) < 8
        canvas._cursor._last_t = 0
        assert canvas._cursor._handle_cursor_mouse_move(pos)
        assert canvas._cursor._cursor_line_items[0].value() == 1.0
        assert canvas.data_x_from_viewport_pos(pos) == 1.0
        row = canvas.evaluate_single_cursor(1.0)[0]
        assert row.current_value == 10.0
        assert row.read_mode == "shared-sample"
        x, y = canvas._cursor._native_sample_markers[0].getData()
        np.testing.assert_array_equal(x, [1.0])
        np.testing.assert_array_equal(y, [10.0])

    def test_dual_cursor_hover_and_placement_snap_to_measured_points(self, qapp, qtbot):
        """A/B and the dual hover guide land on the pointer channel's sample.

        MF4 shared-axis rows 0/2/4 are interpolated, so a click near x=1.8
        snaps A to measured row 1 and a click near x=2.4 snaps B to row 3;
        the A–B delta is then exact (no ≈). The CSV row snaps to its own
        nearest sample.
        """
        from PyQt5.QtCore import QPointF
        from mf4_analyzer.io.sample_origin import SampleOrigin

        class _Press:
            def __init__(self, pos):
                self._pos = pos

            def button(self):
                return Qt.LeftButton

            def buttons(self):
                return Qt.NoButton

            def pos(self):
                return self._pos

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(800, 500)
        canvas.show()
        t = np.arange(5, dtype=float)
        origin = SampleOrigin(5, np.array([1, 3], dtype=np.int32),
                              np.array([0.002, 0.0], dtype=np.float32))
        canvas.plot_channels([
            ("MF4", True, t, t * 10., "#1769e0", "Nm", "mf4",
             {"sample_origin": origin}),
            ("CSV", True, t, t, "#008855", "V", "csv"),
        ], mode="subplot")
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        # Zoomed out so every pointer below is inside the snap radius of
        # the sample it should land on (snap-radius plan D1).
        canvas.restore_visible_xlim((-60., 64.))
        qapp.processEvents()
        mf4_vb = canvas.axes_list[0].view_box
        csv_vb = canvas.axes_list[1].view_box

        def at(vb, x, y):
            return canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(x, y)))

        for target, pointer in ((1.0, 1.8), (3.0, 2.4), (2.0, 2.4)):
            assert abs(mf4_vb.mapViewToScene(QPointF(target, 0.)).x()
                       - mf4_vb.mapViewToScene(QPointF(pointer, 0.)).x()) < 8

        canvas._cursor._last_t = 0
        assert canvas._cursor._handle_cursor_mouse_move(_Press(at(mf4_vb, 1.8, 18.)))
        assert canvas._cursor._cursor_line_items[0].value() == 1.0

        assert canvas._cursor._handle_cursor_mouse_press(_Press(at(mf4_vb, 1.8, 18.)))
        assert canvas._cursor._handle_cursor_mouse_press(_Press(at(mf4_vb, 2.4, 24.)))
        assert canvas.snapshot_cursor_placement() == {"ax": 1.0, "bx": 3.0}
        mf4_row = canvas.evaluate_dual_cursor(1.0, 3.0)[0]
        assert mf4_row.read_mode != "shared-interpolated"

        assert canvas._cursor._handle_cursor_mouse_press(_Press(at(csv_vb, 2.4, 2.4)))
        assert canvas.snapshot_cursor_placement()["ax"] == 2.0

    def test_dual_cursor_rings_measured_samples_at_a_and_b(self, qapp, qtbot):
        """A/B get the single cursor's hollow ring where they read a sample.

        MF4 shared-axis row 2 is interpolated: A=2 rings only the CSV curve,
        B=3 rings both. Only A placed rings A. Leaving dual, hiding the
        cursor and Pin consume clear the rings with the A/B lines.
        """
        from mf4_analyzer.io.sample_origin import SampleOrigin

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(800, 500)
        canvas.show()
        t = np.arange(5, dtype=float)
        origin = SampleOrigin(5, np.array([1, 3], dtype=np.int32),
                              np.array([0.002, 0.0], dtype=np.float32))
        canvas.plot_channels([
            ("MF4", True, t, t * 10., "#1769e0", "Nm", "mf4",
             {"sample_origin": origin}),
            ("CSV", True, t, t, "#008855", "V", "csv"),
        ], mode="subplot")
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        cursor = canvas._cursor

        def rings():
            out = []
            for marker in cursor._dual_sample_markers:
                if not marker.isVisible():
                    out.append([])
                    continue
                xs, ys = marker.getData()
                out.append(sorted(zip(xs.tolist(), ys.tolist())))
            return out

        canvas.restore_cursor_placement({"ax": 2.0, "bx": None})
        assert rings() == [[], [(2.0, 2.0)]]
        canvas.restore_cursor_placement({"ax": 2.0, "bx": 3.0})
        assert rings() == [[(3.0, 30.0)], [(2.0, 2.0), (3.0, 3.0)]]
        spots = list(cursor._dual_sample_markers[1].data)
        assert {spot["pen"].color().name() for spot in spots} == {"#008855"}
        assert cursor._dual_sample_markers[1].opts["brush"].color().name() == "#ffffff"

        placement = canvas.snapshot_cursor_placement()
        canvas.set_cursor_sample_rings_visible(False)
        assert rings() == [[], []]
        assert canvas.snapshot_cursor_placement() == placement
        canvas.set_cursor_sample_rings_visible(True)
        assert rings() == [[(3.0, 30.0)], [(2.0, 2.0), (3.0, 3.0)]]

        canvas.set_dual_cursor_mode(False)
        assert rings() == [[], []]
        canvas.set_dual_cursor_mode(True)
        assert rings() == [[(3.0, 30.0)], [(2.0, 2.0), (3.0, 3.0)]]
        canvas.hide_live_cursor_items()
        assert rings() == [[], []]
        canvas.set_dual_cursor_mode(True)
        canvas.set_cursor_visible(False)
        assert rings() == [[], []]

    def test_dual_cursor_hover_previews_rings_where_a_click_snaps(self, qapp, qtbot):
        """The dual hover guide rings what a click there would ring on A/B.

        Same exact-hit rule as placed A/B (plan 2026-12-05
        dual-cursor-hover-rings D1): snapped to row 1, both curves read a
        measured sample and ring; Option/Alt leaves the guide between
        samples, so nothing rings. The rings share the hover ring set and
        its single retire entry.
        """
        from PyQt5.QtCore import QPointF
        from mf4_analyzer.io.sample_origin import SampleOrigin

        class _Event:
            def __init__(self, pos, modifiers=Qt.NoModifier):
                self._pos = pos
                self._modifiers = modifiers

            def button(self):
                return Qt.LeftButton

            def buttons(self):
                return Qt.NoButton

            def modifiers(self):
                return self._modifiers

            def pos(self):
                return self._pos

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(800, 500)
        canvas.show()
        t = np.arange(5, dtype=float)
        origin = SampleOrigin(5, np.array([1, 3], dtype=np.int32),
                              np.array([0.002, 0.0], dtype=np.float32))
        canvas.plot_channels([
            ("MF4", True, t, t * 10., "#1769e0", "Nm", "mf4",
             {"sample_origin": origin}),
            ("CSV", True, t, t, "#008855", "V", "csv"),
        ], mode="subplot")
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas.restore_visible_xlim((-60., 64.))
        qapp.processEvents()
        cursor = canvas._cursor
        mf4_vb = canvas.axes_list[0].view_box
        pointer = canvas._glw.mapFromScene(mf4_vb.mapViewToScene(QPointF(1.8, 18.)))

        def hover(modifiers=Qt.NoModifier):
            cursor._last_t = 0
            assert cursor._handle_cursor_mouse_move(_Event(pointer, modifiers))

        def rings():
            out = []
            for marker in cursor._native_sample_markers:
                if not marker.isVisible():
                    out.append([])
                    continue
                xs, ys = marker.getData()
                out.append(sorted(zip(xs.tolist(), ys.tolist())))
            return out

        hover()
        assert cursor._cursor_line_items[0].value() == 1.0
        assert rings() == [[(1.0, 10.0)], [(1.0, 1.0)]]
        spots = list(cursor._native_sample_markers[0].data)
        assert {spot["pen"].color().name() for spot in spots} == {"#1769e0"}

        hover(Qt.AltModifier)
        assert cursor._cursor_line_items[0].value() != 1.0
        assert rings() == [[], []]
        cursor._free_hover = None

        hover()
        canvas.set_cursor_sample_rings_visible(False)
        assert rings() == [[], []]
        canvas.set_cursor_sample_rings_visible(True)
        assert rings() == [[(1.0, 10.0)], [(1.0, 1.0)]]

        assert cursor._handle_cursor_mouse_press(_Event(pointer))
        assert canvas.snapshot_cursor_placement()["ax"] == 1.0
        assert rings() == [[(1.0, 10.0)], [(1.0, 1.0)]]

        canvas.set_dual_cursor_mode(False)
        assert rings() == [[], []]
        canvas.set_dual_cursor_mode(True)
        hover()
        canvas.hide_live_cursor_items()
        assert rings() == [[], []]
        hover()
        canvas.set_cursor_visible(False)
        assert rings() == [[], []]

    @pytest.mark.parametrize("case", ["outside_view", "outside_pick_radius"])
    def test_snap_does_not_follow_an_ineligible_point(self, qapp, qtbot, case):
        from PyQt5.QtCore import QPointF

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(800, 420)
        canvas.show()
        t = np.arange(5, dtype=float)
        rows = [("CSV", True, t, t, "#1769e0", "V", "csv")]
        if case == "outside_pick_radius":
            rows.append(("Other", True, t, t, "#008855", "V", "csv"))
        canvas.plot_channels(rows, mode="overlay" if case == "outside_pick_radius" else "subplot")
        canvas.set_cursor_visible(True)
        vb = canvas.axes_list[0].view_box
        if case == "outside_view":
            canvas.restore_visible_xlim((1.1, 1.4))
            p = QPointF(1.2, 1.2)
        else:
            p = QPointF(1.2, 3.8)
        qapp.processEvents()
        pos = canvas._glw.mapFromScene(vb.mapViewToScene(p))
        raw = canvas._cursor._cursor_data_x_from_viewport_pos(pos)
        assert raw is not None
        assert canvas.data_x_from_viewport_pos(pos) == raw

    def test_keyboard_step_keeps_subplots_linked_and_mouse_handoff_has_a_deadband(self, qapp, qtbot):
        from PyQt5.QtCore import QPoint, QPointF
        from mf4_analyzer.io.sample_origin import SampleOrigin

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(800, 500)
        canvas.show()
        t = np.arange(20, dtype=float)
        origin = SampleOrigin(20, np.array([2, 4, 6, 10], dtype=np.int32),
                              np.zeros(4, dtype=np.float32))
        rows = [
            ("MF4", True, t, t, "#1769e0", "V", "mf4", {"sample_origin": origin}),
            ("CSV", True, t, t, "#008855", "V", "csv"),
        ]
        canvas.plot_channels(rows, mode="subplot")
        canvas.set_cursor_visible(True)
        canvas.restore_visible_xlim((1., 5.))
        qapp.processEvents()
        vb = canvas.axes_list[0].view_box
        # Inside the snap radius of sample 4 (snap-radius plan D1).
        pos = canvas._glw.mapFromScene(vb.mapViewToScene(QPointF(3.97, 4.)))
        canvas._cursor._last_t = 0
        assert canvas._cursor._handle_cursor_mouse_move(pos)
        assert canvas._cursor._cursor_line_items[0].value() == 4.0
        assert canvas.step_single_cursor(1, viewport_pos=pos)
        canvas.finish_keyboard_cursor_step()
        assert canvas.keyboard_cursor_x() == 6.0
        assert canvas._cursor._cursor_line_items[0].value() == 6.0
        for axis in canvas.axes_list:
            assert axis.get_xlim() == pytest.approx((2.4, 6.4))
        assert canvas._cursor_data_x_from_viewport_pos(pos) != 6.0
        canvas._cursor._handle_cursor_mouse_move(pos + QPoint(4, 0))
        assert canvas.keyboard_cursor_x() == 6.0
        canvas._cursor._handle_cursor_mouse_move(pos - QPoint(18, 0))
        assert canvas.keyboard_cursor_x() is None
        assert canvas.change_cursor_step(1, viewport_pos=pos) == "步长 10 点"
        assert canvas.change_cursor_step(1, viewport_pos=pos) == "步长 100 点"
        assert canvas.change_cursor_step(1, viewport_pos=pos) == "步长 1000 点"
        assert canvas.change_cursor_step(1, viewport_pos=pos) == "步长 1000 点"
        canvas.plot_channels(rows, mode="subplot")
        assert canvas.keyboard_cursor_x() is None
        assert canvas.change_cursor_step(0, viewport_pos=None) == "步长 1000 点"
        canvas.set_cursor_visible(False)
        canvas.set_cursor_visible(True)
        assert canvas.change_cursor_step(0, viewport_pos=None) == "步长 1 点"

    def test_single_cursor_html_preserves_full_channel_name_like_dual_cursor(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        full_name = "[tiaodamping] Rte_ESChkPlausi_mESMotorTorque_xds16"
        rest = "Rte_ESChkPlausi_mESMotorTorque_xds16"
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        rows = [
            (full_name, True, t, (t * 100.0).astype(np.float64), "#1769e0", "Nm", "fid-1"),
        ]

        pg = _pg_canvas(qapp)
        pg.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        single_emissions = []
        dual_emissions = []
        pg.cursor_info.connect(single_emissions.append)
        pg.dual_cursor_info.connect(dual_emissions.append)

        pg._emit_single_cursor_html(0.5)
        single_html = single_emissions[-1]
        pg._cursor.ax = 0.2
        pg._cursor.bx = 0.8
        pg._emit_dual_cursor_html()

        assert dual_emissions and rest in dual_emissions[-1]
        assert rest in single_html

    # test_dual_cursor_html_matches_format_dual_html_letter_for_letter was
    # removed in Phase D (2026-06-18) when TimeDomainCanvas (matplotlib) was
    # retired.  The parity contract is enforced by the shared formatter
    # _format_dual_html in mf4_analyzer.ui.plot_helpers.


class TestTimeDomainCustomXCursorContext:
    def test_time_x_header_and_rows_keep_delta_t(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 200, dtype=np.float64)
        canvas.plot_channels(
            [("speed", True, t, np.sin(2 * np.pi * t), "#1769e0", "rpm", "fid-1")],
            mode="overlay",
        )
        QCoreApplication.processEvents()
        headers, htmls, rows_seen = [], [], []
        canvas.cursor_info.connect(headers.append)
        canvas.dual_cursor_info.connect(htmls.append)
        canvas.dual_cursor_rows.connect(rows_seen.append)
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.20
        canvas._cursor.bx = 0.80
        canvas._emit_dual_cursor_html()
        header = headers[-1]
        html = htmls[-1]
        rows = rows_seen[-1]
        assert "ΔT=" in header
        assert "1/ΔT=" in header
        assert "Hz" in header
        assert "△" in html
        assert rows and rows[0][0] == "speed"

    def test_plot_channels_clears_stale_custom_x_context(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.time_xaxis import CursorXAxisContext
        from tests._helpers import wwt_factory as wwt

        canvas = _pg_canvas(qapp)
        series = wwt.sfns_like_hysteresis_arrays("cycle")
        ctx = CursorXAxisContext(
            mode="channel",
            identity=("f1", wwt.SFNS_RACK_TRAVEL),
            label=wwt.SFNS_RACK_TRAVEL,
            unit="mm",
        )
        canvas.plot_channels(
            [(
                wwt.SFNS_RACK_FORCE, True,
                np.asarray(series.x, dtype=np.float64),
                np.asarray(series.y, dtype=np.float64),
                "#1769e0", wwt.SFNS_RACK_FORCE_UNIT, "f1",
            )],
            mode="overlay",
            x_axis_context=ctx,
        )
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 1.0, 50, dtype=np.float64)
        canvas.plot_channels(
            [("speed", True, t, t, "#1769e0", "rpm", "fid-1")],
            mode="overlay",
        )
        QCoreApplication.processEvents()
        headers = []
        canvas.cursor_info.connect(headers.append)
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.20
        canvas._cursor.bx = 0.80
        canvas._emit_dual_cursor_html()
        header = headers[-1]
        assert "ΔT=" in header
        assert "mm" not in header
        assert "ΔX" not in header


class TestTimeDomainCanvasPGCursorInteraction:
    """Cursor helpers must be wired to real mouse interaction and visible
    pyqtgraph line items, not only callable from tests.
    """

    def test_single_cursor_mouse_move_emits_and_shows_lines(self, qapp):
        from PyQt5.QtCore import QCoreApplication, QEvent, Qt
        from PyQt5.QtGui import QMouseEvent

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)

        seen = []
        canvas.cursor_info.connect(seen.append)
        point = _viewport_point_for_data(canvas, canvas.axes_list[1], 0.42)
        event = QMouseEvent(
            QEvent.MouseMove, point, Qt.NoButton, Qt.NoButton, Qt.NoModifier
        )
        qapp.sendEvent(canvas._glw.viewport(), event)
        QCoreApplication.processEvents()

        assert seen, "mouse move in single-cursor mode must emit cursor_info"
        assert "t=" in seen[-1]
        line_items = canvas._cursor.line_items
        assert len(line_items) == len(canvas.axes_list)
        assert all(item.isVisible() for item in line_items)

    def test_dual_cursor_mouse_clicks_place_a_b_and_emit_stats(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt
        from PyQt5.QtTest import QTest

        canvas = _pg_canvas(qapp)
        # Rows keep a minimum height; the third one must be on screen.
        canvas.resize(canvas.width(), 900)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)

        primary_seen = []
        dual_seen = []
        canvas.cursor_info.connect(primary_seen.append)
        canvas.dual_cursor_info.connect(dual_seen.append)

        viewport = canvas._glw.viewport()
        point_a = _viewport_point_for_data(canvas, canvas.axes_list[0], 0.25)
        point_b = _viewport_point_for_data(canvas, canvas.axes_list[2], 0.75)
        QTest.mouseClick(viewport, Qt.LeftButton, Qt.NoModifier, point_a)
        QCoreApplication.processEvents()
        QTest.mouseClick(viewport, Qt.LeftButton, Qt.NoModifier, point_b)
        QCoreApplication.processEvents()

        assert canvas._cursor.ax == pytest.approx(0.25, abs=0.03)
        assert canvas._cursor.bx == pytest.approx(0.75, abs=0.03)
        assert primary_seen and "ΔT=" in primary_seen[-1]
        assert dual_seen and dual_seen[-1]
        a_items = canvas._cursor.a_items
        b_items = canvas._cursor.b_items
        assert len(a_items) == len(canvas.axes_list)
        assert len(b_items) == len(canvas.axes_list)
        assert all(item.isVisible() for item in a_items + b_items)

    def test_dual_cursor_marks_region_min_and_max_points(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt
        from PyQt5.QtTest import QTest

        canvas = _pg_canvas(qapp)
        t = np.array([0.0, 0.25, 0.50, 0.75, 1.0], dtype=np.float64)
        sig = np.array([1.0, -3.0, 2.0, 5.0, 0.0], dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, sig, "#1769e0", "rpm", "fid-1"),
        ], mode="single")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)

        viewport = canvas._glw.viewport()
        QTest.mouseClick(
            viewport, Qt.LeftButton, Qt.NoModifier,
            _viewport_point_for_data(canvas, canvas.axes_list[0], 0.20),
        )
        QCoreApplication.processEvents()
        QTest.mouseClick(
            viewport, Qt.LeftButton, Qt.NoModifier,
            _viewport_point_for_data(canvas, canvas.axes_list[0], 0.80),
        )
        QCoreApplication.processEvents()

        markers = canvas._cursor.extreme_markers
        assert len(markers) == 1
        xs, ys = markers[0].getData()
        assert list(xs) == pytest.approx([0.25, 0.75])
        assert list(ys) == pytest.approx([-3.0, 5.0])
        assert markers[0].isVisible()

        spots = list(markers[0].data)
        assert [spot["symbol"] for spot in spots] == ["o", "d"]
        assert [spot["brush"].color().name() for spot in spots] == [
            "#16a34a", "#dc2626",
        ]

    def test_cursor_display_options_filter_values_and_marker_scatter_independently(
        self, qapp
    ):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.chart_stack.cursor_display import CursorDisplayOptions

        canvas = _pg_canvas(qapp)
        t = np.asarray([0.0, 0.25, 0.50, 0.75, 1.0], dtype=np.float64)
        y = np.asarray([1.0, -3.0, 2.0, 5.0, 0.0], dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, y, "#1769e0", "rpm", "fid-1"),
        ], mode="overlay")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.20
        canvas._cursor.bx = 0.80

        htmls, rows_seen = [], []
        canvas.dual_cursor_info.connect(htmls.append)
        canvas.dual_cursor_rows.connect(rows_seen.append)
        canvas.set_cursor_display_options(CursorDisplayOptions(
            show_max_point=False,
            show_min_point=True,
            show_max_value=False,
            show_min_value=True,
            show_avg_value=False,
        ))
        canvas._emit_dual_cursor_html()
        assert "Min" in htmls[-1]
        assert "Max" not in htmls[-1]
        assert "Avg" not in htmls[-1]
        assert rows_seen[-1][0].max_value == pytest.approx(5.0)
        marker = canvas._cursor.extreme_markers[0]
        xs, ys = marker.getData()
        assert list(xs) == pytest.approx([0.25])
        assert list(ys) == pytest.approx([-3.0])
        assert [spot["symbol"] for spot in marker.data] == ["o"]

        before_html = htmls[-1]
        before_html_count = len(htmls)
        before_rows_count = len(rows_seen)
        canvas.set_cursor_display_options(CursorDisplayOptions(
            show_max_point=True,
            show_min_point=False,
            show_max_value=False,
            show_min_value=True,
            show_avg_value=False,
        ))
        assert len(htmls) == before_html_count
        assert len(rows_seen) == before_rows_count
        assert htmls[-1] == before_html
        xs, ys = marker.getData()
        assert list(xs) == pytest.approx([0.75])
        assert list(ys) == pytest.approx([5.0])
        assert [spot["symbol"] for spot in marker.data] == ["d"]

    def test_dual_cursor_marks_every_channel_in_a_shared_coaxis_group(self, qapp):
        """A co-axis slot must retain extrema for every member channel."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.array([0.0, 0.25, 0.50, 0.75, 1.0], dtype=np.float64)
        group = {"axis_group": 1}
        canvas.plot_channels([
            ("torque", True, t, np.array([1.0, -3.0, 2.0, 5.0, 0.0]),
             "#ef4444", "Nm", "fid-1", group),
            ("angle", True, t, np.array([4.0, 7.0, -2.0, 1.0, 0.0]),
             "#06b6d4", "deg", "fid-1", group),
            ("current", True, t, np.array([2.0, 0.0, 8.0, -4.0, 1.0]),
             "#8b5cf6", "A", "fid-1", group),
        ], mode="overlay")
        QCoreApplication.processEvents()
        assert len(canvas.axes_list) == 1

        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.20
        canvas._cursor.bx = 0.80
        canvas._emit_dual_cursor_html()

        markers = canvas._cursor.extreme_markers
        assert len(markers) == 1
        xs, ys = markers[0].getData()
        assert list(xs) == pytest.approx([0.25, 0.75, 0.50, 0.25, 0.75, 0.50])
        assert list(ys) == pytest.approx([-3.0, 5.0, -2.0, 7.0, -4.0, 8.0])
        assert markers[0].isVisible()

    def test_hidden_same_display_name_filters_only_its_composite_source(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
        canvas.plot_channels([
            ("[same] speed", True, t, np.asarray([0.0, 1.0, 2.0]),
             "#ef4444", "rpm", "fid-a"),
            ("[same] speed", True, t, np.asarray([10.0, 11.0, 12.0]),
             "#1769e0", "rpm", "fid-b"),
        ], mode="overlay")
        QCoreApplication.processEvents()
        line_items = list(canvas._channel_lines.composite_items())
        assert len(line_items) == 2
        line_items[0][2][1].plot_data_item.setVisible(False)
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.0
        canvas._cursor.bx = 1.0
        rows_seen = []
        canvas.dual_cursor_rows.connect(rows_seen.append)

        canvas._emit_dual_cursor_html()

        assert [row.identity for row in rows_seen[-1]] == [line_items[1][0]]

    def test_clear_drops_transient_markers_but_keeps_display_preferences(self, qapp):
        from mf4_analyzer.ui.chart_stack.cursor_display import CursorDisplayOptions

        canvas = _pg_canvas(qapp)
        t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, np.asarray([0.0, 3.0, -1.0]),
             "#1769e0", "rpm", "fid-a"),
        ], mode="overlay")
        options = CursorDisplayOptions(show_max_point=False)
        canvas.set_cursor_display_options(options)
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.0
        canvas._cursor.bx = 1.0
        canvas._emit_dual_cursor_html()
        assert canvas._cursor.extreme_markers

        canvas.clear()

        assert canvas._cursor.extreme_markers == []
        assert canvas.cursor_display_options() is options

    def test_marker_update_programming_error_propagates(self, qapp, monkeypatch):
        canvas = _pg_canvas(qapp)
        t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, np.asarray([0.0, 3.0, -1.0]),
             "#1769e0", "rpm", "fid-a"),
        ], mode="overlay")
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.0
        canvas._cursor.bx = 1.0
        canvas._emit_dual_cursor_html()
        marker = canvas._cursor.extreme_markers[0]

        def fail_set_data(*_args, **_kwargs):
            raise RuntimeError("intentional marker programming error")

        monkeypatch.setattr(marker, "setData", fail_set_data)
        with pytest.raises(RuntimeError, match="intentional marker programming error"):
            canvas._cursor._update_dual_cursor_extreme_markers(
                canvas._cursor._dual_cursor_extreme_points
            )

    def test_clear_tolerates_a_deleted_marker_wrapper(self, qapp):
        canvas = _pg_canvas(qapp)
        t = np.asarray([0.0, 0.5, 1.0], dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, np.asarray([0.0, 3.0, -1.0]),
             "#1769e0", "rpm", "fid-a"),
        ], mode="overlay")
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 0.0
        canvas._cursor.bx = 1.0
        canvas._emit_dual_cursor_html()
        marker = canvas._cursor.extreme_markers[0]
        marker.setData = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("wrapped C/C++ object of type ScatterPlotItem has been deleted")
        )

        canvas.clear()

        assert canvas._cursor.extreme_markers == []

    def test_dual_cursor_hover_move_does_not_recompute_stats(self, qapp, monkeypatch):
        from PyQt5.QtCore import QCoreApplication, Qt
        from PyQt5.QtTest import QTest

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)

        viewport = canvas._glw.viewport()
        QTest.mouseClick(
            viewport, Qt.LeftButton, Qt.NoModifier,
            _viewport_point_for_data(canvas, canvas.axes_list[0], 0.25),
        )
        QCoreApplication.processEvents()
        QTest.mouseClick(
            viewport, Qt.LeftButton, Qt.NoModifier,
            _viewport_point_for_data(canvas, canvas.axes_list[2], 0.75),
        )
        QCoreApplication.processEvents()

        calls = []
        monkeypatch.setattr(
            canvas, "_emit_dual_cursor_html", lambda *a, **k: calls.append(1)
        )
        canvas._cursor.last_t = 0

        point = _viewport_point_for_data(canvas, canvas.axes_list[1], 0.5)
        assert canvas._handle_cursor_mouse_move(_FakeMove(point.x(), point.y())) is True

        assert calls == []
        line_items = canvas._cursor.line_items
        assert line_items
        assert all(item.isVisible() for item in line_items)

    def test_cursor_mousemove_with_left_button_does_not_consume_pan_drag(self, qapp):
        from PyQt5.QtCore import QCoreApplication, QEvent, Qt
        from PyQt5.QtGui import QMouseEvent

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:2], mode="subplot")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)

        point = _viewport_point_for_data(canvas, canvas.axes_list[0], 0.5)
        event = QMouseEvent(
            QEvent.MouseMove, point, Qt.NoButton, Qt.LeftButton, Qt.NoModifier
        )
        consumed = canvas.eventFilter(canvas._glw.viewport(), event)
        assert consumed is False

    def test_single_cursor_mousemove_is_throttled_to_one_emit_per_33ms(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)

        seen = []
        canvas.cursor_info.connect(seen.append)
        point = _viewport_point_for_data(canvas, canvas.axes_list[0], 0.5)

        for _ in range(5):
            assert canvas._handle_cursor_mouse_move(point) is True

        assert len(seen) == 1

        canvas._cursor.last_t -= 40
        assert canvas._handle_cursor_mouse_move(point) is True
        assert len(seen) == 2


class _FakeMenuEvent:
    """Minimal stand-in for the pyqtgraph mouse event a ViewBox passes to
    ``raiseContextMenu``. It needs ``acceptedItem`` (read by the scene's
    ``getContextMenus``) and ``screenPos()`` (read before ``popup``)."""

    def __init__(self, accepted_item, scene_pos=None):
        self.acceptedItem = accepted_item
        self._scene_pos = scene_pos

    def screenPos(self):
        from PyQt5.QtCore import QPointF

        return QPointF(0.0, 0.0)

    def scenePos(self):
        from PyQt5.QtCore import QPointF

        return self._scene_pos or QPointF(0.0, 0.0)


def _assemble_and_redesign_menu(qapp, canvas, view_box, monkeypatch, scene_pos=None):
    """Drive the REAL ``raiseContextMenu`` path (assemble Plot Options +
    Export, then reshape per design A–D) without actually popping a window.

    Returns the assembled+reshaped QMenu. ``QMenu.popup`` is patched to a
    no-op so nothing is shown under offscreen Qt.
    """
    from PyQt5.QtWidgets import QMenu

    captured = {}

    def _fake_popup(self, *_args, **_kwargs):
        captured["menu"] = self

    monkeypatch.setattr(QMenu, "popup", _fake_popup, raising=True)
    ev = _FakeMenuEvent(view_box, scene_pos)
    view_box.raiseContextMenu(ev)
    return captured.get("menu")


def _top_level_texts(menu):
    return [
        a.text().replace("&", "").strip()
        for a in menu.actions()
        if not a.isSeparator()
    ]


def _inline_panel(menu):
    from PyQt5.QtWidgets import QWidgetAction

    panels = [
        action.defaultWidget()
        for action in menu.actions()
        if isinstance(action, QWidgetAction)
        and action.defaultWidget() is not None
        and action.defaultWidget().objectName() == "pgContextInlinePanel"
    ]
    assert len(panels) == 1
    return panels[0]


def _panel_button(panel, object_name):
    from PyQt5.QtWidgets import QPushButton, QToolButton

    button = panel.findChild((QPushButton, QToolButton), object_name)
    assert button is not None
    return button


def _panel_edit(panel, object_name):
    from PyQt5.QtWidgets import QLineEdit

    edit = panel.findChild(QLineEdit, object_name)
    assert edit is not None
    return edit


def _panel_labels(panel):
    from PyQt5.QtWidgets import QLabel

    return [
        label.text()
        for label in panel.findChildren(QLabel)
        if label.objectName() == "pgContextInlineLabel"
    ]


class TestTimeDomainCanvasPGContextMenuRedesign:
    """Design 2026-05-30 §A–§D: the right-click menu is the reshaped native
    pyqtgraph QMenu — only the agreed top-level items survive, tooltips are
    off, and 鼠标操作 is wired to the toolbar's mouse-mode state machine."""

    # ---- §A structure: only the agreed items, removed ones absent ----
    def test_top_level_menu_contains_only_inline_panel(self, qapp, monkeypatch):
        from PyQt5.QtWidgets import QWidgetAction

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        # Register a controller to mirror the real app. The context menu should
        # still keep mouse-mode operations toolbar-owned.
        class _Ctl:
            def current_mouse_mode(self):
                return ""
            def set_pan_mode(self):
                pass
            def set_zoom_mode(self):
                pass
        canvas.register_mouse_mode_controller(_Ctl())

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        assert menu is not None

        _inline_panel(menu)

        named = _top_level_texts(menu)
        assert named == [""]
        for removed in ("Y 轴自适应", "查看全部", "X 轴范围", "Y 轴范围", "网格"):
            assert removed not in named
        assert "鼠标操作" not in named
        assert "鼠标模式" not in named

    def test_removed_entries_are_absent_from_assembled_menu(
        self, qapp, monkeypatch
    ):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        top = _top_level_texts(menu)

        for banned in ("绘图选项", "Plot Options", "导出...", "Export...", "变换", "降采样"):
            assert banned not in top

    def test_keep_plot_options_keeps_plot_options_after_inline_panel(self, qapp):
        from PyQt5.QtWidgets import QAction, QMenu

        from mf4_analyzer.ui.pg_canvas.context_menu import redesign_pg_context_menu

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        handle = canvas.axes_list[0]
        menu = QMenu()
        menu.addAction(QAction("View All", menu))
        menu.addAction(QAction("Plot Options", menu))

        redesign_pg_context_menu(
            menu,
            handle.plot_item,
            None,
            keep_plot_options=True,
        )

        assert _inline_panel(menu).objectName() == "pgContextInlinePanel"
        assert _top_level_texts(menu) == ["", "绘图选项"]

    def test_annotation_delete_entries_are_absent_from_context_menu(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box
        # A bare stand-in would reach the deferred label layout.
        canvas._annotations.add_resolved_remark(vb, None, 0.5, 20.0, "#1769e0", "rpm")
        assert canvas.remark_count() == 1

        _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        named = _top_level_texts(menu)

        assert "删除最近标注" not in named
        assert "删除全部标注" not in named

    def test_annotation_mode_right_click_deletes_without_context_menu(
        self, qapp, monkeypatch,
    ):
        from PyQt5.QtCore import QPointF
        from PyQt5.QtWidgets import QMenu

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box
        canvas.set_remark_enabled(True)
        scene_pos = QPointF(12.0, 34.0)
        removed = []
        popped = []
        monkeypatch.setattr(
            canvas._annotations,
            "_remove_remark_at",
            lambda sp: removed.append(sp),
        )
        monkeypatch.setattr(QMenu, "popup", lambda *args, **kwargs: popped.append(args))

        vb.raiseContextMenu(_FakeMenuEvent(vb, scene_pos))

        assert removed == [scene_pos]
        assert popped == []

    def test_inline_panel_rows_labels_and_buttons_match_contract(
        self, qapp, monkeypatch
    ):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)

        assert _panel_labels(panel) == ["鼠标", "查看", "X范围", "Y范围", "网格"]
        assert _panel_button(panel, "pgContextYFitButton").text() == "Y适应"
        assert _panel_button(panel, "pgContextViewAllButton").text() == "全图"
        assert _panel_button(panel, "pgContextZoomButton").toolTip() == "框选"
        assert _panel_button(panel, "pgContextPanButton").toolTip() == "平移"
        assert _panel_button(panel, "pgContextGridXChip").text() == "X"
        assert _panel_button(panel, "pgContextGridYChip").text() == "Y"
        for name in (
            "pgContextYFitButton",
            "pgContextViewAllButton",
            "pgContextXMinEdit",
            "pgContextXMaxEdit",
            "pgContextYMinEdit",
            "pgContextYMaxEdit",
        ):
            widget = panel.findChild(QWidget, name)
            assert widget.width() == 72
            assert widget.height() == 30
        for name in ("pgContextGridXChip", "pgContextGridYChip"):
            chip = _panel_button(panel, name)
            assert chip.width() == 48
            assert chip.height() == 30

    def test_overlay_grid_chip_x_toggle_does_not_enable_y_grid(self, qapp, monkeypatch):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="overlay")
        QCoreApplication.processEvents()

        pi = canvas._x_master_handle.plot_item
        vb = canvas._x_master_handle.view_box
        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        act_x = _panel_button(panel, "pgContextGridXChip")
        act_y = _panel_button(panel, "pgContextGridYChip")

        assert act_x.isChecked()
        assert not act_y.isChecked()
        assert not act_y.isEnabled()

        act_x.click()
        QCoreApplication.processEvents()

        assert not pi.getAxis("bottom").grid
        assert not pi.getAxis("left").grid
        assert not pi.getAxis("right").grid
        for ax_item in canvas._overlay_axes.aux_axes:
            assert not ax_item.grid

    def test_inline_grid_chip_toggle_keeps_top_right_grid_disabled(self, qapp):
        """The SHARED grid submenu must honor the line/heatmap canvas policy:
        only left+bottom carry the grid; top+right stay OFF. pyqtgraph's
        showGrid lights all four built-in axes, so without the
        re-disable-top/right guard a single context-menu toggle would re-light
        them and re-introduce the FIX4 double-gridline (boundary) artifact.
        Assert ``ax.grid`` state per the boundary-grid lesson — do NOT drive
        the real generateDrawSpecs (it access-violates offscreen)."""
        import pyqtgraph as pg
        from mf4_analyzer.ui.pg_canvas.context_menu import (
            _make_inline_context_panel_action,
        )

        glw = pg.GraphicsLayoutWidget()
        plot_item = glw.addPlot()
        # Reproduce the canvases' constructor policy: top+right grid OFF
        # (heatmap_canvas.py:613-614, line_canvas.py:145-146).
        plot_item.getAxis("top").setGrid(False)
        plot_item.getAxis("right").setGrid(False)

        menu = pg.QtWidgets.QMenu()
        menu.addAction(_make_inline_context_panel_action(
            menu,
            plot_item,
            None,
            allow_y_grid=True,
        ))
        panel = _inline_panel(menu)
        act_x = _panel_button(panel, "pgContextGridXChip")
        act_y = _panel_button(panel, "pgContextGridYChip")

        # Enable both X and Y grid through the shared submenu toggle path.
        if not act_x.isChecked():
            act_x.click()
        if not act_y.isChecked():
            act_y.click()

        # left+bottom carry the grid (boundary-suppressing axes)...
        assert plot_item.getAxis("bottom").grid
        assert plot_item.getAxis("left").grid
        # ...but top+right MUST remain disabled despite showGrid lighting all
        # four — otherwise the plain top/right axes re-draw the boundary line.
        assert plot_item.getAxis("top").grid is False
        assert plot_item.getAxis("right").grid is False

        glw.deleteLater()

    def test_context_menu_view_all_resets_overlay_raw_x_and_per_channel_y(
        self, qapp, monkeypatch
    ):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        rows = _five_channel_rows()[:2]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        left = canvas.axes_list[0]
        right = canvas.axes_list[1]
        left.set_xlim(0.2, 0.4)
        left.set_ylim(-1.0, 1.0)
        right.set_ylim(45.0, 55.0)
        QCoreApplication.processEvents()

        menu = _assemble_and_redesign_menu(
            qapp, canvas, canvas._x_master_handle.view_box, monkeypatch
        )
        view_all = _panel_button(_inline_panel(menu), "pgContextViewAllButton")
        view_all.click()
        QCoreApplication.processEvents()

        from mf4_analyzer.ui.pg_canvas.ticks_math import _frame_to_nice

        t0 = rows[0][2]
        sig0 = rows[0][3]
        sig1 = rows[1][3]
        assert left.get_xlim() == pytest.approx(
            (float(t0.min()), float(t0.max())),
            abs=1e-6,
        )
        # Home pads Y by 5% then snaps to nice tick boundaries so Y-axis
        # labels and grid lines start and end exactly at the viewport edges.
        n_y = max(3, min(20, canvas._tick_density_controller.density[1]))
        lo0, hi0 = float(sig0.min()), float(sig0.max())
        pad0 = (hi0 - lo0) * 0.05
        exp_lo0, exp_hi0, _ = _frame_to_nice(lo0 - pad0, hi0 + pad0, n_y)
        assert left.get_ylim() == pytest.approx((exp_lo0, exp_hi0), rel=1e-6)
        lo1, hi1 = float(sig1.min()), float(sig1.max())
        pad1 = (hi1 - lo1) * 0.05
        exp_lo1, exp_hi1, _ = _frame_to_nice(lo1 - pad1, hi1 + pad1, n_y)
        assert right.get_ylim() == pytest.approx((exp_lo1, exp_hi1), rel=1e-6)

    def test_inline_panel_has_translucent_background_and_no_submenus(
        self, qapp, monkeypatch
    ):
        from PyQt5.QtCore import Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        # Parity anchor: the top-level menu is already translucent.
        assert menu.testAttribute(Qt.WA_TranslucentBackground)
        panel = _inline_panel(menu)
        assert panel.testAttribute(Qt.WA_TranslucentBackground)
        assert panel.autoFillBackground() is False
        assert all(action.menu() is None for action in menu.actions())

    def test_context_menus_disable_native_drop_shadow(self, qapp, monkeypatch):
        """The rounded QSS corners render transparent, but macOS still paints a
        square native drop-shadow around the popup's bounding rect — the
        residual right angles the user reported. NoDropShadowWindowHint (and
        FramelessWindowHint) on the menu AND every submenu kills it."""
        from PyQt5.QtCore import Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        menus = [menu]
        for m in menus:
            flags = m.windowFlags()
            assert bool(flags & Qt.NoDropShadowWindowHint), (
                f"{m.title()!r} menu must set NoDropShadowWindowHint"
            )
            assert bool(flags & Qt.FramelessWindowHint), (
                f"{m.title()!r} menu must set FramelessWindowHint"
            )

    def test_inline_range_edits_show_current_viewbox_values_and_apply_valid_input(
        self, qapp, monkeypatch
    ):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box
        vb.setXRange(1.25, 4.5, padding=0)
        vb.setYRange(-2.5, 3.75, padding=0)
        QCoreApplication.processEvents()

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        x_min = _panel_edit(panel, "pgContextXMinEdit")
        x_max = _panel_edit(panel, "pgContextXMaxEdit")
        y_min = _panel_edit(panel, "pgContextYMinEdit")
        y_max = _panel_edit(panel, "pgContextYMaxEdit")

        assert (x_min.text(), x_max.text()) == ("1.25", "4.5")
        assert (y_min.text(), y_max.text()) == ("-2.5", "3.75")
        assert "自动" not in {x_min.text(), x_max.text(), y_min.text(), y_max.text()}

        x_min.setText("2")
        x_max.setText("3")
        x_max.editingFinished.emit()
        QCoreApplication.processEvents()
        assert vb.viewRange()[0] == pytest.approx([2.0, 3.0])

        y_min.setText("-1")
        y_max.setText("1")
        y_max.editingFinished.emit()
        QCoreApplication.processEvents()
        assert vb.viewRange()[1] == pytest.approx([-1.0, 1.0])

    def test_inline_range_edits_reject_invalid_input_and_restore_current_range(
        self, qapp, monkeypatch
    ):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box
        vb.setXRange(1.0, 2.0, padding=0)
        vb.setYRange(-3.0, 4.0, padding=0)
        QCoreApplication.processEvents()

        panel = _inline_panel(_assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch))
        x_min = _panel_edit(panel, "pgContextXMinEdit")
        x_max = _panel_edit(panel, "pgContextXMaxEdit")
        y_min = _panel_edit(panel, "pgContextYMinEdit")
        y_max = _panel_edit(panel, "pgContextYMaxEdit")

        x_min.setText("oops")
        x_max.editingFinished.emit()
        assert vb.viewRange()[0] == pytest.approx([1.0, 2.0])
        assert (x_min.text(), x_max.text()) == ("1", "2")

        y_min.setText("9")
        y_max.setText("1")
        y_max.editingFinished.emit()
        QCoreApplication.processEvents()
        assert vb.viewRange()[1] == pytest.approx([-3.0, 4.0])
        assert (y_min.text(), y_max.text()) == ("-3", "4")

    def test_inline_range_edits_tab_from_start_to_end_without_second_click(
        self, qapp, qtbot, monkeypatch
    ):
        """X/Y 起点 Tab 到终点；同一面板覆盖时域 / 频谱 / 时频 / 频响。"""
        from PyQt5.QtCore import QCoreApplication, QEvent, Qt
        from PyQt5.QtGui import QKeyEvent
        from PyQt5.QtWidgets import QApplication, QLineEdit, QWidget

        from mf4_analyzer.ui.pg_canvas.context_menu import _RangeLineEdit

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box
        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        names = (
            "pgContextXMinEdit",
            "pgContextXMaxEdit",
            "pgContextYMinEdit",
            "pgContextYMaxEdit",
        )
        edits = [_panel_edit(panel, name) for name in names]
        assert all(isinstance(edit, _RangeLineEdit) for edit in edits)
        assert all(isinstance(edit, QLineEdit) for edit in edits)

        host = QWidget()
        qtbot.addWidget(host)
        panel.setParent(host)
        host.show()
        QCoreApplication.processEvents()
        edits[0].setFocus(Qt.TabFocusReason)
        QCoreApplication.processEvents()
        assert QApplication.focusWidget() is edits[0]

        def _tab(*, reverse=False):
            focused = QApplication.focusWidget()
            key = Qt.Key_Backtab if reverse else Qt.Key_Tab
            mods = Qt.ShiftModifier if reverse else Qt.NoModifier
            press = QKeyEvent(QEvent.KeyPress, key, mods)
            assert focused.event(press) is True

        _tab()
        QCoreApplication.processEvents()
        assert QApplication.focusWidget() is edits[1]
        assert edits[1].selectedText() == edits[1].text()

        _tab()
        QCoreApplication.processEvents()
        assert QApplication.focusWidget() is edits[2]
        _tab()
        QCoreApplication.processEvents()
        assert QApplication.focusWidget() is edits[3]
        _tab(reverse=True)
        QCoreApplication.processEvents()
        assert QApplication.focusWidget() is edits[2]

    def test_inline_range_edits_tab_inside_pair_does_not_apply_partial_range(
        self, qapp, qtbot, monkeypatch
    ):
        """Tab from min to max keeps both drafts; apply only after leaving the pair."""
        from PyQt5.QtCore import QCoreApplication, QEvent, Qt
        from PyQt5.QtGui import QKeyEvent
        from PyQt5.QtWidgets import QApplication, QWidget

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box
        vb.setXRange(1.0, 2.0, padding=0)
        QCoreApplication.processEvents()

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        x_min = _panel_edit(panel, "pgContextXMinEdit")
        x_max = _panel_edit(panel, "pgContextXMaxEdit")
        y_min = _panel_edit(panel, "pgContextYMinEdit")
        host = QWidget()
        qtbot.addWidget(host)
        panel.setParent(host)
        host.show()
        QCoreApplication.processEvents()

        x_min.setFocus(Qt.OtherFocusReason)
        x_min.setText("5")
        press = QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier)
        assert x_min.event(press) is True
        QCoreApplication.processEvents()

        assert QApplication.focusWidget() is x_max
        assert x_min.text() == "5"
        assert vb.viewRange()[0] == pytest.approx([1.0, 2.0])

        x_max.setText("8")
        y_min.setFocus(Qt.OtherFocusReason)
        QCoreApplication.processEvents()
        assert vb.viewRange()[0] == pytest.approx([5.0, 8.0])

    def test_inline_y_range_edits_target_triggered_overlay_viewbox(
        self, qapp, monkeypatch
    ):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        QCoreApplication.processEvents()

        master = canvas.axes_list[0]
        aux = canvas.axes_list[1]
        master.set_ylim(-1.0, 1.0)
        aux.set_ylim(40.0, 60.0)
        QCoreApplication.processEvents()

        axis = aux.y_axis_item()
        menu = _assemble_and_redesign_menu(
            qapp, canvas, aux.view_box, monkeypatch, axis.mapToScene(axis.rect().center())
        )
        panel = _inline_panel(menu)
        y_min = _panel_edit(panel, "pgContextYMinEdit")
        y_max = _panel_edit(panel, "pgContextYMaxEdit")
        assert tuple(float(edit.text()) for edit in (y_min, y_max)) == pytest.approx(
            (40.0, 60.0)
        )

        y_min.setText("42")
        y_max.setText("58")
        y_max.editingFinished.emit()
        QCoreApplication.processEvents()

        assert master.get_ylim() == pytest.approx((-1.0, 1.0))
        assert aux.get_ylim() == pytest.approx((42.0, 58.0))

        ticks = aux.y_axis_item()._tickLevels[0]
        assert (ticks[0][0], ticks[-1][0]) == (42, 58)

    @pytest.mark.parametrize("target", ["plot", "bottom", 0, 1, 2])
    def test_overlay_range_menu_real_click_targets_only_axis_columns(
        self, qapp, qtbot, monkeypatch, target
    ):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QLabel, QLineEdit
        from PyQt5.QtTest import QSignalSpy

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(1000, 690)
        canvas.plot_channels(_five_channel_rows()[:3], mode="overlay")
        canvas.set_tick_density(20, 17)
        qapp.processEvents()
        master = canvas._x_master_handle
        axes = canvas.axes_list
        before = [h.get_ylim() for h in axes]
        changes = QSignalSpy(canvas.visible_range_changed)
        if target == "plot":
            item = master.view_box
        elif target == "bottom":
            item = master.plot_item.getAxis("bottom")
        else:
            item = axes[target].y_axis_item()
        panel = self._right_click(canvas, item, qtbot, monkeypatch)
        if isinstance(target, str):
            assert panel.findChild(QLineEdit, "pgContextYMinEdit") is None
            assert any(label.text() == "请右键目标 Y 轴" for label in panel.findChildren(QLabel))
            assert [edit.objectName() for edit in panel._range_edits] == [
                "pgContextXMinEdit", "pgContextXMaxEdit"
            ]
            assert [h.get_ylim() for h in axes] == before
        else:
            history = QSignalSpy(axes[target].view_box.sigRangeChangedManually)
            low = _panel_edit(panel, "pgContextYMinEdit")
            high = _panel_edit(panel, "pgContextYMaxEdit")
            low.setText("-2")
            high.setText("2")
            qtbot.keyClick(high, Qt.Key_Return)
            high.editingFinished.emit()
            assert len(history) == 1
            assert len(changes) == 1
            before[target] = (-2.0, 2.0)
            assert [h.get_ylim() for h in axes] == before
            ticks = axes[target].y_axis_item()._tickLevels[0]
            assert [v for v, _ in ticks] == pytest.approx(np.linspace(-2, 2, 18))
        assert master.get_ylim() == (0.0, 1.0)

    @staticmethod
    def _right_click(canvas, item, qtbot, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QMenu

        menus = []
        monkeypatch.setattr(QMenu, "popup", lambda menu, *_args: menus.append(menu))
        pos = canvas._glw.mapFromScene(item.mapToScene(item.rect().center()))
        qtbot.mouseClick(canvas._glw.viewport(), Qt.RightButton, pos=pos)
        assert len(menus) == 1
        return _inline_panel(menus[0])

    @pytest.mark.parametrize("location", ["plot", "bottom"])
    def test_shared_overlay_menu_uses_engineering_values_and_retains_unedited_precision(
        self, qapp, qtbot, monkeypatch, location
    ):
        from PyQt5.QtTest import QSignalSpy

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = [(*row, {"axis_group": 2}) for row in _five_channel_rows()[:2]]
        canvas.plot_channels(rows, mode="overlay")
        axis, = canvas.axes_list
        axis.set_yscale("log")
        axis.set_engineering_ylim(0.123456789, 100)
        qapp.processEvents()
        master = canvas._x_master_handle
        item = master.view_box if location == "plot" else master.plot_item.getAxis("bottom")
        panel = self._right_click(canvas, item, qtbot, monkeypatch)
        low = _panel_edit(panel, "pgContextYMinEdit")
        high = _panel_edit(panel, "pgContextYMaxEdit")
        assert float(low.text()) == pytest.approx(0.123456789, abs=0.0005)
        assert high.text() == "100"
        changes = QSignalSpy(canvas.visible_range_changed)
        before = axis.get_ylim()
        low.editingFinished.emit()
        low.setText("-1")
        low.returnPressed.emit()
        assert not changes
        assert axis.get_ylim() == before
        high.setText("1000")
        high.returnPressed.emit()
        assert len(changes) == 1
        assert axis.get_ylim() == pytest.approx((before[0], 3), abs=1e-13)
        assert master.get_ylim() == (0.0, 1.0)
        canvas.plot_channels(rows, mode="overlay")
        new_axis, = canvas.axes_list
        new_limits = new_axis.get_ylim()
        high.setText("10")
        high.returnPressed.emit()
        assert new_axis.get_ylim() == new_limits
        assert axis.get_ylim() == pytest.approx((before[0], 3), abs=1e-13)

    def test_overlay_menu_rejects_invalid_y_before_any_write(self, qapp, qtbot, monkeypatch):
        from PyQt5.QtTest import QSignalSpy

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        qapp.processEvents()
        axis = canvas.axes_list[1]
        panel = self._right_click(canvas, axis.y_axis_item(), qtbot, monkeypatch)
        low = _panel_edit(panel, "pgContextYMinEdit")
        high = _panel_edit(panel, "pgContextYMaxEdit")
        before = (low.text(), high.text())
        limits = axis.get_ylim()
        changed = QSignalSpy(axis.view_box.sigYRangeChanged)
        for pair in [
            ("", "1"), ("nan", "1"), ("-inf", "1"), ("0", "inf"),
            ("3", "3"), ("5", "1"), ("-1e308", "1e308"), ("1", "1.0000000000000002"),
        ]:
            low.setText(pair[0])
            high.setText(pair[1])
            high.returnPressed.emit()
            assert not changed, pair
            assert axis.get_ylim() == limits
            assert (low.text(), high.text()) == before
            assert low.accessibleDescription()

    def test_overlay_menu_reopen_disposes_panel_and_error_fits_popup(self, qapp, qtbot):
        from PyQt5.QtCore import QEvent, Qt
        from mf4_analyzer.ui.pg_canvas.context_menu import _PgContextInlinePanel

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        qapp.processEvents()
        item = canvas.axes_list[1].y_axis_item()
        pos = canvas._glw.mapFromScene(item.mapToScene(item.rect().center()))
        for _ in range(2):
            qtbot.mouseClick(canvas._glw.viewport(), Qt.RightButton, pos=pos)
            qapp.sendPostedEvents(None, QEvent.DeferredDelete)
            menu = qapp.activePopupWidget()
            assert menu is not None
            try:
                panel, = menu.findChildren(_PgContextInlinePanel)
                low = _panel_edit(panel, "pgContextYMinEdit")
                high = _panel_edit(panel, "pgContextYMaxEdit")
                qtbot.mouseClick(low, Qt.LeftButton)
                qtbot.keyClicks(low, "999")
                qtbot.keyClick(low, Qt.Key_Tab)
                assert high.hasFocus()
                assert low.text() == "999"
                assert not panel._range_error.isVisible()
                qtbot.keyClick(high, Qt.Key_Return)
                qapp.processEvents()
                error = panel._range_error
                assert error.isVisible()
                assert error.visibleRegion().boundingRect() == error.rect()
                assert error.height() >= error.fontMetrics().height()
            finally:
                menu.close()

    # ---- §B tooltip fix ----
    def test_tooltips_visible_is_false_and_actions_have_no_tooltip(
        self, qapp, monkeypatch
    ):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        # toolTipsVisible(False) is the bug fix: even if Qt falls back to
        # toolTip()==text(), nothing floats over the second-level form.
        assert menu.toolTipsVisible() is False

        # The occluding help is the long descriptive tooltip we used to set
        # (e.g. "回到完整数据范围…"). After the redesign no surviving action
        # carries a descriptive tooltip — Qt's harmless text fallback aside,
        # the tooltip must never be longer than the label itself.
        def _assert_no_descriptive_tooltip(action):
            tip = action.toolTip()
            label = action.text().replace("&", "").strip()
            assert tip in ("", label), (
                f"action {label!r} kept a descriptive tooltip: {tip!r}"
            )

        for action in menu.actions():
            if action.isSeparator():
                continue
            _assert_no_descriptive_tooltip(action)
            assert action.menu() is None

        panel = _inline_panel(menu)
        assert _panel_button(panel, "pgContextZoomButton").toolTip() == "框选"
        assert _panel_button(panel, "pgContextPanButton").toolTip() == "平移"
        assert _panel_button(panel, "pgContextYFitButton").toolTip() == ""
        assert _panel_button(panel, "pgContextViewAllButton").toolTip() == ""

    # ---- §④b context menu keeps mouse mode toolbar-owned ----
    def test_context_menu_keeps_mouse_mode_inline_buttons(self, qapp, monkeypatch):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        class _Ctl:
            def __init__(self):
                self.mode = ""
            def current_mouse_mode(self):
                return self.mode
            def set_pan_mode(self):
                self.mode = "pan"
            def set_zoom_mode(self):
                self.mode = "zoom"

        canvas.register_mouse_mode_controller(_Ctl())

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        zoom = _panel_button(panel, "pgContextZoomButton")
        pan = _panel_button(panel, "pgContextPanButton")
        assert zoom.toolTip() == "框选"
        assert pan.toolTip() == "平移"
        assert not zoom.isChecked()
        assert not pan.isChecked()
        zoom.click()
        assert canvas._mouse_mode_controller.mode == "zoom"
        assert _top_level_texts(menu)[0] == ""

    def test_inline_panel_keeps_mouse_buttons_disabled_when_no_controller(
        self, qapp, monkeypatch
    ):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        # No controller registered -> defensive: the panel remains the single
        # menu entry, but toolbar-owned mouse buttons cannot mutate state.
        canvas._mouse_mode_controller = None
        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        assert _top_level_texts(menu) == [""]
        assert not _panel_button(panel, "pgContextZoomButton").isEnabled()
        assert not _panel_button(panel, "pgContextPanButton").isEnabled()

    def test_context_menu_shell_and_inline_panel_are_transparent(
        self, qapp, monkeypatch
    ):
        from PyQt5.QtCore import Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        vb = canvas.axes_list[0].view_box

        menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
        panel = _inline_panel(menu)
        assert menu.objectName() == "pgContextMenu"
        assert menu.testAttribute(Qt.WA_TranslucentBackground)
        assert panel.testAttribute(Qt.WA_TranslucentBackground)
        assert panel.autoFillBackground() is False


class TestTimeDomainCanvasPGScroll:
    """Scroll behavior parity: Ctrl+wheel zooms X, Shift+wheel zooms Y,
    plain wheel at the Y axis pans one channel. Tests use two-frame strict-difference assertions
    on the visible range, not branch-reached snapshots."""

    def test_ctrl_wheel_zooms_x(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        primary = canvas._primary_xaxis_ax
        primary.set_xlim(0.0, 1.0)
        primary.set_ylim(-2000.0, 2000.0)
        QCoreApplication.processEvents()

        x_before = primary.get_xlim()
        y_before = primary.get_ylim()

        # Wheel up with Ctrl: zoom IN on X. delta>0 → zoom in.
        canvas._handle_wheel_dispatch(delta=120, modifiers=Qt.ControlModifier, x_pos=0.5, y_pos=0.0)
        QCoreApplication.processEvents()

        x_after = primary.get_xlim()
        y_after = primary.get_ylim()

        assert x_after != x_before, (
            f"Ctrl+wheel must change xlim; got {x_after!r} == {x_before!r}"
        )
        # X span must strictly shrink on zoom-in.
        assert (x_after[1] - x_after[0]) < (x_before[1] - x_before[0]), (
            f"zoom-in must shrink X span; before={x_before!r}, after={x_after!r}"
        )
        # Y MUST be untouched (Ctrl is the X-zoom modifier).
        assert y_after == pytest.approx(y_before), (
            f"Ctrl+wheel must NOT change ylim; before={y_before!r}, "
            f"after={y_after!r}"
        )

    def test_shift_wheel_zooms_y(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        primary = canvas._primary_xaxis_ax
        primary.set_xlim(0.0, 1.0)
        primary.set_ylim(-2000.0, 2000.0)
        canvas.select_overlay_channel("speed")
        selected = canvas._channel_lines["speed"][0]
        QCoreApplication.processEvents()

        x_before = primary.get_xlim()
        primary_y_before = primary.get_ylim()
        y_before = selected.get_ylim()

        canvas._handle_wheel_dispatch(delta=120, modifiers=Qt.ShiftModifier, x_pos=0.5, y_pos=0.0)
        QCoreApplication.processEvents()

        x_after = primary.get_xlim()
        y_after = selected.get_ylim()

        assert y_after != y_before, (
            f"Shift+wheel must change ylim; got {y_after!r} == {y_before!r}"
        )
        assert (y_after[1] - y_after[0]) < (y_before[1] - y_before[0]), (
            f"zoom-in must shrink Y span; before={y_before!r}, after={y_after!r}"
        )
        assert x_after == pytest.approx(x_before), (
            f"Shift+wheel must NOT change xlim; before={x_before!r}, "
            f"after={x_after!r}"
        )
        assert primary.get_ylim() == pytest.approx(primary_y_before)

    def test_plain_wheel_pans_y(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        primary = canvas._primary_xaxis_ax
        primary.set_xlim(0.0, 1.0)
        primary.set_ylim(-2000.0, 2000.0)
        canvas.select_overlay_channel("speed")
        selected = canvas._channel_lines["speed"][0]
        QCoreApplication.processEvents()

        x_before = primary.get_xlim()
        primary_y_before = primary.get_ylim()
        y_before = selected.get_ylim()
        y_span_before = y_before[1] - y_before[0]

        canvas._handle_wheel_dispatch(
            delta=120, modifiers=Qt.NoModifier, x_pos=0.5, y_pos=0.0,
            axis=1, view_box=selected.view_box,
        )
        QCoreApplication.processEvents()

        x_after = primary.get_xlim()
        y_after = selected.get_ylim()
        y_span_after = y_after[1] - y_after[0]

        assert y_after != y_before, (
            f"plain wheel must pan Y; got {y_after!r} == {y_before!r}"
        )
        # Pan preserves span; zoom does not.
        assert y_span_after == pytest.approx(y_span_before, rel=1e-6), (
            f"plain wheel must preserve Y span (pan, not zoom); "
            f"before span={y_span_before!r}, after span={y_span_after!r}"
        )
        # X MUST be untouched.
        assert x_after == pytest.approx(x_before), (
            f"plain wheel must NOT change xlim; before={x_before!r}, "
            f"after={x_after!r}"
        )
        assert primary.get_ylim() == pytest.approx(primary_y_before)

    def test_shift_wheel_targets_source_subplot_y_not_primary(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()
        primary = canvas.axes_list[0]
        target = canvas.axes_list[2]
        primary.set_ylim(-10.0, 10.0)
        target.set_ylim(-20.0, 20.0)
        QCoreApplication.processEvents()

        primary_before = primary.get_ylim()
        target_before = target.get_ylim()
        canvas._handle_wheel_dispatch(
            delta=120,
            modifiers=Qt.ShiftModifier,
            x_pos=0.5,
            y_pos=0.0,
            view_box=target.view_box,
        )
        QCoreApplication.processEvents()

        assert target.get_ylim() != pytest.approx(target_before), (
            "Shift+wheel over a non-primary subplot must zoom that subplot's Y range"
        )
        assert primary.get_ylim() == pytest.approx(primary_before), (
            "Shift+wheel over a non-primary subplot must not zoom primary Y"
        )

    def test_plain_wheel_targets_source_subplot_y_not_primary(self, qapp):
        from PyQt5.QtCore import QCoreApplication, Qt

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()
        primary = canvas.axes_list[0]
        target = canvas.axes_list[3]
        primary.set_ylim(-10.0, 10.0)
        target.set_ylim(-20.0, 20.0)
        QCoreApplication.processEvents()

        primary_before = primary.get_ylim()
        target_before = target.get_ylim()
        canvas._handle_wheel_dispatch(
            delta=120,
            modifiers=Qt.NoModifier,
            x_pos=0.5,
            y_pos=0.0,
            view_box=target.view_box, axis=1,
        )
        QCoreApplication.processEvents()

        assert target.get_ylim() != pytest.approx(target_before), (
            "plain wheel over a non-primary subplot must pan that subplot's Y range"
        )
        assert primary.get_ylim() == pytest.approx(primary_before), (
            "plain wheel over a non-primary subplot must not pan primary Y"
        )


class TestTimeDomainCanvasPGModeSwitchXlim:
    """Subplot ↔ overlay rebuild must capture xlim BEFORE teardown and
    restore it AFTER build. The pattern lives INSIDE the canvas (per
    brief: MainWindow should not be involved). Two-frame strict-equality
    assertion on the post-switch xlim."""

    def test_subplot_to_overlay_preserves_user_xlim(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        # User pans to a specific window.
        canvas._primary_xaxis_ax.set_xlim(0.30, 0.45)
        QCoreApplication.processEvents()
        xlim_before = canvas._primary_xaxis_ax.get_xlim()
        assert xlim_before[0] == pytest.approx(0.30, abs=1e-6)
        assert xlim_before[1] == pytest.approx(0.45, abs=1e-6)

        # Switch mode via the rebuild path.
        canvas.plot_channels_preserving_xlim(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()

        xlim_after = canvas._primary_xaxis_ax.get_xlim()
        # Strict equality (within rounding) — the user's window survived.
        assert xlim_after[0] == pytest.approx(xlim_before[0], abs=1e-6), (
            f"mode-switch dropped lo: before={xlim_before!r}, after={xlim_after!r}"
        )
        assert xlim_after[1] == pytest.approx(xlim_before[1], abs=1e-6), (
            f"mode-switch dropped hi: before={xlim_before!r}, after={xlim_after!r}"
        )

    def test_overlay_to_subplot_preserves_xlim_and_updates_bottom_axis_numbers(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="overlay")
        QCoreApplication.processEvents()

        canvas._x_master_handle.set_xlim(0.25, 0.50)
        QCoreApplication.processEvents()
        xlim_before = canvas._x_master_handle.get_xlim()

        canvas.plot_channels_preserving_xlim(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()

        assert canvas._primary_xaxis_ax.get_xlim() == pytest.approx(xlim_before)
        for handle in canvas.axes_list:
            assert handle.get_xlim() == pytest.approx(xlim_before)
        bottom_axis = canvas.axes_list[-1].plot_item.getAxis("bottom")
        assert tuple(bottom_axis.range) == pytest.approx(xlim_before)

    def test_plot_time_does_not_enable_span_selector(self, qapp):
        """T5 invariant reaffirmation: ``enable_span_selector(cb)`` is
        stored but NEVER auto-fired from ``plot_channels``. Per design
        §4.2 + main_window.py:993-996. Two-frame: call plot_channels
        once, then again with different content — the callback list
        stays empty."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        fired = []
        canvas.enable_span_selector(lambda lo, hi: fired.append((lo, hi)))

        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        assert fired == [], (
            f"plot_channels must NOT auto-fire the span callback; got {fired!r}"
        )

        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()
        assert fired == [], (
            f"second plot_channels must still not auto-fire; got {fired!r}"
        )


class TestTimeDomainCanvasPGVisualParityScreenshots:
    """Geometry-level visual parity gate (codex-visual-parity-rendered-
    screenshot). Renders 3 PNGs to /tmp and asserts each is non-null,
    width>100, height>100, and the cursor pill (when active) lies
    inside the view bbox.

    Pixel-byte parity is T7's job; T6's gate is geometry + container
    containment, per the brief.
    """

    def test_subplot_5ch_screenshot_geometry(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        pix = canvas.grab_pixmap()
        assert pix is not None, "grab_pixmap returned None"
        assert not pix.isNull(), "subplot screenshot pixmap is null"
        assert pix.width() > 100, f"width too small: {pix.width()}"
        assert pix.height() > 100, f"height too small: {pix.height()}"

        out = "/tmp/pg_parity_subplot_5ch.png"
        assert pix.save(out), f"failed to save {out!r}"

    def test_overlay_5ch_screenshot_geometry(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()

        pix = canvas.grab_pixmap()
        assert pix is not None
        assert not pix.isNull(), "overlay screenshot pixmap is null"
        assert pix.width() > 100, f"width too small: {pix.width()}"
        assert pix.height() > 100, f"height too small: {pix.height()}"

        out = "/tmp/pg_parity_overlay_5ch.png"
        assert pix.save(out), f"failed to save {out!r}"

    def test_dual_cursor_screenshot_geometry_and_pill_containment(self, qapp):
        from PyQt5.QtCore import QCoreApplication, QRect, Qt
        from PyQt5.QtTest import QTest

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        viewport = canvas._glw.viewport()
        point_a = _viewport_point_for_data(canvas, canvas.axes_list[0], 0.25)
        point_b = _viewport_point_for_data(canvas, canvas.axes_list[0], 0.75)
        QTest.mouseClick(viewport, Qt.LeftButton, Qt.NoModifier, point_a)
        QCoreApplication.processEvents()
        QTest.mouseClick(viewport, Qt.LeftButton, Qt.NoModifier, point_b)
        QCoreApplication.processEvents()
        assert canvas._cursor.a_items and canvas._cursor.b_items
        assert all(item.isVisible() for item in canvas._cursor.a_items + canvas._cursor.b_items)

        pix = canvas.grab_pixmap()
        assert pix is not None
        assert not pix.isNull(), "dual-cursor screenshot pixmap is null"
        assert pix.width() > 100, f"width too small: {pix.width()}"
        assert pix.height() > 100, f"height too small: {pix.height()}"

        # Cursor lines must lie inside the view bbox (geometry assertion).
        bbox = QRect(0, 0, pix.width(), pix.height())
        ax_pix = canvas._cursor_x_to_pixmap_x(canvas._cursor.ax, pix.width())
        bx_pix = canvas._cursor_x_to_pixmap_x(canvas._cursor.bx, pix.width())
        assert bbox.contains(int(ax_pix), pix.height() // 2), (
            f"cursor A at pixel x={ax_pix} not contained in bbox {bbox!r}"
        )
        assert bbox.contains(int(bx_pix), pix.height() // 2), (
            f"cursor B at pixel x={bx_pix} not contained in bbox {bbox!r}"
        )

        out = "/tmp/pg_parity_dual_cursor.png"
        assert pix.save(out), f"failed to save {out!r}"


class TestTimeDomainCanvasPGHiDpiGrab:
    """Spec §E: copy/save must render the scene at a HIGHER scale so the
    bitmap is DPI-independent and crisp (matplotlib-figure-DPI parity),
    while a CAP keeps export fast.

    Capping rule under test (single, documented in ``grab_pixmap``):
    effective scale = clamp(requested, 1.0, MAX_WIDTH / base_width),
    where MAX_WIDTH = ``_HIDPI_MAX_WIDTH`` (2560). The result width
    never exceeds the ceiling and never downscales below 1×.

    Gates are GEOMETRY only (pixmap dimensions), never pixel-byte
    comparison.
    """

    def test_default_grab_pixmap_is_1x_unchanged(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(640, 360)
        canvas.plot_channels(
            [("speed", True, np.linspace(0, 1, 100), np.zeros(100), "#1769e0", "rpm", "f")]
        )
        QCoreApplication.processEvents()
        base = canvas.grab_pixmap()
        scaled = canvas.grab_pixmap(scale=1.0)
        assert not base.isNull() and not scaled.isNull()
        # 1× path is unchanged: same width as the no-arg default.
        assert scaled.width() == base.width()
        assert scaled.height() == base.height()

    def test_grab_pixmap_2x_doubles_geometry(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(800, 400)
        canvas.plot_channels(
            [("speed", True, np.linspace(0, 1, 500), np.sin(np.linspace(0, 30, 500)),
              "#1769e0", "rpm", "f")]
        )
        QCoreApplication.processEvents()
        base = canvas.grab_pixmap(scale=1.0)
        assert not base.isNull()
        hi = canvas.grab_pixmap(scale=2.0)
        assert not hi.isNull(), "hi-DPI grab returned a null pixmap"
        # Geometry assertion: magnified by ~2× in each dimension.
        # Allow ±2px slack for integer rounding of the scaled QImage.
        assert abs(hi.width() - 2 * base.width()) <= 2, (
            f"hi.width()={hi.width()} not ~2x base.width()={base.width()}"
        )
        assert abs(hi.height() - 2 * base.height()) <= 2, (
            f"hi.height()={hi.height()} not ~2x base.height()={base.height()}"
        )

    def test_export_aa_affordable_true_when_density_small(self, qapp, monkeypatch):
        canvas = _pg_canvas(qapp)
        canvas._overlay_mode = True

        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_FakeCurveData(10)]
        )

        assert canvas._quality._export_aa_affordable() is True

    def test_export_aa_affordable_false_when_overlay_over_budget(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        canvas._overlay_mode = True
        over = int(canvas._AA_OVERLAY_SEGMENT_OFF) + 100
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_FakeCurveData(over)]
        )

        assert canvas._quality._export_aa_affordable() is False

    def test_export_aa_affordable_does_not_mutate_idle_hysteresis(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        canvas._quality.density_allowed = "SENTINEL_A"
        canvas._quality.density_seeded = "SENTINEL_S"
        monkeypatch.setattr(canvas._quality, "_collect_curve_items", lambda: [])

        canvas._quality._export_aa_affordable()

        assert canvas._quality.density_allowed == "SENTINEL_A"
        assert canvas._quality.density_seeded == "SENTINEL_S"

    def test_grab_flushes_latest_pending_settle_once_before_export(
        self, qapp, monkeypatch,
    ):
        """An immediate copy/save must not capture stale pre-zoom PDI data."""
        from PyQt5.QtCore import QCoreApplication
        from unittest.mock import patch

        canvas = _pg_canvas(qapp)
        canvas.resize(800, 400)
        t = np.linspace(0.0, 20.0, 20_000, dtype=np.float64)
        canvas.plot_channels([
            ("speed", True, t, np.sin(t), "#1769e0", "rpm", "f"),
        ])
        QCoreApplication.processEvents()
        pdi = canvas._channel_lines["speed"][1].plot_data_item
        canvas._INTERACTION_SETTLE_MS = 10_000

        with patch.object(pdi, "setData", wraps=pdi.setData) as setdata:
            canvas._primary_xaxis_ax.view_box.setXRange(8.0, 10.0, padding=0)
            assert canvas._refresh_pending is True
            assert canvas._refresh_timer.isActive() is True

            pix = canvas.grab_pixmap(scale=1.0)

            assert not pix.isNull()
            assert setdata.call_count == 1
            assert canvas._refresh_pending is False
            assert canvas._refresh_timer.isActive() is False
            displayed_x, _displayed_y = pdi.getData()
            assert float(np.min(displayed_x)) <= 8.0
            assert float(np.max(displayed_x)) >= 10.0

            canvas.grab_pixmap(scale=1.0)
            assert setdata.call_count == 1, (
                "an idle second export must not repeat settled setData"
            )

    def test_grab_pixmap_skips_forced_aa_when_not_affordable(self, qapp, monkeypatch):
        from PyQt5.QtCore import QCoreApplication
        from contextlib import contextmanager

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        monkeypatch.setattr(canvas._quality, "_export_aa_affordable", lambda: False)

        entered = []
        orig = canvas._quality._curves_antialiased

        @contextmanager
        def _spy():
            entered.append(1)
            with orig():
                yield

        monkeypatch.setattr(canvas._quality, "_curves_antialiased", _spy)
        pix = canvas.grab_pixmap(scale=2.0)

        assert not pix.isNull()
        assert entered == []

    def test_hidpi_scaled_grab_uses_single_widget_grab(self, qapp):
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        class SpyWidget(QWidget):
            def __init__(self):
                super().__init__()
                self.grab_calls = 0
                self.render_calls = 0

            def grab(self, *args, **kwargs):  # noqa: N802 - Qt API
                self.grab_calls += 1
                return super().grab(*args, **kwargs)

            def render(self, *args, **kwargs):  # noqa: N802 - Qt API
                self.render_calls += 1
                return super().render(*args, **kwargs)

        widget = SpyWidget()
        widget.resize(120, 80)
        widget.show()
        qapp.processEvents()

        pix = TimeDomainCanvasPG._grab_widget_scaled(widget, 2.0)

        assert not pix.isNull()
        assert widget.grab_calls == 1
        assert widget.render_calls == 0
        assert pix.width() == 240
        assert pix.height() == 160

    def test_grab_pixmap_caps_width_for_large_canvas(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import _HIDPI_MAX_WIDTH

        canvas = _pg_canvas(qapp)
        # A large canvas: 2× would blow past the 2560px ceiling.
        canvas.resize(1800, 1000)
        canvas.plot_channels(
            [("speed", True, np.linspace(0, 1, 500), np.zeros(500), "#1769e0", "rpm", "f")]
        )
        QCoreApplication.processEvents()
        base = canvas.grab_pixmap(scale=1.0)
        assert not base.isNull()
        hi = canvas.grab_pixmap(scale=2.0)
        assert not hi.isNull()
        # Cap enforced: even with a 2× request the width does not exceed
        # the ceiling (small slack for rounding).
        assert hi.width() <= _HIDPI_MAX_WIDTH + 2, (
            f"hi.width()={hi.width()} exceeds cap {_HIDPI_MAX_WIDTH}"
        )
        # But the cap must still magnify beyond 1× when there is headroom.
        assert hi.width() > base.width(), (
            "capped scale should still magnify a 1800px canvas toward 2560px"
        )

    def test_capped_hidpi_scale_helper_rules(self):
        from mf4_analyzer.ui.pg_canvases import (
            _capped_hidpi_scale, _HIDPI_MAX_WIDTH,
        )
        # Small canvas, 2× requested → exactly 2× (under cap).
        assert _capped_hidpi_scale(640, 2.0) == pytest.approx(2.0)
        # Never downscale below 1× even if requested < 1.
        assert _capped_hidpi_scale(640, 0.5) == pytest.approx(1.0)
        # Large canvas → capped so width ~ ceiling, never above.
        s = _capped_hidpi_scale(1800, 2.0)
        assert 1800 * s <= _HIDPI_MAX_WIDTH + 1e-6
        assert s == pytest.approx(_HIDPI_MAX_WIDTH / 1800)
        # Degenerate base width is treated as 1× (no division blowup).
        assert _capped_hidpi_scale(0, 2.0) == pytest.approx(1.0)

    def test_hidpi_grab_preserves_offscreen_fallback(self, qapp, monkeypatch):
        """Lesson 2026-04-25-tightbbox-survives-offscreen-qt: the 1×1
        degenerate fallback + isNull guard must survive the hi-DPI path.
        Force both grab attempts to fail and assert the 1×1 fallback is
        returned (NOT a full-canvas guess), even with scale>1."""
        from PyQt5.QtCore import QCoreApplication
        from PyQt5.QtGui import QPixmap

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(
            [("speed", True, np.linspace(0, 1, 50), np.zeros(50), "#1769e0", "rpm", "f")]
        )
        QCoreApplication.processEvents()

        null_pix = QPixmap()  # null pixmap
        monkeypatch.setattr(canvas, "grab", lambda *a, **k: null_pix)
        monkeypatch.setattr(canvas._glw, "grab", lambda *a, **k: null_pix)

        pix = canvas.grab_pixmap(scale=2.0)
        assert pix is not None
        assert not pix.isNull(), "fallback pixmap must not be null"
        # The 1×1 degenerate fallback — NOT a full-canvas-sized guess.
        assert pix.width() == 1 and pix.height() == 1, (
            f"expected 1x1 fallback, got {pix.width()}x{pix.height()}"
        )


class TestTimeDomainCanvasPGSetDataHotPathContract:
    """Interaction transforms existing geometry; only the latest range settles."""

    @staticmethod
    def _canvas_and_pdi(qapp):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 50_000, dtype=np.float64)
        sig = (np.sin(2 * np.pi * 1.3 * t)
               + 0.5 * np.cos(2 * np.pi * 6.1 * t)).astype(np.float64)
        canvas.plot_channels([("a", True, t, sig, "#1769e0", "u", "fid-1")])
        qapp.processEvents()
        return canvas, canvas._channel_lines["a"][1].plot_data_item

    def test_coarse_refresh_remaining_delay_rounds_up(self, qapp, monkeypatch):
        canvas, _pdi = self._canvas_and_pdi(qapp)
        canvas._last_coarse_refresh_at = 10.0
        monkeypatch.setattr("mf4_analyzer.ui.pg_canvas.canvas.monotonic", lambda: 10.0991)
        assert canvas._remaining_coarse_refresh_ms() == 1

    def test_early_coarse_timeout_reschedules_without_setdata(
        self, qapp, monkeypatch,
    ):
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        canvas._begin_view_interaction()
        canvas._display_x_coverage = (0.0, 4.0)
        canvas._pending_coarse_xlim = (6.0, 8.0)
        canvas._latest_target_xlim = (6.0, 8.0)
        canvas._last_coarse_refresh_at = 1.0
        clock = {"now": 1.050}
        monkeypatch.setattr(
            "mf4_analyzer.ui.pg_canvas.canvas.monotonic",
            lambda: clock["now"],
        )
        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            assert canvas._run_coarse_refresh(canvas._interaction_generation) is False
            assert spy.call_count == 0
            assert canvas._pending_coarse_xlim == pytest.approx((6.0, 8.0))
            assert canvas._coarse_timer.isActive()
            assert canvas._coarse_timer.remainingTime() > 0

            clock["now"] = 1.100
            # A real single-shot timeout is inactive before its slot runs.
            canvas._coarse_timer.stop()
            assert canvas._run_coarse_refresh(canvas._interaction_generation) is True
            assert spy.call_count == 1

        assert canvas._pending_coarse_xlim is None
        assert canvas._coverage_contains(canvas._display_x_coverage, (6.0, 8.0))
        assert canvas._coarse_timer.isActive() is False

    def test_drag_range_burst_reuses_geometry_then_settles_latest_once(
        self, qtbot, qapp,
    ):
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        vb = canvas._primary_xaxis_ax.view_box
        windows = [(0.5 + i * 0.2, 3.5 + i * 0.2) for i in range(5)]

        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            canvas._begin_view_interaction()
            for lo, hi in windows:
                vb.setXRange(lo, hi, padding=0)
                qtbot.wait(50)  # exceeds the legacy 40 ms periodic refresh
                assert spy.call_count == 0
            canvas._end_view_interaction()
            qtbot.wait(canvas._INTERACTION_SETTLE_MS + 40)

        assert spy.call_count == 1
        assert canvas._primary_xaxis_ax.get_xlim() == pytest.approx(windows[-1])
        assert canvas._last_range_key["a"][1:3] != (0, 0)

    def test_settled_refresh_binds_twenty_five_percent_x_buffer(self, qapp):
        canvas, pdi = self._canvas_and_pdi(qapp)
        canvas.set_xlim(3.0, 5.0)

        displayed_x, _displayed_y = pdi.getData()
        assert float(np.min(displayed_x)) < 2.55
        assert float(np.max(displayed_x)) > 5.45
        assert canvas._display_x_coverage == pytest.approx(
            (2.5, 5.5), abs=2e-4
        )

    def test_drag_leaving_buffer_gets_rate_limited_coarse_coverage(
        self, qtbot, qapp,
    ):
        from time import monotonic
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        canvas.set_xlim(2.0, 4.0)  # settled coverage should be [1.5, 4.5]
        set_data_timestamps = []
        original_set_data = pdi.setData

        def record_set_data(*args, **kwargs):
            set_data_timestamps.append(monotonic())
            return original_set_data(*args, **kwargs)

        with patch.object(pdi, "setData", side_effect=record_set_data) as spy:
            canvas._begin_view_interaction()
            canvas._primary_xaxis_ax.view_box.setXRange(6.0, 8.0, padding=0)
            qtbot.wait(canvas._COARSE_REFRESH_MS + 40)

            displayed_x, _displayed_y = pdi.getData()
            assert float(np.min(displayed_x)) <= 6.0
            assert float(np.max(displayed_x)) >= 8.0
            assert spy.call_count == 1

            # Keep crossing the moving coverage boundary for ~0.4 s. Coarse
            # geometry may update, but never faster than the 10 Hz contract.
            for i in range(20):
                lo = 0.2 if i % 2 == 0 else 8.0
                canvas._primary_xaxis_ax.view_box.setXRange(lo, lo + 1.0, padding=0)
                qtbot.wait(20)
            coarse_calls = spy.call_count
            coarse_timestamps = list(set_data_timestamps)
            # Enforce the actual rate contract directly. The final settled
            # release frame is recorded only after this coarse-only snapshot.
            for previous, current in zip(
                coarse_timestamps, coarse_timestamps[1:]
            ):
                assert current - previous >= (
                    canvas._COARSE_REFRESH_MS - 2
                ) / 1000.0

            canvas._end_view_interaction()
            qtbot.wait(canvas._INTERACTION_SETTLE_MS + 40)

        assert spy.call_count == coarse_calls + 1

    def test_wheel_xzoom_uses_same_quiet_settle_path(self, qtbot, qapp):
        from PyQt5.QtCore import Qt
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        vb = canvas._primary_xaxis_ax.view_box
        visible_emits = []
        canvas.visible_range_changed.connect(lambda: visible_emits.append(1))
        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            for _ in range(4):
                assert canvas._handle_wheel_dispatch(
                    delta=120.0,
                    modifiers=Qt.ControlModifier,
                    x_pos=5.0,
                    y_pos=0.0,
                    view_box=vb,
                    scene_pos=None,
                    axis=None,
                )
                qtbot.wait(50)
                assert spy.call_count == 0
                assert visible_emits == []
            qtbot.wait(canvas._INTERACTION_SETTLE_MS + 40)
        assert spy.call_count == 1
        assert visible_emits == [1]

    def test_real_viewport_ctrl_wheel_event_zooms_x_then_settles_once(
        self, qtbot, qapp,
    ):
        from PyQt5.QtCore import QPoint, QPointF, Qt
        from PyQt5.QtGui import QWheelEvent
        from PyQt5.QtWidgets import QApplication
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        vb = canvas._primary_xaxis_ax.view_box
        before_x = tuple(vb.viewRange()[0])
        scene_pos = vb.mapViewToScene(QPointF(5.0, 0.0))
        pos = QPointF(canvas._glw.mapFromScene(scene_pos))
        global_pos = QPointF(canvas._glw.viewport().mapToGlobal(pos.toPoint()))

        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            for _ in range(4):
                event = QWheelEvent(
                    pos, global_pos, QPoint(), QPoint(0, 120), Qt.NoButton,
                    Qt.ControlModifier, Qt.ScrollUpdate, False,
                )
                assert QApplication.sendEvent(canvas._glw.viewport(), event)
                qapp.processEvents()
                qtbot.wait(50)
                assert spy.call_count == 0
            after_x = tuple(vb.viewRange()[0])
            assert (after_x[1] - after_x[0]) < (before_x[1] - before_x[0])
            qtbot.wait(canvas._INTERACTION_SETTLE_MS + 40)

        assert spy.call_count == 1

    @pytest.mark.parametrize(
        ("pixel_delta", "expect_zoom_in"),
        [(15, True), (-15, False)],
        ids=["zoom-in", "zoom-out"],
    )
    def test_real_viewport_shift_pixel_wheel_zooms_overlay_y(
        self, qtbot, qapp, pixel_delta, expect_zoom_in,
    ):
        """Precision-touchpad pixel deltas retain both Y-zoom directions."""
        from PyQt5.QtCore import QPoint, QPointF, Qt
        from PyQt5.QtGui import QWheelEvent
        from PyQt5.QtWidgets import QApplication

        canvas, _pdi = self._canvas_and_pdi(qapp)
        vb = canvas._primary_xaxis_ax.view_box
        before_y = tuple(vb.viewRange()[1])
        scene_pos = vb.mapViewToScene(QPointF(5.0, 0.0))
        pos = QPointF(canvas._glw.mapFromScene(scene_pos))
        global_pos = QPointF(canvas._glw.viewport().mapToGlobal(pos.toPoint()))
        event = QWheelEvent(
            pos,
            global_pos,
            QPoint(0, pixel_delta),
            QPoint(),
            Qt.NoButton,
            Qt.ShiftModifier,
            Qt.ScrollUpdate,
            False,
        )

        assert QApplication.sendEvent(canvas._glw.viewport(), event)
        qapp.processEvents()

        after_y = tuple(vb.viewRange()[1])
        before_span = before_y[1] - before_y[0]
        after_span = after_y[1] - after_y[0]
        if expect_zoom_in:
            assert after_span < before_span
        else:
            assert after_span > before_span

    def test_real_horizontal_pixel_wheel_does_not_change_y(self, qapp):
        from PyQt5.QtCore import QPoint, QPointF, Qt
        from PyQt5.QtGui import QWheelEvent
        from PyQt5.QtWidgets import QApplication

        canvas, _pdi = self._canvas_and_pdi(qapp)
        vb = canvas._primary_xaxis_ax.view_box
        before = [handle.get_ylim() for handle in canvas.axes_list]
        scene_pos = vb.mapViewToScene(QPointF(5.0, 0.0))
        pos = QPointF(canvas._glw.mapFromScene(scene_pos))
        global_pos = QPointF(canvas._glw.viewport().mapToGlobal(pos.toPoint()))
        event = QWheelEvent(
            pos,
            global_pos,
            QPoint(12, 0),
            QPoint(),
            Qt.NoButton,
            Qt.ShiftModifier,
            Qt.ScrollUpdate,
            False,
        )

        assert QApplication.sendEvent(canvas._glw.viewport(), event)
        qapp.processEvents()

        after = [handle.get_ylim() for handle in canvas.axes_list]
        for new_range, old_range in zip(after, before, strict=True):
            assert new_range == pytest.approx(old_range, rel=1e-12, abs=1e-12)

    @pytest.mark.parametrize("modifiers", [Qt.NoModifier, Qt.ShiftModifier])
    def test_y_only_wheel_keeps_immediate_visible_feedback(
        self, qapp, modifiers,
    ):
        canvas, _pdi = self._canvas_and_pdi(qapp)
        vb = canvas.axes_list[0].view_box
        visible_emits = []
        canvas.visible_range_changed.connect(lambda: visible_emits.append(1))

        assert canvas._handle_wheel_dispatch(
            delta=120.0,
            modifiers=modifiers,
            x_pos=5.0,
            y_pos=0.0,
            view_box=vb,
            scene_pos=None,
            axis=1,
        )
        assert visible_emits == [1]
        assert canvas._refresh_pending is False

    def test_box_zoom_waits_for_release_then_settles_once(
        self, qtbot, qapp, monkeypatch,
    ):
        import pyqtgraph as pg
        from PyQt5.QtCore import Qt
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        vb = canvas._primary_xaxis_ax.view_box
        vb.setMouseMode(pg.ViewBox.RectMode)
        monkeypatch.setattr(pg.ViewBox, "mouseDragEvent", lambda *_a, **_k: None)

        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            vb.mouseDragEvent(
                _FakeDragEvent(Qt.LeftButton, start=True), axis=None
            )
            vb.setXRange(2.0, 4.0, padding=0)
            qtbot.wait(canvas._INTERACTION_SETTLE_MS + 30)
            assert spy.call_count == 0, "held rubber band must stay transform-only"
            vb.mouseDragEvent(
                _FakeDragEvent(Qt.LeftButton, finish=True), axis=None
            )
            qtbot.wait(canvas._INTERACTION_SETTLE_MS + 40)
        assert spy.call_count == 1

    def test_programmatic_set_xlim_refreshes_deterministically(self, qapp):
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            canvas.set_xlim(2.0, 5.0)
            assert spy.call_count == 1
            assert canvas._refresh_timer.isActive() is False
            assert canvas._refresh_pending is False

    def test_home_and_restore_paths_each_force_one_settled_refresh(self, qapp):
        from unittest.mock import patch

        canvas, pdi = self._canvas_and_pdi(qapp)
        canvas.set_xlim(2.0, 5.0)
        with patch.object(pdi, "setData", wraps=pdi.setData) as spy:
            canvas.reset_view_to_data_extents()
            assert spy.call_count == 1
            canvas.restore_visible_xlim((1.0, 3.0))
            assert spy.call_count == 2
            assert canvas._refresh_timer.isActive() is False

    def test_stale_settle_generation_cannot_mutate_new_plot(self, qapp):
        from unittest.mock import patch

        canvas, _pdi = self._canvas_and_pdi(qapp)
        stale_generation = canvas._interaction_generation
        canvas.clear()
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        canvas.plot_channels([
            ("new", True, t, np.sin(t), "#ef4444", "u", "fid-2")
        ])
        new_pdi = canvas._channel_lines["new"][1].plot_data_item
        with patch.object(new_pdi, "setData", wraps=new_pdi.setData) as spy:
            canvas._settle_visible_data(stale_generation)
        assert spy.call_count == 0

    def test_generation_timers_use_properties_and_bound_slots_not_lambdas(
        self, qapp,
    ):
        """Qt owns timer properties safely across combined-suite teardown."""
        import inspect

        canvas, _pdi = self._canvas_and_pdi(qapp)
        refresh_source = inspect.getsource(canvas._new_refresh_timer)
        coarse_source = inspect.getsource(canvas._new_coarse_timer)

        assert "lambda" not in refresh_source
        assert "lambda" not in coarse_source
        assert canvas._refresh_timer.property(
            canvas._TIMER_GENERATION_PROPERTY
        ) == canvas._interaction_generation
        assert canvas._coarse_timer.property(
            canvas._TIMER_GENERATION_PROPERTY
        ) == canvas._interaction_generation

    def test_split_canvases_keep_timer_and_generation_independent(
        self, qtbot, qapp,
    ):
        from unittest.mock import patch

        left, left_pdi = self._canvas_and_pdi(qapp)
        right, right_pdi = self._canvas_and_pdi(qapp)
        assert left._refresh_timer is not right._refresh_timer
        right_generation = right._interaction_generation

        with (
            patch.object(left_pdi, "setData", wraps=left_pdi.setData) as left_spy,
            patch.object(right_pdi, "setData", wraps=right_pdi.setData) as right_spy,
        ):
            left._begin_view_interaction()
            left._primary_xaxis_ax.view_box.setXRange(2.0, 4.0, padding=0)
            left._end_view_interaction()
            qtbot.wait(left._INTERACTION_SETTLE_MS + 40)
        assert left_spy.call_count == 1
        assert right_spy.call_count == 0

        left.clear()
        assert right._interaction_generation == right_generation
        assert right._refresh_timer.isActive() is False


class TestTimeDomainCanvasPGSelectionDelta:
    @staticmethod
    def _row(name, t, values, data_id="fid-1"):
        return (name, True, t, values, "#1769e0", "u", data_id)

    @pytest.mark.parametrize("row_count", [1, 2])
    def test_subplot_zero_active_requires_structural_reset_without_mutation(
        self, qapp, row_count,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        rows = [
            self._row("a", t, np.sin(t)),
            self._row("b", t, np.cos(t)),
        ][:row_count]
        context = ("time", False, None, (False,))
        canvas.plot_channels(rows, mode="subplot", render_context_key=context)
        qapp.processEvents()

        active_before = set(canvas._selection_active_keys)
        plot_items = [handle.plot_item for handle in canvas.axes_list]
        constraints_before = [
            (float(item.minimumHeight()), float(item.maximumHeight()))
            for item in plot_items
        ]
        geometry_before = _active_subplot_scene_sizes(canvas)

        result = canvas.try_apply_selection_delta(
            [], mode="subplot", render_context_key=context
        )

        assert result == {
            "applied": False,
            "reason": "subplot-empty-selection-reset",
        }
        assert canvas._selection_active_keys == active_before
        assert canvas.axes_list
        assert all(item.isVisible() for item in plot_items)
        assert [
            (float(item.minimumHeight()), float(item.maximumHeight()))
            for item in plot_items
        ] == constraints_before
        geometry_after = _active_subplot_scene_sizes(canvas)
        for after, before in zip(geometry_after, geometry_before, strict=True):
            assert after == pytest.approx(before)

    def test_single_crc_uncheck_recheck_preserves_render_identity_and_state(
        self, qapp,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 5727, dtype=np.float64)
        values = (np.arange(t.size) % 256).astype(np.float64)
        row = self._row("EPS_CRC1", t, values)
        context = ("time", False, None, (False,))
        canvas.plot_channels(
            [row], mode="overlay", render_context_key=context
        )
        canvas.set_xlim(2.0, 5.0)
        canvas._cursor.ax = 3.0
        canvas._cursor.bx = 4.0
        pdi = canvas._channel_lines["EPS_CRC1"][1].plot_data_item
        view_box = canvas.axes_list[0].view_box
        range_key = canvas._last_range_key["EPS_CRC1"]
        xlim = canvas.get_visible_xlim()

        removed = canvas.try_apply_selection_delta(
            [], mode="overlay", render_context_key=context
        )
        assert removed == {"applied": True, "reason": "visibility-only"}
        assert pdi.isVisible() is False
        assert canvas._channel_lines["EPS_CRC1"][1].plot_data_item is pdi
        assert canvas.axes_list[0].view_box is view_box
        assert canvas.get_visible_xlim() == pytest.approx(xlim)
        assert canvas._last_range_key["EPS_CRC1"] == range_key
        assert (canvas._cursor.ax, canvas._cursor.bx) == (3.0, 4.0)

        restored = canvas.try_apply_selection_delta(
            [row], mode="overlay", render_context_key=context
        )
        assert restored == {"applied": True, "reason": "visibility-only"}
        assert pdi.isVisible() is True
        assert canvas._channel_lines["EPS_CRC1"][1].plot_data_item is pdi
        assert canvas.axes_list[0].view_box is view_box
        assert canvas.get_visible_xlim() == pytest.approx(xlim)
        assert (canvas._cursor.ax, canvas._cursor.bx) == (3.0, 4.0)

    def test_overlay_membership_change_reports_topology_fallback_without_mutation(
        self, qapp,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        b = self._row("b", t, np.cos(t))
        context = ("time", False, None, (False,))
        canvas.plot_channels(
            [a, b], mode="overlay", render_context_key=context
        )
        a_pair = canvas._channel_lines["a"]
        b_pair = canvas._channel_lines["b"]
        x_master = canvas._x_master_handle.view_box

        result = canvas.try_apply_selection_delta(
            [a], mode="overlay", render_context_key=context
        )
        assert result == {
            "applied": False,
            "reason": "overlay-topology-change",
        }
        assert canvas._channel_lines["a"] == a_pair
        assert canvas._channel_lines["b"] == b_pair
        assert canvas._x_master_handle.view_box is x_master
        assert a_pair[1].plot_data_item.isVisible() is True
        assert b_pair[1].plot_data_item.isVisible() is True

    def test_subplot_remove_restore_reuses_plot_items_and_viewboxes(
        self, qapp,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        t_long = np.linspace(0.0, 20.0, 4000, dtype=np.float64)
        b = self._row("b", t_long, np.cos(t_long))
        context = ("time", False, None, (False,))
        canvas.plot_channels(
            [a, b], mode="subplot", render_context_key=context
        )
        qapp.processEvents()

        def assert_geometry_is_material():
            viewport = canvas._glw.viewport().rect()
            sizes = _active_subplot_scene_sizes(canvas)
            assert sizes
            assert all(
                width >= max(1.0, viewport.width() * 0.25)
                for width, _height in sizes
            )
            assert all(
                height >= max(1.0, viewport.height() * 0.10 / len(sizes))
                for _width, height in sizes
            )

        assert_geometry_is_material()
        a_pdi = canvas._channel_lines["a"][1].plot_data_item
        b_pdi = canvas._channel_lines["b"][1].plot_data_item
        a_vb = canvas._channel_lines["a"][0].view_box
        b_vb = canvas._channel_lines["b"][0].view_box
        b_pi = canvas._channel_lines["b"][0].plot_item
        canvas.set_xlim(2.0, 5.0)
        canvas._cursor.ax = 3.0
        assert canvas._data_x_union() == pytest.approx((0.0, 20.0))

        result = canvas.try_apply_selection_delta(
            [a], mode="subplot", render_context_key=context
        )

        assert result == {
            "applied": True,
            "reason": "subplot-object-reuse",
        }
        assert canvas._channel_lines["a"][1].plot_data_item is a_pdi
        assert canvas._channel_lines["b"][1].plot_data_item is b_pdi
        assert canvas._channel_lines["a"][0].view_box is a_vb
        assert canvas._channel_lines["b"][0].view_box is b_vb
        assert a_pdi.isVisible() is True
        assert b_pdi.isVisible() is False
        assert b_pi.isVisible() is False
        assert b_pi.maximumHeight() == 0.0
        assert canvas.axes_list == [canvas._channel_lines["a"][0]]
        assert canvas.get_visible_xlim() == pytest.approx((2.0, 5.0))
        assert canvas._cursor.ax == 3.0
        assert canvas._data_x_union() == pytest.approx((0.0, 10.0))
        assert_geometry_is_material()
        qapp.processEvents()
        assert_geometry_is_material()

        restored = canvas.try_apply_selection_delta(
            [a, b], mode="subplot", render_context_key=context
        )
        assert restored == {
            "applied": True,
            "reason": "subplot-object-reuse",
        }
        assert b_pi.isVisible() is True
        assert b_pi.maximumHeight() > 0.0
        assert canvas._channel_lines["b"][1].plot_data_item is b_pdi
        assert canvas._channel_lines["b"][0].view_box is b_vb
        assert len(canvas.axes_list) == 2
        assert_geometry_is_material()
        qapp.processEvents()
        assert_geometry_is_material()

    def test_subplot_append_adds_one_row_without_rebuilding_existing_rows(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        b = self._row("b", t, np.cos(t))
        context = ("time", False, None, (False,))
        canvas.plot_channels([a], mode="subplot", render_context_key=context)
        qapp.processEvents()
        a_pdi = canvas._channel_lines["a"][1].plot_data_item
        a_vb = canvas._channel_lines["a"][0].view_box
        created = []
        original = canvas._add_plot_item
        monkeypatch.setattr(
            canvas,
            "_add_plot_item",
            lambda **kwargs: created.append(kwargs) or original(**kwargs),
        )

        result = canvas.try_apply_selection_delta(
            [a, b], mode="subplot", render_context_key=context
        )

        assert result == {
            "applied": True,
            "reason": "subplot-object-reuse",
        }
        assert len(created) == 1
        assert canvas._channel_lines["a"][1].plot_data_item is a_pdi
        assert canvas._channel_lines["a"][0].view_box is a_vb
        assert canvas._channel_lines["b"][1].plot_data_item is not None
        assert len(canvas.axes_list) == 2

    def test_subplot_equal_count_delta_reconciles_dual_cursor_owners(
        self, qapp,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        b = self._row("b", t, np.cos(t))
        c = self._row("c", t, np.tan(t))
        context = ("time", False, None, (False,))
        canvas.plot_channels([a, b], mode="subplot", render_context_key=context)
        canvas.set_cursor_visible(True)
        canvas.set_dual_cursor_mode(True)
        canvas._cursor.ax = 3.0
        canvas._cursor.bx = 4.0
        canvas._restore_dual_cursor_items()
        old_cursor_items = (
            list(canvas._cursor._cursor_a_items)
            + list(canvas._cursor._cursor_b_items)
        )

        result = canvas.try_apply_selection_delta(
            [b, c], mode="subplot", render_context_key=context
        )

        assert result == {
            "applied": True,
            "reason": "subplot-object-reuse",
        }
        expected_view_boxes = [handle.view_box for handle in canvas.axes_list]
        assert expected_view_boxes == [
            canvas._channel_lines["b"][0].view_box,
            canvas._channel_lines["c"][0].view_box,
        ]
        for items, expected_x in (
            (canvas._cursor._cursor_a_items, 3.0),
            (canvas._cursor._cursor_b_items, 4.0),
        ):
            assert len(items) == len(expected_view_boxes)
            assert [item.getViewBox() for item in items] == expected_view_boxes
            assert all(item.isVisible() for item in items)
            assert [item.value() for item in items] == pytest.approx(
                [expected_x] * len(expected_view_boxes)
            )
        assert all(item.scene() is None for item in old_cursor_items)
        assert all(item.getViewBox() is None for item in old_cursor_items)

    def test_subplot_invalid_realized_geometry_clears_and_requests_rebuild(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        b = self._row("b", t, np.cos(t))
        context = ("time", False, None, (False,))
        canvas.plot_channels([a, b], mode="subplot", render_context_key=context)
        rebuilt = []
        canvas.chart_rebuilt.connect(lambda: rebuilt.append(True))
        monkeypatch.setattr(
            canvas, "_subplot_realized_geometry_is_usable", lambda: False
        )

        result = canvas.try_apply_selection_delta(
            [a], mode="subplot", render_context_key=context
        )

        assert result == {
            "applied": False,
            "reason": "subplot-realized-geometry-invalid",
        }
        assert canvas._last_selection_delta == result
        assert canvas.axes_list == []
        assert canvas._selection_bound_keys == set()
        assert canvas._selection_active_keys == set()
        assert canvas._subplot_retained_order == []
        assert canvas._subplot_retained_handles == {}
        assert canvas._primary_xaxis_ax is None
        assert rebuilt == []

    def test_subplot_geometry_getter_error_fails_closed_and_clears(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        b = self._row("b", t, np.cos(t))
        context = ("time", False, None, (False,))
        canvas.plot_channels([a, b], mode="subplot", render_context_key=context)
        qapp.processEvents()
        assert canvas._subplot_geometry_is_observable() is True
        rebuilt = []
        canvas.chart_rebuilt.connect(lambda: rebuilt.append(True))

        def _raise_stale_qt_geometry(_self):
            raise RuntimeError("wrapped C/C++ object has been deleted")

        active_view_box = canvas.axes_list[0].view_box
        monkeypatch.setattr(
            type(active_view_box), "sceneBoundingRect", _raise_stale_qt_geometry,
        )

        result = canvas.try_apply_selection_delta(
            [a], mode="subplot", render_context_key=context
        )

        assert result == {
            "applied": False,
            "reason": "subplot-realized-geometry-invalid",
        }
        assert canvas._last_selection_delta == result
        assert canvas.axes_list == []
        assert canvas._selection_bound_keys == set()
        assert canvas._selection_active_keys == set()
        assert canvas._subplot_retained_order == []
        assert canvas._subplot_retained_handles == {}
        assert canvas._primary_xaxis_ax is None
        assert rebuilt == []

    def test_subplot_hidden_canvas_keeps_warm_path_without_geometry_check(
        self, qapp, monkeypatch,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        b = self._row("b", t, np.cos(t))
        context = ("time", False, None, (False,))
        canvas.plot_channels([a, b], mode="subplot", render_context_key=context)
        qapp.processEvents()
        a_vb = canvas._channel_lines["a"][0].view_box
        canvas.hide()
        qapp.processEvents()
        assert canvas._subplot_geometry_is_observable() is False
        monkeypatch.setattr(
            canvas, "_subplot_realized_geometry_is_usable", lambda: False
        )

        result = canvas.try_apply_selection_delta(
            [a], mode="subplot", render_context_key=context
        )

        assert result == {"applied": True, "reason": "subplot-object-reuse"}
        assert canvas._channel_lines["a"][0].view_box is a_vb
        assert canvas._selection_active_keys == {_view_state_key("fid-1", "a")}

    @pytest.mark.parametrize(
        "rows,mode,context,reason",
        [
            ("new-channel", "overlay", ("time", False), "new-channel"),
            ("same", "subplot", ("time", False), "plot-mode-changed"),
            ("same", "overlay", ("time", True), "render-context-changed"),
        ],
    )
    def test_incompatible_selection_delta_reports_explicit_fallback_reason(
        self, qapp, rows, mode, context, reason,
    ):
        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 1.0, 100, dtype=np.float64)
        a = self._row("a", t, np.sin(t))
        initial_context = ("time", False)
        canvas.plot_channels(
            [a], mode="overlay", render_context_key=initial_context
        )
        candidate = [a]
        if rows == "new-channel":
            candidate.append(self._row("b", t, np.cos(t)))

        result = canvas.try_apply_selection_delta(
            candidate, mode=mode, render_context_key=context
        )
        assert result == {"applied": False, "reason": reason}

    @staticmethod
    def _close_canvas(canvas, qapp):
        canvas.close()
        qapp.processEvents()

    @staticmethod
    def _settle_shown_canvas(canvas, qapp):
        from PyQt5.QtCore import QCoreApplication

        QCoreApplication.processEvents()
        canvas.grab()
        QCoreApplication.processEvents()

    def _single_plot_bottom_axis_height(self, qapp, row, context):
        control = _pg_canvas(qapp)
        try:
            control.resize(760, 560)
            control.plot_channels(
                [row], mode="subplot", render_context_key=context,
            )
            self._settle_shown_canvas(control, qapp)
            axis = control.axes_list[0].plot_item.getAxis("bottom")
            return float(axis.height())
        finally:
            self._close_canvas(control, qapp)

    def _assert_visible_bottom_axis_geometry(
        self, canvas, handle, *, control_height=None,
    ):
        axis = handle.plot_item.getAxis("bottom")
        view_box = handle.view_box
        height = float(axis.height())
        assert getattr(axis, "fixedHeight", None) is None, (
            "visible bottom axis must release the 1 px upper-row pin"
        )
        assert height > 20.0, (
            f"visible bottom axis height {height:.1f}px is still collapsed"
        )
        if control_height is not None:
            assert height == pytest.approx(control_height, rel=0.45, abs=10.0)

        text_specs = _drawn_tick_text_specs(axis)
        numeric = _numeric_tick_texts(text for _rect, _flags, text in text_specs)
        assert numeric, (
            f"visible bottom axis must draw at least one X number; "
            f"specs={[spec[2] for spec in text_specs]!r}"
        )

        vb_rect = view_box.sceneBoundingRect()
        viewport = canvas._glw.viewport().rect()
        for rect, _flags, text in text_specs:
            scene_rect = axis.mapRectToScene(rect)
            overlap = scene_rect.intersected(vb_rect)
            assert overlap.height() <= 2.0, (
                f"tick {text!r} enters the ViewBox by {overlap.height():.1f}px"
            )
            mapped = canvas._glw.mapFromScene(scene_rect).boundingRect()
            assert viewport.adjusted(-2, -2, 2, 2).intersects(mapped), (
                f"tick {text!r} is outside the viewport"
            )
            assert mapped.intersected(viewport).height() >= min(
                mapped.height() - 1.0, 1.0
            ), f"tick {text!r} is clipped by the viewport"

        label = getattr(axis, "label", None)
        if label is not None and label.isVisible() and str(
            getattr(axis, "labelText", "")
        ).strip():
            title_rect = label.mapRectToScene(label.boundingRect())
            overlap = title_rect.intersected(vb_rect)
            assert overlap.height() <= 2.0, (
                f"X title enters the ViewBox by {overlap.height():.1f}px"
            )
            mapped = canvas._glw.mapFromScene(title_rect).boundingRect()
            assert viewport.adjusted(-2, -2, 2, 2).contains(mapped) or (
                mapped.intersected(viewport).height() >= mapped.height() - 2.0
            ), "X title is clipped by the viewport"

    def _assert_upper_bottom_axes_collapsed(self, canvas):
        handles = list(canvas.axes_list)
        assert len(handles) >= 2
        heights = [handle.view_box.height() for handle in handles]
        assert max(heights) - min(heights) <= 1.0, heights
        for handle in handles[:-1]:
            axis = handle.plot_item.getAxis("bottom")
            assert float(axis.height()) <= 4.0
            assert axis.fixedHeight == pytest.approx(1.0)
            assert axis.style.get("showValues") is False
        visible = handles[-1].plot_item.getAxis("bottom")
        assert visible.fixedHeight is None
        assert float(visible.height()) > 20.0

    @pytest.mark.parametrize("keep", ["first", "middle", "last"])
    @pytest.mark.parametrize("path", ["direct", "via_two"])
    def test_subplot_collapse_releases_former_upper_bottom_axis(
        self, qapp, keep, path,
    ):
        canvas = _pg_canvas(qapp)
        try:
            canvas.resize(760, 560)
            t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
            a = self._row("a", t, np.sin(t))
            b = self._row("b", t, np.cos(t))
            c = self._row("c", t, np.sin(2.0 * t))
            rows = {"first": a, "middle": b, "last": c}
            context = ("time", False, None, (False,))
            canvas.plot_channels(
                [a, b, c], mode="subplot", render_context_key=context,
            )
            self._settle_shown_canvas(canvas, qapp)
            self._assert_upper_bottom_axes_collapsed(canvas)

            keys = {
                "first": _view_state_key("fid-1", "a"),
                "middle": _view_state_key("fid-1", "b"),
                "last": _view_state_key("fid-1", "c"),
            }
            kept_row = rows[keep]
            kept_key = keys[keep]
            kept_pdi = canvas._channel_lines[kept_key][1].plot_data_item
            kept_vb = canvas._channel_lines[kept_key][0].view_box
            kept_pi = canvas._channel_lines[kept_key][0].plot_item
            canvas.set_xlim(2.0, 5.0)
            xlim_before = canvas.get_visible_xlim()

            if path == "via_two":
                if keep == "first":
                    intermediate = [a, b]
                else:
                    intermediate = [b, c]
                result_two = canvas.try_apply_selection_delta(
                    intermediate, mode="subplot", render_context_key=context,
                )
                assert result_two == {
                    "applied": True,
                    "reason": "subplot-object-reuse",
                }
                self._settle_shown_canvas(canvas, qapp)
                self._assert_upper_bottom_axes_collapsed(canvas)

            result = canvas.try_apply_selection_delta(
                [kept_row], mode="subplot", render_context_key=context,
            )
            assert result == {
                "applied": True,
                "reason": "subplot-object-reuse",
            }
            self._settle_shown_canvas(canvas, qapp)
            assert canvas.axes_list == [canvas._channel_lines[kept_key][0]]
            assert canvas._channel_lines[kept_key][1].plot_data_item is kept_pdi
            assert canvas._channel_lines[kept_key][0].view_box is kept_vb
            assert canvas._channel_lines[kept_key][0].plot_item is kept_pi
            assert canvas._selection_active_keys == {kept_key}
            assert canvas.get_visible_xlim() == pytest.approx(xlim_before)
            ylims = canvas.get_visible_ylims()
            assert kept_key in ylims
            y_lo, y_hi = ylims[kept_key]
            assert y_hi > y_lo
            assert (y_lo, y_hi) != pytest.approx((0.0, 1.0))
            control_h = self._single_plot_bottom_axis_height(
                qapp, kept_row, context,
            )
            self._assert_visible_bottom_axis_geometry(
                canvas, canvas.axes_list[0], control_height=control_h,
            )

            canvas._unify_subplot_bottom_axis_heights()
            self._settle_shown_canvas(canvas, qapp)
            released = canvas.axes_list[0].plot_item.getAxis("bottom")
            first_height = float(released.height())
            canvas._unify_subplot_bottom_axis_heights()
            self._settle_shown_canvas(canvas, qapp)
            assert released.fixedHeight is None
            assert float(released.height()) == pytest.approx(first_height, abs=2.0)
        finally:
            self._close_canvas(canvas, qapp)

    def test_subplot_one_to_three_collapses_upper_axes_and_reuses_first(
        self, qapp,
    ):
        canvas = _pg_canvas(qapp)
        try:
            canvas.resize(760, 560)
            t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
            a = self._row("a", t, np.sin(t))
            b = self._row("b", t, np.cos(t))
            c = self._row("c", t, np.sin(2.0 * t))
            context = ("time", False, None, (False,))
            canvas.plot_channels([a], mode="subplot", render_context_key=context)
            self._settle_shown_canvas(canvas, qapp)
            key_a = _view_state_key("fid-1", "a")
            a_pdi = canvas._channel_lines[key_a][1].plot_data_item
            a_vb = canvas._channel_lines[key_a][0].view_box
            control_h = self._single_plot_bottom_axis_height(qapp, a, context)
            self._assert_visible_bottom_axis_geometry(
                canvas, canvas.axes_list[0], control_height=control_h,
            )

            first = canvas.try_apply_selection_delta(
                [a, b], mode="subplot", render_context_key=context,
            )
            assert first == {"applied": True, "reason": "subplot-object-reuse"}
            second = canvas.try_apply_selection_delta(
                [a, b, c], mode="subplot", render_context_key=context,
            )
            assert second == {"applied": True, "reason": "subplot-object-reuse"}
            self._settle_shown_canvas(canvas, qapp)
            assert canvas._channel_lines[key_a][1].plot_data_item is a_pdi
            assert canvas._channel_lines[key_a][0].view_box is a_vb
            assert len(canvas.axes_list) == 3
            self._assert_upper_bottom_axes_collapsed(canvas)
            self._assert_visible_bottom_axis_geometry(
                canvas, canvas.axes_list[-1],
            )
        finally:
            self._close_canvas(canvas, qapp)

    def test_subplot_zero_selection_and_hide_show_restore_bottom_axis(
        self, qapp,
    ):
        canvas = _pg_canvas(qapp)
        try:
            canvas.resize(760, 560)
            t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
            a = self._row("a", t, np.sin(t))
            b = self._row("b", t, np.cos(t))
            c = self._row("c", t, np.sin(2.0 * t))
            context = ("time", False, None, (False,))
            canvas.plot_channels(
                [a, b, c], mode="subplot", render_context_key=context,
            )
            self._settle_shown_canvas(canvas, qapp)
            key_a = _view_state_key("fid-1", "a")
            a_pdi = canvas._channel_lines[key_a][1].plot_data_item
            a_vb = canvas._channel_lines[key_a][0].view_box
            active_before = set(canvas._selection_active_keys)

            empty = canvas.try_apply_selection_delta(
                [], mode="subplot", render_context_key=context,
            )
            assert empty == {
                "applied": False,
                "reason": "subplot-empty-selection-reset",
            }
            assert canvas._selection_active_keys == active_before
            assert canvas._channel_lines[key_a][1].plot_data_item is a_pdi

            restored = canvas.try_apply_selection_delta(
                [a, b, c], mode="subplot", render_context_key=context,
            )
            assert restored == {
                "applied": True,
                "reason": "subplot-object-reuse",
            }
            self._settle_shown_canvas(canvas, qapp)
            self._assert_upper_bottom_axes_collapsed(canvas)

            canvas.hide()
            qapp.processEvents()
            hidden = canvas.try_apply_selection_delta(
                [a], mode="subplot", render_context_key=context,
            )
            assert hidden == {
                "applied": True,
                "reason": "subplot-object-reuse",
            }
            canvas.show()
            canvas.resize(760, 560)
            self._settle_shown_canvas(canvas, qapp)
            assert canvas._channel_lines[key_a][1].plot_data_item is a_pdi
            assert canvas._channel_lines[key_a][0].view_box is a_vb
            control_h = self._single_plot_bottom_axis_height(qapp, a, context)
            self._assert_visible_bottom_axis_geometry(
                canvas, canvas.axes_list[0], control_height=control_h,
            )

            shown = canvas.try_apply_selection_delta(
                [a, b, c], mode="subplot", render_context_key=context,
            )
            assert shown == {
                "applied": True,
                "reason": "subplot-object-reuse",
            }
            self._settle_shown_canvas(canvas, qapp)
            self._assert_upper_bottom_axes_collapsed(canvas)
        finally:
            self._close_canvas(canvas, qapp)

    def test_shared_axis_unique_slot_releases_bottom_axis_height(self, qapp):
        canvas = _pg_canvas(qapp)
        try:
            canvas.resize(760, 560)
            t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
            a = (
                "a", True, t, np.sin(t), "#f00", "Nm", "fid-1",
                {"axis_group": 1},
            )
            b = (
                "b", True, t, np.cos(t), "#0a0", "Nm", "fid-1",
                {"axis_group": 1},
            )
            c = self._row("c", t, np.sin(2.0 * t), data_id="fid-2")
            context = ("time", False, None, (False,))
            canvas.plot_channels(
                [a, b, c], mode="subplot", render_context_key=context,
            )
            self._settle_shown_canvas(canvas, qapp)
            assert len(canvas.axes_list) == 2
            key_a = _view_state_key("fid-1", "a")
            key_b = _view_state_key("fid-1", "b")
            assert canvas._channel_lines[key_a][0] is canvas._channel_lines[key_b][0]
            self._assert_upper_bottom_axes_collapsed(canvas)

            canvas.plot_channels(
                [a, b], mode="subplot", render_context_key=context,
            )
            self._settle_shown_canvas(canvas, qapp)
            assert len(canvas.axes_list) == 1
            handle = canvas.axes_list[0]
            assert canvas._channel_lines[key_a][0] is handle
            assert canvas._channel_lines[key_b][0] is handle
            pdis = [
                canvas._channel_lines[key_a][1].plot_data_item,
                canvas._channel_lines[key_b][1].plot_data_item,
            ]
            assert all(pdi is not None and pdi.isVisible() for pdi in pdis)
            assert pdis[0] is not pdis[1]
            control = _pg_canvas(qapp)
            try:
                control.resize(760, 560)
                control.plot_channels(
                    [a, b], mode="subplot", render_context_key=context,
                )
                self._settle_shown_canvas(control, qapp)
                control_h = float(
                    control.axes_list[0].plot_item.getAxis("bottom").height()
                )
            finally:
                self._close_canvas(control, qapp)
            self._assert_visible_bottom_axis_geometry(
                canvas, handle, control_height=control_h,
            )

            axis = handle.plot_item.getAxis("bottom")
            axis.setHeight(1.0)
            canvas._settle_subplot_layout()
            self._settle_shown_canvas(canvas, qapp)
            self._assert_visible_bottom_axis_geometry(
                canvas, handle, control_height=control_h,
            )
        finally:
            self._close_canvas(canvas, qapp)


class TestTimeDomainCanvasPGVisualStyleDefaults:
    """Default visual contracts that keep the pyqtgraph canvas aligned with
    the original matplotlib TimeDomainCanvas.
    """

    def test_plot_channels_enables_grid_by_default(self, qapp, monkeypatch):
        import pyqtgraph as pg

        calls = []
        original = pg.PlotItem.showGrid

        def _spy(self, *args, **kwargs):
            calls.append((args, kwargs))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(pg.PlotItem, "showGrid", _spy)
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:2], mode="subplot")

        assert calls, "plot construction must enable the default time-grid"
        assert any(
            kwargs.get("x") is True and kwargs.get("y") is True
            for _args, kwargs in calls
        )

    def test_subplot_only_bottom_axis_shows_x_tick_values(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:4], mode="subplot")
        QCoreApplication.processEvents()

        for handle in canvas.axes_list[:-1]:
            bottom = handle.plot_item.getAxis("bottom")
            assert bottom.style.get("showValues") is False
            assert getattr(bottom, "labelText", "") == ""
        last_bottom = canvas.axes_list[-1].plot_item.getAxis("bottom")
        assert last_bottom.style.get("showValues") is not False
        assert "Time" in getattr(last_bottom, "labelText", "")

    def test_two_subplots_do_not_reserve_hidden_top_axis_height(self, qapp):
        """The shared X axis must cost neither a blank band nor plot height."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(760, 560)
        canvas.plot_channels(_five_channel_rows()[:2], mode="subplot")
        QCoreApplication.processEvents()

        top_bottom = canvas.axes_list[0].plot_item.getAxis("bottom").height()
        visible_bottom = canvas.axes_list[-1].plot_item.getAxis("bottom").height()
        assert visible_bottom > 20.0
        assert top_bottom <= 4.0, (
            "hidden top subplot X axis must not reserve full tick-label height"
        )

        top_vb = canvas.axes_list[0].view_box.sceneBoundingRect()
        bottom_vb = canvas.axes_list[1].view_box.sceneBoundingRect()
        gap = bottom_vb.top() - top_vb.bottom()
        assert gap < 12.0, "subplots must sit flush, not split by a blank band"
        assert top_vb.height() == pytest.approx(bottom_vb.height(), abs=1.0)

    @pytest.mark.parametrize("count", [2, 3, 5, 8])
    def test_subplot_equal_plot_heights_before_paint_and_after_resize(
        self, qapp, qtbot, count,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        canvas.resize(960, 600)
        rows = _five_channel_rows()
        rows += [(f"extra-{i}", *row[1:]) for i, row in enumerate(rows[:3])]
        canvas.plot_channels(rows[:count], mode="subplot")

        def check_geometry():
            plots = [handle.plot_item for handle in canvas.axes_list]
            assert len(plots) == count
            heights = [plot.vb.height() for plot in plots]
            assert max(heights) - min(heights) <= 1.0, heights
            bottom = plots[-1].getAxis("bottom")
            assert bottom.height() > 20.0
            assert bottom.label.isVisible() and bottom.style["showValues"]
            # The stack must use the available space, including after growth.
            assert sum(heights) > canvas._glw.viewport().height() * 0.75

        check_geometry()  # No event pass to mask a stale first frame.
        canvas.grab()
        qapp.processEvents()
        check_geometry()
        canvas.axes_list[0].set_title("Reference")
        canvas.resize(820, 900)
        qapp.processEvents()
        canvas._on_resize_settled()
        check_geometry()

    def test_hidden_subplot_has_equal_heights_on_show_before_resize_settle(
        self, qapp, qtbot,
    ):
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        qtbot.addWidget(canvas)
        canvas.plot_channels(_five_channel_rows()[:2], mode="subplot")
        canvas.resize(928, 763)
        canvas.show()
        top, bottom = [handle.view_box.height() for handle in canvas.axes_list]
        assert top > 300.0
        assert top == pytest.approx(bottom, abs=1.0)

    def test_dense_subplots_do_not_reserve_hidden_xaxis_label_height(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(760, 560)
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        hidden_heights = [
            handle.plot_item.getAxis("bottom").height()
            for handle in canvas.axes_list[:-1]
        ]
        visible_height = canvas.axes_list[-1].plot_item.getAxis("bottom").height()

        assert hidden_heights
        assert visible_height > 20.0
        for height in hidden_heights:
            assert height <= 4.0, (
                "hidden subplot X axes must not reserve full tick-label height"
            )

    def test_line_width_and_left_axis_keeps_neutral_axis_pen(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui._axis_handle import pg_axis_neutral_color

        canvas = _pg_canvas(qapp)
        color = "#1769e0"
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
        QCoreApplication.processEvents()
        handle, line = canvas._channel_lines["speed"]
        pdi = line.plot_data_item
        pen = pdi.opts.get("pen")
        assert pen.widthF() == pytest.approx(1.5)

        left = handle.plot_item.getAxis("left")
        assert left.pen().color().name().lower() == pg_axis_neutral_color()
        assert left.textPen().color().name().lower() == color

    def test_plot_items_draw_full_neutral_viewbox_frame(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui._axis_handle import (
            pg_axis_neutral_color,
            PG_AXIS_NEUTRAL_WIDTH,
        )

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()

        for handle in canvas.axes_list:
            border = getattr(handle.plot_item.getViewBox(), "border", None)
            assert border is not None, "each subplot needs a full plot frame"
            assert border.color().name().lower() == pg_axis_neutral_color()
            assert border.widthF() == pytest.approx(PG_AXIS_NEUTRAL_WIDTH)

    def test_plot_items_hide_native_auto_fit_buttons(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()

        for handle in canvas.axes_list:
            assert getattr(handle.plot_item, "buttonsHidden", False) is True

    def test_pg_axes_use_explicit_chart_font(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import _pg_chart_font

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        QCoreApplication.processEvents()

        expected_family = _pg_chart_font().family()
        for handle in canvas.axes_list:
            for axis in (handle.x_axis_item(), handle.y_axis_item()):
                assert axis is not None
                tick_font = axis.style.get("tickFont")
                assert tick_font is not None
                assert tick_font.family() == expected_family
                assert axis.label.font().family() == expected_family

    def test_inside_subplot_labels_use_explicit_chart_font(self, qapp):
        from mf4_analyzer.ui.pg_canvases import _pg_chart_font

        canvas = _pg_canvas(qapp)
        t = np.linspace(0.0, 10.0, 2000)
        rows = [
            (f"long_channel_name_{i}", True, t, np.sin(t) + i, "#1f77b4", "u", "fid")
            for i in range(5)
        ]
        canvas.plot_channels(rows, mode="subplot")

        assert canvas._inside_label_items
        expected_family = _pg_chart_font().family()
        for item in canvas._inside_label_items:
            text_item = getattr(item, "textItem", item)
            assert text_item.font().family() == expected_family

    def test_initial_bind_uses_viewport_width_not_max_points(self, qapp, monkeypatch):
        from PyQt5.QtCore import QCoreApplication
        import mf4_analyzer.ui.pg_canvases as pg_canvases

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.show()
        QCoreApplication.processEvents()

        calls = []
        original = pg_canvases.build_envelope

        def _spy(*args, **kwargs):
            calls.append(kwargs.get("pixel_width"))
            return original(*args, **kwargs)

        monkeypatch.setattr(pg_canvases, "build_envelope", _spy)
        canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")

        assert calls
        assert calls[0] < canvas.MAX_PTS
        assert calls[0] <= 1200

    def test_set_tick_density_updates_pg_axis_items(self, qapp, monkeypatch):
        import pyqtgraph as pg

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        calls = []
        original = pg.AxisItem.setTickDensity

        def _spy(axis, *args, **kwargs):
            calls.append((axis, args, kwargs))
            return original(axis, *args, **kwargs)

        monkeypatch.setattr(pg.AxisItem, "setTickDensity", _spy)
        canvas.set_tick_density(12, 7)

        assert len(calls) >= len(canvas.axes_list)
        assert canvas._tick_density_controller.density == (12, 7)

    def test_set_tick_density_keeps_y_ticks_adaptive_and_x_ticks_major_only(self, qapp):
        """X uses explicit major ticks; Y keeps pyqtgraph adaptive density.

        Fixed ``setTickSpacing(major, minor)`` made pyqtgraph label the minor
        level too, producing dense tick-label piles and slow repaint after a
        channel rebuild. X now uses explicit major ticks only; Y remains on
        ``setTickDensity``.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 800)
        canvas.show()
        QCoreApplication.processEvents()

        canvas.plot_channels(_five_channel_rows()[:5], mode="subplot")
        canvas.set_tick_density(20, 6)
        QCoreApplication.processEvents()

        for handle in canvas.axes_list:
            x_axis = handle.x_axis_item()
            y_axis = handle.y_axis_item()
            assert x_axis is not None
            assert y_axis is not None
            assert getattr(x_axis, "_tickSpacing", None) is None
            assert getattr(y_axis, "_tickSpacing", None) is None
            assert x_axis.style.get("maxTickLevel") == 0
            assert y_axis.style.get("maxTickLevel") == 0
            assert getattr(x_axis, "_tickLevels", None) is not None
            assert getattr(y_axis, "_tickLevels", None) is None
            assert len(getattr(x_axis, "_tickLevels")[1]) == 0


def _path_elements(path):
    """Return [(type:int, x:float, y:float), ...] for a QPainterPath.

    ``QPainterPath.ElementType``: 0 = MoveToElement, 1 = LineToElement.
    Coordinates are rounded to 9 places so float-repr noise never trips
    the equality assertion while still catching a real geometry drift.
    """
    out = []
    for i in range(path.elementCount()):
        e = path.elementAt(i)
        out.append((int(e.type), round(float(e.x), 9), round(float(e.y), 9)))
    return out


def _build_painter_path_old_loop(t, s):
    """Reference implementation: the EXACT pre-T9 pure-Python loop that
    ``_build_painter_path`` used to be. Reproduced here verbatim so the
    parity test pins the vectorized ``arrayToQPath`` build to the same
    polyline geometry the interpreted loop produced (per
    signal-processing/2026-05-19-branch-reached-is-not-behavior-correct:
    assert ACTUAL element coordinates, not "looks similar").
    """
    from PyQt5.QtGui import QPainterPath

    path = QPainterPath()
    n = min(len(t), len(s))
    if n == 0:
        return path
    started = False
    t = np.asarray(t)
    s = np.asarray(s)
    for i in range(n):
        ti = float(t[i])
        si = float(s[i])
        if not (np.isfinite(ti) and np.isfinite(si)):
            started = False
            continue
        if not started:
            path.moveTo(ti, si)
            started = True
        else:
            path.lineTo(ti, si)
    return path


class TestBuildPainterPathParity:
    """Lock the T9 vectorization of ``_build_painter_path``.

    T9 replaced the pure-Python per-point ``QPainterPath.moveTo/lineTo``
    loop (which dominated the ~10.7 ms pan frame) with a vectorized
    ``pyqtgraph.functions.arrayToQPath(x, y, connect='all')`` build for the
    all-finite hot path, keeping the interpreted loop only for NaN-gap
    discontinuities. The visual output MUST stay byte-identical to the old
    loop: same element count, same element TYPES (MoveTo/LineTo), same
    coordinates, same order. These tests assert that against a reference
    re-implementation of the old loop on the production
    ``_build_painter_path`` method of a real ``TimeDomainCanvasPG``.

    Per codex-phantom-api-surface-guards: a REAL canvas is built and the
    REAL production method is exercised — arrayToQPath is not mocked.
    """

    @pytest.mark.parametrize(
        "t,s,expected_count,label",
        [
            ([0.0, 1.0, 2.0, 3.0], [10.0, 11.0, 12.0, 13.0], 4, "all-finite-4pt"),
            (list(np.linspace(0.0, 2.0, 50)),
             list(np.sin(np.linspace(0.0, 2.0, 50))), 50, "all-finite-50pt"),
            ([0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
             [10.0, 11.0, np.nan, 13.0, 14.0, 15.0], 5, "single-nan-gap"),
            ([0.0, 1.0, np.nan, np.nan, 4.0],
             [10.0, 11.0, np.nan, np.nan, 14.0], 3, "double-nan-gap"),
            ([np.nan, 1.0, 2.0], [np.nan, 11.0, 12.0], 2, "leading-nan"),
            ([0.0], [10.0], 1, "single-point"),
            ([], [], 0, "empty"),
        ],
        ids=lambda v: v if isinstance(v, str) else "",
    )
    def test_production_path_matches_old_loop_geometry(
        self, qapp, t, s, expected_count, label,
    ):
        """The production ``_build_painter_path`` output must equal the
        old-loop reference element-for-element across the finite and
        NaN-gap cases that the envelope can produce.
        """
        canvas = _pg_canvas(qapp)
        ta = np.asarray(t, dtype=np.float64)
        sa = np.asarray(s, dtype=np.float64)

        produced = canvas._build_painter_path(ta, sa)
        reference = _build_painter_path_old_loop(ta, sa)

        prod_elems = _path_elements(produced)
        ref_elems = _path_elements(reference)

        # Pin the element count explicitly (the headline regression signal
        # arrayToQPath could silently diverge on, per the brief).
        assert produced.elementCount() == expected_count, (
            f"[{label}] elementCount={produced.elementCount()} "
            f"!= expected {expected_count}"
        )
        # Byte-identical geometry: same count, same (type, x, y) tuples in
        # the same order as the old interpreted loop.
        assert prod_elems == ref_elems, (
            f"[{label}] vectorized path geometry diverged from the old "
            f"loop.\n  produced={prod_elems}\n  reference={ref_elems}"
        )

    def test_all_finite_path_is_moveto_then_lineto_run(self, qapp):
        """Spell out the expected all-finite element TYPES so a future
        change that, e.g., emits a closing element or reorders types is
        caught even if the count happens to match: element 0 is a MoveTo
        (type 0) and every subsequent element is a LineTo (type 1)."""
        canvas = _pg_canvas(qapp)
        n = 200
        t = np.linspace(0.0, 5.0, n).astype(np.float64)
        s = (np.sin(2 * np.pi * 1.3 * t) + 0.4 * np.cos(2 * np.pi * 4.1 * t))
        s = s.astype(np.float64)

        path = canvas._build_painter_path(t, s)
        assert path.elementCount() == n
        elems = _path_elements(path)
        assert elems[0][0] == 0, "first element must be a MoveToElement"
        assert all(e[0] == 1 for e in elems[1:]), (
            "all elements after the first must be LineToElement"
        )
        # Coordinates must equal the input arrays exactly (vectorized C
        # build copies x/y verbatim, no resampling).
        xs = np.array([e[1] for e in elems])
        ys = np.array([e[2] for e in elems])
        assert np.allclose(xs, t, rtol=0, atol=1e-9)
        assert np.allclose(ys, s, rtol=0, atol=1e-6)


class TestPerfRegressionFix:
    """2026-05-29 perf-regression fixes: restore the smooth (~14x) pan that
    existed at commit 55d8a93e while keeping grid + inside labels.

    See docs/superpowers/plans/2026-05-29-pyqtgraph-timedomain-perf-regression-fix.md
    """

    def test_curves_are_not_antialiased_for_pan_perf(self, qapp):
        """Regression: the smooth (~14x) HEAD never anti-aliased curves.
        Re-enabling it was the #1 cause of the post-UI-alignment lag."""
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        t = np.linspace(0.0, 10.0, 5000)
        rows = [
            (f"ch{i}", True, t, np.sin(t) + i, "#d62728", "u", "fid")
            for i in range(3)
        ]
        canvas.plot_channels(rows, mode="subplot")

        assert canvas._channel_lines  # sanity: curves were built
        for _name, (_axis, line) in canvas._channel_lines.items():
            pdi = line.plot_data_item
            # opts['antialias'] must be falsy on every curve.
            assert not pdi.opts.get("antialias", False), (
                f"{_name} curve is anti-aliased; this regresses pan perf"
            )
        canvas.deleteLater()

    def test_rebuild_does_not_accumulate_inside_label_items(self, qapp):
        """Regression: clear() must remove inside-label scene items, not just
        null the Python refs. pyqtgraph's GraphicsLayout.clear() does NOT
        remove items added via scene().addItem(), so without an explicit
        removeItem the old badges pile up in the scene on every rebuild."""
        import pyqtgraph as pg
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        t = np.linspace(0.0, 10.0, 2000)
        # >=4 channels with long names -> dense subplot -> inside labels on.
        rows = [
            (f"long_channel_name_{i}", True, t, np.sin(t) + i, "#1f77b4", "u", "fid")
            for i in range(5)
        ]

        counts = []
        for _ in range(4):
            canvas.plot_channels(rows, mode="subplot")
            text_items = [
                it for it in canvas._glw.scene().items()
                if isinstance(it, pg.TextItem)
            ]
            counts.append(len(text_items))

        # One badge per subplot, and NO growth across rebuilds.
        assert counts[0] == 5, counts
        assert counts[-1] == counts[0], f"ghost badges accumulated: {counts}"
        canvas.deleteLater()

    def test_pan_does_not_reposition_inside_labels(self, qapp, monkeypatch):
        """Regression: inside labels are pinned to each subplot's top-left
        corner. That corner is fixed during pan/zoom (only viewRange moves,
        not the ViewBox geometry), so labels must NOT be repositioned on
        sigRangeChanged -- doing so cost a Python callback every pan frame."""
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        t = np.linspace(0.0, 10.0, 2000)
        rows = [
            (f"long_channel_name_{i}", True, t, np.sin(t) + i, "#1f77b4", "u", "fid")
            for i in range(5)
        ]
        canvas.plot_channels(rows, mode="subplot")
        assert canvas._inside_label_items  # sanity: inside labels are active

        calls = {"n": 0}
        orig = canvas._position_inside_label_item

        def spy(*args, **kwargs):
            calls["n"] += 1
            return orig(*args, **kwargs)

        monkeypatch.setattr(canvas, "_position_inside_label_item", spy)

        # Pan/zoom the X range -- this fires sigXRangeChanged/sigRangeChanged.
        canvas.set_xlim(2.0, 8.0)
        canvas._flush_pending_refresh()

        assert calls["n"] == 0, (
            "inside labels were repositioned during pan; they should be "
            "pinned and only reflow on resize"
        )
        canvas.deleteLater()


class TestOverlayAxisLabelGeometry:
    """Bug 1: overlay y-axis labels collided with their tick numbers — the
    compact label carried a raw ``\\n`` (pyqtgraph renders HTML and ignores
    ``\\n`` → one long unbroken rotated label) and ``autoSIPrefix`` added a
    ``(x0.001)`` scale chip. Labels must contain no raw ``\\n`` and each
    overlay AxisItem must reserve a non-zero width.
    """

    def test_overlay_label_has_no_raw_newline(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(800, 400)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 1.0, 500)
        rows = [
            ("[ECU] very_long_channel_identifier_name", True, t,
             1000.0 * np.sin(t), "#1769e0", "rpm", "f"),
            ("[ECU] another_long_channel_name_here", True, t,
             5.0 + np.cos(t), "#ef4444", "Nm", "f"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        for name, (handle, _line) in canvas._channel_lines.items():
            label = handle.get_ylabel()
            assert "\n" not in label, (
                f"overlay label for {name!r} contains a raw newline "
                f"(pyqtgraph ignores \\n → label collides): {label!r}"
            )
        canvas.deleteLater()

    def test_overlay_label_uses_available_axis_height_before_ellipsis(self, qapp):
        """A tall overlay chart should not truncate channel names to a fixed
        character count when the rotated Y-axis label has room to fit.
        """
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(1000, 620)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 1.0, 500)
        first_name = "SteeringAngleSpeed_xds16_filtered"
        second_name = "SteeringWheelTorqueNm_filtered"
        rows = [
            (first_name, True, t, 1000.0 * np.sin(t), "#1769e0", "rpm", "f"),
            (second_name, True, t, 5.0 + np.cos(t), "#ef4444", "Nm", "f"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()
        canvas.resize(1001, 620)
        QCoreApplication.processEvents()

        for name, (handle, _line) in canvas._channel_lines.items():
            label = handle.get_ylabel()
            assert "..." not in label, (
                f"overlay label for {name!r} was ellipsized despite available "
                f"axis height: {label!r}"
            )
            assert name in label

        canvas.deleteLater()

    def test_overlay_label_reexpands_after_taller_resize(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(1000, 220)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 1.0, 500)
        name = "SteeringAngleSpeed_xds16_filtered"
        rows = [
            (name, True, t, 1000.0 * np.sin(t), "#1769e0", "rpm", "f"),
            ("torque", True, t, 5.0 + np.cos(t), "#ef4444", "Nm", "f"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        initial = canvas._channel_lines[name][0].get_ylabel()
        assert "..." in initial

        canvas.resize(1000, 620)
        QCoreApplication.processEvents()
        canvas._refresh_overlay_axis_labels()
        QCoreApplication.processEvents()

        expanded = canvas._channel_lines[name][0].get_ylabel()
        assert "..." not in expanded
        assert name in expanded

        canvas.deleteLater()

    def test_overlay_axes_disable_autosiprefix(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(800, 400)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 1.0, 500)
        rows = [
            ("speed", True, t, 1000.0 * np.sin(t), "#1769e0", "rpm", "f"),
            ("torque", True, t, 5.0 + np.cos(t), "#ef4444", "Nm", "f"),
            ("pressure", True, t, 0.2 + 0.1 * np.sin(t), "#00b894", "bar", "f"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        for name, (handle, _line) in canvas._channel_lines.items():
            ax = handle.y_axis_item()
            assert ax.autoSIPrefix is False, (
                f"overlay axis for {name!r} must disable autoSIPrefix so the "
                f"(x0.001) scale chip does not collide with the label"
            )
            assert float(ax.width()) > 0.0, (
                f"overlay axis for {name!r} must reserve a non-zero width"
            )
        canvas.deleteLater()

    def test_overlay_right_axes_do_not_overlap_with_wide_numbers(self, qapp):
        """Issue (2026-05-29): right-side channel names were crammed against
        the adjacent axis's tick numbers. Root cause: ``setWidth(44)`` was a
        HARD clamp (not a floor), jamming wide-number axes, and the stacked
        right axes had no inter-column spacing. This replaces the old weak
        ``"\\n" not in label`` check with REAL clearance: adjacent overlay
        y-AxisItem sceneBoundingRects must not overlap, and no axis may be
        narrower than its own natural (auto-sized) tick-text width.
        """
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(1000, 500)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 1.0, 2000)
        # 5 channels with WIDE numeric ranges and long names — the case that
        # exposed both the hard-clamp jam and the missing inter-axis spacing.
        rows = [
            ("engine_speed_rpm", True, t, 2600.0 * np.sin(t) - 1200.0,
             "#1769e0", "rpm", "f"),
            ("manifold_pressure_kpa", True, t, 1400.0 * np.cos(t),
             "#ef4444", "kPa", "f"),
            ("coolant_temperature_c", True, t, 95.0 + 5.0 * np.sin(t),
             "#00b894", "C", "f"),
            ("fuel_flow_rate_lph", True, t, 12.5 + np.cos(t),
             "#fbbf24", "L/h", "f"),
            ("exhaust_gas_temperature_c", True, t, 780.0 + 50.0 * np.sin(t),
             "#a855f7", "C", "f"),
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()
        # Force a layout pass so geometry settles.
        canvas.resize(1001, 500)
        QCoreApplication.processEvents()

        axes = [h.y_axis_item() for h in canvas.axes_list]
        # No axis may be hard-clamped below its natural tick-text width.
        for name, (handle, _line) in canvas._channel_lines.items():
            ax = handle.y_axis_item()
            w = float(ax.width())
            ax.setWidth(None)
            QCoreApplication.processEvents()
            natural = float(ax.width())
            ax.setWidth(w)  # restore
            assert w + 0.5 >= natural, (
                f"overlay axis {name!r} is clamped to {w} below its natural "
                f"tick-text width {natural} → numbers get jammed"
            )

        # Adjacent right axes (left-to-right scene order) must not overlap.
        right_axes = [a for a in axes if getattr(a, "orientation", None) == "right"]
        right_sorted = sorted(
            right_axes, key=lambda a: a.sceneBoundingRect().left()
        )
        assert len(right_sorted) >= 3, "expected >=3 right axes in this build"
        for a, b in zip(right_sorted, right_sorted[1:]):
            gap = b.sceneBoundingRect().left() - a.sceneBoundingRect().right()
            assert gap >= 0.0, (
                f"adjacent overlay right axes overlap (gap={gap:.1f}px); the "
                f"rotated name butts against the neighbor's tick numbers"
            )
        canvas.deleteLater()


class TestOverlayAuxViewBoxTeardown:
    """Bug 2: overlay aux ViewBoxes (+ their child curves and ch3+ appended
    right AxisItems) are added to the scene via ``scene().addItem`` /
    ``layout.addItem``; ``GraphicsLayoutWidget.clear()`` does NOT remove
    them, so a mode switch leaks ghost curves. ``clear()`` must explicitly
    tear them down (mirror ``_teardown_inside_labels``).
    """

    def test_overlay_aux_viewboxes_removed_on_mode_switch(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(640, 360)
        canvas.show()
        QCoreApplication.processEvents()

        t = np.linspace(0.0, 10.0, 2000)
        # >=3 channels so ch3 appends a right AxisItem via layout.addItem.
        rows = [
            (f"ch{i}", True, t, np.sin(t) + i, "#1f77b4", "u", "fid")
            for i in range(3)
        ]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        old_aux = list(canvas._overlay_axes.aux_viewboxes)
        old_axes = list(canvas._overlay_axes.aux_axes)
        assert old_aux, "overlay build must create aux ViewBoxes"

        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()

        scene_items = set(canvas._glw.scene().items())
        for vb in old_aux:
            assert vb not in scene_items, (
                "ghost aux ViewBox leaked into the scene after mode switch"
            )
            for child in vb.allChildItems():
                assert child not in scene_items, (
                    "ghost overlay curve leaked into the scene after switch"
                )
        # ch3+ appended right AxisItems must also be gone.
        for ax_item in old_axes:
            assert ax_item not in scene_items, (
                "ghost appended AxisItem leaked into the scene after switch"
            )
        canvas.deleteLater()


class TestOverlayGridSingleAxis:
    """Issue (2026-05-29): overlay Y grid was a tangle of non-coincident,
    differently-colored horizontal lines because ``_add_plot_item`` enabled
    ``showGrid(y=True)`` while the overlay's built-in left + right axes are
    linked to DIFFERENT per-channel ViewBoxes (different Y ranges) and each
    drew its own Y grid in its own channel pen color. In overlay there is no
    canonical Y range, so only the single shared X grid (bottom axis) may be
    drawn; the Y grid must be OFF. subplot/single keep both grids.
    """

    def _overlay_plot_item(self, canvas):
        # The overlay X-master handle wraps the single overlay PlotItem.
        assert canvas._x_master_handle is not None
        return canvas._x_master_handle.plot_item

    def test_overlay_disables_y_grid_keeps_x_grid(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui._axis_handle import pg_axis_neutral_color
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(900, 480)
        canvas.show()
        QCoreApplication.processEvents()

        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()

        pi = self._overlay_plot_item(canvas)
        bottom = pi.getAxis("bottom")
        left = pi.getAxis("left")
        right = pi.getAxis("right")

        # X grid (single shared bottom axis) stays ON.
        assert bool(bottom.grid), (
            f"overlay X grid must stay ON; bottom.grid={bottom.grid!r}"
        )
        # Both built-in Y axes (channel 1 = left, channel 2 = right) must
        # have their Y grid OFF so we don't get multiple non-coincident,
        # colored horizontal grid families.
        assert not left.grid, (
            f"overlay left-axis Y grid must be OFF; left.grid={left.grid!r}"
        )
        assert not right.grid, (
            f"overlay right-axis Y grid must be OFF; right.grid={right.grid!r}"
        )
        # ch3+ appended aux right axes must also carry no Y grid.
        for ax_item in canvas._overlay_axes.aux_axes:
            assert not ax_item.grid, (
                f"overlay aux axis Y grid must be OFF; grid={ax_item.grid!r}"
            )
        assert left.pen().color().name().lower() == pg_axis_neutral_color()
        assert right.pen().color().name().lower() == pg_axis_neutral_color()
        for ax_item in canvas._overlay_axes.aux_axes:
            assert ax_item.pen().color().name().lower() == pg_axis_neutral_color()
        canvas.deleteLater()

    def test_overlay_y_grid_off_is_idempotent_across_rebuild(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(900, 480)
        canvas.show()
        QCoreApplication.processEvents()

        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()
        # Rebuild overlay a second time (mode-switch round trip) and re-assert.
        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()
        canvas.plot_channels(_five_channel_rows(), mode="overlay")
        QCoreApplication.processEvents()

        pi = self._overlay_plot_item(canvas)
        assert bool(pi.getAxis("bottom").grid)
        assert not pi.getAxis("left").grid
        assert not pi.getAxis("right").grid
        canvas.deleteLater()

    def test_overlay_grid_lines_created_on_plot(self, qapp):
        """plot_channels overlay 后，应有 _overlay_divisions - 1 条格线。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(900, 480)
        canvas.show()
        QCoreApplication.processEvents()

        canvas.plot_channels(_five_channel_rows()[:3], mode="overlay")
        QCoreApplication.processEvents()

        expected = canvas._overlay_axes.divisions - 1
        assert len(canvas._overlay_axes.grid_lines) == expected, (
            f"expected {expected} grid lines, "
            f"got {len(canvas._overlay_axes.grid_lines)}"
        )
        canvas.deleteLater()

    def test_overlay_grid_lines_cleared_on_rebuild(self, qapp):
        """重建后格线数量不应翻倍（清理后重建）。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(900, 480)
        canvas.show()
        QCoreApplication.processEvents()

        canvas.plot_channels(_five_channel_rows()[:3], mode="overlay")
        QCoreApplication.processEvents()
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        QCoreApplication.processEvents()

        expected = canvas._overlay_axes.divisions - 1
        assert len(canvas._overlay_axes.grid_lines) == expected, (
            f"after rebuild, expected {expected}, "
            f"got {len(canvas._overlay_axes.grid_lines)}"
        )
        canvas.deleteLater()

    def test_subplot_keeps_both_x_and_y_grid(self, qapp):
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(900, 480)
        canvas.show()
        QCoreApplication.processEvents()

        canvas.plot_channels(_five_channel_rows(), mode="subplot")
        QCoreApplication.processEvents()

        # subplot mode has one Y range per PlotItem, so the Y grid is clean
        # and must stay ON (guard against over-reach of the overlay fix).
        for handle in canvas.axes_list:
            pi = handle.plot_item
            assert bool(pi.getAxis("left").grid), (
                "subplot left-axis Y grid must stay ON"
            )
            assert bool(pi.getAxis("bottom").grid), (
                "subplot X grid must stay ON"
            )
        canvas.deleteLater()


class _FakeMove:
    """Minimal stand-in for a Qt mouse-move event for hover tests."""

    def __init__(self, x, y):
        from PyQt5.QtCore import QPoint, Qt
        self._p = QPoint(x, y)
        self._b = Qt.NoButton

    def pos(self):
        return self._p

    def buttons(self):
        return self._b


class _FakeViewBox:
    """Distinct, hashable stand-in so density grouping can bucket curves
    by ViewBox identity without a real pyqtgraph ViewBox."""


class _FakeCurveData:
    """Minimal curve-like object exposing getData() for density tests.

    ``view_box`` lets a test place several fake curves on the SAME
    ViewBox (overlay) or on distinct ones (subplot) so the sum-per-VB
    density metric can be exercised. Defaults to a fresh ViewBox so each
    instance is its own group unless one is shared in explicitly.
    """

    def __init__(self, n, view_box=None):
        self._x = np.arange(n, dtype=np.float64)
        self._vb = view_box if view_box is not None else _FakeViewBox()

    def getData(self):
        return self._x, self._x

    def getViewBox(self):
        return self._vb


class _BrokenCurveData:
    """Curve-like object whose data cannot be inspected."""

    def getViewBox(self):
        return _FakeViewBox()

    def getData(self):
        raise RuntimeError("boom")


def test_quality_dot_vocabulary_is_closed(qapp, caplog):
    """The chart quality dot has a closed five-state color table."""
    import logging

    from PyQt5.QtGui import QColor

    from mf4_analyzer.ui.chart_stack.cursor_pill import _QualityStatusIndicator

    host = QWidget()
    indicator = _QualityStatusIndicator(host)
    expected = {
        "idle": "#9ca3af",
        "preview": "#60a5fa",
        "yellow": "#f59e0b",
        "green": "#22c55e",
        "red": "#ef4444",
    }
    assert set(indicator._COLORS) == set(expected)
    for state, hex_color in expected.items():
        color = indicator._COLORS[state]
        assert color == QColor(hex_color), state
        indicator.set_quality_status({"state": state, "tooltip": state})
        assert indicator.property("qualityState") == state
        assert indicator._state == state

    caplog.set_level(logging.WARNING, logger="mf4_analyzer.ui.chart_stack.cursor_pill")
    indicator.set_quality_status({"state": "purple", "tooltip": "unknown"})
    assert indicator.property("qualityState") == "idle"
    assert indicator._state == "idle"
    assert any(
        "unknown quality-dot state" in rec.message and "purple" in rec.message
        for rec in caplog.records
    )


class TestAutoIdleAA:
    """2026-05-30 Auto Idle AA: enable curve antialiasing after the
    last interaction settles, while preserving AA-off interaction paths.

    See docs/superpowers/plans/2026-05-30-pyqtgraph-timedomain-auto-idle-aa.md
    """

    def _plot(self, qapp, *, mode="subplot"):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        rows = _five_channel_rows()
        if mode == "overlay":
            rows = [
                (*row[:2], row[2][:100], row[3][:100], *row[4:])
                for row in rows
            ]
        canvas.plot_channels(rows, mode=mode)
        QCoreApplication.processEvents()
        return canvas

    def _curves(self, canvas):
        import pyqtgraph as pg

        return [
            it for it in canvas._glw.scene().items()
            if isinstance(it, pg.PlotCurveItem)
        ]

    def test_set_curves_antialias_flips_every_curve(self, qapp):
        canvas = self._plot(qapp)
        curves = self._curves(canvas)
        assert curves

        n_on = canvas._quality._set_curves_antialias(True)
        assert n_on == len(curves)
        assert all(c.opts.get("antialias") for c in curves)

        n_off = canvas._quality._set_curves_antialias(False)
        assert n_off == len(curves)
        assert not any(c.opts.get("antialias") for c in curves)

    def test_time_aa_survives_viewbox_prepaint_refresh(self, qapp):
        """An unchanged page can reapply PlotDataItem options without a resize."""
        canvas = self._plot(qapp)
        items = [line.plot_data_item for _, line in canvas._channel_lines.values()]
        assert items
        for enabled in (True, False):
            canvas._quality._set_curves_antialias(enabled)
            for item in items:
                # Same refresh as PlotDataItem.viewRangeChanged on first show.
                item.updateItems(styleUpdate=False)
                assert item.curve.opts["antialias"] is enabled

    def test_set_curves_antialias_does_not_call_setdata(self, qapp, monkeypatch):
        canvas = self._plot(qapp)
        _axis, line = next(iter(canvas._channel_lines.values()))

        def fail_setdata(*_args, **_kwargs):
            raise AssertionError("_set_curves_antialias must not call setData")

        monkeypatch.setattr(line.plot_data_item, "setData", fail_setdata)
        canvas._quality._set_curves_antialias(True)

    def test_idle_timer_is_single_shot_150ms(self, qapp):
        canvas = _pg_canvas(qapp)
        assert canvas._quality.timer.isSingleShot()
        assert canvas._quality.timer.interval() == 150
        assert canvas._quality.aa_on is False

    def test_quality_status_reports_dense_overlay_gate(self, qapp, monkeypatch):
        canvas = self._plot(qapp, mode="overlay")
        canvas._overlay_mode = True
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items",
            lambda: [_FakeCurveData(3000) for _ in range(5)],
        )

        status = canvas.quality_status()

        assert status["state"] == "preview"
        assert status["metric"] == 15000
        assert status["budget"] == canvas._AA_OVERLAY_SEGMENT_OFF
        assert "叠加密度" in status["tooltip"]
        assert "15000" in status["tooltip"]

    @pytest.mark.crc_dense_discrete_policy
    def test_dense_discrete_idle_aa_is_blocked_below_display_budget(
        self, qapp, monkeypatch,
    ):
        """CRC-like curves stay expensive after the 350-bucket display cap.

        The displayed point count is therefore not a safe AA-cost proxy: the
        real EPS_CRC1 profile has 5,727 samples over a 256-value integer
        domain, yet only about 700 envelope points reach PlotDataItem.
        """
        from PyQt5.QtCore import QCoreApplication, Qt
        from PyQt5.QtWidgets import QApplication

        n = 5_727
        t = np.arange(n, dtype=np.float64) / 100.0
        values = (np.arange(n) % 256).astype(np.float64)
        canvas = _pg_canvas(qapp)
        canvas.plot_channels([
            ("EPS_CRC1", True, t, values, "#16a34a", "", "real-blf"),
        ], mode="subplot")
        QCoreApplication.processEvents()
        density = canvas._quality._density_status()
        assert density["metric"] < density["off_budget"], (
            "precondition: the capped displayed count must look affordable"
        )
        assert next(iter(canvas._channel_render_profiles.values())).strategy == (
            "dense_discrete"
        )
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )

        canvas.try_enable_idle_quality()

        assert canvas._quality.aa_on is False
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))
        status = canvas.quality_status()
        assert status["state"] == "green"
        assert status["render_path"] == "dense-raster"
        assert status["tooltip"] == "精细显示：平滑曲线已完成（高分辨率缓存）"
        assert "block_reason" not in status

    @pytest.mark.crc_dense_discrete_policy
    def test_dense_discrete_export_does_not_force_temporary_aa(self, qapp):
        """Export owns a separate affordability decision from idle hysteresis."""
        from PyQt5.QtCore import QCoreApplication

        n = 5_727
        t = np.arange(n, dtype=np.float64) / 100.0
        values = (np.arange(n) % 256).astype(np.float64)
        canvas = _pg_canvas(qapp)
        canvas.plot_channels([
            ("EPS_CRC1", True, t, values, "#16a34a", "", "real-blf"),
        ], mode="subplot")
        QCoreApplication.processEvents()
        density = canvas._quality._density_status()
        assert density["metric"] < density["off_budget"]

        assert canvas._quality._export_aa_affordable() is False
        canvas._primary_xaxis_ax.view_box.setXRange(8.0, 10.0, padding=0)
        assert canvas._refresh_pending is True

        pix = canvas.grab_pixmap(scale=2.0)

        assert not pix.isNull()
        assert canvas._refresh_pending is False
        assert canvas._quality.aa_on is False
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))

    def test_idle_slot_enables_aa_when_mouse_up(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )

        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True
        assert all(c.opts.get("antialias") for c in self._curves(canvas))

    def test_disable_interactive_quality_forces_aa_off(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        canvas.disable_interactive_quality()
        assert canvas._quality.aa_on is False
        assert not canvas._quality.timer.isActive()
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))

    def test_idle_slot_completes_despite_foreign_global_mouse_down(
            self, qapp, monkeypatch):
        """P1-6: a press held in ANOTHER window must not block THIS canvas.

        ``QApplication.mouseButtons()`` is global — it reports input
        delivered anywhere in the app, not just this canvas. Gating on it
        directly used to pin idle-AA recovery pending until the user
        happened to touch this canvas again, even though nothing was
        actually happening here. Local interaction state
        (``_interaction_depth`` / ``_overlay_axes.dragging``) is now the
        primary judge; the global query is only probed defensively (see
        test_idle_quality_mouse_buttons_provider_exception_is_logged).
        """
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.LeftButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

    def test_idle_quality_mouse_buttons_provider_exception_is_logged(
            self, qapp, caplog):
        """Provider failures are logged; a raising provider must not block
        idle-AA recovery (the result is only ever probed, never gating)."""
        import logging

        canvas = self._plot(qapp)

        def _boom_provider():
            raise RuntimeError("idle mouseButtons provider failed")

        canvas._quality._mouse_buttons_provider = _boom_provider
        with caplog.at_level(
                logging.WARNING, logger="mf4_analyzer.ui.pg_canvas.quality"):
            canvas.try_enable_idle_quality()

        assert canvas._quality.aa_on is True
        assert any(
            "provider" in record.getMessage().lower()
            and record.exc_info is not None
            for record in caplog.records
        ), "provider failure must be logged with exception info"

    def test_idle_slot_blocked_while_local_interaction_depth_busy(
            self, qapp):
        """Local-activity injection (no mouseButtons monkeypatch): a live
        ViewBox drag, represented by ``_interaction_depth`` > 0, is a real
        busy signal this canvas can answer for on its own."""
        canvas = self._plot(qapp)
        canvas._interaction_depth = 1
        try:
            canvas.try_enable_idle_quality()
            assert canvas._quality.aa_on is False
        finally:
            canvas._interaction_depth = 0

    def test_idle_slot_blocked_while_overlay_dragging(self, qapp):
        canvas = self._plot(qapp, mode="overlay")
        canvas._overlay_axes.dragging = True
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is False

    def test_schedule_idle_quality_starts_timer(self, qapp):
        canvas = self._plot(qapp)
        canvas.schedule_idle_quality()
        assert canvas._quality.timer.isActive()

    def test_unhandled_wheel_keeps_idle_quality_rearmed(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.schedule_idle_quality()
        assert canvas._quality.timer.isActive()

        consumed = canvas._handle_wheel_dispatch(
            delta=120.0,
            modifiers=Qt.NoModifier,
            x_pos=0.0,
            y_pos=0.0,
            view_box=None,
            scene_pos=None,
            axis=None,
        )

        assert consumed is False
        assert canvas._quality.timer.isActive()

    def test_initial_overlay_build_rearms_idle_timer(self, qapp):
        canvas = self._plot(qapp, mode="overlay")

        assert canvas._quality.aa_on is False
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))
        assert canvas._quality.timer.isActive()

    def test_view_all_forces_aa_off_and_rearms_idle_timer(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp, mode="overlay")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        canvas.reset_view_to_data_extents()

        assert canvas._quality.aa_on is False
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))
        assert canvas._quality.timer.isActive()

    def test_xrange_change_forces_aa_off(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        canvas.set_xlim(0.2, 0.8)
        assert canvas._quality.aa_on is False
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))

    def test_refresh_rearms_idle_timer(self, qapp):
        canvas = self._plot(qapp)
        canvas.set_xlim(0.1, 0.9)
        canvas._flush_pending_refresh()
        assert canvas._quality.timer.isActive()

    def test_y_only_wheel_forces_aa_off_and_rearms_idle(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp, mode="overlay")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        assert canvas._handle_wheel_dispatch(
            delta=120, modifiers=Qt.ShiftModifier, x_pos=0.5, y_pos=0.0,
        ) is True
        assert canvas._quality.aa_on is False
        assert canvas._quality.timer.isActive()

        canvas._quality.timer.stop()
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        assert canvas._handle_wheel_dispatch(
            delta=120, modifiers=Qt.NoModifier, x_pos=0.5, y_pos=0.0,
            view_box=canvas.axes_list[0].view_box, axis=1,
        ) is True
        assert canvas._quality.aa_on is False
        assert canvas._quality.timer.isActive()

    def test_locally_busy_idle_check_rearms_the_timer(self, qapp):
        """P1-6: hitting the busy gate polls again instead of giving up.

        Distinct from a foreign global press (which no longer blocks at
        all — see test_idle_slot_completes_despite_foreign_global_mouse_down):
        a LIVE local interaction (``_interaction_depth`` > 0, e.g. an
        in-progress ViewBox drag) is a real busy signal. If the idle timer
        somehow fires while it is still set, the old code returned with the
        timer left stopped — recovery then silently waited for an unrelated
        canvas event. The fix re-arms so it keeps polling.
        """
        canvas = self._plot(qapp)
        canvas._quality.timer.stop()
        canvas._interaction_depth = 1
        try:
            canvas.try_enable_idle_quality()
            assert canvas._quality.aa_on is False
            assert canvas._quality.timer.isActive()
        finally:
            canvas._interaction_depth = 0

    def test_mouse_release_event_rearms_idle_timer(self, qapp):
        from PyQt5.QtCore import QEvent, QPoint, Qt
        from PyQt5.QtGui import QMouseEvent

        canvas = self._plot(qapp)
        canvas._quality.timer.stop()
        assert not canvas._quality.timer.isActive()

        release = QMouseEvent(
            QEvent.MouseButtonRelease,
            QPoint(40, 40),
            Qt.LeftButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        canvas.eventFilter(canvas._glw.viewport(), release)
        assert canvas._quality.timer.isActive()

    def test_overlay_drag_drops_aa_and_release_rearms(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp, mode="overlay")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        canvas._overlay_axes.dragging = True
        canvas.disable_interactive_quality()
        assert canvas._quality.aa_on is False

        canvas._overlay_axes.dragging = False
        canvas.schedule_idle_quality()
        assert canvas._quality.timer.isActive()

    def test_replot_leaves_curves_aa_off(self, qapp):
        canvas = self._plot(qapp)
        assert canvas._quality.aa_on is False
        curves = self._curves(canvas)
        assert curves and not any(c.opts.get("antialias") for c in curves)

    def test_cursor_move_does_not_flip_aa(self, qapp, monkeypatch):
        """Strategy A: hovering the cursor never flips curve AA."""
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True

        canvas.set_cursor_visible(True)
        handle = canvas.axes_list[0]
        for i in range(10):
            canvas._cursor.last_t = 0
            point = _viewport_point_for_data(canvas, handle, 0.1 + 0.05 * i)
            assert canvas._handle_cursor_mouse_move(
                _FakeMove(point.x(), point.y())
            ) is True

        assert canvas._quality.aa_on is True
        assert all(c.opts.get("antialias") for c in self._curves(canvas))

    @staticmethod
    def _set_budgets(canvas, on, off):
        """Pin BOTH budget pairs (overlay + subplot) to the same window so a
        density test is independent of which mode branch the gate takes; an
        individual test then flips ``canvas._overlay_mode`` to exercise the
        sum-vs-max metric split deliberately."""
        canvas._AA_OVERLAY_SEGMENT_ON = on
        canvas._AA_OVERLAY_SEGMENT_OFF = off
        canvas._AA_SUBPLOT_SEGMENT_ON = on
        canvas._AA_SUBPLOT_SEGMENT_OFF = off
        canvas._AA_SEGMENT_ON = on
        canvas._AA_SEGMENT_OFF = off

    def test_density_gate_blocks_dense_curves(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        self._set_budgets(canvas, 1, 2)
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is False

    def test_density_gate_uses_hysteresis_window(self, qapp, monkeypatch):
        canvas = self._plot(qapp)
        self._set_budgets(canvas, 4, 6)
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_FakeCurveData(5)]
        )

        # Seed past the cold-start: a value strictly inside the (ON, OFF]
        # dead band holds whatever the previous decision was.
        canvas._quality.density_seeded = True
        canvas._quality.density_allowed = False
        assert canvas._quality._idle_aa_density_ok() is False

        canvas._quality.density_allowed = True
        assert canvas._quality._idle_aa_density_ok() is True

        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_FakeCurveData(7)]
        )
        assert canvas._quality._idle_aa_density_ok() is False
        assert canvas._quality.density_allowed is False

    def test_overlay_metric_is_sum_across_all_curves(self, qapp, monkeypatch):
        """Correction 1 (2026-05-31): in OVERLAY mode the metric is the SUM
        of drawn points across ALL curves — the aux ViewBoxes fully overlap
        at one full-plot rect, so a single repaint re-rasterizes them as one
        region. Three 5-pt curves (even on DISTINCT fake VBs, mirroring the
        real distinct-but-overlapping aux ViewBoxes) → metric 15, not 5."""
        canvas = self._plot(qapp, mode="overlay")
        canvas._overlay_mode = True
        self._set_budgets(canvas, 8, 10)
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items",
            lambda: [_FakeCurveData(5) for _ in range(3)],
        )
        # Sum = 15 > OFF(10) on the cold-start seed → rejected, proving the
        # metric is the sum (a per-VB MAX would have been 5 → allowed).
        canvas._quality.density_seeded = False
        assert canvas._quality._idle_aa_density_ok() is False

    def test_subplot_metric_is_max_over_rows(self, qapp, monkeypatch):
        """Correction 1: in SUBPLOT mode the metric is the MAX over rows of
        that row's drawn points (disjoint dirty rects). 5 separate 5-pt
        curves → 5, well under budget — single curves at any width still get
        AA. Same fake-curve set that overlay would score as a 25-pt sum."""
        canvas = self._plot(qapp)
        canvas._overlay_mode = False
        self._set_budgets(canvas, 8, 10)
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items",
            lambda: [_FakeCurveData(5) for _ in range(5)],
        )
        canvas._quality.density_seeded = False
        assert canvas._quality._idle_aa_density_ok() is True

    def test_single_subplot_curve_6000_passes_on_first_decision(
        self, qapp, monkeypatch,
    ):
        """Correction 3: a single ~6000-pt subplot curve (maximized / 4K
        window) is under the GENEROUS subplot OFF budget, so the FIRST
        decision seeds True instead of sticking False in the dead band. Uses
        the production defaults — does NOT override the constants."""
        canvas = self._plot(qapp)
        canvas._overlay_mode = False
        # Subplot budget must clear a 4K single curve (~7700-pt envelope).
        assert canvas._AA_SUBPLOT_SEGMENT_OFF >= 7700, (
            "subplot OFF must cover a 4K maximized single curve (~7700 pts)"
        )
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_FakeCurveData(6000)]
        )
        canvas._quality.density_seeded = False
        canvas._quality.density_allowed = False
        assert canvas._quality._idle_aa_density_ok() is True, (
            "first decision must seed via the OFF threshold, not stick False"
        )

    def test_dense_overlay_gates_off_on_production_budget(self, qapp, monkeypatch):
        """Correction 3: a dense overlay (5 curves × ~3000 envelope pts =
        sum 15000, measured ≈ +69 ms AA-on) must resolve to AA-off under the
        PRODUCTION overlay budget — the original 12000/16000 single budget
        would have ALLOWED it. Uses the real overlay constants."""
        canvas = self._plot(qapp, mode="overlay")
        canvas._overlay_mode = True
        # sum 15000 must exceed the production overlay OFF budget.
        assert 5 * 3000 > canvas._AA_OVERLAY_SEGMENT_OFF, (
            "overlay OFF budget too high — the reported-slow dense overlay "
            "(5×3000 ≈ +69 ms) would still be allowed"
        )
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items",
            lambda: [_FakeCurveData(3000) for _ in range(5)],
        )
        canvas._quality.density_seeded = False
        canvas._quality.density_allowed = False
        assert canvas._quality._idle_aa_density_ok() is False, (
            "dense overlay (sum 15000) must gate AA off on the production "
            "overlay budget"
        )

    def test_light_overlay_within_budget_enables(self, qapp, monkeypatch):
        """Correction 3: a light 2-curve overlay (sum 6000 ≈ +16 ms AA-on)
        stays affordable and gets AA under the production overlay budget."""
        canvas = self._plot(qapp, mode="overlay")
        canvas._overlay_mode = True
        # A 2-curve overlay at the ON budget point is the affordable case.
        n_each = canvas._AA_OVERLAY_SEGMENT_ON // 2  # sum == ON → allowed
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items",
            lambda: [_FakeCurveData(n_each) for _ in range(2)],
        )
        canvas._quality.density_seeded = False
        canvas._quality.density_allowed = False
        assert canvas._quality._idle_aa_density_ok() is True

    def test_overlay_on_off_hysteresis_do_not_flap(self, qapp, monkeypatch):
        """Correction 3: overlay ON != OFF, so a sum parked between them
        holds the previous decision (no per-frame flapping)."""
        canvas = self._plot(qapp, mode="overlay")
        canvas._overlay_mode = True
        assert canvas._AA_OVERLAY_SEGMENT_ON < canvas._AA_OVERLAY_SEGMENT_OFF
        mid = (
            canvas._AA_OVERLAY_SEGMENT_ON + canvas._AA_OVERLAY_SEGMENT_OFF
        ) // 2
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_FakeCurveData(mid)]
        )
        canvas._quality.density_seeded = True

        canvas._quality.density_allowed = True
        assert canvas._quality._idle_aa_density_ok() is True
        assert canvas._quality._idle_aa_density_ok() is True  # stable, no flap

        canvas._quality.density_allowed = False
        assert canvas._quality._idle_aa_density_ok() is False
        assert canvas._quality._idle_aa_density_ok() is False

    def test_subplot_budget_more_generous_than_overlay(self, qapp):
        """Correction 3: the subplot budget (cached, cheap) must be strictly
        more generous than the tight overlay (uncached) budget, or subplot
        single-row data would be starved by the overlay gate."""
        canvas = self._plot(qapp)
        assert canvas._AA_SUBPLOT_SEGMENT_ON > canvas._AA_OVERLAY_SEGMENT_ON
        assert canvas._AA_SUBPLOT_SEGMENT_OFF > canvas._AA_OVERLAY_SEGMENT_OFF

    def test_density_gate_fails_closed_when_curve_data_unreadable(
        self, qapp, monkeypatch,
    ):
        canvas = self._plot(qapp)
        canvas._quality.density_seeded = True
        canvas._quality.density_allowed = True
        monkeypatch.setattr(
            canvas._quality, "_collect_curve_items", lambda: [_BrokenCurveData()]
        )

        assert canvas._quality._idle_aa_density_ok() is False
        assert canvas._quality.density_allowed is False

    # -- ink-sum AA gate (spec §4.2), replacing the old hard
    # `_frame_ink_high` block with a summed-ink hysteresis gate ANDed with
    # the point-count gate above ---------------------------------------

    def test_ink_aa_gate_constants_stay_in_calibrated_band(self):
        """`_INK_AA_ON` / `_INK_AA_OFF` are real-hardware calibrations (spec
        §5), not tuning knobs. Before changing either, update spec §5 AND
        re-run scripts/probe_aa_ink_budget.py on real hardware — an
        offscreen suite cannot measure paint cost. The band fences the
        order of magnitude the smooth-vs-oscillating separation (spec §3.2:
        72.7k allowed, 306k/4.1M blocked) depends on.
        """
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF, _INK_AA_ON

        assert 100_000 <= _INK_AA_ON <= 400_000
        assert 200_000 <= _INK_AA_OFF <= 600_000
        assert _INK_AA_OFF > _INK_AA_ON

    def _fabricate_line_ink(self, canvas, value, high=False):
        """Pin a fabricated ink value onto a REAL visible line.

        The ink sum walks the lines that will actually paint and looks each
        one up by composite key, so an entry parked under a key that matches
        no line is correctly ignored (a stale record from a removed channel
        must not block AA forever). Fabricating therefore has to target a
        line that exists.
        """
        canvas._line_ink_state.clear()
        target = None
        for ck, _name, _pair in canvas._channel_lines.composite_items():
            if target is None:
                target = ck
                canvas._line_ink_state[ck] = (float(value), bool(high))
            else:
                # Every OTHER line needs a record too, or it would be measured
                # on the spot and added to the sum, and the fabricated total
                # would no longer be the number the test is reasoning about.
                canvas._line_ink_state[ck] = (0.0, False)
        return target

    def test_ink_gate_rejects_frame_over_off_budget(self, qapp):
        """A frame whose summed native-AA-path ink exceeds `_INK_AA_OFF`
        must hard-fail the idle-AA gate — the direct AND partner to the
        point-count gate, not a replacement for it (the displayed point
        count here is trivially under budget)."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        canvas = self._plot(qapp)
        self._fabricate_line_ink(canvas, float(_INK_AA_OFF) + 1.0, high=True)

        assert canvas._quality._idle_aa_density_ok() is False

    def test_ink_gate_cold_start_seeds_via_off_threshold(self, qapp):
        """First-ever decision (`ink_seeded` False) seeds by comparing
        against `_INK_AA_OFF`, the same seeding rule as the point-count
        gate's `density_seeded` (mirrors
        `test_single_subplot_curve_6000_passes_on_first_decision`)."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF, _INK_AA_ON

        canvas = self._plot(qapp)
        mid = (_INK_AA_ON + _INK_AA_OFF) // 2
        self._fabricate_line_ink(canvas, float(mid))
        canvas._quality.ink_seeded = False
        canvas._quality.ink_allowed = False  # must not stick False cold

        assert canvas._quality._idle_aa_density_ok() is True, (
            "cold start must seed via the OFF threshold (mid <= OFF), not "
            "inherit the prior ink_allowed value"
        )
        assert canvas._quality.ink_seeded is True

    def test_ink_gate_hysteresis_holds_in_dead_band(self, qapp):
        """Ink parked strictly between `_INK_AA_ON` and `_INK_AA_OFF` holds
        whatever the previous decision was — same three-way shape as the
        point-count gate (mirrors
        `test_overlay_on_off_hysteresis_do_not_flap`)."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF, _INK_AA_ON

        canvas = self._plot(qapp)
        mid = (_INK_AA_ON + _INK_AA_OFF) // 2
        self._fabricate_line_ink(canvas, float(mid))
        canvas._quality.ink_seeded = True

        canvas._quality.ink_allowed = True
        assert canvas._quality._idle_aa_density_ok() is True
        assert canvas._quality._idle_aa_density_ok() is True  # stable, no flap

        canvas._quality.ink_allowed = False
        assert canvas._quality._idle_aa_density_ok() is False
        assert canvas._quality._idle_aa_density_ok() is False  # stable, no flap

    def test_ink_gate_reallows_below_on_threshold(self, qapp):
        """Below `_INK_AA_ON` the gate re-allows regardless of the prior
        decision — the recovery half of the hysteresis."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_ON

        canvas = self._plot(qapp)
        self._fabricate_line_ink(canvas, float(_INK_AA_ON) - 1.0)
        canvas._quality.ink_seeded = True
        canvas._quality.ink_allowed = False

        assert canvas._quality._idle_aa_density_ok() is True

    @pytest.mark.crc_dense_discrete_policy
    def test_ink_gate_excludes_raster_covered_line_from_sum(
        self, qapp, monkeypatch,
    ):
        """A dense_discrete line whose raster entry has SETTLED (green,
        `_raster_covered_curve_items`) must not count toward the summed
        ink — its paint cost was already replaced by the raster upgrade, so
        an arbitrarily large recorded demand on that line must not keep
        blocking AA for the rest of the frame (spec §4.2). Reuses the
        production dense_discrete + smooth mix already covered end-to-end by
        `test_dense_discrete_idle_aa_is_blocked_below_display_budget` /
        `test_quality_status_reports_dense_overlay_gate`-adjacent fixtures."""
        from PyQt5.QtCore import QCoreApplication, Qt
        from PyQt5.QtWidgets import QApplication
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        n = 5_727
        t_dense = np.arange(n, dtype=np.float64) / 100.0
        dense_vals = (np.arange(n) % 256).astype(np.float64)
        t_smooth = np.linspace(0.0, 57.26, 2_000)
        smooth_vals = np.sin(t_smooth)
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(
            [
                ("EPS_CRC1", True, t_dense, dense_vals, "#16a34a", "", "mixed-ink"),
                ("smooth", True, t_smooth, smooth_vals, "#2563eb", "", "mixed-ink"),
            ],
            mode="subplot",
        )
        QCoreApplication.processEvents()
        canvas._flush_pending_refresh()
        # Settle the dense raster so EPS_CRC1's curve enters the covered set.
        canvas._dense_raster.flush_pending(canvas._interaction_generation)
        assert canvas._dense_raster.entry_for("EPS_CRC1") is not None
        assert any(
            p.strategy == "dense_discrete"
            for p in canvas._channel_render_profiles.values()
        )
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )

        smooth_state = canvas._line_ink_state.get("smooth")
        assert smooth_state is not None
        assert smooth_state[0] <= _INK_AA_OFF, (
            "fixture premise: the uncovered smooth line must itself be "
            "affordable so the covered line is what the test isolates"
        )
        # Fabricate a wildly high ink demand on the now raster-covered dense
        # line: if the gate summed it in, this alone would block AA for the
        # whole frame no matter how cheap the smooth line is.
        canvas._line_ink_state["EPS_CRC1"] = (10.0 * float(_INK_AA_OFF), True)
        canvas._quality.ink_seeded = False

        assert canvas._quality._idle_aa_density_ok() is True

    def test_export_aa_affordable_false_when_frame_ink_over_budget(self, qapp):
        """`_export_aa_affordable` applies the same ink ceiling as the idle
        gate (one-shot, no hysteresis) — fixes the copy/export freeze on a
        high-ink geometry the point-count metric alone missed."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_OFF

        canvas = self._plot(qapp)
        self._fabricate_line_ink(canvas, float(_INK_AA_OFF) + 1.0, high=True)

        assert canvas._quality._export_aa_affordable() is False

    def test_export_aa_affordable_true_for_smooth_low_ink_real_fixture(
        self, qapp,
    ):
        """Regression guard: a real (not fabricated) smooth multi-channel
        fixture — the spec's accepted-behavior control — must stay
        affordable. Reads the ink the renderer actually recorded, it is not
        overridden."""
        from mf4_analyzer.ui.pg_canvas.renderer import _INK_AA_ON

        canvas = self._plot(qapp)
        canvas._flush_pending_refresh()
        total_ink = sum(
            state[0] for state in canvas._line_ink_state.values()
        )
        assert total_ink <= _INK_AA_ON, (
            "fixture premise: the smooth multi-channel control must be well "
            "under the AA ceiling for this to be a meaningful regression "
            f"guard (got {total_ink})"
        )

        assert canvas._quality._export_aa_affordable() is True

    def test_resize_event_rearms_idle_timer(self, qapp):
        """Fix C: a resize debounces a settle pass; once the settle timer
        fires it recomputes the envelope and re-arms the idle-AA timer so
        AA recovers at the new width. The 40 ms debounce is driven
        directly (QTimer-slot-called-directly harness convention)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = self._plot(qapp)
        canvas._quality.timer.stop()
        assert not canvas._quality.timer.isActive()

        canvas.resize(900, 500)
        QCoreApplication.processEvents()
        # resizeEvent arms the debounce, not the idle timer directly.
        assert canvas._resize_settle_timer.isActive(), (
            "resize must arm the settle debounce"
        )

        # Fire the debounce slot as the live timer eventually would.
        canvas._on_resize_settled()
        assert canvas._quality.timer.isActive(), (
            "settle pass must re-arm the idle-AA timer for the new width"
        )

    def test_resize_event_reseeds_density_cold_start(self, qapp):
        """Fix C: after a resize the density decision is re-seeded so a
        new (wider) envelope re-enters the OFF-threshold seeding path."""
        from PyQt5.QtCore import QCoreApplication

        canvas = self._plot(qapp)
        canvas._quality.density_seeded = True

        canvas.resize(900, 500)
        QCoreApplication.processEvents()

        assert canvas._quality.density_seeded is False

    def test_default_line_width_is_1_5(self, qapp):
        """Co-tuned with idle AA to soften the AA-off/on visual jump."""
        canvas = _pg_canvas(qapp)
        assert canvas._overlay_axes.default_lw == 1.5

    def test_grab_preserves_idle_aa_on_state(self, qapp, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        canvas = self._plot(qapp)
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        curves = self._curves(canvas)
        assert all(c.opts.get("antialias") for c in curves)

        pix = canvas.grab_pixmap(scale=1.0)
        assert not pix.isNull()
        assert all(c.opts.get("antialias") for c in curves)
        assert canvas._quality.aa_on is True

    def test_idle_aa_subplot_sets_device_coordinate_cache(self, qapp, monkeypatch):
        """Fix D (Correction 2, 2026-05-31): in SUBPLOT mode (disjoint rows)
        idle AA also enables DeviceCoordinateCache so hover / draw_idle blits
        the cached bitmap instead of re-rasterizing — measured 5×6000 subplot
        AA-on 25.3 ms → 0.86 ms cached. Subplot rows do not overlap, so the
        cache pays off (unlike overlay)."""
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication, QGraphicsItem

        canvas = self._plot(qapp, mode="subplot")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        curves = self._curves(canvas)
        assert curves
        # Pre-condition: AA-off interaction state caches nothing.
        assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves)

        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True
        assert all(
            c.cacheMode() == QGraphicsItem.DeviceCoordinateCache for c in curves
        ), "subplot idle AA must enable DeviceCoordinateCache on every curve"

    def test_idle_aa_overlay_does_not_set_device_cache(self, qapp, monkeypatch):
        """Fix D (Correction 2): in OVERLAY mode DeviceCoordinateCache gives
        no win (the aux ViewBoxes fully overlap at one full-plot rect, so N
        full-size cache layers must alpha-composite every frame — measured
        slightly WORSE). So overlay idle AA must NOT set the device cache; it
        relies on the tight density budget instead. Curves stay NoCache even
        though AA is on."""
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication, QGraphicsItem

        canvas = self._plot(qapp, mode="overlay")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        curves = self._curves(canvas)
        assert curves
        assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves)

        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True
        assert all(c.opts.get("antialias") for c in curves), (
            "overlay idle AA must still flip antialias on"
        )
        assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves), (
            "overlay idle AA must NOT set DeviceCoordinateCache (no win on "
            "fully-overlapping aux ViewBoxes)"
        )

    def test_disable_interactive_quality_clears_device_cache_subplot(
        self, qapp, monkeypatch,
    ):
        """Fix D: any range/geometry change funnels through
        disable_interactive_quality, which MUST invalidate the subplot cache
        (NoCache) or pan/zoom would smear the stale bitmap."""
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication, QGraphicsItem

        canvas = self._plot(qapp, mode="subplot")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        curves = self._curves(canvas)
        assert all(
            c.cacheMode() == QGraphicsItem.DeviceCoordinateCache for c in curves
        )

        canvas.disable_interactive_quality()
        assert canvas._quality.aa_on is False
        assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves), (
            "disable_interactive_quality must clear the device cache"
        )

    def test_disable_interactive_quality_noop_cache_in_overlay(
        self, qapp, monkeypatch,
    ):
        """Fix D (Correction 2): disable sets NoCache UNCONDITIONALLY in both
        modes. Overlay never set the cache, so this is a cheap no-op that
        still guarantees no stale cache survives a mode swap."""
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication, QGraphicsItem

        canvas = self._plot(qapp, mode="overlay")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        curves = self._curves(canvas)
        assert canvas._quality.aa_on is True

        canvas.disable_interactive_quality()
        assert canvas._quality.aa_on is False
        assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves)

    def test_xrange_change_clears_device_cache_subplot(self, qapp, monkeypatch):
        """Fix D end-to-end wiring: a real range mutation drops both AA
        and the subplot device cache via the existing _on_xrange_changed →
        disable_interactive_quality chokepoint."""
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication, QGraphicsItem

        canvas = self._plot(qapp, mode="subplot")
        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )
        canvas.try_enable_idle_quality()
        curves = self._curves(canvas)
        assert all(
            c.cacheMode() == QGraphicsItem.DeviceCoordinateCache for c in curves
        )

        canvas.set_xlim(0.2, 0.8)
        assert canvas._quality.aa_on is False
        assert all(c.cacheMode() == QGraphicsItem.NoCache for c in curves)


class _FakeFrameClock:
    """Deterministic ``perf_counter`` stand-in for the paint timer.

    Every call advances by a FIXED step, so the hook's ``t1 - t0`` is exactly
    ``step`` no matter how many frames Qt decides to paint — the measurement
    under test never depends on real render speed (which offscreen Qt cannot
    reproduce anyway).
    """

    def __init__(self, step_seconds: float):
        self.step = float(step_seconds)
        self.now = 0.0

    def __call__(self) -> float:
        self.now += self.step
        return self.now


class TestAaBackstopLatch:
    """Measured-frame backstop + view-signature latch (spec §4.4).

    Everything upstream of this (ink downsample, AA ink gate, raster
    admission) is a PREDICTION. This layer is the one that measures what
    actually happened: if an AA frame really did cost seconds, the view
    signature that produced it is blacklisted so the same configuration never
    pays that frame twice, and any change to the view re-arms automatically.

    The timing SOURCE is stubbed in every test here. An offscreen suite cannot
    reproduce real paint cost (CLAUDE.md Gotchas), so the contract under test
    is the LATCH LOGIC and its wiring, never a wall-clock threshold.
    """

    def _plot(self, qapp, *, mode="subplot"):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode=mode)
        QCoreApplication.processEvents()
        return canvas

    def _curves(self, canvas):
        import pyqtgraph as pg

        return [
            it for it in canvas._glw.scene().items()
            if isinstance(it, pg.PlotCurveItem)
        ]

    def _hands_off(self, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )

    def _settle(self, qapp):
        """Drain the deferred (out-of-paint) half of a backstop trip."""
        from PyQt5.QtCore import QCoreApplication

        QCoreApplication.processEvents()
        QCoreApplication.processEvents()

    # -- constants ------------------------------------------------------

    def test_backstop_constants_stay_in_calibrated_band(self):
        """Both thresholds are real-hardware calibrations, not knobs (spec §5).

        ``_BACKSTOP_FIRST_AA_MS`` must stay ABOVE the smooth control's measured
        474 ms first AA frame (which includes cache construction and is
        today's accepted behavior), and below the "this is an incident" line.
        ``_BACKSTOP_STEADY_AA_MS`` must stay above the smooth control's 240 ms
        steady AA frame — 240 ms is explicitly allowed by the spec — while
        staying far below the seconds-scale frames the backstop exists for.
        """
        from mf4_analyzer.ui.pg_canvas.quality import (
            _BACKSTOP_BLACKLIST_MAX,
            _BACKSTOP_FIRST_AA_MS,
            _BACKSTOP_STEADY_AA_MS,
            _BACKSTOP_STEADY_EMA_ALPHA,
        )

        assert 474.0 < _BACKSTOP_FIRST_AA_MS <= 2_000.0
        assert 240.0 < _BACKSTOP_STEADY_AA_MS <= 500.0
        assert _BACKSTOP_STEADY_AA_MS < _BACKSTOP_FIRST_AA_MS
        assert _BACKSTOP_BLACKLIST_MAX == 32
        assert 0.0 < _BACKSTOP_STEADY_EMA_ALPHA <= 1.0

    # -- paint-timer wiring ---------------------------------------------

    def test_paint_timer_is_installed_as_a_class_swap_and_is_idempotent(
        self, qapp,
    ):
        """Qt dispatches ``paintEvent`` from C++ and only reaches Python when
        the method is overridden AT CLASS LEVEL (``_perf_probe`` docstring:
        an instance attribute or a viewport subclass is never called). So the
        timer has to be a ``__class__`` swap, and installing twice must not
        stack a second wrapper.
        """
        from mf4_analyzer.ui.pg_canvas import quality as quality_mod
        from mf4_analyzer.ui.pg_canvas.viewbox import (
            _WheelDeltaGraphicsLayoutWidget,
        )

        canvas = self._plot(qapp)
        glw = canvas._glw

        assert type(glw) is not _WheelDeltaGraphicsLayoutWidget
        assert isinstance(glw, _WheelDeltaGraphicsLayoutWidget)
        assert "paintEvent" in vars(type(glw))

        installed_class = type(glw)
        assert quality_mod.install_frame_paint_timer(canvas) is False
        assert type(glw) is installed_class

    def test_paint_timer_install_failure_logs_warning(self, qapp, monkeypatch, caplog):
        """B1: a failed first install must log, not silently drop the backstop."""
        import logging

        from mf4_analyzer.ui.pg_canvas.canvas import TimeDomainCanvasPG
        from PyQt5.QtCore import QCoreApplication

        monkeypatch.setattr(
            "mf4_analyzer.ui.pg_canvas.canvas.install_frame_paint_timer",
            lambda _canvas: False,
        )
        caplog.set_level(logging.WARNING, logger="mf4_analyzer.ui.pg_canvas.canvas")
        canvas = TimeDomainCanvasPG()
        canvas.resize(640, 360)
        canvas.show()
        QCoreApplication.processEvents()
        assert any(
            "AA frame-paint backstop failed to install" in rec.message
            for rec in caplog.records
        )

    def test_frame_paint_backstop_is_installed_on_real_canvas(
        self, qapp, monkeypatch,
    ):
        """B1 sentinel: a live canvas must have the paint-timer backstop
        wired so an armed AA frame reaches ``_note_aa_frame``."""
        from mf4_analyzer.ui.pg_canvas import quality as quality_mod
        from mf4_analyzer.ui.pg_canvas.quality import (
            _FRAME_TIMER_INSTALLED_ATTR,
            _FRAME_TIMER_OWNER_ATTR,
        )

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        glw = canvas._glw
        assert getattr(glw, _FRAME_TIMER_INSTALLED_ATTR, False) is True
        assert getattr(glw, _FRAME_TIMER_OWNER_ATTR, None) is canvas

        noted = []
        real_note = canvas._quality._note_aa_frame.__func__

        def _spy(self, frame_ms):
            noted.append(float(frame_ms))
            return real_note(self, frame_ms)

        # QualityManager routes unknown setattr onto the canvas (backref);
        # bind the spy on the instance dict directly so paintEvent sees it.
        object.__setattr__(canvas._quality, "_note_aa_frame",
                           _spy.__get__(canvas._quality, type(canvas._quality)))
        monkeypatch.setattr(
            quality_mod, "perf_counter", _FakeFrameClock(0.012),
        )
        canvas.try_enable_idle_quality()
        assert canvas._aa_backstop_armed is True
        self._paint_one_frame(canvas)
        assert len(noted) == 1
        assert noted[0] == pytest.approx(12.0)

    def _paint_one_frame(self, canvas):
        """Make Qt actually dispatch a paint to the swapped class.

        Measured under ``QT_QPA_PLATFORM=offscreen``: ``repaint()`` delivers
        nothing at all and ``_glw.update()`` delivers only the FIRST time
        (the view-level update does not re-dirty an already-clean viewport),
        while dirtying the viewport delivers on every call. This is a harness
        detail of the offscreen platform, not of the timer — the frames it
        produces travel the same C++ virtual dispatch as production ones.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas._glw.viewport().update()
        QCoreApplication.processEvents()

    def test_real_paint_event_records_frame_time_on_the_canvas(
        self, qapp, monkeypatch,
    ):
        """End-to-end: a Qt-dispatched frame writes the plain float attribute."""
        from mf4_analyzer.ui.pg_canvas import quality as quality_mod

        canvas = self._plot(qapp)
        canvas._last_frame_paint_ms = 0.0
        monkeypatch.setattr(
            quality_mod, "perf_counter", _FakeFrameClock(0.007),
        )

        self._paint_one_frame(canvas)

        assert canvas._last_frame_paint_ms == pytest.approx(7.0)

    def test_real_paint_event_feeds_the_latch_only_while_armed(
        self, qapp, monkeypatch,
    ):
        """The armed flag is the pairing token: frames painted while AA is OFF
        are never offered to the latch at all, so an interleaved non-AA frame
        can never be mistaken for "the first AA frame"."""
        from mf4_analyzer.ui.pg_canvas import quality as quality_mod

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        # 1.5 s per frame — way over the first-frame ceiling.
        monkeypatch.setattr(
            quality_mod, "perf_counter", _FakeFrameClock(1.5),
        )

        # AA off => not armed => a catastrophic frame changes nothing.
        assert canvas._aa_backstop_armed is False
        self._paint_one_frame(canvas)
        assert canvas._last_frame_paint_ms == pytest.approx(1500.0)
        assert canvas._quality.aa_backstop_blacklist == {}
        assert canvas._quality.aa_epoch_frames == 0

        # Now arm it by really enabling idle AA, and paint one more frame.
        canvas.try_enable_idle_quality()
        assert canvas._quality.aa_on is True
        assert canvas._aa_backstop_armed is True
        self._paint_one_frame(canvas)
        self._settle(qapp)

        assert canvas._quality.aa_on is False
        assert len(canvas._quality.aa_backstop_blacklist) == 1

    # -- first-frame latch ----------------------------------------------

    def test_first_aa_frame_over_budget_latches_and_blacklists_signature(
        self, qapp, monkeypatch,
    ):
        """Spec §4.4 core: one bad frame per signature, then never again."""
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        assert quality.aa_on is True
        signature = quality.aa_backstop_signature
        assert signature is not None

        quality._note_aa_frame(3_500.0)

        # Blacklisting is synchronous (pure Python, safe inside paintEvent);
        # only the scene mutation is deferred out of the paint.
        assert signature in quality.aa_backstop_blacklist
        assert canvas._aa_backstop_armed is False
        assert quality.backstop_timer.isActive() is True
        self._settle(qapp)
        assert quality.aa_on is False
        assert not any(c.opts.get("antialias") for c in self._curves(canvas))

        # Same view => AA is refused, no second bad frame.
        canvas.try_enable_idle_quality()
        assert quality.aa_on is False
        assert canvas._quality._idle_quality_allowed() is False

    def test_quality_status_stays_readable_after_a_latch(
        self, qapp, monkeypatch,
    ):
        """After the latch the chart quality dot must still resolve.

        AA is off and no raster covers these smooth curves, so the honest
        reader-facing state is RED ("抗锯齿未激活"); YELLOW is also acceptable
        because a queued idle/refresh pass legitimately reports "waiting".
        What is NOT acceptable is an exception from the status walk.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)

        canvas.try_enable_idle_quality()
        canvas._quality._note_aa_frame(9_000.0)
        self._settle(qapp)

        status = canvas.quality_status()
        assert status["state"] in {"red", "yellow"}
        assert isinstance(status["tooltip"], str) and status["tooltip"]

    # -- re-arming -------------------------------------------------------

    def test_changed_xlim_signature_rearms_the_gate(self, qapp, monkeypatch):
        """A different view is a different prediction: the latch must not
        leak into a window the bad frame was never measured on."""
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        quality._note_aa_frame(4_000.0)
        self._settle(qapp)
        latched = quality.aa_backstop_signature
        assert quality.aa_on is False

        canvas.set_xlim(0.15, 0.45)
        assert quality._view_signature() != latched

        canvas.try_enable_idle_quality()
        assert quality.aa_on is True

    def test_changed_visible_channel_set_rearms_the_gate(
        self, qapp, monkeypatch,
    ):
        """The signature carries the visible-channel fingerprint, so hiding a
        curve (显示原始/显示滤波后) re-arms even at an unchanged xlim."""
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        quality._note_aa_frame(4_000.0)
        self._settle(qapp)
        latched = quality.aa_backstop_signature
        canvas.try_enable_idle_quality()
        assert quality.aa_on is False, "precondition: same signature stays latched"

        _axis, line = canvas._channel_lines["speed"]
        line.plot_data_item.setVisible(False)
        assert quality._view_signature() != latched

        canvas.try_enable_idle_quality()
        assert quality.aa_on is True

    def test_rebuild_resets_epoch_state_but_keeps_the_blacklist(
        self, qapp, monkeypatch,
    ):
        """A rebuild does not change the fact that THIS view geometry cannot
        afford vector AA, so the blacklist survives it. The per-epoch counters
        do not — they belong to the AA session that just ended.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        quality._note_aa_frame(6_000.0)
        self._settle(qapp)
        assert len(quality.aa_backstop_blacklist) == 1

        quality.reset_for_rebuild()

        assert len(quality.aa_backstop_blacklist) == 1
        assert quality.aa_epoch_frames == 0
        assert quality.aa_frame_ema is None
        assert quality.aa_backstop_signature is None
        assert canvas._aa_backstop_armed is False

    # -- steady-state EMA -------------------------------------------------

    def test_steady_aa_frame_ema_over_budget_latches(self, qapp, monkeypatch):
        """Post-first frames feed an EMA, and crossing the steady ceiling gets
        the identical treatment: AA off + signature blacklisted.

        The EMA coefficient is pinned here, not just the outcome: with
        alpha = 0.5 the sequence 5 / 100 / 500 ms lands on
        0.5*500 + 0.5*100 = 300 ms, over the 250 ms ceiling.
        """
        from mf4_analyzer.ui.pg_canvas.quality import _BACKSTOP_STEADY_AA_MS

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        signature = quality.aa_backstop_signature

        quality._note_aa_frame(5.0)      # first frame, far under the ceiling
        quality._note_aa_frame(100.0)    # seeds the EMA
        assert quality.aa_frame_ema == pytest.approx(100.0)
        assert quality.aa_backstop_blacklist == {}

        quality._note_aa_frame(500.0)
        assert quality.aa_frame_ema == pytest.approx(300.0)
        assert quality.aa_frame_ema > _BACKSTOP_STEADY_AA_MS
        assert signature in quality.aa_backstop_blacklist

        self._settle(qapp)
        assert quality.aa_on is False

    def test_single_mild_outlier_does_not_latch(self, qapp, monkeypatch):
        """Why an EMA and not a per-frame comparison: one mildly slow frame
        (a hover repaint landing on a cold cache) must be absorbed, or the
        latch would fire on noise. 5 / 100 / 300 ms averages to 200 ms.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        quality._note_aa_frame(5.0)
        quality._note_aa_frame(100.0)
        quality._note_aa_frame(300.0)

        assert quality.aa_frame_ema == pytest.approx(200.0)
        assert quality.aa_backstop_blacklist == {}
        assert quality.aa_on is True
        assert canvas._aa_backstop_armed is True

    # -- zero behavior change on healthy frames ---------------------------

    def test_normal_frames_never_latch(self, qapp, monkeypatch):
        """The healthy path must be untouched: 5 ms frames, forever."""
        from mf4_analyzer.ui.pg_canvas.quality import _BACKSTOP_STEADY_AA_MS

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        assert quality.aa_on is True
        for _ in range(200):
            quality._note_aa_frame(5.0)
        assert quality.aa_frame_ema == pytest.approx(5.0)
        self._settle(qapp)

        assert quality.aa_backstop_blacklist == {}
        assert quality.aa_on is True
        assert canvas._aa_backstop_armed is True
        # The settle above paints REAL (sub-millisecond, offscreen) frames,
        # which are measured too — that is the point of a resident timer — so
        # the EMA moves. What must hold is that it stays far under the ceiling.
        assert quality.aa_frame_ema < _BACKSTOP_STEADY_AA_MS
        assert all(c.opts.get("antialias") for c in self._curves(canvas))
        assert canvas.quality_status()["state"] == "green"

    # -- bounded blacklist -------------------------------------------------

    def _latch_signature(self, quality, signature):
        """Trip the latch once for a synthetic view signature.

        Opens a real AA session (so the frame goes down the first-frame
        branch, not the EMA one — these tests are about the container, not the
        thresholds) and substitutes the signature the canvas computed, which
        stands in for "the user moved to a different view".
        """
        quality._open_aa_backstop_epoch()
        quality.aa_backstop_signature = signature
        quality._note_aa_frame(5_000.0)
        assert signature in quality.aa_backstop_blacklist

    def test_blacklist_is_an_lru_capped_at_32(self, qapp, monkeypatch):
        """Unbounded state on a UI object is a leak; 32 distinct view
        signatures is far more than a user visits between rebuilds."""
        from mf4_analyzer.ui.pg_canvas.quality import _BACKSTOP_BLACKLIST_MAX

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        for index in range(_BACKSTOP_BLACKLIST_MAX):
            self._latch_signature(quality, ("sig", index))
        assert len(quality.aa_backstop_blacklist) == _BACKSTOP_BLACKLIST_MAX
        assert ("sig", 0) in quality.aa_backstop_blacklist

        self._latch_signature(quality, ("sig", _BACKSTOP_BLACKLIST_MAX))

        assert len(quality.aa_backstop_blacklist) == _BACKSTOP_BLACKLIST_MAX
        assert ("sig", 0) not in quality.aa_backstop_blacklist, (
            "the OLDEST signature must be the one evicted"
        )
        assert ("sig", 1) in quality.aa_backstop_blacklist
        assert ("sig", _BACKSTOP_BLACKLIST_MAX) in quality.aa_backstop_blacklist

    def test_blacklist_hit_refreshes_lru_recency(self, qapp, monkeypatch):
        """A signature the user keeps returning to must not be evicted by 31
        signatures they visited once."""
        from mf4_analyzer.ui.pg_canvas.quality import _BACKSTOP_BLACKLIST_MAX

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        for index in range(_BACKSTOP_BLACKLIST_MAX):
            self._latch_signature(quality, ("sig", index))

        # Re-trip the oldest signature: it becomes the most recent.
        self._latch_signature(quality, ("sig", 0))
        self._latch_signature(quality, ("sig", 999))

        assert ("sig", 0) in quality.aa_backstop_blacklist
        assert ("sig", 1) not in quality.aa_backstop_blacklist

    # -- generation discipline ---------------------------------------------

    def test_stale_trip_from_a_previous_epoch_is_ignored(
        self, qapp, monkeypatch,
    ):
        """The deferred half of a trip carries the AA epoch it was raised for
        (dense_raster's generation-property pattern). If a rebuild or a fresh
        AA session happened first, the queued disable must be a no-op instead
        of tearing AA off the CURRENT epoch.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        quality._note_aa_frame(7_000.0)
        assert quality.backstop_timer.isActive() is True

        # A new AA session starts before the queued disable is delivered.
        canvas.disable_interactive_quality()
        canvas.set_xlim(0.3, 0.7)
        canvas.try_enable_idle_quality()
        assert quality.aa_on is True
        fresh_epoch = quality.aa_backstop_epoch

        self._settle(qapp)

        assert quality.aa_on is True, (
            "a trip raised for an earlier AA epoch must not disable the new one"
        )
        assert quality.aa_backstop_epoch == fresh_epoch


class TestOverlayYSnapToGrid:
    """Snap-to-grid helper and integration tests."""

    def test_snap_y_to_divisions_round_to_nearest(self):
        """_snap_y_to_divisions 将任意 y 值四舍五入到最近的 k/N。"""
        from mf4_analyzer.ui.pg_canvases import _snap_y_to_divisions

        assert _snap_y_to_divisions(0.0, 8) == pytest.approx(0.0)
        # 0.124 is closer to 0.125 than to 0.0 (midpoint = 0.0625).
        assert _snap_y_to_divisions(0.124, 8) == pytest.approx(0.125)
        assert _snap_y_to_divisions(0.126, 8) == pytest.approx(0.125)
        assert _snap_y_to_divisions(0.5, 8) == pytest.approx(0.5)
        assert _snap_y_to_divisions(0.999, 8) == pytest.approx(1.0)
        assert _snap_y_to_divisions(1.0, 8) == pytest.approx(1.0)

    def test_snap_channel_reframes_to_nice_without_geometry(self, qapp):
        """Offscreen/零尺寸路径也应重框到 nice graticule，不崩溃。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        QCoreApplication.processEvents()
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        QCoreApplication.processEvents()

        ax = canvas.axes_list[0]
        ax.set_ylim(-300.0, 300.0)   # span = 600

        canvas._snap_overlay_channel_to_grid(ax)
        QCoreApplication.processEvents()

        lo_after, hi_after = ax.get_ylim()
        n = canvas._overlay_axes.divisions
        per_div = (hi_after - lo_after) / n
        assert abs(lo_after / per_div - round(lo_after / per_div)) < 1e-6
        assert abs(hi_after / per_div - round(hi_after / per_div)) < 1e-6
        major = ax.y_axis_item()._tickLevels[0]
        assert len(major) == n + 1
        canvas.deleteLater()

    def test_snap_none_ax_is_noop(self, qapp):
        """ax=None のとき何も起きない（クラッシュしない）。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        QCoreApplication.processEvents()
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        QCoreApplication.processEvents()

        # Must not raise.
        canvas._snap_overlay_channel_to_grid(None)
        canvas.deleteLater()

    def test_release_calls_snap_when_overlay_dragging(self, qapp, monkeypatch):
        """_handle_overlay_mouse_release は snap を呼び出す。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG
        from unittest.mock import MagicMock

        canvas = TimeDomainCanvasPG()
        QCoreApplication.processEvents()
        rows = _five_channel_rows()[:2]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        canvas.select_overlay_channel(rows[0][0])
        QCoreApplication.processEvents()
        canvas._begin_overlay_y_drag_at(start_y_px=100.0)
        canvas._overlay_axes.dragging = True
        # Synchronous snap path (no animation) keeps this a single-call
        # contract; the animated path is covered in test_overlay_grid_ticks.
        canvas._overlay_axes.snap_anim_ms = 0

        snap_calls = []
        monkeypatch.setattr(
            canvas, "_snap_overlay_channel_to_grid",
            lambda ax: snap_calls.append(ax),
        )

        event = MagicMock()
        canvas._handle_overlay_mouse_release(event)

        assert len(snap_calls) == 1, (
            f"expected 1 snap call on release, got {snap_calls}"
        )
        canvas.deleteLater()

    def test_release_does_not_snap_when_not_dragging(self, qapp, monkeypatch):
        """drag 中でない場合は snap を呼ばない。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG
        from unittest.mock import MagicMock

        canvas = TimeDomainCanvasPG()
        QCoreApplication.processEvents()
        canvas.plot_channels(_five_channel_rows()[:2], mode="overlay")
        QCoreApplication.processEvents()

        snap_calls = []
        monkeypatch.setattr(
            canvas, "_snap_overlay_channel_to_grid",
            lambda ax: snap_calls.append(ax),
        )

        event = MagicMock()
        canvas._handle_overlay_mouse_release(event)   # _overlay_dragging is False

        assert snap_calls == [], (
            f"snap should not be called when not dragging; got {snap_calls}"
        )
        canvas.deleteLater()

    def test_snap_reframes_ticks_in_real_geometry(self, qapp):
        """有效几何下，snap 后边界与显式 ticks 应回到 nice graticule。"""
        from PyQt5.QtCore import QCoreApplication
        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.resize(900, 480)
        canvas.show()
        QCoreApplication.processEvents()
        QCoreApplication.processEvents()  # double-flush for layout settle

        rows = _five_channel_rows()[:2]
        canvas.plot_channels(rows, mode="overlay")
        QCoreApplication.processEvents()

        ax = canvas.axes_list[0]
        ax.set_ylim(-273.0, 319.0)
        QCoreApplication.processEvents()

        canvas._snap_overlay_channel_to_grid(ax)
        QCoreApplication.processEvents()

        lo_after, hi_after = ax.get_ylim()
        n = canvas._overlay_axes.divisions
        per_div = (hi_after - lo_after) / n
        assert abs(lo_after / per_div - round(lo_after / per_div)) < 1e-6
        assert abs(hi_after / per_div - round(hi_after / per_div)) < 1e-6
        major = ax.y_axis_item()._tickLevels[0]
        assert [value for value, _label in major] == pytest.approx([
            lo_after + k * per_div for k in range(n + 1)
        ])
        canvas.deleteLater()


class TestTimeDomainCanvasPGSubplotUnits:
    """Subplot Y-axis labels keep channel units."""

    def _rows(self, names_units):
        t = np.linspace(0.0, 1.0, 64)
        sig = np.sin(t * 6.28)
        colors = ["#1769e0", "#e07b39", "#2bb673", "#c0392b"]
        return [
            (name, True, t, sig, colors[i % len(colors)], unit, "fid-1")
            for i, (name, unit) in enumerate(names_units)
        ]

    def test_subplot_outside_label_includes_unit(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 420)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(
            self._rows([("a", "Nm"), ("b", "deg")]), mode="subplot"
        )
        qapp.processEvents()

        labels = [h.get_ylabel() for h in canvas.axes_list]
        assert any("Nm" in label for label in labels), labels
        assert any("deg" in label for label in labels), labels

    def test_subplot_inside_label_includes_unit(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 420)
        canvas.show()
        qapp.processEvents()
        rows = self._rows([
            ("[tiaonorth] Rte_PA_mAtMotorTorque_xds16", "Nm"),
            ("[tiaonorth] Rte_RackPosCorrPlausi_wSteeringAngle_xds16", "deg"),
        ])
        canvas.plot_channels(rows, mode="subplot")
        qapp.processEvents()

        texts = [item.toPlainText() for item in canvas._inside_label_items]
        assert texts, "expected inside-label TextItems for long prefixed names"
        assert any("Nm" in text for text in texts), texts
        assert any("deg" in text for text in texts), texts


# ---------------------------------------------------------------------------
# Companion (filter-overlay) curves: a row carrying an 8th ``meta`` dict with
# ``companion_of`` is overlaid (dashed) on its SOURCE channel's axis/row — it
# never allocates a fresh subplot row. Toggling its visible flag just hides the
# dashed curve; the subplot count stays equal to the primary-channel count.
# ---------------------------------------------------------------------------
class TestFilterCompanionOverlay:
    def _rows_with_companion(self, *, filt_visible=True, n_sources=2):
        """Two source channels, each with one dashed filtered companion."""
        t = np.linspace(0.0, 1.0, 4_000, dtype=np.float64)
        rows = []
        palette = ["#1769e0", "#ef4444", "#00b894"]
        for i in range(n_sources):
            name = f"ch{i}"
            color = palette[i % len(palette)]
            sig = np.sin(2 * np.pi * (5 * (i + 1)) * t) + np.sin(
                2 * np.pi * 400 * t
            )
            # Primary (solid) row — 7-tuple, no meta.
            rows.append((name, True, t, sig, color, "u", "fid-1"))
            # Companion (dashed) row — 8-tuple with meta.
            filtered = np.sin(2 * np.pi * (5 * (i + 1)) * t)
            meta = {"companion_of": name, "dash": True}
            rows.append((
                f"{name} (LP 50Hz)", filt_visible, t, filtered, color,
                "u", "fid-1", meta,
            ))
        return rows

    def _companion_pdi(self, canvas, source_name):
        """Return the dashed companion PlotDataItem for ``source_name``.

        ``_companion_names`` is keyed by the COMPOSITE (data_id, name) identity
        key (multi-file same-name decouple), so membership is tested against the
        composite key while the human-readable display name is matched against
        ``source_name``.
        """
        for ck, name, (_ax, line) in canvas._channel_lines.composite_items():
            if ck in canvas._companion_names and name.startswith(source_name):
                return line.plot_data_item
        return None

    def _rows_big_primary_tiny_companion(self, *, filt_visible=True,
                                          orig_visible=True, n_sources=2):
        """Source channels with LARGE amplitude (±5) each paired with a
        TINY-amplitude (±0.02) filtered companion — mimics a low-pass 100 Hz
        overlay on a ±2~6 wideband channel. Used to pin the shared-axis Y
        auto-range to the PRIMARY extent so the dense original is never drawn
        inside a companion-narrow Y window (满屏竖线墙卡顿真因).

        ``orig_visible`` flips the SOLID original's visibility (显示原始):
        with it off, only the dashed companion is drawn, so the shared axis
        must frame the COMPANION (no dense original → no wall risk).
        """
        t = np.linspace(0.0, 1.0, 4_000, dtype=np.float64)
        rows = []
        palette = ["#1769e0", "#ef4444", "#00b894"]
        for i in range(n_sources):
            name = f"ch{i}"
            color = palette[i % len(palette)]
            primary = 5.0 * np.sin(2 * np.pi * (5 * (i + 1)) * t)
            rows.append((name, orig_visible, t, primary, color, "u", "fid-1"))
            tiny = 0.02 * np.sin(2 * np.pi * (5 * (i + 1)) * t)
            meta = {"companion_of": name, "dash": True}
            rows.append((
                f"{name} (LP 100Hz)", filt_visible, t, tiny, color,
                "u", "fid-1", meta,
            ))
        return rows

    def _assert_overlay_ticks_follow_ylim(self, canvas, handle):
        lo, hi = handle.get_ylim()
        span = hi - lo
        assert span > 0
        n = canvas._overlay_axes.divisions
        axis = handle.y_axis_item()
        major = [value for value, _label in axis._tickLevels[0]]
        expected = [lo + span * k / n for k in range(n + 1)]
        assert major == pytest.approx(expected, abs=1e-9)

    def test_companion_axis_y_covers_primary_not_companion(self, qapp):
        """REGRESSION (滤波子图卡顿真因): when a tiny-amplitude (±0.02) dashed
        companion shares a subplot ViewBox with its LARGE (±5) source, the
        axis Y range must cover the PRIMARY extent (span ≈ 10), NOT the
        companion's ±0.02. Otherwise the dense original gets rasterized inside
        a narrow Y window as a full-height vertical-stroke wall (十几秒卡顿)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(n_sources=2),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        for i in range(2):
            src = f"ch{i}"
            handle = canvas._channel_lines[src][0]
            lo, hi = handle.get_ylim()
            span = hi - lo
            # Primary spans ~10 (±5); companion spans ~0.04 (±0.02).
            # The shared-axis Y MUST track the primary, not collapse to the
            # companion's tiny window.
            assert span > 5.0, (
                f"{src}: Y span {span:.4f} collapsed toward the tiny "
                f"companion (±0.02) instead of covering the ±5 primary"
            )
            # And it must actually contain the primary's ±5 extent.
            assert lo <= -4.5 and hi >= 4.5, (
                f"{src}: Y=[{lo:.3f},{hi:.3f}] does not contain the "
                f"±5 primary extent"
            )

    def test_companion_axis_y_autorange_disabled_pinned_to_primary(self, qapp):
        """MECHANISM guard: a companion-carrying subplot ViewBox must have its
        Y auto-range turned OFF (range pinned explicitly to the primary extent)
        so pyqtgraph can NEVER recompute Y from the tiny companion mid-build and
        paint the dense original inside a narrow Y window. A row WITHOUT a
        companion keeps Y auto-range ON (unchanged default)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        rows = self._rows_big_primary_tiny_companion(n_sources=2)
        # Append a third source with NO companion to assert it stays on auto.
        t = rows[0][2]
        rows.append(("solo", True, t, 4.0 * np.sin(2 * np.pi * 7 * t),
                     "#8b5cf6", "u", "fid-1"))
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        # Companion-carrying axes: Y auto-range OFF.
        for i in range(2):
            vb = canvas._channel_lines[f"ch{i}"][0].view_box
            assert vb.state["autoRange"][1] is False, (
                f"ch{i}: Y auto-range still ON — a companion-axis must pin Y "
                f"to the primary extent so no narrow-Y transient can paint"
            )
        # No-companion axis: Y auto-range untouched (still ON).
        solo_vb = canvas._channel_lines["solo"][0].view_box
        assert solo_vb.state["autoRange"][1] is True, (
            "solo (no companion): Y auto-range must stay ON (no behavior "
            "change for rows without a filtered overlay)"
        )

    def test_home_keeps_companion_axis_on_primary_extent(self, qapp):
        """Toolbar Home (查看全部) must NOT collapse a companion-carrying axis
        to the tiny companion: the companion shares the source ViewBox, so
        iterating it would overwrite the primary framing. Y must stay on the
        ±5 primary after Home."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(n_sources=2),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        canvas.reset_view_to_data_extents()
        QCoreApplication.processEvents()
        for i in range(2):
            lo, hi = canvas._channel_lines[f"ch{i}"][0].get_ylim()
            assert (hi - lo) > 5.0 and lo <= -4.5 and hi >= 4.5, (
                f"ch{i}: Home collapsed Y to [{lo:.3f},{hi:.3f}] (companion "
                f"overwrote primary on the shared axis)"
            )

    def test_fit_y_keeps_companion_axis_on_primary_extent(self, qapp):
        """Y 轴自适应 (fit_y_to_visible_x) must also skip companions so the
        shared axis fits the ±5 primary, not the ±0.02 dashed overlay."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(n_sources=2),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        canvas.fit_y_to_visible_x()
        QCoreApplication.processEvents()
        for i in range(2):
            lo, hi = canvas._channel_lines[f"ch{i}"][0].get_ylim()
            assert (hi - lo) > 5.0 and lo <= -4.5 and hi >= 4.5

    def test_companion_axis_y_primary_extent_when_filtered_hidden(self, qapp):
        """Even with the companion hidden at build (显示滤波后 off), the axis
        Y must still frame the primary — the pin reads the PRIMARY data, never
        the companion."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(
                n_sources=2, filt_visible=False
            ),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        for i in range(2):
            handle = canvas._channel_lines[f"ch{i}"][0]
            lo, hi = handle.get_ylim()
            assert (hi - lo) > 5.0 and lo <= -4.5 and hi >= 4.5

    def test_companion_axis_y_fits_companion_when_original_hidden(self, qapp):
        """REGRESSION (本末倒置): 显示原始 OFF + 显示滤波后 ON — only the tiny
        (±0.02) dashed companion is drawn. With NO dense original on the axis
        there is no 满屏竖线墙 risk, so the shared Y MUST fit the COMPANION
        (span ≈ 0.04) instead of staying pinned to the invisible ±5 primary
        (which buries the filtered waveform in a flat line near 0)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(
                n_sources=2, orig_visible=False, filt_visible=True
            ),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        for i in range(2):
            handle = canvas._channel_lines[f"ch{i}"][0]
            lo, hi = handle.get_ylim()
            span = hi - lo
            assert span < 1.0, (
                f"ch{i}: Y span {span:.4f} still framed the hidden ±5 primary "
                f"— the visible ±0.02 companion is buried in a flat line"
            )
            # The companion (±0.02) must actually fit inside the window.
            assert lo <= -0.02 and hi >= 0.02, (
                f"ch{i}: Y=[{lo:.4f},{hi:.4f}] does not contain the ±0.02 "
                f"companion extent"
            )

    def test_home_fits_companion_when_original_hidden(self, qapp):
        """Toolbar Home (查看全部) with 显示原始 OFF must fit the visible
        companion, not the hidden ±5 primary."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(
                n_sources=2, orig_visible=False, filt_visible=True
            ),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        canvas.reset_view_to_data_extents()
        QCoreApplication.processEvents()
        for i in range(2):
            lo, hi = canvas._channel_lines[f"ch{i}"][0].get_ylim()
            assert (hi - lo) < 1.0 and lo <= -0.02 and hi >= 0.02, (
                f"ch{i}: Home framed Y to [{lo:.4f},{hi:.4f}] — the hidden "
                f"±5 primary instead of the visible ±0.02 companion"
            )

    def test_fit_y_fits_companion_when_original_hidden(self, qapp):
        """Y 轴自适应 (fit_y_to_visible_x) with 显示原始 OFF must fit the
        visible companion, not the hidden ±5 primary."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(
                n_sources=2, orig_visible=False, filt_visible=True
            ),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        canvas.fit_y_to_visible_x()
        QCoreApplication.processEvents()
        for i in range(2):
            lo, hi = canvas._channel_lines[f"ch{i}"][0].get_ylim()
            assert (hi - lo) < 1.0 and lo <= -0.02 and hi >= 0.02

    def test_live_hide_original_refits_axis_to_companion(self, qapp):
        """Live 显示原始 toggle: built with both visible (Y on ±5 primary),
        unchecking 显示原始 must REFIT the shared axis to the now-only-visible
        ±0.02 companion; re-checking must restore the ±5 primary framing (wall
        avoidance back on now the dense original is drawn again)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(n_sources=2),
            mode="subplot",
        )
        QCoreApplication.processEvents()
        # Both visible → Y frames the ±5 primary.
        lo, hi = canvas._channel_lines["ch0"][0].get_ylim()
        assert (hi - lo) > 5.0
        # Hide originals → axis must refit to the ±0.02 companion.
        canvas.set_original_lines_visible(False)
        QCoreApplication.processEvents()
        for i in range(2):
            lo, hi = canvas._channel_lines[f"ch{i}"][0].get_ylim()
            assert (hi - lo) < 1.0 and lo <= -0.02 and hi >= 0.02, (
                f"ch{i}: hiding 显示原始 left Y on [{lo:.4f},{hi:.4f}] (the "
                f"hidden ±5 primary) instead of refitting the ±0.02 companion"
            )
        # Re-show originals → axis must restore the ±5 primary framing.
        canvas.set_original_lines_visible(True)
        QCoreApplication.processEvents()
        for i in range(2):
            lo, hi = canvas._channel_lines[f"ch{i}"][0].get_ylim()
            assert (hi - lo) > 5.0 and lo <= -4.5 and hi >= 4.5, (
                f"ch{i}: re-showing 显示原始 left Y on [{lo:.4f},{hi:.4f}] — "
                f"the dense ±5 original would paint inside a narrow Y wall"
            )

    def test_live_hide_original_repins_overlay_ticks_to_companion(self, qapp):
        """Overlay live 显示原始 toggle must repin the left-axis tick labels.

        The Y range already refits to the visible companion. The regression was
        that the overlay-specific tick labels stayed on the previous ±5 range,
        so the chart looked like the coordinate axis collapsed or disappeared.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(n_sources=2),
            mode="overlay",
        )
        QCoreApplication.processEvents()
        handle = canvas._channel_lines["ch0"][0]

        lo, hi = handle.get_ylim()
        assert (hi - lo) > 5.0
        self._assert_overlay_ticks_follow_ylim(canvas, handle)

        canvas.set_original_lines_visible(False)
        QCoreApplication.processEvents()
        lo, hi = handle.get_ylim()
        assert (hi - lo) < 1.0 and lo <= -0.02 and hi >= 0.02
        self._assert_overlay_ticks_follow_ylim(canvas, handle)

        canvas.set_original_lines_visible(True)
        QCoreApplication.processEvents()
        lo, hi = handle.get_ylim()
        assert (hi - lo) > 5.0 and lo <= -4.5 and hi >= 4.5
        self._assert_overlay_ticks_follow_ylim(canvas, handle)

    def test_overlay_drag_target_is_visible_companion_not_hidden_primary(self, qapp):
        """方案2 + 排除隐藏: in OVERLAY with 显示原始 off, the per-channel
        Alt-drag target resolved for a companion-carrying axis must be the
        VISIBLE companion, never the hidden primary that owns the axis (the
        companion shares the primary's ViewBox)."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_big_primary_tiny_companion(
                n_sources=2, orig_visible=False, filt_visible=True
            ),
            mode="overlay",
        )
        QCoreApplication.processEvents()
        for i in range(2):
            primary = f"ch{i}"
            handle = canvas._channel_lines[primary][0]
            assert canvas._overlay_channel_is_visible(primary) is False, (
                f"{primary} primary line should be hidden (显示原始 off)"
            )
            resolved = canvas._visible_channel_name_for_handle(handle)
            assert resolved is not None and resolved != primary, (
                f"drag target {resolved!r} must be the visible companion, not "
                f"the hidden primary {primary!r}"
            )
            # _companion_names is keyed by the composite (data_id, name) identity
            # key; resolve the display name to its composite key to test
            # membership.
            resolved_key = canvas._channel_lines.composite_key_for(resolved)
            assert resolved_key in canvas._companion_names

    def test_no_companion_subplot_y_unchanged(self, qapp):
        """A subplot row WITHOUT a companion keeps pyqtgraph's default Y
        auto-range (the pin only engages for companion-carrying axes); the
        single-curve extent still frames the ±5 primary."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        QCoreApplication.processEvents()
        t = np.linspace(0.0, 1.0, 4_000, dtype=np.float64)
        rows = [
            ("a", True, t, 5.0 * np.sin(2 * np.pi * 5 * t), "#1769e0", "u",
             "fid-1"),
            ("b", True, t, 3.0 * np.sin(2 * np.pi * 9 * t), "#ef4444", "u",
             "fid-1"),
        ]
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        lo, hi = canvas._channel_lines["a"][0].get_ylim()
        assert (hi - lo) > 5.0 and lo <= -4.5 and hi >= 4.5

    def test_subplot_count_equals_source_count_not_doubled(self, qapp):
        """Enabling filter overlays must NOT double the subplot rows: the
        companion renders on its source's row, so axes_list == source count."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2),
                             mode="subplot")
        qapp.processEvents()
        # 2 source channels → exactly 2 axes/rows (NOT 4).
        assert len(canvas.axes_list) == 2
        # Both companions ARE registered as curves (refresh/export pick them
        # up) but tracked separately from real channels.
        assert len(canvas._companion_names) == 2
        # _channel_lines holds 2 sources + 2 companions.
        assert len(canvas._channel_lines) == 4

    def test_companion_shares_source_axis_and_is_dashed(self, qapp):
        from PyQt5.QtCore import Qt
        from PyQt5.QtGui import QPen

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2),
                             mode="subplot")
        qapp.processEvents()
        for i in range(2):
            src = f"ch{i}"
            source_handle = canvas._channel_lines[src][0]
            comp_handle = canvas._channel_lines[f"{src} (LP 50Hz)"][0]
            # Same axis handle → same row/ViewBox, no extra subplot.
            assert comp_handle is source_handle
            # Companion pen is dashed; source pen is solid, same colour family.
            comp_pdi = self._companion_pdi(canvas, src)
            assert comp_pdi is not None
            pen = comp_pdi.opts.get("pen")
            assert isinstance(pen, QPen)
            assert pen.style() == Qt.DashLine

    def test_overlay_mode_companion_dashed_same_viewbox(self, qapp):
        from PyQt5.QtCore import Qt
        from PyQt5.QtGui import QPen

        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2),
                             mode="overlay")
        qapp.processEvents()
        # Overlay: 2 source channels → 2 aux axes (companions add no axis).
        assert len(canvas.axes_list) == 2
        assert len(canvas._companion_names) == 2
        for i in range(2):
            src = f"ch{i}"
            source_handle = canvas._channel_lines[src][0]
            comp_handle = canvas._channel_lines[f"{src} (LP 50Hz)"][0]
            assert comp_handle is source_handle
            comp_pdi = self._companion_pdi(canvas, src)
            pen = comp_pdi.opts.get("pen")
            assert isinstance(pen, QPen) and pen.style() == Qt.DashLine

    def test_uncheck_show_filtered_hides_dashed_keeps_rows(self, qapp):
        """Companion visible=False → dashed curve hidden, subplot count and
        the solid originals unchanged (cancel = just hide)."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(
            self._rows_with_companion(filt_visible=False, n_sources=2),
            mode="subplot",
        )
        qapp.processEvents()
        # Subplot count still equals source count.
        assert len(canvas.axes_list) == 2
        for i in range(2):
            src = f"ch{i}"
            comp_pdi = self._companion_pdi(canvas, src)
            assert comp_pdi is not None
            assert comp_pdi.isVisible() is False
            # The solid original is still present and visible.
            src_pdi = canvas._channel_lines[src][1].plot_data_item
            assert src_pdi.isVisible() is True

    def test_companion_excluded_from_statistics(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2),
                             mode="subplot")
        qapp.processEvents()
        stats = canvas.get_statistics()
        # Only the two source channels appear; no companion entries.
        assert set(stats) == {"ch0", "ch1"}

    def test_legacy_seven_tuple_rows_unchanged(self, qapp):
        """No meta → no companions; plain subplot layout is untouched."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(_five_channel_rows()[:3], mode="subplot")
        qapp.processEvents()
        assert len(canvas.axes_list) == 3
        assert len(canvas._companion_names) == 0

    # --- bug B: original hidden + companion visible must KEEP the axis ------
    def _rows_orig_off_filt_on(self, n_sources=2):
        """Primaries visible=False (显示原始 off), companions visible=True
        (显示滤波后 on)."""
        rows = self._rows_with_companion(filt_visible=True, n_sources=n_sources)
        out = []
        for row in rows:
            # primary rows are 7-tuples (no meta); companions are 8-tuples.
            if len(row) >= 8 and isinstance(row[7], dict):
                out.append(row)  # companion stays visible
            else:
                name, _vis, t, sig, color, unit, fid = row[:7]
                out.append((name, False, t, sig, color, unit, fid))
        return out

    def test_orig_off_filt_on_keeps_axis_per_channel_subplot(self, qapp):
        """显示原始 off + 显示滤波后 on: each channel still owns ONE axis (so
        the chart is NOT blank), the original is hidden, the dashed companion
        is visible and on the SAME axis."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_orig_off_filt_on(n_sources=2),
                             mode="subplot")
        qapp.processEvents()
        # subplot count == source count (not 0, not doubled).
        assert len(canvas.axes_list) == 2
        assert len(canvas._companion_names) == 2
        for i in range(2):
            src = f"ch{i}"
            src_pdi = canvas._channel_lines[src][1].plot_data_item
            comp_pdi = self._companion_pdi(canvas, src)
            assert src_pdi.isVisible() is False
            assert comp_pdi is not None and comp_pdi.isVisible() is True
            # companion shares the source's axis handle.
            assert canvas._channel_lines[src][0] is (
                canvas._channel_lines[f"{src} (LP 50Hz)"][0]
            )

    def test_orig_off_filt_on_keeps_axis_single_channel(self, qapp):
        """Single channel, original off + filtered on → exactly one axis, not
        blank; original hidden, companion visible."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_orig_off_filt_on(n_sources=1),
                             mode="subplot")
        qapp.processEvents()
        assert len(canvas.axes_list) == 1
        assert len(canvas._companion_names) == 1
        src_pdi = canvas._channel_lines["ch0"][1].plot_data_item
        comp_pdi = self._companion_pdi(canvas, "ch0")
        assert src_pdi.isVisible() is False
        assert comp_pdi.isVisible() is True

    def test_both_off_drops_channel_axis(self, qapp):
        """显示原始 off AND 显示滤波后 off → that channel owns no axis (nothing
        to draw, nothing to anchor)."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        rows = self._rows_with_companion(filt_visible=False, n_sources=2)
        out = []
        for row in rows:
            if len(row) >= 8 and isinstance(row[7], dict):
                out.append(row)  # companion visible=False already
            else:
                name, _vis, t, sig, color, unit, fid = row[:7]
                out.append((name, False, t, sig, color, unit, fid))
        canvas.plot_channels(out, mode="subplot")
        qapp.processEvents()
        # No channel owns an axis → blank chart is acceptable here.
        assert len(canvas.axes_list) == 0

    def test_orig_off_one_chan_filt_on_overlay(self, qapp):
        """Overlay mode (>=2 channels) with originals off + filtered on keeps
        one aux axis PER channel."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_orig_off_filt_on(n_sources=2),
                             mode="overlay")
        qapp.processEvents()
        assert len(canvas.axes_list) == 2
        for i in range(2):
            src = f"ch{i}"
            assert canvas._channel_lines[src][1].plot_data_item.isVisible() is False
            assert self._companion_pdi(canvas, src).isVisible() is True

    # --- live toggle on already-built chart (no rebuild) --------------------
    def test_live_hide_originals_keeps_axes_and_companions(self, qapp):
        """set_original_lines_visible(False) flips primaries hidden in place;
        axes and companions are untouched (no rebuild)."""
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2),
                             mode="subplot")
        qapp.processEvents()
        n = canvas.set_original_lines_visible(False)
        assert n == 2  # two primaries toggled
        assert len(canvas.axes_list) == 2  # axes survive
        for i in range(2):
            src = f"ch{i}"
            assert canvas._channel_lines[src][1].plot_data_item.isVisible() is False
            # companion still visible.
            assert self._companion_pdi(canvas, src).isVisible() is True
        # re-show restores originals.
        canvas.set_original_lines_visible(True)
        for i in range(2):
            assert canvas._channel_lines[f"ch{i}"][1].plot_data_item.isVisible() is True

    def test_live_hide_companions_keeps_axes_and_originals(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2),
                             mode="subplot")
        qapp.processEvents()
        n = canvas.set_companion_lines_visible(False)
        assert n == 2
        assert len(canvas.axes_list) == 2
        for i in range(2):
            src = f"ch{i}"
            assert self._companion_pdi(canvas, src).isVisible() is False
            assert canvas._channel_lines[src][1].plot_data_item.isVisible() is True

    def test_live_toggle_returns_zero_when_nothing_built(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        assert canvas.set_original_lines_visible(False) == 0
        assert canvas.set_companion_lines_visible(False) == 0


# ---------------------------------------------------------------------------
# 显示原始/显示滤波后 OFF: a HIDDEN curve (PlotDataItem.isVisible()==False) keeps
# its samples in channel_data. The bug was that the cursor readout and the
# pan/zoom envelope refresh both iterate by DATA presence, so a hidden original
# still appeared in the cursor pill and still got re-enveloped every pan tick
# ("游标命中隐藏曲线" + "拖动加倍曲线量"). These pin the visibility-aware paths.
# ---------------------------------------------------------------------------
class TestHiddenCurveCursorAndRefresh(TestFilterCompanionOverlay):
    def _build(self, qapp, mode="subplot"):
        canvas = _pg_canvas(qapp)
        canvas.resize(900, 600)
        canvas.show()
        qapp.processEvents()
        canvas.plot_channels(self._rows_with_companion(n_sources=2), mode=mode)
        qapp.processEvents()
        return canvas

    def test_single_cursor_html_excludes_hidden_original(self, qapp):
        """显示原始 OFF → the cursor pill must NOT list the hidden solid
        originals; only the visible dashed companions remain."""
        canvas = self._build(qapp)
        canvas.set_original_lines_visible(False)
        seen = []
        canvas._cursor.cursor_info.connect(seen.append)
        canvas._cursor._emit_single_cursor_html(0.5)
        html = seen[-1]
        # hidden originals (bare "ch0"/"ch1") are gone; companions stay.
        assert "ch0 (LP 50Hz)" in html and "ch1 (LP 50Hz)" in html
        # the solid original token "ch0=" must NOT appear (companion uses
        # "ch0 (LP 50Hz)=" so the bare-name "=" is unambiguous).
        assert "ch0=" not in html and "ch1=" not in html

    def test_single_cursor_html_excludes_hidden_companion(self, qapp):
        """显示滤波后 OFF → the hidden dashed companion drops from the pill."""
        canvas = self._build(qapp)
        canvas.set_companion_lines_visible(False)
        seen = []
        canvas._cursor.cursor_info.connect(seen.append)
        canvas._cursor._emit_single_cursor_html(0.5)
        html = seen[-1]
        assert "ch0=" in html and "ch1=" in html
        assert "(LP 50Hz)" not in html

    def test_dual_cursor_rows_exclude_hidden_original(self, qapp):
        """Dual-cursor stats rows must skip the hidden originals."""
        canvas = self._build(qapp)
        canvas.set_dual_cursor_mode(True)
        canvas.set_original_lines_visible(False)
        rows = []
        canvas._cursor.dual_cursor_rows.connect(lambda r: rows.append(r))
        canvas._cursor._ax = 0.2
        canvas._cursor._bx = 0.8
        canvas._cursor._emit_dual_cursor_html()
        emitted = rows[-1] if rows else []
        names = {r[0] for r in emitted}
        # only the visible companions appear; bare originals excluded.
        assert names == {"ch0 (LP 50Hz)", "ch1 (LP 50Hz)"}

    def test_refresh_skips_hidden_curve_no_setdata(self, qapp):
        """A hidden original must NOT be re-enveloped on a pan/zoom refresh
        (the doubled-work / 拖动加倍 root). Its PlotDataItem data stays frozen
        while hidden, even after an xlim change + flush."""
        canvas = self._build(qapp)
        src_pdi = canvas._channel_lines["ch0"][1].plot_data_item
        canvas.set_original_lines_visible(False)
        frozen_x, _ = src_pdi.getData()
        ax0 = canvas.axes_list[0]
        lo, hi = ax0.get_xlim()
        span = hi - lo
        canvas.set_xlim(lo + span * 0.4, lo + span * 0.6)
        qapp.processEvents()
        canvas._flush_pending_refresh()
        qapp.processEvents()
        now_x, _ = src_pdi.getData()
        assert np.array_equal(frozen_x, now_x), (
            "hidden original was re-enveloped during pan (should be skipped)"
        )
        # the VISIBLE companion did track the new window.
        comp = self._companion_pdi(canvas, "ch0")
        cx, _ = comp.getData()
        new_lo, new_hi = lo + span * 0.4, lo + span * 0.6
        margin = (new_hi - new_lo) * canvas._X_BUFFER_MARGIN_RATIO
        assert float(np.nanmin(cx)) <= new_lo
        assert float(np.nanmax(cx)) >= new_hi
        assert float(np.nanmax(cx)) <= new_hi + margin + 1e-6

    def test_reshow_after_pan_refreshes_to_current_window(self, qapp):
        """Re-checking 显示原始 after panning while hidden must repopulate the
        original's envelope at the CURRENT x-window (no stale data)."""
        canvas = self._build(qapp)
        canvas.set_original_lines_visible(False)
        ax0 = canvas.axes_list[0]
        lo, hi = ax0.get_xlim()
        span = hi - lo
        new_lo, new_hi = lo + span * 0.4, lo + span * 0.6
        canvas.set_xlim(new_lo, new_hi)
        qapp.processEvents()
        canvas._flush_pending_refresh()
        qapp.processEvents()
        canvas.set_original_lines_visible(True)
        qapp.processEvents()
        src_pdi = canvas._channel_lines["ch0"][1].plot_data_item
        assert src_pdi.isVisible() is True
        rx, _ = src_pdi.getData()
        # the re-shown envelope is clipped to the current window, not the full
        # 0..1 range it had before hiding.
        assert float(np.nanmin(rx)) >= new_lo - span * 0.1
        assert float(np.nanmax(rx)) <= new_hi + span * 0.1

    def test_overlay_refresh_skips_hidden_original(self, qapp):
        """Same skip in overlay mode (the 拖到加倍 symptom is worst here)."""
        canvas = self._build(qapp, mode="overlay")
        src_pdi = canvas._channel_lines["ch0"][1].plot_data_item
        canvas.set_original_lines_visible(False)
        frozen_x, _ = src_pdi.getData()
        ax0 = canvas.axes_list[0]
        lo, hi = ax0.get_xlim()
        span = hi - lo
        canvas.set_xlim(lo + span * 0.3, lo + span * 0.7)
        qapp.processEvents()
        canvas._flush_pending_refresh()
        qapp.processEvents()
        now_x, _ = src_pdi.getData()
        assert np.array_equal(frozen_x, now_x)

    def test_hiding_original_clears_device_coordinate_cache(self, qapp):
        """A hidden curve must drop its DeviceCoordinateCache so no stale
        offscreen raster pixmap keeps compositing (lesson-95 GL fingerprint).
        Mechanism guard: simulate the idle-AA cache, then hide and assert the
        curve's cache mode is NoCache."""
        from PyQt5.QtWidgets import QGraphicsItem

        canvas = self._build(qapp)
        src_pdi = canvas._channel_lines["ch0"][1].plot_data_item
        # Simulate the idle-AA pass having cached the curve.
        src_pdi.curve.setCacheMode(QGraphicsItem.DeviceCoordinateCache)
        assert src_pdi.curve.cacheMode() == QGraphicsItem.DeviceCoordinateCache
        canvas.set_original_lines_visible(False)
        assert src_pdi.curve.cacheMode() == QGraphicsItem.NoCache


# ---------------------------------------------------------------------------
# Companion-only (显示原始 OFF + 显示滤波后 ON) lag fix: a Qt.DashLine pen
# rasterizes a dense min/max-envelope zigzag several× slower than a solid pen
# on the CPU raster backend, so the dashed companion was the dominant paint
# cost in comp-only view even though displayed-point counts matched orig-only
# (实测 4×150万点 AA-off 交互式拖动单帧: comp-only 47ms vs orig-only 16ms; the
# dash IS the delta). The dash is purely a visual affordance to tell the
# companion apart from its solid source — useless when the source is hidden. So
# the companion is drawn SOLID while its original is hidden, DASHED when it is
# shown. These pin the style-sync MECHANISM (offscreen-stable; the actual paint
# delta is Windows-raster-timing-only, see the slow timing test).
# ---------------------------------------------------------------------------
class TestCompanionDashStyleSync(TestFilterCompanionOverlay):
    def _build(self, qapp, *, filt_visible=True, n_sources=2, mode="subplot"):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 600)
        canvas.show()
        QCoreApplication.processEvents()
        canvas.plot_channels(
            self._rows_with_companion(filt_visible=filt_visible,
                                      n_sources=n_sources),
            mode=mode,
        )
        QCoreApplication.processEvents()
        return canvas

    @staticmethod
    def _companion_pen_style(canvas, source_name):
        from PyQt5.QtGui import QPen

        for ck, name, (_ax, line) in canvas._channel_lines.composite_items():
            if ck in canvas._companion_names and name.startswith(source_name):
                pen = line.plot_data_item.opts.get("pen")
                return pen.style() if isinstance(pen, QPen) else None
        return None

    def test_both_visible_companion_is_dashed(self, qapp):
        """Default 全显 (原始+滤波): the companion keeps its dashed pen so it is
        visually distinguishable from the solid original."""
        from PyQt5.QtCore import Qt

        canvas = self._build(qapp)
        for i in range(2):
            assert self._companion_pen_style(canvas, f"ch{i}") == Qt.DashLine

    def test_original_hidden_companion_goes_solid(self, qapp):
        """显示原始 OFF: with no solid original to distinguish from, each
        companion drops the slow dashed pen for a solid one (the root-cause
        comp-only lag fix). MECHANISM: pen.style() == SolidLine."""
        from PyQt5.QtCore import Qt

        canvas = self._build(qapp)
        canvas.set_original_lines_visible(False)
        for i in range(2):
            assert self._companion_pen_style(canvas, f"ch{i}") == Qt.SolidLine, (
                f"ch{i} companion stayed dashed after 显示原始 OFF — the slow "
                "dash raster cost is the comp-only lag"
            )

    def test_reshow_original_restores_dash(self, qapp):
        """Re-showing 显示原始 restores the companion's dash so the two traces
        stay distinguishable again (round-trip)."""
        from PyQt5.QtCore import Qt

        canvas = self._build(qapp)
        canvas.set_original_lines_visible(False)
        for i in range(2):
            assert self._companion_pen_style(canvas, f"ch{i}") == Qt.SolidLine
        canvas.set_original_lines_visible(True)
        for i in range(2):
            assert self._companion_pen_style(canvas, f"ch{i}") == Qt.DashLine

    def test_companion_built_with_original_off_is_solid_from_first_frame(self, qapp):
        """Building straight into 显示原始 OFF + 显示滤波后 ON (a common entry
        point) draws the companion SOLID on the FIRST frame — the bind-time
        _sync_companion_dash_styles call, not only the live toggles."""
        from PyQt5.QtCore import QCoreApplication, Qt

        canvas = _pg_canvas(qapp)
        canvas.resize(1200, 600)
        canvas.show()
        QCoreApplication.processEvents()
        # originals OFF, filtered ON.
        rows = self._rows_big_primary_tiny_companion(
            filt_visible=True, orig_visible=False, n_sources=2,
        )
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        for i in range(2):
            assert self._companion_pen_style(canvas, f"ch{i}") == Qt.SolidLine

    def test_style_sync_preserves_color_and_width(self, qapp):
        """The style toggle must touch ONLY the pen style — color and width of
        the companion pen are preserved across solid↔dash flips."""
        from PyQt5.QtGui import QPen

        canvas = self._build(qapp)

        def _pen(i):
            for ck, name, (_ax, line) in canvas._channel_lines.composite_items():
                if ck in canvas._companion_names and name.startswith(f"ch{i}"):
                    p = line.plot_data_item.opts.get("pen")
                    return p if isinstance(p, QPen) else None
            return None

        before = [(_pen(i).color().name(), _pen(i).widthF()) for i in range(2)]
        canvas.set_original_lines_visible(False)  # → solid
        after = [(_pen(i).color().name(), _pen(i).widthF()) for i in range(2)]
        assert before == after, (
            f"dash→solid changed color/width: {before} -> {after}"
        )

    def test_solid_pen_load_bearing_via_predicate_neutralize(self, qapp):
        """Prove the source-visibility predicate is load-bearing: monkeypatch
        _source_original_visible to always-True (the pre-fix behavior) and the
        companion stays DASHED even with the original hidden — RED proof the
        green test is not vacuous."""
        from PyQt5.QtCore import Qt

        canvas = self._build(qapp)
        canvas._source_original_visible = lambda ck: True  # neutralize the fix
        canvas.set_original_lines_visible(False)
        # With the predicate forced True the companion keeps the slow dash.
        for i in range(2):
            assert self._companion_pen_style(canvas, f"ch{i}") == Qt.DashLine

    @pytest.mark.slow
    def test_companion_only_pan_not_slower_than_original_only(self, qapp):
        """PERF REGRESSION (Windows CPU-raster timing): a comp-only interactive
        pan frame must not be dramatically slower than an orig-only one. With
        the dashed companion the comp-only frame was ~3× slower despite an equal
        displayed-point count; the solid-when-original-hidden fix brings it back
        to parity (实测 47ms→7ms vs orig-only 16ms).

        Timed via viewport.repaint() (offscreen grab() is a cached blit ≈1ms and
        HIDES the real raster cost — see narrow-y-dense-wall-systemic-map). The
        threshold is generous (comp-only <= 1.5× orig-only) because absolute
        paint-ms is machine-dependent; the load-bearing assertion is RATIO, not
        an absolute budget. Marked slow: builds 4×~1M-point dense channels.
        """
        import time

        from PyQt5.QtCore import QCoreApplication

        from mf4_analyzer.ui.pg_canvases import TimeDomainCanvasPG

        canvas = TimeDomainCanvasPG()
        canvas.set_gpu_render(False)
        canvas.resize(1600, 700)
        canvas.show()
        QCoreApplication.processEvents()

        npts = 1_000_000
        t = np.linspace(0.0, npts / 48000.0, npts, dtype=np.float64)
        rng = np.random.default_rng(7)
        rows = []
        palette = ["#1769e0", "#ef4444", "#00b894", "#8b5cf6"]
        for i in range(4):
            name = f"Accel_{i}"
            primary = ((3.0 + i) * np.sin(2 * np.pi * (120 * (i + 1)) * t)
                       + 0.8 * rng.standard_normal(npts)).astype(np.float64)
            rows.append((name, True, t, primary, palette[i], "g", "fid-A"))
            filtered = (0.3 * np.sin(2 * np.pi * (30 * (i + 1)) * t)).astype(np.float64)
            meta = {"companion_of": name, "dash": True}
            rows.append((f"{name} (LP 100Hz)", True, t, filtered,
                         palette[i], "g", "fid-A", meta))
        canvas.plot_channels(rows, mode="subplot")
        QCoreApplication.processEvents()
        canvas._flush_pending_refresh()

        def _median_pan_repaint(n=10):
            ax = canvas._primary_xaxis_ax
            total = float(t[-1] - t[0])
            win = total * 0.30
            vp = canvas._glw.viewport()
            samples = []
            for k in range(n):
                canvas.disable_interactive_quality()  # drag → AA off
                lo = total * 0.015 * k
                ax.set_xlim(lo, lo + win)
                canvas._flush_pending_refresh()
                QCoreApplication.processEvents()
                canvas._glw.update()
                t0 = time.perf_counter()
                vp.repaint()
                samples.append((time.perf_counter() - t0) * 1000.0)
            samples.sort()
            return samples[len(samples) // 2]

        canvas.set_companion_lines_visible(False)  # orig-only
        QCoreApplication.processEvents()
        canvas._flush_pending_refresh()
        orig_only = _median_pan_repaint()

        canvas.set_companion_lines_visible(True)
        canvas.set_original_lines_visible(False)  # comp-only
        QCoreApplication.processEvents()
        canvas._flush_pending_refresh()
        comp_only = _median_pan_repaint()

        assert comp_only <= max(orig_only * 1.5, orig_only + 8.0), (
            f"comp-only pan ({comp_only:.1f}ms) is much slower than orig-only "
            f"({orig_only:.1f}ms) — the dashed-companion raster regression is back"
        )
        canvas.deleteLater()


def _test_ini_settings(tmp_path, name):
    """Return a per-item settings store for context-menu persistence tests."""
    from PyQt5.QtCore import QSettings

    return QSettings(str(tmp_path / f"{name}.ini"), QSettings.IniFormat)


def test_custom_action_registry_and_persistence(monkeypatch, tmp_path):
    from mf4_analyzer.ui.pg_canvas import context_menu as cm

    assert cm._CUSTOM_ACTION_ORDER == [
        "copy_image", "back", "forward", "export",
    ]
    assert cm._DEFAULT_CUSTOM_ACTION == "copy_image"
    assert set(cm._CUSTOM_ACTION_LABELS) == set(cm._CUSTOM_ACTION_ORDER)
    assert set(cm._CUSTOM_ACTION_ICONS) == set(cm._CUSTOM_ACTION_ORDER)

    settings = _test_ini_settings(tmp_path, "registry")
    assert cm._load_custom_action(settings) == "copy_image"
    cm._save_custom_action("back", settings)
    assert cm._load_custom_action(settings) == "back"
    settings.setValue(cm._CUSTOM_ACTION_SETTINGS_KEY, "bogus")
    assert cm._load_custom_action(settings) == "copy_image"


def test_resolve_custom_action_maps_to_handlers():
    from mf4_analyzer.ui.pg_canvas import context_menu as cm

    class _Ctl:
        def home(self): pass
        def back(self): pass
        def forward(self): pass
        def save_figure(self): pass

    ctl = _Ctl()
    va = lambda: None
    yf = lambda: None
    copy = lambda: None

    def resolve(aid):
        return cm._resolve_custom_action(
            aid, controller=ctl, view_all_handler=va,
            y_autofit_handler=yf, copy_image_handler=copy,
        )

    assert resolve("back") == ctl.back
    assert resolve("forward") == ctl.forward
    assert resolve("export") == ctl.save_figure
    assert resolve("copy_image") is copy
    assert cm._resolve_custom_action(
        "copy_image", controller=ctl, view_all_handler=va,
        y_autofit_handler=yf, copy_image_handler=None,
    ) is None


def _make_custom_button(qapp, *, copy=lambda: None, settings=None):
    from PyQt5.QtWidgets import QMenu
    from mf4_analyzer.ui.pg_canvas import context_menu as cm

    class _Ctl:
        def home(self): pass
        def back(self): pass
        def forward(self): pass
        def save_figure(self): pass

    menu = QMenu()
    btn = cm._PgCustomActionButton(
        None, menu=menu, controller=_Ctl(),
        view_all_handler=lambda: None, y_autofit_handler=lambda: None,
        copy_image_handler=copy, settings=settings,
    )
    return menu, btn


def test_custom_button_default_binding_and_objectnames(qapp, tmp_path):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QToolButton
    settings = _test_ini_settings(tmp_path, "custom-button-default")
    _menu, btn = _make_custom_button(qapp, settings=settings)
    assert btn.objectName() == "pgContextCustomActionButton"
    assert btn.findChild(QToolButton, "pgContextCustomActionMain") is not None
    assert btn.findChild(QToolButton, "pgContextCustomActionCaret") is not None
    assert btn.current_action_id() == "copy_image"
    assert btn.testAttribute(Qt.WA_TranslucentBackground)


def test_custom_button_disabled_when_handler_missing(qapp, tmp_path):
    from PyQt5.QtWidgets import QToolButton
    settings = _test_ini_settings(tmp_path, "custom-button-disabled")
    _menu, btn = _make_custom_button(qapp, copy=None, settings=settings)
    main = btn.findChild(QToolButton, "pgContextCustomActionMain")
    assert not main.isEnabled()


def test_custom_button_main_runs_handler_and_closes_menu(qapp, tmp_path):
    from PyQt5.QtWidgets import QToolButton
    calls = {"copy": 0, "closed": 0}
    settings = _test_ini_settings(tmp_path, "custom-button-run")
    menu, btn = _make_custom_button(
        qapp, copy=lambda: calls.__setitem__("copy", calls["copy"] + 1),
        settings=settings,
    )
    menu.close = lambda: calls.__setitem__("closed", calls["closed"] + 1)
    main = btn.findChild(QToolButton, "pgContextCustomActionMain")
    main.click()
    assert calls["copy"] == 1
    assert calls["closed"] == 1


def test_custom_button_caret_expands_list_and_rebinds(qapp, tmp_path):
    from PyQt5.QtWidgets import QMenu, QToolButton, QWidget
    settings = _test_ini_settings(tmp_path, "custom-button-rebind")
    menu, btn = _make_custom_button(qapp, settings=settings)
    closed = {"n": 0}
    menu.close = lambda: closed.__setitem__("n", closed["n"] + 1)

    assert btn.findChild(QWidget, "pgContextActionList") is None
    btn.findChild(QToolButton, "pgContextCustomActionCaret").click()
    lst = btn.findChild(QWidget, "pgContextActionList")
    assert lst is not None
    items = [c for c in lst.findChildren(QToolButton)
             if c.objectName().startswith("pgContextActionItem_")]
    assert len(items) == 4
    exp_item = btn.findChild(QToolButton, "pgContextActionItem_export")
    exp_item.click()
    assert btn.current_action_id() == "export"
    assert settings.value("chartContext/customAction") == "export"
    assert btn.findChild(QWidget, "pgContextActionList") is None  # collapsed
    assert closed["n"] == 0  # menu NOT closed on rebind
    assert not btn.findChildren(QMenu)  # no nested QMenu


def test_custom_button_list_item_disabled_when_unavailable(qapp, tmp_path):
    from PyQt5.QtWidgets import QToolButton
    settings = _test_ini_settings(tmp_path, "custom-button-item-disabled")
    menu, btn = _make_custom_button(qapp, copy=None, settings=settings)
    btn.findChild(QToolButton, "pgContextCustomActionCaret").click()
    copy_item = btn.findChild(QToolButton, "pgContextActionItem_copy_image")
    assert not copy_item.isEnabled()
    back_item = btn.findChild(QToolButton, "pgContextActionItem_back")
    assert back_item.isEnabled()


def test_inline_mouse_row_slot_order_zoom_pan_custom(qapp, monkeypatch, tmp_path):
    from PyQt5.QtWidgets import QButtonGroup, QToolButton, QWidget
    settings = _test_ini_settings(tmp_path, "mouse-row-order")
    canvas = _pg_canvas(qapp)
    canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
    vb = canvas.axes_list[0].view_box
    menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
    panel = _inline_panel(menu)

    custom = panel.findChild(QWidget, "pgContextCustomActionButton")
    assert custom is not None
    # custom main button is NOT in the zoom/pan exclusive group
    main = custom.findChild(QToolButton, "pgContextCustomActionMain")
    for g in panel.findChildren(QButtonGroup):
        assert main not in g.buttons()
    # slot order in the mouse-controls row: zoom < pan < custom
    host = panel.findChild(QWidget, "pgContextMouseControls")
    lay = host.layout()
    names = [
        lay.itemAt(i).widget().objectName()
        for i in range(lay.count())
        if lay.itemAt(i).widget() is not None
    ]
    assert names.index("pgContextZoomButton") \
        < names.index("pgContextPanButton") \
        < names.index("pgContextCustomActionButton")


def test_copy_image_handler_injected_and_invoked(qapp, monkeypatch, tmp_path):
    from PyQt5.QtWidgets import QToolButton, QWidget
    settings = _test_ini_settings(tmp_path, "copy-inject")
    fired = {"n": 0}
    canvas = _pg_canvas(qapp)
    canvas.register_copy_image_handler(lambda: fired.__setitem__("n", fired["n"] + 1))
    canvas.plot_channels(_five_channel_rows()[:1], mode="subplot")
    vb = canvas.axes_list[0].view_box
    menu = _assemble_and_redesign_menu(qapp, canvas, vb, monkeypatch)
    panel = _inline_panel(menu)
    custom = panel.findChild(QWidget, "pgContextCustomActionButton")
    assert custom.current_action_id() == "copy_image"
    main = custom.findChild(QToolButton, "pgContextCustomActionMain")
    assert main.isEnabled()
    main.click()
    assert fired["n"] == 1


def test_time_card_diagnostics_pill_summarizes_and_expands(qapp, qtbot):
    """Partial custom-X failures live in card chrome, not the plot scene."""
    from PyQt5.QtWidgets import QLabel, QToolButton

    from mf4_analyzer.ui.chart_stack.cards import TimeChartCard

    canvas = _pg_canvas(qapp)
    card = TimeChartCard(canvas)
    qtbot.addWidget(card)
    card.resize(720, 420)
    card.show()
    qapp.processEvents()

    card.set_time_plot_diagnostics(
        attempted=5,
        successful=3,
        details=(
            "file-b / force：缺少横坐标 angle",
            "file-c / force：横坐标与信号长度不一致",
        ),
    )
    qapp.processEvents()

    pill = card.findChild(QToolButton, "timePlotDiagnosticsButton")
    detail = card.findChild(QLabel, "timePlotDiagnosticsDetails")
    assert pill is not None and pill.isVisibleTo(card)
    assert pill.text() == "⚠ 已绘制 3/5 · 2 条未绘制"
    assert detail is not None and detail.isHidden()
    assert pill.geometry().left() < card._quality_indicator.geometry().left()

    pill.click()
    qapp.processEvents()
    assert detail.isVisibleTo(card)
    assert "file-b / force" in detail.text()
    assert "file-c / force" in detail.text()


def test_time_card_diagnostics_pill_hides_after_full_success(qapp, qtbot):
    from PyQt5.QtWidgets import QToolButton

    from mf4_analyzer.ui.chart_stack.cards import TimeChartCard

    canvas = _pg_canvas(qapp)
    card = TimeChartCard(canvas)
    qtbot.addWidget(card)
    card.show()
    card.set_time_plot_diagnostics(
        attempted=2,
        successful=1,
        details=("file-b / force：缺少横坐标 angle",),
    )
    assert card.findChild(
        QToolButton, "timePlotDiagnosticsButton"
    ).isVisibleTo(card)

    card.set_time_plot_diagnostics(
        attempted=2,
        successful=2,
        details=(),
    )
    assert not card.findChild(
        QToolButton, "timePlotDiagnosticsButton"
    ).isVisibleTo(card)


def test_subplot_placeholder_keeps_empty_row_out_of_channel_data(qapp, qtbot):
    import numpy as np

    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    t = np.linspace(0.0, 1.0, 40)
    rows = [
        ("ok", True, t, np.sin(t), "#2d7ff9", "N", "f1"),
        (
            "file-b / force",
            True,
            np.array([], dtype=float),
            np.array([], dtype=float),
            "#9aa0a6",
            "",
            "f2",
            {
                "placeholder": True,
                "placeholder_reason": "缺少横坐标 angle",
            },
        ),
    ]
    canvas.plot_channels(rows, mode="subplot")
    qapp.processEvents()

    assert len(canvas.axes_list) == 2
    assert getattr(canvas.axes_list[1], "placeholder", False) is True
    assert "ok" in canvas._channel_lines
    assert "file-b / force" not in canvas._channel_lines
    assert canvas.axes_list[1].view_box is not None
    assert canvas.axes_list[1].view_box.state["mouseEnabled"] == [False, False]

    canvas.plot_channels(rows, mode="overlay")
    qapp.processEvents()
    assert not any(getattr(handle, "placeholder", False) for handle in canvas.axes_list)
    assert "ok" in canvas._channel_lines
    assert "file-b / force" not in canvas._channel_lines


class _QtCellMessages:
    """Collect Qt layout warnings ("Cell (r, c) already taken")."""

    def __enter__(self):
        from PyQt5.QtCore import qInstallMessageHandler

        self.messages = []
        self._install = qInstallMessageHandler

        def handler(_kind, _context, message):
            self.messages.append(str(message))

        self._previous = qInstallMessageHandler(handler)
        return self

    def __exit__(self, *_exc):
        self._install(self._previous)
        return False

    def conflicts(self):
        return [m for m in self.messages if "already taken" in m]


def _placeholder_row(name, data_id="fid-p", reason="所选时间范围内没有数据"):
    import numpy as np

    return (
        name,
        True,
        np.array([], dtype=float),
        np.array([], dtype=float),
        "#9aa0a6",
        "",
        data_id,
        {"placeholder": True, "placeholder_reason": reason},
    )


def _layout_snapshot(canvas):
    """Everything a rejected delta must leave untouched."""
    import pyqtgraph as pg

    layout = canvas._glw.ci
    handles = list(canvas.axes_list)
    scene_items = set(canvas._glw.scene().items())
    return {
        "handles": [id(h) for h in handles],
        "plot_items": [id(h.plot_item) for h in handles],
        "plot_visible": [h.plot_item.isVisible() for h in handles],
        "curves": sorted(
            (id(item), item.isVisible())
            for item in scene_items
            if isinstance(item, pg.PlotDataItem)
        ),
        "layout_count": layout.layout.count(),
        "cells": sorted(
            (row, col, id(item))
            for row, cols in layout.rows.items()
            for col, item in cols.items()
        ),
        "scene_count": len(scene_items),
        "active": set(canvas._selection_active_keys),
        "bound": set(canvas._selection_bound_keys),
        "retained": list(canvas._subplot_retained_order),
    }


def _layout_is_coherent(canvas):
    layout = canvas._glw.ci
    occupied = [
        (row, col) for row, cols in layout.rows.items() for col in cols
    ]
    return (
        layout.layout.count() == len(layout.items) == len(occupied)
        and len(set(occupied)) == len(occupied)
    )


class TestSubplotPlaceholderReuseGate:
    """Spec 2026-12-07 D1: placeholders never ride the subplot delta."""

    _row = staticmethod(TestTimeDomainCanvasPGSelectionDelta._row)
    CONTEXT = ("time", False, None, (False,))

    def _rows(self):
        import numpy as np

        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        return {
            "A": self._row("a", t, np.sin(t)),
            "B": self._row("b", t, np.cos(t)),
            "C": self._row("c", t, np.sin(2 * t)),
            "P": _placeholder_row("p"),
            "Q": _placeholder_row("q", data_id="fid-q"),
        }

    def _plot(self, qapp, canvas, rows):
        canvas.plot_channels(
            rows, mode="subplot", render_context_key=self.CONTEXT
        )
        qapp.processEvents()

    @pytest.mark.parametrize("request_names", [("A",), ("A", "B"), ("B", "C")])
    def test_placeholder_layout_rejects_reuse_without_mutation(
        self, qapp, qtbot, request_names,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        # The same array objects keep A's source signature identical, so the
        # only reason to refuse is the placeholder row.
        self._plot(qapp, canvas, [rows["A"], rows["P"]])
        before = _layout_snapshot(canvas)

        with _QtCellMessages() as qt_messages:
            result = canvas.try_apply_selection_delta(
                [rows[name] for name in request_names],
                mode="subplot",
                render_context_key=self.CONTEXT,
            )
            qapp.processEvents()

        assert result == {
            "applied": False,
            "reason": "subplot-placeholder-layout",
        }
        assert _layout_snapshot(canvas) == before
        assert qt_messages.conflicts() == []

        # The owner's fallback is the audited full rebuild; it must leave a
        # coherent layout with no placeholder left behind.
        with _QtCellMessages() as qt_messages:
            self._plot(qapp, canvas, [rows[name] for name in request_names])
        assert qt_messages.conflicts() == []
        assert _layout_is_coherent(canvas)
        assert len(canvas.axes_list) == len(request_names)
        assert not any(
            getattr(h, "placeholder", False) for h in canvas.axes_list
        )

    @pytest.mark.parametrize(
        "layout_names",
        [("P", "A"), ("A", "P", "B"), ("A", "B", "P"), ("P", "A", "Q")],
        ids=["first", "middle", "last", "multiple"],
    )
    def test_placeholder_position_never_permits_delta(
        self, qapp, qtbot, layout_names,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows[name] for name in layout_names])
        before = _layout_snapshot(canvas)
        valid = [name for name in layout_names if name not in {"P", "Q"}]

        for request in (valid, valid + ["C"], valid[:1]):
            result = canvas.try_apply_selection_delta(
                [rows[name] for name in request],
                mode="subplot",
                render_context_key=self.CONTEXT,
            )
            assert result == {
                "applied": False,
                "reason": "subplot-placeholder-layout",
            }, request
            assert _layout_snapshot(canvas) == before

    def test_axis_group_layout_with_placeholder_skips_visibility_only_path(
        self, qapp, qtbot,
    ):
        """Grouped subplots have no retained order and used to fall through
        to the generic visibility-only path, leaving the old placeholder row
        on screen when only the placeholder was dropped."""
        import numpy as np

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        group = {"axis_group": "g1"}
        a = ("a", True, t, np.sin(t), "#1769e0", "u", "fid-1", dict(group))
        b = ("b", True, t, np.cos(t), "#1769e0", "u", "fid-1", dict(group))
        self._plot(qapp, canvas, [a, b, _placeholder_row("p")])
        assert [getattr(h, "placeholder", False) for h in canvas.axes_list] == [
            False, True,
        ]
        before = _layout_snapshot(canvas)

        result = canvas.try_apply_selection_delta(
            [a, b], mode="subplot", render_context_key=self.CONTEXT
        )

        assert result == {
            "applied": False,
            "reason": "subplot-placeholder-layout",
        }
        assert _layout_snapshot(canvas) == before

    def test_empty_request_keeps_structural_reset_contract(self, qapp, qtbot):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows["A"], rows["P"]])
        before = _layout_snapshot(canvas)

        result = canvas.try_apply_selection_delta(
            [], mode="subplot", render_context_key=self.CONTEXT
        )

        assert result == {
            "applied": False,
            "reason": "subplot-empty-selection-reset",
        }
        assert _layout_snapshot(canvas) == before

    def test_placeholder_only_layout_has_no_render_model(self, qapp, qtbot):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows["P"]])
        assert [getattr(h, "placeholder", False) for h in canvas.axes_list] == [
            True,
        ]

        result = canvas.try_apply_selection_delta(
            [rows["A"]], mode="subplot", render_context_key=self.CONTEXT
        )

        assert result["applied"] is False

    def test_incoming_placeholder_rows_are_refused_on_ordinary_layout(
        self, qapp, qtbot,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows["A"], rows["B"]])
        before = _layout_snapshot(canvas)

        result = canvas.try_apply_selection_delta(
            [rows["A"], rows["P"]],
            mode="subplot",
            render_context_key=self.CONTEXT,
        )

        assert result == {
            "applied": False,
            "reason": "subplot-placeholder-rows",
        }
        assert _layout_snapshot(canvas) == before

    def test_placeholder_turning_valid_is_rebuilt_not_appended(
        self, qapp, qtbot,
    ):
        import numpy as np

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows["A"], rows["P"]])
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        p_valid = self._row("p", t, np.cos(3 * t), data_id="fid-p")

        result = canvas.try_apply_selection_delta(
            [rows["A"], p_valid],
            mode="subplot",
            render_context_key=self.CONTEXT,
        )

        assert result["applied"] is False
        assert result["reason"] == "subplot-placeholder-layout"

    def test_same_name_other_source_placeholder_is_its_own_row(
        self, qapp, qtbot,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        twin = _placeholder_row("a", data_id="fid-2")
        self._plot(qapp, canvas, [rows["A"], twin])
        assert [getattr(h, "placeholder", False) for h in canvas.axes_list] == [
            False, True,
        ]
        before = _layout_snapshot(canvas)

        result = canvas.try_apply_selection_delta(
            [rows["A"], rows["B"]],
            mode="subplot",
            render_context_key=self.CONTEXT,
        )

        assert result == {
            "applied": False,
            "reason": "subplot-placeholder-layout",
        }
        assert _layout_snapshot(canvas) == before

    def test_custom_x_missing_column_placeholder_removal_rebuilds(
        self, qapp, qtbot,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        missing_x = _placeholder_row(
            "file-b / force", data_id="fid-b", reason="缺少横坐标 angle",
        )
        self._plot(qapp, canvas, [rows["A"], missing_x])

        result = canvas.try_apply_selection_delta(
            [rows["A"]], mode="subplot", render_context_key=self.CONTEXT
        )

        assert result == {
            "applied": False,
            "reason": "subplot-placeholder-layout",
        }
        with _QtCellMessages() as qt_messages:
            self._plot(qapp, canvas, [rows["A"]])
        assert qt_messages.conflicts() == []
        assert _layout_is_coherent(canvas)
        assert len(canvas.axes_list) == 1

    def test_layout_bookkeeping_mismatch_exits_before_append(
        self, qapp, qtbot,
    ):
        import pyqtgraph as pg

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows["A"], rows["B"]])
        # A foreign row the retained order does not know about sits exactly
        # where the next append would go.
        intruder = pg.LabelItem("foreign")
        canvas._glw.ci.addItem(intruder, row=2, col=0)
        before = _layout_snapshot(canvas)

        with _QtCellMessages() as qt_messages:
            result = canvas.try_apply_selection_delta(
                [rows["A"], rows["B"], rows["C"]],
                mode="subplot",
                render_context_key=self.CONTEXT,
            )

        assert result == {
            "applied": False,
            "reason": "subplot-layout-mismatch",
        }
        assert _layout_snapshot(canvas) == before
        assert qt_messages.conflicts() == []

    def test_ordinary_hide_restore_append_keeps_plot_and_viewbox_identity(
        self, qapp, qtbot,
    ):
        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        rows = self._rows()
        self._plot(qapp, canvas, [rows["A"], rows["B"]])
        plot_a = canvas.axes_list[0].plot_item
        plot_b = canvas.axes_list[1].plot_item
        vb_a = canvas.axes_list[0].view_box
        vb_b = canvas.axes_list[1].view_box

        with _QtCellMessages() as qt_messages:
            hidden = canvas.try_apply_selection_delta(
                [rows["A"]], mode="subplot", render_context_key=self.CONTEXT
            )
            restored = canvas.try_apply_selection_delta(
                [rows["A"], rows["B"]],
                mode="subplot",
                render_context_key=self.CONTEXT,
            )
            appended = canvas.try_apply_selection_delta(
                [rows["A"], rows["B"], rows["C"]],
                mode="subplot",
                render_context_key=self.CONTEXT,
            )
            qapp.processEvents()

        for result in (hidden, restored, appended):
            assert result == {
                "applied": True,
                "reason": "subplot-object-reuse",
            }
        assert canvas.axes_list[0].plot_item is plot_a
        assert canvas.axes_list[1].plot_item is plot_b
        assert canvas.axes_list[0].view_box is vb_a
        assert canvas.axes_list[1].view_box is vb_b
        assert len(canvas.axes_list) == 3
        assert qt_messages.conflicts() == []
        assert _layout_is_coherent(canvas)


class TestLayoutClearRecovery:
    """Spec 2026-12-07 D2: an interrupted layout clear recovers once.

    Faults are injected into the real pyqtgraph layout (a second PlotItem
    parked in an occupied cell, a ghost entry left by an aborted clear) so
    these tests stay meaningful even though the reuse gate now prevents the
    production trigger.
    """

    _row = staticmethod(TestTimeDomainCanvasPGSelectionDelta._row)

    def _canvas_with_rows(self, qapp, qtbot, mode="subplot"):
        import numpy as np

        canvas = _pg_canvas(qapp)
        qtbot.addWidget(canvas)
        t = np.linspace(0.0, 10.0, 2000, dtype=np.float64)
        rows = [self._row("a", t, np.sin(t)), self._row("b", t, np.cos(t))]
        canvas.plot_channels(rows, mode=mode)
        qapp.processEvents()
        return canvas, rows

    @staticmethod
    def _park_duplicate_cell(canvas):
        """Real duplicate cell: a second PlotItem on the occupied row 1."""
        import pyqtgraph as pg

        intruder = pg.PlotItem()
        with _QtCellMessages():
            canvas._glw.ci.addItem(intruder, row=1, col=0)
        return intruder

    @staticmethod
    def _scene_plot_items(canvas):
        import pyqtgraph as pg

        return [
            item for item in canvas._glw.scene().items()
            if isinstance(item, (pg.PlotItem, pg.PlotDataItem))
        ]

    def _assert_layout_usable(self, qapp, canvas, rows):
        from PyQt5.QtCore import QPoint, QPointF, Qt
        from PyQt5.QtGui import QWheelEvent
        from PyQt5.QtWidgets import QApplication

        assert _layout_is_coherent(canvas)
        assert self._scene_plot_items(canvas) == []
        # Empty hint add/remove lands on the live layout.
        canvas.show_empty_hint("empty")
        assert canvas._glw.ci.layout.count() == 1
        canvas.clear_empty_hint()
        assert canvas._glw.ci.layout.count() == 0
        # Subplot redraw, then wheel zoom on the redrawn rows.
        with _QtCellMessages() as qt_messages:
            canvas.plot_channels(rows, mode="subplot")
            qapp.processEvents()
        assert qt_messages.conflicts() == []
        assert len(canvas.axes_list) == 2
        assert canvas._glw.ci.layout.count() == 2
        vb = canvas._primary_xaxis_ax.view_box
        # Shift-wheel zooms the row under the pointer after layout recovery.
        before = [tuple(axis) for axis in vb.viewRange()]
        scene_pos = vb.mapViewToScene(QPointF(5.0, 0.0))
        pos = QPointF(canvas._glw.mapFromScene(scene_pos))
        global_pos = QPointF(
            canvas._glw.viewport().mapToGlobal(pos.toPoint())
        )
        event = QWheelEvent(
            pos, global_pos, QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
            Qt.ShiftModifier, Qt.ScrollUpdate, False,
        )
        QApplication.sendEvent(canvas._glw.viewport(), event)
        qapp.processEvents()
        after = [tuple(axis) for axis in vb.viewRange()]
        assert after != before
        # Overlay, then clear and full_reset, all on the live layout.
        canvas.plot_channels(rows, mode="overlay")
        qapp.processEvents()
        assert canvas.axes_list
        canvas.clear()
        assert _layout_is_coherent(canvas)
        assert self._scene_plot_items(canvas) == []
        canvas.plot_channels(rows, mode="subplot")
        canvas.full_reset()
        qapp.processEvents()
        assert self._scene_plot_items(canvas) == []

    def test_duplicate_cell_key_error_recovers_once(
        self, qapp, qtbot, caplog,
    ):
        import gc
        import logging
        import weakref

        canvas, rows = self._canvas_with_rows(qapp, qtbot)
        self._park_duplicate_cell(canvas)
        old_layout = weakref.ref(canvas._glw.ci)
        generation = canvas._interaction_generation

        with caplog.at_level(logging.WARNING, logger="mf4_analyzer.ui.pg_canvas.canvas"):
            canvas.clear()
        qapp.processEvents()

        records = [
            r for r in caplog.records
            if "layout clear interrupted" in r.getMessage()
        ]
        assert len(records) == 1
        assert "stage=remove-item" in records[0].getMessage()
        assert "error=KeyError" in records[0].getMessage()
        assert records[0].exc_info is not None
        assert canvas._layout_recovery_count == 1
        assert canvas._interaction_generation > generation
        assert canvas.axes_list == []
        # caplog still holds the record (and its traceback) here: the
        # detached layout must be releasable even while the exception lives.
        gc.collect()
        qapp.processEvents()
        gc.collect()
        assert old_layout() is None, "detached layout must be releasable"
        # The rebound proxies point at the live layout.
        assert canvas._glw.addItem.__self__ is canvas._glw.ci
        assert canvas._glw.removeItem.__self__ is canvas._glw.ci
        grid = canvas._glw.ci.layout
        assert grid.getContentsMargins() == (2.0, 2.0, 2.0, 2.0)
        assert (grid.horizontalSpacing(), grid.verticalSpacing()) == (2.0, 2.0)

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="mf4_analyzer.ui.pg_canvas.canvas"):
            self._assert_layout_usable(qapp, canvas, rows)
        assert canvas._layout_recovery_count == 1
        assert not [
            r for r in caplog.records
            if "layout clear interrupted" in r.getMessage()
        ]

    def test_ghost_entry_value_error_recovers_once(self, qapp, qtbot):
        import pyqtgraph as pg

        canvas, rows = self._canvas_with_rows(qapp, qtbot)
        self._park_duplicate_cell(canvas)
        # The legacy swallow: a first clear aborts on KeyError and leaves a
        # ghost entry that is no longer in the Qt layout.
        with pytest.raises(KeyError):
            pg.GraphicsLayout.clear(canvas._glw.ci)
        assert len(canvas._glw.ci.items) == 1
        assert canvas._glw.ci.layout.count() == 0
        # New rows land in the same broken layout.
        with _QtCellMessages():
            canvas._glw.ci.addItem(pg.PlotItem(), row=0, col=0)

        canvas.clear()

        assert canvas._layout_recovery_count == 1
        self._assert_layout_usable(qapp, canvas, rows)
        assert canvas._layout_recovery_count == 1

    def test_items_left_after_clear_returns_are_recovered(
        self, qapp, qtbot, monkeypatch, caplog,
    ):
        import logging

        canvas, rows = self._canvas_with_rows(qapp, qtbot)
        monkeypatch.setattr(canvas._glw.ci, "clear", lambda: None)

        with caplog.at_level(logging.WARNING, logger="mf4_analyzer.ui.pg_canvas.canvas"):
            canvas.clear()

        assert canvas._layout_recovery_count == 1
        assert any(
            "stage=residual-items" in r.getMessage() for r in caplog.records
        )
        self._assert_layout_usable(qapp, canvas, rows)

    @pytest.mark.parametrize("error", [KeyError("x"), ValueError("x"), RuntimeError("x")])
    def test_unrelated_clear_errors_propagate(
        self, qapp, qtbot, monkeypatch, error,
    ):
        canvas, _rows = self._canvas_with_rows(qapp, qtbot)

        def broken_clear():
            raise error

        monkeypatch.setattr(canvas._glw.ci, "clear", broken_clear)
        with pytest.raises(type(error)):
            canvas.clear()
        assert canvas._layout_recovery_count == 0

    def test_recovery_failure_propagates_with_original_cause(
        self, qapp, qtbot, monkeypatch,
    ):
        canvas, rows = self._canvas_with_rows(qapp, qtbot)
        self._park_duplicate_cell(canvas)

        def broken_replace():
            raise RuntimeError("replace failed")

        monkeypatch.setattr(canvas._glw, "replace_central_layout", broken_replace)
        with pytest.raises(RuntimeError, match="replace failed") as info:
            canvas.clear()
        assert isinstance(info.value.__cause__, KeyError)
        assert canvas._layout_recovery_count == 0
        # plot_channels must not draw onto the broken layout either.
        with pytest.raises(RuntimeError, match="replace failed"):
            canvas.plot_channels(rows, mode="subplot")

    def test_ordinary_clear_cycles_never_recover(self, qapp, qtbot, caplog):
        import logging

        canvas, rows = self._canvas_with_rows(qapp, qtbot)
        original_layout = canvas._glw.ci
        with caplog.at_level(logging.WARNING, logger="mf4_analyzer.ui.pg_canvas.canvas"):
            for mode in ("subplot", "overlay", "subplot"):
                canvas.plot_channels(rows, mode=mode)
                qapp.processEvents()
                canvas.clear()
            canvas.show_empty_hint("x")
            canvas.full_reset()
        assert canvas._layout_recovery_count == 0
        assert canvas._glw.ci is original_layout
        assert not [
            r for r in caplog.records
            if "layout clear interrupted" in r.getMessage()
        ]


def _renderer_cls():
    from mf4_analyzer.ui.pg_canvas.renderer import Renderer

    return Renderer


class TestViewRestoreSettlement:
    """A View restore is ONE transaction, settled once on the final geometry.

    Spec: ``docs/analyzer/specs/2026-08-15-view-switch-quality-settlement-spec.md``
    §3.1 (defect A). The product order used to be::

        plot_channels(defer_first_frame=True)   # Y is still the [0, 1] placeholder
        restore_visible_xlim(state.xlim)        # flushed HERE, so ink was measured
                                                #   against y_span == 1
        restore_visible_ylims(state.ylims)      # the real Y only lands now

    Ink is ``墨迹 / y_span × row_height``, so a placeholder ``y_span`` inflated it
    by ~70x and the frame never self-healed (only a fresh user gesture changed the
    range key). Three consequences rode on that one number: the envelope bucket
    count was cut by the ink budget (a visibly coarser curve), vector AA was
    refused, and lines were wrongly admitted to the raster path.

    These are geometry-ordering assertions, not paint-cost measurements, so
    offscreen reproduces them exactly (probe reading, offscreen, dpr 1.0:
    ink 18 330 -> 1 331 113, drawn points 3124 -> 2812, AA True -> False).
    """

    XLIM = (10.0, 25.0)

    def _rows(self, n_curves=2, n_points=1_000_000, fs=20_000.0):
        """Spec §1.2 overlay shape: 2ch x 1M points, ~0.5 Hz full-scale sine."""
        t = np.arange(n_points, dtype=np.float64) / fs
        return [
            (
                f"CH{i}",
                True,
                t,
                100.0 * np.sin(2 * np.pi * (0.5 + 0.1 * i) * t),
                "#1769e0",
                "Nm",
                "fileA",
            )
            for i in range(n_curves)
        ]

    def _canvas(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1600, 950)
        canvas.show()
        QCoreApplication.processEvents()
        return canvas

    def _snapshot(self, canvas):
        lines = {}
        for ck, _name, (_axis, line) in canvas._channel_lines.composite_items():
            xd, _ = line.plot_data_item.getData()
            lines[ck] = {
                "points": 0 if xd is None else int(len(xd)),
                "ink": canvas._line_ink_state.get(ck),
            }
        return {
            "lines": lines,
            "aa_ok": canvas._quality._idle_aa_density_ok(),
            "raster_admitted": set(canvas._ink_raster_admitted),
        }

    def _first_visit(self, canvas, rows):
        """Build a View from scratch and window it — the reference geometry."""
        from PyQt5.QtCore import QCoreApplication

        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=False,
            render_context_key=("first-visit", "A"),
        )
        canvas.restore_visible_xlim(self.XLIM)
        QCoreApplication.processEvents()
        return canvas.get_visible_ylims()

    def test_settle_measures_ink_at_final_geometry(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        rows = self._rows()
        canvas = self._canvas(qapp)
        ylims = self._first_visit(canvas, rows)
        first = self._snapshot(canvas)

        # Premise: at the REAL geometry this shape is comfortably affordable.
        # If the restore below regresses to measuring against the placeholder
        # Y, every one of the four assertions flips.
        assert first["aa_ok"] is True
        assert first["lines"], "premise: the first visit drew something"
        for ck, rec in first["lines"].items():
            assert rec["ink"] is not None, f"{ck}: first visit recorded no ink"
            assert rec["ink"][1] is False, f"{ck}: first visit already over budget"

        # Switch away and back: a full rebuild (a different render context key
        # is one of the several product reasons for one) followed by the
        # restore transaction.
        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=True,
            render_context_key=("switch-back", "A"),
        )
        canvas.restore_visible_xlim(self.XLIM, flush=False)
        canvas.restore_visible_ylims(ylims)
        canvas.settle_view_restore()
        QCoreApplication.processEvents()
        back = self._snapshot(canvas)

        assert set(back["lines"]) == set(first["lines"])
        for ck, rec in back["lines"].items():
            ref = first["lines"][ck]
            assert rec["ink"] is not None, f"{ck}: restore recorded no ink"
            assert rec["ink"][0] == pytest.approx(ref["ink"][0], rel=0.05), (
                f"{ck}: ink after restore {rec['ink'][0]} is not within 5% of "
                f"the first-visit reading {ref['ink'][0]} — the settlement is "
                f"reading a geometry that is not the final one"
            )
            assert rec["ink"][1] == ref["ink"][1]
            assert rec["points"] == ref["points"], (
                f"{ck}: restore drew {rec['points']} points vs "
                f"{ref['points']} on first visit — the ink budget cut buckets"
            )
        assert back["aa_ok"] == first["aa_ok"]
        assert back["raster_admitted"] == first["raster_admitted"]

    def test_settle_refreshes_exactly_once(self, qapp, monkeypatch):
        rows = self._rows()
        canvas = self._canvas(qapp)
        ylims = self._first_visit(canvas, rows)

        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=True,
            render_context_key=("switch-back", "A"),
        )
        # Count on Renderer, not on the canvas instance: _refresh_visible_data
        # is a declared backref delegate, so a canvas-instance attribute is
        # honoured by the renderer too and a wrapper that calls back through
        # the canvas would recurse forever (_backref.__getattribute__).
        calls = []
        original = _renderer_cls()._refresh_visible_data

        def counted(renderer_self, **kwargs):
            calls.append(1)
            return original(renderer_self, **kwargs)

        monkeypatch.setattr(_renderer_cls(), "_refresh_visible_data", counted)
        canvas.restore_visible_xlim(self.XLIM, flush=False)
        canvas.restore_visible_ylims(ylims)
        canvas.settle_view_restore()
        assert len(calls) == 1, (
            f"the restore transaction ran _refresh_visible_data {len(calls)} "
            f"times; it settles once, on the final geometry"
        )

    def test_first_visit_restore_does_not_refresh(self, qapp, monkeypatch):
        """No stored xlim means bind-envelope already IS the first frame."""
        rows = self._rows(n_curves=2, n_points=100_000)
        canvas = self._canvas(qapp)
        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=False,
            render_context_key=("first-visit", "A"),
        )
        calls = []
        monkeypatch.setattr(
            _renderer_cls(),
            "_refresh_visible_data",
            lambda *a, **k: calls.append(1),
        )
        canvas.restore_visible_xlim(None, flush=False)
        canvas.restore_visible_ylims({})
        canvas.settle_view_restore()
        assert calls == [], "a first visit must not recompute the envelope"

    def test_restore_xlim_flush_false_marks_pending_and_default_flushes(
        self, qapp, monkeypatch,
    ):
        rows = self._rows(n_curves=1, n_points=10_000)
        canvas = self._canvas(qapp)
        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=False,
            render_context_key=("k", "A"),
        )
        flushes = []
        monkeypatch.setattr(
            canvas, "_flush_pending_refresh", lambda: flushes.append(1),
        )

        canvas._refresh_pending = False
        canvas.restore_visible_xlim((1.0, 2.0), flush=False)
        assert flushes == []
        assert canvas._refresh_pending is True
        assert canvas.get_visible_xlim() == pytest.approx((1.0, 2.0))

        # The default keeps today's synchronous behaviour for every other
        # caller (project restore, UltraView, view_bridge.restore_axes).
        canvas.restore_visible_xlim((1.5, 2.5))
        assert len(flushes) == 1
        assert canvas.get_visible_xlim() == pytest.approx((1.5, 2.5))

    def test_settle_without_pending_is_noop(self, qapp, monkeypatch):
        rows = self._rows(n_curves=1, n_points=1_000)
        canvas = self._canvas(qapp)
        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=False,
            render_context_key=("k", "A"),
        )
        canvas._flush_pending_refresh()
        assert canvas._refresh_pending is False
        assert canvas._dense_raster.has_dense_candidates() is False

        flushes = []
        rebuilds = []
        monkeypatch.setattr(
            canvas, "_flush_pending_refresh", lambda: flushes.append(1),
        )
        monkeypatch.setattr(
            canvas._dense_raster,
            "schedule_rebuild",
            lambda *a, **k: rebuilds.append(a),
        )
        canvas.settle_view_restore()
        assert flushes == []
        assert rebuilds == []


class TestDiscreteSettle:
    """A View restore is a DISCRETE event, so it settles quality at once.

    Spec: ``docs/analyzer/specs/2026-08-15-view-switch-quality-settlement-spec.md``
    §3.2 (defect B). The 150 ms quiet window exists to merge the frames of a
    CONTINUOUS interaction (drag, wheel). A View switch has no follow-up input,
    so those 150 ms are pure latency plus one visible 锯齿→平滑 flicker.

    Four branches, and which one runs is the whole contract:

    * the user is mid-drag  -> hand back to the normal 150 ms path;
    * this geometry is blacklisted -> arm nothing, do not pay the frame again;
    * this geometry's first AA frame was MEASURED cheap -> enable AA now, so
      the first frame the user sees is already antialiased;
    * unknown or known-expensive -> decide on the next event-loop turn.

    The gates themselves (``_idle_aa_density_ok``, the backstop) are untouched:
    a memo hit only moves WHEN the decision is made, never WHAT it decides.
    """

    def _plot(self, qapp, *, mode="subplot"):
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.plot_channels(_five_channel_rows(), mode=mode)
        QCoreApplication.processEvents()
        return canvas

    def _hands_off(self, monkeypatch):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        monkeypatch.setattr(
            QApplication, "mouseButtons", staticmethod(lambda: Qt.NoButton)
        )

    def _settle(self, qapp):
        from PyQt5.QtCore import QCoreApplication

        QCoreApplication.processEvents()
        QCoreApplication.processEvents()

    # -- constants -------------------------------------------------------

    def test_sync_aa_ceiling_stays_a_calibration(self):
        """``_SYNC_AA_MAX_MS`` is a measured ceiling, not a preference.

        50 ms of extra latency on a click is below the ~100 ms "instant"
        threshold, and the 2026-08-15 probe run put typical View first frames
        at 8-13 ms (they hit) and the smooth control at 474 ms (it does not) —
        exactly the split this is meant to make. It must stay well under the
        steady backstop ceiling: a frame the backstop would eventually call
        unaffordable must never be the one we volunteer to pay synchronously.
        """
        from mf4_analyzer.ui.pg_canvas.quality import (
            _AA_MEMO_MAX,
            _BACKSTOP_BLACKLIST_MAX,
            _BACKSTOP_STEADY_AA_MS,
            _SYNC_AA_MAX_MS,
        )

        assert _SYNC_AA_MAX_MS == 50.0
        assert _SYNC_AA_MAX_MS < _BACKSTOP_STEADY_AA_MS
        assert _AA_MEMO_MAX == _BACKSTOP_BLACKLIST_MAX

    # -- the four branches -----------------------------------------------

    def test_memo_hit_enables_aa_synchronously(self, qapp, monkeypatch):
        """A geometry measured cheap gets AA on the FIRST frame, no timers."""
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality
        key = quality._aa_memo_key()
        assert key is not None
        quality.latch.memo[key] = 12.0

        quality.settle_after_discrete_render()

        assert quality.aa_on is True
        assert quality.timer.isActive() is False
        assert quality.discrete_timer.isActive() is False

    def test_split_overlay_defers_even_a_warm_stroke(self, qapp, monkeypatch):
        canvas = self._plot(qapp, mode="overlay")
        self._hands_off(monkeypatch)
        canvas.disable_interactive_quality()
        quality = canvas._quality
        quality.latch.memo[quality._aa_memo_key()] = 42.
        canvas.settle_view_restore(defer_aa=True)
        assert not quality.aa_on
        assert quality.discrete_timer.isActive()
        assert not quality.timer.isActive()
        # A gesture before the pending upgrade owns the next decision.
        canvas.disable_interactive_quality()
        canvas.schedule_idle_quality()
        assert not quality.discrete_timer.isActive()
        assert quality.timer.isActive() and quality.timer.interval() == 150

    def test_expensive_memo_does_not_jump_the_queue(self, qapp, monkeypatch):
        """Known-but-expensive is NOT a hit: it falls to the deferred branch.

        The memo answers "how much did it cost", not "was it allowed". A
        474 ms first frame is legal (the backstop clears it) yet far too
        expensive to hold up the click, so it takes the 0 ms timer like an
        unknown geometry does.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality
        quality.latch.memo[quality._aa_memo_key()] = 474.0

        quality.settle_after_discrete_render()

        assert quality.aa_on is False
        assert quality.discrete_timer.isActive() is True
        assert quality.timer.isActive() is False

    def test_blacklisted_signature_arms_nothing(self, qapp, monkeypatch):
        """A latched geometry must not re-arm ANY path to that bad frame."""
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality
        signature = quality._view_signature()
        assert signature is not None
        quality.latch.blacklist[signature] = "first-aa-frame"
        seen = []
        canvas.quality_status_changed.connect(seen.append)

        quality.settle_after_discrete_render()

        assert quality.aa_on is False
        assert quality.timer.isActive() is False
        assert quality.discrete_timer.isActive() is False
        # The dot must not be left claiming "waiting for idle" forever.
        assert seen, "the refusal was never published to the quality dot"
        assert seen[-1]["state"] == "red"
        self._settle(qapp)
        assert quality.aa_on is False

    def test_unknown_signature_arms_zero_delay_timer_and_keeps_interval(
        self, qapp, monkeypatch,
    ):
        """Unknown geometry decides next turn — and the 150 ms window survives.

        This is the Qt trap guard. ``QTimer.start(int)`` PERMANENTLY rewrites
        the timer's interval, so implementing this branch as
        ``self.timer.start(0)`` would silently turn every later, argument-less
        ``schedule_idle_quality()`` into a zero-delay one and delete the
        interaction quiet window with no test noticing. Hence a SEPARATE
        timer, and hence this assertion.
        """
        from PyQt5.QtCore import QCoreApplication

        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality
        assert quality.latch.memo_lookup(quality._aa_memo_key()) is None

        quality.settle_after_discrete_render()

        assert quality.discrete_timer.isActive() is True
        assert quality.discrete_timer.interval() == 0
        assert quality.discrete_timer.isSingleShot() is True
        assert quality.timer.isActive() is False
        assert quality.timer.interval() == 150

        QCoreApplication.processEvents()
        assert quality.aa_on is True, (
            "this five-channel view is comfortably affordable; the deferred "
            "branch must still arrive at the same verdict the gates give"
        )
        assert quality.timer.interval() == 150

    def test_locally_busy_falls_back_to_quiet_window(self, qapp, monkeypatch):
        """Mid-drag (Alt+N while panning) is an interaction, memo or not."""
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality
        quality.latch.memo[quality._aa_memo_key()] = 12.0
        canvas._interaction_depth = 1
        quality.timer.stop()

        quality.settle_after_discrete_render()

        assert quality.timer.isActive() is True
        assert quality.timer.interval() == 150
        assert quality.discrete_timer.isActive() is False
        assert quality.aa_on is False

    # -- memo lifecycle ---------------------------------------------------

    def test_memo_written_on_first_aa_frame_and_removed_on_trip(
        self, qapp, monkeypatch,
    ):
        """The memo is written by MEASUREMENT and revoked by measurement.

        Nothing predicts into it: the paint timer's reading of the session's
        first frame is the only writer, and a trip on a later session moves
        that key from the positive memory to the negative one.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        canvas.try_enable_idle_quality()
        assert quality.aa_on is True
        key = quality._aa_memo_key()
        assert key is not None

        quality._note_aa_frame(20.0)
        assert quality.latch.memo_lookup(key) == pytest.approx(20.0)
        assert quality.aa_backstop_blacklist == {}

        # A later session on the SAME geometry measures catastrophically
        # (a stale memo — the pen got wider, the display changed). The memo
        # must not survive being proven wrong.
        quality.disable_interactive_quality()
        canvas.try_enable_idle_quality()
        assert quality.aa_on is True
        assert quality._aa_memo_key() == key

        quality._note_aa_frame(1_500.0)
        self._settle(qapp)

        assert quality.latch.memo_lookup(key) is None
        assert key[0] in quality.aa_backstop_blacklist
        assert quality.aa_on is False

    def test_memo_key_includes_dpr(self, qapp, monkeypatch):
        """Same four-input signature, different screen, different question.

        ``_view_signature`` is the 2026-08-08 §4.4 identity and stays exactly
        as it is; the dpr rides on the MEMO key only. Dragging the window from
        a Retina panel to an external one quadruples the rasterized area
        without moving any signature input, so a dpr-blind memo would hand a
        "cheap, enable AA now" verdict to the expensive display.
        """
        canvas = self._plot(qapp)
        quality = canvas._quality
        signature = quality._view_signature()
        key = quality._aa_memo_key()

        assert key[0] == signature
        assert key[1] == pytest.approx(
            round(float(canvas._glw.devicePixelRatioF()), 2)
        )

        monkeypatch.setattr(canvas._glw, "devicePixelRatioF", lambda: 2.0)
        other = quality._aa_memo_key()
        assert other == (signature, 2.0)
        assert other != key

        quality.latch.memo[key] = 12.0
        assert quality.latch.memo_lookup(other) is None

        # A canvas that cannot answer still gets a memo, under the 1.0 key
        # every unscaled display uses. Degrading to None would silently
        # disable the positive memory instead of making it coarser.
        def _boom():
            raise RuntimeError("no paint device")

        monkeypatch.setattr(canvas._glw, "devicePixelRatioF", _boom)
        assert quality._aa_memo_key() == (signature, 1.0)

    def test_memo_key_is_none_when_the_view_has_no_opinion(self, qapp):
        """No signature, no memo key — ``None`` never latches and never hits."""
        canvas = _pg_canvas(qapp)
        assert canvas._quality._view_signature() is None
        assert canvas._quality._aa_memo_key() is None
        assert canvas._quality.latch.memo_lookup(None) is None

    def test_memo_survives_reset_for_rebuild(self, qapp):
        """A rebuild does not change what that geometry's first frame costs.

        Same reasoning as the blacklist: a View switch FUNNELS through a
        rebuild, so clearing the memo here would keep it permanently empty
        and the "first frame is already AA" branch permanently dead.
        """
        canvas = self._plot(qapp)
        quality = canvas._quality
        key = quality._aa_memo_key()
        quality.latch.memo[key] = 9.0

        quality.reset_for_rebuild()

        assert quality.latch.memo_lookup(key) == pytest.approx(9.0)
        assert quality.aa_epoch_frames == 0

    def test_memo_bounded_lru(self, qapp):
        """Per-view state on a long-lived UI object has to be bounded."""
        from mf4_analyzer.ui.pg_canvas.quality import _AA_MEMO_MAX

        canvas = self._plot(qapp)
        latch = canvas._quality.latch
        assert latch.max_entries == _AA_MEMO_MAX

        for i in range(_AA_MEMO_MAX + 5):
            latch.open(f"sig-{i}", memo_key=(f"sig-{i}", 2.0))
            latch.note_frame(5.0)
            latch.close()

        assert len(latch.memo) == _AA_MEMO_MAX
        assert latch.memo_lookup(("sig-0", 2.0)) is None
        assert latch.memo_lookup(
            (f"sig-{_AA_MEMO_MAX + 4}", 2.0)
        ) == pytest.approx(5.0)

    def test_reset_and_disable_stop_the_discrete_timer(self, qapp, monkeypatch):
        """Both teardown paths must cancel a pending discrete settlement.

        A settlement armed for the geometry that just went away would fire
        ``try_enable_idle_quality`` on the NEW one without any of the restore
        transaction having run.
        """
        canvas = self._plot(qapp)
        self._hands_off(monkeypatch)
        quality = canvas._quality

        quality.discrete_timer.start()
        assert quality.discrete_timer.isActive() is True
        quality.reset_for_rebuild()
        assert quality.discrete_timer.isActive() is False

        quality.discrete_timer.start()
        assert quality.discrete_timer.isActive() is True
        quality.disable_interactive_quality()
        assert quality.discrete_timer.isActive() is False

    # -- end to end through the restore transaction -----------------------

    XLIM = (10.0, 25.0)

    def _overlay_rows(self, n_curves=2, n_points=250_000, fs=5_000.0):
        t = np.arange(n_points, dtype=np.float64) / fs
        return [
            (
                f"CH{i}",
                True,
                t,
                100.0 * np.sin(2 * np.pi * (0.5 + 0.1 * i) * t),
                "#1769e0",
                "Nm",
                "fileA",
            )
            for i in range(n_curves)
        ]

    def _switch_away_and_back(self, qapp, canvas, rows):
        """Reproduce the product restore transaction, stopping before settle."""
        from PyQt5.QtCore import QCoreApplication

        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=False,
            render_context_key=("first-visit", "A"),
        )
        canvas.restore_visible_xlim(self.XLIM)
        QCoreApplication.processEvents()
        ylims = canvas.get_visible_ylims()
        assert canvas._quality._idle_aa_density_ok() is True, (
            "premise: this shape is affordable at the real geometry"
        )

        canvas.plot_channels(
            rows,
            mode="overlay",
            defer_first_frame=True,
            render_context_key=("switch-back", "A"),
        )
        canvas.restore_visible_xlim(self.XLIM, flush=False)
        canvas.restore_visible_ylims(ylims)

    def test_view_restore_with_cheap_memo_lands_aa_on_the_first_frame(
        self, qapp, monkeypatch,
    ):
        """G3: returning to a View measured cheap shows no 锯齿→平滑 flicker.

        ``settle_view_restore`` returns with AA already on, so the first frame
        Qt paints after the switch is the antialiased one — as opposed to
        today's non-AA frame, 150 ms, then a visible swap.
        """
        canvas = _pg_canvas(qapp)
        canvas.resize(1600, 950)
        self._hands_off(monkeypatch)
        rows = self._overlay_rows()
        self._switch_away_and_back(qapp, canvas, rows)

        quality = canvas._quality
        key = quality._aa_memo_key()
        assert key is not None
        quality.latch.memo[key] = 12.0

        canvas.settle_view_restore()

        assert quality.aa_on is True
        assert quality.timer.isActive() is False
        assert quality.discrete_timer.isActive() is False

    def test_view_restore_without_memo_settles_on_the_next_turn(
        self, qapp, monkeypatch,
    ):
        """No memo yet (first return): decide next turn, not in 150 ms."""
        from PyQt5.QtCore import QCoreApplication

        canvas = _pg_canvas(qapp)
        canvas.resize(1600, 950)
        self._hands_off(monkeypatch)
        rows = self._overlay_rows()
        self._switch_away_and_back(qapp, canvas, rows)

        quality = canvas._quality
        assert quality.latch.memo_lookup(quality._aa_memo_key()) is None

        canvas.settle_view_restore()

        assert quality.discrete_timer.isActive() is True
        assert quality.timer.isActive() is False
        assert quality.timer.interval() == 150

        QCoreApplication.processEvents()
        assert quality.aa_on is True


class TestPresentationPaintAcknowledgement:
    """The transition seam acknowledges one final-geometry natural paint.

    This is intentionally a canvas-level protocol test, not a transition
    controller test.  The controller owns timing and image composition; the
    canvas only proves that the real GraphicsView has painted the final
    restored target without forcing a paint or borrowing quality settlement.
    """

    XLIM = (0.2, 0.8)

    @staticmethod
    def _drain_events():
        from PyQt5.QtCore import QCoreApplication

        # ``update()`` is asynchronous.  A second pass also drains the
        # GraphicsView's deferred viewport update under offscreen Qt.
        QCoreApplication.processEvents()
        QCoreApplication.processEvents()

    def _settled_canvas(self, qapp):
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(
            _five_channel_rows(),
            mode="subplot",
            defer_first_frame=True,
            render_context_key=("presentation-ack", "target"),
        )
        canvas.restore_visible_xlim(self.XLIM, flush=False)
        canvas.restore_visible_ylims({})
        canvas.settle_view_restore()
        self._drain_events()
        return canvas

    def test_acknowledges_once_after_a_completed_final_restore(
        self, qapp, monkeypatch,
    ):
        """The request neither flushes nor settles; Qt's paint is the proof."""
        canvas = self._settled_canvas(qapp)
        acknowledged = []
        canvas.presentation_paint_acknowledged.connect(acknowledged.append)

        monkeypatch.setattr(
            canvas,
            "_flush_pending_refresh",
            lambda: pytest.fail("paint-ack request must not flush data"),
        )
        monkeypatch.setattr(
            type(canvas._quality),
            "settle_after_discrete_render",
            lambda _quality: pytest.fail("paint-ack request must not settle quality"),
        )
        assert canvas._quality.timer.interval() == 150

        canvas.request_presentation_paint_ack("final")
        assert acknowledged == []
        self._drain_events()

        assert acknowledged == ["final"]
        assert canvas._quality.timer.interval() == 150

        # Another ordinary paint cannot replay the one-shot acknowledgement.
        canvas._glw.viewport().update()
        self._drain_events()
        assert acknowledged == ["final"]

    def test_request_before_settle_never_acknowledges_the_placeholder_frame(
        self, qapp,
    ):
        """A caller must arm after the X → Y → final-settle transaction."""
        canvas = _pg_canvas(qapp)
        canvas.plot_channels(
            _five_channel_rows(),
            mode="subplot",
            defer_first_frame=True,
            render_context_key=("presentation-ack", "not-final"),
        )
        canvas.restore_visible_xlim(self.XLIM, flush=False)
        acknowledged = []
        canvas.presentation_paint_acknowledged.connect(acknowledged.append)

        canvas.request_presentation_paint_ack("too-early")
        self._drain_events()
        assert acknowledged == []

        canvas.restore_visible_ylims({})
        canvas.settle_view_restore()
        self._drain_events()
        assert acknowledged == [], "settling must not revive a rejected request"

    def test_generation_clear_and_replacement_invalidate_stale_ack(
        self, qapp,
    ):
        canvas = self._settled_canvas(qapp)
        acknowledged = []
        canvas.presentation_paint_acknowledged.connect(acknowledged.append)

        canvas.request_presentation_paint_ack("old")
        stale_token = canvas._presentation_paint_ack_token()
        assert stale_token is not None
        canvas.clear()
        canvas._presentation_paint_acked(stale_token)
        self._drain_events()
        assert acknowledged == []

        canvas.plot_channels(
            _five_channel_rows(),
            mode="subplot",
            defer_first_frame=True,
            render_context_key=("presentation-ack", "replacement"),
        )
        canvas.restore_visible_xlim(self.XLIM, flush=False)
        canvas.restore_visible_ylims({})
        canvas.settle_view_restore()
        self._drain_events()

        canvas.request_presentation_paint_ack("new")
        self._drain_events()
        assert acknowledged == ["new"]

    def test_hide_resize_geometry_and_dpr_invalidate_without_ack(
        self, qapp, monkeypatch,
    ):
        canvas = self._settled_canvas(qapp)
        acknowledged = []
        canvas.presentation_paint_acknowledged.connect(acknowledged.append)

        canvas.request_presentation_paint_ack("hidden")
        canvas.hide()
        self._drain_events()
        canvas.show()
        self._drain_events()
        assert acknowledged == []

        canvas.request_presentation_paint_ack("resized")
        stale_token = canvas._presentation_paint_ack_token()
        assert stale_token is not None
        canvas.resize(canvas.width() + 1, canvas.height())
        canvas._presentation_paint_acked(stale_token)
        self._drain_events()
        assert acknowledged == []

        canvas.request_presentation_paint_ack("dpr")
        stale_token = canvas._presentation_paint_ack_token()
        assert stale_token is not None
        monkeypatch.setattr(canvas._glw, "devicePixelRatioF", lambda: 2.0)
        canvas._presentation_paint_acked(stale_token)
        self._drain_events()
        # A single DPR change is re-snapshotted. The paint that matches the
        # new geometry acknowledges; only geometry that keeps moving cancels.
        assert acknowledged == ["dpr"]

    def test_clear_emits_presentation_content_invalidated(self, qapp):
        canvas = self._settled_canvas(qapp)
        seen = []

        def _mark():
            seen.append(True)

        canvas.presentation_content_invalidated.connect(_mark)
        canvas.clear()
        assert seen == [True]


# -- Sample-point layer (spec 2026-12-04 §4, plan T2/T3) -------------------


def _sp_native_fd(channels, *, layout="native", source_kind="mdf"):
    """channels: name -> (time, values, validity-or-None)."""
    from mf4_analyzer.io.file_data import FileData
    from mf4_analyzer.io.native_signal_store import (
        AxisSpec,
        ChannelSpec,
        NativeSignalStore,
    )

    axes = []
    specs = []
    for i, (name, (time, values, validity)) in enumerate(channels.items()):
        axis_id = f"ax{i}"
        axes.append(AxisSpec(
            axis_id, f"clk-{i}", "time", "s", np.asarray(time, dtype=float),
        ))
        specs.append(ChannelSpec(
            i, 1, name, axis_id, np.asarray(values, dtype=float),
            unit="Nm", validity=validity,
        ))
    store = NativeSignalStore.build(f"sp-{source_kind}", tuple(axes), tuple(specs))
    return FileData.from_native_store(
        f"sp-{source_kind}.mf4", store,
        source_metadata={"source_kind": source_kind, "layout": layout},
    )


def _sp_binding_rows(fd, names, *, fid="f0", colors=None):
    """Mirror window._build_time_plot_data's native row (display binding)."""
    from mf4_analyzer.io.signal_access import read_signal
    from mf4_analyzer.ui.sample_point_policy import sample_points_supported
    from mf4_analyzer.ui.time_curve_bindings import build_native_display_binding
    from mf4_analyzer.ui.time_xaxis import make_native_query

    rows = []
    for name in names:
        series = read_signal(fd, name)
        query = make_native_query(fd, series)
        binding = build_native_display_binding(
            source_fid=fid,
            channel=name,
            query=query,
            display_x=series.time,
            display_y=series.values,
            record_indices=np.arange(len(series.values), dtype=np.int64),
        )
        meta = {
            "appearance_ref": {"kind": "channel", "fid": fid, "channel": name},
            "native_query": binding,
            "display_binding": binding,
            "point_marker": binding.point_marker,
            "sample_points": sample_points_supported(fd),
        }
        color = (colors or {}).get(name, "#1769e0")
        rows.append((
            name, True, binding.display_x, binding.display_y, color, "Nm", fid,
            meta,
        ))
    return rows


def _sp_canvas(qapp, width=900, height=420):
    from PyQt5.QtCore import QCoreApplication

    canvas = _pg_canvas(qapp)
    canvas.resize(width, height)
    canvas.show()
    QCoreApplication.processEvents()
    return canvas


def _sp_zoom(canvas, lo, hi):
    from PyQt5.QtCore import QCoreApplication

    canvas._primary_xaxis_ax.set_xlim(float(lo), float(hi))
    QCoreApplication.processEvents()
    canvas._flush_pending_refresh()
    QCoreApplication.processEvents()


def _sp_line(canvas, name):
    for ck, n, (_axis, line) in canvas._channel_lines.composite_items():
        if n == name:
            return ck, line.plot_data_item
    raise AssertionError(f"no line {name!r}")


def _sp_symbol_xy(pdi):
    if pdi.opts.get("symbol") is None:
        return None
    x, y = pdi.getData()
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(x) & np.isfinite(y)
    return x[keep], y[keep]


class TestSamplePointLayer:
    FS = 1000.0

    def _fast(self, seconds=10.0, fs=None):
        fs = fs or self.FS
        t = np.arange(int(seconds * fs)) / fs
        return t, np.sin(2 * np.pi * 3.0 * t) * 50.0 + 0.01 * np.arange(t.size)

    def test_full_view_is_a_line_and_zoom_draws_only_records(self, qapp):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            canvas._refresh_visible_data()
            ck, pdi = _sp_line(canvas, "torque")
            assert pdi.opts.get("symbol") is None
            assert pdi.opts["pen"].style() == Qt.SolidLine

            _sp_zoom(canvas, 2.0, 2.05)
            assert canvas._sample_points.is_active(ck)
            xs, ys = _sp_symbol_xy(pdi)
            in_view = (t >= 2.0) & (t <= 2.05)
            # every record in view is a dot; dots outside the view are the
            # display buffer + halo, and still records (checked below)
            assert np.all(np.isin(t[in_view], xs))
            idx = np.searchsorted(t, xs)
            np.testing.assert_array_equal(t[idx], xs)
            np.testing.assert_array_equal(y[idx], ys)
            assert pdi.opts["pen"].style() == Qt.DashLine
        finally:
            canvas.close()
            fd.close_source()

    def test_sparse_first_frame_draws_dots_without_a_gesture(self, qapp):
        t = np.arange(40) / 10.0
        fd = _sp_native_fd({"slow": (t, np.sin(t), None)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["slow"]), mode="subplot")
            ck, pdi = _sp_line(canvas, "slow")
            assert canvas._sample_points.is_active(ck)
            xs, _ys = _sp_symbol_xy(pdi)
            np.testing.assert_array_equal(np.sort(xs), t)
        finally:
            canvas.close()
            fd.close_source()

    def test_dense_first_frame_pays_no_extra_refresh(self, qapp, monkeypatch):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        canvas = _sp_canvas(qapp)
        calls = []
        original = _renderer_cls()._refresh_visible_data

        def counted(renderer_self, **kwargs):
            calls.append(1)
            return original(renderer_self, **kwargs)

        monkeypatch.setattr(_renderer_cls(), "_refresh_visible_data", counted)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            assert calls == []
        finally:
            canvas.close()
            fd.close_source()

    def test_decimating_bucket_budget_still_draws_only_records(self, qapp, monkeypatch):
        from mf4_analyzer.ui.pg_canvas import renderer as renderer_mod

        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            # Any budget squeeze (interactive / ink / dense stack) lands here.
            monkeypatch.setattr(
                renderer_mod, "bucket_width_for", lambda *a, **k: 4,
            )
            _sp_zoom(canvas, 2.0, 2.08)
            ck, pdi = _sp_line(canvas, "torque")
            assert canvas._sample_points.is_active(ck)
            xs, ys = _sp_symbol_xy(pdi)
            in_view = (t >= 2.0) & (t <= 2.08)
            assert xs.size >= int(in_view.sum())
            idx = np.searchsorted(t, xs)
            np.testing.assert_array_equal(t[idx], xs)
            np.testing.assert_array_equal(y[idx], ys)
        finally:
            canvas.close()
            fd.close_source()

    def test_invalid_run_and_clock_reset_get_no_line_and_no_dot(self, qapp):
        # 0..0.039 s, then clock resets to 0.020 s and runs on.
        first = np.arange(40) / 1000.0
        second = 0.020 + np.arange(40) / 1000.0
        t = np.concatenate([first, second])
        y = np.concatenate([np.full(40, 1.0), np.full(40, 5.0)])
        invalid = np.zeros(t.size, dtype=bool)
        invalid[10:15] = True
        y_raw = y.copy()
        y_raw[10:15] = 999.0
        fd = _sp_native_fd({"reset": (t, y_raw, invalid)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["reset"]), mode="subplot")
            _sp_zoom(canvas, 0.0, 0.06)
            ck, pdi = _sp_line(canvas, "reset")
            assert canvas._sample_points.is_active(ck)
            x, yd = (np.asarray(v, dtype=float) for v in pdi.getData())
            # no dot / line vertex at the invalid samples
            assert not np.any(np.isfinite(yd) & (yd == 999.0))
            # the reset is a NaN break: no finite segment joins 0.039 -> 0.020
            finite = np.isfinite(x) & np.isfinite(yd)
            for i in range(len(x) - 1):
                if finite[i] and finite[i + 1]:
                    assert x[i + 1] >= x[i], "line joins across the clock reset"
                    assert not (yd[i] == 1.0 and yd[i + 1] == 5.0)
            # invalid run breaks the line: 0.009 -> 0.015 is not one segment
            for i in range(len(x) - 1):
                if finite[i] and finite[i + 1]:
                    assert not (x[i] < 0.010 and x[i + 1] > 0.014)
        finally:
            canvas.close()
            fd.close_source()

    def test_channels_switch_independently(self, qapp):
        fast_t, fast_y = self._fast(seconds=4.0)
        slow_t = np.arange(200) / 50.0
        slow_y = np.cos(slow_t)
        fd = _sp_native_fd({
            "fast": (fast_t, fast_y, None),
            "slow": (slow_t, slow_y, None),
        })
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(
                _sp_binding_rows(fd, ["fast", "slow"]), mode="subplot",
            )
            _sp_zoom(canvas, 1.0, 2.0)
            fast_ck, fast_pdi = _sp_line(canvas, "fast")
            slow_ck, slow_pdi = _sp_line(canvas, "slow")
            assert not canvas._sample_points.is_active(fast_ck)
            assert fast_pdi.opts.get("symbol") is None
            assert canvas._sample_points.is_active(slow_ck)
            assert slow_pdi.opts.get("symbol") == "o"
        finally:
            canvas.close()
            fd.close_source()

    def test_hysteresis_band_holds_the_previous_mode(self):
        from mf4_analyzer.ui.pg_canvas.sample_points import SamplePointLayer

        layer = SamplePointLayer()
        layer.register("k")
        t = np.arange(1000, dtype=float)
        # 100 records in 700 px -> 7 px: inside the band.
        assert layer.decide("k", t, (0.0, 99.0), 700) is False
        assert layer.decide("k", t, (0.0, 99.0), 900) is True   # 9 px enters
        for width in (700, 650, 790, 700):
            assert layer.decide("k", t, (0.0, 99.0), width) is True
        assert layer.decide("k", t, (0.0, 99.0), 590) is False  # 5.9 px leaves
        for width in (700, 790, 610):
            assert layer.decide("k", t, (0.0, 99.0), width) is False
        # The record cap wins regardless of spacing.
        assert layer.decide("k", t, (0.0, 999.0), 10 ** 6) is True
        big = np.arange(5000, dtype=float)
        assert layer.decide("k", big, (0.0, 2500.0), 10 ** 6) is False

    def test_back_to_full_view_matches_the_plain_curve(self, qapp):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        plain_rows = _sp_binding_rows(fd, ["torque"])
        plain_rows = [row[:7] + ({**row[7], "sample_points": False},) for row in plain_rows]
        canvas = _sp_canvas(qapp)
        reference = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            reference.plot_channels(plain_rows, mode="subplot")
            full = canvas.get_visible_xlim()
            ck, pdi = _sp_line(canvas, "torque")
            pen_before = QPen_snapshot(pdi)
            _sp_zoom(canvas, 2.0, 2.05)
            assert canvas._sample_points.is_active(ck)
            _sp_zoom(canvas, *full)
            _sp_zoom(reference, *full)
            assert not canvas._sample_points.is_active(ck)
            _ref_ck, ref_pdi = _sp_line(reference, "torque")
            for got, want in zip(pdi.getData(), ref_pdi.getData()):
                np.testing.assert_array_equal(
                    np.asarray(got, dtype=float), np.asarray(want, dtype=float),
                )
            assert pdi.opts.get("symbol") is None
            assert QPen_snapshot(pdi) == pen_before
        finally:
            canvas.close()
            reference.close()
            fd.close_source()

    def test_point_mode_is_never_raster_backed(self, qapp, monkeypatch):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            ck, _pdi = _sp_line(canvas, "torque")
            # Force the ink leg to admit this line, as a high-ink row would.
            canvas._ink_raster_admitted.add(ck)
            canvas._line_ink_state[ck] = (1e9, True)
            assert canvas._raster_backend_eligible(ck) is True
            _sp_zoom(canvas, 2.0, 2.05)
            assert canvas._sample_points.is_active(ck)
            assert canvas._raster_backend_eligible(ck) is False
            assert canvas._dense_raster.entry_for(ck) is None
        finally:
            canvas.close()
            fd.close_source()

    def test_range_key_carries_the_mode_bit(self, qapp):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            _sp_zoom(canvas, 2.0, 2.5)
            ck, _pdi = _sp_line(canvas, "torque")
            assert canvas._last_range_key[ck][-1] == ("sample_points", False)
            _sp_zoom(canvas, 2.0, 2.05)
            assert canvas._last_range_key[ck][-1] == ("sample_points", True)
        finally:
            canvas.close()
            fd.close_source()

    def test_view_restore_still_refreshes_exactly_once(self, qapp, monkeypatch):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        rows = _sp_binding_rows(fd, ["torque"])
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(
                rows, mode="subplot", defer_first_frame=False,
                render_context_key=("sp", "A"),
            )
            canvas.restore_visible_xlim((2.0, 2.05))
            ylims = canvas.get_visible_ylims()
            canvas.plot_channels(
                rows, mode="subplot", defer_first_frame=True,
                render_context_key=("sp", "B"),
            )
            calls = []
            original = _renderer_cls()._refresh_visible_data

            def counted(renderer_self, **kwargs):
                calls.append(1)
                return original(renderer_self, **kwargs)

            monkeypatch.setattr(_renderer_cls(), "_refresh_visible_data", counted)
            canvas.restore_visible_xlim((2.0, 2.05), flush=False)
            canvas.restore_visible_ylims(ylims)
            canvas.settle_view_restore()
            assert len(calls) == 1
            ck, pdi = _sp_line(canvas, "torque")
            assert canvas._sample_points.is_active(ck)
            assert pdi.opts.get("symbol") == "o"
        finally:
            canvas.close()
            fd.close_source()


    # -- T3: pen, switch, compatibility -----------------------------------

    def _with_companion(self, fd, t, y):
        rows = _sp_binding_rows(fd, ["torque"])
        meta = {
            "companion_of": "torque",
            "dash": True,
            "appearance_ref": {"kind": "companion", "fid": "f0", "channel": "torque"},
        }
        rows.append((
            "torque (LP)", True, rows[0][2], np.asarray(y) * 0.5, "#1769e0",
            "Nm", "f0", meta,
        ))
        return rows

    def test_companion_never_gets_dots_and_keeps_its_pen(self, qapp):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(self._with_companion(fd, t, y), mode="subplot")
            _ck, comp = _sp_line(canvas, "torque (LP)")
            before = QPen_snapshot(comp)
            _sp_zoom(canvas, 2.0, 2.05)
            raw_ck, raw = _sp_line(canvas, "torque")
            assert canvas._sample_points.is_active(raw_ck)
            assert raw.opts.get("symbol") == "o"
            assert comp.opts.get("symbol") is None
            assert QPen_snapshot(comp) == before
        finally:
            canvas.close()
            fd.close_source()

    def test_switch_off_matches_the_plain_path_and_restores_the_pen(self, qapp):
        t, y = self._fast()
        fd = _sp_native_fd({"torque": (t, y, None)})
        plain = [
            row[:7] + ({**row[7], "sample_points": False},)
            for row in _sp_binding_rows(fd, ["torque"])
        ]
        canvas = _sp_canvas(qapp)
        reference = _sp_canvas(qapp)
        try:
            canvas.plot_channels(_sp_binding_rows(fd, ["torque"]), mode="subplot")
            reference.plot_channels(plain, mode="subplot")
            ck, pdi = _sp_line(canvas, "torque")
            pen_before = QPen_snapshot(pdi)
            _sp_zoom(canvas, 2.0, 2.05)
            _sp_zoom(reference, 2.0, 2.05)
            assert pdi.opts.get("symbol") == "o"
            canvas.set_sample_points_enabled(False)
            assert not canvas._sample_points.is_active(ck)
            assert pdi.opts.get("symbol") is None
            assert QPen_snapshot(pdi) == pen_before
            _ref_ck, ref_pdi = _sp_line(reference, "torque")
            for got, want in zip(pdi.getData(), ref_pdi.getData()):
                np.testing.assert_array_equal(
                    np.asarray(got, dtype=float), np.asarray(want, dtype=float),
                )
            canvas.set_sample_points_enabled(True)
            assert canvas._sample_points.is_active(ck)
            assert pdi.opts.get("symbol") == "o"
        finally:
            canvas.close()
            reference.close()
            fd.close_source()

    @pytest.mark.parametrize("kind", ["native-blf", "legacy-table", "plain-tuple"])
    def test_non_native_sources_never_get_dots(self, qapp, kind):
        t, y = self._fast()
        fd = None
        if kind == "native-blf":
            # A native store from a source not (yet) in SAMPLE_POINT_SOURCES.
            fd = _sp_native_fd({"torque": (t, y, None)}, source_kind="blf")
            rows = _sp_binding_rows(fd, ["torque"])
            assert rows[0][7]["sample_points"] is False
        elif kind == "legacy-table":
            # legacy-axis MF4 / CSV / WWT rows: appearance meta, no native query
            rows = [("torque", True, t, y, "#1769e0", "Nm", "f0",
                     {"appearance_ref": {"kind": "channel", "fid": "f0",
                                         "channel": "torque"}})]
        else:
            rows = [("torque", True, t, y, "#1769e0", "Nm", "f0")]
        canvas = _sp_canvas(qapp)
        try:
            canvas.plot_channels(rows, mode="subplot")
            _ck, pdi = _sp_line(canvas, "torque")
            before = QPen_snapshot(pdi)
            _sp_zoom(canvas, 2.0, 2.05)
            assert pdi.opts.get("symbol") is None
            assert QPen_snapshot(pdi) == before
            assert not canvas._sample_points.active_keys()
        finally:
            canvas.close()
            if fd is not None:
                fd.close_source()


def QPen_snapshot(pdi):
    pen = pdi.opts["pen"]
    return (int(pen.style()), float(pen.widthF()), pen.color().name(), pen.isCosmetic())


def test_dual_cursor_statistics_match_finite_extrema(qapp, qtbot):
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    t = np.arange(5.0)
    canvas.plot_channels([("sparse", True, t, np.array([0., np.nan, 2., np.nan, 4.]), "#1769e0", "", "f")])
    row = canvas.evaluate_dual_cursor(0, 4)[0]
    assert (row.min_value, row.max_value, row.avg_value) == (0, 4, 2)
    row = canvas.evaluate_dual_cursor(1, 1)[0]
    assert (row.min_value, row.max_value, row.avg_value, row.diagnostic) == (None, None, None, "无有效样本")


def _review_time_plot_host(source):
    from types import SimpleNamespace

    return SimpleNamespace(
        channel_list=SimpleNamespace(
            get_file_data=lambda fid: source if fid == "f0" else None,
            checked_axis_groups=lambda: {},
        ),
        files={"f0": source},
        _active_time_curve_bindings=lambda _view: [],
        _filter_suffix=lambda _spec: "LP",
    )


def test_imported_can_holds_never_get_measured_cursor_rings(qapp, qtbot, tmp_path):
    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY
    from mf4_analyzer.ui.main_window.window import MainWindow
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    path = write_sample_blf(tmp_path / "bus.blf")
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    source = DEFAULT_SOURCE_ADAPTER_REGISTRY.adapter_for(path).load_sources(
        path, context={"dbc_paths": [str(dbc)]},
    )[0].file_data
    result = MainWindow._build_time_plot_data(
        _review_time_plot_host(source), checked=[("f0", "Speed", "#1769e0")], range_enabled=False,
    )
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    canvas.plot_channels(result.rows)
    _, (reading,), rings = canvas._cursor._collect_single_cursor(0.0)
    assert reading.current_value == 20.0
    assert reading.single_value_approximate
    assert not rings
    _, (reading,), rings = canvas._cursor._collect_single_cursor(0.1)
    assert reading.sample_time == pytest.approx(0.05, abs=1e-6)
    assert len(rings) == 1
    # Before the first representable observation, the interval only has fills.
    assert canvas.evaluate_dual_cursor(0, 0.04)[0].min_value is None


def test_computed_curves_keep_pin_values_without_measured_rings(qapp, qtbot, tmp_path):
    from asammdf import MDF, Signal

    from mf4_analyzer.io.source_adapters import DEFAULT_SOURCE_ADAPTER_REGISTRY
    from mf4_analyzer.signal.channel_recipe import DeriveEntry
    from mf4_analyzer.ui.main_window.window import MainWindow

    t = np.arange(401) / 100
    path = tmp_path / "clocks.mf4"
    with MDF(version="4.10") as mdf:
        mdf.append([Signal(np.sin(t), t, name="fast")])
        mdf.append([Signal(np.sin(t[::4]), t[::4], name="slow")])
        mdf.save(path)
    source = DEFAULT_SOURCE_ADAPTER_REGISTRY.adapter_for(path).load_sources(path)[0].file_data
    source.data["double"] = 2 * source.data["slow"]
    source.channels.append("double")
    entry = DeriveEntry("double", "", "single", fn="mul", src="slow", param=2)
    source.channel_edits.record_derive(entry)
    built = MainWindow._build_time_plot_data(
        _review_time_plot_host(source),
        checked=[("f0", "slow", "#1769e0"), ("f0", "double", "#008855")],
        range_enabled=False,
        time_filter={"enabled": True, "spec": {"kind": "low", "cutoff": 3, "order": 4}},
    )
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    canvas.plot_channels(built.rows)
    sample = canvas._cursor.evaluate_single_cursor_sample(0.01)
    computed = [row for row in sample.channels if row.read_mode == "computed"]
    assert len(computed) == 3
    assert all(row.current_value is not None for row in computed)
    slow = next(row for row in sample.channels if row.channel_label.endswith("slow"))
    assert slow.read_mode == "interpolated"
    _, _, rings = canvas._cursor._collect_single_cursor(0.01)
    assert rings == []
    _, _, rings = canvas._cursor._collect_single_cursor(0.0)
    assert [ring[1] for ring in rings] == [0.0]
    assert not canvas._cursor._exact_sample_rings([0.01])
    assert not any(key in canvas._cursor._computed_curves for key, *_ in rings)


def _paused_recording():
    """5 s at 0, one blank row, then 5 s at 1 starting at 100 s."""
    t = np.r_[np.arange(5000) / 1000, 5.0, 100 + np.arange(5000) / 1000]
    return t, np.r_[np.zeros(5000), np.nan, np.ones(5000)]


def _strokes_over_pause(curve, lo=5.0, hi=100.0):
    """Segments joining both sides, on either of pyqtgraph's two paint routes."""
    path = curve.getPath()
    points = [path.elementAt(i) for i in range(path.elementCount())]
    joined = [(a.x, b.x) for a, b in zip(points, points[1:]) if b.isLineTo()]
    assert joined
    curve._getLineSegments()
    joined += [(row[0], row[2]) for row in curve._lineSegments.ndarray().tolist()]
    return [s for s in joined if min(s) <= lo and max(s) >= hi]


@pytest.mark.parametrize("mode", ["overlay", "subplot"])
def test_pause_stays_open_after_bind_zoom_wheel_pan_and_settle(qapp, qtbot, mode):
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    t, y = _paused_recording()
    canvas.plot_channels([("a", True, t, y, "#1769e0", "u", "fid-1"),
                          ("b", True, t, y + 1, "#c02020", "u", "fid-1")], mode=mode)

    def check(step, breaks=1):
        for name in ("a", "b"):
            pdi = canvas._channel_lines[name][1].plot_data_item
            assert np.isnan(pdi.getData()[1]).sum() == breaks, step
            assert not _strokes_over_pause(pdi.curve), step

    def settle():
        canvas._flush_pending_refresh()
        canvas.try_enable_idle_quality()
        qapp.processEvents()

    check("bind")
    canvas.set_xlim(4.0, 101.0)
    settle()
    check("zoom")
    canvas._handle_wheel_dispatch(delta=120, modifiers=Qt.ControlModifier, x_pos=50.0, y_pos=0.0)
    settle()
    check("wheel")
    # No blank row in the drawn slice, then back.
    canvas.set_xlim(101.0, 102.0)
    settle()
    check("one side", breaks=0)
    for step in range(3):
        canvas.set_xlim(3.0 + step / 2, 102.0 + step / 2)
        canvas._refresh_visible_data(interactive=True)
        check("pan")
    settle()
    check("settled")


def test_curve_bound_without_blanks_breaks_when_its_data_gains_one(qapp, qtbot):
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    t, y = _paused_recording()
    clean = np.nan_to_num(y)
    canvas.plot_channels([("a", True, t, clean, "#1769e0", "u", "fid-1")])
    pdi = canvas._channel_lines["a"][1].plot_data_item
    kind = type(pdi.curve)
    assert _strokes_over_pause(pdi.curve)       # a time jump alone is not a gap
    pixel_width = canvas._current_pixel_width()
    from mf4_analyzer.signal._envelope_cutils import positions_envelope

    for values, joined in ((y, False), (clean, True), (y, False)):
        x, s = positions_envelope(t, values, xlim=(t[0], t[-1]), pixel_width=pixel_width)
        pdi.setData(x, s, **({} if joined else {"connect": "finite"}))
        assert bool(_strokes_over_pause(pdi.curve)) is joined
    # A gap must not cost the curve its fast stroke in gap-free windows.
    canvas.plot_channels([("a", True, t, y, "#1769e0", "u", "fid-1")])
    assert type(canvas._channel_lines["a"][1].plot_data_item.curve) is kind


def test_nothing_is_painted_inside_the_pause(qapp, qtbot):
    canvas = _pg_canvas(qapp)
    qtbot.addWidget(canvas)
    t, y = _paused_recording()
    canvas.plot_channels([("a", True, t, y, "#1769e0", "u", "fid-1")])
    canvas._flush_pending_refresh()
    qapp.processEvents()
    axis, line = canvas._channel_lines["a"]

    def pixels():
        image = canvas._glw.grab().toImage().convertToFormat(QImage.Format_RGB32)
        raw = np.frombuffer(image.constBits().asstring(image.sizeInBytes()), np.uint32)
        ratio = image.devicePixelRatio()
        vb = axis.view_box
        left, right = (vb.mapViewToScene(QPointF(x, 0)).x() * ratio for x in (8, 97))
        return raw.reshape(image.height(), -1)[:, int(left):int(right)].copy(), raw.copy()

    pause, everything = pixels()
    line.plot_data_item.curve.setOpacity(0)
    bare_pause, bare = pixels()
    assert pause.size and (everything != bare).any()
    assert (pause == bare_pause).all()
