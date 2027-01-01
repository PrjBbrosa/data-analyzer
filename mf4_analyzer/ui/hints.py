"""Curated chart hint registry.

The chart bar consumes this module instead of parsing design docs or keeping
free-floating hint strings in widget code.
"""
import math
import unicodedata
from dataclasses import dataclass, field

from PyQt5.QtCore import QSettings

from ..theme_choice import THEME_LABELS
from .command_registry import CommandId, native_text_for


DISCOVERED_SETTINGS_KEY = "chartHints/discovered"


# The footer shares one bar between a left (rotating gesture) slot and a right
# (discovery) slot that hug opposite edges. Each line must therefore stay short
# enough that the two do not collide on a normal-width chart, so every registry
# hint is capped at HINT_MAX_WIDTH *full-width units*: CJK ideographs and
# full-width punctuation count 1; narrow ASCII/Latin glyphs (letters, digits,
# spaces, "·", "→") count 0, since they render at ~half width and are not what
# drives a hint past the bar. ``test_hints`` enforces this on ``all_hints()`` so
# new hints stay within budget at definition time. (On a too-narrow window the
# left slot simply elides — see chart_stack's bottom hint bar.)
HINT_MAX_WIDTH = 18

# Longer Inspector copy of ``time.drop_set_xaxis``. The footer discovery
# slot stays short (HINT_MAX_WIDTH); this sentence sits under the 横坐标
# 「应用」 button and can be dismissed into that footer.
XAXIS_DROP_PANEL_HINT = "把通道拖到图底横坐标带，松手即可设为横坐标。"
XAXIS_DROP_PANEL_DISMISSED_TOAST = "已收藏到左下角帮助提示"
CURVE_HOVER_LABEL = "靠近曲线显示读数"
CURVE_HOVER_TIP = "时域和频谱共用。关闭游标后，在曲线旁停留。读数亮起后，原地单击即可固定该样本，也可点空心点或读数框。松开即显示实心点。「峰」「谷」代表附近的实际极值样本。"
CURSOR_CURVE_POINTS_LABEL = "放大时显示采样点"
CURSOR_CURVE_POINTS_UNAVAILABLE = "当前图需使用时间横轴并含可显示采样点的原生 MF4 曲线"
CURSOR_SAMPLE_RING_LABEL = "吸附点圆圈"
CURSOR_FREE_SNAP_HINT = "按住 {key} 临时取消吸附"
DBC_CARD_SELECTION_HINT = "↑/↓ 选择 DBC · Enter 或双击打开可用组合"
VIEW_TEMPLATE_EMPTY_HINT = "还没有模板。勾选通道后，点左下角「存为模板」。"
VIEW_TEMPLATE_AUTO_HINT = "打开新文件时，用此模板自动创建 View。一次只能选一个模板，取消勾选即可关闭。"
DBC_FOLDER_RULE_HINT = "完整覆盖且抽样通过后可用"
CURSOR_SAMPLE_RING_HINTS = {
    "off": "空心圆标记游标读数采用的实测点",
    "single": "空心圆标记读数采用的实测点",
    "dual": "空心圆标记 A / B 命中的实测点",
}
XAXIS_CURVE_BOUND_HINT = (
    "当前曲线使用文件内各自绑定的横坐标，不是自动时间轴"
)


def hint_display_width(text):
    """Full-width-glyph count of ``text`` (the bottom-bar length budget).

    East-Asian Wide (``W``) and Fullwidth (``F``) characters count 1; every
    other character counts 0. See ``HINT_MAX_WIDTH`` for the rationale.
    """
    return sum(
        1 for ch in text if unicodedata.east_asian_width(ch) in ("W", "F")
    )


# Variable-dwell rotation tuning. The footer shows one rotating hint at a time;
# higher-priority hints linger longer so the important gestures stay readable
# while low-frequency tips still get a brief turn each lap.
_DWELL_BASE_MS = 4000
_DWELL_PER_PRIORITY_MS = 80
_DWELL_MIN_MS = 3500
_DWELL_MAX_MS = 13000

# "The longer you use it, the quieter it gets." A rotating hint whose gesture the
# user keeps performing loses weight each session-use and is dropped from the
# pool entirely once it has been used / discovered enough times. recently_used is
# a session set (no count), so a single repeat demotes; a persisted ``discovered``
# id (mark_discovered) is treated as a full retirement of its rotating echo.
_USED_WEIGHT_PENALTY = 60
_RETIRE_AFTER_USES = 1  # a session-used rotating hint drops out for that session


@dataclass(frozen=True)
class Hint:
    id: str
    text: str
    surface: str
    scope: str = "chart"
    tier: str = "S"
    modes: frozenset[str] = field(default_factory=frozenset)
    plot_modes: frozenset[str] = field(default_factory=frozenset)
    cursor_modes: frozenset[str] = field(default_factory=frozenset)
    mouse_modes: frozenset[str] = field(default_factory=frozenset)
    chart_kinds: frozenset[str] = field(default_factory=frozenset)
    requires: frozenset[str] = field(default_factory=frozenset)
    retire_on: str | None = None
    priority: int = 50
    ship: str = "now"
    # Both optional: when left None they fall back to priority-derived defaults so
    # every legacy hint keeps its old rotation behavior unchanged.
    dwell_ms: int | None = None  # how long this hint lingers in the footer
    weight: int | None = None    # rotation-pool ordering weight (defaults to priority)
    # When a discovery id retires this rotating hint's "echo" (e.g. the base-gesture
    # anchor for a capability the user has now exercised), name it here.
    retire_when_discovered: str | None = None

    def effective_dwell_ms(self) -> int:
        if self.dwell_ms is not None:
            base = int(self.dwell_ms)
        else:
            base = _DWELL_BASE_MS + max(0, int(self.priority)) * _DWELL_PER_PRIORITY_MS
        return max(_DWELL_MIN_MS, min(_DWELL_MAX_MS, base))

    def base_weight(self) -> int:
        return int(self.weight) if self.weight is not None else int(self.priority)


@dataclass(frozen=True)
class HintState:
    mode: str = ""
    plot_mode: str = ""
    cursor_mode: str = "off"
    mouse_mode: str = ""
    chart_kind: str = ""
    annotation_on: bool = False
    discovered: frozenset[str] = field(default_factory=frozenset)
    recently_used: frozenset[str] = field(default_factory=frozenset)
    # ---- Situational signals (drive the ``nudge`` surface). These describe the
    # current DATA situation, not the page mode, so the footer can proactively
    # point at a capability the moment it becomes useful. All default to a calm
    # value so existing callers/tests are unaffected. ----
    channel_count: int = 0      # plotted channels (overlay/subplot)
    same_unit: bool = False     # all plotted channels share one unit
    has_axis_group: bool = False  # at least one shared-axis (共轴) group exists
    amp_disparate: bool = False  # one curve dwarfed by another (range ratio big)
    colorbar_dead: bool = False  # heatmap colour window collapsed to ~one colour
    clipped: bool = False        # a plotted signal looks saturated / clipped
    subplot_scrollable: bool = False
    # dB-reference-defaults migration nudge (spec 2026-07-12 S5): the section's
    # CURRENT analysis View mode/value ("manual"/"auto" + the compound
    # control's numeric value) plus whether the focused source's Auto
    # resolution would actually differ from the legacy 1.0 default. All three
    # are read off the live Inspector/resolver state at signal-feed time, not
    # derived here -- this dataclass only carries the raw facts so the
    # predicate stays a pure, testable function of them.
    db_reference_mode: str = ""
    db_reference_value: float = 1.0
    db_reference_source_resolvable: bool = False


def command_shortcut_text(command_id: CommandId) -> str:
    """Project an installed command's platform text from the registry."""
    return native_text_for(command_id)


NAV_SHORTCUTS = {
    "home": command_shortcut_text(CommandId.RESET_VIEW),
    "back": command_shortcut_text(CommandId.VIEW_BACK),
    "forward": command_shortcut_text(CommandId.VIEW_FORWARD),
    "next_view": command_shortcut_text(CommandId.NEXT_VIEW),
    "previous_view": command_shortcut_text(CommandId.PREVIOUS_VIEW),
    "pan": "Ctrl+G",
    "zoom": "Ctrl+B",
}

TIME_CARD_SHORTCUTS = (
    ("btn_subplot", "分屏", "Ctrl+1"),
    ("btn_overlay", "叠加", "Ctrl+2"),
    ("cursor_off", "游标关", "Ctrl+3"),
    ("cursor_single", "单游标", "Ctrl+4"),
    ("cursor_dual", "双游标", "Ctrl+5"),
)

# Chart P pins a readout; it is not a toolbar button. Board/markup still use P for 画笔.
_SHORTCUTS = {
    **NAV_SHORTCUTS,
    **{key: shortcut for key, _label, shortcut in TIME_CARD_SHORTCUTS},
    "pin_cursor": "P",
}

_HINTS = (
    Hint(
        id="toolbar.theme_toggle",
        text=f"顶部太阳／月亮切换{THEME_LABELS['precision_light']}或{THEME_LABELS['graphite']}",
        surface="discovery",
        priority=18,
    ),
    Hint(
        id="startup.splash_panel",
        text="启动面板在主窗前关闭，表示启动中",
        surface="discovery",
        priority=21,
    ),
    Hint(
        id="preset.keep_manual_axes",
        text="切换预设可保留手动坐标范围",
        surface="discovery",
        priority=29,
    ),
    Hint(
        id="preset.baseline_highlight",
        text="蓝色高亮是当前预设基准",
        surface="discovery",
        priority=28,
    ),
    Hint(
        id="preset.target_axis_dot",
        text="黄点对比目标预设坐标",
        surface="discovery",
        priority=26,
    ),
    Hint(
        id="preset.slot_source_note",
        text="槽位更新或来源未知可再加载",
        surface="discovery",
        priority=25,
    ),
    Hint(
        id="analysis.range_invalid_keep",
        text="非法范围需改回，不退全时段",
        surface="discovery",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=27,
    ),
    Hint(
        id="analysis.range_boundary_align",
        text="有交集的越界范围可确认对齐",
        surface="discovery",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=27,
    ),
    Hint(
        id="analysis.page_prepare",
        text="分析页空闲时自动准备",
        surface="discovery",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=22,
    ),
    Hint(
        id="time.time_range_mode",
        text="全时段用完整数据；指定范围取视窗",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=24,
    ),
    Hint(
        id="time.overview_strip",
        text="拖右侧缩略条的框移动图面，Esc撤销",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=25,
    ),
    Hint(
        id="analysis.overview_strip",
        text="缩略条：全时段看图，指定范围选数据",
        surface="discovery",
        modes=frozenset({"fft", "fft_time", "order"}),
        priority=25,
    ),
    Hint(
        id="frf.overview_strip",
        text="在右侧缩略条上拖一段选范围",
        surface="discovery",
        modes=frozenset({"frf"}),
        priority=25,
    ),
    Hint(
        id="channel.searchable_combo",
        text="通道下拉框可输入关键词搜索",
        surface="discovery",
        priority=30,
    ),
    Hint(
        id="channel.filter_restore",
        text="清除筛选恢复展开滚动，不改勾选显隐",
        surface="discovery",
        priority=47,
    ),
    Hint(
        id="wheel.zoom_x",
        text="Ctrl + 滚轮 缩放 X",
        surface="persistent",
        priority=100,
    ),
    Hint(
        id="wheel.zoom_y",
        text="Shift + 滚轮 缩放 Y",
        surface="persistent",
        priority=90,
    ),
    Hint(
        id="panel.hover_peek",
        text="悬停边缘可操作，移开收起，点击固定",
        surface="discovery",
        priority=19,
    ),
    Hint(
        id="toolbar.shortcuts_exist",
        text="顶部按钮支持快捷键，悬停按钮即可查看",
        surface="discovery",
        retire_on="shortcut",
        priority=100,
    ),
    Hint(
        id="toolbar.save_as_menu",
        text="保存旁箭头可另存为或关闭",
        surface="discovery",
        retire_on="save_as",
        priority=40,
    ),
    Hint(
        id="toolbar.recent_menu",
        text="打开旁箭头可搜索最近的项目和文件",
        surface="discovery",
        retire_on="recent_open",
        priority=40,
    ),
    Hint(
        id="chart.copy_image",
        text="蓝色双页图标高清复制，右键选清晰度",
        surface="discovery",
        retire_on="copy_image",
        priority=95,
    ),
    Hint(
        id="channel.export_wwt_storage",
        text="导出设置可选 WWT 无损·紧凑",
        surface="discovery",
        retire_on="export_wwt",
        priority=70,
    ),
    Hint(
        id="channel.time_shift",
        text="通道编辑可按毫秒平移时间",
        surface="discovery",
        priority=70,
    ),
    Hint(
        id="channel.multi_input",
        text="多通道运算点「添加通道」可选 24 路",
        surface="discovery",
        priority=35,
    ),
    Hint(
        id="channel.expression_check",
        text="表达式旁 ✓ 可检查，点击看原因",
        surface="discovery",
        priority=35,
    ),
    Hint(
        id="channel.cross_clock",
        text="跨时钟可选栅格和各路取值方法",
        surface="discovery",
        priority=35,
    ),
    Hint(
        id="channel.project_persistence",
        text="派生通道随项目保存",
        surface="discovery",
        priority=36,
    ),
    Hint(
        id="file.wwt_create_views",
        text="WWT 按 WinWert 窗口创建时域 View",
        surface="discovery",
        retire_on="wwt_create_views",
        priority=65,
    ),
    Hint(
        id="file.wwt_batch_choice",
        text="剩余 WWT 可沿用本次选择",
        surface="discovery",
        retire_on="wwt_batch_choice",
        priority=44,
    ),
    Hint(
        id="file.import_details",
        text="导入提示自动收起，点文件卡片图标再看",
        surface="discovery",
        priority=43,
    ),
    Hint(
        id="file.asc_counts",
        text="点文件卡片图标查看 ASC 帧数与总线提示",
        surface="discovery",
        priority=42,
    ),
    Hint(
        id="file.import_cancel",
        text="超时只加倍时限，超限可查看详情",
        surface="discovery",
        priority=43,
    ),
    Hint(
        id="file.head_hdf_attempt_once",
        text="超预算可选「仅本次尝试打开」",
        surface="discovery",
        priority=43,
    ),
    Hint(
        id="file.import_status_cancel",
        text="点状态栏进度看文件名，可取消导入",
        surface="discovery",
        priority=44,
    ),
    Hint(
        id="file.zfd_timebase",
        text="ZFD 时基无效则拒绝导入",
        surface="discovery",
        priority=42,
    ),
    Hint(
        id="file.mf4_source_labels",
        text="MF4 文件内来源编号，悬停查看或搜索",
        surface="discovery",
        priority=41,
    ),
    Hint(
        id="file.mf4_shared_axis",
        text="MF4 共享轴会提示时间范围",
        surface="discovery",
        priority=41,
    ),
    Hint(
        id="file.native_sampling_project",
        text="MF4 多采样率默认关，内存超限可开启重试",
        surface="discovery",
        priority=40,
    ),
    Hint(
        id="replay.mf4_alignment",
        text="时间回退须先选段才能播",
        surface="discovery",
        priority=40,
    ),
    Hint(
        id="frf.align_then_compute",
        text="同轴直接算；整数比才对齐",
        surface="discovery",
        modes=frozenset({"frf"}),
        priority=44,
    ),
    Hint(
        id="time.custom_x_paths",
        text="显示设置：极值点/差值；数值/完整；X↑/X↓",
        surface="discovery",
        modes=frozenset({"time"}),
        retire_on="custom_x_dual_cursor",
        priority=43,
    ),
    Hint(
        id="time.native_samples",
        text="原生游标读原始采样，不读包络",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=42,
    ),
    Hint(
        id="time.sample_points",
        text="游标设置可开关原生 MF4 放大时的采样点",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=42,
    ),
    Hint(
        id="time.cursor_near",
        text="游标 ≈ 表示取邻点、插值或端点保持",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=42,
    ),
    Hint(
        id="time.cursor_free_snap",
        text="游标靠近采样点才吸附；按住 Option/Alt 不吸",
        surface="discovery",
        modes=frozenset({"time"}),
        cursor_modes=frozenset({"single", "dual"}),
        priority=42,
    ),
    Hint(
        id="time.cursor_keyboard_step",
        text="时间轴单游标：图上按 ←/→ 移动，↑/↓ 调步长",
        surface="discovery",
        modes=frozenset({"time"}),
        cursor_modes=frozenset({"single"}),
        priority=42,
    ),
    Hint(
        id="chart.toolbar_pan",
        text="窄工具栏：点左右箭头或滚轮查看更多",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "order", "frf"}),
        priority=41,
    ),
    Hint(
        id="time.record_curve_eye",
        text="所属文件下眼睛可单条隐藏",
        surface="discovery",
        modes=frozenset({"time"}),
        retire_on="record_curve_eye",
        priority=46,
    ),
    Hint(
        id="analysis.viewport_keep",
        text="分析图缩放会随 View 保存",
        surface="discovery",
        modes=frozenset({"fft", "fft_time", "order"}),
        retire_on="analysis_viewport",
        priority=54,
    ),
    Hint(
        id="ultraview.unplaced_badge",
        text="未放置角标直达托盘",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "frf", "order"}),
        retire_on="ultraview_unplaced_badge",
        priority=56,
    ),
    Hint(
        id="chart.right_click_menu",
        text="右键图表 → 查看全部 · 轴范围 · 网格",
        surface="discovery",
        retire_on="chart_context_menu",
        priority=90,
    ),
    Hint(
        id="chart.custom_action_slot",
        text="右键鼠标行▾ → 换绑常用动作",
        surface="discovery",
        retire_on="custom_action_rebind",
        priority=50,
    ),
    Hint(
        id="chart.range_tab",
        text="轴范围 Tab 切换起止",
        surface="discovery",
        retire_on="range_tab",
        priority=49,
    ),
    Hint(
        id="batch.recent_files",
        text="批处理从磁盘右侧箭头打开最近文件",
        surface="discovery",
        retire_on="batch_open",
        priority=44,
    ),
    Hint(
        id="batch.method_first",
        text="批处理默认时域，可切换分析方法",
        surface="discovery",
        retire_on="batch_open",
        priority=46,
    ),
    Hint(
        id="batch.export_options",
        text="切片≤4仅FFT-时间/阶次 · 完成后开输出目录会记住",
        surface="discovery",
        retire_on="batch_open",
        priority=45,
    ),
    Hint(
        id="batch.data_export_opt_in",
        text="数据默认不导出 · 大 XLSX 运行前红色提示",
        surface="discovery",
        retire_on="batch_open",
        priority=39,
    ),
    Hint(
        id="batch.layout_when_separate",
        text="每项单独时图内布局不可改",
        surface="discovery",
        retire_on="batch_open",
        priority=43,
    ),
    Hint(
        id="batch.fft_single_frame",
        text="单帧FFT不用窗长与平均重叠",
        surface="discovery",
        retire_on="batch_open",
        priority=41,
    ),
    Hint(
        id="batch.data_only_preview",
        text="仅导出数据时图片设置仅预览",
        surface="discovery",
        retire_on="batch_open",
        priority=40,
    ),
    Hint(
        id="batch.count_pending",
        text="目标数待确定时先等来源",
        surface="discovery",
        retire_on="batch_open",
        priority=39,
    ),
    Hint(
        id="batch.disabled_keeps_value",
        text="禁用项变灰仍保留原值",
        surface="discovery",
        retire_on="batch_open",
        priority=38,
    ),
    Hint(
        id="batch.result_details",
        text="底栏查看详情 · Esc收起 · 可检查",
        surface="discovery",
        retire_on="batch_open",
        priority=42,
    ),
    Hint(
        id="channel.right_click",
        text="通道右键：单选复制/设左轴，多选共轴",
        surface="discovery",
        retire_on="channel_context_menu",
        priority=80,
    ),
    Hint(
        id="time.drop_join_view",
        text="拖通道到绘图区即可加入 View",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=83,
    ),
    Hint(
        id="time.drop_set_xaxis",
        text="拖到底部横坐标带设为 X",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=82,
    ),
    Hint(
        id="time.nav_reorder",
        text="通道树拖文件/通道排序，画布内不能拖行",
        surface="discovery",
        modes=frozenset({"time"}),
        priority=79,
    ),
    Hint(
        id="file.scope_follow",
        text="链接菜单：文件范围跟随 / MF4 多采样率",
        surface="discovery",
        priority=78,
    ),
    Hint(
        id="file.attach_current_view",
        text="文件卡片 ＋：加入当前 View，不勾选通道",
        surface="discovery",
        priority=77,
    ),
    Hint(
        id="view.history",
        text=f"视角后退已改为 {NAV_SHORTCUTS['back']}",
        surface="discovery",
        retire_on="view_history",
        priority=60,
        ship="now",
    ),
    # ---- 时域 View 标签栏紧凑态 (12-View 扩容 4abd5f4, shipped 2026-07-16) ----
    # Narrowing the window flips the tab bar to dot + ordinal labels
    # (view_tabbar._set_density), so the View NAMES disappear and live only in
    # the tooltip. The first narrow drag reads as "我的 View 名字哪去了", not
    # "这是紧凑模式" — the confusion this answers, exactly like the sibling
    # view.history entry above. Deliberately NOT a nudge: a nudge gates on a
    # HintState data signal fed by _ChartCard._nudge_signals(), and the tab bar
    # is a sibling widget that feeds nothing into that state.
    # Priority 65 seats it below coaxis.merge / channel.export_wwt_storage
    # (both 70) and above the custom-action slot (50). Retired by
    # view_tabbar._mark_compact_tabs_discovered() from BOTH the compact
    # tab's tooltip and the » menu — the
    # overflow menu alone would never fire for a row that compacts without
    # overflowing. The 24 cap and the » menu itself live in the quickref panel
    # (时域 View row); repeating them here would just be footer noise.
    Hint(
        id="view.compact_tabs",
        text="窄窗口 View 标签只剩编号，悬停可看全名",
        surface="discovery",
        modes=frozenset({"time"}),
        retire_on="view_tab_compact_seen",
        priority=65,
    ),
    Hint(
        id="time.view_fade",
        text="单图切 View：就绪后淡入",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "frf", "order"}),
        priority=39,
    ),
    Hint(
        id="view.quick_close",
        text="当前 View 色标可关闭，其他 View 首击只切换",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "frf", "order"}),
        retire_on="view_tab_close_seen",
        priority=64,
    ),
    Hint(
        id="markup.capabilities",
        text="按下即画 · 空格平移 · Esc 逐级退出 · Ctrl+Enter 完成复制",
        surface="discovery",
        scope="markup",
        retire_on="markup_open",
        priority=40,
        ship="now",
    ),
    Hint(
        id="overlay.drag_y",
        text="右键目标 Y 轴改范围 · 调刻度密度保留范围",
        surface="context",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay"}),
        priority=100,
    ),
    Hint(
        id="subplot.height",
        requires=frozenset({"subplot_scrollable"}),
        text="每屏张数可选自动或固定张数",
        surface="context",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"subplot"}),
        priority=65,
    ),
    Hint(
        id="fft.preview_visible_range",
        text="全时段下缩放预览，计算仍用全段",
        surface="context",
        modes=frozenset({"fft"}),
        priority=65,
    ),
    Hint(
        id="subplot.scroll",
        text="图内滚轮浏览通道 · Y 轴旁滚轮平移该轴",
        surface="context",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"subplot"}),
        requires=frozenset({"subplot_scrollable"}),
        priority=125,
    ),
    Hint(
        id="subplot.locate",
        text="右键已绘制的通道 → 定位到波形",
        surface="context",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"subplot"}),
        requires=frozenset({"subplot_scrollable"}),
        priority=105,
    ),
    Hint(
        id="subplot.scroll_cursor",
        text="游标读本屏 · P 固定整个 View 的测量",
        surface="context",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"subplot"}),
        cursor_modes=frozenset({"single", "dual"}),
        requires=frozenset({"subplot_scrollable"}),
        priority=110,
    ),
    Hint(
        id="subplot.wheel_target",
        text="在 Y 轴旁滚动可上下平移该通道",
        surface="context",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"subplot"}),
        priority=100,
    ),
    Hint(
        id="cursor.dual_ab",
        text="点 A 点 B → 显示 ΔT 与区间统计",
        surface="context",
        modes=frozenset({"time"}),
        cursor_modes=frozenset({"dual"}),
        priority=120,
    ),
    Hint(
        id="cursor.pin_single",
        text="P 固定；数值/完整；点 Pn 开合；×删除；含频响",
        surface="context",
        modes=frozenset({"time", "fft", "frf"}),
        cursor_modes=frozenset({"single"}),
        priority=115,
    ),
    Hint(
        id="cursor.pin_dual",
        text="先放 A/B；P 固定；数值/完整；×删除",
        surface="context",
        modes=frozenset({"time", "fft", "frf"}),
        cursor_modes=frozenset({"dual"}),
        priority=110,
    ),
    Hint(
        id="cursor.pin_off",
        text="关游标不隐藏已固定",
        surface="context",
        tier="A",
        modes=frozenset({"time", "fft", "frf"}),
        cursor_modes=frozenset({"off"}),
        priority=63,
    ),
    # ---- 频响（FRF）----
    # The explicit toolbar control enables the shared three-plot frequency
    # cursor. The threshold only affects presentation; the explicit action
    # copies a time range once and is never a live pan/zoom subscription.
    Hint(
        id="frf.linked_cursor",
        text="频响游标数值留短标签，双看Δ，仅A待B",
        surface="context",
        modes=frozenset({"frf"}),
        priority=120,
        dwell_ms=8000,
    ),
    Hint(
        id="frf.cursor_settings",
        text="游标设置可选圆圈、读数和幅值极值",
        surface="context",
        modes=frozenset({"frf"}),
        cursor_modes=frozenset({"single", "dual"}),
        priority=115,
        dwell_ms=8000,
    ),
    Hint(
        id="fft.legend_pin",
        text="移入图例点图钉解锁，移出隐藏",
        surface="context",
        modes=frozenset({"fft"}),
        chart_kinds=frozenset({"fft"}),
        priority=60,
    ),
    Hint(
        id="fft.frequency_cursor",
        text="频谱游标：数值/完整，窄时+N，放大恢复",
        surface="context",
        modes=frozenset({"fft"}),
        priority=120,
        dwell_ms=8000,
    ),
    Hint(
        id="fft.cursor_settings",
        text="游标设置可选圆点、序号、差值和峰值",
        surface="context",
        modes=frozenset({"fft"}),
        cursor_modes=frozenset({"single", "dual"}),
        priority=115,
        dwell_ms=8000,
    ),
    Hint(
        id="fft.average_overlap",
        text="平均时重叠率填 0–95%，Esc 恢复原值",
        surface="context",
        modes=frozenset({"fft"}),
        priority=55,
    ),
    Hint(
        id="fft.signal_rates",
        text="多采样率时，悬停 Fs 查看各信号",
        surface="context",
        modes=frozenset({"fft"}),
        priority=50,
    ),
    Hint(
        id="fft.auto_nfft",
        text="自动NFFT优先4096，低Fs按窗长",
        surface="context",
        modes=frozenset({"fft", "fft_time"}),
        priority=80,
        dwell_ms=4000,
    ),
    Hint(
        id="analysis.auto_range_scope",
        text="自动全频段，幅值适配当前窗口",
        surface="context",
        modes=frozenset({"fft", "fft_time", "order"}),
        priority=70,
        dwell_ms=8000,
    ),
    Hint(
        id="analysis.manual_axis_commit",
        text="手动轴范围按回车或移开焦点生效",
        surface="context",
        modes=frozenset({"fft", "fft_time", "order"}),
        priority=55,
    ),
    Hint(
        id="analysis.color_scale_scope",
        text="自动色阶仅调对比度，不裁数据",
        surface="context",
        modes=frozenset({"fft_time", "order"}),
        priority=65,
        dwell_ms=8000,
    ),
    Hint(
        id="analysis.project_compute",
        text="重开项目只恢复设置，请点击计算",
        surface="context",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=70,
        dwell_ms=8000,
    ),
    Hint(
        id="analysis.explicit_compute",
        text="改参数保留上次结果，点计算才应用",
        surface="context",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=70,
        dwell_ms=8000,
    ),
    Hint(
        id="analysis.zoom_scope",
        text="Home 查看全部；重新计算按参数显示",
        surface="context",
        modes=frozenset({"fft", "fft_time", "order"}),
        priority=65,
        dwell_ms=6000,
    ),
    Hint(
        id="analysis.time_axis_scope",
        text="点 ⓘ 看实际分析参数，时域保留原始时间",
        surface="context",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=70,
        dwell_ms=6000,
    ),
    # Multi-output FRF: the output panel changes display preferences only.
    Hint(
        id="frf.legend_focus_visibility",
        text="在「全部输出」选当前输出、切换显隐",
        surface="context",
        modes=frozenset({"frf"}),
        priority=115,
        dwell_ms=8000,
    ),
    Hint(
        id="frf.cancel_group",
        text="点进度看视图，取消后保留已完成项",
        surface="context",
        modes=frozenset({"frf"}),
        priority=85,
    ),
    Hint(
        id="frf.multi_output_units",
        text="多输出缺单位须勾确认，仅本次有效",
        surface="context",
        modes=frozenset({"frf"}),
        priority=90,
    ),
    Hint(
        id="frf.coherence_display_only",
        text="相干阈值只影响显示，不改数据",
        surface="context",
        modes=frozenset({"frf"}),
        priority=110,
    ),
    Hint(
        id="frf.retry_compute",
        text="计算失败可重试，范围与输入会重新检查",
        surface="context",
        modes=frozenset({"frf"}),
        priority=75,
    ),
    Hint(
        id="frf.custom_x_limit",
        text="自定义 X 不是秒，不能作频响范围",
        surface="context",
        modes=frozenset({"frf"}),
        priority=90,
    ),
    Hint(
        id="frf.view_in_time_domain",
        text="时域查看新建或复用对应 View",
        surface="context",
        modes=frozenset({"frf"}),
        priority=80,
    ),
    # Heatmaps use the left tree for both single and multiple targets.
    Hint(
        id="heatmap.multichannel_new",
        text="每个信号一个 View，本区最多 24 个",
        surface="context",
        modes=frozenset({"fft_time", "order"}),
        priority=85,
        dwell_ms=8000,
    ),
    Hint(
        id="heatmap.selection_preview",
        text="已选通道可滚动，点行定位到核对清单",
        surface="context",
        modes=frozenset({"fft_time", "order"}),
        priority=70,
        dwell_ms=8000,
    ),
    Hint(
        id="heatmap.multichannel_existing",
        text="右键 View 标签，按各页设置批量重算",
        surface="context",
        modes=frozenset({"fft_time", "order"}),
        priority=75,
    ),
    Hint(
        id="spectrogram.slice",
        text="点击谱图某一时刻 → 查看该帧频率切片",
        surface="context",
        modes=frozenset({"fft_time"}),
        chart_kinds=frozenset({"fft_time"}),
        priority=100,
    ),
    Hint(
        id="spectrogram.memory_budget",
        text="时频内存超限时，右栏显示可用参数",
        surface="context",
        modes=frozenset({"fft_time"}),
        chart_kinds=frozenset({"fft_time"}),
        priority=60,
    ),
    Hint(
        id="annotation.mode",
        text="左键添加标注 · 右键删除最近一处 · 只改焦点",
        surface="context",
        modes=frozenset({"fft", "frf", "order"}),
        requires=frozenset({"annotation_on"}),
        priority=100,
    ),
    Hint(
        id="subplot.shift_y",
        text="Shift + 滚轮：缩放鼠标所在分屏图 Y 轴",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"subplot"}),
        priority=80,
    ),
    Hint(
        id="zoom.guard",
        text="框选 → X/Y 同缩 · 各通道按比例缩 Y",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay"}),
        mouse_modes=frozenset({"zoom"}),
        priority=80,
    ),
    # ---- Anchor hints (base gestures, folded into the rotation pool) ----
    # These replace the old static persistent label. They are the longest-dwell,
    # highest-weight entries so the universal base gesture stays readable on every
    # lap, while the section text matches what that section's wheel actually does.
    # Every section's canvas honours Ctrl→X / Shift→Y, so that gesture is the
    # first hint on each page after launch; the heatmaps add their own
    # slice/colorbar gesture right behind it.
    Hint(
        id="anchor.line_wheel",
        text="Ctrl / Shift + 滚轮 缩放 X / Y",
        surface="anchor",
        modes=frozenset({"time", "fft", "fft_time", "order", "frf"}),
        priority=70,
        dwell_ms=13000,
        weight=140,
    ),
    Hint(
        id="anchor.heatmap_gesture",
        text="点击谱图取切片 · 拖 colorbar 调色阶",
        surface="anchor",
        modes=frozenset({"fft_time", "order"}),
        priority=70,
        dwell_ms=12000,
        weight=130,
    ),
    # ---- Section-specific hidden-gesture tips ----
    # Spectrogram (FFT-vs-Time / Order): slice picking, marker drag, colorbar
    # scaling/reset, and the draggable map/slice divider. Gated to the heatmap
    # sections so they only surface on the right pages.
    Hint(
        id="spectrogram.colorbar_scale",
        text="拖 colorbar 调色阶 · 双击重置",
        surface="context",
        tier="A",
        modes=frozenset({"fft_time", "order"}),
        chart_kinds=frozenset({"fft_time", "order"}),
        priority=70,
        retire_when_discovered="spectrogram.colorbar",
    ),
    Hint(
        id="spectrogram.divider",
        text="拖分隔条调谱图/切片高度 · 双击重置",
        surface="context",
        tier="A",
        modes=frozenset({"fft_time", "order"}),
        chart_kinds=frozenset({"fft_time", "order"}),
        priority=60,
        retire_when_discovered="spectrogram.divider",
    ),
    Hint(
        id="order.rpm_factor",
        text="转速通道值 × RPM系数 = 电机 rpm",
        surface="context",
        modes=frozenset({"order"}),
        priority=55,
    ),
    Hint(
        id="order.slice",
        text="点击谱图某一时刻 → 查看该阶次切片",
        surface="context",
        modes=frozenset({"order"}),
        chart_kinds=frozenset({"order"}),
        priority=100,
        retire_when_discovered="spectrogram.slice_pick",
    ),
    # FFT time-domain preview (lives on the FFT spectrum line card, below the
    # spectrum): click a curve to choose the source; preview Y follows the
    # TimeDomain overlay wheel contract (plain=pan, Shift=zoom, gutter=one axis).
    Hint(
        id="fft.preview_pick_source",
        text="单击频谱曲线，高亮下方信号并保留缩放",
        surface="context",
        tier="A",
        modes=frozenset({"fft"}),
        chart_kinds=frozenset({"fft"}),
        priority=75,
        retire_when_discovered="fft.preview_source",
    ),
    Hint(
        id="fft.preview_wheel",
        text="预览：轴旁滚轮平移 Y · Shift 缩放 Y · Ctrl 缩放 X",
        surface="context",
        tier="A",
        modes=frozenset({"fft"}),
        chart_kinds=frozenset({"fft"}),
        priority=55,
    ),
    Hint(
        id="fft.time_range_manual",
        text="指定范围下，缩放预览 X 轴同步起止时间",
        surface="context",
        tier="A",
        modes=frozenset({"fft"}),
        priority=70,
    ),
    Hint(
        id="analysis.zoom_view_only",
        text="分析缩放只查看，不改计算范围",
        surface="context",
        tier="A",
        modes=frozenset({"fft_time", "order", "frf"}),
        priority=69,
    ),
    Hint(
        id="analysis.time_range_confirm",
        text="指定范围后点计算才执行",
        surface="context",
        tier="A",
        modes=frozenset({"fft", "fft_time", "order", "frf"}),
        priority=68,
    ),
    Hint(
        id="analysis.time_range_all",
        text="全时段或指定范围，点计算才用",
        surface="context",
        tier="A",
        modes=frozenset({"fft", "fft_time", "order", "frf"}),
        priority=66,
    ),
    Hint(
        id="fft.preview_axis_gutter",
        text="滚轮停在预览左/右 Y 轴上 → 只调该通道",
        surface="context",
        tier="B",
        modes=frozenset({"fft"}),
        chart_kinds=frozenset({"fft"}),
        priority=50,
    ),
    Hint(
        id="fft.preview_left_axis",
        text="预览右键曲线/右轴 → 设为左轴",
        surface="context",
        tier="B",
        modes=frozenset({"fft"}),
        chart_kinds=frozenset({"fft"}),
        priority=48,
    ),
    Hint(
        id="fft.preview_dblclick",
        text="双击预览曲线或 Y 轴 → 编辑颜色/坐标",
        surface="context",
        tier="B",
        modes=frozenset({"fft"}),
        chart_kinds=frozenset({"fft"}),
        priority=46,
    ),
    # Annotation gesture, gated on annotation mode, for the FFT-vs-Time + Order
    # cards as well (the existing annotation.mode hint only covers fft + order).
    Hint(
        id="annotation.mode_fft_time",
        text="左键添加标注 · 右键删除最近一处 · 只改焦点",
        surface="context",
        modes=frozenset({"fft_time"}),
        requires=frozenset({"annotation_on"}),
        priority=100,
    ),
    # ---- 分析信号选择范围 (View-scoped pickers) ----
    # The 信号 pickers used to enumerate every loaded file; they now offer only
    # the active analysis section View's attached files (not the time View).
    # The failure this answers is silent: files open globally, one in the
    # analysis View, and the user searches for a channel that simply is not
    # listed. Nothing on screen explains the scope, and there is no gesture to
    # discover — so this is a context hint on the analysis sections rather than
    # a discovery entry that retires once exercised.
    # Deliberately NOT a nudge: nudge predicates read HintState signals fed by
    # _ChartCard._nudge_signals(), and View attachment is navigator state that
    # never reaches it (same reasoning as view.compact_tabs above).
    # Priority 75 seats it under the sections' headline gestures (slice at 100)
    # and level with fft.preview_pick_source.
    Hint(
        id="analysis.view_scope",
        text="分析按当前分析 View 列文件；× 从该 View 移除",
        surface="context",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=75,
    ),
    # ---- 共轴组 (shared-axis groups): shipped 2026-06-27. Designed in
    # 2026-06-24-overlay-shared-axis-and-channel-indent-design.md, landed and
    # user-verified on-device. coaxis.merge is a discovery hint retired by the
    # channel-tree axis-group menu opening (mark_discovered("coaxis.merge") in
    # MultiFileChannelWidget._on_context_menu); coaxis.gesture is a context tier-A
    # tip. Both apply to overlay AND subplot (shared Y = compare amplitude).
    Hint(
        id="coaxis.merge",
        text="共轴图例逐行显示，文字跟随曲线颜色",
        surface="discovery",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay", "subplot"}),
        retire_on="axis_group_menu",
        priority=70,
    ),
    Hint(
        id="coaxis.gesture",
        text="多选通道右键共轴；只作用于当前 View",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay", "subplot"}),
        priority=70,
    ),
    Hint(
        id="filter.view_scope",
        text="滤波开关和参数只作用于当前 View",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        priority=65,
    ),
    Hint(
        id="chart_options.view_scope",
        text="图表选项外观只作用于当前 View",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        priority=64,
    ),
    Hint(
        id="channel.export_native_table",
        text="原生可导长表或同轴分组",
        surface="context",
        tier="A",
        modes=frozenset({"time", "fft", "fft_time", "frf", "order"}),
        retire_on="export_native_table",
        priority=30,
    ),
    Hint(
        id="time.filter_quality",
        text="选有效段滤波，抖动时按平均采样率",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        priority=30,
    ),
    Hint(
        id="time.view_template",
        text="左下角点「N 处不同」对照两张图",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        priority=29,
    ),
    Hint(
        id="time.two_point_align",
        text="两点对齐时用 ← → 微调，按住 Shift 移十点",
        surface="context",
        tier="A",
        modes=frozenset({"time"}),
        priority=28,
    ),
    Hint(
        id="chart_options.empty_title",
        text="清空图表标题会收回占位行",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "order"}),
        priority=20,
    ),
    Hint(
        id="chart_options.reset_open",
        text="图表选项还原立即生效",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "order"}),
        priority=19,
    ),
    Hint(
        id="chart_options.shared_axis",
        text="共轴时标题和网格属于整图",
        surface="discovery",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay"}),
        priority=17,
    ),
    Hint(
        id="chart_options.heatmap_log",
        text="热图不能开对数轴",
        surface="context",
        tier="A",
        modes=frozenset({"fft_time", "order"}),
        priority=40,
    ),
    Hint(
        id="chart_options.frf_unavailable",
        text="频响暂不支持图表选项",
        surface="context",
        tier="A",
        modes=frozenset({"frf"}),
        priority=40,
    ),
    # ---- Situational nudges (surface="nudge"): condition-gated, shown in the
    # footer's discovery slot only while their data predicate (see
    # _NUDGE_PREDICATES) holds. They self-clear when the situation clears and
    # retire for good once the capability is discovered. ----
    Hint(
        id="nudge.coaxis",
        text="通道多？多选右键合并共轴比幅值",
        surface="nudge",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay", "subplot"}),
        priority=80,
        retire_when_discovered="coaxis.merge",
    ),
    Hint(
        id="nudge.colorbar_dead",
        text="画面发黑？双击 colorbar 重置色阶",
        surface="nudge",
        modes=frozenset({"fft_time", "order"}),
        chart_kinds=frozenset({"fft_time", "order"}),
        priority=75,
        retire_when_discovered="spectrogram.colorbar",
    ),
    Hint(
        id="nudge.amp_disparate",
        text="在该通道 Y 轴上按 Shift + 滚轮单独缩放",
        surface="nudge",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay"}),
        priority=70,
    ),
    Hint(
        id="nudge.too_many",
        text="通道太多？Ctrl+1 切分屏更清晰",
        surface="nudge",
        modes=frozenset({"time"}),
        plot_modes=frozenset({"overlay"}),
        priority=60,
    ),
    Hint(
        id="nudge.clipped",
        text="信号疑似裁剪，峰值可能失真",
        surface="nudge",
        modes=frozenset({"time"}),
        priority=40,
    ),
    # dB-reference-defaults Task 10A (spec S5): every pre-existing View/preset/
    # project migrates to a manual View pinned at the old 1.0 default (spec
    # §13 S5 -- intentional, not a bug). Without this nudge those users would
    # never discover the new Auto (随通道自动) mode. Self-clears the moment the
    # user switches to Auto or edits the manual value away from 1.0 (no
    # retire_when_discovered needed -- unlike coaxis/colorbar_dead, the
    # underlying config fact itself flips, same as amp_disparate/clipped).
    Hint(
        id="nudge.db_ref_manual_default",
        text="坐标轴设置里dB参考为手动1.0，可切自动",
        surface="nudge",
        modes=frozenset({"fft", "fft_time", "order"}),
        priority=50,
    ),
    Hint(
        id="ultraview.view_rail",
        text="View 栏右侧 UltraView 可打开只读总览",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "frf", "order"}),
        priority=58,
    ),
    Hint(
        id="ultraview.add_from_tab",
        text="View 标签右键可加入总览",
        surface="discovery",
        modes=frozenset({"time", "fft", "fft_time", "frf", "order"}),
        priority=55,
    ),
    Hint(
        id="analysis.cross_view_compare",
        text="半色表示并排，展开跟随焦点",
        surface="discovery",
        modes=frozenset({"fft", "fft_time", "frf", "order"}),
        priority=56,
    ),
    Hint(
        id="ultraview.empty_board",
        text="空板时左侧实心按钮打开 View 库添加对比",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=92,
    ),
    Hint(
        id="ultraview.card_action_visibility",
        text="右上显示可设卡片操作常驻或悬停",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=68,
    ),
    Hint(
        id="ultraview.direct_manip",
        text="直接拖卡片即可移动，不必再按 Option",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=91,
    ),
    Hint(
        id="ultraview.readonly",
        text="总览只读，添加时自动补图，不重新计算",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=90,
    ),
    Hint(
        id="ultraview.sticky",
        text="N 选便签，再点连续放置可关闭",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=87,
    ),
    Hint(
        id="ultraview.text",
        text="T 点画布加文字，整框改格式",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=86,
    ),
    Hint(
        id="ultraview.shapes",
        text="S 开形状与连接线，L 沿用上次连线",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=85,
    ),
    Hint(
        id="ultraview.existing_markup",
        text="P 开画笔，V/Esc 回选择",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=84,
    ),
    Hint(
        id="ultraview.oneshot",
        text="放置后回选择，双击固定或解除",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=82,
    ),
    Hint(
        id="ultraview.pointer",
        text="点指针右下角选鼠标或激光笔",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=84,
    ),
    Hint(
        id="ultraview.laser",
        text="激光笔仅换光标；选择、移动、缩放不变",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=83,
    ),
    Hint(
        id="ultraview.select_keys",
        text="V 保持光标样式进入选择，Esc 清选择",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=83,
    ),
    Hint(
        id="ultraview.multiselect",
        text="框选含自由对象，拖已选一起移动",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=81,
    ),
    Hint(
        id="ultraview.free_grid",
        text="布局面板可切换自由摆放和模板",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=88,
    ),
    Hint(
        id="ultraview.resize",
        text="拖边角改尺寸，卡片对齐线仅提示",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=87,
    ),
    Hint(
        id="ultraview.avoid",
        text="拖到边缘可扩展；硬拒绝会说明下一步",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=85,
    ),
    Hint(
        id="ultraview.replace_ring",
        text="拖入卡面出替换环，否则附近插入",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=84,
    ),
    Hint(
        id="ultraview.undo",
        text="Ctrl/Cmd+Z 只撤当前编辑，不退图表",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=86,
    ),
    Hint(
        id="ultraview.preset",
        text="选中卡片可改大小、按原图比例收紧",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=84,
    ),
    Hint(
        id="ultraview.autofit",
        text="按原图比例只收紧当前卡",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=83,
    ),
    Hint(
        id="ultraview.minimap",
        text="右下可开关小地图，拖动视口框定位",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=83,
    ),
    Hint(
        id="ultraview.zoom",
        text="切板适应内容≤300%，100%不挪中心",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=89,
    ),
    Hint(
        id="ultraview.inspect",
        text="双击临时聚焦≤300%，Esc返回",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=88,
    ),
    Hint(
        id="ultraview.pan",
        text="左键框选，右键拖，四向，Shift+滚轮横向",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=89,
    ),
    Hint(
        id="ultraview.remove",
        text="从 Board 移除不删源 View",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=85,
    ),
    Hint(
        id="ultraview.lod",
        text="六成完整四成紧凑，更低标题仍见类型",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=88,
    ),
    Hint(
        id="ultraview.boards",
        text="Board 弹层点行切换，拖拽复制或删除",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=82,
    ),
    Hint(
        id="ultraview.limits",
        text="已放24张、成员200；12列是标尺",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=81,
    ),
    Hint(
        id="ultraview.card_menu",
        text="卡片右上可打开或放大查看，更多可锁定",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=80,
    ),
    Hint(
        id="ultraview.board_menu",
        text="空白右击智能排版或紧凑排列",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=80,
    ),
    Hint(
        id="ultraview.sync",
        text="源已变化时，点「更新」刷新预览",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=79,
    ),
    Hint(
        id="ultraview.resolution",
        text="预览偏低时打开源 View 更新",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=77,
    ),
    Hint(
        id="ultraview.sync_all",
        text="左栏可一键更新已变化源",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=78,
    ),
    Hint(
        id="ultraview.escape",
        text="Esc 取消拖动、清选、退出聚焦",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=70,
    ),
    Hint(
        id="ultraview.export",
        text="复制和导出可选原始清晰度、1×、2×、4×",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=60,
    ),
    Hint(
        id="ultraview.tray",
        text="未放置可放回、移除、定位或重新绑定",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=50,
    ),
    Hint(
        id="ultraview.statuses",
        text="更新时保留旧图，暂无结果可打开源 View",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=45,
    ),
    Hint(
        id="ultraview.copy",
        text="复制高清图默认保留原始清晰度",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=40,
    ),
    Hint(
        id="ultraview.display",
        text="标题行可显示来源，常驻操作随工程保存",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=35,
    ),
    Hint(
        id="ultraview.library_fold",
        text="View 库按类型分组，标题可折叠",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=33,
    ),
    Hint(
        id="ultraview.library_pin",
        text="View 库钉住后点画布不收起，Esc 仍关闭",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=33,
    ),
    Hint(
        id="ultraview.library_toggle",
        text="View 库浮层中可将 View 加入或移出 Board",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=32,
    ),
    Hint(
        id="ultraview.idle",
        text="停手后跟上图面，含游标标注",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=32,
    ),
    Hint(
        id="ultraview.filter",
        text="点击左下横轴警告可打开筛选",
        surface="context",
        modes=frozenset({"ultraview"}),
        priority=82,
    ),
)


# Situational-nudge predicates over HintState data signals, keyed by hint id.
# Kept beside the registry so the trigger condition lives next to the text.
_NUDGE_PREDICATES = {
    "nudge.coaxis": lambda s: (
        s.channel_count >= 4 and s.same_unit and not s.has_axis_group
    ),
    "nudge.colorbar_dead": lambda s: s.colorbar_dead,
    "nudge.amp_disparate": lambda s: s.amp_disparate and not s.has_axis_group,
    "nudge.too_many": lambda s: s.channel_count >= 8,
    "nudge.clipped": lambda s: s.clipped,
    "nudge.db_ref_manual_default": lambda s: (
        s.db_reference_mode == "manual"
        and math.isclose(s.db_reference_value, 1.0, rel_tol=1e-9, abs_tol=1e-9)
        and s.db_reference_source_resolvable
    ),
}


# Discovery-style tips that are surfaced by an in-app gesture (mark_discovered /
# flash) rather than the rotating pool. They live in the registry so the wiring
# in chart_stack / inspector points at a single source of truth for the text.
_FLASH_TIPS = {
    "spectrogram.slice_pick": "可拖动切片标记线换位置，保留下图横轴范围",
    "spectrogram.colorbar": "拖 colorbar 调色阶 · 双击重置 · 图表选项可换色图，默认 HEAD 风格 · 锁定时同步编辑，解除锁定恢复各窗格范围",
    "spectrogram.divider": "拖上下分隔条调高度 · 双击重置 · 底部可折叠/展开",
    "fft.preview_source": "已高亮对应信号 · 轴旁滚轮平移 Y · Shift/Ctrl 缩放 · 右键可设左轴",
    "preset.right_click": "预设槽右键可保存 / 重命名 / 重置槽位 / 恢复面板默认",
}


def flash_tip(tip_id):
    """Return the curated flash-tip text for ``tip_id`` (or None)."""
    return _FLASH_TIPS.get(tip_id)


def hint_text(hint_id):
    """Return the registry text for ``hint_id``, or ``None`` if unknown."""
    for hint in _HINTS:
        if hint.id == hint_id:
            return hint.text
    return None


def all_hints():
    return _HINTS


def persistent_hints():
    return tuple(hint.text for hint in _HINTS if hint.surface == "persistent")


def shortcut_tooltip(action_key):
    return _SHORTCUTS.get(action_key)


def context_hints(state, scope="chart"):
    matches = [
        hint for hint in _HINTS
        if hint.surface == "context"
        and hint.scope == scope
        and _is_shipped(hint)
        and hint.id not in state.recently_used
        and not _retired_by_discovery(hint, state)
        and _matches_state(hint, state)
    ]
    return tuple(sorted(matches, key=_context_sort_key))


def rotation_hints(state, scope="chart"):
    """The full footer rotation pool for one lap.

    Merges the per-section ``anchor`` base-gesture hints with the ``context``
    tips and orders them by effective weight (descending), so the important
    base gesture leads and lingers while low-frequency tips still get a short
    turn each lap. The result is single-lap, mode-gated, and decays with use:

    * a context tip whose gesture the user just performed (id in
      ``recently_used``) drops out for the session;
    * a context tip whose capability has been discovered across sessions
      (``retire_when_discovered`` id in ``discovered``) drops out for good;
    * an ``anchor`` never disappears (the base gesture must stay reachable) but
      loses weight once used so it rotates to the back of the lap.
    """
    pool = []
    for hint in _HINTS:
        if hint.scope != scope:
            continue
        if hint.surface not in ("anchor", "context"):
            continue
        if not _is_shipped(hint):
            continue
        if not _matches_state(hint, state):
            continue
        if _retired_by_discovery(hint, state):
            continue
        used = hint.id in state.recently_used
        if used and hint.surface != "anchor":
            # Used-enough tips drop out of the lap (the system gets quieter as
            # the user demonstrates the gesture).
            if _RETIRE_AFTER_USES <= 1:
                continue
        pool.append((hint, used))
    return tuple(
        hint for hint, _used in sorted(pool, key=_rotation_sort_key)
    )


def rotation_dwell_ms(hint):
    """Variable dwell for the rotating footer hint (priority-derived default)."""
    if hint is None:
        return _DWELL_BASE_MS
    return hint.effective_dwell_ms()


def _effective_rotation_weight(hint, used):
    weight = hint.base_weight()
    if used:
        # Anchors stay in the lap (they reach here only when surface == anchor)
        # but sink toward the back once their gesture has been performed.
        weight -= _USED_WEIGHT_PENALTY
    return weight


def _rotation_sort_key(entry):
    hint, used = entry
    # Higher weight first; anchors before equal-weight context; stable by id.
    surface_rank = 0 if hint.surface == "anchor" else 1
    return (-_effective_rotation_weight(hint, used), surface_rank, hint.id)


def _retired_by_discovery(hint, state):
    echo = getattr(hint, "retire_when_discovered", None)
    return bool(echo) and echo in state.discovered


def _is_shipped(hint):
    """A hint with ``ship != "now"`` is registered but surfaced nowhere yet.

    Used to pre-stage hints for in-flight features: the entry lives in the
    registry (tracked, width-checked) but is filtered out of every surface
    (discovery, context, rotation) until its ``ship`` flips to ``"now"``.
    """
    return hint.ship == "now"


def discovery_hint(state, scope="chart"):
    candidates = [
        hint for hint in _HINTS
        if hint.surface == "discovery"
        and hint.scope == scope
        and _is_shipped(hint)
        and hint.id not in state.discovered
        and _matches_state(hint, state)
    ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda hint: -hint.priority)[0]


def nudge_hint(state, scope="chart"):
    """The single highest-priority situational nudge for ``state`` (or None).

    A nudge surfaces only while its data predicate holds (so it self-clears when
    the situation clears) and it has not been retired by discovery. It is a
    separate surface from discovery/context/rotation — see ``_NUDGE_PREDICATES``
    for the trigger conditions.
    """
    candidates = [
        hint for hint in _HINTS
        if hint.surface == "nudge"
        and hint.scope == scope
        and _is_shipped(hint)
        and hint.id not in state.discovered
        and not _retired_by_discovery(hint, state)
        and _matches_state(hint, state)
        and _nudge_predicate_ok(hint, state)
    ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda hint: -hint.priority)[0]


def _nudge_predicate_ok(hint, state):
    pred = _NUDGE_PREDICATES.get(hint.id)
    return bool(pred(state)) if pred is not None else False


def load_discovered(settings=None):
    settings = settings or QSettings()
    value = settings.value(DISCOVERED_SETTINGS_KEY, "")
    if isinstance(value, (list, tuple)):
        parts = value
    else:
        parts = str(value).replace(",", "\n").splitlines()
    return frozenset(part.strip() for part in parts if part and part.strip())


def mark_discovered(settings, hint_id):
    discovered = set(load_discovered(settings))
    discovered.add(hint_id)
    settings.setValue(DISCOVERED_SETTINGS_KEY, "\n".join(sorted(discovered)))
    settings.sync()
    return frozenset(discovered)


def _matches_state(hint, state):
    if hint.modes and state.mode not in hint.modes:
        return False
    if hint.plot_modes and state.plot_mode not in hint.plot_modes:
        return False
    if hint.cursor_modes and state.cursor_mode not in hint.cursor_modes:
        return False
    if hint.mouse_modes and state.mouse_mode not in hint.mouse_modes:
        return False
    if hint.chart_kinds and state.chart_kind not in hint.chart_kinds:
        return False
    if "annotation_on" in hint.requires and not state.annotation_on:
        return False
    if "subplot_scrollable" in hint.requires and not state.subplot_scrollable:
        return False
    return True


def _context_sort_key(hint):
    tier_rank = 0 if hint.tier == "S" else 1
    return (tier_rank, -hint.priority, hint.id)
