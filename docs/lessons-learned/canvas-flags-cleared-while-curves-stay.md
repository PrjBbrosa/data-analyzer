---
id: canvas-flags-cleared-while-curves-stay
status: active
owners: [codex, claude]
keywords: [KeyError, _channel_is_monotonic, invalidate_monotonicity_cache, 打开第二个文件, 小图]
paths:
  - mf4_analyzer/ui/pg_canvas/template_preview.py
  - mf4_analyzer/ui/pg_canvas/canvas.py
checks:
  - "! grep -rn '_channel_is_monotonic\\[[^]]*\\]' mf4_analyzer --include='*.py'"
tests:
  - tests/ui/test_view_template_canvas_preview.py::test_preview_survives_cleared_order_flags
  - tests/ui/test_view_template_multi_apply.py::test_template_commands_work_after_another_file_is_opened
---

# 曲线还在图上时，按通道的缓存可能已经清空

Trigger: 从时域画布读取已画曲线，或新增依赖 `_channel_is_monotonic` 等按通道缓存的功能。

Past failure: 模板取小图时直接用下标读 `_channel_is_monotonic`。打开或关闭任一文件会清空整张表，但不重画已有曲线。之后存为模板、查看差异、管理窗口新建都抛 KeyError，窗口不出现。增量勾选和「绘图」不会补回旧曲线的标志，只有整图重建才会。原有用例都是先画再立即取图，没有覆盖。

Rule: 缓存缺项表示“还不知道”，用 `.get()` 读取，缺了就从 `channel_data` 现算。不能当成 False：长时间曲线会按回环抽稀，丢掉尖峰。只读功能不回写缓存。

Verification: 画好后调用 `invalidate_monotonicity_cache()`，核对取出的小图与清空前逐字节相同。再用真实窗口打开第二个文件，依次点存为模板、状态位和管理窗口的新建。
