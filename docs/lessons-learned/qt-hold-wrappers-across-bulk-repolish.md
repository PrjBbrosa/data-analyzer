---
id: qt-hold-wrappers-across-bulk-repolish
status: active
owners: [codex, claude]
keywords: [setStyleSheet, repolish, sip, wrapper, eventFilter, theme switch, 主题切换, 卡顿]
paths: [mf4_analyzer/ui_kit/theme_runtime.py]
checks:
  - "rg -n 'widgets = app.allWidgets\\(\\)' mf4_analyzer/ui_kit/theme_runtime.py"
tests: [tests/ui_kit/test_theme_hot_switch.py]
---

# 整窗 repolish 期间先持有所有控件的 Python 包装对象

Trigger: 对整个应用调用 `app.setStyleSheet` / `app.setPalette` / `app.setStyle`，或任何让 Qt
同步给大量控件发事件的操作，且应用里装着 Python 事件过滤器（下拉框外壳、玻璃 tooltip、
消息框按钮角色、原生外框等都是应用级过滤器）；或主题切换、全局样式变更「莫名慢」。

Past failure: 2026-12-14 主题热切换在 Cocoa 上约 1720 ms，H0 把其中约 1370 ms 记成
「Qt repolish 的下界」。其实 repolish 期间 Qt 给每个控件同步发事件，Python 过滤器每收到
一个发往纯 C++ 控件（没有存活包装对象）的事件，sip 就新建一个包装、调用结束再销毁。几万个
事件下来约 450 ms。调用前 `widgets = app.allWidgets()` 持有列表后降到约 1265 ms；关 GC
对照没有差别，说明不是 GC。

Rule: 对整个应用做 repolish 类调用时，调用期间持有 `app.allWidgets()` 返回的列表，结束后
释放。别把 Python 过滤器开销当成 Qt 的固有成本写进基线。需要在这类调用内部拿控制权时
（例如进度心跳），只在抽样控件上装过滤器，不装应用级过滤器。

Verification: 上面的 `rg` 检查；Cocoa 真机 A/B：同一窗口交替用「持有」和「不持有」各切换
若干次，取中位数比较（脚本见 `docs/analyzer/plans/2026-12-14-theme-switch-feedback-and-native-frame-plan.md` §4）。
