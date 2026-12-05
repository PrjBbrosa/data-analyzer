# MF4 时域滤波时钟准入：验收记录

日期：2026-12-05。分支：`fix/mf4-filter-clock-admission`。配套 [Plan](../plans/2026-12-05-mf4-time-filter-clock-admission-plan.md)。截图与 `report.json` 在 [`2026-12-05-mf4-time-filter-clock/`](2026-12-05-mf4-time-filter-clock/)。

## 1. testdoc 上的准入结果（T0/T1）

命令：`TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_time_filter_clock.py testdoc`

| 文件族 | 个数 | 修复前 | 修复后 | 滤波 Fs |
| --- | ---: | --- | --- | --- |
| P166 / LowFri / yaundi（100 Hz） | 17 | 全拒 | `ready/jittered` | 99.998～100.009 Hz |
| locktolock 等（4 kHz） | 10 | 全拒 | `ready/jittered` | 3999.99～4000.03 Hz |
| W04 / V19dcm2（XCP 500 Hz） | 5 | 全拒 | `ready/jittered` | 499.98～500.00 Hz |
| 10.4-*（漂移 155～876 周期） | 4 | 全拒 | `rejected/rate_drift`，后改为 `ready/jittered`（见下） | 287.76～396.47 Hz |

`2.W04` 的文件 Fs（中位估计）当时仍显示 513.3 Hz。滤波改用平均采样率 499.98 Hz。文件 Fs 本身的偏差是 Plan T4 的范围。

**同日更新**：用户裁决时间戳波动是记录误差，`rate_drift` 拒绝已取消，`10.4-*` 四个文件现在都是 `ready/jittered`；文件 Fs 也已改为平均采样率（`2.W04` 显示 500.0 Hz）。见 [采样率估计验收记录](2026-12-05-sampling-rate-estimate.md)。

## 2. Cocoa 真机（T2）

命令：`TMPDIR=/tmp PYTHONPATH=. .venv/bin/python scripts/probe_time_filter_clock_cocoa.py docs/analyzer/verify/2026-12-05-mf4-time-filter-clock testdoc/mf4/2.W04_360_1s_rt_11201724.mf4 testdoc/scu3/10.4-Spd200degs-1.MF4`

平台为 `cocoa`，用 `screencapture` 截取屏幕上的窗口。参数与用户报告的截图一致：高通、100 Hz、4 阶。

| 截图 | 结论 |
| --- | --- |
| `1-2.W04_360_1s_rt_11201724.png` | 画出了滤波曲线，没有「未绘制」药丸。底部 toast 显示「时间戳抖动 0.41–8 ms，已按平均采样率 499.98 Hz 逐样本滤波」 |
| `1-2.W04_…-zoom-100s.png` | 100～101 s 窗口内，原始扭矩在 −3 Nm 附近，高通虚线在 0 附近，两条线能区分。100.85 s 之后两条线都变直，这是数据本身的样子：原始值在该段的标准差为 0 |
| `2-10.4-Spd200degs-1.png` | **已被取代**。当时没有画滤波曲线，显示「已绘制 1/2 · 1 条未绘制」药丸，原因是「采样间隔不稳定（相对等间隔累计偏差 876 个周期，上限 16）」。这条拒绝已取消，现在会画出滤波曲线；新截图待屏幕可用时重拍，见 [采样率估计验收记录](2026-12-05-sampling-rate-estimate.md) §3 |

## 3. 实施与 Plan 的偏差

- **披露改用 toast**。Plan §3.2 原写「没有信息级条目就在状态栏提示」。`SurfaceStatusBar` 按设计不绘制 `showMessage` 文本，只保留逻辑值，所以状态栏提示用户看不到。实际做法：
  - 信息级 toast 只在用户点「绘图」时弹出一次（`user_initiated`），切换 View 或实时重绘不弹；
  - 状态栏的逻辑消息仍写入全文，供测试和脚本读取。
- **原生多采样率路径保持拒绝**（T2 的决定）。原生轴的 Fs 只来自声明值或严格等间隔的时间戳（原生收尾合同），抖动时钟的 `fs_hz` 为 `None`。拒绝原因改成可操作的提示：关闭「多采样率（仅 MF4）」后重新打开文件。
- 截图脚本最初用 `QWidget.grab()`，半透明面板被画成了黑块，已改为 `screencapture`。

## 4. 聚焦测试（工作区态，offscreen）

- 选测器为 `window.py` 和 `analysis_signal_prepare.py` 选出的 owner，加上状态所有权棘轮和 lambda 棘轮：276 passed、1 failed。
- 失败的是 `tests/ui/test_frf_main_window.py::test_frf_completion_publishes_resident_effective_facts_and_warnings`。它在基线 `0362137a3` 上同样失败（`FrfParams` 不接受 `align_then_compute` 参数），与本改动无关。
