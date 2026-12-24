"""OrderMixin: COT Order analysis worker dispatch and render methods."""

from dataclasses import dataclass, replace
from functools import partial

import numpy as np

from ...io.signal_access import has_independent_time

from PyQt5.QtWidgets import QMessageBox

from ... import db_reference
from ...signal import (
    assess_speed_for_order,
    order_angle_sample_count,
    resolve_order_nfft,
    revolutions_from_rpm,
)
from ...signal.analysis_defaults import DEFAULT_ANALYSIS_WINDOW, DEFAULT_ORDER_RES
from ...signal.adaptive import angle_sample_count_from_revolutions
from ...signal.fft import unconstrained_window_nfft
from ...signal.order import order_facts_from_result
from ...signal.spectrogram import SpectrogramAnalyzer
from ..pg_canvas.heatmap_canvas import DEFAULT_HEATMAP_INTERP
from ...qt_analysis_shared import amplitude_mode_is_db
from ...spectrogram_resources import AnalysisBudgetError, spectrogram_resources
from ..analysis_jobs import AnalysisJobSkipped, DeferredAnalysisJob
from ..compute_feedback import ComputeOutcome
from ..inspector_sections._effective_facts import common_span_warning
from ..analysis_result_state import bind_result, mark_pending, snapshot_request
from ._sentinel import _INSPECTOR_TIME_RANGE
from .heatmap_targets import continuous_clock, heatmap_source_revision, independent_range_error
from .pane_sampling import effective_pane_fs
from ._state_holders import (
    OrderHeatmapRenderInputs,
    canvas_previous_db_reference,
    composite_source_id,
    heatmap_slice_snapshot,
    widget_raster_metrics,
)
from .ultraview_coordinator import notify_ultraview_plot


def _order_working_set(sig, rpm, t, params):
    """Conservative COT bound from resident inputs, or ``None`` if unknowable.

    ``max|rpm| * duration`` bounds the real revolutions (the integral of
    ``|rpm|``) from above without allocating a length-``n`` temporary.
    """
    from ...signal.order_cot import estimate_cot_working_set

    rpm_arr = np.asarray(rpm)
    t_arr = np.asarray(t)
    if rpm_arr.size == 0 or t_arr.size == 0:
        return None
    peak_rpm = max(float(np.max(rpm_arr)), -float(np.min(rpm_arr)))
    duration = float(t_arr[-1]) - float(t_arr[0])
    if not (np.isfinite(peak_rpm) and np.isfinite(duration)) or duration < 0:
        return None
    return estimate_cot_working_set(
        len(sig), revolutions=peak_rpm / 60.0 * duration,
        duration_s=duration, params=params,
    )


def _order_native_signal(fd, ch, time_range, rejections=None):
    """Prepare once, retaining the recorded clock for RPM and the analysis clock for COT."""
    from ...analysis_signal_prepare import load_native_channel

    reason = independent_range_error(fd, ch, time_range)
    if not reason:
        prepared = load_native_channel(fd, ch, time_range)
        if prepared.status == "ready" and prepared.target_fs is not None:
            return prepared
        reason = prepared.reason or "时间轴无效"
    if rejections is not None:
        rejections.append(f"{ch}: {reason}")
    return None


@dataclass(frozen=True)
class _OrderPeriod:
    """The samples one order run may load. The saved request is not changed."""

    load_range: tuple | None
    # Shown with the result. Only set when the speed covers less than the request.
    facts: dict | None = None
    refusal: str = ""


class OrderMixin:
    """Domain adapter for COT Order input collection and rendering.

    ``AnalysisJobService`` owns worker lifecycle, FIFO queueing and progress;
    every job carries its own cache/render context back to this mixin.
    """

    def _order_sig_for(self, source, time_range=_INSPECTOR_TIME_RANGE, *, rejections=None):
        """Fetch + range-gate an explicit Order signal source ``(fid, ch)``.
        Returns ``(t, sig)`` or ``(None, None)``. V7b: the split queue must
        fetch a NON-focused pane's source, not the inspector selection."""
        if not source:
            return None, None
        fid, ch = source
        if fid not in self.files:
            return None, None
        fd = self.files[fid]
        if time_range is _INSPECTOR_TIME_RANGE:
            resolver = getattr(self, "_resolve_job_time_range", None)
            if callable(resolver):
                time_range = resolver("order", time_range)
            elif self.inspector.top.range_enabled():
                time_range = self.inspector.top.range_values()
            else:
                time_range = None
        if has_independent_time(fd, ch):
            prepared = _order_native_signal(fd, ch, time_range, rejections)
            return (prepared.time, prepared.values) if prepared is not None else (None, None)
        if ch not in fd.data.columns:
            return None, None
        t = fd.time_array
        sig = fd.data[ch].values
        if time_range is not None and t is not None:
            t, sig = self._mask_time_range(t, sig, time_range=time_range)
        return t, sig

    def _order_rpm_for(self, rpm_source, n, time_range=_INSPECTOR_TIME_RANGE,
                       t_sig=None, *, params=None, rejections=None):
        """Fetch + range-gate + scale an explicit Order RPM source. ``n`` is
        the signal length the rpm must match. Returns the scaled rpm array or
        ``None`` (caller skips the pane). The scale factor is the current
        inspector ``rpm_factor`` — shared across panes like the COT params.

        Multi-rate support: when the (range-gated) motor-speed channel does
        NOT match the signal length ``n`` and a signal time axis ``t_sig`` is
        supplied, the motor speed is interpolated onto ``t_sig`` (e.g. a 1 kHz
        speed channel upsampled to a 48 kHz signal axis). This NEVER downsamples
        the wideband signal — it only raises the speed to the signal's rate so
        the COT core sees three equal-length, same-time-base arrays. The motor
        speed's own time axis must be strictly increasing; otherwise alignment
        is unsafe and the pane is skipped (``None``), matching the prior
        length-mismatch behaviour. EPS: ``rpm`` is the motor speed (order base).
        """
        ctx = self.inspector.order_ctx
        p = params if isinstance(params, dict) else None

        def refuse(reason):
            if rejections is not None:
                rejections.append(reason)

        if self._order_rpm_is_manual(p):
            if p is not None and 'manual_rpm' in p:
                value = float(p['manual_rpm'])
            else:
                value = float(ctx.manual_rpm())
            return np.full(int(n), value, dtype=float)
        if not rpm_source:
            return refuse("未选择转速通道")
        fid, ch = rpm_source
        fd = self.files.get(fid)
        independent = has_independent_time(fd, ch)
        if fd is None or (not independent and ch not in fd.data.columns):
            return refuse("转速通道已移除，请重新选择")
        if p is not None and 'rpm_factor' in p:
            factor = p['rpm_factor']
        else:
            factor = self.inspector.order_ctx.rpm_factor()
        if time_range is _INSPECTOR_TIME_RANGE:
            resolver = getattr(self, "_resolve_job_time_range", None)
            if callable(resolver):
                time_range = resolver("order", time_range)
            elif self.inspector.top.range_enabled():
                time_range = self.inspector.top.range_values()
            else:
                time_range = None
        unit = str((getattr(fd, "channel_units", None) or {}).get(ch, "") or "")
        rpm_invalid = None
        if independent:
            from ...io.signal_access import SignalAccessError, TimeSpan, read_signal
            span = None
            halo = 0
            if time_range is not None:
                span = TimeSpan(float(time_range[0]), float(time_range[1]))
                halo = 1
            try:
                series = read_signal(fd, ch, span=span, neighbor_halo=halo)
            except (SignalAccessError, TypeError, ValueError) as issue:
                return refuse(f"{ch}: {issue}")
            rpm = np.asarray(series.values)
            t_rpm = np.asarray(series.time, dtype=float)
            rpm_invalid = series.validity
            if not unit:
                unit = str(series.unit or "")
        else:
            rpm = np.asarray(fd.data[ch].values, dtype=float)
            t_rpm = fd.time_array
            if t_sig is None and time_range is not None:
                # Without a signal axis the speed must already match the
                # range-gated signal sample for sample (the native branch
                # gets this from read_signal's span). With t_sig, the full
                # series is kept so prepare_order_speed can cover the edges.
                t_rpm, rpm = self._mask_time_range(
                    t_rpm, rpm, time_range=time_range)
        if t_sig is None:
            from ...signal.numeric_precision import integers_exact_in_float64
            if independent and not integers_exact_in_float64(rpm):
                return refuse(f"{ch}: 转速整数样本不能精确表示为 float64")
            if rpm_invalid is not None and np.any(np.asarray(rpm_invalid, dtype=bool)):
                return refuse(f"{ch}: 转速样本含失效位，不能计算")
            if len(rpm) != n:
                return refuse("转速和信号长度不一致")
            return np.asarray(rpm, dtype=float) * float(factor)
        from ...analysis_signal_prepare import prepare_order_speed
        prepared = prepare_order_speed(
            t_sig, rpm, t_rpm,
            rpm_factor=factor,
            rpm_unit=unit,
            rpm_source=(fid, ch),
            require_full_coverage=True,
            invalid=rpm_invalid,
        )
        if (
            prepared.status != "ready"
            or prepared.values is None
            or len(prepared.values) != int(n)
        ):
            return refuse(prepared.reason or "转速不可用")
        return np.asarray(prepared.values, dtype=float)

    def _order_rpm_is_manual(self, params):
        mode = params.get('rpm_mode') if isinstance(params, dict) else None
        if mode is None:
            mode = getattr(self.inspector.order_ctx, 'rpm_mode', lambda: 'channel')()
        return mode == 'manual'

    def _order_period(self, source, rpm_source, time_range, params=None):
        """Resolve what one order run computes on, from recorded stamps alone.

        Preview, cache prediction and the job all load through this period, so
        they agree on Fs, NFFT and revolutions. Anything the two clocks cannot
        decide keeps the request, and the loaders refuse it with the real cause.
        """
        from ...analysis_signal_prepare import common_time_span

        asked = _OrderPeriod(time_range)
        if not source or not rpm_source or self._order_rpm_is_manual(params):
            return asked
        source, rpm_source = tuple(source), tuple(rpm_source)
        ctrl = self._heatmap_multi
        revisions = (ctrl.input_revision(source), ctrl.input_revision(rpm_source))
        if None in revisions:
            return asked
        span = None if time_range is None else tuple(time_range)
        key = (source, rpm_source, revisions, span)
        # A clock without a revision could change under the same key.
        reusable = all(revision[-1] is not None for revision in revisions)
        cached = ctrl.order_periods.get(key) if reusable else None
        if cached is not None:
            return cached

        def settle(period):
            if reusable:
                ctrl.order_periods.put(key, period)
            return period

        fd = self.files[source[0]]
        signal = continuous_clock(fd, source[1], span)
        speed = continuous_clock(self.files[rpm_source[0]], rpm_source[1], span)
        if (
            signal is None or speed is None or signal is speed
            or (has_independent_time(fd, source[1])
                and independent_range_error(fd, source[1], span))
        ):
            return settle(asked)
        signal, speed = np.asarray(signal), np.asarray(speed)
        if span is not None:
            signal = signal[(signal >= span[0]) & (signal <= span[1])]
        try:
            common = common_time_span(signal, speed)
        except ValueError:
            return settle(asked)
        name = "信号" if span is None else "所选信号"
        if common is None:
            return settle(replace(asked, refusal=(
                f"{name}与转速的记录时间不重叠，没有共同时段可计算："
                f"{name} {signal[0]:.3f}–{signal[-1]:.3f} s，转速 {speed[0]:.3f}–{speed[-1]:.3f} s"
            )))
        if not common.trimmed:
            return settle(asked)
        return settle(_OrderPeriod(common.span, {
            "companion": "rpm",
            "start": common.span[0], "end": common.span[1],
            "signal_start": common.requested[0], "signal_end": common.requested[1],
            "ranged": span is not None, "notable": common.notable,
        }))

    # Revolution counting and the angle-domain sample count are pure numerics
    # shared with the batch auto-NFFT resolver, so they live in
    # ``signal.adaptive``.  These two names stay as thin delegations because
    # they are the window-side contract the inspector preview provider and the
    # existing tests call.
    _order_revolutions = staticmethod(revolutions_from_rpm)
    _order_angle_sample_count = staticmethod(order_angle_sample_count)

    def _order_native_revs(self, source, speed, span, clock, params):
        """Resolve a scalar for repeat Inspector reads and cache prediction.

        ``span`` is the ``_order_period`` load range and ``clock`` describes it,
        so the clock's policy already keys a period shortened by the speed.
        """
        if clock.fs is None or independent_range_error(self.files[source[0]], source[1], span):
            return None
        if params.get("rpm_mode") == "manual":
            # A constant speed integrates exactly from the two preserved endpoints.
            rpm = self._order_rpm_for(None, 2, time_range=span, params=params)
            return self._order_revolutions(rpm, (clock.first, clock.last))
        if not speed:
            return None
        ctrl = self._heatmap_multi
        factor = params["rpm_factor"] if "rpm_factor" in params else self.inspector.order_ctx.rpm_factor()
        key = (tuple(source), ctrl.input_revision(source), clock.cache_policy,
               tuple(speed), ctrl.input_revision(speed), factor)
        revs = ctrl.order_revolutions.get(key)
        if revs is None:
            t, sig, axis = self._order_inputs(*source, span)
            if sig is None:
                return None
            rpm = self._order_rpm_for(speed, len(sig), time_range=span, t_sig=t, params=params)
            if rpm is None:
                return None
            revs = self._order_revolutions(rpm, axis[0])
            ctrl.order_revolutions.put(key, revs)
        return revs

    def _order_preview_revs(self):
        """Revolution count for the inspector auto-NFFT preview, or ``None``.

        Pull-based hook registered via ``OrderContextual.set_auto_nfft_provider``:
        fetches the currently selected order signal + RPM (gated to the inspector
        time range, mirroring ``_order_effective_params_for_source``) and returns
        total revolutions, so the displayed 自动(N) tracks ``resolve_order_nfft``
        instead of the data-blind ``samples_per_rev / order_res`` upper bound.
        Returns ``None`` when no usable selection/data exists (the preview then
        falls back to the naive estimate). Never raises — it feeds a paint path.
        """
        if hasattr(self, "_heatmap_multi") and self._heatmap_multi.selection.active("order"):
            return None
        try:
            ctx = self.inspector.order_ctx
            source = ctx.current_signal()
            if not source:
                return None
            state, idx = self._analysis_range_target("order")
            span = self._normalize_analysis_time_range(state.panes[idx].time_range)
            rpm_source = ctx.current_rpm()
            period = self._order_period(source, rpm_source, span)
            if period.refusal:
                return None
            span = period.load_range
            fd = self.files.get(source[0])
            if has_independent_time(fd, source[1]):
                from ...analysis_signal_prepare import native_channel_clock
                return self._order_native_revs(
                    source, rpm_source, span, native_channel_clock(fd, source[1], span),
                    dict(rpm_mode=ctx.rpm_mode(), manual_rpm=ctx.manual_rpm(), rpm_factor=ctx.rpm_factor()),
                )
            t, sig = self._order_sig_for(source, time_range=span)
            if sig is None or len(sig) < 2:
                return None
            rpm = self._order_rpm_for(rpm_source, len(sig), t_sig=t, time_range=span)
            if rpm is None:
                return None
            t_arr = np.asarray(t, dtype=float) if t is not None else np.array([])
            if len(t_arr) < 2 or np.any(np.diff(t_arr) <= 0):
                fs = self._order_fs_for_source(None, source, ctx.fs())
                t_arr = np.arange(len(sig), dtype=float) / float(fs)
            revs = self._order_revolutions(rpm, t_arr)
            return revs if revs > 0.0 else None
        except Exception:
            return None

    @staticmethod
    def _resolve_order_effective_params(p, rpm, t, *, revolutions=None):
        """Return COT params with a concrete NFFT for auto mode."""
        out = dict(p)
        nfft = out.get('nfft')
        auto = (
            nfft is None
            or out.get('nfft_mode') == 'auto'
            or str(nfft) == '自动'
        )
        samples_per_rev = int(out.get('samples_per_rev', 256))
        out['samples_per_rev'] = samples_per_rev
        if auto:
            n_angle = (order_angle_sample_count(samples_per_rev, rpm, t)
                       if revolutions is None
                       else angle_sample_count_from_revolutions(samples_per_rev, revolutions))
            effective = resolve_order_nfft(
                samples_per_rev,
                out.get('order_res', DEFAULT_ORDER_RES),
                n_angle,
                overlap=0.75,
            )
            out['nfft'] = int(effective)
            out['nfft_effective'] = int(effective)
            out['nfft_mode'] = 'auto'
            out['n_angle_samples'] = int(n_angle)
        else:
            effective = int(nfft)
            out['nfft'] = effective
            out['nfft_effective'] = effective
            out['nfft_mode'] = 'fixed'
        return out

    @staticmethod
    def _order_compute_cache_params(p, rpm_source, time_range):
        nfft = p.get('nfft_effective', p.get('nfft'))
        if nfft is None:
            # Unresolved auto: 'nfft_mode' and the resolution inputs below
            # already identify the request.
            nfft = 256
        rpm_mode = p.get('rpm_mode', 'channel')
        # 规约：凡进入 COT 计算的用户可调参数都必须在此登记，否则改了不刷新。
        # window is a COTParams field consumed by COTOrderAnalyzer.compute
        # (it builds the analysis window from it); registering it here keeps
        # the key field-aligned with the dataclass so a window change forces a
        # recompute instead of reusing a result built with the old window.
        out = {
            'nfft': int(nfft),
            'nfft_mode': p.get('nfft_mode', 'fixed'),
            'window': p.get('window', DEFAULT_ANALYSIS_WINDOW),
            'max_order': p.get('max_order'),
            'order_res': p.get('order_res'),
            'time_res': p.get('time_res'),
            'samples_per_rev': p.get('samples_per_rev'),
            'rpm_factor': p.get('rpm_factor'),
            'rpm_mode': rpm_mode,
            'manual_rpm': (
                float(p.get('manual_rpm', 1000.0))
                if rpm_mode == 'manual'
                else None
            ),
            'fs': p.get('fs'),
            'weighting': str(p.get('weighting', 'None')),
            'rpm_source': (
                None
                if rpm_mode == 'manual'
                else list(rpm_source) if rpm_source else None
            ),
            'time_range': time_range,
        }
        for name in ("prepare_method", "prepare_policy"):
            if p.get(name) not in (None, ""):
                out[name] = p.get(name)
        return out

    def _order_analysis_cache_key(self, fid, ch, p, rpm_source, time_range):
        params = self._order_compute_cache_params(p, rpm_source, time_range)
        # The cache is indexed by the signal fid. Reloading a separate speed
        # file cannot invalidate that index, even if the channel name matches.
        if params['rpm_source']:
            rpm_fid, rpm_ch = params['rpm_source']
            params['rpm_revision'] = heatmap_source_revision(self.files.get(rpm_fid), rpm_ch)
        return self.analysis_caches['order'].make_key(fid, ch, params)

    def _order_view_is_uncomputed(self, state) -> bool:
        """True when the View has a signal but is missing RPM or a cache hit."""
        panes = tuple(getattr(state, "panes", ()) or ())
        if not panes:
            return False
        pane = panes[0]
        sources = tuple(getattr(pane, "sources", ()) or ())
        if not sources:
            return False
        params = self._compute_params_overlay_state("order", state)
        rpm_mode = params.get("rpm_mode")
        if rpm_mode is None:
            rpm_mode = self.inspector.order_ctx.rpm_mode()
        if rpm_mode != "manual" and not getattr(pane, "rpm_source", None):
            return True
        fid, ch = sources[0]
        key = self._analysis_cache_key_for_view_source(
            "order", state, pane, 0, fid, ch,
        )
        return self.analysis_caches["order"].get(key) is None

    def _cancel_order_page_transition_cover(self, view_id=None) -> None:
        """Drop a pending Order cover before a live result replaces it."""
        token = getattr(self.chart_stack, "_page_transition_target", None)
        if token is None or token.section != "order":
            return
        if view_id is not None and str(token.view_id) != str(view_id):
            return
        self.chart_stack.cancel_page_transition("order-live-result")

    def _order_inputs(self, fid, ch, time_range, rejections=None):
        fd = self.files.get(fid)
        if has_independent_time(fd, ch):
            loaded = _order_native_signal(fd, ch, time_range, rejections)
            if loaded is None:
                return None, None, None
            recorded = loaded.original_time if loaded.original_time is not None else loaded.time
            return recorded, loaded.values, self._order_native_axis(loaded)
        t, sig = self._order_sig_for((fid, ch), time_range=time_range)
        return t, sig, None

    def _order_analysis_axis(self, fid, t, sig, fs, *, materialize=True):
        """Resolve a shared-axis signal after aligning RPM to its recorded stamps."""
        fd = self.files.get(fid)
        t_arr = np.asarray(t, dtype=float) if t is not None else np.array([])
        if len(t_arr) < 2 or np.any(np.diff(t_arr) <= 0):
            t_arr = np.arange(len(sig), dtype=float) / float(fs)
        from ...analysis_time_axis import prepare_analysis_time_axis
        # ``fs`` is the Fs field; the file's estimate only labels whether the
        # user changed it (spec 2026-12-05 sampling-rate estimate D3).
        axis, analysis_fs, facts = prepare_analysis_time_axis(
            t_arr, fs, materialize=materialize,
            default_fs=getattr(fd, "fs", None),
        )
        return axis, sig, analysis_fs, facts

    @staticmethod
    def _order_native_axis(loaded):
        return loaded.time, loaded.values, loaded.target_fs, {
            **loaded.provenance, "method": loaded.method, "policy": "native",
        }

    def _order_fs_for_source(self, state, source, fs):
        """Resolve one pane's Fs for the job, its cache key and the preview."""
        if state is None:
            state = self._analysis_state_for_dispatch('order')
        return effective_pane_fs(self.files, state, source, fs)

    def _order_effective_params_for_source(
        self, p, fid, ch, rpm_source, time_range, *, state=None,
    ):
        period = self._order_period((fid, ch), rpm_source, time_range, p)
        if period.refusal:
            return None
        time_range = period.load_range
        fd = self.files.get(fid)
        if has_independent_time(fd, ch):
            from ...analysis_signal_prepare import native_channel_clock
            clock = native_channel_clock(fd, ch, time_range)
            if clock.fs is None or clock.count < 100:
                return None
            revs = self._order_native_revs((fid, ch), rpm_source, time_range, clock, p)
            if revs is None:
                return None
            params = dict(p, fs=clock.fs, prepare_method=clock.method, prepare_policy=clock.cache_policy)
            return self._resolve_order_effective_params(params, None, None, revolutions=revs)
        t, sig = self._order_sig_for((fid, ch), time_range=time_range)
        if sig is None or len(sig) < 100:
            return None
        rpm = self._order_rpm_for(
            rpm_source, len(sig), time_range=time_range, t_sig=t, params=p)
        if rpm is None:
            return None
        fs = self._order_fs_for_source(state, (fid, ch), p.get('fs'))
        if not fs:
            return None
        t_arr, _sig, analysis_fs, _facts = self._order_analysis_axis(fid, t, sig, fs, materialize=False)
        return self._resolve_order_effective_params(dict(p, fs=analysis_fs), rpm, t_arr)

    def _warn_if_order_speed_unsuitable(self, rpm):
        ok, message = assess_speed_for_order(rpm)
        if ok:
            return True
        self.toast(message, "warning")
        self.statusBar.showMessage(message)
        return False

    def _recompute_restored_order_view(self, view_id):
        """Fill the Order cache from persisted panes; plot only if active."""
        state = self._analysis_state_by_id("order", view_id)
        if state is None:
            return
        mgr = self.analysis_managers["order"]
        is_active = mgr.get(mgr.active) is state
        plot_live = is_active and self.chart_stack.current_mode() == "order"
        if plot_live:
            self.chart_stack.ensure_analysis_page_ready("order")
        page = self._analysis_page("order")
        cache = self.analysis_caches["order"]
        jobs = []
        for pane_idx, pane in enumerate(state.panes):
            sources = pane.sources
            if not sources:
                continue
            fid, ch = sources[0]
            rpm_source = pane.rpm_source
            blocker = getattr(self, "_analysis_restore_time_range_block_reason", None)
            if callable(blocker):
                reason = blocker("order", state, pane_idx)
                if reason:
                    toast = getattr(self, "toast", None)
                    if callable(toast):
                        toast(reason, "warning")
                    status = getattr(self, "statusBar", None)
                    if status is not None:
                        status.showMessage(reason)
                    continue
            built = self._build_order_job(
                pane_idx, fid, ch, rpm_source, state=state, warn=False
            )
            if built is None:
                continue
            _job, ctx = built
            analysis_key = ctx.get("analysis_key")
            cached = cache.get(analysis_key) if analysis_key is not None else None
            if cached is not None:
                self._store_analysis_result(
                    "order", state.view_id, pane_idx, analysis_key, cached
                )
                if plot_live and pane_idx < page.pane_count():
                    self._render_order_on(
                        page.pane_canvas(pane_idx), cached, source=(fid, ch)
                    )
                continue
            jobs.append(built)
        if jobs:
            self._start_order_batch(jobs)

    def do_order_time(self):
        """Compute the WHOLE active Order view — every pane (V7b).

        Each pane carries one signal source ``(fid, ch)`` plus its own
        ``rpm_source``. For every pane we build the analysis cache key and
        either render a cache HIT onto that pane's canvas immediately, or
        submit a context-carrying service job. The focused pane is submitted
        first; a single (non-split) pane yields one job.

        Re-entry while a worker is running drops the whole new request with
        ``正在计算…``. A pane whose source/rpm is unfetchable is skipped
        without aborting the queue.
        """
        # V7 Step 5: capture the active Order view (params + per-pane sources +
        # rpm_source) so a later view switch renders from analysis_caches.
        if not self._offer_analysis_time_range_before_compute('order'):
            return
        self._capture_active_analysis_view('order')
        # Preserve the established UI policy: a second click reports busy and
        # drops rather than implicitly replacing the active batch.
        if self._analysis_jobs.is_running('order'):
            self._emit_compute_feedback(
                ComputeOutcome(),
                busy=True,
                section_label="时间-阶次",
            )
            return
        self._order_outcome = None
        state = self._analysis_state_for_dispatch('order')
        self._clear_analysis_view_viewports(state)
        cache = self.analysis_caches['order']
        routed = self._comparison_routes('order')

        focus = self._dispatch_focus_index('order', state)
        pane_order = sorted(
            self._dispatch_pane_indices('order', state),
            key=lambda i: (i != focus, i),
        )
        jobs = []
        any_source = False
        outcome = ComputeOutcome()
        self._order_outcome = outcome
        for pane_idx in pane_order:
            sources = state.panes[pane_idx].sources
            if not sources:
                continue
            any_source = True
            fid, ch = sources[0]
            rpm_source = state.panes[pane_idx].rpm_source
            pane = state.panes[pane_idx]
            mark_pending(pane)
            request = snapshot_request(state, pane)
            if routed:
                analysis_key = self._analysis_cache_key_for_view_source(
                    'order', state, pane, pane_idx, fid, ch,
                )
            else:
                analysis_key = self._analysis_cache_key(
                    'order', fid, ch,
                    rpm_source=tuple(rpm_source) if rpm_source else None,
                    pane_idx=pane_idx,
                    params=self._compute_params_overlay_state('order', state))
            cached = cache.get(analysis_key)
            if cached is not None:
                if not self._order_apply_cache_hit(
                    state, pane_idx, request, analysis_key, cached, (fid, ch),
                ):
                    continue
                outcome.cached += 1
                self._note_partial_order_result(outcome, cached)
            else:
                built = self._build_order_job(
                    pane_idx, fid, ch, rpm_source,
                    state=state if routed else None,
                )
                if built is None:
                    mark_pending(pane)
                jobs.append(built if built is not None else (None, {'pane_idx': pane_idx}))

        if not jobs:
            if not any_source:
                self._order_outcome = None
                # No captured pane source → legacy inspector-selection path so
                # the standalone-signal UX + existing tests are unchanged.
                self._do_order_time_single()
                return
            self._emit_compute_feedback(outcome, section_label="时间-阶次")
            self._order_outcome = None
            return

        self._start_order_batch(jobs)

    def _order_apply_cache_hit(self, state, pane_idx, request, key, cached, source):
        """Store, bind, pin and (when on screen) draw one cache hit."""
        pane = state.panes[pane_idx]
        self._store_analysis_result('order', state.view_id, pane_idx, key, cached)
        if not bind_result(pane, request, (key,)):
            return False
        self._replace_analysis_pane_pins('order', state.view_id, pane_idx, (key,))
        canvas = self._dispatch_canvas('order', state, pane_idx)
        if canvas is not None:
            self._render_order_on(canvas, cached, source=source)
        return True

    def _order_build_for_target(self, state, pane_idx):
        """``_build_order_job`` from the View's own saved intent, with reasons.

        Fs, RPM mode/factor/manual value and range all come from ``state``
        (T0 finding: the Inspector's single Fs field belongs to whichever
        signal it last showed).  Refusal reasons are collected instead of
        toasting, so one target's problem never interrupts the others.
        """
        pane = state.panes[pane_idx]
        fid, ch = pane.sources[0]
        rpm_source = tuple(pane.rpm_source) if pane.rpm_source else None
        probe = ComputeOutcome()
        previous = getattr(self, '_order_outcome', None)
        self._order_outcome = probe
        try:
            built = self._build_order_job(
                pane_idx, fid, ch, rpm_source, state=state, warn=False,
            )
        finally:
            self._order_outcome = previous
        reasons = list(probe.skipped)
        if probe.failed and not reasons:
            reasons.append("阶次参数无效")
        return built, reasons

    def _order_queue_intent(self, request):
        """Ignore display edits."""
        params = dict(request.params)
        if params.get('nfft_mode') == 'auto' or params.get('nfft') == '自动':
            params.update(nfft=None, nfft_mode='auto')
        return replace(request, params=self._requested_compute_projection('order', params))

    def _prepare_order_target(self, ctx, revisions):
        """Align RPM and resolve auto NFFT once, only at the queue head."""
        tracker = self._heatmap_multi
        state = self._analysis_state_by_id('order', ctx['view_id'])
        if (
            state is None or len(state.panes) != 1
            or id(state.panes[0]) != ctx['pane_token']
        ):
            raise AnalysisJobSkipped("目标 View 已关闭或已更换窗格")
        pane = state.panes[0]
        request = ctx['request_snapshot']
        if (
            self._order_queue_intent(snapshot_request(state, pane)) != self._order_queue_intent(request)
            or tracker.input_revision(ctx['source']) != revisions[0]
            or tracker.input_revision(request.rpm_source) != revisions[1]
        ):
            raise AnalysisJobSkipped("来源数据或参数在排队期间已变化，请重新计算")
        built, reasons = self._order_build_for_target(state, 0)
        if built is None:
            raise AnalysisJobSkipped(reasons[0] if reasons else "信号或转速不可用")
        inner, updates = built
        ctx.update(updates)
        key = ctx['analysis_key']
        cached = self.analysis_caches['order'].get(key)
        if cached is not None:
            self._order_apply_cache_hit(state, 0, ctx['request_snapshot'], key, cached, ctx['source'])
            ctx['heatmap_cache_hit'] = True
            return None, None
        tracker.note_phase('order', ctx['heatmap_run'], 'preparing')
        work, release = inner.prepare()
        tracker.note_phase('order', ctx['heatmap_run'], 'computing')
        return work, release

    def _request_order_targets(self, view_ids, run_id):
        """Freeze scalar request metadata. Waiting items hold no sample arrays."""
        outcome = ComputeOutcome(summary_owner="heatmap_run")
        self._order_outcome = outcome
        settled = {}
        jobs = []
        for view_id in view_ids:
            view_id = str(view_id)
            state = self._analysis_state_by_id('order', view_id)
            if state is None or len(state.panes) != 1:
                settled[view_id] = ('stale', '目标 View 已关闭或已更换窗格')
                continue
            pane = state.panes[0]
            if not pane.sources:
                settled[view_id] = ('skipped', '尚未选择信号')
                continue
            mark_pending(pane)
            request = snapshot_request(state, pane)
            source = request.sources[0]
            revisions = (
                self._heatmap_multi.input_revision(source),
                self._heatmap_multi.input_revision(request.rpm_source),
            )
            ctx = {
                'view_id': view_id, 'pane_idx': 0, 'pane_token': id(pane),
                'source': source, 'request_snapshot': request,
                'heatmap_run': (int(run_id), view_id),
            }
            deferred = DeferredAnalysisJob(partial(self._prepare_order_target, ctx, revisions))
            jobs.append((deferred, ctx))
        if not jobs:
            self._emit_compute_feedback(outcome, section_label="时间-阶次")
            self._order_outcome = None
            return settled, 0
        return settled, self._start_order_batch(jobs)

    def _do_order_time_single(self):
        """Legacy single-source Order path: compute the inspector's selected
        signal/rpm onto the primary canvas. Kept for the standalone-signal UX
        and the pre-V7b tests."""
        state = self._analysis_state_for_dispatch('order')
        pane_idx = self._dispatch_focus_index('order', state)
        mark_pending(state.panes[pane_idx])
        sig_data = self.inspector.order_ctx.current_signal()
        rpm_data = self.inspector.order_ctx.current_rpm()
        if not sig_data:
            self.toast("请选择有效信号", "warning")
            return
        page = self._analysis_page('order')
        built = self._build_order_job(
            page.focused_index(), sig_data[0], sig_data[1],
            tuple(rpm_data) if rpm_data else None,
        )
        if built is None:
            self.inspector.order_ctx.set_progress("")
            return
        self._order_outcome = None
        _job, context = built
        cached = self.analysis_caches['order'].get(context.get('analysis_key'))
        if cached is not None:
            self._on_order_job_finished(context, cached)
            return
        self._start_order_batch([built])

    def _start_order_batch(self, jobs):
        if jobs and jobs[0][1].get("heatmap_run") is not None:
            # HeatmapRunStatus counts logical targets, including cache hits.
            return self._analysis_jobs.submit_batch('order', jobs)
        total = len(jobs)
        if self._analysis_jobs.progress_token('order') is None:
            self._analysis_jobs.set_progress_token(
                'order',
                self._begin_compute_progress(
                    "阶次 1/%d" % total,
                    total=1000,
                    process_events=False,
                ),
            )
        self.statusBar.showMessage('计算时间-阶次谱 (COT)...', owner='order')
        self.inspector.order_ctx.set_progress("计算中...")
        return self._analysis_jobs.submit_batch('order', jobs)

    def _discard_order_outcome(self):
        """Retire a closing project's feedback without announcing completion."""
        self._order_outcome = None
        self.inspector.order_ctx.set_progress("")

    @staticmethod
    def _note_partial_order_result(outcome, result):
        note = common_span_warning(getattr(result, 'effective', None), brief=True)
        if note:
            outcome.partial.append(note)

    def _finish_order_outcome_feedback(self):
        outcome = getattr(self, '_order_outcome', None)
        if outcome is None:
            return
        self._emit_compute_feedback(outcome, section_label="时间-阶次")
        self._order_outcome = None

    def _build_order_job(self, pane_idx, fid, ch, rpm_source, *, state=None,
                         warn=True):
        """Prepare one COT job and its immutable render/cache context."""
        from ...signal.order_cot import COTOrderAnalyzer, COTParams
        if state is not None:
            pane = state.panes[pane_idx]
            time_range = self._normalize_analysis_time_range(pane.time_range)
            op = self._compute_params_overlay_state('order', state)
            view_id = state.view_id
        else:
            time_range = self._pane_time_range_for('order', pane_idx)
            op = self._compute_params_overlay_state(
                'order', self._analysis_state_for_dispatch('order'))
            view_id = self.analysis_managers['order'].get(
                self.analysis_managers['order'].active
            ).view_id
        # Jobs can finish after a same-ID reload, even when the channel names
        # and pane request revision are unchanged.
        inputs = [(fid, ch)]
        if rpm_source and op.get('rpm_mode') != 'manual':
            inputs.append(tuple(rpm_source))
        revisions = tuple((key, self._heatmap_multi.input_revision(key)) for key in inputs)
        period = self._order_period((fid, ch), rpm_source, time_range, op)
        rejections = [period.refusal] if period.refusal else []
        t, sig, native_axis = (None, None, None) if period.refusal else self._order_inputs(
            fid, ch, period.load_range, rejections)
        if sig is None:
            outcome = getattr(self, '_order_outcome', None)
            if outcome is not None:
                outcome.skipped.extend(rejections or ["源通道缺失"])
            elif rejections:
                self.toast(rejections[0], "warning")
            return None
        if len(sig) < 100:
            outcome = getattr(self, '_order_outcome', None)
            if outcome is not None:
                outcome.skipped.append(
                    "信号过短" if period.facts is None else "信号与转速的共同时段过短")
            return None
        rpm = self._order_rpm_for(
            rpm_source, len(sig), time_range=period.load_range, t_sig=t, params=op,
            rejections=rejections)
        if rpm is None:
            outcome = getattr(self, '_order_outcome', None)
            if outcome is not None:
                outcome.skipped.extend(rejections)
            else:
                self.toast(rejections[0], "warning")
            return None
        if warn:
            self._warn_if_order_speed_unsuitable(rpm)
        resolved = native_axis
        if resolved is None:
            fs = self._order_fs_for_source(state, (fid, ch), op.get('fs'))
            if fs:
                resolved = self._order_analysis_axis(fid, t, sig, fs)
        if resolved is None:
            outcome = getattr(self, '_order_outcome', None)
            if outcome is not None:
                outcome.skipped.append("时间轴无效")
            return None
        t_arr, sig, fs, time_facts = resolved
        op = dict(op, fs=fs)
        if isinstance(time_facts, dict) and time_facts.get("policy") == "native":
            op["prepare_method"] = time_facts.get("method")
            op["prepare_policy"] = time_facts.get("cache_policy") or "native"
        if period.facts is not None:
            time_facts = dict(time_facts or {}, common_time_span=period.facts)
        orig_auto = (
            op.get('nfft') is None
            or op.get('nfft_mode') == 'auto'
            or str(op.get('nfft')) == '自动'
        )
        op = self._resolve_order_effective_params(op, rpm, t_arr)
        try:
            p = COTParams(
                samples_per_rev=int(op.get('samples_per_rev', 256)),
                nfft=int(op.get('nfft_effective', op['nfft'])),
                window=op.get('window', DEFAULT_ANALYSIS_WINDOW),
                max_order=float(op['max_order']),
                order_res=float(op['order_res']),
                time_res=float(op['time_res']),
                fs=fs,
                weighting=str(op.get('weighting', 'None')),
            )
        except Exception as e:
            outcome = getattr(self, '_order_outcome', None)
            if outcome is not None:
                outcome.failed += 1
            elif warn:
                QMessageBox.critical(self, "错误", str(e))
            return None
        analysis_key = self._order_analysis_cache_key(
            fid,
            ch,
            op,
            rpm_source=tuple(rpm_source) if rpm_source else None,
            time_range=time_range,
        )
        owner = state
        if owner is None:
            order_mgr = self.analysis_managers['order']
            owner = order_mgr.get(order_mgr.active) if order_mgr.views else None
        pane_token = None
        if owner is not None and 0 <= int(pane_idx) < len(owner.panes):
            pane_token = id(owner.panes[int(pane_idx)])
        ctx = {
            'analysis_key': analysis_key,
            'input_revisions': revisions,
            'pane_idx': pane_idx,
            'pane_token': pane_token,
            'source': (fid, ch),
            # Capture at dispatch: completion may land after the user switched
            # Views, so the callback must not read the then-active view.
            'view_id': view_id,
        }
        if owner is not None and 0 <= int(pane_idx) < len(owner.panes):
            ctx['request_snapshot'] = replace(
                snapshot_request(owner, owner.panes[int(pane_idx)]),
                sources=((fid, ch),), time_range=time_range,
                rpm_source=tuple(rpm_source) if rpm_source else None,
            )

        samples_per_rev = int(op.get('samples_per_rev', 256))
        order_res = float(op['order_res'])
        if orig_auto:
            nfft_requested = unconstrained_window_nfft(
                samples_per_rev, 1.0 / order_res, floor=256, ceil=16384,
            )
            if nfft_requested is None:
                nfft_requested = int(op.get('nfft_effective', op['nfft']))
        else:
            nfft_requested = int(op.get('nfft_effective', op['nfft']))
        n_samples = len(sig)

        def job(
            worker, _sig=sig, _rpm=rpm, _t=t_arr, _p=p,
            _req=nfft_requested, _n=n_samples, _order_res=order_res,
            _time_facts=time_facts,
        ):
            result = COTOrderAnalyzer.compute(
                _sig,
                _rpm,
                _t,
                _p,
                progress_callback=worker.progress.emit,
                cancel_token=worker.cancelled,
            )
            result.effective = order_facts_from_result(
                result,
                _rpm,
                n_samples=_n,
                order_res_requested=_order_res,
                nfft_requested=_req,
            )
            if _time_facts is not None:
                from dataclasses import replace
                result.effective = replace(result.effective, time_axis=_time_facts)
            return result

        def prepare(_sig=sig, _rpm=rpm, _t=t_arr, _p=p, _ch=ch):
            # Runs when this item reaches its section's queue head.  Inputs
            # are already held by this closure (resident), so only the COT
            # working set is reserved, against the ledger shared with
            # FFT-vs-Time and FRF.
            bound = _order_working_set(_sig, _rpm, _t, _p)
            if bound is None:
                # Non-finite or empty inputs: COT's own validation refuses
                # them before any large allocation, with the precise reason.
                return job, None
            try:
                hold = spectrogram_resources.admit_peak(
                    bound.peak_bytes, label=f"阶次 {_ch} ")
            except AnalysisBudgetError as refused:
                raise AnalysisJobSkipped(refused.user_text) from refused
            return job, hold.release

        return DeferredAnalysisJob(prepare), ctx

    def _order_label_resolution(self, source, order_params):
        """Resolve this render's dB reference (spec §15 C3, Task 7): each
        pane's SINGLE source resolves independently -- honoring the
        section's current Auto/Manual View mode -- rather than reusing the
        FOCUSED pane's control value for a non-focused pane's render.

        ``source`` is ``None`` only for direct-call test doubles that never
        wire a real ``(fid, ch)``; those keep the historical
        ``order_params['db_reference']`` numeric default degraded through
        the shared validator so existing callers are unaffected.
        """
        if source is not None:
            if 'db_reference_mode' in order_params:
                return self._resolve_db_reference_for_source('order', source, params=order_params)
            return self._resolve_db_reference_for_source('order', source)
        return db_reference.degraded_numeric_resolution(order_params)

    def _current_order_heatmap_inputs(self, canvas, result, source):
        """Snapshot the display inputs the next Order paint or retain check reads."""
        ctx = self.inspector.order_ctx
        order_params = ctx.current_params() if hasattr(ctx, "current_params") else {}
        order_params = self._analysis_params_for_canvas('order', canvas, order_params)
        resolution = self._order_label_resolution(source, order_params)
        inputs = self._order_render_inputs(
            canvas, result, source, order_params, resolution, dry_run=True,
        )
        return replace(inputs, db_value=float(resolution.value))

    def _order_render_inputs(self, canvas, result, source, order_params, resolution,
                             color_policy=None, *, dry_run=False):
        """Build the frozen display snapshot. Paint reads this object only."""
        from ..pg_canvas.heatmap_canvas import time_axis_display_extent

        result_params = getattr(result, "params", None)
        weighting = str(
            getattr(result_params, "weighting", None)
            or order_params.get("weighting", "None")
        )
        amplitude_mode = (
            "amplitude_db"
            if amplitude_mode_is_db(
                order_params.get("amplitude_mode", "Amplitude dB")
            )
            else "amplitude"
        )
        resolver = getattr(self, "_heatmap_color_policy_for_canvas", None)
        if color_policy is None and dry_run:
            coordinator = self._heatmap_color_coordinator("order")
            if coordinator is not None:
                color_policy = coordinator.prepare(
                    "order", canvas, order_params, resolution, source, amplitude_mode, dry_run=True,
                )
        elif color_policy is None and callable(resolver):
            color_policy = resolver("order", canvas, order_params, resolution, source, amplitude_mode)
        x_extent = time_axis_display_extent(
            result.times,
            params=result_params,
            metadata=getattr(result, "metadata", None),
            fallback=(float(result.times[0]), float(result.times[-1])),
        )
        slice_dir, slice_x, slice_y = heatmap_slice_snapshot(canvas)
        x_origin, x_lim, y_origin, y_lim = self._heatmap_viewport_snapshot(
            "order", canvas,
        )
        width, height, dpr = widget_raster_metrics(canvas)
        tick_x, tick_y = self._heatmap_tick_counts()
        combo = self.inspector.order_ctx.combo_sig
        title = str(combo.currentText())
        if source is not None and (self._comparison_routes("order")
                                   or self._analysis_page("order").pane_count() > 1):
            # The focused combo may not even contain the other View's file.
            title = f"{self._file_display_name(source[0])} · {source[1]}"
        return OrderHeatmapRenderInputs(
            signal_title=title,
            order_resolution_text=f"{result.params.order_res}",
            amplitude_mode=amplitude_mode,
            weighting=weighting,
            db_reference_mode=str(order_params.get("db_reference_mode", "") or ""),
            db_value=float(resolution.value),
            db_unit=str(resolution.unit or ""),
            db_quantity=str(resolution.quantity or ""),
            db_source=str(resolution.source or ""),
            db_warning=str(resolution.warning or ""),
            z_auto=color_policy.z_auto if color_policy is not None else bool(order_params.get("z_auto", False)),
            z_floor=color_policy.z_floor if color_policy is not None else float(order_params.get("z_floor", -30.0)),
            z_ceiling=color_policy.z_ceiling if color_policy is not None else float(order_params.get("z_ceiling", 0.0)),
            x_auto=bool(order_params.get("x_auto", True)),
            x_min=float(order_params.get("x_min", 0.0)),
            x_max=float(order_params.get("x_max", 0.0)),
            y_auto=bool(order_params.get("y_auto", True)),
            y_min=float(order_params.get("y_min", 0.0)),
            y_max=float(order_params.get("y_max", 0.0)),
            cmap=self._heatmap_cmap_for_canvas("order", canvas),
            interp=str(DEFAULT_HEATMAP_INTERP),
            tick_x=tick_x,
            tick_y=tick_y,
            source_id=composite_source_id(source),
            x_origin=x_origin,
            y_origin=y_origin,
            x_lim=x_lim,
            y_lim=y_lim,
            slice_dir=slice_dir,
            slice_x=slice_x,
            slice_y=slice_y,
            seed_slice=getattr(canvas, "_slice_curve", None) is not None,
            canvas_width=width,
            canvas_height=height,
            canvas_dpr=dpr,
            previous_db_reference=None if color_policy is not None else canvas_previous_db_reference(canvas),
            levels_are_resolved=color_policy is not None,
            x_extent=(float(x_extent[0]), float(x_extent[1])),
            y_extent=(float(result.orders[0]), float(result.orders[-1])),
        )

    def _paint_order_heatmap(self, canvas, result, inputs):
        """Draw ``inputs`` onto ``canvas``. Display knobs are not re-read here."""
        resolution = db_reference.DbReferenceResolution(
            value=float(inputs.db_value),
            unit=inputs.db_unit,
            quantity=inputs.db_quantity,
            source=inputs.db_source,
            warning=inputs.db_warning,
        )
        output_scale = "db" if inputs.amplitude_mode == "amplitude_db" else "linear"
        amplitude_label = db_reference.format_amplitude_label(
            resolution, weighting=inputs.weighting, output_scale=output_scale,
        )
        z_unit_suffix = (
            db_reference.format_reference_note(
                resolution, weighting=inputs.weighting,
            )
            if output_scale == "db" else None
        )
        raw = result.amplitude.T
        matrix = raw
        plot_amp_mode = inputs.amplitude_mode
        # Spec §8.3.1: diff THIS render's reference against the snapshot in
        # ``inputs``, so a manual window tracks the unclipped matrix. A test
        # double without the method keeps the historical no-shift behaviour.
        reference_delta = None
        if inputs.amplitude_mode == "amplitude_db":
            matrix = SpectrogramAnalyzer.amplitude_to_db(
                matrix, reference=inputs.db_value,
            )
            plot_amp_mode = "amplitude"
            delta_fn = getattr(canvas, "reference_delta_since_last_render", None)
            if not inputs.levels_are_resolved and callable(delta_fn):
                if hasattr(canvas, "_last_db_reference"):
                    canvas._last_db_reference = inputs.previous_db_reference
                reference_delta = delta_fn(inputs.db_value)
        z_floor = float(inputs.z_floor)
        z_ceiling = float(inputs.z_ceiling)
        vmin_override = None
        vmax_override = None
        shifted_manual_levels = None
        if inputs.amplitude_mode == "amplitude_db":
            if inputs.z_auto:
                from ..pg_canvas.heatmap_canvas import _auto_db_window
                window = _auto_db_window(matrix)
                if window is not None:
                    vmin_override, vmax_override = window
            elif reference_delta is not None:
                z_floor += reference_delta
                z_ceiling += reference_delta
                shifted_manual_levels = (z_floor, z_ceiling)
        if inputs.amplitude_mode == "amplitude_db":
            amplitude_valid_mask = np.isfinite(raw) & (raw > 0)
        else:
            amplitude_valid_mask = np.isfinite(raw)
        canvas._amplitude_mode = inputs.amplitude_mode
        setter = getattr(canvas, "set_overlay_source", None)
        if callable(setter):
            setter(inputs.source_id)
        canvas.plot_or_update_heatmap(
            matrix=matrix,
            amplitude_valid_mask=amplitude_valid_mask,
            x_extent=inputs.x_extent,
            y_extent=inputs.y_extent,
            x_label="Time (s)",
            y_label="Order",
            title=(
                f"时间-阶次谱 - {inputs.signal_title} "
                f"(分辨率:{inputs.order_resolution_text})"
            ),
            cmap=inputs.cmap,
            interp=inputs.interp,
            cbar_label=amplitude_label,
            amplitude_mode=plot_amp_mode,
            amplitude_label=amplitude_label,
            z_unit_suffix=z_unit_suffix,
            z_auto=inputs.z_auto,
            z_floor=z_floor,
            z_ceiling=z_ceiling,
            vmin=vmin_override,
            vmax=vmax_override,
            x_auto=inputs.x_auto,
            x_min=float(inputs.x_min),
            x_max=float(inputs.x_max),
            y_auto=inputs.y_auto,
            y_min=float(inputs.y_min),
            y_max=float(inputs.y_max),
            x_coords=result.times,
            y_coords=result.orders,
        )
        ctx = self.inspector.order_ctx
        echo_levels = (not inputs.levels_are_resolved
                       and self._analysis_canvas_updates_controls("order", canvas))
        if echo_levels and inputs.z_auto and inputs.amplitude_mode == "amplitude_db" and vmin_override is not None:
            for spin, val in (
                (ctx.spin_z_floor, vmin_override),
                (ctx.spin_z_ceiling, vmax_override),
            ):
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
        elif echo_levels and shifted_manual_levels is not None:
            for spin, val in (
                (ctx.spin_z_floor, shifted_manual_levels[0]),
                (ctx.spin_z_ceiling, shifted_manual_levels[1]),
            ):
                spin.blockSignals(True)
                spin.setValue(val)
                spin.blockSignals(False)
            ctx.refresh_axis_summary()
        if inputs.seed_slice:
            canvas._seed_slice()
        canvas.set_tick_density(inputs.tick_x, inputs.tick_y)
        project = getattr(self, "_project_heatmap_pane_appearance", None)
        if callable(project):
            project("order", canvas)

    def _render_order_on(self, canvas, result, source=None):
        """Multi-pane variant: draw an Order COT ``result`` on an arbitrary
        order heatmap canvas using the current OrderContextual display knobs.
        Pure canvas draw — no preset/status side-effects (those stay in
        ``_render_order_time``). ``source`` is the ``(fid, ch)`` this
        specific pane/result came from -- required for a per-pane-accurate
        dB-reference resolution (spec §15 C3)."""
        ctx = self.inspector.order_ctx
        order_params = ctx.current_params() if hasattr(ctx, "current_params") else {}
        order_params = self._analysis_params_for_canvas('order', canvas, order_params)
        resolution = self._order_label_resolution(source, order_params)
        resolver = getattr(self, "_heatmap_color_policy_for_canvas", None)
        amplitude_mode = ("amplitude_db" if amplitude_mode_is_db(
            order_params.get("amplitude_mode", "Amplitude dB")) else "amplitude")
        from ...heatmap_color_policy import HeatmapColorPolicyError

        try:
            policy = (resolver("order", canvas, order_params, resolution, source, amplitude_mode)
                      if callable(resolver) else None)
        except HeatmapColorPolicyError as error:
            self._reject_heatmap_color_render("order", canvas, source, error)
            return
        inputs = replace(
            self._order_render_inputs(
                canvas, result, source, order_params, resolution, color_policy=policy,
            ),
            db_value=float(resolution.value),
        )
        self._paint_order_heatmap(canvas, result, inputs)
        complete = getattr(self, "_complete_heatmap_color_render", None)
        if policy is not None and callable(complete):
            complete("order", canvas, policy)
        self._restore_analysis_canvas_viewport("order", canvas)
        # After the viewport restore, so the signature records the pane
        # limits the next entry will read.
        finish = getattr(self, "_finish_heatmap_color_presentation", None)
        if callable(finish):
            finish("order", canvas, inputs, result)
        else:
            notify_ultraview_plot(self, "order", "heatmap-plot")
            commit = getattr(self, "_commit_heatmap_reveal", None)
            if callable(commit):
                commit("order", canvas, inputs, result)
        if self._comparison_routes("order"):
            comp = self._comparison()
            focus = comp.focused("order") if comp is not None else None
            target = comp.target_for_canvas(canvas) if comp is not None else None
            if (
                focus is not None
                and target is not None
                and str(focus[0]) == str(target.view_id)
                and int(focus[1]) == int(target.pane_index)
            ):
                focused_state = self._analysis_state_by_id("order", target.view_id)
                self._sync_order_effective_facts(focused_state)
        else:
            page = self._analysis_page("order")
            focused = (
                page.peek_pane_canvas(page.focused_index())
                if page is not None else None
            )
            if focused is not None and canvas is focused:
                self._sync_order_effective_facts()

    def _render_order_time(self, result, *, emit_feedback=True, source=None):
        # Wave 3 / Task 3.2: pull HEAD-parity display knobs from the
        # OrderContextual. Inspector exposes amplitude_mode ∈
        # {'Amplitude dB', 'Amplitude'} and dynamic ∈
        # {'30 dB', '50 dB', '80 dB', 'Auto'}; canvas expects the
        # internal token 'amplitude_db' / 'amplitude' for the first.
        # `result.amplitude` is (frames, orders) → transpose so imshow
        # gets (rows=Y_orders, cols=X_times); x_extent=times, y_extent=orders.
        self._render_order_on(self.canvas_order, result, source=source)
        batch_params = dict(self.inspector.order_ctx.current_params())
        signal = source or self.inspector.order_ctx.current_signal()
        if signal and has_independent_time(self.files.get(signal[0]), signal[1]):
            batch_params.pop('fs', None)
        else:
            batch_params['fs'] = result.params.fs
        batch_params['rpm_factor'] = self.inspector.order_ctx.rpm_factor()
        self._remember_batch_preset(
            "当前时间-阶次", "order_time",
            signal,
            batch_params,
            rpm_signal=self.inspector.order_ctx.current_rpm(),
            target_canvas=self.canvas_order,
        )
        if emit_feedback:
            self.statusBar.showMessage(
                f'完成 | {len(result.times)} 时间点 × {len(result.orders)} 阶次'
            )
            text = f"时间-阶次谱完成 · {len(result.times)} × {len(result.orders)}"
            note = common_span_warning(getattr(result, "effective", None), brief=True)
            self.toast(f"{text} · {note}" if note else text, "warning" if note else "success")

    def _on_order_job_finished(self, ctx, result):
        if any(self._heatmap_multi.input_revision(key) != revision
               for key, revision in ctx.get('input_revisions', ())):
            self._on_order_job_skipped(ctx, "信号或转速来源已变化，请重新核对后计算")
            return
        analysis_key = ctx.get('analysis_key')
        if analysis_key is not None:
            self._store_analysis_result(
                'order',
                ctx.get('view_id'),
                ctx.get('pane_idx', 0),
                analysis_key,
                result,
            )
        outcome = getattr(self, '_order_outcome', None)
        if outcome is not None:
            outcome.computed += 1
            self._note_partial_order_result(outcome, result)
        # A7: an inactive View keeps the dispatch pin and skips the live draw.
        # A still-active View whose request changed keeps the cache entry under
        # the old key and does not publish that result as current.
        decision = self._order_completion_decision(ctx)
        if decision == 'reject':
            self._unpublish_analysis_completion('order', ctx)
            return
        request = ctx.get('request_snapshot')
        if request is not None:
            state = self._analysis_state_by_id('order', ctx.get('view_id'))
            pane_idx = int(ctx.get('pane_idx', 0))
            if not bind_result(state.panes[pane_idx], request, (analysis_key,) if analysis_key is not None else ()):
                self._unpublish_analysis_completion('order', ctx)
                return
            self._replace_analysis_pane_pins('order', state.view_id, pane_idx, (analysis_key,))
        if decision == 'keep':
            return
        self._cancel_order_page_transition_cover(ctx.get('view_id'))
        # V7b: render onto the SPECIFIC pane this job was computed for.
        # ``_render_order_time`` (preset + status + toast side-effects) runs
        # only for the primary pane (0); compare panes get a pure canvas draw.
        # A comparison paints the bound canvas for the dispatching view.
        pane_idx = ctx.get('pane_idx', 0)
        source = ctx.get('source')
        try:
            pane_idx = int(pane_idx)
        except (TypeError, ValueError):
            pane_idx = 0
        if self._comparison_routes('order'):
            canvas = self._canvas_for_completion(
                'order', ctx.get('view_id'), pane_idx,
            )
            if canvas is not None:
                self._render_order_on(canvas, result, source=source)
            if self._completion_updates_focus('order', ctx):
                self.statusBar.showMessage(
                    f'完成 | {len(result.times)} 时间点 × {len(result.orders)} 阶次'
                )
            return
        page = self._analysis_page('order')
        if pane_idx == 0:
            self._render_order_time(
                result, emit_feedback=outcome is None, source=source)
        elif pane_idx < page.pane_count():
            self._render_order_on(
                page.pane_canvas(pane_idx), result, source=source)
        else:
            self._render_order_time(
                result, emit_feedback=outcome is None, source=source)

    def _order_completion_decision(self, ctx) -> str:
        """``draw``, ``keep`` (inactive A7), or ``reject`` (not the current request)."""
        state = self._analysis_state_by_id('order', ctx.get('view_id'))
        if state is None:
            return 'reject'
        try:
            pane_idx = int(ctx.get('pane_idx', 0))
        except (TypeError, ValueError):
            return 'reject'
        if not (0 <= pane_idx < len(state.panes)):
            return 'reject'
        pane = state.panes[pane_idx]
        token = ctx.get('pane_token')
        if token is not None and token != id(pane):
            return 'reject'
        request = ctx.get('request_snapshot')
        if request is not None and request.revision != pane.request_revision:
            return 'reject'
        source = ctx.get('source')
        if source:
            source = tuple(source)
            if source[0] not in getattr(self, 'files', {}):
                return 'reject'
            live = list(pane.sources or [])
            if live and tuple(live[0]) != source:
                return 'reject'
        if request is None and self._order_completion_request_changed(state, pane, pane_idx, ctx):
            return 'reject'
        if not self._analysis_completion_is_visible('order', ctx):
            return 'keep'
        return 'draw'

    def _order_current_cache_key(self, state, pane, pane_idx):
        sources = list(pane.sources or [])
        if not sources:
            return None
        fid, ch = sources[0]
        if fid not in getattr(self, 'files', {}):
            return None
        time_range = self._normalize_analysis_time_range(
            getattr(pane, 'time_range', None),
        )
        params = self._compute_params_overlay_state('order', state)
        rpm_source = getattr(pane, 'rpm_source', None)
        return self._analysis_cache_key(
            'order', fid, ch,
            rpm_source=tuple(rpm_source) if rpm_source else None,
            pane_idx=pane_idx,
            params=params,
            time_range=time_range,
            state=state,
        )

    def _order_completion_request_changed(self, state, pane, pane_idx, ctx) -> bool:
        """True when a real cache key disagrees with the pane's current request.

        A non-tuple ``analysis_key`` is not a compute identity. Callers that
        inject a placeholder still follow the view-id gate.
        """
        completed = ctx.get('analysis_key')
        if not isinstance(completed, tuple):
            return False
        current = self._order_current_cache_key(state, pane, pane_idx)
        if current is None:
            return True
        return completed != current

    def _sync_order_effective_facts(self, state=None):
        """Re-fill the Inspector facts card from the focused order result."""
        ctx = self.inspector.order_ctx
        if state is None:
            mgr = self.analysis_managers.get('order')
            if mgr is None or not mgr.views:
                ctx.clear_effective_facts()
                return
            state = mgr.get(mgr.active)
        page = self._analysis_page('order')
        idx = page.focused_index()
        if self._comparison_routes('order'):
            comp = self._comparison()
            focus = comp.focused('order') if comp is not None else None
            if focus is not None and str(focus[0]) == str(getattr(state, 'view_id', '')):
                idx = int(focus[1])
        if state is None or not (0 <= idx < len(state.panes)):
            ctx.clear_effective_facts()
            return
        pane = state.panes[idx]
        binding = pane.result_binding
        if binding is None or not binding.request.sources:
            ctx.clear_effective_facts()
            return
        sources = list(binding.request.sources)
        fid, ch = sources[0]
        time_range = binding.request.time_range
        result = self.analysis_caches['order'].get(binding.keys[0])
        facts = getattr(result, 'effective', None) if result is not None else None
        if facts is None:
            ctx.clear_effective_facts()
            return
        # Health describes the samples that were used, not the whole request.
        period = (getattr(facts, 'time_axis', None) or {}).get('common_time_span')
        if period is not None:
            time_range = (period['start'], period['end'])
        fd = self.files.get(fid)
        if has_independent_time(fd, ch):
            from ...io.signal_access import SignalAccessError, TimeSpan, read_signal
            try:
                sig = read_signal(
                    fd, ch, span=TimeSpan(*time_range) if time_range is not None else None,
                    contiguous_only=True,
                ).values
            except SignalAccessError:
                sig = None
        else:
            _t, sig = self._order_sig_for((fid, ch), time_range=time_range)
        self._publish_analysis_effective_facts(
            ctx, facts, sig=sig, fid=fid, sources=sources,
        )
        if binding.stale:
            ctx.mark_effective_facts_stale()

    def _on_order_job_skipped(self, ctx, reason):
        """An expected refusal (memory budget, prepare check) for one pane."""
        self._on_order_job_failed(ctx, reason, refused=True)

    def _on_order_job_failed(self, _ctx, message, *, refused=False):
        # A single pane's failure must not abort the service FIFO batch.
        #
        # V8 minor: use the non-modal ``toast`` (symmetric with
        # ``_on_fft_time_failed``) instead of ``QMessageBox.critical``. A
        # modal exec() raised mid-queue spins a nested event loop that can
        # re-enter the compute pump (and hangs under offscreen Qt with no
        # user to click OK — lesson qmessagebox-static-warning-hangs-offscreen).
        request = _ctx.get('request_snapshot')
        state = self._analysis_state_by_id('order', _ctx.get('view_id'))
        pane_idx = int(_ctx.get('pane_idx', 0))
        if request is not None:
            if state is None or not 0 <= pane_idx < len(state.panes):
                return
            pane = state.panes[pane_idx]
            if _ctx.get('pane_token', id(pane)) != id(pane) or request.revision != pane.request_revision:
                return
            mark_pending(pane)
            if (
                self.chart_stack.current_mode() != 'order'
                or not self._analysis_completion_is_visible('order', _ctx)
                or not self._completion_updates_focus('order', _ctx)
                or self._dispatch_focus_index('order', state) != pane_idx
            ):
                return
            self._sync_order_effective_facts(state)
        msg = str(message)
        outcome = getattr(self, '_order_outcome', None)
        if outcome is not None:
            if refused:
                outcome.skipped.append(msg)
            else:
                outcome.failed += 1
        else:
            self.toast(msg, "warning" if refused else "error")
        self.statusBar.showMessage(f"阶次分析错误: {msg}")

    def _on_order_job_progress(self, done, total):
        """Project service-owned batch progress onto the existing UI bar."""
        token = self._analysis_jobs.progress_token('order')
        if token is None:
            return
        completed, total_jobs = self._analysis_jobs.progress_counts('order')
        total_jobs = max(1, total_jobs)
        job_index = min(completed + 1, total_jobs)
        label = f"阶次 {job_index}/{total_jobs}"
        self._update_compute_progress(
            done, total, label=label, token=token,
        )
        if done == total and not self._analysis_jobs.is_running('order'):
            self._finish_compute_progress(token=token)
            self._analysis_jobs.clear_progress_token('order')
            self.statusBar.clearMessage(owner='order')
            self.inspector.order_ctx.set_progress("")
            self._finish_order_outcome_feedback()
            self._finish_analysis_restore_if_idle()
