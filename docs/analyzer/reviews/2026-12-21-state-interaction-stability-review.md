# TraceLab 状态残留与交互稳定性评审

2026-12-21 · main `82e3a103` · 标识 v8.6.8，含发版提交 `f2708f57` 后两次修复 · [对应优化计划](../plans/2026-12-21-state-interaction-stability-plan.md)

**结论为需要修订。建议将 S01、S02 作为下一版发布前必须关闭的问题。** 已复现 5 项缺陷，另有 1 项筛选体验需要明确。截图中的黄色提示归入 S04。只做评审，未修复产品。

| 编号 | 风险 | 用户能遇到的结果 | 关键位置 |
|---|---|---|---|
| S01 | P1 计算与持久化 | 关闭无关文件，阶次主峰由 5 变为 2.5，错误 Fs 随项目重开 | [关闭后写 Fs](../../../mf4_analyzer/ui/main_window/window.py#L3938) |
| S02 | P1 图面与图片 | 第二窗格仍显示已关闭文件的结果，复制和保存共用的频谱图像含旧曲线，第一窗格的有效图却消失 | [仅获取第一个窗格](../../../mf4_analyzer/ui/chart_stack/stack.py#L526) |
| S03 | P2 操作中断 | 时域并排两个 View，关闭第三份文件，没获得焦点的一侧变空 | [只重画焦点画布](../../../mf4_analyzer/ui/main_window/window.py#L4260) |
| S04 | P2 过期提示 | 关闭项目、全不选、切到空 View 或其他分析页后仍提示旧叠加点数和卡顿风险 | [空状态提前返回](../../../mf4_analyzer/ui/main_window/window.py#L4531) |
| S05 | P2 参数误导 | 频谱只选 B，Fs 仍显示 A 的采样率。当前样本的计算使用 B 的时钟 | [频谱勾选路径](../../../mf4_analyzer/ui/main_window/window.py#L4199) |
| S06 | P3 体验建议 | 关闭项目再打开文件，旧搜索词或“已选”可能隐藏新通道 | [筛选上下文](../../../mf4_analyzer/ui/widgets/channel_tree.py#L3904) |

**临时规避**　部分关闭文件后，核对信号和转速来源，核对阶次 Fs 与该信号或自己的明确设定一致，再计算或保存。对已保存过的项目，重开后也要核对。复制或保存图片前逐窗格核实曲线和来源。频谱双窗格样例中，切到时域再切回频谱恢复了正确图面。仅点一下旧窗格无效。此操作未验证能恢复其他分析页或修正 Fs。

## S01　关闭 C 改写了 B 的阶次采样率

**复现**　用独立 CSV A、B、C，采样率分别为 1000、2000、4000 Hz，每份 9001 行。令 `time = i/Fs`，`speed = sin(2π × 100 × time)`，`rpm = 1200`。另有普通数值通道。按 A、B、C 顺序导入，进入阶次，加入三个文件。左侧活动文件为 A，信号和转速都选 B。点计算，确认 Fs 为 2000。通过文件列表关闭 C，允许移除依赖。没有编辑 Fs。分别验证直接重算、先保存再算、重新打开保存的项目再算。

转速为 20 转/秒，100 Hz 成分应在 5 阶。读取计算缓存中的结果，对幅值矩阵按帧取均值后取峰值所在阶次。下表帧数和时间用于复现，算法验收以已知阶次和同输入对照为准。

| 操作 | 可见 Fs | 所选信号 | 结果参数 Fs | 主峰 | 帧数及帧中心范围 |
|---|---:|---|---:|---:|---|
| 首次计算 | 2000 | B | 2000 | 5 | 75，0.40–4.10 s |
| 关 C，尚未重算 | 1000 | B | 2000，读取原结果 | 5 | 原结果还在缓存 |
| 关 C 后再算 | 1000 | B | 1000 | 2.5 | 164，0.45–8.60 s |
| 保存后关闭，重开再算 | 1000 | B，运行期文件 ID 已重建 | 1000 | 2.5 | 164，0.45–8.60 s |
| 对照，关 C 后把 Fs 改回 2000 再算 | 2000 | B | 2000 | 5 | 75，0.40–4.10 s |

- **错误出现的时点**　关 C 后控件已经变为 1000，View 参数仍为 2000。此时保存，临时 `.tlproj` 中 `analysis_views.order.views[0].params.fs` 变为 1000，信号仍是 B。跳过保存直接重算同样出错。原始文件未被修改。
- **对照**　B 的奇数行时间另加 0.0001 s，首次仍为 5 阶。保留 C、保存再算仍为 5 阶。关闭 C 再算得到 2.5 阶，保存与否结果相同。均匀采样也已独立复现。调回 2000 的恢复对照为均匀采样离屏实验。
- **原因**　[来源清理后获取活动文件](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2564)，[重置函数](../../../mf4_analyzer/ui/main_window/window.py#L3938)直接用活动文件写频谱和阶次 Fs，绕开[激活文件时的信号检查](../../../mf4_analyzer/ui/main_window/window.py#L3296)。[保存时](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2878)和[计算前](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L570)都会[读取面板参数](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L1742)。[阶次任务](../../../mf4_analyzer/ui/main_window/_order_mixin.py#L864)采用该值，[分析时间轴](../../../mf4_analyzer/analysis_time_axis.py#L73)会按指定 Fs 重建。[已有契约](../../../tests/test_analysis_time_axis.py#L105)要求用户显式改动生效。修复应阻止错误的界面写入，保留用户有意指定的 Fs。
- **影响边界**　已确认普通 CSV 的单信号阶次路径。原生独立时钟、跨文件转速、派生通道、全体已存项目未逐个验证。没有历史标记可据此判定某个不同于默认值的 Fs 一定有误，不建议自动改写旧项目。

## S02　移除的来源还在图里，有效图反而被清空

**复现**　在同一分析 View 建两个窗格，分别计算 A 和 B，焦点回到第一窗格。确认两边都有结果，再关闭 B，等事件循环完成。频谱通过真实文件列表关闭信号进入，自动代答确认。时频、阶次通过关闭确认后的同一单文件处理路径，频响分两次聚焦并计算，确保两个窗格都有结果。

| 关闭 B 后 | 第一窗格 A | 第二窗格 B |
|---|---|---|
| 文件、来源及结果绑定 | A 仍在，绑定有效 | B 已移除，绑定为空 |
| 频谱、时频、阶次、频响可见画布 | `has_result() == False` | `has_result() == True` |
| 频谱细查 | 曲线和预览均空 | 旧来源仍为 B，预览仍有曲线，未标过期 |

频谱样本使用 100、200、400 Hz 的三份 CSV，各 1000 行，A、B 分别选各自的 5 Hz 正弦通道。时频、阶次与频响使用两份各 5000 行的 1000 Hz CSV，分别选择各自的信号，阶次另指定转速，频响分别聚焦计算输入输出对。时频和阶次第二窗格按现有集成夹具方式设置来源，再由真实任务计算。

频谱反向对照中关闭 A，第一窗格空、第二窗格保留 B，表现正确。关闭无关 C，A、B 的绑定都保留，A 图仍被清空。另用测试夹具注入已接受的结果，跨 View 并排对比也复现了主图清空、对侧旧图保留。后者只验证展示路径。

**图像证据**　比较第二窗格关闭前后抓图，再从[复制与保存的公用入口](../../../mf4_analyzer/ui/chart_stack/stack.py#L2531)连续取两张图片。只在临时窗口隐藏第二窗格旧频谱线，再恢复，分别比较像素。未触碰系统剪贴板。右半图的变化可归因于旧线，未直接验收保存对话框或图片编码。

| 平台和提交 | 第二窗格关闭前后相同像素 | 连续取图差异 | 隐藏旧线后左 / 右差异像素 | 恢复后与原图差异 |
|---|---:|---:|---:|---:|
| Qt 离屏，`82e3a103` | 100% | 0 | 0 / 12,488 | 0 |
| Cocoa 活动主窗，`82e3a103` | 100% | 0 | 0 / 28,260 | 0 |
| Qt 离屏，v8.6.5 `e7187d82` | 100% | 0 | 0 / 13,928 | 0 |

**原因**　[移除来源](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L2397)会逐 View [撤销相关绑定](../../../mf4_analyzer/ui/main_window/analysis_source_scope.py#L311)。随后[全局重置](../../../mf4_analyzer/ui/main_window/window.py#L3912)调用 [full_reset_all](../../../mf4_analyzer/ui/chart_stack/stack.py#L2270)，每个分析页只取第 0 个窗格，清掉其结果，其他窗格未同步。收尾只调用时域绘制。[导出](../../../mf4_analyzer/ui/analysis_section_page.py#L769)合成现存画布，因此会带出旧图。其余三个分析页只证实了画布状态，图片影响仍待逐页验证。

## S03　时域并排时，关掉无关文件也会清掉另一侧

两个时域 View 分别只挂 A 和 B 的 speed，另加载 C。A、B 分别为 100 和 200 Hz，各 1000 行。用两个 View 的状态初始化后进入并排，分别聚焦左、右，走文件列表关闭 C。

| 焦点 | 关闭前左右 X 范围（秒） | 关闭后左右 X 范围（秒） | 左右是否仍有图 |
|---|---|---|---|
| 左 | 0–9.99，0–4.995 | 0–9.99，空 | 有、无 |
| 右 | 0–9.99，0–4.995 | 空，0–4.995 | 无、有 |

两侧控件均可见，两个 View 仍勾选原通道。已用 `has_plotted_result()` 与可见范围交叉确认。[全局重置](../../../mf4_analyzer/ui/chart_stack/stack.py#L2270)清两块时域画布，[plot_time](../../../mf4_analyzer/ui/main_window/window.py#L4260)按正常勾选行为只重画焦点一侧。未证明项目文件丢失了通道或坐标。

## S04　用户截图中的“203.1 万点，可能卡顿”

**原场景**　Windows 截图标识 v8.6.8，文件数为 0，当前是空 View，底部仍显示“叠加模式：2 个通道 / 2 条曲线 / 203.1 万点，可能卡顿”。用每列 1,015,500 点的两通道 CSV（时间为行号，两个通道分别取行号对 10、7 的余数） 复现。关闭项目并等 500 ms 后，文件从 1 变 0，勾选从 2 变 0，标签仍可见，文本未变。这个标签不能证明文件仍占用内存或后台仍在计算。

**扩展路径**　用 5 条各 1000 点的曲线触发通道数预警。离屏和 Cocoa 活动主窗均复现下列路径。Cocoa 关项目后标签仍有 304 × 16 的可见区域。

| 操作 | 实际结果 |
|---|---|
| 切频谱、时频、阶次、频响 | 仍显示时域 5 条曲线警告 |
| 回时域，新建空白 View 或点“全不” | 勾选为 0，警告仍显示 |
| 重新只选 1 条低风险曲线 | 文本清空，标签消失 |
| 重新全选，关闭项目，再导入 | 空白分屏仍显示上次叠加警告 |
| 另测两份文件共 10 条曲线，确认全选，拒绝叠加两次 | 离屏下按钮与 View 都回到分屏，红色“风险较高”仍在，切到频谱后仍在 |

[常驻标签](../../../mf4_analyzer/ui/main_window/window.py#L713)与[普通状态消息](../../../mf4_analyzer/ui/main_window/window.py#L148)独立。无文件和[无勾选](../../../mf4_analyzer/ui/main_window/window.py#L4553)在[风险判断](../../../mf4_analyzer/ui/main_window/window.py#L4619)前返回。切换分析区也不会重新评估时域提示。高风险分支先展示，再等用户确认。[现有测试](../../../tests/ui/test_main_window_overlay_risk.py#L111)明确期待拒绝后仍显示危险标签，[另一测试](../../../tests/ui/test_main_window_overlay_risk.py#L115)检查了按钮回退。拒绝后的展示语义需要同步调整，不能把现有测试通过当作关闭清理已覆盖。

## S05　频谱 Fs 与所选来源不一致

用 A 100、B 200、C 400 Hz 的三份 CSV，均含 1000 行。活动文件为 A。

1. 单信号下拉选 B，计算前后均显示 200 Hz。关闭 C 后仍选 B，Fs 变为 100 Hz。与 S01 共用同一处写入。
2. 从通道树勾选 B 的 speed，摘要已是 B，Fs 仍为 100 Hz。再勾选 C，摘要包含 B 和 C，界面仍只显示 100 Hz。实际两条频谱的最高频点分别为 99.8 和 199.6 Hz。

[通道树提交](../../../mf4_analyzer/ui/main_window/window.py#L4199)更新来源、摘要和预览，[范围投影](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L3294)调用[采样率投影](../../../mf4_analyzer/ui/main_window/window.py#L3135)时默认不强制同步普通表格。对照[下拉选择](../../../mf4_analyzer/ui/main_window/window.py#L3191)会显式同步。[普通 FFT 取数](../../../mf4_analyzer/ui/main_window/_fft_mixin.py#L513)使用各文件的采样率。本次未发现 FFT 频率轴算错。多来源共用一个 Fs 字段容易误导，处理方式见计划。

## S06　旧搜索词与“已选”跨项目保留

输入 `NOT_THIS`，关闭项目，再加载含 5 条通道的 CSV。来源已挂入新 View，树提示“没有匹配的通道”。执行现有清除筛选后立即看到 5 条通道。若同时打开“已选”，新文件无勾选时还会出现“尚未勾选通道”。

[筛选失效](../../../mf4_analyzer/ui/widgets/channel_tree.py#L3904)只撤销滚动及展开状态的延迟恢复。[既有测试](../../../tests/ui/test_channel_filter_context.py#L482)保护普通上下文变化时保留搜索。是否跨项目保留属于产品选择，当前有可用的恢复入口，优先级低。建议只对确定结束的项目重置临时筛选。

## 检查覆盖与边界

| 操作链 | 已验证 | 仍需验证 |
|---|---|---|
| 打开、排队、取消、关项目再打开 | 旧取消按钮、迟到完成、恢复中断、最后来源解绑的现有选测通过 | 原生文件对话框、系统休眠和网络盘 |
| 勾选、筛选、参数、计算 | 发现 S01、S05、S06。已有范围草稿、无效重叠率恢复检查通过 | 旧项目有意指定的 Fs、原生独立时间轴与派生来源组合 |
| 切 View、并排、关闭一部分、导图 | 发现 S02、S03。首次绘制、重排焦点、关闭取消、部分来源固定读数检查通过 | 隐藏页重入、真实 DBC 替换、部分移除 FRF 多输出、UltraView 图片 |
| 悬停、按住、松开、重复计算 | 双游标过期回调、待提交标注、FRF 重复请求、按住取消期间换组、热图任务收尾检查通过 | 高频输入与大文件同时到达、长时间运行 |
| 全不选、关闭最后文件、结束项目 | 发现 S04。已有空工作区、范围、过滤参数、固定游标和保存绑定检查通过 | Windows 新包与实际用户项目 |

**选测记录**　macOS 项目 Python 3.12，PyQt5，Qt offscreen，隔离 QSettings。两组既有测试分别为 `87 passed, 130 warnings in 29.52s` 和 `48 passed, 32 warnings in 6.36s`。下方为实际节点。观察探针独立运行，未纳入通过数。临时文件仅用于复现，未写入工作区产品或测试目录。高风险拒绝的首次探针被全选确认框拦截，代答全选和叠加两个不同问题后重新验证。

<details>
<summary>展开两组 pytest 节点，按组分别运行</summary>

工作目录为仓库根，命令前缀为 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q --disable-warnings --tb=short`，各组节点以空格分隔追加。

第一组

```text
tests/ui/test_session_reset_on_last_close.py
tests/ui/test_main_window_overlay_risk.py
tests/ui/test_pending_open_paths.py::test_reopen_before_stale_completion_cannot_clear_new_request
tests/ui/test_import_registration_contract.py::test_transfer_partial_close_during_import
tests/ui/test_import_coordinator.py::test_stale_status_cancel_does_not_cancel_the_next_import
tests/ui/test_import_coordinator.py::test_stale_import_finish_preserves_new_cancel_and_complete_path
tests/ui/test_project_replacement_contract.py::test_last_source_close_and_late_restore_after_reopen
tests/ui/test_project_replacement_contract.py::test_close_during_restore_cancellation_rechecks_retained_sources
tests/ui/test_comparison_section_reveal.py::test_fft_tab_switch_paints_the_destination_without_an_empty_frame
tests/ui/test_fft_overlap_input.py::test_single_frame_and_restored_view_do_not_inherit_invalid_overlap
tests/ui/test_cursor_snap_radius.py::test_dual_hover_cannot_replay_after_context_change
tests/ui/test_ultraview_mode_integration.py::test_open_source_abandons_obsolete_navigation
tests/ui/test_heatmap_run_lifecycle.py
tests/ui/test_frf_multichannel.py::test_progress_cancel_targets_displayed_group_when_focus_moves
tests/ui/test_frf_multichannel.py::test_repeat_click_keeps_inflight_request_and_latest_display
tests/ui/test_frf_multichannel.py::test_progress_cancel_keeps_successes_and_retries_only_unfinished
```

第二组

```text
tests/ui/test_analysis_time_range_intent.py::test_close_view_and_clear_project_drops_drafts
tests/ui/test_analysis_time_range_intent.py::test_file_close_dropping_fid_invalidates_draft
tests/ui/test_analysis_time_range_intent.py::test_pane_switch_projects_incoming_and_keeps_outgoing_draft
tests/ui/test_time_view_ownership.py::test_partial_close_transfers_focus_to_fresh_slot
tests/ui/test_time_view_ownership.py::test_reorder_split_keeps_secondary_focus_and_camera
tests/ui/test_pinned_cursor_lifecycle.py::test_mixed_source_close_drops_only_matching_rows
tests/ui/test_pinned_cursor_lifecycle.py::test_last_file_close_clears_pins_via_controller
tests/ui/test_curve_hover_remark.py::test_pending_click_is_revoked_without_a_late_commit
tests/ui/test_curve_hover_remark.py::test_pending_click_never_reaches_replaced_source
tests/ui/test_curve_hover_remark.py::test_fft_split_focus_retirement_and_legend_priority
tests/ui/test_channel_filter_context.py::test_invalidate_does_not_emit_or_change_search_and_checks
tests/ui/test_channel_filter_context.py::test_delete_source_while_filtering_invalidates_snapshot
tests/ui/test_channel_filter_context.py::test_rapid_clear_then_search_again_ignores_stale_restore
tests/ui/test_frf_legend_capture.py::test_split_export_pins_and_footer_belong_to_each_pane
tests/ui/test_analysis_source_scope.py::test_close_files_group_is_atomic_on_cancel_and_confirm
tests/ui/test_analysis_multiview_integration.py::test_fft_uncheck_last_after_reentry_does_not_restore_hidden_preview
tests/ui/test_analysis_multiview_integration.py::test_fft_time_split_two_panes_render_distinct_sources
tests/ui/test_heatmap_focus_ownership.py::test_closing_unrelated_source_keeps_focused_peer_projection_and_save
tests/ui/test_analysis_view_cache_residency.py::test_fft_duplicate_only_pins_after_explicit_acceptance
```

</details>

**为何现有选测没有发现**　例如[关闭无关文件的热图测试](../../../tests/ui/test_heatmap_focus_ownership.py#L212)检查焦点、勾选、范围和保存的来源，未检查各画布像素。[现有采样率测试](../../../tests/ui/test_heatmap_order_queue.py#L45)检查排队切页与保存，未在两次计算中间关闭无关文件。新增检查应同时验证数据、控件、图面和下一次操作。

**版本归因与限制**　S01 的均匀输入在 `e7187d82`、`f2708f57` 和 `82e3a103` 均复现，当前 Cocoa 已验证保存、重开和再算。S02 的频谱图片和 S04 的原提示也在架构调整前的 v8.6.5 复现。没有证据将这三项归为 12 月 20 日模块拆分新增。其余现象未逐提交定位。Cocoa 使用前台活动窗口和程序化操作，文件均为合成数据。Windows 仅有用户截图，未运行 Full/Lite 实包，未进行全量测试、压力测试、批处理导出或真实客户文件审计。未证明其他路径无缺陷。
