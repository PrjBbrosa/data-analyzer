# CAN 导入两日提交复查与后续优化计划

日期：2026-12-11。状态：实施中（2026-12-11 用户同意按本文实施；Q1–Q3 已决定，见第 2 节）。
被查范围：`c8d2f908` 至 `f8536bdc`，即 2026-12-10 与 2026-12-11 两天的约 45 个提交，覆盖 CAN 日志打开提速、普通格式打开提速、多 DBC 兼容（T1–T3）、预算账本、取消轮询、ASC 列式读入、BLF 解压上限和 v8.5.1 帮助页。
关联文档：[多 DBC 兼容计划](2026-12-10-can-multi-dbc-compatibility-plan.md)（T4–T6 待做）、[导入正确性横查 R1–R7](../reviews/2026-12-10-can-import-correctness-review.md)、[CAN 打开提速后续计划](2026-12-10-can-log-open-speed-followup-plan.md)、[普通格式打开提速计划](2026-12-10-ordinary-format-open-speed-plan.md)。

本文不重复已经排进多 DBC 计划 T4–T6 的项，只记录**新发现**，以及因本批改动**需要提前或调整优先级**的旧项。

## 1. 结论

**完成度总体足够。** 性能目标在 Windows 真机过线（L014 冷启动 3.69 s，L036 约 13 s），34 个 X13 BLF 与 oracle 一致，取消响应从 2 s 降到 0.3 s 以内。多 DBC 首批修复了原报错，冲突时明确拒绝，不再静默拼接。改动有聚焦测试，lessons 也写了。

本次复跑（Windows，工作区 = `f8536bdc` 提交态）：

| 用例组 | 结果 |
|---|---|
| `test_can_multi_dbc` `test_can_decode` `test_can_columns` `test_blf_loader` `test_asc_can_loader` `test_dbc_cache` `test_import_limits` `test_import_transport` | 294 passed / 1 skipped / 4 failed。其中 3 条是本机既有红（符号链接权限、`os.sysconf`）；**第 4 条是新的环境相关红**，见 F1 |
| `tests/ui/test_blf_open.py` + `tests/test_import_process.py -k "blf or dbc or can"` | 53 passed / 1 skipped |

需要处理的问题按影响排序如下。

### 1.1 缺陷与风险

| 编号 | 级别 | 问题 | 证据 |
|---|---|---|---|
| F1 | 中 | **cantools 版本没有钉住，三个环境不一致。** `requirements.txt` 只写 `cantools>=39`。macOS 开发机是 45.3.1（原报错的触发条件），本机 `.venv` 是 42.0.3，冻结包 `dist/TraceLabAnalyzer8.5.1` 打的是 42.0.1。`test_cantools_alone_refuses_these_files_together` 直接断言 ≥45.2 的上游行为，在 42.x 环境必红（`57961d02` 的提交说明已提到）。产品代码对两种版本都正确，但 Windows 冻结包从未在 45.x 上验过，DBC 缓存的 pickle 也随版本失效。 | `requirements.txt:26`；`.venv` / `dist/_internal/cantools-42.0.1.dist-info` |
| F2 | 中 | **多 DBC 让 R4（Batch 发现名与实际通道名不一致）更容易触发。** `DbcSet.signal_owners()` 统计**所有已选 DBC** 的全部报文，所以加入台架 DBC 后，整车 DBC 里原本唯一的 `Torque` 会改名为 `Msg.Torque`，即使台架那条报文从未在日志中出现。探测（`blf_format.py` 约 1045 / 1098 行）收集的是 cantools 裸信号名，Batch 来源适配器（`source_adapters.py:624`）直接把它当作通道清单；实际解码用的是限定名。候选对话框里的「信号 N」也按裸名计数。R4 原定在 T4 统一处理，但在 T1 的多 DBC 场景下已经会出现。 | `dbc_set.py:224`、`blf_format.py:647-663`、`source_adapters.py:618-641` |
| F3 | 低 | **BLF 声明大小为 0 或不准确的容器会被整文件拒绝。** `82e5ded9` 规定解压结果不得超过容器头里的声明大小，否则判文件损坏。testdoc 的 50 个文件（CANoe / python-can 写出）全部满足这一点，但 python-can 本身忽略声明大小。第三方记录仪如果写 0 或写错，旧版能打开，新版会报「已损坏」。目前没有反例样本，属于兼容性风险。 | `can_columns.py` `_inflate` / `_containers` |
| F4 | 低 | **提交引用的「跨格式导入计划 2026-12-11」不在仓库里。** `4c6e5a88` `b81f5e9b` `7a2c0c29` `82e5ded9` 与 CAN 提速 Spec 的 2026-12-11 修订都引用了它的 T1 / T2a / T2c / T3b，但 `docs/analyzer/plans/` 和本机工作区都没有这份文件（很可能还在 macOS 机器上没有提交）。它还剩哪些 Task 没做，目前无从查起。 | `git grep "跨格式导入计划"` |
| F5 | 低 | **计划文档有过期状态。** CAN 提速后续计划第 237 行写「T6 待做」，但同表第 235 行已记录 T6 完成。`a142cb82` 的提交说明写「升版本与帮助页待定」，而 `18ecf470` / `f8536bdc` 已经做完。 | `2026-12-10-can-log-open-speed-followup-plan.md:235-237` |
| F6 | 低 | **同步旧链仍在。** `resolve_blf_dbc_paths_for_batch` 及 `_probe_blf_dbc_candidates` / `_validated_blf_dbc_paths` / `_choose_blf_dbc_with_retry` 已注明「只给测试用」，每次探测都在 GUI 进程里整读日志。其中 `_validated_blf_dbc_paths` 还有宽泛的 `except Exception`，会把 DBC 冲突当成「未验证」。现在没有生产调用方，但同一套语义有两条实现，后续 T4 / T5 要改两处。 | `_project_io_mixin.py` 约 1917–2330 行 |

### 1.2 UI 交互可提升处

| 编号 | 问题 | 用户实际遇到的情况 |
|---|---|---|
| U1 | **DBC 选择器只能在一个文件夹里多选。** `_prompt_blf_dbc` 用 `QFileDialog.getOpenFileNames`，起始目录为空，也不预填当前组合。 | 帮助页已经宣传「整车 DBC 加台架 DBC 一起解码」，但两份文件通常不在同一个目录，用户只能先把它们复制到一起。报冲突后点「重新选择」，要从头把每份文件再选一遍。 |
| U2 | **DBC 记忆对用户不可见，失败也不提示。** 成功导入后组合被静默写进 QSettings（`BLF_DBC_RECENT_MAX = 20`），界面上没有任何地方能查看、改名或删除。启动时 `_clean_blf_dbc_history` 会**静默删掉**含缺失文件的组合；会话中途失效的候选只经 `_note_failed_dbc_candidate` 记一条 warning。打开后，文件卡片也不显示用了哪套 DBC。 | 用户不知道软件记住了哪些组合、为什么推荐这一组；上次用过的组合突然不再出现，只看到「未找到可自动匹配」；想换 DBC 只能关掉文件重新打开。 |
| U3 | **冲突详情最多列 8 条，而且无法复制。** `conflict_message` 截断后写进 `informativeText`，完整清单在任何地方都看不到。批量共用 DBC 遇到读不了或有歧义时，仍然弹标题为「批量 DBC 不匹配」、正文为「无法解码」的对话框，原因只追加在说明文字末尾。 | 用户要去改 DBC，但拿不到完整的冲突清单；批量导入时也分不清是「不匹配」还是「文件坏了」。 |
| U4 | **一处冲突就拒绝整个导入。** 例如两份 DBC 里各有一个名为 `Diag` 的诊断报文，日志里两个 ID 都出现了，结果整次导入被拒，另外 150 多个信号也导不进来。 | 唯一的出路是去掉一份 DBC，也就丢掉了那一份的全部信号。完整的解决方案要等 T4（按总线绑定、按身份区分）。 |
| U5 | **附近的 DBC 只按单份推荐，不会组合。** `_candidate_blf_dbc_paths` 对附近 DBC 逐个 `add([dbc])`。 | 第一次用「整车 + 台架」时，两份 DBC 各自只匹配一部分报文，推荐里看不到组合，只能手选（又会碰上 U1）。 |
| U6 | **速查面板没有覆盖多 DBC。** `quickref.py:145` 只写了「选择 DBC；标注完整匹配或抽样解码」。 | 新能力和冲突提示没有出现在发现性入口里。 |
| U7 | **从「最近打开」打开文件时，进程是冷启动的。** 普通格式计划的附带发现在 Windows 上已经实测确认（1.63 s，预热后是 0.62 s），但没有修。 | 窗口空闲 30 s 以上后，从最近列表打开文件会明显变慢。 |

### 1.3 对其他 section 的影响

| Section | 是否受影响 | 说明 |
|---|---|---|
| 时域 / FFT / 阶次 / FRF / UltraView 分析 | **无结构影响** | 这些分区只消费 `FileData` 和 `LazyZohFrame`。CAN 解码结果的形态没有变，oracle 逐信号相等；普通格式的传输去重在读端仍重建独立数组，不会出现共享可写别名。 |
| 批处理（BatchSheet / BatchRunner） | **受影响** | 见 F2。另外 Batch 来源探测仍走 `probe_blf_dbc`，即整读日志加旧探测，没有用扫描摘要，所以主窗口享受的两段式提速 Batch 只享受到一部分（DBC 缓存有效）。 |
| 项目保存 / 恢复 | 轻微 | 恢复时用保存的 DBC 绑定，所以通道名稳定。但用户在新会话里给同一日志**多加一份 DBC** 后，原有通道可能被限定改名（F2 的同一机制），按旧名保存的视图和通道编辑会对不上。T4 的「名称只负责展示」会一并解决；在那之前，U2 / U3 的提示文字里应说明这一点。 |
| 其他导入格式 | 已覆盖 | 预算账本按 label 汇总、取消轮询节流、打包传输、并行哈希、按内容去重都是跨格式改动，已有 oracle 验收。仓库内没有其他自研解压路径（只有 BLF），解压上限不需要推广。 |
| 采集 Cockpit | 无 | 采集侧不用 cantools 解析 DBC，不经过 `DbcSet`。 |

## 2. 用户决定（2026-12-11）

- **Q1（U4）冲突时允许「跳过有歧义的报文，导入其余信号」：同意。** 做成显式按钮，被跳过的报文写进文件卡片的导入诊断，不静默跳过（T4）。
- **Q2（F1）cantools 钉区间 `>=42,<46`：同意。** 本次不升级 venv、不重建冻结包；打包脚本打印实际版本（T1）。
- **Q3（U7）「最近打开」菜单弹出时预热：同意**（T7）。

## 3. Task

每个 Task 只跑自己的 owner 用例和对应的机械护栏，不跑全量。基线取改动前同一批聚焦用例的结果。本机既有红按 memory 清单剔除。

### T0　文档对齐（纯文档，不跑运行时测试）

- [ ] 找回「跨格式导入计划 2026-12-11」并提交（F4）。**本机做不到**：原文件不在本仓库和本机工作区，应在写它的那台机器上提交，本机不补写同名文件以免冲突。已知完成项：T1 `4c6e5a88`（预算账本按 label 汇总）、T2a `b81f5e9b`（取消轮询节流）、T2c `7a2c0c29`（ASC 直接列式读入）、T3b `82e5ded9`（BLF 解压上限）；其余 Task 状态未知。
- [x] 把 CAN 提速后续计划第 237 行「T6 待做」改为指向第 235 行的完成记录（F5）。
- [x] 在多 DBC 计划的执行记录末尾链接本文，说明 F2 已提前到本文 T2。

### T1　cantools 版本一致性（F1，依 Q2）

- [ ] `requirements.txt` 钉版本区间；三份 `tools/build_windows_folder*.ps1` 在构建日志里打印 cantools 版本。
- [ ] `test_cantools_alone_refuses_these_files_together` 改为 `pytest.mark.skipif(cantools < 45.2)` 并写明原因。另加一条**与版本无关**的断言：同一对 DBC 经 `DbcSet` 解码，两种 cantools 都得到相同的信号、值和单位。这条已有的 `test_complementary_dbcs_with_incompatible_attributes_decode_in_either_order` 就能覆盖，确认它在 42.x 上也是绿的即可。
- [ ] 统一后重建冻结包，用 X13 / L014 样本重做 A10 冻结包走查（单文件、错 DBC 重选、共用 DBC、项目重开、取消）。
- 门禁：`tests/test_can_multi_dbc.py tests/test_dbc_cache.py tests/test_packaging_imports.py tests/test_windows_build_script.py`。

### T2　探测与 Batch 使用和解码相同的显示名（F2，从 T4 提前的最小子集）

- [ ] 在 `blf_format.py` 的统计抽样和发现两个循环里，把 `signal_names.update(sig_name ...)` 改成经 `_signal_display_meta(msg, owners)` 映射后的显示名。`owners` 在探测开始时由 `dbc.signal_owners()` 取一次。`BlfDbcProbe.signal_names` 的语义因此变为「解码后的通道名」，在 docstring 里写明。
- [ ] 核对 `source_adapters.py` 的 BLF 描述符、`blf_dbc_candidates` 的「信号 N」计数和 `ScanSummary` 缓存是否依赖裸名。如有依赖，升级 `_SUMMARY_SCHEMA`，避免旧缓存给出旧名。
- [ ] 不在本 Task 内改 `signal_owners()` 的统计范围（是否只统计日志中出现的报文）。缩小范围会改变已有项目的通道名，这件事属于 T4 的迁移规格。
- [ ] 红测先写：单 DBC 两报文同名 `Torque`（即 R4 样本），以及整车 + 台架两份 DBC 使整车的 `Torque` 被限定的情况。Batch 枚举出的名称必须与真实子进程加载出的通道名集合相等，选中后能取到正确的值和单位。
- 门禁：`tests/test_blf_loader.py tests/test_can_multi_dbc.py tests/test_source_adapters.py tests/test_batch_source_integration.py tests/test_import_process.py -k "blf or can"`，以及 `tests/ui/test_batch_blf_dbc_context.py`（本机有 10 条既有红，只比较改前改后的差集）。

### T3　DBC 记忆可见化与组合选择（U1、U2、U5、U6）

交互原型：[2026-12-11-dbc-memory-certainty.html](../ui-prototypes/2026-12-11-dbc-memory-certainty.html)（四个场景：已有记忆、首次跨文件夹组合、文件夹规则自动套用、在对话框里管理记住的组合）。

设计原则：**记住的东西看得见；推荐写明理由；自动行为由用户开启；结果可追溯；失败不静默。**

**入口原则（2026-12-11 用户决定）：不设固定入口。** BLF / ASC 只占使用场景的一小部分，DBC 管理不进菜单、工具栏和设置页，只在用户与 DBC 打交道的时刻出现：打开 CAN 日志、点文件卡片上的 DBC 标签更换、规则自动套用后的提示、记住的组合失效。不打开 CAN 日志的用户看不到任何 DBC 相关界面。

| 面 | 行为 |
|---|---|
| 打开时：「为 xxx.blf 选择 DBC」对话框 | 取代 `QMessageBox` / `QInputDialog` / `QFileDialog` 三连。抬头列出日志事实（位置、帧数、报文 ID 数、通道）。每个候选是一张卡片，写明**来源**（已记住 / 同文件夹发现 / 工程绑定 / 已固定）、上次使用时间和日志、**证据**（命中帧数 / 总帧数、报文 ID 数、信号数和进度条）以及**状态**（完整匹配 / 部分匹配 / 有歧义 / 不可用）。完整匹配的默认选中并标「推荐」。不可用的组合放在「不能直接使用」组里，写明原因，并提供「重新定位…」和「从记忆中移除」。 |
| 组合编辑 | 选中的卡片展开文件列表，显示每个文件的贡献（命中 n 个 ID）。可以从**任意文件夹**逐个添加或移除文件，每次增删都在扫描摘要上重新探测，不重读日志。冲突就地显示在对应文件的行上（文件 A 与 B 对 n 个 ID 定义不同），不再弹模态框。 |
| 底部两个开关 | 「记住此组合」默认勾选，可以命名，注明下次会排在前面，可用「⋯」或「管理记住的组合」改名、删除。「以后 xxx 文件夹里的日志直接用它，不再询问」默认**不勾**，只对完整匹配的组合可用。只有这条规则才会跳过对话框。 |
| 打开后：文件卡片 DBC 标签 | 卡片上显示「DBC · 组合名」（绿点表示完整匹配，黄点表示部分匹配）；由规则套用的另加「规则」角标。点击弹出浮层，显示文件及路径、匹配证据、来源，只有一个按钮「更换 DBC…」，它打开同一个选择对话框（管理功能也在里面）。 |
| 每次解码后的提示 | 「已用〔组合〕解码 xxx · N 个信号 · 完整匹配〔· 已记住〕」，附「更换 DBC」。按规则套用时同样提示，另加「不再自动」：在规则生效的地方直接撤销，撤销后提示「已取消该文件夹规则，这次的解码结果不变」。规则套用永远不是静默的。 |
| 卡片「⋯」菜单 | 只出现在已记住的组合上：改名（原地编辑）、固定 / 取消固定、取消该组合的文件夹规则、从记忆中移除。 |
| 对话框内的「管理记住的组合（N）」 | 选择对话框底部的链接，把**同一个对话框**切换成列表视图，不另开窗口。列表列出全部记忆：固定星标、名称（点击改名）、文件、状态（缺失文件标红，不再在启动时悄悄删除）、最近使用、文件夹规则（标签，点 × 撤销）、移除 / 重新定位，以及「清除未固定的」。点「返回选择」回到选组合。说明文字写明记忆从何而来、上限 20、淘汰时跳过固定项。 |
| 容量提示 | 记住的组合达到 18 / 20 时，对话框底部加一行：再记住新组合会替换最久没用、未固定的那个。只是一行字，不弹框。 |
| 不碰 CAN 的用户清理旧记忆 | 不单独做入口，交给现有的统一偏好重置。实施时核对该重置是否覆盖新的 QSettings 键；没有覆盖就补上，而不是新增按钮。 |

**文案原则（2026-12-11 用户反馈「文字太多」后定）：** 界面上每个元素只放一个短语，不写解释句。卡片只显示名称、一个来源标签（推荐 / 已记住 / 同文件夹）、状态（完整匹配 / 部分 xx% / 有冲突 / 找不到文件）和覆盖条；文件行只写「n 个 ID」「无命中」「与 X 冲突」；按钮用「打开 / 仍然打开 / 取消 / 更换 / 不再自动 / 管理（N）」；开关写「记住」和「此文件夹以后自动使用」。路径、证据细节放在 tooltip 里。上表各行的文字是行为说明，不是界面文案，界面文案以原型为准。

实施要点：

- [x] 持久化从 `list[list[path]]` 升级为带版本的记录：`{id, name, files, pinned, last_used, last_log, folder_rules}`，存在 QSettings 的新键下。旧键在首次读取时迁移，旧格式保留一个版本以便回退。缺失文件的组合**保留并标注**，不再在 `_clean_blf_dbc_history` 里删除。淘汰时跳过固定项。数据由新的 holder 拥有（例如 `DbcLibrary`，放在 `_state_holders.py` 或独立模块），`window.py` 不新增散状态。
- [x] 候选生成（`_candidate_blf_dbc_paths`）给每个候选附带 `sources`；自动探测失败的候选不再丢弃，而是带 `failure` 进入对话框的「不能直接使用」组。文件缺失的组合不计入 `AUTO_PROBE_LIMIT`。
- [x] 文件夹规则：精确匹配日志所在目录（不递归），而且只在本次扫描探测结果为**完整匹配**时生效。不完整、有歧义或文件缺失时，回退到对话框，并在对话框顶部说明「规则未生效：原因」。工程恢复和 Batch 显式绑定的优先级高于规则。
- [x] 文件卡片的「更换 DBC 并重新解码」走现有的 `_import_one_steps`，复用该文件的扫描摘要，新来源替换旧来源（和关闭再打开的语义相同，View 中的通道按复合身份重新绑定）。如果复用摘要做不到，首版可以退化为「关闭并用新 DBC 重新打开」，并在规格里写明。
- [x] 对话框接受时返回 `list[str]`，加上 `remember` / `name` / `rule` 三个字段。`_prompt_blf_dbc` 的 `sys.modules` 打桩缝保留，供测试使用。
- [x] 附近 DBC 的组合候选（U5）：多份附近 DBC 各自命中互不相交的帧键，并且合并后覆盖率明显更高时，追加一张「组合推荐」卡片。
- [x] 同步 `quickref.py` 的 BLF 行（写明「记住的组合在打开 / 更换 DBC 的对话框里管理」），用 `/update-hints` 更新滚动提示，并给帮助页的「CAN 总线录制」卡片补同一句。不新增菜单项或快捷键。
- 护栏：`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/ui_kit/test_qss_border_shorthand.py`、`tests/ui/test_qsettings_isolation.py`（新的 QSettings 键必须走隔离）。
- 门禁：`tests/ui/test_blf_open.py tests/ui/test_blf_batch_import.py tests/ui/test_project_session.py -k "blf or dbc"`，再加上新增的 DBC 库单测（迁移、淘汰、规则匹配、缺失文件）。最后在**真实窗口**走查原型里的四个场景；本机 Qt 缺字体，offscreen 截图不能作为视觉验收。

**T3 实施记录（2026-12-11，未提交）：**

- 模型：`mf4_analyzer/blf_dbc_library.py`（`DbcLibrary` / `DbcSetRecord`，新键 `blf/dbc_library_v1`，旧键 `blf/recent_dbc_path_sets` 首读迁移，并在每次保存时继续写一份供旧版读取）；`mf4_analyzer/blf_dbc_choice.py`（卡片文案、状态、`DbcChoice`）。窗口持有 `_dbc_library`，`_blf_dbc_history` 已删，状态所有权白名单从 6 项缩到 5 项。
- 对话框：`ui/widgets/dbc_choice_dialog.py`。打开链路的 `QMessageBox` / `QInputDialog` 三连换成 `_choose_dbc_for_log` 一个缝；`_prompt_blf_dbc` 保留，作为对话框里「＋ 新建组合 / 添加文件 / 定位…」的文件选择器。新建或编辑的组合以 `action="probe"` 返回，在扫描摘要上重新探测后再次显示对话框。
- 「更换 DBC」首版按计划退化为**重新打开并替换旧来源**：复用磁盘上的扫描摘要缓存，不重读帧；旧来源直接关闭，不弹「仍被 View 引用」的确认；新来源加入当前 View。**旧来源在 View 中勾选的通道不会迁移，需要重新勾选。**
- 文件卡片的 DBC 标签用菜单承载「浮层」：列出文件（tooltip 为完整路径）和「更换 DBC…」，暂不显示匹配证据。
- 子进程的 DBC 错误现在带回出错文件路径（`outcome["dbc_path"]` → `ImportProcessError.path`），对话框据此标出出错的文件行。
- Batch 的「共用 DBC」分支（主窗口多文件和批处理表格的 `batch`）仍走 `_prompt_blf_dbc` 加 `_ask_blf_dbc_error_action` / `_ask_blf_batch_mismatch_action`，文案统一留给 T4；批处理表格的「逐个」分支已用新对话框。
- 统一偏好重置：仓库里**没有**这个入口，所以不存在需要覆盖新键的地方。清理只能在对话框「管理」页里做（「移除」「清除未固定的」），按入口原则不新增按钮。
- 滚动提示：新交互都是可见按钮，不属于 `hints.py` 收录的非自明手势，所以不加；`quickref.py` 的 BLF 行和帮助页「CAN 总线录制」卡片已同步，v8.5.1 changelog 加了一条。
- 测试：`tests/test_blf_dbc_library.py`（8 条）、`tests/ui/test_dbc_choice_dialog.py`（12 条，含规则自动套用、取消自动、不记住、缺失文件、附近组合、更换 DBC）。旧打桩迁到 `tests/_helpers/dbc_choice.py` 的 `stub_dbc_dialog`。
- **未做：** 真实窗口走查原型里的四个场景（本机 Qt 缺字体，offscreen 不能做视觉验收）。

### T4　冲突与错误的剩余部分（U3、U4）

- [x] 冲突的完整清单进入对话框的行内提示（前 8 条可见，其余折叠展开），可以复制。子进程错误详情需要带回一个有上限的冲突列表。
- [x] 批量共用 DBC 循环里，读不了或有歧义时使用同一套文案，标题区分「DBC 无法读取 / DBC 定义有歧义」，保留「跳过此文件 / 停止剩余导入」。
- [x] 如果 Q1 同意，在组合编辑区为冲突提供「跳过这 N 条报文继续导入」：`decode_can_columns` 接受显式的 `excluded_keys`，被跳过的报文写进文件卡片的导入诊断和 DBC 浮层，项目保存时记录，恢复时同样应用。
- 门禁同 T3，另加 `tests/test_can_decode.py tests/test_import_transport.py tests/ui/test_import_diagnostics.py`。

**T4 实施记录（2026-12-11，未提交）：**

- 冲突清单：`dbc_set.conflict_report` 给出有上限的冲突行（200 条）和完整的帧键列表（4096 个以内；超出时 `keys_complete=False`，不提供跳过）。scan 内探测的失败字典、子进程错误（`outcome["dbc_conflicts"]` → `ImportProcessError.dbc_conflicts`）和进程内 `DbcConflictError` 都带上它。对话框里冲突卡片可以选中但不能直接打开，选中后显示「N 处冲突」：前 8 条，「展开其余 n 条」，「复制」。
- 跳过：「跳过这 N 条报文并打开」→ `DbcSet.excluding(keys)`，被跳过的帧键既不解码也不参与冲突检查。`probe_can_summary` / `load_can_log` 新增 `excluded_keys`，先在扫描摘要上重新探测，再解码。被跳过的报文写进来源 `warnings`（导入详情可见），并出现在 DBC 标签菜单里；工程文件新增 `dbc_excluded_keys`，只在非空时写，恢复时照样应用，不再询问。旧版读到该字段会忽略，于是会重新碰到冲突并弹出选择，不会误读数据，所以**不升 schema 版本**。
- 批量共用 DBC：`_ask_blf_batch_mismatch_action` 新增 `code`，标题区分「DBC 无法读取 / DBC 定义有歧义 / 批量 DBC 不匹配」，保留「跳过此文件 / 停止剩余导入」。批处理的共用 DBC 链不提供「跳过冲突报文」。
- 测试：`tests/test_can_multi_dbc.py::test_conflict_report_and_excluded_keys_decode_the_rest`，`tests/ui/test_dbc_choice_dialog.py` 新增 3 条（冲突面板、键列表不完整时不提供跳过、跳过后解码并经工程恢复）。门禁：491 passed，2 failed（本机符号链接权限的既有红）。

### T5　清理同步旧链（F6）

- [x] 确认 `resolve_blf_dbc_paths_for_batch` 及其下游没有生产调用方（`git grep` 加 BatchSheet 入口）。把测试迁到 `resolve_blf_dbc_paths_for_batch_async`，然后删除这条同步链，连同其中的宽泛 `except Exception`。
- [x] 如果有测试只能覆盖同步链，先在 async 链上补等价用例，再删除。
- 门禁：`tests/ui/test_blf_open.py tests/ui/test_blf_batch_import.py tests/ui/test_batch_blf_dbc_context.py`，以及 `tests/ui/test_main_window_state_ownership.py`（删除方法后白名单只会缩小）。

**T5 实施记录（2026-12-11，未提交）：** 生产代码里只有 BatchSheet 调用 `resolve_blf_dbc_paths_for_batch_async`，同步链没有调用方。已删除 `resolve_blf_dbc_paths_for_batch`、`_resolve_blf_dbc_paths`、`_validated_blf_dbc_paths`（含宽泛 `except Exception`）、`_choose_blf_dbc_with_retry`、`_probe_blf_dbc_candidates` 和它的取消作用域、`_format_blf_dbc_candidate` / `_format_blf_probe_reason`，以及旧的 `_ask_open_blf_dbc_dialog` / `_ask_blf_dbc_candidate_action` / `_ask_multiple_blf_dbc_candidates`。`_ask_blf_dbc_error_action` / `_ask_blf_dbc_mismatch_action` 仍被批处理共用 DBC 分支使用，所以保留。只测同步链的用例已迁移：「稀有 ID 的绑定 DBC 不被丢弃」改走 async 链，「探测未完成仍可选」与「候选去重、缺失不占探测名额、超出上限显示未校验」改用新模型断言；纯格式化文案的用例随函数一起删除。`test_asc_can_open` 里原来打桩 `_resolve_blf_dbc_paths` 的用例实际上没有测到东西，现在改为看守 `_scan_can_log_steps` 和 `_import_dbc_choice_steps`。门禁 168 passed（已排除 `test_batch_blf_dbc_context` 中本机等 QThreadPool 超时的既有红）。

### T6　BLF 声明大小的兼容处理（F3，低优先）

- [~] 先收集证据：找 2–3 个非 CANoe / python-can 写出的 BLF（如 Kvaser、IPEmotion、Vector 旧版 CANalyzer），统计「声明 == 实际」是否成立，读数写进 lesson `import-inflate-capped-by-declared-size`。
- [ ] 只有出现反例时才改：`declared == 0` 视为「未知」，用 `_MAX_CONTAINER_BYTES + 1` 作为解压上限；声明值不为 0 但实际超出时仍判为损坏。不要为了兼容放宽到无上限。
- 门禁：`tests/test_can_columns.py tests/test_blf_loader.py`，并用 testdoc 全部 50 个 BLF 做列逐字节对照。

**T6 取证记录（2026-12-11）：** 本机 `testdoc/` 有 34 个 BLF。文件头 application id 全部是 247（v104.62，不在 python-can 的已知 id 表中），共 184,748 个容器，`declared == actual` 全部成立，没有 `declared == 0`。样本只有**一个**写入程序，其他写入程序**仍未验证**，也没有反例，所以按计划**不改代码**。读数已写进 lesson `import-inflate-capped-by-declared-size`。脚本在会话 scratchpad，没有入库。拿到 Kvaser / IPEmotion / 旧版 CANalyzer 的样本后再复核。

### T7　最近打开预热（U7，依 Q3）

- [x] 「最近打开」菜单 `aboutToShow` 时调用 `prepare_open()`，用 bound method 连接。
- 门禁：`tests/ui/test_import_coordinator.py` 加上最近列表相关用例；在 Windows 真机重测 `test1.mf4`，空闲 40 s 后应接近预热读数。

**T7 实施记录（2026-12-11，未提交）：** 「最近打开」菜单的 `aboutToShow` 已经以 bound method 接到 `_populate_recent_menu`，预热调用直接加在该方法末尾：`self._imports.prepare_open()`，不新增连接。`_start_prewarm` 自带的守卫（窗口隐藏或最小化、正在关闭、忙碌时不预热）照常生效。测试：`tests/ui/test_import_coordinator.py::test_opening_the_recent_menu_prepares_the_reader`。`tests/ui/test_toolbar.py` 有 3 条宽度/紧凑模式用例失败，去掉本改动后同样失败，属于本机缺字体导致的既有红。**Windows 真机重测 `test1.mf4`（空闲 40 s 后的打开耗时）尚未做。**

## 4. 执行顺序

T0 → T1 → T2，这三项互相独立，而且都很小，可以先做；T2 会改变 Batch 可见行为，应尽早做。T3 与 T4 改的是同一组对话框，按 T3 → T4 顺序做。T5 在 T4 之后做，避免同时改两条链。T6、T7 不依赖其他 Task，随时可做。多 DBC 计划的 T4（按总线、按身份区分）仍是正确性的根本方案；本文 T2 和 T4 的 Q1 选项都是它落地前的过渡，届时由它收口。

## 补记（2026-12-12）：真实日志复查后的修复与兼容合并

- **真实日志打不开对话框（已修，`709e9444`）**：对话框头部统计对 `CanScanSummary.id_values`（numpy 数组）做了真值判断，任何走到对话框的真实 CAN 日志都报「truth value of an array ... is ambiguous」。测试替身替换了整个 `_choose_dbc_for_log`，所以这一行从没执行过。现在抽成 `_dbc_log_facts`，替身也会调用它，另有一条测试走真实入口。同一提交还修了三处：「未完成」卡片点打开后对话框原样再弹；用规则自己的组合「仍然打开」部分匹配时悄悄删掉文件夹规则；勾了规则但没勾「记住」时规则丢失。另删除了 T5 漏删的 `_accept_blf_dbc_candidate`。
- **兼容的重复定义不再算冲突**：X13 的 `SBW_PPV_PCAN1_V5.0_250826.dbc` 和它的 `_Filled` 版本对 0x11 / 0x12 的共有信号定义逐项相同（起始位、长度、字节序、符号、比例、偏移、单位），`_Filled` 只多了 Reserve 信号。`dbc_set.compatible_superset` 的判据：报文名与长度相同，同名信号定义完全一致，且有一份定义包含全部信号。满足时用这份解码，共有信号的数值与只用任一份时逐位相同。其余情况（共有信号不一致、报文名不同、两边都不包含全部信号）仍然判为冲突，不按文件顺序静默选取。合并说明经 `BlfDbcProbe.merged_definitions` 带回，写进导入详情和候选卡片的悬浮提示。
- **对照 CANoe**：CANoe / CANalyzer 按通道分配 DBC；同一通道上挂多个 DBC 时，列表中靠前的优先，重复定义被静默忽略（Vector CANalyzer Quickstart V7.6 第 12 页）。TraceLab 只合并可以证明数值不变的情况，真正的歧义仍然交给用户选择。「以哪份为准」和按通道分配 DBC 尚未实现。
- **实测**：离屏重放 X13 L030.blf，六份 DBC 的组合从「有冲突」变为可打开；实际解码 49 个信号，包括 `RWA1_RackPosn` 和 `HWA1_HwTq`，导入详情列出 0x11 / 0x12 的合并说明。门禁（CAN/DBC IO 与打开流程）449 passed，3 failed，均为本机符号链接权限的既有红。
