"""UI-neutral allocation budgets for one import, including intermediate copies.

These are admission checks, not an OS memory sandbox. Native allocations still
run in a supervised child; available memory is an estimate, never a promise.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
import errno
import math
import operator
from pathlib import Path
from platform import machine
import sys

from ..system_memory import available_memory_bytes as _available_memory_bytes


_MIB = 1024 ** 2
_GIB = 1024 ** 3
# Historical analysis-prepare ceiling. Do not raise it here.
_ANALYSIS_REQUEST_CEILING = 512 * _MIB
_MAX_PHASE = 120
_MAX_BASIS = 80
_MAX_LABEL = 240
_MAX_COMPONENT_NAME = 200
_MAX_COMPONENTS = 32
_MAX_KIND = 64
_MAX_QUANTITY = 2**63 - 1
MAX_RESOURCE_DETAIL_CHARS = 16_000
MAX_RESOURCE_MESSAGE_CHARS = 4_000

# Wire values are a closed set. Unknown kinds keep their original wording.
RESOURCE_KINDS = frozenset({
    "memory_estimate",
    "worker_memory",
    "output_transfer",
    "temp_disk",
    "channel_count",
    "file_count",
    "memory_error",
    "diagnostic_output",
    "blf_memory_pressure",
    "blf_monitor_unavailable",
    "head_hdf_memory_pressure",
    "head_hdf_monitor_unavailable",
    "import_memory_pressure",
    "import_monitor_unavailable",
})
_KIND_UNITS = {
    "memory_estimate": "bytes",
    "worker_memory": "bytes",
    "output_transfer": "bytes",
    "temp_disk": "bytes",
    "memory_error": "bytes",
    "diagnostic_output": "bytes",
    "blf_memory_pressure": "bytes",
    "blf_monitor_unavailable": "bytes",
    "head_hdf_memory_pressure": "bytes",
    "head_hdf_monitor_unavailable": "bytes",
    "import_memory_pressure": "bytes",
    "import_monitor_unavailable": "bytes",
    "channel_count": "count",
    "file_count": "count",
}
RESOURCE_UNITS = frozenset({"bytes", "count"})
ACTION_CLOSE = "close"
ACTION_TOGGLE_DETAILS = "toggle_details"
ACTION_ATTEMPT_ONCE = "attempt_once"
ACTION_MULTIRATE_RETRY = "multirate_retry"
_BASE_ACTIONS = (ACTION_CLOSE, ACTION_TOGGLE_DETAILS)
ESTIMATE_UNAVAILABLE = "未提供估算"
HEAD_HDF_ESTIMATE_BASIS = "head_hdf_layout_upper_bound"
_HEAD_PHASES = ("head_hdf_read", "head_hdf_build", "head_hdf_write", "head_hdf_transfer")


@dataclass(frozen=True)
class HeadHdfMemoryEstimate:
    read: int
    build: int
    write: int
    disk: int
    numeric: int
    prepare_extra: int

    @property
    def output(self):
        return max(self.disk, self.numeric)

    @property
    def phase(self):
        peaks = (self.read, self.build, self.write, 2 * self.output)
        return _HEAD_PHASES[peaks.index(max(peaks))]

    @property
    def admission_bytes(self):
        return max(self.read, self.build, self.write, 2 * self.output)

    @property
    def receive_bytes(self):
        return 2 * self.output + self.prepare_extra

    @classmethod
    def from_wire(cls, wire):
        if (type(wire) is not dict
                or set(wire) != set(cls.__dataclass_fields__)
                or any(_quantity(n) is None or n > sys.maxsize for n in wire.values())):
            return None
        estimate = cls(**wire)
        if not (0 < estimate.disk and 0 < estimate.numeric <= 2 * estimate.disk
                and 0 < estimate.read and estimate.build >= estimate.numeric // 2
                and estimate.write >= estimate.numeric // 2
                and 0 < estimate.prepare_extra <= 8 * estimate.disk + estimate.numeric
                and estimate.receive_bytes <= sys.maxsize):
            return None
        return estimate


@dataclass(frozen=True)
class ImportResourceComponent:
    name: str
    amount: int
    unit: str


@dataclass(frozen=True)
class ImportResourceFacts:
    """Parsed resource failure. Numbers stay None when the envelope did not prove them."""

    resource_kind: str
    unit: str
    requested: int | None
    limit: int | None
    phase: str
    estimate_basis: str
    components: tuple[ImportResourceComponent, ...] = ()
    label: str = ""
    recheck_allowed: bool = False
    supported: bool = False
    numbers_available: bool = False
    head_hdf_memory: HeadHdfMemoryEstimate | None = None


def _bounded_text(value, limit):
    if type(value) is not str:
        return ""
    cleaned = "".join(char for char in value if char >= " " or char == "\t")
    return cleaned[:limit]


def _quantity(value):
    """Accept only a non-negative int. Bools, floats and digit strings are not numbers."""
    if type(value) is not int or value < 0 or value > _MAX_QUANTITY:
        return None
    return value


def _component_items(components):
    if not components:
        return ()
    items = []
    for entry in components:
        if isinstance(entry, ImportResourceComponent):
            items.append(entry)
            continue
        if isinstance(entry, dict):
            name, amount, unit = entry.get("name"), entry.get("amount"), entry.get("unit")
        else:
            try:
                name, amount, unit = entry
            except (TypeError, ValueError):
                raise TypeError("resource component must be a name/amount/unit triple") from None
        if type(unit) is not str or unit not in RESOURCE_UNITS:
            raise ValueError("resource component unit is not bytes or count")
        parsed = _quantity(amount if type(amount) is int else int(amount))
        if parsed is None or type(name) is not str or not name:
            raise ValueError("resource component amount must be a non-negative integer")
        items.append(ImportResourceComponent(name[:_MAX_COMPONENT_NAME], parsed, unit))
    return tuple(items)


class ImportResourceError(ValueError):
    """A declaration or cumulative allocation exceeds this job's budget.

    Positional ``requested_bytes`` / ``limit_bytes`` remain the legacy byte
    admission call. Counts and other dimensions are keyword-only and never
    alias those two attributes.
    """

    def __init__(self, label, requested_bytes=None, limit_bytes=None, *,
                 resource_kind=None, unit=None, requested=None, limit=None,
                 phase="", estimate_basis="", components=None, head_hdf_memory=None):
        self.label = str(label)
        structured = any(value is not None for value in (
            resource_kind, unit, requested, limit, components))
        if not structured and not phase and not estimate_basis:
            if requested_bytes is None or limit_bytes is None:
                raise TypeError("ImportResourceError requires requested_bytes and limit_bytes")
            resource_kind = "memory_estimate"
            unit = "bytes"
            requested = requested_bytes
            limit = limit_bytes
        else:
            if (requested is None and requested_bytes is not None
                    and unit in (None, "bytes")
                    and resource_kind in (None, "memory_estimate")):
                requested = requested_bytes
            if (limit is None and limit_bytes is not None
                    and unit in (None, "bytes")
                    and resource_kind in (None, "memory_estimate")):
                limit = limit_bytes
            if resource_kind is None:
                resource_kind = "memory_estimate"
            if unit is None:
                unit = _KIND_UNITS.get(resource_kind, "bytes")
        self.resource_kind = str(resource_kind)
        self.unit = str(unit)
        self.requested = None if requested is None else int(requested)
        self.limit = None if limit is None else int(limit)
        self.phase = str(phase)
        self.estimate_basis = str(estimate_basis)
        self.components = _component_items(components)
        self.head_hdf_memory = head_hdf_memory
        if self.unit == "bytes":
            self.requested_bytes = None if self.requested is None else int(self.requested)
            self.limit_bytes = None if self.limit is None else int(self.limit)
        else:
            self.requested_bytes = None
            self.limit_bytes = None
        if self.requested is None or self.limit is None:
            message = f"导入资源超过预算：{self.label}；{ESTIMATE_UNAVAILABLE}；未截断或补造数据。"
        else:
            message = (
                f"导入资源超过预算：{self.label}，请求 {self.requested:,}，"
                f"上限 {self.limit:,}；未截断或补造数据。"
            )
        super().__init__(message)

    def to_envelope(self):
        payload = {
            "schema": 1,
            "resource_kind": self.resource_kind,
            "unit": self.unit,
            "phase": self.phase,
            "estimate_basis": self.estimate_basis,
            "label": self.label,
        }
        if self.requested is not None:
            payload["requested"] = int(self.requested)
        if self.limit is not None:
            payload["limit"] = int(self.limit)
        if self.components:
            payload["components"] = [
                {"name": item.name, "amount": int(item.amount), "unit": item.unit}
                for item in self.components
            ]
        if self.head_hdf_memory is not None:
            payload["head_hdf_memory"] = asdict(self.head_hdf_memory)
        return payload


@dataclass(frozen=True)
class ImportLimits:
    max_memory_bytes: int = 512 * _MIB
    max_output_bytes: int = 256 * _MIB
    max_channels: int = 100_000
    max_manifest_bytes: int = 8 * _MIB
    timeout_seconds: float = 1800.0
    cancel_grace_seconds: float = 2.0

    def __post_init__(self):
        for name in ("max_memory_bytes", "max_output_bytes", "max_channels",
                     "max_manifest_bytes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        for name in ("timeout_seconds", "cancel_grace_seconds"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")


# The default budget is this share of the available memory, capped; the
# output limit is half the budget (the result exists in the child and again
# in the GUI while it is received).
_DEFAULT_BUDGET_CAP = 2 * _GIB
_DEFAULT_BUDGET_FREE_SHARE = 4


def default_limits():
    available = _available_memory_bytes()
    memory = (min(_DEFAULT_BUDGET_CAP, max(2, available // _DEFAULT_BUDGET_FREE_SHARE))
              if available else 512 * _MIB)
    return ImportLimits(max_memory_bytes=memory, max_output_bytes=memory // 2)


_IMPORT_MEMORY_FORMATS = {
    ("load_can_log", ".blf"): "blf",
    ("load_can_log", ".asc"): "canoe_asc",
    ("load_mf4", ".mf4"): "mf4_shared",
    ("load_mf4_native", ".mf4"): "mf4_native",
    ("load_ascii", ".asc"): "table_ascii",
    ("load_csv", ".csv"): "csv",
    ("load_csv", ".fdc"): "csv",
    ("load_tdms", ".tdms"): "tdms",
}


def import_memory_format(method, path):
    return _IMPORT_MEMORY_FORMATS.get((method, Path(path).suffix.lower()))


@dataclass(frozen=True)
class ImportMemoryCalibration:
    worker_baseline: int
    worker_margin: int
    reserve_bytes: int
    maximum_bytes: int
    architecture: str | None = None
    staged_start: bool = False


# Each entry qualifies a format and runtime with the matching real import and
# monitor evidence. Source measurements must not opt a frozen runtime in.
# See docs/analyzer/verify/2026-12-16-import-attempt-once-validation.md.
_IMPORT_MEMORY_CALIBRATIONS: dict[tuple[str, bool, str], ImportMemoryCalibration] = {
    ("win32", False, "blf"): ImportMemoryCalibration(
        128 * _MIB, 128 * _MIB, 2 * _GIB, 2560 * _MIB, "AMD64", staged_start=True,
    ),
    ("win32", True, "blf"): ImportMemoryCalibration(
        128 * _MIB, 128 * _MIB, 2 * _GIB, 2560 * _MIB, "AMD64", staged_start=True,
    ),
    ("darwin", False, "blf"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 2560 * _MIB, "arm64"),
    ("darwin", False, "canoe_asc"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 2560 * _MIB, "arm64"),
    ("darwin", False, "mf4_shared"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 4 * _GIB, "arm64"),
    ("darwin", False, "mf4_native"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 4 * _GIB, "arm64"),
    ("darwin", False, "csv"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 5 * _GIB, "arm64"),
    ("darwin", False, "table_ascii"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 6 * _GIB, "arm64"),
    ("darwin", False, "tdms"): ImportMemoryCalibration(128 * _MIB, 128 * _MIB, 2 * _GIB, 5 * _GIB, "arm64"),
}


def import_memory_calibration(format_key, *, platform=None, frozen=None):
    platform = sys.platform if platform is None else platform
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    calibration = _IMPORT_MEMORY_CALIBRATIONS.get((platform, frozen, format_key))
    if calibration is not None and calibration.architecture not in (None, machine()):
        return None
    return calibration


@dataclass(frozen=True)
class ImportMemoryAttempt:
    limits: ImportLimits
    worker_bytes: int
    receive_bytes: int
    reserve_bytes: int
    format_key: str
    prepare_bytes: int = 0
    start_required_bytes: int | None = None


def _upward_mib(value):
    return f"{(value + _MIB - 1) // _MIB:,} MiB"


# Reasons shown in the refusal dialog. More free memory does not lift any of
# them, so they must not advise it; the dialog body covers the ordinary budget.
_SPLIT_FILE_ADVICE = "可将文件拆分成较小的文件后再打开。"
ATTEMPT_UNSUPPORTED_REASON = "当前系统上暂不支持为此格式临时提高导入额度。" + _SPLIT_FILE_ADVICE
_ATTEMPT_NO_ESTIMATE_REASON = "无法估算完整导入所需的内存，不能临时提高导入额度。"


@dataclass(frozen=True)
class ImportMemoryDecision:
    available: int | None
    required: int | None = None
    budget: int | None = None
    reason: str = ""
    attempt: ImportMemoryAttempt | None = None
    start_required_bytes: int | None = None
    reserve_bytes: int | None = None
    # True when no amount of free memory can make the one-time attempt available.
    attempt_ruled_out: bool = False

    @classmethod
    def unsupported(cls, available=None):
        """This platform, build or architecture has no calibration for the format."""
        return cls(available, reason=ATTEMPT_UNSUPPORTED_REASON, attempt_ruled_out=True)

    def user_text(self):
        lines = []
        if self.budget is not None:
            lines.append(f"预计所需导入预算 {_upward_mib(self.budget)}。")
        if self.available is not None:
            lines.append(f"系统当前可用内存 {self.available // _MIB:,} MiB。")
        if self.start_required_bytes is not None:
            if self.reserve_bytes is not None:
                lines.append(f"系统预留 {_upward_mib(self.reserve_bytes)}。")
            lines.append(f"启动至少需要 {_upward_mib(self.start_required_bytes)} 可用内存。")
            if self.required is not None:
                lines.append(f"完整估算（含系统预留）为 {_upward_mib(self.required)}。")
        elif self.required is not None:
            lines.append(f"含系统预留至少需要 {_upward_mib(self.required)} 可用内存。")
        if self.reason:
            lines.append(self.reason)
        return "\n".join(lines)


def plan_import_memory_attempt(estimate, limits, *, format_key, minimum_ledger=0,
                               available, platform, monitoring_ready, frozen=False):
    """Assess a complete, versioned estimate in the parent for one call."""
    available = _quantity(available)
    fields = {"version", "basis", "ledger_bytes", "worker_bytes", "output_bytes", "receive_bytes"}
    if (type(estimate) is not dict or set(estimate) - {"prepare_bytes"} != fields
            or type(estimate["version"]) is not int or estimate["version"] != 1
            or type(estimate["basis"]) is not str or estimate["basis"] != format_key
            or any(not _quantity(estimate[name]) for name in fields - {"basis", "version"})
            or _quantity(minimum_ledger) is None):
        return ImportMemoryDecision(available, reason=_ATTEMPT_NO_ESTIMATE_REASON + _SPLIT_FILE_ADVICE,
                                    attempt_ruled_out=True)
    output, receive = estimate["output_bytes"], estimate["receive_bytes"]
    prepare = _quantity(estimate.get("prepare_bytes", 0))
    if prepare is None or output + prepare > receive:
        return ImportMemoryDecision(available, reason=_ATTEMPT_NO_ESTIMATE_REASON + _SPLIT_FILE_ADVICE,
                                    attempt_ruled_out=True)
    calibration = import_memory_calibration(format_key, platform=platform, frozen=frozen)
    if calibration is None:
        return ImportMemoryDecision.unsupported(available)
    if available is None or not monitoring_ready:
        return ImportMemoryDecision(available, reason="当前无法可靠监测读取进程或系统可用内存。")
    startup = calibration.worker_baseline + calibration.worker_margin
    worker = estimate["worker_bytes"] + startup
    memory = max(estimate["ledger_bytes"], minimum_ledger, worker, 2 * output)
    footprint = max(memory, receive)
    required = footprint + calibration.reserve_bytes
    if footprint > calibration.maximum_bytes or required > sys.maxsize:
        return ImportMemoryDecision(
            available, reason=(f"预计所需内存超过临时提高额度的上限（{_upward_mib(calibration.maximum_bytes)}）。"
                               + _SPLIT_FILE_ADVICE),
            attempt_ruled_out=True)
    if memory <= limits.max_memory_bytes and output <= limits.max_output_bytes:
        return ImportMemoryDecision(available, required, memory, "当前预算已足够，请重新打开文件。")
    # A calibrated launch need only cover cold startup. Keep the full worker
    # ceiling and the separate post-exit receive check even on this path.
    start_required = None
    if calibration.staged_start:
        start_required = calibration.reserve_bytes + startup
        if available < start_required:
            gap = _upward_mib(start_required - available)
            return ImportMemoryDecision(
                available, required, memory, f"启动还差 {gap} 可用内存。请先释放内存。",
                start_required_bytes=start_required, reserve_bytes=calibration.reserve_bytes,
            )
    elif available < required:
        return ImportMemoryDecision(available, required, memory, "当前系统余量不足以尝试打开此文件。")
    attempt = ImportMemoryAttempt(
        replace(limits, max_memory_bytes=memory, max_output_bytes=output),
        worker, receive, calibration.reserve_bytes, format_key, prepare,
        start_required_bytes=start_required,
    )
    return ImportMemoryDecision(
        available, required, memory, attempt=attempt,
        start_required_bytes=start_required, reserve_bytes=calibration.reserve_bytes,
    )


# Cold reader baselines rounded above observations. Foreground reserve also
# covers the platform's observed transient system pressure. See verification note.
_HEAD_HDF_CALIBRATION = {
    "darwin": (96 * _MIB, 32 * _MIB, 512 * _MIB),
    "win32": (128 * _MIB, 32 * _MIB, 384 * _MIB),
}


@dataclass(frozen=True)
class HeadHdfAttempt:
    limits: ImportLimits
    receive_bytes: int
    reserve_bytes: int


@dataclass(frozen=True)
class HeadHdfAttemptDecision:
    available: int | None
    required: int | None
    reserve: int | None
    reason: str = ""
    attempt: HeadHdfAttempt | None = None

    def user_text(self):
        lines = []
        if self.available is not None:
            lines.append(f"系统当前可用内存{_approx_mib(self.available)}。")
        if self.required is not None:
            lines.append(f"预计峰值{_approx_mib(self.required)}，需保留{_approx_mib(self.reserve)}给系统和前台。")
        if self.reason:
            lines.append(self.reason)
        return "\n".join(lines)


def plan_head_hdf_attempt(facts, limits, *, available, platform, monitoring_ready):
    """Parent policy. The caller establishes ordinary-open provenance and identity."""
    estimate = facts.head_hdf_memory if isinstance(facts, ImportResourceFacts) else None
    available = _quantity(available)
    if (estimate is None or facts.limit != limits.max_memory_bytes
            or facts.requested != estimate.admission_bytes):
        return HeadHdfAttemptDecision(available, None, None, _ATTEMPT_NO_ESTIMATE_REASON)
    if not monitoring_ready or platform not in _HEAD_HDF_CALIBRATION or available is None:
        return HeadHdfAttemptDecision(available, None, None, "当前无法可靠监测读取进程或系统可用内存。")
    baseline, margin, reserve = _HEAD_HDF_CALIBRATION[platform]
    worker_peak = max(estimate.read, estimate.build, estimate.write) + baseline + margin
    memory = max(worker_peak, 2 * estimate.output)
    required = max(memory, estimate.receive_bytes)
    if required > sys.maxsize:
        return HeadHdfAttemptDecision(available, required, reserve, "估算超出平台可用的额度范围。")
    if required > available - reserve:
        return HeadHdfAttemptDecision(available, required, reserve, "当前系统余量不足以尝试打开此文件。")
    attempt = HeadHdfAttempt(
        replace(limits, max_memory_bytes=memory, max_output_bytes=estimate.output),
        estimate.receive_bytes, reserve,
    )
    return HeadHdfAttemptDecision(available, required, reserve, attempt=attempt)


@dataclass(frozen=True)
class AnalysisRequestHold:
    """One prepare request. Releasing it does not change import ``used_bytes``."""

    token: int
    nbytes: int
    label: str
    released: bool


@dataclass(frozen=True)
class LifecycleRecord:
    """A live native buffer note. It is not part of the cumulative admission."""

    token: int
    kind: str
    nbytes: int
    label: str
    released: bool


_LIFECYCLE_KINDS = frozenset({"raw", "time", "physical", "validity"})


_LEDGER_LABEL_CAP = 64
LEDGER_FOLDED_LABEL = "其余分项合计"


class ImportBudget:
    def __init__(self, limits=None):
        self.limits = limits if limits is not None else default_limits()
        self.used_bytes = 0
        self.reserve_calls = 0
        # Admitted bytes per (label, unit) in first-seen order. Readers may
        # charge one label millions of times (ASC per frame); keeping one
        # entry per call made the refusal envelope outgrow outcome.json.
        self._ledger = {}
        self._ledger_folded = 0
        self._lifecycle = []
        self._analysis_requests = []
        self._analysis_outstanding = 0

    @property
    def _components(self):
        """Admitted ``(label, bytes, unit)`` totals; labels past the cap are folded."""
        items = [(label, amount, unit) for (label, unit), amount in self._ledger.items()]
        if self._ledger_folded:
            items.append((LEDGER_FOLDED_LABEL, self._ledger_folded, "bytes"))
        return tuple(items)

    def _refusal_components(self, label, nbytes, components):
        """At most ``_MAX_COMPONENTS`` items, so the parent's cut keeps the refused one.

        The ledger keeps first-seen order; what does not fit is folded into one
        total placed before the refused item and the caller's own breakdown.
        """
        tail = ((label, int(nbytes), "bytes"), *components)[:_MAX_COMPONENTS - 1]
        ledger = self._components
        room = _MAX_COMPONENTS - len(tail)
        if len(ledger) > room:
            keep = room - 1
            folded = sum(amount for _label, amount, _unit in ledger[keep:])
            ledger = (*ledger[:keep], (LEDGER_FOLDED_LABEL, folded, "bytes"))
        return (*ledger, *tail)

    def reserve(self, nbytes, *, label, phase="admission",
                estimate_basis="cumulative_admission", components=(), head_hdf_memory=None):
        nbytes = operator.index(nbytes)
        if nbytes < 0:
            raise ValueError(f"{label}: negative allocation")
        requested = self.used_bytes + nbytes
        if requested > self.limits.max_memory_bytes or nbytes > sys.maxsize:
            raise ImportResourceError(
                label, requested, self.limits.max_memory_bytes,
                resource_kind="memory_estimate", unit="bytes",
                phase=phase, estimate_basis=estimate_basis,
                components=self._refusal_components(label, nbytes, components),
                head_hdf_memory=head_hdf_memory,
            )
        self.used_bytes = requested
        self.reserve_calls += 1
        key = (label, "bytes")
        if key in self._ledger:
            self._ledger[key] += nbytes
        elif len(self._ledger) < _LEDGER_LABEL_CAP:
            self._ledger[key] = int(nbytes)
        else:
            self._ledger_folded += nbytes

    def reserve_array(self, shape, dtype, *, copies=1, label, phase="admission",
                      estimate_basis="cumulative_admission"):
        import numpy as np
        dtype = np.dtype(dtype)
        if dtype.hasobject:
            raise ValueError(f"{label}: object arrays have no bounded numeric size")
        copies = operator.index(copies)
        if copies <= 0:
            raise ValueError(f"{label}: copies must be positive")
        elements = 1
        for size in shape:
            size = operator.index(size)
            if size < 0 or size > sys.maxsize:
                raise ValueError(f"{label}: invalid array shape")
            elements *= size
        self.reserve(elements * dtype.itemsize * copies, label=label,
                     phase=phase, estimate_basis=estimate_basis)

    def record_lifecycle(self, nbytes, *, kind, label):
        """Note one live native buffer.

        ``used_bytes`` stays the monotonic admission total. Releasing a note
        does not give that admission back and does not change ``reserve``.
        """
        if type(kind) is not str or kind not in _LIFECYCLE_KINDS:
            raise ValueError("lifecycle kind must be raw, time, physical, or validity")
        nbytes = operator.index(nbytes)
        if nbytes < 0:
            raise ValueError(f"{label}: negative lifecycle size")
        token = len(self._lifecycle)
        self._lifecycle.append(LifecycleRecord(
            token, kind, int(nbytes), str(label), False,
        ))
        return token

    def release_lifecycle(self, token):
        """Mark one live note released. ``used_bytes`` is left unchanged."""
        token = operator.index(token)
        current = self._lifecycle[token]
        if current.released:
            return
        self._lifecycle[token] = LifecycleRecord(
            current.token, current.kind, current.nbytes, current.label, True,
        )

    def lifecycle_snapshot(self):
        return tuple(self._lifecycle)

    def analysis_request_outstanding(self):
        """Bytes held by prepare requests. Independent of monotonic ``used_bytes``."""
        return int(self._analysis_outstanding)

    def open_analysis_request(self, nbytes, *, label):
        """Hold one prepare peak against this owner's memory cap.

        The hold is not an import admission and does not change ``used_bytes``.
        Live sources, bound results, the prepare cache and sibling tasks are
        not included; those remain the unfinished application ledger.
        """
        nbytes = operator.index(nbytes)
        if nbytes < 0:
            raise ValueError(f"{label}: negative analysis request")
        requested = self._analysis_outstanding + nbytes
        if requested > self.limits.max_memory_bytes or nbytes > sys.maxsize:
            raise ImportResourceError(
                label, requested, self.limits.max_memory_bytes,
                resource_kind="memory_estimate", unit="bytes",
                phase="analysis_request", estimate_basis="request_peak",
                components=((str(label), int(nbytes), "bytes"),),
            )
        token = len(self._analysis_requests)
        self._analysis_requests.append(AnalysisRequestHold(
            token, int(nbytes), str(label), False,
        ))
        self._analysis_outstanding = requested
        return token

    def release_analysis_request(self, token):
        """Return one prepare hold. A second release is a no-op.

        ``used_bytes`` stays where import admission left it.
        """
        token = operator.index(token)
        current = self._analysis_requests[token]
        if current.released:
            return
        self._analysis_outstanding -= current.nbytes
        self._analysis_requests[token] = AnalysisRequestHold(
            current.token, current.nbytes, current.label, True,
        )

    def check_channels(self, count, *, label, phase="admission",
                       estimate_basis="declared_count"):
        count = operator.index(count)
        if count < 0:
            raise ValueError(f"{label}: negative channel count")
        if count > self.limits.max_channels:
            raise ImportResourceError(
                label, resource_kind="channel_count", unit="count",
                requested=count, limit=self.limits.max_channels,
                phase=phase, estimate_basis=estimate_basis,
                components=((label, count, "count"),),
            )


_CURRENT_BUDGET = ContextVar("import_allocation_budget", default=None)


def get_import_budget():
    budget = _CURRENT_BUDGET.get()
    return budget if budget is not None else ImportBudget()


def active_import_budget():
    """Budget installed by ``budget_context``, or None.

    Unlike ``get_import_budget``, this does not create a throwaway ledger and
    does not query available memory.
    """
    return _CURRENT_BUDGET.get()


def analysis_request_byte_limit(budget=None) -> int:
    """Effective byte ceiling for one analysis prepare request.

    Uses the active owner's memory cap when a budget is installed, and never
    exceeds the historical 512 MiB prepare ceiling. ``used_bytes`` is not read.
    This is not the application peak: live sources, bound results, the byte
    LRU and concurrent tasks are still uncharged.
    """
    if budget is None:
        budget = _CURRENT_BUDGET.get()
    if budget is None:
        return _ANALYSIS_REQUEST_CEILING
    cap = operator.index(budget.limits.max_memory_bytes)
    if cap <= 0:
        raise ValueError("analysis request limit must be positive")
    if cap < _ANALYSIS_REQUEST_CEILING:
        return int(cap)
    return _ANALYSIS_REQUEST_CEILING


@contextmanager
def budget_context(limits=None):
    budget = ImportBudget(limits)
    token = _CURRENT_BUDGET.set(budget)
    try:
        yield budget
    finally:
        _CURRENT_BUDGET.reset(token)


# ---------------------------------------------------------------------------
# CAN log decode budget (follow-up plan 2026-12-10 T5)
# ---------------------------------------------------------------------------

#: Label of the GUI pre-check refusal, before any decode child runs.
CAN_DECODE_ESTIMATE_LABEL = "CAN decode estimate"
CAN_DECODED_OUTPUT_COMPONENT = "CAN decoded output (estimate)"
CAN_DECODE_MEMORY_COMPONENT = "CAN decode memory (estimate)"
# Ledger labels of the CAN decode child (``can_columns`` / ``can_decode``).
_CAN_DECODE_LABEL_PREFIXES = (
    "CAN decoded signals", "CAN decode working set", "CAN retained frames",
)


_BLF_RESERVE = 2 * _GIB
_BLF_AUTO = "blf_dbc_probe_estimate"
_BLF_UNKNOWN = "blf_dbc_probe_memory_unknown"


@dataclass(frozen=True)
class BlfDecodeLimits(ImportLimits):
    """Parent-only automatic limits for one BLF decode with a complete estimate."""

    needed_bytes: int = 0
    reserve_bytes: int = 0
    estimate_basis: str = _BLF_UNKNOWN

    @classmethod
    def current(cls, base, *, needed_bytes):
        available = _quantity(_available_memory_bytes())
        if available is None:
            return cls(**asdict(base), needed_bytes=needed_bytes)
        memory, reserve = cls._budget(available, needed_bytes)
        limits = replace(base, max_memory_bytes=memory, max_output_bytes=memory // 2)
        return cls(**asdict(limits), needed_bytes=needed_bytes, estimate_basis=_BLF_AUTO,
                   reserve_bytes=reserve)

    @staticmethod
    def _budget(available, needed_bytes):
        ordinary = min(_DEFAULT_BUDGET_CAP, max(2, available // _DEFAULT_BUDGET_FREE_SHARE))
        expanded = min(_DEFAULT_BUDGET_CAP, 3 * available // 8, available - _BLF_RESERVE)
        # Small jobs keep the ordinary share and never acquire an extra guard.
        if needed_bytes <= ordinary or expanded <= ordinary:
            return ordinary, 0
        return expanded, _BLF_RESERVE

    def before_start(self, available):
        """Allow minor drift along the reserve boundary, never a partial decode."""
        if available is not None and available < self.max_memory_bytes + self.reserve_bytes:
            memory, _ = self._budget(available, self.needed_bytes)
            if self.needed_bytes <= memory < self.max_memory_bytes:
                return replace(self, max_memory_bytes=memory, max_output_bytes=memory // 2)
        return self


def can_decode_required_bytes(decoded_bytes, memory_bytes, process_bytes=None):
    """Budget a CAN decode needs, or None without an estimate.

    The budget limits three things: the child's ledger, twice the output
    (whose limit is half the budget), and the child's resident size. A
    decode admitted on the first two alone is stopped halfway by the third.
    """
    if _quantity(decoded_bytes) is None or _quantity(memory_bytes) is None:
        return None
    return max(memory_bytes, 2 * decoded_bytes, _quantity(process_bytes) or 0)


class CanDecodeBudgetRefusal(ImportResourceError):
    """The probe's estimate cannot fit this import's budget; nothing was decoded.

    Raised in the GUI before ``load_can_log`` is sent. ``requested`` is the
    budget the decode needs (:func:`can_decode_required_bytes`), ``limit``
    the current budget. It is only a pre-check: a decode it lets through is
    still admitted by the child's own ledger.
    """

    code = "resource_limit"
    stage = "can_decode_precheck"


def can_decode_budget_refusal(decoded_bytes, memory_bytes, limits, process_bytes=None):
    """``CanDecodeBudgetRefusal`` when the estimate exceeds ``limits``, else None.

    The memory budget, the output limit and the expected resident size of
    the child, where known, are checked. Without an
    estimate (an older or incomplete probe) there is nothing to refuse on.
    """
    needed = can_decode_required_bytes(decoded_bytes, memory_bytes, process_bytes)
    if needed is None:
        return None
    if (max(memory_bytes, _quantity(process_bytes) or 0) <= limits.max_memory_bytes
            and decoded_bytes <= limits.max_output_bytes):
        return None
    return CanDecodeBudgetRefusal(
        CAN_DECODE_ESTIMATE_LABEL,
        resource_kind="memory_estimate", unit="bytes",
        requested=needed, limit=limits.max_memory_bytes,
        phase="can_decode_precheck",
        estimate_basis=(limits.estimate_basis if isinstance(limits, BlfDecodeLimits)
                        else "can_dbc_probe_estimate"),
        components=(
            (CAN_DECODED_OUTPUT_COMPONENT, decoded_bytes, "bytes"),
            (CAN_DECODE_MEMORY_COMPONENT, memory_bytes, "bytes"),
            ("output limit", limits.max_output_bytes, "bytes"),
        ),
    )


def _mib_text(nbytes):
    return f"约 {max(1, (int(nbytes) + _MIB // 2) // _MIB):,} MiB"


def can_decode_budget_text(needed_budget, current_budget, *, decoded_bytes=None,
                           at_least=False, estimate_basis=""):
    """Plain explanation of a CAN decode that does not fit the import budget.

    Invert the policy that admitted this call. ``at_least`` marks a child's
    refusal at the first allocation that crossed the limit.
    """
    need = "至少需要" if at_least else "需要"
    decoded = (f"（其中解码结果{_mib_text(decoded_bytes)}）"
               if _quantity(decoded_bytes) is not None else "")
    head = (f"本次未导入此文件。这份 CAN 日志按所选 DBC 解码{need}{_mib_text(needed_budget)} "
            f"导入内存{decoded}，")
    if needed_budget > _DEFAULT_BUDGET_CAP:
        return head + (
            f"超过单次导入的上限{_mib_text(_DEFAULT_BUDGET_CAP)}（空闲内存再多也不会提高），"
            "这份日志无法按所选 DBC 一次打开。请换成只含所需报文的 DBC。")
    if estimate_basis == _BLF_UNKNOWN:
        return head + (f"本次导入上限为{_mib_text(current_budget)}。"
                       "无法获取系统当前空闲内存，未提高上限。请稍后重试。")
    if estimate_basis == _BLF_AUTO:
        # Retry still uses the original probe. After a child refusal the
        # probe may fit the ordinary share before the actual decode does,
        # so the expansion cannot be relied on even if it was active now.
        required = needed_budget * _DEFAULT_BUDGET_FREE_SHARE
        if not at_least:
            required = min(required, max((8 * needed_budget + 2) // 3,
                                         needed_budget + _BLF_RESERVE))
        free_gib = math.ceil(required * 10 / _GIB) / 10
        advice = "按普通额度保守估算，建议" if at_least else "建议"
        return head + (f"按当前空闲内存，单次导入最多{_mib_text(current_budget)}。"
                       f"{advice}待空闲内存达到约 {free_gib:.1f} GiB 后重试。"
                       "实际内存需求可能更高。")
    free_gb = math.ceil(needed_budget * _DEFAULT_BUDGET_FREE_SHARE * 10 / _GIB) / 10
    after = " 以上后" if at_least else " 后"
    return head + (f"按当前空闲内存，单次导入最多{_mib_text(current_budget)}。"
                   f"关闭其他程序、空闲内存达到约 {free_gb:.1f} GB{after}再打开即可；"
                   "也可以换成只含所需报文的 DBC。")


_CAN_DECODE_OVER_OUTPUT_TEXT = (
    "本次未导入此文件。这份 CAN 日志按所选 DBC 解码后的结果超过单次导入的输出上限"
    "（按当前空闲内存计算）。关闭其他程序、空闲内存更多时再打开即可；"
    "也可以换成只含所需报文的 DBC。"
)


def _can_decode_body(facts, can_log_decode, blf_limits):
    """The CAN decode wording, or None when ``facts`` is not a CAN decode refusal."""
    kind = facts.resource_kind
    if (facts.label == CAN_DECODE_ESTIMATE_LABEL and kind == "memory_estimate"
            and facts.numbers_available):
        decoded = next((item.amount for item in facts.components
                        if item.name == CAN_DECODED_OUTPUT_COMPONENT), None)
        return can_decode_budget_text(facts.requested, facts.limit, decoded_bytes=decoded,
                                      estimate_basis=facts.estimate_basis)
    if not can_log_decode:
        return None
    basis = blf_limits.estimate_basis if blf_limits is not None else ""
    if (kind == "memory_estimate" and facts.numbers_available
            and facts.label.startswith(_CAN_DECODE_LABEL_PREFIXES)):
        return can_decode_budget_text(facts.requested, facts.limit, at_least=True,
                                      estimate_basis=basis)
    if kind == "output_transfer" and facts.numbers_available:
        # The output limit is half the budget.
        return can_decode_budget_text(2 * facts.requested, 2 * facts.limit,
                                      decoded_bytes=facts.requested, at_least=True, estimate_basis=basis)
    if kind == "output_transfer":
        if blf_limits is not None:
            return "本次未导入此文件。BLF 解码结果超过输出上限，无法估算完整导入所需的空闲内存。"
        return _CAN_DECODE_OVER_OUTPUT_TEXT
    return None


def _unknown_facts(*, kind="unknown", phase="", estimate_basis="", label=""):
    return ImportResourceFacts(
        resource_kind=kind,
        unit="",
        requested=None,
        limit=None,
        phase=phase,
        estimate_basis=estimate_basis,
        components=(),
        label=label,
        recheck_allowed=False,
        supported=False,
        numbers_available=False,
    )


def _parsed_components(raw):
    if not isinstance(raw, list):
        return ()
    items = []
    for entry in raw:
        if len(items) >= _MAX_COMPONENTS:
            break
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        amount = _quantity(entry.get("amount"))
        unit = entry.get("unit")
        if (type(name) is not str or not name or amount is None
                or type(unit) is not str or unit not in RESOURCE_UNITS):
            continue
        items.append(ImportResourceComponent(_bounded_text(name, _MAX_COMPONENT_NAME), amount, unit))
    return tuple(items)


def parse_resource_envelope(payload):
    """Validate one bounded JSON object. Hostile or legacy payloads never raise."""
    if not isinstance(payload, dict):
        return _unknown_facts()
    if payload.get("schema", 1) != 1:
        return _unknown_facts()
    phase = _bounded_text(payload.get("phase", ""), _MAX_PHASE)
    basis = _bounded_text(payload.get("estimate_basis", ""), _MAX_BASIS)
    label = _bounded_text(payload.get("label", ""), _MAX_LABEL)
    kind_raw = payload.get("resource_kind")
    if type(kind_raw) is not str or not kind_raw or len(kind_raw) > _MAX_KIND or kind_raw not in RESOURCE_KINDS:
        token = kind_raw if type(kind_raw) is str and kind_raw.isidentifier() and len(kind_raw) <= _MAX_KIND else "unknown"
        return _unknown_facts(kind=token, phase=phase, estimate_basis=basis, label=label)
    expected_unit = _KIND_UNITS[kind_raw]
    unit_ok = payload.get("unit", expected_unit) == expected_unit
    requested = None
    limit = None
    if unit_ok:
        if "requested" in payload and payload.get("requested") is not None:
            requested = _quantity(payload.get("requested"))
        if "limit" in payload and payload.get("limit") is not None:
            limit = _quantity(payload.get("limit"))
    numbers_available = requested is not None and limit is not None
    head_hdf_memory = None
    if (type(payload.get("schema")) is int and kind_raw == "memory_estimate"
            and payload.get("unit") == "bytes" and basis == HEAD_HDF_ESTIMATE_BASIS
            and numbers_available and requested > limit
            and not (set(payload) - {"schema", "resource_kind", "unit", "phase", "estimate_basis",
                                     "label", "requested", "limit", "components", "head_hdf_memory"})):
        estimate = HeadHdfMemoryEstimate.from_wire(payload.get("head_hdf_memory"))
        if estimate is not None and phase == estimate.phase and requested == estimate.admission_bytes:
            head_hdf_memory = estimate
    return ImportResourceFacts(
        resource_kind=kind_raw,
        unit=expected_unit if unit_ok else "",
        requested=requested,
        limit=limit,
        phase=phase,
        estimate_basis=basis,
        components=_parsed_components(payload.get("components")),
        label=label,
        recheck_allowed=kind_raw == "memory_estimate" and unit_ok,
        supported=True,
        numbers_available=numbers_available,
        head_hdf_memory=head_hdf_memory,
    )


def _bare_envelope(kind, unit, basis, *, phase, label):
    return {
        "schema": 1,
        "resource_kind": kind,
        "unit": unit,
        "phase": _bounded_text(phase, _MAX_PHASE),
        "estimate_basis": basis,
        "label": label,
    }


def envelope_for_known_resource(exc, *, phase=""):
    """Structured facts for exceptions that already carry them. Never invents sizes."""
    if isinstance(exc, ImportResourceError):
        payload = exc.to_envelope()
        if phase and not payload.get("phase"):
            payload["phase"] = _bounded_text(phase, _MAX_PHASE)
        return payload
    if isinstance(exc, MemoryError):
        return _bare_envelope("memory_error", "bytes", "memory_error",
                              phase=phase or "runtime", label="MemoryError")
    quota = getattr(errno, "EDQUOT", None)
    if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, quota if quota is not None else -1):
        basis = "os_edquot" if quota is not None and exc.errno == quota else "os_enospc"
        return _bare_envelope("temp_disk", "bytes", basis, phase=phase or "storage", label="temp_disk")
    return None


def output_transfer_envelope(*, phase, label="output_transfer"):
    return _bare_envelope("output_transfer", "bytes", "transport_limit",
                          phase=phase or "transfer", label=label)


def worker_memory_envelope(*, requested, limit, phase):
    return {
        "schema": 1,
        "resource_kind": "worker_memory",
        "unit": "bytes",
        "requested": int(requested),
        "limit": int(limit),
        "phase": _bounded_text(phase, _MAX_PHASE),
        "estimate_basis": "worker_rss",
        "label": "worker_rss",
    }


def diagnostic_output_envelope(*, requested, limit, phase):
    return {
        "schema": 1,
        "resource_kind": "diagnostic_output",
        "unit": "bytes",
        "requested": int(requested),
        "limit": int(limit),
        "phase": _bounded_text(phase, _MAX_PHASE),
        "estimate_basis": "diagnostic_bytes",
        "label": "diagnostic_output",
    }


def clamp_resource_detail(detail):
    text = "" if detail is None else str(detail)
    if len(text) <= MAX_RESOURCE_DETAIL_CHARS:
        return text, False
    return text[-MAX_RESOURCE_DETAIL_CHARS:], True


def _coerce(error, *, message=None, stage=None, detail=None, request_id=None):
    if isinstance(error, ImportResourceFacts):
        return (error, message or "", stage or error.phase, detail or "", request_id or "")
    if isinstance(error, ImportResourceError):
        facts = parse_resource_envelope(error.to_envelope())
        return (
            facts,
            str(error) if message is None else message,
            error.phase if stage is None else stage,
            "" if detail is None else detail,
            "" if request_id is None else request_id,
        )
    if isinstance(error, dict):
        facts = parse_resource_envelope(error)
        return (facts, message or "", stage or facts.phase, detail or "", request_id or "")
    code = getattr(error, "code", None)
    if code is None and not hasattr(error, "resource"):
        raise TypeError(f"unsupported resource error value: {type(error).__name__}")
    if code not in (None, "resource_limit"):
        return (
            None,
            str(error) if message is None else message,
            getattr(error, "stage", "") if stage is None else stage,
            getattr(error, "detail", "") if detail is None else detail,
            getattr(error, "request_id", "") if request_id is None else request_id,
        )
    facts = getattr(error, "resource", None)
    if not isinstance(facts, ImportResourceFacts):
        facts = _unknown_facts()
    return (
        facts,
        str(error) if message is None else message,
        (getattr(error, "stage", "") or facts.phase) if stage is None else stage,
        getattr(error, "detail", "") if detail is None else detail,
        getattr(error, "request_id", "") if request_id is None else request_id,
    )


def _approx_mib(nbytes):
    rounded = (int(nbytes) + _MIB // 2) // _MIB
    if nbytes > 0 and rounded == 0:
        return "不足 1 MiB"
    return f"约{rounded} MiB"


def _multirate_reason(facts):
    if not facts.supported:
        return ""
    if facts.resource_kind == "memory_estimate" and facts.phase == "mdf_shared_axis":
        return "公共时间轴超出内存预算。"
    return {
        "worker_memory": "读取内存超过预算。",
        "memory_error": "读取文件时内存不足。",
    }.get(facts.resource_kind, "")


def _user_body(facts, original, *, multirate_available=False, can_log_decode=False, blf_limits=None,
               attempt_ruled_out=False):
    if not facts.supported:
        lines = [f"本次未导入此文件。{ESTIMATE_UNAVAILABLE}。"]
        if original:
            lines.append(original)
        return "\n".join(lines)
    can_text = _can_decode_body(facts, can_log_decode, blf_limits)
    if can_text is not None:
        return can_text
    kind = facts.resource_kind
    if multirate_available and (reason := _multirate_reason(facts)):
        return (reason + "\n开启多采样率可按各通道的原始时间重新加载。"
                "\n以后新开的 MF4 也会使用此设置，可在文件区右上角的链接菜单关闭。")
    if (attempt_ruled_out and kind == "memory_estimate" and facts.numbers_available
            and facts.requested > _DEFAULT_BUDGET_CAP):
        # Neither way in is left: the automatic budget never passes its cap.
        requested, cap = _approx_mib(facts.requested), _approx_mib(_DEFAULT_BUDGET_CAP)
        need = "已" if requested == cap else f"{requested}，"
        return (f"本次未导入此文件。预计导入资源需求{need}超过单次导入的上限（{cap}）。\n"
                "关闭其他程序不会提高这个上限。")
    if kind == "memory_estimate" and facts.numbers_available:
        requested = _approx_mib(facts.requested)
        limit = _approx_mib(facts.limit)
        if facts.requested > facts.limit and requested == limit:
            # A cumulative reservation stops on the first over-budget batch.
            # The rejected total does not cover the rest of the file.
            message = (
                f"读取过程中累计估算已超过当前预算（{limit}），完整导入所需内存尚未确定。"
                if facts.estimate_basis == "cumulative_admission"
                else f"预计导入资源需求已超过当前预算（{limit}）。"
            )
        else:
            message = f"预计导入资源需求{requested}，当前预算{limit}。"
        return (
            f"本次未导入此文件。{message}\n"
            "可关闭不需要的来源或其他占用内存的程序。"
        )
    if kind == "memory_estimate":
        return (
            f"本次未导入此文件。{ESTIMATE_UNAVAILABLE}。\n"
            "可关闭不需要的来源或其他占用内存的程序。"
        )
    if kind == "worker_memory" and facts.numbers_available:
        return (
            f"本次未导入此文件。读取进程监测到内存{_approx_mib(facts.requested)}，"
            f"当前预算{_approx_mib(facts.limit)}。请关闭不需要的来源后重新打开文件。"
        )
    if kind == "worker_memory":
        return f"本次未导入此文件。读取进程内存超过预算（{ESTIMATE_UNAVAILABLE}）。请关闭不需要的来源后重试。"
    if kind == "blf_memory_pressure" and facts.numbers_available:
        return (f"本次 BLF 导入已停止。系统空闲内存{_approx_mib(facts.requested)}，"
                f"当前阶段至少需要{_approx_mib(facts.limit)}。可关闭其他程序后重试。")
    if kind == "blf_monitor_unavailable":
        return "本次 BLF 导入已停止。无法继续可靠地监测读取进程或系统空闲内存。"
    if kind in {"import_memory_pressure", "import_monitor_unavailable"}:
        where = f"在「{facts.phase}」阶段" if facts.phase else ""
        stopped = f"本次尝试已{where}停止。"
        if kind == "import_monitor_unavailable":
            return stopped + "无法继续可靠地监测读取进程或系统可用内存。"
        if not facts.numbers_available:
            return stopped + "系统可用内存不足。"
        return (f"{stopped}系统当前可用内存 {facts.requested // _MIB:,} MiB，"
                f"完成当前阶段至少需要 {_upward_mib(facts.limit)}。")
    if kind == "head_hdf_memory_pressure" and facts.numbers_available:
        return (
            f"本次尝试已停止。系统当前可用内存{_approx_mib(facts.requested)}，"
            f"完成当前阶段需保留{_approx_mib(facts.limit)}。"
        )
    if kind == "head_hdf_monitor_unavailable":
        return "本次尝试已停止。无法继续可靠地监测读取进程或系统可用内存。"
    if kind == "memory_error":
        return f"本次未导入此文件。读取进程报告内存不足（{ESTIMATE_UNAVAILABLE}）。请关闭占用内存的程序后重试。"
    if kind == "output_transfer" and facts.numbers_available:
        return (
            f"本次未导入此文件。读取结果传输量{_approx_mib(facts.requested)}，"
            f"输出上限{_approx_mib(facts.limit)}。"
        )
    if kind == "output_transfer":
        return f"本次未导入此文件。读取结果的传输量超过输出上限。{ESTIMATE_UNAVAILABLE}。"
    if kind == "temp_disk":
        import tempfile

        try:
            where = tempfile.gettempdir()
        except FileNotFoundError:
            where = "系统临时目录"
        if facts.estimate_basis == "os_edquot":
            return f"临时磁盘配额已用尽。请清理 {where} 所在磁盘的个人文件后重试。"
        size = (f"需{_approx_mib(facts.requested)}，可用{_approx_mib(facts.limit)}"
                if facts.numbers_available else ESTIMATE_UNAVAILABLE)
        return f"临时磁盘空间不足（{size}）。请清理 {where} 所在磁盘后重试。"
    if kind == "channel_count" and facts.numbers_available:
        return (
            f"本次未导入此文件。通道数量为 {facts.requested:,}，"
            f"当前上限为 {facts.limit:,}。"
        )
    if kind == "channel_count":
        return f"本次未导入此文件。通道数量超过上限。{ESTIMATE_UNAVAILABLE}。"
    if kind == "file_count" and facts.numbers_available:
        return (
            f"本次未导入此文件。文件数量为 {facts.requested:,}，"
            f"当前上限为 {facts.limit:,}。"
        )
    if kind == "file_count":
        return f"本次未导入此文件。文件数量超过上限。{ESTIMATE_UNAVAILABLE}。"
    if kind == "diagnostic_output" and facts.numbers_available:
        return (
            f"本次未导入此文件。诊断输出{_approx_mib(facts.requested)}，"
            f"上限{_approx_mib(facts.limit)}。"
        )
    if kind == "diagnostic_output":
        return f"本次未导入此文件。读取进程的诊断输出超过上限。{ESTIMATE_UNAVAILABLE}。"
    return f"本次未导入此文件。{ESTIMATE_UNAVAILABLE}。"


def resource_user_text(error, *, message=None, multirate_available=False,
                       can_log_decode=False, blf_limits=None, attempt_ruled_out=False):
    """Ordinary copy. Quantities come from structured fields, never from prose.

    ``can_log_decode`` says the refused call decoded a CAN log with a DBC
    (``load_can_log``); its budget refusals then read as the CAN pre-check
    does. The pre-check's own refusal is recognised by its label.
    ``attempt_ruled_out`` says no one-time attempt can follow, so a need above
    the automatic cap must not advise freeing memory.
    """
    facts, original, _stage, _detail, _request_id = _coerce(error, message=message)
    if facts is None:
        return original
    return _user_body(facts, original, multirate_available=multirate_available,
                      can_log_decode=can_log_decode, blf_limits=blf_limits,
                      attempt_ruled_out=attempt_ruled_out)


def resource_technical_detail(error, *, message=None, stage=None, detail=None, request_id=None):
    """Exact quantities, breakdown, phase and log locator for the copy action."""
    facts, original, stage_value, detail_value, request = _coerce(
        error, message=message, stage=stage, detail=detail, request_id=request_id)
    if facts is None:
        lines = ["本次失败不是资源预算拒绝。"]
        if original:
            lines.append(f"原始说明：{original}")
        if detail_value:
            lines.append(detail_value)
        return "\n".join(lines)
    lines = [
        f"阶段：{facts.phase or stage_value or '未提供'}",
        f"资源类型：{facts.resource_kind}",
        f"单位：{facts.unit or '未提供'}",
    ]
    if facts.supported and facts.numbers_available:
        lines.append(f"估算请求：{facts.requested:,} {facts.unit}")
        lines.append(f"上限：{facts.limit:,} {facts.unit}")
        lines.append("估算请求供核对。进程是否持有这些字节，要以运行监测为准。")
    else:
        lines.append(f"估算：{ESTIMATE_UNAVAILABLE}")
    if facts.label:
        lines.append(f"技术标签：{facts.label}")
    if facts.estimate_basis:
        lines.append(f"估算依据：{facts.estimate_basis}")
    for item in facts.components:
        lines.append(f"分项：{item.name} = {item.amount:,} {item.unit}")
    if facts.head_hdf_memory is not None:
        estimate = facts.head_hdf_memory
        for name, amount in (
            ("写传输结果峰值", estimate.write), ("传输磁盘上界", estimate.disk),
            ("传输数值记账上界", estimate.numeric), ("接收与准备峰值", estimate.receive_bytes),
        ):
            lines.append(f"分项：{name} = {amount:,} bytes")
    if request:
        lines.append(f"日志定位：request_id={request}")
    else:
        lines.append("日志定位：应用日志中的 Import 失败记录")
    if stage_value and stage_value != facts.phase:
        lines.append(f"经纪阶段：{stage_value}")
    if original:
        lines.append(f"原始说明：{original}")
    if detail_value:
        lines.append("原始详情：")
        lines.append(detail_value)
    return "\n".join(lines)


def resource_action_ids(error, *, multirate_available=False):
    """Stable action ids. Chinese button labels are not part of this contract."""
    facts, *_rest = _coerce(error)
    if facts is None:
        return ()
    actions = list(_BASE_ACTIONS)
    if multirate_available and _multirate_reason(facts):
        actions.append(ACTION_MULTIRATE_RETRY)
    return tuple(actions)


def resource_recheck_allowed(error):
    """Only memory-estimate refusals qualify for the one-time budget assessment."""
    facts, *_rest = _coerce(error)
    return bool(facts and facts.recheck_allowed)
