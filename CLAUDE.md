# Repository Instructions

**Project:** TraceLab / MF4 Data Analyzer — PyQt5 桌面 GUI，做工程测量数据的导入、
时域/频域/阶次/FRF 分析、UltraView 总览、批处理，以及 CAN/XCP 采集回放。版本单一事实源是
`mf4_analyzer/app_meta.py` 的 `APP_VERSION`（2026-12-04 起为 v8.5.0；以该文件为准，
本文不跟版），别在别处硬编码版本号。
升版本要同步的扇出面：`README.md` · `docs/analyzer/README.md` 的 Current Product
Baseline · `mf4_analyzer/help/` 下使用说明（`meta.version`/`versionLabel`/`updated`
+ changelog 新增条目）与六个指南（`time-domain` / `fft` / `ffttime` / `order` /
`frf` / `ultraview` `-guide.html`；`acquisition-cockpit-guide.html` 不带版本号）·
`docs/analyzer/user-guide/user-guide.html` ·
`tools/build_windows_folder*.ps1`（Full / Lite / Lite-modular 三份）的 `$Version` ·
`tools/run_windows_exe.bat` 的 `APPNAME` · 测试契约（`test_help_content.py` ·
`test_windows_build_script.py` · `ui/test_project_session.py` 钉字面版本；
`test_packaging_imports.py` 从 `APP_VERSION` 派生产物名）。
找漏网面：`grep -rl '<旧版本号>' --exclude-dir=.git --exclude-dir=.venv .`。
`docs/analyzer/specs|plans|acquisition/` 下的历史文档记录当时状态，**不要**跟着改
（唯一例外：`acquisition/runbooks/stage-8-pr4-bench.md` 的构建路径被
`test_windows_build_script.py` 契约钉在当前版本上，升版要同步）。

## Dev commands
```bash
pip install -r requirements.txt   # 依赖；Windows 采集另见 requirements-windows-acquisition.txt
python "MF4 Data Analyzer V1.py"  # 启动 GUI（薄启动器 → mf4_analyzer.app.main）
# 默认只跑聚焦用例；全量是例外，见下方「测试门禁」
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest tests/ui/test_x.py -q
pytest -m slow                    # 仅性能/长跑用例（pytest.ini 默认 -m "not slow"）

# 选测：按改动路径从 scripts/test_gate_routes.json 选出 owner 用例（只打印账本与命令，不执行）
.venv/bin/python scripts/select_test_gate.py --from-diff            # 或 --files a.py b.py
# 执行：有界、带超时与证据（写 .state/test-runs/），超时/中断记 UNVERIFIED
.venv/bin/python scripts/run_test_gate.py --phase 'focused=.venv/bin/python -m pytest tests/x.py -q'
.venv/bin/python scripts/run_test_gate.py --full-suite              # 全量两段串行；仅限下方四种情况
```
- 选测结果里的宽目录 fallback 只是建议，**不等于 owner 已覆盖**；未映射路径会列为
  需人工判断，不会默认成全量。focused PASS ≠ full PASS。路由合同见
  `docs/analyzer/specs/2026-11-18-test-quality-efficiency-spec.md` §3；新增高频 owner
  时补 `test_gate_routes.json`，`tests/test_test_gate_selection.py` 看守它。
- 本机验证走仓库 venv（`.venv/bin/python`）；裸 `python` / `pytest` 未必存在。
- Qt 用例需要 offscreen 平台；`TMPDIR=/tmp` 用来绕开下面 Gotchas 里的 TCC 问题。

## 测试门禁：默认聚焦，全量是例外
与 `AGENTS.md` 的 Verification Gates 是**同一套规则**，只是换了表述——那边动了这套规则，
这里要跟着动。
- **验证范围是计划的一部分。** 每个 Task 要写清自己的 owner 用例 + 适用的边界护栏；
  纯文档 Task 要说明为什么不需要跑运行时测试。**别在 Task 0 写「先跑全量拿基线」**，
  也别因为动了一个 UI 文件就跑整个 `tests/ui`。
- **改前基线 = 受影响的聚焦用例**，不是全量。先跑 owner 用例，再跑改动那层的机械护栏
  （见下方「机械护栏」，每条都写了看守它的测试文件）。
- **全量只在四种情况下跑**：发版/合并验收、跨边界大重构、专门排查顺序污染或 teardown
  崩溃、**用户明确要求**。同一个稳定里程碑最多跑一次；已有同 `HEAD` 同工作区的权威结果
  就复用，别重新发现同一批既有红。开跑前先 `pgrep -fl pytest` 看有没有别人在跑，
  **同一个 checkout 里绝不并行两个全量**；多 agent / 多会话时由一个协调者独占全量门禁，
  并行的执行者只跑自己的聚焦用例和边界护栏。
- **全量结果只对稳定快照有效。** 跑前跑后各记一次 `HEAD` 与脏文件范围；期间相关文件被改过
  （本仓库常有 Codex 会话并行动工作区，见 Gotchas），结论记 `UNVERIFIED`，不能当基线或验收。
  中断、超时、崩溃的全量同样是 `UNVERIFIED`——**不能拿已跑完的部分推断「通过」**。
- 真要跑全量：**两条命令、串行、前台**。裸 `pytest -q` 会在 `tests/acquisition_ui` 段被
  pyqtgraph `LabelItem.resizeEvent` 的 `RuntimeError`（已删 `QGraphicsTextItem`）打成
  **segfault**，约 4% 处中断、无汇总；交错相关，单独跑该目录不崩。所以先
  `--ignore=tests/acquisition_ui` 跑完主体，再单独跑该目录。别把两条并起来，
  也别丢后台边跑边改文件。
- **别把 pass 数抄进本文。** 主体已过 7000 条，2026-08-16 本机一次主体跑**超过 17 分钟
  仍未结束**（早先记的「约 7 分钟」已不成立），跑起来会拖垮开发机——这就是它必须是例外的
  原因。历史读数与既有红清单去这两处翻，别重新发明：
  `docs/analyzer/reviews/2026-08-15-post-v8-batch-review.md` §6（完整顺序下的顺序污染清单，
  单跑/子集跑全绿，待专项治理）与
  `docs/analyzer/plans/2026-08-13-guideline-hardening-followup-plan.md` §5。
  **见红先确认是不是这批既有红，别算到自己头上。**
- `tests/ui/conftest.py` 的「post-call 钉住顶层 widget → teardown 泵完事件再释放 + collect」
  修的是另一处交错 segfault（channel-tree delegate paint 中途被 gen-0 GC 回收弱引用顶层
  widget）——**别删那段 pin 逻辑**，机制与实验见
  `docs/analyzer/reviews/2026-08-11-channel-tree-paint-segfault-triage.md` §6；同文档
  §4.2/§4.3 记着 `BatchSheet` 僵尸 wrapper teardown 簇的定性——别从旧验收文档把
  「单独进程运行通过」抄回来，那批 4-5 条单跑也确定性复现。
- `tests/test_gen_help_screenshots.py` 依赖未入库的本机 `testdoc/` 样本目录：本机有样本所以
  过，新克隆会红，那不是代码问题。
- 跑 `tools/verify_batch_qt_render_parity.py` **必须带 `--output-dir` 指向临时目录**，
  否则会写脏 `docs/superpowers/verify/batch-qt-render/` 的已跟踪证据。

## Architecture
`mf4_analyzer/` 主包：
- `app.py` 入口 · `app_meta.py` 版本与资源路径 · `startup_*.py` 启动面板（独立子进程
  splash + 交接；`tests/test_startup_import_boundary.py` 钉住空白启动首帧前
  `pandas`/`asammdf`/`openpyxl`/`xlrd` 不得进 `sys.modules`）
- `io/` 导入层：`loader.py` 总入口 + 各格式模块（`ascii_format` / `csv_format` /
  `tabular_data` / `head_hdf` / `wwt_*` / `zfd_format` / `mat_format` / `blf_format` /
  `asc_can_format` / `mdf_reader`）
  - **导入在独立进程里解析**（8.4.8 起）：`import_process.py`（无 GUI 的同步 broker，
    GUI 在 coordinator 工作线程里调它）→ `import_worker.py`（子进程）→
    `import_transport.py`（结果回传）；`import_limits.py` 管时长/内存预算，超预算在分配前
    拒绝并给原因；`import_diagnostics.py` 留可见诊断。GUI 侧经
    `ui/main_window/import_coordinator.py`。合同：
    `docs/analyzer/specs/2026-11-17-import-budget-and-dialog-recovery-spec.md`，
    普通打开体验（状态栏进度、复用空闲 reader）见 `2026-11-25-ordinary-file-open-spec.md`。
  - MF4 原生采样：`native_signal_store.py` / `signal_access.py` +
    `analysis_signal_prepare.py`（按请求准备分析输入）。**尚未整体验收**——状态以
    `docs/analyzer/specs/2026-11-18-mf4-native-completion-spec.md` 头部为准，别把
    「能构造 native FileData」当成产品默认已迁移。
  - `asammdf` 使用官方 wheel，MF4 数组展开前由 `mf4_analyzer/io/asammdf_compat.py` 探测并按需修正步长。
    变更钉版前先运行 `tools/review_asammdf_release.py --version X`，审核源码与 wheel 探针。
- `signal/` 纯数值算法（`fft` / `order` / `order_cot` / `filters` / `envelope` /
  `spectrogram` / `weighting` / `adaptive` / `channel_math`）——**禁止 import PyQt5 或
  matplotlib.pyplot**
- `render_profile.py` UI 中立的显示策略画像 + `envelope_ink_dev_px` 等纯函数
  （`ui/pg_canvas/render_profile.py` 只是再导出 shim，别往里加实现）
- `ui/` 主界面：
  - `main_window/` mixin 组装（`window.py` 里 `class MainWindow` 的 MRO）+ 显式协作对象：
    `analysis_context.py`（跨 mixin 的分析服务面）· `_state_holders.py`（原本散写的状态
    改由具名 dataclass 持有，窗口侧留 property shim）· 一批 `*_coordinator.py`
    （`import` / `wwt_import` / `fft_time` / `frf` / `command` / `startup` /
    `ultraview*`）。新状态优先放进拥有它的 holder/coordinator，别再扩 `window.py`。
  - `pg_canvas/` pyqtgraph 画布：`canvas.py` 宿主 + `renderer` / `quality` / `cursor` /
    `overlay_axes` / `annotations` / `tick_density` / `dense_raster` / `slice_panel` 等
    协作者，全部经 `_backref._CanvasBackref` 代理回宿主，各自用
    `_owned_names` / `_delegate_names` 声明状态归属
  - `chart_stack/` · `drawers/` · `inspector_sections/` · `markup/` · `widgets/` ·
    `view_state.py`（View 管理）· `hints.py` + `quickref.py`（两个发现性面）
  - `canvases.py` / `pg_canvases.py` 是**兼容 shim**（打包 hidden import、测试
    monkeypatch 缝），别往里加实现
- `ui_kit/` 通用控件与样式：`style.qss` · `fonts.py`（中文字体）· `popup_shell.py` · `icons.py`
- 批处理：`batch.py` 已收成编排层（`BatchRunner` + 私有 `_RunReporter`），DTO / DSP /
  IO / 校验 / 清单 / 输出各自成模块（`batch_types` · `batch_compute` · `batch_output` ·
  `batch_validation` · `batch_manifest` · `batch_recipe` · `batch_preprocess` ·
  `batch_grouping` · `batch_series_spool` · `batch_statistics` …）；`batch_render_qt/`
  是 GUI-free 的 Qt 渲染导出，经 `batch_render.py` 门面进入，可选依赖缺失由
  `renderer_import_policy.py` 判定
- `ultraview_core/` UltraView 总览（Board / 自由网格 / 智能布局）的 GUI 无关模型与操作
- `extensions/` 扩展运行时（契约/探针/吊销/锁），`tests/test_extension_import_boundary.py`
  禁止它 import GUI 或可选原生库
- `qt_analysis_shared.py` GUI 与批处理共用的分析数学（中立层）· `analysis_time_axis.py`
- `acquisition/`（清单/预检）· `acquisition_capture/`（XCP/Vector 运行时）·
  `acquisition_ui/`（Cockpit 界面）
- `help/` 应用内 HTML 帮助页（使用说明 + 六个分析指南 + 采集 Cockpit 指南）

仓库其余部分：`tests/`（pytest / pytest-qt，按 `signal` `ui` `ui_kit` `integration`
`perf` `acquisition_ui` 分目录）· `scripts/`（冒烟/回归/性能探针）· `tools/`（帮助页截图、
Windows 打包脚本 Full / Lite / Lite-modular、依赖补丁、渲染对比）· `configs/` · `assets/` ·
`.state/`（本地阶段报告与测试证据，不入库）。

**渲染栈**：图表全量走 pyqtgraph（时域、FFT、阶次、时频、批处理导出）。matplotlib 已从
运行时移除（`requirements.txt` 里也没有），代码里残留的 `matplotlib` 字样只是历史注释和
配色兼容函数，不是活依赖。

## 机械护栏（这些是 2026-08 架构加固的产出，改动必须维持）
下面每条都由常驻测试机械看守。**红了就修代码，不是放宽护栏**；确实要改护栏，先改对应
spec 再改测试，并在提交里写清为什么。
- **状态所有权棘轮** `tests/ui/test_main_window_state_ownership.py`：AST 扫描
  `ui/main_window/*.py`，冻结「在 ≥2 个文件被写」的属性集合。白名单**只许缩小**
  （治理起点 17 项，现存 6 项，全是 `_project_io_mixin` 与 `window.py` 之间的
  文件/会话身份）。新增多文件赋值属性会立刻红。注意判据：`self.X = v` 算写，
  `self.X.field = v` 不算——所以迁移的方向是把裸散状态搬进具名 holder。
- **画布状态归属** `tests/ui/test_pg_canvas_backref_invariants.py`：断言各协作者
  写穿到宿主的属性集合**恰好等于**白名单。想写穿新属性，先问该状态是不是应该归协作者。
- **UI 三层分层** `tests/ui/test_import_boundaries.py`：`ui_kit` 是最底层，不 import
  `ui` / `acquisition_ui`；`ui` 不 import `acquisition_ui`（反向允许）。
- **signal 无 GUI** `tests/test_signal_no_gui_import.py`：子进程投毒法强制
  `signal/` 不碰 PyQt5 / matplotlib.pyplot。
- **批渲染无 UI 副作用** `tests/test_batch_render_import_boundary.py`：`import
  mf4_analyzer.batch_render` 不得把 `ui` 包或 `MainWindow` 拉进 `sys.modules`。
- **启动首帧不碰重 IO 库** `tests/test_startup_import_boundary.py` · **扩展层无 GUI**
  `tests/test_extension_import_boundary.py`：新增顶层 import 前先想它会不会被这两条拉进来。
- **原生依赖惰性化** `tests/test_native_import_boundaries.py`：`pya2l` / `pyxcp`
  只能在函数体内 import（白名单外无例外），保证没装驱动的机器照样能起。
- **批处理 / GUI 渲染一致性** `tests/test_batch_qt_render_parity.py` + `tools/
  verify_batch_qt_render_parity.py`：比的是「真正必须一致的东西」——数据范围、视图中心、
  数据不被裁、真实墨迹不重叠；字号与 padding 分侧按各自产品常量校验，别把两侧并成一个
  常量比。
- **批处理内核不许静默失败**：`batch.py` 有 `logger`，吞掉的基础设施失败必须留痕；
  进度发射与结果记录**单点**走 `_RunReporter`（`tests/test_batch_run_reporter.py`
  看守，含 `test_run_routes_every_event_through_the_reporter` 和
  `test_reporter_stays_private_to_the_batch_module`）。新增编排分支不要再手写第二份
  emit/record。
- **目录 conftest 作用域** 仓库根 `conftest.py` + `tests/test_conftest_autouse_scope.py`：
  pytest 9.1.1（当时版本；`.venv` 2026-12-04 升到 9.2.0，根 conftest 照常生效）在参数「离开又回到同一目录」时（`pytest tests/ui/a.py tests/x.py
  tests/ui/b.py`）会为该目录重建第二个 collector 节点，而 fixture 查找按**节点身份**匹配，
  于是该目录 conftest 的 fixture **静默失效**——不报错、不告警，测试照跑，只是没了 fixture。
  根 conftest 让被重复收集的目录复用首次生成的子目录节点，恢复「一个目录一个节点」。
  **别删根 conftest，也别往里加项目 fixture**（那是各目录 conftest 的事）。
  `tests/ui/test_qsettings_isolation.py` 是它失效时的第二道显性告警：没有隔离，UI 测试
  会去读写开发机真实的 `MF4Analyzer/DataAnalyzer` 偏好，把本机残留读成测试前置状态。
- **测试建的 MainWindow 必须交给 qtbot** `tests/ui/test_qt_fixture_lifecycle.py`
  的 `test_main_window_leak_guard_reaps_and_reports_in_bounded_child` +
  `test_main_window_registry_is_installed_for_ui_items`：MainWindow 收不进 GC（C++ 子协调器
  反向强引用它），漏 `qtbot.addWidget` 的窗口会活到会话结束，之后每次全局 QSS/style 变更
  都要 repolish 它——2026-12 全量就是这样拖到 3 小时。`tests/ui/conftest.py` 包了
  `MainWindow.__init__`，teardown 后删掉本条用例建的残留窗口并让该条失败。只管本条自己建的，
  别改成扫所有顶层控件。见 `docs/lessons-learned/test-mainwindow-must-be-owned.md`。
- **QSS border 简写 lint** `tests/ui_kit/test_qss_border_shorthand.py`：状态规则里的
  `border:` 简写会把基线 `border-radius` 打成 0（Qt 不是 CSS）。白名单只许缩小；
  扫描含 `#id[attr]`（按 objectName 反查 `setObjectName` 所属类）和
  `::sub-control:state`。
- **圆角与字号字重分档** `tests/ui_kit/test_radius_scale.py` + `tests/ui_kit/test_type_scale.py`：
  桌面样式表圆角只用 4 / 6 / 10（3 及以下的小件不限），字号只用 11 / 12 / 13 / 15，字重只用
  400 / 600（Qt 5 把字重除以 8，500 会画成粗体）。例外表按选择器登记，只许缩小；UltraView、采集、
  图表工具栏、文件卡和提示条不在扫描范围。规则见
  `docs/analyzer/specs/2026-12-29-ui-polish-spec.md` §8、§9。
- **QSS 子控件覆盖表** `tests/ui_kit/test_qss_subcontrol_coverage.py`：裸类型规则
  （`QToolButton {border…}`）一旦带盒模型属性，Qt 就用样式表引擎画整个控件，没声明的
  子控件退回基础样式默认画法（2026-12-12：菜单按钮右下角大 V、Board 标签滚动箭头被裁、
  采集设置数值框无箭头）。被接管的类型必须在 `REQUIRED` 里声明子控件，或在
  `FALLBACK_ACCEPTED` 写明为什么接受默认画法；`REQUIRED` 只许增长。
- **菜单按钮只走工厂** `tests/ui/test_menu_button_contract.py`：`setPopupMode` /
  `setMenu` 只许出现在 `ui_kit/menu_button.py`（`make_menu_button` / `attach_menu`），
  基线 `::menu-indicator` 不画任何东西，要箭头用 `caret=True`，**不许把 ▾ 写进按钮文字**，
  也不许按 objectName 单独打指示器补丁。手写箭头的历史点位（`TYPED_CARETS`）只许缩小。
- **悬停浮层避让** `tests/ui_kit/test_hover_placement.py` + `tests/ui/test_glass_tooltip.py`：
  tooltip / 悬停卡片一律用 `ui_kit/hover_placement.plan_hover` 定位——锚点是整个触发控件
  （高控件用光标），不覆盖触发控件、不包含光标点；浮层只展示，必须
  `make_input_transparent`。外观验收用 `scripts/probe_ui_chrome.py`（Cocoa 真机，
  offscreen 下退出码 2），修前修后各跑一次比像素/哈希。
- **跟图控件同帧定位** `tests/ui/test_pinned_cursor_geometry.py` 的
  `test_axis_captions_share_the_frame_with_their_lines` + `tests/ui_kit/test_resize_session.py`：
  叠在图上的独立控件在 `on_plot_layout_settled`（共用画布视图 `resizeEvent` 末尾）里同步定位，
  **0 ms 计时器只能合并计算，不能决定位置**，否则每个缩放步先画旧位置再跳。需要重新选位的内容
  留到 `ui_kit/resize_session.ResizeSession.finished` 结算一次。真机对比用
  `scripts/probe_overlay_sync.py`。
- **多文件随机操作** `tests/ui/test_multisource_operations.py`：五个分区各 40 个种子（默认 4 个，
  其余 `slow`），每步核对没被操作的 View 的数据、控件、图面和保存内容。判据是
  `docs/analyzer/specs/2026-12-22-stability-consolidation-spec.md` §5 的表。红了先判断是产品错误
  还是判据错误，产品错误修代码，不放宽判据；新操作或新 View 字段先补进那张表。
- **控件回读只许减少** `tests/ui/test_analysis_view_capture_gate.py` +
  `tests/ui/test_time_view_capture_gate.py`：冻结“从控件读回、覆盖已保存 View”的调用点。
  分析页参数已无回读：参数栏只显示 View，只有用户编辑（`_sync_active_analysis_params` 和预设提交）
  写入 View，切页、保存、计算都读 View。派生值（`DERIVED_PARAMS`）不存进 View。时域仍有回读。
- **宽泛异常捕获棘轮** `tests/test_broad_except_ratchet.py`：按文件冻结 `except Exception` /
  `BaseException` / 裸 `except` 的数量和其中直接 `pass` 的数量，只许减少，删掉一处要同步下调基线。
- **后台 worker 不在工作线程里销毁** `tests/ui/test_analysis_jobs.py` 的
  `test_worker_is_destroyed_on_the_service_thread`：不用 `moveToThread` + `thread.finished ->
  worker.deleteLater`，否则析构持有 Qt 信号锁等 GIL，会和正在绘图的主线程互等而卡死。见
  `docs/lessons-learned/qobject-destroyed-on-worker-thread-deadlock.md`。
- **`.connect(lambda` 棘轮** `tests/ui/test_no_lambda_signal_connections.py`：AST 冻结
  `ui/` + `acquisition_ui/` 的 lambda 信号连接数，只许缩小（`window.py` 2026-12 为 27，具体额度以测试文件为准）。
  新连接改 bound method / `functools.partial`，不要把 `self` 关进 lambda。
- **paint 计时器哨兵** `tests/ui/test_pg_timedomain_canvas.py` 的
  `test_frame_paint_backstop_is_installed_on_real_canvas`：真画布必须装上
  `install_frame_paint_timer` 回退，armed AA 帧才能进 `_note_aa_frame`。失败分支要
  `logger.warning`，不要静默。
- **View 恢复是一个事务，只结算一次** `tests/ui/test_pg_timedomain_canvas.py` 的
  `TestViewRestoreSettlement`（几何一致性 + `_refresh_visible_data` 恰好 1 次）与
  `TestDiscreteSettle`（离散结算三分支 + memo 生命周期）：`_render_view_to_canvas`
  必须走 `restore_visible_xlim(flush=False)` → `restore_visible_ylims` →
  `settle_view_restore()`，在**最终几何**上刷一遍、判一次。**离散结算不许改交互
  静默窗**——`timer.interval() == 150` 被钉住（`QTimer.start(int)` 会永久改
  interval，所以离散路径用独立的 0 ms `discrete_timer`，别合并成一个计时器）。
  分析画布同理：`plot_spectra` / `set_result` 返回时曲线 AA 必须全 off，AA 按
  ink **AND** 点数两条腿判、并有实测 backstop 兜底
  （`tests/ui/test_pg_line_canvas.py` 的 `test_plot_spectra_returns_with_aa_off_and_discrete_timer_armed`
  / `test_spectrum_ink_gate_blocks_noise_floor_and_allows_peaks` /
  `test_point_budget_leg_still_ands_with_ink`，`tests/ui/test_frf_canvas.py` 的
  `test_frf_set_result_arms_discrete_aa_instead_of_painting_an_aa_frame` /
  `test_frf_noise_phase_and_coherence_are_rejected_by_the_ink_gate` /
  `test_frf_backstop_trips_and_blacklists_the_view_signature`）。
  新常量（`_SYNC_AA_MAX_MS` · 谱行 `_SPECTRUM_INK_AA_ON/OFF` 95k/145k ·
  `_FRF_INK_AA_ON/OFF` 75k/115k；预览行复用 `_INK_AA_ON/OFF`）和下面那几个一样是
  **标定值不是旋钮**：要改先改
  `docs/analyzer/specs/2026-08-15-view-switch-quality-settlement-spec.md` §5，再用
  `scripts/probe_view_switch_quality.py analysis-calibrate` 在真机重测。

## 时域渲染成本判据：ink（墨水量）
2026-08-08 起，时域渲染**成本**的统一判据是 ink（`ink_dev_px = Σ min(|Δy|, y_span)
/ y_span × row_height_px × dpr`，纯函数 `render_profile.envelope_ink_dev_px`）。
成本的真实自变量是要画的**垂直墨迹量**，不是点数、不是采样密度、不是通道数。
spec：`docs/analyzer/specs/2026-08-08-timedomain-aa-ink-budget-spec.md`。
- 三个预测消费者 + 一道实测兜底：交互路径按 `_INK_OFF_BUDGET` 比例降桶（下限
  `_INK_MIN_BUCKETS`）· 向量 AA 闸门与导出按 `_INK_AA_ON`/`_INK_AA_OFF` 判 ·
  光栅缓存准入共用同一条带（AA 付不起的形状正是光栅路径存在的理由，共用边界防两个决策
  在边界互相抖）· `ui/pg_canvas/quality.py` 的常驻 paint 计时 + 签名闩锁是**实测兜底**，
  前三者都是预测，兜底保证预测错了也最多为一个签名付一帧。
- **别再拿原始采样密度（源点数/像素宽）当成本门禁。** 实测这类判据两头都错：假阳性
  （2×500k 平滑 overlay，ink 只有阈值的 1/71，却被旧门禁拦下）+ 假阴性（10k 点满幅振荡，
  旧门禁零贡献放行，真实 AA 帧 29.8 s）。`quality._overlay_density_pressure_status`
  因此被删，`test_overlay_density_pressure_reason_is_retired` 看着它别复活。
  注意区分**仍然合法**的两处：`renderer._SUBPLOT_DENSE_DECIMATION` 用同一比率决定
  「要不要降桶」——那是**保真**判据（每像素列已塌成 min/max 墙，粗化不丢特征），不是成本
  门禁；AA 闸门里那条按**已绘 segment 数**的腿也留着，它与 ink 腿是 AND 的正交约束。
- ink 表没记录过的曲线**必须当场测量**，不能当成 0——`plot_channels` 尾部就
  `schedule_idle_quality()`，首帧走 bind envelope 不经 `_refresh_visible_data`，
  当年这个空表就是 66 s 一帧的活口。
- 那几个常量是**标定值不是旋钮**（Cocoa @ dpr 2.0 的 ns/px 系数）。要改：先改 spec §5，
  再用 `scripts/probe_aa_ink_budget.py` 在**真机**重测（offscreen 量不出 paint 成本），
  `tests/ui/test_pg_timedomain_canvas.py::TestInkBudget` 只栅栏量级。
- 性能门禁：`scripts/benchmark_timedomain_interaction.py --assert-standards`
  （`COCOA_LIMITS_MS`），准则与已接受参考读数在
  `docs/analyzer/specs/2026-07-26-plot-performance-standards.md`。**别放宽上限**来让改动通过。

## 产品约束（碰导入 / View 相关代码前必读）
- 支持格式：MF4/MDF、CSV/Excel/HDF、BLF+DBC、CANoe ASC CAN 日志（`.asc` 自动识别，配 DBC，
  与 BLF 同链路）、音视频、通用 ASCII（`.asc`/`.fdc`）、
  NI TDMS（`.tdms`）、WinWert（`.wwt`）、ZFGE2/TestRunPRO（`.zfd`）、
  MATLAB（`.mat`，v7.3 经 HDF5）。
- ASCII 需要可识别的时间列，或已验证的固定宽度采样元数据；TDMS 需要有效波形时基
  ——**绝不臆造采样率**。`.asc` 先经 CANoe 取证，命中走 CAN 日志链路，未命中才按通用 ASCII 解析。
- `.tdms_index` 是 TDMS 配套索引，永远不是可导入的数据文件。
- WWT 用文件自带的 `Zeit` 时基并保留单位/缩放/偏移；ZFD 在时基无效时可用**显式标注为
  估算**的 1 kHz 回退；MAT 只认可识别的时间变量，不猜工程单位。
- **一个物理文件可能展开成多个逻辑来源**（`LoadedSource`）：WWT 按 `(点数, dt, t0)`
  合并 `Zeit` 块，HDF 按采样率拆分。**同采样率但录制时长不同也会拆**——实测
  `testdoc/2024_3_17/SFNS_40_X04-CSER_000009.wwt` 拆成 `Weg`（10450 点）与
  `Rack Force`/`Rack Travel`（9460 点）两组，两组都是精确 1000 Hz。
  各组通道集可以**互不相交**，所以「共同信号」为 0、通道选择器显示 `(4/5)` 都是正常的。
  批处理规划是 no-load 的，拿不到磁盘来源的通道表，必须由调用方经
  `BatchRunner.seed_source_channels()` 喂进探针结果（`BatchSheet._make_runner` 已接），
  否则会把目标信号排到根本没有它的子来源上。
- 批处理与 GUI 共用同一套 ASCII/TDMS 导入规则。
- View 上限按 manager 区分：时域 24（`ui/view_state.TIME_DOMAIN_MAX_VIEWS`；
  `window.py` 传 `max_views=TIME_DOMAIN_MAX_VIEWS`，读 `view_manager.max_views`），
  四个分析分区仍 12（`ui/view_state.MAX_VIEWS`）。窄宽度下 tab 先压成序号、
  再溢出到 `»`；改动要保住活动 View 可见性、tooltip 全名、拖拽重排与右键菜单。
- **身份用复合键**：数据、坐标轴、缓存、持久化、渲染选择一律用 source/channel 复合身份；
  显示名、缩写标签、tooltip 只是展示，不能当键。`_ChannelKeyDict` 别用 `dict(...)` /
  `{**m}` 之类会按显示名塌缩同名通道的操作，走它的显式复合 API。
- **导入失败不拖垮主窗口**：解析跑在子进程（见 Architecture 的 `io/`），坏文件、超时、
  超预算都应变成可取消/可重试/有原因的 UI 反馈；能安全读的通道带诊断保留，表格原始空洞
  保留，不拿插值点冒充测量点。别在主进程里加「顺手直接解析一下」的捷径。
- **项目文件 schema 按内容升级、向前不兼容**：常量在 `ui/project_io.py`
  （`SCHEMA_VERSION` 4 · 含通道编辑 `CHANNEL_EDIT_SCHEMA_VERSION` 5 · 原生采样策略
  `NATIVE_POLICY_SCHEMA_VERSION` 6 · 跨时钟配方 `CROSS_CLOCK_RECIPE_SCHEMA_VERSION` 7 ·
  时间平移配方 `TIME_SHIFT_RECIPE_SCHEMA_VERSION` 8 · 多输出频响 `FRF_MULTI_OUTPUT_SCHEMA_VERSION` 9，
  仅多输出频响窗格才写 · 手动指定读取方式的表格 `TABLE_LAYOUT_SCHEMA_VERSION` 10 ·
  含时域对齐平移量 `TIME_ALIGNMENT_SCHEMA_VERSION` 11），只有用到该能力的项目才写高版本，旧版打不开。
  拆分来源的恢复按组身份匹配，匹配不上就不应用并告知用户，不猜。
  动项目读写前先看 `ui/test_project_session.py` 与 `project-restore-*` 系列 lessons。
- **错误分类**：用户/数据错误 → 明确的条目状态或可执行的 UI 提示；可恢复的基础设施失败
  → 带上下文记日志；编程错误和意外 import 不许静默降级。不加宽泛 `except Exception: pass`；
  Qt 清理守卫只捕获具体预期异常并写明为什么安全。

## Gotchas
- **验真机渲染**：UI/视觉/性能问题（尤其 macOS 原生）必须验真实渲染（截图 / objc 读原生
  属性 / 真机计时），别凭「属性设上了 + 单测过」判定修好。`offscreen` 只能当排版草稿，
  量不出 paint 成本，也不能写成视觉验收通过。`scripts/probe_aa_ink_budget.py` 的
  docstring 直接引用了这条。
- 嵌入浮层/菜单的自定义 `QWidget` 必须透明背景；`WA_TranslucentBackground` 会让本体 QSS
  失效 → 需 `paintEvent` 或内部子 widget 兜底。
- 项目位于 `~/Downloads`：子进程跑过后触发 macOS TCC，对项目目录 EPERM。解法：给终端
  Full Disk Access、把 `TMPDIR` 指向 `/tmp`，或把项目移出 Downloads。
- 用户的分析领域是 **EPS（电动助力转向）**：阶次分析 base 用电机转速，示例信号用
  方向盘扭矩 / 电机转速 / 电机扭矩，别写成发动机（engine）。

## 文档与并行工具链
- 新的分析器文档（计划、评审、用户指南、UI 原型）放 `docs/analyzer/`，子目录分工见
  `docs/analyzer/README.md` 的 Routing 表；`docs/superpowers/` 是历史工作流归档，
  别往里加新内容。
- `docs/analyzer/verify/` 与 `evidence/` 存**真机测量基线与锚点清单**（重构前的行号快照、
  性能读数）。要复现或对比历史读数先翻这里，别重新发明基线。
- 结构治理类改动的既有范式：spec（设计 + 为什么现在做 + 量化收益）配 plan（分 Task），
  见 `docs/analyzer/specs|plans/2026-08-04-*` 与 `2026-08-08-*`。新的同类改动照这个格式走。
- `AGENTS.md` 是 **Codex 侧与本文平级的契约文件**（它开头自己声明 "for Codex only"，
  也写明别去改 `CLAUDE.md` / `.claude/`）。开头的 Astra Execution Defaults 是 Codex
  模型的执行习惯，与 Claude 无关；其余按 Scope And Source Of Truth / Version And
  Documentation Contracts / Architecture Contracts / Robustness Rules / Change
  Discipline / Verification Gates 组织，覆盖的是**同一套护栏**（状态所有权棘轮的 shrink-only、ink 判据、import boundary
  清单、禁止宽泛 `except Exception`），只是换了另一份表述——**别把它当 lessons 系统读**。
  真要动某条护栏，记得两份文件都描述了它（该文件在持续迭代，以当前内容为准）。
- `docs/lessons-learned/` + `scripts/lessons/` 是 Codex 的 lessons 系统（AGENTS.md
  最后一节），Claude 不跑它的 `check.py` / `promote.py` 流程，但**要写条目**：修完根因
  可复用的非显然 bug，按 `_template.md` 写一条（frontmatter + Trigger / Past failure /
  Rule / Verification，`owners: [codex, claude]`，checks 尽量给可执行的 grep/pytest）
  并在 `INDEX.md` 登记一行。条目现在大多平铺在目录顶层（按主题前缀命名，如
  `import-*` `project-restore-*` `windows-*` `ultraview-*`），动手前先 grep `INDEX.md`
  找相关的；`pyqt-ui/` `signal-processing/` `refactor/` 是早期分组，`orchestrator/` 已废弃。
- 本地阶段报告、探针结果、`run_test_gate.py` 证据都在 `.state/`（已 gitignore）。
  spec/plan 头部常引用 `.state/...` 下的报告——那是当时的证据，不是当前树的验收。
- **工作区常有别的会话的在途改动**（Codex / Cursor 并行），包括看起来像误删的已跟踪文件。
  别吸收、别回退、别顺手提交；提交时只 stage 自己的文件，验证结论注明采样的是提交态还是
  工作区态。
- `/update-hints` 是项目内命令：UI 交互有增删改时，用它同步 `ui/hints.py`（滚动提示）与
  `ui/quickref.py`（操作速查面板）。
