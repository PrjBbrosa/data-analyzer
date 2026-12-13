# FFT vs Time 内存预算、切片读数与 Inspector 滚动重影优化计划

2026-12-12 · 基线 `9d0700c3` · **A、B 已实施（`f2351f16`，未推送）；C 未复现、未修**。执行记录见文末。原文：本次仅分析和写计划。三项按独立问题验收。先留取滚动现场，再改任何共享样式或面板高度。切片和内存两项不依赖重影复现。

| 任务 | 证据等级 | 用户可验收的结果 |
| --- | --- | --- |
| A · P0 时频计算超限 | 日志、源码、精确分帧核算确认 | 有余量时原参数算完 4097 × 4218。余量不足时保留旧图，明确告知可用范围，不再盲试 NFFT |
| B · P0 频率读数被裁 | 生产控件离屏复现，候选布局已做尺寸对照 | 时间、频率、阶次的数值和单位完整可辨，拖动时不挤压图轴，复制图片一致 |
| C · P0 Inspector 滚动后右下角留影 | 截图确认，离屏未发现固定控件位移。原生像素路径待查 | 连续上滑、下滑、反向、惯性停止全程，使用说明、状态提示、图标和版本号各只有一份 |

## A　让可计算性在开始前可知

### A1　事实与复现

`mf4_analyzer/signal/spectrogram.py` 的默认 `max_amplitude_bytes` 是 64 × 1024²。GUI 的 `ui/main_window/_fft_time_mixin.py::_build_fft_time_job` 和 Batch 的 `batch_compute.py::compute_fft_time_spectro` 均沿用默认值。第 455 行在分配 float32 幅值矩阵前主动抛出 ValueError。日志没有发生系统内存分配失败的证据。当前在检查之前已生成全部帧起点数组。

- 4097 × 4218 × 4 B = 65.9223 MiB。64 MiB 只容纳 4095 帧，超出 123 帧。日志用 MB 标注，实际除数为 1024²，后续统一显示 MiB。
- 当前界面可选的对应 NFFT 为 8192。日志未记录重叠率、采样率和原始长度。以下用默认 80% 构造可复算样例，不倒推用户实际时长。
- 取 N = 6,915,638，L = 8192，步长 H = int(L × (1 − overlap)) = 1638。N ≥ L 时帧数为 1 + ceil((N − L) / H)，包括不重复的尾帧。64 MiB 下该步长最多允许 L + 4094H 个样本。仅在均匀采样率已知时，首末样本跨度才是 (N − 1) / fs。实际选区仍须核对端点和有效样本数。

| 同一输入的对照 | 帧数 | 幅值 MiB | 64 MiB 预检 |
| --- | ---: | ---: | --- |
| 8192，80% | 4218 | 65.92 | 拦截 |
| 4096，80% | 8441 | 65.98 | 仍拦截 |
| 8192，79% | 4017 | 62.78 | 通过 |
| 8192，75% | 3374 | 52.73 | 通过 |

缩短窗长会同时增加帧数。固定重叠率下，长记录的内存主要随样本量增长。优先建议降低重叠率或实际缩短计算选区。降低重叠率会增大帧间隔，保持 NFFT 和 fs 时频率栅格不变。只缩放预览图或收窄显示频带不会减少本次矩阵。

### A2　先统一估算，再接入界面和批处理

1. 在 `signal/spectrogram.py` 提供无 Qt 的纯估算结果，包含样本数、有效 NFFT、步长、频点、帧数、幅值字节、预算和可行建议。复用 `signal/adaptive.py` 的 `spectrogram_analysis_hop` 和 `spectrogram_frame_count_from_hop`，按整数算，禁止另写近似分帧。计算内核保留现有输入验证顺序，先 O(1) 核预算，通过后才生成 starts。保留直接调用默认 64 MiB、显式覆盖参数及严格大于才拒绝的契约。
2. 对超限请求，用相同算法在 UI 可选 0–95% 整数档找不高于当前值的最大可行重叠率。固定窗长可给出最大样本数，自动 NFFT 在建议选区上必须重新解析并复算。无一帧空间、0% 仍超限、样本不足、采样率未知各自给出可执行原因。不得静默改重叠率、重采样、截频或截时。保留非有限值、非均匀时间、空输入、短输入、形状不符的原错误。
3. `ui/inspector_sections/contextual_fft_time.py` 利用已有参数事实行显示预估，不在每次滚动或拖动时读取原始文件。样本数不可靠就标明待核算。GUI 在缓存未命中、有效选区和 native 准备完成后，以真实长度及有效 NFFT 复核。复用 `_record_fft_time_skip` 和任务结算，保证全跳过、部分跳过、缓存命中、强制重算、取消、晚到回调都正确结束。保留上一张图和参数失效提示。不要让预期超限进入 worker 后只留下 ERROR 堆栈。
4. 单项失败示例 **“预计 65.92 MiB，当前可用额度 64 MiB。保持 NFFT 8192，可将重叠率从 80% 调至 79%。”** 仅在输入及预算匹配时展示该数字。详细信息放面板，短提示走已有 toast，不能仅写不绘制文字的 SurfaceStatusBar。多源按源和通道定位，合并提示，其他项继续。Batch 用同一估算器和资源策略，错误落在对应条目，保留已有报告、进度与导出语义。预算和运行时估算不进入预设、工程或分析缓存键。

### A3　有条件放宽额度，控制显示峰值

`SpectrogramAnalyzer.amplitude_to_db` 返回 float64，`ui/pg_canvas/heatmap_canvas.py` 按结果与参考值持有 dB 缓存。本例仅幅值和 dB 两份常驻数组就约 **197.77 MiB**，另有转换临时数组、输入、绘图和导出成本。主窗 `AnalysisResultCache(12)` 限制的是未绑定条数，View 绑定结果另计。直接放大固定常量到 256 MiB 会低估多视图成本。现有 FFT 已逐帧计算，仅把循环分块仍需同样大小的输出。

1. 先测 Linear、首次 dB、换参考值、分屏、切换 View、重复计算、Batch 导出的峰值 RSS 和留存数组。复用或抽取 `io/import_limits.py` 已有平台可用内存探测到中立层，不能在 UI 参数变化时同步调用 vm_stat，也不从 signal 反向依赖 IO/UI。按任务启动时的资源快照决策，探测失败退回原 64 MiB 并记录原因。
2. 首版候选策略为**单幅值上限 128 MiB**，同时限制新增峰值不超过可用内存的 20%。两者取严，低余量允许降至 64 MiB 以下。数字为待实测的初值，发布前用上一步峰值校准并固定回归。新增峰值含预期输出、dB 及临时副本、显示或导出、尚未分配的输入和在途预留。已驻留内存已影响系统可用量，避免重复扣减。按对象共享关系区分视图引用和实际副本。给出反推的本次幅值额度，并显式传给计算内核。多任务串行或由同一预算持有者原子预留，成功、跳过、取消、失败和代次替换均释放，不能让每个任务独占同一份余量。
3. 缓存命中仍检查新增显示分配，特别是 Linear → dB、改变参考值和多 pane 重绘。必要时先释放未绑定 LRU 和可重建的显示缓存，保护被 View 引用的结果；余量仍不足时保留原图并说明原因。若实测 dB 转换临时数组主导，分行写入预分配 float64 输出，检查与原公式一致。保持 float32 原矩阵、完整动态范围、频率坐标、尾帧中心、A 加权、切片值和导出不变。磁盘矩阵、按频段存储和多分辨率渲染另立需求。
4. 验收包含固定资源快照下的本例原参数通过、低内存给出可行建议、未知资源回退、取消后再次可算。用小矩阵测试预算差 1 字节、相等及多 1 字节，尾帧整除与非整除、固定与自动 NFFT、重复命中和多源混合。大样例主要用无分配估算测边界，再用一次可控实算测 RSS、数值与导出。不得把估算通过当作真实计算完成。

**验证入口**（下文路径相对仓库根）。A2 先跑 `tests/test_spectrogram.py`、`tests/test_signal_adaptive.py`、`tests/test_batch_export_size.py`、`tests/test_batch_compute_time_axis.py`、`tests/ui/test_fft_time_coordinator.py`、`tests/ui/test_inspector.py -k fft_time` 及 `tests/ui/test_main_window_smoke.py -k fft_time`。A3 追加 `tests/test_spectrogram_weighting.py`、`tests/test_batch_heatmap_producer_contract.py`、`tests/ui/test_analysis_cache_pinning.py`、`tests/ui/test_analysis_view_cache_residency.py`、`tests/ui/test_pg_heatmap_canvas.py` 和资源快照专测。边界跑 `tests/test_signal_no_gui_import.py`、`tests/test_batch_render_import_boundary.py`、`tests/ui/test_import_boundaries.py`、`tests/ui/test_main_window_state_ownership.py`，涉及 Batch 调度再跑 `tests/test_batch_run_reporter.py`。新增用户交互时同步 hints.py 和 quickref.py。

## B　切片读数按内容宽高排版

### B1　复现及根因

`ui/pg_canvas/heatmap_canvas.py` 创建禁止换行的富文本 QLabel。`ui/pg_canvas/slice_panel.py::_update_slice_hint` 将前缀、等号、14 px 粗体数值、单位拼成一行。定位方法只约束切换按钮宽度，对面板宽高强制至少 70 × 40，未检查实际剩余空间。标签本身可被压缩，字形被裁。另有面板最小值超出父画布的风险，须分开断言。

用项目环境、Fusion、生产字体设置和 QSS，离屏显示带切片的 720 × 520 画布，5 × 8 合成矩阵，频率轴 0–5507 Hz。实测面板 (645, 380, 71, 95)，内容宽 59。下列为逻辑像素，实验值不代表截图中被裁掉的原始数字。

| 读数 | 原单行自然宽 | 分三行，数值 14 px | 两行，表头 Freq (Hz)，数值 12 px |
| --- | ---: | ---: | ---: |
| 2753 | 82 | 36 | 41 |
| 2753.12 | 101 | 55 | 47 |
| 10000.12 | 109 | 63，仍超宽 | 54 |

两行方案自然高 30，三行高 46。只在内存中的控件替换文案测量，未改产品。尺寸检验不能代替原生字形和导出验收。

### B2　实施和验收

1. 在 `_SliceStrip` 和现有面板控件内实现。窄栏采用「Freq (Hz)」在上、加粗数字在下，两行居中。Time (s)、Order、无单位和自定义轴同一规则，转义外部标签。保留原有最多两位小数、尾零与负零处理，不截断有效位。宽栏可用单行。布局档位按面板可用空间和轴值范围稳定选取，避免拖动跨位数时反复跳行。
2. 实测字体及富文本宽高，优先 14 px，放不下时选 13、12 px。仍放不下时，在布局结算期为主图和切片同步预留所需列宽，禁止单独把面板向右撑出画布。高度不足时收紧间距并给展开态设可读最小高度，保留折叠路径。极端自定义长轴名可省略名称并提供完整提示，数字与单位优先。禁止把 tooltip 当常规读数替代。面板与按钮均落在内部，不能覆盖轴线、图例或邻接 Inspector。
3. 数值更新不触发全图布局或重新计算。宽度、DPI、字体、方向、分屏和折叠恢复后重新结算，维持主图与切片右轴对齐，遵守 `_CanvasBackref` 状态归属。检查 FFT vs Time 和 Order 两个消费者，Linear/dB、未选中提示、拖动、长时间、负数、四至六位数和两位小数。复制和导出保留相同可读内容。
4. 先在 `tests/ui/test_slice_panel.py` 加原场景失败断言，比较文字自然尺寸、实际可见区及父边界，避免仅断言 text()。再跑 `tests/ui/test_pg_heatmap_canvas.py`、`tests/ui/test_split_layout_alignment.py`、`tests/ui/test_chart_stack.py -k slice` 与 `tests/ui/test_pg_canvas_backref_invariants.py`。生产 QSS 下对比 1×/2× 渲染和实际复制图片，原生 macOS 验证单窗、窄分屏和分隔条拖动。涉及 QSS 和连接时执行文末通用门禁。

## C　Inspector 滚动时固定区重影

### C1　证据和待验证假设

截图中除了「使用说明」，下方提示文字、图标和 v8.5.1 也出现向下偏移的局部副本。按截图估计两组偏移约 40 像素，需与实际滚动增量和 DPR 对照。固定区域跨越 Inspector 和底部状态栏，单独调整链接边距无法解释整组现象。

- `ui/inspector.py` 中帮助行是 QScrollArea 的同级控件。`ui/main_window/window.py` 中 SurfaceStatusBar 独立放在 centralTray 根布局，原生 showMessage 不绘制文字。两者均不应跟随内容移动。
- 使用真实 Inspector 的 fft_time 页和 SurfaceStatusBar 构造离屏测试窗，滚动位置 0 → 201 → 402 → 384 → 0。内容宿主 Y 为 14 → −187 → −388 → −370 → 14。视口、帮助按钮、状态栏 Y 始终为 14、446、487。仅排除了该组合下的固定控件位移，未覆盖完整主窗的合成链。
- Inspector、viewport、内容宿主及 SurfaceStatusBar 开启 WA_TranslucentBackground 与 WA_NoSystemBackground。QSS 对滚动区及帮助行使用透明背景，body 有底色。setWidget 后宿主实测 autoFillBackground 为 true，不能仅根据构造前的设置判断是否擦底。优先排查滚动时的像素搬移、透明层旧像素未被重绘、窗口底边裁剪及 DPR 换算。尚无证据锁定某一属性。
- 本轮 Cocoa 探针连接图形服务失败，退出 134，未取得原生连续帧。离屏几何不等同前台重影复现。C 保持**未定因**。

### C2　按证据选择局部修法

1. **先取现场。** 在可用的 macOS 前台 TraceLab 加载同类时频图，保持窗口偏矮，露出计算按钮、帮助行和状态栏。原状录制滚轮、触控板快速往返、惯性停下、拖滚动条和触底反向，记录 Qt/macOS 版本、窗口与屏幕 DPR、滚动增量。用 FRF 另一长页、无图和隐藏提示栏作对照。先记录正常静止帧，固定鼠标远离检测区。保留运动中、刚停和稳定后自然屏幕帧，禁止以会重绘的 QWidget.grab() 单独判定。
2. **区分几何与像素。** 同步记录滚动值、viewport 的窗口坐标、固定控件数量和边界，以及 Move/Resize/Paint 的区域和时序。将帮助、状态文字、版本图标及下边缘分别与静止基准对齐，屏蔽真实动态内容。检查重复字形的垂直位移是否跟随滚动增量，包含滚动区外的像素。若控件真移动或重复创建，先修布局或绑定。若控件稳定，仅屏幕出现副本，进入下一步。
3. **一次只变一个因素。** 首先只让 Inspector 内层 viewport/host 完整绘制与当前样式一致的底色，恢复正常背景擦除，保留外壳圆角。再独立对照仅对滚动视口合并 update、固定帮助行背景、状态栏下方父容器清底。每次还原基线，重复相同动作。若副本位于视口外，核实父级受损区域与裁剪，不能只刷新 viewport 就宣称解决。必要时仅在诊断进程对照禁用滚动像素复用，查明平台差异。无对照改善就撤回实验改动。
4. **最小修复。** 只落地能稳定消除残影的最局部方案。未完全覆绘的圆角控件不得声明不透明。禁止全局禁用滚动优化、每次滚动同步重绘主窗、定时刷新或强制 processEvents。保留固定帮助入口、模式跳转、状态栏逻辑消息、可见 toast、圆角及原滚动手感。
5. **门禁。** 新增 `tests/ui/test_inspector_scroll_paint.py` 覆盖活动页切换、滚动、短窗、固定控件唯一性和边界。跑 `tests/ui/test_inspector_first_show_layout.py`、`tests/ui/test_inspector_width_cap.py`、`tests/ui/test_main_window_smoke.py -k 'status_hint or active_hint_bar or fft_time_failed'`、`tests/ui/test_compute_progress.py`。原生同机前后各至少 10 次双向往返，逐帧检查固定区无重复字形、脏边或闪白，比较事件耗时和重绘范围，不能靠全窗刷新消除现象。Windows 同路径做独立回归。未复现时交付现场记录和未决项，不能用静止截图宣布通过。

## 执行顺序与交付

- 建议顺序为 C1 原状留证 → B → A2 → A3 → C2。C1 若受环境限制就继续独立项。各任务先建立失败用例或可重复探针，再改对应模块。保持每项可独立回退，A3 回退应仍保留 A2 的准确建议。
- Qt 测试用项目环境 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest`。各带 -k 的测试单独调用，以免过滤其他模块。按实际修改追加 `tests/ui_kit/test_qss_border_shorthand.py`、`tests/ui/test_no_lambda_signal_connections.py`、`tests/ui/test_main_window_state_ownership.py`。保留原有画布质量与定时器行为。
- 交付按 A/B/C 分别报告验证结果、内存峰值、布局前后尺寸、原生录屏对比与未验证平台。探针和截图放在 `.state/`，不提交运行产物。本轮仅计划文档，检查路径、算例和差异格式即可，无需运行产品回归套件。

## 执行记录（2026-12-13 核对，提交 `f2351f16`）

验证环境：macOS 27.3、Qt 5.15.14、Cocoa DPR 2。大矩阵输入为合成 1 kHz 正弦，Fs 16 kHz，共 6,915,638 点。原始读数在本机 `.state/fft-time-budget-slice-inspector/verification.md`（未入库）。

- **A · 已完成。** NFFT 8192、80% 重叠、A 加权的原参数实际算出 4,097 × 4,218 的 float32 矩阵（65.92 MiB），Batch 结果与交互路径逐值相等。预算按「单幅值 ≤128 MiB，且任务新增峰值 ≤ 可用内存 20%」核算，可用内存探测已移到中立层 `system_memory.py`，估算放在 `spectrogram_resources.py`。固定资源快照覆盖 8 GiB、2 GiB、零余量和探测失败；64 MiB 下原参数被拒，建议改为 79%。拒绝发生在启动工作线程之前，旧图保留。离屏同进程的峰值 RSS：首次 Linear 渲染新增约 316 → 169 MiB，首次 dB 1073 → 948 MiB。
- **B · 已完成。** 读数改为两行（表头加单位 / 加粗数值）。Cocoa 下 `Freq (Hz) / 2753.12` 的自然尺寸 50.9 × 33 px，可见区 51 × 33 px，没有裁切；窄分屏的 Order、Time 读数同样完整。拖低到 71 px、折叠后恢复，读数仍完整。复制图片与 2× 导出逐像素相同。
- **C · 未复现，未修复。** 完整 Cocoa 主窗口里，FFT-vs-Time 与 FRF 各做 99 次编程滚动变化（含 11 轮往返、触底和反向），17 帧固定区都与静止基准逐像素相同，固定控件 Y 不变。因此没改滚动绘制，只加了 `tests/ui/test_inspector_scroll_paint.py` 的几何回归。**仍未覆盖：** 实体触控板惯性滚动、截图时的原始现场、Windows。重新拿到现场后，从 C1 取证接着做。
  - 2026-12-13 补测：上轮是 `setValue` 整格跳转，只在停稳后截图。这次改为向真实 Inspector 视口发送带 Begin/Update/End/Momentum 阶段的像素级 `QWheelEvent`，频率约 60 Hz，共 1,105 个事件、20 次手势，含中途反向，滚动覆盖 0–331 全程。运动中截取 160 张 Cocoa 原生屏幕帧。固定区与静止基准全部逐像素相同；帮助行和状态栏的 Y 始终为 563 / 603。macOS 上两种输入都复现不了。
  - **处理决定：** 不做猜测性修复（第 C2 节规定，没有对照改善就撤回改动）。等用户再次遇到时补三项信息：平台（macOS / Windows）、是否接外接屏或混合 DPR、一段录屏。拿到后再按 C1–C2 继续。
- **测试：** 聚焦 558、主窗 FFT 38、Inspector 54、边界 108（1 skipped）、后续修补 101，均通过。未跑全量。
