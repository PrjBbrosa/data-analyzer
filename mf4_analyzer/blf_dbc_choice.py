"""What the "选择 DBC" dialog shows and returns (review plan 2026-12-11 T3).

No Qt here. The import workflow keeps one dict per candidate DBC set
(``paths`` / ``identity`` / ``sources`` / ``probe`` / ``failure`` ...); this
module turns those into short card texts and defines the dialog's answer.
UI copy follows the plan's copy rule: one short phrase per element, details
in tooltips.
"""

from __future__ import annotations

from dataclasses import dataclass
import os

from .blf_dbc_candidates import candidate_match_facts, rank_candidates
from .blf_dbc_library import default_set_name

#: Where a candidate came from; a set can have several sources.
SOURCE_PROJECT = "project"
SOURCE_LIBRARY = "library"
SOURCE_NEARBY = "nearby"
SOURCE_COMBO = "combo"
SOURCE_NEW = "new"

#: Card states. ``conflict`` / ``unreadable`` / ``missing`` / ``mismatch``
#: cannot be opened.
USABLE_STATES = ("strong", "weak", "unverified", "incomplete")


@dataclass(frozen=True)
class DbcChoice:
    """The dialog's answer.

    ``action`` is ``"open"`` (decode with ``paths``) or ``"probe"`` (the user
    built or edited a set; check it on the scan summary and show the dialog
    again with it selected). ``skip_conflicts`` opens a conflicting set
    without the messages its conflicts are about (review plan T4).
    Project restore also accepts ``"relocate"`` for repairing the saved set
    and ``"skip_source"`` for continuing without this log.

    ``rule`` is the folder-rule switch: ``True`` sets the rule, ``False``
    removes it, and ``None`` (the switch could not be used, e.g. the set
    does not match this log completely) leaves an existing rule as it is.
    """

    action: str
    paths: tuple[str, ...]
    remember: bool = True
    name: str = ""
    rule: bool | None = None
    skip_conflicts: bool = False
    relocate_record_id: str | None = None


@dataclass(frozen=True)
class CandidateView:
    identity: tuple
    paths: tuple[str, ...]
    name: str
    tag: str
    state: str
    status_text: str
    coverage: float | None
    tooltip: str
    record_id: str | None = None
    pinned: bool = False
    has_rule: bool = False
    auto_eligible: bool = False
    missing: tuple[str, ...] = ()
    project_relocate: tuple[str, ...] = ()
    failure_path: str = ""
    failure_text: str = ""
    #: Conflict lines (bounded), their total, and how many messages a skip drops
    #: (0 when skipping is not offered).
    conflict_lines: tuple[str, ...] = ()
    conflict_total: int = 0
    skip_count: int = 0
    #: Messages this set is already probed without.
    skipped: int = 0
    #: ISO timestamp the remembered set was last opened with ("" when never).
    last_used: str = ""

    @property
    def usable(self) -> bool:
        return self.state in USABLE_STATES


def candidate_state(candidate) -> str:
    return candidate_match_facts(candidate).state


def folder_rule_refusal(candidate, record, folder, *, discovery=None):
    """Empty means this new log may open under its folder's confirmed rule."""
    if candidate is None:
        return "missing"
    facts = candidate_match_facts(candidate)
    if not facts.auto_eligible:
        return facts.state
    expected = (record.digests_for_rule(folder) if discovery is None
                else discovery.current_rule_digests(record))
    if expected is None:
        return "legacy_rule"
    observed = record.binding_digests(getattr(candidate["probe"], "dbc_binding", None))
    if observed != expected:
        return "changed"
    return ""


def coverage_of(probe) -> float | None:
    """Share of the log's frames the set defines, or of its IDs when unknown."""
    if probe is None:
        return None
    total = int(getattr(probe, "total_frame_count", 0) or 0)
    matched = getattr(probe, "matched_frame_count", None)
    if matched is not None and total > 0:
        return max(0.0, min(1.0, float(matched) / total))
    ratio = getattr(probe, "matched_frame_id_ratio", None)
    return None if ratio is None else max(0.0, min(1.0, float(ratio)))


def status_text(state, coverage=None) -> str:
    if state == "weak" and coverage is not None:
        return f"部分 {int(round(coverage * 100))}%"
    return {
        "strong": "完整覆盖 · 抽样通过",
        "weak": "部分匹配",
        "unverified": "未校验",
        "incomplete": "未完成",
        "mismatch": "不匹配",
        "conflict": "有冲突",
        "unreadable": "无法读取",
        "changed": "DBC 内容已变化",
        "missing": "找不到文件",
        "location_unconfirmed": "位置待确认",
    }.get(state, state)


def match_facts_label(facts) -> str:
    if facts.state != "weak":
        return status_text(facts.state)
    if facts.frames and facts.keys:
        matched, total = facts.frames
        if matched < total:
            percent = 100 * matched // total
            if percent >= 99 or percent == 0:
                return f"部分覆盖 · {matched:,}/{total:,} 帧"
            return f"部分覆盖 {percent}%"
        if facts.keys[0] < facts.keys[1]:
            return f"部分覆盖 · {facts.keys[0]:,}/{facts.keys[1]:,} 帧键"
        if facts.samples and facts.samples[0] < facts.samples[1]:
            return f"完整覆盖 · 抽样 {facts.samples[0]:,}/{facts.samples[1]:,}"
    return "部分覆盖"


def match_facts_detail(facts) -> str:
    lines = []
    for label, pair in (("帧键", facts.keys), ("帧", facts.frames), ("抽样", facts.samples)):
        if pair is not None:
            hit, total = pair
            lines.append(f"{label} {hit:,}/{total:,}")
    return " · ".join(lines)


def _tag(candidate, record, recommended) -> str:
    if recommended:
        return "推荐"
    sources = candidate.get("sources") or ()
    if SOURCE_COMBO in sources:
        return "组合"
    if SOURCE_PROJECT in sources:
        return "工程"
    if record is not None:
        return "已记住"
    if SOURCE_NEARBY in sources:
        return "同文件夹"
    return "新建"


def _tooltip(candidate, record, probe, facts) -> str:
    lines = list(candidate["paths"])
    if probe is not None:
        details = match_facts_detail(facts)
        parts = [details] if details else []
        parts.append(f"{len(getattr(probe, 'signal_names', ()) or ())} 个信号")
        lines.append(" · ".join(parts))
        merged = len(getattr(probe, "merged_definitions", ()) or ())
        if merged:
            lines.append(f"{merged} 条报文在多个文件中重复定义，共有信号一致，已按信号最全的定义合并")
    failure = candidate.get("failure")
    if failure:
        lines.append(str(failure.get("dbc_input_error") or ""))
    if record is not None and record.last_used:
        used = record.last_used.replace("T", " ")[:16]
        lines.append(f"上次 {used}" + (f" · {record.last_log}" if record.last_log else ""))
    return "\n".join(line for line in lines if line)


def build_candidate_views(candidates, library=None, *, folder=None,
                          records_by_identity=None, discovery=None):
    """Cards in display order: usable sets ranked, then the ones that cannot open."""
    facts_by_identity = {candidate["identity"]: candidate_match_facts(candidate)
                         for candidate in candidates}
    usable = [c for c in candidates if facts_by_identity[c["identity"]].state in USABLE_STATES]
    blocked = [c for c in candidates if facts_by_identity[c["identity"]].state not in USABLE_STATES]
    ordered = rank_candidates(usable) + blocked
    views = []
    for index, candidate in enumerate(ordered):
        if records_by_identity is not None:
            record = records_by_identity.get(candidate["identity"])
        else:
            record = library.find(candidate["paths"]) if library is not None else None
        probe = candidate.get("probe")
        facts = facts_by_identity[candidate["identity"]]
        state = facts.state
        coverage = facts.frames[0] / facts.frames[1] if facts.frames else None
        failure = candidate.get("failure") or {}
        skipped = len(candidate.get("excluded_keys") or ())
        text = match_facts_label(facts)
        if skipped and state in USABLE_STATES:
            text = f"{text} · 跳过 {skipped} 条"
        has_rule = False
        if record is not None and folder is not None:
            has_rule = (record.has_rule_for(folder) if discovery is None
                        else any(map(discovery.matches_folder, record.folder_rules)))
        views.append(CandidateView(
            identity=candidate["identity"],
            paths=tuple(candidate["paths"]),
            name=(record.name if record is not None
                  else candidate.get("name") or default_set_name(candidate["paths"])),
            tag=_tag(candidate, record, index == 0 and state == "strong"),
            state=state,
            status_text=text,
            coverage=coverage,
            tooltip=_tooltip(candidate, record, probe, facts),
            record_id=None if record is None else record.id,
            pinned=bool(record is not None and record.pinned),
            has_rule=has_rule,
            auto_eligible=facts.auto_eligible,
            missing=tuple(candidate.get("missing") or ()),
            project_relocate=tuple(candidate.get("project_relocate") or ()),
            failure_path=str(failure.get("path") or ""),
            failure_text=str(failure.get("dbc_input_error") or ""),
            conflict_lines=tuple(str(line) for line in failure.get("conflicts") or ()),
            conflict_total=int(failure.get("conflict_total") or 0),
            skip_count=(len(failure.get("conflict_keys") or ())
                        if state == "conflict" and failure.get("keys_complete") else 0),
            skipped=skipped,
            last_used="" if record is None else str(record.last_used or ""),
        ))
    return views


def rule_skip_reason(state) -> str:
    """Why a folder rule did not open the log by itself (dialog header)."""
    return {
        "missing": "自动规则未生效：找不到文件",
        "conflict": "自动规则未生效：DBC 有冲突",
        "unreadable": "自动规则未生效：DBC 无法读取",
        "changed": "自动规则未生效：DBC 内容已变化",
        "legacy_rule": "自动规则需要确认：缺少 DBC 内容摘要",
        "weak": "自动规则未生效：只部分匹配",
        "mismatch": "自动规则未生效：不匹配",
        "incomplete": "自动规则未生效：校验未完成",
        "unverified": "自动规则未生效：未校验",
    }.get(state, "")


def short_folder(folder) -> str:
    return os.path.basename(os.path.normpath(os.fspath(folder))) or os.fspath(folder)


def short_set_label(name: str, paths) -> str:
    """Compact a generated set name for display while preserving custom names."""
    if len(paths) >= 2 and name == default_set_name(paths):
        first = os.path.splitext(os.path.basename(paths[0]))[0]
        return f"{first} 等 {len(paths)} 个"
    return name
