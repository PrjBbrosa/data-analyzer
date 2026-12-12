"""UI-neutral, serializable facts about one completed source import.

Missing metadata is unknown, not a successful validation. Parsers retain their
public return shapes and own recovery decisions; this module only carries facts.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import json
import math
from numbers import Integral, Real


_STATES = {"complete": 0, "warning": 1, "partial": 2}


def _plain(value):
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    raise TypeError(f"unsupported import diagnostic value: {type(value).__name__}")


def make_import_issue(code, message, *, severity="warning", action="retained", **details):
    if severity not in {"warning", "partial"}:
        raise ValueError(f"invalid import issue severity: {severity}")
    return {"code": str(code), "message": str(message), "severity": severity,
            "action": str(action), **_plain(details)}


def _issue_key(issue):
    return json.dumps(issue, ensure_ascii=False, sort_keys=True, allow_nan=False)


def set_import_diagnostics(metadata, issues, *, source_kind=None, **counts):
    unique = []
    seen = set()
    for raw in issues:
        issue = _plain(raw)
        if issue.get("severity") not in {"warning", "partial"}:
            raise ValueError("import issue requires warning or partial severity")
        key = _issue_key(issue)
        if key not in seen:
            seen.add(key)
            unique.append(issue)
    state = max((item["severity"] for item in unique), key=_STATES.get,
                default="complete")
    payload = {
        "schema": 1, "state": state,
        "source_kind": str(source_kind or metadata.get("source_kind") or ""),
        "counts": _plain(counts), "issues": unique,
    }
    metadata["import_diagnostics"] = payload
    return payload


def get_import_diagnostics(metadata):
    if not isinstance(metadata, Mapping):
        return None
    payload = metadata.get("import_diagnostics")
    if (not isinstance(payload, Mapping) or payload.get("schema") != 1
            or payload.get("state") not in _STATES
            or not isinstance(payload.get("issues"), (list, tuple))):
        return None
    return deepcopy(dict(payload))


def aggregate_import_diagnostics(source_metadatas):
    """Aggregate a file card's logical sources, never summing shared counts."""
    payloads = []
    issues = []
    seen = set()
    unknown = 0
    for metadata in source_metadatas:
        payload = get_import_diagnostics(metadata)
        if payload is None:
            unknown += 1
            continue
        payloads.append(payload)
        identity = str(metadata.get("source_path") or metadata.get("source_filename") or "")
        for issue in payload["issues"]:
            key = (identity, _issue_key(issue))
            if key not in seen:
                seen.add(key)
                issues.append(issue)
    if not payloads:
        return None
    counts = payloads[0].get("counts", {})
    if any(payload.get("counts", {}) != counts for payload in payloads[1:]):
        counts = {}
    kinds = {payload.get("source_kind", "") for payload in payloads}
    return {
        "schema": 1,
        "state": max((payload["state"] for payload in payloads), key=_STATES.get),
        "source_kind": next(iter(kinds)) if len(kinds) == 1 else "",
        "counts": deepcopy(counts), "issues": issues, "unknown_sources": unknown,
    }


def format_import_summary(metadata):
    payload = get_import_diagnostics(metadata)
    if payload is None or payload["state"] == "complete":
        return ""
    messages = list(dict.fromkeys(str(issue.get("message") or "").strip()
                                 for issue in payload["issues"]))
    messages = [message for message in messages if message]
    prefix = "部分导入" if payload["state"] == "partial" else "导入提示"
    text = "；".join(messages[:3])
    if len(messages) > 3:
        text += f"；另有 {len(messages) - 3} 项，详见导入详情"
    return f"{prefix}：{text}" if text else prefix


def uncovered_legacy_metadata(metadata):
    """Retain legacy facts unless a structured issue explicitly covers them."""
    result = dict(metadata or {})
    payload = get_import_diagnostics(result)
    if payload is None:
        return result
    issues = payload["issues"]

    def covered(entry):
        fields = entry if isinstance(entry, Mapping) else {}
        name = str(fields.get("name", "") if fields else entry)
        name = name.split(" (公式:", 1)[0]
        for issue in issues:
            if issue.get("action") != "skipped":
                continue
            channel = str(issue.get("channel") or "")
            names = {channel}
            if issue.get("group"):
                names.add(f"{issue['group']}.{channel}")
            if not name or name not in names:
                continue
            identities = ("record_index", "column_index", "group_index", "channel_index")
            if all(fields[key] == issue.get(key) for key in identities if key in fields):
                return True
        return False

    for key in ("skipped_channels", "skipped_vars", "dropped_channels"):
        if key in result:
            result[key] = [entry for entry in result[key] or () if not covered(entry)]
    if "warnings" in result:
        messages = {str(issue.get("message") or "").strip() for issue in issues}
        result["warnings"] = [entry for entry in result["warnings"] or ()
                              if str(entry).strip() not in messages]
    return result


# ---------------------------------------------------------------------------
# File-card notice summary (UI-neutral)
# ---------------------------------------------------------------------------

#: Most example names a notice group carries; the details dialog shows them
#: behind a disclosure, the full list stays in the plain-text export.
NOTICE_EXAMPLE_LIMIT = 5

#: Codes whose data is complete and only re-expressed. They tint the badge
#: blue and never pop the notice card (2026-12-12 decision).
INFO_CODES = frozenset({"time_unit_converted", "unit_converted"})

# code -> (label, count unit, explanation). One table so every structured
# code reads the same on the card, in the dialog and in the status bar.
_NOTICE_CODES = {
    "single_sample": ("单点通道", "个",
                      "每个通道只有一个采样点，不能扩展到共享时间轴，本次导入跳过了这些通道。"
                      "在文件列表菜单开启「多采样率（仅 MF4）」后重新打开可保留它们。"),
    "no_time_overlap": ("与时间轴无重叠的通道", "个",
                        "这些通道的时间范围与共享时间轴没有交集，已跳过。"),
    "invalid_channel_time": ("时间信息无效的通道", "个",
                             "缺少时间信息或时间信息无效，已跳过。"),
    "unsupported_channel": ("不支持的通道", "个",
                            "通道数据不是一维实数序列，已跳过。"),
    "resampled_channel": ("对齐到共享时间轴的通道", "个",
                          "按共享时间轴重采样；落在原始范围外的点不是测量值。"),
    "nonfinite_samples": ("含无效样本的通道", "个",
                          "无效样本（NaN / Inf）处保留为缺口，不插值补点。"),
    "unusable_channel": ("无有效数值的通道", "个",
                         "整列没有有效数值，已跳过。"),
    "time_unit_converted": ("时间单位已换算", "列",
                            "按时间列标注的单位把时间换算为秒。"),
    "empty_channel": ("空通道", "个", "通道没有采样点，已跳过。"),
    "unsupported_time_reference": ("时间引用不受支持的通道", "个",
                                   "通道引用了不支持的时间轴，已跳过。"),
    "sample_count_mismatch": ("点数与时间轴不一致的通道", "个",
                              "测量点数与时间轴点数不同，已跳过。"),
    "skipped_channel": ("无法解析的通道", "个", "通道记录无法解析，已跳过。"),
    "empty_time_record": ("空时间记录", "条",
                          "时间记录没有数据；不依赖它的曲线照常导入。"),
    "missing_formula_ref": ("未生成的 WinWert 公式通道", "个",
                            "公式引用了当前文件里解析不到的记录，这些公式通道未生成；其余数据已导入。"),
}

#: Codes whose per-issue message already names the object and the cause
#: (e.g. which references are missing); examples show the message itself.
_MESSAGE_EXAMPLE_CODES = frozenset({"missing_formula_ref"})

_LEGACY_GROUPS = {
    "dropped_channels": ("未导入通道", "个", "数据类型不受支持或全部为无效值的通道未导入。"),
    "skipped_channels": ("未导入通道", "个", "读取时未导入的通道。"),
    "skipped_vars": ("未导入变量", "个", "无法识别为信号的变量未导入。"),
    "renamed_channels": ("重名通道", "个", "同名通道已加序号区分。"),
}


#: Legacy groups that mean data did not make it in (title reads 部分导入).
_LEGACY_LOSS_CODES = frozenset(
    f"legacy:{key}" for key in ("dropped_channels", "skipped_channels", "skipped_vars"))


@dataclass(frozen=True)
class NoticeGroup:
    """One kind of import issue on a file card, already counted."""

    code: str
    heading: str
    explanation: str
    examples: tuple
    total: int
    tone: str  # "warn" | "info"


@dataclass(frozen=True)
class ImportNotice:
    """What a file card says about its import, for badge, card and dialog."""

    tone: str  # "warn" | "info" | "none"
    title: str
    summary: str
    groups: tuple
    unknown: bool  # some logical source recorded no diagnostics

    @property
    def status_line(self):
        if self.tone == "none":
            return ""
        return f"{self.title}：{self.summary}" if self.summary else self.title


def _example_label(issue):
    code = issue.get("code")
    channel = str(issue.get("channel") or "")
    if code == "time_unit_converted" and channel:
        return f"{channel}：{issue.get('original_unit', '?')} → {issue.get('output_unit', 's')}"
    group = str(issue.get("group") or "")
    if channel:
        return f"{group}.{channel}" if group else channel
    return str(issue.get("message") or code or "")


def _entry_label(entry):
    if isinstance(entry, Mapping):
        if "original" in entry and "renamed" in entry:
            return f"{entry['original']} → {entry['renamed']}"
        # ``reason`` is an internal code (``all-NaN``, ``non-FLOAT32: UINT32``);
        # the group explanation carries the user-facing why.
        return str(entry.get("name", "?"))
    return str(entry)


def _entry_key(entry):
    if isinstance(entry, Mapping):
        if "original" in entry and "renamed" in entry:
            return (entry.get("original"), entry.get("renamed"))
        return entry.get("name")
    return entry


def _heading(label, total, unit):
    return f"{label} · {total:,} {unit}"


def _examples(labels):
    return tuple(dict.fromkeys(label for label in labels if label))[:NOTICE_EXAMPLE_LIMIT]


def summarize_import_notice(source_metadatas):
    """Group one file card's import facts by kind, counted once.

    ``source_metadatas`` are the card's logical sources. Structured issues are
    grouped by ``code`` (not deduplicated by message, which carries channel
    names); legacy facts not covered by a structured issue form their own
    groups. Unknown sources set ``unknown`` and never read as verified clean.
    """
    metadatas = [m for m in source_metadatas if isinstance(m, Mapping)]
    aggregate = aggregate_import_diagnostics(metadatas)
    unknown = aggregate is None or bool(aggregate.get("unknown_sources"))
    groups = []

    by_code = {}
    for issue in (aggregate or {}).get("issues", ()):
        by_code.setdefault(str(issue.get("code") or ""), []).append(issue)
    for code, issues in by_code.items():
        known = _NOTICE_CODES.get(code)
        tone = "info" if code in INFO_CODES else "warn"
        if known is not None:
            label, unit, explanation = known
            heading = _heading(label, len(issues), unit)
            if code in _MESSAGE_EXAMPLE_CODES:
                examples = _examples(str(issue.get("message") or "") for issue in issues)
            else:
                examples = _examples(_example_label(issue) for issue in issues)
        elif len(issues) == 1:
            heading = str(issues[0].get("message") or code)
            explanation, examples = "", ()
        else:
            heading = _heading("同类提示", len(issues), "项")
            explanation = ""
            examples = _examples(str(issue.get("message") or code) for issue in issues)
        groups.append(NoticeGroup(code, heading, explanation, examples, len(issues), tone))

    legacy = {key: [] for key in _LEGACY_GROUPS}
    seen = {key: set() for key in _LEGACY_GROUPS}
    warnings, seen_warnings = [], set()
    fs_estimated = False
    for metadata in metadatas:
        rest = uncovered_legacy_metadata(metadata)
        for key in _LEGACY_GROUPS:
            for entry in rest.get(key) or ():
                identity = _entry_key(entry)
                if identity in seen[key]:
                    continue
                seen[key].add(identity)
                legacy[key].append(entry)
        for entry in rest.get("warnings") or ():
            text = str(entry).strip()
            if text and text not in seen_warnings:
                seen_warnings.add(text)
                warnings.append(text)
        fs_estimated = fs_estimated or bool(metadata.get("fs_estimated"))
    for key, (label, unit, explanation) in _LEGACY_GROUPS.items():
        entries = legacy[key]
        if entries:
            groups.append(NoticeGroup(
                f"legacy:{key}", _heading(label, len(entries), unit), explanation,
                _examples(_entry_label(entry) for entry in entries), len(entries), "warn",
            ))
    if fs_estimated:
        groups.append(NoticeGroup(
            "legacy:fs_estimated", "采样率为估算值",
            "文件时基无效，按 1 kHz 估算显示；时间与频率结果只能作参考。", (), 1, "warn",
        ))
    if len(warnings) == 1:
        groups.append(NoticeGroup("legacy:warnings", warnings[0], "", (), 1, "warn"))
    elif warnings:
        groups.append(NoticeGroup(
            "legacy:warnings", _heading("其他提示", len(warnings), "条"), "",
            _examples(warnings), len(warnings), "warn",
        ))

    if not groups:
        return ImportNotice("none", "", "", (), unknown)
    tone = "warn" if any(group.tone == "warn" for group in groups) else "info"
    partial = (aggregate or {}).get("state") == "partial" or any(
        group.code in _LEGACY_LOSS_CODES for group in groups)
    title = "部分导入" if partial else ("导入说明" if tone == "info" else "导入提示")
    ordered = sorted(groups, key=lambda group: group.tone != "warn")
    summary = "；".join(group.heading for group in ordered[:2])
    if len(ordered) > 2:
        summary += f"；另有 {len(ordered) - 2} 类"
    return ImportNotice(tone, title, summary, tuple(ordered), unknown)
