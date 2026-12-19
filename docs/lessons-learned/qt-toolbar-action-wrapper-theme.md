---
id: qt-toolbar-action-wrapper-theme
status: active
owners: [codex]
keywords: [QToolBar, widgetForAction, QToolButton, SIP, page_accent, 换肤, 首次进入]
paths: [mf4_analyzer/ui/chart_stack/cards.py, mf4_analyzer/ui_kit/page_accent.py]
checks: [git diff --check]
tests: [tests/ui_kit/test_theme_hot_switch.py]
---

# 工具栏自动生成的按钮要保留 Python 主题绑定

Trigger: 给 Qt 生成的工具按钮附加 Python 状态，或切换主题后首次进入页面仍有旧色。

Past failure: 图表工具栏的平移按钮仍由 Qt 持有，但临时 Python 包装对象已被释放。切换主题时新包装对象没有原来的颜色绑定，按钮保留上一主题的样式。测试若提前保存了按钮引用，就会掩盖问题。

Rule: 由图表卡片在创建固定工具按钮时保留其包装对象。测试只预加载页面，换肤后再通过 `widgetForAction()` 获取按钮。

Verification: 运行 `QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui_kit/test_theme_hot_switch.py -k first_visit`，覆盖两个换肤方向，检查五页首次显示的实际像素。
