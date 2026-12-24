from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field


@dataclass
class ComputeOutcome:
    computed: int = 0
    cached: int = 0
    failed: int = 0
    skipped: list[str] = field(default_factory=list)
    # Rendered results that cover clearly less than the request, one text each.
    partial: list[str] = field(default_factory=list)
    # A multichannel run announces its own per-target summary (run ledger);
    # the section's aggregate toast would repeat it with the wrong unit.
    summary_owner: str | None = None

    @property
    def rendered(self) -> int:
        return self.computed + self.cached


def summarize_compute(
    outcome: ComputeOutcome,
    *,
    busy: bool = False,
    section_label: str = "计算",
) -> tuple[str, str] | None:
    if busy:
        return ("info", f"{section_label}进行中，请稍候…")

    rendered = outcome.rendered
    failed = outcome.failed
    skipped = outcome.skipped

    if rendered == 0 and failed == 0 and not skipped:
        return None

    if rendered == 0:
        if failed:
            message = f"{section_label}失败：{failed} 个图计算出错"
            if skipped:
                message = f"{message}；{_skip_text(skipped, none_rendered=False)}"
            return ("error", message)
        return ("warning", _skip_text(skipped, none_rendered=True))

    if failed == 0 and not skipped:
        if outcome.computed == 0:
            level, message = "info", f"已用缓存结果（参数未变）· {outcome.cached} 图"
        else:
            level, message = "success", f"{section_label}完成 · {rendered} 图"
        if outcome.partial:
            return ("warning", f"{message} · {partial_text(outcome.partial)}")
        return (level, message)

    parts = [f"{rendered} 图已出"]
    if skipped:
        parts.append(_skip_text(skipped, none_rendered=False))
    if failed:
        parts.append(f"{failed} 个出错")
    if outcome.partial:
        parts.append(partial_text(outcome.partial))
    return ("warning", " · ".join(parts))


def partial_text(notes: list[str]) -> str:
    """One line for a whole run, however many results are partial."""
    if len(notes) == 1:
        return notes[0]
    return f"{len(notes)} 图只计算了共同时段，时段见各图的有效事实"


def _skip_text(skipped: list[str], *, none_rendered: bool) -> str:
    counts = Counter(skipped)
    detail = "、".join(f"{n} 个{reason}" for reason, n in counts.items())
    if none_rendered:
        return f"无可计算的图：{detail}"
    return f"{len(skipped)} 图跳过（{detail}）"
