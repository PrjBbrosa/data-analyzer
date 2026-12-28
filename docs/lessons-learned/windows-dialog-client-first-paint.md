---
id: windows-dialog-client-first-paint
status: active
owners: [codex]
keywords: [Windows, 闪白, 首帧, 白屏, FirstPaintDialog, DWMWA_CLOAK, tracelabDeferFirstFrame]
paths: [mf4_analyzer/ui_kit/native_window.py, mf4_analyzer/ui/drawers/channel_editor_drawer.py, mf4_analyzer/ui/dialogs/]
checks: []
tests: [tests/ui_kit/test_native_window.py]
---

# Windows 开窗闪白要检查最外层窗口的首次绘制

Trigger: Windows 打开面板先闪白，或增加带原生边框的对话框和工具窗口。

Past failure: 图表选项和批处理已有深色首帧保护，通道编辑仍会闪白。内嵌的 ChannelEditorDialog 在显示前已转成 Qt.Widget，真正显示的是 ChannelEditorDrawer。标题栏跟色和最终截图都正常时，客户区仍可能先露出白底。

Rule: 核对真正显示的顶层窗口。FirstPaintDialog 只能预填深色背景。明暗主题都需要在内容首绘后显示，普通对话框由原生窗口过滤器处理，图片标注这类独立 QWidget 用 tracelabDeferFirstFrame 显式接入。临时事件过滤器由 QWidget 持有，只挂在临时 QWindow 包装对象上会导致回收后无法解除隐藏。

Verification: 运行 tests/ui_kit/test_native_window.py 检查回收、快速重开和失败恢复。Windows 前台确认窗口最终可见、获得焦点且可关闭，再比较开窗前、过渡与稳定帧。延迟首绘的压力测试和正常打包版分开记录。采样间隔超过刷新周期时不能排除漏帧。
