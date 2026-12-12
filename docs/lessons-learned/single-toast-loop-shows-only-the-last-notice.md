---
id: single-toast-loop-shows-only-the-last-notice
status: active
owners: [codex, claude]
keywords: [toast, import notice, diagnostics, 导入提示, 连发, 覆盖, notice card, badge]
paths: [mf4_analyzer/ui/widgets/toast.py, mf4_analyzer/ui/main_window/_project_io_mixin.py, mf4_analyzer/ui/widgets/import_notice.py, mf4_analyzer/io/import_diagnostics.py]
checks:
  - "rg -n '_toast_io_load_diagnostics' mf4_analyzer tests  # 应无结果：逐条连发的旧出口已删除"
tests:
  - ".venv/bin/python -m pytest tests/ui/test_import_diagnostics.py tests/ui/test_project_session.py -q -k 'notice or reports or warns_once'"
---

# 单例 Toast 在循环里连发，只有最后一条看得见

Trigger: 想在一次操作结束时用 `toast()` 报告多条提示（导入诊断、批处理结果、校验警告），或者在 `for` 循环里调用 `self.toast(...)`；或者两个出口（汇总 + 逐条、结构化诊断 + 布局结果）可能报告同一件事。

Past failure: `_toast_io_load_diagnostics` 先弹「部分导入」汇总，再逐条弹 dropped / skipped / renamed / warnings，WWT 视图导入随后又弹一次 outcome 摘要。`Toast` 每个宿主只有一个实例，`show_message` 直接替换文字，所以这些提示在同一帧里互相覆盖，用户只读到最后一条，汇总和前面几条从没出现过。测试用 `monkeypatch.setattr(mw, "toast", calls.append)` 收集到了每一条，于是全绿——测试看到的是调用，不是屏幕。覆盖还顺带掩盖了一个重复报告：同一条无法解析的 WWT 记录，结构化诊断记为 `skipped_channel`，布局结果记为 `unknown_record`，去重只比 `(code, detail)`，两边都报；改成单张提示卡后两个出口同时可见，重复才暴露出来。

Rule:
- 一次操作只给一个出口。多条事实先在 UI 无关层聚合（`io/import_diagnostics.summarize_import_notice` 按 `code` 分组计数），再一次性展示；不要在循环里调 `toast()`。
- 需要用户之后还能找回的内容（导入诊断），放进有归属的常驻入口（文件卡片角标 + 详情弹窗），浮层只负责「告知 + 指路」。
- 测试断言「用户最终看到什么」：替身记录调用时，同时断言调用次数（例如「只有一张提示卡、没有 warning toast」），而不只是「某条文字出现过」。
- 两个出口报告同一对象时，按对象身份去重（记录号、通道名），不要按 code 或文案去重。

Verification: `tests/ui/test_import_diagnostics.py::test_csv_gui_consumes_attrs_and_does_not_announce_partial_success`（单文件：一张卡、零条 toast）、`test_multi_file_open_summarises_and_flashes_badges_without_a_card`、`tests/ui/test_project_session.py::test_load_wwt_reports_skipped_channels_once`（WWT 跨出口去重）。真机外观用 `scripts/probe_import_notice.py`（Cocoa，offscreen 下退出码 2）。
