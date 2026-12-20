# TraceLab 桌面分析器维护导航

从用户动作找入口。下表中的方法名在同栏链接指向的文件内查找，测试路径相对 [tests/](../../tests/)。排查同名通道时先记录逻辑来源与通道的组合键，再核对当前窗格实际展示的 View 对象。文件路径、显示名和标签下标都不足以确认归属。

## 从操作到负责模块

| 用户动作和入口 | 关键决策与状态归属 | 失败反馈 | 最小测试与 Windows 打包引用 |
| --- | --- | --- | --- |
| 勾选时域通道或点击绘图 → [window.py](../../mf4_analyzer/ui/main_window/window.py) 的 `_ch_changed` 或 `plot_time` | 勾选先由 [_view_mixin.py](../../mf4_analyzer/ui/main_window/_view_mixin.py) 的 `_capture_time_view` 写回焦点 View。两路汇入 `_plot_time_on_canvas` → `_build_time_plot_data` → [组装曲线与采样元数据](../../mf4_analyzer/ui/time_plot_data.py)。查 [逐源 X 轴解析](../../mf4_analyzer/ui/time_xaxis.py) 与 [记录绑定](../../mf4_analyzer/ui/time_curve_bindings.py) | `_set_time_plot_diagnostics` 汇总成功数和逐条原因，子图可保留失败行 | [ui/test_time_xaxis.py](../../tests/ui/test_time_xaxis.py) · 隐式导入 `ui.pg_canvases` |
| 从分析返回并排时域 → [window.py](../../mf4_analyzer/ui/main_window/window.py) 的 `_restore_time_section` → `_restore_split_time_pictures` | [TimePicture.matches](../../mf4_analyzer/ui/main_window/time_reveal.py) 逐侧核对 View、画布、意图、来源与修订号。[ViewFocusState](../../mf4_analyzer/ui/main_window/_state_holders.py) 保留实际对象，[SectionDisplay](../../mf4_analyzer/ui/chart_stack/section_display.py) 按代次提交显示 | 复用失效的窗格经 [`_render_view_to_canvas`](../../mf4_analyzer/ui/main_window/_view_mixin.py) 重绘。残图先查来源替换，空白再查显示更新是否释放 | [ui/test_side_by_side_section_switch.py](../../tests/ui/test_side_by_side_section_switch.py) · 隐式导入 `ui.main_window` |
| 打开数据文件 → [_project_io_mixin.py](../../mf4_analyzer/ui/main_window/_project_io_mixin.py) 的 `_open_data_paths` → `_start_import_paths` | [ImportCoordinator.submit](../../mf4_analyzer/ui/main_window/import_coordinator.py) 按提交时的 View 对象核对目标，WWT 接管空页时移交。CAN 候选和探测见 [dbc_selection](../../mf4_analyzer/ui/main_window/dbc_selection.py)。`_import_one_steps` 分发读取与准备，核对请求后由 `_commit_prepared_files` 登记至窗口，普通文件由 `_finish_import_attachment` 关联 View | `record_failure` 按请求记错，单文件错误可由 `_show_async_import_error` 展示。取消和目标删除要查迟到回调 | [ui/test_import_coordinator.py](../../tests/ui/test_import_coordinator.py) · 隐式导入 `io.import_worker`、`ui.main_window.import_coordinator` |
| 重开工程 → [_project_io_mixin.py](../../mf4_analyzer/ui/main_window/_project_io_mixin.py) 的 `open_project` → [load_project_from_json](../../mf4_analyzer/ui/project_io.py) | `_restore_project_file_refs` 按保存的解码选项分组读取，[project_restore](../../mf4_analyzer/ui/main_window/project_restore.py) 汇总文件与逻辑来源缺失、旧新编号及绑定变化，调用 [match_project_sources](../../mf4_analyzer/ui/project_source_match.py) 比对拆分来源。`_open_project_restoring` 应用结果，[ProjectDirtyState](../../mf4_analyzer/ui/main_window/project_dirty.py) 跟踪会话修改 | 无效文档提示“无法打开工程”。来源不确定时查恢复报告及未应用的采样率、编辑。恢复中断解绑旧保存目标，有留存来源时退出恢复保护再标记未保存 | [test_project_source_match.py](../../tests/test_project_source_match.py) · 经 `ui.main_window` 及导入子进程 |
| 多输出频响计算 → [_frf_mixin.py](../../mf4_analyzer/ui/main_window/_frf_mixin.py) 的 `do_frf` | 先核对输出单位，`_frf_group_candidates` 按对构造请求。[FrfCoordinator.request_group](../../mf4_analyzer/ui/main_window/frf_coordinator.py) 按 View 和窗格管理在途组，`_on_frf_group_finished` 汇总 | 单位拒绝写入 Inspector 和状态栏。单对失败保留在组内，全部失败再整组处理 | [ui/test_frf_coordinator.py](../../tests/ui/test_frf_coordinator.py) · 隐式导入 `ui.main_window.frf_coordinator`、`signal.frf` |
| 批处理点击运行 → [sheet.py](../../mf4_analyzer/ui/drawers/batch/sheet.py) 的 `_on_run_clicked` | `_make_runner` 用 `seed_source_channels` 传入各逻辑来源的通道集。[BatchRunnerThread](../../mf4_analyzer/ui/drawers/batch/runner_thread.py) 调 [BatchRunner.run](../../mf4_analyzer/batch.py)，`_RunReporter` 统一发进度、记录结果 | 查 [任务列表](../../mf4_analyzer/ui/drawers/batch/task_list.py)、[逐项详情](../../mf4_analyzer/ui/drawers/batch/result_details.py) 及运行清单 | [test_batch_run_reporter.py](../../tests/test_batch_run_reporter.py) · 入口参数 `--batch-render-runtime-smoke`，批处理频响隐式导入 `batch_frf` |
| 批处理频响 → [BatchRunner](../../mf4_analyzer/batch.py) 的 `preview_outputs`、`preview_group`、`run` | `_frf_execution_plan` 按元数据[配对](../../mf4_analyzer/batch_frf.py)。输出估算不读样本。代表图只加载选中组，与正式运行共用 [prepare_frf_task](../../mf4_analyzer/batch_compute.py)。`_run_frf` 完成整批预检后才为待执行项预留输出路径 | 估算成功仍可能缺少真实时间轴。逐对检查输入和输出来源、时间轴与长度，预检失败项不写任务产物 | [时间轴反例](../../tests/test_batch_frf_export.py#L82) · [预检与预留顺序](../../tests/test_batch_runner.py#L7307) · [两种预览和失败项](../../tests/test_batch_runner.py#L8122) · 隐式导入 `batch_frf` |

时域恢复还有一处顺序约束。`_render_view_onto_canvas` 调用绘图后，先恢复 X 范围且设置 `flush=False`，再恢复 Y 范围，最后由 [TimeDomainCanvasPG](../../mf4_analyzer/ui/pg_canvas/canvas.py) 的 `settle_view_restore` 结算。单栏返回走 `_plot_time_preserving_xlim`，无需匹配并排快照。

## 文件索引

下列模块相对 [mf4_analyzer/](../../mf4_analyzer/)，省略 `.py`。同一行顺序表示职责分组。

| 查找目标 | 模块与边界 |
| --- | --- |
| 启动与进程 | [主入口](../../MF4%20Data%20Analyzer%20V1.py) 先分流导入工作进程、启动画面子进程和冻结包自检，再进入应用。`startup_launch_policy` 控制原生面板准入，`startup_feedback` 负责父进程通信，`startup_native_feedback` 对接 Windows 启动器，`startup_splash_child` 在子进程创建 Qt 界面，`startup_handover` 接管主窗口交接。耗时查 `startup_timing`，共享视觉参数查 `startup_visual_contract` |
| DBC 选择 | `blf_dbc_library` 管已记住的集合，`blf_dbc_discovery` 找路径，`blf_dbc_candidates` 去重和排序，`blf_dbc_choice` 生成候选展示与规则判据。[dbc_selection](../../mf4_analyzer/ui/main_window/dbc_selection.py) 串联探测、冲突与重试，`_project_io_mixin._choose_dbc_for_log` 展示选择框 |
| 分析输入 | `analysis_presets` 管内置预设，`analysis_signal_prepare` 准备信号，`analysis_time_axis` 处理时间轴。查界面参数、并排焦点和回写时转到 `ui/main_window/_analysis_mixin` |
| 批处理配置 | `batch` 保留运行器入口及兼容导出。`batch_types` 定义数据契约，`batch_preset_io` 读写配方，`batch_recipe` 规范化，`batch_validation` 校验，`batch_export_size` 估算工作簿大小 |
| 批处理执行与产物 | `batch_grouping` 分组，`batch_frf` 规划输入输出对，`batch_preprocess` 预处理，`batch_compute` 计算，`batch_statistics` 统计，`batch_series_spool` 暂存曲线，`batch_output` 写产物，`batch_manifest` 写运行清单 |
| 批处理图像 | `batch_image_options`、`batch_render_style`、`batch_render_models` 定义选项、样式和绘制数据。运行器按需加载 `batch_render` 兼容入口，实际实现见 [batch_render_qt/](../../mf4_analyzer/batch_render_qt/) 及 [contract.py](../../mf4_analyzer/batch_render_qt/contract.py)。实包自检查 `batch_render_smoke`，源码分组导出验收查 `batch_time_group_acceptance` |
| 工程 | `ui/project_io` 管版本、路径、引用重映射和原子写入，`ui/project_source_match` 管来源匹配。`ui/main_window/project_dirty` 与 `ui/main_window/_project_io_mixin` 分管修改状态和打开、保存、离开流程 |
| View 与窗格 | [ui/view_state](../../mf4_analyzer/ui/view_state.py) 定义时域状态和通用管理器。五个分区各有管理器，默认容量各 24，运行时读 `manager.max_views`。`ui/view_tabbar` 发意图，`ui/main_window/view_activation` 判断延迟激活，`ui/main_window/_view_mixin` 协调时域切换，`ui/view_bridge` 在控件与状态间转换。分析对应 `ui/analysis_view_state`、`ui/analysis_view_bridge`。两者共用 `ui/view_overlay_state` 的备注与游标语义 |
| 记录与总览 | `ui/wwt_view_import` 将 WinWert 排版转换为时域 View 提案。UltraView 的兼容状态入口、编辑规划和瞬时抓图信息分别见 `ui/ultraview_state`、`ui/ultraview_edits`、`ui/ultraview_capture_facts`，交互在 [ui/chart_stack/ultraview/](../../mf4_analyzer/ui/chart_stack/ultraview/) |

[ui/main_window/__init__.py](../../mf4_analyzer/ui/main_window/__init__.py) 保留主窗口导出和测试替换点，采集回看调用公开的 `MainWindow.load_file`。[ui/canvases.py](../../mf4_analyzer/ui/canvases.py) 和 [ui/pg_canvases.py](../../mf4_analyzer/ui/pg_canvases.py) 保留旧导入及测试入口，画布实现放在 [ui/pg_canvas/](../../mf4_analyzer/ui/pg_canvas/)。

## 选测与交付工具

从仓库根目录使用项目虚拟环境的 `python`，设置 `PYTHONPATH=.`。表中构建命令使用 PowerShell。Windows 隐式导入相对 `mf4_analyzer`，同时核对 [Full](../../tools/build_windows_folder.ps1)、[Lite](../../tools/build_windows_folder_lite.ps1)、[Modular](../../tools/build_windows_folder_lite_modular.ps1) 的导入清单和资源路径。源码可先查 [打包测试](../../tests/test_packaging_imports.py)，实包验收另记。

| 命令或入口 | 平台 | 前台 | 输入与限制 |
| --- | --- | --- | --- |
| `python scripts/select_test_gate.py --files mf4_analyzer/ui/main_window/window.py` | 跨平台 | 否 | 无需样本。仅选测，映射见 [路由表](../../scripts/test_gate_routes.json) |
| `python scripts/probe_mf4_shared_axis_alignment.py --synthetic` | 跨平台 | 否 | 自动生成 MF4，也可传入文件。逐文件失败会继续，要读输出 |
| `python scripts/probe_view_switch_quality.py time-mainwindow` | macOS Cocoa | 是 | 合成数据。核对两页都有曲线、范围有效及进程正常退出后再采信 |
| `python -m scripts.probe_switch_smoothness --scenario section --reps 4 --assert-standards` | macOS Cocoa | 是 | 合成数据。标准环境为 DPR 2、1600×950、无 `PROBE_` 覆盖，仅作计时 |
| `./tools/build_windows_folder.ps1` 或 `./tools/build_windows_folder_lite.ps1` | Windows | 不进入正常分析流程，包含实包自检 | 需要构建环境，无需用户样本 |
| `python tools/verify_frozen_batch_render.py --exe APP.exe --platform offscreen --evidence-json result.json` | Windows 实包 | 离屏 | 合成数据。另用 `--platform windows` 验证原生平台 |
| `python -m tools.side_switch_scene NEW_DIRECTORY` → `python -m tools.measure_windows_side_by_side run --help` | 生成跨平台，测量在 Windows | 生成与帮助不启动窗口，实际 run 需前台 | [测量说明](../../tools/measure_windows_side_by_side.py) 含完整参数。使用生成的工程和 CSV、指定实包、实测图面区域与刷新率 |

## 已跟踪的历史材料

按 `f3ff8e56` 的 `git ls-files` 清点。用 `git grep` 检查目录和文件名，并核对脚本拼接的临时路径及构建脚本的资源清单。未发现将下表材料作为产品资源打包的路径。分类只说明用途，保留全部文件。

| 路径 | 分类和证据 |
| --- | --- |
| `.tmp-pytest/` 目录，跟踪 15 个文件 | **仍使用目录**。[UltraView 子进程测试](../../tests/ui/test_ultraview_lifecycle_subprocess.py) 拼接该目录作为临时路径，[选测执行器](../../scripts/run_test_gate.py) 在指纹检查中排除它。两处均未按名读取这 15 个文件 |
| [measure_progress.py](../../.tmp-pytest/measure_progress.py) 与其输出 | **可重建同类测量**。脚本硬编码 Windows 目录，写出 `progress_79.png`、`statusbar_79.png`、`progress_measure.txt`。复现前需隔离输出，旧环境的像素等价性未知 |
| `.tmp-pytest/` 其余 11 项 | **历史证据** 包含两张 `*_after.png`、`progress_measure2.txt` 和 `progress_verify.txt`。**无法判断** 另外七张图的重建方式，含图表选项、清除与搜索图标、四张搜索框图 |
| [scratchpad/batch-qt-spike/](../../scratchpad/batch-qt-spike/README.md) 46 项 | **历史证据**。原型、截图、拼图、三组 JSON 和视觉复核均属 Qt 批渲染可行性实验。[历史规格](../superpowers/specs/2026-08-01-batch-qt-render-migration-design.md) 引用该目录 |
| [scratchpad/batch-qt-render/](../../scratchpad/batch-qt-render/) 2 项 | **无法判断当前复用情况**。`gate45_real_matrix.py` 与 `gate45_singlefile_parity.py` 是依赖真实输入的矩阵和单文件对照脚本，未发现生产调用 |
| [code_stats_report.html](../../code_stats_report.html) 和 [review-surface-chrome.md](../../review-surface-chrome.md) | **历史证据**。前者是 2026-08-23 的代码统计，后者复核 `8ed8e4d` 和 `b824579` 的界面改动 |
