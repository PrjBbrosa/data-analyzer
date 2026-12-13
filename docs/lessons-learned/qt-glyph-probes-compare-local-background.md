---
id: qt-glyph-probes-compare-local-background
status: active
owners: [codex]
keywords: [qt, theme, graphite, arrow, contrast, screenshot]
paths: [scripts/probe_ui_chrome.py, scripts/probe_theme_coverage.py]
checks: []
tests: [tests/ui_kit/test_theme_coverage_probe.py]
---

# Qt 字形探针用局部底色或同布局差分

Trigger: 修改 Qt 截图中对文字范围、下拉箭头或步进器字形的自动判定。

Past failure: 用固定亮度阈值找深色像素，石墨按钮底色会被统计成文字，空白步进槽也会被当作有箭头。

Rule: 用同布局下有字与隐藏字的差分测文字范围。步进器应逐个比较字形与内侧主导底色，去掉凹槽外边缘。

Verification: 跑 `tests/ui_kit/test_theme_coverage_probe.py` 的两主题正反例，再分别运行 Cocoa `scripts/probe_ui_chrome.py menu-buttons` 与 `subcontrols`。
