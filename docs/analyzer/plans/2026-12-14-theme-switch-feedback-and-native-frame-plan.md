# 主题切换进度提示与原生窗口外框跟随主题

2026-12-14 · 起点 `4cd17ce3` · 前置：[主题热切换 plan](2026-12-14-theme-hot-switch-plan.md)、[石墨 spec](../specs/2026-12-13-graphite-dark-theme-spec.md)

**一句话**　点主题切换后，盖层中央显示「正在切换到石墨外观…」卡片和进度条、鼠标变成等待光标；石墨下 Windows 的主窗口和所有对话框标题栏、窗口边线跟着变暗，macOS 的原生外框跟软件主题走、不再跟系统走。

## 1. 现状与根因

**切换「卡住」**
- 切换是 GUI 线程上的一次同步事务。用户日志实测 1254 / 1285 ms，H8 标准场景中位 1.66 s。
- 事务开始前盖一张旧主题截图（`_ThemeVeil`）防闪屏，事务期间事件循环阻塞，画面完全静止，按钮连按下态都没有，用户只看到「点了没反应」。
- 耗时构成：`app.setStyleSheet` 一次调用约 1.37 s（H0 实测，约 80%），Qt 在里面全量 repolish，不可分割；其余约 0.3 s 是 `refresh_theme` 遍历。
- 因此不能用 QTimer / QMovie 做动画（不会动），也不能 `processEvents`（会放进用户输入，重入风险，View 切换重入 bug 的教训）。

**原生外框不变暗**（用户截图：Windows 主窗口标题栏、「移除最后的数据来源」对话框标题栏都是白色）
- 标题栏和窗口边线由操作系统画，不归 QSS 管。代码里没有任何地方设置原生外框外观（唯一的 NSAppearance 是启动 splash 强制 Aqua）。
- Windows：Qt 5.15 不跟深色模式，标题栏永远浅色，必须逐窗口调用 `DwmSetWindowAttribute`。
- macOS：外框跟系统深浅色走，不跟软件主题。系统浅色时石墨的标题栏是白的，系统深色时 Precision Light 的标题栏是黑的。
- 所有 QDialog（17 个子类）、静态 QMessageBox、Cockpit 窗口都是原生外框，同一根因。

## 2. 决策

**D1　进度在盖层上画，阶段驱动 + 心跳重绘。**
- 盖层改为自绘 QWidget：旧帧 + 居中卡片（标题、进度条）。卡片颜色在盖层创建时从旧主题快照，事务中途换色不影响它。
- `switch_theme(app, name, *, progress=None)`：准备完成报 0.08；`setStyleSheet` 期间在约 200 个抽样控件上装只读事件过滤器做心跳（Qt 在 repolish 中给每个控件同步派发事件；不用应用级过滤器，见 §4 的开销实测），按 ≥ 50 ms 节流报告进度，进度按「上次本阶段耗时」做渐近估计，封顶 0.85；控件遍历阶段按 i / n 精确报告 0.85 → 1.0。
- 心跳只重绘盖层上的卡片区域（盖层不透明且覆盖整窗，底下控件被裁掉不画），不处理任何输入事件。macOS 层合成需要提交 CATransaction 才上屏，重绘后显式 flush。
- 回调异常：记日志并停止后续进度报告，不让异常穿过 Qt 虚函数（PyQt 会 qFatal）。切换事务本身不受影响。
- 同时 `QApplication.setOverrideCursor(Qt.WaitCursor)`，finally 恢复。

**D2　原生外框由主题声明、一个模块施加。**
- 主题模块新增标量 `NATIVE_FRAME`：Precision Light `{"dark": False}`（颜色全部用系统默认），石墨 `{"dark": True, "caption": 窗口底色, "text": 正文色, "border": 分隔线色}`。`active.native_frame()` 访问器；`NATIVE_FRAME` 加入 `test_theme_live_binding.py` 的标量禁令（收紧，不是放宽）。
- 新模块 `ui_kit/native_window.py`：
  - Windows：`DWMWA_USE_IMMERSIVE_DARK_MODE`（20，失败回退旧编号 19，覆盖 Win10 1809+）；Win11 再设 `DWMWA_CAPTION_COLOR` / `TEXT_COLOR` / `BORDER_COLOR`（35/36/34，浅色主题写 SDK 的 `DWMWA_COLOR_DEFAULT` 哨兵复位，代码里叫 `DWM_USE_SYSTEM_DEFAULT`），Win10 上这三项失败属正常、不报错。已显示的窗口补 `SetWindowPos(SWP_FRAMECHANGED)` 只重画非客户区（不用 `RedrawWindow`，它会连带让客户区收到 WM_PAINT）。
  - Windows 新窗口：应用级过滤器在顶层窗口 `QEvent.Show` 时施加（Qt 在 show_sys 之前派发 Show，原生窗口出现前就已改好，不闪白）；按主题 epoch 去重。只处理有原生外框的顶层窗口（排除 Frameless / Popup / ToolTip / SplashScreen）。
  - macOS：`NSApp.appearance = DarkAqua / Aqua`，一处设置覆盖所有窗口和系统文件对话框。
  - 其他平台（offscreen 测试、Linux）：no-op。
- 施加时机：`load_stylesheet`（启动）和 `switch_theme`（热切换，在 `setStyleSheet` 前）。2026-12-15 修订：热切换改在样式表和控件钩子之后施加；Windows 上标题栏立即生效，原顺序会让它比界面内容早变约两秒（Windows 实测）。
- 已知不可控：Windows 原生文件选择对话框由系统画，跟系统深浅色设置走。

## 3. 任务

每个任务开始和结束记 HEAD 与脏文件范围；只 stage 自己的文件。

### N1　原生外框
- `themes/precision_light.py` / `graphite.py` 加 `NATIVE_FRAME`；`active.py` 加 `native_frame()`。
- 新建 `ui_kit/native_window.py`；`stylesheet.load_stylesheet` 安装，`theme_runtime.switch_theme` 施加。
- 测试 `tests/ui_kit/test_native_window.py`：注入假 dwmapi/user32 验证属性编号、COLORREF 字节序、19 回退、浅色复位、Show 过滤器只处理原生外框顶层窗口且按 epoch 去重、offscreen no-op。
- 真机：macOS 读回 `NSApp.effectiveAppearance` 和主窗口/对话框的 effectiveAppearance（两个方向，且系统深浅色两种情况）。
- Windows 探针 `scripts/probe_native_frame.py`：在 Windows 上建主窗口 + 一个对话框，两个主题各截标题栏条带，计算平均亮度，输出 JSON 判定。本机没有 Windows 环境，Windows 结论标 **UNVERIFIED**，交用户运行探针。

### N2　切换进度
- `theme_runtime.switch_theme` 增加 `progress` 参数与心跳过滤器；记录各阶段耗时供下次估计；诊断日志增加阶段耗时。
- `theme_toggle._ThemeVeil` 改自绘：旧帧 + 卡片；`set_progress()` 立即重绘并上屏；等待光标。
- 测试：`progress` 单调不减、首值 ≤ 0.1、末值 1.0、`setStyleSheet` 阶段有中间值；回调抛异常时切换仍完成且有日志；盖层卡片文案随目标主题；按钮点击期间有等待光标、结束后恢复。
- 真机（Cocoa）：脚本化切换过程中截屏，确认卡片和中间进度真的上屏（不是事务结束才出现）。

### 验证范围
- owner：`tests/ui_kit/test_native_window.py`、`tests/ui_kit/test_theme_hot_switch.py`、`tests/ui/test_appearance_settings.py`、`tests/ui/test_toolbar.py`、`tests/ui_kit/test_theme_registry.py`、`tests/ui_kit/test_theme_live_binding.py`、`tests/ui/test_theme_refresh.py`。
- 护栏：`tests/ui/test_import_boundaries.py`、`tests/test_startup_import_boundary.py`、`tests/test_native_import_boundaries.py`、`tests/ui/test_python_color_literal_ratchet.py`、`tests/test_test_gate_selection.py`。
- 不跑全量：不跨边界，非发版验收。

## 4. 执行记录

起止 HEAD 都是 `4cd17ce3`，没有提交。工作区里另有未跟踪的 `CSER TTR/`，不是本任务的文件，没有动。

**改动**
- N1：`themes/precision_light.py` / `graphite.py` 新增 `NATIVE_FRAME`；`active.native_frame()`；新模块 `ui_kit/native_window.py`；`load_stylesheet` 调 `install_native_frame`，`switch_theme` 在 `setStyleSheet` 前调 `apply_native_frame`。`test_theme_live_binding.py` 的标量禁令加入 `NATIVE_FRAME`（收紧）。
- N2：`switch_theme(..., progress=)`、`_SheetHeartbeat`（抽样控件）、阶段耗时写进诊断日志；`_ThemeVeil` 改为自绘旧帧加卡片，只重画卡片区域；按钮点击期间显示等待光标。
- 计划外但同源：`setStyleSheet` 期间持有 `app.allWidgets()` 列表（见下面的实测）。新增 lessons `qt-hold-wrappers-across-bulk-repolish`、`theme-native-frame-is-os-owned`。使用说明与用户指南的「外观」说明、v8.5.1 更新记录同步。

**Cocoa 实测**（主窗口 1260×810、无数据，系统深色；脚本在会话 scratchpad，结论如下）
- 原生外观探针 `scripts/probe_native_frame.py`（`.state/native-frame/cocoa-1/`）：石墨下 NSApp、主窗口、对话框都是 `DarkAqua`，Precision Light 下都是 `Aqua`，往返两轮全部通过。改动前读回的是：系统深色时两个主题都是 `DarkAqua`。
- 进度：每次切换约 26 次报告，其中约 21 次落在 `setStyleSheet` 内部，相邻报告最长间隔 52–118 ms，盖层每次报告都重画一次。
- 开销拆分（各 5–12 次取中位数）：
  - 第一版用应用级心跳：带进度 1870 ms，不带进度 1729 ms，空回调也要多 +88 ms。原因是应用级 Python 过滤器每个事件都要跨一次 PyQt。
  - 第一版每次重画整窗截图，开销更大；改成只重画卡片区域。
  - 查开销时发现：持有 `app.allWidgets()` 后切换从 1720 降到 1264 ms；关掉 GC 做对照无差别（1733 / 1279）。原因是 repolish 期间每个发往纯 C++ 控件的事件，sip 都要为应用级 Python 过滤器临时建一个包装对象再销毁。
  - 最终：不带进度 1326 ms，带进度（心跳 + 卡片重画 + CA flush）1302 ms，差值在噪声内。和改动前的 1720 ms 相比，整次切换快了约 24%。spec §4 的 ≤ 1900 ms 门槛不变。

**测试**（offscreen，工作区态）：owner 加护栏共 216 条，最后一轮全部通过，覆盖 `test_native_window`、`test_theme_switch_progress`、`test_theme_hot_switch`（新增进度和光标断言）、`test_appearance_settings`、`test_toolbar`、`test_theme_registry`、`test_theme_live_binding`、`test_theme_refresh`、`test_menu_button*`、`test_import_boundaries`、`test_startup_import_boundary`、`test_native_import_boundaries`、`test_python_color_literal_ratchet`、`test_test_gate_selection`、`test_app_palette`、`test_no_lambda_signal_connections`、`test_stylesheet_parses`、`test_qss_theme`、`test_help_content`、`test_lessons_scripts`。没跑全量（理由见 §3）。

**UNVERIFIED**
- Windows 全部：本机没有 Windows 环境。DWM 调用只用注入的假 API 验证了属性编号、字节序、19 号回退和浅色复位。需要在 Windows 上运行 `python scripts/probe_native_frame.py --out <目录>`（判标题栏亮度 < 0.30），并人工看一眼切换时进度卡片是否出现。Win10 上已显示的窗口切换后标题栏是否立刻重画（只用了 `SWP_FRAMECHANGED`），尤其需要确认。
- Cocoa 上「卡片在阻塞期间真的上屏」：本会话经远程控制运行，无法授权截屏，只证明了重画确实同步发生、CA 事务确实已提交。Windows 的 Qt 后备存储是同步 GDI 刷新，机制上不依赖 CA。
