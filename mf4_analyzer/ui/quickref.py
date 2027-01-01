"""操作速查 (Quick-Reference) catalog — pure data the panel renders.

This is the single structured source for the in-app "一屏看全所有操作" panel
(see ``docs/superpowers/specs/2026-06-25-operations-quickref-panel-design.md``).
It is intentionally free of any Qt import so the catalog can be imported and
asserted on without a QApplication.

Keyboard chips are NOT hardcoded: every shortcut string is pulled from the
shortcut registry in :mod:`mf4_analyzer.ui.hints` via the :func:`_sc` helper, so
a rebind in the registry flows here automatically and a missing key surfaces as
a ``KeyError`` instead of a silently blank chip.

Distinct chip kinds (the panel styles them differently, per the design):

* ``keys`` — a tuple of keyboard chips (gray kbd style), joined with ``+`` / ``/``
  exactly as written (each element is one chip).
* ``gesture`` — a single mouse-gesture chip (blue pill).

A row may carry both (e.g. 复位视图 = ``Ctrl+R`` keyboard chip OR a 双击 gesture).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple

from ..theme_choice import THEME_LABELS
from . import hints
from .command_registry import CommandId


def command_shortcut_text(command_id: CommandId) -> str:
    """Project command shortcut copy through the shared hints adapter."""
    return hints.command_shortcut_text(command_id)


def _sc(action_key: str) -> str:
    """Resolve a shortcut string from the hints registry — the single source.

    Raises ``KeyError`` if the key is unknown, so a renamed/removed registry
    entry surfaces loudly at import time instead of rendering a blank chip.
    """
    value = hints.shortcut_tooltip(action_key)
    if not value:
        raise KeyError(
            f"quickref: shortcut key {action_key!r} is not in hints registry"
        )
    return value


@dataclass(frozen=True)
class QuickRow:
    """One operation row in a group.

    desc    — primary action description (always present).
    sub     — optional one-line secondary detail (rendered smaller/dimmer).
    keys    — tuple of keyboard chips (gray kbd style); each element is one chip.
    gesture — optional single mouse-gesture chip (blue pill).
    soon    — True attaches an "即将" badge (staged-but-unshipped capability).
    accent  — optional per-row left-bar color hex (used by the modes group).
    """

    desc: str
    sub: str = ""
    keys: Tuple[str, ...] = ()
    gesture: str = ""
    soon: bool = False
    accent: str = ""


@dataclass(frozen=True)
class QuickGroup:
    """A titled group of rows.

    title — section heading.
    rows  — ordered rows.
    note  — optional right-aligned header note (e.g. "不知道用哪个？先看这里").
    wide  — True spans two grid columns (the 五个分析工作区 + 总览 group).
    """

    title: str
    rows: Tuple[QuickRow, ...]
    note: str = ""
    wide: bool = False


# Per-mode accent colors (blue/orange/green/teal/violet). These are CHART/data
# accents, intentionally distinct from the
# UI chrome accent (#1769e0) so they read as mode tags, not selection chrome.
_MODE_TIME = "#3f7fc4"
_MODE_FFT = "#e0883c"
_MODE_FFT_TIME = "#6a8f4f"
_MODE_FRF = "#168f91"
_MODE_ORDER = "#9b6bd0"
_MODE_ULTRAVIEW = "#5b6775"


QUICKREF: Tuple[QuickGroup, ...] = (
    # 1 — 开始 · 文件
    QuickGroup(
        title="开始 · 文件",
        rows=(
            QuickRow(
                "打开数据 / 项目",
                sub="箭头可搜索最近 10 个项目与 40 个文件；按文件名或路径筛选；缺失项灰显不可打开；可清除记录。",
                keys=(command_shortcut_text(CommandId.OPEN_RECENT),),
                gesture="工具栏「打开」",
            ),
            QuickRow(
                "启动面板",
                sub="启动时可能出现 TraceLab 启动面板，表示程序正在启动；等待时随机显示一条操作提示，提示每周一换一批。启动面板先关闭，再显示主窗口。它不是项目加载进度，也不是分析百分比。",
            ),
            QuickRow(
                "支持格式",
                sub="MF4 · MDF · BLF · ASCII · TDMS · WWT · ZFD · MAT · 表格 · HDF · 音视频",
            ),
            QuickRow(
                "MF4 共享时间轴",
                sub="多采样率合成一条时间轴。原始值优先落到容差内最近的时间点，参考断档只补其他通道的实际时刻。时间回退的通道会跳过。冲突合并时提示极值保留情况，无法对齐或使用端点填充也会提示。统计和双游标区间只用测量点。要全部原始点和精确时间请开「多采样率（仅 MF4）」。",
            ),
            QuickRow(
                "回放对齐提示",
                sub="回放页按各通道自己的时间打开。时间回退须先选段，未选不能播放；同一物理时钟的通道共享选择。不同时钟的局部段号当前不能合并回放。直接按文件取回放源和路径批处理仍走公共轴。重复时间、单点和失效段单独保留。",
            ),
            QuickRow(
                "WWT WinWert 视图",
                sub="按 WinWert 窗口创建时域 View 并绘图，不会自动加入 UltraView 或改变 Board；之后可正常使用 TraceLab Canvas。需要总览时手动把 View 加入 UltraView，再用智能排版；选择「仅加载数据」则不创建 View。",
            ),
            QuickRow(
                "导入详情与部分导入",
                sub="单个文件有遗漏时，文件栏旁的提示卡按类别汇总，1.5 秒后自动收回到文件卡片图标。悬停或键盘焦点在卡片内时暂停计时，也可点「收起」或在卡片内按 Esc。琥珀色有提示，蓝色仅换算说明。多文件只汇总并闪烁图标。点图标看分类详情与示例，可「复制全部」。空 WWT 时间记录或异常通道不阻止其他数据；表格缺口保留，时间轴不补值",
                gesture="点击文件卡片图标 / 提示卡「查看详情」",
            ),
            QuickRow(
                "指定表格读取方式",
                sub="Excel / CSV / ASCII 认不出表头或时间列时会弹出预览，核对通道名、单位、数据起始行和时间列后读取；没有时间列须填采样率。已打开的表格读错了，也可从文件卡片重新指定，新结果替换原文件。设置随工程保存。",
                gesture="右键表格文件卡片「重新指定读取方式…」",
            ),
            QuickRow(
                "查看当前文件",
                sub="百分比表示当前阶段进度。悬停看路径，点文字或进度条查看完整文件名、复制路径。再点一次、点外部或按 Esc 收起预览。",
                gesture="单击状态栏进度",
            ),
            QuickRow(
                "导入进度与取消",
                sub="进度在状态栏，不弹进度窗。可取消当前导入和队列。超时选「延长并重试」只加倍时限。内存超预算时，若出现「仅本次尝试打开」，可为当前文件临时提高额度。点「查看详情」可复制诊断。内存不足或监测中断时自动停止。失败文件不会加入工作区或最近文件。切换 View 不改变导入目标。",
                gesture="状态栏「取消导入」",
            ),
            QuickRow(
                "ZFD ZFGE2 导入",
                sub="支持单一等间隔时间轴与 float32 测量。结构完整时可跳过空或不兼容测量通道并提示；真实截断、未知结构或无效时基仍失败，请在源软件核对后重新导出。",
            ),
            QuickRow(
                "WinWert 曲线自带横坐标",
                sub="record-only 或独立 XY 曲线在右侧显示「曲线自带」，使用文件内各自绑定的 X；原始首帧可以裁剪完整数据，点 Home 仍可查看全部。",
            ),
            QuickRow(
                "BLF / CANoe ASC 报文解码",
                sub="候选卡分别显示帧键覆盖、帧覆盖和抽样结果。部分覆盖可手动确认打开。"
                    "当前文件夹的规则仅在 DBC 内容一致、完整覆盖且抽样通过时自动使用。"
                    "文件卡片的 DBC 菜单可更换组合或取消自动使用。"
                    "支持分阶段检查的 BLF 导入在达到启动要求后，即使可用内存低于完整估算，也可选「仅本次尝试打开」。",
            ),
            QuickRow(
                "ASC 读帧与总线提示",
                sub="文件卡片的「导入详情」列出各布局帧数和跳过的记录。LIN 不解码。"
                    "跨总线同 ID 仍合并解码。相对时间沿用行内数值，请先核对时间轴。"
                    "未写完的末行可能被忽略并提示。批处理可悬停文件行查看提示。",
            ),
            QuickRow(
                "工程与批处理的 DBC",
                sub="项目恢复时，DBC 缺失或内容变化会提示重新定位、明确改选或跳过。旧工程可能没有内容摘要，主动保存后补齐。"
                    "批处理按来源保留 DBC 和已确认跳过的报文，续跑会核对相关来源配置。",
            ),
            QuickRow(
                "把文件加入当前 View",
                sub="上方是全局已打开，下方是当前 View；点文件卡片右下的 ＋ 或拖入即可加入，不会自动勾选通道。Enter/Space 激活当前行，F2 重命名。",
                gesture="点击文件卡片 ＋ 或拖到通道树",
            ),
            QuickRow(
                "文件范围跟随",
                sub="链接菜单：新文件加入当前 View、建 View 继承、切换分析填充空 View；全关即不跟随。",
                gesture="文件区链接图标",
            ),
            QuickRow(
                "MF4 多采样率",
                sub="默认关闭。开启后，新开的 .mf4 保留各通道的原始时间。公共时间轴内存超限时，点「开启多采样率并重试」可重载当前文件并记住设置。时间戳抖动时，频谱、时频和阶次按选区平均采样率计算，保留原值。Fs 前的「约」表示估算值。旧项目和已保存的采样方式按原样恢复。其他格式、直接按文件取回放源和路径批处理仍走公共轴。",
                gesture="文件区链接图标 → 多采样率（仅 MF4）",
            ),
            QuickRow(
                "保存会话",
                sub="主按钮保存当前工程；箭头展开另存为与关闭项目。关闭会先保护未保存内容并解除旧保存路径，之后保存需另存为。有未保存更改时可保存、不保存或取消。工程只记文件引用和通道意图，不记样本。旧工程按公共轴恢复；升到原生采样会先预览影响，可以取消，也不会覆盖原工程或源文件。",
                gesture="工具栏「保存」",
            ),
            QuickRow(
                "关闭项目",
                sub="结束当前工程并保持窗口打开。移除最后一个文件可选择保留空项目，后续保存仍写原路径；关闭项目才会解绑。",
                gesture="工具栏「项目操作」或文件区「关闭项目…」",
            ),
            QuickRow(
                "操作速查",
                sub="底栏默认只留问号；滚动文字提示可在本面板打开「底部提示」。Esc 先清空搜索，再按一次关闭。",
                gesture="底栏「?」或键盘 ?",
            ),
            QuickRow("软件说明书", gesture="状态栏右侧书本图标"),
            QuickRow(
                "切换外观",
                sub=(
                    f"即时切换「{THEME_LABELS['precision_light']}」（浅色）或「{THEME_LABELS['graphite']}」（深色），并记住选择。"
                    "本面板跟随所选外观，启动画面和软件说明保持浅色。复制或保存当前图表跟随界面外观，批处理图片使用独立的输出设置。"
                ),
                gesture="顶部工具栏 Logo 左侧的太阳／月亮",
            ),
        ),
    ),
    # 2 — 五个分析工作区 + 只读总览 (wide, spans two columns)
    QuickGroup(
        title="五个分析工作区 + 总览",
        note="总览是独立面板，只读，不是第六种算法",
        wide=True,
        rows=(
            QuickRow(
                "时域",
                sub="看信号随时间变化（波形、对比、统计）。原生采样按各通道自己的时间显示，游标读原始采样点而不读屏幕包络；等距取较早的点，缺口处无数据。单点不自动勾选，收在默认折叠的「单点通道」分组，可展开或搜索。多采样率（仅 MF4）放大到相邻记录可分辨时，各通道单独改画采样点 + 细虚线，只标真实记录。",
                accent=_MODE_TIME,
            ),
            QuickRow(
                "频谱",
                sub="看信号的频率成分。平均模式选线性平均或峰值保持时显示重叠率，填 0 到 95 的整数百分比。输入无效时保留原文，按 Esc 恢复上次有效值，修正后可计算。",
                accent=_MODE_FFT,
            ),
            QuickRow(
                "时频",
                sub="看频率随时间怎么变（谱图 / 热力图）",
                accent=_MODE_FFT_TIME,
            ),
            QuickRow(
                "阶次",
                sub="按电机转速跟踪频率（EPS 电机转速为 base）",
                accent=_MODE_ORDER,
            ),
            QuickRow(
                "频响",
                sub="频响（FRF / 系统辨识）：看输出相对输入。可选多个输出，逐对 SISO 叠加在一个窗格。同轴直接计算；同原点整数比须勾选「对齐后计算」；其他关系拒绝，不插值。",
                accent=_MODE_FRF,
            ),
            QuickRow(
                "计算与显示",
                sub="FFT、时频、阶次与频响：编辑参数、来源或应用预设只保存草稿，保留上次结果并提示待计算。点击计算才应用新请求，已有缓存可直接复用。切换 View 或对比焦点不自动计算；Linear/dB、参考值、色图和坐标仅调整上次结果的显示。",
            ),
            QuickRow(
                "重开项目后计算",
                sub="项目保存来源、参数、预设、布局和显示意图，不保存分析结果。无论之前是否计算过，打开项目后都请点击计算；旧项目同样适用。FFT 源信号时域预览可以先显示。",
            ),
            QuickRow(
                "有效事实",
                gesture="点计算按钮右边的 ⓘ",
                sub="默认收起，数据问题和警告会直接显示，滚出画面时按钮上方标出「有 N 条提醒」，点「查看」滚回去。内容为实际 Fs / NFFT / Δf / 窗长 / 帧数；时间轴重建仅用于分析，时域保留原始时间。自动优先 4096 点；低 Fs 按窗长适配。点数缩短与统计不足分开提示，零填充不会提高物理分辨率。",
            ),
            QuickRow(
                "自动 NFFT",
                sub="分段频谱与时频在普通采样率下优先 4096；时频至少 4 个真实时间帧。多来源按每源解析，摘要显示范围。频谱中信号采样率不同时，Fs 显示「多采样率」，悬停查看各信号的采样率。",
            ),
            QuickRow(
                "总览",
                sub="独立只读面板，对照已有预览、不计算；右上可让当前工程所有 Board 的卡片操作常驻（保存项目后保留）。停手后更新图面，保留游标与标注。",
                gesture="各工作区 View 栏最右侧 UltraView",
                accent=_MODE_ULTRAVIEW,
            ),
        ),
    ),
    # 3 — 图表手势
    QuickGroup(
        title="图表手势",
        rows=(
            QuickRow("缩放 X", keys=("Ctrl", "滚轮")),
            QuickRow("缩放 Y", keys=("Shift", "滚轮")),
            QuickRow(
                "框选缩放",
                sub="X/Y 同缩，所有通道各自按比例",
                gesture="拖框",
            ),
            QuickRow("平移", gesture="直接拖动"),
            QuickRow(
                "上下浏览时域分屏",
                gesture="图内滚轮 / 右侧滚动条",
                sub="分屏放不下时，在图内滚动滚轮或双指上下滑动，也可拖动右侧滚动条。左右窗格独立滚动，坐标范围不变。聚焦画布后可按 Page Up / Page Down 翻页。实时游标显示本屏读数，按 P 固定当前 View 的完整测量。",
            ),
            QuickRow(
                "分屏平移 / 框选",
                sub="同一分区两个可见窗格同步鼠标模式；是否连动坐标范围仍由联动开关决定。隐藏分区不受影响。",
                gesture="工具栏、右键或快捷键",
            ),
            QuickRow(
                "图表视图后退 / 前进",
                sub="各可见窗格使用自己的进程内历史，刚完成的缩放可立即后退。时频与阶次回退主图范围并带动切片。不写入项目。",
                gesture="工具栏后退 / 前进",
            ),
            QuickRow(
                "拖通道加入当前 View",
                sub="松手在绘图区即勾选并绘图；已在 View 中则只聚焦，不重复",
                gesture="拖到绘图区",
            ),
            QuickRow(
                "拖通道设为横坐标",
                sub="拖到底部 X 带替换横轴。按来源匹配同名通道，失败仅占位或跳过该来源。也可在右侧「横坐标」卡片选通道。已关闭的拖放说明，点该卡片右下角的「拖放提示」恢复。",
                gesture="拖到最底部 X 带",
            ),
            QuickRow(
                "单独调 Y 轴（分屏 / 叠加）",
                gesture="在 Y 轴刻度区或轴线旁滚动",
                sub="滚轮上下平移该轴，Shift+滚轮缩放该轴。在叠加图内按 Shift+滚轮可一起缩放所有 Y 轴。",
            ),
            QuickRow(
                "设定 Y 范围（时域叠加）",
                gesture="右键目标 Y 轴，输入上下限",
                sub="只有一根 Y 轴时也可右键图内。调整刻度密度保留量程。点击「Y适应」可按当前 X 范围内的数据重新拟合。",
            ),
            QuickRow(
                "时域每屏张数",
                gesture="分屏时点叠加右侧的双图图标",
                sub="默认自动。移入预览，标注达 96 个时仅高亮。点击或回车记住，Esc 还原。窗口变矮临时减少张数。点滚动条左侧色点定位标注。",
            ),
            QuickRow(
                "曲线读数与标注",
                gesture="游标关时停在曲线旁，读数亮起后原地单击",
                sub="时域和频谱共用「靠近曲线显示读数」。也可点空心点或读数框固定当前样本，松开即显示实心点。读数出现前，单击频谱曲线只高亮下方对应信号，点空白处不切换。双击曲线打开设置。开启游标后停用。拖动标注固定位置，点 × 删除。",
            ),
            QuickRow(
                "FFT 频谱图例",
                gesture="点图钉，拖动图例，再点固定",
                sub="移入显示图钉，移出隐藏图钉和虚线。图例默认固定在右上角。固定时可透过图例操作频谱，悬停通道名可查看完整名称。",
            ),
            QuickRow(
                "FFT 时域预览",
                gesture="Y 轴旁滚轮 / 右键 / 双击",
                sub="轴旁滚轮平移单通道，Shift 缩 Y，Ctrl 缩 X。全时段下只查看，计算仍用各信号全段。选「指定范围」后，横向平移、缩放或框选会同步起止时间，点计算才重算。右键可设左轴。",
            ),
            QuickRow(
                "编辑某曲线颜色/坐标（叠加）",
                gesture="双击曲线或其 Y 轴",
            ),
            QuickRow(
                "复位视图",
                keys=(_sc("home"),),
                gesture="双击",
                sub="回到图面已绘通道范围，不是已加载文件里最长的那条",
            ),
            QuickRow(
                "分析图缩放保持",
                sub="频谱 / 时频 / 阶次按轴保存缩放；Home 查看全部，不修改参数面板的范围设置。再次点击计算后按当前参数范围显示。",
            ),
            QuickRow(
                "时域时间范围",
                sub="全时段用完整数据，起止时间只显示当前视窗，不能修改。选「指定范围」后可修改，点绘图才应用。切换不绘图、不 Home。图表 Home / 查看全部仍是图形入口。",
                gesture="全时段 | 指定范围",
            ),
            QuickRow(
                "时域两点对齐",
                gesture="在两份录制中各点一次",
                sub="在同一 View 画出两份文件的时间曲线，点右侧「两点对齐」，在两条曲线上各点同一特征。基准不动，另一份文件整体平移。←/→ 微调一个采样点，按住 Shift 移十点，也可直接填秒数。Esc 重选第一点或取消。点「完成」后可撤销，点 × 只恢复这一份。",
            ),
            QuickRow(
                "全程缩略条",
                sub="时间范围下方显示整段录制，框就是当前起止时间。拖框平移，拖两边改长短，点框外跳过去，框住全部时直接拖出一段，按 Esc 撤销。Ctrl+滚轮缩放，←/→ 移动，PgUp/PgDn 翻屏，双击看全部。点曲线名换一条显示，不改勾选。灰色部分未绘图或未计算。",
                gesture="拖动 | 双击",
            ),
            QuickRow(
                "缩略条：看图与选数据",
                sub="时域拖动时图面跟着走。频谱、时频和阶次在全时段下只移动图面，频谱移动的是下方预览。选「指定范围」后才选定数据，点计算才重算，双击回全时段。频响没有时间轴，还没有图时也一样：拖动即选定数据。",
                gesture="全时段 | 指定范围",
            ),
            QuickRow(
                "时域滤波质量",
                sub="选区内的失效、非有限、时间复位或记录断档会拒绝滤波曲线并写明原因，可缩小到有效段再试。时间戳抖动按记录误差处理，按平均采样率逐样本滤波，绘图后提示所用 Fs。开启多采样率（仅 MF4）时逐通道估算。不改零、不插值、不删点拼接。关闭滤波、失败后重绘或换 View 清掉旧曲线。",
            ),
            QuickRow(
                "分析时间范围",
                sub="全时段用完整数据；选「指定范围」后填写起止时间，点计算才执行。只改一端时，另一端保留原始精度。越界提示显示具体端点和差值；有共同可用区间时，可确认「对齐到可用范围」，保留已在区间内的端点。切换不重算、不 Home，不静默退回全时段。频谱下方预览可在「指定范围」下选时，其他分析图缩放只查看。未写完或倒序起止保留原文。",
                gesture="全时段 | 指定范围",
            ),
            QuickRow(
                "视角后退 / 前进",
                keys=(_sc("back"), _sc("forward")),
                sub=(
                    f"{_sc('back')} / {_sc('forward')}：视角后退 / 前进；"
                    "Ctrl/Cmd+Z 保留给编辑撤销。"
                ),
            ),
            QuickRow(
                "时域 View",
                sub="最多 24 个；单图切换时新图自然绘制就绪后会短暂淡入，不改变数据、坐标或游标取值；分屏与项目恢复仍直接到达终态；窄窗口先显示编号，悬停看全名；「⋯」始终可管理全部 View，变为「»N」时 N 是未显示的 View 数；面板可逐项关闭、关闭其他或关闭全部",
            ),
            QuickRow(
                "时域 View 模板",
                gesture="勾选通道后点左下角「存为模板」，点菜单中的小图套用",
                sub="可记横坐标、滤波、排布和纵轴范围。点「N 处不同」对照模板和当前图，可另存、更新或恢复。"
                    "点「缺 N 个」在缺项旁选替代通道，自动补入对应共轴组。菜单可按文件建图或叠加。"
                    "勾选模板名旁的「自动」，打开新文件时按此模板建图。改选或取消勾选立即生效。",
            ),
            QuickRow(
                "管理模板",
                gesture="左下角模板菜单 → 管理模板…",
                sub="点横坐标、滤波、排布或纵轴范围的值直接修改，通道表里可改共轴组和单根纵轴。"
                    "纵轴选「自动」时，每次套用按新数据缩放。点「⋯」复制、导出或删除。"
                    "点「保存」才写入。小图只存在本机，导出不带小图。",
            ),
            QuickRow(
                "当前 View 的绘图意图",
                sub="共轴、滤波、显式颜色和图表选项外观（标题、轴标签、对数、网格）跟当前时域 View：切换、复制、分屏和重开后互不影响。横坐标标签仍走自定义 X。",
            ),
            QuickRow(
                "图表选项",
                sub="显示当前目标。共享 X 时标题与网格属于整张图，X 为共享轴，Y 与曲线属于当前轴。空标题收回占位。还原立即恢复本次打开时的图表。热图不能开对数。频响暂不支持图表选项。",
            ),
            QuickRow(
                "分析页 View",
                sub="频谱 / 时频 / 阶次 / 频响各最多 24 个 View。单图切换与跨区导航，目标就绪后同样淡入；未访问过的分析页会在空闲时自动准备，点未就绪页时优先准备并可切走；分屏、未计算页和项目恢复仍直接到达终态。与其他 View 并排不重新计算，轴联动默认关。",
            ),
            QuickRow(
                "View 标签关闭",
                sub="当前 View 悬停色标出现 ×；其他 View 的色标首次点击只切换，移出再进入后才可关闭。名称区仍用于切换和双击重命名，F2 也可重命名。面板内 × 直接关闭。至少保留一个 View；关闭其他保留当前，关闭全部后留下一个空白 View。",
            ),
            QuickRow(
                "图表角落的质量小圆点",
                sub="绿=精细显示，黄=正在细化，蓝=流畅预览（按墨迹预算关闭抗锯齿），"
                    "灰=无曲线，红=绘制异常（密度不可读取 / 实测帧超时）；悬停看原因。"
                    "切 View 或算完先出图再平滑，属正常",
            ),
        ),
    ),
    # 4 — 快捷键
    QuickGroup(
        title="快捷键",
        rows=(
            QuickRow(
                "分屏 / 叠加",
                keys=(_sc("btn_subplot"), _sc("btn_overlay")),
            ),
            QuickRow(
                "游标 关 / 单 / 双",
                keys=(_sc("cursor_off"), _sc("cursor_single"), _sc("cursor_dual")),
            ),
            QuickRow(
                "固定当前读数",
                keys=(_sc("pin_cursor"),),
                sub="仅时域 / 频谱 / 频响数据图的现有可用上下文，不必先点。也可点读数上的 P。新 Pin 默认收起；展开后默认数值，可改完整。点图底 Pn 各自展开/收起，已展开的 Pn 有底色。左右拖动或焦点下 ←/→ 调位置，Shift 微调。总览 Board 与图片标注里 P 仍是画笔。",
            ),
            QuickRow(
                "平移 / 框选模式",
                keys=(_sc("pan"), _sc("zoom")),
            ),
            QuickRow("复位主视图", keys=(_sc("home"),)),
            QuickRow(
                "撤销 / 重做",
                sub="只作用于当前编辑区域（标注 / 总览）；无历史时不回退图表。Ctrl/Cmd+Z 保留给编辑撤销。",
            ),
            QuickRow(
                "切换当前分区 View",
                keys=(_sc("next_view"), _sc("previous_view"), "Alt+1…9"),
                sub="前/后切当前分区；第 10–24 个走标签栏或「⋯」管理面板；显示「»N」时 N 是未显示数",
            ),
            QuickRow(
                "重命名当前行",
                keys=("F2",),
                sub="View、配置或列表中的当前可编辑行",
            ),
            QuickRow("顶部按钮的快捷键", sub="悬停按钮即显示"),
            QuickRow(
                "窄窗口工具栏",
                sub="点左右箭头或使用鼠标滚轮；触摸板可横向滑动，空白处仍可拖动；按钮顺序不变。",
            ),
        ),
    ),
    # 5 — 通道树（左侧）
    QuickGroup(
        title="通道树（左侧）",
        rows=(
            QuickRow(
                "绘制 / 取消通道",
                sub="鼠标勾选仍可用；Enter/Space 切换当前行。",
                keys=("Enter", "Space"),
                gesture="勾选复选框",
            ),
            QuickRow(
                "搜索通道",
                sub="关键词与「已选」取交集。关闭或更换项目时清除两项筛选，仅移除文件时保留。空态「清除筛选」同时清关键词和已选，并恢复筛选前展开与滚动；不恢复勾选或眼睛显隐。Esc 有词时只清关键词。",
                gesture="通道树搜索框",
            ),
            QuickRow(
                "WinWert 原始辅助线",
                sub="所属文件下的 WinWert 原始记录；眼睛只隐藏当前时域 View 的辅助线，不改普通通道或源文件；关闭/移除后同步消失。WWT 共轴拆分后，可右键所属普通通道恢复。",
                gesture="左侧树眼睛",
            ),
            QuickRow(
                "调整文件 / 通道顺序",
                sub="拖文件卡片或通道树文件根节点排整个文件块；拖通道只改同源顺序。Alt+Up/Down 亦可调文件顺序。分屏/叠加跟左侧顺序，画布内不能拖行。",
                gesture="左侧拖动",
            ),
            QuickRow(
                "定位到波形",
                sub="时域分屏中，定位到当前窗格已绘制的通道。整行可见时只短暂描边，共轴通道定位到同一行。",
                gesture="单选后右键通道",
            ),
            QuickRow("设为叠加图左轴", gesture="单选后右键通道"),
            QuickRow(
                "复制通道名",
                sub="单选通道后复制完整名称，不含单位；五个分析工作区都可用，便于粘贴搜索。",
                gesture="单选后右键",
            ),
            QuickRow(
                "合并为共轴比幅值",
                sub="Ctrl+单击不连续多选；Shift+单击连续范围。多选右键只提供共轴操作。只作用于当前时域 View。分屏共轴图例每条曲线一行，文字跟随曲线颜色。",
                gesture="多选后右键",
            ),
            QuickRow(
                "看通道全名",
                sub="名字过长时中间省略，首尾都保留。MF4 来源编号仅在当前文件内有效，可悬停查看来源，也可输入来源搜索。",
                gesture="悬停通道名",
            ),
            QuickRow(
                "分析信号的可选范围",
                sub="FFT / 时频 / 频响 / 阶次各自只列该分析 View 已加入的文件，不跟随时域 View",
            ),
            QuickRow(
                "从当前 View 移除文件",
                sub="时域、频谱、时频、频响、阶次都可用；文件行右侧悬停显示 ×",
                gesture="点击「显示」列的 ×",
            ),
            QuickRow(
                "悬停折叠带：可操作，离开收起，点击固定",
                sub="悬停折叠带临时展开并可直接操作，移出后自动收起，点击折叠带或工具栏按钮才固定。",
                gesture="悬停左侧折叠带",
            ),
        ),
    ),
    # 6 — 通道编辑（派生通道）
    QuickGroup(
        title="通道编辑（派生通道）",
        rows=(
            QuickRow("打开通道编辑", gesture="通道树下方「编辑通道」"),
            QuickRow(
                "搜索下拉选项",
                gesture="在下拉框中输入关键词",
                sub="分析信号、转速、频响输入/输出、自定义横坐标和派生通道选择框均可搜索通道，也可点击右侧箭头选择。超过 5 个 View 模板时，可在模板菜单和管理窗口按名称搜索。",
            ),
            QuickRow(
                "单通道运算",
                sub="d/dt · ∫dt · ×系数 · 数值偏移（Y）· 滑动平均（窗长按样点数）· |x| · 时间平移（X）→「创建通道」。时间平移填毫秒，正值右移、负值左移，派生通道随项目重算。点「参数说明」看帮助。",
            ),
            QuickRow(
                "多通道运算",
                gesture="点「添加通道」增加输入",
                sub="在同一来源选最多 24 路，跳过 E、T。可求和、逐点平均、取最大值、最小值、极差或平方和开方。"
                    "减、乘、除快捷运算只用 A 和 B。核对名称和单位，点「创建通道」暂存，再点「确定」应用。",
            ),
            QuickRow(
                "自定义表达式",
                sub="选「自定义表达式…」，如 sqrt(A^2+B^2+C^2)。t 是时间（秒），^ 为幂。"
                    "只读取公式引用的变量。移除 C 后 D 仍为 D。mean(A) 求 A 的整段均值，(A+B+C)/3 求三路逐点平均。",
            ),
            QuickRow(
                "跨时钟运算（原生 MF4）",
                sub="打开「计算栅格与对齐方法」，选最快输入、指定通道或固定步长（秒）。"
                    "逐路设置线性插值或保持上一值。只在共同有效时间内计算，遇到缺口断开。",
            ),
            QuickRow(
                "表达式 / 参数帮助卡片",
                sub="示例与说明一览，可拖到旁边边看边填",
                gesture="点「表达式说明」或「参数说明」",
            ),
            QuickRow(
                "表达式检查",
                sub="检查当前文件全量数据；输入框绿为通过、红为发现问题；"
                    "再次点击看原因。修改公式或源后需重查，创建时也会检查；"
                    "部分无效点仍可创建为曲线断点",
                gesture="点表达式旁「✓」",
            ),
            QuickRow("导出设置", gesture="点导出按钮上方的格式与时间范围",
                     sub="选择 Excel 或 WWT 格式、时间列与选定时间范围。"),
            QuickRow(
                "删除通道",
                sub="在「导出 / 删除」区勾选通道，点红色删除；确定才生效",
            ),
            QuickRow(
                "随项目保存",
                sub="保存项目时记录运算配方，重开后重算。来源无法确认时提示并跳过。"
                    "引用 C 或后续变量的配方需要工程格式 v12，旧版无法打开，可另存副本。",
            ),
        ),
    ),
    # 7 — 游标
    QuickGroup(
        title="游标",
        rows=(
            QuickRow(
                "单游标",
                sub="靠近测量点时吸附，按住 Option / Alt 可自由定位。空心圆标记取样位置。采样时间偏离游标时显示 ≈，悬停读数看 Δt。范围外显示 ≈ 端点保持，无圆。完整模式看采样时间，原生采样保留记录号和 ×N。MF4 共轴悬浮看原始时间偏移。Custom X 显示 X↑ / X↓ 分支值。",
                keys=(_sc("cursor_single"),),
            ),
            QuickRow(
                "单游标吸附与步进",
                sub="指针停在时间轴图内，单游标吸到指针所在曲线的可见测量点；停在两点之间时读线性插值，标 ≈。←/→ 沿参考通道移动，↑/↓ 调整 1 / 10 / 100 / 1000 点。按 P 固定键盘所在点，明显移动鼠标可恢复跟随。",
            ),
            QuickRow(
                "双游标",
                sub="点 A、B：靠近测量点时吸到指针所在曲线，按住 Option / Alt 可放在两点之间。精确命中的通道画空心圆，悬停虚线吸到点时预先画。差值的 ≈ 表示端点插值或端点保持，悬浮看原因。显示 ΔT / 1/ΔT，Custom X 显示单位 / ΔX。",
                keys=(_sc("cursor_dual"),),
            ),
            QuickRow(
                "固定读数面板",
                keys=(_sc("pin_cursor"),),
                sub="单游标按 P 或点读数 P 固定；双游标先点 A、B 再 P。新 Pin 默认收起；展开默认数值，可改完整。点图底 Pn 各自展开/收起，展开有底色；拖动或焦点下 ←/→，Shift 微调。关游标不隐藏已固定。固定面板不显示 P 按钮；× 删除该 Pn；收起请点图底 Pn。",
            ),
            QuickRow(
                "游标显示设置",
                sub="独立开关吸附点圆圈、原生 MF4 放大采样点、最大值点、最小值点及 Max / Min / Avg / Δ，全局同步分屏。Δ 为差值，提示收起后点 ⓘ 恢复。单/双游标短名与值同行，窄时分行。Custom-X 方向和状态同表，X↑/X↓ 各算 Y(B)−Y(A)，端点越界显示 —。数值 / 完整切换密度。",
            ),
            QuickRow(
                "频谱 / 频响游标",
                sub="工具栏选关 / 单 / 双，每个 pane 记住，默认关闭。频谱数值隐名称。频响数值保留 |H|、φ、γ² 短标签，仅 A 时等待 B，双游标可看 Δf 和各项差值。空间不足时单对显示 +N 项指标，多输出完整读数可滚动。",
            ),
            QuickRow(
                "频谱游标设置",
                sub="圆点标出各曲线实际读取的频点。Hz 和从 0 开始的序号按首条频谱显示。拖动 A/B 竖线，指针停在频谱上按 ←/→ 逐点微调。Δf、Δ幅值取 B − A，最大幅值标出所有曲线在 A、B 间的最高点，含两端。",
            ),
            QuickRow(
                "频响游标设置",
                sub="竖线标参考频率，圆圈标各输出实际频点，网格不同时两者可能错开。「完整」逐对显示实际频率，Δf 按本对 B − A 计算。设置可选圆圈、读数和差值，最大点与最小点只标当前输出 A/B 间的幅值极值。",
            ),
            QuickRow(
                "频响固定读数",
                sub="单游标或完整 A/B 按 P 固定，按 Hz 保存并绑定输入/输出来源；更换来源后旧 Pin 显示「来源已更换」并暂停读数，恢复来源后重新读取。",
            ),
        ),
    ),
    # 8 — 谱图（FFT-时间 / 阶次）
    QuickGroup(
        title="谱图（FFT-时间 / 阶次）",
        rows=(
            QuickRow("取频率 / 阶次切片", gesture="点击谱图某时刻"),
            QuickRow(
                "时频图内存预检",
                sub="Inspector 显示预计幅值矩阵大小。额度不足时可取消后台检查，原图保留。"
                    "按提示降低重叠率或缩短计算选区后重试。",
            ),
            QuickRow(
                "切片跟随谱图视野",
                sub="缩放或平移主图时，切片跟随主图范围。单独放大下图后，点主图或拖标记线换位置会保留下图横轴范围。Home 同步查看全部。",
                gesture="缩放 / 平移 / Home",
            ),
            QuickRow("自动范围", sub="频率覆盖完整结果 bins；FFT 与切片幅值适配当前可见窗口，包含真实深谷。"),
            QuickRow(
                "频响失败后重试",
                sub="输入输出有效时可再次计算；范围冲突会重新确认，其他参数与数据重新检查。切换 View / 窗格或修改范围后清除旧请求的错误提示。来源不可用、缺少输入输出或两者相同仍须先纠正。",
            ),
            QuickRow("调色阶", sub="自动色阶用于对比度，不裁断原始矩阵；双击重置。图表选项可换色图，默认 HEAD 风格；换色图保留范围。锁定时同步编辑，解除锁定恢复各窗格范围；在右侧「坐标轴设置」里改色阶会替换当前窗格的范围", gesture="拖 colorbar"),
            QuickRow("幅值与计权", sub="None 表示不计权；Linear 显示线性幅值，dB 按当前参考换算。"),
            QuickRow("调谱图/切片高度", sub="双击重置", gesture="拖分隔条"),
        ),
    ),
    # 8b — 多通道热图与频响多个输出
    QuickGroup(
        title="多通道 · 频响多个输出",
        rows=(
            QuickRow(
                "阶次转速换算",
                sub="通道值 × RPM系数 = 电机 rpm。已是电机 rpm 时填 1。使用 mm/s、deg/s 等通道时，按实际传动关系填写系数，软件不会根据单位自动换算。",
                gesture="转速来源 → 转速通道 → RPM系数",
            ),
            QuickRow(
                "时频 / 阶次选信号",
                sub="单选更新焦点窗格。同参数分屏计算整页，另一窗格沿用已提交的信号。多选每项一个 View，可复用当前全新空页。阶次转速在右侧单独设置。右侧「已选通道」超过三行可滚动。点行在「核对清单」中定位，按 Esc 返回。",
                gesture="左侧勾选通道 → 计算时频图 / 计算阶次图",
            ),
            QuickRow(
                "批量重算 View",
                sub="选择单窗格页，按各页信号、参数、转速与范围重算，保留左侧待选。底部点「查看详情」可核对每项状态。取消本轮会保留已完成的结果。",
                gesture="右键 View 标签 → 批量重算 View…",
            ),
            QuickRow(
                "频响多个输出",
                sub="一个输入、多个输出逐对计算后叠加在同一窗格，按勾选顺序配色；不做多输入辨识，不平均。修改后点「计算频响 · N 对」才计算。底部显示已处理的通道对数，点文字或进度条查看完整视图名，按 Esc 收起预览。「取消」只停止进度条所示窗格的本组计算，保留已完成的输出。",
                gesture="Inspector「多个输出…」",
            ),
            QuickRow(
                "显隐 / 当前输出",
                sub="点名称设为当前输出，点眼睛同步切换三张图的显隐，至少保留一条。点详情可查完整名称与计算区间。双游标下点击曲线放置 A/B，用「全部输出」切换当前项。切换不重算，新增固定读数与标注跟随当前输出。",
                gesture="绘图区上方「全部输出」",
            ),
            QuickRow(
                "单位确认",
                sub="已知输出单位不一致（如 g 与 m/s²）不能共用幅值轴，请分开分析；缺单位须勾选「单位未核实，按原值绘制」，只对本次计算有效。",
            ),
            QuickRow(
                "逐对失败 · 交换限制",
                sub="成功的输出照常显示，失败原因见「全部输出」与 Inspector。全部失败保留旧图并标“上次结果”。多个输出时不能交换输入/输出。",
            ),
            QuickRow(
                "保存与重开",
                sub="含多个输出的工程以新格式保存，旧版本无法打开，首次保存会提示可另存副本。重开只恢复设置，点击计算才出结果。",
            ),
        ),
    ),
    # 9 — dB 参考（FFT / FFT-时间 / 阶次）
    QuickGroup(
        title="dB 参考（FFT / FFT-时间 / 阶次）",
        rows=(
            QuickRow(
                "A / M 徽标",
                sub="在右侧「坐标轴设置」里，点标题展开。蓝色 A = 随通道自动跟随 · 琥珀 M = 手动锁定",
            ),
            QuickRow(
                "手输数值",
                sub="回车 / 失焦提交 → 自动切换为手动",
            ),
            QuickRow(
                "管理默认值",
                sub="新增/编辑单位的系统与用户默认参考值；Nm 扭矩的 NVH 默认值为 1e-6 Nm，通道 metadata 优先",
                gesture="tune 按钮",
            ),
        ),
    ),
    # 10 — 标注
    QuickGroup(
        title="标注",
        rows=(
            QuickRow(
                "开启标注",
                sub="时域、频谱、时频、频响、阶次均可用；分屏时只作用于当前焦点窗格，另一侧不变",
                gesture="工具栏按钮",
            ),
            QuickRow(
                "按下即画",
                sub="箭头、直线、矩形、画笔、序号、文字在笔画、空心内部或空白处都新建。选择工具按笔画移动；空心内部仅已选中可拖，空白框选且 Shift 追加。右键结束活动项。",
                gesture="左键按下",
            ),
            QuickRow(
                "缩放与平移",
                sub="滚轮和 Ctrl+滚轮以指针为锚缩放。中键或空格+左键拖动跟手平移；触控板滑动平移；Shift+滚轮横向平移。线宽用 [ 和 ]。",
                gesture="滚轮 · 中键 · 空格拖动",
            ),
            QuickRow(
                "逐级退出",
                sub="Esc 先取消草稿，再退出文字编辑、取消裁剪、清除选择，最后才关闭。有未完成标注时可选完成复制、放弃或取消。",
                keys=("Esc",),
            ),
            QuickRow(
                "完成复制 / 保存",
                sub="Ctrl+Enter 完成复制。单独 Enter 只确认裁剪。Ctrl+S 保存。关闭按钮在有未完成标注时同样询问。",
                keys=("Ctrl+Enter", "Ctrl+S"),
            ),
            QuickRow("图表上添加 / 删除最近", gesture="左键加 · 右键删"),
            QuickRow(
                "清除当前焦点图表标注",
                sub="确认期间若焦点图表被销毁或所属 View 已切换，则取消，不清除新目标",
                gesture="工具栏橡皮擦按钮",
            ),
        ),
    ),
    # 11 — 预设
    QuickGroup(
        title="预设",
        rows=(
            QuickRow(
                "切换时保留坐标",
                sub="预设覆盖手动范围时，可选保留坐标、使用预设范围或取消，仅本次有效。幅值单位或 dB 参考改变时，幅值范围随之调整。蓝色表示当前基准；紫点为参数差异，黄点为坐标差异。保留坐标后仍以目标预设为基准，可再次应用同槽；「槽位已更新」或「来源版本未知」时也可重载。",
                gesture="切换预设 / 再次点击当前预设重新应用",
            ),
            QuickRow("保存当前分析参数", gesture="预设槽"),
            QuickRow(
                "重命名 / 重置槽位 / 恢复面板默认",
                sub="重置此槽为内置只改槽内容；恢复面板默认参数才清空基准并套用构造默认。",
                gesture="右键预设槽",
            ),
            QuickRow(
                "手动设置坐标轴范围",
                sub="在频谱、时频或阶次的「坐标轴设置」中取消自动，输入上下限。时频和阶次的色阶也可这样修改，悬停可查看完整数值。",
                gesture="按回车或移开焦点生效",
            ),
            QuickRow(
                "展开参数卡片",
                sub="「谱参数」「坐标轴设置」和频响「显示与可信度」默认折叠，标题右侧显示当前设置。计算和绘图按钮固定在底部，设置改过、还没重算或重画时才上色。",
                gesture="点卡片标题或右侧摘要",
            ),
            QuickRow(
                "悬停展开参数面板",
                sub="悬停折叠带临时展开并可直接操作，移出后自动收起，点击折叠带或工具栏按钮才固定。",
                gesture="悬停右侧折叠带",
            ),
        ),
    ),
    # 12 — 导出 · 复制
    QuickGroup(
        title="导出 · 复制",
        rows=(
            QuickRow(
                "复制为图片",
                sub="默认高清重绘。右键蓝色双页图标可选 1×、2× 或 4×，仅本次生效。出现绿色对勾后可直接粘贴，点缩略图可标注。右键图表选「导出图片」可保存同一张合成图，包含游标线、可见读数与标签。",
                gesture="蓝色双页图标",
            ),
            QuickRow(
                "导出 Excel / WWT",
                sub="WWT 无损 float64 · 紧凑 int16（约 1/4 体积）；保留采样率，时域显示",
            ),
            QuickRow(
                "导出图像 / 数据",
                sub="PNG · SVG · CSV。原始采样可导出同轴分组或长表；统一时间横表必须单独选择，补出的点不是原始测量。Excel 放不下的大整数写成文本，超行数分片，不截掉末尾。",
                gesture="右键 → 导出",
            ),
        ),
    ),
    # 13 — 批处理
    QuickGroup(
        title="批处理",
        rows=(
            QuickRow("打开批处理", gesture="工具栏「批处理」"),
            QuickRow(
                "先选分析方法",
                sub="首次打开默认为时域；时域 / 频谱 / 时频 / 阶次 / 频响；浅蓝栏内渐变浅底与蓝色边框标记当前方法，目标与参数随方法切换。Tab 聚焦，左右方向键切换",
                gesture="顶部方法行",
            ),
            QuickRow(
                "方法对应目标",
                sub="时域、频谱、时频选分析信号；阶次再指定转速通道和系数；频响做输入与输出配对",
            ),
            QuickRow(
                "有效目标数量",
                sub="分组卡、底栏和预览用同一次规划结果。来源通道不齐时按实际可算项计数，不是来源数×信号数。来源未就绪或频响未配完显示「待确定」，不填看起来精确的数字。关闭图片导出时写分组示意和 0 张实际图片。",
            ),
            QuickRow(
                "图内布局",
                sub="每项单独时叠加/分屏禁用但保留原值，原因在字段标签；按数据源或按信号合并后可改。运行结束仍按分组条件恢复。变灰的选项仍保留原值，不是被清成默认。",
            ),
            QuickRow(
                "频谱字段适用性",
                sub="单帧禁用窗长与平均重叠；固定 NFFT 时窗长由 NFFT 与采样率决定。普通重叠率只在时频和频响显示",
            ),
            QuickRow(
                "去添加 / 去选择 / 去检查",
                sub="底栏文字入口只滚动到当前问题并聚焦，不改配置、不自动打开对话框",
                gesture="底栏",
            ),
            QuickRow(
                "添加来源",
                sub="已加载菜单实时读取主窗口文件；从磁盘选择文件，或点右侧箭头搜索最近数据文件",
                gesture="+ 已加载 / + 从磁盘… / 右侧下拉箭头",
            ),
            QuickRow(
                "选目标信号",
                sub="点开后直接打字筛选；再点条目勾选 / 取消",
                gesture="目标信号行",
            ),
            QuickRow(
                "批量勾选",
                sub="全选当前筛选结果 · 清空全部已选",
                gesture="弹层底部",
            ),
            QuickRow(
                "已选摘要",
                sub="收起后只显示第一个信号名 +「+N」徽章，悬停看全部",
            ),
            QuickRow(
                "RPM 通道",
                sub="单选，只能选一个通道；系数把原始值换算成 RPM",
            ),
            QuickRow(
                "频响输入 / 输出配对",
                sub="同一来源内选一个输入和多个输出，不跨来源配对。同轴直接计算，时间戳抖动时按共同选区的平均采样率计算。抖动异轴不能确认相位，不参与配对。均匀时钟同原点整数比只有勾选「对齐后计算」才降到较低采样率并抗混叠；其他关系拒绝，不插值。",
            ),
            QuickRow(
                "频响缺通道策略",
                sub="common 要求每个来源都有完整配对；available_per_source 明确跳过并告警",
            ),
            QuickRow(
                "频响图片组织",
                sub="每对一张（默认）· 按来源叠加 · 按输入/输出对叠加",
            ),
            QuickRow(
                "刻度与字体",
                sub="疏 / 标准 / 密 三档 + 字号缩放，只影响导出图片",
                gesture="刻度与字体",
            ),
            QuickRow(
                "线性幅值与 dB 参考",
                sub="Linear 时整组 dB 参考禁用，不改参考模式和数值；切回 dB 后恢复。时域和频响仍隐藏该行",
            ),
            QuickRow(
                "数据导出默认关闭",
                sub="所有方法默认不勾选数据文件；勾选后，预计较大的 XLSX 会在运行前显示红色提示。提示按完整数据估算，不阻止运行",
            ),
            QuickRow(
                "仅导出数据",
                sub="取消图片但保留 XLSX 时，合并、布局、样式和显示范围仅用于预览，不改表格数值。计算截取、滤波和切片仍影响数据",
            ),
            QuickRow(
                "导出切片",
                sub="仅 FFT-时间 / 阶次；最多 4 个位置，中英文逗号均可，叠加对比；数据文件同步改成切片结果",
            ),
            QuickRow(
                "完成后打开输出目录",
                sub="可开关；选择会记住，并作为导出偏好自动带到下次",
            ),
            QuickRow(
                "运行警告",
                sub="结果区汇总本次运行警告；查看详情里该行自己的警告单独列出。加载对齐留在该行，series=original 仍只表示未经用户滤波。",
            ),
            QuickRow(
                "查看详情",
                sub="运行结束后底栏展开本次逐项原因、警告和产物；Esc 先收起并把焦点交还入口，不关闭批处理。可检查输出目录或频响配对，不自动重试。",
                gesture="底栏「查看详情」",
            ),
            QuickRow(
                "记住导出偏好",
                sub="输出目录、导出内容、刻度与字体自动带到下次；文件与信号不记",
                gesture="恢复默认",
            ),
            QuickRow(
                "存 / 读方案",
                sub="整套批处理设置存成 JSON，与分析预设槽相互独立",
                gesture="导入方案… / 导出方案…",
            ),
        ),
    ),
    # 14 — 右键菜单
    QuickGroup(
        title="右键菜单",
        rows=(
            QuickRow(
                "图表右键",
                sub="查看全部（已绘通道，非全局最长文件） · 轴范围 · 鼠标模式 · 网格 · 自定义动作",
            ),
            QuickRow(
                "轴范围起止",
                sub="输入起点后 Tab 到终点，不必再点；时域 / 频谱 / 时频 / 频响同一面板",
                gesture="Tab",
            ),
            QuickRow(
                "换绑自定义动作",
                sub="复制 / 上一步 / 下一步 / 导出",
                gesture="鼠标行第三槽▾",
            ),
            QuickRow("通道右键", sub="设左轴 / 共轴"),
            QuickRow(
                "View 标签右键",
                sub="加入总览只读、不重新计算。与其他 View 并排时独立调参；同参数窗格共享算法参数，来源和时间范围独立。共享 Home、标注和图表选项跟随焦点；点标签打开该 View 自己的页面，点图面只切操作焦点；半色色标表示保存的并排关系，切走仍保留，返回自动恢复。结束对比返回主侧且不删除 View。",
            ),
            QuickRow(
                "对比选项",
                sub="窄窗口可在此菜单联动、锁色阶或展开焦点。展开后点另一侧可切换放大区域，返回并排会恢复原比例。鼠标工具模式同步。「联动两 View」连接同编号窗格，关闭后各侧保留自己的「联动缩放」。轴尺度须一致，锁色阶还要求量纲、幅值模式和实际参考值一致。条件改变时自动解除不兼容的联动。",
            ),
            QuickRow(
                "总览卡片右键",
                sub="替换为…、移到未放置、复制图、尺寸预设；源已变化时可选「更新」。标题行可显示信号和来源，悬停看横轴范围。右上角可打开、放大查看、按原图比例或移除；更多菜单锁定/解锁。",
            ),
            QuickRow(
                "复制高清图",
                sub="右上角一键复制整板。复制和导出 PNG 默认按原始清晰度合成，与画布缩放无关。点导出图标也可选 1×、2×、4×。只需一张图时右击卡片选「复制本卡图像」。",
            ),
            QuickRow(
                "总览画布右键",
                sub="空白右击：适应内容、100%、概览、智能排版、紧凑排列、复制/导出。适应内容只缩放画布；智能排版可撤销，锁定卡不移动。按原图比例只收紧当前卡。",
            ),
        ),
    ),
    QuickGroup(
        title="总览 · Board 与自由网格",
        rows=(
            QuickRow(
                "View 库",
                sub="空板点左侧实心按钮；「从左侧 View 库添加对比」。可钉住，按类型浏览，＋加入/移出 Board。",
                gesture="库标题图钉",
            ),
            QuickRow(
                "多个 Board",
                sub="名称 ▾：点行切换、拖拽排序、行尾复制/删除；双击或 F2 改名，＋新建（最多 20 个）。",
                gesture="Board 名称 ▾",
            ),
            QuickRow(
                "9 / 12 图模板",
                sub="3×3 与 4×3；窗口不够时滚动，不把卡片压到不可读",
            ),
            QuickRow(
                "自由网格",
                sub="在布局面板切换自由摆放和模板，新 Board 默认自由网格。12 列为基准网格和导出标尺。四向平移、空白框选（与卡片同一相交规则，也选中自由对象），直接拖动、边角缩放、Shift 多选；预览显示 ghost。移动或缩放卡片时，对齐线只提示位置，不改变落点。最多 24 张卡/200 个 View，导出按已放置内容裁切。",
                keys=("Shift",),
            ),
            QuickRow(
                "指针",
                sub="单击选择指针，再次单击或点右下角可选鼠标或激光笔。激光笔显示为发光圆点。V 返回选择，Esc 取消后清选。空格或中键平移。选中标注后，在四向光标处拖动，拖方块可缩放。右键标注可打开操作菜单。",
                keys=("V", "Esc"),
            ),
            QuickRow(
                "便签 Sticky",
                sub="创作键 N / T / S / P。N 开 16 色便签，点空白即编辑。「连续放置」再点一次恢复单次放置。双击工具固定，再双击解除。V 或 Esc 回选择。空内容不保存，Ctrl/Cmd+Enter 提交；不计算、不改源 View。",
                keys=("N",),
            ),
            QuickRow(
                "文字 Text",
                sub="T 开文字；点空白即编辑、拖动定宽。选中后图标栏改字体、字号、对齐、颜色和链接；非空提交一条历史，V 或 Esc 返回。",
                keys=("T",),
            ),
            QuickRow(
                "形状 Shape",
                sub="S 选形状与连接线（直线、箭头、折线、折线箭头、矩形等），L 直达连接线；拖动定尺寸。选中后图标栏可改形状和文字样式。粗细拖动预览，松手应用，Esc 取消。P 打开画笔，选钢笔或荧光笔后可调粗细和颜色，也可选择橡皮整笔擦除。",
                keys=("S",),
            ),
            QuickRow(
                "已有连线与笔画",
                sub="从 S 或 L 选连接线、P 选画笔。旧项目的连线和笔画仍会显示；可改属性或删除，保存重开不丢。拖笔迹平移全部点；两端都未吸附的连线可整体拖，已吸附的端点拖主体不动并提示。拖动时本体跟手，松手按 0.25 吸附。",
            ),
            QuickRow(
                "多选 · 对齐",
                sub="Shift 点选/框选后对齐或分布；卡片与作者混选仅移动、删除、锁定。拖已选自由对象整组移动，记一步撤销。Ctrl/Cmd+D 复制，Ctrl/Cmd+C/V 粘贴。",
                keys=("Ctrl+D", "Shift"),
            ),
            QuickRow(
                "键盘微调",
                sub="选中作者对象后方向键微调，Shift 加大。Option+方向键移动卡片，Option+Shift+方向键改尺寸",
                keys=("Option", "Shift"),
            ),
            QuickRow(
                "锁定卡片",
                sub="选中卡片后在格式条锁定/解锁。后续智能排版保留位置。锁定卡片占用空间时布局不变，保存项目后重开不会自动重排。",
                gesture="选中卡片 → 锁定",
            ),
            QuickRow(
                "替换卡片",
                sub="库/托盘拖到卡上约 0.6 秒出现替换环；环内松手替换，否则附近插入。也可右键「替换为…」。",
                gesture="拖入并悬停",
            ),
            QuickRow(
                "尺寸预设",
                sub="格式条「大小」和右键提供小/标准/宽/高/大/横幅。「按原图比例」按当前预览尺度只收紧本卡；放不下保持布局，模板不可用。",
                gesture="选中卡片 → 大小，或右键",
            ),
            QuickRow(
                "撤销 / 重做",
                sub="只作用于当前编辑区域；无历史时不回退图表。移动、调整或移除可 Ctrl/Cmd+Z / Ctrl+Shift+Z；移除不删除源 View。智能排版、移除、切换模板后，4 秒内也可点顶部提示撤销。执行新操作后旧提示失效。",
                keys=("Ctrl+Z", "Ctrl+Shift+Z"),
            ),
            QuickRow(
                "画布缩放 / 平移",
                sub="切换 Board 自动适应内容。Ctrl+滚轮/捏合缩放 25%–300%；空白框选，右键/空格/中键四向平移。Shift+滚轮按与纵向相同的步长横向滚动。适应内容只缩放画布并居中，100% 保持中心；双击卡片临时聚焦，Esc 返回。低缩放显示标题卡；空白右击可智能排版、紧凑排列、复制/导出。",
                keys=("Ctrl", "滚轮", "Shift"),
            ),
            QuickRow(
                "源已变化",
                sub="从库添加时自动补图，不重新计算。主窗口可能短暂切到源 View，完成后返回。中途自行切换会保留你的选择。源已变化时点「更新」，「一键更新源」批量刷新。分辨率偏低时打开源 View 再更新，不触发智能排版。",
                gesture="卡片「更新」 / 左栏「一键更新源」",
            ),
            QuickRow(
                "横轴警告",
                sub="横轴量纲或范围不一致时，左下角优先显示警告，左侧筛选按钮同时标记。",
                gesture="单击警告打开筛选",
            ),
            QuickRow(
                "小地图 / 整板概览",
                sub="自由摆放时，内容超出视口会自动显示小地图（minimap）。单击定位或拖动视口框平移。手动开关在本次运行中有效。右键空白处打开整板概览，点卡片返回。",
                gesture="右下角「小地图」",
            ),
        ),
    ),
)


def search_text(row: QuickRow) -> str:
    """Lowercased haystack for live filtering (desc + sub + every chip)."""
    parts = [row.desc, row.sub, *row.keys]
    if row.gesture:
        parts.append(row.gesture)
    return " ".join(p for p in parts if p).lower()
