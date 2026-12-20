# 时域分屏高度、曲线快捷标注与频谱预览实施计划

2026-12-20 · [交互规格](../specs/2026-12-20-time-fft-interactions-spec.md) · [试用原型](../ui-prototypes/2026-12-20-time-fft-interactions.html) · [架构第三波](2026-12-20-architecture-wave-3-analysis-batch-plan.md)

**四项已实施，平台验收部分完成。** 设计基线为 `a5ffd7ec`，集成复核基线为 `9c6d7aee`。详见[实施与验证记录](../verify/2026-12-20-time-fft-interactions.md)。下列勾选表示对应开发和定向检查已完成，部分完成项以 [~] 标识。图例与高度、预览随动、样本查询分别并行，主协调者统一接入快捷标注和验证。每项可单独验证和回退。标注排在最后，复用已稳定的图例命中边界和子图几何。第五项时域范围面板维持原状，不安排任务。

## 0. 核对基线和已有约束

- [x] 记录实际 HEAD、未提交范围和[第三波记录](../verify/2026-12-20-architecture-wave-3.md)中的挂载与切换变化。设计时 HEAD 为 `a5ffd7ec`，工作区另有第三波分析比较改动。重新定位当前主从 View、焦点窗格、信号绑定和销毁入口。没有同名符号时按调用关系定位，不将行号当作接口。
- [~] 使用同一份合成数据保留对照。时域准备 10 个子图、一组共轴、同名不同来源、滤波伴随线和一组有缺口的数据。FFT 准备双通道、不同时间边界、双 Y 轴预览、两侧窗格编号同为 0 的并排 View。另用 2,136 点和每条 100 万点的单曲线与四曲线叠加测性能。检查本地设置隔离，避免写开发者的真实偏好。
- [~] 每项先只跑下文对应的现有节点并记录旧行为，再写能捕获差异的失败用例。区分旧合同有意变更与已有失败。使用项目运行时，临时截图、性能记录放在 `.state/`。不预跑全套或整个 UI 目录。
- [x] 以规格为准。原型的模拟高度选择器、独立标注卡、解锁后常驻装饰、切换指定范围自动带入和替换时域面板均不照搬。

未给完整路径的 UI 模块相对 `mf4_analyzer/ui/`，测试文件名相对 `tests/ui/`。示例命令可在仓库根目录运行。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q tests/ui/test_fft_legend.py
```

## 1. 频谱图例 · 规格 §3

- [x] 在 `test_fft_legend.py` 通过真实 viewport 事件走固定 → 移入 → 解锁 → 移出 → 再进入 → 拖动 → 再固定。记录位置和锁态，分别检查图钉矩形、图例外沿、底色合成像素。加一个直接移出画布、失焦后再返回的用例，覆盖用户截图中留着虚线和倾斜图钉的状态。
- [x] 在 [fft_legend.py](../../../mf4_analyzer/ui/pg_canvas/fft_legend.py#L115) 将固定、悬停、捕获和截图分开判断。图钉仅悬停且非截图时显示，虚线另需处于解锁状态。同步 `paint`、`hoverLeaveEvent`、`handle_event` 和 `capture`，离开时刷新旧外沿，保留解锁和锚点。检查绘制区域与命中区域相符，隐藏图钉不拦点击，失焦结束未完成按压。
- [x] 调整字体、行距、色线、边距、圆角和填充，移除常驻边框及阴影。同步重算 `_layout`、`pin_rect`、文字省略、溢出计数和可拖范围。切换主题、窗口变窄、单行/多行、长同名通道都核对右侧留白和完整名称。固定时图例正文不抢拖动，解锁拖动不落游标或标注。
- [~] 复跑图例文件。对比同平台两通道基线，记录外框宽高、面积变化和真实曲线穿过底色的截图。导出与复制时固定、解锁、悬停三种状态均不带装饰。回退限于图例布局、事件、绘制和对应说明。

## 2. FFT 全时段只读随动 · 规格 §4

- [x] 从 [时域同步和 FFT 信号处理](../../../mf4_analyzer/ui/main_window/window.py#L2776) 与 [预览范围发射](../../../mf4_analyzer/ui/pg_canvas/line_canvas.py#L1871) 追踪物理秒转换。先对同一对可见秒数断言时域和 FFT 全时段的实际显示、完整值提示及精度一致，另断言分析请求保持全段。新增 5.900–12.800 s 示例、负时间、长小数、越界、有间隔多来源、对数轴还原和无预览用例。
- [x] 更新 `test_time_range_analysis_segment.py::test_fft_preview_pan_does_not_write_range_or_arm`。原断言禁止写范围模型，应继续成立。补上只读界面确实发生变化的断言，同时检查 `range_values()` 的已提交值、`pane.time_range`、草稿、工程脏标记、计算调用次数、结果绑定和曲线对象。不得通过删掉旧断言放行。
- [x] 共享范围有效性、单位转换后的显示和格式化规则。时域仍由原入口读焦点时间轴，保留自定义 X 保护。FFT 用户手势沿用现有信号，已为秒的值不二次换算。Home、历史、重挂等无手势信号的路径在最终视野确定后读当前画布，先按现有坐标变换还原为工程量。不得为普通显示变化伪造用户提交信号。
- [x] 在 [persistent_top.py](../../../mf4_analyzer/ui/inspector_sections/persistent_top.py#L926) 的只读显示层复用现有输入框布局及省略逻辑。当前 `set_range_values` 会记为已提交并清空手工编辑，`set_range_from_span` 还会启用范围。FFT 全时段不得直接调用这两条写路径，也不得扩展来源边界。只读投影不往返读取格式化文本。离开全时段、切换分区、换源或画布清空时撤掉显示，原模型值重新投影。
- [x] 保留主窗口的模式、恢复、当前对象、窗格、发送者和有效性检查。对悬空回调复核目标。保留 [分析时间意图](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py) 中已有草稿、高精度端点和来源校验。仅指定范围的真实 X 手势进入 `_apply_user_range_commit`，不重复置脏，纯 Y 和上图不提交。全时段点计算仍按来源取全段，手动切指定范围优先沿用原有效草稿及原初始化规则。
- [x] 先跑 `test_time_range_analysis_segment.py`、`test_analysis_multiview_integration.py -k fft_preview` 及同文件的 `test_fft_time_preview_drag_updates_analysis_time_range`。补跑 `test_pg_line_canvas.py::test_time_preview_emits_only_changed_manual_x_in_seconds`、`test_analysis_time_range_intent.py::test_fft_preview_protects_manual_edits_and_restore`、`test_analysis_range_layout.py`。共享表单变动时加 `test_time_range_deferred_plot.py`、`test_time_range_consumers.py` 与 `test_time_range_segment_control.py`。
- [~] 以主从焦点互换、删除重建、恢复、输入一半离开和立即计算验证无串写。若有失败，仅回退 FFT 只读投影及其挂接，保留原指定范围同步。
- [x] P2-01 从上图点击切换来源、重算、换源、折叠和重新展开验证不发手动信号时仍读取最终视野。回放 5.9–12.8 s 重建至 0–20 s，不改请求。

## 3. 时域子图高度 · 规格 §1

- [x] 在 `test_time_subplot_viewport.py` 参数化三个档位、三组高度、字体和标题。按实际测出的底部轴带建立容量预期。调整 `test_scroll_only_translates_view_and_releases_axis_height` 里固定七行以及 `test_scroll_threshold_is_stable` 里固定 90 px 的旧预期，保留原有几何、轴、滚动后数据和临界值 ±1 px 断言。检索其他依赖七行的用例，只改受影响的场景。
- [x] 在 [chart_stack/cards.py](../../../mf4_analyzer/ui/chart_stack/cards.py#L1637) 的时域工具栏选择组旁加入小型「子图高度」菜单。按已有主题图标、快捷提示、紧凑布局和溢出方式接入，不恢复旧的 configure subplots 动作。共享工具栏只安装一次，菜单信号不可因重挂重复连接。偏好由现有显示设置路径单点读写，缺失或非法值取标准，加载和重挂不产生工程修改。
- [x] 由卡片将档位投影给已有时域画布及新建窗格。在 [subplot_viewport.py](../../../mf4_analyzer/ui/pg_canvas/subplot_viewport.py#L254) 统一计算实际行数、最低行高与可见容量。复用 `RowAnchor`、`_release`、已有固定轴带及滚动刷新机制。重新布置后更新可见游标范围、定位和固定读数位置。清空画布清行表和旧锚点，保留本机偏好。不从多个 mixin 增写窗口字段，不触发重新绘图取数。
- [~] 检查 440 px 下 3→4 行开始滚动、694 px 下 5→6 行开始滚动，前提见规格表。左右尺寸不同、切档后删除顶部行、折叠侧栏、显示隐藏、跨 View 重排、合并共轴和行数变少均保留正确身份。验证原滚动禁用开关及叠加模式。
- [x] 运行 `test_time_subplot_viewport.py`、`test_time_subplot_axis_band.py`、`test_time_subplot_cursor_scope.py`、`test_time_subplot_scroll_capture.py`，按影响选跑 `test_time_subplot_scroll_input.py` 与 `test_time_subplot_scroll_session.py`。另跑 `test_chart_stack.py -k "time_toolbar or time_chart_card_removes_subplots"`、`test_qsettings_isolation.py`。实测正常和窄窗按钮的几何、点击区及弹出菜单。回退菜单与行高策略即可恢复原布局，遗留本机档位不得影响工程。

## 4. 悬停读数与快捷标注 · 规格 §2

### 4.1 先证明查询成本与样本身份

- [~] 固定输入、画布大小和鼠标轨迹。设计阶段在 858 × 694 的 Qt 离屏画布预热后，连续 13 次调用 [现有点击查询](../../../mf4_analyzer/ui/pg_canvas/annotations.py#L172)，单条 2,136 点、单条百万点、四条各百万点的中位数约 0.39、148、990 ms。这只测旧点击函数。正式验收重新测，不能当作悬停帧耗时或平台结论。
- [~] 先给现有顶部标注冻结样式、来源、单位、拖动、复制及恢复测试。新增候选查询测试覆盖空数组、单点、非有限值、形状不匹配、缺口、重复时间、折返、非等间隔、同名异源、精确频点、不同量纲与各自轴变换。无可靠样本就不显示可落点入口。不得用标签或数组截短补出匹配。
- [x] 时域由 `pg_canvas/cursor_sampling.py` 和现有原生查询提供真实记录，限定可见行与复合身份。FFT 上图用条目中的真实频点和显示变换，下图逐条使用 `_time_curve_owners` 的对应轴。注意 [预览绘制](../../../mf4_analyzer/ui/pg_canvas/line_canvas.py#L3766) 使用全段包络，不能直接把图元的 `getData()` 当作完整原始样本。追到当前预览绑定，验证来源、索引和数据修订，不能回落到上次计算的同名通道。
- [x] 比较局部查找和小数据穷举基准，验证屏幕最近样本及身份一致。单调轴复用索引限制 X 邻域，高密度采用有界候选及真实点复核。无法及时判定时放弃本次提示。检查首个悬停和稳态，不把 O(N) 准备成本转移到第一次鼠标移动。通过调用计数验证无全量扫描、无重复取数、无全图重建。

### 4.2 接入已有标注

- [x] 复用 `cards.py` 的 `_annotation_icon` 图形来源，按现有依赖方向由卡片提供，或复用相同底层主题图标。禁止画布反向导入卡片、模拟点击开关、新增标注模式或独立持久化结构。
- [x] 在时域 `AnnotationManager._add_remark` 内分离现有“已命中点 → 创建标注”步骤，让顶部点击和快捷确认复用。FFT 用 `PgLineCanvas._append_remark` 并携带现有 source、panel、plot、ViewBox 和单位。两者继续通过 [remarks.py](../../../mf4_analyzer/ui/pg_canvas/remarks.py#L153) 绘制。快捷提交校验原样本和身份，不重跑按坐标选点。验证普通标注的快照与原来兼容。
- [x] × 仅在时域和 FFT 的正式标签悬停时出现，分别按当前对象调用 `_remove_remark_by_index` 或 `_remove_remark`，提交时重新核对身份，不缓存可漂移的旧序号。沿用原有修订、拖动、右键、清空、截图和项目恢复机制。防止共享绘制组件波及热图及频响。
- [~] 运行 `test_pg_remarks.py`、`test_pg_timedomain_remarks.py`、`test_pg_line_canvas.py -k "remark or annotation"`、`test_chart_stack.py -k annotation`。在相同点分别通过两入口落标，比较实际渲染、坐标、单位、来源和保存重开。检查删除后不复活、重叠标注可精确删掉一条、截图保留正式标注且没有操作装饰。

### 4.3 交互仲裁与性能验收

- [x] 新增 `tests/ui/test_curve_hover_remark.py`。用可控计时和真实 Qt 鼠标事件覆盖规格 §2 时间阈值、快速扫过、沿曲线移动、斜向进入图标、停在按钮、反向退出、滚动后移入、按下拖出及双击。对照关闭开关，比较平移、框选、双击、右键、图例解锁拖动、A/B、Pin、已有标签和连续标注的结果。
- [x] 临时状态归画布，最多保留最新指针位置和一个当前命中。遵循 `_CanvasBackref` 的所有权声明。数据或绑定变化、切换、clear、失焦、销毁均取消定时器和旧手势。复用 ID 不能复用已退役目标。GUI 操作仅在主线程，悬停无需更改分析或画质状态。
- [x] 选跑 `test_cursor_sampling_single_entry.py`、`test_cursor_sampling.py`、`test_pinned_cursor_interaction.py`、`test_time_subplot_scroll_capture.py` 和 `test_fft_legend.py` 的相关节点。记录以相同轨迹快速扫过、停留、斜向点击和拖动 20 次的误标数，目标为 0。连续退出后不得残留计时器回调或浮窗。
- [~] 在同一机器用开关前后配对比较。记录首个查询、稳态查询与浮窗更新 p50/p95、绘制间隔、最长停顿和过期回放数。首版建议每组预热后至少 100 次有效查询，处理开销 p95 ≤ 8 ms，排除主动等待的 180 ms。拖动和滚动期间查询次数为 0，帧间隔 p95 相对关闭时增加不超过 10% 或 2 ms 中较大者。未达标先缩小查询与刷新成本，不能降低已有画质或放宽取点真实性。仍超预算则暂不默认开启并记录未达标平台。回退快捷入口时保留顶部标注原功能。

### 4.4 复评补充的强制反例

- [x] P1-01 测试分别在 180 ms 到点前、已显示和已按下按钮时切到单游标、双游标。覆盖未放 A、仅 A、A/B 完整、P 隐藏实时线、静默恢复和并排两侧不同模式。时域及 FFT 上下区的快捷计时器、查询、布局及标注写入增量为零，原生游标仍更新。恢复关后须新移动。
- [~] P1-02 分别测冷查询、热查询、百万点四曲线、掩码、回退时间轴、连续一万同时间记录与超密分段。记录候选和耗时上限、命中率、最长单次处理（目标 16 ms）及常驻对象数量。检查快速扫过零精确查询，拖动、滚动零查询，不能以全部放弃换取达标。
- [x] P1-03 与 P2-02 两入口复现同 X 不同 Y（0.5，80 不得恢复成 20），十万点预览选择包络外原始样本，覆盖重绘、快照、恢复和删除。检查自定义 X 和 WWT 单位及旧工程兼容性。
- [x] P1-04 按规格 §2 验证事件优先级，包括按下后移出、切换模式、释放、双击第二次落在已消失按钮处。监听预览来源、图表设置、平移和标注计数，检查没有穿透。
- [~] P2-03 验证浮层复用、局部刷新、捕获排除和窗格拆除前取消回调，包含旧引用仍存活和同一 ID 重用。分别记录离屏与原生平台证据。

### 4.5 已执行的性能复核

- [x] 首次 Windows VM 单条百万点出现过约 20 ms 停顿。给 [SampleBudget](../../../mf4_analyzer/ui/pg_canvas/cursor_sampling.py#L181) 和 [pick_sample](../../../mf4_analyzer/ui/pg_canvas/hover_sampling.py) 增加先小后大的屏幕圆盘查询，比较穷举结果并复测首个与稳态耗时。四条百万点回调 p95 在 Cocoa 为 0.280 ms，在 Windows VM 为 1.235 ms。保留默认开启。实际呈现帧间隔仍待实机验证。
- [x] [CurveHover](../../../mf4_analyzer/ui/pg_canvas/curve_hover.py) 在进入、定时器执行、图标按下和释放时检查有效工具。用 [交互测试](../../../tests/ui/test_curve_hover_remark.py) 和 Pin 测试覆盖切换、按下取消、快速扫过、双击、窗格退役、同一来源替换和临时层隐藏。
- [x] FFT 底图重建、Home 和标注恢复以当前原始数组为准。补对数 X/Y 的手动标注回归，避免用户原有工具在非线性坐标上丢失有效点。

## 5. 集成和交付

- [x] 每项同步 `mf4_analyzer/ui/hints.py`、`mf4_analyzer/ui/quickref.py` 的关联文案。检查 `mf4_analyzer/help/TraceLab-使用说明.html`、`mf4_analyzer/help/fft-guide.html` 与 `docs/analyzer/user-guide/user-guide.html` 中「全时段下只查看」等旧提示，说明数字随动、计算仍用全段及指定后才选段。运行 `tests/ui/test_hints.py`、`tests/ui/test_quickref.py`、`tests/test_help_content.py` 对应节点。
- [x] 按实际改动集中运行 `tests/ui/test_pg_canvas_backref_invariants.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。改样式时加 `tests/ui_kit/test_qss_border_shorthand.py`。涉及布局与刷新时复核 `test_pg_timedomain_canvas.py` 的 `TestViewRestoreSettlement`、`TestDiscreteSettle` 和绘制计时保护。不得放宽现有白名单或计时阈值。
- [~] 在 macOS Cocoa 前台与 Windows 源码窗口分别核对深浅主题、常规及高 DPI、窄窗和并排。用真实鼠标重复移入移出图例、读数到图标、标注到 ×、平移后切窗格。对比截图确认没有残边、裁字、遮挡或导出装饰。离屏、浏览器原型、Windows VM、实机和 Full/Lite 冻结包分别记证据，未做标未验证。
- [x] 记录执行时 HEAD、改动范围、通过及未通过节点和平台缺口，执行 `git diff --check`。按需在 `docs/analyzer/verify/` 记结果。只在稳定集成点且有跨边界理由时按仓库规则安排全量测试，避免重复长跑。
