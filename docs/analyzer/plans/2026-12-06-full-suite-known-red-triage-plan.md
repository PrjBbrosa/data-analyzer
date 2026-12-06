# 全量既有红分诊与修复计划（33 条）

- 日期：2026-12-06。作者：Claude。状态：**已执行（工作区，未提交）**。用户 12-06 授权按建议执行：D1 选 A、D2 选 A、先修 WAV。执行记录见 §7。
- 来源：[`2026-12-06-full-suite-slowness-and-crash-report.md`](../reviews/2026-12-06-full-suite-slowness-and-crash-report.md) §4 / §6.2。
  失败清单：`.state/full-suite-leak/t4b-failed-nodes.txt`（主体 32 个节点 + `tests/acquisition_ui` 1 个；
  `test_ultraview_board_hit_routing` 那条同时有 teardown error，不另计）。
- 分诊快照：HEAD `8cd9c4ed`（与报告里的 snapshot 代码相同），工作区只有无关的未跟踪文档。
  证据：`.state/full-suite-leak/t4b-triage-snapshot.log`（单独复跑这批节点的完整输出）。
- 环境：`.venv` 在 **2026-12-04 22:26–22:29** 升级了 `pytest 9.2.0`、`numpy 2.5.5`、`av 19.0.2`（FFmpeg libavformat 63）、
  `pandas 3.1.2`。CLAUDE.md 里写的还是 pytest 9.1.1。

## 1. 结论

**33 条里 30 条是测试侧问题，3 条是产品侧问题。** 除 extension contention 那条外，其余单跑都能确定性复现，
不是顺序污染。

| 归属 | 条数 | 一句话 |
| --- | ---: | --- |
| 测试：pytest 9.2 不再接受嵌套 `approx` | 7 | 换成递归比较后 7/7 通过，数值没有问题 |
| 测试：桩 / 替身 / harness 的签名过期 | 5 | 产品加了参数或新的 intent，测试自建的替身没有跟上 |
| 测试：产品**有意**改了契约，测试没跟 | 17 | 每条都能对上具体提交和意图（见 §2.3） |
| 测试：隔离缺陷，抖动 | 1 | 全局 patch 了 `time.sleep`，被别的用例泄漏的后台线程刷到 1895 次 |
| **产品：QSS 色值棘轮被突破** | 1 | 216 > 208，`a997b151` +1，`76004b17` +7 |
| **产品：FRF 参数卡 32px 节奏被打破** | 1 | `e9d61cd5` 新增的「异采样」复选框行只有 18px |
| **产品：WAV 打不开（真实缺陷）** | 1 | FFmpeg 8 会把严格周期的 WAV 误探测成别的格式，`av.open` 报 EOF |

另有 4 处**潜在的产品小问题**，目前没有用户可见的影响，随相关 Task 一起处理（§3）。

## 2. 逐条分诊

### 2.1 pytest 9.2 拒绝嵌套 `approx`（7 条，测试侧）

`_pytest/approx.py` 新增了 `_is_nested_container`：只要序列里有元素是 list 或 tuple，就直接抛
`TypeError: pytest.approx() does not support nested data structures`。

| 节点 | 写法 |
| --- | --- |
| `ui/test_analysis_multiview_integration.py::test_fft_split_same_source_uses_each_pane_time_range` | `seen == approx([(n, t0, t1), …])` |
| `…::test_fft_time_dispatch_uses_explicit_time_range` | 同上 |
| `ui/test_overlay_grid_ticks.py::TestFrameToNice::test_framed_window_is_idempotent` | `approx((lo, hi, [ticks…]))` |
| `…::TestRepinTicks::test_repin_keeps_free_phase_range_with_nice_step` | `approx([(lo, hi), …])` |
| `…::TestRepinTicks::test_visibility_repin_does_not_move_unchanged_wheel_ranges` | 同上 |
| `ui/test_toolbar_section_contract.py::test_duplicate_source_labels_keep_independent_y_history` | 同上 |
| `…::test_ambiguous_display_name_snapshot_does_not_guess` | 同上 |

**核实：** 用临时插件把 `pytest.approx` 换成递归版本（`/private/tmp/claude-501/s/661246862596/scratchpad/plug/nestedapprox.py`），
这 7 条全部通过，说明真实数值一致，没有藏着产品问题。
12-05 游标跟进（`../reviews/2026-08-15-post-v8-batch-review.md` §6「2026-12-05 游标跟进分诊」）已经按
「逐轴/逐子图比较」修过同类的 3 条，这 7 条是漏网的。

### 2.2 替身 / harness 签名过期（5 条，测试侧）

| 节点 | 根因 | 产品侧来源 |
| --- | --- | --- |
| `ui/test_task4_cache_invalidation.py::TestFallbackKeyAlignsPrimaryKey::test_fft_time_dispatch_key_equals_lookup_key_for_each_pane` | 测试替身 `_Probe._fft_time_signal_for(self_, source)` 不接受 `time_range=`，产品已经用 `time_range=rng` 调它 | `_fft_time_mixin.py:240`，`63619b1c` |
| `…::test_fft_time_single_path_uses_same_key_builder_as_main_path` | 同上 | 同上 |
| `ui/test_frf_main_window.py::test_frf_completion_publishes_resident_effective_facts_and_warnings` | `FrfParams(**ctx.compute_params())`：UI 参数里有准备层字段 `align_then_compute`，`FrfParams` 不认识它。产品在 `_frf_canonical_params` 里会先 `pop` 掉这个字段 | `_frf_mixin.py:697`，`630bf656` / `e9d61cd5` |
| `ui/test_analysis_view_comparison_regressions.py::test_host_frf_result_while_peer_focused_keeps_host_facts` | 同上（`FrfParams(**values)`） | 同上 |
| `ui/test_ultraview_board_hit_routing.py::test_select_text_body_drag_moves_box`（含 teardown error） | 拖动现在发出 `AuthorNudgeIntent`；测试 harness 只把它交给 `apply_author_update`，后者抛 `TypeError`。生产里 `ultraview_coordinator._on_author_update` 会把 nudge 特判转到 batch 路径 | `free_grid_author_controller.py:922`，`bba61cf4` |

### 2.3 产品有意改了契约，测试没有跟（17 条，测试侧）

| 节点 | 现在的产品行为 | 改动提交 / 依据 |
| --- | --- | --- |
| `ui/test_mf4_native_project_migration.py::test_ordinary_projects_still_write_schema_4_or_5` | `SUPPORTED_SCHEMA_VERSIONS` 增加了 7（`CROSS_CLOCK_RECIPE_SCHEMA_VERSION`）；断言里的写入版本 4/5 仍然成立 | `826acd7f`（12-04） |
| `…::test_unknown_schema_is_still_rejected` | 用 7 充当「未来版本」，但 7 已经合法 | 同上 |
| `test_project_io.py::test_ultraview_field_is_last_and_positional_construction_unchanged` | `ultraview` 后面新增了带默认值的 `recovery: str = ""`，按位置构造不受影响。「必须是最后一个字段」这一条钉得过死 | `02d15a61` |
| `ui/test_inspector.py::test_persistent_top_sections_match_contextual_card_breathing_room` | 「横坐标」从 `QGroupBox` 改成 `QWidget#timeXaxisGroup` + `_make_group_header`，测试按 `QGroupBox` 标题查找，抛 `StopIteration` | `76004b17` |
| `ui/test_native_signal_consumers.py::test_ordinary_hover_and_direct_read_use_same_nearest_sample` | 取最近实测点的读数现在加 `≈ ` 前缀，这是有意设计；同一提交改了相邻用例，漏了这条 | `76004b17` |
| `ui/test_pinned_cursor_facts.py::test_time_evaluate_missing_and_nonfinite_are_empty_not_zero` | 空通道返回一行 `diagnostic='无数据'`，值为 `None`，文本为空，不会显示 0。测试的本意「不显示 0」仍然成立；NaN/Inf 照旧返回 `()` | `02d15a61` |
| `ui/test_pinned_cursor_panels.py::test_live_p_button_pins_current_readout_not_button_coords` | 单跑时 `len == 1` 已经通过，失败的是 `x` 差 0.00065 s：实时游标吸附到最近采样点（52/199 s），P 固定的就是吸附后的读数，这正是用例名说的「固定当前读数」。分诊批跑里它报的是 0 条记录，修完后要在批跑中复核 | `3aa7b03d` |
| `ui/test_main_window_smoke.py::test_fft_time_non_uniform_auto_rebuilds_with_median_time_spacing` | 非均匀时间轴改用段均值采样率（100 Hz），不再用中位间隔（83.3 Hz） | `1a169dc2` / `61c53228`；用户 12-05 裁决「按平均采样率算」 |
| `ui/test_import_coordinator.py::test_filedata_full_time_scan_runs_off_gui_thread` | 测试用 `np.median(size=49_999)` 当「全量时间扫描」的探针。采样率改成均值后，这个探针永远不会触发，`observed == []`。断言的本意（扫描不在 GUI 线程）没有被证伪，只是没被测到 | 同上；入口是 `FileData._adopt_time_column_rate` |
| `test_loader_resource_limits.py::test_head_rpm_injection_admitted_before_interp` | 准入改成在 `parse_head_hdf(_admit_layout=…)` 里**一次性预留整文件**。实测预算 4095 B 时在 `np.interp` 之前就拒绝，4096 B 时放行。测试的前提「只解析的字节数不够注入」不再成立：小文件两者都落在同一个 4096 B 量级 | `df9f075b` |
| `ui/test_analysis_multiview_integration.py::test_fft_time_skip_missing_source_warns_without_short_signal_reason` | 文案从「源通道缺失或样本不足」改成「信号不可用，请检查通道和时间范围」，「信号过短」的断言仍然成立 | `d7636287`「Give users actionable error hints」 |
| `ui/test_analysis_multiview_integration.py::test_order_helpers_use_explicit_time_range` | 测试不传 `t_sig` 调 `_order_rpm_for`；非原生分支从 `63619b1c` 起**没有按 `time_range` 裁剪转速**，长度 1000 ≠ 250，返回 `None`。三个生产调用点都会传 `t_sig`，转速经 `prepare_order_speed` 对齐到已裁剪的信号轴，所以生产行为正确。但这个分支的 docstring 写着会按范围裁剪，实际没有做（见 §3 P-a） | `63619b1c` |
| `acquisition_ui/test_review_handoff.py::test_analyzer_load_file_delegates_to_load_one` | `load_file → _open_data_paths → _start_import_paths`，已经不经过 `_load_one`（普通打开走状态栏、复用空闲 reader）。`load_file` 的 docstring 还写着「Thin wrapper around `_load_one`」 | `a997b151`；spec `2026-11-25-ordinary-file-open-spec.md` |
| `ui/test_view_switch_reentrancy.py::test_switch_landing_inside_a_render_does_not_interleave` | 这 4 条都靠 patch `window_mod.QApplication.processEvents` 在渲染中途注入第二次切换。`deca6de4` 之后，View 恢复走 `defer_axis_finalize`，**不再开进度条，也不再 pump**，注入钩子一次也没有触发（`fired == []`）。重入的入口已经被移走，测试却测不到这一点；`TimeRenderGate` 本身失去了回归覆盖 | `deca6de4`（11-19） |
| `…::test_deferred_switch_keeps_each_view_window` | 同上：没有发生嵌套切换，停在 View 1 的 (10, 16) | 同上 |
| `…::test_last_switch_wins_when_several_land_in_one_render` | 同上 | 同上 |
| `…::test_closing_the_window_drops_a_parked_switch` | 同上：没有任何切换被挂起 | 同上 |

### 2.4 隔离缺陷（1 条，测试侧，抖动）

`test_extension_transaction.py::test_store_publish_retries_only_bounded_windows_contention[*]`：这条用例把**进程级**的
`time.sleep` patch 成 `pauses.append`。全量里有个更早用例泄漏的后台线程在跑 `sleep(0.05)` 轮询循环，patch 之后
sleep 立即返回，这个线程空转，把 `pauses` 刷到 1895 条（`assert 1895 == 1`）。两次全量命中的参数不一样
（`[5-2-3]`、`[32-1-2]`），单跑全绿。主要嫌疑是 `startup_feedback._background_reap_remainder`
（`while … : time.sleep(0.05)`），**待用 `threading.enumerate()` 确认**。

### 2.5 产品侧（3 条）

**P1：WAV 导入失败。** `ui/test_smart_default_weighting.py::test_load_one_registers_wav_as_audio_source_with_fs`
- 现象：导入子进程报 `av.error.EOFError … 初始化读取器`，`win.files` 为空。
- 根因（已二分）：PyAV 19.0.2 / FFmpeg libavformat 63 的格式探测，会把**严格周期**的 PCM WAV
  （1 kHz @ 48 kHz，每 48 个样本一周期）误判成别的格式。2400 点、48000 点都会失败；
  997 Hz、噪声、非整周期正弦都能打开；`av.open(p, format='wav')` 都能打开。
  `tests/test_audio_loader.py` 的信号恰好不是严格周期，所以没有发现。
- 判定：这是环境升级暴露的**真实产品缺陷**。现场确实会有严格周期的文件，比如信号发生器和声级校准器产生的
  1 kHz 标定音。

**P2：QSS 色值棘轮。** `ui_kit/test_qss_palette_ratchet.py::test_distinct_hex_literals_may_only_shrink`
- 不同的 6 位色值从 208 涨到 216：`a997b151` 新增 `#1f3b5b`；`76004b17` 新增 `#168b81 #2455ac #52657a #7d9cd5
  #bed3f6 #dce5ef #edf4ff`。
- 判定：产品违反护栏。测试注释写明「do not raise the ceiling」，修 QSS，不改上限。

**P3：FRF 参数卡节奏。** `ui/test_inspector.py::test_frf_compute_rows_keep_standard_32px_rhythm`
- 行间距 `[36, 36, 58, 36, 36]`：`e9d61cd5` 在「段长」和「重叠率」之间插了「异采样: [对齐后计算]」复选框行。
  58 = 18（复选框行高）+ 4 + 32 + 4，说明这一行没有对齐 32px 行高。
- 判定：倾向产品侧（新行不在设计节奏上），但需要你确认（§5 D1）。

## 3. 顺带处理的潜在产品问题（目前不可见）

| 编号 | 问题 | 处理 |
| --- | --- | --- |
| P-a | `_order_rpm_for(t_sig=None)` 的非原生分支接收 `time_range` 但不裁剪（`63619b1c` 删掉了 `_mask_time_range`），与 docstring 不符 | 恢复非原生分支的范围裁剪，与原生分支的 `TimeSpan` 对称。改动只有几行 |
| P-b | `load_file` 的 docstring 还写着「Thin wrapper around `_load_one`」 | 改写成现在的路由（`_open_data_paths`）；Cockpit 历史 spec 不动 |
| P-c | `author_update_requested` 信号里混着 `AuthorNudgeIntent`，靠协调器特判分流 | 本计划只修 harness；接缝清理另开题，不在本批（UltraView「只加固不重构」裁决） |
| P-d | FFT 时频跳过原因把「源通道缺失」和「样本不足」合成了一句 | 按 `d7636287` 的意图保留，见 D2 |

## 4. Task 拆分

通用规则：每个 Task 先跑自己的 owner 用例拿到**红**基线，修完转绿，再跑列出的护栏。
不跑全量；全量只在 Task 9 由一个协调者跑一次。修测试时**保留原断言的意图**，不靠放宽容差或删断言过关。

### Task 1 — pytest 9.2 嵌套 `approx`（7 条，只改测试）
- 改法：逐元素比较。外层断言长度，内层每个 tuple 用 `approx(tuple)`；刻度列表单独 `approx(list)`。
  容差保持原值。可以在 `tests/_helpers/` 加一个 `approx_seq(rows, **tol)` 小工具，避免每处手写循环。
- 另外：用 `grep -rn "approx(\[(" tests` 和 `grep -rn "approx(((" tests` 扫一遍，确认没有别的未红潜伏点
  （本批只红了这 7 条）。
- Owner：上面 7 个节点。护栏：无（只改测试）。
- Lesson：新增 `test-pytest-approx-no-nested.md`（Trigger：升 pytest / 写嵌套比较；Check：上面的 grep）。
  CLAUDE.md 里的「pytest 9.1.1」改成「9.2.0（12-04 升级）」，并说明这是 conftest 那条描述成立的版本前提。

### Task 2 — 替身与 harness 签名（5 条，只改测试）
- `test_task4_cache_invalidation`：`_Probe._fft_time_signal_for(self_, source, time_range=None)`，并加一条
  `inspect.signature` 一致性断言，让替身和生产签名不再静默漂移。
- 两条 FRF：改成通过产品的 `win._frf_canonical_params(state, fs)`（或同等的 pop 规则）构造 `FrfParams`，
  不再手动 `FrfParams(**ui_dict)`。
- UltraView harness：`_apply_updates` 对 `AuthorNudgeIntent` 改走 `apply_author_intent`，和
  `ultraview_coordinator._on_author_update` 的分流一致。
- Owner：5 个节点加 `tests/ui/test_ultraview_board_hit_routing.py` 全文件。

### Task 3 — 项目 schema 与 dataclass 契约（3 条，只改测试）
- `SUPPORTED_SCHEMA_VERSIONS == {1..7}`；「未知版本」改用 `max(SUPPORTED_SCHEMA_VERSIONS) + 1`，以后加版本不会再红。
- `ProjectDocument`：改成断言「`active_file, current_mode` 仍是前两个位置参数，且 `ultraview` 之后的字段
  都有默认值」，不再钉死「`ultraview` 必须是最后一个字段」。
- Owner：3 个节点加 `tests/ui/test_project_session.py`（项目读写的契约用例）。

### Task 4 — 游标读数三条（只改测试）
- `≈`：期望改成 `("≈ 1",)`，再断言 `sample_tooltip` 里有 `Δt` 和「≈ 取最近实测点」。
- 「无数据」：改成断言恰好一行，`current_value is None`，`diagnostic == "无数据"`，所有 `*_text` 里都没有 `"0"`；
  NaN/Inf 仍断言 `()`。再补一条断言：这样的样本 `_sample_has_result` 为假，P 不会固定出空记录。
- P 按钮：`expected_x` 改成实时读数的 x（吸附后的采样时间），同时断言它**不等于**按钮位置换算出来的 x。
  这条用例按名字的本意，校验的就是「读数，而不是按钮坐标」。
  修完把 `tests/ui/test_pinned_cursor_panels.py` 整个文件和 `t4b` 批次一起再跑一遍；如果再出现 0 条记录，
  单独开一项排查顺序依赖（`QCursor.setPos` / `_last_mouse_global`）。
- Owner：3 个节点加 `tests/ui/test_cursor_display_settings.py`。

### Task 5 — 采样率与导入（4 条：只改测试，外加 P-a、P-b 两处小的产品修正）
- smoke：改名为 `…_rebuilds_with_mean_time_spacing`，期望采样率由产品函数（`_adopt_time_column_rate` 用的同一个
  段均值规则）推出，不在测试里重新手写公式。
- import_coordinator：探针改到 `FileData._adopt_time_column_rate`（或它调用的段均值计算）上，断言它确实被调用
  且不在 GUI 线程。先用 `observed` 非空证明探针有效，再断言线程。
- HEAD 预算：先在大预算下 `load_hdf` 拿到 `full = budget.used_bytes`，再用 `full - 1` 断言抛
  `ImportResourceError`，且 `np.interp` 从未被调用。同时用 `full` 断言放行，证明边界确实卡在一次性预估上。
- order helper：测试按生产调用的形状补 `t_sig=t`；**产品侧 P-a**：恢复非原生分支的 `_mask_time_range`，
  再补一条 `t_sig=None` 的回归用例。
- acquisition handoff：断言 `load_file` 把路径交给 `_start_import_paths`（单文件、`allow_head_hdf_attempt=True`），
  不再断言 `_load_one`；**P-b**：更新 `load_file` 的 docstring。
- fft_time 文案：断言改成新文案的关键语义（「不可用」），保留 `"信号过短" not in msg`。如果 D2 选 B，再改产品。
- Owner：上面 6 个节点，加 `tests/test_import_limits.py tests/test_import_process.py tests/ui/test_import_coordinator.py`
  和 `tests/test_head_hdf*.py`。
  护栏：`tests/test_startup_import_boundary.py`（loader 被改到）。

### Task 6 — View 切换重入：恢复对 `TimeRenderGate` 的真实覆盖（4 条，只改测试）
- 背景：`deca6de4` 让 View 恢复不再 pump。pump 入口没有了，但 gate 仍然是第二道防线：渲染中途任何同步回调
  （信号、未来新加的 pump）触发的切换，都要靠它挂起。
- 改法：
  1. 新增一条**正向**用例，钉住 `_switch_view` 恢复期间 `window_mod.QApplication.processEvents` 调用次数为 0，
     把 `deca6de4` 的行为固定下来。
  2. 原来 4 条改成在**渲染中途的同步点**注入嵌套切换，比如 patch `window.canvas_time.plot_channels`（或
     `_render_view_to_canvas` 内部的第一个 canvas 调用），首次调用时执行 `_switch_view(2)`。断言保持不变：
     最新意图胜出；各 View 的 xlim/checked 不被串写；关窗时挂起的切换被丢弃。
  3. 每条先断言注入确实发生（`fired`）。不发生就直接红，不能再出现「钩子一次没触发也算通过」的空转。
- Owner：`tests/ui/test_view_switch_reentrancy.py` 全文件，加 `tests/ui/test_pg_timedomain_canvas.py::TestViewRestoreSettlement`。
- Lesson：更新现有的 View 切换重入条目，补一句「入口换了，测试注入点要跟着换，注入必须可证」。

### Task 7 — 测试隔离：contention 抖动（只改测试）
- 用 `threading.enumerate()` 在这条用例开头抓存活线程，确认泄漏的轮询线程来自哪条用例
  （先查 `startup_feedback._background_reap_remainder`）。修**泄漏源**的 teardown（stop event / join）。
- 用例本身：sleep 替身只记录本线程的调用，其他线程委托给真实的 `sleep`，不再全局截获。
- Owner：`tests/test_extension_transaction.py`，加上泄漏源所在的测试文件。
  验证：把泄漏源文件和本文件按全量顺序串起来跑 3 次（不是全量）。

### Task 8 — 产品修复（3 条）
**8a WAV 探测（P1）**
- `DataLoader.load_audio_video`：先按默认方式 `av.open`；遇到 `av.error.FFmpegError`（`EOFError` /
  `InvalidDataError`）且扩展名有明确的 demuxer（`.wav→wav`、`.flac→flac`、`.mp3→mp3` 等，表写在 loader 里）时，
  用 `format=` 重试一次。重试失败就抛原始错误，不吞异常。不改成「总是强制格式」，以免扩展名标错的文件被错误解码。
- 回归：`tests/test_audio_loader.py` 新增「严格周期 1 kHz@48 kHz」用例，修复前红、修复后绿；
  `tests/test_loader_resource_limits.py` 里假的 `av.open` 要能接受 `format=`。
- Owner：`test_audio_loader.py test_file_data_audio.py test_loader_resource_limits.py`，加上
  `test_smart_default_weighting.py::test_load_one_registers_wav_as_audio_source_with_fs`。
  护栏：`test_native_import_boundaries.py`、`test_startup_import_boundary.py`。
- Lesson：`import-ffmpeg-probe-periodic-wav.md`。

**8b QSS 色值（P2）**
- 8 个新色值逐个处理：并入现有 token 或 `CONTROL_QSS_TOKENS`；确实需要新 token 的写明理由。
  按 spec `2026-08-15-qss-consolidation-spec.md` §3.3 的规则，CIE76 dE ≤ 1.0 的直接合并到簇内最常用的写法。
  `76004b17` 的 7 个大多是游标设置 / 双游标标识用的蓝灰，先查它们在代码或测试里是否另有拼写（否决规则）。
- 验收：`MAX_DISTINCT_HEX_LITERALS` **不改**，计数回到 ≤ 208。目标是在同一提交里把上限往下调（如果合并后更低）。
- 护栏：`tests/ui_kit/test_qss_border_shorthand.py`、`tests/ui_kit/` 全目录。
  **Cocoa 真机**：改前改后对游标设置面板、普通打开状态栏两处截图，自动比对哈希和像素差，不交人工清单。

**8c FRF「异采样」行高（P3，按 D1 执行）**
- D1 选 A（推荐）：让该行的复选框外层容器达到 32px 行高（与其他行一样走 `_fit_field` 或固定高度的外壳），
  测试里把这一行加进 `rows`，断言 6 个间距都是 36。
- Owner：`tests/ui/test_inspector.py -k "frf"`，加 `tests/ui/test_frf_*.py`。Cocoa 真机截图对比。

### Task 9 — 收口（一个协调者执行）
- 先跑各 Task owner 的并集，再按 `scripts/run_test_gate.py --full-suite` 跑**一次**全量（两段串行）。
  跑前跑后对账 `HEAD` 和脏文件。
- 期望：主体 0 failed（若 Task 7 的泄漏源没找到，允许 contention 那条再抖，必须注明）；`tests/acquisition_ui` 0 failed。
- 更新报告 §6.2，并在 `../reviews/2026-08-15-post-v8-batch-review.md` §6 追加本次分诊表（与 12-05 游标跟进分诊并列）。

## 5. 需要你决定

- **D1（P3）**：「异采样」复选框行要不要对齐 32px 节奏？
  - A（推荐）：对齐，测试把这一行纳入。
  - B：认为复选框行可以更矮，测试只断言原来那 6 个控件的高度，不再断言间距。
- **D2（P-d）**：FFT 时频跳过时，要不要区分「源通道缺失」和「样本不足」？
  - A（推荐）：维持 `d7636287` 的统一文案，只改测试。
  - B：产品侧拆成两种原因，测试保留「源通道缺失」。
- **D3**：执行顺序。推荐先做 Task 8a（唯一用户可见的缺陷），再做 1–7（纯测试，可以并行），8b/8c 需要真机，
  最后做 9。

## 6. 不在本计划内

- `test_inspector.py` 残留约 1,300 个控件（报告 §6.1，属于产品弹层没有父对象，单独立项）。
- `_forget_tool_dialog_if_current` 去掉 `sender()` 依赖（报告 §6.3）。
- UltraView 的 nudge 信号接缝（P-c）。
- `.state/full-suite-leak/` 下的两个 worktree：Task 9 用完后再 `git worktree remove`。

## 7. 执行记录（2026-12-06）

全部在 HEAD `8cd9c4ed` 的工作区上完成，未提交。

| Task | 结果 |
| --- | --- |
| 8a WAV | `loader.AUDIO_VIDEO_DEMUXERS` + 探测失败后按扩展名 demuxer 重试一次，仍失败抛探测的原始错误。新用例（严格周期 1 kHz@48 kHz、幅值 0.25）改前红、改后绿；另钉「只重试一次 / 保留原始错误 / 未知扩展名不盲试」。实测还发现幅值有关：同频率幅值 0.5 能探测，0.25 不能。 |
| 1 嵌套 approx | `tests/_helpers/approx_nested.py` + `tests/test_approx_nested_helper.py`（含「普通 approx 仍拒绝嵌套」哨兵）。7 处替换，容差不变。 |
| 2 替身 | task4 探针补 `time_range=` 并加 `inspect.signature` 一致性断言；FRF 两条改走 `win._frf_canonical_params`；UltraView harness 按协调器分流 `AuthorNudgeIntent`。 |
| 3 schema | `{1..7}`；未知版本改用 `max(SUPPORTED)+1`；`ProjectDocument` 改钉「`ultraview` 及之前的字段顺序不变、之后都有默认值」。 |
| 4 游标 | `≈ 1` + tooltip；「无数据」行（02d15a61 的有意设计，计划里「`_sample_has_result` 为假」那条补充断言与它矛盾，**未加**）；P 按钮断言吸附后的实时读数，并确认不是按钮坐标。0 条记录的现象是批跑里前一条失败用例没关画布造成的，修好前序后批跑复核通过。 |
| 5 采样率/导入 | smoke：产品按 Fs 字段（段均值）分析、不再按中位间隔重估（spec 12-05 D3），断言改为 Fs 字段值并显式否定中位数规则；import 探针改到 `FileData._adopt_time_column_rate`；HEAD 预算改钉「整文件预留 − 1 拒绝且未插值 / 恰好放行且插值」；FFT 时频文案按 D2=A；order：P-a 只在 `t_sig is None` 时恢复范围裁剪（带 `t_sig` 时保留全量转速，避免边缘覆盖变差），测试同时覆盖两种调用；acquisition：断言走 `_start_import_paths`，P-b docstring。 |
| 6 View 重入 | 注入点改到 `_plot_time_on_canvas`，每条断言 `fired == [True]`（门禁忙时落地）；新增「View 恢复零 pump」。变异检查：让 `_switch_view` 绕过门禁后 interleave / deferred / close 三条变红；last-wins 不变红（捕获抑制独立兜住），补了「各 View 选择与窗口不被串写」断言。 |
| 7 contention | **根因与计划推测不同**：不是某条用例泄漏的线程，而是 `run_test_gate.py` 注入插件的栈转储线程用 `time.sleep(0.05)` 轮询（只在门禁下存在，所以裸 pytest 永不复现）。watcher 改 `Event.wait`，并加守卫用例；两条用例只 patch `transaction` 模块的 `time`。用一个 `time.sleep(0.05)` 轮询守护线程 A/B：旧写法红、新写法 3/3 绿。 |
| 8b QSS | 216 → 208，上限不变。dE 0.6 ×2 合并、`#edf4ff` → `{{VIEW_MENU_SELECTED_BG}}`（同值）；其余 5 个没有 dE ≤ 1.0 邻居，并入最近既有写法或语义 token（dE 1.8–10.4）。Cocoa 前后对比：`../verify/2026-12-06-known-red-visual/`。 |
| 8c FRF 行 | 复选框放进 `CONTROL_HEIGHTS["base"]` 外壳 `#frfAlignThenComputeRow`；测试纳入该行，6 个间距都是 36，复选框垂直居中。Cocoa 对比同上。 |
| 漏派 | §2.3 的 `test_inspector.py::test_persistent_top_sections_match_contextual_card_breathing_room` 没有分到任何 Task，聚焦并集时发现，改为按 `timeXaxisGroup` 查找横坐标组。 |

Lessons：新增 `import-ffmpeg-probe-periodic-wav`、`test-pytest-approx-no-nested`、`test-global-sleep-patch-catches-daemon-threads`；更新 `pyqt-ui/2026-08-15-progress-pump-makes-the-render-reentrant`（第 6 条：入口移走，注入点跟着移，注入必须可证）。CLAUDE.md 的 pytest 版本注记同步为 9.2.0。

### 7.1 验证

- 聚焦并集（`select_test_gate --from-diff` 的 owner + 各 Task 护栏）：`.state/test-runs/20261206T033454-pid113/`，2849 passed / 1 failed（即上面漏派的那条，修后单跑通过）。
- 全量（`run_test_gate.py --full-suite`），HEAD `8cd9c4ed`，前后工作区指纹一致：
  1. `20261206T034549-pid4431`：门禁默认硬超时 1500 s，跑到 62% 被终止，`UNVERIFIED`；已跑部分 0 失败。
  2. `20261206T041129-pid9649`：主体跑到 98%（`tests/ui_kit/test_motion_button.py` fixture 里 `qApp.setStyleSheet`）**段错误**，`UNVERIFIED`；此前 0 失败。没有生成原生崩溃报告。
  3. `20261206T045918-pid16512`：完整跑完。主体 15518 passed / 6 failed / 83 skipped（47:10），`tests/acquisition_ui` 372 passed / 1 failed。**7 条失败全部是我挂的只读控件清单探针造成的**：`PYTEST_ADDOPTS=-p widgetinventory` 被这些用例启动的子进程 pytest 继承，而子进程没有探针路径（失败文本都是 `Error importing plugin "widgetinventory"`）。7 条去掉探针后单独重跑全绿。原 33 条全部通过（3 条按新名字）。
- 结论：33 条既有红已清零；本次没有新增的可复现失败。第 2 次运行的段错误只出现一次，第 3 次同一位置未复现。探针显示进入 `tests/ui_kit` 时存活约 2,700 个控件（其中 25 个孤立 `PersistentTop`、99 个 `QFrame`、59 个 `QMenu` 顶层窗口），每次全局换样式表都要重刷它们，与报告 §6.1 的控件泄漏同类，记为待查，不算本批引入或已排除。
- 门禁的两个使用坑（已记）：全量要显式给 `--hard-timeout-seconds`（默认 1500 s 不够当前 47 分钟的主体）；调用 `run_test_gate.py` 的外层 shell 命令行里不能出现 `pytest` 字样，否则 preflight 把自己判成重叠进程拒绝启动。
