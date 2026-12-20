# 第一波总结与独立复核

2026-12-20 · [计划](../plans/2026-12-20-architecture-wave-1-time-plot-plan.md) · [自动验证](../verify/2026-12-20-architecture-wave-1.md) · [第二波](../plans/2026-12-20-architecture-wave-2-import-project-plan.md)

**结论为需要修订。** 发现三项回归和一项可由正常导入触发的既有读数错误。保留 A1 导航、B0 工具和 B1 独立组装的收益，第一波不记验收通过。按用户决定启动第二波，文件导入决策、注册保护和来源匹配可独立验证。以下问题尚未修复，禁止用两版相等替代相关读数和继承行为的正确性证明。

## 影响与复现

1. **P1 · 计算后时间平移，缺口产生读数。** 原生时钟为 i/8 秒，i 为 0–8，值依次为 0、1、2、3、8、15、16、17、18，标记第 5 点无效。信号乘 2，再平移 0.125 秒。0.625 秒处画线为 NaN。原版显示无数据，A=0.625、B=0.75 时差值为空。修复后基线和候选的单游标及 Pin 显示 6，双游标差值为 12。时间复位、重复时间戳也可能给出歧义值。连续全有效对照的数值一致。[计算属性](../../../mf4_analyzer/ui/time_plot_data.py#L518)使[游标跳过原生质量查询](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L940)。未平移的计算通道原版已有该现象，本次扩大到平移后的通道。复验应同时约束计算属性、无实测圆环、记录有效性和分段边界。
2. **P1 · 既有 WWT 横轴误导。** 正常打开合成 record_only_clipped_initial_view 并接受布局，曲线横轴为 Symmetry X [Nm]，单游标显示秒，双游标 0.2 到 0.8 显示 ΔT=0.6 s、1/ΔT=1.67 Hz。角度记录也可触发。混合 X 切回时间，例外曲线仍保留不同物理 X。原版和候选均复现。[绑定归属](../../../mf4_analyzer/ui/wwt_view_import.py#L274)与[游标身份](../../../mf4_analyzer/ui/main_window/window.py#L4828)需分开核查。此证据修正了此前对 T8 实际影响的判断，未证明导入过程中存在半注册。
3. **P2 · 自定义 X 折返点重复统计。** 合成共享轴 MF4，X 从 0 升到 100 后降到 0，实测 Y 只在索引 99–101 为 0、100、0。双游标取 98–100，短路径合并为全程，均值应为 33.333，候选及 Pin 显示 50。[两段共享折返点](../../../mf4_analyzer/signal/custom_x_paths.py#L213)，[合并时丢失原始索引](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L2099)。原版也重复计数，但该例两端保持值恰好抵消偏差。应仅在合并统计时按原始行去重，保留升降分支各自统计。
4. **P2 · Windows 延迟新建 View 丢继承。** 启用继承，模拟 frozen Windows 策略，聚焦加号后连续发送 Space 和 Alt+2，或连续两次 Space，再排空事件。原版每个新页均关联 f0，候选第二页未关联，保存并读回工程仍为空。[创建时延迟继承](../../../mf4_analyzer/ui/main_window/_view_mixin.py#L1332)，[后续请求覆盖模板](../../../mf4_analyzer/ui/main_window/_state_holders.py#L208)。需区分激活、已创建页面的初始化和取消。未验证 Windows 实包触发概率。

## 其他未通过项

| 现象 | 影响判断 |
| --- | --- |
| T8 两个来源替换反例 | 只替换窗口登记会使导航仍取旧 Y。正式注册在信号阻断期间同时登记同一对象，未找到正常操作触发路径。第二波用 I6、I7 验证故障与迟到边界。 |
| 三项分析进度测试失败 | 原版和候选均被无效范围草稿确认弹窗阻断。仅在内存中为测试替身补时间轴并选择全段，两版各 3 项通过。原用例仍失败。 |
| FFT 时频图到阶次图 | 110 ms 门槛下，修复后基线 110.9、109.7 ms，候选 110.8、105.2 ms。两版均一过一败，可能短暂停顿，未证明稳定退化。 |
| 资源 | 7 轮末候选 RSS 高 41.93 MB，9 轮末高 13.21 MB。两版 9 轮在用堆都增长约 4.24 MB，销毁后约 73.48 MB，追踪的旧文件和数组均已释放。长期稳定性未验。 |
| P3 验证缺口 | [比较器](../../../scripts/probe_time_plot.py#L98)未覆盖绑定的 _input_indices，交换索引后伴随曲线对齐可能改变。未发现实物错配。[选测路由](../../../scripts/test_gate_routes.json#L169)独改编辑日志时漏选平移工程往返，独改横轴脚本时缺直接冒烟。 |

## 范围和证据

原版为 main 的 f3ff8e562d33，修复后基线 b0 的清单指纹前缀为 0167086b7190，B1 候选 wave1 为 33fd3d191751。复核时 1,591 个相关文件与候选一致。三名独立审查者与主代理对照原版和候选。前两项数值回归在 b0 已出现，B1 组装迁移未引入新的对应差异。原有 62 项和 11 个横轴场景对照一致，未覆盖上述交叉条件。第一波的 7 个 Cocoa 画面对照一致。复核采用合成数据和 Qt 离屏，未重新计时。证据目录为本地 `.state/architecture/w1/`，追加复现只在临时目录及内存执行。

补跑平移、导出、恢复及第一波定向用例，退出 0，22 passed，3.58 秒。未运行全局测试，未完成实际使用观察。以下命令使用项目虚拟环境。

```sh
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -B -m pytest -p no:cacheprovider -q --tb=short \
  tests/ui/test_project_session.py::test_time_shift_default_import_cursor_analysis_export_and_reopen \
  tests/ui/test_time_plot_sample_truth.py tests/ui/test_time_plot_axis_consistency.py \
  tests/ui/test_time_plot_data.py
```
