# MF4 多采样率分析时钟实施计划

2026-12-20 · TraceLab v8.6.5 · 调查基线 `2d27463c` · **第 2 版已实施，Windows 打包版未验证** · [验收记录](../verify/2026-12-20-mf4-multirate-analysis-clock.md) · [规格与验收 A1–A8](../specs/2026-12-20-mf4-multirate-analysis-clock-spec.md)

第 2 版按规格的新方向重写：抖动时钟默认按选区平均采样率计算，不再有处理选择、重采样和工程存储的工作。源码路径相对 `mf4_analyzer/`，测试路径相对仓库根，行号以基线为准。

T0–T5 已执行。选区时钟判定放在中立模块 `native_analysis_clock.py`，由 `analysis_signal_prepare.py` 接入。批处理时频与阶次沿用整段规则。平台证据、测试范围及限制见验收记录。

**顺序**　T0 → T1 → T2 → T3 → T4 → T5。T1 完成后 T2 和 T3 可以并行：T2 只改频谱、时频、阶次的界面层，`analysis_signal_prepare.py` 由 T3 独占。T4 的界面部分依赖 T2，放在其后。

## T0　失败用例与对照（A1–A7）

- [x] 记录 HEAD 和相关在改文件。工作区常有其他会话的改动，不吸收、不回退。
- [x] 新增 `tests/test_native_analysis_clock.py`（纯数据）和 `tests/ui/test_native_analysis_clock_flow.py`（从导入、选通道到点击计算）。真实导入用 `tests/_helpers/mf4_factory.py::write_signal_groups_mf4` 写临时 MF4，避免只测手工填过 Fs 的对象。
- [x] 夹具：
  - S1：500 Hz、16,001 点、起点 3.25 s、值为 sin(2π·40·k/500)，奇数点时间戳加 0.3 ms。
  - S2：与 S1 同值、严格等间隔，作独立对照。
  - S3：间隔按 1/1/4 ms 重复，平均 500 Hz、中位倒数 1000 Hz。**S3 防止误用中位数。**
  - S4：前半段 2 ms、后半段 3 ms 的大漂移时钟，配斜坡转速。**S4 区分转速按原始时刻对齐和按重建轴对齐。**
  - S5：与 S1 同轴的 2 倍增益输出和滞后 45° 输出；另一根错开 0.4 周期、等长、同速的轴。
- [x] 先写出会失败的断言，落在用户可见的结果上：能出结果、峰位、显示的 Fs。确认它们在基线上因为规格 §2.3 的原因失败，而不是因为夹具错误。

**验证**　只跑两个新文件。

## T1　选区时钟判定与均值重建（A2、A6、A8）

- [x] 在 `analysis_signal_prepare.py` 实现规格 §4.1 的判定，返回类别、Fs、原始索引范围和拒绝原因。平均值和断档复用 `sampling_estimate.estimate_sampling`，不另写一套。大数组可用已有的 `bounded_segment_mean`，两者的断档边界必须一致：恰好 8 倍不算断档，大于 8 倍算。
- [x] 判定依据是所选时间戳。`not_strictly_uniform` 和 `nonfinite` 的整轴标记要在选区内重新判断。`known` 但抖动超出容差的时间平移通道进入均值重建。`declared_conflict`、`declared_unknown`、非时间主轴、生成的时间轴继续拒绝。
- [x] 新增准备意图，例如 `record_mean_rebuild`，加入 `_PREPARE_INTENTS` 和 `plan_prepare_cost`。`load_native_channel` 和 `prepare_read_series` 按判定结果选择直通或重建；`prepare_signal` 的默认行为不变。不要把原生改走 `legacy` 策略，也不要给直通路径硬塞一个 Fs。
- [x] 重建结果的 `PreparedSignal`：`target_fs` 是实际计算用的 Fs，`source_fs` 保持为空，`method` 用新名称。另外带上所选段的**原始时间戳**只读视图，供转速对齐。来源信息复用 `analysis_time_axis.analysis_rebuild_provenance` 的字段，使现有结果卡能直接识别。
- [x] 判定结果按（时间轴、版本、索引范围）做小容量复用。值和掩码按通道各自检查。
- [x] 借用路径 `_borrow_native_samples` 只用于直通。重建需要新建一根时间轴，分配前计入预算，可取消，所有出口都释放。

**验证**　`tests/test_native_analysis_clock.py`、`tests/test_analysis_signal_prepare.py`、`tests/test_sampling_estimate.py`、`tests/test_native_signal_store.py`、`tests/test_native_precision_routes.py`、`tests/test_channel_edit_log.py`。覆盖空、单点、短段、长度错配、NaN/Inf、失效位、超精度整数、重复、复位、8 倍边界、选区外坏点、歧义区间、大时间原点、超预算、取消。逐点核对原值不变、首末时间一致。`test_native_nonuniform_does_not_rebuild_time_by_index` 必须原样通过；`test_native_signal_store.py` 对抖动轴标记的断言也不变。

## T2　频谱、时频、阶次（A1、A3、A5、A6）

- [x] **频谱** `ui/main_window/_fft_mixin.py:432,472,810`：改为读取 `target_fs`，单曲线、多曲线、预览参数、恢复和缓存键用同一份结果。按最终点数和 Fs 解析自动 NFFT。
- [x] **时频** `ui/main_window/_fft_time_mixin.py`：`_fft_time_native_input` 改用 T1 的判定。`_native_spectrogram_params` 里写死的 `same_axis_passthrough` 改为实际方法。`_build_fft_time_job` 的工作线程用重建后的轴计算，**不能**再把原始抖动轴交给 `prepare_native` 的直通检查。超预算时的复核分支 `validate_rejected` 同样处理。多页任务、`fft_time_coordinator.py` 和缓存预测用同一组参数。
- [x] **阶次** `ui/main_window/_order_mixin.py`：`_order_native_axis` 改为接受重建结果。`_build_order_job` 和 `_order_effective_params_for_source` 里传给 `_order_rpm_for` 的 `t_sig` 必须是**原始时间戳**，传给 COT 和 NFFT 估算的是重建后的轴。现在原生分支的两处用的是同一个 `loaded.time`，直接换成重建轴就会引入规格 §4.2 说的偏差。
- [x] `ui/main_window/_analysis_mixin.py::_effective_facts_health` 通过 `heatmap_targets.independent_sampling_hz` 取 Fs，改为使用结果实际的 Fs，避免抖动通道被漏掉。

**验证**　新增流程测试，加 `tests/ui/test_fft_fetch_signal.py`、`tests/ui/test_fft_facts_prepared_input.py`、`tests/ui/test_fft_time_coordinator.py`、`tests/ui/test_heatmap_native_range.py`、`tests/test_spectrogram.py`、`tests/ui/test_order_multirate_rpm.py`、`tests/ui/test_order_cache_key_params.py`、`tests/ui/test_heatmap_order_queue.py`。

数值断言：

- S1 取 NFFT 1000，峰位误差不超过半个频点；幅值和 PSD 与 S2 一致。时频每帧峰值 40 Hz，帧中心与独立的窗口索引计算一致。
- S3 的峰位按 500 Hz 计算。
- S1 配 1200 rpm，峰在 2 阶 ± 一个输出步长。
- S4 用独立积分生成定阶信号，验证按原始时刻取转速；改用重建轴对齐时该用例应失败。

## T3　频响配对（A4、A8）

- [x] 在 `prepare_native_frf_pair` 中，于旧的 `uniform` 检查拒绝之前识别「同一根抖动时间轴」：来源、轴标识、版本、时间段全部相同。不能只比较长度或时间值接近。
- [x] 这条分支在**原始时间戳**上用二分查找确定共同索引范围，估算一次，两端共用一根重建轴。现有的 `_plan_same_axis` 按 `origin + k/fs` 推算索引，不适用于抖动轴。实际取数后的 `prepare_pair` 也会检查抖动，需走 T1 的重建意图。
- [x] `materialize=False` 只返回标量计划，使用 T1 复用的判定结果。描述与实际取数的 Fs、范围、点数必须一致，取数时重新核对版本。
- [x] 其余抖动异轴返回规格 §4.2 的新提示，取代笼统的「采样率未知」。直通配对、整数倍对齐、整样本平移的代码路径不动。
- [x] `ui/main_window/_frf_mixin.py` 的请求、队列和缓存键带上方法名。批处理经 `batch_compute._prepare_native_frf_task` 自动获得同样行为，补一条用例证明。

**验证**　`tests/test_analysis_signal_prepare.py` 的配对用例、`tests/test_frf_scipy_parity.py`、`tests/test_channel_edit_log.py`、`tests/test_batch_frf_pairing.py`、`tests/ui/test_frf_main_window.py`、`tests/ui/test_frf_multichannel.py`、`tests/ui/test_frf_validation_recovery.py`。

S5 取 NFFT 1000，40 Hz 在整频点上。2 倍增益和滞后 45° 两种输出，H1、H2 的增益误差不超过 1e−6，相位误差不超过 0.01°，相干性误差不超过 1e−6。另用独立 SciPy 计算核对宽带信号的非零能量频点。错开 0.4 周期的等长轴必须被拒绝。

## T4　滤波、批处理和界面（A5、A7）

- [x] **滤波** `ui/time_plot_data.py:453–457`：原生和平移通道按 T1 判定选区 Fs 后传入，其余交给已有的 `classify_filter_clock`。删除 `_NATIVE_UNKNOWN_FS_FILTER_REASON`。确认 `JitteredFilterNote` 对原生通道同样出现，断档和复位仍拒绝。
- [x] 原有提示关闭多采样率的测试已更新为 `tests/ui/test_time_filter_overlay.py::test_native_jittered_mf4_filters_only_inside_a_contiguous_range`，断言有效段按均速滤波、跨断档拒绝。
- [x] **批处理** `batch.py::_task_channel_arrays`：独立通道按 T1 检查时钟，未传 Fs 时使用选区速率，拒绝原因原样带出。明确传入的 Fs 优先级不变。`batch_manifest.py:154` 的指纹不改。
- [x] **当前单次预设** `ui/main_window/window.py:5756,5775,5801`：有独立时钟的通道不写入 `fs`。检查 `_fft_mixin.py:946` 和 `_order_mixin.py:1275` 记录预设的位置，做同样处理。
- [x] **Fs 框** `window.py:3165–3173,3197–3201,3283–3299` 与三个 `ui/inspector_sections/contextual_*.py`：按规格 §4.3 显示选区 Fs、设为不可编辑，算不出时显示原因而不显示数字。切到普通通道时恢复可编辑。自动 NFFT 预览不再用框里的默认值推算。更新只发生在切换通道和提交选区时。
- [x] **文件卡** `ui/time_xaxis.py::native_catalog_line`：只有抖动时钟时写「多采样率」。该函数不做扫描，沿用导入时的标记判断即可。
- [x] **文案**：`ui/quickref.py:347` 和 `help/time-domain-guide.html:144` 写着「多采样率的抖动时钟不滤，需关闭后重开」，改掉。核对 `quickref.py:175`、`docs/analyzer/user-guide/user-guide.html` 和 `ui/hints.py`，用 `/update-hints` 同步。`quickref.py`、`hints.py` 和用户指南目前有其他会话的未提交改动，动手前先对账。更新记录留到升版时写。

**验证**　`tests/ui/test_time_filter_overlay.py`、`tests/ui/test_native_signal_consumers.py`、`tests/ui/test_time_xaxis.py`、`tests/ui/test_mf4_native_product_path.py`、`tests/ui/test_preset_state.py`、`tests/ui/test_quickref.py`、`tests/ui/test_hints.py`、`tests/test_help_content.py`、`tests/test_batch_source_integration.py`、`tests/test_batch_compute_time_axis.py`、`tests/test_batch_manifest.py`。另加一条用例：先选 1000 Hz 普通通道，再选抖动原生通道，转批处理后峰位仍为 40 Hz。

## T5　集成与验收（A1–A8）

1. 集中跑 `tests/ui/test_analysis_time_isolation.py`、`tests/ui/test_analysis_view_cache_residency.py`、`tests/ui/test_heatmap_target_integrity.py`、`tests/ui/test_heatmap_selection_preview.py`、`tests/ui/test_analysis_jobs.py`、`tests/test_project_io_analysis_views.py`。
2. 机械护栏：`tests/test_signal_no_gui_import.py`、`tests/test_native_import_boundaries.py`、`tests/test_startup_import_boundary.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`。改到 QSS 时加 `tests/ui_kit/test_qss_border_shorthand.py`。
3. 命令前缀用 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。不以本计划为由跑全量。
4. 真实文件探针：对 36 个本机 MF4 以多采样率模式各取一个多点通道跑频谱，统计成功数和拒绝原因，与规格 §2.1 的 0 个对比。`10.4-*` 四个文件必须能算。文件只读，原始数据和绝对路径不进 Git。
5. macOS 真机用脚本驱动并截图自检，不交人工清单：打开 §2.2 的文件，全段和 50–100 s 各算四种分析，核对 Fs 框、结果卡、文件卡和窄 Inspector 布局。再切换普通、抖动、单点三种通道，确认没有残留数值。频响用第 78 组的 [78:1] 与 [78:2]，只验证能否计算，不对信号的物理意义下结论。
6. 合成数值、offscreen、macOS 真机、Windows 源码、Windows 打包结果分开记录。截图来自 Windows，该路径单独列出；没跑的写「未验证」。证据放 `.state/`，验收摘要写入 `docs/analyzer/verify/`。
7. 修完后按 `docs/lessons-learned/_template.md` 写一条经验：同一时钟规则在共轴、原生、滤波、批处理之间没有同步。
