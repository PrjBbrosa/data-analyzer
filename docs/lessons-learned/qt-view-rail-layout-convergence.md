---
id: qt-view-rail-layout-convergence
status: active
owners: [codex]
keywords: [QTabBar, LayoutRequest, idle, flicker, first-paint]
paths: [mf4_analyzer/ui/view_tabbar.py, mf4_analyzer/ui/analysis_section_page.py, mf4_analyzer/ui/main_window/window.py]
checks: []
tests:
  - tests/ui/test_view_tabbar.py::test_repeat_fit_does_not_mutate_the_live_strip
  - tests/ui/test_analysis_section_page.py::test_compare_rail_layout_request_settles
  - tests/ui/test_quickref_status_hints.py::test_switch_centers_status_controls_before_first_frame
  - tests/ui/test_section_page_transition.py::test_mixed_navigation_keeps_real_content_handoffs
---

# Qt 标签适配必须收敛，换挂控件要检查首帧

Trigger: 调整底部 View 标签、比较按钮、提示栏换挂或切页时的布局。

Past failure: 同值 setTabText 让 LayoutRequest 重启零延时适配，空图静置仍占满单核。紧凑行反复展开也会触发布局。提示栏换父级后，图卡晚缩放 30 像素，状态栏按钮先偏移 1 像素再回位。只看终态会漏掉这些现象。

Rule: 保留真实宽度测量和字体、样式、名称变化的失效路径。输入及输出未变时跳过适配和同值写入。移动共享控件后，在首绘和几何监听前同步完成原父级与新宿主的必要布局。

Verification: 按上列测试分别检查写入次数、跨事件轮的收敛、首次可见坐标及有图与空图切换。使用 scripts/probe_analysis_stability.py 的 cpu、rail 两组分离测量，前台逐帧核对可见异常。
