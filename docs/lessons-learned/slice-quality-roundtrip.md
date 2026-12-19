---
id: slice-quality-roundtrip
status: active
owners: [codex]
keywords: []
paths: [mf4_analyzer/ui/chart_stack/stack.py, mf4_analyzer/ui/pg_canvas/slice_panel.py]
checks: []
tests: [tests/ui/test_section_page_transition.py, tests/ui/test_discrete_quality_hold.py]
---

# 离开页面后再返回验证切片画质

Trigger: 优化时频或阶次切片转场拍图。

Past failure: 仅关闭抗锯齿可以缩短拍图时间，返回原页后却一直带锯齿。

Rule: 用成对的 hold 和 release，异常也要释放。单槽标记已有持有者时沿用，避免快速切页覆盖尚未结束的转场。

Verification: 读取实际曲线的 antialias，在拍图时检查为关，返回后核对恢复。覆盖异常、重定向和已有暂缓。
