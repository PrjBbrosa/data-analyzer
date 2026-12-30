"""Pure-Python source adapter registry shared by import and batch workflows.

The registry is deliberately free of Qt.  It is the single declaration of
which source extensions the Analyzer understands and normalizes the three
return shapes exposed by :class:`~mf4_analyzer.io.loader.DataLoader`:

``(data, channels, units)``
    Standard single-source tabular/measurement loaders.
``(data, channels, units, fs, source_metadata)``
    Single-source loaders that carry an explicit sample rate or source facts.
``list[dict]``
    Measurement containers with multiple logical groups.

``probe_cost`` is intentionally honest.  MDF has a metadata-only probe; the
other existing parsers need to read/decode their source and are labelled
``"full"`` until a format-specific lightweight probe exists.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Mapping

import numpy as np

from .can_binding import CanDecodeBinding, resolve_can_binding
from .can_columns import file_fingerprint
from .channel_frame import (
    frame_column_names,
    frame_get_column,
    frame_row_count,
    is_tabular_frame,
)
from .file_data import FileData, _TIME_NAMES
from .native_signal_store import NativeSignalStore, SourceClosedError
from .import_process import ImportProcessError, run_import
from . import loader as _loader
from .loader import (
    AUDIO_VIDEO_EXTS,
    DataLoader,
    _is_mdf_time_master,
    assign_mf4_public_signal_names,
    unique_mdf_channel_locations,
)

if TYPE_CHECKING:
    from .blf_format import BlfDbcProbe


class UnsupportedSourceFormatError(ValueError):
    """Raised when no registered adapter owns a path's extension."""


class SourceUnavailableError(RuntimeError):
    """Raised when dependencies or caller-supplied context are incomplete."""


class SourceIdentityError(RuntimeError):
    """Raised when a loader returns colliding logical group identities."""


OPEN_EXTENSION_MANAGER_ACTION = "open_extension_manager"
OPEN_EXTENSION_MANAGER_LABEL = "打开扩展管理"
_ADAPTER_EXTENSION_COMPONENT = {"media": "media", "mat": "matlab"}
_COMPONENT_DISPLAY_NAME = {"media": "音视频", "matlab": "MATLAB"}

_EXTENSION_RUNTIME = None


def bind_extension_runtime(snapshot) -> None:
    """Attach the process runtime snapshot.  Adapters consume it; they do not manage directories."""

    global _EXTENSION_RUNTIME
    _EXTENSION_RUNTIME = snapshot


def current_extension_runtime():
    return _EXTENSION_RUNTIME


@dataclass(frozen=True)
class AdapterAvailability:
    """Current readiness of one adapter for an optional execution context."""

    status: str
    reason: str = ""
    missing_packages: tuple[str, ...] = ()
    missing_context: tuple[str, ...] = ()
    component: str = ""
    component_status: str = ""
    reason_code: str = ""
    action: str = ""
    action_label: str = ""

    def __post_init__(self) -> None:
        if self.status not in {"ready", "limited", "unavailable"}:
            raise ValueError(f"unknown adapter availability status: {self.status}")

    @property
    def is_ready(self) -> bool:
        return self.status == "ready"

    @property
    def is_available(self) -> bool:
        return self.status != "unavailable"


@dataclass(frozen=True)
class SourceDescriptor:
    """Lightweight logical-source facts; never owns samples or a DataFrame."""

    source_id: str
    source_path: str
    group_id: str
    display_name: str
    channel_names: tuple[str, ...]
    units: Mapping[str, str | None]
    fs: float | None
    metadata: Mapping[str, object]


@dataclass(frozen=True)
class LoadedSource:
    """A fully loaded logical source plus the identity used during probe."""

    source_id: str
    source_path: str
    group_id: str
    display_name: str
    file_data: FileData
    metadata: Mapping[str, object]


def _package_available(package: str) -> bool:
    try:
        return importlib.util.find_spec(package) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _runtime_mode(snapshot=None) -> str:
    from mf4_analyzer.extensions.runtime import detect_runtime_mode

    current = snapshot if snapshot is not None else _EXTENSION_RUNTIME
    if current is not None:
        return str(current.mode)
    return detect_runtime_mode()


def _map_extension_component(adapter_key: str, availability) -> AdapterAvailability:
    from mf4_analyzer.extensions.runtime import (
        STATUS_CORRUPT,
        STATUS_INCOMPATIBLE,
        STATUS_NOT_INSTALLED,
        STATUS_READY,
        STATUS_REPAIR_REQUIRED,
        STATUS_REVOKED,
    )

    display = _COMPONENT_DISPLAY_NAME.get(availability.component, availability.component)
    fields = {
        "component": availability.component,
        "component_status": availability.status,
        "reason_code": str(availability.reason_code or ""),
    }
    if availability.reason_code == "APP_RUNNING":
        return AdapterAvailability("unavailable", "扩展正在更新，请关闭本程序，等待更新完成后重新启动。", **fields)
    if availability.reason_code == "CORE_INCONSISTENT":
        return AdapterAvailability("unavailable", "主程序文件不完整或混合了不同版本，请重新安装完整的 TraceLab。", **fields)
    if availability.status == STATUS_READY:
        return AdapterAvailability("ready", **fields)
    if availability.status == STATUS_NOT_INSTALLED:
        reason = (
            f"未安装{display}扩展（{availability.component}）。"
            f"{OPEN_EXTENSION_MANAGER_LABEL}可安装该组件。"
        )
        return AdapterAvailability(
            "unavailable",
            reason,
            action=OPEN_EXTENSION_MANAGER_ACTION,
            action_label=OPEN_EXTENSION_MANAGER_LABEL,
            **fields,
        )
    if availability.status == STATUS_INCOMPATIBLE:
        reason = (
            f"已安装的{display}扩展与当前运行时不兼容。"
            f"{OPEN_EXTENSION_MANAGER_LABEL}可安装匹配此版本的扩展。"
        )
        return AdapterAvailability(
            "unavailable",
            reason,
            action=OPEN_EXTENSION_MANAGER_ACTION,
            action_label=OPEN_EXTENSION_MANAGER_LABEL,
            **fields,
        )
    if availability.status in {STATUS_CORRUPT, STATUS_REPAIR_REQUIRED, STATUS_REVOKED}:
        reason = (
            f"已安装的{display}扩展损坏或需要修复"
            f"（{availability.status}）。"
            f"{OPEN_EXTENSION_MANAGER_LABEL}可修复或重新安装。"
        )
        return AdapterAvailability(
            "unavailable",
            reason,
            action=OPEN_EXTENSION_MANAGER_ACTION,
            action_label=OPEN_EXTENSION_MANAGER_LABEL,
            **fields,
        )
    return AdapterAvailability(
        "unavailable",
        f"{display}扩展不可用（{availability.status}）。",
        action=OPEN_EXTENSION_MANAGER_ACTION,
        action_label=OPEN_EXTENSION_MANAGER_LABEL,
        **fields,
    )


def optional_native_import_message(package: str, *, adapter_key: str) -> str:
    """Import-time copy for av/SciPy/h5py.  Modular never recommends pip."""

    from mf4_analyzer.extensions.runtime import MODE_MODULAR

    snapshot = current_extension_runtime()
    if _runtime_mode(snapshot) == MODE_MODULAR:
        component = _ADAPTER_EXTENSION_COMPONENT.get(adapter_key, adapter_key)
        display = _COMPONENT_DISPLAY_NAME.get(component, component)
        return (
            f"无法加载{display}支持（{package}）。"
            f"{OPEN_EXTENSION_MANAGER_LABEL}可安装或修复对应扩展。"
        )
    if adapter_key == "media":
        return f"无法读取音视频：未安装 {package}"
    if package == "h5py":
        return "该 .mat 是 v7.3(HDF5) 格式，需要 h5py 才能读取，请安装 h5py"
    return f"需要 {package} 才能读取 .mat 文件，请安装 {package}"


def canonical_source_path(path: os.PathLike[str] | str) -> str:
    """Return the canonical physical-path identity used by every adapter."""
    return os.path.normcase(os.path.realpath(os.path.abspath(os.fspath(path))))


@dataclass(frozen=True)
class BatchCanSource:
    """A confirmed decode binding and the probe of the same on-disk log."""

    binding: CanDecodeBinding
    probe: BlfDbcProbe | None = None
    fingerprint: tuple[int, int] | None = None
    warnings: tuple[str, ...] = ()


def batch_can_source(path, context: Mapping[str, object] | None) -> BatchCanSource | None:
    context = context or {}
    if "can_sources" in context:
        selected = context["can_sources"].get(canonical_source_path(path))
        if selected is not None and not isinstance(selected, BatchCanSource):
            raise TypeError("CAN 来源配置必须包含经确认的 DBC 绑定")
        return selected
    binding = resolve_can_binding(
        context.get("dbc_paths"), context.get("dbc_excluded_keys"),
        dbc_binding=context.get("dbc_binding"),
    )
    return BatchCanSource(binding) if binding is not None else None


def stable_source_id(adapter_key: str, source_path: str, group_id: str) -> str:
    """Build a stable, path-and-group-aware logical source identifier."""
    payload = json.dumps(
        {
            "adapter": str(adapter_key),
            "path": canonical_source_path(source_path),
            "group": str(group_id),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:24]
    return f"{adapter_key}:{digest}"


def _signal_channels(channels) -> tuple[str, ...]:
    return tuple(
        str(name) for name in channels
        if str(name).strip() and str(name).lower() not in _TIME_NAMES
    )


def _finite_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _float_token(value) -> str:
    number = _finite_float(value)
    return "none" if number is None else number.hex()


def _explicit_frame_time_column(data):
    attrs = getattr(data, "attrs", None)
    if not isinstance(attrs, Mapping):
        return None
    extra = attrs.get("source_metadata")
    if not isinstance(extra, Mapping) or "time_column" not in extra:
        return None
    column = extra.get("time_column")
    if not isinstance(column, str) or column not in frame_column_names(data):
        return False
    return column


def _axis_facts(data) -> tuple[int, float | None, float | None]:
    n = frame_row_count(data)
    explicit = _explicit_frame_time_column(data)
    if explicit is False:
        return n, None, None
    if isinstance(explicit, str):
        time_column = explicit
    else:
        time_column = next(
            (name for name in frame_column_names(data) if str(name).lower() in _TIME_NAMES),
            None,
        )
    if time_column is None or n == 0:
        return n, None, None
    values = np.asarray(frame_get_column(data, time_column), dtype=float)
    t0 = _finite_float(values[0]) if values.size else None
    dt = None
    if values.size >= 2:
        candidate = _finite_float(values[1] - values[0])
        if candidate is not None and candidate > 0:
            dt = candidate
    return n, dt, t0


def group_identity(adapter_key: str, group: Mapping[str, object]) -> str:
    data = group.get("data")
    if not is_tabular_frame(data):
        raise TypeError("group loader result requires a tabular frame in 'data'")
    n, dt, t0 = _axis_facts(data)
    channel_metadata = group.get("channel_metadata")
    channel_metadata = channel_metadata if isinstance(channel_metadata, Mapping) else {}

    if adapter_key == "wwt":
        return f"wwt:n={n}:dt={_float_token(dt)}:t0={_float_token(t0)}"
    if adapter_key == "zfd":
        return f"zfd:count={n}:dt={_float_token(dt)}"
    if adapter_key == "mat":
        return f"mat:length={n}:dt={_float_token(dt)}"
    if adapter_key == "hdf":
        factors = sorted({
            str(facts.get("raster_factor"))
            for facts in channel_metadata.values()
            if isinstance(facts, Mapping) and facts.get("raster_factor") is not None
        })
        factor_token = ",".join(factors) if factors else "unknown"
        return (
            f"hdf:raster_factor={factor_token}:n={n}:"
            f"dt={_float_token(dt)}:t0={_float_token(t0)}"
        )
    return (
        f"{adapter_key}:n={n}:dt={_float_token(dt)}:"
        f"t0={_float_token(t0)}"
    )


# Batch and the GUI both call this. The private name stays for callers that
# already bound it; the string itself is the logical-source identity.
_group_identity = group_identity


def group_identities(adapter_key: str, groups) -> tuple[str, ...]:
    """Identity of every group, in order.

    A repeated identity raises :class:`SourceIdentityError` before any
    group is treated as identified. Callers that must keep the load
    decide what a duplicate means; this function only reports it.
    """
    if not isinstance(groups, (list, tuple)):
        raise TypeError("group loader result must be a group list")
    identities: list[str] = []
    seen: set[str] = set()
    for group in groups:
        if not isinstance(group, Mapping):
            raise TypeError("group loader result entries must be mappings")
        identity = group_identity(adapter_key, group)
        if identity in seen:
            raise SourceIdentityError(f"duplicate group identity {identity}")
        seen.add(identity)
        identities.append(identity)
    return tuple(identities)


def stamp_group_identities(adapter_key: str, groups) -> tuple[str, ...]:
    """Write ``source_metadata['group_id']`` on each group and return the ids.

    Nothing is written when the identities are not unique. The raised
    :class:`SourceIdentityError` leaves every group unmarked.
    """
    identities = group_identities(adapter_key, groups)
    for group, identity in zip(groups, identities):
        if not isinstance(group, dict):
            continue
        metadata = dict(group.get("source_metadata") or {})
        metadata["group_id"] = identity
        group["source_metadata"] = metadata
    return identities


def _mdf_probe_io_errors() -> tuple[type[BaseException], ...]:
    """Resolve MDF probe I/O exception types without importing at module load.

    Call only on the MF4 probe path (after MDF is required). ``find_spec`` /
    blank startup must not pull asammdf in just to build this tuple.
    """
    errors: list[type[BaseException]] = [OSError]
    try:
        from asammdf.blocks.utils import MdfException
    except ImportError:
        return tuple(errors)
    errors.append(MdfException)
    return tuple(errors)


def _safe_metadata(value):
    """Copy probe metadata without retaining samples or pandas containers."""
    pd = sys.modules.get("pandas")
    frame_types = ()
    if pd is not None:
        frame_types = (pd.DataFrame, pd.Series)
    if isinstance(value, Mapping):
        return {
            str(key): _safe_metadata(item)
            for key, item in value.items()
            if not (frame_types and isinstance(item, frame_types))
        }
    if frame_types and isinstance(value, frame_types):
        return "<sample data omitted>"
    if isinstance(value, np.ndarray):
        return "<sample data omitted>"
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(_safe_metadata(item) for item in value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _native_descriptor(
    loaded: LoadedSource,
    *,
    adapter_key: str,
    probe_cost: str,
) -> SourceDescriptor:
    """Describe a native source without reading a shared row count or Fs."""
    fd = loaded.file_data
    store = fd.native_store
    channels = tuple(str(name) for name in fd.get_signal_channels())
    units = {name: str(fd.channel_units.get(name, "") or "") for name in channels}
    metadata = _safe_metadata(dict(loaded.metadata))
    metadata.update({
        "adapter_key": adapter_key,
        "probe_cost": probe_cost,
        "layout": "native",
        "sample_count": None,
        "sample_rate": None,
        "time_start": None,
        "time_end": None,
        "axis_ids": store.axis_ids(),
        "channel_sample_counts": store.sample_counts(),
    })
    return SourceDescriptor(
        source_id=loaded.source_id,
        source_path=loaded.source_path,
        group_id=loaded.group_id,
        display_name=loaded.display_name,
        channel_names=channels,
        units=units,
        fs=None,
        metadata=metadata,
    )


def _descriptor_from_loaded(
    loaded: LoadedSource,
    *,
    adapter_key: str,
    probe_cost: str,
) -> SourceDescriptor:
    fd = loaded.file_data
    if getattr(fd, "native_store", None) is not None:
        return _native_descriptor(
            loaded, adapter_key=adapter_key, probe_cost=probe_cost,
        )
    channels = tuple(str(name) for name in fd.get_signal_channels())
    units = {name: str(fd.channel_units.get(name, "") or "") for name in channels}
    metadata = _safe_metadata(dict(loaded.metadata))
    metadata.update({"adapter_key": adapter_key, "probe_cost": probe_cost})
    # Scalar size facts survive the full probe; Batch preflight must not
    # reload a source or retain its samples just to warn about a large table.
    axis = fd.time_array
    metadata.update({
        "sample_count": frame_row_count(fd.data),
        "sample_rate": _finite_float(fd.fs),
        "time_start": _finite_float(axis[0]) if axis is not None and len(axis) else None,
        "time_end": _finite_float(axis[-1]) if axis is not None and len(axis) else None,
    })
    return SourceDescriptor(
        source_id=loaded.source_id,
        source_path=loaded.source_path,
        group_id=loaded.group_id,
        display_name=loaded.display_name,
        channel_names=channels,
        units=units,
        fs=_finite_float(fd.fs),
        metadata=metadata,
    )


def _mdf_channel_facts(mdf) -> tuple[tuple[str, ...], dict, dict, list]:
    locations = unique_mdf_channel_locations(mdf)
    rows = []
    for display_name, (group_index, channel_index) in locations.items():
        name = str(display_name)
        try:
            channel = mdf.groups[group_index].channels[channel_index]
        except (AttributeError, IndexError, TypeError):
            channel = None
        if _is_mdf_time_master(channel, getattr(mdf, "version", "")):
            continue
        if channel is None:
            unit = None
            source = None
        else:
            conversion = getattr(channel, "conversion", None)
            raw_unit = (
                getattr(conversion, "unit", None)
                if conversion is not None
                else None
            )
            if raw_unit in (None, ""):
                raw_unit = getattr(channel, "unit", None)
            # Lookup succeeded: empty/missing unit stays "" so it stays
            # distinguishable from a failed channel lookup (None).
            unit = "" if raw_unit in (None, "") else str(raw_unit)
            source = getattr(channel, "source", None)
        rows.append((
            name,
            (int(group_index), int(channel_index)),
            unit,
            str(getattr(source, "path", "") or ""),
        ))
    public_names, renamed = assign_mf4_public_signal_names(
        (name, occurrence) for name, occurrence, _unit, _path in rows
    )
    channels = []
    units = {}
    channel_metadata = {}
    for name, occurrence, unit, source_path in rows:
        public_name = public_names[occurrence]
        channels.append(public_name)
        units[public_name] = unit
        channel_metadata[public_name] = {
            "physical_occurrence": occurrence,
            "unit": unit,
            "source_path": source_path,
        }
    return tuple(channels), units, channel_metadata, renamed


def _frame_source_metadata(data) -> dict:
    """Read loader diagnostics stashed on a 3-tuple DataFrame result."""
    attrs = getattr(data, "attrs", None)
    if not isinstance(attrs, Mapping):
        return {}
    extra = attrs.get("source_metadata")
    if not isinstance(extra, Mapping):
        return {}
    return dict(extra)


def _probe_mdf(path: str, adapter: "SourceAdapter") -> tuple[SourceDescriptor, ...]:
    MDF = getattr(_loader, "MDF", None)
    if MDF is None:
        try:
            MDF = _loader.ensure_mdf()
        except ImportError as exc:
            raise SourceUnavailableError("asammdf is required for MDF sources") from exc

    canonical = canonical_source_path(path)
    mdf = None
    io_errors = _mdf_probe_io_errors()
    try:
        from .mdf_reader import open_mdf
        mdf = open_mdf(path, MDF, metadata_only=True)
        channels, units, channel_metadata, renamed = _mdf_channel_facts(mdf)
    except io_errors as exc:
        raise SourceUnavailableError(
            f'MDF metadata unavailable for "{path}": {exc}'
        ) from exc
    finally:
        if mdf is not None:
            try:
                mdf.close()
            except Exception:
                pass
    if not channels:
        raise ValueError("MDF file has no numeric signal metadata")
    group_id = "root"
    return (SourceDescriptor(
        source_id=stable_source_id(adapter.key, canonical, group_id),
        source_path=canonical,
        group_id=group_id,
        display_name=Path(path).name,
        channel_names=channels,
        units=units,
        fs=None,
        metadata={
            "adapter_key": adapter.key,
            "probe_cost": adapter.probe_cost,
            "channel_metadata": channel_metadata,
            "channel_metadata_capability": "unit_and_physical_occurrence",
            "quantity_reference_metadata": False,
            "renamed_channels": renamed,
        },
    ),)


def _probe_blf(
    path: str,
    adapter: "SourceAdapter",
    context: Mapping[str, object],
) -> tuple[SourceDescriptor, ...]:
    selection = batch_can_source(path, context)
    if selection is None:
        raise SourceUnavailableError("CAN 日志需要已确认的 DBC 解码配置。")
    result = selection.probe
    if result is not None and selection.fingerprint is not None:
        if file_fingerprint(path) != selection.fingerprint:
            raise SourceUnavailableError("CAN 日志已变化，请重新添加并匹配 DBC。")
    else:
        result = run_import("probe_blf_dbc", path, kwargs=_can_broker_kwargs(selection))
    if not result.is_match:
        raise ValueError("CAN 日志与所选 DBC 不匹配，无法生成信号级来源")
    canonical = canonical_source_path(path)
    group_id = "root"
    names = tuple(str(name) for name in result.signal_names)
    source_kind = (
        "canoe_asc" if Path(path).suffix.lower() == ".asc" else "blf"
    )
    binding = getattr(result, "dbc_binding", None) or selection.binding
    return (SourceDescriptor(
        source_id=stable_source_id(adapter.key, canonical, group_id),
        source_path=canonical,
        group_id=group_id,
        display_name=Path(path).name,
        channel_names=names,
        units={name: "" for name in names},
        fs=None,
        metadata={
            "adapter_key": adapter.key,
            "probe_cost": adapter.probe_cost,
            "source_kind": source_kind,
            "dbc_paths": binding.paths,
            "dbc_binding": binding.to_payload(),
            "dbc_strength": str(result.strength),
            "decoded_signal_count": len(names),
            "can_warnings": selection.warnings,
        },
    ),)


def _can_broker_kwargs(selection: BatchCanSource | None) -> dict:
    if selection is None:
        return {"dbc_paths": []}
    binding = selection.binding
    if binding.excluded_keys or any(member.sha256 is not None for member in binding.members):
        return {"dbc_binding": binding.to_payload()}
    return {"dbc_paths": list(binding.paths)}


@dataclass(frozen=True)
class SourceAdapter:
    """One registered source family and its probe/load normalization rules."""

    key: str
    extensions: tuple[str, ...]
    display_name: str
    loader_name: str
    return_shape: str
    optional_packages: tuple[str, ...] = ()
    context_requirements: tuple[str, ...] = ()
    may_return_multiple: bool = False
    probe_cost: str = "full"
    capability_notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.return_shape not in {"single3", "single5", "groups"}:
            raise ValueError(f"unknown loader return shape: {self.return_shape}")
        if self.probe_cost not in {"metadata", "full"}:
            raise ValueError(f"unknown probe cost: {self.probe_cost}")

    def availability(
        self, context: Mapping[str, object] | None = None,
    ) -> AdapterAvailability:
        context = dict(context or {})
        snapshot = current_extension_runtime()
        from mf4_analyzer.extensions.runtime import MODE_MODULAR

        component_name = _ADAPTER_EXTENSION_COMPONENT.get(self.key)
        if component_name is not None and _runtime_mode(snapshot) == MODE_MODULAR:
            # Modular: component health is the proof.  find_spec is not.
            if snapshot is None:
                display = _COMPONENT_DISPLAY_NAME.get(component_name, component_name)
                return AdapterAvailability(
                    "unavailable",
                    f"{display}扩展运行时尚未初始化。{OPEN_EXTENSION_MANAGER_LABEL}可查看组件状态。",
                    component=component_name,
                    component_status="not_installed",
                    reason_code="CORE_INCONSISTENT",
                    action=OPEN_EXTENSION_MANAGER_ACTION,
                    action_label=OPEN_EXTENSION_MANAGER_LABEL,
                )
            mapped = _map_extension_component(
                self.key, snapshot.availability(component_name),
            )
            if mapped.status != "ready":
                return mapped
            missing_context = tuple(
                key for key in self.context_requirements if not context.get(key)
            )
            if missing_context:
                reason = (
                    "CAN 日志（BLF/CANoe ASC）需要 DBC 解码上下文，raw CAN frame "
                    "不作为批处理信号来源"
                    if self.key == "blf"
                    else "缺少来源上下文: " + ", ".join(missing_context)
                )
                return AdapterAvailability(
                    "limited",
                    reason,
                    missing_context=missing_context,
                    component=mapped.component,
                    component_status=mapped.component_status,
                    reason_code=mapped.reason_code,
                )
            return mapped
        missing_packages = tuple(
            package for package in self.optional_packages
            if not _package_available(package)
        )
        if missing_packages:
            return AdapterAvailability(
                "unavailable",
                "缺少运行依赖: " + ", ".join(missing_packages),
                missing_packages=missing_packages,
            )
        missing_context = tuple(
            key for key in self.context_requirements if not context.get(key)
        )
        if missing_context:
            reason = (
                "CAN 日志（BLF/CANoe ASC）需要 DBC 解码上下文，raw CAN frame "
                "不作为批处理信号来源"
                if self.key == "blf"
                else "缺少来源上下文: " + ", ".join(missing_context)
            )
            return AdapterAvailability(
                "limited",
                reason,
                missing_context=missing_context,
            )
        return AdapterAvailability("ready")

    def _require_ready(self, path, context: Mapping[str, object] | None) -> dict:
        normalized = dict(context or {})
        availability = self.availability(self._availability_context(path, normalized))
        if not availability.is_ready:
            raise SourceUnavailableError(availability.reason)
        return normalized

    def _availability_context(self, path, context):
        if self.key != "blf" or not context:
            return context
        if "can_sources" not in context and not context.get("dbc_binding"):
            return context
        selection = batch_can_source(path, context)
        return {**context, "dbc_paths": selection.binding.paths if selection else ()}

    def probe_sources(
        self,
        path: os.PathLike[str] | str,
        *,
        context: Mapping[str, object] | None = None,
    ) -> tuple[SourceDescriptor, ...]:
        normalized = self._require_ready(path, context)
        text_path = os.fspath(path)
        if self.key == "mdf":
            try:
                return run_import("probe_mdf", text_path)
            except ImportProcessError as exc:
                # Retain Batch's missing-file/dependency planning contract.
                # Corruption, native crashes and programming failures retain
                # the broker's distinct status; never retry in this process.
                if exc.code == "dependency_error" or (
                    exc.code == "data_error" and isinstance(exc.__cause__, OSError)
                ):
                    raise SourceUnavailableError(str(exc)) from exc
                raise
        if self.key == "blf":
            return _probe_blf(text_path, self, normalized)
        return tuple(
            _descriptor_from_loaded(
                source,
                adapter_key=self.key,
                probe_cost=self.probe_cost,
            )
            for source in self.load_sources(text_path, context=normalized)
        )

    def load_sources(
        self,
        path: os.PathLike[str] | str,
        *,
        context: Mapping[str, object] | None = None,
    ) -> tuple[LoadedSource, ...]:
        normalized = self._require_ready(path, context)
        text_path = os.fspath(path)
        # Explicit module-level broker seam for callers/tests. Production
        # always isolates parsing; no patched-loader detection or fallback.
        method = self.loader_name
        kwargs = {}
        if self.key == "blf":
            selection = batch_can_source(text_path, normalized)
            kwargs = _can_broker_kwargs(selection)
            if selection is not None and selection.fingerprint is not None:
                method = "load_can_log"
                kwargs["fingerprint"] = selection.fingerprint
        result = run_import(method, text_path, kwargs=kwargs)
        if self.return_shape == "groups":
            return self._loaded_groups(text_path, result)
        return (self._loaded_single(text_path, result),)

    def load_native_payload(
        self,
        path: os.PathLike[str] | str,
        store,
        *,
        context: Mapping[str, object] | None = None,
        source_labels: Mapping[str, object] | None = None,
    ) -> tuple[LoadedSource, ...]:
        """Bind an already-built native store. Does not call ``load_mf4``.

        The logical source stays the existing MF4 root id. Clock groups are
        internal and do not split the file card. Other formats have no native
        payload and are not given a guessed sampling rate here.
        """
        del context  # The payload is already decoded; this branch does not probe.
        if self.key != "mdf":
            raise SourceUnavailableError(f"{self.key} 没有 native payload 分支")
        if not isinstance(store, NativeSignalStore):
            raise TypeError("native payload 必须是 NativeSignalStore")
        if store.closed:
            raise SourceClosedError("已关闭的 native store 不能装入来源")
        canonical = canonical_source_path(path)
        group_id = "root"
        source_id = stable_source_id(self.key, canonical, group_id)
        if store.source_id != source_id:
            raise SourceIdentityError(
                f"native store source_id {store.source_id} 与 MF4 root {source_id} 不一致"
            )
        channel_metadata = store.channel_metadata()
        source_metadata = {
            "adapter_key": self.key,
            "layout": "native",
            "source_root": group_id,
            "capability_notes": self.capability_notes,
            "channel_metadata_capability": "unit_and_physical_occurrence",
            "quantity_reference_metadata": False,
            "renamed_channels": list(store.renamed_channels()),
            "channel_metadata": channel_metadata,
        }
        if source_labels is not None:
            source_metadata["mf4_source_labels"] = source_labels
        fd = FileData.from_native_store(
            canonical,
            store,
            source_metadata=source_metadata,
            channel_metadata=channel_metadata,
        )
        return (LoadedSource(
            source_id=source_id,
            source_path=canonical,
            group_id=group_id,
            display_name=Path(path).name,
            file_data=fd,
            metadata=dict(source_metadata),
        ),)

    def load_native_sources(
        self,
        path: os.PathLike[str] | str,
        *,
        context: Mapping[str, object] | None = None,
    ) -> tuple[LoadedSource, ...]:
        """Read an MF4 through the native broker. ``load_sources`` stays on ``load_mf4``."""
        del context
        if self.key != "mdf":
            raise SourceUnavailableError(f"{self.key} 没有 native 读取")
        text_path = os.fspath(path)
        result = run_import("load_mf4_native", text_path)
        store = getattr(result, "native_store", None)
        if not isinstance(store, NativeSignalStore):
            raise TypeError("load_mf4_native 必须返回带 NativeSignalStore 的结果")
        return self.load_native_payload(
            text_path, store, source_labels=result.source_metadata.get("mf4_source_labels"),
        )

    def explicit_native_method(self) -> str:
        """Broker method for a caller-explicit native read.

        ``loader_name`` stays ``load_mf4``. The MF4 new-open preference and
        saved native projects opt into this method; path-based Batch and
        legacy projects retain the shared-axis default. Replay UI also has
        its own native entry.
        """
        if self.key != "mdf" or self.loader_name != "load_mf4":
            raise SourceUnavailableError(f"{self.key} 没有显式原生读取")
        return "load_mf4_native"

    def _loaded_single(self, path: str, result) -> LoadedSource:
        if not isinstance(result, tuple) or len(result) not in {3, 5}:
            raise TypeError(
                f"{self.loader_name} returned an invalid {self.return_shape} result"
            )
        data, channels, units = result[:3]
        if not is_tabular_frame(data):
            raise TypeError(
                f"{self.loader_name} must return a ChannelFrame or pandas DataFrame"
            )
        fs = result[3] if len(result) == 5 else None
        if len(result) == 5:
            source_metadata = dict(result[4] or {})
        else:
            source_metadata = _frame_source_metadata(data)
        binding = getattr(data, "dbc_binding", None)
        if binding is not None:
            source_metadata["dbc_binding"] = binding.to_payload()
            source_metadata["dbc_paths"] = list(binding.paths)
            source_metadata["dbc_excluded_keys"] = list(binding.excluded_keys)
        source_metadata.update({
            "adapter_key": self.key,
            "capability_notes": self.capability_notes,
        })
        canonical = canonical_source_path(path)
        group_id = "root"
        raw_channel_metadata = source_metadata.get("channel_metadata")
        if isinstance(raw_channel_metadata, Mapping):
            channel_metadata = {
                str(key): dict(value) if isinstance(value, Mapping) else value
                for key, value in raw_channel_metadata.items()
            }
        else:
            channel_metadata = {}
        if self.key == "mdf":
            # Preserve the current loader's honest boundary.  Units and
            # physical occurrences are available from metadata; richer
            # quantity/reference facts are not inferred.
            source_metadata.update({
                "channel_metadata_capability": "unit_and_physical_occurrence",
                "quantity_reference_metadata": False,
            })
        # The v2 MF4 sample origin rides on the frame across the import
        # process; it belongs to FileData, not to the frame's attrs (which
        # pandas propagates) and never to ``source_metadata`` (spec §5.1).
        attrs = getattr(data, "attrs", None)
        sample_origin = (
            attrs.pop("sample_origin", None) if isinstance(attrs, dict) else None
        )
        fd = FileData(
            canonical,
            data,
            list(channels),
            dict(units),
            fs=fs,
            source_metadata=source_metadata,
            channel_metadata=channel_metadata,
            sample_origin=sample_origin,
        )
        return LoadedSource(
            source_id=stable_source_id(self.key, canonical, group_id),
            source_path=canonical,
            group_id=group_id,
            display_name=Path(path).name,
            file_data=fd,
            metadata=dict(source_metadata),
        )

    def _loaded_groups(self, path: str, groups) -> tuple[LoadedSource, ...]:
        if not isinstance(groups, (list, tuple)):
            raise TypeError(f"{self.loader_name} must return a group list")
        canonical = canonical_source_path(path)
        try:
            group_ids = group_identities(self.key, groups)
        except SourceIdentityError as exc:
            message = str(exc)
            prefix = "duplicate group identity "
            if message.startswith(prefix):
                raise SourceIdentityError(
                    f"{Path(path).name} returned duplicate group identity "
                    f"{message[len(prefix):]}"
                ) from exc
            raise
        loaded = []
        for group, group_id in zip(groups, group_ids):
            data = group.get("data")
            channels = list(group.get("channels") or ())
            units = dict(group.get("units") or {})
            source_metadata = dict(group.get("source_metadata") or {})
            channel_metadata = dict(group.get("channel_metadata") or {})
            label_suffix = str(group.get("label_suffix") or "")
            source_metadata.update({
                "adapter_key": self.key,
                "group_id": group_id,
                "capability_notes": self.capability_notes,
                "channel_metadata": channel_metadata,
            })
            fd = FileData(
                canonical,
                data,
                channels,
                units,
                source_metadata=source_metadata,
                channel_metadata=channel_metadata,
                label_suffix=label_suffix,
            )
            display_name = Path(path).name
            if label_suffix:
                display_name = f"{display_name} ·{label_suffix}"
            loaded.append(LoadedSource(
                source_id=stable_source_id(self.key, canonical, group_id),
                source_path=canonical,
                group_id=group_id,
                display_name=display_name,
                file_data=fd,
                metadata=dict(source_metadata),
            ))
        return tuple(loaded)


def _default_adapters() -> tuple[SourceAdapter, ...]:
    return (
        SourceAdapter(
            "mdf", (".mf4", ".mdf"), "ASAM MDF", "load_mf4", "single3",
            optional_packages=("asammdf",), probe_cost="metadata",
            capability_notes=(
                "physical occurrence dedupe preserved",
                "quantity/reference metadata not yet exposed by DataLoader",
            ),
        ),
        SourceAdapter(
            "blf", (".blf",), "Vector CAN 日志 (BLF/ASC) + DBC", "load_blf", "single3",
            optional_packages=("can", "cantools"),
            context_requirements=("dbc_paths",),
            capability_notes=("decoded signals require explicit DBC context",),
        ),
        SourceAdapter(
            "tdms", (".tdms",), "NI TDMS", "load_tdms", "single5",
            optional_packages=("nptdms",),
            capability_notes=("current DataLoader flattens TDMS groups",),
        ),
        SourceAdapter(
            "tabular", (".csv", ".fdc"), "CSV / FDC", "load_csv", "single3",
        ),
        SourceAdapter(
            "ascii", (".asc",), "ASCII table", "load_ascii", "single5",
        ),
        SourceAdapter(
            "excel_xlsx", (".xlsx",), "Excel workbook", "load_excel", "single3",
            optional_packages=("openpyxl",),
        ),
        SourceAdapter(
            "excel_xls", (".xls",), "Legacy Excel workbook", "load_excel", "single3",
            optional_packages=("xlrd",),
        ),
        SourceAdapter(
            "hdf", (".hdf",), "HEAD HDF", "load_hdf", "groups",
            may_return_multiple=True,
        ),
        SourceAdapter(
            "wwt", (".wwt",), "WinWert WWT", "load_wwt", "groups",
            may_return_multiple=True,
        ),
        SourceAdapter(
            "zfd", (".zfd",), "ZwickRoell ZFD", "load_zfd", "groups",
            may_return_multiple=True,
        ),
        SourceAdapter(
            "mat", (".mat",), "MATLAB MAT", "load_mat", "groups",
            optional_packages=("scipy", "h5py"), may_return_multiple=True,
        ),
        SourceAdapter(
            "media", tuple(sorted(AUDIO_VIDEO_EXTS)), "Audio / Video",
            "load_audio_video", "single5", optional_packages=("av",),
        ),
    )


class SourceAdapterRegistry:
    """Extension-indexed immutable registry of source adapters."""

    def __init__(self, adapters: tuple[SourceAdapter, ...]):
        self._adapters = tuple(adapters)
        by_extension = {}
        for adapter in self._adapters:
            for extension in adapter.extensions:
                normalized = str(extension).lower()
                if not normalized.startswith("."):
                    normalized = f".{normalized}"
                if normalized in by_extension:
                    raise ValueError(f"duplicate source extension: {normalized}")
                by_extension[normalized] = adapter
        self._by_extension = by_extension

    @classmethod
    def default(cls) -> "SourceAdapterRegistry":
        return cls(_default_adapters())

    @property
    def adapters(self) -> tuple[SourceAdapter, ...]:
        return self._adapters

    @property
    def supported_extensions(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_extension))

    @property
    def file_dialog_glob(self) -> str:
        return " ".join(f"*{extension}" for extension in self.supported_extensions)

    def adapter_for(self, path_or_extension: os.PathLike[str] | str) -> SourceAdapter:
        raw = os.fspath(path_or_extension)
        extension = raw.lower() if raw.startswith(".") else Path(raw).suffix.lower()
        if not extension:
            raise UnsupportedSourceFormatError(
                f"Unsupported source format: no extension ({raw})"
            )
        # Same extension, two formats: sniff real .asc paths for CANoe logs and
        # route them onto the BLF adapter. Bare ".asc" / missing files stay ascii.
        if extension == ".asc" and not raw.startswith("."):
            try:
                from .asc_can_format import sniff_canoe_asc
                if sniff_canoe_asc(raw):
                    return self._by_extension[".blf"]
            except ImportError as exc:
                raise ImportError(
                    "python-can 未安装，无法识别 CANoe ASC 文件。"
                    "请先 pip install python-can"
                ) from exc
            except Exception:
                pass
        try:
            return self._by_extension[extension]
        except KeyError as exc:
            raise UnsupportedSourceFormatError(
                f"Unsupported source format: {extension}"
            ) from exc

    def availability_for(
        self,
        path_or_extension: os.PathLike[str] | str,
        context: Mapping[str, object] | None = None,
    ) -> AdapterAvailability:
        adapter = self._adapter_with_can_selection(path_or_extension, context)
        return adapter.availability(adapter._availability_context(path_or_extension, context))

    def probe_sources(
        self,
        path: os.PathLike[str] | str,
        *,
        context: Mapping[str, object] | None = None,
    ) -> tuple[SourceDescriptor, ...]:
        return self._adapter_with_can_selection(path, context).probe_sources(path, context=context)

    def load_sources(
        self,
        path: os.PathLike[str] | str,
        *,
        context: Mapping[str, object] | None = None,
    ) -> tuple[LoadedSource, ...]:
        return self._adapter_with_can_selection(path, context).load_sources(path, context=context)

    def _adapter_with_can_selection(self, path, context):
        if (context and "can_sources" in context
                and batch_can_source(path, context) is not None):
            return self._by_extension[".blf"]
        return self.adapter_for(path)


DEFAULT_SOURCE_ADAPTER_REGISTRY = SourceAdapterRegistry.default()


__all__ = [
    "AdapterAvailability",
    "BatchCanSource",
    "DEFAULT_SOURCE_ADAPTER_REGISTRY",
    "LoadedSource",
    "OPEN_EXTENSION_MANAGER_ACTION",
    "OPEN_EXTENSION_MANAGER_LABEL",
    "SourceAdapter",
    "SourceAdapterRegistry",
    "SourceDescriptor",
    "SourceIdentityError",
    "SourceUnavailableError",
    "UnsupportedSourceFormatError",
    "bind_extension_runtime",
    "batch_can_source",
    "current_extension_runtime",
    "optional_native_import_message",
    "canonical_source_path",
    "stable_source_id",
]
