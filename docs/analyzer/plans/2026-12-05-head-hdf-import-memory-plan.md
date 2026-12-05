# HEAD HDF 导入内存与「仅本次尝试打开」实施计划

日期 2026-12-05 · 状态：已实施并通过本地验收 · [产品与技术规格](../specs/2026-12-05-head-hdf-import-memory-spec.md)

**完成条件**：普通打开或拖放 HEAD HDF 时，能用完整估算判断是否需要提示；默认预算不足但系统余量足够的用户，可以为当前文件选择一次性尝试。Windows Full/Lite 要在实际打包程序内验证成功、停止和恢复。各阶段记录实际运行的平台、源码版本、包版本与样本标识。

## 1. 固定样本与预算基线

- **入口**：`run_import("load_hdf", path, limits=...)`。用项目 runtime、只读样本和临时任务目录。工作区存在同名样本时使用 `testdoc/260417-ripple-PK2C-电机加热-1.hdf`，其他机器通过 `TRACELAB_HEAD_HDF_SAMPLE` 指定。按现有 real-file manifest 核对样本身份，保留项目当前未提交改动。
- **已有证据**：当前 macOS 源码在 220 MiB 固定预算时，首次越线标签是 `HEAD group axes and DataFrame`；640 MiB 时完整返回两个组。可直接使用这份基线。仅在源码、样本或环境变化时重做；这两个数不用作新行为的断言。
- **采集缺口**：记录 Windows 冷启动下空闲读取进程工作集、解交织/建表/写结果的高水位，以及读取进程退出到主界面接收并注册结果期间父进程的增量高水位。再记录传输记账值、结果文件字节和系统可用物理内存。以同一时间线对齐父子采样；把不可观测的瞬时峰值列为不确定项。用一个可调规模的合成 HDF 区分固定运行时成本和随数据增长的成本。
- **门槛**：形成规格 W、O、P、R 的校准表，给出平台基线、裕量、系统留量的选值及适用范围，并附一个应放行、一个应拒绝的算例。可先实现并验证下列与阈值无关的任务；可用量或监测不可信的平台暂不启用一次性入口。

## 2. 把 HDF 估算移到完整布局可知的位置

- **所有者**：`mf4_analyzer/io/head_hdf.py` 的 `parse_head_hdf`、`_demux`、`build_time_axis`；`mf4_analyzer/io/loader.py` 的 `DataLoader.load_hdf`。首先用合成样本写出旧行为失败的精确用例。由 HDF 读取器验证布局并计算分项，loader 贡献组表和可选派生列的尺寸规则，避免两个模块各自重算文件布局。
- 用分阶段同时存活量完成预检，覆盖混合 factor、跳过的 UINT32 槽、FLOAT32 转 float64、全 NaN 掩码、时间轴、组表副本、转速轴及插值。移除过时的整轴 scratch 收费。对内容相关分支在预检时按上界计，实际构建时核对；保持构建前的结构及通道数保护。兼容独立调用解析器的现有入口。
- **传输核算**：对照 `mf4_analyzer/io/import_transport.py` 实际写入与接收的额度规则，比较预估 O 与同一组结果的真实记账量；覆盖列视图、索引、元数据、清单与 sidecar。记录传输费用高于最终数组大小的样例。资源弹窗接收一次完整、有界的估算；旧诊断仍可解析。
- **聚焦验证**：`tests/test_import_resource_preflight.py` 的 HEAD 与 exact-boundary 用例、`tests/test_head_hdf_timebase.py`、`tests/test_head_hdf_loader.py`、相关 `tests/test_import_transport.py` 用例。覆盖空扫描、短文件、尺寸异常、全 NaN、RPM 有/无、刚好过线与少一字节；超限在大块读取前停止。以真实样本核对估算覆盖实测值，偏差先定位到具体阶段。

## 3. 实现单次额度决策与进程保护

- **策略所有者**：`mf4_analyzer/io/import_limits.py`。用可注入的内存快照和阶段估算实现规格中的判定。普通 `default_limits()`、真实内存错误、输出错误和分析用预算保留各自语义。新诊断校验阶段、字节单位、字段范围和来源；旧 envelope、未知字段或不完整数字都不能授权。
- **运行所有者**：`mf4_analyzer/io/import_process.py`、必要的 `mf4_analyzer/io/import_worker.py` 请求/结果字段。一次尝试传入显式限额和监测策略，沿用原来的受监督子进程、清理、传输和回收路径。Windows 从已拥有的子进程查询工作集，处理 64 位计数器、查询失败和子进程已结束的竞争。由父进程判断系统可用量、约束传输，并在接收前复核。实际压力、监测不可用、用户取消分别保留可追溯原因。
- **聚焦验证**：`tests/test_import_limits.py`、`tests/test_import_process.py`、`tests/test_import_transport.py` 中对应策略、回收、接收的用例。用确定性样例覆盖规格算例、等于边界/差一字节、默认 2 GiB 封顶与显式硬限的区别、监测缺失、中途压力、快速退出及接收前余量下降。无需分配数 GiB 来验证整数判定。真实子进程至少验证一次回收且下一文件可打开。
- **进入界面的条件**：同一文件按默认额度结束和按单次额度结束均返回一次终态；取消、传输错误和内存不足不会发布部分结果。Windows 查询接口用真进程验证读数，注入值只用于确定性分支测试。

## 4. 接入普通打开、拖放及多选队列

- **交互所有者**：`mf4_analyzer/ui/main_window/_project_io_mixin.py` 标识普通交互入口，`import_coordinator.py` 负责弹窗动作、会话/目标/快照核验与重试。重用 `accept_resource_recheck` 已有的校验逻辑。检查 `_RunRelay.finished` 会把线程 limits 写回 request 的现状，单次覆盖只传给当次 supervisor，不能写回同一多文件请求的后续调用。超时后重新发起同样不能继承。
- **弹窗**：`mf4_analyzer/ui_kit/message_dialog.py` 添加独立 action ID 和「仅本次尝试打开」。在 GUI 线程解释默认预算、本文件峰值和可用量；点击后若余量变化，显示原因。详情与复制继续使用结构化诊断，默认回车和 Esc 关闭。保留「重新检查并重试」的默认预算语义。
- **文字合同**：同步 `mf4_analyzer/ui/hints.py`、`mf4_analyzer/ui/quickref.py`、主帮助 `mf4_analyzer/help/TraceLab-使用说明.html`；核对用户指南里的对应导入说明。产品文案明确「仅本次」适用范围。
- **聚焦验证**：`tests/ui/test_import_coordinator.py`、`tests/ui/test_import_recovery_followup.py`、`tests/ui_kit/test_message_dialog.py`、`tests/test_help_content.py` 中对应场景。测同一请求 HDF A → 文件 B、点选时文件替换、View 关闭、取消、关窗、超时、二次失败与成功只注册一次。项目恢复、Batch、MF4 和缺少结构化事实的错误均沿原动作处理。
- **边界与前台**：依影响运行 `tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`。前台检查普通打开与拖放能到达同一弹窗；在实际 Windows 显示缩放下检查所有按钮可达、详情可收起、键盘默认项正确。

## 5. 验收并决定是否开放入口

| 场景 | 可交付的证据 |
| --- | --- |
| 默认预算充足 | 普通打开无额外确认；时间与幅值通过现有真实文件 oracle。 |
| 默认不足、系统充足 | 显示真实预算和可用量，点「仅本次尝试打开」，主界面完整出现 24x、1x 两组；记录实际 W/O/P、限额与余量。 |
| 无法承受本次读取，或点击后余量下降 | 告知具体原因；未启动或及时回收；原工程可用，随后小文件导入成功。 |
| 多文件、目标改变或取消 | 文件列表、View、最近文件、失败计数与最终状态一致；B 采用自己的默认预算。 |
| 运行时超过估算、传输失败或监测失效 | 有原因、阶段、日志标识和清理结果；告知实际终止条件，结束本次授权。 |

真实文件数据验收使用 `tests/integration/test_head_hdf_realfile.py::test_real_file_groups_and_counts`，设置 `TRACELAB_REQUIRE_REALFILE=1` 并提供样本；同时通过正式 broker/界面对照相同结果，补验 RPM 派生列及单位。记录样本哈希与读取结果，不提交用户文件。

源码/offscreen 只覆盖逻辑，macOS 前台覆盖实际交互；Windows Full 与 Lite 分别用新 EXE 验证软拒绝后成功、受控停止、取消/再打开。优先用受控默认额度或可注入读数测试边界，真机另记原生监测和成功路径；区分两类证据。某个平台缺实测则对应入口维持默认恢复方式，并将该项记为待验证。

各阶段执行自己的聚焦用例。默认命令前缀为 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。实施涉及子进程导入或打包时，追加 `tests/test_native_import_boundaries.py`、`tests/test_packaging_imports.py` 对应门槛。实际校准、源码检查与冻结包验收见[验证记录](../verify/2026-12-05-head-hdf-import-memory-validation.md)。
