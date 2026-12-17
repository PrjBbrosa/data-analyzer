# MF4 通道来源编号实施计划

2026-12-17 · 已实施，验收 PARTIAL · [产品规格](../specs/2026-12-17-mf4-source-labels-spec.md)

交付限于桌面端 MF4 通道列表。按 T0 到 T4 顺序执行。第一步让同名信号在窄栏可辨，保留完整来源可查。无新增分类树、配置窗口、自动简称或跨文件映射。

## T0 · 固定输入和现有行为

- [x] 记录实施时的 HEAD、工作区范围、Python 和 asammdf 版本。核对下列入口是否仍在使用。任何已有未提交的交互改动单独保留。
- [x] 复用 `tests/test_mf4_loader.py` 中的 `write_source_path_mf4`，在 `tests/test_mf4_source_labels.py`（新增）构造确定性文件。让同名通道取不同数值、某个来源独有一个信号、同一路径跨时钟，另建来源首次出现顺序反转的文件。用写入时的原名、路径和样本作为独立预期，不能用待测编号函数生成断言。
- [x] 分别固定 `DataLoader.load_mf4`、`DataLoader.load_mf4_native` 的公开名、通道数量、物理位置、数值、单位及原生物理键。验证短名与限定名别名只对应一个物理通道。记录同名信号各自的时间、原生有效位和共轴对齐结果，后续逐项比对。
- [x] 在 `tests/ui/test_mf4_source_labels.py`（新增）重现长前缀居中省略后两行相同、原生提示缺来源、独有通道无法按来源搜索。先看到具体失败，再进入实现。

聚焦基线为 `tests/test_mf4_loader.py`、`tests/test_native_signal_store.py`、`tests/ui/test_file_navigator.py -k channel_search` 及新增失败用例。分别运行以免关键词误过滤。T0 无生产代码变化，无额外边界门禁。

## T1 · 在读取时记录原名和来源（S1、S4，A1、A2）

- [x] 在 `mf4_analyzer/io/mdf_reader.py` 内复用已有数值类型、主轴与物理位置判断，给两条读取路径提供同一套来源顺序。按物理顺序建立文件内路径表，记录每个原始通道的路径引用。限定于 MF4，复用已打开的 MDF 对象，不增加第二次文件打开或样本解码。
- [x] 共轴沿 `io/loader.py` 的 `unique_mdf_channel_locations`、`_load_mf4_channels`、`io/source_adapters.py` 的 `_loaded_single` 核对。保留已有 `source_path` 和 `physical_occurrence`，补全原始名称和顺序。按最终公开名关联物理位置，不能拆分限定名。过滤未发布通道后确定是否显示编号。
- [x] 原生沿 `_native_file` 读取信号级来源。复用 `io/native_signal_store.py` 中的 `original_name` 和物理键。优先将路径表及物理位置到路径的关联放到文件级元数据，避免更改公开名和键。检查 `channel_metadata()` 重建以及 `io/file_data.py` 合并时不会覆盖来源。派生通道不分配来源。
- [x] 记录文件内首次发布时的启用状态，明确只有一个所有者。后续刷新不以当前可见通道推导。不得把编号拼入 DataFrame 列名、通道配置键或存储键。

验证用 `tests/test_mf4_source_labels.py`、`tests/test_mf4_loader.py`、`tests/test_native_signal_store.py`、`tests/test_source_adapters.py`。覆盖空路径、纯空白、大小写、中文、多段点号、反序、同路径重复、数组、单点、空组、注释、跳过某一来源后的编号空缺和单来源。边界用 `tests/test_native_import_boundaries.py`。

## T2 · 验证实际导入与恢复（S4，A4、A5）

- [x] 检查 `io/import_transport.py` 的 `_native_node` 与 `_native_result`。当前原生传输显式选择元数据字段，必须同步处理发送、接收和校验。文件级表用现有支持的基本类型编码，验证路径类型、引用范围、物理位置归属与唯一性。缺少可选字段兼容旧数据，畸形引用按现有传输错误处理，不能错配到其他信号。
- [x] 在 `tests/test_mf4_source_transport.py` 分别经 `run_import` 走两种模式。检查实际返回给 UI 的 FileData，逐位置对比 T0。验证长路径、重复路径、无来源和不合法元数据。沿用传输大小、内存预算及清理约束，检查新增元数据量随通道数变化，与样本长度无关。
- [x] 核对 `ui/main_window/_project_io_mixin.py` 工程重开、`io/file_data.py` 原生存储替换及编辑重放。优先复用既有物理关联，按需要修复元数据传递。旧工程不新增必填字段，关闭文件后不保留跨文件编号缓存。

聚焦运行新增传输测试、`tests/test_mf4_native_fidelity.py`、`tests/ui/test_mf4_native_product_path.py`、`tests/ui/test_mf4_native_project_migration.py`。边界用 `tests/test_import_process.py` 和 `tests/test_native_import_boundaries.py`。真实子进程结果须单列，直接调用读取器无法证明传输成功。

## T3 · 列表文字、悬停与搜索（S2、S3，A2–A4）

- [x] 在 `mf4_analyzer/ui/widgets/channel_tree.py` 的 `_add_channel_leaves` 组装展示文本。按文件一次准备来源和重名关系，先生成短行名，再对冲突行补位置并校验。保留 `Qt.UserRole` 的 `('channel', fid, ch)`、原始排序和单点分组。检查所有读取行文字的调用点，身份相关操作一律使用角色数据。
- [x] 扩充 `_channel_tip`，显示原名、单位、来源与必要的公开名或位置。保留派生摘要，测试尖括号、换行和长路径。沿用现有居中省略，先测通道列扣除勾选框、色块后的文字区域，再决定是否需要调整绘制。
- [x] 在建行和 `refresh_file` 时准备可搜索字段。`_apply_filters` 按字段匹配，保留原有勾选筛选与展开状态恢复。测试旧公开名、独有来源、编号、数组下标、空查询、中文和大小写。不得对每次按键遍历原始数据或重新解析 MF4。
- [x] 同步 `ui/hints.py` 与 `ui/quickref.py`，用一句话说明编号仅在文件内有效，悬停可查看来源，搜索可匹配来源。避免增加常驻说明。

聚焦用 `tests/ui/test_mf4_source_labels.py`、`tests/ui/test_file_navigator.py`、`tests/ui/test_channel_tree_single_point_group.py`、`tests/ui/test_hints.py` 和 `tests/ui/test_quickref.py`。验证选中、拖动、复制原公开名、隐藏、改名、派生、刷新、工程重开、两个文件各有同一编号和非 MF4 对照。边界用 `tests/ui/test_import_boundaries.py`、`tests/ui/test_no_lambda_signal_connections.py`。若改动主窗协调再跑 `tests/ui/test_main_window_state_ownership.py`。

## T4 · 实物验收与交付（A1–A5）

- [ ] 在真实通道树离屏验证默认宽度、200 px 文字区域和更窄列的行几何与渲染。检查一位与两位编号可辨，未遮挡勾选和色块。另在 macOS 前台 TraceLab 打开合成文件，检查实际悬停、搜索、只看已选、勾选同名曲线和工程恢复。记录操作、截图及平台，离屏不能代替前台。
- [x] 本地若有 `testdoc/mf4/2.W04_360_1s_rt_11201724.mf4` 与 `testdoc/mf4/5.W04_180_10s_rt_11210854.mf4`，分别以两种模式打开。共轴按来源搜索应为 24 与 28 行，含 B 边全部 4 条独有信号。多采样率核对扭矩信号 `[77:1]` 与 `[82:1]` 各自路径、样本及单点数组分组。以物理位置和文件元数据为对照，不按编号猜测归属。
- [x] 用反向采集顺序的合成文件验证编号允许反转。记录大通道列表构建、连续搜索与清空的前后耗时，核对没有重复读取、残留来源或样本复制。仅在新增回归或修改后复跑相应聚焦项。
- [x] 执行 `git diff --check` 并核对改动范围。按 A1–A5 逐条记录通过、失败或未验证。真实 W04、macOS 前台、Windows 冻结包各自独立，缺少某项时明确标记，不从其他结果推断。

测试从仓库根目录执行，文中 `io/` 与 `ui/` 均相对 `mf4_analyzer/`。聚焦测试命令前缀为 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q`。前台验证使用 Cocoa。临时数据放在 `.state/`。

## 2026-12-17 实施结果

基线为 `main` 的 `24b5b091`，Python 3.12.16，asammdf 8.8.35。保留原有 CSER TTR 目录和其他未跟踪的交互文档。两种模式使用文件级 `mf4_source_labels`，将路径表和发布通道的原名、来源序号一并传输。物理位置仍由原通道元数据提供。共轴主窗口只转交已发布信号的物理信息。原生来源适配器重建 FileData 时保留来源表。

| 验收 | 结果与证据 |
| --- | --- |
| A1 | 合成 MF4 覆盖顺序反转、中文、大小写、单一来源、交错时钟、跳过单点后编号留空和两位编号。 |
| A2 | 同源重名行带物理位置，异源独有信号也显示编号。通过重复、二次碰撞、未知路径、数组和派生复用原名的测试。 |
| A3 | 离屏文字区 34、42、200 px 及前台 Cocoa 50、58、216 px 检查可辨。窄栏优先保留编号。首次组合前台探针停在 Qt 事件循环，终止后分别运行两种模式，均正常退出。通过 Qt 提示事件验证原名、来源、单位、位置。自然悬停自动出现的时机未验证。 |
| A4 | 前台合成文件勾选第二行只选中第二个公开键，搜索可切换来源。离屏工程保存和重开保留两种模式下的同名位置与编号，工程不写来源表。另覆盖刷新、隐藏、排序、只看已选、复制与拖动。未发现单独的原始通道手工改名入口，未新增该交互。 |
| A5 | 两份 W04 都经真实子进程和离屏通道树逐条对照源文件。每份共轴 24 + 28，多采样率 87 + 892。四组导入前后摘要一致，共轴检查列名、单位、时间和值，原生检查公开名、物理键、单位、原始值、物理值、有效位和时钟。 |

两份 W04 各一次离屏抽测的原生 979 行建表用时由 20.65–21.24 ms 变为 22.09–23.03 ms。连续三次搜索和一次清空合计由 5.62–6.34 ms 变为 7.93–8.13 ms。仅作为本机观察，未验证 Windows 冻结包。

已复现的既有失败包括 `tests/test_mdf_native_reader.py` 的 MDF 2.14 和 3.30 共六例，原版读取 tuple 时访问 record_offset 失败。另有两例帮助测试在原版同样失败，分别涉及提示优先级和通道编辑的窗长说明。本次不修改这些无关行为。未运行全量测试。

聚焦验证分批记录，不合并成全量结果。读取与边界两批分别为 136、4 项通过。传输、保真和导入进程组 181 项通过，2 项跳过，1 项因沙盒禁用 ps 失败，该项单独在具备权限的环境重跑通过。通道列表与导航 92 项、UI 边界 13 项通过。原生读取、工程恢复及主窗状态组 40 项通过，另有上述六项旧版 MDF 失败。
