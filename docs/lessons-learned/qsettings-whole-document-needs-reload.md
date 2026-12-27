---
id: qsettings-whole-document-needs-reload
status: active
owners: [codex, claude]
keywords: [QSettings, 多实例, 整库写入, 覆盖, ViewTemplateStore]
paths:
  - mf4_analyzer/ui/view_template_store.py
  - mf4_analyzer/ui/main_window/view_template_coordinator.py
checks: []
tests:
  - tests/ui/test_view_template_store.py::test_reload_picks_up_another_window_and_never_drops_its_templates
  - tests/ui/test_view_template_apply.py::test_manager_save_merges_with_another_window
---

# 整份写入 QSettings 前先重读

Trigger: 把一个列表或整份 JSON 存在一个 QSettings 键里，启动时读入内存，之后整份写回。

Past failure: 模板库只在启动时读一次。同时开两个 TraceLab 时，后保存的窗口用自己的旧内存写回，另一个窗口刚存的模板全部消失，没有任何提示。单进程用例发现不了。

Rule: 命令开始和写入前先 `sync()` 并比较原始值，变了就重新载入。长时间打开的草稿记住打开时的内容，保存时按条目三方合并，不要因为库变了就让用户重做。读到损坏或更高版本时保留内存并禁止写入。

Verification: 用两个指向同一文件的 QSettings 各建一个 store，交替保存，再核对两边的条目都在。
