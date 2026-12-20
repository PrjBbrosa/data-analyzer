# 第二波优化计划 · 导入取消、DBC 变化与关窗保护

2026-12-20 · 已执行，见[复验记录](../verify/2026-12-20-architecture-wave-2.md) · 依据[第一、二波优化报告](../reviews/2026-12-20-architecture-waves-1-2-optimization-report.md)，接续[第二波实施计划](2026-12-20-architecture-wave-2-import-project-plan.md)。

**`dbc_selection.py` 和 `project_restore.py` 的拆分保留，本计划只修行为。** 共 7 项：1 项是第二波新引入的回归，5 项原来就有，1 项是选测路由缺口。T1 必须在第二波提交前完成，T2、T3 会让人读错数据，排在其后。全部通过后再评估第三波。

| 任务 | 级别 | 来源 | 修好后的结果 |
|---|---|---|---|
| T1 请求跟随被替换的 View | P1 | 第二波新增；WWT 排队一项原有 | 页面还在，正在读取和排队的文件就不会被取消 |
| T2 MAT 分组冲突 | P1 | 原有 | 旧采样率不再套到陌生分组，并提示用户 |
| T3 多选 CAN 日志期间 DBC 变化 | P1 | 原有 | 同一批不会悄悄按两种倍率解码 |
| T4 取消恢复后立即关窗 | P2 | 原有 | 留下的数据会再询问一次，取消后窗口可继续使用 |
| T5 注册失败后的回滚 | P2 | 原有 | 报告失败的文件不会留在列表里或写进工程 |
| T6 选测路由 | P3 | 第二波新增及原有缺口 | 只改一个文件时也能选到直接相关的用例 |
| T7 文档和收尾 | 无 | 无 | 经验条目、更新说明和验收记录一致 |

T1 至 T5 都已在隔离副本中做过原型，结果见 §9。参考补丁在 `.state/architecture/w2-optimization/reference.patch`，复现脚本在同目录的 `repro/`，两者都不入库。补丁用于对照，仍按任务逐项实施和验证。

## 1. 范围与约定

- 只改下文列出的函数，不继续拆模块。`_open_project_restoring`、`open_project`、`close_project`、`close_all` 保持原位。
- WWT 横轴是物理量而游标按秒显示的问题，归入时域绘图后续，不在本计划处理。第三波内容也不提前做。
- 行号取自 HEAD `15d6db12` 加当前未提交的第二波改动，执行时以函数名为准。
- 每个任务先写失败用例，确认在现有代码上变红，再改代码。`repro/` 中的脚本只打印结果、没有断言，不能直接当测试提交。
- 先保存第二波现状的指纹和差异，再开始 T1。每个任务单独留差异，便于逐项撤回。只有获得授权才提交，提交时不带入其他会话的文件。
- 测试命令统一使用以下前缀，后面接各任务列出的文件。不跑全量。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q
```

### 需要知道的四个默认选择

本次采用以下四项默认选择。

| 问题 | 默认做法 | 原因 |
|---|---|---|
| WWT 展开成多个 View，后面排队的文件挂到哪里 | 占用原空页的那个 View | 这是用户导入时所在的位置 |
| 批量途中 DBC 内容变了怎么办 | 弹出现有的逐文件对话框，可重选、跳过或停止 | 与同批文件不匹配时的处理一致 |
| 取消恢复后关窗，留有部分数据 | 再询问一次 | 第一次询问时这些数据还没有出现 |
| MAT 剩下的最后一对没有共同通道 | 判为“来源对应关系无法确认” | 这一级本来就不套用会改变数值的设置 |

## 2. T1 请求跟随被替换的 View

**问题**　[`is_valid`](../../../mf4_analyzer/ui/main_window/import_coordinator.py#L367) 要求目标必须是同一个 View 对象。页面变空后重置、热图接管空页、WWT 接管空页都会换成新对象，但页面并没有删除，请求于是被误判取消，界面也没有提示。

- [x] 在 `ImportCoordinator` 增加 `transfer_target`，同时处理当前请求和排队请求，覆盖所有分区。用它取代 `ImportRequest.replace_wwt_target`，后者删除。

```python
def transfer_target(self, old_view, new_view):
    """An in-place View replacement keeps the slot; its imports follow."""
    for request in (self._active, *self._queue):
        if (request is not None and request.target_view_ref is not None
                and request.target_view_ref() is old_view):
            section, _view_id, pane = request.target
            request.target = (section, new_view.view_id, pane)
            request.target_view_ref = ref(new_view)
```

- [x] 接入三处替换，移交都要早于 `views_changed` 信号。

| 位置 | 做法 |
|---|---|
| [`_channel_scope_mixin.py:607`](../../../mf4_analyzer/ui/main_window/_channel_scope_mixin.py#L607) | 在 `_view_focus.transfer` 之后立即移交。前面的重置使用 `emit=False`，顺序安全 |
| [`heatmap_multichannel.py` 的 `publish`](../../../mf4_analyzer/ui/main_window/heatmap_multichannel.py#L352) | 在 `append_states_atomic` 校验通过后、替换前回调移交。拒绝或抛错都保留原目标 |
| [`_project_io_mixin.py:1572`](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L1572) | `before_replace` 改传 `self._imports.transfer_target` |

热图不能等发布完再移交。原型第一版这样写，信号处理期间触发一次取消检查，文件仍然丢失。

**不要这样改**

- 不要退回只比较 View ID，否则迟到的导入又会挂到复用 ID 的新页。
- 不要在 `_reset_empty_workspace_session` 或 `reset_to_defaults_preserving_ids` 中移交。最后一个来源关闭后，请求仍应作废，由 `test_closing_last_source_retires_active_and_queued_imports_despite_ultraview_id` 看守。

**先写的失败用例**　放在 `tests/ui/test_import_registration_contract.py`，同时检查文件、所属 View、请求终态和提示。

| 用例 | 现状 | 通过条件 |
|---|---|---|
| View 1 有 a，View 2 有 c，向 View 1 读取 b 时关闭 a | b 被取消 | b 成功，挂在 View 1 |
| 一次导入 1、2、3，读取 2 时关闭 1 | 2、3 都没加载 | 2、3 成功 |
| 时频空页读取 b 时，用两个通道新建热图 | b 被取消 | b 成功，挂在接管后的 View |
| 同上，并在 `views_changed` 期间调用一次 `_check_target` | b 被取消 | b 成功 |
| 同上，但热图发布被拒绝 | b 成功 | 仍然成功，锁住移交退回 |
| 文件卡片更换 DBC，后面排着 next.csv | 两个请求都报取消，next.csv 没有读取 | 两个都成功 |
| 空页导入 WWT，后面排着 next.csv | next.csv 被取消 | next.csv 成功，挂在占用原空页的 View |

**检查**　`tests/ui/test_import_registration_contract.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_wwt_import_flow.py`、`tests/ui/test_wwt_view_import.py`、`tests/ui/test_blf_open.py`、`tests/ui/test_heatmap_*.py`、`tests/ui/test_time_view_ownership.py`、`tests/ui/test_main_window_state_ownership.py`

## 3. T2 MAT 分组冲突

**问题**　[`match_project_sources`](../../../mf4_analyzer/ui/project_source_match.py#L143) 把剩下的最后一对直接判为 `sole`。MAT 重新导出后，原来手动设为 80 Hz 的分组会配到一个毫无关系的新分组。实测新分组的末尾时间从 14.95 秒变成 3.74 秒，没有任何提示。

- [x] 最后一对同时满足以下三条时返回 `LEVEL_UNVERIFIED`，否则保持 `LEVEL_SOLE`。
  1. 双方都有拆分来源标识，即 `_split_identity(group_id)` 非空。
  2. 保存的 `loader_channels` 非空。
  3. 保存的通道与载入的通道没有交集。
- [x] 更新模块开头对第 3、4 级的说明。
- [x] 不改 `root` 单来源、没有通道清单的旧工程，也不改部分通道改名的情况。这些仍按 `sole` 处理。

**先写的失败用例**

- `tests/test_project_source_match.py`：上述冲突为 `unverified`。另加三条反例，分别是 `root` 来源、通道清单为空、仅部分通道相同，都保持 `sole`。
- `tests/ui/test_project_session.py`：用真实 MAT 走一次保存、重新导出、打开。新分组不套用 80 Hz，健康提示列出该来源，保存的采样率没有写进新分组。

原型中，View 仍勾选着新分组里不存在的旧通道 `rack`。这不会画出错误数据，本任务不扩大处理。执行时确认再次保存会走现有的降级提示，如果不会，单独登记。

**检查**　`tests/test_project_source_match.py`、`tests/ui/test_project_restore.py`、`tests/ui/test_project_session.py`、`tests/ui/test_mf4_native_project_migration.py`

## 4. T3 多选期间 DBC 内容变化

**问题**　[`_start_import_paths`](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L766) 选择“统一选择 DBC”后只记住路径。读完第一个文件后 DBC 被改写，第二个文件就按新内容解码。实测同样的原始帧，第一个文件读出 20，第二个读出 40，只问过一次，没有提示。批处理入口已经比较内容摘要，普通打开没有。

- [x] 增加局部变量 `shared_binding`。每个文件探测成功后，用 `replace(binding, excluded_keys=())` 去掉逐文件的排除项，再比较 `configuration_digest`。
- [x] 摘要不同就调用 `_ask_blf_batch_mismatch_action`，传 `code="dbc_changed"`。对话框标题为“DBC 内容已变化”，正文说明前面的文件用的是另一份内容。这项判断要先于正常匹配。
- [x] 只有决定打开该文件时才更新 `shared_binding`。用户重选后把 `probe` 和 `shared_binding` 一起清空，重新探测。
- [x] 探测失败或没有 `dbc_binding` 时沿用现有分支，不能当成内容变化。

**不要这样改**

- 不比较修改时间，文件内容可以在时间不变时改写。
- 不自动替换已经载入的文件，也不把这次选择带到下一批。
- 探测与解码之间的变化已有保护，不另做一套。

**先写的失败用例**　放在 `tests/ui/test_blf_batch_import.py`。三个 BLF 共用一个 DBC，读完第一个后改写倍率并恢复修改时间。

| 用户选择 | 通过条件 |
|---|---|
| 重选 | 第二、三个按新内容解码，第三个不再询问 |
| 跳过 | 跳过第二个。第三个若仍是新内容，再次询问 |
| 停止 | 只保留第一个 |
| DBC 没有变化，但各文件的排除项不同 | 不弹出变化提示 |

**检查**　`tests/ui/test_blf_batch_import.py`、`tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、`tests/ui/test_batch_blf_dbc_context.py`、`tests/ui/test_dbc_selection.py`、`tests/test_can_multi_dbc.py`

## 5. T4 取消恢复后立即关窗

**问题**　工程恢复途中点取消，再马上关窗时，第一次保存检查发生在部分数据留下之前。读取结束后，[`_resume_close_after_imports`](../../../mf4_analyzer/ui/main_window/window.py#L6164) 直接继续关窗，跳过询问，已保留的文件随窗口一起丢失。

- [x] 在 `ProjectDirtyState` 增加 `close_confirmed_revision`。`closeEvent` 通过保存检查后，记录当时的 `revision`。
- [x] 读取结束后用零延时回调继续关窗。在关窗入口复核未保存修改及确认版本，必要时调用 `self._imports.reopen()` 并重新询问。这样也覆盖 finished 后、drained 前再次关窗。clear 和 adopt_restored_session 会清除旧确认，防止版本号复用。
- [x] 在 `ImportCoordinator` 增加 `reopen()`。它只在已关闭、没有任务、宿主仍在时生效，恢复 `closing`、目标检查计时器，并重建预热读取器。旧请求已随 `generation` 作废，不恢复。
- [x] 不在 `closeEvent` 中直接去掉 `closing` 判断，否则没有新变化时也会连问两次。

**先写的失败用例**　放在 `tests/ui/test_project_dirty_guard.py` 或 `tests/ui/test_project_replacement_contract.py`。测试开始前先记录原工程的字节。

| 操作 | 通过条件 |
|---|---|
| 恢复部分来源后取消并关窗，第二次询问选“取消” | 窗口保留，`closing` 为假，能继续导入，能另存为 C |
| 同上，第二次询问选“不保存” | 窗口关闭，不再询问第三次 |
| 同上，第二次询问选“保存” | 走另存，不会写回 A 或 B |
| 普通导入途中关窗，第一次已选“不保存”，之后没有新变化 | 总共只问一次 |
| 宿主窗口被直接销毁 | 不重新开启协调器 |

A、B 的原件字节在所有用例中都不变。

批处理正在运行时，关窗会先确认并停止批处理。第二次询问选“取消”不会恢复它，这是本任务接受的限制。

**检查**　`tests/ui/test_project_dirty_guard.py`、`tests/ui/test_project_replacement_contract.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_batch_dbc_parent_close_subprocess.py`、`tests/ui/test_startup_preload.py`、`tests/ui/test_ultraview_project_session.py`

## 6. T5 注册失败后的回滚

**问题**　[`_commit_prepared_files`](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L1163) 的展示和回滚都会清理分析缓存。如果同一个清理持续报错，回滚会在中途停下。用两个分组的 MAT 实测，导入报告失败，但第一个分组仍留在文件列表中，并写进了工程。触发条件较少见，目前只在故障注入中出现。

- [x] 回滚时先把本次所有新 fid 从 `self.files` 移除，并恢复 `_active`，再清理界面和缓存。
- [x] 导航顺序、导航行、缓存、活动文件、时间范围和控件刷新各自独立执行。某一步失败时记 `logger.exception`，然后继续。
- [x] 最后抛出最初的异常，不能被回滚中的异常替换。
- [x] 只撤销本次新增的 fid，不用旧字典整体覆盖，也不增加 dirty。

**先写的失败用例**　扩展 `tests/ui/test_import_registration_contract.py`。已有 a.csv，再导入两个分组的 MAT，让第二个分组的缓存清理持续报错。文件映射、导航行、导航顺序和保存的工程都应只有 a.csv，活动文件和 dirty 不变，用户看到的是原始错误。

**检查**　`tests/ui/test_import_registration_contract.py`、`tests/ui/test_import_coordinator.py`、`tests/ui/test_file_navigator.py`、`tests/ui/test_main_window_state_ownership.py`

## 7. T6 选测路由

第一波的 `canvas.py`、`cursor.py`、`channel_edit_log.py` 等路由已在 `15d6db12` 中补回，不重复处理。当前剩余缺口如下。

| 文件 | 现状 | 调整 |
|---|---|---|
| `import_coordinator.py` | 由 56 个测试文件降为 23 个 | 补回 `test_import_process.py`、`test_import_transport.py`、`test_import_limits.py`、`test_loader_resource_limits.py`、`test_source_adapters.py` |
| `project_source_match.py` | 没有映射 | 加入 `project_restore` 路由 |
| `project_dirty.py` | 没有映射 | 加入 `project_session` 路由，并包含 `test_project_dirty_guard.py` |
| `heatmap_multichannel.py`、`_channel_scope_mixin.py` | 没有选到导入登记用例 | 补上 `test_import_registration_contract.py` |

- [x] 各格式读取用例不必全部补回，协调器不解析文件格式。`supersedes` 可以保留。
- [x] 在 `tests/test_test_gate_selection.py` 中逐个以单文件输入固定上述必选用例，不固定总数。

**检查**　`tests/test_test_gate_selection.py`，再用 `scripts/select_test_gate.py --files <文件>` 核对每一行。

## 8. T7 文档和验收

- [x] 更新经验条目 [import-target-and-interrupted-restore](../../lessons-learned/import-target-and-interrupted-restore.md)。关键字改为 `transfer_target`，写明移交要早于信号、排队请求也要移交，以及关窗前要复核新变化。
- [x] 更新 [project-restore-matches-split-sources-by-group-identity](../../lessons-learned/project-restore-matches-split-sources-by-group-identity.md) 和 [can-dbc-probe-decode-content-binding](../../lessons-learned/can-dbc-probe-decode-content-binding.md)，分别补充 T2、T3 的规则，同步 `INDEX.md`。
- [x] 在[第二波复核](../reviews/2026-12-20-architecture-wave-2-review.md)中更正 I6、I7 的结论，并附修复后的证据。
- [x] 准备更新说明草稿，写入 T1 至 T4 的用户可见变化。版本号由用户决定，本计划不升版。
- [x] 稳定后运行以下波末组合一次，前后核对 HEAD 和差异指纹。期间相关文件有变化时，结果记为 UNVERIFIED。

| 组合 | 内容 |
|---|---|
| 导入与工程 | T1 至 T5 列出的文件去重 |
| 随机操作与往返 | `tests/ui/test_time_view_random_operations.py`、`tests/ui/test_analysis_random_operations.py`、`tests/ui/test_view_interaction_roundtrip.py` 的默认用例 |
| 边界 | `tests/ui/test_import_boundaries.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/test_native_import_boundaries.py`、`tests/test_startup_import_boundary.py`、`tests/test_batch_render_import_boundary.py` |

- [x] 在 Mac 前台用脚本走一遍 T1 的关闭文件、T3 的变化提示和 T4 的两次询问，自动检查结果并留截图，不交人工检查单。Windows 实包单列，没做就写未验证。

**完成条件**　所有新用例先红后绿，波末组合没有新增失败，T1 的作废保护仍然通过，A、B 工程字节不变。

**回退**　按 T5 → T4 → T3 → T2 → T1 的顺序单独撤回。若撤回 T1，第二波的对象身份检查也不能单独提交，否则误取消会一起进入主线。

## 9. 原型证据

基准是 `15d6db12` 加当前未提交的第二波改动，与加上参考补丁后的副本对照。全部使用合成数据和 Qt 离屏运行。

| 检查 | 结果 |
|---|---|
| 问题复现 | T1 至 T5 在当前代码上均能复现，加补丁后符合上文的通过条件 |
| 导入、登记、WWT | 255 项通过，9 项跳过 |
| 工程、MF4、文件列表 | 405 项通过 |
| DBC、读取进程、边界、打包 | 861 项中 7 项失败，原因是副本漏拷启动文件。补上后重跑所在的 3 个文件，179 项通过，15 项跳过 |
| 热图、View、随机操作 | 398 项通过 |
| 热图改为提前移交后重跑 | 热图与导入登记 324 项通过 |

**原型阶段没有覆盖的部分**

- T4 第二次询问选“保存”、宿主窗口直接销毁，以及 T3 排除项不同的情况，原型没有单独测试，执行时按用例补上。
- T6 没有做原型。
- 没有跑全量测试，没有前台画面和 Windows 安装包结论。
