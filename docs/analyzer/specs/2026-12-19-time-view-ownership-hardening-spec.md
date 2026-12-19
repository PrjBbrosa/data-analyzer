# 时域 View 归属与写回加固规格

2026-12-19 · 基线 `efe18a41` · 状态：V1–V5、C1 已修复，macOS 聚焦验收通过，Windows 未验证 · [实施计划](../plans/2026-12-19-time-view-ownership-hardening-plan.md)

## 1. 目标与结论

View 的重排、合并、删除、关闭和分区切换，都不得改动没有被操作的 View。以后新增入口时，违反这条规则应由测试直接报错，不靠人记住。

不重构架构。保留 `ViewManager`、四个分析分区的 manager、画布和工程格式，只收紧两处：

1. 窗格归属由「第几个标签」改为「哪个 View 对象」。
2. 把界面内容写回时域 View 的动作收成一个入口。

## 2. 已复现的问题

均用真实 `MainWindow`、合成 CSV 在 offscreen 下复现。相关代码 2026-06 已存在，不是近期回归。

| 编号 | 操作 | 结果 |
| --- | --- | --- |
| V1 | 重排标签后勾选、切换或直接保存 | 当前 View 的通道和缩放写进另一个 View，直接保存会写入工程文件 |
| V2a | 合并状态下删除 View、关闭其他 | 留下的某个 View 变成别人的内容 |
| V2b | 合并状态下关闭全部 View | 空白 View 1 仍带旧通道、文件和缩放 |
| V2c | 合并状态下关闭全部文件 | 空白 View 仍带旧缩放；UltraView 要求保留 `view_id` 时同样发生 |
| V3 | 在任一分析页调刻度密度 | 当前时域 View 的通道和文件归属被清空 |
| V3b | 合并后聚焦副栏，进入任一分析页调刻度密度 | 记录的焦点仍是副栏，实际改了主栏。基线离屏四页均复现，主栏 8×5 变为 17×4，副栏仍为 13×7 |
| V4 | 在分析页点「设为左轴」 | 时域画布被清空重画，缩放变回全程，状态栏误报「未选择时间域通道」。FFT 页仅在该通道不在时域预览时触发 |
| V5 | 在分析页触发通道显隐 | 与 V3 相同。目前界面走不到，属潜在风险 |

改动前的 View、合并、游标聚焦用例在这些问题存在时全部通过，因为它们基本只测单个操作，没有测操作组合。

## 3. 原因

**归属用序号表示。** `ViewFocusState` 保存 `primary` / `secondary` / `focused` 三个序号，只在 `_apply_active_view` 和 `_on_view_split` 里重算。`ViewManager` 先改 `views`，再依次发 `views_changed`、`split_changed`、`active_changed`。重排通常只发 `views_changed`，序号就此过期。`_on_view_split` 的第一行又会用过期序号写回一次。

**写回没有统一条件。** `_capture_focused_view` 在基线检查当前是不是时域、是否正在渲染或投射。基线另有 9 处绕过它直接调用 `view_bridge.capture_controls_into`。分析页上的导航树显示的是分析 View 的内容，从那里写回就会破坏时域 View。

## 4. 设计

### 4.1 归属绑定 View 对象（S1）

- `ViewFocusState` 内部保存 `ViewState` 对象引用，并持有所属的 `ViewManager`。`primary` / `secondary` / `focused` 仍读写序号，但读取时按对象在当前列表中的位置现查。找不到返回 `None`。
- 窗口上的 `_primary_view_idx` / `_secondary_view_idx` / `_focused_view_idx` 三个兼容属性不变，现有读取方不用改。
- 归属表示「屏幕上现在画的是谁」，不是 `view_manager.active` 的别名。不得在 `views_changed` 上自动跟随 `active`，否则离开前的写回会落到新 View。
- 归属失效（返回 `None`）时，写回必须放弃，不得退回到 `active` 或第 0 个。

**必须按对象，不能只按 `view_id`。** `reset_to_defaults_preserving_ids` 会用相同 ID 的全新空白对象替换旧 View。按 ID 查找会命中新对象，V2c 依旧发生。`remember_subplot_anchor` 已采用「ID 加对象校验」，本设计与它一致。

**原地替换要显式转移归属。** 关闭单个文件时，`_remove_file_from_all_time_views` 会通过 `reset_view_to_default` 原地换掉对象。此时槽位仍在屏幕上，后续勾选应写进新对象，所以要调用 `ViewFocusState.transfer(old, new)`。原型漏掉这一步时，关闭文件后的勾选会丢失，基线没有这个问题，因此它是本次改动的首要回归点。

| 替换方式 | 归属处理 |
| --- | --- |
| `reset_view_to_default`（关闭部分文件） | 替换处立即 `transfer` |
| `reset_to_single_default` / `reset_to_defaults_preserving_ids` | 不转移，旧归属失效，由随后的 `active_changed` 重新绑定 |
| `insert_states(reuse_blank=True)`（WWT 导入） | 不转移，由 `active_changed` 重新绑定 |
| 打开工程时整体替换 `views` | 不转移，由恢复末尾的 `_apply_active_view` 重新绑定 |

### 4.2 合并关系没变时不重新渲染（S2）

重排只改变序号，但 `split_with` 的值变了就会发 `split_changed`。`_on_view_split` 若发现主、副两个 View 对象都没变，则直接返回：保留当前焦点、缩放和游标，也不重画。只有新伙伴存在且原始主副引用分别与新对象相同（用 `is`）时才能提前返回。删除副栏后其序号虽已失效，不能把它当作原来就没有副栏。即使不发 `active_changed` 也要退出合并、重置焦点并投射主栏。

删除无关 View 时，`_apply_active_view` 仍按现状把焦点放回主栏。本次不改这一行为。

### 4.3 单一写回入口（S3）

新增 `_capture_time_view(canvas, *, controls=True, ranges=False, into=None)`，返回实际写入的 `ViewState`（可为只读核对用的副本），拒绝时返回 `None`。以下任一条件成立就不写：

- 当前不是时域；
- 正在渲染或投射 View；
- 该画布没有有效归属。

| 现有调用点 | 处理 |
| --- | --- |
| `_capture_focused_view` | 改为经入口写回 |
| `_on_plot_mode_changed`、`apply_time_xaxis_spec`、`_ch_changed`、`_capture_range_change_into_view`、`_replot_secondary_preserving_xlim` | 改走入口，其余逻辑不变 |
| `_update_all_tick_density_pair` | 改走入口。分析页只写 `axis_opts.tick_density` |
| `_on_time_channel_visibility_changed`（2 处） | 改走入口。被拒绝时不标记工程已修改 |
| `_snapshot_focused_view_readonly` | 改走入口，用 `into=` 写副本，不得改动原 View |

`view_bridge` 的两个底层函数保持不变。只取缩放范围的 `_capture_canvas_ranges_for_bound_view` 与 `_on_canvas_chart_options_applied` 以画布为准，不读导航树，维持现状并列入白名单。

### 4.4 分析页的单字段操作（S4）

分析页以最后聚焦且仍有效的时域对象为目标。此时 `split_active()` 为假，不能用 `focused_canvas()` 推断该对象。调密度只更新该对象的 `axis_opts.tick_density` 和对应画布，保留分析页现有密度同步。无归属或正在渲染、投射时不得写入时域。

分析页的「设为左轴」只保存 `overlay_primary`，不触发时域重绘，回到时域时由正常投射生效。FFT 时域预览内的左轴切换不变。

## 5. 长期护栏

- **G1 随机操作测试**：真实 `MainWindow`，固定种子，随机组合切换、重排、新建、复制、删除、关闭其他、合并、取消合并、切焦点、勾选、缩放、切分区、调密度、设左轴。每步检查：
  1. 未被操作的 View，其通道、文件、缩放、布局和游标模式不变；
  2. 时域下按管理器的主副关系和实际聚焦画布独立推导目标，验证归属、勾选与缩放确实写入目标；
  3. 仅在时域核对导航树勾选，分析页保留自身投射。跨分区核对时域快照，调密度和设左轴分别只放行原焦点对象的密度和左轴字段。

  失败信息必须带种子、步数和最近操作，能直接重放。
- **G2 入口限制**：AST 扫描 `ui/main_window/*.py`，`capture_controls_into` 只许出现在 `_capture_time_view` 内，`capture_canvas_ranges_into` 只许出现在入口和 §4.3 的两处白名单内。禁止通过兼容入口 `capture_into` 绕过，覆盖直接导入和别名。白名单按文件及方法限定，只许缩小。
- **G3 固定用例**：V1–V5 以及 §4.1 表中每种替换方式各有具名用例，不依赖随机测试碰巧覆盖。

## 6. 不在范围内

- 不重写 `ViewManager`，不改信号顺序，不合并时域与分析分区的实现。
- 不改工程格式。已经被覆盖并保存的旧工程无法自动恢复，也不做猜测式修复。
- 分析页刻度密度按钮的提示值可能与该页画布的实际值不同。这是显示问题，不损坏数据，另行处理。

## 7. 独立发现：合并视图连续操作后绘制崩溃（C1）

**P0，已修复，在真实 Cocoa 窗口复验通过。** 已找回原始随机脚本，另有新测试种子 19 和缩短的 11 步序列。基线与加固后均发生过崩溃。详见 [C1 复现、根因与修复记录](../verify/2026-12-19-time-view-c1.md)。以下为原作者的离屏记录。

随机测试在**未改动的基线**上也能触发段错误，同一操作序列可稳定复现，关闭 Python 垃圾回收后依旧发生。栈顶是 pyqtgraph `GraphicsView.paintEvent`，经 `pg_canvas/quality.py` 的计时包装进入。触发前都有多次合并、删除或重排。

后续定位确认，图内标签裁剪时未通知 Qt 父图元的旧边界，移除后再次绘制会访问旧图元。普通文字和共享图例均在修改前调用父项的 `prepareGeometryChange()`。G1 继续按种子隔离子进程，种子 19 加入默认集合。Windows 未验证。

## 8. 可行性依据与限制

在临时副本中按 §4 搭过原型，未进入仓库：

- 随机测试：基线 8 个种子全部在断言处失败。原型跑 20 个种子，18 个通过，2 个遇到 C1 崩溃，没有出现断言失败。
- 归属相关 20 个测试文件：基线 318 项通过；原型 310 项通过，8 项失败。失败项全在 `test_main_window_state_holders.py`，它们直接断言 holder 可以存任意整数，需按新语义改写。
- 关闭部分文件、关闭全部文件（是否合并、是否保留 ID）在补上 `transfer` 后均正确。

以上都是 offscreen 结果，不代表真机画面、Windows 或全量测试通过。

## 9. 验收标准

1. V1–V5（含 V3b）每个缺陷均有改前失败、改后通过的具名用例，原本正确的分支保持通过。V1 须包含保存后重新读取工程文件的检查。
2. 重排后焦点仍在原来的 View，合并且焦点在副栏时也一样。
3. 关闭部分文件后，新勾选的通道保存到当前 View。
4. G1、G2 进入常驻测试。G2 对故意新增的直接调用会报错。
5. 状态所有权、画布归属、lambda 连接等现有护栏的白名单不扩大。
6. macOS 真实窗口中以鼠标拖动标签、合并后删除、分析页调密度各走一遍，并核对保存后的工程内容。Windows 未验证时单独列明。
