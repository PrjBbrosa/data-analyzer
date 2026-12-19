# 分析面板布局与频谱预览选时实施计划

2026-12-20 · 基线 `e7187d82` · [交互及验收规格](../specs/2026-12-20-analysis-inspector-layout-and-fft-preview-spec.md)

## 0. 基线与分工

协调者负责共享行为、文案、跨模块验收与本文件结果记录。三个 agent 互不覆盖文件，按规格先复现再改动。保留并行的频响图例和帮助文档变更，排除本地测量文件。仅局部验证，不做全量基线。

- [x] 记录旧规则的信号和消费链。Windows 200% 下分别复现 Fs 膨胀、双输出裁切、开始标签消失，记录在规格 §1。
- [x] 明确联动仅适用于已启用指定范围的底部 X 用户操作。全时段、恢复和 Y 操作维持查看行为。

## 1. 并行实施

### A · 频谱预览与时间请求

- [x] 负责 main_window/window.py、必要的 _analysis_mixin.py、pg_canvas/line_canvas.py 与相应测试。先改旧的已启用范围断言，保留全时段防误触测试。
- [x] 复用已存在的分析时间提交、焦点归属与结果过期路径。覆盖 Ctrl 缩放、水平拖动、框选、纯 Y、重复范围、非焦点、编辑冲突、恢复与下一次计算，禁止自动计算或刷新预览。
- [x] 聚焦 test_pg_line_canvas.py、test_analysis_multiview_integration.py、test_analysis_time_range_intent.py、test_time_range_analysis_segment.py、test_inspector.py 的相关用例。记录红绿结果。

### B · 当前页高度与 Fs

- [x] 负责 ui/inspector.py、inspector_sections/heatmap_multi_menu.py、contextual_fft_time.py、contextual_order.py，测试限 test_inspector_first_show_layout.py、test_heatmap_selection_preview.py 或独立新文件。
- [x] 构造频响长状态后切时频和阶次，测量内容高度、外层滚动上限、Fs 行及标签中心。覆盖 1、3、超过 3 个通道和从多选切回单选。验证现有切页首帧、折叠和时域切回。
- [x] 消除隐藏页对布局的影响，限制 Fs 行按自然高度占位。保留内部预览滚动和外层真实溢出的可达性。运行上述两组测试。

### C · 频响与共享时间表单

- [x] 负责 inspector_sections/contextual_frf.py、persistent_top.py，必要时仅新增本地辅助控件。使用 test_time_range_segment_control.py、test_frf_time_range_surface.py 或独立新测试。避开并行修改中的 test_frf_overlay_window.py。
- [x] 用起止 0.011594889 和 38.8819634、允许上限 95.54797681 复现。单输出、短名双输出、长名双输出、八输出及回切，检查真实子控件是否完整落入宿主、开始标签宽度、数量和提示。
- [x] 五页重挂，验证只读与编辑、长小数和负数、单端提交、无效输入及完整值。运行共享时间、频响相关测试。保留时间精度与现有选择逻辑。

## 2. 协调与验收

- [x] 更新 hints.py、quickref.py、主帮助、FFT 指南和用户指南内相关段落，查找旧口径并核对帮助契约。保留同时编辑的频响内容。
- [x] 合并检查各组差异，验证切页与时间编辑协作。按改动选择状态归属、信号连接、导入边界和画布边界测试，工作区执行 `git diff --check`，新文档单独查引用和空白。
- [x] Windows 11 Qt Windows 平台在 200% 下重跑基线场景，检查真实渲染和几何，再用常规缩放抽查。原生 macOS 或离屏结果分开报告。检查实际滚动范围和卡片，禁止只靠 sizeHint 或标签文字判断。
- [x] 记录通过、未验证和并行改动。运行环境为项目虚拟环境，临时探针放 .state/。本次不构建 EXE，不提交或推送。

## 3. 验证记录

### 3.1 实施结果

- A 组在原有分析时间提交路径写入焦点窗格。画布比较用户操作前后的 X 范围，先还原到物理秒。对比时左右画布可能都使用窗格编号 0，因此还核对实际信号发送者。预览刷新也改由当前 View 和窗格定位，避免右侧启用范围却更新左侧。
- B 组在 QWidgetItem 按宽度求高时直接查询当前页，Fs 使用现有的定高字段容器。两个页面无需单独改动，也无需把空白挪到底部。
- C 组以字体测量值给已选数量预留位置，频响单选、多选占同样的行高。时间输入的最小宽度不再挤占标签。失焦长值仅在绘制时缩写，完整值保留给提示、编辑和复制。
- 本轮问题复现基线为 `e7187d82`。实施期间工作区 HEAD 由其他任务推进至 `c727bcc9`，包含独立的频响图例和文档改动。本次验证基于该版本及当前局部修改。

### 3.2 聚焦测试

各组有交叉用例，以下数字按运行记录列出，不累加。

| 组别 | 修改前 | 修改后 |
| --- | --- | --- |
| A · 频谱联动 | 4 失败，2 通过 | 112 通过。含手动 X 变化、越界确认、分屏/对比、手工草稿和下一次计算 |
| B · 当前页和 Fs | 时频、阶次两项失败 | 18 通过，另在 Cocoa 原生 Qt 下运行隐藏长页测试 2 项通过 |
| C · 时间控件与频响 | 摘要宽 211 超出 180，开始标签 0 低于 27 | 46 通过。含输出切换、五页重挂、长数值、编辑复制与精度 |
| 提示和帮助 | 旧文案指向仅查看 | 8 通过。最终精简提示后两项提示测试再次通过 |
| 边界和集成 | 首轮 29 通过，2 项信号连接计数要求下调 | 移除两处 lambda 后将允许总数从 105 收紧至 103。两项均在集成组通过，集成组共 22 通过 |

边界覆盖主窗口状态归属、UI 导入、画布回引、QSS 圆角和真实画布绘制定时器。测试中 pyqtgraph 产生 NumPy 弃用警告，未出现上述场景的测试失败。可从以下命令复跑关键交互。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q \
  tests/ui/test_analysis_multiview_integration.py::test_fft_time_preview_drag_updates_analysis_time_range \
  tests/ui/test_analysis_multiview_integration.py::test_fft_preview_keeps_out_of_bounds_for_explicit_confirmation \
  tests/ui/test_analysis_multiview_integration.py::test_fft_preview_wheel_only_commits_focused_canvas \
  tests/ui/test_pg_line_canvas.py::test_time_preview_emits_only_changed_manual_x_in_seconds \
  tests/ui/test_analysis_time_range_intent.py::test_fft_preview_protects_manual_edits_and_restore \
  tests/ui/test_heatmap_selection_preview.py::test_hidden_frf_does_not_stretch_fs_or_outer_scroll \
  tests/ui/test_analysis_range_layout.py
```

### 3.3 原生 Qt 控件探针

使用应用的 Fusion、字体、主题和提示代理，右栏 288 × 780。测量真实控件并检查抓图。切换顺序为单输出、短名双输出、长名双输出、八输出、单输出。再构造频响长状态，分别切到时频和阶次，依次选 1、3、8、1 个通道。

| 平台 | 频响分析时间按钮顶端 Y | 两行宿主高度 | 开始标签宽度 | 时频 / 阶次 Fs 高度 | 三通道外层滚动上限，实测等于当前页所需 |
| --- | --- | --- | --- | --- | --- |
| Windows 11 虚拟机，200% 浅色 | 224，五次相同 | 32 / 32 | 27 | 32 / 32 | 10 / 176 |
| Windows 11 虚拟机，100% 深色 | 226，五次相同 | 32 / 32 | 27 | 32 / 32 | 16 / 183 |
| macOS Cocoa，2× 浅色 | 226，五次相同 | 32 / 32 | 28 | 32 / 32 | 18 / 185 |

Windows 200% 主窗口还使用 5 个 100 Hz 合成通道，在实际绘图区发送 Qt 滚轮事件。全时段下底图缩放后右栏维持原值。选择指定范围并计算后，上方 Ctrl 缩放、底部 Shift 缩放均未改时间。底部 Ctrl 缩放后，预览、右栏、窗格三处一致，约为 2.80918 至 63.07700 秒，旧结果标记过期。再次计算读取完全相同的浮点端点并清除过期标记。切回全时段后未重新启用指定范围。

这些是源码控件和合成输入验证。未运行完整测试套件，未在用户物理机、原始测量文件、前台完整应用或新打包的 Windows Full/Lite 上验收。
