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
