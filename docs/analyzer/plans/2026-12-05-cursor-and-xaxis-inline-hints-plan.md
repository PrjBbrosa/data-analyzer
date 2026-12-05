# 游标设置弱提示与横坐标拖放提示 Plan

日期：2026-12-05。核对基线：`3aa7b03d`。状态：已实施。Windows 真机待验。

界面参考：[已确认的游标设置 Demo](../ui-prototypes/2026-12-05-cursor-settings-peak-snap.html)。吸附行为依据：[游标吸附半径与 Option/Alt](2026-12-05-cursor-sample-snap-radius-plan.md)、[取点统一合同](2026-12-05-cursor-sampling-followup-plan.md#21-一个取点入口)。

## 起草时状态

- 正式 Qt 游标浮层仍有「显示采样点（放大时）」和单游标统计说明。新版 Demo 的紧凑布局和「吸附点圆圈」开关待接入正式浮层。[CursorDisplayPopover](../../../mf4_analyzer/ui/chart_stack/cursor_display.py#L1312)
- 时域游标在指针靠近可见测量点时默认吸附。按住 macOS 的 Option 或 Windows 的 Alt 可临时自由定位。松键后保留当前位置，指针再次明显移动后恢复正常吸附。单游标在两点之间可以读最近测量点，圆圈可落在游标线旁。双游标只有 A/B 精确命中的测量点才画圆。[吸附合同](2026-12-05-cursor-sample-snap-radius-plan.md#2-合同)
- 横坐标卡片已有「应用」下方的可关闭提示和图底拖放处理。只读检查发现本机 `inspector/persistent_top/xaxis_drop_hint_dismissed=True`，当前布局按这项设置隐藏提示行。关闭时已有底栏提示和一次闪现，卡片内缺少恢复入口。[关闭偏好](../../../mf4_analyzer/ui/inspector_sections/persistent_top.py#L389) · [底栏联动](../../../mf4_analyzer/ui/main_window/window.py#L3507) · [拖放入口](../../../mf4_analyzer/ui/main_window/window.py#L3688)

## T1 · 游标设置与弱提示栏

- 正式浮层沿用 Demo 的布局。第一行是默认开启的「吸附点圆圈」，下面是双游标的「极值标记」和「统计读数」，最后一行是弱提示。浮层只提供圆圈显示和现有双游标选项。原有放大采样点设置及保存值继续用于曲线绘制。
- 圆圈开关立即刷新单游标和双游标 A/B 的标记，分屏同步并记住选择。通过 `ChartStack` 的界面偏好路径传递显示状态，在 `Cursor` 协作者的标记绘制入口生效。当前定位、读数、统计和 P 键沿用同一取点结果。重开圆圈时，当前有效读数处立即恢复标记。
- 提示放在浮层内容底部。用细分隔线、次级文字和一个可聚焦的 `×`，窄宽时自然换行。顶部已有「双游标」分组，收掉原本单独解释双游标统计的说明。

| 提示内容 | 文案 |
| --- | --- |
| macOS | 按住 Option 临时取消吸附 |
| Windows | 按住 Alt 临时取消吸附 |
| 单游标 | 空心圆标记读数采用的实测点 |
| 双游标 | 空心圆标记 A / B 命中的实测点 |

- 弱提示默认显示，点 `×` 只收起提示栏并记住偏好。收起后，浮层标题栏显示一个低强调度的「ⓘ」，可点回原位。关闭按钮和恢复按钮分别使用「关闭游标提示」「显示游标提示」作为无障碍名称，关闭后焦点回到恢复入口。圆圈显示和提示开合分别保存。单、双游标切换时刷新对应文案，时间轴可用时才提供上述提示。
- 实施入口是 `ui/chart_stack/cursor_display.py`、`cards.py`、`stack.py` 和 `ui/pg_canvas/cursor.py` 的标记入口。利用现有浮层 refit 和可见范围通知处理收起、恢复及避让。优先复用现有换行帧和样式角色。涉及透明浮层的背景或内边线，用实际控件渲染检查像素。

### T1 验收

- 按「首次默认显示 → 关闭 → 重开浮层/窗口 → 从 ⓘ 恢复」走一遍，覆盖两种游标模式、分屏和窄浮层。关闭后无空白占位，浮层及读数避让区域同步缩小。切换模式、进出 Custom-X 后，提示位置与文案符合当前坐标类型。
- 鼠标停着切圆圈，在单游标和双游标分别核对圆圈消失、恢复，记录两次的 X 与读数相同。关闭圆圈后实测近点吸附、Option/Alt 绕过、键盘步进及放置 A/B 仍按既有规则执行。另查旧的采样点偏好和六项统计/极值配置可正常加载。
- 定向测试：`tests/ui/test_cursor_display_settings.py` 中的设置存储、浮层 refit、描边与分屏相关用例，`tests/ui/test_pg_timedomain_canvas.py` 中的单/双游标空心圆用例，以及 `tests/ui/test_cursor_snap_radius.py`。标记入口有改动时加 `tests/ui/test_cursor_sampling_single_entry.py` 和 `tests/ui/test_pg_canvas_backref_invariants.py`。

## T2 · 恢复横坐标拖放提示

- 沿用「图表设置 → 横坐标 → 应用」下方的提示行。文案用「把通道拖到图底横坐标带，松手即可设为横坐标。」保持提示可关闭。
- 复用现有关闭偏好。新用户默认看到提示行，已关闭的用户在「横坐标」标题旁看到一个低强调度的「拖放提示」入口。点击恢复后清除关闭标记，提示行立即回到「应用」下方并记住下次可见。再次关闭时回到标题旁入口，底栏收藏提示照常处理。
- 在有时域拖放入口的横坐标卡片显示这条指引。拖放目标是当前窗格的图底横坐标带，松手时直接应用。用现有 `PersistentTop`、`WrappedHintFrame` 和 Inspector 信号衔接复用已有的显隐、换行和底栏逻辑。

### T2 验收

- 使用隔离的 QSettings 分别构造首次打开和旧值为 `True` 的情况。后者需直接看见「拖放提示」，恢复后重建窗口仍可看到提示行。覆盖「自动（时间）」和「指定通道」，检查提示下方的时间范围卡片和窄宽换行。
- 从通道列表拖一条通道到图底横坐标带，确认立即应用且 Inspector 同步。拖到绘图区仍走加入 View 的路径。定向测试 `tests/ui/test_inspector.py` 的 `xaxis_drop_hint` 和 `xaxis_hint_resists_vertical_compression_and_remeasures` 用例，以及 `tests/ui/test_time_channel_drop.py` 的 `xaxis_drop_rect_is_bottom_band_not_plot` 和 `drop_on_xaxis_applies_per_source_spec` 用例。

## T3 · 提示索引与桌面验收

- 在 `ui/hints.py` 集中定义提示文案，`ui/quickref.py` 同步圆圈开关、平台按键和「拖放提示」恢复入口。把时域指南与主使用说明中「到游标设置关闭采样点」的旧入口描述同步为当前界面。跑 `tests/ui/test_hints.py`、`tests/ui/test_quickref.py` 与相关的 `tests/test_help_content.py` 条目。
- Qt 定向用例使用 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。先为圆圈切换和旧关闭偏好加可复现的反例，再完成实现。按任务跑相关用例和 `git diff --check`，本次范围以定向验证为准。
- macOS 前台打开实际时域窗，核对 Option 的文案、圆圈、提示开合后的浮层边缘与高度，以及横坐标提示恢复和真拖放。Windows 复核 Alt 文案和手势，缺运行证据时标记待验。HTML Demo 用于布局参考。

## 实施验证 · 2026-12-05

- 最新游标、吸附与文案用例通过 239 项。横坐标和圆圈专项通过 11 项。投影边界、提示和帮助内容验证批次通过 169 项，部分用例与最新批次重叠。
- Cocoa 前台核对了弱提示的分隔线、换行、关闭后的高度和恢复焦点。开启时浮层为 292 × 227 逻辑像素。A/B 圆圈开关即时生效，A/B 位置保持一致。真实 Option 按键把游标从 2.000000 s 释放到 2.028286 s，松键后保留该位置。
- Cocoa 用旧关闭偏好启动，点「拖放提示」恢复「应用」下方的指引。底部通知消退后，从通道树用系统鼠标事件把 `speed` 拖到图底横坐标带，横轴立即应用并同步 Inspector。
