# 分析坐标轴键盘编辑 Plan

[Review](../reviews/2026-12-31-axis-keyboard-review.md) · [Spec](../specs/2026-12-31-axis-keyboard-spec.md) · 起点 19ff3a8d

1. **复现与冻结。** 主协调者先在真实窗口记录错误序列和 X/Y 写入时序。测试 agent 仅负责 tests/ui/test_axis_keyboard_integration.py，使用已有隔离 fixture、合成数据与 QTest，验证 A1–A3 和换页。先记录失败，防止只测 setValue 或无画布控件。若无法重现先检查结果绑定和焦点。
2. **实施。** 红灯确认后并行。控件 agent 仅负责 ui/inspector_sections/axis_card.py 及 tests/ui/test_inspector_axis_fold.py，按 S1–S3 在轴卡范围延迟键盘提交并验证 A4。主协调者负责 _helpers.py 的投影和精度、tests/ui/test_heatmap_color_projection.py，以及 hints.py、quickref.py。优先利用既有 owner 和控件，不改公共类。收益是消除中间值重绘及手动舍入。风险为遗漏失焦、同值重复投影或新目标不刷新，按 S4–S5 检查。
3. **独立集成复核。** 主协调者检查各方差异、运行 A1–A5。先跑新增用例和 test_heatmap_color_projection、test_inspector_axis_fold，再跑 test_heatmap_color_state_integration、test_preset_axis_preservation、test_analysis_view_capture_gate、test_no_lambda_signal_connections、相关 Batch/提示用例。若涉及切页、焦点或保存逻辑加 test_multisource_operations。离屏及可用的 Cocoa 实测输入框几何和图像 levels。检查文档链接、改动范围及 git diff --check。Windows 包需单列。无需全量。
4. **停线与回退。** 任一串 View、手动值漂移、旧图错用或草稿覆盖新目标均需先修复并重跑对应门禁，禁止放宽旧测试。各项按上述文件独立检查，回退仅撤本次对应改动，保留其他工作。完成后记录实际结果及未验项，不提交或发布。

集成复核补充。主协调者将窗格和来源随投影传递，避免等值不同目标继承草稿。Cocoa 实测阶次框内宽 45 px，0.123456 需要 51 px。按 S6 局部调整 inspector/panel.qss 和色阶提示，检查原生样式截图、轴卡布局及 QSS 边界，不能改公共数字控件。

## 执行记录

2026-12-31 完成两位 agent 的主窗口用例、轴卡提交时机和主协调者的精度、回填、提示及集成复核。产品实现阶段已完成，周边检查有两项基线失败。未改数据格式、数值计算、公共控件或 Batch 行为。未提交或发布。

| 检查 | 结果 |
|---|---|
| A1–A3 | 修复前首个 0 即回填旧值，两个主窗口用例失败。修复后 test_axis_keyboard_integration.py 的 10 项在离屏及 macOS Cocoa 分别通过。缓存重绘、粘贴与滚轮另用两页离屏探针确认，粘贴后不提交，回车生效，滚轮即时更新。 |
| A4 与样式 | 修复前 6 个 X/Y 逐键用例失败。最终离屏主窗口、色阶投影和协调、轴卡、速查及 QSS 边界共 234 passed，31.27 s，包含上述离屏 10 项。 |
| A5 | 多来源默认 20 项离屏回放通过，73.47 s。色阶集成、预设、捕获边界、状态归属、导入、信号、提示、速查和相关 Batch 组合检查 220 passed、2 failed，46.86 s。各组有重复，不累加。两项失败见 Review。 |
| Cocoa | 最终 10 passed，8.59 s。另用 Fusion 和实际项目样式加载两页 MainWindow，1230×790 窗口内阶次和时频上限框为 63×32、68×32，编辑区域宽 55、60 px。草稿 0. 期间图上限仍为 0.12，回车后 0.123456 全部可见。阶次下限 -0.012345 在此宽度不能完全铺开，可悬停核对。 |
| 未验 | Windows Full/Lite 打包程序、客户实际工程和全量测试。测试中有既有 pyqtgraph 的 NumPy 弃用警告。 |
