# 时频和阶次左侧勾选验收

2026-12-19 · TraceLab v8.6.1 · `main` 上的 `7aefe0af` 加本轮工作树变更 · [规格](../specs/2026-12-19-heatmap-channel-tree-selection-spec.md) · [计划与评审问题](../plans/2026-12-19-heatmap-channel-tree-selection-plan.md)

**源码主流程已通过定向验证，跨平台及大文件验收为 partial。** 本轮未构建 Windows Full 或 Lite，未验证 Windows 缩放、物理输入设备、真实大文件及切页逐帧表现。保留工程格式、数值算法及现有分析区容量。旧工程曾使用多条来源的单热图窗格，回显沿用原计算入口的首项。未提交的勾选和对应的范围只存在于当前会话。

## 修复与功能验收

| 用例 | 实际验证和结论 |
| --- | --- |
| A1 | 空页有候选仍为 0。真实树勾选、搜索、全选和全不更新摘要，隐藏项仍计入，未触发计算。复制名称不改勾选。 |
| A2 | 已计算 X 后选 X/Y 再减至 Y。结果绑定保持，切页返回恢复待选和范围。取消不换源，确认后仅当前页绑定 Y。 |
| A3 | 三项含两个来源的同名 Acc_X，原空页时共 3 页，保留原 ID 和附件。预先配置参数时共 4 页。已有页新建各项，独立参数、名称和信号字段已检查。 |
| A4 | 10/12 选择 3 项，空白首项可复用，改名后拒绝覆盖。非空页提示缺 1 个位置。满额单算通过，原子校验失败无部分发布。 |
| A5 | 同页两个窗格各有选择，跨页对比向右侧单算后左侧草稿仍在。测试覆盖切区、重排和放弃过期延迟激活。 |
| A6 | 对照单算逐值比较时频、阶次、局部范围原生信号和跨来源 RPM。包含手动 RPM、不同 Fs、自动参考、短转速及单项预算拒绝。 |
| A7 | 确认期间改参数、替换实例或切页均停止，未创建目标。忙时拒绝重复派发，关闭排队目标不影响其余任务。 |
| A8 | CSV 保存后勾选其他通道并指定范围，工程仍干净。另存重开并改变文件 ID 后仅恢复已提交 X，兼容字段同步，未启动计算。跨区多结果工程重开和显式重算通过。 |
| A9 | macOS 前台浅色和 Graphite 通过下述尺寸及操作检查。Windows 尚未验证。 |
| A10 | 关闭持有焦点的第二窗格，保留首窗格来源、RPM、范围、标注、绑定和草稿。重建不继承旧选择和回调。 |
| A11 | 在对比的对侧加入和移出来源，含取消、确认时切焦点、原导入目标删除和恢复存活页。四分析区按实际所有者处理。未逐一实测物理拖放。 |
| A12 | 空页勾选后即可指定 1–3 s，提交前窗格范围不变。越界提示逐项覆盖并阻止提交，全段恢复可算。原生时钟保留计算前检查。 |
| A13 | 主动减至单项显示替换方向。删除来源导致仅剩一项时禁止提交，重新核对后恢复。 |
| A14 | 取消列表或仅选其他页时不消费当前页范围及勾选。对选中页确认一次，目标变双窗格拒绝提交。 |
| A15 | 两轮三项取消后时频 pending 归零。普通成功无弹窗，详情可主动打开、关闭和重开。旧窗口隔离、命中、跳过、失败及取消有独立终态。 |
| A16 | 运行时关闭工程、卸载最后来源、取消关闭，状态栏、详情和任务随会话清理或保留。重开零派发另有覆盖，未在 Windows 重复。 |
| A17 | 删除转速通道、保持文件 ID 更换实例、同名重载后命中旧缓存均有回归覆盖。手动模式独立于旧转速通道。 |
| A18 | macOS 前台双侧收起、悬停勾选、跨面板、键盘展开详情、菜单和 Esc、重新固定均保留选择。Windows 尚未验证。 |
| A19 | 见下方实测。双区并行、导入占用与取消隔离通过。大文件真实吞吐与长时间内存仍未验证。 |

## 前台与性能证据

- macOS Cocoa、设备像素比 2，Precision Light 与 Graphite，窗口从 1100×660 调至 1440×840。Inspector 宽 288，组合行 250，主按钮 214×36，间距 4，箭头 32×36。复选框 18×18，命中区域 30×24。检查 0、1、3、14 项、长名、可滚动详情、单箭头和菜单圆角，无面板横滚。菜单打开 720 ms 后悬停面板仍在，Esc 可关闭。另在 1100×640 下复测状态栏，详情按钮高 24，无底部裁切。通过 QTest 驱动前台控件。
- Cocoa 单次响应探针使用 16 个合成通道，每通道 163840 点，4096 Hz。程序化设置树并发出真实选择信号，选 1、3、16、11 项到摘要更新分别用时 1.10、0.79、0.71、0.85 ms。16 项拒绝，勾选期间时频信号读取计数为 0。11 项从空页提交，首次取数 56.01 ms，主按钮返回 56.98 ms，状态栏详情首次绘制 91.06 ms，首项结果绑定 132.84 ms。保留该结果，取消其余 10 项后约 13.6 ms 空闲，pending 与预留均为 0。绑定时间不代表首图像素出现时间。另测原生通道勾选、过滤、清空和选回原信号，修复后读取次数从 4 降为 0。
- 下表为相同机器 Qt offscreen 的控制器直调。用隔离的基线和工作树各跑 12 例，输入为每信号 49152 点 float64，覆盖 1、3、11 项和超额 12 项。三种模式的 11 项首次计算均由返回前 12 次读取或对齐降至 1 次，总次数由 22 降至 11。超额规划均为 0 次。原生时频和阶次重算仍需逐项核对时钟或转速以求真实缓存键。单次测量用来检查工作量，不作为通用性能承诺。

| 11 项，基线 → 工作树 | 提交返回 ms | 首项结算 ms | Qt 1 ms 定时器最大间隔 ms | 重算返回 ms | 重算读取或对齐次数 |
| --- | --- | --- | --- | --- | --- |
| 普通时频 | 1.10 → 1.16 | 4.50 → 3.86 | 3.77 → 3.72 | 0.76 → 0.72 | 11 → 0 |
| 原生时频 | 1.07 → 1.01 | 4.43 → 3.71 | 3.70 → 2.22 | 0.63 → 0.99 | 11 → 11 |
| 跨来源阶次 | 5.54 → 1.27 | 9.20 → 3.87 | 7.69 → 3.56 | 4.83 → 5.38 | 11 → 11 |

未将进程历史 RSS 峰值差当成批次峰值。已用弱引用检查已结算任务释放闭包，队列无整批数组，服务空闲后检查频谱资源预留。实际磁盘字节数、用户大文件峰值、首图上屏与 Windows 冻结程序仍待测。临时证据位于本机 `.state/heatmap-targets/`、`.state/test_heatmap_response.py` 和 `.state/test_focus_cocoa.py`。前台初次探针分别在大批量确认和测试退出提示处中止，修正探针后正常退出的运行才计入结果。

## 验证范围

主流程集成组 `192 passed, 239 warnings in 39.26s`。命令如下。

```sh
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
.venv/bin/python -m pytest -q --disable-warnings --tb=short \
  tests/ui/test_heatmap_existing_selection.py tests/ui/test_heatmap_tree_selection.py \
  tests/ui/test_heatmap_multichannel_entry.py tests/ui/test_heatmap_multichannel_views.py \
  tests/ui/test_heatmap_target_integrity.py tests/ui/test_heatmap_focus_ownership.py \
  tests/ui/test_heatmap_run_lifecycle.py tests/ui/test_multichannel_project_roundtrip.py \
  tests/ui/test_analysis_project_explicit_compute.py tests/ui/test_analysis_time_range_confirm.py \
  tests/ui/test_inspector.py::test_heatmap_actions_follow_selection_only \
  tests/ui/test_inspector.py::test_heatmap_pending_preview_is_presentation_only tests/ui/test_view_manager.py
```

以下为分阶段定向结果，有交叉覆盖，未合并为总数。均使用上面的项目解释器和离屏环境。

- 范围、来源、显式恢复、色阶、对比和切页组 `299 passed, 1 skipped`，包含 `test_analysis_time_range_intent.py`、`test_analysis_view_comparison.py` 及 `test_section_page_transition.py`。跳过项为独立采集窗口。
- 共享边界、频响、台账和打包导入组 `63 passed, 1 skipped`。检查 `test_main_window_state_ownership.py`、`test_import_boundaries.py`、`test_no_lambda_signal_connections.py`、`test_menu_button_contract.py`、`test_analysis_run_ledger.py`、`test_frf_inspector_outputs.py`、`test_qss_border_shorthand.py` 和 `test_packaging_imports.py`。保留频响输出选择仍需的 CandidateRow。
- 缓存键两个独立探针及旧多源工程重开初次失败，修复后三项单跑通过。多页、对比、时间隔离、转速、通道复制组 `120 passed, 89 deselected`。队列、数值等价、内存释放组 `92 passed`。
- 两主题前台探针各通过一次，另有前台响应探针 `1 passed`。帮助、提示和截图脚本定向检查中一条提示过长，缩短后该项复测通过。三个辅助演示及性能脚本仅检查语法。未执行全量测试。

## 交叉评审后复验

以上为首轮实现记录。以下验证对应[计划中的 R-P1 与 R-P2](../plans/2026-12-19-heatmap-channel-tree-selection-plan.md)，基于 `7aefe0af` 加本地工作树。现有工作树已将重算入口移到 View 标签右键菜单的「批量重算 View…」，本轮沿用该入口。首轮组合按钮的几何数据不能用于当前入口。

### P1

项目解释器、隔离 QSettings、Qt offscreen。第一组 `62 passed, 39 warnings in 10.90s`，第二组 `155 passed, 188 deselected in 12.17s`。分组存在交叉，不累计为单次通过总数。

```sh
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.
.venv/bin/python -m pytest -q --disable-warnings --tb=short \
  tests/ui/test_heatmap_{order_queue,run_lifecycle,focus_ownership,native_range,tree_selection}.py
.venv/bin/python -m pytest -q --disable-warnings --tb=short \
  tests/ui/test_inspector.py tests/ui/test_analysis_jobs.py tests/ui/test_fft_time_coordinator.py \
  tests/ui/test_analysis_run_ledger.py tests/test_native_import_boundaries.py \
  -k 'order or fft_time or analysis_contextuals or native_import or analysis_jobs or analysis_run_ledger'
```

- R-P1-1、2。双窗格往返聚焦后两侧信号和 RPM 各自独立。对比右侧聚焦时关闭无关来源并保存，检查了时频和阶次工程内的两页区间。
- R-P1-3、4。两区均用独立时钟验证 2–15 秒超出 12 秒数据时的选择、规划和已有页行为。按 ID 混合派发时越界项跳过，合法的非整采样点区间正常完成。有效事实可区分 4096 与 2048 Hz。
- R-P1-5、6、7。等待任务只改自动色阶仍完成，改计算参数阻止旧结果绑定。切页、捕获保留信号 Fs，覆盖 499.976 Hz。两区单算均检查取消关闭、确认关闭时的令牌以及服务空闲后的状态栏、缓存与待处理记录。
- R-P1-8。全不后独立参数、勾选后的手动 Y 轴和独立 Fs 均保留原页。1024 与 4096 Hz 的实际 CSV 导入后，系统自动填入的 Fs 和 NFFT 预览不妨碍两区空页复用。

### P2 与交叉复审

- R-P2-1、2。分屏后自动更新目标和容量。焦点窗格单算仅确认自己的范围，对侧未启用草稿保留。整页仍计算两个已提交的信号。
- R-P2-3、5。通过 View 菜单进入，模拟确认期间切区、换会话、换焦点和同 ID 替换来源。已变更的请求被拒绝，第二个确认取消时两个页面均不提交范围。
- R-P2-4。无树草稿时同 ID 转速替换会提示重新核对。重选同一 RPM、选中已有页明确重算可以确认新实例。未选页不受影响，手动模式不依赖原通道。
- 补修前的离屏集成组为 `227 passed, 250 warnings in 57.89s`。三位 agent 交换模块检查后，增补了对侧已启用的越界区间、确认期间更换对侧 RPM、运行期间更换来源及绑定区间常值提示的回归。新增用例均先复现失败再修复，补修部分另行交换复核。
- 追加检查初次为 `2 failed, 191 passed, 116 deselected`。两个直接用数据表构建阶次任务的 smoke 用例缺少导航器通道目录，已兼容该输入并复测。最终针对补修与受影响边界的组为 `90 passed, 20 warnings in 13.56s`。命令沿用上方离屏环境。

```sh
.venv/bin/python -m pytest -q --disable-warnings --tb=short \
  tests/ui/test_main_window_smoke.py::test_order_dispatch_uses_effective_auto_nfft \
  tests/ui/test_main_window_smoke.py::test_order_dispatch_unsuitable_rpm_warns_but_starts_worker \
  tests/ui/test_heatmap_{target_integrity,order_queue,existing_selection,focus_ownership,native_range}.py \
  tests/ui/test_main_window_state_ownership.py tests/ui/test_no_lambda_signal_connections.py \
  tests/ui/test_import_boundaries.py
```

### macOS 前台复验与限制

Qt Cocoa、QTest、隔离 QSettings、1100×660 窗口。首次复现分屏后仍提示复用空页，探针自身另有重复销毁和返回原空页后误假定仍已勾选的问题，修正后最终运行 `2 passed, 6 warnings in 3.99s`。时频勾两项后分屏，提示改为「将新建 2 个 View，保留当前页」。首次点击得到两个结果，原页保留。返回后勾一项显示「更新 窗格 1 · 计算整页」。实测提示 250×17、主按钮 250×36，面板无横向滚动。受控替换转速文件后，通过实际下拉列表鼠标点击同一项，主按钮重新启用。临时探针位于 `.state/test_heatmap_review_cocoa.py`。

本轮未做全量测试、Windows Full/Lite 冻结程序、高 DPI 实机或真实大文件验收。来源替换和确认期间切区使用可重复的受控注入，未覆盖每种真实文件重载方式。
