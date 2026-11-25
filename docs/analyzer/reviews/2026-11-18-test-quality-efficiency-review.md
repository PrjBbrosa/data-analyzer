# Analyzer 测试质量与效率审查

日期：2026-11-18。结论：**需要局部优化；不支持“多数测试质量低”或整体重写。** 优先修选测漏项、过时合同和不必要的 UI 准备。长文件、私有方法断言、参数化数量本身不是缺陷。

配套：[Spec](../specs/2026-11-18-test-quality-efficiency-spec.md) · [Plan](../plans/2026-11-18-test-quality-efficiency-plan.md)。本轮只审查、做临时探针和写文档，没有修改产品、测试、pytest 配置或运行工具。

## 1. 按严重度排序的发现

### R1 · P2：选测表过粗且已落后于当前 owner，存在“跑得多却漏掉直接回归”的情况

- 定位：`scripts/test_gate_routes.json:149` 的整个 `io/` 路由；`scripts/select_test_gate.py:751` 附近的 `coverage_sufficient` 判定。
- 调用真实 `select_gate()`，仅传 `mf4_analyzer/io/import_limits.py`，选出 27 个测试文件，却没有 `tests/test_import_limits.py`；仅传 `io/native_signal_store.py`，同样选出 27 个，却没有 `tests/test_native_signal_store.py`。两次均返回 `coverage_sufficient=True`、`focused-mapped`，而被漏文件实际存在并直接测试该 owner。
- `analysis_signal_prepare.py` 返回 0 个、`needs-coordinator-inspection`，这是诚实的未映射提示，不算假充分。`pg_canvas/line_canvas.py` 则一次选 18 个文件，包含时域、热图、FRF；共享边界可能需要其中一部分，但当前映射不能表达具体责任差异。
- 影响：仅依据这份清单执行时，会增加反馈成本，并漏过资源预算、原生存储等直接回归。修改测试文件本身能触发 changed-test 路由，不能覆盖以后只改产品源码的场景。
- 要求：补当前具体 owner，给宽目录 fallback 明确的审查状态；用真实路径→必需节点的反例保护映射。不能只把所有新测试追加到大集合。

### R2 · P2：过时语义断言与有效产品报警混在一起，不能统一归为“测试误报”

- `tests/test_help_content.py:443–449` 仍要求 FRF 文档包含“严格同时间轴”；`mf4_analyzer/help/frf-guide.html:99` 已描述显式整数比对齐。这是旧合同未同步，应更新测试保护的语义，不能为旧字符串恢复旧能力限制。
- `tests/ui/test_hints.py:26–35` 检出 4 条提示宽度为 26/38/32/35，超过现有 18 字宽预算；`:260–266` 检出 `channel.export_wwt_storage` 提示不再含 WWT，但其 id/retire_on 仍对应 WWT。后两项有明确的产品文案合同依据，不能放宽阈值或删断言消红。未据此声称已测前台文字裁切。
- 本轮真实输出：`3 failed, 126 passed, 10 warnings in 1.31s`。3 个失败正是上述节点，不是整套失败统计。warnings 为本组 pyqtgraph/NumPy 弃用提示，不等同于断言失败。
- 这些问题与同日 [大提交审查 R07](2026-11-18-large-commit-quality-review.md) 重叠；修复由该任务单独持有，本计划只接入结果和防漂移规则，避免两边修改同一文件。

### R3 · P2：部分测试仍检查旧实现位置，或在测试内部完成了本应由产品完成的行为

- `tests/ui/test_colormap_parity.py:55–62` 的 `test_resolve_colormap_does_not_import_matplotlib` 只扫描 `heatmap_canvas` 源码字符串；真实 `_resolve_colormap` 位于 `mf4_analyzer/qt_analysis_shared.py:139`，经 `analysis_axes.py:38` 重导出。这个节点既不检查实际 owner，也不触发解析器的运行时导入，无法独立保护它声称的禁止导入合同。现有 LUT 数值测试仍有价值，应保留。
- `tests/test_db_conversion_convergence.py:99–113` 的 CallerGuardTests 在测试体内先 `max(ref, 1e-12)`，再调用低层 helper，没有调用真实 caller。当前 `FFTMixin._amplitude_to_db`（`_fft_mixin.py:90` 起）明确要求已验证的正 reference，旧测试描述不能算当前 caller 的输入验证证据。该文件的真实 delegation/parity 用例与此不同，不应整文件删除。
- `tests/test_spectrogram.py:355–368` 的预算相等测试前半段确实调用产品，有效；后半段只对本地 `reject_if_ge` 抛错，不能单独算生产 guard 的 mutation 证据。相等边界另有参数化节点覆盖，问题是重复与证据表述，不是预算完全无测试。
- 要求：为这几个节点逐项确认当前合同，再采用实际 owner 调用、独立预期及少量受控错误注入。静态架构约束继续用 AST；不把合理的架构 ratchet 全改成 UI 集成测试。

### R4 · P2：已有轻量静态通道，但尚有纯源码检查承担完整 UI fixture 成本

- `tests/ui/test_view_appearance_boundary.py:5–6` 只依赖 AST/Path，5 个测试检查源码；没有 `static_source` 标记。`tests/ui/conftest.py:33` 已支持该标记，未标记节点会进入 qapp、模态、QSettings、ChartStack、Pin 与 teardown 路径（`:399,418,544,679,705`）。
- 用临时 pytest plugin 只给这一个文件补 marker，不改其断言或仓库文件，执行 A/B/B/A 四个 fresh 进程：

| 模式 | pytest 输出 | setup 合计 | call 合计 | teardown 合计 |
| --- | --- | ---: | ---: | ---: |
| 原始 A1 | 5 passed in 0.54s | 0.2849s | 0.1623s | 0.0511s |
| 标记 B1 | 5 passed in 0.20s | 0.0009s | 0.1669s | 0.0003s |
| 标记 B2 | 5 passed in 0.20s | 0.0009s | 0.1645s | 0.0003s |
| 原始 A2 | 5 passed in 0.54s | 0.2865s | 0.1618s | 0.0555s |

- 完整子进程 wall 分别约 .729/.347/.345/.724s。收益集中在 fixture；这是一个小文件的机制证据，不能乘以全仓数量预测全套收益，也不是产品渲染性能数据。
- 要求：先完成已确认纯静态节点的分类，并扩充现有 `tests/ui/test_qt_fixture_lifecycle.py:172` 的“不创建 QApplication”保护。混合文件逐节点处理；不要给真实 widget 测试贴 marker 绕过安全清理，不改共享 GC/paint pin 策略来换速度。

### R5 · P3：部分 UI 状态测试的准备成本大于实际断言，适合小范围试点

- `tests/ui/test_analysis_view_comparison_regressions.py:12–22` 的每个 `win` fixture 新建 MainWindow、写两份 5000 行 CSV，再调用两次真实 `_load_one` 并等待导入。
- 本轮 `test_close_restores_host_inspector[fft]` 观测为 setup .71s、call .07s、teardown .03s。它检查切换/关闭 comparison 后 Inspector 与 View 的参数归属，单凭该用例目标不必每次重测 CSV 解析；但不能据此假设所有共享此 fixture 的 save/reopen、导入或缓存用例都可改成假数据。
- 这是候选优化，不是已证故障或已测提速。实施先比较小型真实 FileData 注册与现有入口的等价前置状态，保留真实 broker/磁盘往返代表用例；无明显收益则保持现状。不共享可变 session MainWindow。

### R6 · P3：现有慢节点汇总不能用于可靠的单次成本比较

- `scripts/select_test_gate.py:414–464` 汇总整个目录所有 events，按 nodeid 累加 duration，没有按快照、run、环境分组，也没有样本数和单次分位数。
- 合成日志验证：0.1s 的节点出现 10 次被排在只出现一次的 0.5s 节点前。累积工时本身没有算错，但它并不说明前者单次更慢；历史版本混合后也不能当优化前后对比。
- 要求：保留累计成本，增加 run 身份/快照/样本数与分阶段单次统计；失败、超时和不完整报告另列。此项低于 R1–R4，不另建监控平台。

## 2. 范围、证据和限制

基线分支 `main`，HEAD `b802b382e38cedc896af4f34f51637aecd819238`。开始时已有 19 个 tracked 产品/测试文件修改，以及同日大提交质量文档和 `CSER TTR/`；本轮未覆盖、stage 或提交它们。

对整个 `tests/test_*.py` 目录树做 AST/风险模式盘点，再重点审查 analyzer 的 signal、IO/native、Batch、UI/共享 fixture、选测与运行入口。初始盘点为 666 个文件、11,359 个测试函数定义，其中 UI 为 391 个文件、7,579 个定义。后续落盘 inventory 为 11,368 个定义，原因是其他任务并行添加测试；两者都不是参数展开后的 pytest item 数，不相减推导覆盖率。acquisition 仅检查共享边界，未逐条审查其业务。

本轮审查过数值解析/预算、文件往返、Qt 准备/生命周期、源码断言、真实接线、跨测试 helper 引用和选择策略；没有逐条语义审完一万多个定义。静态扫描未发现同模块/同 class 的重复 `test_*` 定义遮蔽；所扫描的绝对 `tests.*` imports 中，未发现导入后仍以 `test_*` 名暴露的函数。后者未覆盖相对导入，不能据此认定动态 collection 没有其他问题。

临时证据在 `.state/test-review-20261118/`：`snapshot-before.json`、`inventory.json`、`routes.json`、四组 timing JSON/log、`focused.json/log`、`duration-summary-probe.json` 和对应脚本。Python 3.12.16、pytest 9.1.1、pytest-qt 4.5.0，Qt offscreen。cache 重定向到本轮目录，未使用陈旧 `lastfailed` 列表断言当前失败。

跨审查快照发现 `analysis_signal_prepare.py`、`tests/test_analysis_signal_prepare.py`、`tests/ui/test_time_filter_overlay.py` 被其他任务修改。本轮测试输出是定向观察，**不构成该 dirty tree 的稳定集成验收**；涉及其依赖的 UI 观测不能作为正式前后性能基线。没有运行全套、Cocoa、Windows frozen、真实大文件/RSS 测试，也不推断全套失败率或总耗时根因。

## 3. 已做好的部分，不重新建设

- `tests/test_frf.py` 使用小型解析输入、明确 estimator/shape/非法参数合同；`tests/test_filters.py` 已有通带/截止/阻带 oracle 和固定 Fs、原样返回的错误注入。本轮 filters/spectrogram/FRF 代表集合没有失败。
- `tests/test_spectrogram.py` 已将大数组预算检查缩为小输入和分配前 spy，包含 required−1/equal/+1；不再沿用旧计划的“500 万点准备”描述。
- `tests/integration/test_head_hdf_realfile.py`、`test_t08_order_cot_e2e.py` 已采用显式样本供应和 MDF 关闭，不能再称为默认硬编码客户路径。
- `test_inspector_first_show_layout.py`、`test_ultraview_mode_integration.py` 已有有界条件等待。`test_side_panel_interaction.py:230–299` 的 800ms 等待保护“越过 grace 仍保持打开”；`test_pg_timedomain_canvas.py` 的 quiet-window 等待也有时间语义，不能机械换成立即成功的 waitUntil。
- 根 collector identity 修复、QSettings/样式隔离、owned Qt 对象/输入状态清理、模态 fail-fast、runner 有界退出均有清晰原因。保持这些防线，先降低不需要它们的测试的准备成本。

因此只接续 [9 月测试质量计划](../plans/2026-09-19-test-precision-quality-efficiency-plan.md) 中仍被当前证据支持的目标；不重新执行其全部任务，也不把旧勾选或本次文件存在当运行通过证明。
