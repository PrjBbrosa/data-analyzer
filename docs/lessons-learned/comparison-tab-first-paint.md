---
id: comparison-tab-first-paint
status: active
owners: [codex]
keywords: [comparison, splitter, setParent, first-paint, 并排, 闪帧]
paths: [mf4_analyzer/ui/analysis_section_page.py]
checks: [first-paint]
tests: [tests/ui/test_comparison_section_reveal.py]
---

# 并排 View 进出时检查首次重绘

Trigger: 调整分析页并排布局、重挂 QSplitter 或排查 View 标签切换闪帧。

Past failure: 重新指定父控件会隐藏主分栏。布局排队显示分栏前，页面可能先画出空白图面，甚至把底部标签栏排到中央。等待布局稳定后再检查会漏掉这一帧。

Rule: 可见页面在首绘前就要显示目标分栏。区分同页标签切换与跨分析页导航，分别验证。

Verification: 运行 tests/ui/test_comparison_section_reveal.py::test_fft_tab_switch_paints_the_destination_without_an_empty_frame。点击真实标签，优先派发 UpdateRequest，逐帧检查选中标签、可见通道和标签栏位置。Cocoa 在按下时可重绘原页，松开切换后不得画回原页。
