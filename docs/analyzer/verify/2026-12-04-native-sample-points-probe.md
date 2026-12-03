# 多采样率 MF4 采样点：T0 只读探针

日期：2026-12-04。对应 [Spec](../specs/2026-12-04-native-sample-points-and-cursor-readout-spec.md) §4.1、§7，[Plan](../plans/2026-12-04-native-sample-points-and-cursor-readout-plan.md) T0。基线 `main@8bf655d3`，未改产品代码。证据文件在 [2026-12-04-native-sample-points/](2026-12-04-native-sample-points/)。

## 1. NaN 与 symbol（pyqtgraph 0.14.0）

`PlotDataItem.setData(x, y, connect="finite", symbol="o")`，y（或 x）含 NaN 时：

- 不报警告，NaN 位置**不绘制**，也不画到原点。像素计数：全 NaN 的 y 为 0 个符号像素，只有一个有限点时为 45 个，和无数据时（0）一致。
- 内部 `ScatterPlotItem.data` 仍保留 NaN 行，`getData()` 会原样返回它们。测试断言「symbol 坐标等于原始记录」时要先过滤有限值。
- 例外：可见数据**全部**是 NaN 时，`ScatterPlotItem` 算 bounds 会发 `RuntimeWarning: All-NaN slice encountered`。

**T2 的结论**：不需要另给 `symbolBrush` 列表。切片里没有有限点时不设 symbol（即视为不进入点线模式）。

## 2. 包络稀疏路径

`signal/_envelope_cutils.py::positions_envelope` 在 `n_vis <= 2 * pixel_width` 时原样返回 `t[i0:i1], sig[i0:i1]`（`small_visible` 分支），佐证成立。但有两点说明 T2 绕开包络是必要的：

- 这条分支**不带 halo**：切片从 `searchsorted(x0, "left")` 到 `searchsorted(x1, "right")`，虚线到不了视野边缘。
- 渲染器传入的 `pixel_width` 是被交互预算、ink 限宽、子图密集降桶压过的桶数，不是屏幕宽度。预算压低后，同一窗口会落到降桶分支，出现 min/max 顶点。

## 3. 真机成本（Cocoa，dpr 2.0）

脚本：`scripts/probe_sample_points.py`（默认 `mode=direct`，直接在 PDI 上切 symbol 和虚线，产品层落地前即可用）。画布 1600×950，subplot，绘图区逻辑宽 1412–1426 px。每格：单帧 9 次取 p50；拖动 10 步、去掉前 2 步后取 p50/p95，所有记录都在视野内。原始数据：[t0-probe-cocoa.json](2026-12-04-native-sample-points/t0-probe-cocoa.json)。

| 通道 | 每通道点数 | 实线 帧 p50 | 实线 拖动 p50 / p95 | 点+虚线 帧 p50 | 点+虚线 拖动 p50 / p95 | 符号总数 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 250 | 2.2 | 5.4 / 6.2 | 2.5 | 7.0 / 7.9 | 250 |
| 1 | 1000 | 1.9 | 4.9 / 6.7 | 2.2 | 5.9 / 6.9 | 1000 |
| 1 | 2000 | 2.1 | 6.8 / 7.7 | 2.5 | 6.2 / 6.8 | 2000 |
| 8 | 250 | 3.2 | 9.2 / 10.4 | 4.8 | 12.9 / 14.1 | 2000 |
| 8 | 1000 | 4.8 | 11.5 / 12.3 | 6.2 | 15.4 / 16.4 | 8000 |
| 8 | 2000 | 6.4 | 15.4 / 15.9 | 8.1 | 18.7 / 19.5 | 16000 |
| 24 | 250 | 5.7 | 16.9 / 19.1 | 12.3 | 30.2 / 31.2 | 6000 |
| 24 | 1000 | 9.7 | 25.0 / 26.3 | 59.0 | 39.1 / 39.8 | 24000 |
| 24 | 2000 | 14.8 | 34.7 / 36.8 | 70.7 | 52.0 / 52.7 | 48000 |

单位 ms。

解读：

- 最坏格（24 × 2000 = 48k 个点）拖动 p95 为 52.7 ms，低于 `COCOA_LIMITS_MS["pan_frame_p95"] = 120 ms`。
- 实际可达的点数远小于表中上限：在 1412 px 宽的绘图区里，8 px 进入阈值意味着每通道最多约 176 个可见记录，24 通道合计约 4.2k 个点，落在「24 × 250」这一格以下（拖动 p95 ≈ 31 ms）。2000 点上限只有在绘图区宽于 16000 px 时才会先于间距条件生效，作为兜底保留。
- 主要增量来自圆点数量，和 Spec §7 引用的第三方单控件数据一致。

**结论**：确认 §4.1 的设计初值，**进入 `s >= 8 px` 且 `N_vis <= 2000`，退出 `s < 6 px` 或 `N_vis > 2000`**，作为标定值写回 Spec §4.1。

## 4. 视觉区分

- [r1-p250-points.png](2026-12-04-native-sample-points/r1-p250-points.png)：单通道约 6 px 间距（低于进入阈值）时，5 px 实心圆点已能逐个分辨；8 px 进入阈值留有余量。
- [companion-vs-points.png](2026-12-04-native-sample-points/companion-vs-points.png)：同色、同为虚线的原始曲线（带点）与滤波 companion（无点）叠在同一轴上，靠圆点可以区分哪条是记录。

**结论**：保持 DashLine，不改 DotLine。
