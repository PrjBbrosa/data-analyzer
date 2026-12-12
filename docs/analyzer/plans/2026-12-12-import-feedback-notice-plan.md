# 导入反馈提示卡与文件卡片角标计划

2026-12-12 · 已实施（未提交），Windows 复核待做；实施与验收记录见文末。三项设计取舍已由用户按建议确认，见「已定事项」。交互参照为原型
[`ui-prototypes/2026-12-12-import-feedback.html`](../ui-prototypes/2026-12-12-import-feedback.html)
（提交 `fdbf37a4`）。本计划把原型落到现有代码上：定组件边界、数据来源、多文件和边界情况的行为，以及验收范围。原型示例里的数字和文件名只用来演示，不作为验收数据。

## 现状与问题

| 现象 | 查证结果 | 位置 |
| --- | --- | --- |
| 一个文件有多类诊断时，用户只看得到最后一条 | `_toast_io_load_diagnostics` 先弹汇总，再在循环里逐条弹 dropped / skipped / skipped_vars / fs_estimated / renamed / warnings。之后 `_consume_wwt_import_outcome` 可能再弹一条。`Toast` 每个宿主只有一个实例，新消息直接替换旧的，所以这些提示在同一帧内互相覆盖。 | `ui/main_window/_project_io_mixin.py:1210`、`:1287`；`ui/widgets/toast.py` 类注释「a new message replaces the current one」 |
| 汇总读不出规模 | 结构化诊断按通道逐条存 issue（例如 `single_sample` 每个通道一条）。`format_import_summary` 按 message 去重，只取前 3 条，于是 1,243 个单点通道显示为三个通道名加「另有 1240 项」，看不出是同一类原因。 | `io/import_diagnostics.py:108`、`io/loader.py:1218` |
| 多文件导入时，逐文件的提示也会弹 | `_import_one_steps` 在 `notify=False` 时不弹成功提示，但 `_toast_io_load_diagnostics(*metas)` 不看 `notify`，每个文件照弹，最后才被批量汇总「N 个文件有导入提示」覆盖。 | `_project_io_mixin.py:1533`、`:901` |
| 提示消失后找不回、看不出哪个文件有问题 | 文件卡片已有 ⓘ「导入详情」按钮，但它一直是同一个灰色图标，不区分正常、提示、部分导入和未记录。详情弹窗是一整块纯文本。 | `ui/file_navigator.py:145`、`ui/widgets/import_diagnostics.py` |

原型针对的正是这几点：一次导入一张提示卡，详情收进文件卡片的角标，角标按状态着色。

## 共用约定

**组件边界。** 新建独立控件，不改 `Toast`。`Toast` 由 MainWindow、BatchSheet、MarkupEditor 共用，DBC 计划（`2026-12-12-dbc-choice-and-file-card-layout-plan.md` 任务三）刚把它定为「单行、按宽度省略、短提示尺寸位置不变」。导入提示卡是多行的，带标题，锚定在文件栏旁，与这些约定冲突。本计划完成后，`Toast` 的代码和既有用例都应保持不变。

**UI 无关的摘要层。** 在 `mf4_analyzer/io/import_diagnostics.py` 新增纯函数（例如 `summarize_import_notice(source_metadatas)`），输入一个文件卡片的全部来源元数据，输出：

- `tone`：`warn` / `info` / `none`；
- `title`、`summary`：卡片上的一行标题和一句摘要；
- `groups`：每组包含 `code`、`heading`（含计数）、`explanation`、`examples`（最多 N 个，例如 5 个）和 `total`。

规则如下：

- 结构化 issue 按 `code` 分组计数，不再按 message 去重。旧字段（`uncovered_legacy_metadata` 剩下的 dropped / skipped / renamed / warnings / fs_estimated）各自成组。WWT outcome 里没被结构化诊断覆盖的项见「实施偏差」第 3 条。
- 去重在这一层完成。**不要把「两项记录可能涉及相同通道，分别展示」这类解释写进界面。**如果旧字段和结构化 issue 确实无法对齐，就补对齐规则，或者在对应格式的 loader 里补结构化 issue。
- 每个 code 的标题和说明集中放在一张表里。未登记的 code 退回原 message，并计数显示。新增 code 时，测试会提醒补表。
- 本层不 import PyQt5：`io/` 在导入子进程里运行，不应该碰 GUI。`io/` 目前没有现成的 import 护栏，任务一的用例里加一条子进程断言（做法参照 `tests/test_signal_no_gui_import.py`）。

**状态与色调。** 角标和提示卡用同一套映射：

| 聚合结果 | 角标 | 是否弹提示卡 |
| --- | --- | --- |
| `state == "partial"`（有数据被跳过） | 琥珀色「!」 | 弹 |
| `state == "warning"` | 默认琥珀色「!」；所有 issue 都属于信息类白名单（例如 `time_unit_converted`、`unit_converted`）时用蓝色「i」 | 琥珀色弹；蓝色不弹，只着色角标并在状态栏写一句（已定事项 2） |
| `state == "complete"`，且 `unknown_sources == 0` | 保持现在的灰色 ⓘ | 不弹，沿用现有成功提示 |
| 诊断未记录（`aggregate` 为 `None`，或 `unknown_sources > 0`），且没有任何旧字段提示 | 灰色 ⓘ，tooltip 写「导入诊断未记录，不代表已确认无异常」 | 不弹。只有旧字段提示的格式（MAT、HDF 等）照上面几行按提示内容着色和弹卡 |

估算采样率（`fs_estimated`）一律按琥珀色处理，即使它的严重度是 `warning`。依据 CLAUDE.md：「绝不臆造采样率」，估算值必须让用户看见。

**减少动态效果。** `ui/startup_splash.py:119` 已有 `detect_system_reduced_motion()`，提示卡直接复用并在首次收起时读一次、之后缓存（见「实施偏差」第 1 条）。

## 任务一 · 摘要纯函数

**负责文件**　`mf4_analyzer/io/import_diagnostics.py`，用例放在 `tests/test_import_diagnostics.py`。

- [x] 先写失败用例：
  - 1,243 条 `single_sample` issue 加 2 条 `no_time_overlap` 时，得到两组，计数分别为 1,243 和 2，标题不含具体通道名，示例不超过上限。
  - 旧字段与结构化 issue 重叠时只计一次（复用 `uncovered_legacy_metadata` 的判据）。
  - 多个逻辑来源共享同一文件级 issue 时只计一次（沿用 `aggregate_import_diagnostics` 按来源路径去重的方式）。
  - 色调映射覆盖上表四行，另覆盖 `fs_estimated`。
  - 未登记的 code 退回原 message。
  - 子进程里 `import mf4_analyzer.io.import_diagnostics` 后，`PyQt5` 不在 `sys.modules` 中。
- [x] 实现 `summarize_import_notice` 和 code 表。状态栏改用它的 `status_line`；`format_import_summary` 保持不变（见「实施偏差」第 2 条）。
- [x] 用例：`TMPDIR=/tmp .venv/bin/python -m pytest tests/test_import_diagnostics.py -q`。

## 任务二 · 文件卡片角标与分组详情

**负责文件**　`mf4_analyzer/ui/file_navigator.py`（`_FileRow`）、`mf4_analyzer/ui/widgets/import_diagnostics.py`、`mf4_analyzer/ui_kit/style.qss`。用例放在 `tests/ui/test_import_diagnostics.py` 和 `tests/ui/test_file_navigator.py`。

- [x] `_FileRow` 根据 `summarize_import_notice(self._fds 的元数据)` 设置 `_btn_import_details` 的图标、`importState` 属性、tooltip 和无障碍名称。在 `add_fid` / `remove_fid` / `refresh_file` 时重新计算。颜色写进 QSS 的属性选择器，用 `border-color` 等单项属性，不用 `border:` 简写。不新增裸类型规则，`QToolButton` 已在子控件覆盖表里。
- [x] 详情弹窗改为分组布局：顶部是来源文件名；每组依次是标题（含计数）、说明、可展开的示例列表。保留一个「复制全部」按钮，内容就是现有 `import_details_text` 的纯文本，方便报问题时附上。`import_details_text` 不删，现有用例继续断言它。
- [x] 弹窗仍归文件卡片所有，随卡片销毁（保住 `test_file_card_details_survive_toast_and_follow_row_lifetime`）。关闭后焦点回到角标。
- [x] 用例：角标四种状态；一张卡片有多个逻辑来源（HDF 拆分、WWT 多组）时计数不重复；分组弹窗的组数、计数和示例上限；「复制全部」的内容与 `import_details_text` 一致。
- [x] 运行 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_import_diagnostics.py tests/ui/test_file_navigator.py tests/ui_kit/test_qss_border_shorthand.py tests/ui_kit/test_qss_subcontrol_coverage.py -q`。

## 任务三 · 导入提示卡

**负责文件**　新建 `mf4_analyzer/ui/widgets/import_notice.py`；`mf4_analyzer/ui/main_window/window.py` 只负责构造并持有一个实例（例如 `self._import_notice`），只在这一个文件里赋值，避免触发状态所有权棘轮。用例放在 `tests/ui/test_import_notice.py`（新建）。

- [x] **外观与内容。** 卡片包含图标、标题、一句摘要，以及「收起」「查看详情」两个按钮。宽度上限约 360 逻辑像素，摘要自动换行，最多 3 行，超出省略，完整文字放 tooltip。卡片是 MainWindow 的子控件，不是顶层窗口，避免 macOS 原生阴影（与 `PeekOverlay` 的做法相同）。
- [x] **定位。** 正常情况：贴在文件栏右缘外侧，顶边与对应文件卡片的角标对齐，水平和垂直方向都限制在主窗口可见区域内；不能盖住文件栏本身。其他情况：
  - 文件栏折叠：锚到左侧折叠条，不自动展开文件栏。
  - 目标卡片滚出了文件列表视口：锚到视口中离它最近的边缘，不自动滚动。
  - 窗口很窄，放不下文件栏右侧的位置：在图表区内水平居中，避开底部状态栏和页脚（复用 `_toast_bottom_chrome_clearance`）。
  - 父窗口缩放、移动、文件栏宽度变化时重新定位，与 `Toast` 一样用事件过滤器。
- [x] **时序。** 停留 8 秒（与 `Toast._ACTION_HOLD_MS` 一致）。鼠标悬停或卡片内有焦点时暂停计时，移开后从剩余时间继续；窗口失活时也暂停。显示时不抢焦点（不调用 `activateWindow`）。卡片有焦点时按 Esc 等于「收起」。
- [x] **收起。** 自动收起和点「收起」都执行：隐藏卡片，再让一个小图标从卡片图标飞到角标（约 300 ms），然后角标闪一下。系统开启减少动态效果，或角标不在可见区域时，不播动画，直接隐藏。用户点「收起」且焦点原本在卡片里时，焦点交给角标。再来一次导入时，取消正在播放的动画。
- [x] **查看详情。** 打开任务二的分组弹窗。弹窗属于文件卡片，不属于提示卡。
- [x] **信号连接。** 不新增 `.connect(lambda`（受 `test_no_lambda_signal_connections.py` 约束），用 bound method 或 `functools.partial`。
- [x] 用例（离屏）：
  - 几何：四种定位情况下卡片在主窗口内、不与文件栏相交。
  - 计时：悬停时暂停、移开后继续，用假时钟或手动驱动计时器，与 `test_widgets_misc.py` 的 Toast 用例做法一致。
  - 收起：收起后焦点回到角标；减少动态效果开启时不创建飞行控件。
  - 连续两次导入：第一次的动画被取消，不留残余控件。
  - 生命周期：用 `qtbot.addWidget` 托管 MainWindow，遵守 `tests/ui/test_qt_fixture_lifecycle.py` 的泄漏守卫。

## 任务四 · 接到导入流程

**负责文件**　`mf4_analyzer/ui/main_window/_project_io_mixin.py`（`_import_one_steps`、`_toast_io_load_diagnostics`、`_consume_wwt_import_outcome`、`_start_import_paths` 的批量汇总），以及 `window.py` 里转发到通道编辑器抽屉的分支。用例放在 `tests/ui/test_import_diagnostics.py`。

- [x] **单文件导入。** 有诊断且色调不是 `none` 时，只显示一张提示卡，替代原来的汇总 toast 和逐条 toast。状态栏仍写一句摘要。没有诊断时沿用现有成功提示，包括 CAN 的 `_toast_can_decoded`。
- [x] **多文件导入。** 逐文件不弹任何提示（修正 `_toast_io_load_diagnostics` 不看 `notify` 的问题）。结束时沿用现有的单行汇总 Toast「已打开 N 个文件，M 个文件有导入提示；可在文件卡片查看详情」，同时让这 M 个文件的角标闪一下；不弹提示卡（已定事项 1）。角标不在可见区域或开了减少动态效果时不闪。
- [x] **只有信息类提示的单文件导入。** 不弹提示卡，角标着蓝色，状态栏写一句摘要；成功提示照常（已定事项 2）。
- [x] **项目恢复。** `_restoring_project` 期间不弹提示卡，但角标照常按恢复出来的诊断着色（`test_project_reopen_recomputes_diagnostics_and_keeps_details` 加一条角标断言）。
- [x] **通道编辑器抽屉以模态打开时。** 不弹提示卡。只更新角标，并在抽屉里用现有 `Toast` 弹一句无按钮的摘要；`toast()` 现有的转发逻辑会丢掉按钮，这里不能依赖它带按钮。
- [x] **导入失败。** 不弹提示卡，仍走现有的错误对话框和重试路径。
- [x] 用例：
  - 每个场景各断言一次：主窗口 `Toast.show_message` 的调用次数，以及提示卡是否显示。直接验证「不再连弹多条」。
  - 多文件导入：只有结束时一条汇总 Toast，提示卡不显示，有提示的文件角标都触发了闪烁。
  - 只有信息类提示：提示卡不显示，角标为蓝色，状态栏有摘要。
  - 现有的 `test_csv_gui_consumes_attrs_and_does_not_announce_partial_success`、`test_multi_file_partial_import_has_no_unconditional_success`、`test_real_wwt_empty_axis_keeps_good_curves_and_warns_once` 保持绿；文案断言变化时，只改到新文案，不放宽断言。
- [x] 运行 `.venv/bin/python scripts/select_test_gate.py --from-diff` 选出 owner，再加上以下护栏：`tests/ui/test_main_window_state_ownership.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_import_boundaries.py`、`tests/test_startup_import_boundary.py`。

## 集成验收

- [x] **真机渲染**（样本有调整，见「实施与验收记录」）。 在 Cocoa 下实际打开以下样本并截图：带单点通道的 MF4（共享时间轴模式，沿用 `docs/analyzer/verify/2026-12-04-mf4-shared-axis-v2/` 的同一样本）、毫秒时间列的 CSV、空时间轴的 WWT、估算采样率的 ZFD。每个样本截三张：提示卡显示、收起后角标着色、详情弹窗。另截文件栏折叠和窄窗口两种定位。离屏结果只作排版草稿（见 CLAUDE.md Gotchas）。按 `scripts/probe_ui_chrome.py` 的做法，修前修后各跑一次，比对像素和哈希；不把核对清单丢给用户人工检查。
- [ ] **Windows 复核。** 由在 Windows 环境工作的会话按 DBC 计划的方式，在 100% 和 150% 缩放下各复核一次定位，以及收起时焦点是否回到角标。
- [x] **说明文档。**
  - `ui/quickref.py` 的「导入详情与部分导入」改写：角标颜色的含义，以及提示收起后从哪里找回。
  - 运行 `/update-hints`，判断是否需要新增滚动提示。
  - 用户可见的变化写进下一个版本（8.5.1）的使用说明更新记录。本计划不升版本号。
- [x] **经验条目。** 修完后在 `docs/lessons-learned/` 写一条：单例 toast 在循环里连发时，只有最后一条可见，并登记到 `INDEX.md`。
- [x] 最后运行 `git diff --check`。

## 实施偏差（2026-12-12 实施时发现，已按下列处理）

1. **减少动态效果的检测没有下沉到 `ui_kit`。** `ui/startup_splash.py` 的模块说明规定它不 import `ui_kit`（启动面板是独立子进程，首帧要轻），下沉后要么破坏这条约束，要么两边各留一份。提示卡改为在首次收起时调用 `startup_splash.detect_system_reduced_motion()` 并缓存。`ui_kit/motion.py` 已有的 `MotionPolicy` 是逐实例策略、不读系统设置，不适合替代。
2. **`format_import_summary` 不改。** 批处理（`batch._loader_source_diagnostic`）也用它生成逐项 warnings 文本，改成分组计数会改变批处理结果表。GUI 状态栏改用 `ImportNotice.status_line`。
3. **WWT 视图布局提示仍走底部 Toast。** `_consume_wwt_import_outcome` 在去掉结构化诊断已覆盖的项之后，剩下的是公式、View 数量上限等**视图布局**问题，不是文件数据问题，放进文件卡片的角标和详情会让「这个文件有问题」的含义变混。它和提示卡位置不同，不会互相覆盖。实施时还发现去重有漏洞：同一条无法解析的记录，结构化诊断记为 `skipped_channel`（带记录号），布局结果记为 `unknown_record`（只有通道名），旧代码只比对 `(code, detail)`，两边都会报。改为按记录号或通道名去重（`wwt_document.is_skipped_record_issue`）。以前这个重复被「后一条 toast 覆盖前一条」掩盖了。
4. **旧字段条目的 `reason` 不进示例。** `reason` 是内部代码（`all-NaN`、`non-FLOAT32: UINT32`、`missing-time`），示例只列通道名，原因由分组说明承担。
5. **新增 `missing_formula_ref` 分组。** WWT 公式引用缺失的逐条 message 已经写清是哪个通道、缺哪些引用，分组标题为「未生成的 WinWert 公式通道 · N 个」，示例直接用 message，不再只列名称。以前未登记的 code 会落成「同类提示 · N 项」。
6. **QSS 色值复用现有调色板。** 新规则最初带了 15 个新色值，触发 `test_qss_palette_ratchet`（只许缩小），已全部换成与之最接近的现有色值；`QPushButton#importNoticeDetails` 原本既写在合并规则里又单独写了一条，触发 `test_qss_duplicate_selectors`，已拆成两条独立规则。

## 已定事项（2026-12-12 用户确认，均按建议）

1. **多文件导入的结束提示。** 沿用现有单行汇总 Toast，有提示的文件角标闪一下，不弹提示卡。弃选的方案是弹一张列出前 3 个文件的汇总卡：改动大，也容易挡住多个文件卡片。
2. **信息类提示不弹卡。** 例如时间单位换算，数据本身没有损失：只给角标着蓝色，状态栏写一句，避免提示卡变成常态噪音。
3. **保留收起时的飞行动画。** 它是告诉用户「提示收到哪去了」的主要线索。减少动态效果开启、或角标不可见时跳过，规则见任务三。

## 不在本轮范围

- 非导入类的 warning 提示（UltraView、通道编辑、批处理等）继续用 `Toast`，样式不变。
- 批处理页（`BatchSheet`）和采集 Cockpit 的导入反馈。
- 诊断 schema（`schema: 1`）不升级，不改项目文件格式。

## 实施与验收记录（2026-12-12）

改动未提交；工作区里其他会话的在途文件（`CSER TTR/`、另两份 plan）没有动。

**聚焦测试。** 改动前基线（HEAD `cc28430d`）：导入诊断、文件栏、杂项控件共 113 条全过。实施后先跑了一轮宽选测（`select_test_gate` 的 owner + `tests/ui_kit` + 各护栏，66 个文件）：1998 过、10 败、1 错。其中 6 条是这次改动引起的，已修：
- `test_mf4_import_flow` 三条、`test_asc_can_open` 和 `test_wwt_import_flow` 各一条：它们断言警告会通过 toast 发出，现在这些内容改在提示卡上显示。断言已改为检查提示卡，`_capture` 同时收集 toast 和卡片内容；WWT 的重叠用例把卡片文字也纳入「不得泄露内部代码」的检查。
- `test_qss_duplicate_selectors`（见实施偏差第 6 条）。

其余 4 败 1 错在 HEAD 树上用同一批用例复现，都是既有红：`test_channel_editor_export` 两败一错、`test_dbc_choice_dialog` 视口一条、`test_qss_palette_ratchet`（HEAD 已是 212 > 208，本次没有让它变得更糟）。另有 13 个同样「截获 toast 再导入」、但不在选测里的 UI 文件，加上 `test_main_window_overlay_risk`，共 551 条全过。修完后的复跑（导入诊断 ×2、提示卡、项目会话、MF4/WWT/ASC 流程、文件栏、`tests/ui_kit`、状态所有权、lambda 棘轮、UI 分层、菜单按钮合同、signal/启动边界、通道编辑器、DBC 选择）：805 过，红的仍是上面那 4 败 1 错。帮助/速查/提示：222 过。`git diff --check` 干净。全量没有跑（不符合 CLAUDE.md 规定的四种情况）。

**Cocoa 真机**（`scripts/probe_import_notice.py`，dpr 2.0，证据在 `.state/import-notice-probe/after/`）。样本与原计划不同：本机没有现成的「毫秒时间列 CSV / 空时间轴 WWT / 估算采样率 ZFD」，改用 `testdoc` 里实际会出提示的三个文件：MF4 `2.W04_360_1s_rt_11201724`（重名通道 160 个）、WWT `U-Can_EO3_000089`（未生成的公式通道 2 个）、ZFD `Axial_000031`（重名通道 1 个）。这三种情况由离屏用例覆盖：CSV 毫秒列、空时间轴 WWT、估算 fs。每个样本检查六项：显示瞬间、提示卡（在窗口内、不盖文件栏、摘要 ≤3 行、按钮不被裁）、收起后角标闪烁、文件栏折叠时的定位、640×640 窄窗口、详情弹窗。三个样本全部通过。WWT 的「按 WinWert 布局建 View」询问是模态的，探针自动回答「否」。改动前的树（`git archive HEAD`）也跑了同一个探针（`before/`），三个样本的「显示瞬间」都截到了，但进程在收尾时卡住、被手动结束，所以没有 `report.json`。对照画面：改动前 WWT 是一条横贯画布底部的长 toast，把两条原始 message 串在一起，文件卡片图标是灰色；改动后是文件栏旁的分组卡片，图标为琥珀色。

**未做。** Windows 100% / 150% 缩放复核（定位，以及收起后焦点回到角标），留给在 Windows 环境工作的会话。

