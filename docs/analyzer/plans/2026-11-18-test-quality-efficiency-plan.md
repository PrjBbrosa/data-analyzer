# Analyzer 测试质量与效率实施 Plan

日期：2026-11-18。状态：**首批实施完成，定向验收通过；可选 T4/T5 评估后保留现状（2026-11-19）**。

依据：[Review](../reviews/2026-11-18-test-quality-efficiency-review.md) · [Spec](../specs/2026-11-18-test-quality-efficiency-spec.md)。目标是修复选测与 oracle 的具体缺口，减少无关准备；不批量重写测试、不修改数值算法。当前未提交的产品修复由其原任务持有，本计划执行前重新核对，不能覆盖。

## 1. 执行顺序与边界

默认单执行者，按 `T0 → T1 → T2 → T3 → T6` 完成第一批。T4/T5 是随后可选试点，需先满足各自收益/必要性条件；它们不是第一批完成的阻塞项。不自动启动并行 agent。

| 任务 | 对应发现 | 文件责任 | 交付 |
| --- | --- | --- | --- |
| T0 | 全部 | `.state/test-quality-implementation/` | 当前快照、旧→新目标账本、定向基线 |
| T1 | R1 | selector、routes、selection tests | 不漏直接 owner 的细化路由 |
| T2 | R4 | 已确认纯静态测试、已有静态隔离回归 | 低成本执行，保持全部架构断言 |
| T3 | R2/R3 | 三组指定 oracle；R2 仅接同日 owner 结果 | 当前语义、真实 owner 与反例 |
| T4，可选 | R5 | comparison 测试及窄 helper | 一个 owner 的准备成本试点 |
| T5，可选 | R6 | selector 的既有日志汇总及其测试 | 可比较的分阶段成本统计 |
| T6 | 全部 | 本文完成记录 | focused/boundary、适用集成状态与剩余项 |

## 2. T0 — 锁定证据与目标账本

- [ ] 记录 HEAD、dirty 文件及相关内容指纹、pytest 进程/cwd；与当前正在进行的修复划清文件责任，不终止其他会话的测试。
- [ ] 读取本轮 `.state/test-review-20261118/` 的局部反例并用当前源码核对。不存在/已修复项登记原因；不重复执行旧 9 月计划中已完成的滤波、预算、真实样本或 runner 建设。
- [ ] 只为本批要修改的节点建立表：旧 nodeid、保护目标、真实故障反例、输入场景、新 nodeid、所在层、必需 owner/boundary、运行结果。参数化 item 与 AST 定义数分别记录。
- [ ] 需要计时的短序列先记录 setup/call/teardown；collection 验证只针对待选/迁移节点，不把未展开的 AST 统计叫实际 collection。

**Gate：** 路径、节点、责任归属、短基线可审查。没有 pre-change full suite。当前 docs-only 交付只需引用/一致性/范围和 `git diff --check`；本轮 runtime 探针服务于 review 证据，不是文档测试要求。

## 3. T1 — 修复具体 owner 选测与宽路由假充分

**Owner 文件：** `scripts/select_test_gate.py`、`scripts/test_gate_routes.json`、`tests/test_test_gate_selection.py`。不修改 `run_test_gate.py`。

- [ ] 先加真实仓库路径反例：import_limits→`test_import_limits.py`，native_signal_store→`test_native_signal_store.py`，analysis_signal_prepare→`test_analysis_signal_prepare.py`。只传产品文件也必须选中，不依赖同时修改测试。
- [ ] 在上述三个 owner 和 line_canvas 做首批细化；沿真实调用者确定必要的 native loader/signal_access、Batch/GUI 与 canvas 边界，逐项列入账本，不从文件名前缀猜完整依赖。
- [ ] 明确优先级与合并规则：具体 owner 可以替换未经审查的宽 fallback，但必须附加共享边界；一个文件多责任时取必要合同并集。保留宽 fallback 的候选建议并标需审查，不能悄悄返回充分。
- [ ] 给新增/扩展 owner 增加持续映射校验入口，避免下一次新增直接 owner 测试后路由继续过期。该校验只约束本轮声明的合同集合，不伪称自动证明全仓语义覆盖。
- [ ] 保留 changed-test、helper 传递消费者、rename/delete、未知路径、缺失节点、含空格命令引用及现有 JSON 消费合同。若增加状态字段，更新对应测试与说明，不能无声改变旧字段含义。
- [ ] 对实际选出的节点执行 collect-only 校验，输出选择原因及未核验项；比较前后节点范围，不用“少了多少文件”代替覆盖证明。

**Focused：** `tests/test_test_gate_selection.py`。

**Boundary：** `tests/test_conftest_autouse_scope.py`；若构造新混合目录命令，同时以现有 re-entry guard 校验 fixture 归属。不执行所有被路由出来的业务测试来测试字符串和选择逻辑。路由集的业务签收在相应产品修改时完成，明确记录本任务只是选择准确性验收。

## 4. T2 — 复用 static_source 通道

**Owner 文件：** `tests/ui/test_view_appearance_boundary.py`、`tests/ui/test_qt_fixture_lifecycle.py`。`test_pinned_cursor_architecture.py` 可在逐节点审查确认纯静态后单独加入；其余文件暂不扩展。

- [ ] 扩充既有 `test_static_source_ratchets_do_not_construct_qapplication` 子进程检查，先证明目标文件目前会创建 app，再使用已有 marker。
- [ ] 保留所有原断言与 nodeid。先只标记完整纯静态文件；如果文件混有真实 widget，按函数标记，不按目录一刀切。
- [ ] 短 A/B 比较保留测试输出和分阶段统计；验证真实 UI 节点仍走 qapp/QSettings/modal/Pin 清理，纯静态节点不实例化 QWidget 或通过 fixture 间接构建 UI。
- [ ] 不删除 GC、paint pin 或 Pin registry，不调整真实 UI fixture scope；不迁移根 `conftest.py`。如果实现确实需要改共享 conftest，先单列必要原因和集成预算，不能顺手扩大。

**Focused：** 目标静态文件；`test_qt_fixture_lifecycle.py::test_static_source_ratchets_do_not_construct_qapplication`。

**Boundary：** `tests/ui/test_qsettings_isolation.py`、`tests/test_conftest_autouse_scope.py`。共享 lifecycle hook 未改时，选既有代表 cleanup 节点；仅在真的改 hook 时运行完整 `test_qt_fixture_lifecycle.py`、`test_app_style_isolation.py` 和 `test_qt_input_isolation.py`，并在 T6 安排一次稳定集成门。

## 5. T3 — 校正合同、真实 owner 与重复证明

**Owner 文件：** `tests/ui/test_colormap_parity.py`、`tests/test_db_conversion_convergence.py`、`tests/test_spectrogram.py`；必要的禁止导入探针可归入已有 `tests/test_batch_render_import_boundary.py`，不另建通用框架。

- [ ] colormap：先构造受控反例，证明当前检查未触发 resolver 或未覆盖其实际 owner。改为 fresh child 禁止 matplotlib 导入，并触发真实 `_resolve_colormap` 的注册/legacy/fallback 路径。保留黄金 LUT、fallback 日志、数组不共享等原测试。允许源码 ratchet 继续存在，但只声明其实际保护范围。
- [ ] dB：核对当前 reference 验证/解析 owner，把 CallerGuardTests 的旧自我钳制示例映射到真实有效/非法输入合同；先检查 `tests/test_db_reference.py` 与既有 FFT delegate 节点是否已覆盖。重复可合并，缺口用解析数值和拒绝结果补齐；不修改产品使其重新接受非法 reference。
- [ ] spectrogram：保留 required−1/equal/+1、分配前拒绝、dtype/shape 场景；将本地错误函数的演示与生产错误注入证据区分。若合并重复相等节点，账本明确其保护已归于哪个参数化 item；若增加 mutation probe，必须改变调用链中的真实判断且不触发大分配。
- [ ] R2 帮助/提示：读取同日大提交任务交付。该 owner 关闭后复用它的稳定 focused 结果；未关闭就记待完成，不另改 hints/guide 或放宽长度阈值。新增测试维护规则写进本计划即可，不引入全文关键字检查框架。

**Focused：** `tests/ui/test_colormap_parity.py`、`tests/test_db_conversion_convergence.py`、`tests/test_db_reference.py`、`tests/test_spectrogram.py` 中实际改动及直接相关节点。

**Boundary：** 仅当扩展 import probe 时运行 `tests/test_batch_render_import_boundary.py`；复用现有 signal 禁导入方法但不为测试改动跑整套 signal/UI。R2 的验收是 `test_help_content.py::test_frf_guide_is_mapped_and_covers_frozen_frf_contract`、`test_hints.py` 两个失败节点及同日 owner 明确要求的文档边界，避免重复运行已通过且指纹一致的组。

**结束条件：** 每个新 oracle 能捕获明确反例；原合法输入仍通过；没有 skip/xfail 或扩大容差。未做错误注入的节点不宣称 mutation 已验证。

## 6. T4 — 可选：comparison 准备成本试点

**Owner 文件：** `tests/ui/test_analysis_view_comparison_regressions.py`；如确需共用 builder，放在窄的 `tests/_helpers/` 模块。先不改共享 `win` fixture 的所有消费者。

- [ ] 先选 `test_close_restores_host_inspector[fft]` 及同目标 section 矩阵，测一个稳定快照的成本。比较真实开文件与真实 FileData 注册后关键前置事实：两个不同 source identity、通道/时间/单位、View/pane 绑定、缓存起始状态与清理。
- [ ] 只有上述等价成立才给纯状态用例独立 fixture；保持每 item 新 window/source。save/reopen、真实 import/broker 代表用例仍用原路径，确保导入方式本身的风险没有丢失。
- [ ] 使用小型、确定输入；样本长度须满足原 nfft/窗口要求，不能机械把所有 5000 点改为几十点。原真实往返节点不缩水为 mock。
- [ ] 若抽取共享 helper，使用 selector 现有 helper graph 找直接/传递消费者，逐项决定迁移；不搬动大型 test 模块或批量替换 imports。

**Focused：** 受改 comparison 节点，加至少一个原真实导入及一个真实保存/reopen 的代表；存在共享 helper 修改时执行实际受影响消费者的相关节点。

**Boundary：** 既有 Qt 生命周期/输入隔离的对应节点，以及一个“该 owner→相关消费者”的同进程短序列。不跑所有 `tests/ui`。

**继续/停止：** 相同环境少量交替运行，断言与前置事实不退化且 setup 改善稳定可见才扩展该 owner；无收益或前置状态无法证明等价则保留原方案，T4 记“评估后不改”。这不影响 T1–T3 交付。

## 7. T5 — 可选：修正成本汇总口径

**Owner 文件：** `scripts/select_test_gate.py::summarize_slow_nodes`、`tests/test_test_gate_selection.py`。与 T1 顺序编辑同一文件。

- [ ] 若后续确实使用该报告判断优化顺序，则增加按 run/快照/环境过滤、sample count、每 phase 单次统计，累计工时单独保留。
- [ ] 用合成事件覆盖高频快节点/低频慢节点、不同快照、重复/缺失 phase、setup fail、timeout、不完整 JSON 行。旧日志缺元数据标 unknown，不与可验证组混成速度结论。
- [ ] 报告给出原始 run 引用与统计口径，不自动重跑慢节点、不引入服务/数据库/新的常驻任务。

**Gate：** 选测工具相关单元测试及合成 logs；无需执行真实慢测试或完整套件。未实施时注明原报告只能代表混合累计成本。

## 8. T6 — 集成与交付

- [ ] 核对每项 diff、旧→新合同映射和 focused/boundary 证据。新发现登记下轮，不顺手扩大为产品修复。
- [ ] 记录开始/结束 HEAD 与 dirty 指纹。相关源码在运行中变化、timeout、异常退出、crash 均标 UNVERIFIED，不复用为通过证据；局部试验的数字也不当稳定集成基线。
- [ ] T1–T3 若只改路由、指定测试和静态 marker，按其 focused/boundary 完成即可，不要求全套。只有实际改了共享 conftest/执行生命周期或形成广泛跨目录行为变化，才由同一执行者安排稳定里程碑全套一次。
- [ ] 需要 full 时先检查 pytest/cwd，无重叠运行；使用现有 runner 的 `--full-suite`，主套件 `--ignore=tests/acquisition_ui` 完成后再 fresh 运行 acquisition_ui。默认 `not slow` 的过滤范围写明，不代表性能或平台专项已验收。
- [ ] 本任务不改变前台 UI/渲染/包装，因此不要求重新制作 Windows 包或泛跑 Cocoa。若后续越界改到这些合同，先明确专项和原因，不能把 offscreen 替代原生签收。
- [ ] 更新完成记录，说明 R2 外部 owner 状态、可选 T4/T5 是否值得做；不以实现文件存在或测试数量证明全部完成。

运行示例（以任务中的确切节点替换占位参数）：

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python scripts/run_test_gate.py \
  --phase 'focused=.venv/bin/python -m pytest <确切节点> -q --durations=10'
```

每个任务只执行所需门禁；通过后结束，不反复全套。提交或推送不在本轮交付范围内。

## 9. 当前完成记录

- [x] 本轮系统性风险盘点、代表节点审查和小型取证，结论及局限写入 Review。
- [x] Spec/Plan 明确目标、owner、依赖、验证范围、可选优化停止条件。
- [x] T0–T3 实施与 focused/boundary 验收。
- [x] R2 同日修复结果已在当前 HEAD 重新定向验证。
- [x] T4/T5 收益判定：本轮保留现状，见第 10 节。
- [x] T6 完成记录；未修改共享 fixture/生命周期执行逻辑，无需全套。


## 10. 2026-11-19 实施结果

用户已授权执行。基线 `630bf656fdbc7208d463dd96f354e69aaf1b5cab`，开始时仅本组三份文档和原有 `CSER TTR/` 未跟踪；产品源码干净。上述第 2–8 节保留为设计清单，本节是实际完成与未采用项的权威记录。

| 项目 | 旧目标 → 实际改动与证据 | 结果 |
| --- | --- | --- |
| T0 | 保存 before.json；确认无正在运行的 pytest。沿用当前 owner、导入边界和已有回归，不重跑旧大套件。 | 完成 |
| T1 / R1 | 增加 import_limits、native_store、signal_prepare、line_canvas 四条具体路由；`supersedes` 仅移除明确被替代的父 owner，其余独立匹配仍合并。IO/Canvas 宽 fallback 继续给候选，但 coverage 为 needs-coordinator-inspection。 | 新增三条回归先 `3 failed`；修复后通过 |
| T1 边界 | 保留原 changed-test/helper/rename/delete/未知/引用测试。四条真实路径的直接 owner 断言持续防止漏项；line_canvas 保留 Backref gate。 | 原选择工具测试与 collector 回归通过；23 个选中文件 collect 成功，716 items、missing=[] |
| T2 / R4 | `test_view_appearance_boundary.py` 五个原 nodeid/断言原封保留，标记 static_source。增强原 absence probe，在测试 call 阶段观察 QApplication；原 sessionfinish 检查会在 session fixture 销毁 app 后假通过。 | 未标记时增强后的 probe 先失败（present）；标记后通过（none） |
| T3 / R3 colormap | 原 getsource 断言 → fresh child 调用真实 qt_analysis_shared resolver，覆盖注册 LUT、legacy、native、未知名和 provider=None；禁止 matplotlib 导入。 | 真实调用通过；注入 resolver 的错误 import 被 guard 拦住；原 LUT/日志/数组独立性用例保留 |
| T3 / R3 dB | CallerGuardTests 两个测试体内自我钳制示例 → FFTMixin 真实适配器拒绝 zero/negative；增加非单位 reference 的独立 [-20,0] dB 预期。 | 全部通过；在真实适配器中注入 max(ref,1e-12)，两个拒绝测试均明确失败 |
| T3 / R3 budget | 移除重复 test_memory_budget_ge_instead_of_gt_is_caught_at_equality（含本地错误函数）；其实际 equal 合同归入既有 test_memory_budget_at_required_minus_equal_plus_one[0-False]。 | required−1/equal/+1、分配前拒绝、dtype/shape 全保留并通过；没有宣称做生产 guard mutation |
| T3 / R2 | 当前 HEAD 已修帮助措辞和提示；本轮不再修改产品文案。 | 原三个失败节点全部通过 |
| T4 / R5 | 当前 comparison fixture 仍负责真实 CSV 导入，两 source 的 source/metadata/restore 前置等价不能仅凭参数断言证明；此前单项 setup 约 .71s 尚不足以支持本轮另建注册路径和迁移消费者。 | 评估后不改；不声称获得 comparison 提速 |
| T5 / R6 | 本轮未用旧混合累计报告作优化收益判断，无需扩展统计能力。 | 保留现状；旧 summary 仍仅代表混合累计成本，不能比较单次速度 |
| T6 | 产品、根 conftest、目录 conftest、Qt 清理执行顺序均未改；新增一条 absence probe lesson 与索引。 | focused/boundary 达成；不触发 full/Cocoa/Windows gate |

实际集中命令使用项目 `.venv/bin/python -m pytest`，设置 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.`，范围为：selection 全文件、collector re-entry、db convergence/reference、spectrogram、colormap、appearance boundary、static absence/lifecycle cleanup 两节点、QSettings isolation，以及原三个帮助/提示失败节点。输出 **`134 passed in 28.59s`**，日志 `.state/test-quality-implementation/focused.log`。

随后仅调整新增 route 回归的准备：同一测试内四次 query 共用一个冻结 helper graph，未跨测试/变异缓存，原“mutation 后重新扫描”回归保留。只重跑该节点及五个静态节点，输出 **`6 passed in 2.21s`**（`final-targets.log`）；不重复整组。原 review 的 A/B 数字仍是历史局部机制证据，不作为本次快照的全套提速承诺。

实现与取证文件：`before.json`、`red.log`、`static-red.log`、`focused.log`、`route-collection.json`、`final-targets.log`、`after.json`，均位于忽略的 `.state/test-quality-implementation/`。新错误注入是单进程内存补丁，finally 恢复，没有修改产品源码。没有提交或推送。
