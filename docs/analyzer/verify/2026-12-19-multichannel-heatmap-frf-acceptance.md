# 多通道热图与频响多输出验收记录

2026-12-19 · 分支 `feat/multichannel-heatmap-frf` · 源码基线 `30924546` · 全量、真实 MF4 与资源探针采样 `97af3fde`；Cocoa 截图与最终聚焦采样 `b9ae47a8`（其间是四个修复提交，见「验收中发现并修复」） · [规格](../specs/2026-12-18-multichannel-heatmap-views-and-frf-overlay-spec.md) · [计划](../plans/2026-12-18-multichannel-heatmap-views-and-frf-overlay-plan.md)

**结论：A1～A6、A8～A10 在本机通过；A7 部分通过，macOS Cocoa 已验、Windows Full/Lite 新包未验。全量在 `97af3fde` 上有 28 条失败：本分支引入的 2 条已修，其余 26 条在基线上同样能复现。修复之后没有再跑全量，只有聚焦验证。** 证据都在 `.state/multichannel/t9/`（本地，不入库）。

## 环境

- macOS（Darwin 27.4），Python 3.12.16，PyQt5 / Qt 5.15，pyqtgraph 0.14.0，pytest 9.2.0 + pytest-qt 4.5.0。解释器为主仓库 `.venv`（worktree 内无 venv）。
- 离屏运行统一前缀 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.`；Cocoa 探针用 `QT_QPA_PLATFORM=cocoa`，窗口已映射（`isExposed`），DPR 2.0。
- 所有探针用独立 QSettings（与 `tests/ui/conftest.py` 的隔离同法），不读写本机偏好。
- 真实数据只读：`testdoc/0930_P166_LHD_SCU3_整车测试数据/` 下两份 EPS 整车 MF4（13 个信号、单栅格约 100 Hz、相对时间抖动 0.48，按平均采样率分析）。

## A1～A10 映射

| 编号 | 结论 | 证据 |
| --- | --- | --- |
| A1 三目标、同名异源、对比窗格发起 | 通过（离屏） | `test_heatmap_multichannel_views.py::test_a1_three_targets_from_right_comparison_pane`；Cocoa 下三张新 View 截图 `cocoa/*-heatmap-view{1,2,3}.png` |
| A2 容量、取消、提交时来源变化 | 通过（离屏） | `::test_a2_capacity_cancel_and_changed_source_create_nothing`、`test_heatmap_multichannel_entry.py::test_capacity_refusal_is_shown_in_the_picker` |
| A3 跨采样率、跨来源 RPM、手动 RPM | 通过（离屏 + 真实 MF4） | `::test_order_targets_use_each_signals_own_fs_and_speed_alignment`、`::test_order_manual_rpm_targets_need_no_channel`、`::test_order_short_speed_fails_only_the_uncovered_target`；真实 MF4 阶次两目标与单算逐值相等（见下） |
| A4 计算已有 View、重排、切页、关闭 | 通过（离屏 + 真实 MF4） | `::test_a4_recompute_existing_uses_each_views_own_intent`、`::test_a4_closing_a_queued_target_has_no_late_effects`；真实 MF4 再算 3 项全命中、零派发 |
| A5 FRF 一入三出、缓存、乱序、失败、重试 | 通过（离屏 + 真实 MF4） | `test_frf_multichannel.py`（10 条，含选择顺序逐值、乱序合并、队首失败、零成功保留旧组、增量只算新对）、`test_frf_overlay_window.py::test_a_failed_pair_is_status_only_and_keeps_the_others_colors`；真实 MF4 三对与单算逐值相等，再算全命中 |
| A6 单位冲突/未知、网格、无效频段、游标 | 通过（离屏） | `test_frf_unit_gate.py`（8 条，计算入口强制）、`test_frf_overlay.py` 读数组（各对自身网格、`nearest_valid_index` 不跨无效点、隐藏对不读） |
| A7 图例、焦点、A/B、Pin、标注、复制、总览、换肤 | 部分：离屏通过、Cocoa 通过、Windows 未验证 | `test_frf_overlay.py`、`test_frf_overlay_window.py`、`test_frf_overlay_ultraview.py`；Cocoa 两套主题 × 两种窗口尺寸（见下）；Windows Full/Lite **待用户 Windows 实测** |
| A8 全命中、全失败、部分取消、迟到、关窗 | 通过（离屏） | `::test_a8_cancel_settles_every_target_once_and_keeps_finished_results`、`::test_a8_all_cache_hits_settle_without_a_progress_bar`、`::test_source_invalidated_mid_run_marks_only_its_target_stale`、`test_frf_multichannel.py::test_zero_successes_keep_the_previous_group_marked_stale`；A10 取消探针计数守恒 |
| A9 旧工程、新格式、缺源、原子保存、零任务重开 | 通过（离屏） | `test_multichannel_project_roundtrip.py`（真实 `open_project`，计算入口与三类分析器调用全为零，显式计算后与第一会话逐值相等，二次打开仍零计算；删除转速文件只丢 RPM 引用）、`test_frf_project_compat_prompt.py`（格式 9 保存前提示，默认取消）、`test_frf_output_sources.py`（旧读者拒绝、迁移、原子写） |
| A10 大矩阵、低预算、取消释放 | 通过（离屏） | `::test_a10_budget_refusal_fails_one_order_target_before_allocation`、`test_analysis_admission_wiring.py`；资源探针见下 |

## 数值与归属（真实 MF4）

脚本 `.state/multichannel/t9/probe_real_mf4.py <mf4> <out.json>`，走真实导入子进程、`_heatmap_multi.submit_new`、`compute_targets`、`do_frf`，与生产单算构建器（`_build_fft_time_job` / `_build_order_job` / `_build_frf_candidate`）逐值比较。两份文件各 20 项检查全部通过，退出码 0，报告 `real_mf4_1b11b2.json`、`real_mf4_a8dcde.json`。

- 时频：扭杆扭矩、电机扭矩、助力扭矩三目标新建 3 个 View，幅值/时间/频率 `array_equal`，最大差 0；再点「计算已有 View」3 项全命中，`submit_batch` 零调用，View 数不变。
- 阶次：扭杆扭矩、电机扭矩，转速通道 `nApplI_RotorSpeed`（1/min），两目标均 computed，与单算逐值相等。
- 频响：输入扭杆扭矩，输出电机/助力/限幅电机扭矩（同为 Nm，无单位问题）。绑定顺序等于选择顺序；频率、传递函数、相干性逐值相等。有效事实除 `time_axis.applied_at`（计算时刻的挂钟戳，单算与批量必然不同）外全等。再按计算全命中、零派发。三对曲线都画出，`spectrogram_resources.in_flight_bytes()` 结束为 0。

## 资源与响应（A10）

脚本 `.state/multichannel/t9/probe_a10.py <mode> <out.json>`，每个场景独立进程。8 kHz × 120 s 单源 N 个通道，NFFT 2048、50% 重叠；UI 探针为 16 ms 定时器。

| 场景 | 首项 | 总时长 | 计数 | 在途预留峰值 | 结束预留 | UI 最大间隔 | ru_maxrss 前→后 |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| 1 项 | 61 ms | 63 ms | 1 computed | 26.4 MiB | 0 | 28 ms | 254→262 MiB |
| 4 项 | 60 ms | 156 ms | 4 computed | 26.4 MiB | 0 | 27 ms | 299→318 MiB |
| 8 项 | 60 ms | 280 ms | 8 computed | 26.4 MiB | 0 | 28 ms | 359→393 MiB |
| 8 项，首项后取消 | 60 ms | 62 ms | 1 computed / 7 cancelled | 26.4 MiB | 0 | 26 ms | 359→367 MiB |
| 低预算（系统可用 300 MiB） | 59 ms | 148 ms | 3 computed / 1 skipped | 26.4 MiB | 0 | 26 ms | 893→909 MiB |

- 在途预留峰值与 N 无关，等于单项峰值：同区同时只执行一个重任务。结束预留全部归零，进度令牌清空。
- RSS 增量与已绑定结果相当（8 项绑定幅值共 30 MiB，RSS +35 MiB），属于绑定缓存，不是泄漏。取消后只保留已完成那一项。
- 低预算：1200 s 长源目标在分配前被拒（原因「预计 37.53 MiB，当前幅值额度 0.00 MiB…请释放内存或调整窗长」），其余三项正常完成。低预算场景基线 RSS 较高是因为探针额外构造了 1200 s 长源。
- 后台批量不构建热图画布（新建控件数 0）。

## macOS Cocoa 真机

脚本 `.state/multichannel/t9/probe_cocoa.py <out_dir>`，非 cocoa 平台拒绝运行（退出码 2）。浅色与 Graphite 两套主题各跑两种尺寸，DPR 2.0，窗口均已映射，退出码均为 0，期间没有并行跑测试。窄窗请求 1024×680，应用最小宽度把它限制为 **1100×680**，所以没有 1024 宽的真实读数；截图文件名仍写请求尺寸。截图 36 张与 `report-*.json` 在 `.state/multichannel/t9/cocoa/`。

| 测量 | 1440×900 | 1100×680 |
| --- | --- | --- |
| 热图单帧重绘中位数（3 张新 View） | 7.1～9.7 ms | 4.4～5.4 ms |
| 频响三联图首帧 | 25.4～25.5 ms | 13.0～13.1 ms |
| 频响稳定后重绘中位数 | 23.6～24.8 ms | 14.8 ms |
| 三个输出时图例直接可见 | 3 个 | 1 个 + 「全部输出 · 另 2」 |

- 布局矩形：图例在画布内、不压绘图区，图例项互不重叠，四次运行都满足。
- 人工看图是抽看，没有逐张看完 36 张：三输出、八输出、隐藏与切换当前输出、「全部输出」菜单、复制图片、新热图和 12 个标签各看了一到四种主题与尺寸组合，其中部分是修复前后两轮的同名截图。八个输出的菜单圆点在两套主题下都能区分，曲线画笔颜色与配色一一对应（`report-*.json` 的 `frf8.colors`）。八输出截图的幅值图只看得到五条，另三条因沿用旧纵轴范围落在画面外，见剩余风险第 3 条。布局脚本没查出的两处问题由看图发现并修复，见下一节。
- 隐藏 `resp_delay`、把当前输出设为 `resp_half` 后没有触发计算。
- 探针把数据直接登记进 `win.files`，绕过文件面板，所以截图左侧显示「尚未加入文件」、频响分析时间为 0，不是产品状态。
- 测试信号是纯增益，相位恒为 0，相位轴缩到 ±2e-15，看上去像噪声。基线 `30924546` 的单对频响同样如此（`axis-range/phase-*.txt`）。

## 验收中发现并修复

| 提交 | 来源 | 处理 |
| --- | --- | --- |
| `3af912b9` | 全量红：缓存键绑定护栏 | T1 抽出的 `cot_output_orders(params)` 让 `compute` 源码不再出现 `params.order_res`。改为传标量，护栏未动；本分支自己的估算用例跟着改了一处调用写法 |
| `085a3b96` | 全量红：颜色字面量棘轮 | 配色改取现有响应色与 View 色板，棘轮与白名单未动。前五对颜色不变，第六至八对换色；新增八对颜色随主题切换的用例 |
| `069500ff` | 看图 | 图例项原来写「输出/输入」，窄窗口全省略成同一种形状。改为只写输出名，完整名在悬停提示和菜单里 |
| `b9ae47a8` | 看图 | 选八个输出时，Inspector 摘要撑破卡片，「已选 8」和时间控件被裁。改为约一行名称加「等 · 已选 N」 |

## 测试

聚焦集合：`scripts/select_test_gate.py` 按基线 `30924546` 以来的改动选出 owner 用例，再补 T8 集成五件、FRF/热图/工程/游标邻近用例与全部机械护栏，共 147 个文件。经 `scripts/run_test_gate.py` 运行：**4629 passed / 3 skipped / 1 deselected，13 min 42 s，PASS**。证据 `.state/multichannel/t9/test-runs/20261218T210407-pid38791/`，节点清单 `focused_nodes.txt`。

结构护栏（状态所有权、UI 分层、lambda 棘轮、QSS 简写与子控件覆盖、画布 backref、signal 无 GUI、原生惰性导入、批渲染边界、打包导入、菜单按钮工厂、启动导入边界）：66 passed / 1 skipped。新增 8 个模块全部由已登记的模块静态导入（`frf_coordinator`、`frf_canvas`、`contextual_*`、`_frf_mixin`、`window.py` 的函数内导入），PyInstaller 能沿导入图找到，不需要追加 hidden-import。

修复后的最终聚焦（`b9ae47a8`）：101 个文件，**3150 passed / 3 skipped / 1 deselected，4 min 52 s，PASS**，前后快照一致。证据 `.state/multichannel/t9/final-runs/20261219T011219-pid57736/`，节点清单 `final_nodes.txt`。

### 全量（`97af3fde`）

命令 `scripts/run_test_gate.py --full-suite --soft-timeout-seconds 5400 --hard-timeout-seconds 7200`，两个全新进程串行，前后 HEAD 与工作区状态一致。证据 `.state/multichannel/t9/full-runs/20261218T212507-pid42804/`。

| 阶段 | 命令 | 时长 | 结果 |
| --- | --- | ---: | --- |
| 主体 | `-m pytest --ignore=tests/acquisition_ui` | 63 min 12 s | 28 failed / 16962 passed / 113 skipped / 4 deselected / 2 errors |
| 采集界面 | `-m pytest tests/acquisition_ui` | 43 s | 373 passed / 2 skipped |

2 个 error 是其中两条失败用例的 teardown 连带。第一次尝试因 worktree 缺 `.state/extension-manager-tuf` 在收集阶段中断，记 UNVERIFIED，补了指向主仓库的链接后重跑才是上表。28 条失败的归属：

| 归属 | 条数 | 依据 |
| --- | ---: | --- |
| 本分支引入，已修 | 2 | `test_cot_consumed_fields_are_actually_read_by_compute`、`test_python_color_literals_may_only_shrink`，修复后均通过 |
| 既有，基线单跑同样红 | 23 | `test_diagnostics` 1，`ui/` 下 `test_appearance_settings` 1、`test_channel_widget` 1、`test_chart_card_construction` 4、`test_chart_stack` 1、`test_drawers` 4、`test_hint_nudges` 1、`test_main_window_overlay_risk` 3，`ui_kit/` 下 `test_qss_duplicate_selectors` 1、`test_qss_scope` 4、`test_theme_hot_switch` 2（`base_rerun.txt`） |
| 既有，顺序污染 | 3 | `ui/test_quickref_theme.py` 2、`ui/test_tick_density_sliders.py` 1。单跑两边都绿；基线上先跑 `tests/test_startup_splash_child.py` 即得到同样 3 条失败（`order-dep/`）。机制是 `configure_high_dpi` 写入的环境变量漏进后续子进程用例 |

主仓库最近一次全量（`20261214T072550`，`90b4cc8b`）早于这三个用例文件，不能作对照，所以顺序污染的归属依据是上面的基线复现，而不是基线全量。

## 剩余风险与需要用户验证

1. Windows Full / Lite 新包：本机做不了，**待用户 Windows 实测**。重点看多通道计算菜单、图例在 Windows DPI 下的截断、格式 9 保存提示的按钮宽度。
2. 修复提交只有聚焦验证，没有重跑全量。
3. 同一窗格改了输出再重算，纵轴沿用上次范围，新曲线可能落在画面外。例如先算 −6 dB 的一对，再加一条 +26 dB 的输出，后者不可见，按主页键复位才看得到。基线单对频响也是这样（`axis-range/range-*.txt`），多输出更容易碰到。**已于 2026-12-19 按用户决定改为自动适配，见「改输出后自动适配纵轴」。**
4. 窄窗口仍只直接露出一个图例项，较长的名称会省略（如 `Housing_Acc_0` 显示为「Ho…_0」），其余在「全部输出」菜单里。
5. 分析时间「结束」显示未取整的值，窄栏里末位被裁，来源见下一节。属既有行为，本次未改。
6. 真实鼠标操作（拖拽重排、右键、拖游标）和高 DPI 外接屏没有在 Cocoa 下逐项操作，只由离屏用例覆盖。

## 「结束」字段未取整的来源

`mf4_analyzer/ui/inspector_sections/persistent_top.py` 的开始/结束框 `setDecimals(12)`（注释说明为与 `DISPLAY_ENDPOINT_TOL` 对齐），`ui/widgets/compact_spinbox.py:CompactDoubleSpinBox.textFromValue` 按 12 位格式化后只去掉末尾的 0。全时段的结束值是最后一个采样时刻 `(n-1)/fs`：4096 Hz × 12 s 得 `11.999755859375`，显示为 `11.999755859`；1024 Hz × 8 s 得 `7.999023437…`。12 位精度来自 `da2e9e87`（2026-10-05，「preserve time range precision」），早于基线 `30924546`，本分支未改这两个文件。属既有行为，不是本分支引入。

## 回退

按计划 T9 回退条款：热图可关闭「多通道计算」入口，已建 View 是普通单图 View；频响出现问题时停止多选提交，保留格式 9 读取和无损保存，不把多输出截成一对。

## 合并前复核补记

- 复核发现：阶次从加速度模板新建扭矩 View 时，Inspector 的自动 dB 参考照抄模板（1.0197e-7），图和色标按各自信号取值，一直正确。已改为规划时逐通道解析，手动参考仍原样复制。
- 看守：`tests/ui/test_heatmap_multichannel_views.py::test_order_targets_show_their_own_auto_db_reference`，修前 auto 分支红、修后绿。
- 修后离屏聚焦用例（本分支新增与改动的测试文件 + 护栏）487 passed。此提交同样未重跑全量。

## 改输出后自动适配纵轴

用户 2026-12-19 决定。规则：

- 已应用结果的输出集合变了（增、减或替换），幅值和相位重新适配，相干性仍为 0～1，频率范围保留。
- 同一组输出重算保留手动缩放，只调整输出顺序也算同一组。
- 上次失败、这次成功的输出算新增，会重新适配。
- 只改选择、尚未计算时，画面不动。
- 打开工程后首次计算沿用保存的范围。若计算前先改了输出，则重新适配。

看守：`tests/ui/test_frf_output_change_refit.py`，12 条，修前 8 条红（其余 4 条是保留缩放的对照），修后全绿。只换输入、不换输出时仍沿用旧纵轴，不在本次决定范围内。
