"""Batch analysis presets and GUI-free runner.

Two preset entry points are supported:

* ``from_current_single``: capture the currently selected one-off analysis.
* ``free_config``: describe a reusable rule that selects matching signals.

The runner intentionally depends only on ``FileData`` plus pure analysis and
output modules, so a desktop worker can delegate work without GUI objects.

Data contracts (presets, item/run results, progress events) live in
``batch_types``; this module re-exports them for backward compatibility.
"""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence
import logging
import math
import re
import threading
from types import SimpleNamespace

import numpy as np
import pandas as pd

from . import batch_compute
from . import batch_output
from . import db_reference
from .batch_compute import (
    BatchFrfDataError,
    _Spectro2D,
    _guess_rpm_channel,
    _matrix_to_long_dataframe,
)
from .batch_output import (
    OutputPublishRace,
    _SLICE_CSV_FALLBACK_WARNING,
    _XLSX_MAX_DATA_ROWS,
    atomic_write_set,
    build_frf_task_output_identity,
    build_task_output_identity,
    reserve_output_paths,
)
from .batch_frf import FrfExecutionPlan, SkippedFrfTask, resolve_frf_tasks
from .batch_grouping import RenderGroup, RenderTask, group_render_tasks
from .batch_manifest import (
    BatchManifestRecorder,
    GroupMemberResumeFact,
    ManifestRecipeMismatch,
    RetryScope,
    artifact_facts,
    auto_nfft_policy_is_current,
    channel_edit_fact,
    derive_summary,
    find_resumable_entry,
    find_resumable_group,
    load_batch_manifest,
    retry_failed_scope,
    source_file_facts,
    task_evidence_matches,
    utc_now,
)
from .batch_preprocess import (
    BatchPreprocessResult,
    preprocess_batch_signal,
    time_request_needs_rate,
)
from .batch_recipe import normalize_batch_params, recipe_fingerprint
from .renderer_import_policy import is_optional_renderer_import_error
from .batch_types import (
    AnalysisPreset,
    BatchItemResult,
    BatchOutput,
    BatchOutputPreview,
    BatchPreviewResult,
    BatchProgressEvent,
    BatchRepresentativeGroup,
    BatchRunResult,
    EffectiveOutputPlan,
    GroupRecoveryDecision,
    RenderGroupResult,
    TaskComputeResult,
    _BatchCancelled,
    _ImageBackendUnavailable,
    _LoadFailure,
    _ResolvedSource,
)
from .batch_validation import (
    raise_for_issues,
    validate_outputs,
    validate_recipe,
    validate_task,
)
from .io.source_adapters import (
    DEFAULT_SOURCE_ADAPTER_REGISTRY,
    LoadedSource,
    SourceUnavailableError,
    batch_can_source,
    canonical_source_path,
)
from .io.can_binding import CanDecodeBinding
from .io.loader import DataLoader
# Re-exported (not called directly here) so
# ``monkeypatch.setattr("mf4_analyzer.batch.FFTAnalyzer.compute_fft", ...)``
# keeps resolving: it patches the same class object batch_compute imports.
from .signal.fft import FFTAnalyzer

if TYPE_CHECKING:
    from .analysis_signal_prepare import CommonTimeSpan
    from .batch_render import BatchSeries, BatchTimeFigureSpec
    from .batch_series_spool import BatchSeriesSpool, SpooledSeriesRef


logger = logging.getLogger(__name__)


_RENDER_BACKEND_DEGRADED_REASON = (
    '图片/PDF 导出后端不可用，本次仅导出数据文件'
)
_RENDER_BACKEND_IMAGE_ONLY_ERROR = (
    '图片/PDF 导出后端不可用，无法完成图片/PDF 导出'
)
_LEGACY_IMAGE_FORMATS = frozenset({'pdf', 'svg'})


def _legacy_image_format_warning(requested_format: object) -> str:
    requested = str(requested_format or '').strip().upper()
    return f'旧预设图像格式 {requested} 已迁移为 PNG；本次仅输出 PNG。'


#: ``_XLSX_MAX_DATA_ROWS`` / ``_SLICE_CSV_FALLBACK_WARNING`` now live in
#: ``batch_output`` (D3) and are imported above for backward compatibility.
#: ``_XLSX_MAX_DATA_ROWS`` stays bound as a name in THIS module's namespace
#: (rather than read through ``batch_output.``) so
#: ``monkeypatch.setattr(mf4_analyzer.batch, "_XLSX_MAX_DATA_ROWS", ...)``
#: (``tests/test_batch_output.py``) still reaches the writers -- the
#: ``BatchRunner._write_dataframe`` / ``_write_workbook`` compatibility
#: aliases near the bottom of this file read this module global explicitly
#: at call time and pass it into ``batch_output.write_dataframe`` /
#: ``write_workbook``.

#: Sheet name and column prefix per *fixed* dimension, keyed by the
#: ``_Spectro2D`` axis name that dimension carries (design §6.2).
_SLICE_AXIS_LABELS = {
    'time_s': ('时间', '时间切片', 't', 's', 2),
    'frequency_hz': ('频率', '频率切片', 'f', 'Hz', 1),
    'order': ('阶次', '阶次切片', '阶次', '', 2),
}


def _slice_axis_labels(axis_name: str):
    """``(dimension, sheet, prefix, unit, decimals)`` for one matrix axis."""
    return _SLICE_AXIS_LABELS.get(
        str(axis_name or '').strip().lower(), ('切片', '切片', axis_name, '', 2)
    )


def _load_slice_render_contract():
    """The renderer's own slice helpers, or ``None`` when it is not installed.

    Acceptance item 11 requires the workbook to reproduce the *drawn* curve
    exactly, so the grid snapping (``plan_heatmap_slice``), the amplitude scale
    decision (``_render_in_db``) and the dB reference lookup all come from the
    renderer rather than from a second implementation here. Two calculation
    paths would be free to drift; one cannot.

    ``batch.py`` itself stays GUI-free: its caller loads this contract only
    after confirming that slicing is enabled. The caller falls back to the
    historical long table when the optional Qt renderer is absent -- in that
    case no curve was drawn, so there is nothing for the table to match.
    """
    try:
        from .batch_render_qt import contract
    except ImportError as exc:
        if not is_optional_renderer_import_error(exc):
            raise
        return None
    return SimpleNamespace(
        plan_heatmap_slice=contract.plan_heatmap_slice,
        render_in_db=contract.render_in_db,
        linear_amplitude_label=contract.linear_amplitude_label,
        # Same wording the chart emits, so a run that exports both artifacts
        # cannot report the same clamp twice in two different phrasings.
        slice_clamp_warning=contract.slice_clamp_warning,
        # Same picker the page header uses, so the workbook can never say
        # ``NFFT=512`` under a chart drawn with ``NFFT=1024`` (plan §5.2).
        effective_fact_items=contract.effective_fact_items,
        method_labels=contract.default_method_labels,
    )


#: ``effective_fact_items`` emits ``key=value`` strings sized for a one-line
#: page header. The workbook has a whole column, so each key gets a readable
#: Chinese label -- the *values* still arrive from that one shared function.
_SLICE_FACT_LABELS = {
    'window': '窗',
    'NFFT': 'NFFT',
    'weighting': '计权',
    'averaging': '平均',
    'overlap': '重叠',
    'Fs': '采样率 Fs',
    'members': '成员',
}


def _slice_fact_rows(items) -> list[tuple[str, str]]:
    rows = []
    for item in items:
        text = str(item)
        key, sep, value = text.partition('=')
        if not sep:
            continue
        rows.append((_SLICE_FACT_LABELS.get(key, key), value))
    return rows


def _resume_if_auto_nfft_current(entry, *, requested_params, method):
    """D11: reject stale Auto-NFFT artifacts at every resume consumer."""
    if entry is None:
        return None
    if not auto_nfft_policy_is_current(
        entry, requested_params=requested_params, method=method,
    ):
        return None
    return entry


def _task_channels(signal, input_channel='', output_channel=''):
    """The channels one task names, by role, for its resume evidence."""
    if input_channel and output_channel:
        return (('frf_input', input_channel), ('frf_output', output_channel))
    return (('target', signal),)


def _same_clock(clock, time) -> bool:
    """Match the tolerance the strict alignment uses for one shared clock."""
    return len(clock) == len(time) and bool(np.allclose(clock, time, rtol=0.0, atol=1e-9))


def _clock_covers(clock, time) -> bool:
    return bool(len(clock) and len(time) and clock[0] <= time[0] and time[-1] <= clock[-1])


def _record_common_time(effective_params, common, companion) -> None:
    """Publish the computed period whenever it is shorter than the request."""
    if common is None or not common.trimmed:
        return
    effective_params['common_time_span'] = {
        'companion': companion,
        'start': common.span[0],
        'end': common.span[1],
        'signal_start': common.requested[0],
        'signal_end': common.requested[1],
    }


def _merge_canonical_analysis_facts(effective_params, payload):
    """Merge producer facts while keeping requested Auto NFFT separate."""
    if not payload:
        return
    if hasattr(payload, 'to_canonical_dict'):
        payload = payload.to_canonical_dict()
    payload = dict(payload)
    if payload.get('time_axis') is None:
        payload.pop('time_axis', None)
    recipe_nfft = effective_params.get('nfft')
    recipe_mode = effective_params.get('nfft_mode')
    effective_params.update(payload)
    effective_params['nfft'] = recipe_nfft
    if recipe_mode is not None:
        effective_params['nfft_mode'] = recipe_mode
    if payload.get('nfft_effective') is not None:
        effective_params['nfft_effective'] = payload['nfft_effective']


def _default_loader(path):
    """Compatibility loader backed by the shared source registry.

    ``BatchRunner`` consumes the registry's full ``LoadedSource`` tuple so it
    can retain multi-group identity.  This legacy helper keeps returning a
    ``FileData`` for single-source direct callers and returns a tuple of
    ``FileData`` objects only when the physical container has multiple groups.
    Unknown extensions fail in the registry instead of falling through to MDF.
    """

    loaded = DEFAULT_SOURCE_ADAPTER_REGISTRY.load_sources(path)
    file_data = tuple(source.file_data for source in loaded)
    return file_data[0] if len(file_data) == 1 else file_data


_LOAD_ALIGNMENT_NOTICE = (
    "数据可能已按公共时间轴对齐，series=original 只表示未经用户滤波，不等于原始测量值"
)


def known_source_diagnostics(facts):
    """Return source diagnostics, or ``None`` when the field was never recorded.

    A missing key is unknown. An explicit empty mapping is known and empty.
    """
    if not isinstance(facts, Mapping) or "source_diagnostics" not in facts:
        return None
    value = facts["source_diagnostics"]
    if not isinstance(value, Mapping):
        return None
    return value


def _plain_diagnostic(value):
    if isinstance(value, Mapping):
        return {str(key): _plain_diagnostic(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_diagnostic(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, np.generic):
        return _plain_diagnostic(value.item())
    return str(value)


def _loader_source_diagnostic(fd):
    """Copy loader warnings and alignment. ``None`` means the source was not loaded."""
    if fd is None or isinstance(fd, _LoadFailure):
        return None
    meta = getattr(fd, "source_metadata", None)
    if not isinstance(meta, Mapping):
        return None
    from .io.import_diagnostics import (
        get_import_diagnostics, format_import_summary, uncovered_legacy_metadata,
    )

    imported = get_import_diagnostics(meta)
    if "warnings" not in meta and "mf4_alignment" not in meta and imported is None:
        return None
    warnings = []
    for raw in uncovered_legacy_metadata(meta).get("warnings") or ():
        text = str(raw).strip()
        if text and text not in warnings:
            warnings.append(text)
    alignment = meta.get("mf4_alignment") if "mf4_alignment" in meta else None
    if isinstance(alignment, Mapping) and _LOAD_ALIGNMENT_NOTICE not in warnings:
        warnings.append(_LOAD_ALIGNMENT_NOTICE)
    payload = {"warnings": warnings}
    if imported is not None:
        payload["import_diagnostics"] = imported
        summary = format_import_summary(meta)
        if summary and summary not in warnings:
            warnings.append(summary)
    if isinstance(alignment, Mapping):
        payload["mf4_alignment"] = _plain_diagnostic(alignment)
    return payload


def _merge_source_diagnostic(item, source_key, fd, *, source_identity=""):
    payload = _loader_source_diagnostic(fd)
    if payload is None:
        return
    facts = item.effective_params
    if not isinstance(facts, dict):
        facts = dict(facts or {})
        item.effective_params = facts
    diagnostics = facts.get("source_diagnostics")
    if not isinstance(diagnostics, dict):
        diagnostics = {}
    record = dict(payload)
    if source_identity:
        record["source_identity"] = str(source_identity)
    diagnostics[str(source_key)] = record
    facts["source_diagnostics"] = diagnostics
    existing = [str(text) for text in item.warnings]
    for text in payload["warnings"]:
        if text not in existing:
            item.warnings.append(text)
            existing.append(text)


class _RunReporter:
    """Single funnel for one ``BatchRunner.run`` call's progress and records.

    Progress emission and manifest recording used to be written twice -- once
    down the grouped path and once down the non-grouped one -- which is why
    the two kept drifting apart.  ``run`` now builds exactly one reporter and
    both paths call it, so these three cross-cutting concerns are defined in a
    single place:

    * :meth:`emit` -- every ``BatchProgressEvent`` plus :meth:`emit_progress`,
      the legacy ``progress_callback(int, int)`` shim (which by contract fires
      only for ``done`` items);
    * :meth:`record` -- one manifest entry per item, including artifact facts
      and the recorder-failure fallback;
    * :meth:`emit_cancelled_range` -- the batched tail-cancellation emission.

    Deliberately private: ``run`` owns the instance, nothing else may import
    it.  ``run`` learns the recipe, the recorder and the task plan in stages,
    hence the ``bind_*`` methods rather than one fat constructor.
    """

    def __init__(self, runner, preset, *, on_event=None,
                 progress_callback=None, cancel_token=None):
        self._runner = runner
        self._preset = preset
        self._on_event = on_event
        self._progress_callback = progress_callback
        self._cancel_token = cancel_token
        self._recorder = None
        self._requested_params: Mapping[str, Any] = {}
        self._tasks: Sequence = ()
        self._total = 0
        self._items: list[BatchItemResult] = []
        self._cancelled_item = None
        self.manifest_errors: list[str] = []

    # -- wiring ------------------------------------------------------------

    def bind_recipe(self, requested_params) -> None:
        """Attach the normalized recipe params stamped into every entry."""

        self._requested_params = requested_params

    def bind_recorder(self, recorder) -> None:
        """Attach the manifest recorder (``None`` disables recording)."""

        self._recorder = recorder

    def bind_plan(self, *, tasks, total, items, cancelled_item) -> None:
        """Attach the run plan that tail cancellation walks."""

        self._tasks = tasks
        self._total = total
        self._items = items
        self._cancelled_item = cancelled_item

    # -- progress ----------------------------------------------------------

    def emit(self, event: BatchProgressEvent) -> None:
        if self._on_event:
            self._on_event(event)

    def emit_progress(self, item, task_index, total) -> None:
        """Legacy ``progress_callback(int, int)`` shim.

        The historical contract is "called once per completed task": failed,
        skipped, resumed and cancelled items do not bump it (spec 4.4 / 8).
        """

        if self._progress_callback and item.status == 'done':
            self._progress_callback(task_index, total)

    def emit_cancelled_range(
        self, start_index, message='batch cancelled',
    ) -> None:
        """Cancel every task from ``start_index`` to the end of the plan."""

        for task_index in range(start_index, self._total + 1):
            key, signal = self._tasks[task_index - 1]
            item = self._cancelled_item(key, signal, message)
            self._items.append(item)
            self.record(item, key, self._runner._known_file_data(key))
            self.emit(BatchProgressEvent(
                kind='task_cancelled',
                task_index=task_index,
                total=self._total,
                file_name=item.file_name,
                signal=signal,
                method=self._preset.method,
                task_id=item.task_id,
                message=item.message,
            ))

    # -- manifest ----------------------------------------------------------

    def record(self, item, source_key, fd=None, *, resumed_entry=None) -> None:
        recorder = self._recorder
        if recorder is None:
            return
        preset = self._preset
        source_path = self._runner._source_path_for_facts(source_key, fd)
        source_identity = item.source_identity
        if not source_identity and source_path not in (None, ''):
            source_identity = str(
                Path(source_path).expanduser().resolve(strict=False)
            )
        source = self._runner._task_source_facts(
            source_key, fd, path=source_path, preset=preset,
            channels=_task_channels(
                item.signal, item.input_signal, item.output_signal,
            ),
            source_identity=source_identity or f"file_id:{source_key!r}",
        )
        source.update({
            'group_identity': item.group_identity or 'default',
            'display_name': item.file_name,
        })
        _merge_source_diagnostic(
            item, source_key, fd, source_identity=str(source_identity or ""),
        )
        rpm_signal = getattr(preset, "rpm_signal", None)
        if (
            preset.method == "order_time"
            and isinstance(rpm_signal, (tuple, list))
            and len(rpm_signal) >= 1
            and rpm_signal[0] != source_key
        ):
            rpm_fd = self._runner._known_file_data(rpm_signal[0])
            _merge_source_diagnostic(
                item,
                rpm_signal[0],
                rpm_fd,
                source_identity=self._runner._source_path_for_facts(rpm_signal[0], rpm_fd) or "",
            )
        artifacts = dict(item.artifact_facts or {})
        if item.status == 'done':
            if item.data_path:
                try:
                    data_format = str(
                        preset.outputs.data_format
                    ).lower().lstrip('.')
                    artifacts['data'] = artifact_facts(
                        item.data_path,
                        kind='data',
                        artifact_format=(
                            data_format if data_format == 'xlsx' else 'csv'
                        ),
                        cancel_token=self._cancel_token,
                    )
                except OSError as exc:
                    item.warnings.append(f"data checksum unavailable: {exc}")
            if item.image_path:
                try:
                    width, height = preset.outputs.resolved_image_dimensions()
                    artifacts['image'] = artifact_facts(
                        item.image_path,
                        kind='image',
                        artifact_format=str(
                            preset.outputs.image_format
                        ).lower().lstrip('.'),
                        width=width,
                        height=height,
                        dpi=int(preset.outputs.image_dpi),
                        cancel_token=self._cancel_token,
                    )
                except OSError as exc:
                    item.warnings.append(f"image checksum unavailable: {exc}")
            item.artifact_facts = artifacts
            if any(
                facts.get('checksum_status') != 'complete'
                for facts in artifacts.values()
            ):
                item.warnings.append('artifact checksum incomplete')
                if (
                    self._cancel_token is not None
                    and self._cancel_token.is_set()
                ):
                    item.status = 'cancelled'
                    item.message = 'cancelled during artifact checksum'
        unit = str((resumed_entry or {}).get('channel_unit') or '')
        if fd is not None:
            unit = str(
                (getattr(fd, 'channel_units', None) or {}).get(
                    item.signal, '',
                ) or ''
            )
        entry = {
            'task_id': item.task_id,
            'source_id': source_key,
            'source': source,
            'channel': item.signal,
            'channel_unit': unit,
            'method': item.method,
            'requested_params': self._requested_params,
            'effective_facts': item.effective_params,
            'status': item.status,
            'message': item.message,
            'warnings': list(item.warnings),
            'requested_outputs': dict(item.requested_outputs),
            'effective_outputs': dict(item.effective_outputs),
            'degraded_reason': item.degraded_reason,
            'started_at': item.started_at,
            'finished_at': item.finished_at,
            'artifacts': artifacts,
        }
        if item.method == 'frf':
            input_signal = str(item.input_signal or '').strip()
            output_signal = str(item.output_signal or '').strip()
            input_unit = output_unit = ''
            if fd is not None:
                input_unit = self._runner._channel_unit(fd, input_signal)
                output_unit = self._runner._channel_unit(fd, output_signal)
            entry['channel_unit'] = output_unit
            entry['frf_pair'] = {
                'input': {'channel': input_signal, 'unit': input_unit},
                'output': {'channel': output_signal, 'unit': output_unit},
            }
        try:
            recorder.record(entry)
        except Exception as exc:
            logger.warning(
                "batch run: cannot record manifest entry for task %s "
                "(source=%r, channel=%s, status=%s): %s",
                item.task_id, source_key, item.signal, item.status, exc,
                exc_info=True,
            )
            self.manifest_errors.append(f"cannot update batch manifest: {exc}")


class BatchRunner:
    SUPPORTED_METHODS = {'time', 'fft', 'frf', 'order_time', 'fft_time'}

    def __init__(self, files, loader: Callable | None = None, *,
                 source_registry=None, source_context=None,
                 db_reference_catalog=None, prefer_channel_metadata=True):
        self.files = files
        self._loader = loader
        self._source_registry = (
            source_registry or DEFAULT_SOURCE_ADAPTER_REGISTRY
        )
        self._source_context = dict(source_context or {})
        if 'can_sources' in self._source_context:
            self._source_context['can_sources'] = dict(self._source_context['can_sources'])
        self._can_run_bindings: dict[str, CanDecodeBinding | None] = {}
        # Digests of computed channels, hashed once per run.
        self._channel_edit_cache: dict[tuple[object, str | None], dict | None] = {}
        self._table_clock_cache: dict[object, bytes] = {}
        self._disk_cache: dict[str, object] = {}
        self._source_cache: dict[object, _ResolvedSource] = {}
        self._source_channel_cache: dict[object, frozenset[str]] = {}
        self._source_rename_map: dict[object, tuple] = {}
        self._source_locators: dict[object, str] = {}
        self._source_group_identity_hints: dict[object, str] = {}
        self._descriptor_probe_cache: set[str] = set()
        self._descriptor_source_ids: dict[str, tuple[object, ...]] = {}
        self._descriptor_probe_failures: dict[str, str] = {}
        self._physical_paths: dict[str, str] = {}
        # dB-reference-defaults Task 9 (spec §13 S4 / plan Step 9.2):
        # ``db_reference_catalog`` is an immutable, DUCK-TYPED snapshot
        # exposing ``system_catalog``/``user_catalog`` (see
        # ``mf4_analyzer.ui.db_reference_settings.DbReferenceCatalogSnapshot``)
        # -- this module never imports that settings-backed type, it
        # only reads plain attributes off whatever object the caller passes,
        # so Batch/worker code stays free of desktop settings imports.
        # ``None`` (every pre-Task-9 direct caller/test) resolves against the
        # immutable factory catalog with no user overrides -- unchanged
        # legacy behaviour. ``prefer_channel_metadata`` is a SEPARATE
        # argument (not read off the snapshot) so a caller can pass the
        # service's current preference explicitly alongside its catalog.
        if db_reference_catalog is not None:
            self._db_reference_system_catalog = tuple(
                getattr(db_reference_catalog, 'system_catalog', ()) or ()
            )
            self._db_reference_user_catalog = tuple(
                getattr(db_reference_catalog, 'user_catalog', ()) or ()
            )
        else:
            self._db_reference_system_catalog = db_reference.FACTORY_CATALOG_V1
            self._db_reference_user_catalog = ()
        self._prefer_channel_metadata = bool(prefer_channel_metadata)

    @staticmethod
    def _output_extensions(outputs) -> tuple[str, ...]:
        extensions = []
        if outputs.export_data:
            data_format = str(outputs.data_format).lower().lstrip('.')
            extensions.append(data_format if data_format == 'xlsx' else 'csv')
        if outputs.export_image:
            extensions.append(
                str(getattr(outputs, 'image_format', 'png')).lower().lstrip('.')
            )
        return tuple(extensions)

    @staticmethod
    def _required_artifacts(outputs) -> dict[str, str]:
        required = {}
        if outputs.export_data:
            data_format = str(outputs.data_format).lower().lstrip('.')
            required['data'] = data_format if data_format == 'xlsx' else 'csv'
        if outputs.export_image:
            required['image'] = str(
                getattr(outputs, 'image_format', 'png')
            ).lower().lstrip('.')
        return required

    @classmethod
    def _requested_artifacts(cls, outputs) -> dict[str, str]:
        requested = cls._required_artifacts(outputs)
        if outputs.export_image:
            provenance = getattr(outputs, 'requested_image_format', None)
            if provenance not in (None, ''):
                requested['image'] = str(provenance).lower().lstrip('.')
        return requested

    @staticmethod
    def _probe_image_backend():
        """Import the renderer types before reserving any output paths."""

        from .batch_render import BatchRenderContext, BatchRenderOptions

        return BatchRenderContext, BatchRenderOptions

    @staticmethod
    def _is_allowed_renderer_import_failure(exc: ImportError) -> bool:
        """Return whether a probe failure means the optional renderer is absent.

        The probe may degrade only for a genuinely unavailable renderer stack.
        An import defect inside the application's UI graph is a programming
        error, not a reason to silently drop requested images.
        """
        return is_optional_renderer_import_error(exc)

    def _resolve_effective_outputs(self, outputs) -> EffectiveOutputPlan:
        """Resolve one immutable renderer decision for the complete run."""

        requested = self._requested_artifacts(outputs)
        effective = self._required_artifacts(outputs)
        render_backend_types = None
        degraded_reason = ''
        migration_warnings = list(
            getattr(outputs, 'migration_warnings', ()) or ()
        )
        requested_image = requested.get('image')
        effective_image = effective.get('image')
        if (
            requested_image in _LEGACY_IMAGE_FORMATS
            and effective_image == 'png'
        ):
            migration_warnings.append(
                _legacy_image_format_warning(requested_image)
            )
        migration_warnings = list(dict.fromkeys(
            str(item) for item in migration_warnings if item
        ))
        if 'image' in effective:
            try:
                render_backend_types = self._probe_image_backend()
            except ImportError as exc:
                if not self._is_allowed_renderer_import_failure(exc):
                    raise
                if 'data' not in requested:
                    raise _ImageBackendUnavailable(
                        _RENDER_BACKEND_IMAGE_ONLY_ERROR
                    ) from exc
                effective.pop('image')
                degraded_reason = _RENDER_BACKEND_DEGRADED_REASON
        return EffectiveOutputPlan(
            requested=dict(requested),
            effective=effective,
            render_backend_types=render_backend_types,
            degraded_reason=degraded_reason,
            migration_warnings=tuple(migration_warnings),
        )

    @staticmethod
    def _requested_output_settings(outputs) -> dict:
        try:
            return asdict(outputs)
        except TypeError:
            return {
                field_name: getattr(outputs, field_name)
                for field_name in (
                    'export_data', 'export_image', 'data_format',
                    'image_format', 'image_size', 'image_width',
                    'image_height', 'image_dpi', 'image_background',
                    'image_line_width', 'conflict_policy',
                    'write_manifest', 'resume_policy',
                    'requested_image_format', 'migration_warnings',
                )
                if hasattr(outputs, field_name)
            }

    @staticmethod
    def _lazy_pattern_execution_scope(preset) -> dict[str, Any] | None:
        """Return the complete portable proof for a lazy pattern task scope."""

        source_paths = tuple(getattr(preset, 'source_paths', ()) or ())
        if (
            getattr(preset, 'source', '') == 'current_single'
            or not source_paths
            or tuple(getattr(preset, 'target_pairs', ()) or ())
            or tuple(getattr(preset, 'target_signals', ()) or ())
        ):
            return None
        return {
            'mode': 'lazy_pattern',
            'source_paths': [
                str(Path(path).expanduser().resolve(strict=False))
                for path in source_paths
            ],
            'signal_pattern': str(
                getattr(preset, 'signal_pattern', '') or ''
            ).strip(),
        }

    def seed_source_channels(self, source_channels) -> None:
        """Record known ``{source key: channel names}`` for no-load planning.

        ``_expand_tasks`` filters ``available_per_source`` / ``common`` targets
        against the channels a source actually holds, but planning is
        deliberately no-load: without a resident ``FileData`` it treats every
        source as *unknown* and keeps the task.  One physical file can expand
        into several logical sources holding disjoint channels (a WWT whose
        signals were recorded over different spans, an HDF split by sample
        rate), so the unknown case plans channels into sources that never had
        them -- which blocks Preview outright and lands a spurious
        ``missing signal`` failure in a Run.

        The caller usually does know: BatchSheet holds the probe result the
        input panel already displays.  Seeding it here reaches every planning
        path (Preview and Run alike) without another load.  A later real load
        overwrites these entries with the loaded channel names, so a stale
        hint self-corrects rather than persisting.
        """

        for source_key, names in dict(source_channels or {}).items():
            if names is None:
                continue
            self._source_channel_cache[source_key] = frozenset(
                str(name) for name in names
            )

    @staticmethod
    def _serialized_frf_pair_rules(preset) -> list[dict[str, Any]]:
        return [
            {
                'input_channel': str(rule.input_channel),
                'output_channels': [
                    str(channel) for channel in rule.output_channels
                ],
            }
            for rule in tuple(getattr(preset, 'frf_pair_rules', ()) or ())
        ]

    def _frf_execution_plan(self, preset) -> FrfExecutionPlan:
        """Resolve FRF pairs from metadata only; never load sample arrays."""

        source_keys = self._scope_source_keys(
            preset, allow_source_load=False,
        )
        inventories = []
        for source_key in source_keys:
            fd = self._known_file_data(source_key)
            if fd is not None:
                metadata = getattr(fd, 'source_metadata', {}) or {}
                group_identity = str(
                    metadata.get('group_id')
                    or metadata.get('group_identity')
                    or getattr(fd, 'label_suffix', '')
                    or 'default'
                )
                channels = tuple(fd.get_signal_channels())
            else:
                group_identity = str(
                    self._source_group_identity_hints.get(source_key)
                    or f'unresolved-source:{source_key}'
                )
                cached = self._source_channel_cache.get(source_key)
                channels = None if cached is None else tuple(cached)
            inventories.append({
                'source_id': source_key,
                'group_identity': group_identity,
                'channel_names': channels,
            })
        return resolve_frf_tasks(
            tuple(getattr(preset, 'frf_pair_rules', ()) or ()),
            inventories,
            target_policy=getattr(preset, 'target_policy', 'common'),
        )

    def _build_frf_task_identity(
        self, task, fd, *, params, output_settings,
    ):
        physical_key = self._physical_for_source(task.source_id)
        source_path = getattr(fd, 'filepath', None) if fd is not None else None
        if source_path in (None, '') and physical_key is not None:
            source_path = self._physical_paths.get(physical_key, physical_key)
        source = SimpleNamespace(
            filepath=source_path,
            label_suffix=task.group_identity,
            source_metadata={'group_identity': task.group_identity},
        )
        return build_frf_task_output_identity(
            source,
            file_id=task.source_id,
            input_channel=task.input_channel,
            output_channel=task.output_channel,
            params=params,
            outputs=output_settings,
        )

    def _frf_effective_outputs(self, outputs) -> EffectiveOutputPlan:
        """Resolve FRF images through the same lazy Qt capability taxonomy."""

        return self._resolve_effective_outputs(outputs)

    @staticmethod
    def _frf_effective_facts(prepared, computed) -> dict[str, Any]:
        facts = asdict(computed.result.effective)
        facts.update({
            'estimator': prepared.params.estimator,
            'nfft_mode': prepared.params.nfft_mode,
            'nfft_effective': computed.result.effective.nfft,
            'actual_fs': computed.result.effective.fs,
            'input_channel': prepared.input_channel,
            'output_channel': prepared.output_channel,
            'input_unit': computed.input_unit,
            'output_unit': computed.output_unit,
        })
        time_axis = getattr(prepared, 'time_axis', None)
        if time_axis:
            facts['time_axis'] = dict(time_axis)
        return facts

    @staticmethod
    def _frf_render_series(slot, computed, group):
        from .batch_render_models import BatchFrfSeries

        task = slot['task']
        fd = slot['fd']
        source_name = str(getattr(fd, 'filename', slot['source_key']))
        label = (
            source_name
            if group.group_by == 'channel'
            else f'{task.output_channel} / {task.input_channel}'
        )
        return BatchFrfSeries(
            frequency_hz=computed.result.frequencies,
            transfer=computed.result.transfer,
            coherence=computed.result.coherence,
            label=label,
            source_display_name=source_name,
            input_channel=task.input_channel,
            output_channel=task.output_channel,
            input_unit=computed.input_unit,
            output_unit=computed.output_unit,
            effective_facts=BatchRunner._frf_effective_facts(
                slot['prepared'], computed,
            ),
        )

    def _write_frf_group_image(
        self,
        group,
        series,
        path,
        *,
        preset,
        params,
        effective,
        warnings_out=None,
    ):
        """Build the finalized neutral FRF DTO and call the lazy Qt seam."""

        from .batch_render_models import BatchFrfFigureSpec
        from .signal.analysis_defaults import DEFAULT_COHERENCE_THRESHOLD

        spec = BatchFrfFigureSpec(
            tuple(series),
            magnitude_scale=str(params.get('magnitude_scale', 'db')),
            frequency_scale=str(params.get('frequency_scale', 'log')),
            phase_mode=str(params.get('phase_mode', 'unwrapped')),
            coherence_threshold=float(
                params.get('coherence_threshold', DEFAULT_COHERENCE_THRESHOLD)
            ),
            fade_low_coherence=bool(params.get('fade_low_coherence', True)),
        )
        BatchRenderContext, BatchRenderOptions = effective.render_backend_types
        width, height = preset.outputs.resolved_image_dimensions()
        options = BatchRenderOptions(
            width_px=width,
            height_px=height,
            dpi=int(preset.outputs.image_dpi),
            format='png',
            background=str(preset.outputs.image_background),
            line_width=float(preset.outputs.image_line_width),
        )
        context = BatchRenderContext(
            source_display_name=group.display_name,
            method='frf',
            task_id=group.identity.group_id,
            effective_facts=dict(series[0].effective_facts),
        )
        return self._write_image(
            ('frf', spec),
            path,
            params=params,
            options=options,
            context=context,
            warnings_out=warnings_out,
        )

    @staticmethod
    def _pick_representative_group(groups, source_channels):
        """Return ``(ordinal, group, channel_available)`` for the preview.

        One physical file may expand into several logical sources (HDF splits
        by sample rate), and a selected channel commonly lives in only some of
        them.  Planning stays deliberately no-load, so the runner cannot see
        which channels a source holds — but the caller can: BatchSheet already
        has the probe result.  ``source_channels`` maps a source key to its
        channel names; sources missing from the map are unknown, not empty, so
        they never disqualify a group.

        Without the map the first planned group wins, exactly as before.
        """

        if not source_channels:
            return 1, groups[0], True
        known = {
            key: frozenset(str(name) for name in names)
            for key, names in source_channels.items()
        }
        for ordinal, group in enumerate(groups, start=1):
            if all(
                member.channel in known[member.source_key]
                for member in group.members
                if member.source_key in known
            ):
                return ordinal, group, True
        return 1, groups[0], False

    def plan_render_tasks(self, preset, *, source_channels=None):
        """Return metadata-only render tasks shared by preview and UI cards.

        Planning never loads unresolved sources and never inspects an output
        directory.  Callers that still need conflict detection (Preview / Run)
        keep using :meth:`preview_outputs`.
        """

        self.seed_source_channels(source_channels)
        if preset.method == 'frf':
            return self._plan_frf_render_tasks(preset)
        return self._plan_channel_render_tasks(preset)

    def _plan_channel_render_tasks(self, preset):
        requested_params = normalize_batch_params(preset.params, preset.method)
        render_tasks = []
        for source_key, channel in self._expand_tasks(
            preset, allow_source_load=False,
        ):
            fd = self._known_file_data(source_key)
            if fd is not None:
                identity = self._build_task_identity(
                    fd,
                    file_id=source_key,
                    channel=channel,
                    method=preset.method,
                    params=requested_params,
                )
            else:
                identity = self._build_unresolved_task_identity(
                    source_key,
                    channel=channel,
                    method=preset.method,
                    params=requested_params,
                    group_identity=self._source_group_identity_hints.get(
                        source_key,
                    ),
                )
            render_tasks.append(RenderTask(source_key, channel, identity))
        return tuple(render_tasks)

    def _plan_frf_render_tasks(self, preset):
        plan = self._frf_execution_plan(preset)
        blocking = [
            issue.message for issue in plan.issues if issue.severity == 'error'
        ]
        if blocking:
            raise ValueError('; '.join(blocking))
        return self._frf_render_tasks_from_plan(plan, preset)

    def _frf_render_tasks_from_plan(self, plan, preset):
        requested_params = normalize_batch_params(preset.params, 'frf')
        output_settings = self._requested_output_settings(preset.outputs)
        render_tasks = []
        for task in plan.ordered_candidates:
            if isinstance(task, SkippedFrfTask):
                continue
            fd = self._known_file_data(task.source_id)
            identity = self._build_frf_task_identity(
                task,
                fd,
                params=requested_params,
                output_settings=output_settings,
            )
            render_tasks.append(RenderTask(
                task.source_id,
                f'{task.output_channel} / {task.input_channel}',
                identity,
            ))
        return tuple(render_tasks)

    def preview_outputs(
        self, preset, output_dir, *, source_channels=None,
    ) -> BatchOutputPreview:
        """Return UI-safe output counts without loading unresolved sources.

        ``source_channels`` is an optional ``{source key: channel names}`` map.
        It both narrows the no-load expansion to the channels a source really
        holds (see :meth:`seed_source_channels`) and picks a representative
        group the user can actually see rendered; omitting it preserves the
        historical planning result.
        """

        self.seed_source_channels(source_channels)
        output_issues = validate_outputs(preset.outputs)
        if output_issues:
            raise ValueError('; '.join(str(issue) for issue in output_issues))
        if preset.method == 'frf':
            return self._preview_frf_outputs(
                preset, output_dir, source_channels=source_channels,
            )
        render_tasks = list(self._plan_channel_render_tasks(preset))
        requested_params = normalize_batch_params(preset.params, preset.method)

        required = self._required_artifacts(preset.outputs)
        output_dir = Path(output_dir)
        data_extension = required.get('data')
        image_extension = required.get('image')
        data_conflicting_tasks = set()
        if data_extension is not None:
            for task in render_tasks:
                path = output_dir / f'{task.identity.stem}.{data_extension}'
                if path.exists():
                    data_conflicting_tasks.add(task.identity.task_id)

        group_by = str(requested_params.get(
            'render_group_by', 'none',
        ) or 'none').strip().lower()
        groups = (
            group_render_tasks(render_tasks, requested_params)
            if image_extension is not None else ()
        )
        # Ungrouped formal runs execute ``_expand_tasks`` order.  The grouping
        # helper intentionally sorts singleton groups for stable identities,
        # so restore execution order here before selecting the representative.
        if group_by == 'none' and groups:
            groups_by_id = {group.identity.group_id: group for group in groups}
            groups = tuple(
                groups_by_id[task.identity.task_id] for task in render_tasks
            )
        image_conflicting_groups = set()
        image_conflicting_tasks = set()
        for group in groups:
            path = output_dir / f'{group.identity.stem}.{image_extension}'
            if not path.exists():
                continue
            image_conflicting_groups.add(group.identity.group_id)
            if group.group_by == 'none':
                image_conflicting_tasks.update(
                    member.identity.task_id for member in group.members
                )

        data_conflict_count = len(data_conflicting_tasks)
        image_conflict_count = len(image_conflicting_groups)
        if group_by == 'none':
            conflict_count = len(
                data_conflicting_tasks | image_conflicting_tasks
            )
            group_count = 0
        else:
            conflict_count = data_conflict_count + image_conflict_count
            group_count = len(groups)
        data_artifact_count = (
            len(render_tasks) if data_extension is not None else 0
        )
        image_artifact_count = len(groups)
        width, height = preset.outputs.resolved_image_dimensions()
        representative = None
        if groups:
            ordinal, group, channel_available = self._pick_representative_group(
                groups, source_channels,
            )
            representative = BatchRepresentativeGroup(
                group_id=group.identity.group_id,
                display_name=group.display_name,
                group_by=group.group_by,
                member_count=len(group.members),
                required_source_count=len({
                    member.source_key for member in group.members
                }),
                planned_stem=group.identity.stem,
                ordinal=ordinal,
                total_groups=len(groups),
                channel_available=channel_available,
            )
        return BatchOutputPreview(
            task_count=len(render_tasks),
            artifact_count=data_artifact_count + image_artifact_count,
            conflict_count=conflict_count,
            image_format=str(preset.outputs.image_format).lower().lstrip('.'),
            image_width=width,
            image_height=height,
            image_dpi=int(preset.outputs.image_dpi),
            conflict_policy=str(preset.outputs.conflict_policy).lower(),
            group_count=group_count,
            data_artifact_count=data_artifact_count,
            image_artifact_count=image_artifact_count,
            data_conflict_count=data_conflict_count,
            image_conflict_count=image_conflict_count,
            representative_group=representative,
        )

    def _preview_frf_outputs(
        self, preset, output_dir, *, source_channels=None,
    ) -> BatchOutputPreview:
        """Estimate FRF artifacts from metadata only; never validate samples."""

        requested_params = normalize_batch_params(preset.params, 'frf')
        plan = self._frf_execution_plan(preset)
        blocking = [
            issue.message for issue in plan.issues if issue.severity == 'error'
        ]
        if blocking:
            raise ValueError('; '.join(blocking))
        render_tasks = list(self._frf_render_tasks_from_plan(plan, preset))

        required = self._required_artifacts(preset.outputs)
        data_extension = required.get('data')
        image_extension = required.get('image')
        output_dir = Path(output_dir)
        data_conflicting_tasks = {
            task.identity.task_id
            for task in render_tasks
            if data_extension is not None
            and (output_dir / f'{task.identity.stem}.{data_extension}').exists()
        }
        output_settings = self._requested_output_settings(preset.outputs)
        groups = (
            group_render_tasks(
                render_tasks,
                requested_params,
                outputs=output_settings,
            )
            if image_extension is not None else ()
        )
        group_by = str(
            requested_params.get('render_group_by', 'none') or 'none'
        ).strip().lower()
        if group_by == 'none' and groups:
            by_id = {group.identity.group_id: group for group in groups}
            groups = tuple(by_id[task.identity.task_id] for task in render_tasks)
        image_conflicting_groups = {
            group.identity.group_id
            for group in groups
            if (output_dir / f'{group.identity.stem}.{image_extension}').exists()
        }
        image_conflicting_tasks = {
            member.identity.task_id
            for group in groups
            if group.identity.group_id in image_conflicting_groups
            and group.group_by == 'none'
            for member in group.members
        }
        data_conflict_count = len(data_conflicting_tasks)
        image_conflict_count = len(image_conflicting_groups)
        conflict_count = (
            len(data_conflicting_tasks | image_conflicting_tasks)
            if group_by == 'none'
            else data_conflict_count + image_conflict_count
        )
        width, height = preset.outputs.resolved_image_dimensions()
        representative = None
        if groups:
            ordinal, group, channel_available = 1, groups[0], True
            if source_channels:
                known = {
                    key: frozenset(str(name) for name in names)
                    for key, names in source_channels.items()
                }
                channel_available = False
                for candidate_index, candidate in enumerate(groups, start=1):
                    if all(
                        member.source_key not in known
                        or {
                            member.input_channel,
                            member.output_channel,
                        }.issubset(known[member.source_key])
                        for member in candidate.members
                    ):
                        ordinal, group, channel_available = (
                            candidate_index, candidate, True
                        )
                        break
            representative = BatchRepresentativeGroup(
                group_id=group.identity.group_id,
                display_name=group.display_name,
                group_by=group.group_by,
                member_count=len(group.members),
                required_source_count=len({
                    member.source_key for member in group.members
                }),
                planned_stem=group.identity.stem,
                ordinal=ordinal,
                total_groups=len(groups),
                channel_available=channel_available,
            )
        return BatchOutputPreview(
            task_count=len(plan.ordered_candidates),
            artifact_count=(
                (len(render_tasks) if data_extension is not None else 0)
                + len(groups)
            ),
            conflict_count=conflict_count,
            image_format=str(preset.outputs.image_format).lower().lstrip('.'),
            image_width=width,
            image_height=height,
            image_dpi=int(preset.outputs.image_dpi),
            conflict_policy=str(preset.outputs.conflict_policy).lower(),
            estimated=True,
            group_count=(0 if group_by == 'none' else len(groups)),
            data_artifact_count=(
                len(render_tasks) if data_extension is not None else 0
            ),
            image_artifact_count=len(groups),
            data_conflict_count=data_conflict_count,
            image_conflict_count=image_conflict_count,
            representative_group=representative,
        )

    def preview_group(
        self,
        preset,
        group_id: str,
        temp_dir,
        *,
        cancel_token: threading.Event | None = None,
    ) -> BatchPreviewResult:
        """Render exactly one planned group into a caller-owned temp directory.

        Planning is deliberately no-load.  The selected group is then executed
        through the normal ``run()`` path with an image-only, no-manifest
        output contract, which keeps preprocessing, figure specification,
        renderer, dimensions, and DPI identical to a formal run.
        """
        if preset.method == 'frf':
            return self._preview_frf_group(
                preset, group_id, temp_dir, cancel_token=cancel_token,
            )
        requested_params = normalize_batch_params(preset.params, preset.method)
        tasks = list(self._expand_tasks(preset, allow_source_load=False))
        render_tasks = []
        for source_key, channel in tasks:
            fd = self._known_file_data(source_key)
            identity = (
                self._build_task_identity(
                    fd, file_id=source_key, channel=channel,
                    method=preset.method, params=requested_params,
                )
                if fd is not None else self._build_unresolved_task_identity(
                    source_key, channel=channel, method=preset.method,
                    params=requested_params,
                    group_identity=self._source_group_identity_hints.get(source_key),
                )
            )
            render_tasks.append(RenderTask(source_key, channel, identity))
        groups = group_render_tasks(render_tasks, requested_params)
        group = next(
            (candidate for candidate in groups
             if candidate.identity.group_id == str(group_id)),
            None,
        )
        if group is None:
            return BatchPreviewResult(
                image_path=None, group_id=str(group_id), display_name="",
                loaded_source_count=0, message="代表输出组已失效",
            )

        # Target pairs are runtime-only and bound to the selected group.  They
        # neither mutate the supplied preset nor enter a persisted preset.
        preview_outputs = replace(
            preset.outputs,
            export_data=False,
            export_image=True,
            image_format="png",
            write_manifest=False,
        )
        preview_preset = replace(
            preset,
            target_pairs=tuple(
                (member.source_key, member.channel) for member in group.members
            ),
            outputs=preview_outputs,
        )
        result = self.run(
            preview_preset, temp_dir, cancel_token=cancel_token,
        )
        matched_group = next(
            (
                candidate for candidate in result.render_groups
                if candidate.group_id == group.identity.group_id
            ),
            None,
        )
        if matched_group is not None and matched_group.image_path:
            preview_image_path = matched_group.image_path
        else:
            images = [
                item.image_path for item in result.items
                if item.image_path and item.status in {"done", "resumed"}
            ]
            preview_image_path = images[0] if images else None
        return BatchPreviewResult(
            image_path=preview_image_path,
            group_id=group.identity.group_id,
            display_name=group.display_name,
            loaded_source_count=len({member.source_key for member in group.members}),
            warnings=tuple(result.warnings),
            status=result.status,
            message="; ".join(result.blocked),
        )

    def _preview_frf_group(
        self, preset, group_id: str, temp_dir, *, cancel_token=None,
    ) -> BatchPreviewResult:
        """Load, preflight, compute and render only the selected FRF group."""

        params = normalize_batch_params(preset.params, 'frf')
        plan = self._frf_execution_plan(preset)
        if plan.has_blocking_issues:
            message = '; '.join(
                issue.message for issue in plan.issues
                if issue.severity == 'error'
            )
            return BatchPreviewResult(
                image_path=None,
                group_id=str(group_id),
                display_name='',
                loaded_source_count=0,
                status='blocked',
                message=message,
            )
        output_settings = self._requested_output_settings(preset.outputs)
        render_tasks = []
        for task in plan.ordered_candidates:
            if isinstance(task, SkippedFrfTask):
                continue
            identity = self._build_frf_task_identity(
                task,
                self._known_file_data(task.source_id),
                params=params,
                output_settings=output_settings,
            )
            render_tasks.append(RenderTask(
                task.source_id,
                f'{task.output_channel} / {task.input_channel}',
                identity,
            ))
        groups = group_render_tasks(
            render_tasks, params, outputs=output_settings,
        )
        group = next(
            (
                candidate for candidate in groups
                if candidate.identity.group_id == str(group_id)
            ),
            None,
        )
        if group is None:
            return BatchPreviewResult(
                image_path=None,
                group_id=str(group_id),
                display_name='',
                loaded_source_count=0,
                status='blocked',
                message='代表输出组已失效',
            )

        try:
            effective = self._frf_effective_outputs(preset.outputs)
        except _ImageBackendUnavailable as exc:
            return BatchPreviewResult(
                image_path=None,
                group_id=group.identity.group_id,
                display_name=group.display_name,
                loaded_source_count=0,
                status='blocked',
                message=str(exc),
            )
        if 'image' not in effective.effective:
            return BatchPreviewResult(
                image_path=None,
                group_id=group.identity.group_id,
                display_name=group.display_name,
                loaded_source_count=0,
                status='blocked',
                message=effective.degraded_reason,
            )

        warnings = list(effective.migration_warnings)
        loaded_sources = set()
        series = []
        try:
            for member in group.members:
                self._check_cancel(cancel_token, 'FRF representative preview')
                _fid, fd_or_fail = self._resolve_task_file(member.source_key)
                if isinstance(fd_or_fail, _LoadFailure):
                    raise IOError(fd_or_fail.error)
                prepared = batch_compute.prepare_frf_task(
                    fd_or_fail,
                    member.input_channel,
                    member.output_channel,
                    params,
                )
                computed = batch_compute.compute_prepared_frf(
                    prepared, cancel_token=cancel_token,
                )
                warnings.extend(prepared.warnings)
                warnings.extend(computed.result.warnings)
                loaded_sources.add(member.source_key)
                slot = {
                    'task': member,
                    'source_key': member.source_key,
                    'fd': fd_or_fail,
                    'prepared': prepared,
                }
                series.append(self._frf_render_series(slot, computed, group))
            self._check_cancel(cancel_token, 'FRF representative render')
            preview_dir = Path(temp_dir)
            preview_dir.mkdir(parents=True, exist_ok=True)
            image_path = preview_dir / f'{group.identity.stem}.png'
            self._write_frf_group_image(
                group,
                series,
                image_path,
                preset=preset,
                params=params,
                effective=effective,
                warnings_out=warnings,
            )
        except (_BatchCancelled, BatchFrfDataError, OSError) as exc:
            return BatchPreviewResult(
                image_path=None,
                group_id=group.identity.group_id,
                display_name=group.display_name,
                loaded_source_count=len(loaded_sources),
                warnings=tuple(dict.fromkeys(warnings)),
                status='blocked',
                message=str(exc),
            )
        finally:
            for physical_key in tuple(self._disk_cache):
                self._evict_physical(physical_key)
        return BatchPreviewResult(
            image_path=str(image_path),
            group_id=group.identity.group_id,
            display_name=group.display_name,
            loaded_source_count=len(loaded_sources),
            warnings=tuple(dict.fromkeys(warnings)),
            status='done',
            message='',
        )

    def run(self, preset, output_dir,
            progress_callback: Callable[[int, int], None] | None = None,
            *,
            on_event: Callable[[BatchProgressEvent], None] | None = None,
            cancel_token: threading.Event | None = None,
            resume_manifest=None,
            retry_failed_manifest=None) -> BatchRunResult:
        """Run with import cancellation scoped to this invocation/thread."""
        from .io.import_process import import_context
        with import_context(cancel_check=cancel_token.is_set if cancel_token is not None else None):
            try:
                return self._run_impl(
                    preset, output_dir, progress_callback, on_event=on_event,
                    cancel_token=cancel_token, resume_manifest=resume_manifest,
                    retry_failed_manifest=retry_failed_manifest,
                )
            finally:
                self._source_cache.clear()
                self._disk_cache.clear()
                self._can_run_bindings.clear()
                self._channel_edit_cache.clear()
                self._table_clock_cache.clear()

    def _run_impl(self, preset, output_dir,
            progress_callback: Callable[[int, int], None] | None = None,
            *,
            on_event: Callable[[BatchProgressEvent], None] | None = None,
            cancel_token: threading.Event | None = None,
            resume_manifest=None,
            retry_failed_manifest=None) -> BatchRunResult:
        """Execute ``preset`` over the runner's sources and write ``output_dir``.

        This is a dispatch skeleton, not a worker.  It initializes the run
        (output dir, recipe fingerprint, manifest recorder, resume/retry
        decision, task expansion, run plan, effective outputs), then hands the
        actual work to exactly one of two paths and assembles the result:

        * ``render_groups`` non-empty -> :meth:`_run_grouped_compute` followed
          by :meth:`_run_grouped_render`, both inside one series-spool context;
        * otherwise -> :meth:`_run_sequential`.

        The two paths stay separate on purpose: the spool, the group image and
        group-level resume are real product semantics, not duplication.  What
        *was* duplicated -- progress emission, the legacy progress callback and
        manifest recording -- is funnelled through the one ``_RunReporter``
        built here, so both paths report identically by construction.

        Every early exit goes through ``_finish_result`` so a blocked run still
        finalizes the manifest and emits its ``run_finished`` event.
        """

        from .io.import_process import ImportProcessError

        output_dir = Path(output_dir)
        # One reporter per run: every progress event, every legacy progress
        # callback and every manifest entry -- grouped path and non-grouped
        # path alike -- goes through it.
        reporter = _RunReporter(
            self, preset,
            on_event=on_event,
            progress_callback=progress_callback,
            cancel_token=cancel_token,
        )
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            err = f"cannot create output dir: {exc}"
            logger.warning(
                "batch run: cannot create output dir %s: %s",
                output_dir, exc, exc_info=True,
            )
            reporter.emit(BatchProgressEvent(
                kind='run_finished',
                final_status='blocked',
            ))
            return BatchRunResult(status='blocked', blocked=[err])

        try:
            requested_params = normalize_batch_params(
                preset.params, preset.method,
            )
            output_settings = self._requested_output_settings(preset.outputs)
            recipe_id = recipe_fingerprint(
                requested_params,
                preset.method,
                group_identity=(
                    {'frf_pair_rules': self._serialized_frf_pair_rules(preset)}
                    if preset.method == 'frf' else None
                ),
                outputs=output_settings,
            )
        except Exception as exc:
            logger.warning(
                "batch run: cannot normalize recipe params for preset %s: %s",
                preset.name, exc, exc_info=True,
            )
            reporter.emit(BatchProgressEvent(
                kind='run_finished', final_status='blocked',
            ))
            return BatchRunResult(status='blocked', blocked=[str(exc)])

        reporter.bind_recipe(requested_params)
        recorder = None
        # The reporter owns the list; ``_finish_result`` and the manifest
        # fallbacks below keep appending to that same object.
        manifest_errors: list[str] = reporter.manifest_errors
        run_migration_warnings: tuple[str, ...] = tuple(
            getattr(preset.outputs, 'migration_warnings', ()) or ()
        )
        if bool(getattr(preset.outputs, 'write_manifest', True)):
            try:
                normalized_recipe = {
                    'method': preset.method,
                    'params': requested_params,
                    'rpm_channel': preset.rpm_channel,
                    'rpm_signal': preset.rpm_signal,
                    'outputs': output_settings,
                }
                if preset.method == 'frf':
                    normalized_recipe['frf_pair_rules'] = (
                        self._serialized_frf_pair_rules(preset)
                    )
                execution_scope = self._lazy_pattern_execution_scope(preset)
                if execution_scope is not None:
                    normalized_recipe['execution_scope'] = execution_scope
                manifest_dir = output_dir / '.tracelab' / 'runs'
                recorder = BatchManifestRecorder(
                    manifest_dir,
                    preset_name=preset.name,
                    normalized_recipe=normalized_recipe,
                    recipe_fingerprint=recipe_id,
                    requested_outputs=output_settings,
                )
                recorder.start()
            except Exception as exc:
                err = f"cannot create batch manifest: {exc}"
                logger.warning(
                    "batch run: cannot create/start manifest recorder under "
                    "%s for preset %s: %s",
                    output_dir, preset.name, exc, exc_info=True,
                )
                reporter.emit(BatchProgressEvent(
                    kind='run_finished', final_status='blocked',
                ))
                return BatchRunResult(status='blocked', blocked=[err])

        reporter.bind_recorder(recorder)
        # Bound once so the 13 terminal exits below stay one call each.  Note
        # ``run_migration_warnings`` is *not* bound here: it is rebound from
        # the effective output plan further down, so every call site passes
        # the value that is current at that point.
        finish_result = partial(
            self._finish_result, reporter=reporter, recorder=recorder,
        )

        recipe_issues = (
            *validate_outputs(preset.outputs),
            *validate_recipe(
                preset.method,
                preset.params,
                rpm_channel=preset.rpm_channel,
                rpm_signal=preset.rpm_signal,
            ),
        )
        if recipe_issues:
            err = "; ".join(str(issue) for issue in recipe_issues)
            return finish_result(
                'blocked', blocked=[err],
                run_migration_warnings=run_migration_warnings,
            )

        if resume_manifest is not None and retry_failed_manifest is not None:
            return finish_result(
                'blocked',
                blocked=['resume_manifest and retry_failed_manifest are mutually exclusive'],
                run_migration_warnings=run_migration_warnings,
            )

        resume_data = None
        resume_policy = str(
            getattr(preset.outputs, 'resume_policy', 'none') or 'none'
        ).strip().lower()
        if resume_manifest is not None and resume_policy != 'manifest':
            return finish_result(
                'blocked',
                blocked=[
                    'resume_manifest requires outputs.resume_policy="manifest"'
                ],
                run_migration_warnings=run_migration_warnings,
            )
        if resume_policy == 'manifest':
            try:
                if resume_manifest is not None:
                    resume_data = load_batch_manifest(resume_manifest)
                else:
                    manifest_dirs = (
                        output_dir / '.tracelab' / 'runs', output_dir,
                    )
                    candidates = sorted(
                        (
                            path
                            for directory in manifest_dirs
                            if directory.is_dir()
                            for path in directory.glob('batch-manifest__*.json')
                            if not path.name.endswith('.partial.json')
                        ),
                        key=lambda path: path.stat().st_mtime_ns,
                        reverse=True,
                    )
                    for candidate in candidates:
                        loaded = load_batch_manifest(candidate)
                        if loaded.get('recipe_fingerprint') == recipe_id:
                            resume_data = loaded
                            break
            except Exception as exc:
                logger.warning(
                    "batch run: cannot load resume manifest "
                    "(resume_manifest=%s, output_dir=%s): %s",
                    resume_manifest, output_dir, exc, exc_info=True,
                )
                return finish_result(
                    'blocked', blocked=[f"cannot load resume manifest: {exc}"],
                    run_migration_warnings=run_migration_warnings,
                )

        retry_scope = None
        retry_data = None
        if retry_failed_manifest is not None:
            try:
                retry_data = load_batch_manifest(retry_failed_manifest)
                retry_scope = retry_failed_scope(
                    retry_data,
                    recipe_fingerprint=recipe_id,
                )
            except ManifestRecipeMismatch as exc:
                return finish_result(
                    'blocked', blocked=[str(exc)],
                    run_migration_warnings=run_migration_warnings,
                )
            except Exception as exc:
                logger.warning(
                    "batch run: cannot load retry manifest %s: %s",
                    retry_failed_manifest, exc, exc_info=True,
                )
                return finish_result(
                    'blocked', blocked=[f"cannot load retry manifest: {exc}"],
                    run_migration_warnings=run_migration_warnings,
                )
            if not retry_scope:
                return finish_result(
                    'blocked',
                    blocked=['retry manifest has no failed or cancelled tasks'],
                    run_migration_warnings=run_migration_warnings,
                )

        if preset.method == 'frf':
            return self._run_frf(
                preset,
                output_dir,
                reporter=reporter,
                recorder=recorder,
                finish_result=finish_result,
                requested_params=requested_params,
                output_settings=output_settings,
                recipe_id=recipe_id,
                resume_data=resume_data,
                retry_data=retry_data,
                cancel_token=cancel_token,
                run_migration_warnings=run_migration_warnings,
            )

        group_by = str(requested_params.get(
            'render_group_by', 'none',
        ) or 'none').strip().lower()
        explicit_grouping = preset.method == 'time' and group_by != 'none'
        apply_retry_scope = partial(
            self._apply_retry_scope,
            retry_scope=retry_scope,
            preset=preset,
            explicit_grouping=explicit_grouping,
        )
        deferred_path_scope = bool(
            tuple(getattr(preset, 'target_signals', ()) or ())
            and not tuple(getattr(preset, 'target_pairs', ()) or ())
            and not tuple(getattr(preset, 'source_ids', ()) or ())
            and (
                tuple(getattr(preset, 'source_paths', ()) or ())
                or (
                    tuple(getattr(preset, 'file_paths', ()) or ())
                    and not tuple(getattr(preset, 'file_ids', ()) or ())
                )
            )
        )
        try:
            tasks = list(self._expand_tasks(
                preset,
                allow_source_load=False,
            ))
        except Exception as exc:
            logger.warning(
                "batch run: cannot expand tasks for preset %s "
                "(allow_source_load=False): %s",
                preset.name, exc, exc_info=True,
            )
            for physical_key in tuple(self._disk_cache):
                self._evict_physical(physical_key)
            return finish_result(
                'cancelled' if isinstance(exc, ImportProcessError) and exc.code == 'cancelled' else 'blocked',
                blocked=[] if isinstance(exc, ImportProcessError) and exc.code == 'cancelled' else [str(exc)],
                run_migration_warnings=run_migration_warnings,
            )
        recovery_scope_manifest = retry_data
        if recovery_scope_manifest is None and resume_data is not None:
            recovery_scope_manifest = resume_data
        if not tasks and explicit_grouping:
            tasks = self._recover_lazy_manifest_tasks(
                preset,
                recovery_scope_manifest,
                recipe_id=recipe_id,
                requested_params=requested_params,
            )
        if retry_scope is not None and not explicit_grouping:
            tasks = [
                (source_key, channel)
                for source_key, channel in tasks
                if (source_key, channel, preset.method) in retry_scope
            ]
        deferred_paths = {
            str(path)
            for path in (
                tuple(getattr(preset, 'source_paths', ()) or ())
                or tuple(getattr(preset, 'file_paths', ()) or ())
            )
        }
        deferred_path_scope = deferred_path_scope and any(
            str(source_key) in deferred_paths for source_key, _channel in tasks
        )
        tasks, render_tasks, render_groups = self._build_run_plan(
            tasks,
            preset=preset,
            requested_params=requested_params,
            explicit_grouping=explicit_grouping,
        )
        tasks, render_tasks, render_groups = apply_retry_scope(
            tasks, render_tasks, render_groups,
        )

        try:
            effective_plan = self._resolve_effective_outputs(preset.outputs)
            run_migration_warnings = effective_plan.migration_warnings
        except _ImageBackendUnavailable as exc:
            requested = self._requested_artifacts(preset.outputs)
            failed_plan = EffectiveOutputPlan(
                requested=requested,
                effective={},
                render_backend_types=None,
                degraded_reason='',
                migration_warnings=tuple(
                    getattr(preset.outputs, 'migration_warnings', ()) or ()
                ),
            )
            failed_items = []
            for source_key, signal_name in tasks:
                fd = self._known_file_data(source_key)
                identity = next(
                    task.identity for task in render_tasks
                    if task.source_key == source_key and task.channel == signal_name
                )
                item = BatchItemResult(
                    method=preset.method,
                    file_id=source_key,
                    file_name=(
                        str(fd.filename) if fd is not None else str(source_key)
                    ),
                    signal=signal_name,
                    status='failed',
                    message=str(exc),
                    task_id=identity.task_id,
                    source_identity=identity.source_identity,
                    group_identity=identity.group_identity,
                    requested_outputs=dict(requested),
                    effective_outputs={},
                    warnings=list(failed_plan.migration_warnings),
                    finished_at=utc_now(),
                )
                failed_items.append(item)
                reporter.record(item, source_key, fd)
            if recorder is not None:
                for group in render_groups:
                    try:
                        recorder.upsert_render_group(
                            self._render_group_manifest_entry(
                                group,
                                failed_plan,
                                preset,
                                status='failed',
                                message=str(exc),
                            )
                        )
                    except Exception as manifest_exc:
                        logger.warning(
                            "batch run: cannot upsert render-group manifest "
                            "entry for group %s (image backend unavailable): %s",
                            group.identity.group_id, manifest_exc,
                            exc_info=True,
                        )
                        manifest_errors.append(
                            f'cannot update batch manifest: {manifest_exc}'
                        )
            return finish_result(
                'blocked', items=failed_items, blocked=[str(exc)],
                run_migration_warnings=run_migration_warnings,
            )

        if deferred_path_scope:
            tasks, render_tasks, render_groups = [], [], []
        if not tasks:
            try:
                tasks = list(self._expand_tasks(
                    preset,
                    allow_source_load=True,
                ))
            except Exception as exc:
                logger.warning(
                    "batch run: cannot expand tasks for preset %s "
                    "(allow_source_load=True): %s",
                    preset.name, exc, exc_info=True,
                )
                for physical_key in tuple(self._disk_cache):
                    self._evict_physical(physical_key)
                return finish_result(
                    'cancelled' if cancel_token is not None and cancel_token.is_set() else 'blocked',
                    blocked=[] if cancel_token is not None and cancel_token.is_set() else [str(exc)],
                    run_migration_warnings=run_migration_warnings,
                )
            if not tasks:
                for physical_key in tuple(self._disk_cache):
                    self._evict_physical(physical_key)
                return finish_result(
                    'blocked', blocked=['no matching batch tasks'],
                    run_migration_warnings=run_migration_warnings,
                )
            if retry_scope is not None and not explicit_grouping:
                tasks = [
                    (source_key, channel)
                    for source_key, channel in tasks
                    if (source_key, channel, preset.method) in retry_scope
                ]
                if not tasks:
                    for physical_key in tuple(self._disk_cache):
                        self._evict_physical(physical_key)
                    return finish_result(
                        'blocked', blocked=['no matching batch tasks'],
                        run_migration_warnings=run_migration_warnings,
                    )
            tasks, render_tasks, render_groups = self._build_run_plan(
                tasks,
                preset=preset,
                requested_params=requested_params,
                explicit_grouping=explicit_grouping,
            )
            tasks, render_tasks, render_groups = apply_retry_scope(
                tasks, render_tasks, render_groups,
            )

        items: list[BatchItemResult] = []
        blocked: list[str] = []
        total = len(tasks)
        requested_artifacts = self._required_artifacts(preset.outputs)

        reporter.bind_plan(
            tasks=tasks, total=total, items=items,
            cancelled_item=partial(
                self._cancelled_item,
                preset=preset,
                requested_params=requested_params,
                requested_artifacts=requested_artifacts,
            ),
        )

        if render_groups:
            group_for_task = {
                (member.source_key, member.channel): group
                for group in render_groups
                for member in group.members
            }
            member_for_task = {
                member.identity.task_id: member
                for group in render_groups
                for member in group.members
            }
            recovery_manifest = retry_data
            if (
                recovery_manifest is None
                and resume_data is not None
                and resume_data.get('recipe_fingerprint') == recipe_id
            ):
                recovery_manifest = resume_data
            group_recovery = {
                group.identity.group_id: self._plan_group_recovery(
                    group,
                    preset,
                    resume_manifest=recovery_manifest,
                    retry_scope=retry_scope,
                    image_format=str(
                        effective_plan.effective.get('image', '')
                    ),
                    cancel_token=cancel_token,
                    requested_params=requested_params,
                    method=preset.method,
                )
                for group in render_groups
            }
            reusable_data_entries = {
                member.identity.task_id: entry
                for member in member_for_task.values()
                for entry in [self._resumable_group_data_entry(
                    recovery_manifest, member, preset, cancel_token=cancel_token,
                    requested_params=requested_params, method=preset.method,
                )]
                if entry is not None
            }
            prior_data_entries = {
                str(entry.get('task_id')): entry
                for entry in (recovery_manifest or {}).get('entries', ())
                if entry.get('task_id')
            }
            prior_group_entries = {
                str(entry.get('group_id')): entry
                for entry in (recovery_manifest or {}).get('render_groups', ())
                if entry.get('group_id')
            }

            group_results: dict[str, list[TaskComputeResult]] = {
                group.identity.group_id: [] for group in render_groups
            }
            group_blocked: dict[str, str] = {}
            group_failed: dict[str, str] = {}
            deferred_group_terminals: dict[str, tuple[int, str, str]] = {}
            spool_class = None
            spool_module = None
            if (
                'image' in effective_plan.effective
                and any(
                    decision.image_write_required
                    for decision in group_recovery.values()
                )
            ):
                from . import batch_series_spool as spool_module

                spool_class = spool_module.BatchSeriesSpool
            for group in render_groups:
                decision = group_recovery[group.identity.group_id]
                if spool_module is not None and decision.image_write_required:
                    try:
                        spool_module.validate_group_shape(
                            member_count=len(group.members),
                            panel_count=(
                                len(group.members)
                                if group.layout == 'subplot' else 0
                            ),
                        )
                    except ValueError as exc:
                        logger.warning(
                            "batch run: group %s fails spool shape validation "
                            "(members=%d, layout=%s), degrading to blocked: %s",
                            group.identity.group_id, len(group.members),
                            group.layout, exc, exc_info=True,
                        )
                        group_blocked[group.identity.group_id] = str(exc)
                if recorder is not None:
                    try:
                        reusable = decision.reusable_group
                        recorder.upsert_render_group(
                            self._render_group_manifest_entry(
                                group,
                                effective_plan,
                                preset,
                                status=(
                                    'done' if reusable is not None
                                    else 'degraded'
                                    if effective_plan.degraded_reason else 'pending'
                                ),
                                message=(
                                    'manifest-proven group resume'
                                    if reusable is not None
                                    else effective_plan.degraded_reason
                                ),
                                warnings=(
                                    reusable.get('warnings', ())
                                    if reusable is not None else ()
                                ),
                                artifact=(
                                    reusable.get('artifact')
                                    if reusable is not None else None
                                ),
                            )
                        )
                    except Exception as exc:
                        logger.warning(
                            "batch run: cannot upsert render-group manifest "
                            "entry for group %s (initial state): %s",
                            group.identity.group_id, exc, exc_info=True,
                        )
                        manifest_errors.append(
                            f'cannot update batch manifest: {exc}'
                        )

            if spool_class is not None:
                spool_context = spool_class()
            else:
                spool_context = nullcontext(None)
            with spool_context as spool:
                cancelled = self._run_grouped_compute(
                    preset, output_dir, tasks, render_tasks, render_groups,
                    spool,
                    reporter=reporter,
                    effective_plan=effective_plan,
                    cancel_token=cancel_token,
                    group_for_task=group_for_task,
                    group_recovery=group_recovery,
                    group_results=group_results,
                    group_blocked=group_blocked,
                    group_failed=group_failed,
                    reusable_data_entries=reusable_data_entries,
                    prior_data_entries=prior_data_entries,
                    deferred_group_terminals=deferred_group_terminals,
                    items=items, blocked=blocked, total=total,
                )
                cancelled, render_group_outcomes = self._run_grouped_render(
                    preset, output_dir, render_groups, spool,
                    reporter=reporter,
                    recorder=recorder,
                    effective_plan=effective_plan,
                    cancel_token=cancel_token,
                    group_results=group_results,
                    group_recovery=group_recovery,
                    group_failed=group_failed,
                    group_blocked=group_blocked,
                    prior_group_entries=prior_group_entries,
                    deferred_group_terminals=deferred_group_terminals,
                    cancelled=cancelled, blocked=blocked, total=total,
                )

            if cancelled:
                status = 'cancelled'
            elif blocked and not any(
                item.status in {'done', 'skipped', 'resumed'} for item in items
            ):
                status = 'blocked'
            elif blocked:
                status = 'partial'
            else:
                status = 'done'
            return finish_result(
                status, items=items, blocked=blocked,
                render_groups=render_group_outcomes,
                run_migration_warnings=run_migration_warnings,
            )

        return self._run_sequential(
            preset, output_dir, tasks, render_tasks,
            reporter=reporter, recorder=recorder,
            effective_plan=effective_plan,
            requested_params=requested_params,
            requested_artifacts=requested_artifacts,
            resume_data=resume_data, recipe_id=recipe_id,
            explicit_grouping=explicit_grouping,
            cancel_token=cancel_token,
            run_migration_warnings=run_migration_warnings,
            items=items, blocked=blocked, total=total,
        )

    # -- run() execution paths ---------------------------------------------
    #
    # The three methods below are the two paths ``run`` dispatches to.  They
    # hold the per-task work that used to be inlined in ``run``; each is a
    # verbatim lift, with the state it used to read from ``run``'s scope now
    # passed in explicitly.

    def _run_grouped_compute(self, preset, output_dir, tasks, render_tasks,
                             render_groups, spool, *, reporter,
                             effective_plan, cancel_token, group_for_task,
                             group_recovery, group_results, group_blocked,
                             group_failed, reusable_data_entries,
                             prior_data_entries, deferred_group_terminals,
                             items, blocked, total) -> bool:
        """Compute every task of the grouped path, spooling render series.

        Extracted verbatim from ``run``.  Runs inside ``run``'s
        ``with spool_context as spool`` block, which stays there because
        :meth:`_run_grouped_render` needs the same open spool -- keeping the
        ``with`` in ``run`` makes the two methods peers instead of nesting
        one inside the other.

        Mutates the caller's ``items``/``blocked`` lists and the four group
        dicts in place; returns whether the run was cancelled.
        """

        planned_group_item = partial(
            self._planned_group_item, effective_plan=effective_plan,
        )
        cancelled = False
        prev_physical_key = None
        run_spool_blocked = False

        for index, (source_key, signal_name) in enumerate(tasks, start=1):
            group = group_for_task.get((source_key, signal_name))
            physical_key = self._physical_for_source(source_key)
            if (
                prev_physical_key is not None
                and physical_key != prev_physical_key
            ):
                self._evict_physical(prev_physical_key)
                prev_physical_key = None
            if cancel_token is not None and cancel_token.is_set():
                cancelled = True
                reporter.emit_cancelled_range(index)
                break

            member = next(
                candidate for candidate in group.members
                if candidate.source_key == source_key
                and candidate.channel == signal_name
            )
            decision = group_recovery[group.identity.group_id]
            task_id = member.identity.task_id
            data_write_eligible = bool(
                'data' in effective_plan.effective
                and task_id in decision.data_write_task_ids
            )
            payload_required = bool(
                'image' in effective_plan.effective
                and task_id in decision.payload_task_ids
                and group.identity.group_id not in group_blocked
                and not run_spool_blocked
            )
            data_reservation = None
            data_conflict_status = ''
            data_conflict_message = ''
            if data_write_eligible:
                data_extension = str(
                    effective_plan.effective.get('data', 'csv')
                ).lower().lstrip('.')
                conflict_policy = str(
                    getattr(
                        preset.outputs,
                        'conflict_policy',
                        'auto_number',
                    )
                ).strip().lower()
                reservation_stem = member.identity.stem
                prior_entry = prior_data_entries.get(task_id) or {}
                prior_data = prior_entry.get('artifacts', {}).get('data') or {}
                prior_data_path = prior_data.get('path')
                if prior_data_path and task_evidence_matches(
                    prior_entry.get('source') or {},
                    self._group_member_source_facts(member, preset, verify=True),
                ):
                    reservation_stem = Path(prior_data_path).stem
                    conflict_policy = 'overwrite'
                try:
                    data_reservation = reserve_output_paths(
                        output_dir,
                        reservation_stem,
                        (data_extension,),
                        conflict_policy=conflict_policy,
                    )
                    if data_reservation.status == 'skipped':
                        data_conflict_status = 'skipped'
                        data_conflict_message = (
                            'task data skipped without manifest provenance'
                        )
                except FileExistsError as exc:
                    data_conflict_status = 'failed'
                    data_conflict_message = str(exc)
                if data_conflict_status:
                    data_write_eligible = False

            if not data_write_eligible and not payload_required:
                entry = reusable_data_entries.get(task_id)
                if entry is not None:
                    item = planned_group_item(
                        member,
                        status='resumed',
                        message='manifest-proven data resume',
                        entry=entry,
                    )
                else:
                    item = planned_group_item(
                        member,
                        status=data_conflict_status or 'done',
                        message=data_conflict_message,
                    )
                    if data_reservation is not None:
                        if data_reservation.warning:
                            item.warnings.append(data_reservation.warning)
                        data_reservation.release()
                items.append(item)
                reporter.record(
                    item, source_key, self._known_file_data(source_key), resumed_entry=entry,
                )
                if data_conflict_status == 'failed':
                    blocked.append(
                        f'{item.file_name}:{signal_name}: '
                        f'{data_conflict_message}'
                    )
                reporter.emit(BatchProgressEvent(
                    kind=(
                        'task_failed'
                        if item.status == 'failed'
                        else 'task_skipped'
                        if item.status == 'skipped'
                        else 'task_resumed'
                    ),
                    task_index=index,
                    total=total,
                    file_name=item.file_name,
                    signal=signal_name,
                    method='time',
                    task_id=item.task_id,
                    message=item.message,
                ))
                continue

            fid, fd_or_fail = self._resolve_task_file(source_key)
            if cancel_token is not None and cancel_token.is_set():
                cancelled = True
                reporter.emit_cancelled_range(index)
                break
            physical_key = self._physical_for_source(source_key)
            if physical_key is not None:
                prev_physical_key = physical_key
            fname = (
                fd_or_fail.path
                if isinstance(fd_or_fail, _LoadFailure)
                else str(fd_or_fail.filename)
            )
            started_at = utc_now()
            reporter.emit(BatchProgressEvent(
                kind='task_started',
                task_index=index,
                total=total,
                file_name=fname,
                signal=signal_name,
                method=preset.method,
            ))
            try:
                if isinstance(fd_or_fail, _LoadFailure):
                    raise IOError(fd_or_fail.error)
                explicit_time = (getattr(fd_or_fail, "source_metadata", {}) or {}).get(
                    "time_column"
                )
                if explicit_time and signal_name == explicit_time:
                    raise ValueError(f'missing signal: {signal_name}')
                if not self._source_has_channel(fd_or_fail, signal_name):
                    raise ValueError(f'missing signal: {signal_name}')
                computed = self._compute_group_task(
                    preset,
                    source_key,
                    fd_or_fail,
                    signal_name,
                    output_dir,
                    spool,
                    group,
                    data_write_eligible=data_write_eligible,
                    payload_required=payload_required,
                    data_reservation=data_reservation,
                    effective=effective_plan,
                    cancel_token=cancel_token,
                )
                item = computed.item
                if not data_write_eligible:
                    entry = reusable_data_entries.get(task_id)
                    if data_conflict_status:
                        item.status = data_conflict_status
                        item.message = data_conflict_message
                        item.data_path = None
                        item.artifact_facts = {}
                        if (
                            data_reservation is not None
                            and data_reservation.warning
                        ):
                            item.warnings.append(data_reservation.warning)
                        if data_conflict_status == 'failed':
                            blocked.append(
                                f'{fname}:{signal_name}: '
                                f'{data_conflict_message}'
                            )
                    elif entry is not None:
                        data = (entry.get('artifacts') or {}).get('data') or {}
                        item.status = 'resumed'
                        item.message = 'manifest-proven data resume'
                        item.data_path = data.get('path')
                        item.artifact_facts = dict(
                            entry.get('artifacts') or {}
                        )
                item.started_at = started_at
                item.finished_at = utc_now()
                items.append(item)
                if group is not None:
                    group_results[group.identity.group_id].append(computed)
                if computed.render_error and group is not None:
                    if computed.render_status == 'failed':
                        group_failed[
                            group.identity.group_id
                        ] = computed.render_error
                    elif 'run spool exceeds' in computed.render_error:
                        run_spool_blocked = True
                        for candidate in render_groups:
                            successful = sum(
                                bool(result.series_refs)
                                for result in group_results[
                                    candidate.identity.group_id
                                ]
                            )
                            if successful < len(candidate.members):
                                group_blocked[
                                    candidate.identity.group_id
                                ] = computed.render_error
                    else:
                        group_blocked[
                            group.identity.group_id
                        ] = computed.render_error
                reporter.record(item, source_key, fd_or_fail)
                defer_terminal = bool(
                    computed.series_refs
                    and item.status in {'done', 'resumed'}
                )
                if defer_terminal:
                    deferred_group_terminals[item.task_id] = (
                        index, fname, signal_name,
                    )
                else:
                    reporter.emit(BatchProgressEvent(
                        kind=(
                            'task_failed' if item.status == 'failed'
                            else 'task_skipped' if item.status == 'skipped'
                            else 'task_resumed' if item.status == 'resumed'
                            else 'task_done'
                        ),
                        task_index=index,
                        total=total,
                        file_name=fname,
                        signal=signal_name,
                        method=preset.method,
                        task_id=item.task_id,
                        message=item.message,
                        data_path=item.data_path,
                        error=(item.message if item.status == 'failed' else None),
                    ))
                if not defer_terminal:
                    reporter.emit_progress(item, index, total)
            except _BatchCancelled as exc:
                if data_reservation is not None:
                    data_reservation.release()
                cancelled = True
                identity = next(
                    task.identity for task in render_tasks
                    if task.source_key == source_key
                    and task.channel == signal_name
                )
                item = BatchItemResult(
                    method='time',
                    file_id=source_key,
                    file_name=fname,
                    signal=signal_name,
                    status='cancelled',
                    message=str(exc),
                    task_id=identity.task_id,
                    source_identity=identity.source_identity,
                    group_identity=identity.group_identity,
                    requested_outputs=dict(effective_plan.requested),
                    effective_outputs=dict(effective_plan.effective),
                    degraded_reason=effective_plan.degraded_reason,
                    started_at=started_at,
                    finished_at=utc_now(),
                )
                items.append(item)
                reporter.record(
                    item,
                    source_key,
                    None if isinstance(fd_or_fail, _LoadFailure)
                    else fd_or_fail,
                )
                reporter.emit(BatchProgressEvent(
                    kind='task_cancelled',
                    task_index=index,
                    total=total,
                    file_name=fname,
                    signal=signal_name,
                    method='time',
                    task_id=item.task_id,
                    message=item.message,
                ))
                reporter.emit_cancelled_range(index + 1)
                break
            except Exception as exc:
                if data_reservation is not None:
                    data_reservation.release()
                identity = next(
                    task.identity for task in render_tasks
                    if task.source_key == source_key
                    and task.channel == signal_name
                )
                item = BatchItemResult(
                    method='time',
                    file_id=source_key,
                    file_name=fname,
                    signal=signal_name,
                    status='failed',
                    message=str(exc),
                    task_id=identity.task_id,
                    source_identity=identity.source_identity,
                    group_identity=identity.group_identity,
                    requested_outputs=dict(effective_plan.requested),
                    effective_outputs=dict(effective_plan.effective),
                    degraded_reason=effective_plan.degraded_reason,
                    started_at=started_at,
                    finished_at=utc_now(),
                )
                items.append(item)
                blocked.append(f'{fname}:{signal_name}: {exc}')
                if group is not None:
                    group_results[group.identity.group_id].append(
                        TaskComputeResult(item=item, render_error=str(exc))
                    )
                reporter.record(
                    item,
                    source_key,
                    None if isinstance(fd_or_fail, _LoadFailure)
                    else fd_or_fail,
                )
                reporter.emit(BatchProgressEvent(
                    kind='task_failed',
                    task_index=index,
                    total=total,
                    file_name=fname,
                    signal=signal_name,
                    method='time',
                    error=str(exc),
                    task_id=item.task_id,
                    message=item.message,
                ))

        for physical_key in tuple(self._disk_cache):
            self._evict_physical(physical_key)

        return cancelled

    def _run_grouped_render(self, preset, output_dir, render_groups, spool,
                            *, reporter, recorder, effective_plan,
                            cancel_token, group_results, group_recovery,
                            group_failed, group_blocked, prior_group_entries,
                            deferred_group_terminals, cancelled, blocked,
                            total):
        """Render one image per group, then flush the deferred task terminals.

        Extracted verbatim from ``run``.  Group members whose terminal event
        was withheld pending their group image are emitted here, in task
        order, which is why the deferred-terminal flush travels with the
        render loop rather than staying behind in ``run``.

        Returns ``(cancelled, render_group_outcomes)``.
        """

        manifest_errors = reporter.manifest_errors
        resolved_group_terminals: list[
            tuple[int, str, str, BatchItemResult, str | None]
        ] = []
        render_group_outcomes: list[RenderGroupResult] = []

        for group in render_groups:
            group_id = group.identity.group_id
            results = group_results[group_id]
            decision = group_recovery[group_id]
            if cancelled:
                outcome = RenderGroupResult(
                    group_id=group_id,
                    status='cancelled',
                    message='batch cancelled before group image completed',
                )
            elif decision.reusable_group is not None:
                reusable = decision.reusable_group
                outcome = RenderGroupResult(
                    group_id=group_id,
                    status='done',
                    image_path=(reusable.get('artifact') or {}).get('path'),
                    message='manifest-proven group resume',
                    warnings=list(reusable.get('warnings') or ()),
                    artifact=dict(reusable.get('artifact') or {}),
                    effective_facts=dict(
                        reusable.get('effective_facts') or {}
                    ),
                )
            elif effective_plan.degraded_reason:
                outcome = RenderGroupResult(
                    group_id=group_id,
                    status='degraded',
                    message=effective_plan.degraded_reason,
                )
            elif group_id in group_failed:
                outcome = RenderGroupResult(
                    group_id=group_id,
                    status='failed',
                    message=group_failed[group_id],
                )
            elif group_id in group_blocked:
                outcome = RenderGroupResult(
                    group_id=group_id,
                    status='blocked',
                    message=group_blocked[group_id],
                )
            else:
                if recorder is not None:
                    try:
                        recorder.upsert_render_group(
                            self._render_group_manifest_entry(
                                group,
                                effective_plan,
                                preset,
                                status='running',
                            )
                        )
                    except Exception as exc:
                        logger.warning(
                            "batch run: cannot upsert render-group manifest "
                            "entry for group %s (status=running): %s",
                            group_id, exc, exc_info=True,
                        )
                        manifest_errors.append(
                            f'cannot update batch manifest: {exc}'
                        )
                try:
                    prior_group = prior_group_entries.get(group_id) or {}
                    prior_artifact = prior_group.get('artifact') or {}
                    prior_image_path = prior_artifact.get('path')
                    if prior_image_path:
                        prior_sources = {
                            entry['task_id']: entry['source']
                            for entry in prior_group.get('members', ())
                        }
                        group_can_match = all(task_evidence_matches(
                            prior_sources.get(member.identity.task_id, {}),
                            self._group_member_source_facts(member, preset, verify=True),
                        ) for member in group.members)
                        if not group_can_match:
                            prior_image_path = None
                    outcome = self._render_group(
                        group,
                        results,
                        preset,
                        output_dir,
                        spool,
                        effective=effective_plan,
                        reservation_stem=(
                            Path(prior_image_path).stem
                            if prior_image_path else None
                        ),
                        conflict_policy_override=(
                            'overwrite' if prior_image_path else None
                        ),
                        recorder=recorder,
                        cancel_token=cancel_token,
                    )
                except _BatchCancelled as exc:
                    cancelled = True
                    outcome = RenderGroupResult(
                        group_id=group_id,
                        status='cancelled',
                        message=str(exc),
                    )
                except Exception as exc:
                    outcome = RenderGroupResult(
                        group_id=group_id,
                        status='failed',
                        message=str(exc),
                    )
            render_group_outcomes.append(outcome)
            if outcome.warnings:
                for computed in results:
                    if computed.series_refs:
                        computed.item.warnings = list(dict.fromkeys([
                            *computed.item.warnings,
                            *outcome.warnings,
                        ]))
                        reporter.record(computed.item, computed.item.file_id)
            if outcome.status == 'cancelled':
                cancelled = True
                for computed in results:
                    item = computed.item
                    if item.status not in {'done', 'resumed'}:
                        continue
                    item.status = 'cancelled'
                    item.message = (
                        outcome.message
                        or 'batch cancelled before group image completed'
                    )
                    item.finished_at = utc_now()
                    reporter.record(item, item.file_id)
            for computed in results:
                item = computed.item
                event_context = deferred_group_terminals.pop(
                    item.task_id, None,
                )
                if event_context is None:
                    continue
                task_index, file_name, signal_name = event_context
                resolved_group_terminals.append((
                    task_index,
                    file_name,
                    signal_name,
                    item,
                    outcome.image_path,
                ))
            if outcome.status not in {'done', 'degraded'}:
                blocked.append(
                    f'{group.identity.stem}: {outcome.message or outcome.status}'
                )
            if recorder is not None:
                try:
                    recorder.upsert_render_group(
                        self._render_group_manifest_entry(
                            group,
                            effective_plan,
                            preset,
                            status=outcome.status,
                            message=outcome.message,
                            warnings=outcome.warnings,
                            artifact=outcome.artifact,
                            effective_facts=outcome.effective_facts,
                        )
                    )
                except Exception as exc:
                    logger.warning(
                        "batch run: cannot upsert render-group "
                        "manifest entry for group %s (status=%s): %s",
                        group.identity.group_id, outcome.status, exc,
                        exc_info=True,
                    )
                    manifest_errors.append(
                        f'cannot update batch manifest: {exc}'
                    )

        for (
            task_index,
            file_name,
            signal_name,
            item,
            image_path,
        ) in sorted(resolved_group_terminals, key=lambda value: value[0]):
            reporter.emit(BatchProgressEvent(
                kind=(
                    'task_cancelled'
                    if item.status == 'cancelled'
                    else 'task_resumed'
                    if item.status == 'resumed'
                    else 'task_done'
                ),
                task_index=task_index,
                total=total,
                file_name=file_name,
                signal=signal_name,
                method=preset.method,
                task_id=item.task_id,
                message=item.message,
                data_path=item.data_path,
                image_path=image_path,
            ))
            reporter.emit_progress(item, task_index, total)

        return cancelled, render_group_outcomes

    def _run_frf(
        self,
        preset,
        output_dir,
        *,
        reporter,
        recorder,
        finish_result,
        requested_params,
        output_settings,
        recipe_id,
        resume_data,
        retry_data,
        cancel_token,
        run_migration_warnings,
    ) -> BatchRunResult:
        """Execute the FRF data path with a strict plan/preflight barrier.

        No reservation or artifact write occurs until every metadata-planned
        task has been fully loaded and data-preflighted. Runtime resolved tasks
        stay local to this invocation and are never written back to ``preset``.
        """

        from .io.import_process import ImportProcessError

        try:
            plan = self._frf_execution_plan(preset)
        except (TypeError, ValueError, OSError, ImportProcessError) as exc:
            return finish_result(
                'cancelled' if isinstance(exc, ImportProcessError) and exc.code == 'cancelled' else 'blocked',
                blocked=[] if isinstance(exc, ImportProcessError) and exc.code == 'cancelled' else [str(exc)],
                run_migration_warnings=run_migration_warnings,
            )
        blocking_issues = [
            issue.message for issue in plan.issues if issue.severity == 'error'
        ]
        if blocking_issues:
            return finish_result(
                'blocked', blocked=list(dict.fromkeys(blocking_issues)),
                run_migration_warnings=run_migration_warnings,
            )
        if not plan.ordered_candidates:
            return finish_result(
                'blocked', blocked=['no matching FRF tasks'],
                run_migration_warnings=run_migration_warnings,
            )

        image_only_error = ''
        try:
            effective_plan = self._frf_effective_outputs(preset.outputs)
            run_migration_warnings = tuple(dict.fromkeys((
                *effective_plan.migration_warnings,
                *(
                    issue.message for issue in plan.issues
                    if issue.severity == 'warning'
                ),
            )))
        except _ImageBackendUnavailable as exc:
            image_only_error = str(exc)
            effective_plan = EffectiveOutputPlan(
                requested=self._requested_artifacts(preset.outputs),
                effective={},
                render_backend_types=None,
                degraded_reason='',
                migration_warnings=tuple(
                    getattr(preset.outputs, 'migration_warnings', ()) or ()
                ),
            )
            run_migration_warnings = tuple(dict.fromkeys((
                *effective_plan.migration_warnings,
                *(
                    issue.message for issue in plan.issues
                    if issue.severity == 'warning'
                ),
            )))

        # Stage 2: authoritative full load + data preflight.  ``slots`` is the
        # final task universe; it remains write-free until this loop completes.
        slots = []
        for planned_task in plan.ordered_candidates:
            if isinstance(planned_task, SkippedFrfTask):
                identity = self._build_frf_task_identity(
                    planned_task,
                    self._known_file_data(planned_task.source_id),
                    params=requested_params,
                    output_settings=output_settings,
                )
                missing = ', '.join(planned_task.missing_channels)
                slots.append({
                    'task': planned_task,
                    'source_key': planned_task.source_id,
                    'fid': planned_task.source_id,
                    'fd': self._known_file_data(planned_task.source_id),
                    'identity': identity,
                    'prepared': None,
                    'error': None,
                    'skip_message': (
                        f"来源 {planned_task.source_id!r} 的 FRF pair "
                        f"input={planned_task.input_channel!r}, "
                        f"output={planned_task.output_channel!r} 缺少通道 "
                        f"{missing}；建议检查通道映射或调整 FRF pair 规则"
                    ),
                    'reservation': None,
                    'resumed': None,
                })
                continue
            source_key = planned_task.source_id
            if cancel_token is not None and cancel_token.is_set():
                identity = self._build_frf_task_identity(
                    planned_task,
                    self._known_file_data(source_key),
                    params=requested_params,
                    output_settings=output_settings,
                )
                slots.append({
                    'task': planned_task,
                    'source_key': source_key,
                    'fid': source_key,
                    'fd': self._known_file_data(source_key),
                    'identity': identity,
                    'prepared': None,
                    'error': None,
                    'skip_message': '',
                    'reservation': None,
                    'resumed': None,
                })
                continue
            fid, fd_or_fail = self._resolve_task_file(source_key)
            fd = None if isinstance(fd_or_fail, _LoadFailure) else fd_or_fail
            task = planned_task
            if fd is not None:
                metadata = getattr(fd, 'source_metadata', {}) or {}
                actual_group = str(
                    metadata.get('group_id')
                    or metadata.get('group_identity')
                    or getattr(fd, 'label_suffix', '')
                    or 'default'
                )
                if actual_group != task.group_identity:
                    task = replace(task, group_identity=actual_group)
            identity = self._build_frf_task_identity(
                task,
                fd,
                params=requested_params,
                output_settings=output_settings,
            )
            error = None
            prepared = None
            if isinstance(fd_or_fail, _LoadFailure):
                error = IOError(fd_or_fail.error)
            else:
                try:
                    prepared = batch_compute.prepare_frf_task(
                        fd,
                        task.input_channel,
                        task.output_channel,
                        requested_params,
                    )
                except BatchFrfDataError as exc:
                    error = exc
            slots.append({
                'task': task,
                'source_key': source_key,
                'fid': fid,
                'fd': fd,
                'identity': identity,
                'prepared': prepared,
                'error': error,
                'skip_message': '',
                'reservation': None,
                'resumed': None,
            })

        if retry_data is not None:
            retry_task_ids = {
                str(entry.get('task_id'))
                for entry in retry_data.get('entries', ())
                if entry.get('status') in {'failed', 'cancelled'}
            }
            slots = [
                slot for slot in slots
                if slot['identity'].task_id in retry_task_ids
            ]
            if not slots:
                return finish_result(
                    'blocked', blocked=['no matching FRF retry tasks'],
                    run_migration_warnings=run_migration_warnings,
                )

        if image_only_error:
            for slot in slots:
                if slot['error'] is None:
                    slot['error'] = _ImageBackendUnavailable(image_only_error)

        render_tasks = tuple(
            RenderTask(
                slot['source_key'],
                (
                    f"{slot['task'].output_channel} / "
                    f"{slot['task'].input_channel}"
                ),
                slot['identity'],
            )
            for slot in slots
            if not slot.get('skip_message')
        )
        render_groups = (
            group_render_tasks(
                render_tasks,
                requested_params,
                outputs=output_settings,
            )
            if 'image' in effective_plan.effective and render_tasks
            else ()
        )
        group_by = str(
            requested_params.get('render_group_by', 'none') or 'none'
        ).strip().lower()
        group_for_task = {
            member.identity.task_id: group
            for group in render_groups
            for member in group.members
        }
        group_slots = [
            {
                'group': group,
                'reservation': None,
                'error': None,
                'resumed': None,
            }
            for group in render_groups
            if group.group_by != 'none'
        ]

        item_required_artifacts = (
            dict(effective_plan.effective)
            if group_by == 'none'
            else ({
                'data': effective_plan.effective['data']
            } if 'data' in effective_plan.effective else {})
        )
        for slot in slots:
            if (
                slot['error'] is not None
                or slot.get('skip_message')
                or resume_data is None
            ):
                continue
            fd = slot['fd']
            source_path = (
                getattr(fd, 'filepath', None) if fd is not None else None
            )
            source_stat = self._task_source_facts(
                slot['source_key'], fd, path=source_path, preset=preset,
                channels=_task_channels(
                    '', slot['task'].input_channel, slot['task'].output_channel,
                ),
                source_identity=slot['identity'].source_identity, verify=True,
            )
            slot['resumed'] = _resume_if_auto_nfft_current(
                find_resumable_entry(
                    resume_data,
                    recipe_fingerprint=recipe_id,
                    task_id=slot['identity'].task_id,
                    source_id=slot['source_key'],
                    source_identity=slot['identity'].source_identity,
                    source_stat=source_stat,
                    required_artifacts=item_required_artifacts,
                    cancel_token=cancel_token,
                    requested_params=requested_params,
                    method=preset.method,
                ),
                requested_params=requested_params,
                method=preset.method,
            )

        if resume_data is not None and 'image' in effective_plan.effective:
            image_extension = str(effective_plan.effective['image'])
            slot_by_task_id = {
                slot['identity'].task_id: slot for slot in slots
            }
            for group_slot in group_slots:
                group = group_slot['group']
                members = []
                for member in group.members:
                    slot = slot_by_task_id[member.identity.task_id]
                    fd = slot['fd']
                    source_path = (
                        getattr(fd, 'filepath', None)
                        if fd is not None else None
                    )
                    members.append(GroupMemberResumeFact(
                        task_id=member.identity.task_id,
                        source=self._task_source_facts(
                            slot['source_key'], fd, path=source_path, preset=preset,
                            channels=_task_channels(
                                member.channel, member.input_channel, member.output_channel,
                            ),
                            source_identity=member.identity.source_identity, verify=True,
                        ),
                    ))
                group_slot['resumed'] = find_resumable_group(
                    resume_data,
                    recipe_fingerprint=recipe_id,
                    group_id=group.identity.group_id,
                    members=tuple(members),
                    image_format=image_extension,
                    cancel_token=cancel_token,
                    requested_params=requested_params,
                    method=preset.method,
                )

        # Stage 3: reserve the complete non-resumed, preflighted task universe
        # before the first compute/write/publish operation begins.
        data_extension = str(
            effective_plan.effective.get('data', '')
        ).lower().lstrip('.')
        image_extension = str(
            effective_plan.effective.get('image', '')
        ).lower().lstrip('.')
        conflict_policy = str(
            getattr(preset.outputs, 'conflict_policy', 'auto_number')
        ).strip().lower()
        def reserve_all_slots():
            if cancel_token is not None and cancel_token.is_set():
                return
            for slot in slots:
                if (
                    slot['error'] is not None
                    or slot.get('skip_message')
                    or slot['resumed'] is not None
                ):
                    continue
                extensions = (
                    tuple(effective_plan.effective.values())
                    if group_by == 'none'
                    else ((data_extension,) if data_extension else ())
                )
                if not extensions:
                    continue
                try:
                    slot['reservation'] = reserve_output_paths(
                        output_dir,
                        slot['identity'].stem,
                        extensions,
                        conflict_policy=conflict_policy,
                    )
                except (FileExistsError, OSError) as exc:
                    slot['error'] = exc
            if group_by == 'none' or not image_extension:
                return
            for group_slot in group_slots:
                if group_slot['resumed'] is not None:
                    continue
                group = group_slot['group']
                if not any(
                    slot['error'] is None
                    and not slot.get('skip_message')
                    and slot['prepared'] is not None
                    for slot in slots
                    if slot['identity'].task_id in {
                        member.identity.task_id for member in group.members
                    }
                ):
                    continue
                try:
                    group_slot['reservation'] = reserve_output_paths(
                        output_dir,
                        group.identity.stem,
                        (image_extension,),
                        conflict_policy=conflict_policy,
                    )
                except (FileExistsError, OSError) as exc:
                    group_slot['error'] = exc

        items: list[BatchItemResult] = []
        blocked: list[str] = []
        total = len(slots)
        cancelled = False

        def issue_messages_for(slot):
            task = slot['task']
            return [
                issue.message for issue in plan.issues
                if (
                    issue.source_id in (None, task.source_id)
                    and (
                        not issue.input_channel
                        or issue.input_channel == task.input_channel
                    )
                    and (
                        not issue.output_channel
                        or issue.output_channel == task.output_channel
                    )
                )
            ]

        def item_for(slot, *, status, message='', **updates):
            task = slot['task']
            fd = slot['fd']
            identity = slot['identity']
            values = dict(
                method='frf',
                file_id=slot['fid'],
                file_name=str(
                    getattr(fd, 'filename', slot['source_key'])
                ),
                signal=f'{task.output_channel} / {task.input_channel}',
                input_signal=task.input_channel,
                output_signal=task.output_channel,
                status=status,
                message=str(message),
                task_id=identity.task_id,
                source_identity=identity.source_identity,
                group_identity=identity.group_identity,
                requested_outputs=dict(effective_plan.requested),
                effective_outputs=dict(effective_plan.effective),
                degraded_reason=effective_plan.degraded_reason,
                warnings=list(dict.fromkeys([
                    *effective_plan.migration_warnings,
                    *issue_messages_for(slot),
                ])),
            )
            values.update(updates)
            return BatchItemResult(**values)

        def emit_started(slot, index, started_at):
            task = slot['task']
            reporter.emit(BatchProgressEvent(
                kind='task_started',
                task_index=index,
                total=total,
                file_name=str(
                    getattr(slot['fd'], 'filename', slot['source_key'])
                ),
                signal=f'{task.output_channel} / {task.input_channel}',
                method='frf',
                task_id=slot['identity'].task_id,
                message=started_at,
            ))

        def append_and_record(slot, item):
            items.append(item)
            reporter.record(item, slot['source_key'], slot['fd'])

        def emit_terminal(item, index, kind, *, image_path=None):
            reporter.emit(BatchProgressEvent(
                kind=kind,
                task_index=index,
                total=total,
                file_name=item.file_name,
                signal=item.signal,
                method='frf',
                error=item.message if kind == 'task_failed' else None,
                task_id=item.task_id,
                message=item.message,
                data_path=item.data_path,
                image_path=image_path or item.image_path,
            ))
            reporter.emit_progress(item, index, total)

        def record_terminal(slot, item, index, kind):
            append_and_record(slot, item)
            emit_terminal(item, index, kind)

        group_slot_by_id = {
            entry['group'].identity.group_id: entry for entry in group_slots
        }
        slot_by_task_id = {
            slot['identity'].task_id: slot for slot in slots
        }
        deferred_terminals = []
        render_group_outcomes: list[RenderGroupResult] = []

        try:
            reserve_all_slots()
            for index, slot in enumerate(slots, start=1):
                started_at = utc_now()
                emit_started(slot, index, started_at)
                if cancel_token is not None and cancel_token.is_set():
                    cancelled = True
                    item = item_for(
                        slot,
                        status='cancelled',
                        message='batch cancelled',
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    record_terminal(slot, item, index, 'task_cancelled')
                    continue

                if slot.get('skip_message'):
                    item = item_for(
                        slot,
                        status='skipped',
                        message=slot['skip_message'],
                        effective_outputs={},
                        degraded_reason='',
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    record_terminal(slot, item, index, 'task_skipped')
                    continue

                if slot['error'] is not None:
                    message = str(slot['error'])
                    item = item_for(
                        slot,
                        status='failed',
                        message=message,
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    blocked.append(f'{item.file_name}:{item.signal}: {message}')
                    record_terminal(slot, item, index, 'task_failed')
                    continue

                resumed = slot['resumed']
                group = group_for_task.get(slot['identity'].task_id)
                grouped_image = bool(
                    group is not None
                    and group.group_by != 'none'
                    and image_extension
                )
                group_slot = (
                    group_slot_by_id.get(group.identity.group_id)
                    if grouped_image else None
                )
                needs_group_payload = bool(
                    grouped_image
                    and group_slot is not None
                    and group_slot['resumed'] is None
                )
                if resumed is not None and not needs_group_payload:
                    artifacts = dict(resumed.get('artifacts') or {})
                    item = item_for(
                        slot,
                        status='resumed',
                        message='manifest-proven resume',
                        data_path=(artifacts.get('data') or {}).get('path'),
                        image_path=(artifacts.get('image') or {}).get('path'),
                        effective_params=dict(
                            resumed.get('effective_facts') or {}
                        ),
                        artifact_facts=artifacts,
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    if grouped_image:
                        append_and_record(slot, item)
                        deferred_terminals.append((index, slot, item, group))
                    else:
                        record_terminal(slot, item, index, 'task_resumed')
                    continue

                reservation = slot['reservation']
                reservation_skipped = bool(
                    reservation is not None and reservation.status == 'skipped'
                )
                if reservation_skipped and not needs_group_payload:
                    existing_data = (
                        reservation.paths.get(data_extension)
                        if data_extension else None
                    )
                    existing_image = (
                        reservation.paths.get(image_extension)
                        if image_extension else None
                    )
                    item = item_for(
                        slot,
                        status='skipped',
                        message='task output skipped without manifest provenance',
                        data_path=(
                            str(existing_data)
                            if existing_data is not None and existing_data.exists()
                            else None
                        ),
                        image_path=(
                            str(existing_image)
                            if existing_image is not None and existing_image.exists()
                            else None
                        ),
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    if reservation.warning:
                        item.warnings.append(reservation.warning)
                    blocked.append(f'{item.file_name}:{item.signal}: {item.message}')
                    record_terminal(slot, item, index, 'task_skipped')
                    continue

                try:
                    computed = batch_compute.compute_prepared_frf(
                        slot['prepared'], cancel_token=cancel_token,
                    )
                    slot['computed'] = computed
                    published = {}
                    render_warnings = []
                    if reservation is not None and not reservation_skipped:
                        writers = {}
                        if data_extension and resumed is None:
                            writers[data_extension] = (
                                lambda path, frame=computed.dataframe:
                                self._write_dataframe(frame, path)
                            )
                        if image_extension and group_by == 'none':
                            singleton_group = group_for_task[
                                slot['identity'].task_id
                            ]
                            singleton_series = self._frf_render_series(
                                slot, computed, singleton_group,
                            )
                            writers[image_extension] = (
                                lambda path, singleton_group=singleton_group,
                                singleton_series=singleton_series:
                                self._write_frf_group_image(
                                    singleton_group,
                                    (singleton_series,),
                                    path,
                                    preset=preset,
                                    params=requested_params,
                                    effective=effective_plan,
                                    warnings_out=render_warnings,
                                )
                            )
                        if writers:
                            reservation.before_publish = lambda: self._check_cancel(
                                cancel_token, 'FRF artifact publish',
                            )
                            published = atomic_write_set(
                                reservation, writers,
                            )
                    effective_facts = self._frf_effective_facts(
                        slot['prepared'], computed,
                    )
                    prior_artifacts = dict(
                        (resumed or {}).get('artifacts') or {}
                    )
                    data_path = (
                        str(published[data_extension])
                        if data_extension in published
                        else (prior_artifacts.get('data') or {}).get('path')
                    )
                    image_path = (
                        str(published[image_extension])
                        if image_extension in published
                        else (prior_artifacts.get('image') or {}).get('path')
                    )
                    item_status = (
                        'skipped' if reservation_skipped
                        else 'resumed' if resumed is not None
                        else 'done'
                    )
                    item = item_for(
                        slot,
                        status=item_status,
                        message=(
                            'task data skipped without manifest provenance'
                            if reservation_skipped
                            else 'manifest-proven resume'
                            if resumed is not None else ''
                        ),
                        data_path=data_path,
                        image_path=image_path,
                        effective_params=effective_facts,
                        artifact_facts=prior_artifacts,
                        warnings=list(dict.fromkeys([
                            *effective_plan.migration_warnings,
                            *issue_messages_for(slot),
                            *getattr(slot["prepared"], "warnings", ()),
                            *computed.result.warnings,
                            *render_warnings,
                        ])),
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    if reservation_skipped:
                        blocked.append(
                            f'{item.file_name}:{item.signal}: {item.message}'
                        )
                        record_terminal(slot, item, index, 'task_skipped')
                    elif grouped_image:
                        append_and_record(slot, item)
                        deferred_terminals.append((index, slot, item, group))
                    else:
                        record_terminal(
                            slot,
                            item,
                            index,
                            (
                                'task_resumed'
                                if item.status == 'resumed'
                                else 'task_done'
                            ),
                        )
                except _BatchCancelled as exc:
                    cancelled = True
                    item = item_for(
                        slot,
                        status='cancelled',
                        message=str(exc),
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    record_terminal(slot, item, index, 'task_cancelled')
                except (BatchFrfDataError, OSError, OutputPublishRace) as exc:
                    message = str(exc)
                    item = item_for(
                        slot,
                        status='failed',
                        message=message,
                        started_at=started_at,
                        finished_at=utc_now(),
                    )
                    blocked.append(f'{item.file_name}:{item.signal}: {message}')
                    record_terminal(slot, item, index, 'task_failed')

            if group_slots:
                for group_slot in group_slots:
                    group = group_slot['group']
                    group_id = group.identity.group_id
                    outcome = None
                    if group_slot['error'] is not None:
                        outcome = RenderGroupResult(
                            group_id=group_id,
                            status='failed',
                            message=str(group_slot['error']),
                        )
                    elif cancel_token is not None and cancel_token.is_set():
                        cancelled = True
                        outcome = RenderGroupResult(
                            group_id=group_id,
                            status='cancelled',
                            message='batch cancelled before FRF group render',
                        )
                    elif group_slot['resumed'] is not None:
                        previous = group_slot['resumed']
                        artifact = dict(previous.get('artifact') or {})
                        outcome = RenderGroupResult(
                            group_id=group_id,
                            status='done',
                            image_path=artifact.get('path'),
                            message='manifest-proven group resume',
                            artifact=artifact,
                            effective_facts=dict(
                                previous.get('effective_facts') or {}
                            ),
                        )
                    else:
                        member_slots = [
                            slot_by_task_id[member.identity.task_id]
                            for member in group.members
                        ]
                        if not all(slot.get('computed') is not None for slot in member_slots):
                            outcome = RenderGroupResult(
                                group_id=group_id,
                                status='failed',
                                message='FRF group requires every planned member payload',
                            )
                        elif group_slot['reservation'] is None:
                            outcome = RenderGroupResult(
                                group_id=group_id,
                                status='failed',
                                message='FRF group image was not reserved',
                            )
                        elif group_slot['reservation'].status == 'skipped':
                            outcome = RenderGroupResult(
                                group_id=group_id,
                                status='skipped',
                                message='group image skipped without manifest provenance',
                                warnings=[group_slot['reservation'].warning],
                            )
                        else:
                            reservation = group_slot['reservation']
                            series = tuple(
                                self._frf_render_series(
                                    slot, slot['computed'], group,
                                )
                                for slot in member_slots
                            )
                            attempt_warnings = []
                            try:
                                reservation.before_publish = lambda: self._check_cancel(
                                    cancel_token, 'FRF group image publish',
                                )
                                published = atomic_write_set(
                                    reservation,
                                    {
                                        image_extension: lambda path: self._write_frf_group_image(
                                            group,
                                            series,
                                            path,
                                            preset=preset,
                                            params=requested_params,
                                            effective=effective_plan,
                                            warnings_out=attempt_warnings,
                                        ),
                                    },
                                )
                                image_path = published[image_extension]
                                artifact = artifact_facts(
                                    image_path,
                                    kind='image',
                                    artifact_format=image_extension,
                                    width=preset.outputs.resolved_image_dimensions()[0],
                                    height=preset.outputs.resolved_image_dimensions()[1],
                                    dpi=int(preset.outputs.image_dpi),
                                    cancel_token=cancel_token,
                                )
                                outcome = RenderGroupResult(
                                    group_id=group_id,
                                    status=(
                                        'cancelled'
                                        if artifact.get('checksum_status') != 'complete'
                                        else 'done'
                                    ),
                                    image_path=str(image_path),
                                    message=(
                                        'cancelled during group artifact checksum'
                                        if artifact.get('checksum_status') != 'complete'
                                        else ''
                                    ),
                                    warnings=list(dict.fromkeys(attempt_warnings)),
                                    artifact=artifact,
                                    effective_facts=dict(
                                        series[0].effective_facts
                                    ),
                                )
                            except _BatchCancelled as exc:
                                cancelled = True
                                outcome = RenderGroupResult(
                                    group_id=group_id,
                                    status='cancelled',
                                    message=str(exc),
                                )
                            except (OSError, OutputPublishRace) as exc:
                                outcome = RenderGroupResult(
                                    group_id=group_id,
                                    status='failed',
                                    message=str(exc),
                                )

                    render_group_outcomes.append(outcome)
                    if outcome.status == 'cancelled':
                        cancelled = True
                    elif outcome.status != 'done':
                        blocked.append(
                            f'{group.identity.stem}: '
                            f'{outcome.message or outcome.status}'
                        )
                    if recorder is not None:
                        try:
                            recorder.upsert_render_group(
                                self._render_group_manifest_entry(
                                    group,
                                    effective_plan,
                                    preset,
                                    status=outcome.status,
                                    message=outcome.message,
                                    warnings=outcome.warnings,
                                    artifact=outcome.artifact,
                                    effective_facts=outcome.effective_facts,
                                )
                            )
                        except Exception as exc:
                            logger.warning(
                                'batch run: cannot record FRF render group %s: %s',
                                group_id,
                                exc,
                                exc_info=True,
                            )
                            reporter.manifest_errors.append(
                                f'cannot update batch manifest: {exc}'
                            )

                outcome_by_group = {
                    outcome.group_id: outcome
                    for outcome in render_group_outcomes
                }
                for index, slot, item, group in sorted(
                    deferred_terminals, key=lambda entry: entry[0],
                ):
                    outcome = outcome_by_group[group.identity.group_id]
                    if outcome.status == 'cancelled':
                        item.status = 'cancelled'
                        item.message = (
                            outcome.message
                            or 'batch cancelled before FRF group image completed'
                        )
                        item.finished_at = utc_now()
                        reporter.record(item, slot['source_key'], slot['fd'])
                    emit_terminal(
                        item,
                        index,
                        (
                            'task_cancelled'
                            if item.status == 'cancelled'
                            else 'task_resumed'
                            if item.status == 'resumed'
                            else 'task_done'
                        ),
                        image_path=outcome.image_path,
                    )
        finally:
            for slot in slots:
                reservation = slot.get('reservation')
                if reservation is not None:
                    reservation.release()
            for group_slot in group_slots:
                reservation = group_slot.get('reservation')
                if reservation is not None:
                    reservation.release()
            for physical_key in tuple(self._disk_cache):
                self._evict_physical(physical_key)

        if cancelled:
            status = 'cancelled'
        elif blocked and not any(
            item.status in {'done', 'resumed', 'skipped'} for item in items
        ):
            status = 'blocked'
        elif blocked:
            status = 'partial'
        else:
            status = 'done'
        return finish_result(
            status,
            items=items,
            blocked=blocked,
            render_groups=render_group_outcomes,
            run_migration_warnings=run_migration_warnings,
        )

    def _run_sequential(self, preset, output_dir, tasks, render_tasks, *,
                        reporter, recorder, effective_plan,
                        requested_params, requested_artifacts,
                        resume_data, recipe_id, explicit_grouping,
                        cancel_token, run_migration_warnings,
                        items, blocked, total) -> BatchRunResult:
        """Run the non-grouped path: one compute + one output set per task.

        Extracted verbatim from ``run``.  ``items`` and ``blocked`` are the
        very lists ``run`` handed the reporter, so tail cancellation keeps
        appending to the same objects.

        Deliberately *not* merged with the grouped path: the two differ in
        real product semantics (series spool, group rendering, group-level
        resume), and this cut only moves the non-grouped loop out of ``run``.
        """

        cancelled = False
        prev_physical_key = None

        for index, (source_key, signal_name) in enumerate(tasks, start=1):
            # Logical groups from one container share a physical cache entry.
            # Eviction therefore happens only when the physical path changes,
            # never merely because the next task has a different source_id.
            physical_key = self._physical_for_source(source_key)
            if (
                prev_physical_key is not None
                and physical_key != prev_physical_key
            ):
                self._evict_physical(prev_physical_key)
                prev_physical_key = None

            if cancel_token is not None and cancel_token.is_set():
                cancelled = True
                reporter.emit_cancelled_range(index)
                break
            render_task = next(
                task for task in render_tasks
                if task.source_key == source_key
                and task.channel == signal_name
            )

            if resume_data is not None:
                resumed = self._resume_item(
                    preset,
                    source_key,
                    signal_name,
                    resume_data,
                    recipe_id,
                    requested_params,
                    cancel_token=cancel_token,
                )
                if cancel_token is not None and cancel_token.is_set():
                    cancelled = True
                    reporter.emit_cancelled_range(
                        index, message='cancelled during resume checksum',
                    )
                    break
                if resumed is not None:
                    resumed_item, resumed_entry = resumed
                    resumed_item.started_at = utc_now()
                    resumed_item.finished_at = resumed_item.started_at
                    items.append(resumed_item)
                    fd = self._known_file_data(source_key)
                    reporter.record(resumed_item, source_key, fd, resumed_entry=resumed_entry)
                    reporter.emit(BatchProgressEvent(
                        kind='task_resumed',
                        task_index=index,
                        total=total,
                        file_name=resumed_item.file_name,
                        signal=signal_name,
                        method=preset.method,
                        task_id=resumed_item.task_id,
                        message=resumed_item.message,
                        data_path=resumed_item.data_path,
                        image_path=resumed_item.image_path,
                    ))
                    continue

            if (
                explicit_grouping
                and set(effective_plan.effective) == {'data'}
                and str(
                    getattr(preset.outputs, 'conflict_policy', 'auto_number')
                ).strip().lower() in {'error', 'skip'}
            ):
                data_extension = str(
                    effective_plan.effective['data']
                ).lower().lstrip('.')
                policy = str(preset.outputs.conflict_policy).strip().lower()
                reservation = None
                conflict_status = ''
                conflict_message = ''
                try:
                    reservation = reserve_output_paths(
                        output_dir,
                        render_task.identity.stem,
                        (data_extension,),
                        conflict_policy=policy,
                    )
                    if reservation.status == 'skipped':
                        conflict_status = 'skipped'
                        conflict_message = (
                            'task data skipped without manifest provenance'
                        )
                except FileExistsError as exc:
                    conflict_status = 'failed'
                    conflict_message = str(exc)
                finally:
                    if reservation is not None:
                        reservation.release()
                if conflict_status:
                    item = BatchItemResult(
                        method='time',
                        file_id=source_key,
                        file_name=self._task_file_name(source_key),
                        signal=signal_name,
                        status=conflict_status,
                        message=conflict_message,
                        task_id=render_task.identity.task_id,
                        source_identity=render_task.identity.source_identity,
                        group_identity=render_task.identity.group_identity,
                        requested_outputs=dict(effective_plan.requested),
                        effective_outputs=dict(effective_plan.effective),
                        finished_at=utc_now(),
                    )
                    items.append(item)
                    reporter.record(
                        item, source_key, self._known_file_data(source_key),
                    )
                    if conflict_status == 'failed':
                        blocked.append(
                            f'{item.file_name}:{signal_name}: {conflict_message}'
                        )
                    continue

            # Resolve the file (lazy load if disk path, live lookup if registered fid)
            fid, fd_or_fail = self._resolve_task_file(source_key)
            if cancel_token is not None and cancel_token.is_set():
                cancelled = True
                reporter.emit_cancelled_range(index)
                break

            physical_key = self._physical_for_source(source_key)
            if physical_key is not None:
                prev_physical_key = physical_key

            # Determine file_name for events (works for _LoadFailure too)
            if isinstance(fd_or_fail, _LoadFailure):
                fname = fd_or_fail.path
            else:
                fname = getattr(fd_or_fail, 'filename', str(fid))

            if cancel_token is not None and cancel_token.is_set():
                cancelled = True
                reporter.emit_cancelled_range(index)
                break

            started_at = utc_now()
            reporter.emit(BatchProgressEvent(
                kind='task_started',
                task_index=index, total=total,
                file_name=fname, signal=signal_name, method=preset.method,
            ))
            try:
                if isinstance(fd_or_fail, _LoadFailure):
                    raise IOError(fd_or_fail.error)
                explicit_time = (getattr(fd_or_fail, "source_metadata", {}) or {}).get(
                    "time_column"
                )
                if explicit_time and signal_name == explicit_time:
                    raise ValueError(f"missing signal: {signal_name}")
                if not self._source_has_channel(fd_or_fail, signal_name):
                    raise ValueError(f"missing signal: {signal_name}")
                item = self._run_one(preset, fid, fd_or_fail,
                                     signal_name, output_dir,
                                     cancel_token=cancel_token,
                                     effective=effective_plan,
                                     identity=render_task.identity)
                item.started_at = started_at
                item.finished_at = utc_now()
                items.append(item)
                reporter.record(item, source_key, fd_or_fail)
                if item.status == 'skipped':
                    blocked.append(
                        f"{fname}:{signal_name}: {item.message}; "
                        + "; ".join(item.warnings)
                    )
                kind = (
                    'task_skipped' if item.status == 'skipped'
                    else 'task_cancelled' if item.status == 'cancelled'
                    else 'task_done'
                )
                reporter.emit(BatchProgressEvent(
                    kind=kind,
                    task_index=index, total=total,
                    file_name=fname, signal=signal_name,
                    method=preset.method,
                    task_id=item.task_id,
                    message=item.message,
                    data_path=item.data_path,
                    image_path=item.image_path,
                ))
                # progress_callback fires ONLY on task_done (legacy contract
                # was "called once per completed task"). Failed tasks do NOT
                # bump it — see spec §4.4 / §8; the rule lives in the reporter.
                reporter.emit_progress(item, index, total)
                if item.status == 'cancelled':
                    cancelled = True
                    reporter.emit_cancelled_range(index + 1)
                    break
            except _BatchCancelled as exc:
                cancelled = True
                identity = render_task.identity
                items.append(BatchItemResult(
                    method=preset.method,
                    file_id=fid,
                    file_name=fname,
                    signal=signal_name,
                    status='cancelled',
                    message=str(exc),
                    task_id=(identity.task_id if identity else ''),
                    source_identity=(identity.source_identity if identity else ''),
                    group_identity=(identity.group_identity if identity else ''),
                    requested_outputs=dict(requested_artifacts),
                    effective_outputs=dict(requested_artifacts),
                    started_at=started_at,
                    finished_at=utc_now(),
                ))
                reporter.record(items[-1], source_key, (
                    None if isinstance(fd_or_fail, _LoadFailure) else fd_or_fail
                ))
                reporter.emit(BatchProgressEvent(
                    kind='task_cancelled',
                    task_index=index,
                    total=total,
                    file_name=fname,
                    signal=signal_name,
                    method=preset.method,
                    task_id=items[-1].task_id,
                    message=str(exc),
                ))
                reporter.emit_cancelled_range(index + 1)
                break
            except Exception as exc:
                identity = render_task.identity
                items.append(BatchItemResult(
                    method=preset.method, file_id=fid,
                    file_name=fname, signal=signal_name,
                    status='failed', message=str(exc),
                    task_id=(identity.task_id if identity else ''),
                    source_identity=(identity.source_identity if identity else ''),
                    group_identity=(identity.group_identity if identity else ''),
                    requested_outputs=dict(requested_artifacts),
                    effective_outputs=(
                        {} if isinstance(exc, _ImageBackendUnavailable)
                        else dict(requested_artifacts)
                    ),
                    started_at=started_at,
                    finished_at=utc_now(),
                ))
                blocked.append(f"{fname}:{signal_name}: {exc}")
                reporter.record(items[-1], source_key, (
                    None if isinstance(fd_or_fail, _LoadFailure) else fd_or_fail
                ))
                reporter.emit(BatchProgressEvent(
                    kind='task_failed',
                    task_index=index, total=total,
                    file_name=fname, signal=signal_name,
                    method=preset.method, error=str(exc),
                    task_id=items[-1].task_id,
                    message=str(exc),
                ))

        # Evict every physical source, including an auxiliary cross-source RPM
        # container that may have been loaded during the final task.
        for physical_key in tuple(self._disk_cache):
            self._evict_physical(physical_key)

        if cancelled:
            status = 'cancelled'
        elif blocked and not any(
            item.status in {'done', 'skipped', 'resumed'} for item in items
        ):
            status = 'blocked'
        elif blocked:
            status = 'partial'
        else:
            status = 'done'
        return self._finish_result(
            status, items=items, blocked=blocked,
            reporter=reporter, recorder=recorder,
            run_migration_warnings=run_migration_warnings,
        )

    # -- run() helpers -----------------------------------------------------
    #
    # The five methods below were closures inside ``run``, shared by both
    # execution paths.  Everything they used to capture is now an explicit
    # parameter, so the state a single ``run`` call threads through them is
    # visible at each call site instead of being implied by the enclosing
    # scope.  ``run`` binds the invariant half of that state once with
    # ``functools.partial``; the rest is passed per call.

    def _finish_result(self, status, *, reporter, recorder,
                       run_migration_warnings, items=None, blocked=None,
                       render_groups=None):
        """Assemble the terminal ``BatchRunResult`` and close the manifest.

        ``manifest_errors`` is deliberately not a parameter: the reporter owns
        that list and every appender in ``run`` mutates that same object, so
        reading it back off the reporter is what the closure did.
        """

        manifest_errors = reporter.manifest_errors
        result_items = list(items or ())
        result_blocked = list(blocked or ())
        result_render_groups = list(render_groups or ())
        result_blocked.extend(manifest_errors)
        result_status = status
        degraded_reasons = list(dict.fromkeys(
            item.degraded_reason
            for item in result_items
            if item.degraded_reason
        ))
        degraded_count = sum(
            bool(item.degraded_reason) for item in result_items
        )
        if degraded_count and result_status == 'done':
            result_status = 'partial'
        if manifest_errors and result_status == 'done':
            result_status = 'partial'
        summary = derive_summary(
            {'status': item.status} for item in result_items
        )
        manifest_path = None
        run_id = recorder.run_id if recorder is not None else None
        if recorder is not None:
            try:
                manifest_path = str(recorder.finish(
                    run_status=result_status,
                    blocked_reasons=result_blocked,
                ))
                summary = derive_summary(recorder.entries)
            except Exception as exc:
                logger.warning(
                    "batch run: cannot finalize batch manifest "
                    "(run_status=%s): %s",
                    result_status, exc, exc_info=True,
                )
                result_blocked.append(f"cannot finalize batch manifest: {exc}")
                if result_status == 'done':
                    result_status = 'partial'
        reporter.emit(BatchProgressEvent(
            kind='run_finished', final_status=result_status,
        ))
        return BatchRunResult(
            status=result_status,
            items=result_items,
            blocked=result_blocked,
            manifest_path=manifest_path,
            summary=summary,
            run_id=run_id,
            degraded_count=degraded_count,
            warnings=list(dict.fromkeys([
                *run_migration_warnings,
                *degraded_reasons,
                *(warning for item in result_items for warning in item.warnings),
                *(
                    warning
                    for group in result_render_groups
                    for warning in group.warnings
                ),
            ])),
            render_groups=result_render_groups,
        )

    def _apply_retry_scope(self, tasks, render_tasks, render_groups, *,
                           retry_scope, preset, explicit_grouping):
        """Narrow a freshly built run plan down to a retry manifest's scope."""

        if retry_scope is None:
            return tasks, render_tasks, render_groups
        if not explicit_grouping:
            selected = [
                (source_key, channel)
                for source_key, channel in tasks
                if (source_key, channel, preset.method) in retry_scope
            ]
            return selected, render_tasks, render_groups
        selected_groups = tuple(
            group for group in render_groups
            if group.identity.group_id in retry_scope.group_ids
            or any(
                (member.source_key, member.channel, preset.method)
                in retry_scope
                for member in group.members
            )
        )
        selected_pairs = {
            (member.source_key, member.channel)
            for group in selected_groups
            for member in group.members
        }
        return (
            [task for task in tasks if task in selected_pairs],
            [
                task for task in render_tasks
                if (task.source_key, task.channel) in selected_pairs
            ],
            list(selected_groups),
        )

    def _task_file_name(self, source_key):
        """Display name for a task whose file may never have been loaded."""

        fd = self._known_file_data(source_key)
        if fd is not None:
            return getattr(fd, 'filename', str(source_key))
        physical_key = self._physical_for_source(source_key)
        if physical_key is not None:
            return self._physical_paths.get(physical_key, physical_key)
        return str(source_key)

    def _cancelled_item(self, source_key, signal, message, *, preset,
                        requested_params, requested_artifacts):
        """Build the ``cancelled`` item for a task that never started."""

        fd = self._known_file_data(source_key)
        if fd is not None:
            identity = self._build_task_identity(
                fd,
                file_id=source_key,
                channel=signal,
                method=preset.method,
                params=requested_params,
            )
        else:
            identity = self._build_unresolved_task_identity(
                source_key,
                channel=signal,
                method=preset.method,
                params=requested_params,
            )
        return BatchItemResult(
            method=preset.method,
            file_id=source_key,
            file_name=self._task_file_name(source_key),
            signal=signal,
            status='cancelled',
            message=message,
            task_id=(identity.task_id if identity else ''),
            source_identity=(identity.source_identity if identity else ''),
            group_identity=(identity.group_identity if identity else ''),
            requested_outputs=dict(requested_artifacts),
            effective_outputs=dict(requested_artifacts),
            started_at=None,
            finished_at=utc_now(),
        )

    def _planned_group_item(self, member, *, effective_plan, status,
                            message='', entry=None):
        """Build a grouped-path item that needs no compute pass."""

        artifacts = dict((entry or {}).get('artifacts') or {})
        data = artifacts.get('data') or {}
        source = (entry or {}).get('source') or {}
        return BatchItemResult(
            method='time',
            file_id=member.source_key,
            file_name=str(
                source.get('display_name')
                or self._task_file_name(member.source_key)
            ),
            signal=member.channel,
            status=status,
            data_path=(data.get('path') if status == 'resumed' else None),
            message=message,
            task_id=member.identity.task_id,
            source_identity=member.identity.source_identity,
            group_identity=member.identity.group_identity,
            effective_params=dict(
                (entry or {}).get('effective_facts') or {}
            ),
            warnings=list(dict.fromkeys([
                *effective_plan.migration_warnings,
                *((entry or {}).get('warnings') or []),
            ])),
            requested_outputs=dict(effective_plan.requested),
            effective_outputs=dict(effective_plan.effective),
            degraded_reason=effective_plan.degraded_reason,
            artifact_facts=(artifacts if status == 'resumed' else {}),
            started_at=utc_now(),
            finished_at=utc_now(),
        )

    def _physical_cache_key(self, path) -> str:
        raw = str(path)
        key = raw if self._loader is not None else canonical_source_path(raw)
        self._physical_paths.setdefault(key, raw)
        return key

    def _grouped_task_sort_key(self, source_key) -> tuple[str]:
        """Order grouped execution by canonical physical source and member."""

        fd = self._known_file_data(source_key)
        path = getattr(fd, 'filepath', None) if fd is not None else None
        physical_key = self._physical_for_source(source_key)
        if path in (None, '') and physical_key is not None:
            path = self._physical_paths.get(physical_key, physical_key)
        physical = (
            canonical_source_path(path)
            if path not in (None, '')
            else f'live:{source_key!r}'
        )
        return (physical,)

    def _source_path_for_facts(self, source_key, fd):
        path = getattr(fd, 'filepath', None) if fd is not None else None
        if path in (None, ''):
            physical_key = self._physical_for_source(source_key)
            if physical_key is not None:
                path = self._physical_paths.get(physical_key, physical_key)
        return path

    def _can_binding_fact(self, source_key, fd, sources, *, verify):
        path = sources['path']
        metadata = getattr(fd, 'source_metadata', {}) or {}
        payload = metadata.get('dbc_binding')
        source_kind = metadata.get('source_kind') or metadata.get('adapter_key')
        suffix = Path(path).suffix.lower() if path else ''
        if payload is None and source_kind not in {'blf', 'canoe_asc'}:
            if suffix not in {'.blf', '.asc'} or source_kind:
                return None
            if suffix == '.asc':
                if canonical_source_path(path) not in self._source_context.get('can_sources', {}):
                    adapter = DEFAULT_SOURCE_ADAPTER_REGISTRY.adapter_for(path)
                    if adapter.key != 'blf':
                        return None

        binding = CanDecodeBinding.from_payload(payload) if payload is not None else None
        if binding is None and path and (fd is None or isinstance(fd, _LoadFailure)):
            key = canonical_source_path(path)
            if verify and key not in self._can_run_bindings:
                selected = batch_can_source(path, self._source_context)
                log_fingerprint = (sources['size'], sources['mtime_ns'])
                if selected is not None and selected.fingerprint in (None, log_fingerprint):
                    binding = self._verify_batch_can_binding(selected.binding)
                self._can_run_bindings[key] = binding
            else:
                binding = self._can_run_bindings.get(key)

        excluded = list(binding.excluded_keys) if binding is not None else []
        return {
            'source_id': source_key,
            'path': path,
            'size': sources['size'],
            'mtime_ns': sources['mtime_ns'],
            'sha256': binding.configuration_digest if binding is not None else None,
            'excluded_keys': excluded,
            'reason': '已排除冲突报文' if excluded else '',
        }

    @staticmethod
    def _verify_batch_can_binding(binding):
        observed = DataLoader.read_dbc_digests(None, binding.paths)
        digests = tuple(observed.get(path) for path in binding.paths)
        if any(digest is None or member.sha256 not in (None, digest)
               for member, digest in zip(binding.members, digests)):
            return None
        return CanDecodeBinding.from_paths(binding.paths, binding.excluded_keys, sha256s=digests)

    def _channel_edit_facts(self, source_key, fd, channels, preset):
        """Evidence for every computed channel the task reads, by role."""

        reads = [(role, source_key, fd, name) for role, name in channels]
        method = getattr(preset, 'method', None)
        if method == 'order_time':
            if preset.rpm_signal is not None:
                rpm_key, rpm_name = preset.rpm_signal
                rpm_fd = fd if rpm_key == source_key else self._known_file_data(rpm_key)
                reads.append(('rpm', rpm_key, rpm_fd, rpm_name))
            else:
                reads.append(('rpm', source_key, fd, preset.rpm_channel))
        elif method == 'time':
            x_source = preset.params.get('x_source', 'time') or 'time'
            if str(x_source).strip().lower() == 'channel':
                x_name = str(preset.params.get('x_channel', '') or '').strip()
                reads.append(('x', source_key, fd, x_name))
        facts = {}
        for role, key, source, name in reads:
            if not (getattr(source, 'logical_channels', None)
                    or getattr(source, 'computed_columns', None)):
                continue
            if role == 'rpm' and not name:
                name = _guess_rpm_channel(source)
            name = self._bound_signal_name(None, name, fd=source)
            if (key, name) not in self._channel_edit_cache:
                self._channel_edit_cache[key, name] = channel_edit_fact(
                    source, name, table_clock_cache=self._table_clock_cache, source_key=key,
                )
            fact = self._channel_edit_cache[key, name]
            if fact is not None:
                facts[role] = fact
        return facts

    def _task_source_facts(self, source_key, fd=None, *, source_identity,
                           preset=None, path=None, channels=(), verify=False):
        if fd is None:
            fd = self._known_file_data(source_key)
        if path in (None, ''):
            path = self._source_path_for_facts(source_key, fd)
        facts = source_file_facts(path, source_identity=source_identity)
        target = self._can_binding_fact(source_key, fd, facts, verify=verify)
        bindings = {'target': target} if target is not None else {}
        rpm = getattr(preset, 'rpm_signal', None)
        if getattr(preset, 'method', None) == 'order_time' and rpm and rpm[0] != source_key:
            rpm_key = rpm[0]
            rpm_fd = self._known_file_data(rpm_key)
            rpm_path = self._source_path_for_facts(rpm_key, rpm_fd)
            rpm_source = source_file_facts(rpm_path, source_identity=str(rpm_key))
            rpm_binding = self._can_binding_fact(rpm_key, rpm_fd, rpm_source, verify=verify)
            if rpm_binding is not None:
                bindings['rpm'] = rpm_binding
        if bindings:
            facts['can_bindings'] = bindings
        edits = self._channel_edit_facts(source_key, fd, channels, preset)
        if edits:
            facts['channel_edits'] = edits
        return facts

    def _group_member_source_facts(self, member: RenderTask, preset, *, verify=False) -> dict[str, Any]:
        return self._task_source_facts(
            member.source_key, preset=preset, channels=_task_channels(
                member.channel, member.input_channel, member.output_channel,
            ),
            source_identity=member.identity.source_identity, verify=verify,
        )

    @staticmethod
    def _strict_source_facts_match(previous, current) -> bool:
        if not isinstance(previous, Mapping) or not isinstance(current, Mapping):
            return False
        for source in (previous, current):
            if any(key not in source for key in ('identity', 'size', 'mtime_ns')):
                return False
            identity = source['identity']
            if not isinstance(identity, str) or not identity:
                return False
            for key in ('size', 'mtime_ns'):
                value = source[key]
                if value is not None and (
                    not isinstance(value, int) or isinstance(value, bool)
                ):
                    return False
        return task_evidence_matches(previous, current) and all(
            previous[key] == current[key]
            for key in ('identity', 'size', 'mtime_ns')
        )

    def _recover_lazy_manifest_tasks(
        self,
        preset,
        manifest: Mapping[str, Any] | None,
        *,
        recipe_id: str,
        requested_params: Mapping[str, Any],
    ) -> list[tuple[object, str]]:
        """Recover a prior lazy pattern scope without opening a source."""

        source_paths = tuple(getattr(preset, 'source_paths', ()) or ())
        pattern = str(getattr(preset, 'signal_pattern', '') or '').strip()
        current_scope = self._lazy_pattern_execution_scope(preset)
        if (
            manifest is None
            or manifest.get('recipe_fingerprint') != recipe_id
            or not source_paths
            or current_scope is None
            or (manifest.get('normalized_recipe') or {}).get(
                'execution_scope'
            ) != current_scope
        ):
            return []
        allowed_paths = {
            canonical_source_path(path): path for path in source_paths
        }
        recovered = []
        seen = set()
        covered_paths = set()
        for entry in manifest.get('entries', ()):
            if entry.get('method') != preset.method:
                continue
            channel = entry.get('channel')
            source_id = entry.get('source_id')
            source = entry.get('source')
            if not isinstance(channel, str) or not self._matches(channel, pattern):
                continue
            if not isinstance(source, Mapping):
                return []
            source_path = source.get('path')
            if source_path in (None, ''):
                return []
            canonical_path = canonical_source_path(source_path)
            if canonical_path not in allowed_paths:
                return []
            current_identity = str(
                Path(allowed_paths[canonical_path]).expanduser().resolve(
                    strict=False,
                )
            )
            current_source = self._task_source_facts(
                source_id, path=allowed_paths[canonical_path],
                channels=_task_channels(channel),
                source_identity=current_identity, preset=preset, verify=True,
            )
            if not self._strict_source_facts_match(source, current_source):
                return []
            self._register_source_locator(source_id, allowed_paths[canonical_path])
            group_identity = str(source.get('group_identity') or 'default')
            self._source_group_identity_hints[source_id] = group_identity
            identity = self._build_unresolved_task_identity(
                source_id,
                channel=channel,
                method=preset.method,
                params=requested_params,
                group_identity=group_identity,
            )
            if (
                identity.task_id != entry.get('task_id')
                or identity.source_identity != source.get('identity')
            ):
                return []
            task = (source_id, channel)
            if task not in seen:
                seen.add(task)
                recovered.append(task)
            covered_paths.add(canonical_path)
        if covered_paths != set(allowed_paths):
            return []
        return recovered

    def _resumable_group_data_entry(
        self,
        manifest: Mapping[str, Any] | None,
        member: RenderTask,
        preset,
        *,
        cancel_token=None,
        requested_params: Mapping[str, Any] | None = None,
        method=None,
    ) -> Mapping[str, Any] | None:
        """Return exact task-data provenance for one grouped member."""

        if manifest is None:
            return None
        current_source = self._group_member_source_facts(member, preset, verify=True)
        candidates = [
            entry for entry in manifest.get('entries', ())
            if entry.get('task_id') == member.identity.task_id
            and entry.get('source_id') == member.source_key
            and entry.get('status') in {'done', 'resumed'}
            and not entry.get('degraded_reason')
        ]
        for candidate in candidates:
            previous_source = candidate.get('source')
            if not isinstance(previous_source, Mapping):
                continue
            if not self._strict_source_facts_match(
                previous_source, current_source,
            ):
                continue
            data = (candidate.get('artifacts') or {}).get('data')
            if not isinstance(data, Mapping):
                continue
            data_format = str(data.get('format', '')).strip().lower().lstrip('.')
            if not data_format:
                continue
            matched = _resume_if_auto_nfft_current(
                find_resumable_entry(
                    manifest,
                    recipe_fingerprint=str(manifest.get('recipe_fingerprint') or ''),
                    task_id=member.identity.task_id,
                    source_id=member.source_key,
                    source_identity=member.identity.source_identity,
                    source_stat=current_source,
                    required_artifacts={'data': data_format},
                    cancel_token=cancel_token,
                    requested_params=requested_params,
                    method=method,
                ),
                requested_params=requested_params,
                method=method,
            )
            if matched is candidate:
                return candidate
        return None

    def _plan_group_recovery(
        self,
        group: RenderGroup,
        preset,
        *,
        resume_manifest=None,
        retry_scope: RetryScope | None = None,
        image_format: str = 'png',
        cancel_token=None,
        requested_params: Mapping[str, Any] | None = None,
        method=None,
    ) -> GroupRecoveryDecision:
        """Plan grouped data, payload, and image work before source loading."""

        all_task_ids = frozenset(
            member.identity.task_id for member in group.members
        )
        if resume_manifest is None:
            return GroupRecoveryDecision(
                data_write_task_ids=all_task_ids,
                payload_task_ids=all_task_ids,
                image_write_required=True,
                reusable_group=None,
            )

        reusable_data_ids = frozenset(
            member.identity.task_id
            for member in group.members
            if self._resumable_group_data_entry(
                resume_manifest, member, preset, cancel_token=cancel_token,
                requested_params=requested_params, method=method,
            ) is not None
        )
        data_write_ids = all_task_ids - reusable_data_ids

        reusable_group = None
        canonical_image_format = str(image_format).lower().lstrip('.')
        if retry_scope is None and canonical_image_format:
            members = tuple(
                GroupMemberResumeFact(
                    task_id=member.identity.task_id,
                    source=self._group_member_source_facts(member, preset, verify=True),
                )
                for member in group.members
            )
            reusable_group = find_resumable_group(
                resume_manifest,
                recipe_fingerprint=str(
                    resume_manifest.get('recipe_fingerprint') or ''
                ),
                group_id=group.identity.group_id,
                members=members,
                image_format=canonical_image_format,
                cancel_token=cancel_token,
                requested_params=requested_params,
                method=method,
            )

        image_write_required = reusable_group is None
        return GroupRecoveryDecision(
            data_write_task_ids=data_write_ids,
            payload_task_ids=(all_task_ids if image_write_required else frozenset()),
            image_write_required=image_write_required,
            reusable_group=reusable_group,
        )

    def _build_run_plan(
        self,
        tasks,
        *,
        preset,
        requested_params,
        explicit_grouping,
    ):
        """Build one complete canonical task and render-group plan."""

        planned_tasks = list(tasks)
        for source_key, _channel in planned_tasks:
            fd = self._known_file_data(source_key)
            if (
                fd is None
                and self._physical_for_source(source_key) is None
                and isinstance(source_key, (str, Path))
                and Path(str(source_key)).suffix
            ):
                self._register_source_locator(source_key, source_key)
        if explicit_grouping:
            planned_tasks.sort(
                key=lambda task: self._grouped_task_sort_key(task[0]),
            )

        render_tasks = []
        for source_key, channel in planned_tasks:
            fd = self._known_file_data(source_key)
            if fd is not None:
                identity = self._build_task_identity(
                    fd,
                    file_id=source_key,
                    channel=channel,
                    method=preset.method,
                    params=requested_params,
                )
            else:
                identity = self._build_unresolved_task_identity(
                    source_key,
                    channel=channel,
                    method=preset.method,
                    params=requested_params,
                    group_identity=self._source_group_identity_hints.get(
                        source_key,
                    ),
                )
            render_tasks.append(RenderTask(source_key, channel, identity))

        render_groups = (
            group_render_tasks(render_tasks, requested_params)
            if explicit_grouping and 'image' in self._required_artifacts(
                preset.outputs
            ) else ()
        )
        return planned_tasks, render_tasks, render_groups

    def _register_source_locator(self, source_id, path) -> None:
        physical_key = self._physical_cache_key(path)
        previous = self._source_locators.get(source_id)
        if previous is not None and previous != physical_key:
            raise ValueError(
                f"source_id {source_id!r} maps to multiple physical paths"
            )
        self._source_locators[source_id] = physical_key

    def _cache_source_descriptors(
        self, physical_key: str, raw_path, descriptors,
    ) -> tuple[object, ...]:
        source_ids = []
        for descriptor in descriptors:
            source_id = descriptor.source_id
            self._register_source_locator(source_id, raw_path)
            self._source_channel_cache[source_id] = frozenset(
                str(name) for name in descriptor.channel_names
            )
            self._remember_renames(
                source_id, getattr(descriptor, "metadata", None),
            )
            self._source_group_identity_hints[source_id] = str(
                descriptor.group_id or 'default'
            )
            source_ids.append(source_id)
        source_ids = tuple(dict.fromkeys(source_ids))
        self._descriptor_source_ids[physical_key] = source_ids
        return source_ids

    def _bind_runtime_source_locators(self, preset) -> None:
        source_ids = tuple(getattr(preset, 'source_ids', ()) or ())
        source_paths = tuple(getattr(preset, 'source_paths', ()) or ())
        if not source_ids or not source_paths:
            return
        if len(source_paths) == 1 and len(source_ids) > 1:
            source_paths = source_paths * len(source_ids)
        if len(source_ids) != len(source_paths):
            raise ValueError(
                "source_ids and source_paths must be parallel runtime scopes"
            )
        for source_id, path in zip(source_ids, source_paths):
            self._register_source_locator(source_id, path)
        if self._loader is not None:
            return
        unresolved_by_physical: dict[str, set[object]] = {}
        for source_id in source_ids:
            if self._known_file_data(source_id) is not None:
                continue
            physical_key = self._source_locators[source_id]
            unresolved_by_physical.setdefault(physical_key, set()).add(
                source_id,
            )
        for physical_key, unresolved_ids in unresolved_by_physical.items():
            if physical_key in self._descriptor_probe_cache:
                continue
            raw_path = self._physical_paths.get(physical_key, physical_key)
            probe = self._metadata_descriptor_probe(raw_path)
            if probe is None:
                continue
            try:
                descriptors = tuple(probe(
                    raw_path, context=self._source_context,
                ))
            except (OSError, SourceUnavailableError) as exc:
                # Descriptor probing is a no-load planning enhancement.  A
                # source can disappear after the UI discovered it, so retain
                # the stable unresolved identity and let run() perform the
                # authoritative load.  Deliberately do not catch ValueError or
                # arbitrary RuntimeError: malformed descriptor implementations
                # remain visible programming/configuration errors.
                self._descriptor_probe_failures[physical_key] = str(exc)
                self._descriptor_probe_cache.add(physical_key)
                continue
            found_ids = set(self._cache_source_descriptors(
                physical_key, raw_path, descriptors,
            )) & unresolved_ids
            missing_ids = unresolved_ids - found_ids
            if missing_ids:
                missing = ', '.join(sorted(str(item) for item in missing_ids))
                raise ValueError(
                    f'batch source probe did not return source_id(s): {missing}'
                )
            self._descriptor_probe_cache.add(physical_key)

    def _path_source_keys_without_load(self, paths) -> list[object]:
        scoped_keys = []
        for path in dict.fromkeys(paths):
            physical_key = self._physical_cache_key(path)
            if physical_key not in self._descriptor_probe_cache:
                raw_path = self._physical_paths.get(physical_key, physical_key)
                probe = self._metadata_descriptor_probe(raw_path)
                if probe is None:
                    scoped_keys.append(path)
                    continue
                try:
                    descriptors = tuple(probe(
                        raw_path, context=self._source_context,
                    ))
                except (OSError, SourceUnavailableError) as exc:
                    self._descriptor_probe_failures[physical_key] = str(exc)
                    self._descriptor_probe_cache.add(physical_key)
                    scoped_keys.append(path)
                    continue
                self._cache_source_descriptors(
                    physical_key, raw_path, descriptors,
                )
                self._descriptor_probe_cache.add(physical_key)
            source_ids = self._descriptor_source_ids.get(physical_key, ())
            if source_ids:
                scoped_keys.extend(source_ids)
            else:
                scoped_keys.append(path)
        return list(dict.fromkeys(scoped_keys))

    def _metadata_descriptor_probe(self, path):
        """Return a probe only when its no-sample cost is explicit."""

        registry = self._source_registry
        probe = getattr(registry, 'probe_sources', None)
        if not callable(probe):
            return None
        adapter_for = getattr(registry, 'adapter_for', None)
        if callable(adapter_for):
            probe_cost = getattr(adapter_for(path), 'probe_cost', None)
        else:
            probe_cost_for = getattr(registry, 'probe_cost_for', None)
            probe_cost = (
                probe_cost_for(path)
                if callable(probe_cost_for)
                else getattr(registry, 'probe_cost', None)
            )
        return probe if str(probe_cost or '').lower() == 'metadata' else None

    @staticmethod
    def _loaded_file_data(value):
        if isinstance(value, LoadedSource):
            value.file_data.source_metadata.setdefault(
                'source_id', value.source_id,
            )
            value.file_data.source_metadata.setdefault(
                'group_id', value.group_id,
            )
            return value.file_data
        return value

    def _known_file_data(self, source_key):
        value = self.files.get(source_key)
        if value is not None:
            return self._loaded_file_data(value)
        resolved = self._source_cache.get(source_key)
        return resolved.file_data if resolved is not None else None

    def _normalize_loaded_sources(
        self, result, *, physical_key: str, expected_source_id=None,
    ) -> tuple[_ResolvedSource, ...]:
        if isinstance(result, (LoadedSource,)) or hasattr(result, 'data'):
            entries = (result,)
        elif isinstance(result, (tuple, list)):
            entries = tuple(result)
        else:
            raise TypeError(
                "batch source loader must return FileData, LoadedSource, or a tuple"
            )
        if not entries:
            raise ValueError("source loader returned no logical sources")

        resolved: list[_ResolvedSource] = []
        seen_ids = set()
        for index, entry in enumerate(entries):
            if isinstance(entry, LoadedSource):
                source_id = entry.source_id
                group_id = str(entry.group_id or 'default')
                fd = entry.file_data
                display_name = str(entry.display_name or fd.filename)
            elif hasattr(entry, 'data'):
                fd = entry
                metadata = getattr(fd, 'source_metadata', {}) or {}
                if len(entries) == 1 and expected_source_id is not None:
                    source_id = expected_source_id
                else:
                    source_id = metadata.get('source_id')
                    if source_id in (None, ''):
                        source_id = (
                            physical_key if len(entries) == 1
                            else f"{physical_key}#group:{index}"
                        )
                group_id = str(
                    metadata.get('group_id')
                    or metadata.get('group_identity')
                    or getattr(fd, 'label_suffix', '')
                    or ('default' if len(entries) == 1 else index)
                )
                display_name = str(getattr(fd, 'filename', source_id))
            else:
                raise TypeError(
                    "batch source tuple entries must be FileData or LoadedSource"
                )
            if source_id in seen_ids:
                raise ValueError(
                    f"physical source returned duplicate source_id {source_id!r}"
                )
            seen_ids.add(source_id)
            fd.source_metadata.setdefault('source_id', source_id)
            fd.source_metadata.setdefault('group_id', group_id)
            self._source_channel_cache[source_id] = frozenset(
                str(name) for name in fd.get_signal_channels()
            )
            self._remember_renames(source_id, getattr(fd, "source_metadata", None))
            resolved.append(_ResolvedSource(
                source_id=source_id,
                physical_path=physical_key,
                group_id=group_id,
                file_data=fd,
                display_name=display_name,
            ))
        return tuple(resolved)

    def _load_physical_sources(
        self, physical_key: str, *, expected_source_id=None,
    ) -> tuple[_ResolvedSource, ...]:
        cached = self._disk_cache.get(physical_key)
        if isinstance(cached, _LoadFailure):
            raise IOError(cached.error)
        if cached is not None:
            return cached

        raw_path = self._physical_paths.get(physical_key, physical_key)
        try:
            if self._loader is not None:
                loaded = self._loader(raw_path)
            else:
                loaded = self._source_registry.load_sources(
                    raw_path,
                    context=self._source_context,
                )
            sources = self._normalize_loaded_sources(
                loaded,
                physical_key=physical_key,
                expected_source_id=(
                    expected_source_id if self._loader is not None else None
                ),
            )
        except ImportError:
            raise
        except Exception as exc:
            from .io.import_process import ImportProcessError
            if isinstance(exc, ImportProcessError) and exc.code == 'cancelled':
                # A task cancellation is transient, never a cached corrupt source.
                raise
            failure = _LoadFailure(str(raw_path), str(exc))
            self._disk_cache[physical_key] = failure
            raise

        self._disk_cache[physical_key] = sources
        for source in sources:
            self._source_cache[source.source_id] = source
            self._source_locators.setdefault(source.source_id, physical_key)
            payload = source.file_data.source_metadata.get('dbc_binding')
            if payload is not None:
                self._can_run_bindings[canonical_source_path(raw_path)] = CanDecodeBinding.from_payload(payload)
        return sources

    def _evict_physical(self, physical_key: str) -> None:
        self._disk_cache.pop(physical_key, None)
        stale = [
            source_id for source_id, source in self._source_cache.items()
            if source.physical_path == physical_key
        ]
        for source_id in stale:
            self._source_cache.pop(source_id, None)

    def _physical_for_source(self, source_key) -> str | None:
        cached = self._source_cache.get(source_key)
        if cached is not None:
            return cached.physical_path
        return self._source_locators.get(source_key)

    def _resolve_task_file(self, source_key):
        """Resolve a logical source key without reloading its physical file."""

        fd = self._known_file_data(source_key)
        if fd is not None:
            return source_key, fd

        physical_key = self._source_locators.get(source_key)
        if physical_key is None and isinstance(source_key, (str, Path)):
            raw = str(source_key)
            if Path(raw).suffix:
                physical_key = self._physical_cache_key(raw)
                self._source_locators[source_key] = physical_key
        if physical_key is None:
            return source_key, _LoadFailure(
                str(source_key), f"unknown source_id: {source_key}",
            )

        try:
            sources = self._load_physical_sources(
                physical_key,
                expected_source_id=source_key,
            )
        except ImportError:
            raise
        except Exception as exc:  # noqa: BLE001
            raw_path = self._physical_paths.get(physical_key, physical_key)
            return source_key, _LoadFailure(str(raw_path), str(exc))

        resolved = self._source_cache.get(source_key)
        if resolved is not None:
            return source_key, resolved.file_data
        if len(sources) == 1 and self._loader is not None:
            # Legacy injected loaders return a bare FileData keyed by path.
            return source_key, sources[0].file_data
        available = ", ".join(str(source.source_id) for source in sources)
        return source_key, _LoadFailure(
            self._physical_paths.get(physical_key, physical_key),
            f"source_id {source_key!r} not returned by physical source; "
            f"available: {available}",
        )

    def _scope_source_keys(self, preset, *, allow_source_load=False):
        self._bind_runtime_source_locators(preset)
        source_ids = tuple(getattr(preset, 'source_ids', ()) or ())
        if source_ids:
            unique_ids = list(dict.fromkeys(source_ids))
            if allow_source_load and self._loader is None:
                physical_keys = list(dict.fromkeys(
                    self._source_locators[source_id]
                    for source_id in unique_ids
                    if (
                        source_id in self._source_locators
                        and self._known_file_data(source_id) is None
                    )
                ))
                if len(physical_keys) == 1:
                    # One container may own multiple logical groups. Keeping
                    # that one FileData set avoids a probe-then-reload while
                    # still respecting the one-physical-file memory bound.
                    self._load_physical_sources(physical_keys[0])
                else:
                    for physical_key in physical_keys:
                        raw_path = self._physical_paths.get(
                            physical_key, physical_key,
                        )
                        probe = getattr(
                            self._source_registry, 'probe_sources', None,
                        )
                        if callable(probe):
                            descriptors = probe(
                                raw_path, context=self._source_context,
                            )
                            for descriptor in descriptors:
                                self._source_channel_cache[
                                    descriptor.source_id
                                ] = frozenset(
                                    str(name)
                                    for name in descriptor.channel_names
                                )
                                self._remember_renames(
                                    descriptor.source_id,
                                    getattr(descriptor, "metadata", None),
                                )
                        else:
                            # Compatibility fallback for injected registries
                            # without the descriptor API: load one physical
                            # source, retain only channel names, then evict it
                            # before inspecting the next source.
                            self._load_physical_sources(physical_key)
                            self._evict_physical(physical_key)
            # Keep all logical groups from one physical container adjacent so
            # the run loop can evict that container exactly once.
            grouped: dict[object, list[object]] = {}
            for source_id in unique_ids:
                group_key = self._source_locators.get(
                    source_id, ('live', source_id),
                )
                grouped.setdefault(group_key, []).append(source_id)
            return [
                source_id
                for group in grouped.values()
                for source_id in group
            ]

        source_paths = tuple(getattr(preset, 'source_paths', ()) or ())
        if source_paths:
            if not allow_source_load:
                if self._loader is None:
                    return self._path_source_keys_without_load(source_paths)
                return list(dict.fromkeys(source_paths))
            discovered = []
            for path in dict.fromkeys(source_paths):
                physical_key = self._physical_cache_key(path)
                sources = self._load_physical_sources(physical_key)
                discovered.extend(source.source_id for source in sources)
            return list(dict.fromkeys(discovered))

        legacy = list(getattr(preset, 'file_ids', ()) or ())
        legacy_paths = tuple(getattr(preset, 'file_paths', ()) or ())
        if (
            legacy_paths
            and not allow_source_load
            and not legacy
            and self._loader is None
        ):
            return self._path_source_keys_without_load(legacy_paths)
        if legacy_paths and allow_source_load and self._loader is None:
            for path in dict.fromkeys(legacy_paths):
                physical_key = self._physical_cache_key(path)
                sources = self._load_physical_sources(physical_key)
                legacy.extend(source.source_id for source in sources)
        else:
            legacy.extend(legacy_paths)
            for path in legacy_paths:
                self._register_source_locator(path, path)
        if legacy:
            return list(dict.fromkeys(legacy))
        return list(self.files.keys())

    def _resolve_files(self, preset):
        """Yield logical source keys and loaded data for legacy pattern mode."""

        if preset.source == 'current_single':
            keys = [preset.signal[0]] if preset.signal is not None else []
        else:
            keys = self._scope_source_keys(preset, allow_source_load=True)
        for source_key in keys:
            fid, fd = self._resolve_task_file(source_key)
            yield fid, fd

    @staticmethod
    def _rename_entries(metadata):
        if not isinstance(metadata, Mapping):
            return ()
        entries = metadata.get("renamed_channels") or ()
        if isinstance(entries, (str, bytes)):
            return ()
        return tuple(entry for entry in entries if isinstance(entry, Mapping))

    def _remember_renames(self, source_id, metadata) -> None:
        self._source_rename_map[source_id] = self._rename_entries(metadata)

    def _bound_signal_name(self, source_key, channel, *, available=None, fd=None):
        """Public signal column for a saved name, or ``None`` when it is not a signal.

        An explicit MF4 time column is never returned as a signal. A unique
        renamed-channel map may bind the old name; ambiguous maps do not.
        Sources without that metadata keep the historical column lookup.
        """
        from mf4_analyzer.io.file_data import resolve_saved_signal_name

        channel = str(channel)
        if fd is None and source_key is not None:
            fd = self._known_file_data(source_key)
        if available is None and fd is not None:
            available = set(fd.get_signal_channels())
        elif available is None and source_key is not None:
            cached = self._source_channel_cache.get(source_key)
            if cached is not None:
                available = set(cached)
        if available is not None and channel in available:
            return channel
        resolved = None
        if fd is not None:
            resolved = resolve_saved_signal_name(fd, channel)
        elif source_key is not None:
            matches = []
            for entry in self._source_rename_map.get(source_key) or ():
                if str(entry.get("original")) != channel:
                    continue
                renamed = str(entry.get("renamed") or "")
                if renamed and (available is None or renamed in available):
                    matches.append(renamed)
            matches = list(dict.fromkeys(matches))
            if len(matches) == 1:
                resolved = matches[0]
        if resolved and (available is None or resolved in available):
            return resolved
        meta = getattr(fd, "source_metadata", None) or {}
        if isinstance(meta, Mapping) and (
            "time_column" in meta or meta.get("renamed_channels")
        ):
            return None
        if getattr(fd, "is_native", False):
            return None
        columns = getattr(getattr(fd, "data", None), "columns", ())
        if fd is not None and channel in columns:
            return channel
        if available is None:
            return channel
        return None

    def _expand_tasks(self, preset, *, allow_source_load=False):
        if preset.method not in self.SUPPORTED_METHODS:
            return
        self._bind_runtime_source_locators(preset)
        if preset.source == 'current_single':
            if preset.signal is None:
                return
            fid, ch = preset.signal
            fd = self._known_file_data(fid)
            if fd is not None:
                bound = self._bound_signal_name(fid, ch, fd=fd)
                if bound is not None:
                    yield fid, bound
            elif fid in self._source_locators:
                bound = self._bound_signal_name(fid, ch)
                if bound is not None:
                    yield fid, bound
            return
        if preset.target_pairs:
            # Runtime-exact scope takes precedence over the legacy cartesian
            # ``file_ids/file_paths × target_signals`` expansion.  Do not
            # silently discard missing pairs here; run() reports them as
            # per-task failures after lazy source resolution.
            for pair in preset.target_pairs:
                if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                    continue
                source_key, channel = pair[0], str(pair[1])
                bound = self._bound_signal_name(source_key, channel)
                yield source_key, bound if bound is not None else channel
            return
        if preset.target_signals:
            source_keys = self._scope_source_keys(
                preset, allow_source_load=allow_source_load,
            )
            policy = str(
                getattr(preset, 'target_policy', 'common') or 'common'
            ).strip().lower()
            if policy not in {'common', 'available_per_source', 'exact_pairs'}:
                raise ValueError(f"unsupported target_policy: {policy}")
            if policy == 'exact_pairs':
                return

            selected = tuple(str(ch) for ch in preset.target_signals)
            params = dict(getattr(preset, 'params', {}) or {})
            x_channel = str(params.get('x_channel', '') or '').strip()
            needs_custom_x = (
                preset.method == 'time'
                and str(params.get('x_source', 'time') or 'time').lower()
                == 'channel'
                and bool(x_channel)
            )
            channels_by_source = {}
            file_data_by_source = {}
            for source_key in source_keys:
                fd = self._known_file_data(source_key)
                file_data_by_source[source_key] = fd
                if fd is not None:
                    available = set(fd.get_signal_channels())
                else:
                    cached_channels = self._source_channel_cache.get(source_key)
                    available = (
                        None if cached_channels is None
                        else set(cached_channels)
                    )
                channels_by_source[source_key] = available

            def bound_name(source_key, channel):
                return self._bound_signal_name(
                    source_key,
                    channel,
                    available=channels_by_source[source_key],
                    fd=file_data_by_source[source_key],
                )

            if policy == 'common':
                known_keys = [
                    key for key, channels in channels_by_source.items()
                    if channels is not None
                ]
                common = tuple(
                    channel for channel in selected
                    if all(bound_name(key, channel) is not None for key in known_keys)
                )
                for source_key in source_keys:
                    for channel in common:
                        if channels_by_source[source_key] is None:
                            yield source_key, channel
                        else:
                            yield source_key, bound_name(source_key, channel)
                return

            for source_key in source_keys:
                available = channels_by_source[source_key]
                for channel in selected:
                    resolved = (
                        channel if available is None else bound_name(source_key, channel)
                    )
                    if available is not None and resolved is None:
                        continue
                    if (
                        needs_custom_x
                        and available is not None
                        and bound_name(source_key, x_channel) is None
                    ):
                        continue
                    yield source_key, resolved
            return
        # Pattern fallback (legacy / test path): the pre-probe planning pass may
        # enumerate already-resident sources only.  Lazy sources are expanded
        # by run() after the effective image decision succeeds.
        if not allow_source_load:
            pattern = preset.signal_pattern.strip()
            for source_key in self._scope_source_keys(
                preset, allow_source_load=False,
            ):
                fd = self._known_file_data(source_key)
                if fd is None:
                    continue
                for ch in fd.get_signal_channels():
                    if preset.method.startswith('order') and ch == preset.rpm_channel:
                        continue
                    if self._matches(ch, pattern):
                        yield source_key, ch
            return
        # UI never produces pattern mode (always uses target_signals via free_config).
        files_iter = list(self._resolve_files(preset))
        pattern = preset.signal_pattern.strip()
        for fid, fd in files_iter:
            if isinstance(fd, _LoadFailure):
                continue
            for ch in fd.get_signal_channels():
                if preset.method.startswith('order') and ch == preset.rpm_channel:
                    continue
                if self._matches(ch, pattern):
                    yield fid, ch

    @staticmethod
    def _matches(channel, pattern):
        """通道名匹配规则：

        - 空 pattern → 匹配所有通道
        - pattern 大小写不敏感地包含在 channel 中（substring） → 匹配
        - 否则按 pattern 当正则解析（IGNORECASE，re.search 半匹配） → 匹配

        **注意：** substring 优先级高于 regex。所以包含正则元字符
        （如 ``motor.speed``）的字面量信号名会先按 substring 匹配；
        若 substring 未命中，``.`` 才被解释为"任意字符"，可能产生
        意料之外的命中（如匹配到 ``motorXspeed``）。需要严格字面量
        匹配的调用方应自行做 `re.escape(pattern)`。
        """
        if not pattern:
            return True
        channel_l = channel.lower()
        pattern_l = pattern.lower()
        if pattern_l in channel_l:
            return True
        try:
            return re.search(pattern, channel, flags=re.IGNORECASE) is not None
        except re.error:
            return False

    def _compute_group_task(
        self,
        preset: AnalysisPreset,
        source_key: object,
        fd,
        signal_name: str,
        output_dir: Path,
        spool: BatchSeriesSpool,
        group: RenderGroup,
        *,
        data_write_eligible: bool,
        payload_required: bool,
        data_reservation=None,
        effective: EffectiveOutputPlan,
        cancel_token=None,
    ) -> TaskComputeResult:
        """Compute one explicit-group task and publish only its data unit."""

        params = normalize_batch_params(preset.params, preset.method)
        group_member = next(
            member for member in group.members
            if member.source_key == source_key
            and member.channel == signal_name
        )
        identity = group_member.identity
        started_at = utc_now()
        reservation = data_reservation
        data_path = None
        status = 'done'
        message = ''
        warnings: list[str] = list(effective.migration_warnings)
        try:
            self._check_cancel(cancel_token, 'preprocess')
            signal, time, fs = self._task_channel_arrays(
                fd, signal_name, params.get('fs'),
                require_fs=(
                    str(preset.method) != "time" or time_request_needs_rate(params)
                ),
                time_range=params.get('time_range'),
                cancel_token=cancel_token,
            )
            x_values = None
            common = None
            if str(params.get('x_source', 'time') or 'time').lower() == 'channel':
                signal, time, fs, x_values, common = self._with_custom_x(
                    fd, signal_name, signal, time, fs, params,
                    warnings_out=warnings, cancel_token=cancel_token,
                )
            preprocessed = preprocess_batch_signal(
                signal, time, fs, params, x_values=x_values,
                nonfinite_policy="preserve",
            )
            raise_for_issues(validate_task(
                'time',
                params,
                fs=preprocessed.effective_fs,
                sample_count=len(preprocessed.signal),
                time=preprocessed.time,
            ))
            effective_params = dict(params)
            effective_params['fs'] = preprocessed.effective_fs
            effective_params['filter'] = dict(preprocessed.effective['filter'])
            effective_params['preprocess'] = dict(preprocessed.effective)
            _record_common_time(effective_params, common, 'x')
            warnings.extend(preprocessed.warnings)
            frame = self._compute_preprocessed_time_dataframe(
                preprocessed.pre_filter_signal,
                preprocessed.signal,
                preprocessed.time,
                preprocessed.effective_fs,
                effective_params,
            )
            self._check_cancel(cancel_token, 'compute')

            if data_write_eligible:
                data_extension = str(
                    effective.effective.get('data', 'csv')
                ).lower().lstrip('.')
                conflict_policy = str(
                    getattr(preset.outputs, 'conflict_policy', 'auto_number')
                ).strip().lower()
                if reservation is None:
                    reservation = reserve_output_paths(
                        output_dir,
                        identity.stem,
                        (data_extension,),
                        conflict_policy=conflict_policy,
                    )
                reservation.before_publish = lambda: self._check_cancel(
                    cancel_token, 'artifact publish',
                )
                if reservation.status == 'skipped':
                    status = 'skipped'
                    message = 'task data skipped without manifest provenance'
                    if reservation.warning:
                        warnings.append(reservation.warning)
                else:
                    while True:
                        try:
                            published = atomic_write_set(
                                reservation,
                                {data_extension: lambda path: self._write_dataframe(
                                    frame, path,
                                )},
                            )
                            data_path = published[data_extension]
                            break
                        except OutputPublishRace:
                            if conflict_policy != 'auto_number':
                                raise
                            reservation.release()
                            reservation = reserve_output_paths(
                                output_dir,
                                identity.stem,
                                (data_extension,),
                                conflict_policy='auto_number',
                            )
                            reservation.before_publish = lambda: self._check_cancel(
                                cancel_token, 'artifact publish',
                            )

            panel = (
                group.members.index(group_member)
                if group.layout == 'subplot' else 0
            )
            refs: tuple[SpooledSeriesRef, ...] = ()
            render_error = ''
            render_status = ''
            if payload_required:
                series = self._build_time_series(
                    fd=fd,
                    signal_name=signal_name,
                    preprocessed=preprocessed,
                    source_label=str(fd.filename),
                    params=params,
                    panel=panel,
                    family_key=group_member.identity.task_id,
                )
                try:
                    refs = spool.append(
                        group.identity.group_id,
                        group_member.identity.task_id,
                        series,
                    )
                except ValueError as exc:
                    render_error = str(exc)
                    render_status = 'blocked'
                except _BatchCancelled:
                    raise
                except Exception as exc:
                    render_error = str(exc)
                    render_status = 'failed'

            facts = {}
            if data_path is not None:
                stat = Path(data_path).stat()
                facts['data'] = {
                    'kind': 'data',
                    'path': str(Path(data_path).resolve(strict=False)),
                    'format': str(effective.effective['data']),
                    'size': int(stat.st_size),
                }
            item = BatchItemResult(
                method='time',
                file_id=source_key,
                file_name=str(fd.filename),
                signal=signal_name,
                status=status,
                data_path=str(data_path) if data_path is not None else None,
                message=message,
                task_id=identity.task_id,
                source_identity=identity.source_identity,
                group_identity=identity.group_identity,
                effective_params=effective_params,
                warnings=list(dict.fromkeys(warnings)),
                requested_outputs=dict(effective.requested),
                effective_outputs=dict(effective.effective),
                degraded_reason=effective.degraded_reason,
                artifact_facts=facts,
                started_at=started_at,
                finished_at=utc_now(),
            )
            return TaskComputeResult(
                item=item,
                series_refs=refs,
                render_error=render_error,
                render_status=render_status,
            )
        finally:
            if reservation is not None:
                reservation.release()

    def _render_group(
        self,
        group: RenderGroup,
        results: Sequence[TaskComputeResult],
        preset: AnalysisPreset,
        output_dir: Path,
        spool: BatchSeriesSpool,
        *,
        effective: EffectiveOutputPlan,
        reservation_stem: str | None = None,
        conflict_policy_override: str | None = None,
        recorder=None,
        cancel_token=None,
    ) -> RenderGroupResult:
        """Publish one explicit group image in its own atomic transaction."""

        usable = [result for result in results if result.series_refs]
        if not usable:
            return RenderGroupResult(
                group_id=group.identity.group_id,
                status='failed',
                message='no successful render payloads',
                warnings=list(effective.migration_warnings),
            )
        refs = tuple(
            ref for result in usable for ref in result.series_refs
        )
        loaded = ()
        reservation = None
        try:
            loaded = spool.load(refs)
            self._check_cancel(cancel_token, 'group render')
            params = normalize_batch_params(preset.params, preset.method)
            x_source = str(params.get('x_source', 'time') or 'time').lower()
            if x_source == 'channel':
                x_channel = str(params.get('x_channel', '') or '').strip()
                x_unit = next((item.x_unit for item in loaded if item.x_unit), '')
                x_label = f'{x_channel} ({x_unit})' if x_unit else x_channel
            else:
                x_label = 'Time (s)'
            result_by_task = {
                result.item.task_id: result for result in results
            }
            panel_titles = tuple(
                (
                    member.channel
                    if group.group_by == 'source'
                    else result_by_task[member.identity.task_id].item.file_name
                    if member.identity.task_id in result_by_task
                    else member.channel
                )
                for member in group.members
            ) if group.layout == 'subplot' else ()
            spec = self._build_time_figure_spec(
                loaded,
                params=params,
                x_label=x_label,
                panel_titles=panel_titles,
            )
            statistics_facts: dict[str, Any] = {}
            statistics_warnings: list[str] = []
            statistics_config = params.get('chart_statistics') or {}
            if bool(statistics_config.get('enabled', False)):
                diagnostics = [
                    {
                        'code': item.code,
                        'message': item.message,
                        'suggestion': item.suggestion,
                        'panel': item.panel,
                    }
                    for item in spec.diagnostics
                ]
                statistics_facts = {
                    'chart_statistics': {
                        'config': dict(statistics_config),
                        'row_count': len(spec.statistics),
                        'rows': [
                            {
                                'series_key': item.series_key,
                                'panel': item.panel,
                                'branch': item.branch_label,
                                'sample_count': item.sample_count,
                                'minimum': item.minimum,
                                'maximum': item.maximum,
                                'mean': item.mean,
                            }
                            for item in spec.statistics
                        ],
                        'diagnostics': diagnostics,
                    },
                }
                from .batch_statistics import format_chart_diagnostic_warning
                statistics_warnings = [
                    format_chart_diagnostic_warning(item)
                    for item in spec.diagnostics
                ]
            image_extension = str(effective.effective['image'])
            conflict_policy = str(
                conflict_policy_override
                or getattr(preset.outputs, 'conflict_policy', 'auto_number')
            ).strip().lower()
            reservation = reserve_output_paths(
                output_dir,
                reservation_stem or group.identity.stem,
                (image_extension,),
                conflict_policy=conflict_policy,
            )
            reservation.before_publish = lambda: self._check_cancel(
                cancel_token, 'group image publish',
            )
            if reservation.status == 'skipped':
                return RenderGroupResult(
                    group_id=group.identity.group_id,
                    status='skipped',
                    message='group image skipped without manifest provenance',
                    warnings=list(dict.fromkeys([
                        *effective.migration_warnings,
                        *([reservation.warning] if reservation.warning else []),
                    ])),
                )
            BatchRenderContext, BatchRenderOptions = effective.render_backend_types
            width, height = preset.outputs.resolved_image_dimensions()
            options = BatchRenderOptions(
                width_px=width,
                height_px=height,
                dpi=int(preset.outputs.image_dpi),
                format=image_extension,
                background=str(preset.outputs.image_background),
                line_width=float(preset.outputs.image_line_width),
            )
            member_fact = f'{len(usable)}/{len(group.members)}'
            facts = dict(params)
            facts.update(statistics_facts)
            if len(usable) != len(group.members):
                facts['members'] = member_fact
            context = BatchRenderContext(
                source_display_name=group.display_name,
                group='',
                channel='',
                unit='',
                method='time',
                task_id=group.identity.group_id,
                effective_facts=facts,
            )
            while True:
                attempt_warnings: list[str] = []

                def write_image(path):
                    return self._write_image(
                        ('time', spec),
                        path,
                        params=params,
                        options=options,
                        context=context,
                        warnings_out=attempt_warnings,
                    )

                try:
                    published = atomic_write_set(
                        reservation, {image_extension: write_image},
                    )
                    warnings = list(dict.fromkeys([
                        *effective.migration_warnings,
                        *statistics_warnings,
                        *attempt_warnings,
                    ]))
                    break
                except OutputPublishRace:
                    if conflict_policy != 'auto_number':
                        raise
                    reservation.release()
                    reservation = reserve_output_paths(
                        output_dir,
                        reservation_stem or group.identity.stem,
                        (image_extension,),
                        conflict_policy='auto_number',
                    )
                    reservation.before_publish = lambda: self._check_cancel(
                        cancel_token, 'group image publish',
                    )
            image_path = published[image_extension]
            artifact = artifact_facts(
                image_path,
                kind='image',
                artifact_format=image_extension,
                width=width,
                height=height,
                dpi=int(preset.outputs.image_dpi),
                cancel_token=cancel_token,
            )
            if (
                artifact.get('checksum_status') != 'complete'
                and cancel_token is not None
                and cancel_token.is_set()
            ):
                return RenderGroupResult(
                    group_id=group.identity.group_id,
                    status='cancelled',
                    image_path=str(image_path),
                    message='cancelled during group artifact checksum',
                    warnings=warnings,
                    artifact=artifact,
                    effective_facts=statistics_facts,
                )
            return RenderGroupResult(
                group_id=group.identity.group_id,
                status=(
                    'done' if len(usable) == len(group.members) else 'partial'
                ),
                image_path=str(image_path),
                warnings=warnings,
                artifact=artifact,
                effective_facts=statistics_facts,
            )
        finally:
            if reservation is not None:
                reservation.release()
            spool.release_loaded(loaded)

    def _render_group_manifest_entry(
        self,
        group: RenderGroup,
        effective: EffectiveOutputPlan,
        preset,
        *,
        status: str,
        message: str = '',
        warnings: Sequence[str] = (),
        artifact: Mapping[str, Any] | None = None,
        effective_facts: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        members = []
        diagnostics = {}
        member_warnings = []
        for member in group.members:
            source_key = member.source_key
            fd = self._known_file_data(source_key)
            members.append({
                'task_id': member.identity.task_id,
                'source': self._task_source_facts(
                    source_key, fd, preset=preset,
                    channels=_task_channels(
                        member.channel, member.input_channel, member.output_channel,
                    ),
                    source_identity=member.identity.source_identity,
                ),
            })
            payload = _loader_source_diagnostic(fd)
            if payload is None:
                continue
            record = dict(payload)
            record["source_identity"] = member.identity.source_identity
            record["group_identity"] = member.identity.group_identity
            diagnostics[str(source_key)] = record
            prefix = member.identity.source_identity or str(source_key)
            for text in payload["warnings"]:
                line = f"{prefix}：{text}"
                if line not in member_warnings:
                    member_warnings.append(line)
        facts = dict(effective_facts or {})
        if diagnostics:
            merged = dict(facts.get("source_diagnostics") or {})
            merged.update(diagnostics)
            facts["source_diagnostics"] = merged
        return {
            'group_id': group.identity.group_id,
            'stem': group.identity.stem,
            'group_by': group.group_by,
            'layout': group.layout,
            'members': members,
            'requested_outputs': dict(effective.requested),
            'effective_outputs': dict(effective.effective),
            'degraded_reason': effective.degraded_reason,
            'status': str(status),
            'message': str(message),
            'warnings': list(dict.fromkeys(
                str(item)
                for item in (
                    *effective.migration_warnings, *warnings, *member_warnings,
                )
                if item
            )),
            'artifact': dict(artifact) if artifact is not None else None,
            'effective_facts': facts,
        }

    def _run_one(self, preset, fid, fd, signal_name, output_dir, *,
                 cancel_token=None, effective: EffectiveOutputPlan | None = None,
                 identity=None):
        method = preset.method
        requested_params = normalize_batch_params(preset.params, method)
        if identity is None:
            identity = self._build_task_identity(
                fd,
                file_id=fid,
                channel=signal_name,
                method=method,
                params=requested_params,
            )
        effective = effective or self._resolve_effective_outputs(preset.outputs)
        requested_outputs = dict(effective.requested)
        effective_outputs = dict(effective.effective)
        degraded_reason = effective.degraded_reason
        migration_warnings = list(effective.migration_warnings)
        render_backend_types = effective.render_backend_types
        output_extensions = tuple(effective_outputs.values())
        conflict_policy = str(
            getattr(preset.outputs, 'conflict_policy', 'auto_number')
        ).strip().lower()
        reservation = reserve_output_paths(
            output_dir,
            identity.stem,
            output_extensions,
            conflict_policy=conflict_policy,
        )
        reservation.before_publish = lambda: self._check_cancel(
            cancel_token, "artifact publish",
        )
        if reservation.status == 'skipped':
            data_format = str(preset.outputs.data_format).lower().lstrip('.')
            data_extension = data_format if data_format == 'xlsx' else 'csv'
            image_extension = str(
                getattr(preset.outputs, 'image_format', 'png')
            ).lower().lstrip('.')
            existing_extensions = sorted(
                ext for ext, path in reservation.paths.items() if path.exists()
            )
            missing_extensions = sorted(
                ext for ext, path in reservation.paths.items() if not path.exists()
            )
            conflict_facts = (
                f"existing={','.join(existing_extensions) or 'none'}; "
                f"missing={','.join(missing_extensions) or 'none'}"
            )
            return BatchItemResult(
                method=method,
                file_id=fid,
                file_name=fd.filename,
                signal=signal_name,
                status='skipped',
                data_path=(
                    str(reservation.paths[data_extension])
                    if 'data' in effective_outputs
                    and reservation.paths[data_extension].exists()
                    else None
                ),
                image_path=(
                    str(reservation.paths[image_extension])
                    if 'image' in effective_outputs
                    and reservation.paths[image_extension].exists()
                    else None
                ),
                message=(
                    'artifact set skipped without manifest provenance; '
                    + conflict_facts
                ),
                task_id=identity.task_id,
                source_identity=identity.source_identity,
                group_identity=identity.group_identity,
                warnings=list(dict.fromkeys([
                    *migration_warnings,
                    reservation.warning,
                    conflict_facts,
                ])),
                requested_outputs=dict(requested_outputs),
                effective_outputs=dict(effective_outputs),
                degraded_reason=degraded_reason,
            )

        resources = ExitStack()
        try:
            self._check_cancel(cancel_token, "preprocess")
            rebuild = []
            sig, time, fs = self._task_channel_arrays(
                fd, signal_name, requested_params.get('fs'),
                require_fs=method != "time" or time_request_needs_rate(requested_params),
                time_range=requested_params.get('time_range'),
                rebuild_out=rebuild, cancel_token=cancel_token,
            )

            warnings_out: list[str] = []
            rpm = None
            common = None
            if method == 'order_time':
                speed_trim: list[CommonTimeSpan] = []
                rpm = self._rpm_values(
                    fd,
                    preset,
                    target_source_id=fid,
                    target_channel=signal_name,
                    warnings_out=warnings_out,
                    time_range=requested_params.get("time_range"),
                    trim_out=speed_trim,
                    target_time=time,
                )
                for common in speed_trim:
                    sig, time, fs = self._crop_to_common_time(
                        fd, signal_name, sig, time, fs, common,
                        requested_params.get('fs'), require_fs=True,
                        rebuild_out=rebuild, cancel_token=cancel_token,
                    )

            x_values = None
            if method == 'time' and str(requested_params.get(
                'x_source', 'time',
            ) or 'time').strip().lower() == 'channel':
                sig, time, fs, x_values, common = self._with_custom_x(
                    fd, signal_name, sig, time, fs, requested_params,
                    warnings_out=warnings_out, cancel_token=cancel_token,
                )

            preprocessed = preprocess_batch_signal(
                sig,
                time,
                fs,
                requested_params,
                rpm=rpm,
                x_values=x_values,
                nonfinite_policy="preserve" if method == "time" else "reject",
            )
            sig = preprocessed.signal
            time = preprocessed.time
            fs = preprocessed.effective_fs
            rpm = preprocessed.rpm
            raise_for_issues(validate_task(
                method,
                requested_params,
                fs=fs,
                sample_count=len(sig),
                time=time,
                rpm_channel=preset.rpm_channel,
                rpm_signal=preset.rpm_signal,
                rpm_values=rpm,
            ))
            effective_params = dict(requested_params)
            effective_params['fs'] = fs
            effective_params['filter'] = dict(preprocessed.effective['filter'])
            effective_params['preprocess'] = dict(preprocessed.effective)
            _record_common_time(
                effective_params, common, 'rpm' if method == 'order_time' else 'x',
            )
            # Align RPM and preprocess on acquisition stamps. Only the analysis
            # grid used for COT, NFFT sizing and frame centres is reconstructed.
            if (rebuild and method != "time"
                    and not preprocessed.effective["sampling"]["anti_alias"]["enabled"]):
                clock = rebuild[0]
                effective_params["time_axis"] = {
                    "method": clock.method, "estimated_fs": clock.fs,
                }
                if method in ("order_time", "fft_time"):
                    time = batch_compute.rebuild_native_batch_time(
                        time, fs, resources, cancel_token=cancel_token,
                    )
            if method == 'order_time':
                if preset.rpm_signal is not None:
                    effective_params['rpm_source'] = {
                        'mode': 'channel',
                        'source_id': preset.rpm_signal[0],
                        'channel': str(preset.rpm_signal[1]),
                    }
                else:
                    effective_params['rpm_source'] = {
                        'mode': 'channel',
                        'source_id': fid,
                        'channel': str(
                            preset.rpm_channel or _guess_rpm_channel(fd)
                        ),
                    }
            warnings = list(dict.fromkeys([
                *migration_warnings,
                *preprocessed.warnings,
                *warnings_out,
            ]))

            spectro = None
            fft_df = None
            time_df = None
            if method == 'time':
                self._check_cancel(cancel_token, "compute")
                time_df = self._compute_preprocessed_time_dataframe(
                    preprocessed.pre_filter_signal,
                    sig,
                    time,
                    fs,
                    effective_params,
                )
                image_payload = ('time', time_df)
                if 'image' in effective_outputs:
                    time_series = self._build_time_series(
                        fd=fd,
                        signal_name=signal_name,
                        preprocessed=preprocessed,
                        source_label=str(fd.filename),
                        params=requested_params,
                        panel=0,
                        family_key=identity.task_id,
                    )
                    x_source = str(requested_params.get(
                        'x_source', 'time',
                    ) or 'time').strip().lower()
                    if x_source == 'channel':
                        x_channel = str(requested_params.get(
                            'x_channel', '',
                        ) or '').strip()
                        x_unit = time_series[0].x_unit if time_series else ''
                        x_label = (
                            f'{x_channel} ({x_unit})' if x_unit else x_channel
                        )
                    else:
                        x_label = 'Time (s)'
                    image_payload = ('time', self._build_time_figure_spec(
                        time_series,
                        params=requested_params,
                        x_label=x_label,
                        panel_titles=(str(fd.filename),),
                    ))
            elif method == 'fft':
                effective_nfft = self._resolve_effective_nfft(
                    method, len(sig), fs, effective_params,
                )
                effective_params['nfft_effective'] = effective_nfft
                compute_params = dict(effective_params)
                compute_params['nfft'] = effective_nfft
                compute_params['filter'] = {'enabled': False}
                orig_nfft = effective_params.get('nfft')
                if (
                    orig_nfft is None
                    or str(orig_nfft).strip().lower() in ('', 'auto', '自动')
                    or effective_params.get('nfft_mode') == 'auto'
                ):
                    compute_params['nfft_mode'] = 'auto'
                self._check_cancel(cancel_token, "compute")
                fft_df = self._compute_fft_dataframe(sig, fs, compute_params)
                facts_obj = fft_df.attrs.get('effective_facts') if hasattr(fft_df, 'attrs') else None
                if facts_obj is not None:
                    _merge_canonical_analysis_facts(effective_params, facts_obj)
                image_payload = ('fft', fft_df)
            elif method == 'fft_time':
                from .spectrogram_resources import (
                    BATCH_IMAGE_PEAK_MULTIPLE, BATCH_TABLE_PEAK_MULTIPLE,
                )

                peak_multiple = (BATCH_TABLE_PEAK_MULTIPLE if 'data' in effective_outputs
                                 else BATCH_IMAGE_PEAK_MULTIPLE)
                image_bytes = 0
                if 'image' in effective_outputs:
                    width, height = preset.outputs.resolved_image_dimensions()
                    image_bytes = width * height * 12  # Qt canvas, composited image, encode
                effective_nfft = self._resolve_effective_nfft(
                    method, len(sig), fs, effective_params,
                )
                effective_params['nfft_effective'] = effective_nfft
                compute_params = dict(effective_params)
                compute_params['nfft'] = effective_nfft
                compute_params['filter'] = {'enabled': False}
                orig_nfft = effective_params.get('nfft')
                if (
                    orig_nfft is None
                    or str(orig_nfft).strip().lower() in ('', 'auto', '自动')
                    or effective_params.get('nfft_mode') == 'auto'
                ):
                    compute_params['nfft_mode'] = 'auto'
                self._check_cancel(cancel_token, "compute")
                spectro = self._compute_fft_time_spectro(
                    sig, time, fs, compute_params, channel_name=signal_name,
                    resource_scope=resources, output_peak=(peak_multiple, image_bytes),
                    cancel_token=cancel_token,
                )
                spectro_meta = dict(getattr(spectro, 'metadata', None) or {})
                axis_warnings = tuple(spectro_meta.get('axis_warnings') or ())
                if axis_warnings:
                    warnings.extend(axis_warnings)
                if 'effective_fs' in spectro_meta:
                    effective_params['fs'] = float(spectro_meta['effective_fs'])
                if spectro_meta.get('time_axis'):
                    effective_params['time_axis'] = dict(spectro_meta['time_axis'])
                if spectro_meta.get('effective_facts'):
                    _merge_canonical_analysis_facts(
                        effective_params, spectro_meta['effective_facts'],
                    )
                    if spectro_meta.get('time_axis'):
                        effective_params['time_axis'] = dict(spectro_meta['time_axis'])
                image_payload = ('fft_time', spectro)
            else:
                if method == 'order_time':
                    # Auto NFFT is sized in the ANGLE domain, so the resolver
                    # needs the same preprocessed speed/time arrays the COT
                    # compute below consumes (GUI parity). ``warnings`` carries
                    # the audit trace when the angle-domain estimate is not
                    # available.
                    effective_nfft = self._resolve_effective_nfft(
                        method, len(sig), fs, effective_params,
                        rpm=rpm, time=time, warnings_out=warnings,
                    )
                    effective_params['nfft_effective'] = effective_nfft
                    compute_params = dict(effective_params)
                    compute_params['nfft'] = effective_nfft
                    compute_params['filter'] = {'enabled': False}
                    orig_nfft = effective_params.get('nfft')
                    if (
                        orig_nfft is None
                        or str(orig_nfft).strip().lower() in ('', 'auto', '自动')
                        or effective_params.get('nfft_mode') == 'auto'
                    ):
                        compute_params['nfft_mode'] = 'auto'
                    self._check_cancel(cancel_token, "compute")
                    spectro = self._compute_order_time_spectro(
                        sig, rpm, time, fs, compute_params,
                    )
                    order_meta = dict(getattr(spectro, 'metadata', None) or {})
                    if order_meta.get('effective_facts'):
                        for key, value in order_meta['effective_facts'].items():
                            if value is not None:
                                effective_params[key] = value
                    image_payload = ('order_time', spectro)
                else:  # pragma: no cover - guarded by _expand_tasks
                    raise ValueError(f"unsupported method: {method}")
            self._check_cancel(cancel_token, "compute")

            data_format = str(preset.outputs.data_format).lower().lstrip('.')
            data_extension = data_format if data_format == 'xlsx' else 'csv'
            image_extension = str(
                getattr(preset.outputs, 'image_format', 'png')
            ).lower().lstrip('.')
            resolution = None
            colorbar_label = None
            image_params = None
            render_options = None
            render_context = None
            unit = self._channel_unit(fd, signal_name)
            if 'image' in effective_outputs:
                migrated_params = db_reference.migrate_legacy_reference_params(
                    effective_params
                )
                facts = self._channel_reference_facts(fd, signal_name)
                resolution = db_reference.resolve_db_reference(
                    mode=migrated_params.get('db_reference_mode', 'auto'),
                    manual_value=migrated_params.get('db_reference'),
                    facts=facts,
                    user_catalog=self._db_reference_user_catalog,
                    system_catalog=self._db_reference_system_catalog,
                    prefer_channel_metadata=self._prefer_channel_metadata,
                )
                image_params = dict(migrated_params)
                image_params['db_reference'] = resolution.value
                image_params['db_reference_resolution'] = resolution
                render_db, output_scale = self._batch_output_scale(
                    method, image_params
                )
                weighting = str(image_params.get('weighting', 'None'))
                colorbar_label = db_reference.format_amplitude_label(
                    resolution,
                    weighting=weighting,
                    output_scale=output_scale,
                )
                effective_params['db_reference'] = resolution.value
                effective_params['db_reference_mode'] = migrated_params.get(
                    'db_reference_mode', 'auto',
                )
                effective_params['db_reference_source'] = resolution.source
                BatchRenderContext, BatchRenderOptions = render_backend_types

                width, height = preset.outputs.resolved_image_dimensions()
                render_options = BatchRenderOptions(
                    width_px=width,
                    height_px=height,
                    dpi=int(preset.outputs.image_dpi),
                    format=image_extension,
                    background=str(preset.outputs.image_background),
                    line_width=float(preset.outputs.image_line_width),
                )
                render_context = BatchRenderContext(
                    source_display_name=str(fd.filename),
                    group=identity.group_identity,
                    channel=signal_name,
                    unit=str(unit),
                    method=method,
                    task_id=identity.task_id,
                    effective_facts=effective_params,
                )

            # Resolved after the image decision on purpose: a slice workbook
            # must quote the dB reference and the effective facts the *page*
            # was drawn with, so both read them from the same locals rather
            # than resolving a second time (design §6.2 / acceptance 11).
            export_frame_factory = None
            if preset.outputs.export_data:
                # Preserve the matrix-first image-only path.
                if time_df is not None:
                    export_frame_factory = lambda frame=time_df: frame
                elif fft_df is not None:
                    export_frame_factory = lambda: image_payload[1]
                else:
                    export_frame_factory = self._slice_workbook_factory(
                        spectro,
                        method=method,
                        params=(
                            image_params if image_params is not None
                            else effective_params
                        ),
                        fact_params=effective_params,
                        data_extension=data_extension,
                        resolution=resolution,
                        fd=fd,
                        signal_name=signal_name,
                        unit=unit,
                        warnings_out=warnings,
                        owns_clamp_warning=image_params is None,
                    ) or spectro.to_long_dataframe
            # The holder transfers sole ownership of the export payload to the
            # data writer. Clearing the local reference ensures a heatmap long
            # table is collectible before a 4K/vector render allocates its
            # figure/RGBA buffers; image_payload keeps only the matrix result.
            # A slice workbook is a few hundred rows and does not need that,
            # but it travels the same way so there is only one shape of
            # write/retry path to reason about.
            export_frame_holder = (
                [export_frame_factory()]
                if export_frame_factory is not None else []
            )

            while True:
                attempt_warnings = []
                writers = {}
                if export_frame_holder:
                    def write_data(path, holder=export_frame_holder):
                        payload = holder.pop()
                        try:
                            self._check_cancel(cancel_token, "data write")
                            result = (
                                self._write_workbook(payload, path)
                                if isinstance(payload, dict)
                                else self._write_dataframe(payload, path)
                            )
                            self._check_cancel(cancel_token, "data write")
                            return result
                        finally:
                            del payload
                            holder.clear()

                    writers[data_extension] = write_data
                if image_params is not None:
                    def write_image(path):
                        self._check_cancel(cancel_token, "image render/write")
                        result = self._write_image(
                            image_payload,
                            path,
                            params=image_params,
                            options=render_options,
                            context=render_context,
                            warnings_out=attempt_warnings,
                        )
                        self._check_cancel(cancel_token, "image render/write")
                        return result

                    writers[image_extension] = write_image
                try:
                    published = atomic_write_set(reservation, writers)
                    warnings.extend(attempt_warnings)
                    break
                except OutputPublishRace:
                    if conflict_policy != 'auto_number':
                        raise
                    self._check_cancel(
                        cancel_token, "output reservation retry",
                    )
                    reservation = reserve_output_paths(
                        output_dir,
                        identity.stem,
                        output_extensions,
                        conflict_policy='auto_number',
                    )
                    reservation.before_publish = lambda: self._check_cancel(
                        cancel_token, "artifact publish",
                    )
                    if export_frame_factory is not None:
                        export_frame_holder.append(export_frame_factory())

            data_path = (
                published.get(data_extension)
                if 'data' in effective_outputs else None
            )
            image_path = (
                published.get(image_extension)
                if 'image' in effective_outputs else None
            )
            published_facts = {}
            if data_path is not None:
                data_stat = Path(data_path).stat()
                published_facts['data'] = {
                    'kind': 'data',
                    'path': str(Path(data_path).resolve(strict=False)),
                    'format': data_extension,
                    'size': int(data_stat.st_size),
                }
            if image_path is not None:
                image_stat = Path(image_path).stat()
                width, height = preset.outputs.resolved_image_dimensions()
                published_facts['image'] = {
                    'kind': 'image',
                    'path': str(Path(image_path).resolve(strict=False)),
                    'format': image_extension,
                    'size': int(image_stat.st_size),
                    'width': width,
                    'height': height,
                    'dpi': int(preset.outputs.image_dpi),
                }
            return BatchItemResult(
                method=method,
                file_id=fid,
                file_name=fd.filename,
                signal=signal_name,
                status='done',
                data_path=str(data_path) if data_path else None,
                image_path=str(image_path) if image_path else None,
                colorbar_label=colorbar_label,
                db_reference_value=(
                    resolution.value if resolution is not None else None
                ),
                db_reference_source=(
                    resolution.source if resolution is not None else None
                ),
                task_id=identity.task_id,
                source_identity=identity.source_identity,
                group_identity=identity.group_identity,
                effective_params=effective_params,
                warnings=(
                    [*warnings, degraded_reason]
                    if degraded_reason else warnings
                ),
                requested_outputs=dict(requested_outputs),
                effective_outputs=dict(effective_outputs),
                degraded_reason=degraded_reason,
                artifact_facts=published_facts,
            )
        finally:
            try:
                resources.close()
            finally:
                reservation.release()

    def _slice_workbook_factory(
        self,
        spectro,
        *,
        method: str,
        params: Mapping[str, Any],
        fact_params: Mapping[str, Any],
        data_extension: str,
        resolution,
        fd,
        signal_name: str,
        unit: str,
        warnings_out: list,
        owns_clamp_warning: bool = False,
    ):
        """A sheet-dict producer for the slice workbook, or ``None``.

        ``None`` means "keep exporting the historical long table". Three ways
        to get there, all of them deliberate:

        * the preset enables no slice -- then the data file must stay
          byte-identical to what the same preset produced before this feature
          existed (design D21, acceptance 12);
        * the requested format is csv, which cannot carry two sheets
          (design D22) -- a warning says so;
        * the optional Qt renderer is not installed, so no curve was drawn and
          there is nothing for the table to have to match.

        The returned callable is the *only* producer: it is called once up
        front and again by the ``OutputPublishRace`` retry, exactly like the
        long-table factory it replaces.

        ``owns_clamp_warning`` is set when this run writes no image. Design
        §4.5 gave the out-of-range warning to ``build_heatmap``, which is
        silent on a data-only run -- and that is exactly the run where nobody
        sees the chart's own annotation, so the clamp would reach the manifest
        through no channel at all. The chart still owns it whenever one is
        drawn, so the two paths can never both report the same clamp.
        """
        raw_slice = params.get('slice') if isinstance(params, Mapping) else None
        if not isinstance(raw_slice, Mapping) or not raw_slice.get('enabled', False):
            # Normalization keeps slice only when enabled; do not import the Qt renderer.
            return None
        contract = _load_slice_render_contract()
        if contract is None:
            return None
        plan = contract.plan_heatmap_slice(spectro.x, spectro.y, params)
        if not plan.enabled:
            return None
        if data_extension != 'xlsx':
            if _SLICE_CSV_FALLBACK_WARNING not in warnings_out:
                warnings_out.append(_SLICE_CSV_FALLBACK_WARNING)
            return None
        if owns_clamp_warning:
            axis_values = spectro.x if plan.axis == 'time' else spectro.y
            axis_name = (
                spectro.x_name if plan.axis == 'time' else spectro.y_name
            )
            clamp = contract.slice_clamp_warning(
                plan,
                float(np.nanmin(axis_values)),
                float(np.nanmax(axis_values)),
                _slice_axis_labels(axis_name)[3],
            )
            if clamp is not None and clamp not in warnings_out:
                warnings_out.append(clamp)

        render_db = bool(contract.render_in_db(method, params))
        reference = None
        amplitude_label = contract.linear_amplitude_label(unit)
        if render_db:
            if resolution is None:
                # Data-only run: no image block resolved one, so repeat its
                # exact call (real channel facts + the injected catalogs)
                # rather than the renderer's facts-free fallback.
                migrated = db_reference.migrate_legacy_reference_params(params)
                resolution = db_reference.resolve_db_reference(
                    mode=migrated.get('db_reference_mode', 'auto'),
                    manual_value=migrated.get('db_reference'),
                    facts=self._channel_reference_facts(fd, signal_name),
                    user_catalog=self._db_reference_user_catalog,
                    system_catalog=self._db_reference_system_catalog,
                    prefer_channel_metadata=self._prefer_channel_metadata,
                )
            reference = float(resolution.value)
            amplitude_label = db_reference.format_amplitude_label(
                resolution,
                weighting=str(params.get('weighting', 'None')),
                output_scale='db',
            )

        facts = contract.effective_fact_items(fact_params, params)
        method_label = contract.method_labels.get(method, method)
        source = str(fd.filename)

        def build_sheets():
            return spectro.to_slice_sheets(
                plan,
                render_db=render_db,
                reference=reference,
                amplitude_label=amplitude_label,
                facts=facts,
                source=source,
                channel=signal_name,
                unit=unit,
                method=method_label,
            )

        return build_sheets

    @staticmethod
    def _channel_unit(fd, channel: str) -> str:
        channel_meta = (
            (getattr(fd, 'channel_metadata', None) or {}).get(channel, {}) or {}
        )
        return str(
            channel_meta.get('unit')
            or (getattr(fd, 'channel_units', None) or {}).get(channel, '')
            or ''
        )

    def _build_time_series(
        self,
        *,
        fd,
        signal_name: str,
        preprocessed: BatchPreprocessResult,
        source_label: str,
        params: Mapping[str, Any],
        panel: int,
        family_key: str = '',
    ) -> tuple[BatchSeries, ...]:
        from .batch_render import BatchSeries

        x_source = str(params.get('x_source', 'time') or 'time').strip().lower()
        if x_source == 'channel':
            x_channel = str(params.get('x_channel', '') or '').strip()
            x_column = self._bound_signal_name(None, x_channel, fd=fd) or x_channel
            if not self._source_has_channel(fd, x_column):
                raise ValueError(f"missing X channel: {x_channel}")
            if preprocessed.x_values is None:
                raise ValueError(f"X channel was not aligned: {x_channel}")
            x = preprocessed.x_values
            x_unit = self._channel_unit(fd, x_column)
        else:
            x = preprocessed.time
            x_unit = 's'

        unit = self._channel_unit(fd, signal_name)
        source = str(source_label or '').strip()
        base_label = f'{source} / {signal_name}' if source else signal_name
        filter_state = params.get('filter') or {}
        filter_enabled = bool(filter_state.get('enabled', False))
        if not filter_enabled:
            return (BatchSeries(
                x=x,
                y=preprocessed.signal,
                label=base_label,
                unit=unit,
                x_unit=x_unit,
                linestyle='-',
                panel=panel,
                family_key=family_key,
                series_key=f'{family_key}:value',
                variant='value',
            ),)

        show_original = bool(filter_state.get('show_original', True))
        show_filtered = bool(filter_state.get('show_filtered', True))
        if not show_original and not show_filtered:
            raise ValueError(
                "时域导出至少需要原始或滤波后一项"
            )
        show_both = show_original and show_filtered
        series = []
        if show_original:
            series.append(BatchSeries(
                x=x,
                y=preprocessed.pre_filter_signal,
                label=(f'{base_label} · original' if show_both else base_label),
                unit=unit,
                x_unit=x_unit,
                linestyle='-',
                panel=panel,
                family_key=family_key,
                series_key=f'{family_key}:original',
                variant='original',
            ))
        if show_filtered:
            series.append(BatchSeries(
                x=x,
                y=preprocessed.signal,
                label=(f'{base_label} · filtered' if show_both else base_label),
                unit=unit,
                x_unit=x_unit,
                linestyle='--',
                panel=panel,
                family_key=family_key,
                series_key=f'{family_key}:filtered',
                variant='filtered',
            ))
        return tuple(series)

    @staticmethod
    def _build_time_figure_spec(
        series: Sequence[BatchSeries],
        *,
        params: Mapping[str, Any],
        x_label: str,
        panel_titles: Sequence[str] = (),
    ) -> BatchTimeFigureSpec:
        from .batch_render import BatchTimeFigureSpec

        x_source = str(params.get('x_source', 'time') or 'time').strip().lower()
        x_origin = (
            'absolute'
            if x_source == 'channel'
            else str(params.get('x_origin', 'zero') or 'zero').strip().lower()
        )
        from .batch_statistics import StatisticSeriesInput, plan_chart_statistics
        stats_plan = plan_chart_statistics(
            tuple(StatisticSeriesInput(
                x=item.x, y=item.y, series_key=item.series_key,
                family_key=item.family_key, label=item.label,
                variant=item.variant, panel=item.panel,
            ) for item in series),
            dict(params).get('chart_statistics') or {},
            x_source=x_source,
            x_origin=x_origin,
        )
        return BatchTimeFigureSpec(
            series=tuple(series),
            layout=str(
                params.get('render_layout', 'overlay') or 'overlay'
            ).strip().lower(),
            x_source=x_source,
            x_origin=x_origin,
            x_label=str(x_label),
            panel_titles=tuple(panel_titles),
            statistics=stats_plan.rows,
            diagnostics=stats_plan.diagnostics,
        )

    @staticmethod
    def _build_task_identity(fd, *, file_id, channel, method, params):
        """Use adapter group identity even when display suffixes collide."""

        metadata = getattr(fd, 'source_metadata', {}) or {}
        group_id = metadata.get('group_id')
        if group_id not in (None, ''):
            source = SimpleNamespace(
                filepath=fd.filepath,
                label_suffix=str(group_id),
                source_metadata={'group_identity': str(group_id)},
            )
        else:
            source = fd
        return build_task_output_identity(
            source,
            file_id=file_id,
            channel=channel,
            method=method,
            params=params,
        )

    def _build_unresolved_task_identity(
        self,
        source_key,
        *,
        channel,
        method,
        params,
        group_identity=None,
    ):
        physical_key = self._physical_for_source(source_key)
        source_path = (
            self._physical_paths.get(physical_key, physical_key)
            if physical_key is not None else None
        )
        if group_identity in (None, ''):
            group_identity = self._source_group_identity_hints.get(source_key)
        if group_identity in (None, ''):
            group_identity = f'unresolved-source:{source_key}'
        source = SimpleNamespace(
            filepath=source_path,
            label_suffix=str(group_identity),
            source_metadata={
                'group_identity': str(group_identity),
            },
        )
        return build_task_output_identity(
            source,
            file_id=source_key,
            channel=channel,
            method=method,
            params=params,
        )

    def _resume_item(
        self,
        preset,
        source_key,
        signal_name,
        manifest,
        recipe_id,
        requested_params,
        *,
        cancel_token=None,
    ):
        """Return a checksum-proven resumed item without resolving the source."""

        candidates = [
            entry for entry in manifest.get('entries', [])
            if (
                entry.get('source_id') == source_key
                and entry.get('channel') == signal_name
                and entry.get('method') == preset.method
                and entry.get('status') in {'done', 'resumed'}
            )
        ]
        if not candidates:
            return None

        fd = self._known_file_data(source_key)
        physical_key = self._physical_for_source(source_key)
        source_path = (
            getattr(fd, 'filepath', None) if fd is not None else None
        )
        if source_path in (None, '') and physical_key is not None:
            source_path = self._physical_paths.get(physical_key, physical_key)

        for candidate in candidates:
            source = candidate.get('source') or {}
            if fd is not None:
                identity = self._build_task_identity(
                    fd,
                    file_id=source_key,
                    channel=signal_name,
                    method=preset.method,
                    params=requested_params,
                )
            elif source_path not in (None, ''):
                group_identity = str(
                    source.get('group_identity') or 'default'
                )
                unresolved = SimpleNamespace(
                    filepath=source_path,
                    label_suffix=group_identity,
                    source_metadata={'group_identity': group_identity},
                )
                identity = build_task_output_identity(
                    unresolved,
                    file_id=source_key,
                    channel=signal_name,
                    method=preset.method,
                    params=requested_params,
                )
            else:
                continue
            current_source = self._task_source_facts(
                source_key, fd, path=source_path, preset=preset,
                channels=_task_channels(signal_name),
                source_identity=identity.source_identity, verify=True,
            )
            matched = _resume_if_auto_nfft_current(
                find_resumable_entry(
                    manifest,
                    recipe_fingerprint=recipe_id,
                    task_id=identity.task_id,
                    source_id=source_key,
                    source_identity=identity.source_identity,
                    source_stat=current_source,
                    required_artifacts=self._required_artifacts(preset.outputs),
                    cancel_token=cancel_token,
                    requested_params=requested_params,
                    method=preset.method,
                ),
                requested_params=requested_params,
                method=preset.method,
            )
            if matched is None:
                continue
            artifacts = dict(matched.get('artifacts') or {})
            data = artifacts.get('data') or {}
            image = artifacts.get('image') or {}
            item = BatchItemResult(
                method=preset.method,
                file_id=source_key,
                file_name=str(
                    source.get('display_name')
                    or getattr(fd, 'filename', source_key)
                ),
                signal=signal_name,
                status='resumed',
                data_path=data.get('path'),
                image_path=image.get('path'),
                message='manifest-proven resume',
                task_id=identity.task_id,
                source_identity=identity.source_identity,
                group_identity=identity.group_identity,
                effective_params=dict(matched.get('effective_facts') or {}),
                warnings=list(matched.get('warnings') or []),
                requested_outputs=dict(
                    matched.get('requested_outputs')
                    or self._required_artifacts(preset.outputs)
                ),
                effective_outputs=dict(
                    matched.get('effective_outputs')
                    or self._required_artifacts(preset.outputs)
                ),
                degraded_reason=str(matched.get('degraded_reason') or ''),
                artifact_facts=artifacts,
            )
            return item, matched
        return None

    # ---- batch_compute compatibility aliases -----------------------------
    # These 24 names moved to batch_compute.py as module-level functions
    # (D2). The aliases below exist ONLY so existing test/tool references to
    # BatchRunner._xxx keep working; new code should import batch_compute
    # directly instead of going through BatchRunner.
    _channel_reference_facts = staticmethod(batch_compute.channel_reference_facts)
    _batch_output_scale = staticmethod(batch_compute.batch_output_scale)
    _image_reference_resolution = staticmethod(batch_compute.image_reference_resolution)
    _check_cancel = staticmethod(batch_compute.check_cancel)
    _apply_time_range = staticmethod(batch_compute.apply_time_range)
    _suggest_fs_from_time_axis = staticmethod(batch_compute.suggest_fs_from_time_axis)
    _uniform_time_axis_for_spectrogram = staticmethod(batch_compute.uniform_time_axis_for_spectrogram)
    _time_axis_or_fallback = staticmethod(batch_compute.time_axis_or_fallback)
    _filter_state = staticmethod(batch_compute.filter_state)
    _filter_enabled = staticmethod(batch_compute.filter_enabled)
    _filter_spec_from_params = staticmethod(batch_compute.filter_spec_from_params)
    _apply_filter_if_enabled = staticmethod(batch_compute.apply_filter_if_enabled)
    _compute_time_dataframe = staticmethod(batch_compute.compute_time_dataframe)
    _compute_preprocessed_time_dataframe = staticmethod(batch_compute.compute_preprocessed_time_dataframe)
    _compute_fft_dataframe = staticmethod(batch_compute.compute_fft_dataframe)
    _convert_fft_amplitude_definition = staticmethod(batch_compute.convert_fft_amplitude_definition)
    _avg_overlap_fraction = staticmethod(batch_compute.avg_overlap_fraction)
    _resolve_fft_nfft = staticmethod(batch_compute.resolve_fft_nfft)
    _resolve_effective_nfft = staticmethod(batch_compute.resolve_effective_nfft)
    _compute_order_time_spectro = staticmethod(batch_compute.compute_order_time_spectro)
    _compute_order_time_dataframe = staticmethod(batch_compute.compute_order_time_dataframe)
    _compute_fft_time_spectro = staticmethod(batch_compute.compute_fft_time_spectro)
    _compute_fft_time_dataframe = staticmethod(batch_compute.compute_fft_time_dataframe)
    _strict_finite_time_axis = staticmethod(batch_compute.strict_finite_time_axis)

    def _source_has_channel(self, fd, name) -> bool:
        from .io.signal_access import channel_in_source
        return channel_in_source(fd, name)

    def _task_channel_arrays(self, fd, name, fs_raw, *, require_fs=True, time_range=None,
                             neighbor_halo=0, rebuild_out=None, cancel_token=None):
        """Return ``(values, time, fs)`` for one channel.

        Independent clocks use the selected records, including time-shifted
        channels on a legacy table. RPM, Custom-X and raw exports can read
        the original timestamps without requiring a sample rate.
        """
        from .io.signal_access import (
            SignalAccessError, TimeSpan, channel_time_values, has_independent_time, read_signal,
        )
        from .signal.numeric_precision import integers_exact_in_float64

        try:
            if has_independent_time(fd, name):
                # Preserve the full companion clock on a legacy table. Its
                # target can itself still be an untrimmed table column.
                select = require_fs or getattr(fd, "is_native", False)
                span = TimeSpan(*time_range) if select and time_range is not None else None
                series = read_signal(fd, name, span=span, neighbor_halo=neighbor_halo,
                                     contiguous_only=require_fs)
                time, values = series.time, series.values
                native_fs = series.sampling.fs_hz if series.sampling.status == "known" else None
                if require_fs:
                    # An explicit rate overrides the number, not continuity or
                    # sample validity. Never let it bridge a recording gap.
                    from .analysis_signal_prepare import native_analysis_clock, native_sample_error
                    check = partial(self._check_cancel, cancel_token, "preprocess")
                    clock = native_analysis_clock(series, cancel_check=check)
                    issue = clock.reason or native_sample_error(series, cancel_check=check)
                    if issue:
                        raise ValueError(f"通道 {name!r} {issue}")
                    native_fs = clock.fs
                    if (fs_raw in (None, "") and rebuild_out is not None
                            and clock.method == "record_mean_rebuild"):
                        rebuild_out.append(clock)
                elif not integers_exact_in_float64(values):
                    raise ValueError(f"通道 {name!r} 整数样本不能精确表示为 float64，未启动计算")
                elif series.validity is not None and np.any(series.validity):
                    values = np.array(values, dtype=float, copy=True)
                    values[series.validity] = np.nan
            else:
                time, values, native_fs = channel_time_values(fd, name)
        except SignalAccessError as exc:
            raise ValueError(str(exc)) from exc
        signal = np.asarray(values, dtype=float)
        time_axis = None if time is None else np.asarray(time, dtype=float)
        if fs_raw in (None, ""):
            if native_fs is None:
                if require_fs:
                    raise ValueError(
                        f"通道 {name!r} 采样率未知，不能用文件级采样率代替"
                    )
                fs = None
            else:
                fs = float(native_fs)
        else:
            fs = float(fs_raw)
        return signal, time_axis, fs

    def _rpm_values(
        self,
        fd,
        preset,
        *,
        target_source_id=None,
        target_channel=None,
        warnings_out: list[str] | None = None,
        time_range=None,
        trim_out: list[CommonTimeSpan] | None = None,
        target_time=None,
    ):
        """Return the speed on the target's samples.

        With ``trim_out``, the speed may cover only the period both channels
        recorded; that period is appended there and the caller crops the
        target to it. Without it, any missing speed coverage is an error.
        """
        from .io.signal_access import has_independent_time

        if preset.rpm_signal is not None:
            rpm_source_id, rpm_ch = preset.rpm_signal
            if target_source_id is None:
                target_source_id = (
                    preset.signal[0]
                    if preset.signal is not None
                    else (getattr(fd, 'source_metadata', {}) or {}).get(
                        'source_id', getattr(fd, 'filepath', 'target'),
                    )
                )
            if rpm_source_id == target_source_id:
                rpm_fd = fd
            else:
                _rpm_id, rpm_fd = self._resolve_task_file(rpm_source_id)
            if isinstance(rpm_fd, _LoadFailure) or not self._source_has_channel(rpm_fd, rpm_ch):
                detail = (
                    rpm_fd.error if isinstance(rpm_fd, _LoadFailure)
                    else f"missing channel {rpm_ch!r}"
                )
                raise ValueError(
                    "cross-source RPM resolution failed "
                    f"(target source {target_source_id!r}, "
                    f"rpm source {rpm_source_id!r}): {detail}"
                )
            factor = float(preset.params.get('rpm_factor', 1.0))
            rpm, rpm_time, _rpm_fs = self._task_channel_arrays(
                rpm_fd, rpm_ch, None, require_fs=False, time_range=time_range, neighbor_halo=1,
            )
            if rpm_source_id == target_source_id and not (
                has_independent_time(fd, rpm_ch)
                or (target_channel and has_independent_time(fd, target_channel))
            ):
                return rpm * factor

            if target_time is None and target_channel:
                _target_values, target_time, _target_fs = self._task_channel_arrays(
                    fd, target_channel, None, require_fs=False, time_range=time_range,
                )
            elif target_time is None:
                target_time = fd.time_array
            unit = str((getattr(rpm_fd, "channel_units", None) or {}).get(rpm_ch, "") or "")
            if trim_out is not None:
                common = self._common_time(
                    fd, target_channel, target_time, rpm_fd, rpm_ch, rpm_time,
                    label="转速", time_range=time_range, warnings_out=warnings_out,
                )
                if common is not None:
                    trim_out.append(common)
                    target_time = target_time[common.start:common.stop]
            return self._aligned_rpm(
                target_time, rpm, rpm_time, factor,
                unit=unit,
                channel=rpm_ch,
                target_source_id=target_source_id,
                rpm_source_id=rpm_source_id,
            )
        rpm_channel = preset.rpm_channel
        if not rpm_channel:
            rpm_channel = _guess_rpm_channel(fd)
            if rpm_channel and warnings_out is not None:
                warnings_out.append(
                    f"未指定转速通道，已按名称匹配使用 {rpm_channel} —— 请确认"
                )
        else:
            rpm_channel = self._bound_signal_name(None, rpm_channel, fd=fd) or ""
        if not rpm_channel or not self._source_has_channel(fd, rpm_channel):
            raise ValueError("rpm channel is required for order batch analysis")
        factor = float(preset.params.get('rpm_factor', 1.0))
        rpm, rpm_time, _rpm_fs = self._task_channel_arrays(
            fd, rpm_channel, None, require_fs=False, time_range=time_range, neighbor_halo=1,
        )
        if target_channel and rpm_time is not None:
            if target_time is None:
                _target_values, target_time, _target_fs = self._task_channel_arrays(
                    fd, target_channel, None, require_fs=False, time_range=time_range,
                )
            unit = str((getattr(fd, "channel_units", None) or {}).get(rpm_channel, "") or "")
            source_id = target_source_id or getattr(fd, "source_id", None) or ""
            if trim_out is not None:
                common = self._common_time(
                    fd, target_channel, target_time, fd, rpm_channel, rpm_time,
                    label="转速", time_range=time_range, warnings_out=warnings_out,
                )
                if common is not None:
                    trim_out.append(common)
                    target_time = target_time[common.start:common.stop]
            return self._aligned_rpm(
                target_time, rpm, rpm_time, factor,
                unit=unit,
                channel=rpm_channel,
                target_source_id=source_id,
                rpm_source_id=source_id,
            )
        return np.asarray(rpm, dtype=float) * factor

    def _with_custom_x(
        self, fd, signal_name, sig, time, fs, params, *, warnings_out, cancel_token=None,
    ):
        """Return ``(sig, time, fs, x_values, common)`` on one shared period."""
        from .analysis_signal_prepare import align_companion_clock

        x_channel = str(params.get('x_channel', '') or '').strip()
        x_column = self._bound_signal_name(None, x_channel, fd=fd)
        if not x_column or not self._source_has_channel(fd, x_column):
            raise ValueError(f"missing X channel: {x_channel}")
        time_range = params.get("time_range")
        x_values, x_time, _x_fs = self._task_channel_arrays(
            fd, x_column, None, require_fs=False, time_range=time_range,
        )
        if x_time is None:
            return sig, time, fs, x_values, None
        if time_range is not None and not (
            _same_clock(x_time, time) or _clock_covers(x_time, time)
        ):
            # A range edge falls between two X samples. The recorded neighbours
            # outside the range bracket it; they are not an extrapolation.
            x_values, x_time, _x_fs = self._task_channel_arrays(
                fd, x_column, None, require_fs=False, time_range=time_range, neighbor_halo=1,
            )
        common = self._common_time(
            fd, signal_name, time, fd, x_column, x_time,
            label="自定义横坐标", time_range=time_range, warnings_out=warnings_out,
        )
        if common is not None:
            sig, time, fs = self._crop_to_common_time(
                fd, signal_name, sig, time, fs, common, params.get('fs'),
                require_fs=time_request_needs_rate(params), cancel_token=cancel_token,
            )
        return sig, time, fs, align_companion_clock(time, x_values, x_time), common

    @staticmethod
    def _common_time(
        fd, channel, time, companion_fd, companion, companion_time, *,
        label, time_range, warnings_out,
    ):
        """Return the period to compute on, or ``None`` to keep every sample.

        ``None`` also covers clocks that are not usable: the strict alignment
        that follows owns those reasons, so they never read as a missing overlap.
        """
        from .analysis_signal_prepare import common_time_span
        from .batch_export_size import source_size_facts
        from .io.signal_access import has_shifted_clock

        if time is None or companion_time is None:
            return None
        signal = np.asarray(time, dtype=float)
        clock = np.asarray(companion_time, dtype=float)
        shifted = has_shifted_clock(fd, channel) or has_shifted_clock(companion_fd, companion)
        # A ranged read outside the companion's recording keeps one sample.
        single = clock.size == 1 and time_range is not None
        common = None
        if not single:
            try:
                common = common_time_span(signal, clock, requested_range=time_range)
            except ValueError:
                return None
            if _clock_covers(clock, signal):
                return None
            if common is not None and (common.start, common.stop) == (0, signal.size):
                return None
        if common is None:
            if time_range is not None:
                signal = signal[(signal >= time_range[0]) & (signal <= time_range[1])]
                if signal.size < 2:
                    return None
            facts = source_size_facts(companion_fd, companion)
            if facts['sample_count'] < 2:
                return None
            ends = (
                f"信号 {signal[0]:.3f}–{signal[-1]:.3f} s，"
                f"{label} {facts['time_start']:.3f}–{facts['time_end']:.3f} s"
            )
            if shifted:
                raise ValueError(f"时间平移后信号与{label}没有重叠时段：{ends}。请减小平移量")
            raise ValueError(f"信号与{label}的记录时间不重叠，没有共同时段可计算：{ends}")
        if warnings_out is not None and common.trimmed and (shifted or common.notable):
            scope = "信号全长" if time_range is None else "所选范围内信号"
            used = (
                f"{common.span[0]:.3f}–{common.span[1]:.3f} s 计算"
                f"（{scope} {common.requested[0]:.3f}–{common.requested[1]:.3f} s）"
            )
            warnings_out.append(
                f"时间平移后信号与{label}只部分重叠，已按重叠时段 {used}" if shifted
                else f"{label}只记录了信号的一部分时间，已按共同时段 {used}"
            )
        return common

    def _crop_to_common_time(
        self, fd, name, sig, time, fs, common, fs_raw, *,
        require_fs, rebuild_out=None, cancel_token=None,
    ):
        """Crop the signal exactly as if the user had selected this period."""
        from .io.signal_access import has_independent_time

        if not (require_fs and has_independent_time(fd, name)):
            kept = slice(common.start, common.stop)
            return sig[kept], time[kept], fs
        # The sample rate belongs to the samples that remain. Grade the actual
        # period again before filtering, NFFT sizing, or COT use it.
        if rebuild_out is not None:
            rebuild_out.clear()
        return self._task_channel_arrays(
            fd, name, fs_raw, time_range=common.span,
            rebuild_out=rebuild_out, cancel_token=cancel_token,
        )

    def _aligned_rpm(
        self, target_time, rpm, rpm_time, factor, *,
        unit, channel, target_source_id, rpm_source_id,
    ):
        from .analysis_signal_prepare import prepare_order_speed
        prepared = prepare_order_speed(
            target_time, rpm, rpm_time,
            rpm_factor=factor,
            rpm_unit=unit,
            rpm_source=(rpm_source_id, channel),
            require_full_coverage=True,
        )
        if prepared.status != "ready" or prepared.values is None:
            raise ValueError(
                "RPM timebase incompatible "
                f"(target source {target_source_id!r}, "
                f"rpm source {rpm_source_id!r}): {prepared.reason}"
            )
        return np.asarray(prepared.values, dtype=float)

    # ---- batch_output compatibility aliases -------------------------------
    # These three byte-output writers moved to batch_output.py as
    # module-level functions (D3). ``_write_image`` carries no row-limit
    # dependency, so it is a plain alias. ``_write_dataframe`` /
    # ``_write_workbook`` are thin forwarders instead of plain aliases: they
    # read ``_XLSX_MAX_DATA_ROWS`` from THIS module's globals at call time
    # and pass it in explicitly, so
    # ``monkeypatch.setattr(mf4_analyzer.batch, "_XLSX_MAX_DATA_ROWS", ...)``
    # (tests/test_batch_output.py) still reaches the write -- a plain
    # ``staticmethod(batch_output.write_dataframe)`` alias would instead read
    # ``batch_output``'s own copy of the constant and silently ignore the
    # patch. New code should import batch_output directly instead of going
    # through BatchRunner.
    _write_image = staticmethod(batch_output.write_image)

    @staticmethod
    def _write_dataframe(df, path):
        return batch_output.write_dataframe(
            df, path, max_data_rows=_XLSX_MAX_DATA_ROWS,
        )

    @staticmethod
    def _write_workbook(sheets: "dict[str, pd.DataFrame]", path):
        return batch_output.write_workbook(
            sheets, path, max_data_rows=_XLSX_MAX_DATA_ROWS,
        )
