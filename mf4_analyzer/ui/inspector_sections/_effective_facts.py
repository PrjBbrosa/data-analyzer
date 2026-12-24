"""Shared Inspector "有效事实" formatter and card wiring.

The card is on demand: the info button beside the compute button opens it.
Warnings, failures and data problems never wait for that click.

Table-driven on field presence so FRF / FFT / spectrogram / order share one
renderer. FRF-only fields keep their historical labels so
``tests/ui/test_inspector.py`` FRF facts assertions stay pinned.
"""
from __future__ import annotations

from collections.abc import Mapping

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout,
)

from ...ui_kit.icons import Icons
from ...ui_kit.page_accent import set_page_accent_role
from ._helpers import _make_group_header


_FACTS_PLACEHOLDER = "尚无计算结果；计算完成后在此显示实际参数。"
_FACTS_STALE_PREFIX = "（已过期）参数已改动，以下为上一次计算的结果"


def _fact(facts, name):
    """Read one field off a frozen facts dataclass or an equivalent mapping."""
    if facts is None:
        return None
    if isinstance(facts, Mapping):
        return facts.get(name)
    return getattr(facts, name, None)


def _fact_number(facts, name, spec):
    value = _fact(facts, name)
    if value is None:
        return None
    try:
        return format(float(value), spec)
    except (TypeError, ValueError):
        return None


def auto_nfft_status_warnings(facts) -> list[str]:
    """FFT Auto-NFFT status lines. Empty for FRF/Order facts without status."""
    status = _fact(facts, "nfft_status")
    if not status or status == "normal":
        return []
    codes = tuple(_fact(facts, "nfft_reason_codes") or ())
    frames = _fact(facts, "frames")
    lines: list[str] = []
    if "limited_statistics" in codes:
        try:
            n_frames = int(frames) if frames is not None else None
        except (TypeError, ValueError):
            n_frames = None
        if n_frames is not None:
            lines.append(f"仅 {n_frames} 段，平均/峰值统计有限")
        else:
            lines.append("平均/峰值统计段数有限")
    if "limited_time_frames" in codes:
        try:
            n_frames = int(frames) if frames is not None else None
        except (TypeError, ValueError):
            n_frames = None
        if n_frames is not None:
            lines.append(f"时间帧较少（{n_frames}），重叠帧不是独立观测")
        else:
            lines.append("时间帧较少；重叠帧不是独立观测")
    if "fft_time_frame_guard" in codes and "limited_time_frames" not in codes:
        lines.append("为保留最少时间帧已减小 NFFT")
    if "low_fs_duration_guard" in codes:
        lines.append("低采样率适配：未为凑 4096 点拉长窗口")
    if status == "blocked" or "insufficient_samples" in codes:
        if "可用样本不足" not in "".join(lines):
            lines.append("可用样本不足，无法计算分段 FFT")
    if "insufficient_time_frames" in codes:
        lines.append("最短窗口仍不足 4 个时间帧，无法计算时频图")
    return lines


def shortened_nfft_warning(facts) -> str | None:
    """Warning line when the run used a shorter NFFT than requested."""
    if not _fact(facts, "shortened"):
        return None
    nfft_req = _fact(facts, "nfft_requested")
    nfft = _fact(facts, "nfft_effective")
    if nfft is None:
        nfft = _fact(facts, "nfft")
    fs = _fact(facts, "fs")
    try:
        requested = int(nfft_req) if nfft_req is not None else None
        actual = int(nfft) if nfft is not None else None
        fs_val = float(fs) if fs is not None else None
    except (TypeError, ValueError):
        return "数据过短：实际参数已缩短"
    if (
        requested is None
        or actual is None
        or requested <= 0
        or actual <= 0
        or actual >= requested
        or fs_val is None
        or not fs_val
    ):
        return "数据过短：实际参数已缩短"
    df_req = fs_val / float(requested)
    df_act = fs_val / float(actual)
    return (
        f"数据过短：请求 NFFT {requested}，仅能提供 {actual}；"
        f"Δf 由 {df_req:g} 增至 {df_act:g} Hz"
    )


def _common_span_texts(facts):
    """``(computed, whole)`` when the run used only part of the signal."""
    period = _fact(_fact(facts, "time_axis"), "common_time_span")
    if not isinstance(period, Mapping):
        return None
    whole = "所选信号" if period["ranged"] else "信号全长"
    return (
        f"{period['start']:.3f}–{period['end']:.3f} s",
        f"{whole} {period['signal_start']:.3f}–{period['signal_end']:.3f} s",
    )


def common_span_warning(facts, *, brief=False) -> str | None:
    """Warning when the companion channel cost more than sampling phase.

    ``brief`` is for the floating message, which must not reach over the
    compute button in a narrow window. The card keeps the whole sentence.
    """
    texts = _common_span_texts(facts)
    if texts is None or not _fact(facts, "time_axis")["common_time_span"]["notable"]:
        return None
    if brief:
        return f"转速较短，只按共同时段 {texts[0]} 计算"
    return f"转速只记录了信号的一部分时间，已按共同时段 {texts[0]} 计算（{texts[1]}）"


def format_effective_facts(facts) -> list[str]:
    """Render resident "有效事实" rows for one completed analysis run.

    Pure, UI-free formatting so adapters hand over the raw dataclass (or any
    mapping with the same field names). Fields a caller cannot supply are
    dropped rather than printed as ``None``.
    """
    if facts is None:
        return []
    rows: list[tuple[str, str]] = []
    fs_text = _fact_number(facts, "fs", "g")
    time_axis = _fact(facts, "time_axis")
    estimated = isinstance(time_axis, Mapping) and time_axis.get("method") == "record_mean_rebuild"
    if fs_text is not None:
        if estimated:
            rows.append(("实际 Fs", f"约 {fs_text} Hz · 原值保留"))
        else:
            rows.append(("实际 Fs", f"{fs_text} Hz"))

    nfft = _fact(facts, "nfft_effective")
    if nfft is None:
        nfft = _fact(facts, "nfft")
    nfft_req = _fact(facts, "nfft_requested")
    # FRF has ``nfft`` but not ``nfft_requested``; keep its card unchanged.
    if nfft is not None and nfft_req is not None:
        try:
            actual = int(nfft)
            requested = int(nfft_req)
        except (TypeError, ValueError):
            actual = requested = None
        if actual is not None:
            auto = str(_fact(facts, "nfft_mode") or "") == "auto"
            if auto and requested is not None and requested != actual:
                rows.append(("NFFT（请求 → 实际）", f"自动 {requested} → 实际 {actual}"))
            elif auto:
                rows.append(("NFFT（请求 → 实际）", f"自动 {actual}"))
            elif requested is not None and requested != actual:
                rows.append(("NFFT（请求 → 实际）", f"{requested} → {actual}"))
            else:
                rows.append(("NFFT（请求 → 实际）", f"{actual}"))

    df_text = _fact_number(facts, "df_hz", "g")
    if df_text is None:
        df_text = _fact_number(facts, "df", "g")
    if df_text is not None:
        # FRF tests pin "频率分辨率 df"; FFT / FFT-time Δf is the bin spacing.
        if _fact(facts, "segments") is not None:
            rows.append(("频率分辨率 df", f"{df_text} Hz"))
        else:
            rows.append(("频率 bin 间隔 Δf", f"{df_text} Hz"))

    window_s = _fact_number(facts, "window_s", "g")
    if window_s is not None:
        rows.append(("窗口时长", f"{window_s} s"))
    window_samples = _fact(facts, "window_samples")
    nfft_for_pad = _fact(facts, "nfft_effective")
    if nfft_for_pad is None:
        nfft_for_pad = _fact(facts, "nfft")
    try:
        pad_from = int(window_samples) if window_samples is not None else None
        pad_to = int(nfft_for_pad) if nfft_for_pad is not None else None
    except (TypeError, ValueError):
        pad_from = pad_to = None
    if pad_from is not None and pad_to is not None and pad_from < pad_to:
        rows.append(("零填充", f"{pad_from} → {pad_to}"))

    segments = _fact(facts, "segments")
    if segments is not None:
        rows.append(("完整段数", f"{int(segments)}"))
    frames = _fact(facts, "frames")
    if frames is not None:
        rows.append(("完整帧数", f"{int(frames)}"))

    hop_s = _fact_number(facts, "hop_s", "g")
    if hop_s is not None:
        rows.append(("帧移", f"{hop_s} s"))

    order_res = _fact(facts, "order_res")
    order_res_req = _fact(facts, "order_res_requested")
    if order_res is not None:
        res_text = format(float(order_res), "g")
        if order_res_req is not None:
            try:
                requested_res = float(order_res_req)
            except (TypeError, ValueError):
                requested_res = float(order_res)
            if requested_res != float(order_res):
                res_text = f"{format(requested_res, 'g')} → {res_text}"
        rows.append(("阶次分辨率", res_text))
    max_order = _fact(facts, "max_order")
    if max_order is not None:
        rows.append(("最大阶次", format(float(max_order), "g")))
    samples_per_rev = _fact(facts, "samples_per_rev")
    if samples_per_rev is not None:
        rows.append(("每转采样", f"{int(samples_per_rev)}"))
    revolutions = _fact(facts, "revolutions")
    if revolutions is not None:
        rows.append(("累计转数", format(float(revolutions), "g")))
    rpm_min = _fact_number(facts, "rpm_min", "g")
    rpm_max = _fact_number(facts, "rpm_max", "g")
    if rpm_min is not None and rpm_max is not None:
        rows.append(("转速范围", f"{rpm_min} – {rpm_max} rpm"))

    start = _fact_number(facts, "time_start", "g")
    end = _fact_number(facts, "time_end", "g")
    if start is not None and end is not None:
        rows.append(("有效时间范围", f"{start} – {end} s"))

    period = _common_span_texts(facts)
    if period is not None:
        rows.append(("实际时段", f"{period[0]}（{period[1]}）"))

    if isinstance(time_axis, Mapping):
        gap_count = _fact_number(time_axis, "gap_count", "g")
        if gap_count is not None:
            rows.append(("记录断档", gap_count))
    jitter_text = (
        _fact_number(time_axis, "relative_jitter", ".3g")
        if isinstance(time_axis, Mapping) else None
    )
    if jitter_text is None:
        jitter_text = _fact_number(facts, "max_time_jitter", ".3g")
    if jitter_text is not None:
        # Numeric core reports jitter relative to the nominal sample step.
        rows.append(("最大时间抖动", f"{jitter_text}（相对 dt）"))

    invalid_bins = _fact(facts, "invalid_bins")
    if invalid_bins is not None:
        rows.append(("无效频点", f"{int(invalid_bins)} 个"))

    if not estimated and isinstance(time_axis, Mapping) and time_axis.get("reason") in {"auto_nonuniform", "manual"}:
        orig = _fact_number(time_axis, "original_fs", "g")
        orig_bit = f"{orig} Hz" if orig is not None else "—"
        action = "已自动重建" if time_axis.get("reason") == "auto_nonuniform" else "已按指定 Fs 重建"
        scope = " · 仅本次分析" if time_axis.get("scope") == "analysis" else ""
        rows.append(("时间轴", f"{action}{scope}（原 Fs {orig_bit}）"))

    health = _health_text(facts)
    if health:
        rows.append(("数据健康", health))

    return [f"{label}：{value}" for label, value in rows]


def _health_text(facts) -> str:
    parts: list[str] = []
    nan_count = _fact(facts, "nan_count")
    if nan_count:
        parts.append(f"NaN {int(nan_count)} 个")
    if _fact(facts, "is_constant"):
        parts.append("常值")
    if _fact(facts, "fs_conflict"):
        parts.append("多源 Fs 冲突")
    return " / ".join(parts)


def attention_facts(facts) -> list[str]:
    """Rows that report a data problem and must show with the card closed."""
    lines: list[str] = []
    time_axis = _fact(facts, "time_axis")
    if isinstance(time_axis, Mapping):
        gaps = _fact_number(time_axis, "gap_count", "g")
        if gaps is not None and float(gaps) > 0:
            lines.append(f"记录断档：{gaps}")
    health = _health_text(facts)
    if health:
        lines.append(f"数据健康：{health}")
    return lines


def merge_group_rows(groups) -> list[str]:
    """Render ``(header, facts, extra)`` groups, listing shared rows once."""
    bodies = [
        (str(header or ""), format_effective_facts(facts) if facts is not None else [],
         [str(line) for line in (extra or ()) if str(line).strip()], facts is None)
        for header, facts, extra in groups
    ]
    computed = [body for _header, body, _extra, _missing in bodies if body]
    common = (
        [row for row in computed[0] if all(row in body for body in computed[1:])]
        if len(computed) > 1 else []
    )
    rows: list[str] = []
    if common:
        rows.append(f"{len(computed)} 个信号相同")
        rows.extend(common)
    for header, body, extra, missing in bodies:
        own = [row for row in body if row not in common] + extra
        if common and body and not own:
            continue
        if header and (len(bodies) > 1 or missing):
            if rows:
                rows.append("")
            rows.append(header)
        rows.extend(own)
    return rows


def normalize_effective_warnings(warnings) -> list[str]:
    """De-duplicate warning lines, keeping first-appearance order."""
    seen: list[str] = []
    for raw in warnings or ():
        text = str(raw).strip()
        if text and text not in seen:
            seen.append(text)
    return seen


# The border and side padding of a card.
_MESSAGE_INSET = (11, 0, 11, 0)


def make_action_card(host) -> QVBoxLayout:
    """Build ``host.action_card``: what blocks a run, then the primary button.

    Inspector pins it below its scroll area. Used alone, the page keeps it as
    its own last card. It has no frame: the button is as wide as the cards.
    Everything goes above the button row, so it grows upward and the button
    stays where it is.
    """
    host.action_card = QFrame(host)
    host.action_card.setObjectName("inspectorActionCard")
    layout = QVBoxLayout(host.action_card)
    layout.setContentsMargins(0, 7, 0, 3)
    layout.setSpacing(6)
    return layout


def add_action_message(layout, widget, index=-1) -> None:
    """Add a line of text above the button, in line with the text in the cards.

    The label carries its own indent. An indented layout around it would give
    wrapped text a wrong height and push the button down.
    """
    widget.setContentsMargins(*_MESSAGE_INSET)
    layout.insertWidget(index, widget)


def add_compute_row(host, layout, primary) -> QToolButton:
    """Place ``primary`` with the 有效事实 toggle on its right.

    Above them goes the line counting the alerts in the facts card. Inspector
    shows it only while those alerts are scrolled out of view.
    """
    lbl_alert_count = QLabel("", host)
    lbl_alert_count.setObjectName("inspectorAlertCount")
    btn_view_alerts = QPushButton("查看", host)
    btn_view_alerts.setObjectName("inspectorViewAlerts")
    btn_view_alerts.setAccessibleName("查看提醒")
    btn_view_alerts.setProperty("role", "link")
    btn_view_alerts.setFlat(True)
    btn_view_alerts.setCursor(Qt.PointingHandCursor)
    btn_view_alerts.setFocusPolicy(Qt.StrongFocus)
    alert_row = QHBoxLayout()
    alert_row.setContentsMargins(*_MESSAGE_INSET)
    alert_row.setSpacing(6)
    alert_row.addWidget(lbl_alert_count, 1)
    alert_row.addWidget(btn_view_alerts)
    layout.addLayout(alert_row)
    host._alert_row = alert_row
    host.lbl_alert_count = lbl_alert_count
    host.btn_view_alerts = btn_view_alerts

    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    # Tab order follows parenting: the primary button must join before the toggle.
    layout.addLayout(row)
    row.addWidget(primary, 1)
    host._compute_button = primary
    host._selection_waits = False
    button = QToolButton(host)
    button.setObjectName("inspectorFactsToggle")
    button.setCheckable(True)
    button.setIcon(Icons.info())
    button.setIconSize(QSize(18, 18))
    button.setToolTip("有效事实：这次计算实际用的参数")
    button.setAccessibleName("有效事实")
    row.addWidget(button, 0, Qt.AlignVCenter)
    host.btn_facts = button
    return button


def attach_effective_facts_card(
    host,
    root_layout,
    *,
    prefix: str,
    placeholder: str = _FACTS_PLACEHOLDER,
    summary_refresh=None,
    extra_label: QLabel | None = None,
    extra_shown=None,
    extra_problems=None,
):
    """Build the facts card on ``host`` and expose set/clear/stale APIs.

    ``host.btn_facts`` (see :func:`add_compute_row`) opens and closes it.
    ``summary_refresh`` is called when shortened facts change the collapsed
    summary suffix (FFT / spectrogram / order). ``extra_label`` is a page's own
    line inside the card; ``extra_shown(opened)`` says whether it has anything
    to show in that state and ``extra_problems()`` how many problems it reports.
    """
    names = {
        "fft": ("fftFactsCard", "fftFactsPlaceholder", "fftEffectiveFacts"),
        "fftTime": ("fftTimeFactsCard", "fftTimeFactsPlaceholder", "fftTimeEffectiveFacts"),
        "order": ("orderFactsCard", "orderFactsPlaceholder", "orderEffectiveFacts"),
        "frf": ("frfFactsCard", "frfFactsPlaceholder", "frfEffectiveFacts"),
    }[prefix]
    facts_card = QFrame(host)
    facts_card.setObjectName(names[0])
    facts_layout = QVBoxLayout(facts_card)
    facts_layout.setContentsMargins(11, 8, 11, 10)
    facts_layout.setSpacing(6)
    header = _make_group_header("有效事实", parent=facts_card)
    facts_layout.addWidget(header)
    lbl_placeholder = QLabel(placeholder, facts_card)
    lbl_placeholder.setObjectName(names[1])
    lbl_placeholder.setWordWrap(True)
    # Inspector stacked pages do not pass height-for-width; pin two lines
    # of placeholder so first-open sizeHint does not collapse the card.
    lbl_placeholder.setMinimumHeight(
        2 * lbl_placeholder.fontMetrics().lineSpacing()
    )
    facts_layout.addWidget(lbl_placeholder)
    lbl_facts = QLabel("", facts_card)
    lbl_facts.setObjectName(names[2])
    lbl_facts.setWordWrap(True)
    lbl_facts.setTextInteractionFlags(
        Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
    )
    lbl_facts.hide()
    facts_layout.addWidget(lbl_facts)
    lbl_warnings = QLabel("", facts_card)
    lbl_warnings.setObjectName(f"{prefix}EffectiveWarnings")
    lbl_warnings.setWordWrap(True)
    lbl_warnings.setProperty("factsRole", "warning")
    lbl_warnings.hide()
    facts_layout.addWidget(lbl_warnings)
    if extra_label is not None:
        facts_layout.addWidget(extra_label)
    root_layout.addWidget(facts_card)
    facts_card.hide()

    host._facts_card = facts_card
    host.lbl_facts_placeholder = lbl_placeholder
    host.lbl_effective_facts = lbl_facts
    host.lbl_effective_warnings = lbl_warnings
    host._effective_facts_rows = []
    host._effective_warnings = []
    host._effective_attention = []
    host._effective_facts_stale = False
    host._facts_shortened = False
    host._facts_computed = False
    host._alerts_in_view = False
    host.alerts_refreshed = None  # set by Inspector, which knows what is in view

    def alert_widgets() -> list[QLabel]:
        """The visible labels that hold the counted alerts."""
        found = []
        if lbl_facts.isVisible() and host._effective_attention:
            found.append(lbl_facts)
        if lbl_warnings.isVisible():
            found.append(lbl_warnings)
        if extra_label is not None and extra_label.isVisible() and extra_problems():
            found.append(extra_label)
        return found

    def alert_row_height() -> int:
        """What the 「有 N 条提醒」 line now adds to the action card."""
        if host.btn_view_alerts.isHidden():
            return 0
        return host._alert_row.sizeHint().height() + host.action_card.layout().spacing()

    def set_alerts_in_view(in_view: bool) -> None:
        host._alerts_in_view = bool(in_view)
        _show_alert_row()

    def _alert_total() -> int:
        warnings = host._effective_warnings
        count = len(warnings) + len(
            [line for line in host._effective_attention if line not in warnings])
        return count + (extra_problems() if extra_problems is not None else 0)

    def _show_alert_row() -> None:
        shown = _alert_total() > 0 and not host._alerts_in_view
        if not shown and host.btn_view_alerts.hasFocus():
            # Left to Qt, the next Space or Enter would start a computation.
            host.btn_facts.setFocus()
        host.lbl_alert_count.setVisible(shown)
        host.btn_view_alerts.setVisible(shown)

    def sync_compute_prompt() -> None:
        """Color the button only while pressing it would give a new result."""
        settled = (host._facts_computed and not host._effective_facts_stale
                   and not host._selection_waits)
        set_page_accent_role(host._compute_button, "quiet" if settled else "primary")

    def _refresh_effective_facts(*_args) -> None:
        opened = host.btn_facts.isChecked()
        rows = list(host._effective_facts_rows)
        if rows and host._effective_facts_stale:
            rows.insert(0, _FACTS_STALE_PREFIX)
        has_content = bool(rows or host._effective_warnings)
        lbl_facts.setText("\n".join(rows))
        lbl_facts.setVisible(opened and bool(rows))
        warnings = list(host._effective_warnings)
        attention = [line for line in host._effective_attention if line not in warnings]
        # The open card already lists the attention rows among the facts.
        alerts = warnings if opened else warnings + attention
        lbl_warnings.setText("\n".join(f"• {line}" for line in alerts))
        lbl_warnings.setVisible(bool(alerts))
        lbl_placeholder.setVisible(opened and not has_content)
        header.setVisible(opened)
        extra = extra_label is not None and bool(extra_shown(opened))
        if extra_label is not None:
            extra_label.setVisible(extra)
        facts_card.setVisible(opened or bool(alerts) or extra)
        host.lbl_alert_count.setText(f"有 {_alert_total()} 条提醒")
        _show_alert_row()
        state = "stale" if host._effective_facts_stale else "fresh"
        for widget in (lbl_facts, lbl_warnings, lbl_placeholder, host.lbl_alert_count):
            if widget.property("factsState") == state:
                continue
            widget.setProperty("factsState", state)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        sync_compute_prompt()
        if host.alerts_refreshed is not None:
            host.alerts_refreshed()

    def set_effective_facts_groups(groups, warnings=()) -> None:
        """Publish per-source FFT facts. ``groups`` is ``(header, facts, extra)``."""
        if not groups:
            clear_effective_facts()
            return
        rows = merge_group_rows(groups)
        merged = list(normalize_effective_warnings(warnings))
        attention: list[str] = []
        shortened = False
        for header, facts, extra in groups:
            if facts is None:
                lines = [str(line) for line in (extra or ()) if str(line).strip()]
            else:
                lines = attention_facts(facts)
                extra_short = shortened_nfft_warning(facts)
                if extra_short and extra_short not in merged:
                    merged.append(extra_short)
                for line in auto_nfft_status_warnings(facts):
                    if line not in merged:
                        merged.append(line)
                shortened = shortened or bool(_fact(facts, "shortened"))
            name = f"{header}：" if header and (len(groups) > 1 or facts is None) else ""
            attention.extend(f"{name}{line}" for line in lines)
        if not rows and not merged:
            clear_effective_facts()
            return
        host._effective_attention = attention
        host._effective_facts_rows = rows
        # A refused run lists its reasons here without any facts.
        host._facts_computed = any(facts is not None for _header, facts, _extra in groups)
        host._effective_warnings = merged
        host._effective_facts_stale = False
        host._facts_shortened = bool(shortened)
        _refresh_effective_facts()
        if callable(summary_refresh):
            summary_refresh()

    def set_effective_facts(facts, warnings=()) -> None:
        if facts is None:
            clear_effective_facts()
            return
        host._effective_facts_rows = format_effective_facts(facts)
        host._facts_computed = True
        host._effective_attention = attention_facts(facts)
        merged = list(normalize_effective_warnings(warnings))
        for extra in (shortened_nfft_warning(facts), common_span_warning(facts)):
            if extra and extra not in merged:
                merged.append(extra)
        for line in auto_nfft_status_warnings(facts):
            if line not in merged:
                merged.append(line)
        host._effective_warnings = merged
        host._effective_facts_stale = False
        host._facts_shortened = bool(_fact(facts, "shortened"))
        _refresh_effective_facts()
        if callable(summary_refresh):
            summary_refresh()

    def clear_effective_facts() -> None:
        host._effective_facts_rows = []
        host._facts_computed = False
        host._effective_warnings = []
        host._effective_attention = []
        host._effective_facts_stale = False
        host._facts_shortened = False
        _refresh_effective_facts()
        if callable(summary_refresh):
            summary_refresh()

    def mark_effective_facts_stale() -> None:
        if not host._effective_facts_rows and not host._effective_warnings:
            return
        if host._effective_facts_stale:
            return
        host._effective_facts_stale = True
        _refresh_effective_facts()

    def effective_facts_text() -> str:
        return lbl_facts.text()

    def effective_warnings_text() -> str:
        return lbl_warnings.text()

    def effective_facts_is_stale() -> bool:
        return bool(host._effective_facts_stale)

    host.alert_widgets = alert_widgets
    host.alert_row_height = alert_row_height
    host.set_alerts_in_view = set_alerts_in_view
    host.sync_compute_prompt = sync_compute_prompt
    host.set_effective_facts = set_effective_facts
    host.set_effective_facts_groups = set_effective_facts_groups
    host.clear_effective_facts = clear_effective_facts
    host.mark_effective_facts_stale = mark_effective_facts_stale
    host.effective_facts_text = effective_facts_text
    host.effective_warnings_text = effective_warnings_text
    host.effective_facts_is_stale = effective_facts_is_stale
    host._refresh_effective_facts = _refresh_effective_facts
    host.btn_facts.toggled.connect(_refresh_effective_facts)
    _refresh_effective_facts()
    return facts_card
