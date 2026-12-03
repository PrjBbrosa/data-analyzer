# 多采样率 MF4：采样点显示与游标读数精简 Spec

日期：2026-12-04。状态：**draft，待实施**。配套 [执行 Plan](../plans/2026-12-04-native-sample-points-and-cursor-readout-plan.md)。交互原型：[native-sample-cursors.html](../ui-prototypes/2026-12-04-native-sample-cursors.html)，用合成数据离线演示，不是产品实现。

基线：`main@8bf655d3`，产品版本以 `app_meta.py` 为准。上游合同为 [MF4 原始采样保留 Spec](2026-11-17-mf4-native-sampling-spec.md) §5–§6：游标读原始记录、缺口不连线、显示包络不进入数值。本文不改这些合同，只改变它们在屏幕上怎么呈现。

## 1. 问题与决策

用户在开启「多采样率（仅 MF4）」后提出三个问题：

| # | 现象 | 根因（已核对源码） | 决策 |
| --- | --- | --- | --- |
| P1 | 单游标面板太啰嗦 | `time_xaxis.py:756` 把整句「值 @ 采样时间，Δt」写进 `NativeCursorReading.text`。`cursor.py:923` `_native_single_cursor_row` 又把这句同时塞进 HTML 和 `CursorDisplayChannel.diagnostic`。投影层 `cursor_display.py` 把 diagnostic 渲染成每个通道下的额外「状态」行，于是每个通道重复显示一遍值和时间 | 面板只显示一次游标时间，每个通道一行「值 + 单位」。采样时间、Δt、记录序号移到 tooltip 和完整模式的详情。diagnostic 只留给真正的状态（无数据、同时刻多条记录） |
| P2 | 单游标切到双游标后残留蓝色高亮点 | `_sync_native_sample_markers`（`cursor.py:1053`）在每个 ViewBox 上画单游标的原始样本点（固定蓝色 `#1769e0`，`cursor.py:1083`）。`set_dual_cursor_mode`（`cursor.py:436`）切换时只隐藏 A/B 线和区间极值，漏了这组点。只有画布重建时的 `clear_items()`（`cursor.py:249`）会隐藏它们。`set_cursor_visible(False)`、`reset_cursor_state`、`restore_placement`、`hide_live_cursor_items` 也都没有隐藏它们，属于同一类遗漏，待测试确认 | 所有让单游标失效的入口都清掉这组点；点改为通道色空心圆环 |
| P3 | 多采样率保留了原始记录，希望画成「点 + 虚线」以便准确选点 | 现在全览和放大都走同一条包络折线，看不出哪里是真实记录 | **全览保留现有曲线；放大到相邻记录在屏幕上能分开时，每个通道各自切成「小圆点 + 细虚线」**。点只画真实记录，线只连同一有效段内的相邻记录 |

第三条的可行性结论：可行，但有两个渲染风险必须防住，即**伪造采样点**和**逐点绘制卡顿**（§4、§7）。防住它们的办法是让点线层只在稀疏视野下启用，并且直接用原始记录作图，绕开包络。

## 2. 范围

**包含**

- 主窗口时域画布（`ui/pg_canvas/canvas.py` 及协作者）里，由**原生存储**绘制的曲线，横轴为时间（TIME_MODE），且是原始曲线，不是滤波 companion。
- 当前唯一满足条件的来源：`mdf_reader.load_native_mdf` 产出的 FileData，`source_metadata == {"source_kind": "mdf", "layout": "native", ...}`（`mdf_reader.py:744`），也就是「多采样率（仅 MF4）」打开的文件。
- 单游标读数（P1）和游标标记生命周期（P2）。P1 的精简只作用于原生读数行；P2 的修复对所有格式都生效，因为这组点只在原生行上出现，对其他格式等于空操作。

**不包含（行为保持现状，并由回归测试看守）**

- BLF、CSV、WWT、TDMS、HDF、MAT 等所有非原生来源；以 legacy 公共轴打开的 MF4。
- Custom-X 视图、FFT/阶次/时频/FRF 分析画布、UltraView、批处理导出（`batch_render_qt/`）、采集回放页。
- 滤波 companion 曲线。滤波值不是采集记录，不画点。
- 单点通道。沿用现有 `point_marker`（`renderer.py:743`），只画一个点、不画线。
- 单游标交互方式。仍是「悬停跟随 + P 固定」，不改成原型里的「点击选点」；吸附规则见 §5.2。原型中的 ←/→ 逐记录步进列为后续候选，见 §9。

## 3. 格式兼容：启用判定只有一个入口

后续可能扩展到 BLF 或所有格式，所以「哪些来源能画采样点」必须集中在一个纯函数里，渲染层不出现任何格式判断：

```python
# ui/sample_point_policy.py（无 Qt 依赖）
SAMPLE_POINT_SOURCES = frozenset({("mdf", "native")})

def sample_points_supported(file_data) -> bool:
    meta = getattr(file_data, "source_metadata", None) or {}
    return (meta.get("source_kind"), meta.get("layout")) in SAMPLE_POINT_SOURCES
```

渲染层依赖的是**数据契约**，不是格式。启用的曲线必须带 `NativeDisplayBinding`（`time_curve_bindings.py`），并满足：

1. `display_x`、`display_y`、`record_indices` 三者等长且一一对应。
2. `record_indices >= 0` 标记真实记录；`-1` 是为断线插入的 NaN 占位，见 `build_native_display_binding`（`time_curve_bindings.py:1033`）。
3. 无效样本已在 `display_y` 中置 NaN；分段（时钟复位）边界已插入断点。

将来某种格式（例如 BLF 原生化）要接入，需要做三件事：

- 让它的读取器产出满足同一契约的原生存储；
- 把 `(source_kind, layout)` 加进 `SAMPLE_POINT_SOURCES`；
- 补上该格式的「伪点、跨缺口」反例测试。

不需要改渲染器。不在名单里的来源一律走现有路径，并由回归用例（§8 C1）锁定。

画布侧，`window.py` 构建原生行时（`window.py:5353` 附近）把 `sample_points_supported(fd)` 的结果写进 `appearance_meta["sample_points"]`。渲染层只读这个布尔值。

## 4. 点线层行为

### 4.1 何时启用（按通道独立判断）

- 设可见记录数 `N_vis`：该通道 `record_indices >= 0` 且 X 落在当前 `xlim` 内的记录数。用 `display_x` 上的 `searchsorted` 计算，绑定按段单调，复位处已有 NaN 断开。不允许为此全量扫描数组。
- 设绘图区逻辑宽度 `W`（px，与 dpr 无关），平均间距 `s = W / N_vis`。
- **进入**：`s >= 8 px` 且 `N_vis <= 2000`。**退出**：`s < 6 px` 或 `N_vis > 2000`。用滞回避免缩放到边界附近时来回闪。
- 同一屏里每个通道各算各的：慢通道已经出点时，快通道可以继续是实线。
- 8 / 6 px 和 2000 点上限已由 Plan T0 真机测量确认（Cocoa，dpr 2.0：24 通道 × 2000 点、48k 个圆点时拖动 p95 为 52.7 ms，低于 120 ms 上限；见 [T0 探针](../verify/2026-12-04-native-sample-points-probe.md)），现为**标定值，不是旋钮**。要改先改本节，再用 `scripts/probe_sample_points.py` 在真机重测。

### 4.2 画什么

- **线**：直接用 `xlim` 内的原始记录，左右各多带 1 条记录，让虚线延伸到边缘。保留 NaN 断点，用 `connect="finite"` 连线。**不经过 `positions_envelope`**，这样无论交互预算、ink 限宽还是子图密集降桶把预算压到多低，线都只经过真实记录。不连跨缺口、跨复位的点。
- **点**：只画在 `record_indices >= 0` 且 X、Y 都有限的位置。直径约 5 px，用通道色实心填充，无描边。
- **线型**：沿用通道原有的颜色和线宽，线型改为细虚线；退出点线模式时恢复原 pen。pen 的读写必须经过 `_dense_raster.native_pen_for / set_native_pen_style` 这条现有通道（`canvas.py:2099` 附近），以免和光栅接管 native stroke 的逻辑冲突。
- **和滤波 companion 的区分**：companion 在原始曲线可见时本来就是虚线（`canvas.py:2102`）。点线模式的原始曲线靠**圆点**区分，companion 永远不带点。两者叠在同一子图时，图例和 tooltip 的名称仍能区分。T0 要截图确认这种视觉区分是否够用；不够就把原始曲线改成点线（DotLine）。
- **开关**：新增一个开关「显示采样点（放大时）」，默认开启，存 QSettings。关闭后，所有曲线都和现在一样只画曲线。时域画布目前没有自建右键菜单（只有 pyqtgraph 的本地化菜单），所以开关放在哪里由 Plan T3 选定。候选是时域画布已有的显示设置入口，或者「游标显示设置」旁边；要求在一个现有入口内，不新开面板。

### 4.3 不变量

- 点线模式只改变「怎么画」，不改变 `channel_data`、`NativeQuery`、游标读数、统计和导出数值。
- 一条曲线只有一个 PlotDataItem。点用该 PDI 自带的 symbol 画，不另建 ScatterPlotItem。这样点自动跟着 PDI 隐藏（显示原始 off）、删除、切换 View、切换 overlay/subplot。§1 P2 那种「独立散点没人清」的生命周期问题从结构上不会出现。

## 5. 单游标读数（P1）

### 5.1 面板内容

参照 CANape 测量游标的分工：主读数只回答「此刻各通道的值」，「样本是何时采的、偏了多少」放进详情。

| 位置 | 内容 |
| --- | --- |
| 主行 | `t = 1.2340 s`，只出现一次 |
| 每个通道（数值 / mini） | `名称  值 单位`。该通道最近记录的时间和游标时间不同时，值前加灰色「≈」，悬停显示「最近记录与游标相差 −5 ms」 |
| 每个通道（完整模式） | 主行同上，另起一行小字：`记录 #1024 · 1.2290 s · Δt −5.0 ms` |
| 无数据 / 缺口 | 只显示「无数据」，保留 diagnostic |
| 同一时刻多条记录 | 值后标「×2」；详情逐条列出「值 @ 时间 序号」。这是真正的状态，保留在 diagnostic |

为此，`NativeCursorReading.text` 不再承担「把整句读数拼好」的职责。`_native_single_cursor_row` 把结构化字段（`sample_time`、`sample_delta_s`、`record_indices`）填进 `CursorDisplayChannel`，字段已经存在。投影层 `cursor_display.py` 按 mini / full 决定显示哪些字段。`diagnostic` 只在 `reading.value is None` 或 `status == "multiple"` 时赋值。

### 5.2 吸附

为让「点位选择」能精确落到记录上：在原生 TIME_MODE 下，单游标的时间吸附到**指针所在通道**最近的有效记录上。

- 子图模式取指针所在行的通道。
- 叠加模式复用现有的最近曲线选择（`_select_overlay_channel_from_scene_pos`）。
- 找不到目标通道时不吸附，保持当前行为。

于是目标通道读数总是精确值（不带「≈」），其他通道按 §5.1 标「≈」。非原生来源和 Custom-X 不吸附。

### 5.3 采样点标记

- 颜色由固定蓝色 `#1769e0` 改为通道色空心圆环：白色填充，通道色描边，2 px。
- 位置仍是该通道读到的那条真实记录，按通道所属 ViewBox 分配。这一条已有测试 `test_invalid_sample_stays_broken_after_refresh_and_markers_stay_on_their_axis`。

## 6. 游标标记生命周期（P2）

单游标原始样本点（`_native_sample_markers`）在以下每个入口都必须隐藏，并且不清除 A/B 位置。D3 合同规定模式切换保留 A/B：

| 入口 | 现状 | 要求 |
| --- | --- | --- |
| `set_dual_cursor_mode(True/False)` | 漏（已由原型作者在 Qt 画布复现） | 隐藏 |
| `set_cursor_visible(False)` | 漏（源码可见） | 隐藏 |
| `reset_cursor_state()` | 漏（源码可见） | 隐藏 |
| `restore_placement(None/payload)` | 漏（源码可见） | 隐藏；下一次 hover 再生成 |
| `hide_live_cursor_items()`（Pin 消费） | 漏（源码可见） | 隐藏；Pin 自己的标记不受影响 |
| `clear_items()`（画布重建） | 已隐藏 | 保持 |

修法是一个私有入口 `_retire_single_cursor_markers()`，上面五处都调用它；不要在每处复制隐藏代码。

**不采用**原型里「切到双游标时把单游标时间带入 A」的做法。悬停单游标的位置不是用户的选择，点工具栏按钮时鼠标停在工具栏上，带入的会是一个过时的 x。双游标照旧从「点 A」开始。

## 7. 渲染风险与防线

| 风险 | 后果 | 防线 | 看守用例（Plan） |
| --- | --- | --- | --- |
| 在包络顶点上画点 | 显示用的 min/max 顶点被误标为采集记录 | 点线模式下线和点都直接来自原始记录，绕开包络（§4.2） | T2：构造 `N_vis` 刚好满足条件、包络会降桶的数据，断言 symbol 坐标等于原始记录 |
| 跨缺口、跨复位连线 | 把从未采集过的区间连成实线 | 保留 binding 中的 NaN 断点与 `connect="finite"`；`-1` 占位不画点 | T2：失效段两侧的点存在，中间没有线段、没有点 |
| 全览逐点绘制卡顿 | 拖动时帧时间暴涨 | 只在 `s >= 8 px` 且 `N_vis <= 2000` 时启用，可见点数有上界 | T0 真机测量 + `benchmark_timedomain_interaction.py --assert-standards` 不退化 |
| 光栅缓存遮住点线 | 光栅贴图里没有 symbol，或点线模式下仍显示旧光栅 | 点线模式下 `_raster_backend_eligible` 为 False，先于交互快路径判断，并主动 `deactivate_channel` | T2 |
| ink / AA 判据被扰乱 | AA 闸门误判，或 ink 预算漂移 | 点线模式的 segment 数 ≤ 2000，按现有两条腿照常判断；不新增常量，不改 `_INK_*` | 现有 `TestInkBudget`、AA 用例不改仍绿 |
| View 恢复多刷一次 | 违反「恢复只结算一次」 | 模式判断放在 `_refresh_visible_data` 内部，不新增刷新调用；`range_key` 追加模式位，切换时让缓存失效 | 现有 `TestViewRestoreSettlement` |
| pen 恢复错误 | 退出点线模式后线型错乱，或和 companion 的虚线逻辑互相覆盖 | 只经 `set_native_pen_style` 改线型；companion 永不进入点线模式 | T3 |
| 状态写穿宿主 | 触发 `test_pg_canvas_backref_invariants` | 点线状态归新对象 `SamplePointLayer`（画布 `__init__` 中创建，单文件持有）；渲染器只调用它的方法，不赋值宿主属性 | 现有护栏不改仍绿 |

已有的第三方测量（原型作者在 macOS Cocoa 上做的离屏单控件绘制，2× 图像，9 次取中位数）：

| 点数 | 实线 | 点 + 虚线 | 仅虚线 |
| --- | ---: | ---: | ---: |
| 40 | 0.05 ms | 0.10 ms | — |
| 30,000 | 0.24 ms | 1.92 ms | 0.26 ms |

可见主要增量来自大量圆点，所以必须靠 §4.1 的上限约束。这组数据只覆盖单控件绘制，**不是本 Spec 的验收证据**。整窗平移、24 条通道叠加和 Windows 帧率由 Plan T0、T7 重新测量。

## 8. 验收

| 编号 | 条件 |
| --- | --- |
| A1 | 多采样率 MF4 放大到 §4.1 阈值后，每个通道独立切换成点线；缩回全览后恢复原曲线，线型、颜色、线宽与切换前一致 |
| A2 | 每个点都是一条真实记录；失效段、复位处不连线也不画点；包络降桶时也不出现非记录点 |
| A3 | 关闭「显示采样点」后与当前行为一致；重启后保持该设置 |
| A4 | 单游标面板：时间只出现一次；每个通道一行值；「≈」和 tooltip 正确；完整模式能看到记录号、采样时间、Δt；「无数据」和「×N」照常显示 |
| A5 | 原生 TIME_MODE 下悬停吸附到指针所在通道的记录；目标通道读数不带「≈」 |
| A6 | §6 表中每个入口之后屏幕上都没有残留的单游标标记；A/B 位置在模式切换前后保持 |
| C1 | 兼容：legacy MF4、BLF、CSV、WWT、Custom-X 视图、滤波 companion 的绘制结果（setData 坐标、symbol、pen）与改动前逐项一致 |
| C2 | 现有机械护栏全部不改仍绿：画布状态归属、状态所有权棘轮、lambda 棘轮、ink/AA、View 恢复结算、批处理与 GUI 渲染一致性 |
| R1 | Cocoa 真机：24 个原生通道、全览与 160 ms 窗口下拖动，帧时间不超过 `2026-07-26-plot-performance-standards.md` 的上限；附截图，证明点线与 companion 虚线能区分 |
| R2 | Windows Lite 真机：同一组操作，单独记录结果 |

## 9. 待决与后续

- **逐记录步进**：原型中「沿选中通道 ←/→ 逐点移动」能把精确选点做完整。现有 Pin 的 ←/→ 是按像素微调；改成按记录步进会碰到 Pin 合同，留到下一轮单独评估。
- **Custom-X 散点化**：Custom-X 的点同样是记录，但非单调 X 与多值分支的连线规则需要另行设计。
- **批处理导出**：第一版导出保持曲线，避免牵动批处理与 GUI 渲染一致性护栏。
- **扩展到其他格式**：按 §3 的三个条件评估，不改渲染器。
