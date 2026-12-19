---
id: analysis-peer-retire-before-detach
status: active
owners: [codex]
keywords: []
paths: [mf4_analyzer/ui/analysis_section_page.py, mf4_analyzer/ui/chart_stack/stack.py]
checks: []
tests: [tests/ui/test_pinned_cursor_lifecycle.py, tests/ui/test_view_interaction_roundtrip.py]
---

# 对比窗格拆除前解除固定游标绑定

Trigger: 关闭分析对比、拆除窗格或修改固定游标的定时布局。

Past failure: 关闭频谱对比后立即转到时域，已脱离父级的画布还活着。延迟布局在 mapTo 时触发 SIGSEGV。

Rule: 普通分屏和对比窗格在脱离前都发出 pane_removing，撤销游标绑定。延迟映射还要检查目标是祖先，仅判断包装对象存活不够。

Verification: 关闭带固定游标的对比，切回时域，检查绑定、布局和子进程退出状态。
