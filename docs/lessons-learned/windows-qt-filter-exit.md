---
id: windows-qt-filter-exit
status: active
owners: [codex]
keywords: [Windows, SIP, pyqtgraph, QMenu, QProxyStyle, styleHint, eventFilter, aboutToQuit, 退出崩溃]
paths: [mf4_analyzer/ui_kit/application_events.py, mf4_analyzer/app.py]
checks: [windows-foreground-exit, frozen-lite]
tests: [tests/ui_kit/test_application_events.py, tests/ui/test_popup_shutdown_subprocess.py]
---

# Windows 应用级事件过滤器要在退出清理前卸载

Trigger: 调整 Windows 全局事件分发、退出顺序或调查关闭时的 0xc0000005。

Past failure: 空窗主窗口销毁后，pyqtgraph 的菜单仍在。SIP 退出遍历期间菜单销毁触发应用级过滤器，进入 Python 时新建包装对象，偶发包装表重排，旧遍历指针失效。同一机制可能表现为 SIP 或 Qt5Core 崩溃。

后续复现中，全局过滤器已卸载，完整应用中无父菜单的子控件销毁仍触发 Python 代理样式的 styleHint。省略应用样式的最小探针会漏掉这条路径。

Rule: 在应用确认退出时卸载全局过滤器。清空监听者或在 eventFilter 内提前返回仍会进入 Python。同时在 Windows 的 aboutToQuit 中对 Python 持有的无父菜单调用 deleteLater，让事件循环处理销毁。不要在可取消的 closeEvent 中提前拆除。先区分主窗关闭、事件循环返回和解释器清理阶段，单看故障 DLL 无法定因。

Verification: 运行所列子进程测试，确认事件循环结束后销毁菜单不会再进入分发器。再使用真实应用样式和 PlotItem 菜单验证销毁时机。用同版本 Windows 源码和重打包程序实拖空窗，检查单、双进程的退出码及异常事件。保留无拖动对照。不要把一次正常关闭当成偶发故障已消失的证据。
