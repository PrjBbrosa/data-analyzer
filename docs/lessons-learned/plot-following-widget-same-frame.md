---
id: plot-following-widget-same-frame
status: active
owners: [codex, claude]
keywords: [resize, jitter, qtimer, singleShot, pinned, axis-label, layout, first-paint]
paths: [mf4_analyzer/ui/pg_canvas/viewbox.py, mf4_analyzer/ui/pg_canvas/pinned_cursor_overlay.py, mf4_analyzer/ui/pg_canvas/frf_plot_host.py, mf4_analyzer/ui_kit/resize_session.py, mf4_analyzer/ui/view_tabbar.py, mf4_analyzer/ui/chart_stack/cards.py, mf4_analyzer/ui/chart_stack/ultraview/page.py]
checks: [grep -n on_plot_layout_settled -r mf4_analyzer/ui/pg_canvas]
tests: [tests/ui/test_pinned_cursor_geometry.py, tests/ui/test_pinned_caption_pan_sync.py, tests/ui/test_frf_canvas.py, tests/ui/test_view_tabbar.py, tests/ui/test_ultraview_page.py, tests/ui_kit/test_resize_session.py]
---

# 跟图移动的控件要在图重绘的同一帧定位

Trigger: 给图上叠加独立 QWidget，在缩放或平移路径里用 0 ms 计时器调整位置，或排查拖动窗口时标签、按钮、浮层抖动。

Past failure: 固定游标的竖线是场景图元，底部 A/B 标签是独立控件，靠 0 ms 计时器跟随。Qt 先把图画到新位置，标签还停在旧位置，下一轮才跳过去，每个缩放步都抖一次，最大差 13.9 px。标签栏按钮（89 px）和 UltraView 工具栏（42 px）是同类问题：在 resizeEvent 里改尺寸只会投递 LayoutRequest，按钮先按旧布局画一次。平移也会漏：时域各行同步 X 范围时屏蔽了信号，只监听最底行，拖其他行或按 Home 就收不到通知（最大 138 px）。静止截图和“最终位置正确”的断言都看不出来。

Rule: 0 ms 计时器可以合并计算，不能决定跟图控件的位置。图的几何以 `_WheelDeltaGraphicsLayoutWidget.resizeEvent` 末尾的 `on_plot_layout_settled` 为准，在那里同步定位。X 范围由写入方在全部行写完后通知，不靠某一行的信号。resizeEvent 里改了子控件尺寸，要当场 `layout().activate()`。删掉“重复”的延后定位前，先证明它从未改变位置：UltraView 那次其实在纠正过期的工具栏高度。拖动中会换位或选槽的内容留到 `ResizeSession.finished` 结算一次。

Verification: 用例要记录 Move 与 Paint 的先后，并在每次 Paint 时比较控件与它跟随的图元，离屏即可复现。真机用 scripts/probe_overlay_sync.py 对比改前改后。控件身份用 sip.unwrapinstance，Python id() 会被复用而误报。
