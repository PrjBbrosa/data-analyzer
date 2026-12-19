# 五区并排 View 切换验证记录

2026-12-20 · [规格](../specs/2026-12-20-side-by-side-section-switch-spec.md) · [实施计划](../plans/2026-12-20-side-by-side-section-switch-plan.md)

**结论为部分完成。** 五区改为整页提交，旧版两个转场缺陷在 Windows 11 虚拟机的源码复测中未再触发。正常保留画布时不重复建图。仍有首轮 FFT 和 FRF 长绘制。缺少独立 Windows 电脑的本地 Full/Lite、逐刷新画面和输入回执，P0 同帧、P1 耗时、P2 可操作和退出均未取得正式通过结论。

## 1. 改动和证据边界

- 基线取 `79742524` 加当时工作区已有的工具栏等改动，隔离到临时目录。集成期间 HEAD 更新到 `5c71da37`，另有独立的时域 View 容量等改动。工作区未冻结，前后数字仅供故障定位。没有改动用户工程。
- [布局预检](../../../mf4_analyzer/ui/main_window/_analysis_mixin.py#L277) 检查来源、目标、未挂载伙伴和内部窗格。多窗格走 [公共更新保护](../../../mf4_analyzer/ui/chart_stack/section_display.py)，单栏保留轻动效。先开放绘制和输入，再等待自然画布绘制以分批释放画质。300 ms 保护仅限制画质等待。新导航取消前次持有。
- 时域以当前 View 对象和画布共同核对，版本不明、延迟加载、记录曲线等走保守恢复。分析区按每个窗格当前获准的结果恢复。重点覆盖只变一边、同键替换、共享结果、未提交色阶、手动范围、切片、FRF 部分输出和旧任务。已挂载且绑定完整的对比页只投影最终焦点，仍恢复双方结果。
- 未新开后台线程。实测无变化返回的分析提交为零，最高开销在 GUI 绘制和控件投影。未改信号算法、画质门槛或工程格式。线程不能替代 GUI 线程提交。数据变动的重型路径仍需单独测量。

## 2. Windows 11 虚拟机源码诊断

Parallels 当前用户桌面，共享目录，Python 3.12，Qt Windows 平台，窗口 1536×824，DPR 2。通过真实工具栏按钮的 `click()` 触发。按单调时钟从调用前开始，取两张主画布各自首次有图的自然 GraphicsView paint 结束时间中的较晚值。心跳列为相应观察窗口内 Qt 心跳的最大间隔。所有耗时单位为 ms。没有外部呈现帧 ID，没有物理输入。列值不可作屏幕同步差、P95、WM_NULL 或首个手势成绩。

### 2.1 W0 同一故障探针的开发期改前与改后样本

| 目标 | 改前双栏绘制结束 | 改前遮罩结束 | 改后双栏绘制结束 | 改后遮罩 |
|---|---|---|---|---|
| 并排时域 | 211.6 / 235.3 / 230.9 | 1112.8 / 1138.5 / 1139.2，均为 target-paint-timeout | 127.5 / 132.1 / 145.6 | 0 次启动 |
| 并排 FFT | 256.9 / 268.9 / 235.7 | 559.4 / 436.2 / 429.8，遮罩仅 471 宽，图表 944 宽 | 121.2 / 111.9 / 125.5 | 0 次启动 |

本地证据在 `.state/side-by-side-switch/`。改前为 `baseline/.state/probe/win-a-*`，改后阶段样本为 `win-b-*`。两组各含 timeA、timeB、timeA2 和 fftA、fftB、fftC。抽查 `fftA-mid.png`，改前左栏为三个时域子图，右栏已是频谱。改后采样时两栏均为频谱和预览。只证明抓到的画面。此轮改后数据早于最终画质调度与投影去重，采用隐藏后销毁窗口，不计作退出验收。

### 2.2 W1 全并排，A1 焦点

`w1-confirm.json` 含两轮各 20 个方向，单次观察 650 ms，慢绘制会使实际窗口变长。进程正常退出。每个方向逐栏核对有图、可见、焦点及两侧不同 View ID，80 个窗格均有有效绘制。受监测的分析提交、清图、曲线或矩阵重建及转场启动均为 0。该计数不覆盖全部底层数据访问，也不验证每个屏幕像素。

| 方向 | 第一轮双栏绘制 | 第一轮心跳 | 第二轮双栏绘制 | 第二轮心跳 |
|---|---:|---:|---:|---:|
| time → fft | 137.2 | 920.9 | 124.5 | 53.8 |
| fft → time | 148.6 | 107.0 | 163.8 | 99.7 |
| time → fft_time | 126.4 | 130.1 | 124.0 | 122.5 |
| fft_time → time | 176.9 | 100.3 | 166.1 | 94.6 |
| time → order | 148.3 | 112.4 | 145.8 | 107.8 |
| order → time | 186.4 | 116.5 | 178.7 | 88.6 |
| time → frf | 141.8 | 246.9 | 164.9 | 251.9 |
| frf → fft | 142.3 | 69.6 | 135.4 | 66.4 |
| fft → fft_time | 123.6 | 127.1 | 126.1 | 119.2 |
| fft_time → fft | 114.4 | 50.3 | 133.1 | 62.8 |
| fft → order | 148.4 | 106.6 | 145.3 | 108.8 |
| order → fft | 139.4 | 72.3 | 139.0 | 69.7 |
| fft → frf | 157.7 | 247.4 | 136.9 | 246.5 |
| frf → fft_time | 117.4 | 117.4 | 124.5 | 118.7 |
| fft_time → order | 138.5 | 102.0 | 141.2 | 104.5 |
| order → fft_time | 123.1 | 125.0 | 128.5 | 124.2 |
| fft_time → frf | 160.1 | 254.0 | 142.3 | 249.3 |
| frf → order | 140.8 | 103.1 | 141.7 | 105.3 |
| order → frf | 159.4 | 249.9 | 174.5 | 258.6 |
| frf → time | 141.7 | 87.9 | 168.8 | 97.9 |

首次时域 → FFT 的 B1 在 197.52～1106.81 ms 进行 AA 绘制，单次占用 909.29 ms，期间心跳间隔达 920.86 ms。对同一画面与几何延续原有测量后，第二轮四次进入 FFT 最大心跳间隔 69.70 ms。早期未延续测量的开发样本第二轮曾达约 899 ms。首轮尖峰仍在，第二轮 FRF 也有 258.63 ms。按四个来源汇总的第二轮双栏绘制中位数在 125～167 ms。该组数据不足以承诺 100 ms 目标。

### 2.3 W0 与 W1B，单栏返回并排，B1 焦点

每场景独立启动，单次观察 700 ms。W0 和返回时域取 `vm-normal-<场景>.json`，使用 Qt 退出事件循环。时域进入四个分析区取最后修复提示条后的 `vm-hint-W1B-analysis.json`。四个场景对应进程退出码均为 0。其他场景未在该提示条改动后重跑。各方向仅一次，单列副栏回归。

| 组 | 方向 | 双栏绘制 | 心跳 |
|---|---|---:|---:|
| W0 | fft → time | 123.9 | 279.4 |
| W0 | time → fft | 93.9 | 131.8 |
| W1B | fft → time | 164.0 | 118.3 |
| W1B | fft_time → time | 194.0 | 107.1 |
| W1B | order → time | 160.1 | 95.3 |
| W1B | frf → time | 258.7 | 152.2 |
| W1B | time → fft | 139.2 | 657.0 |
| W1B | time → fft_time | 139.2 | 122.8 |
| W1B | time → order | 146.5 | 109.7 |
| W1B | time → frf | 169.4 | 253.9 |

## 3. 回归与异常

- 红测覆盖并排误入动效、时域重复绘图、频谱与热图复用、频响状态、持有画质期间的空闲升级、FFT 重复获得首帧宽限。四个分析区的 B 焦点投影用例改前均记录 A 再 B，修复后只记录 B。
- macOS Qt offscreen 分阶段记录为 `integration.log` 251 passed, 1 skipped，`bounds.log` 56 passed, 1 skipped，`final-focus.log` 307 passed, 1 skipped。投影去重与画质修改后运行 `last.log`，219 passed。提示条修复后运行 `hint-green.log`，67 passed，覆盖并排切换、快捷帮助、比较页交互、状态归属和信号检查。各轮范围重叠，不累加。Windows 工具与共用测量测试 `tools-final.log` 53 passed。既有热图复制测试的两个失败在改前亦可复现，补齐了测试替身的 MIME 接口。未修改剪贴板产品逻辑。
- 非交互桌面、虚拟机暂停中断及未正常退出轮次均不计为通过。早期探针未等待导入进程排空。另一次 `vm-confirm` 的 W1B-time 在写出 closed 后子进程仍返回 3221225477（0xC0000005）。独立诊断 `vm-gc` 两个 W1B 进程均返回 0，其中有一次导入预热清理 stderr.log 报 WinError 32。未证实与本次改动的因果关系。探针已改用与应用一致的 aboutToQuit 和 deleteLater，检查 Qt 退出码、窗口销毁、导入状态和外部进程返回值。没有通过强制结束规避退出检查。
- 使用事件循环关闭时，`vm-normal` 的 W1B-analysis 及其独立复测 `vm-analysis-only` 超过 15 s 后触发探针保护。独立复测窗口已隐藏且导入已结束，Qt 退出码为 1。这两次失败均不计入有效样本。
- `vm-exit.log` 显示拆除比较页使三个已离开分区的 `chartHintBar` 变成可见顶层窗口。离屏测试 `test_teardown_never_shows_an_inactive_hint_as_a_window` 改前失败。现在非当前提示条由隐藏容器托管。复测 `vm-hint.log` 在导入排空后的第二次关闭只见主窗口，随后收到 lastWindowClosed 和 aboutToQuit，窗口已销毁，Qt 与进程退出码均为 0。确认了超时原因，未能据此归因此前的访问冲突。
- macOS Cocoa 前台单次 W0-fft，B1 焦点，DPR 2，双栏首次绘制结束约 69 ms，心跳最大间隔约 48 ms，窗口销毁，Qt 与进程退出码均为 0。数据见 `cocoa.json`，仅为功能复核。
- 保留 W2 四窗和大工程、W3 现场打断和 DPI 切换、W4 长循环及资源增长、首个操作及真实输入延迟、Full/Lite 正式对照、独占 Cocoa 基准的缺口。没有运行全量测试。不得将本记录作为发布验收。

## 4. 复建

从仓库根目录使用项目解释器和新进程。在 Windows 将 python 替换为对应环境的解释器，先创建输出父目录。源码探针使用隔离设置与临时合成工程，显式计算两侧。正式冻结包另用 [外部驱动](../../../tools/measure_windows_side_by_side.py) 的 run 和 report 命令，按实际窗口校准物理区域。现有外部驱动仅覆盖等宽 1+1 的诊断，四窗、刷新覆盖与 Qt 回执须另取证。

```bash
python -m scripts.probe_side_by_side_switch --scene W1 --focus A1 --reps 2 --settle-ms 650 --out w1.json
for scene in W0-time W0-fft W1B-time W1B-analysis
do
  python -m scripts.probe_side_by_side_switch --scene "$scene" --focus B1 --settle-ms 700 --out "$scene.json" || exit 1
done
python -m tools.side_switch_scene new-probe-directory
```

聚焦复测入口如下，需同时保留原有页面切换、状态归属和画质边界检查。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. \
  .venv/bin/python -m pytest -q tests/ui/test_side_by_side_section_switch.py \
  tests/ui/test_comparison_section_reveal.py tests/ui/test_frf_section_reveal.py \
  tests/ui/test_discrete_quality_hold.py tests/test_side_switch_windows.py
```
