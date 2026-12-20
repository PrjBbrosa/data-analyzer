# 曲线标注松开后移开鼠标与双击兼容优化计划

2026-12-20 · **第 2 版已实施，真实触控板待验** · [本次验证](../verify/2026-12-20-curve-hover-release-and-double-click.md) · [交互规格 §4–5](../specs/2026-12-20-curve-hover-click-spec.md) · [上一阶段计划](2026-12-20-curve-hover-click-plan.md) · [历史验证](../verify/2026-12-20-curve-hover-click.md)

**单击确认后，指针一移出系统双击距离就立即写入标注。** 没有移开时仍等满系统双击间隔，以便区分双击。触摸和手势的边界事件不取消单击。双击按第一次点击的入口分流：曲线打开设置，读数框只固定一次。

## 1. 问题和依据

用户在 macOS 源码版的同一张图内，看到实心点就移开会丢标注，停一秒再移开可以保留。横轴拦截是另一条路径，工作区已有修复和测试，单独保留。

改前代码在松开后一律等满双击间隔才写入，期间任何取消事件都会丢掉这次单击。**等待只为区分双击，一旦不可能再构成双击，就没有理由继续等。**

### Qt 何时放弃双击

用 Qt 自带输入入口离屏测得，Qt 5.15.14，间隔 400 ms，距离 5 px。实现须从 Qt 读取这两个值。

| 两次按下之间 | 第二次按下时 Qt 发出 |
|---|---|
| 横、纵均不超过 5 px，再回原点 | `MouseButtonDblClick` |
| 任一方向移出 6 px 以上，再回原点，仅过 32 ms | `MouseButtonPress` |

判定按横、纵分别比较，不是直线距离。

### 改前已复现的丢失

| 路径 | 改前结果 |
|---|---|
| 松开后注入 `TouchBegin` 或 `BeginNativeGesture`，再移开 | 标注 0 条。约 1 秒后再注入则保留 1 条，与用户时序吻合 |
| 移开后，双击间隔内失焦 | 标注 0 条 |
| 松开后立即滚轮（FFT 两图、多行时域分屏） | 标注 0 条。FFT 普通滚轮即使没有改变范围也会丢 |
| 双击读数框，中间夹入 `TouchBegin` | 打开设置 1 次、标注 0 条，分流错误 |
| 双击读数框左边缘，第二次向外偏 1 px | 打开设置 1 次、标注 0 条，分流错误 |

触摸和手势均为注入事件，**尚未采集用户触控板的真实事件**，不能断定它就是唯一原因。

### 方案对比

18 个场景在时域、FFT 主图、下方预览各跑一次，离屏，真实定时器。

| 方案 | 通过 | 仍失败 |
|---|---|---|
| 改前代码 | 22/54 | 上表各项 |
| 第 1 版：等满间隔，只豁免触摸和手势 | 43/54 | 移开后失焦，FFT 滚轮 |
| 移开即写入 | 48/54 | FFT 未移开时滚轮 |
| **移开即写入，滚轮前先写入**（本版） | 54/54 | 无 |

评审时，本版原型另通过多行时域滚轮 2 项。§5 列出的相关测试在隔离副本中通过，其中 3 处旧断言已按新约定修改。原型当时未合入仓库，也未在 Cocoa 或 Windows 上验收。补丁和用例在本地 `.state/hover-click/settle-on-move/`，仅供参考，长期回归须写进正式测试。

## 2. 行为约定

“待确认”指已松开、`scene_click()` 已接受、尚未写入。

| 待确认期间的输入 | 动作 |
|---|---|
| 移动，横、纵均不超过双击距离 | 继续等待，不重新取点，不重置计时 |
| 移动，任一方向超过双击距离 | **立即写入第一次的样本**，同一次移动照常开始下一处停留计时 |
| 离开图面或移入固定横轴 | 继续等待，到期写入 |
| `TouchBegin`、`BeginNativeGesture`、`EndNativeGesture` | 忽略，事件照常传给画布 |
| 有实际位移的滚轮 | 先写入，再滚动或缩放 |
| 位移为零的滚轮 | 忽略 |
| 双击，首次入口是读数框 | 固定第一次的样本一次，接管尾随松开，不打开设置 |
| 双击，首次入口是曲线或空心点 | 取消待确认，打开设置一次，不落标，不选源 |
| 另一处普通按下 | 先写入前一次，再正常处理新按下 |
| Esc、失焦、换源、切工具、开启游标、View 退役、其他几何或数据变化 | 取消，不写入 |

- **写入前仍须有效。** 保留 `_allowed()` 和 `commit_sample()` 校验，不成立就取消，不改投邻点。
- **移开后标注已是正式标注。** 之后 Esc 或失焦不再撤回，用 × 删除。
- **双击只认 Qt 派发的 `MouseButtonDblClick`**，不凭时间或两次按下自行推断。待确认期间收到的双击必属同一手势，不要求第二次仍落在读数框内。
- **松开前的规则不变**，包括拖动阈值、场景接管和禁止提前写入。

## 3. 实施顺序

### 3.1 先采集和补失败用例

- [ ] 在用户的 macOS 触控板上记录一次“看到实心点就移开”：按下、松开、场景确认、随后的事件类型、取消调用点和时间差。探针不进产品。若取消来自 §2 未列出的事件，先更新本表再改代码。**拿不到设备事件时可继续实施，但结论标为未验证。**
- [x] 在 `tests/ui/test_curve_hover_remark.py` 复用 `graph`、`send`、`click` 写入 §4 用例，确认在当前代码上失败。

### 3.2 移开即写入

均在 `mf4_analyzer/ui/pg_canvas/curve_hover.py`。

- [x] `_independent()` 改为横、纵分别与 `mouseDoubleClickDistance()` 比较。去掉“不在读数框内”的条件，移入读数框也算移开。
- [x] 待确认时收到超出距离的无按键移动，先查 `_allowed()` 再 `_commit()`，随后让同一次移动进入正常悬停流程。写入信号可能同步改变工具或焦点，提交后若 `_landed` 已被清空就立即返回。
- [x] 删除不再需要的双期限代码：`_track_next()`、`_click_due`、`_next_due`、`_next_pos`、`_next_anchor`、`_commit()` 的 `resume` 分支，以及 `refresh()` 中取较早期限的逻辑。`leave_plot()` 在待确认时不做任何事。

### 3.3 触摸、手势和滚轮

- [x] 待确认时对 `TouchBegin` 和两种手势边界返回 `False`，**不区分设备类型**，这些事件本身不改变图面。真正的缩放由已连接的范围变化信号取消。`Gesture` 和其他 `NativeGesture` 仍取消。
- [x] 有位移的滚轮先写入。多行时域的普通滚轮由 `subplot_scrollbar.py` 的 `eventFilter()` 先处理，悬停层收不到，须在它滚动之前通知悬停层，两处共用一个方法。

### 3.4 按第一次入口处理双击

- [x] 待确认、首次入口为读数框、左键无修饰且 `_allowed()` 时，收到双击直接提交并接管松开。该判断放在读数框命中检查之前，删除原来要求第二次命中正文的分支。
- [x] 曲线入口沿用原路由，核对设置只打开一次，FFT 不选源。

实施时另保护 FFT 提前写入后折回原触发坐标的普通单击，限原双击剩余时间内的下一次按下，不影响相邻位置选源。移出 6 px 的删除保护范围后重新计时显示 ×，范围内仍允许停留选择邻点。不改采样算法、工程格式和滚动优化。

### 3.5 同步文档

- [x] 规格 §4：“完成”和“即时反馈”写明移开即写入；取消列表中的“缩放”改为滚轮先写入；写明移开后 Esc 和失焦不再撤回。A7 同步。
- [x] 入口和手势未变，`hints.py`、`quickref.py` 预计不用改，实施时核对一次。
- [x] 更新 `docs/lessons-learned/curve-hover-real-mouse-path.md`：等待只应持续到双击不再可能为止，测试须覆盖松开后的非鼠标事件。

## 4. 验收

除注明外，时域、FFT 主图和下方预览都要覆盖。表中 5 px 和 6 px 分别对应本机系统双击距离和该距离加 1 px。Windows 本次实测为 4 px 和 5 px。

| 编号 | 操作 | 通过条件 |
|---|---|---|
| P1 | 单击曲线或读数框后立即移开，分别夹入触摸、手势开始、手势结束、零位移滚轮 | 移出双击距离的当次移动即有 1 条标注，来源、索引、XY 与首次一致，之后无重复 |
| P2 | 移开 5 px 与 6 px，横、纵、斜向各测，再折回按下 | 5 px 内等满间隔才写入，6 px 立即写入。折回单击仍只有 1 条，FFT 不选源 |
| P3 | 移开后失焦、按 Esc、切工具 | 保留 1 条。未移开时同样操作则为 0 条 |
| P4 | 双击曲线和空心点，夹入触摸和 5 px 内漂移 | 设置 1 次，标注和选源均为 0，超过双击间隔仍无补写 |
| P5 | 双击读数框中心、标题和四边，第二次向外偏 1 px，另测夹入触摸 | 标注 1 条，设置和选源均为 0。尾随松开不删除 |
| P6 | 单击后立即滚轮：FFT 普通和 Ctrl 滚轮，时域 Ctrl 滚轮，多行时域普通滚轮 | 标注 1 条，画面照常滚动或缩放 |
| P7 | 连续在两处停留并单击，另测亮起前快点第二处 | 前者各写一条。后者第一条保留，FFT 主图正常选源 |
| P8 | 短拖、拖回、平移、框选、× 内单击，跨固定横轴，截图 | 与现有行为一致，拖动零误标零误删，截图不含待确认反馈 |

3 处现有测试断言“移开后仍未写入”，须改为“已写入 1 条”：`test_independent_hover_during_double_click_interval_marks_both`、`test_leave_after_release_keeps_single_until_real_focus_loss`（去掉离开前的远距离移动）、`test_release_then_move_across_fixed_axis_keeps_first_mark`。其他断言不放宽。

## 5. 验证与交付

```bash
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.
.venv/bin/python -m pytest -q tests/ui/test_curve_hover_remark.py tests/ui/test_hover_sampling.py \
  tests/ui/test_time_subplot_axis_band.py tests/ui/test_fft_legend.py \
  tests/ui/test_remark_shutdown.py tests/ui/test_pg_canvas_backref_invariants.py
.venv/bin/python -m pytest -q tests/ui/test_time_subplot_scroll_input.py \
  tests/ui/test_time_subplot_scroll_session.py tests/ui/test_time_subplot_scroll_tools.py \
  tests/ui/test_time_subplot_scroll_capture.py tests/ui/test_time_subplot_viewport.py
git diff --check
```

改动限于悬停层和一处滚轮转接，不需要跑全量。

- [x] **macOS** Cocoa 前台主窗口重放 P1–P6，自动截图对比松开与写入前后，数值行位移 ≤ 1 px。写入耗时见验证记录。
- [ ] **真实触控板** 在 macOS 源码版实测“立即移开”，确认无丢标和可见卡顿。
- [x] **Windows** 源码版复核 §1 的双击判定以及 P1、P2、P4、P5。Windows 11 Parallels 复核通过。
- [x] 结果记入 `docs/analyzer/verify/` 新文件，区分离屏、Cocoa、Windows 和真实设备，不改写上次验收。
