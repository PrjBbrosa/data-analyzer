# 架构第一、二波收尾优化计划与第三波启动条件

2026-12-20 · **R1–R5 已实施，观察期未完成。收尾时第三波暂缓，其后已实施[有限的一部分](../verify/2026-12-20-architecture-wave-3.md)** · [执行记录与准入复评](../verify/2026-12-20-architecture-waves-1-2-followup.md) · 本地复核报告 `../reviews/2026-12-20-architecture-waves-1-2-readiness-review.md` · [总规格](../specs/2026-12-20-architecture-optimization-spec.md) · [第二波已执行的优化计划](2026-12-20-architecture-wave-2-optimization-plan.md)

**本轮先确保用户能信任时间轴和读数，再处理切页。** 保留时域组装、DBC 选择和工程来源对应三个模块。每项都有可单独运行的失败用例、验收条件和回退范围。交付止于第三波准入结论，第三波实施另行决定。

**二次复核的修订**基于 `0579dd48` 的隔离副本。五项问题均复现，R1–R4 在重构前的 `f3ff8e56` 同样存在。

| 修订 | 依据 |
|---|---|
| R4 提前到第一项 | 四项中有三项在 `window.py` 的选测路由里，长期失败会掩盖新回归 |
| R2 先于 R1，R1 由 P1 降为 P2 | 本机 17 份 WWT 样本中有 2 份出现 R2，共 14 页中的 6 页。R1 需要手动改过采样率，且重新导出后点数和间隔不变、通道名全换 |
| R1 不限 MAT | WWT、ZFD、HDF 走同一匹配规则，通道完全不同时也会判为 `identity` |
| R2 补充单位冲突规则 | 受影响的 6 页中有 3 页的记录单位互相冲突，或与轴标题冲突 |
| R4 要求补齐测试输入 | 仅让弹窗选择全时段时，时频和阶次两项仍然失败 |

复现脚本、日志和 R1 原型差异在本地 `.state/architecture/review-recheck-1220/`，不入库。本次复核未运行全量、Cocoa 前台或 Windows。

## 1. 顺序与边界

| 顺序 | 沿用评审编号 | 交付 | 依赖与停点 |
|---|---|---|---|
| 1 | R4 · P2 | 恢复四项分析测试的判别能力 | 只改测试，可独立完成 |
| 2 | R2 · P1 | WWT 的曲线、横轴、游标和 Pin 使用一致的物理含义 | 与切页工作核对窗口和读数接口，先做数据层测试 |
| 3 | R1 · P2 | 拆分来源的通道冲突时保留实际时间，明确报告未核实 | 可独立进行。发现无提示改轴或保存覆盖立即停下 |
| 4 | R5 · P3 | 比较器能检出输入索引变化 | 只改探针与测试，可独立完成 |
| 5 | R3 · P2 | 新建分析 View 后，最后一次有效切换生效 | 切页代码稳定且 R4 通过后单独修复。保留冻结版延迟策略 |
| 6 | 准入复评 | 交付固定候选、验证记录和继续或停止建议 | 无稳定候选时保留独立结果，不宣布整体验收 |

实施前记录 HEAD、相关工作区差异、新文件指纹、平台和解释器。以实际候选为准，分别核对 `window.py`、`_analysis_mixin.py`、`_view_mixin.py`、图表转场与游标显示的并行修改。命中同一函数时先固定可重放快照，暂缓冲突处的写入。所有工程、测量文件和输出均用临时副本。禁止改变工程版本、Batch 身份格式、分析算法、画质阈值或全局测试隔离策略。

## 2. R4　修复范围确认干扰的四项测试

先在不改产品的条件下逐项复现。以下节点相对 `tests/ui/`。四项都将来源直接写入 `window.files`，计算前检查均报告 `invalid_draft`，草稿范围为空。初步判断为测试输入问题，实施时先证实草稿为空的原因。

| 测试节点 | 必须保留的判据 |
|---|---|
| `test_compute_progress_integration.py::test_fft_multi_source_progress_wraps_cache_misses_only` | 多来源只有未命中项计算，进度按原令牌结束 |
| `test_compute_progress_integration.py::test_fft_time_do_begins_progress_for_cache_miss_only` | 未命中提交正确来源，命中时不提交、不新增令牌 |
| `test_compute_progress_integration.py::test_order_do_begins_progress_for_cache_miss_only` | 阶次来源、提交次数和进度符合命中状态 |
| `test_native_derived_followup.py::test_native_precision_blocks_fft_dispatch_and_order_job` | 不安全整数在计算前被拒绝，保留 float64 诊断，不启动进度 |

- [x] 时频和阶次两项的来源是空的 `SimpleNamespace()`，没有可用时间范围，选择全时段后提交次数仍为 0。为替身补齐时间列、采样率和覆盖范围，使检查自然通过。
- [x] FFT 多来源和原生精度两项已有可用范围，选择全时段后通过。优先让范围控件与来源同步，消除空草稿。确需选择全时段时，仅在对应测试替换 `_ask_use_local_time_range` 并断言触发原因，保留真实计算前检查。
- [x] 用真实文件导入补一项对照，导入后不改范围直接计算，不应出现该弹窗。若出现，按产品问题单列并停止本项。
- [x] 禁止全局拦截对话框、放宽精度校验、移除原断言或跳过测试。用 `tests/ui/test_analysis_time_range_confirm.py` 的无效草稿、全段和取消用例验证原有交互。
- [x] 四项在同一稳定快照通过，且确实执行到目标断言。任何剩余产品差异单列，不借修测试调整计算逻辑。

## 3. R2　按实际绘制的横轴生成 WWT 读数

**真实样本范围**　下表按 WinWert 页号列出出错页。当前均显示秒、ΔT 和 1/ΔT。记录单位取自 `source_metadata["wwt_record_store"]` 中对应记录的 `unit`，正常导入和工程重开后都能取到。`wwt_auxiliary_records` 不含单位，不能用作来源。

| 样本与页 | X 记录及单位 | 轴标题 | 单位是否一致 |
|---|---|---|---|
| EO3_000089 第 3 页 | 31 kN | Wheel input torque Symmetrie [Nm] | 与标题冲突 |
| EO3_000089 第 5 页 | 5 Nm、7 Nm | (x) Hysterese Md-Lenkr. [Nm] | 一致 |
| EO3_000089 第 6 页 | 28 Nm、31 kN | Hysterese | 记录间冲突，标题无单位 |
| EO3_000089 第 9 页 | 9 Nm | Wheel input torque [Nm] | 一致 |
| D6 00479 第 6 页 | 17 Nm、20 KN | Wheel input torque Symmetry [Nm] | 记录间冲突 |
| D6 00479 第 7 页 | 20 KN | Wheel input torque Hysteresis [KN] | 一致 |

**显示规则**如下。ΔX 表示 A、B 在同一根绘制横轴上的位置差，不表示各条曲线的物理量相同。单位取自记录，轴标题仅用于发现冲突。比较单位时忽略大小写，并沿用现有 `°` 与 `deg` 的等价规则，显示保留原文。不自动换算单位。

| 可见且成功的绘制结果 | 预期显示 |
|---|---|
| 全部为物理量，记录单位一致，且标题单位一致或缺失 | 单游标与固定读数显示该单位。合成样例 A 为 0.2、B 为 0.8 时显示 ΔX 为 0.6 Nm，移除 ΔT 和频率 |
| 全部为物理量，记录单位互相冲突、与标题冲突或缺失 | 显示 A、B 和 ΔX 的数值，不带单位，也不显示秒、ΔT 或频率。保留原轴标题 |
| 普通时间轴，包括 X 记录为 Zeit 的 WWT 绑定 | 保留秒、ΔT 和适用的 1/ΔT |
| 已应用通道 X，包括同页含 WWT 记录绑定 | 不进入上述记录单位规则。保留现有按源解析、单位分组、空单位、升降分支和实测行统计 |
| 时间与物理量混合 | 不显示统一的 ΔT、ΔX 或频率，A、B 只显示数值 |
| 隐藏、失败或清空后只剩一种轴 | 只按当前有效曲线重新判断，清除旧读数和缓存身份 |

**已确认的产品选择**　2026-12-20 用户确定，单位冲突时只显示数值，不采用轴标题中的单位。EO3 第 3 页的标题为 Nm、记录为 kN，程序无法判断哪一个正确。

- [x] 先用合成 WWT 为上表六种记录和标题组合各建一例，包括 kN 与 KN 仅大小写不同的情况。真实样本仅作本机复验，不作为入库测试的前提，输入使用临时副本。
- [x] 判断时间轴时核对 X 记录是否为 Zeit，使用已有的 `zeit_record_indices`。禁止只凭 View 的 `mode="time"`、单位为秒或标题文字判断。当前这些物理量页面保存的模式也是 time。17 份样本中，凡以时间记录为 X 的绑定均在该清单内，上述 6 页的记录均不在。
- [x] 记录单位规则只用于未应用通道 X 的 View。另有 8 份样本的 View 同时含通道 X 和记录绑定，当前已正确显示角度，但记录单位与标题写法不同，例如 `[°/s]` 对 `[deg]`、grad 对 `[deg]`。为此建一例回归，防止新规则把正确读数改成无单位。
- [x] 从 [WWT 首帧用例](../../../tests/ui/test_wwt_initial_view_contract.py#L72) 走真实导入、接受排版、绘制、移动单游标、放置 A/B、固定、保存和重开。断言结构化读数与实际显示文本，验证正确的数值和正向单位，防止只删除 Hz 就通过。
- [x] 沿 [绑定解析](../../../mf4_analyzer/ui/time_curve_bindings.py#L695) 和 [时域组装](../../../mf4_analyzer/ui/time_plot_data.py#L153) 收集可见成功行的横轴依据。保留 `fid`、记录号或真实通道身份。记录单位在读取绑定时一并返回，不写入工程文件，旧工程重开后按原文件重新取得。优先扩展一次组装结果，避免全窗口反查、重复读取文件或复制大数组。
- [x] 由同一组装结果生成轴标题、`CursorXAxisContext` 与重绘依据。沿 [游标控制器](../../../mf4_analyzer/ui/pg_canvas/cursor.py#L1903) 核对双游标和 Pin。处理混合轴时同步检查 Y 统计与差值，避免由文本正确掩盖错误采样。保持现有 WWT 视口、坐标范围及绘图顺序。
- [x] 覆盖仅记录、普通通道混合、隐藏后重显、叠加与子图、并排左右窗格、重开工程和切回时间轴。用 Cocoa 前台自动抓取实际标题、读数和固定框，核对首帧与稳定帧。离屏断言独立记录。

定向验证以 `tests/ui/` 为根，先跑 `test_time_curve_bindings.py`、`test_time_plot_data.py`，再跑 `test_wwt_initial_view_contract.py`、`test_wwt_mixed_x_controls.py`、`test_wwt_record_only_plot.py`、`test_custom_x_cursor_contract.py`、`test_time_plot_sample_truth.py` 中受影响的节点。改动画布协作者时补 `test_pg_canvas_backref_invariants.py`，改动横轴提交时补 `test_time_plot_axis_consistency.py`。保留三个已有 T8 人工反例的单独结论。复验样本时，上述 6 页应全部改正，同两份文件的其余 8 页和其他 15 份样本的读数不变。

## 4. R1　阻止相同分组标识掩盖通道冲突

**责任位置**为 [match_project_sources](../../../mf4_analyzer/ui/project_source_match.py#L106)。[resolve_group](../../../mf4_analyzer/ui/main_window/project_restore.py#L103)负责汇总对应关系，数值修改仍由 [工程恢复入口](../../../mf4_analyzer/ui/main_window/_project_io_mixin.py#L3064)在验证通过后执行。

- [x] 先在 `tests/test_project_source_match.py` 构造同一 MAT 分组标识、保存通道只有 rack、候选只有 other 的反例。再给 `tests/ui/test_project_session.py` 的重导出测试增加相同点数和间隔的分支。确认修前分别暴露错误的 `identity` 和 2.4875 s 末点。规则层另加 WWT、ZFD、HDF 各一例，以及两组互换通道的反例。
- [x] 对所有带拆分标识的来源使用同一条规则，不按格式分支。若原始加载通道清单非空且与候选信号完全无交集，禁止直接通过身份匹配。使用已有 `loader_channel_names` 还原加载时的通道，避免派生名和删除记录干扰证据。复用现有冲突判断，避免两处分叉。
- [x] 有冲突时先保留其他可靠匹配，按现有唯一证据规则检查剩余候选。有可靠替代来源时须证明一对一。仍无法确认时保留布局所需映射，标为 `LEVEL_UNVERIFIED`，跳过采样覆盖和编辑配方。没有候选才记缺失。禁止按位置或显示名猜测，也不修改共享的 `group_identity` 编码。
- [x] 核对 `ProjectRestoreHealth`、未回放的编辑及降级保存确认。新组保持实测时间。不得将旧勾选解析为 other，禁止把缺失引用静默重定向。旧工程无通道清单、真正的 root 单来源、部分通道改名沿用现有兼容行为。非 MAT 格式在通道仍有交集时结果不变，只有完全无交集时改为未核实。

| 验收样例 | 必须观察到 |
|---|---|
| 保存 rack 手动 80 Hz，替换为 200 点、50 Hz 的 other | 完整时间列等于 `arange(200)/50`，末点 3.98 s，未核实来源有提示，旧配方未回放 |
| 另测 300 点、20 Hz 的 other | 保持第二波已修复结果，末点 14.95 s |
| 慢组仍有 rack，顺序变化或增加列 | 旧采样设置、编辑和 View 引用只落在匹配组。原件保持不变 |
| 两组互换通道 | 按通道证据各自配回原通道，级别为 `evidence` |
| 证据歧义、缺组 | 不错绑、不重复读取。逐项核对映射、未核实和缺失清单 |
| 降级保存选取消，再另存 C | 取消前后 A、B 字节相同。读回 C 检查来源、时间基准及编辑记录 |

**原型结果**　在身份匹配循环中加入两行无交集判断后，上述 MAT 反例恢复为 50 Hz、末点 3.98 s 并给出提示，四种格式均判为未核实，互换通道按证据配对。来源匹配、工程恢复和会话三个文件连同该反例共 131 项通过。原型未写入仓库，实施时仍按上述步骤先留失败用例。

定向验证先跑 `tests/test_project_source_match.py`、`tests/ui/test_project_restore.py`，再从 `tests/ui/test_project_session.py` 选择 `-k 'mat or unverified or split_source'`。若改到保存保护，再跑 `tests/ui/test_project_replacement_contract.py` 对应节点。

## 5. R5　让绘图比较器看见输入记录索引

- [x] 在 [比较器测试](../../../tests/test_probe_time_plot.py) 中构造两个 `NativeDisplayBinding`。保持显示数组、输出记录号和有效性相同，仅交换 `_input_indices`。先证明 `align_companion_y([10, 20])` 的输出确实不同，并确认旧比较器漏报。
- [x] 在 [normalize](../../../scripts/probe_time_plot.py#L98) 的绑定分支记录输入索引，沿用数组类型、形状和内容摘要。只改探针与测试，不为它新增产品接口。正例包括相同内容的不同数组对象，负例包括输入索引错序和含断点的裁剪。
- [x] 单跑 `tests/test_probe_time_plot.py`。R2 的对照不依赖本项，WWT 记录绑定行不经过 `NativeDisplayBinding`。本项完成后，用更新后的同一脚本重采 R2 前后的 T3、T8、T10 场景，必要时使用脚本完整矩阵。旧 JSON 缺少新字段，不能直接充当更新后的基线。单独核读 `axis_violations` 与采样结果。

## 6. R3　独立修复四区延迟激活

先在 `tests/ui/test_view_activation_timing.py` 加入五区对照。模拟冻结策略，聚焦加号后连续发送 Space、Alt+2，记录管理器、活动标签、面板、文件继承、激活事件和计算提交。同步返回与处理完队列分别采样，禁止用固定等待掩盖竞态。二次复核中，四区新建后立即切到时域、删除新页或关闭全部文件，均未挂上已关闭来源，也未改动时域 View。这些路径作为保持不变的对照。

- [x] 在 [分析页新建与切换入口](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L182) 追踪当前分区最后一次有效选择。保留同步建页、Windows 冻结版延迟激活和其他平台即时激活。核对实际 View 对象，重排后重新定位。不得只凭 ID 或旧下标写回。
- [x] 将创建页面应有的文件继承与最终激活分开验证。被跳过的有效新页仍按偏好继承存活来源，不投影到当前控件、不抢焦点、不重复提示。删除、同 ID 替换、工程切换和关窗后旧回调失效。比较状态下保留离开对象的合法编辑。
- [x] 优先复用分析区已有状态责任方。若新增待处理状态，明确初始化、消费和清理位置。避免跨分区共用单个待激活目标，不移动计算、缓存、结果发布或转场逻辑。

| 路径 | 验收 |
|---|---|
| Space 后 Alt+2、连续两次新建、立即选中新页 | 最后一次有效选择决定最终页。各新页的继承开关生效，另存重开一致 |
| 删除、重排、同 ID 替换、部分关文件、关闭工程 | 旧对象无写入，不挂已关闭来源，不复活旧页面 |
| 左右比较、未回车参考值、隐藏分区、切回 | 控件与焦点一致，草稿只归原对象，切换产生的计算提交增量为零 |
| Windows Full 和 Lite | 两种新包分别验证按键、实际鼠标释放、无瞬时独立窗口及正常退出。记录进程退出码 |

定向运行 `tests/ui/test_view_activation_timing.py`，再选 `test_analysis_multiview_integration.py`、`test_analysis_comparison_state_contract.py`、`test_analysis_view_capture_gate.py`、`test_analysis_project_explicit_compute.py` 的相关节点。补 `test_main_window_state_ownership.py` 和 `test_no_lambda_signal_connections.py`。时间域作为对照，保留现有的延迟继承测试。

## 7. 验证、回退与第三波决策

离屏定向命令示例，其他组合按上文实际影响选择。

```sh
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q --tb=short \
  tests/test_project_source_match.py tests/ui/test_project_restore.py
```

- [x] 单项先留失败输入，再记录修后结果、差异、用时和实际平台。涉及新增测试时检查 `scripts/select_test_gate.py --files` 的单文件映射。稳定候选只集中运行一次相应默认随机与往返组合，按影响选 `test_time_view_random_operations.py`、`test_analysis_random_operations.py`、`test_view_interaction_roundtrip.py`。不例行运行全量或全部 slow 参数。
- [x] 各项保留独立差异与回退点。读数错误、错绑、误保存、崩溃或迟到写入出现时停止扩展，撤回对应行为改动并保留能暴露问题的用例。R5 与 R4 单独保留。禁止整体覆盖含其他改动的工作树。
- [ ] 在 `docs/analyzer/verify/` 记录最终候选、验证矩阵、未验平台和剩余风险。按总规格复用有效观察，第一波建议 2–3 个实际使用日，第二波 3–5 个实际使用日，覆盖独立启动、混合导入、中断另存及工程往返。仅重新观察受变更影响的场景。

### 实施前的第三波复评表

对应本地 `2026-12-20-architecture-wave-3-analysis-batch-plan.md` 的准入条款。该计划成文时尚未纳入 Git，以下条件可独立核对。

| 条件 | 通过所需证据 | 本轮评审状态 |
|---|---|---|
| 数据与验证可靠 | R1、R2 的真实入口对照通过，R4 四项恢复，R5 能检出负例 | 未通过。两波相关测试 3685 项通过、4 项失败，失败项即 R4 |
| 上波候选稳定 | 固定候选观察有结论，协作模块写入检查通过，并行切页改动已稳定 | 部分通过 |
| 平台风险有结论 | 首次 FFT 长绘制、Windows 退出异常和新 Full/Lite 对照分别记录。另测回时域时的主线程停顿，分开记录绘制时长、心跳和首次输入响应 | 部分验证。回时域停顿已另立本地诊断与优化方案 `2026-12-20-windows-time-return-paint-plan.md`，其结论和改动未经本次复核 |
| 有具体维护收益 | 记录真实使用中反复出现或难以定位的场景。R3 可作为候选，单次模拟不能替代现场证据 | 不足。R3 可局部修复，不需要搬迁分析调度 |
| 计划适用 | 重新核对切换、捕获、缓存和任务入口，更新依赖与行号，确认拟实施范围 | 待复评 |

条件不足时可在本轮结束。若 R3 单独修复已解决问题且没有其他明确收益，保留现有结构。若条件满足且获确认，先做 E0 操作轨迹和 E1 的一个切换场景。E2 限测试，E3 仅在有效性判断确实重复且终态语义相同时复评。F0 可独立检查，F1 暂缓，禁止与 E 在同一候选上首次验证。
