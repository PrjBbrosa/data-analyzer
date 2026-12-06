# 2026-12-05 游标采样 Cocoa 验收

Cocoa，Qt 5，2×。TraceLab 主窗口通过实际导入入口打开两份生成文件。MF4 共轴参考每 1 s 一点，慢通道每 4 s 一点，中间有插值行。CSV 同样包含两种采样间隔，慢通道未采样的行留空。脚本确认两份文件的慢通道有效测量时轴均为 0、4、8…40 s。鼠标移动注入真实画布 viewport，A/B 点击和键盘使用 QTest。

| 布局与文件 | 竖线 / 快、慢通道空心圆 | 双游标 A / B | 键盘与平移 | 截图 |
| --- | --- | --- | --- | --- |
| 分屏 · MF4 | 5 s / (5, 35)、(4, 40) | 5 / 8 s，慢通道 ≈ 30 | 6 → 7 → 8 → 18 s，视窗 7.2–19.2 s | [悬停](../../../.state/cursor-sampling/subplot-m-hover.png) · [A/B](../../../.state/cursor-sampling/subplot-m-dual.png) · [步进](../../../.state/cursor-sampling/subplot-m-step.png) |
| 叠加 · MF4 | 5 s / (5, 35)、(4, 40) | 5 / 8 s，慢通道 ≈ 30 | 6 → 7 → 8 → 18 s，视窗 7.2–19.2 s | [悬停](../../../.state/cursor-sampling/overlay-m-hover.png) · [A/B](../../../.state/cursor-sampling/overlay-m-dual.png) · [步进](../../../.state/cursor-sampling/overlay-m-step.png) |
| 分屏 · CSV | 5 s / (5, 35)、(4, 40) | 5 / 8 s，慢通道 ≈ 30 | 6 → 7 → 8 → 18 s，视窗 7.2–19.2 s | [悬停](../../../.state/cursor-sampling/subplot-c-hover.png) · [A/B](../../../.state/cursor-sampling/subplot-c-dual.png) · [步进](../../../.state/cursor-sampling/subplot-c-step.png) |
| 叠加 · CSV | 5 s / (5, 35)、(4, 40) | 5 / 8 s，慢通道 ≈ 30 | 6 → 7 → 8 → 18 s，视窗 7.2–19.2 s | [悬停](../../../.state/cursor-sampling/overlay-c-hover.png) · [A/B](../../../.state/cursor-sampling/overlay-c-dual.png) · [步进](../../../.state/cursor-sampling/overlay-c-step.png) |

四组的单游标完整读数都核对慢通道值 40 与 Δt −1 s。双游标均只在 (5, 35)、(8, 32)、(8, 80) 画圆，慢通道差值悬浮说明为「端点插值」。播放了 `→ × 3、↑、→`，平移保留 12 s 窗宽、各子图联动。通道树获得焦点时，指针仍在图上，`↓` 把步长恢复为 1 点，树的当前项和游标 x 保持。脚本结果为 1 passed，用时 4.66 s。截图和脚本保存在本地 `.state/`，物理长按手感仍需人工确认。

复用[步进探针](2026-12-05-cursor-keyboard-probe.md)的同一 Cocoa 悬停脚本。24 通道叠加，每通道 150,000 点，统计 60 次非节流悬停。分发 p95 为 **1.92 ms**，旧结果 1.96 ms，计划上限 2.156 ms。含重绘 p95 为 23.61 ms，旧结果 23.49 ms。

[验收脚本](../../../.state/cursor-sampling/test_cocoa_cursor_acceptance.py) · [逐场景读数](../../../.state/cursor-sampling/cocoa-acceptance.json) · [悬停原始读数](../../../.state/cursor-sampling/hover-after.json)

## 吸附半径与 Option/Alt（2026-12-05 snap-radius plan T3）

依据 [吸附半径 plan](../plans/2026-12-05-cursor-sample-snap-radius-plan.md)。环境：Cocoa，Qt 5，设备像素比 2.0，R = 8 px。启动 TraceLab 主窗口，经实际导入入口打开一份 CSV：`cfast` 每 1 s 一个点，`cslow` 每 4 s 一个点，其余行留空。可视范围设为 0–36 s，此时 `cslow` 相邻两点在屏幕上相距约 78 px。鼠标事件直接注入画布 viewport；Option 和 P 通过 QTest 发送，经由应用级按键过滤器。

| 检查 | 结果 |
| --- | --- |
| 阶梯扫描：指针每次移动 2 px，从 20 s 扫到 24 s；分屏、叠加 × 单游标、双游标悬停 | 不按修饰键：两端各有 9 步吸到 20 或 24，其余各步竖线都在指针处。按住 Option：没有一步被吸附。判断依据是指针与采样点在 scene 中的浮点距离，以 R 为界 |
| 双游标点击 | 在两点之间点 A，A 落在指针处；在离 20 s 5 px 处点 B，吸到 20；按住 Option 在同一位置点击，A 落在指针处 |
| Option 按下后松开，再按 P | 指针停在离 20 s 4 px 处，竖线先吸到 20。按下 Option，竖线移到 20.2159 s（分屏）/ 20.1928 s（叠加）；松开后竖线不动；按 P 生成的 Pin 的 x 与这个位置相同。之后指针移开超过 4 px，恢复吸附 |
| 读数 | 竖线停在两点之间时，各通道读最近的测量点，空心圆画在 20 s 上，完整模式显示 Δt −215.9 ms，见截图 |
| 悬停热路径（24 通道 × 15 万点，60 次悬停的分发 p95） | 同一时段交替测量：base 1.85 / 1.91 ms，改动后 1.91 / 1.96 ms。上限 2.156 ms，两次都在上限内 |
| Windows 上的 Alt | **未验证**，本机为 macOS。已列入 Windows 打包验收：单按 Alt 不应激活任何菜单；按住 Alt 悬停时不应吸附 |

[验收脚本](../../../.state/cursor-snap-radius/test_cocoa_snap_radius.py) · [逐步读数](../../../.state/cursor-snap-radius/cocoa-acceptance.json) · [分屏阶梯图](../../../.state/cursor-snap-radius/subplot-staircase.svg) · [叠加阶梯图](../../../.state/cursor-snap-radius/overlay-staircase.svg) · [Option 自由停放截图](../../../.state/cursor-snap-radius/subplot-option-free.png) · [双游标截图](../../../.state/cursor-snap-radius/subplot-dual-gap.png) · 悬停读数 `.state/cursor-snap-radius/hover-{base,after}-{1,2}.json`

## 2026-12-06 · 时域游标来源与采样点偏好

Cocoa 实际控件，Qt 5，设备像素比 2。用真实 BLF、DBC 和 MF4 文件，经适配器和主窗口绘图数据构建进入 ChartStack。使用 QTest 向 viewport 发送鼠标移动和方向键事件。

| 检查 | 结果 |
| --- | --- |
| CAN 首帧前、两帧之间、精确帧上 | 0.02009 s 显示端点保持，0.24983 s 显示保持值，两处均为 0 个圆。0.375 s 精确命中，显示 1 个圆 |
| 共轴 MF4 慢通道和低通伴随 | 慢通道 10 ms 处读 0 ms 的实测值，低通行显示「计算值」，圆只出现在原曲线 |
| 原生 MF4 裁剪到 0.25–0.75 s | 在末点按三次方向键，游标保持 0.75 s |
| 左右窗格横轴对调并切换焦点 | 圆圈开关和 Option 提示跟随当前窗格 |
| 恢复旧采样点偏好 | 从旧值关闭启动，浮层开启后原生 MF4 进入点绘制。浮层为 292 × 258 逻辑像素 |
| 24 通道 × 15 万点悬停 | 分发 p95 2.049 ms，较上次 1.963 ms 增加 4.4%，低于 10% 上限。含重绘的 p95 为 24.924 ms |
| BLF 首次计算来源 | 合成错位时钟的 150,000 行参考轴和 37,500 条原始记录，30 次冷计算中位 0.394 ms。来源数组 300,000 字节，在绘图数据构建阶段缓存，悬停读取缓存 |

[探针](../../../.state/time-cursor-followup/cocoa.py) · [读数](../../../.state/time-cursor-followup/cocoa.json) · [悬停耗时](../../../.state/time-cursor-followup/hover.json) · [CAN 命中](../../../.state/time-cursor-followup/can-frame.png) · [滤波读数](../../../.state/time-cursor-followup/computed.png) · [浮层](../../../.state/time-cursor-followup/native-points-settings.png) · [分屏 Custom X](../../../.state/time-cursor-followup/split-custom-x.png)
