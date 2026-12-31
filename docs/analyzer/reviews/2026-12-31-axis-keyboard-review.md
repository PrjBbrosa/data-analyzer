# 坐标轴手动输入全局审查

基线为 main 19ff3a8d，v8.7.3。行号对应修复前版本。审查覆盖桌面分析器坐标范围和色阶入口、数值控件共享范围、焦点与保存链。逐键探针使用项目 Qt 5.15.14 离屏 MainWindow、测试 CSV 和绑定缓存的合成矩阵。未据此推定 Windows 包表现。

## 发现

1. **P1 手动色阶会写入用户没输入的值。** `ui/inspector_sections/contextual_order.py:415`、`contextual_fft_time.py:451` 按 valueChanged 发送显示参数。`ui/main_window/_analysis_mixin.py:1880–1891` 拒绝上下限相等的中间值，但返回原 View，2235–2239 仍然重绘。`ui/heatmap_color_coordinator.py:235–238` 将旧值送回焦点编辑器。Linear 手动 0–0.12，全选上限键入 0.05，第一个 0 后旧值立即回填，后面依次出现 0.12、0.012、0.0512。末尾退格两次再键入 05 得到 0.051。两页的 View 和图像 levels 都错，影响后续保存。清空后直接回车恢复旧值属于空输入回退，要与打字过程中恢复旧值分开处理。
2. **P1 正常范围也会丢精度。** `ui/inspector_sections/_helpers.py:47–50,134–151` 对所有有效窗口按跨度舍入，再 setValue。两页从同一范围键入上限 0.123456 最后得到 0.1236，输入下限 -0.012345 最后得到 -0.0123。每键重绘会截短文本，回车还可能把短显示作为新请求。仅延后提交仍可能把 0.123456 显示成 0.1235。
3. **P2 X/Y 边界逐键改写 View。** `ui/inspector_sections/contextual_fft.py:697–700` 与上述两页共用相同信号模式。`ui/main_window/_analysis_mixin.py:2226–2239` 也会清理变化轴的视口。时频、阶次手动上限键入 0.25，View 依次收到 0、0.2、0.25，无色阶式旧值回填。频谱为同路径静态判断，补控件回归。修复只调整键盘提交时机，保留最终 X/Y 校验与特殊值语义。
4. **P2 测试缺口。** `tests/ui/test_heatmap_color_projection.py:32–46` 单控件输入未连接主窗口的拒绝、重绘和回填。`tests/ui/test_heatmap_color_state_integration.py:254–273` 直接 setValue 跳过了键入过程。需在有结果的真实窗口逐键比较草稿、View 和色条，并检查重复回车、失焦。

## 横向检查

以下为源代码追踪。路径相对 mf4_analyzer。未标为复现的入口不作动态通过声明。

| 入口 | 处理边界及结论 |
|---|---|
| 时域与分析共享时间范围 | ui/inspector_sections/persistent_top.py:1028–1044,1135–1182 有独立原始文本、版本和 flush，保留。时间对齐 time_align.py:49、dB 参考 widgets/db_reference.py:116 已延迟键盘提交。 |
| 频响、图表选项、右键范围 | 频响不建上述轴卡。ui/dialogs/chart_options.py:87–178,282–298 保存原始数与编辑文本，应用时读取。ui/pg_canvas/context_menu.py:751–755 按编辑结束和焦点处理。无上述热图回填链。 |
| Batch | ui/drawers/batch/output_panel.py:443,529–533 共用建行函数，发 changed 和摘要，无热图协调器。不能无条件改建行函数和通用 CompactDoubleSpinBox。 |
| 刻度密度、样式及计算参数 | ui/chart_stack/toolbar.py:103–166、ui/drawers/batch/render_style_popover.py:136–142 为整数滑块同步。窗长、阶次计算上限、采样率、滤波、重叠率有各自事件。均非本次范围编辑，不全局禁用跟踪。 |
| 换页、保存和锁定 | ui/main_window/_analysis_mixin.py:183–206,1742–1760、_project_io_mixin.py:1040–1052 已在旧归属下结束编辑。ui/heatmap_color_coordinator.py:306–367 负责合法性、覆盖和锁定，ui/analysis_view_bridge.py:50–62 保护未编辑原值。需防止同一画面的重复投影吃掉草稿以及旧草稿串入新目标。 |

后续见 [Spec](../specs/2026-12-31-axis-keyboard-spec.md) 和 [Plan](../plans/2026-12-31-axis-keyboard-plan.md)。

## 集成后的复核

已按 S1–S6 实施。时频、阶次键盘回归的离屏与 Cocoa 结果见 [Plan 执行记录](../plans/2026-12-31-axis-keyboard-plan.md#执行记录)。同一目标重绘的重复 setValue 也会清掉草稿，因此仅同窗格、同来源、同范围的编辑可继续保留。不同绑定即使上下限碰巧相等，也会用新值重置。窄栏可悬停色阶框查看未裁切的编辑器数值。

**既有边界失败，单独保留。** tests/ui/test_heatmap_color_state_integration.py:610 在 fft_time、order 均要求复制图和预览图逐像素相等。改动后以及从 19ff3a8d 单独导出的源码均在这里失败。ui/main_window/ultraview_coordinator.py:523–537 走 export_image，ultraview_capture_coordinator.py:2220–2251 允许对当前图高清重绘。实测复制图为 1038×1384、预览为 519×692，额外执行该测试的 unchanged()，图像 levels、色条、切片范围、焦点、归属和矩阵均保持不变。此次未改复制功能或放宽断言。后续应按高清导出合同独立核对图像内容与尺寸。
