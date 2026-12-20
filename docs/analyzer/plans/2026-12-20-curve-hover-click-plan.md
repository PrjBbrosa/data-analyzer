# 曲线悬停读数与单击标注实施计划

2026-12-20 · **两个阶段已执行，定向验证通过，实机验收未完成** · [验证记录](../verify/2026-12-20-curve-hover-click.md) · [交互规格与验收矩阵](../specs/2026-12-20-curve-hover-click-spec.md) · [鼠标路径验证经验](../../lessons-learned/curve-hover-real-mouse-path.md)

目标是让亮起位置的单击固定已显示的真实样本，同时保护平移、双击、FFT 选源、已有标签拖动和删除。先用视口事件固定失败路径，再依次修改取点结果的使用、路径判断和手势处理。复现案例 H1–H6 及验收编号 A1–A8 见规格。

## 0. 确定基线和修改边界

- [x] 记录 `git rev-parse --short HEAD`、`git status --short` 和相关文件差异。撰写时基线为 `2d27463c` 加未提交的首轮调整，`curve_hover.py` 与 `test_curve_hover_remark.py` 的工作区 Git 对象摘要前缀分别为 `d3764ac2`、`ef58e6d5`。开工时重新核对，保护已有更改，不要求先提交或清空工作区。
- [x] 记录原有聚焦测试结果，并使用任务 1 的同一批数据保留改前结果。脚本、计时和截图放入 `.state/`。前一版的通过数不作为本次基线。

| 文件或入口 | 责任与改动边界 |
|---|---|
| `mf4_analyzer/ui/pg_canvas/curve_hover.py` | 主修改点。由现有 `CurveHover` 管理最近显示样本、触发位置、移动方向、按钮手势、待确认反馈和取消 |
| `mf4_analyzer/ui/pg_canvas/hover_sampling.py` | 复用 `HoverSample`、`pick_sample`、`snap_extremum` 与 `commit_sample`。默认不改取点、极值和写入算法 |
| `mf4_analyzer/ui/pg_canvas/canvas.py`、`mf4_analyzer/ui/pg_canvas/line_canvas.py` | 验证视口事件到场景的归属，重点检查 `PgLineCanvas._on_click`。只有复现表明现有交接无法满足规格时才做最小修正，不复制命中判断 |
| `mf4_analyzer/ui/pg_canvas/remarks.py` | 复用现有边框、正式标签、引线和删除区域。弱化临时预览优先在悬停层绘制，不改公共正式标签 |
| `tests/ui/test_curve_hover_remark.py` | 主回归文件。优先复用现有 `graph`、`send`、`click`、`finish_click`。取点本身的边界才放入 `tests/ui/test_hover_sampling.py` |

不新增跨画布状态、常驻轮询、全局事件过滤器、工程字段或第二套取点算法。分两个阶段交付，各自可单独退回。每项先运行相关用例，最后合并运行一次共享检查。

| 阶段 | 任务 | 解决 | 说明 |
|---|---|---|---|
| 一 | 1 中对应用例、2、4 | H1、H2、H4、H5、H6 | 改动小，先让亮起处能点 |
| 二 | 1 中 H3 用例、3 | H3 | 涉及路径和计时，风险较高，阶段一通过后再做 |

任务 5 的说明文字和原生验证在两个阶段都完成后收尾。只交付阶段一时，说明文字也要同步，H3 记为未解决。

## 1. 先写失败用例，覆盖 A1–A6

- [x] 在时域、频谱主图、下方预览的真实 viewport 上依次发送移动、按下、松开。用当前 ViewBox 的坐标变换求逻辑距离，确认预览已显示、未失焦且未处于换线或离开宽限。记录原始 `key`、`source`、`panel`、`index`、XY、当前位置、圆心和布局。不能只看标注数量或格式化后的读数。
- [x] **H1、H2**。构造初次 7 px 内能命中的普通样本和附近峰值，实际调用取点函数证明 7 px 与 8 px 搜索会选择不同索引，再按原位置单击。给真实取点函数加计数，要求有效预览产生后至提交期间没有再次选点。另测持续跟踪 7–12 px、峰谷 12–14 px 和同一样本更换触发位置。通过曲线上的有效点进入跟踪，不能假设首次停在 12 px 处能亮起。
- [x] **H3**。在密集斜线上选两个相隔约 7 px 的位置，两处最近索引不同且无极值干扰。分步移动后停止，不再发送事件，观察最后一次查询能否自行发生。分别测朝向、背离文字和直接进入终点。另测持续朝正文移动、弯折、暂停、反复小幅抖动、途中点空白与远离后快速折返。
- [x] **H6**。FFT 两源，先在来源 1 的样本上落标，移开后再回到该样本停稳。断言没有可点预览，单击标注文字和实心点后，标注数、`select_time_entry`、`time_source_selected` 和选源索引均不变。对照拖动文字、× 删除、单击引线和旁边未标注的曲线仍按原行为处理。
- [x] **扫描与弯折**。用真实定时器让鼠标贴着曲线移动，不能走水平线，否则会因离开曲线而误判为闪烁。按规格 A3、A4 的速度记录可点状态、亮度变化和样本变化。同步连发事件没有时间流逝，不能作为弯折路径的证据。
- [x] **H4**。从触发位置、空心点和正文边缘分别按下，向外偏 1–2 px 松开。对照 5 px、6 px、8 px 短拖、越界后拖回、只有最终松开位移的情况。另测按住 0.7 秒后微移 1 px，确认归场景拖动且不落标。保留默认鼠标限流，同时用正常速率的实际平移检查轴范围变化。
- [x] **H5**。FFT 准备两个不同来源，先选 0，移向来源 1 的有效读数，原地按下并松开。记录 `select_time_entry` 调用、`time_source_selected` 信号和最终选源索引，三项都检查。对照预览前快点确实能选 1，避免吞掉全部普通点击也能通过。
- [x] 记录失败原因，排除窗口失焦、首帧轴布局未稳定、样本构造不满足距离区间等干扰。保留一条真实定时器路径，时钟可控的边界用例另做，不能全靠手动调用 `refresh()`。

可复用的 Cocoa 复现输入为 830 × 440 时域画布，`t = linspace(70.55, 72.55, 2001)`，Y 范围 ±0.06。H2 用 `0.0332*cos(2π*0.9*(t-71.55))`，在峰顶附近寻找满足上述双半径条件的位置。H3 用 `0.02*(t-71.55)`。这组数据仅用于重现，不固定屏幕坐标和样本索引。

## 2. 单次取点与统一命中，覆盖 A1、A2、A6

- [x] 在 `refresh()` 确认样本并完成预览时，将该次查询位置与 `self.sample` 配对。区分初次等待位置、最后确认的触发位置和待查询位置。先检查能否直接复用现有 `_anchor`，同一样本和几何的提前返回也须刷新触发位置。失败、取消、切到已有标签时不能遗留可点击目标。
- [x] 收敛 `_preview_part()`。有效状态下，正文归文字，空心点和触发位置归曲线入口。复用一份判定供按下、提示和高亮使用。鼠标相对固定触发位置容差 2 px，点心直接命中半径 6 px。删除原先将点心 6–8 px、漂移 2 px、原锚点距点心 7 px 三者捆绑的分支。原来用于计算绘制边界的尺寸仍需保留。
- [x] 删除 `handle_event()` 中按下时的 `pick_sample` 及比较新旧样本分支。保留 `_allowed()`、已存在标注优先、图例、修饰键、换线与失效检查。最终只通过 `_commit()` 调用 `commit_sample`，仍校验原样本和画布归属。
- [x] 处理已标注的样本（H6）。`refresh()` 取点成功后，用来源、ViewBox 和原始 XY 与现有标注比对，已标注则不显示预览，不能用显示名或格式化读数比对。按下落在标注文字或实心点上时，由 `CurveHover` 认领这次场景单击，阻止 `PgLineCanvas._on_click` 选源，但仍把按下交给场景，使文字可拖动。改前 `_on_existing_mark()` 还包含引线和标签附近的容差，不能直接当作拦截范围。
- [x] 更新 `test_dwell_near_dot_allows_one_pixel_drift_only_for_same_sample`。原测试后半段依赖“在按下时模拟重查失败”。改为断言点击不重查，并用真实换源、样本失效、移到新候选尚未确认等独立用例保留拒绝旧目标的保证。保留前半段的微移成功检查。

## 3. 分开曲线跟踪与读数路径，覆盖 A3、A4、A8

- [x] 调整 `_move()`、`_on_way_to_action()`、`_towards_readout()` 和 `refresh()` 的协作。先处理已有标注及 ×，再处理预览。区分当前可点击位置、读数过渡路径和必须重查的位置。删除按钮沿用自己的连续路径，不能套用曲线方向判断。
- [x] 先按规格 §3 的状态表整理 `_leaving`、`_switch_key` 与定时器的关系，再改行为。新增的“过渡路径”必须与“重查”分开：前者回到有效位置可直接恢复，后者必须查询确认。
- [x] 对预览路径，使用视口坐标到读数矩形的最短距离，不以文字中心为唯一方向。以本次触发位置或已到达的圆心为起点，保留通向左右两端的保护区。8 px 只用于路径几何。保护区内只用“最短距离比历史最小值再缩短至少 1 px”判断进展，不另写转向判断。真正越界立即使旧目标失效，并按 33 ms 合并查询。
- [x] 路径内每次移动都要更新 `_pos`。改前 `_move()` 在 `_on_way_to_action()` 成立时提前返回，`_pos` 仍是进入路径前的坐标，只加定时器会重查旧位置，H3 不会修好。
- [x] 复用单次定时器。进入路径时启动 100 ms 停滞期限，只在取得进展时重新计时。到期后查询最后位置一次，返回正文则撤销路径计时。区分路径超时、重查、换线、离开、关闭按钮和双击等待，不能相互覆盖或重启已经到期的任务。状态由 `CurveHover` 初始化，在取消、切目标、按下与销毁时对称清理。
- [x] 更新 `test_bent_approach_keeps_sample_but_gap_is_not_clickable` 和 `test_approach_entire_readout_without_resampling`。改用“保持原样本、连续靠近未重新取点、路径本身不可点”验证，允许用于处理停滞的单次定时器运行。`test_overlay_header_disappears_without_moving_value` 在移动途中同样断言没有定时器，也要改为检查样本和布局不变。保留远离后快速折返、换线等待、连续离开不得延长宽限的负例。
- [x] 外观与点击资格分开。`paintEvent()` 只在连续不可点满 200 ms，或查询确认未命中后减弱点和边框，恢复就绪时立即还原。重查、路径中的短暂状态不触发重绘。变淡时刻并入现有单次定时器计算，不另建常驻轮询。检查相同状态的重复移动不触发重复布局，进入正文仍有反馈。

## 4. 手势归属和写入，覆盖 A5–A8

- [x] 按下时锁定入口和现有样本，停止悬停重查，不提前消费场景的普通按下。移除新增标注分支中移动和松开时必须再次命中同一区域的条件。保留 `_dragged()`、按下与场景点击配对、按钮和修饰键、图例及有效性检查。任一已观察到的拖动都不可恢复为点击。不要放宽 `_delete_hit()` 或删除的松开检查。
- [x] 检查 `scene_click()` 对手势的归属。标注候选一旦接手，取消后也要阻止该次场景单击进入 FFT 选源或 A/B 放置，同时不能吞下一次独立点击。未接手的普通点击仍按原路径传递。认领范围包含任务 2 的已有标注单击。回归 `_independent()`、`_track_next()` 和 `_landed`，不要将扩大后的可点击入口误用为全部双击或删除的判定范围。
- [x] 保留即时实心点、正式边框及双击等待。确认曲线双击走设置、文字双击只落一次、失焦和换源可撤销、独立点击及下一次停留正常。检查临时反馈既不进截图也不改工程，最终只写一次。复测标签斜移到 ×、越界回返、重叠角拖动、右键、图例、框选、分屏焦点和退出。

## 5. 说明与验收

- [x] 同步 `mf4_analyzer/ui/hints.py`、`mf4_analyzer/ui/quickref.py`、`mf4_analyzer/help/` 下的 `TraceLab-使用说明.html`、`time-domain-guide.html`、`fft-guide.html` 和 `docs/analyzer/user-guide/user-guide.html`。说明“读数亮起后可原地单击，也可点空心点或读数”，避免暗示整条引线都能点。实施后在[上一版规格](../specs/2026-12-20-rows-per-screen-and-quiet-remarks-spec.md) §4 标明接替关系，历史验证记录不改写。
- [x] 先按失败路径运行任务 1–4 对应测试。下列四组共享检查共 522 项通过。已在相同代码上通过的组无需重复跑。

```bash
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.
.venv/bin/python -m pytest -q tests/ui/test_curve_hover_remark.py tests/ui/test_hover_sampling.py \
  tests/ui/test_remark_placement.py
.venv/bin/python -m pytest -q tests/ui/test_pg_remarks.py tests/ui/test_pg_timedomain_remarks.py \
  tests/ui/test_fft_legend.py tests/ui/test_remark_shutdown.py \
  tests/ui/test_pg_canvas_backref_invariants.py tests/ui/test_no_lambda_signal_connections.py
.venv/bin/python -m pytest -q tests/ui/test_pg_timedomain_canvas.py tests/ui/test_pg_line_canvas.py \
  -k 'remark or annotation or paint_timer or frame_paint_backstop or cursor_mousemove_with_left or fft_cursor_drag_moves_only'
.venv/bin/python -m pytest -q tests/ui/test_hints.py tests/ui/test_quickref.py \
  tests/ui/test_quickref_status_hints.py tests/test_help_content.py
git diff --check
```

- [x] 原生验证使用独立进程，移除上面的 offscreen 设置。macOS Cocoa 复测 H1–H6、匀速扫描时的明暗变化、文字两端、平移和 ×，用实际渲染核对两套主题下正常、过渡、待确认和正式标注的区别，量数值行偏移。前台手动操作与注入事件分开记录。Windows 同类路径按环境分别记录源码、Full 和 Lite，无环境标未验证。
- [x] 用同一输入对比修改前后取点与摆放耗时，记录 p95、最大值、查询次数以及从松开到首次实心点绘制的时间。检查无按下重查、无闲置轮询、无拖动摆放。按规格 §5 逐项记录通过、失败或未验证，附环境、代码快照、命令和剩余风险。只完成文档或离屏测试不能标为交互验收通过。

- [ ] 尚未覆盖前台人工操作、Windows 实机与新构建的 Full / Lite。Windows 虚拟机中首次悬停偶发不显示的观察见[验证记录](../verify/2026-12-20-curve-hover-click.md)，原因尚未确认。
