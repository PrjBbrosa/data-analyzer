---
id: view-template-scroll-viewport-geometry
status: active
owners: [codex]
keywords: [QSizePolicy, QScrollArea, Cocoa, viewport]
paths:
  - mf4_analyzer/ui/widgets/view_template_popups.py
  - mf4_analyzer/ui/widgets/view_template_manager.py
checks: []
tests:
  - tests/ui/test_view_template_popups.py::test_missing_rows_scroll_and_prioritize_x
  - tests/ui/test_view_template_manager.py::test_manager_default_geometry_and_responsive_thumbnail
---

# 在滚动区布局完成后检查控件边界

Trigger: Qt 滚动区域内有固定宽度下拉框，或需要按可见宽度切换布局。

Past failure: Cocoa 上替代框宽 190 px，却从 402 px 宽的行内第 393 px 开始，几乎被全部裁掉。管理窗口在外层 resizeEvent 里还读到了上一轮的视口宽度，首次打开时小图尺寸选错。

Rule: 固定宽度控件给布局明确的 Fixed 尺寸策略，留给文字列伸缩。根据滚动区 viewport 的 Resize 事件选择尺寸。检查子控件在父级中的完整矩形，仅检查自身宽度会漏掉越界。

Verification: 跑上面两条用例，再用 scripts/probe_view_template.py 核对 Cocoa 的缺项、默认窗口和小工作区截图。
