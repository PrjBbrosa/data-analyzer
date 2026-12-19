---
id: inspector-current-page-geometry
status: active
owners: [codex]
keywords: [inspector, heightForWidth, QStackedLayout, QFormLayout, clipping, Fs]
paths:
  - mf4_analyzer/ui/inspector.py
  - mf4_analyzer/ui/inspector_sections/heatmap_multi_menu.py
  - mf4_analyzer/ui/inspector_sections/contextual_frf.py
  - mf4_analyzer/ui/inspector_sections/persistent_top.py
checks: []
tests:
  - tests/ui/test_heatmap_selection_preview.py
  - tests/ui/test_analysis_range_layout.py
  - tests/ui/test_inspector_first_show_layout.py
---

# Inspector 要测当前页滚动范围和控件可见区域

Trigger: 分析面板切页、堆叠字段、长名称摘要或高精度时间输入的布局变化。

Past failure: 普通 sizeHint 随当前页变化，但 Qt 布局按宽度求高仍取到隐藏频响页，额外高度分给了 Fs 行。输出摘要换行后自身完整，下方时间框却被父控件裁掉。小数位多的上下限还会把开始标签挤到零宽。

Rule: 检查 QWidgetItem 实际给布局的高度、滚动上限和子控件相对宿主的矩形。单行字段用自然高度，长摘要按实际字体和宽度给数量留位。保留精确时间模型，单独处理窄栏显示。

Verification: 运行上列测试。原生 Windows 用长频响状态切到时频、阶次，比较 1、3、8 个通道。频响用长小数上限和两个长名称，核对范围按钮、起止框下沿及标签。
