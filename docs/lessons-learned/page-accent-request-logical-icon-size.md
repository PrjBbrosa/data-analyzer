---
id: page-accent-request-logical-icon-size
status: active
owners: [codex]
keywords: [page_accent, QIcon, DPR, 图标, 高分屏]
paths: [mf4_analyzer/ui_kit/page_accent.py, mf4_analyzer/ui_kit/themed_icon.py]
checks: [TRACELAB_LAYOUT_PROBE=1]
tests: [tests/ui_kit/test_icon_cache.py, tests/ui/test_layout_probe.py]
---

# 页面着色按按钮的逻辑尺寸请求图标

Trigger: 高分屏上图标变小、外框正常，或修改页面着色与主题图标绘制。

Past failure: 单独取“每屏张数”的主题图标像素正常。页面着色又将请求尺寸翻倍，Qt 在 2× 屏上为 20 逻辑像素的图标申请了 80 像素，定尺寸位图周围多出的透明区域随按钮一起缩放，波形只剩 16 像素宽。

Rule: 给 QIcon.pixmap 传按钮的逻辑尺寸，由 Qt 处理屏幕倍率。比对着色前后的透明度轮廓，覆盖普通、禁用和选中状态。只看 iconSize 或原始图标会漏掉这个问题。

Verification: 运行 `tests/ui_kit/test_icon_cache.py -k "page_accent or physical_request"`。打包版用 `TRACELAB_LAYOUT_PROBE=1` 核对主工具栏、时域工具栏和每屏张数按钮的实绘截图。
