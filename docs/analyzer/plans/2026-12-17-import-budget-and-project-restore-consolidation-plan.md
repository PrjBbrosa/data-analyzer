# 导入预算与 CAN/DBC 打开流程收敛实施计划

2026-12-17 · **已关闭（2026-12-22，用户决定）**，不再实施，见[稳定化整合计划](2026-12-22-stability-consolidation-plan.md) §4 · 基线 `8f580a0d` · [设计文档](../specs/2026-12-17-import-budget-and-project-restore-consolidation-spec.md)

## 需要用户决定

| | 问题 | 建议 |
| --- | --- | --- |
| D1 | 是否授权，以及做哪一半 | 两半都值得做。预算部分为 T2–T4，CAN/DBC 部分为 T5–T7，互不依赖。只做一半时选后者 |
| D2 | HEAD HDF 和 BLF 是否改为整个作业树采样 | 不改。读数会变，需要在 Windows 重新测量和校准，应另立任务 |
| D3 | 是否删除无调用方代码和只供测试使用的回退，并修复 CAN 探针脚本 | 删除并修复。不同意时跳过 T5，T6 将这些代码一并搬走 |
| D4 | CAN/DBC 内部步骤是否在窗口上保留旧名字 | 不保留，测试随搬移迁到 `window._can_import`。弹窗方法和四个对外入口保留在窗口上 |

## 通用约定

- `PYTEST` 指 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。在 worktree 中把 `.venv/bin/python` 换成主仓库的绝对路径。
- 每个任务单独提交，可以单独交付。回退方式为 `git revert` 该提交；有后续依赖时从后往前回退，依赖写在任务里。
- 开工前核对 `git status` 和任务涉及的行号。涉及文件有其他会话的改动时先停。
- 不跑全量。本计划不属于跨边界大重构的全量条件，若随发版合并，由发版统一跑一次。
- 护栏组 `GUARD`：`tests/ui/test_main_window_state_ownership.py tests/ui/test_import_boundaries.py tests/ui/test_no_lambda_signal_connections.py tests/test_startup_import_boundary.py tests/test_native_import_boundaries.py tests/test_batch_render_import_boundary.py`

## T0 聚焦基线

只记录，不改文件。基线上已测得：

| 组 | 用例 | 结果 |
| --- | --- | --- |
| `IO` | `tests/test_import_limits.py tests/test_import_process.py` | 203 通过，2 跳过，41 s |
| `OPEN` | `tests/ui/test_import_coordinator.py tests/ui/test_import_coordinator_local.py tests/ui/test_blf_open.py tests/ui/test_asc_can_open.py` | 145 通过，25 s |
| `DBC` | `tests/ui/test_dbc_choice_dialog.py tests/ui/test_blf_batch_import.py tests/ui/test_batch_blf_dbc_context.py` | 与三个 UI 护栏合跑 84 通过，28 s |
| `RESTORE` | `tests/ui/test_project_session.py -k "dbc or can_ or restore or open_project"` | 46 通过，18 s |
| `HANDOFF` | `tests/acquisition_ui/test_review_handoff.py` | 1 条既有失败，已随 2026-12-17 评审修复解决 |

- [ ] 实施起点不是 `8f580a0d` 时重跑这五组，记录新读数。

## T1 补特征测试

**文件**　`tests/test_import_process.py`、`tests/ui/test_dbc_choice_dialog.py`、`tests/ui/test_project_session.py`

现有用例已覆盖三种机制的低内存停止、超时差异、BLF 重查和 DBC 摘要恢复，不重复写。以下是检索后没有找到断言的行为：

- [ ] 失败详情中的峰值说明。BLF 为「直接子进程工作集采样峰值（不含后代进程）」，其余为「已采样的工作集峰值」。
- [ ] 预热进程。HEAD HDF 和 BLF 会向预热读取器领取进程，常用格式尝试和 `estimate_import_memory` 不会。
- [ ] 采样来源。替换两种采样函数，断言三种机制和估算各自用到哪一个，Windows 和 macOS 分支都用参数化模拟。
- [ ] 工程恢复的四种 DBC 提示：两处位置都存在、摘要不完整、没有保存组合、重新定位后内容不一致。断言提示语、按钮能否打开和恢复后的未保存状态。
- [ ] 先在未改动的产品代码上全部通过，再单独提交。

**运行**　`PYTEST tests/test_import_process.py tests/ui/test_dbc_choice_dialog.py -q`，以及 `RESTORE`。只改测试，不需要护栏。

**回退点**　删除新增用例，无其他影响。

## T2 合并监督分支

**文件**　`mf4_analyzer/io/import_process.py`

- [ ] 增加 `_Supervision` 和唯一的构造函数。原有的 `blf_guard`、`monitor_worker`、`guard`、`reserve`、`receive`、`worker_budget` 判断全部移入。
- [ ] `_run_import` 的启动、采样、失败说明、接收和完成日志改读字段。检查的先后顺序不变：监测就绪、身份复核、启动余量、写请求。
- [ ] BLF 在取得槽位后仍调用 `limits.before_start`，用返回的额度重建 `_Supervision`。
- [ ] 不改 `run_import` 的签名、模块级函数名和 `import_limits.py`。
- [ ] 确认 `_run_import` 内不再出现对 `HeadHdfAttempt`、`ImportMemoryAttempt`、`BlfDecodeLimits` 的判断。

**运行**　`IO`、`tests/ui/test_blf_open.py`、`tests/test_startup_import_boundary.py tests/test_native_import_boundaries.py`。

**Windows**　在 Windows x64 源码环境跑 `tests/test_import_process.py`。未跑之前任务状态写「macOS 通过，Windows 未验证」。

**回退点**　单文件提交，不依赖后续任务。

## T3 合并一次性授权

依赖 T2。

**文件**　`mf4_analyzer/io/import_process.py`、`mf4_analyzer/ui/main_window/import_coordinator.py`、`mf4_analyzer/ui/main_window/_project_io_mixin.py`、`tests/test_import_process.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、`tests/acquisition_ui/test_review_handoff.py`

- [ ] 增加 `OneTimeGrant`，把 `run_import` 开头的合法性检查移入它和 `run_import` 的单一检查。错误类型和消息不变。
- [ ] `run_import` 用 `grant` 取代 `head_hdf_attempt`、`expected_snapshot`、`import_attempt`、`attempt_validate`、`attempt_transform`。生产中只有 `_Supervisor.run` 使用它们，不留兼容参数。
- [ ] `_Supervisor`、`_start_call`、`_RunRelay` 改为携带一个授权。HEAD HDF 的 `transform` 仍由 `_Supervisor` 在 broker 返回后执行。
- [ ] `allow_head_hdf_attempt` 与 `allow_import_attempt` 合并为 `allow_one_time_attempt`。工程恢复和批处理仍不传。
- [ ] 同一提交迁移测试里的假 broker。`test_review_handoff.py` 的断言改为新开关，既有失败随之消除。若该失败已由其他提交修好，只更新名字。

**运行**　`IO`、`OPEN`、`HANDOFF`、`tests/ui/test_load_progress_and_heavy_confirm.py`、`GUARD`。

**回退点**　回退本提交即恢复旧签名，T2 可以保留。

## T4 明确重试路线

依赖 T3。

**文件**　`mf4_analyzer/ui/main_window/import_coordinator.py`

- [ ] 用一个冻结值表示路线和决定，取代 `format_key is None` 的隐含含义。
- [ ] `_advance` 的资源分支移入一个方法。弹窗使用传入的决定，只在用户重查后更新，消除 `_present_resource_dialog` 里的第二次计算。
- [ ] 保留超时差异、焦点顺序、诊断内容和 `_last_call` 的内容。`_present_resource_dialog` 被 `_project_io_mixin.py:977` 调用，保持可用。

**运行**　`OPEN`、`tests/ui/test_import_recovery_followup.py`、`GUARD`。

**人工外观**　弹窗文字和布局未变，不需要重拍截图。若测试显示文案有任何差别，视为回归。

**回退点**　单文件提交。

## T5 清理失效代码和打桩

需要 D3 同意。独立于 T2–T4。

**文件**　`mf4_analyzer/ui/main_window/_project_io_mixin.py`、`scripts/probe_can_log_open.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/ui/test_dbc_choice_dialog.py`、`tests/ui/test_import_coordinator_local.py`

- [x] 删除 `_load_blf_batch` 和 `_ask_blf_dbc_mismatch_action`。已随 2026-12-17 评审修复完成。
- [ ] 把走 `discovery is None` 回退的测试改为先取得 discovery，再删除这些回退、`_new_dbc_candidate`、`_candidate_blf_dbc_paths` 和 `_auto_dbc_candidate_sets`。若某条测试保护的是真实行为，把断言移到 `tests/test_blf_dbc_discovery.py`。
- [ ] 去掉两处无效打桩。去掉后用例应照常通过，否则说明它依赖别的前提，先查清。
- [ ] `scripts/probe_can_log_open.py` 改为替换 `_choose_dbc_for_log`，对指定 DBC 返回打开选择。用一份合成 BLF 跑 `timing --modes cold --reps 1`，结果不再是 `FAILED`。

**运行**　`OPEN`、`DBC`、`RESTORE`、`tests/test_blf_dbc_discovery.py tests/test_blf_dbc_candidates.py tests/test_blf_dbc_library.py`。

**回退点**　单独回退，不影响 T6 的做法，只增加搬移量。

## T6 逐字搬移 CAN/DBC 步骤

**文件**　新建 `mf4_analyzer/ui/main_window/can_import_coordinator.py`；修改 `_project_io_mixin.py`、`window.py`、`scripts/test_gate_routes.json`、`tests/_helpers/dbc_choice.py` 以及打桩被搬方法的测试

- [ ] 在 `window.py` 中紧接 `_wwt_import` 创建 `self._can_import = CanImportCoordinator(self)`，位置须早于导航器信号连接。
- [ ] 搬移下列方法，方法体只把 `self` 上的窗口成员改为 `self._window`。不改参数、顺序、文案。
  - 扫描与发现：`_auto_probe_dbc_sets`、`_scan_can_log_steps`、`_discover_dbc_steps`、`_discover_dbc_selection_steps`、`_read_project_dbc_digests`、`_resolve_project_dbc_alternatives`
  - 候选、探测与选择：`_import_dbc_choice_steps`、`_probe_dbc_candidate_steps`、`_probe_dbc_steps`、`_dbc_candidates`、`_dbc_folder_rule`、`_add_nearby_combination_steps`、`_conflict_keys_to_skip`、`_note_failed_dbc_candidate`、`_dbc_choice_views`、`_dbc_log_facts`
  - 预算与复核：`_refuse_can_decode_over_budget`、`_validate_can_attempt`
  - 记录与提示：`_canonical_blf_dbc_paths`、`_remember_blf_dbc_paths`、`_skipped_messages_notice`、`_dbc_set_display_name`、`_record_dbc_choice`、`_toast_can_decoded`、`_close_replaced_can_sources`
  - 对外入口的实现：`_change_can_log_dbc`、`_drop_dbc_folder_rule`、`resolve_blf_dbc_paths_for_batch_async`、`resolve_blf_dbc_bindings_for_batch_async`
- [ ] 窗口上原样保留 `_choose_dbc_for_log`、`_confirm_project_dbc_exclusions`、`_ask_blf_dbc_error_action`、`_ask_blf_batch_dbc_action`、`_ask_blf_batch_mismatch_action`、`_prompt_blf_dbc`、`_format_blf_dbc_paths`、`_blf_dbc_settings`、`_is_can_log_path`，并保留四个对外入口的一行转发。`methods = {` 表留在 mixin。
- [ ] 同一提交迁移测试打桩：`_scan_can_log_steps`、`_import_dbc_choice_steps`、`_discover_dbc_steps`、`_dbc_candidates`、`_auto_probe_dbc_sets`、`_probe_dbc_steps`、`_dbc_choice_views`、`_dbc_log_facts`、`_refuse_can_decode_over_budget`。完成后 `grep` 测试和脚本，确认没有对窗口设置这些旧名字。
- [ ] 路由表增加 `can_import` 项，source 为新文件，owner 为 `DBC`、`OPEN`、`RESTORE` 所列文件，boundary 为三个 UI 护栏。`_project_io_mixin.py` 目前没有路由，选测会报未映射，一并归入此项。
- [ ] 用 `git diff --color-moved=dimmed-zebra` 复核，未标为搬移的行都要能说明原因。

**运行**　`OPEN`、`DBC`、`RESTORE`、`tests/ui/test_wwt_import_flow.py tests/ui/test_mf4_native_product_path.py tests/ui/test_mf4_native_project_migration.py`、`tests/ui/test_qt_fixture_lifecycle.py`、`tests/test_test_gate_selection.py`、`tests/test_packaging_imports.py`、`GUARD`。

**回退点**　整体回退即可。T7 未做时，这一步也可以单独交付。

## T7 用意图和结果取代长参数

依赖 T6。

**文件**　`can_import_coordinator.py`、`_project_io_mixin.py`、`tests/ui/test_dbc_choice_dialog.py`、`tests/ui/test_blf_batch_import.py`、`tests/ui/test_project_session.py`、`tests/ui/test_wwt_import_flow.py`

分三个提交，每个提交后都跑下面的用例。

- [ ] **T7a** 增加 `CanOpenIntent` 的四个构造入口，改造四处调用。`_restore_load_kwargs` 改为返回意图和采样率。`_restore_source_key` 的去重依据不变。
- [ ] **T7b** 把 `_import_one_steps` 中 CAN 的准备部分移入协调器，返回 `CanOpenPlan`。取消返回空，预算拒绝仍放进 `preflight_error`。`can_source_kind`、警告顺序和元数据键不变。
- [ ] **T7c** 将 `_import_dbc_choice_steps` 拆为自动匹配、弹窗循环和 `ProjectDbcChoice`，以返回值取代 `probes_out` 和 `choice_out`。批处理的 `coordinator` 和 `require_complete_supplied_match` 保留含义。

工程恢复判断 DBC 是否更换的条件（`_project_io_mixin.py:3397`–`:3408`）可以在 T7a 提为同文件的纯函数。写入 `rebound_dbc_fids` 的位置不动。

**运行**　`OPEN`、`DBC`、`RESTORE`、`tests/ui/test_wwt_import_flow.py tests/ui/test_mf4_import_flow.py`、`GUARD`。

**真机**　在 macOS 上用一份 BLF 加 DBC 走四种打开方式，另走一次移走 DBC 后的工程恢复，确认弹窗、提示和未保存标记与改动前一致。样本用合成文件。

**回退点**　三个提交可从后往前逐个回退。

## 收尾

- [ ] 按规格的指标表重新测量并写入本计划。达不到的写明原因，不为凑数继续搬移。
- [ ] 更新两份文档的状态。若实施中发现新的非显然问题，按模板写 lessons 条目。
- [ ] `CLAUDE.md` 和 `AGENTS.md` 的架构说明是否补充新协调器，由用户决定。
