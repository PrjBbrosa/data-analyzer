# TraceLab 稳定性实施计划 · 项目恢复、CAN 导入与 FFT vs Time

2026-12-15 · 评审基线 `f6a96fd00fde5b3caf0d7f8b3e0da82b5437d4a0`（8.5.2）

[产品与技术规格](../specs/2026-12-15-import-and-fft-stability-spec.md) · [执行与验收记录](../verify/2026-12-15-import-and-fft-stability.md)。下文保留实施前的任务分解和通过条件。建议作为 8.5.3 维护范围，实际发版单独决定。

## 1　执行顺序

| 顺序 | 对应规格 | 交付边界 | 前置条件 |
|---|---|---|---|
| T0 | S1–S6 | 固化复现夹具和对照记录 | 当前主线与评审基线核对 |
| T1 | S1 | 缺失 DBC 时阻断静默回退，可单独交付 | T0 |
| T2 | S1、S3 | 引入共用绑定、内容校验和兼容读写 | T1 |
| T3 | S2 | 显示真实覆盖，收紧文件夹自动使用资格 | T2 |
| T4 | S3 | Batch 逐来源传递与续跑校验 | T2，接入 T3 的统一决策 |
| T5 | S4 | 拒绝后有界校验，维持数值与错误语义 | T0，可独立实施 |
| T6 | S5 | 候选快照与后台路径发现 | T2、T3，复用 T4 的入口 |
| T7 | S6 | 修正测试基线与平台适配 | T0，可独立实施 |
| T8 | 全部 | 集成验收及发布建议 | T1–T7 |

先消除静默错误，再优化性能。每项先保留失败样例，再提交最小修复及验证证据。T1 不等待新序列化格式、Batch 重构或性能数据。T1 仅保护缺失成员，同路径内容变化的保护需等 T2。

## 2　T0 · 固化对照

- [ ] 记录实际 HEAD、工作树、系统、Python / NumPy / PyQt5 / cantools 版本、Qt 平台与可用内存。若主线已更新，对照变更，删除已被等价修复的任务并注明证据。
- [ ] 使用 `tests/_helpers/blf_factory.py` 生成下表的微型输入。使用临时目录、隔离的 QSettings 和 DBC 缓存。保存清单、信号数组、错误码及对话框次数，无需提交客户日志。
- [ ] 将各案例放入对应模块的测试。保留真实项目序列化、探测、排除与解码链路。只替换用户回答、模拟内存读数等外部条件。至少一条 BLF 和一条 CANoe ASC 覆盖真实子进程。
- [ ] 上轮现有用例去重统计为 400 通过、18 失败、9 跳过。六项链接权限、九项路径比较、一项字体、两项样式摘要分别追踪。上轮独立复现不包含在 427 项中，历史结果不作为新版本通过证明。

| 案例 | 构造方法 | 必须观察的结果 |
|---|---|---|
| A　换错 DBC | `write_sample_blf(n=5)`，A 用 `write_two_message_dbc`，B 只将 Speed 斜率 0.01 改成 0.02。保存项目后移走 A，为日志目录设置 B 规则 | 基线零次确认且首值变 40。修复后在用户确认前不得发布 B。重新定位原 A 后首值 20 km/h |
| B　覆盖边界 | 5 个键各 1 帧，DBC 定义其中 4 个。再构造高频缺失、低频缺失、同 ID 标准与扩展帧 | 4/5 不自动，键数覆盖和帧数覆盖分别断言 |
| C　跳过冲突 | A 含 0x123 和 0x100，另一 DBC 将 0x123 定义为 Rival。确认跳过 0x123 | 单开、重开、Batch 预览、实际输出均只保留 Speed 和时间轴 |
| D　内存不足 | 先准备 2,000,000 与 6,915,638 点的均匀 float64 时间轴及信号，16 kHz、8192、80%，模拟可用 128 MiB | 准入拒绝，记录提交线程、校验峰值、回调、预留额度和旧图状态 |
| E　候选开销 | 20 个历史组各 6 个独立文件，附近无其他候选。依次执行预探测候选、扫描后候选、卡片生成 | 对照 `_real_path` 原始调用 6,960 次。预探测 3 组、候选 20 组、卡片 20 张保持不变 |

## 3　T1 · 项目原绑定缺失时先停下来

- [ ] **红测 A。** 在 `tests/ui/test_dbc_choice_dialog.py` 和 `tests/ui/test_project_session.py` 增加真实保存与重开。覆盖单份缺失、两份缺一、目录无规则、规则命中另一组、用户取消和跳过。
- [ ] 在 `mf4_analyzer/ui/project_io.py` 增加逐成员解析结果，区分未声明、已解析、缺失和歧义。保留原 `resolve_dbc_paths` 兼容入口。用 `tests/test_project_io.py` 固化相对路径、绝对路径与缺失成员顺序。
- [ ] 在 `ui/main_window/_project_io_mixin.py` 的 `_restore_load_kwargs` 显式传入恢复意图。在 `_import_dbc_choice_steps` 进入文件夹规则前完成裁决。已失效组保留原文件列表，允许重新定位。切勿用空路径列表触发普通打开。
- [ ] 确认缺失的原成员可见，替代数据未进入文件、View 或缓存。取消后项目文件字节不变，未授权时没有新增历史或目录规则。已可读成员及排除键仍可用于定位。

**完成条件**　A 的三条分支分别验证「取消无替代」「重定位回到 20」「主动改选 B 后为 40」。不得把主动确认后的 40 判作错误。同步用户提示和帮助，见 T8。

## 4　T2 · 为解码绑定补齐内容证据

- [ ] **先写边界用例。** 同路径、同大小、同 mtime 替换 0.01 为 0.02。另测探测后替换、加载后保存前替换、路径迁移、相对路径误命中、无摘要旧项目、非法摘要、同一日志不同配置。探测时有变化不能发布；加载后保存必须保存原始解码摘要。
- [ ] 建议在 `mf4_analyzer/io/can_binding.py` 新增不可变对象与基本类型编解码。将选择顺序、身份比较和排除键规范化分开。复用 `dbc_set.py` 的帧键规则。外部仍可用路径列表调用，内部统一转换一次。
- [ ] 更新 `io/dbc_set.py`、`io/dbc_cache.py`、`io/blf_format.py` 和 `io/loader.py`。让后台解析与 SHA-256 基于相同内容，保留原字符编码和异常分类。缓存键包含内容与解析器版本，升级缓存格式，旧缓存安全失效。成功解码结果携带实际使用的摘要。
- [ ] 检查 `io/import_process.py`、`io/import_worker.py`、`io/import_transport.py` 的方法参数、返回值及类型白名单。旧调用不传新字段仍可用。验证子进程失败、取消和冲突分类，勿把配置变化吞成通用内部错误。
- [ ] 在 `ui/project_io.py` 和恢复协调层扩展成员摘要。按「日志身份 + 配置」分桶，避免同路径多引用复用第一条配置。保持已有文件与通道复合身份、通道编辑、原生时钟策略、跨时钟配方及默认写入 schema。验证有无摘要项目的脏状态和首次主动保存。
- [ ] 为文件夹规则保存经确认的成员摘要。已有规则无摘要时首次确认，取消不得更新。项目重绑和规则编辑保持独立。

**验证**　运行 T1 测试和 `tests/test_dbc_cache.py`、`tests/test_can_multi_dbc.py`、`tests/test_import_process.py`、`tests/test_import_transport.py`、`tests/test_blf_dbc_library.py` 的相关用例。新增缓存热命中对照，核对原始值、单位及排除集合。新模块须通过无 GUI 导入检查。

## 5　T3 · 覆盖状态与目录规则

- [ ] **红测 B。** 在 `tests/test_blf_dbc_candidates.py` 构造 0/0、4/5、9999/10000、全部覆盖但抽样失败、仅发现样本成功、截断、主动排除、兼容重复和真实冲突。构造相同数量比例但不同帧权重的用例。
- [ ] 在 `blf_dbc_candidates.py` 统一计算匹配事实。沿用旧排序指标，新增独立的覆盖状态和自动资格。复查所有消费 `strength`、`candidate_status`、`dbc_match` 的调用点，特别是附近组合推荐和规则失效原因。
- [ ] 同步 `blf_dbc_choice.py`、`ui/widgets/dbc_choice_dialog.py`、`ui/file_navigator.py` 与 `_project_io_mixin.py`。有警告时仍能访问更换和撤销规则操作。测试规则失效后仍留存、显式取消后移除、强制更换时不自动打开。
- [ ] 验证 `tests/ui/test_blf_open.py`、`tests/ui/test_asc_can_open.py`、`tests/ui/test_dbc_choice_dialog.py`、`tests/ui/test_file_navigator.py`、`tests/ui/test_import_notice.py`。真实窗口检查窄文件栏、长组合名、悬浮详情和自动使用提示。

**完成条件**　覆盖 80% 的新日志不再静默打开。已保存且证据相符的部分覆盖项目仍按用户原意重放。

## 6　T4 · 让 Batch 从选择到续跑都带着绑定

- [ ] **红测 C。** 在 `tests/ui/test_batch_blf_dbc_context.py` 从真实父窗口解析入口进入，选择冲突组并跳过。保留原始加载器和来源注册表，再用独立任务核对最终导出。覆盖单条、混合 BLF/ASC、两条逐个选择、统一选组后其中一条重选及取消保留 CSV。
- [ ] 修改 `resolve_blf_dbc_paths_for_batch_async` 的内部流程。现有「逐个」只处理第一条路径，需逐份收集结果。保留旧路径回调适配层，新入口返回逐来源绑定。改造 `ui/drawers/batch/sheet.py` 中已有上下文直接跳过选择的分支，新增来源不能无条件继承上一份配置。
- [ ] 让 `input_panel.py`、`io/source_adapters.py` 的 `_probe_blf` 和实际加载共用解析入口。补齐 `DataLoader.probe_blf_dbc`、`load_blf` 或其两阶段委托对排除键的传递。复用扫描摘要时核对日志签名，避免为同一探测额外整读日志。
- [ ] 在 `batch.py` 和 `batch_manifest.py` 跟踪任务身份、来源缓存与恢复判定。配置摘要随实际来源进入任务证据。排除键、DBC 内容或配对来源改变时重算相关项。旧清单的非 CAN 项仍可恢复，未变更的 CAN 任务可正常续跑。
- [ ] 运行 `tests/ui/test_blf_batch_import.py`、`tests/test_source_adapters.py`、`tests/test_batch_source_integration.py`、`tests/test_batch_manifest.py`、`tests/test_batch_run_reporter.py` 及真实子进程用例。逐项对照导出列名、物理量、时间与单位，验证无冲突的第二份日志没有继承排除项。

## 7　T5 · FFT 拒绝路径只使用有界内存

- [ ] **红测 D。** 在独立进程预热依赖，准备输入后重置峰值统计。分别测量选区与时间轴准备、任务提交、拒绝校验、回调完成四段。记录进程工作集或私有内存、`tracemalloc` 增量和线程身份，确认工具能捕获本环境的 NumPy 分配。
- [ ] 在 `signal/spectrogram.py` 提取共用分块验证逻辑。以 65,536 点起步，验证块长前后一个点、两块交界和最后残段。保留现行容差、错误顺序、非有限值、非递增及长度不匹配语义。用小数组和旧实现作独立数值对照。
- [ ] 对照 `spectrogram_resources.py` 的 `scratch` 计算，保留对已准入工作所需缓冲的安全余量。测量后才调整估算系数，不能靠提高上限或降低估算使测试通过。
- [ ] 改造 `ui/main_window/_fft_time_mixin.py`、`ui/analysis_jobs.py` 和 `batch_compute.py` 的拒绝分支，不能在 GUI 的 `DeferredAnalysisJob.prepare` 上全量扫描。后台校验返回既有跳过或失败事件，保持队列、取消、最后一项完成与异常释放一致。
- [ ] 检查 `analysis_time_axis.py`、`io/file_data.py` 和原生数据路径。能延迟实体化时复用现有 `materialize=False`。若修改共享时间轴逻辑，加跑 `tests/test_analysis_time_axis.py`、`tests/test_sampling_estimate.py`，确认没有改变其他分析的时间来源。
- [ ] 运行 `tests/test_spectrogram.py`、`tests/test_spectrogram_resources.py`、`tests/ui/test_analysis_jobs.py`、`tests/ui/test_fft_time_coordinator.py` 及 `tests/ui/test_main_window_smoke.py`、`tests/test_batch_runner.py` 中的 FFT 相关用例。覆盖固定和自动窗、缓存命中、旧图保留、新请求替换、并发 Batch 和关窗。

**完成条件**　符合规格 §5.2。提交两种样本规模的峰值对照、实际输出形状、末帧位置、数值对照和取消后的预留计数。只调用估算器或只证明主界面与 Batch 结果相同均不充分。

## 8　T6 · DBC 候选准备提速

- [ ] **红测 E。** 在预探测到展示的完整路径计数，不把单次字典查询当作完整基准。另建符号链接别名、大小写不同、两组共享成员、失效网络路径和定位后再打开的测试。
- [ ] 将 `blf_dbc_candidates.py` 的路径标准化和 `blf_dbc_library.py` 的记录查找接到请求级索引。候选身份计算一次，规则查找、去重、排序和卡片直接使用索引。保留「附近发现」与「已记住」双重来源。
- [ ] 调整 `_auto_probe_dbc_sets`、`_dbc_candidates`、`_dbc_choice_views` 与 `build_candidate_views`，由同一请求持有不可变快照。后台结果按请求代次提交。规则、固定状态、位置改变时刷新相关展示；不保存跨请求的存在性结论。
- [ ] 同机比较至少 10 次预热后运行，报告中位数与 P95。录制大日志首次打开、重复打开、滚动对话框、取消后重开。探测组数、顺序、结果、子进程数、缓存冷热状态同时核对。

**完成条件**　满足规格 §6 的计数上限和展示零磁盘访问。若性能回退，可独立撤回快照优化，保留 T1–T4 的绑定保护。

## 9　T7 · 平台与测试基线

- [ ] 在 `tests/ui_kit/test_theme_hot_switch.py` 核对 `65fef2e3` 增加的消息框透明背景规则。基线摘要前缀为 `c61d6594`，当前输出为 `d0020f49`，移除该规则作内存内对照可还原旧摘要。先审阅实际差异与浅深色截图，再决定更新基准，不能直接删除摘要断言。
- [ ] 在 `tests/ui/test_batch_blf_dbc_context.py` 对 9 项涉及 `loaded_disk_paths()` 的预期路径采用与产品一致的规范化。保留原始选择器输入断言，保留超时。上轮临时副本调整后 9 项均通过，待正式修改后复测。
- [ ] `tests/ui/test_import_notice.py` 对字体宽度做前置检查。上轮显式加载微软雅黑后长摘要测试通过。检查无字体环境的明确诊断及原生平台三行省略与 tooltip。
- [ ] 具备文件链接权限时重跑 `tests/test_blf_dbc_candidates.py`、`tests/test_import_diagnostics.py`、`tests/test_import_transport.py`、`tests/test_importer_runtime_smoke.py` 中受阻的六项。包含两个 Batch 清单硬链接场景和四个符号链接场景，记录权限与实际结果。
- [ ] 加跑 `tests/ui/test_theme_refresh.py`、`tests/ui/test_quickref_theme.py`、`tests/ui_kit/test_qss_theme.py`、`tests/ui_kit/test_theme_switch_progress.py`。前台核对 100% 与 150% 缩放下窗口、滚动区域和窄卡片。

## 10　T8 · 集成与交付

以下命令在仓库根目录的 Windows PowerShell 中执行。各任务先跑列出的模块测试。集成时选用涉及的边界检查，不因文档变更启动产品全量测试。

```powershell
$python = ".\.venv\Scripts\python.exe"
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONPATH = "."
& $python -m pytest -q tests/test_signal_no_gui_import.py tests/test_batch_render_import_boundary.py tests/test_native_import_boundaries.py tests/test_packaging_imports.py
& $python -m pytest -q tests/ui/test_import_boundaries.py tests/ui/test_main_window_state_ownership.py tests/ui/test_no_lambda_signal_connections.py tests/ui/test_qsettings_isolation.py tests/ui_kit/test_qss_border_shorthand.py
git diff --check
```

- [ ] 在涉及交互变化的同一提交更新 `ui/hints.py`、`ui/quickref.py`、主帮助和用户指南，说明旧项目验证限制、部分覆盖、排除项和预算提示。新测试按现有规则纳入 `scripts/test_gate_routes.json`。先核对已存在的测试入口。
- [ ] 集成里程碑如需全量验收，先查同工作树运行中的 pytest，记录 HEAD 和 dirty 范围。复用相同快照已完成的有效结果。需要新跑时先执行 `--ignore=tests/acquisition_ui` 的主套件，结束后另起进程运行 `tests/acquisition_ui`。快照变化、崩溃或中断标为未验证。
- [ ] 清除离屏平台覆盖后再验收原生 Windows 和 Cocoa。若进入发布，在新构建的 Full、Lite 包各自完成 A–D 冒烟，Lite 分离媒体版本另核对未安装及装入媒体组件后的行为。版本号和同步文档留给发布任务。
- [ ] 将验收记录放入 `docs/analyzer/verify/`。逐项填写下表，并关联日志、峰值、截图和导出对照。临时夹具和大体积产物不入库。任何静默替代或错误自动授权未解决时暂停发布。

| 验收项目 | 应记录的证据 | 当前状态 |
|---|---|---|
| S1 项目恢复 | 选择次数、绑定摘要、恢复前后样本、项目文件是否改变 | 待实施 |
| S2 匹配策略 | 两类覆盖计数、抽样计数、规则判定、界面文字 | 待实施 |
| S3 Batch | 两种日志、两种选择方式、输出值、续跑重算范围 | 待实施 |
| S4 FFT | 两种规模的峰值、线程、取消、形状与数值 | 待实施 |
| S5 性能 | 路径调用数、卡片磁盘访问、时间分布、取消行为 | 待实施 |
| S6 平台 | 测试原始结果、字体和权限、可视对照 | 待实施 |

**回退原则**　保留原项目和旧清单。若新绑定无法验证，保留手动选择入口并停用该次自动套用。若 Batch 证据不全，禁止该项复用旧结果。若内存优化引入数值差异，保留准入和明确拒绝，回退有问题的计算变更。任何回退都不得自动修改用户的 DBC 或原项目。
