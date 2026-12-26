"""Stdlib visual facts for the startup panel.

Qt splash and the Windows native launcher both consume this module. It must
not import Qt, numpy, or the UI package.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Mapping, Sequence

from mf4_analyzer.app_meta import APP_CREDIT, APP_NAME, APP_VERSION
from mf4_analyzer.qt_panel_style import WINDOWS_FONT_CANDIDATES, WORDMARK_FAMILY
from mf4_analyzer.theme_choice import SETTINGS_APP, SETTINGS_KEY, SETTINGS_ORG

SCHEMA = 1

STAGE_PREPARING = "preparing"
STAGE_LOADING_COMPONENTS = "loading_components"
STAGE_PREPARING_WORKSPACE = "preparing_workspace"
STAGE_LABELS = {
    STAGE_PREPARING: "正在启动 TraceLab…",
    STAGE_LOADING_COMPONENTS: "正在加载分析组件…",
    STAGE_PREPARING_WORKSPACE: "正在准备工作区…",
}
SLOW_STATUS = "启动比平时久一些，请稍候…"
MODE_CAPTIONS = ("时域", "频谱", "时频", "阶次", "频响")
RIGHT_LABEL = " ".join(MODE_CAPTIONS)
CREDIT_LEFT = "工程信号与数据分析"

CARD_WIDTH = 640
CARD_HEIGHT = 470
DISPLAY_SCALE_LARGE = 1.5
DISPLAY_SCALE_COMPACT = 1.0
LARGE_SCALE_MIN_AVAILABLE_HEIGHT = 1200
WORK_AREA_MARGIN = 24
CORNER_RADIUS = 10.0
CONTENT_PAD_X = 32.0
SHADOW_PAD = 0.0
SPECTRUM_REF_W = 640.0
SPECTRUM_REF_H = 184.0
SPECTRUM_Y_TOP = 15.0
SPECTRUM_Y_SPAN = 132.0
SPECTRUM_ROWS = 16
SPECTRUM_SAMPLES = 461
TIP_INTERVAL_MS = 5000
# One batch is shown per week.
TIP_BATCH_SIZE = 20
SLOW_AFTER_MS = 12000
RAIL_PERIOD_MS = 2300
RAIL_FRACTION = 0.26
# Where the segment rests under reduced motion, as a fraction of its free run.
RAIL_REST = 0.35
FRAME_INTERVAL_MS = 33

# Logical positions inside the card. Text entries are baselines.
LAYOUT_Y = {
    "icon_top": 30.0,
    "version": 46.0,
    "spectrum_top": 102.0,
    "status": 307.0,
    "rail_top": 322.0,
    "rail_height": 2.0,
    "tip_title": 361.0,
    "tip_body_top": 372.0,
    "tip_body_bottom": 430.0,
    "credit": 446.0,
}

# One flat set per application theme, keyed by ``theme_choice.THEME_IDS``.
# Accent is used twice: the highest spectrum row and the moving rail segment.
THEME_COLORS = {
    "precision_light": {
        "card": "#ffffff",
        "edge": "#c6cecf",
        "ink": "#1d2a2e",
        "muted": "#5c6b70",
        "quiet": "#6b787e",
        "line": "#dce1e1",
        "ridge": "#8c999d",
        "accent": "#2f58b8",
    },
    "graphite": {
        "card": "#2d2e31",
        "edge": "#4c4d52",
        "ink": "#e3e1dc",
        "muted": "#a3a19b",
        "quiet": "#9a978f",
        "line": "#3c3d41",
        "ridge": "#77756f",
        "accent": "#7a9cc6",
    },
}

FONT_SIZES_PX = {
    "wordmark": 31,
    "version": 12,
    "status": 13,
    "right_label": 12,
    "tip_title": 13,
    "tip_count": 12,
    "tip_body": 13,
    "credit": 11,
}
ICON_LOGICAL_PX = 40


@dataclass(frozen=True)
class StartupTip:
    tip_id: str
    title: str
    body: str
    index: int


@dataclass(frozen=True)
class SpectrumLayer:
    points: tuple[tuple[float, float], ...]
    stroke_width: float
    opacity: float


def _tip(index: int, title: str, body: str) -> StartupTip:
    return StartupTip(f"tip-{index:02d}", title, body, index - 1)


# Order is the rotation order. IDs are stable positions, not titles.
# Every TIP_BATCH_SIZE records form one weekly batch. Append whole batches.
TIP_RECORDS: tuple[StartupTip, ...] = (
    _tip(1, "找回全局视野", "点 Home 或按 Ctrl+R，查看已绘通道的全部范围。"),
    _tip(2, "缩放与平移", "Ctrl+滚轮缩放时间，Shift+滚轮缩放幅值，拖动平移。"),
    _tip(3, "框选放大", "在图上拖出矩形，时间和幅值一起放大。"),
    _tip(4, "勾选即绘图", "左侧通道树勾选通道，就会画到当前 View。"),
    _tip(5, "拖进来绘图", "把通道拖进绘图区松手，即加入当前 View。"),
    _tip(6, "搜索通道", "通道树和通道下拉框都可以输入关键词查找。"),
    _tip(7, "固定读数", "单游标按 P 固定读数，再点图底 Pn 展开。"),
    _tip(8, "比较两点", "按 Ctrl+5 开双游标，看两点的时间差或幅值差。"),
    _tip(9, "五个工作区", "时域波形、频谱成分、时频变化、阶次转速、频响输入输出。"),
    _tip(10, "阶次看转速", "阶次以电机转速为基准，看频率怎样跟着转速走。"),
    _tip(11, "谱图取切片", "在时频或阶次谱图上点一下，取出该时刻的切片。"),
    _tip(12, "保存现场", "存成 .tlproj 项目，下次接着当前的通道和 View。"),
    _tip(13, "最近的文件", "点「打开」旁的箭头，搜索最近的项目和文件。"),
    _tip(14, "加入当前 View", "点文件卡片右下的 ＋，把已打开文件加入当前 View。"),
    _tip(15, "操作速查", "点底栏「?」搜索操作；悬停顶部按钮可看快捷键。"),
    _tip(16, "图表右键", "右键图面：查看全部、轴范围、网格。"),
    _tip(17, "分屏或叠加", "Ctrl+1 分屏，Ctrl+2 叠加，顺序跟左侧通道树一致。"),
    _tip(18, "多个 View", "时域最多 24 个 View；窄窗口显示编号，悬停看全名。"),
    _tip(19, "运算出新通道", "点通道树下「编辑通道」，可做微分、积分或两通道运算。"),
    _tip(20, "复制带读数", "复制按钮导出的图片会带上游标和读数。"),
    _tip(21, "一次处理多文件", "工具栏「批处理」用同一分析处理多个文件并导出。"),
    _tip(22, "在图上做标记", "打开标注后，左键添加，右键删除最近一个标记。"),
    _tip(23, "换一条横轴", "把通道拖到图最底部的 X 带，换成这路信号做横轴。"),
    _tip(24, "预设分析参数", "预设保存分析参数；切换时可以保留手动调过的坐标。"),
    _tip(25, "视角可回退", "Alt+左退回上一视角，Alt+右前进。Ctrl+Z 仍是撤销编辑。"),
    _tip(26, "看软件说明", "状态栏右侧书本图标打开软件说明书。"),
    _tip(27, "每屏几张图", "分屏时点叠加右侧的双图图标，选每屏显示几张。"),
    _tip(28, "单独调一根 Y 轴", "指针停在 Y 轴旁，滚轮平移，Shift+滚轮缩放。"),
    _tip(29, "比较幅值", "多选通道后右键「合并为共轴」，用同一根轴比较。"),
    _tip(30, "找到这条曲线", "分屏时右键已绘制的通道，选「定位到波形」。"),
    _tip(31, "全程缩略条", "时间范围下方的缩略条显示整段录制，拖框平移，双击看全部。"),
    _tip(32, "只算一段数据", "时间范围选「指定范围」，填好起止时间再点计算。"),
    _tip(33, "改完再计算", "修改分析参数后点计算才生效，之前的结果会先保留。"),
    _tip(34, "看实际参数", "点计算按钮右边的 ⓘ，查看实际的 Fs、NFFT 和窗长。"),
    _tip(35, "调谱图色阶", "拖动色条改变对比度，双击恢复。"),
    _tip(36, "调切片高度", "拖动谱图和切片之间的分隔条，双击恢复。"),
    _tip(37, "快速切换 View", "按 Alt+1 到 Alt+9，直接切到对应的 View。"),
    _tip(38, "给 View 改名", "双击 View 标签的名称，或按 F2。"),
    _tip(39, "浅色与深色", "点顶部的太阳或月亮图标，切换浅色和深色外观。"),
    _tip(40, "取消导入", "文件读取较慢时，可点状态栏的「取消导入」。"),
    _tip(41, "逐点移动游标", "单游标在图上时，按 ←/→ 移动，按 ↑/↓ 改步长。"),
    _tip(42, "固定双游标", "先点 A、B 两点，再按 P 固定这一段的读数。"),
    _tip(43, "看区间统计", "双游标点好 A、B，显示时间差和区间内的统计值。"),
    _tip(44, "选择游标内容", "在游标设置里开关圆圈、最大值点、最小值点和差值。"),
    _tip(45, "不开游标也能读数", "鼠标停在曲线旁会显示读数，单击可固定。"),
    _tip(46, "只看已选通道", "点通道树的「已选」，只列出已勾选的通道。"),
    _tip(47, "调整曲线顺序", "在左侧拖动通道，分屏和叠加的顺序跟着变。"),
    _tip(48, "改曲线颜色", "叠加图里双击曲线或它的 Y 轴，编辑颜色和坐标。"),
    _tip(49, "自己写公式", "通道编辑里选「自定义表达式…」，用 A、B、t 写公式。"),
    _tip(50, "平移时间", "通道编辑可按毫秒平移时间，正值右移，负值左移。"),
    _tip(51, "检查公式", "点表达式旁的 ✓ 检查，变红时再点一次看原因。"),
    _tip(52, "滤波跟着 View", "滤波开关和参数只作用于当前 View，其他 View 不变。"),
    _tip(53, "峰值保持", "频谱选「峰值保持」，每个频率保留多段中的最大值。"),
    _tip(54, "认出频谱曲线", "单击一条频谱曲线，下方预览会高亮对应的信号。"),
    _tip(55, "频响多个输出", "一个输入可配多个输出，逐对计算后叠加显示。"),
    _tip(56, "相干阈值", "频响的相干阈值只影响显示，不改计算结果。"),
    _tip(57, "一次看多个信号", "时频和阶次可多选信号，每个信号一个 View。"),
    _tip(58, "批量重算", "右键 View 标签选「批量重算 View…」，按各页设置计算。"),
    _tip(59, "回到完整图面", "分析图放大后按 Home 查看全部，参数里的范围不变。"),
    _tip(60, "两个 View 并排", "右键 View 标签，选「与其他 View 并排…」。"),
    _tip(61, "总览多个 View", "点 View 栏最右侧的 UltraView，把多个 View 放在一起看。"),
    _tip(62, "加入总览", "右键 View 标签选「加入总览」，不会重新计算。"),
    _tip(63, "在总览贴便签", "在 UltraView 按 N，点空白处就能写。"),
    _tip(64, "在总览画形状", "在 UltraView 按 S，选形状或连接线后拖动画出。"),
    _tip(65, "在总览框选", "在 UltraView 空白处拖动，可同时选中卡片和标注。"),
    _tip(66, "更新总览预览", "源 View 变化后，点卡片上的「更新」重新抓图。"),
    _tip(67, "演示总览", "点 UltraView 右上角的「演示」隐藏编辑控件，Esc 退出。"),
    _tip(68, "整理总览", "右键 UltraView 空白处，选「智能排版」或「紧凑排列」。"),
    _tip(69, "导出总览", "UltraView 导出的 PNG 按内容裁切，不带空白底板。"),
    _tip(70, "导出图像和数据", "右键图表选导出，可存成 PNG、SVG 或 CSV。"),
    _tip(71, "导出 WWT", "通道编辑可导出 WinWert 文件，有无损和紧凑两种。"),
    _tip(72, "存下批处理方案", "批处理设置可以「导出方案…」，下次导入直接用。"),
    _tip(73, "看批处理结果", "运行结束后点「查看详情」，逐项查看原因和警告。"),
    _tip(74, "批处理导出数据", "批处理默认不导出数据，需要时勾选「数据文件」。"),
    _tip(75, "复制后做标注", "复制图表后点缩略图，可加箭头、文字和序号。"),
    _tip(76, "完成标注", "在标注窗口按 Ctrl+Enter 完成并复制，Esc 逐级退出。"),
    _tip(77, "表格读错了", "右键表格的文件卡片，选「重新指定读取方式…」。"),
    _tip(78, "看导入提示", "点文件卡片上的提示图标，查看导入时的详细说明。"),
    _tip(79, "单点通道在哪", "只有一个数据点的通道，收在「单点通道」分组里。"),
    _tip(80, "重开项目以后", "项目保存来源和参数，重新打开后点计算得到结果。"),
)

# Compatibility pairs. Identity is ``tip_id``, not this tuple.
TIPS: tuple[tuple[str, str], ...] = tuple(
    (tip.title, tip.body) for tip in TIP_RECORDS
)


def validate_tip_records(records: Sequence[StartupTip]) -> None:
    """Reject an empty list, duplicate ids, or blank copy. Used by the generator."""

    if not records:
        raise ValueError("tip list is empty")
    seen: set[str] = set()
    for record in records:
        tip_id = str(record.tip_id).strip()
        if not tip_id:
            raise ValueError("tip id is empty")
        if tip_id in seen:
            raise ValueError(f"duplicate tip id: {tip_id}")
        seen.add(tip_id)
        if not str(record.title).strip() or not str(record.body).strip():
            raise ValueError(f"tip {tip_id} is missing title or body")
        if int(record.index) < 0:
            raise ValueError(f"tip {tip_id} has a negative index")


def tip_batch_count(records: Sequence[StartupTip] = TIP_RECORDS) -> int:
    count, rest = divmod(len(records), TIP_BATCH_SIZE)
    if count <= 0 or rest:
        raise ValueError(f"tips must fill whole batches of {TIP_BATCH_SIZE}: {len(records)}")
    return count


def tip_batch_for_date(day: date, *, batch_count: int | None = None) -> int:
    """Batch shown in the week of ``day``. Weeks start on Monday.

    Counting whole weeks instead of ISO week numbers keeps the order intact
    across a new year. ``tip_clock.cc`` repeats this rule for the launcher.
    """

    total = tip_batch_count() if batch_count is None else int(batch_count)
    if total <= 0:
        raise ValueError("tip batch count must be positive")
    return (day.toordinal() - 1) // 7 % total


def tip_batch(batch: int, records: Sequence[StartupTip] = TIP_RECORDS) -> tuple[StartupTip, ...]:
    if batch < 0 or batch >= tip_batch_count(records):
        raise ValueError(f"tip batch out of range: {batch}")
    start = batch * TIP_BATCH_SIZE
    return tuple(records[start:start + TIP_BATCH_SIZE])


def tip_by_id(tip_id: str, records: Sequence[StartupTip] = TIP_RECORDS) -> StartupTip:
    for record in records:
        if record.tip_id == tip_id:
            return record
    raise ValueError(f"unknown tip id: {tip_id!r}")


def choose_opening_index(randrange: Callable[[int], int], *, count: int | None = None) -> int:
    """Pick the session's only random position in the weekly batch. Call once."""

    total = TIP_BATCH_SIZE if count is None else int(count)
    if total <= 0:
        raise ValueError("tip list is empty")
    chosen = int(randrange(total))
    if chosen < 0 or chosen >= total:
        raise ValueError(f"opening tip index out of range: {chosen}")
    return chosen


def tip_index_for_elapsed(
    initial_index: int,
    visible_elapsed_ms: float,
    *,
    count: int | None = None,
    interval_ms: int = TIP_INTERVAL_MS,
) -> int:
    """Position in the batch shown at ``visible_elapsed_ms`` from first present.

    The index is ``floor(elapsed / interval)`` steps after the opening tip.
    It does not re-roll and does not depend on how many timer ticks fired.
    """

    total = TIP_BATCH_SIZE if count is None else int(count)
    if total <= 0:
        raise ValueError("tip list is empty")
    if initial_index < 0 or initial_index >= total:
        raise ValueError(f"initial tip index out of range: {initial_index}")
    interval = int(interval_ms)
    if interval <= 0:
        raise ValueError("tip interval must be positive")
    elapsed = 0 if visible_elapsed_ms < 0 else int(visible_elapsed_ms)
    return (int(initial_index) + elapsed // interval) % total


def status_label(
    stage: str,
    visible_elapsed_ms: float,
    *,
    slow: bool = False,
) -> str:
    if stage not in STAGE_LABELS:
        raise ValueError(f"unknown splash stage: {stage!r}")
    elapsed = 0 if visible_elapsed_ms < 0 else int(visible_elapsed_ms)
    if slow or elapsed >= int(SLOW_AFTER_MS):
        return SLOW_STATUS
    return STAGE_LABELS[stage]


def animation_phase(visible_elapsed_ms: float, period_ms: int) -> float:
    """0..1 phase from the first-present clock. Reduced motion stays at 0."""

    period = int(period_ms)
    if period <= 0:
        raise ValueError("animation period must be positive")
    elapsed = 0 if visible_elapsed_ms < 0 else int(visible_elapsed_ms)
    return (elapsed % period) / float(period)


def rail_segment_offset(phase: float, track_width: float) -> float:
    """Left edge of the moving segment, from hidden left to hidden right."""

    segment = track_width * RAIL_FRACTION
    return -segment + (float(phase) % 1.0) * (track_width + segment)


def display_scale_for_work_area(avail_width: float, avail_height: float) -> float:
    """Choose 1.5 or 1.0 from the logical work area, then shrink to fit."""

    max_w = max(160.0, float(avail_width) - WORK_AREA_MARGIN)
    max_h = max(160.0, float(avail_height) - WORK_AREA_MARGIN)
    card_w = float(CARD_WIDTH + 2 * SHADOW_PAD)
    card_h = float(CARD_HEIGHT + 2 * SHADOW_PAD)
    if (
        float(avail_height) >= LARGE_SCALE_MIN_AVAILABLE_HEIGHT
        and card_w * DISPLAY_SCALE_LARGE <= max_w
        and card_h * DISPLAY_SCALE_LARGE <= max_h
    ):
        return DISPLAY_SCALE_LARGE
    need_w = card_w * DISPLAY_SCALE_COMPACT
    need_h = card_h * DISPLAY_SCALE_COMPACT
    if need_w <= max_w and need_h <= max_h:
        return DISPLAY_SCALE_COMPACT
    return DISPLAY_SCALE_COMPACT * min(max_w / need_w, max_h / need_h)


def _compute_spectrum_layers() -> tuple[SpectrumLayer, ...]:
    rows: list[list[tuple[float, float]]] = []
    for row in range(SPECTRUM_ROWS):
        points: list[tuple[float, float]] = []
        for sample in range(SPECTRUM_SAMPLES):
            i = sample / 4.0
            x = 40.0 + i * 4.3 + row * 5.7
            peaks = (
                56.0 * math.exp(-(((i - 34.0 - row * 0.4) / 7.0) ** 2))
                + 90.0 * math.exp(-(((i - 67.0 + row * 0.55) / 8.0) ** 2))
                + 23.0 * math.exp(-(((i - 91.0) / 6.0) ** 2))
            )
            y = (
                150.0
                - row * 4.0
                - peaks * (0.50 + row * 0.035)
                + math.sin(i * 0.35 + row * 0.6) * 2.0
            )
            points.append((x, y))
        rows.append(points)

    ys = [point[1] for row in rows for point in row]
    y_min = min(ys)
    y_max = max(ys)
    span = y_max - y_min if y_max > y_min else 1.0
    layers: list[SpectrumLayer] = []
    last = SPECTRUM_ROWS - 1
    for row, points in enumerate(rows):
        mapped = tuple(
            (x, SPECTRUM_Y_TOP + (y - y_min) / span * SPECTRUM_Y_SPAN)
            for x, y in points
        )
        layers.append(
            SpectrumLayer(
                points=mapped,
                stroke_width=1.8 if row == last else 1.0,
                opacity=1.0 if row == last else 0.4 + 0.45 * row / last,
            )
        )
    return tuple(layers)


# Row 0 is the front row. Draw from the last row to the first and fill each one
# with the card color, so a front row hides what is behind it.
SPECTRUM_LAYERS = _compute_spectrum_layers()


def spectrum_reference_bounds() -> tuple[float, float, float, float]:
    xs = [point[0] for layer in SPECTRUM_LAYERS for point in layer.points]
    ys = [point[1] for layer in SPECTRUM_LAYERS for point in layer.points]
    return min(xs), min(ys), max(xs), max(ys)


def visual_payload() -> dict[str, Any]:
    """Canonical facts hashed into the native resource manifest."""

    return {
        "schema": SCHEMA,
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
        "app_credit": APP_CREDIT,
        "credit_left": CREDIT_LEFT,
        "right_label": RIGHT_LABEL,
        "mode_captions": list(MODE_CAPTIONS),
        "stages": [
            {"id": key, "label": STAGE_LABELS[key]}
            for key in (
                STAGE_PREPARING,
                STAGE_LOADING_COMPONENTS,
                STAGE_PREPARING_WORKSPACE,
            )
        ],
        "slow_status": SLOW_STATUS,
        "tips": [
            {"id": tip.tip_id, "title": tip.title, "body": tip.body, "index": tip.index}
            for tip in TIP_RECORDS
        ],
        "tip_batch_size": TIP_BATCH_SIZE,
        "geometry": {
            "card_width": CARD_WIDTH,
            "card_height": CARD_HEIGHT,
            "corner_radius": CORNER_RADIUS,
            "content_pad_x": CONTENT_PAD_X,
            "shadow_pad": SHADOW_PAD,
            "display_scale_large": DISPLAY_SCALE_LARGE,
            "display_scale_compact": DISPLAY_SCALE_COMPACT,
            "large_scale_min_available_height": LARGE_SCALE_MIN_AVAILABLE_HEIGHT,
            "work_area_margin": WORK_AREA_MARGIN,
            "spectrum_rows": SPECTRUM_ROWS,
            "spectrum_samples": SPECTRUM_SAMPLES,
        },
        "motion": {
            "tip_interval_ms": TIP_INTERVAL_MS,
            "slow_after_ms": SLOW_AFTER_MS,
            "rail_period_ms": RAIL_PERIOD_MS,
            "rail_fraction": RAIL_FRACTION,
            "rail_rest": RAIL_REST,
            "frame_interval_ms": FRAME_INTERVAL_MS,
        },
        "layout_y": dict(LAYOUT_Y),
        "themes": {name: dict(colors) for name, colors in THEME_COLORS.items()},
        "theme_setting": {
            "org": SETTINGS_ORG,
            "app": SETTINGS_APP,
            "key": SETTINGS_KEY,
        },
        "fonts": {
            "wordmark_family": WORDMARK_FAMILY,
            "windows_candidates": list(WINDOWS_FONT_CANDIDATES),
        },
        "font_sizes_px": dict(FONT_SIZES_PX),
        "icon_logical_px": ICON_LOGICAL_PX,
    }


def content_hash(payload: Mapping[str, Any] | None = None) -> str:
    body = visual_payload() if payload is None else payload
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


validate_tip_records(TIP_RECORDS)
tip_batch_count(TIP_RECORDS)
